"""CR-C-9 (``inc-2/pr-c`` code review): what ``recognize.py`` really draws of a line. A fault here
gives wrong text with no other sign, so the pixels are looked at: a hole, a curve, a quad, and
the bound on the primitives of a line. No model.
"""

from __future__ import annotations

import array
from types import SimpleNamespace
from typing import Any

import pymupdf
import pytest
from services.ele_parse import contract, lines, primitives, recognize

from tests.unit.test_ele_parse_prc_rework import _strokes
from tests.unit.test_ele_parse_recognize import _engine, _says


def _table(rows: list[dict[str, int]], width: float = 1.0) -> Any:
    keys = ("kind", "x0", "y0", "x1", "y1", "cx0", "cy0", "cx1", "cy1", "flags", "style")
    columns = {key: array.array("i", [row.get(key, 0) for row in rows]) for key in keys}
    return SimpleNamespace(columns=columns, styles=[[width]], owner=[0] * len(rows))


def _row(kind: int, start: tuple[int, int], end: tuple[int, int], *controls: tuple[int, int],
         flags: int = contract.FLAG_STROKE) -> dict[str, int]:  # fmt: skip
    points = [start, end, *controls]
    names = (("x0", "y0"), ("x1", "y1"), ("cx0", "cy0"), ("cx1", "cy1"))
    row = {"kind": kind, "flags": flags}
    for (x, y), point in zip(names, points, strict=False):
        row[x], row[y] = point[0] * 100, point[1] * 100
    return row


def _drawn(rows: list[dict[str, int]]) -> Any:
    """The picture of ``rows``, a point of theirs a pixel."""
    with pymupdf.open() as document:
        return recognize._draw(
            document, _table(rows), range(len(rows)), 0, lambda u, v: (u, v), 1.0, 64
        )


def _inked(picture: Any, x: int, y: int) -> bool:
    return bool(picture[y - 1 : y + 2, x - 1 : x + 2].min() < 128)


def test_cr_c_9_a_filled_shape_keeps_its_hole() -> None:
    flags = contract.FLAG_FILL | contract.FLAG_EVEN_ODD
    picture = _drawn(
        [
            _row(contract.KIND_RECT, (4, 4), (44, 44), flags=flags),
            _row(contract.KIND_RECT, (14, 14), (34, 34), flags=flags),
        ]
    )
    assert _inked(picture, 8, 24) and _inked(picture, 24, 8)
    assert not _inked(picture, 24, 24)


def test_cr_c_9_a_curve_is_drawn_by_its_own_controls_in_order() -> None:
    picture = _drawn([_row(contract.KIND_CURVE, (4, 40), (60, 8), (4, 2), (30, 30))])
    for x, y in ((4, 40), (9, 22), (21, 18), (39, 17), (60, 8)):  # t = 0, 1/4, 1/2, 3/4, 1
        assert _inked(picture, x, y), (x, y)
    assert not _inked(picture, 16, 30)  # where t = 1/4 would be with the controls swapped


def test_cr_c_9_a_quad_goes_round_its_corners() -> None:
    # upper left, upper right, lower left, lower right
    picture = _drawn([_row(contract.KIND_QUAD, (4, 4), (44, 10), (10, 44), (40, 36))])
    for x, y in ((24, 7), (42, 23), (25, 40), (7, 24)):  # the middles of the four sides
        assert _inked(picture, x, y), (x, y)
    assert not _inked(picture, 25, 23)  # no diagonal


def test_cr_c_9_a_line_past_the_bound_is_not_drawn_and_is_declared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert recognize.MAX_LINE_PRIMS == 4_000
    with pymupdf.open() as document:
        page = document.new_page(width=300, height=200)
        _strokes(page, 100, 100, "-K1", 11, 0)
        table, _member = primitives.build(document, page, primitives.ExtractBudget())
    options = recognize.Options.of({}, [0, 90])
    (held,) = lines.isolate(table.columns, options.lines).lines
    for bound, read in ((len(held.prims), 1), (len(held.prims) - 1, 0)):
        monkeypatch.setattr(recognize, "MAX_LINE_PRIMS", bound)
        engine, session = _engine(_says("-K1"))
        drawn = recognize.read_page(
            table, engine, options, first_index=0, line_room=10, char_room=100
        )
        assert (len(drawn.lines), session.pictures) == (read, read)
        assert [r["why"] for r in drawn.uncovered] == ([] if read else ["low_confidence"])
