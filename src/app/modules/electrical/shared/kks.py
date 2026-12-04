"""FR-ID-15: KKS plant designations (``20XYZ10AB123``), by STRUCTURE only (D-36).

The structure is the rules' (``[kks]`` in ``identifiers.toml``): position masks per part and the
forms (part sequences) in file order. No key catalogue and no meaning is embedded or looked
up (NFR-LIC-05). The patterns are built here from the validated masks and nothing else: no text
from a document, a profile or the rules file is ever compiled as a pattern (NFR-F2-3), and the
patterns are linear (fixed-length runs, no nested repetition).

KKS is additive: it is read only when ``Convention.KKS`` is enabled. A text that has the OUTER
shape of a tag but misses the structure is reported invalid (``kks.malformed``,
``kks.letter_in_digit_position``, ``kks.digit_in_letter_position``), never dropped and never
corrected (the correction is FR-ID-18, a separate step).
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import TYPE_CHECKING, Final

from app.modules.electrical.shared.kinds import (
    Convention,
    IdentifierKind,
    KksPart,
    KksTag,
    NormalizedForms,
    ParsedIdentifier,
)
from app.modules.electrical.shared.normalization import with_keys

if TYPE_CHECKING:
    from app.modules.electrical.shared.rules import IdentifierRules
    from app.modules.electrical.shared.rules.systems import KksRules, KksSpec, NearMissShape

ISSUE_MALFORMED: Final = "kks.malformed"
ISSUE_LETTER_IN_DIGIT: Final = "kks.letter_in_digit_position"
ISSUE_DIGIT_IN_LETTER: Final = "kks.digit_in_letter_position"
ISSUE_EXCLUDED_LETTER: Final = "kks.excluded_letter"
_CHARSET: Final = re.compile(r"[=+]{0,2}[0-9A-Z]+", re.ASCII)
_ONE: Final = 1
_RUN: Final = re.compile(r"[0-9]+|[A-Z]+", re.ASCII)


def _digit_class(extra: str) -> str:
    return f"[0-9{extra}]"


def _letter_class(extra: str) -> str:
    return f"[A-Z{extra}]"


@lru_cache(maxsize=32)
def _patterns(spec: KksSpec, digit_extra: str, letter_extra: str) -> tuple[re.Pattern[str], ...]:
    """One pattern per form, built from the masks alone. ``digit_extra`` / ``letter_extra`` are
    the confusable characters a digit / letter position also takes (the reason probe only)."""
    digit, letter = _digit_class(digit_extra), _letter_class(letter_extra)
    atoms = {"N": digit, "A": letter, "n": f"{digit}?", "a": f"{letter}?"}
    out: list[re.Pattern[str]] = []
    for _, parts in spec:
        groups = (
            f"(?P<p{i}>{''.join(atoms[c] for c in mask)})" for i, (_, mask) in enumerate(parts)
        )
        out.append(re.compile("".join(groups), re.ASCII))
    return tuple(out)


@lru_cache(maxsize=8)
def _outer(shape: NearMissShape) -> re.Pattern[str]:
    """The outer shape of a near miss (digits, letters, digits, then letter/digit groups, in
    INC-1) built from the rules' runs and nothing else: every run is a bounded class repeat and
    the tail group repeats at most ``tail_max`` times. The rules loader refuses a shape with two
    runs of one kind side by side (but the one narrow ``A0-1``-then-``A1-3`` boundary of INC-1),
    so the pattern cannot backtrack super-linearly (CWE-1333, ``_require_linear``)."""

    def runs(parts: tuple[tuple[str, int, int], ...]) -> str:
        atoms = {"N": "[0-9]", "A": "[A-Z]"}
        return "".join(f"{atoms[kind]}{{{low},{high}}}" for kind, low, high in parts)

    return re.compile(f"{runs(shape.head)}(?:{runs(shape.tail)}){{0,{shape.tail_max}}}", re.ASCII)


def _split_prefix(canonical: str, kks: KksRules) -> tuple[str | None, str | None, str]:
    for kind, symbol in sorted(kks.prefixes.items(), key=lambda item: (-len(item[1]), item[0])):
        if canonical.startswith(symbol):
            return symbol, kind, canonical[len(symbol) :]
    return None, None, canonical


def _tag(
    index: int, match: re.Match[str], kks: KksRules, prefix: str | None, prefix_kind: str | None
) -> KksTag:
    form = kks.forms[index]
    parts = tuple(
        KksPart(
            name=name,
            level=kks.parts[name].level,
            text=match[f"p{i}"],
            runs=tuple(_RUN.findall(match[f"p{i}"])),
        )
        for i, name in enumerate(form.parts)
    )
    return KksTag(form.name, form.kks_class, prefix, prefix_kind, parts)


def _near_miss_reasons(rest: str, rules: IdentifierRules) -> tuple[str, ...]:
    """Why a tag-shaped text misses the structure. A confusable letter where a digit belongs,
    a confusable digit where a letter belongs, both (each trial alone fits, or only the two
    swaps together fit: then both happened), or neither (malformed)."""
    spec = rules.kks.spec
    digits = "".join(digit for digit, _ in rules.confusables)
    letters = "".join(letter for _, letter in rules.confusables)
    if not digits:
        return (ISSUE_MALFORMED,)

    def fits(digit_extra: str, letter_extra: str) -> bool:
        return any(p.fullmatch(rest) for p in _patterns(spec, digit_extra, letter_extra))

    letter_in_digit = fits(letters, "")
    digit_in_letter = fits("", digits)
    if not (letter_in_digit or digit_in_letter) and fits(letters, digits):
        letter_in_digit = digit_in_letter = True  # only the two swaps together fit
    reasons = [
        issue
        for issue, held in (
            (ISSUE_LETTER_IN_DIGIT, letter_in_digit),
            (ISSUE_DIGIT_IN_LETTER, digit_in_letter),
        )
        if held
    ]
    return tuple(reasons) or (ISSUE_MALFORMED,)


def is_kks_evidence(found: ParsedIdentifier, rules: IdentifierRules) -> bool:
    """D-36: a VALID tag at [kks] evidence_min_level or deeper (an equipment tag by default).
    A system-level shape alone also fits other text (a date, a rating with its unit)."""
    return found.valid and found.kks is not None and found.kks.level >= rules.kks.evidence_min_level


def _cut_separator(canonical: str, kks: KksRules) -> tuple[str, int | None] | None:
    """F3 (gap 33): the text without the ONE separator a tag may carry between two parts, and
    where it was (an index into the text without it); ``(canonical, None)`` when it has none.
    None when a separator is repeated: such a text is no tag."""
    for separator in sorted(kks.part_separators):
        count = canonical.count(separator)
        if count > _ONE:
            return None
        if count == _ONE:
            at = canonical.index(separator)
            return canonical[:at] + canonical[at + 1 :], at
    return canonical, None


def _on_a_boundary(match: re.Match[str], form_parts: int, cut: int, offset: int) -> bool:
    """Does the separator fall exactly between two parts of the matched form?"""
    return any(match.end(f"p{i}") == cut - offset for i in range(form_parts - 1))


def parse_kks_tag(
    canonical: str, forms: NormalizedForms, rules: IdentifierRules
) -> ParsedIdentifier | None:
    if Convention.KKS not in rules.conventions:
        return None
    kks = rules.kks
    cut = _cut_separator(canonical, kks)
    if cut is None or _CHARSET.fullmatch(cut[0]) is None:
        return None
    joined, at = cut
    prefix, prefix_kind, rest = _split_prefix(joined, kks)
    if not rest[:1].isdigit():
        return None
    for index, pattern in enumerate(_patterns(kks.spec, "", "")):
        match = pattern.fullmatch(rest)
        if match is not None and (
            at is None
            or _on_a_boundary(match, len(kks.forms[index].parts), at, len(joined) - len(rest))
        ):
            tag = _tag(index, match, kks, prefix, prefix_kind)
            excluded = any(
                ch in kks.excluded_letters for part in tag.parts for ch in part.text if ch.isalpha()
            )
            return ParsedIdentifier(
                kind=IdentifierKind.KKS_TAG,
                convention=Convention.KKS,
                forms=with_keys(forms, rest, only=True),
                valid=not excluded,
                issues=(ISSUE_EXCLUDED_LETTER,) if excluded else (),
                kks=tag,
            )
    if (
        at is not None
        or prefix is not None
        or _outer(kks.near_miss_shape).fullmatch(rest) is None
        or len(rest) < kks.near_miss_min_length
    ):
        return None
    return ParsedIdentifier(
        kind=IdentifierKind.KKS_TAG,
        convention=Convention.KKS,
        forms=with_keys(forms, rest, only=True),
        valid=False,
        issues=_near_miss_reasons(rest, rules),
    )
