"""FR-ID-20 (F3): a number with a unit of ``[ratings]`` is a rating, never an identifier.

``37kV``, ``47Hz``, ``17VA``, ``7-29kV``, ``0.7kV``: a value and its unit. The units are the
rules' (data) and are compared by MEMBERSHIP in a set, never compiled into a pattern (NFR-F3-4);
the one pattern here is fixed and linear. A unit whose upper-case form is a letter code an
enabled table has (``kV`` and ``KV``, ``kA`` and ``KA``) matches only in the rules' own spelling:
``37kV`` is a rating, ``37KV`` is a voltage relay and ``3KA`` a relay. Any other unit matches in
any case (``7KW`` is a rating).

A rating is a value of its own (``Rating``), outside ``IdentifierKind``: the parser uses it as a
barrier, and understanding a report's numbers (FR-NLU-02, DATA-05) reads it later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from app.modules.electrical.shared.kinds import Convention
from app.modules.electrical.shared.normalization import folded

if TYPE_CHECKING:
    from app.modules.electrical.shared.rules import IdentifierRules

MAX_FOLLOWER_CHARS: Final = 16
_NUMBER: Final = r"\d{1,6}(?:\.\d{1,3})?"
_PROTECTION_CLASS: Final = re.compile(r"\d{1,2}P\d{1,3}", re.ASCII)  # 5P20
_ACCURACY_CLASS: Final = re.compile(r"\d\.\d{1,2}[A-Z]?", re.ASCII)  # 0.5, 0.2S
_RATING: Final = re.compile(
    rf"(?P<value>{_NUMBER}(?:[-~]{_NUMBER})?)(?P<unit>[A-Za-z]{{1,5}})", re.ASCII
)


@dataclass(frozen=True, slots=True)
class Rating:
    value: str  # "37", "0.7", "7-29" as written (DATA-05 converts it, later)
    unit: str  # the rules' spelling: "kV"


def _is_enabled_letter_code(code: str, rules: IdentifierRules) -> bool:
    return (Convention.CN_LETTER_CODES in rules.conventions and code in rules.cn_letter_codes) or (
        Convention.NFPA_JIC in rules.conventions and code in rules.nfpa_codes
    )


def read_rating(folded: str, rules: IdentifierRules) -> Rating | None:
    """A number, or two joined by ``-`` or ``~``, then a unit of ``[ratings]``. ``folded`` is the
    text NFKC-folded WITHOUT upper-casing (``normalization.folded``). Linear: one bounded
    pattern, then set lookups."""
    match = _RATING.fullmatch(folded)
    if match is None:
        return None
    written, upper = match["unit"], match["unit"].upper()
    if upper not in rules.ratings.folded_units:
        return None
    if written in rules.ratings.units:
        return Rating(match["value"], written)
    if _is_enabled_letter_code(upper, rules):
        return None  # 3KA, 37KV: the shape of a letter code, not written as the rules' unit
    unit = next(u for u in rules.ratings.units if u.upper() == upper)
    return Rating(match["value"], unit)


def is_ratio_follower(text: str, rules: IdentifierRules) -> bool:
    """INC-2 (khaa-7, khaa-9): is ``text`` a shape that follows a transformer ratio (``999/9``) in
    a line: a protection class (``5P20``), an accuracy class (``0.5``) or a burden in VA (``30VA``)?
    Only the shapes the rules' ``[ratings] ratio_followers`` name count. The caller says WHERE it
    stands (right after a ratio); this says only WHAT it is. Linear: three fixed patterns and one
    ``read_rating``, on text of at most ``MAX_FOLLOWER_CHARS`` characters."""
    names = rules.ratings.ratio_followers
    if not names or len(text) > MAX_FOLLOWER_CHARS:
        return False
    plain = folded(text)
    upper = plain.upper()
    if "protection_class" in names and _PROTECTION_CLASS.fullmatch(upper) is not None:
        return True
    if "accuracy_class" in names and _ACCURACY_CLASS.fullmatch(upper) is not None:
        return True
    if "burden" in names:
        rating = read_rating(plain, rules)
        return rating is not None and rating.unit == "VA"
    return False
