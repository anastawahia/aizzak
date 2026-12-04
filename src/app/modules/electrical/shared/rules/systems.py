"""KKS and ANSI rule tables (FR-ID-15, FR-ID-16, D-36): the STRUCTURE of a plant designation
and the numbers, suffixes and OUR class names of device functions, as VALUES.

Nothing here is a key catalogue or the standards' text (NFR-LIC-05). Nothing a profile or the
rules file says ever becomes a regular expression (NFR-F2-3): a KKS mask is validated against
``[NA]+[na]*`` and only then turned into a pattern by ``kks.py``, and an ANSI suffix is compared
by membership in a set.

Imports ``kinds``, ``normalization`` and ``rules.errors`` only, so the package can import it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Final

from app.modules.electrical.shared.groups import (
    MAX_SEQUENCE_LETTERS,
    MAX_SEQUENCE_NUMBER,
    WireSequence,
)
from app.modules.electrical.shared.kinds import (
    DEVICE_CONVENTIONS,
    Convention,
    IdentifierKind,
    KksClass,
)
from app.modules.electrical.shared.normalization import canonical_form, text_issues
from app.modules.electrical.shared.rules.errors import RuleError

MAX_KKS_PARTS: Final = 8
MAX_KKS_FORMS: Final = 16
MAX_KKS_LEVEL: Final = 3
MAX_PARTS_PER_FORM: Final = 4
MAX_MASK_CHARS: Final = 8
MAX_OPTIONAL_PER_PART: Final = 2  # S-1: optional (n / a) positions in one mask
MAX_OPTIONAL_PER_FORM: Final = 4  # ... and across the parts of one form: at most 2**4 patterns
MAX_ANSI_SUFFIX_CHARS: Final = 3
MAX_ANSI_COMPOUND: Final = 3
MAX_EXTRA_ANSI_SUFFIXES: Final = 64
MAX_RAW_ANSI_SUFFIX_CHARS: Final = 64  # checked before normalisation (NFKC can expand)
MAX_ANSI_FUNCTIONS: Final = 99
MAX_KKS_PREFIXES: Final = 4
MAX_CONFUSABLE_PAIRS: Final = 16
MAX_PREFIX_CHARS: Final = 2
PAIR_CHARS: Final = 2
CLASS_NAME: Final = re.compile(r"[a-z][a-z_]{0,39}", re.ASCII)  # NFR-F2-6
_NAME: Final = re.compile(r"[a-z][a-z_]{0,31}", re.ASCII)
_MASK: Final = re.compile(r"[NA]+[na]*", re.ASCII)
_SUFFIX: Final = re.compile(r"[A-Z]{1,3}", re.ASCII)
_PREFIX_CHARS: Final = frozenset("=+")
_KKS_KEYS: Final = frozenset(
    {
        "excluded_letters",
        "evidence_min_level",
        "prefixes",
        "parts",
        "forms",
        "part_separators",
        "near_miss_min_length",
        "near_miss_shape",
    }
)
MAX_RATING_UNITS: Final = 32
MAX_RATING_UNIT_CHARS: Final = 5
MAX_GROUP_MEMBERS: Final = 64
GROUP_SEPARATORS: Final = frozenset({"/", "\\"})
KKS_PART_SEPARATOR_CHARS: Final = frozenset({"-", "."})
MAX_NEAR_MISS_LENGTH: Final = 32
MAX_RANGE_WORDS: Final = 8
MAX_RANGE_WORD_CHARS: Final = 4
MAX_RATIO_FOLLOWERS: Final = 8
MAX_QUANTITY_UNITS: Final = 64
MAX_FACTOR_CHARS: Final = 12
MAX_SHAPE_RUNS: Final = 6
MAX_SHAPE_RUN_CHARS: Final = 8
MAX_SHAPE_TAIL_REPEATS: Final = 4
MAX_TERMINAL_MASKS: Final = 16
MAX_TERMINAL_MASK_CHARS: Final = 6
TERMINAL_MASK_SEPARATORS: Final = frozenset({"", "-", "."})
RATIO_FOLLOWER_SHAPES: Final = frozenset({"protection_class", "accuracy_class", "burden"})
_GROUP_KEYS: Final = frozenset({"max_members", "suffix_lists", "range_words"})
_RATING_KEYS: Final = frozenset({"units", "ratio_followers"})
_QUANTITY_KEYS: Final = frozenset({"si", "factor"})
_FACTOR: Final = re.compile(r"\d{1,9}(?:\.\d{1,9})?", re.ASCII)
_SI_UNIT: Final = re.compile(r"[A-Za-z]{1,5}", re.ASCII)
_RUN: Final = re.compile(r"(?P<kind>[NA])(?P<low>\d)-(?P<high>\d)", re.ASCII)
_SHAPE_KEYS: Final = frozenset({"head", "tail", "tail_max"})
_TERMINAL_MASK_KEYS: Final = frozenset({"strip", "separator", "point"})
_POSITIONS: Final = re.compile(r"[NA]+", re.ASCII)
_ANSI_KEYS: Final = frozenset({"max_compound", "suffixes", "non_evidence_suffixes", "functions"})
_OPTIONAL: Final = frozenset("na")
_PART_KEYS: Final = frozenset({"level", "mask"})
_FORM_KEYS: Final = frozenset({"name", "parts", "class"})


@dataclass(frozen=True, slots=True)
class KksPartRule:
    name: str
    level: int | None  # 1..3, or None (a cable number)
    mask: str  # "NNAAANN"


@dataclass(frozen=True, slots=True)
class KksForm:
    name: str
    parts: tuple[str, ...]  # part names, in order
    kks_class: KksClass


# One form as a hashable spec: (form name, ((part name, mask), ...)).
KksSpec = tuple[tuple[str, tuple[tuple[str, str], ...]], ...]


@dataclass(frozen=True, slots=True)
class NearMissShape:
    """The OUTER shape of a tag-like text (F2 khaa-13), as runs and not as a pattern: ``head``
    then ``tail`` repeated up to ``tail_max`` times. A run is ``(kind, low, high)``: ``N`` digits
    or ``A`` letters, ``low..high`` of them. ``kks.py`` builds the one linear pattern from it."""

    head: tuple[tuple[str, int, int], ...]
    tail: tuple[tuple[str, int, int], ...]
    tail_max: int


# the value of INC-1 (a digit run of 1..3, a letter run of 1..4, ...): reading does not change
DEFAULT_NEAR_MISS_SHAPE: Final = NearMissShape(
    head=(("N", 1, 3), ("A", 1, 4), ("N", 1, 3)),
    tail=(("A", 1, 3), ("N", 1, 4), ("A", 0, 1)),
    tail_max=3,
)


@dataclass(frozen=True, slots=True)
class KksRules:
    prefixes: Mapping[str, str]  # kind name -> symbol, e.g. "process" -> "="
    parts: Mapping[str, KksPartRule]
    forms: tuple[KksForm, ...]  # file order: the first full match wins
    excluded_letters: frozenset[str]
    evidence_min_level: int = 2  # D-36: the shallowest level the tally counts as KKS evidence
    # F3 (gap 33): the one character a tag may carry between two parts (20XYZ10AB123-CD45)
    part_separators: frozenset[str] = frozenset()
    # F3: the shortest text a near miss is reported for (kks.malformed)
    near_miss_min_length: int = 7
    # F2 khaa-13: the outer shape of a near miss, data (PR-A); the value of INC-1 by default
    near_miss_shape: NearMissShape = DEFAULT_NEAR_MISS_SHAPE
    # derived once from ``parts`` and ``forms``, so the parser never rebuilds them per token
    spec: KksSpec = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        spec = tuple((f.name, tuple((p, self.parts[p].mask) for p in f.parts)) for f in self.forms)
        object.__setattr__(self, "spec", spec)


@dataclass(frozen=True, slots=True)
class AnsiRules:
    suffixes: frozenset[str]  # the packaged ones, plus the profile's after narrowing
    functions: Mapping[int, str]  # number -> our class name
    max_compound: int  # 2..3
    non_evidence_suffixes: frozenset[str] = frozenset()  # D-36: a rating's letter (32A)


@dataclass(frozen=True, slots=True)
class RatingRules:
    """F3 (FR-ID-20): the units that make a number a rating, never an identifier."""

    units: tuple[str, ...]  # as written in the file (SI case)
    # the shapes (by NAME, fixed in ratings.py) that follow a transformer ratio ``999/9``
    ratio_followers: frozenset[str] = frozenset()
    folded_units: frozenset[str] = field(init=False, repr=False, compare=False)  # upper-cased

    def __post_init__(self) -> None:
        object.__setattr__(self, "folded_units", frozenset(u.upper() for u in self.units))


@dataclass(frozen=True, slots=True)
class GroupRules:
    """F3 (FR-ID-19): the bound of a list or range and the kinds a suffix list may follow."""

    max_members: int  # 2..64
    suffix_lists: Mapping[str, frozenset[IdentifierKind]]  # "/" -> {KKS_TAG}
    # the words that write a range in a line (``38Y to 43Z``): read by STG-05, never here
    range_words: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class QuantityUnit:
    """DATA-05: one unit of ``[quantities]``: its SI unit and the factor to it, as written."""

    si: str  # "V"
    factor: Decimal  # 1000 for kV


@dataclass(frozen=True, slots=True)
class QuantityRules:
    """DATA-05: the units a physical value is read with, in their canonical case."""

    units: Mapping[str, QuantityUnit]  # matched ONLY as written (5mW is no MW)


@dataclass(frozen=True, slots=True)
class TerminalMask:
    """F3 khaa-26: a terminal shape a profile may opt in to BY NAME, as position masks (N digit,
    A letter) for the strip and the point and the character between them."""

    name: str
    strip: str
    separator: str  # "", "-" or "."
    point: str


def _table(data: Mapping[str, object], key: str, where: str) -> Mapping[str, object]:
    value = data.get(key)
    if not isinstance(value, Mapping):
        raise RuleError(f"[{where}] table [{key}] is missing")
    return value


def _only_keys(data: Mapping[str, object], allowed: frozenset[str], where: str) -> None:
    for key in data:
        if key not in allowed:
            raise RuleError(f"[{where}] unknown key {str(key)[:40]!r}")


def _name(value: object, where: str) -> str:
    if not isinstance(value, str) or _NAME.fullmatch(value) is None:
        raise RuleError(f"[{where}] name must match {_NAME.pattern}")
    return value


def _list(data: Mapping[str, object], key: str, where: str) -> list[object]:
    value = data.get(key)
    if not isinstance(value, list | tuple):
        raise RuleError(f"[{where}] {key!r} must be a list")
    return list(value)


def _int(value: object, where: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise RuleError(f"[{where}] must be an integer from {low} to {high}")
    return value


def _kks_parts(data: Mapping[str, object]) -> Mapping[str, KksPartRule]:
    raw = _table(data, "parts", "kks")
    if not raw or len(raw) > MAX_KKS_PARTS:
        raise RuleError(f"[kks.parts] needs 1..{MAX_KKS_PARTS} parts")
    parts: dict[str, KksPartRule] = {}
    for name, entry in raw.items():
        _name(name, "kks.parts")
        if not isinstance(entry, Mapping):
            raise RuleError(f"[kks.parts] {name!r} must be a table")
        _only_keys(entry, _PART_KEYS, f"kks.parts.{name}")
        mask = entry.get("mask")
        if (
            not isinstance(mask, str)
            or not 1 <= len(mask) <= MAX_MASK_CHARS
            or _MASK.fullmatch(mask) is None
        ):
            raise RuleError(f"[kks.parts.{name}] mask must match {_MASK.pattern}, 1..8 characters")
        if sum(1 for c in mask if c in _OPTIONAL) > MAX_OPTIONAL_PER_PART:
            raise RuleError(
                f"[kks.parts.{name}] at most {MAX_OPTIONAL_PER_PART} optional positions"
            )
        level = entry.get("level")
        parts[name] = KksPartRule(
            name, None if level is None else _int(level, f"kks.parts.{name}.level", 1, 3), mask
        )
    return MappingProxyType(parts)


def _kks_forms(data: Mapping[str, object], parts: Mapping[str, KksPartRule]) -> tuple[KksForm, ...]:
    raw = _list(data, "forms", "kks")
    if not raw or len(raw) > MAX_KKS_FORMS:
        raise RuleError(f"[kks.forms] needs 1..{MAX_KKS_FORMS} forms")
    forms: list[KksForm] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            raise RuleError("[kks.forms] each form must be a table")
        _only_keys(entry, _FORM_KEYS, "kks.forms")
        name = _name(entry.get("name"), "kks.forms")
        names = _list(entry, "parts", f"kks.forms.{name}")
        if not 1 <= len(names) <= MAX_PARTS_PER_FORM:
            raise RuleError(f"[kks.forms.{name}] needs 1..{MAX_PARTS_PER_FORM} parts")
        if not all(isinstance(n, str) and n in parts for n in names) or len(set(names)) != len(
            names
        ):
            raise RuleError(f"[kks.forms.{name}] parts must be known and not repeated")
        try:
            kks_class = KksClass(str(entry.get("class")))
        except ValueError:
            raise RuleError(f"[kks.forms.{name}] class must be a KksClass") from None
        if (
            sum(1 for n in names for c in parts[str(n)].mask if c in _OPTIONAL)
            > MAX_OPTIONAL_PER_FORM
        ):
            raise RuleError(
                f"[[kks.forms]] {name!r}: at most {MAX_OPTIONAL_PER_FORM} optional positions"
            )
        forms.append(KksForm(name, tuple(str(n) for n in names), kks_class))
    if len({f.name for f in forms}) != len(forms):
        raise RuleError("[kks.forms] form names must be unique")
    return tuple(forms)


def kks_from_mapping(data: Mapping[str, object]) -> KksRules:
    _only_keys(data, _KKS_KEYS, "kks")
    prefixes_raw = _table(data, "prefixes", "kks")
    if len(prefixes_raw) > MAX_KKS_PREFIXES:
        raise RuleError(f"[kks.prefixes] at most {MAX_KKS_PREFIXES}")
    prefixes: dict[str, str] = {}
    for kind, symbol in prefixes_raw.items():
        _name(kind, "kks.prefixes")
        if (
            not isinstance(symbol, str)
            or not 1 <= len(symbol) <= MAX_PREFIX_CHARS
            or not set(symbol) <= _PREFIX_CHARS
        ):
            raise RuleError(f"[kks.prefixes] {kind!r} must be one or two of = +")
        prefixes[kind] = symbol
    if len(set(prefixes.values())) != len(prefixes):
        raise RuleError("[kks.prefixes] symbols must be unique")
    excluded_raw = _list(data, "excluded_letters", "kks")
    for letter in excluded_raw:
        if not isinstance(letter, str) or len(letter) != 1 or not ("A" <= letter <= "Z"):
            raise RuleError("[kks] excluded_letters must be single letters A-Z")
    parts = _kks_parts(data)
    return KksRules(
        prefixes=MappingProxyType(prefixes),
        parts=parts,
        forms=_kks_forms(data, parts),
        excluded_letters=frozenset(str(x) for x in excluded_raw),
        evidence_min_level=_int(
            data.get("evidence_min_level"), "kks.evidence_min_level", 1, MAX_KKS_LEVEL
        ),
        part_separators=_kks_part_separators(data),
        near_miss_min_length=_int(
            data.get("near_miss_min_length"), "kks.near_miss_min_length", 1, MAX_NEAR_MISS_LENGTH
        ),
        near_miss_shape=_near_miss_shape(_table(data, "near_miss_shape", "kks")),
    )


def _shape_runs(
    data: Mapping[str, object], key: str, *, low_min: int
) -> tuple[tuple[str, int, int], ...]:
    """``["N1-3", "A1-4"]``: a kind (N digits, A letters) and ``low-high`` of them."""
    raw = _list(data, key, "kks.near_miss_shape")
    if not low_min <= len(raw) <= MAX_SHAPE_RUNS:
        raise RuleError(f"[kks.near_miss_shape] {key!r} needs {low_min}..{MAX_SHAPE_RUNS} runs")
    runs: list[tuple[str, int, int]] = []
    for entry in raw:
        match = _RUN.fullmatch(entry) if isinstance(entry, str) else None
        if match is None:
            raise RuleError("[kks.near_miss_shape] a run is N or A, then low-high (N1-3)")
        low, high = int(match["low"]), int(match["high"])
        if not 0 <= low <= high <= MAX_SHAPE_RUN_CHARS or high < 1:
            raise RuleError(f"[kks.near_miss_shape] a run is 0..{MAX_SHAPE_RUN_CHARS} positions")
        runs.append((match["kind"], low, high))
    return tuple(runs)


def _near_miss_shape(data: Mapping[str, object]) -> NearMissShape:
    _only_keys(data, _SHAPE_KEYS, "kks.near_miss_shape")
    shape = NearMissShape(
        head=_shape_runs(data, "head", low_min=1),
        tail=_shape_runs(data, "tail", low_min=1),
        tail_max=_int(
            data.get("tail_max"), "kks.near_miss_shape.tail_max", 0, MAX_SHAPE_TAIL_REPEATS
        ),
    )
    _require_linear(shape)
    return shape


def _require_linear(shape: NearMissShape) -> None:
    """CWE-1333: refuse a shape whose pattern could backtrack super-linearly. Two runs of the
    same kind with nothing mandatory between them (``A0-8`` then ``A1-3``: the letters can be
    split between them in many ways, and a tail repeats that) are refused, in the head, in the
    tail, at the head-to-tail join and at the tail's wrap-around. One narrow exception keeps the
    value of INC-1 (``A0-1`` then ``A1-3``): the earlier run is at most ONE position, so a split
    has two ways, and only ONE such boundary may exist in the shape, so the work is at most
    ``2 ** tail_max`` (at most 16) times linear. Checked on the shape unrolled as the pattern
    repeats it, so nothing hides across a repeat."""
    unrolled: list[tuple[str, int, int, int]] = []  # kind, low, high, rolled position
    for position, (kind, low, high) in enumerate(shape.head):
        unrolled.append((kind, low, high, position))
    for _ in range(shape.tail_max):
        for position, (kind, low, high) in enumerate(shape.tail, start=len(shape.head)):
            unrolled.append((kind, low, high, position))
    exceptions: set[tuple[int, int]] = set()
    for i, (kind, _, high, at) in enumerate(unrolled):
        for j in range(i + 1, len(unrolled)):
            other = unrolled[j]
            if other[0] == kind:
                if j == i + 1 and high <= 1:
                    exceptions.add((at, other[3]))
                    break
                raise RuleError("[kks.near_miss_shape] two runs of one kind may not be adjacent")
            if other[1] > 0:  # a mandatory run of the other kind separates them
                break
    if len(exceptions) > 1:
        raise RuleError("[kks.near_miss_shape] at most one single-position run beside its kind")


def _kks_part_separators(data: Mapping[str, object]) -> frozenset[str]:
    raw = _list(data, "part_separators", "kks")
    if not all(isinstance(x, str) and x in KKS_PART_SEPARATOR_CHARS for x in raw):
        raise RuleError("[kks] part_separators must be single characters from - .")
    if len(set(raw)) != len(raw):
        raise RuleError("[kks] part_separators must be unique")
    return frozenset(str(x) for x in raw)


def ratings_from_mapping(data: Mapping[str, object]) -> RatingRules:
    _only_keys(data, _RATING_KEYS, "ratings")
    units = _list(data, "units", "ratings")
    if not 1 <= len(units) <= MAX_RATING_UNITS:
        raise RuleError(f"[ratings] units needs 1..{MAX_RATING_UNITS} entries")
    for unit in units:
        if (
            not isinstance(unit, str)
            or not 1 <= len(unit) <= MAX_RATING_UNIT_CHARS
            or not unit.isascii()
            or not unit.isalpha()
        ):
            raise RuleError(f"[ratings] each unit is 1..{MAX_RATING_UNIT_CHARS} ASCII letters")
    if len({str(u).upper() for u in units}) != len(units):
        raise RuleError("[ratings] units must be unique, ignoring case")
    followers = data.get("ratio_followers", [])
    if (
        not isinstance(followers, list | tuple)
        or len(followers) > MAX_RATIO_FOLLOWERS
        or not all(isinstance(f, str) and f in RATIO_FOLLOWER_SHAPES for f in followers)
        or len(set(followers)) != len(followers)
    ):
        raise RuleError("[ratings] ratio_followers must be unique names of known shapes")
    return RatingRules(tuple(str(u) for u in units), frozenset(str(f) for f in followers))


def quantities_from_mapping(data: Mapping[str, object]) -> QuantityRules:
    """DATA-05: ``[quantities]``, ``unit = { si = "V", factor = "1000" }``. A superset of
    ``[ratings]`` (a test of the packaged file holds that: a rating can always be converted)."""
    if not 1 <= len(data) <= MAX_QUANTITY_UNITS:
        raise RuleError(f"[quantities] needs 1..{MAX_QUANTITY_UNITS} units")
    units: dict[str, QuantityUnit] = {}
    for unit, entry in data.items():
        if _SI_UNIT.fullmatch(unit) is None:
            raise RuleError(f"[quantities] each unit is 1..{MAX_RATING_UNIT_CHARS} ASCII letters")
        if not isinstance(entry, Mapping):
            raise RuleError("[quantities] each unit must be a table")
        _only_keys(entry, _QUANTITY_KEYS, "quantities")
        si, factor = entry.get("si"), entry.get("factor")
        if not isinstance(si, str) or _SI_UNIT.fullmatch(si) is None:
            raise RuleError("[quantities] si must be 1..5 ASCII letters")
        if not isinstance(factor, str) or _FACTOR.fullmatch(factor) is None:
            raise RuleError("[quantities] factor must be a decimal text, 1..9 + 1..9 digits")
        try:
            value = Decimal(factor)
        except InvalidOperation:  # pragma: no cover - the pattern admits no such text
            raise RuleError("[quantities] factor must be a decimal text") from None
        if value <= 0:
            raise RuleError("[quantities] factor must be positive")
        units[unit] = QuantityUnit(si, value)
    return QuantityRules(MappingProxyType(units))


def terminal_masks_from_mapping(data: Mapping[str, object]) -> Mapping[str, TerminalMask]:
    """F3 khaa-26: ``[terminals_opt_in]``, ``name = {strip = "NAA", separator = "", point = "NN"}``.
    Masks are N (a digit) and A (a letter), 1..6 each, never a pattern. May be empty."""
    if len(data) > MAX_TERMINAL_MASKS:
        raise RuleError(f"[terminals_opt_in] at most {MAX_TERMINAL_MASKS} masks")
    out: dict[str, TerminalMask] = {}
    for name, entry in data.items():
        _name(name, "terminals_opt_in")
        if not isinstance(entry, Mapping):
            raise RuleError("[terminals_opt_in] each mask must be a table")
        _only_keys(entry, _TERMINAL_MASK_KEYS, "terminals_opt_in")
        strip, point = entry.get("strip"), entry.get("point")
        separator = entry.get("separator", "")
        for part in (strip, point):
            if (
                not isinstance(part, str)
                or not 1 <= len(part) <= MAX_TERMINAL_MASK_CHARS
                or _POSITIONS.fullmatch(part) is None
            ):
                raise RuleError("[terminals_opt_in] strip and point are 1..6 positions of N or A")
        if not isinstance(separator, str) or separator not in TERMINAL_MASK_SEPARATORS:
            raise RuleError("[terminals_opt_in] separator is empty, a dash or a dot")
        out[name] = TerminalMask(name, str(strip), separator, str(point))
    return MappingProxyType(out)


def groups_from_mapping(data: Mapping[str, object]) -> GroupRules:
    _only_keys(data, _GROUP_KEYS, "groups")
    max_members = _int(data.get("max_members"), "groups.max_members", 2, MAX_GROUP_MEMBERS)
    raw = data.get("suffix_lists")
    if not isinstance(raw, Mapping):
        raise RuleError("[groups] suffix_lists must be a table")
    out: dict[str, frozenset[IdentifierKind]] = {}
    for separator, names in raw.items():
        if separator not in GROUP_SEPARATORS:
            raise RuleError("[groups] suffix_lists keys must be / or a backslash")
        if not isinstance(names, list | tuple) or not names:
            raise RuleError("[groups] suffix_lists values must be non-empty lists of kinds")
        kinds: set[IdentifierKind] = set()
        for name in names:
            try:
                kind = IdentifierKind(str(name))
            except ValueError:
                raise RuleError("[groups] suffix_lists names an unknown kind") from None
            if kind is IdentifierKind.IDENTIFIER_GROUP:
                raise RuleError("[groups] a suffix list cannot hold groups")
            kinds.add(kind)
        out[separator] = frozenset(kinds)
    words = data.get("range_words", [])
    if (
        not isinstance(words, list | tuple)
        or len(words) > MAX_RANGE_WORDS
        or not all(
            isinstance(w, str)
            and 1 <= len(w) <= MAX_RANGE_WORD_CHARS
            and not any(ch.isspace() or ch.isdigit() for ch in w)
            for w in words
        )
        or len(set(words)) != len(words)
    ):
        raise RuleError("[groups] range_words must be unique words of 1..4 characters, no digit")
    return GroupRules(max_members, MappingProxyType(out), frozenset(str(w) for w in words))


def ansi_from_mapping(data: Mapping[str, object]) -> AnsiRules:
    _only_keys(data, _ANSI_KEYS, "ansi")
    suffixes_raw = _list(data, "suffixes", "ansi")
    suffixes: list[str] = []
    for suffix in suffixes_raw:
        if not isinstance(suffix, str) or _SUFFIX.fullmatch(suffix) is None:
            raise RuleError("[ansi] suffixes must be 1..3 letters A-Z")
        suffixes.append(suffix)
    if len(set(suffixes)) != len(suffixes):
        raise RuleError("[ansi] suffixes must be unique")
    non_evidence = _list(data, "non_evidence_suffixes", "ansi")
    if not all(isinstance(x, str) and x in suffixes for x in non_evidence):
        raise RuleError("[ansi] non_evidence_suffixes must be listed in suffixes")
    if len(set(non_evidence)) != len(non_evidence):
        raise RuleError("[ansi] non_evidence_suffixes must be unique")
    functions: dict[int, str] = {}
    for key, name in _table(data, "functions", "ansi").items():
        if not isinstance(key, str) or not key.isascii() or not key.isdigit():
            raise RuleError("[ansi.functions] keys must be numbers")
        number = _int(int(key), "ansi.functions", 1, MAX_ANSI_FUNCTIONS)
        if not isinstance(name, str) or CLASS_NAME.fullmatch(name) is None:
            raise RuleError(f"[ansi.functions] {number} must be a class name")
        functions[number] = name
    return AnsiRules(
        suffixes=frozenset(suffixes),
        non_evidence_suffixes=frozenset(str(x) for x in non_evidence),
        functions=MappingProxyType(functions),
        max_compound=_int(data.get("max_compound"), "ansi.max_compound", 2, MAX_ANSI_COMPOUND),
    )


def confusables_from_mapping(data: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    pairs = _list(data, "pairs", "confusables")
    if len(pairs) > MAX_CONFUSABLE_PAIRS:
        raise RuleError(f"[confusables] at most {MAX_CONFUSABLE_PAIRS} pairs")
    out: list[tuple[str, str]] = []
    for pair in pairs:
        if (
            not isinstance(pair, str)
            or len(pair) != PAIR_CHARS
            or not ("0" <= pair[0] <= "9")
            or not ("A" <= pair[1] <= "Z")
        ):
            raise RuleError("[confusables] each pair is a digit then a letter A-Z")
        out.append((pair[0], pair[1]))
    return tuple(dict.fromkeys(out))


def digits_first_from_mapping(
    terminals: Mapping[str, object], prefixes: tuple[str, ...], key: str = "digits_first"
) -> Mapping[str, tuple[Convention, ...]]:
    """The per-prefix device conventions of a terminal form (``[terminals.digits_first]``, and
    F3's ``[terminals.letters_first]``, which names the same kind of table)."""
    raw = terminals.get(key, {})
    where = f"[terminals.{key}]"
    if not isinstance(raw, Mapping):
        raise RuleError(f"{where} must be a table")
    out: dict[str, tuple[Convention, ...]] = {}
    for prefix, names in raw.items():
        if prefix not in prefixes:
            raise RuleError(f"{where} keys must be terminal prefixes")
        if not isinstance(names, list | tuple) or not names or len(set(names)) != len(names):
            raise RuleError(f"{where} {prefix!r} must be a non-empty unique list")
        conventions: list[Convention] = []
        for name in names:
            try:
                convention = Convention(str(name))
            except ValueError:
                raise RuleError(f"{where} {prefix!r} names an unknown convention") from None
            if convention not in DEVICE_CONVENTIONS:
                raise RuleError(f"{where} {prefix!r} must name device conventions")
            conventions.append(convention)
        out[prefix] = tuple(conventions)
    return MappingProxyType(out)


def checked_ansi_suffixes(raw: tuple[str, ...]) -> tuple[str, ...]:
    """The profile's extra ANSI suffixes, normalised, unique and sorted. A suffix is compared
    by membership in a set and never compiled (NFR-F2-3). RuleError never echoes a value."""
    if len(raw) > MAX_EXTRA_ANSI_SUFFIXES:
        raise RuleError(f"at most {MAX_EXTRA_ANSI_SUFFIXES} extra ANSI suffixes")
    checked: set[str] = set()
    for item in raw:
        if len(item) > MAX_RAW_ANSI_SUFFIX_CHARS:
            raise RuleError("ANSI suffix is too long")
        if text_issues(item):
            raise RuleError("ANSI suffix must not contain a hidden character")
        suffix = canonical_form(item)
        if _SUFFIX.fullmatch(suffix) is None:
            raise RuleError("ANSI suffix must be 1..3 letters A-Z")
        checked.add(suffix)
    return tuple(sorted(checked))


def checked_wire_sequence(seq: WireSequence | None) -> WireSequence | None:
    """khaa-24: the profile's wire sequence, validated (data only): 1..26 distinct single
    upper-case ASCII letters, ``1 <= first <= last <= 999``, ``fastest`` one of the two words.
    RuleError never echoes a value."""
    if seq is None:
        return None
    letters = seq.letters
    if (
        not 1 <= len(letters) <= MAX_SEQUENCE_LETTERS
        or len(set(letters)) != len(letters)
        or not all(len(x) == 1 and "A" <= x <= "Z" for x in letters)
    ):
        raise RuleError("wire sequence letters are 1..26 distinct letters A-Z")
    if not 1 <= seq.first <= seq.last <= MAX_SEQUENCE_NUMBER:
        raise RuleError(f"wire sequence numbers need 1 <= first <= last <= {MAX_SEQUENCE_NUMBER}")
    if seq.fastest not in ("letter", "number"):
        raise RuleError("wire sequence fastest is letter or number")
    return seq
