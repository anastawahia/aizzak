"""DATA-05: a physical value keeps the unit it was printed with and gets an SI value.

``24kV`` is ``Quantity("24kV", "24000", "V", "kV")``. The units are the rules' ``[quantities]``
(data, a superset of ``[ratings]``) and are compared by MEMBERSHIP, never compiled into a
pattern. The one pattern is fixed, bounded and linear (a value of at most six digits and three
decimals, then a unit of one to five letters). The SI value is decimal TEXT: it is computed with
``Decimal`` from a bounded ASCII value and a validated factor, so no float noise, no exponent
form and no huge integer ever enters a stored value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Final

from app.modules.electrical.shared.normalization import folded

if TYPE_CHECKING:
    from app.modules.electrical.shared.rules import IdentifierRules

MAX_QUANTITY_CHARS: Final = 32
_QUANTITY: Final = re.compile(r"(?P<value>\d{1,6}(?:\.\d{1,3})?)(?P<unit>[A-Za-z]{1,5})", re.ASCII)


@dataclass(frozen=True, slots=True)
class Quantity:
    original: str  # "24kV", exactly as printed
    value_si: str  # decimal text, so float noise never enters a stored value
    si_unit: str  # "V", "A", "W", "Hz", "VA", "var", "m", "ohm"
    unit: str  # the unit as printed, canonical case


def _plain(value: Decimal) -> str:
    """The decimal as plain text: no exponent, no trailing zero (``24000``, ``0.0075``)."""
    text = format(value.normalize(), "f")
    return text if text != "-0" else "0"


def read_quantity(text: str, rules: IdentifierRules) -> Quantity | None:
    """A number and a unit of ``[quantities]`` (``24kV``, ``7.5 mA``, a full-width spelling),
    or None: no unit, an unknown unit, a range (``7-29kV``), a sign or an exponent. The unit is
    read without case and returned in the rules' case (``24KV`` gives ``kV``): this reads a
    VALUE, the identifier rules about a unit that is also a letter code stay ``ratings.py``'s."""
    if len(text) > MAX_QUANTITY_CHARS:
        return None
    match = _QUANTITY.fullmatch(folded(text))
    if match is None:
        return None
    units = rules.quantities.units
    written = match["unit"]
    unit = written if written in units else rules.quantities.by_folded.get(written.upper())
    if unit is None:
        return None
    entry = units[unit]
    return Quantity(text, _plain(Decimal(match["value"]) * entry.factor), entry.si, unit)
