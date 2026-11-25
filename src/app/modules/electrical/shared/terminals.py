"""FR-ID-03: terminals and the bridges between them.

Terminal forms: ``-X1:14`` / ``=A1+P2-X1:14`` (aspect chain whose product is a terminal
strip, then the terminal), ``X1.14``, ``X1-14``, ``XT1:5`` (strip, separator, terminal)
and ``1XT-5`` / ``1X-25`` (digits-first strip code: the conventions it reads under are the
rules', ``terminals.digits_first``; the Chinese letter codes by default, IEC 81346 for
``X`` at this vendor, A-5). Whatever the form, the search keys
include the unified ``STRIP:TERMINAL`` key, so ``X1.14`` and ``-X1:14`` meet.

Bridges are not in the SRS appendix. This kernel reads ``<terminal>~<terminal>`` (the
right side may be a bare terminal of the same strip): ``X1:1~X1:2``, ``X1:1~2``. Any
other bridge notation is a rule extension, not a silent guess.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from app.modules.electrical.shared.connection_points import check_label, is_valid_label
from app.modules.electrical.shared.kinds import (
    Aspect,
    Convention,
    IdentifierKind,
    NormalizedForms,
    ParsedIdentifier,
)
from app.modules.electrical.shared.letter_codes import pick_convention
from app.modules.electrical.shared.normalization import strip_leading_zeros, with_keys
from app.modules.electrical.shared.reference_designation import Chain, split_chain

if TYPE_CHECKING:
    from app.modules.electrical.shared.rules import IdentifierRules
    from app.modules.electrical.shared.rules.systems import TerminalMask

BRIDGE_SEPARATOR = "~"
_LETTERS_FIRST_DEFAULT: Final[Mapping[str, tuple[Convention, ...]]] = MappingProxyType(
    {"XT": (Convention.CN_LETTER_CODES,), "TB": (Convention.NFPA_JIC,)}
)
_LETTERS_FIRST_OTHER: Final = (Convention.IEC_81346, Convention.GBT_5094)
_CHARSET = re.compile(r"[A-Z0-9_=+\-&#.:/~'\"]+", re.ASCII)


@dataclass(frozen=True, slots=True)
class _Terminal:
    aspects: tuple[Aspect, ...]
    strip: str
    point: str | None
    convention: Convention
    device_class: str
    issues: tuple[str, ...]

    def unified(self, separator: str) -> str:
        return f"{self.strip}{separator}{self.point}" if self.point else self.strip


@lru_cache(maxsize=32)
def _patterns(prefixes: tuple[str, ...], separator: str) -> tuple[re.Pattern[str], ...]:
    alt = "|".join(re.escape(p) for p in sorted(prefixes, key=lambda p: (-len(p), p)))
    glue = rf"[.\-{re.escape(separator)}]"
    return (
        re.compile(rf"(?P<strip>(?:{alt})\d{{1,4}}){glue}(?P<point>.*)", re.ASCII),
        re.compile(rf"(?P<strip>\d{{1,4}}(?:{alt})){glue}(?P<point>.*)", re.ASCII),
        re.compile(rf"(?:{alt})\d{{1,4}}", re.ASCII),
        re.compile(rf"(?P<prefix>{alt})(?P<num>\d{{1,4}})", re.ASCII),
    )


@lru_cache(maxsize=32)
def _mask_pattern(mask: TerminalMask) -> re.Pattern[str]:
    """The pattern of one opt-in mask (khaa-26), built from its positions alone: a bounded class
    per position (the rules validated them to N and A, 1..6 each), so it is linear."""
    atoms = {"N": "[0-9]", "A": "[A-Z]"}
    strip = "".join(atoms[c] for c in mask.strip)
    point = "".join(atoms[c] for c in mask.point)
    return re.compile(f"(?P<strip>{strip}){re.escape(mask.separator)}(?P<point>{point})", re.ASCII)


def _masked(canonical: str, rules: IdentifierRules) -> _Terminal | None:
    """A terminal in a shape the profile opted in to BY NAME (``rules.terminal_masks``, empty
    unless selected): the first mask in file order that fits. Nothing is read without one."""
    for mask in rules.terminal_masks:
        match = _mask_pattern(mask).fullmatch(canonical)
        if match is not None:
            convention = pick_convention(rules, Convention.IEC_81346, Convention.GBT_5094)
            if convention is None:
                return None
            return _Terminal((), match["strip"], match["point"], convention, "terminal_strip", ())
    return None


def _device_class(prefix: str) -> str:
    return "terminal_block" if prefix == "TB" else "terminal_strip"


def _dotted_point(canonical: str, rules: IdentifierRules) -> tuple[str, str] | None:
    """N-2: ``-X1.14`` / ``=A1+P2-X1.14`` as (chain, point): the text holds no connection-point
    separator, its LAST ``.`` is followed by a label that starts with a digit and ends the text.
    ``-K5.A1`` (letter first), ``-X1.14.2`` (the chain keeps a ``.``) are left to the caller's
    other readings; whether the chain ends in a strip is checked by ``_split_chain``."""
    if rules.connection_point_separator in canonical:
        return None
    head, dot, label = canonical.rpartition(".")
    if not dot or not head or not "0" <= label[:1] <= "9" or not is_valid_label(label, primed=True):
        return None
    return head, label


def _split_chain(
    canonical: str, rules: IdentifierRules, *, dotted: bool = False
) -> _Terminal | None:
    """``-X1:14`` / ``=A1+P2-X1:14``; the caller has checked the text starts with an aspect.
    With ``dotted`` (N-2, the plain terminal only) also ``-X1.14``: the owner decided that a dot
    after a strip written as an aspect is the terminal's point, as ``X1.14`` is without one."""
    point: str | None = None
    if dotted and (split := _dotted_point(canonical, rules)) is not None:
        canonical, point = split
    chain = split_chain(canonical, rules)
    iec = pick_convention(rules, Convention.IEC_81346, Convention.GBT_5094)
    if point is not None and chain is not None and chain.connection_point is None:
        chain = Chain(chain.aspects, point, chain.issues)
    if chain is None or chain.connection_point is None or chain.issues or not chain.aspects:
        return None
    last = chain.aspects[-1]
    whole = _patterns(rules.terminal_prefixes, rules.connection_point_separator)[2]
    if last.prefix != "-" or whole.fullmatch(last.code) is None or iec is None:
        return None
    prefix = _prefix_of(last.code, rules)
    return _Terminal(
        chain.aspects, last.code, chain.connection_point, iec, _device_class(prefix), ()
    )


def _split(canonical: str, rules: IdentifierRules, *, dotted: bool = False) -> _Terminal | None:
    if not rules.terminal_prefixes:
        return None
    if canonical.startswith(rules.all_aspects):
        return _split_chain(canonical, rules, dotted=dotted)
    bare, digits_first, _, _ = _patterns(rules.terminal_prefixes, rules.connection_point_separator)
    number_first = False
    match = bare.fullmatch(canonical)
    if match is None:
        match = digits_first.fullmatch(canonical)
        number_first = match is not None
    if match is None:
        return None
    strip = match["strip"]
    prefix = _prefix_of(strip, rules)
    if number_first:
        # A-5: the conventions a digits-first strip reads under are the rules' (data), by prefix
        convention = pick_convention(
            rules, *rules.terminal_digits_first.get(prefix, (Convention.CN_LETTER_CODES,))
        )
    else:
        # F3 (gap 40): the letters-first conventions are the rules' (data) too; a prefix the
        # table lacks reads as before (XT Chinese, TB NFPA/JIC, others IEC then GB/T)
        convention = pick_convention(
            rules,
            *rules.terminal_letters_first.get(
                prefix, _LETTERS_FIRST_DEFAULT.get(prefix, _LETTERS_FIRST_OTHER)
            ),
        )
    if convention is None:
        return None
    point, issues = check_label(rules, match["point"], primed=True)
    return _Terminal((), strip, point, convention, _device_class(prefix), issues)


def _prefix_of(strip: str, rules: IdentifierRules) -> str:
    letters = "".join(ch for ch in strip if ch.isalpha())
    return letters if letters in rules.terminal_prefixes else ""


def _keys(unified: str) -> tuple[str, ...]:
    return (unified, strip_leading_zeros(unified))


def parse_terminal(
    canonical: str, forms: NormalizedForms, rules: IdentifierRules
) -> ParsedIdentifier | None:
    if _CHARSET.fullmatch(canonical) is None or BRIDGE_SEPARATOR in canonical:
        return None
    found = _split(canonical, rules, dotted=True) or _masked(canonical, rules)
    if found is None or (found.point is None and not found.issues):
        return None
    separator = rules.connection_point_separator
    return ParsedIdentifier(
        kind=IdentifierKind.TERMINAL,
        convention=found.convention,
        forms=with_keys(forms, *_keys(found.unified(separator))),
        aspects=found.aspects,
        connection_point=found.point,
        device_class=found.device_class,
        valid=not found.issues,
        issues=found.issues,
    )


def parse_bridge(
    canonical: str, forms: NormalizedForms, rules: IdentifierRules
) -> ParsedIdentifier | None:
    if canonical.count(BRIDGE_SEPARATOR) != 1 or _CHARSET.fullmatch(canonical) is None:
        return None
    left_text, right_text = canonical.split(BRIDGE_SEPARATOR)
    left = _split(left_text, rules)
    if left is None or (left.point is None and not left.issues):
        return None
    separator = rules.connection_point_separator
    issues = list(left.issues)
    right = _split(right_text, rules)
    right_point: str | None
    right_unified: str
    if right is not None and (right.point is not None or right.issues):
        issues.extend(right.issues)
        if strip_leading_zeros(right.strip) != strip_leading_zeros(left.strip):
            issues.append("bridge.different_strips")  # the second strip would be lost
        right_point = right.point
        right_unified = right.unified(separator)
    elif is_valid_label(right_text, primed=True):
        right_point = right_text
        right_unified = f"{left.strip}{separator}{right_text}"
    else:
        issues.append("bridge.right_not_terminal")
        right_point = None
        right_unified = right_text
    point = f"{left.point}{BRIDGE_SEPARATOR}{right_point}" if left.point and right_point else None
    unified = f"{left.unified(separator)}{BRIDGE_SEPARATOR}{right_unified}"
    return ParsedIdentifier(
        kind=IdentifierKind.BRIDGE,
        convention=left.convention,
        forms=with_keys(forms, *_keys(unified)),
        aspects=left.aspects,
        connection_point=point,
        device_class=left.device_class,
        valid=not issues,
        issues=tuple(issues),
    )
