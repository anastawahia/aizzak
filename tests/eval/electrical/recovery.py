"""M-30 (INC-2): how well the text drawn as strokes is recovered -- the arithmetic, pure.

**This is a tool, not a test** (no ``test_`` prefix); ``tests/unit/test_electrical_f1_ms1.py``
pins it on made-up text. ``f1_ms1.py`` feeds it.

* An **identifier** is ``(kind, convention, canonical form)`` as ``shared`` parses a word of a
  line. Identifiers are compared **per page**, each one once a page: one that is printed twice, or
  read by both the line and the scan, counts once.
* **Exact match**: the share of the truth's identifiers that were found, kind and convention
  included, in a line the recogniser was sure enough of: the same threshold as for the wrong
  forms, so that neither count takes what the other would not. ``exact_without_threshold`` is
  said beside it and judges nothing.
* **Wrong forms**: among the identifiers accepted automatically (a valid shape, from a line the
  recogniser was sure enough of), the share that is not in the page's truth.
* A line the service says is ``doubtful`` is never accepted, whatever its confidence: it counts
  in neither of the two. ``doubtful`` says how many such lines there were, and of those that held
  an identifier how many were **right** (every one in the page's truth) or **wrong**: what the
  rules that doubt cost, and what they stopped.
* **Character accuracy**: over the lines of which the truth has the text, one minus the edit
  distance over the truth's length, after NFKC and collapsed blanks. A truth line that no found
  line overlaps is wholly wrong.

The correction of FR-ID-18 is not built, so nothing here counts corrections. A line of the scan
is judged by the recogniser's own confidence: its stated one is lowered by a factor, which would
otherwise keep every scanned identifier out of the wrong forms.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from app.modules.electrical.shared.parser import IdentifierParser

# ``identifiers.min_fact_confidence`` of the drawing profile (LLD 3.2.5)
ACCEPTED_CONFIDENCE: Final = 0.5
_MIN_OVERLAP: Final = 0.3  # IoU of a truth line and the found line that answers it
_SEPARATORS: Final = re.compile(r"[\s,;\uff0c\u3001\u3002\uff1b]+")
_TRIM: Final = ".()[]{}\"'"

Identifier = tuple[str, str, str]  # kind, convention, canonical
Box = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class Line:
    """A line of text with where it is, and for a found one how sure its reading was."""

    text: str
    box: Box | None = None
    confidence: float = 1.0
    method: str = "isolated_line"
    doubtful: bool = False


def identifiers(parser: IdentifierParser, text: str) -> list[tuple[Identifier, bool]]:
    """``(identifier, valid)`` of every word of ``text`` that is one."""
    found = []
    for word in _SEPARATORS.split(text):
        parsed = parser.parse(word.strip(_TRIM))
        if parsed is not None:
            convention = "" if parsed.convention is None else parsed.convention.value
            found.append(
                ((parsed.kind.value, convention, parsed.forms.canonical), bool(parsed.valid))
            )
    return found


def _normal(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def distance(a: str, b: str) -> int:
    """Levenshtein."""
    previous = list(range(len(b) + 1))
    for i, left in enumerate(a, 1):
        current = [i]
        for j, right in enumerate(b, 1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (left != right))
            )
        previous = current
    return previous[-1]


def _iou(a: Box, b: Box) -> float:
    wide = min(a[2], b[2]) - max(a[0], b[0])
    high = min(a[3], b[3]) - max(a[1], b[1])
    if wide <= 0 or high <= 0:
        return 0.0
    shared = wide * high
    return shared / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - shared)


@dataclass(frozen=True, slots=True)
class PageScore:
    """Counts of one page (never its text)."""

    truth: int = 0
    exact: int = 0
    accepted: int = 0
    wrong: int = 0
    characters: int = 0
    edits: int = 0
    exact_any: int = 0  # found however weakly it was read
    doubtful: int = 0  # lines, and of them those whose identifiers were all right, or not
    doubtful_right: int = 0
    doubtful_wrong: int = 0
    # by kind and by convention: (truth, exact, accepted, wrong)
    cells: Mapping[tuple[str, str], tuple[int, int, int, int]] | None = None


def _doubted(
    parser: IdentifierParser, wanted: set[Identifier], found: Sequence[Line]
) -> tuple[int, int, int]:
    """``(lines, right, wrong)`` of the doubtful lines of ``found``; one that holds no identifier
    is neither."""
    lines = [identifiers(parser, line.text) for line in found if line.doubtful]
    held = [all(i in wanted for i, _valid in line) for line in lines if line]
    return len(lines), held.count(True), held.count(False)


def score_page(
    parser: IdentifierParser,
    truth: Iterable[Identifier],
    truth_lines: Sequence[Line],
    found: Sequence[Line],
    *,
    accepted_confidence: float = ACCEPTED_CONFIDENCE,
) -> PageScore:
    wanted = set(truth)
    read: set[Identifier] = set()
    sure: set[Identifier] = set()  # read with the confidence that counts
    accepted: set[Identifier] = set()
    doubted = _doubted(parser, wanted, found)
    for line in found:
        for identifier, valid in identifiers(parser, line.text):
            read.add(identifier)
            if not line.doubtful and line.confidence >= accepted_confidence:
                sure.add(identifier)
                if valid:
                    accepted.add(identifier)
    wrong = accepted - wanted
    cells: dict[tuple[str, str], list[int]] = {}
    for position, members in enumerate((wanted, wanted & sure, accepted, wrong)):
        for kind, convention, _canonical in members:
            for cell in (("kind", kind), ("convention", convention or "none")):
                cells.setdefault(cell, [0, 0, 0, 0])[position] += 1
    characters = edits = 0
    for line in truth_lines:
        text = _normal(line.text)
        best, answer = _MIN_OVERLAP, ""
        for other in found:
            if line.box is not None and other.box is not None:
                overlap = _iou(line.box, other.box)
                if overlap >= best:
                    best, answer = overlap, _normal(other.text)
        characters += len(text)
        edits += min(distance(text, answer), len(text))
    return PageScore(
        truth=len(wanted),
        exact=len(wanted & sure),
        exact_any=len(wanted & read),
        doubtful=doubted[0],
        doubtful_right=doubted[1],
        doubtful_wrong=doubted[2],
        accepted=len(accepted),
        wrong=len(wrong),
        characters=characters,
        edits=edits,
        cells={cell: (c[0], c[1], c[2], c[3]) for cell, c in cells.items()},
    )


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 6) if whole else None


def summary(pages: Iterable[PageScore]) -> dict[str, object]:
    """The counts added up, the three rates (``None``: not measured) and the breakdown."""
    totals = [0, 0, 0, 0, 0, 0]
    exact_any = 0
    doubted = [0, 0, 0]
    cells: dict[tuple[str, str], list[int]] = {}
    for page in pages:
        exact_any += page.exact_any
        for i, value in enumerate((page.doubtful, page.doubtful_right, page.doubtful_wrong)):
            doubted[i] += value
        for i, value in enumerate(
            (page.truth, page.exact, page.accepted, page.wrong, page.characters, page.edits)
        ):
            totals[i] += value
        for cell, counts in (page.cells or {}).items():
            mine = cells.setdefault(cell, [0, 0, 0, 0])
            for i, value in enumerate(counts):
                mine[i] += value
    truth, exact, accepted, wrong, characters, edits = totals
    breakdown: dict[str, dict[str, dict[str, object]]] = {}
    for (dimension, name), (t, e, a, w) in sorted(cells.items()):
        breakdown.setdefault(f"by_{dimension}", {})[name] = {
            "truth": t,
            "exact": e,
            "exact_rate": _share(e, t),
            "accepted": a,
            "wrong": w,
            "wrong_rate": _share(w, a),
        }
    return {
        "truth_identifiers": truth,
        "exact": exact,
        "exact_rate": _share(exact, truth),
        "exact_without_threshold": exact_any,
        "doubtful": dict(zip(("lines", "right", "wrong"), doubted, strict=True)),
        "accepted": accepted,
        "wrong": wrong,
        "wrong_rate": _share(wrong, accepted),
        "truth_characters": characters,
        "character_accuracy": None if not characters else round(1 - edits / characters, 6),
        **breakdown,
    }
