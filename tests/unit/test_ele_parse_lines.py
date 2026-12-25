"""INC-2 ``PR-C`` step 1: the isolation of text drawn as strokes (``lines.py``, AC-C-4,
INC2-AC-8). Synthetic pages only: a small stroke font drawn with PyMuPDF, read back with the
service's own ``primitives.build``."""

from __future__ import annotations

import math
import subprocess
import sys
from collections.abc import Callable
from itertools import pairwise
from typing import Any, Final

import numpy as np
import pymupdf
import pytest
from services.ele_parse import lines, primitives, sandbox

# polylines of a character in a box one unit wide and high, y downwards
_FONT: Final[dict[str, list[list[tuple[float, float]]]]] = {
    "A": [[(0, 1), (0.5, 0), (1, 1)], [(0.2, 0.6), (0.8, 0.6)]],
    "E": [[(1, 0), (0, 0), (0, 1), (1, 1)], [(0, 0.5), (0.8, 0.5)]],
    "F": [[(1, 0), (0, 0), (0, 1)], [(0, 0.5), (0.8, 0.5)]],
    "K": [[(0, 0), (0, 1)], [(1, 0), (0, 0.6)], [(0.3, 0.45), (1, 1)]],
    "X": [[(0, 0), (1, 1)], [(1, 0), (0, 1)]],
    "H": [[(0, 0), (0, 1)], [(1, 0), (1, 1)], [(0, 0.5), (1, 0.5)]],
    "1": [[(0.1, 0.2), (0.5, 0), (0.5, 1)], [(0.1, 1), (0.9, 1)]],
    "2": [[(0, 0.2), (0.3, 0), (0.8, 0), (1, 0.3), (0, 1), (1, 1)]],
    "3": [[(0, 0), (1, 0), (0.4, 0.45), (1, 0.7), (0.6, 1), (0, 0.9)]],
    "4": [[(0.7, 1), (0.7, 0), (0, 0.7), (1, 0.7)]],
    "5": [[(1, 0), (0, 0), (0, 0.45), (1, 0.6), (0.7, 1), (0, 0.9)]],
    "7": [[(0, 0), (1, 0), (0.3, 1)]],
    "-": [[(0, 0.55), (0.8, 0.55)]],
    "+": [[(0, 0.55), (0.8, 0.55)], [(0.4, 0.3), (0.4, 0.8)]],
    "=": [[(0, 0.4), (0.9, 0.4)], [(0, 0.65), (0.9, 0.65)]],
}
_H: Final = 8.0  # the height of the text, points
_W: Final = 0.65 * _H
_PITCH: Final = _W + 1.8


def _at(origin: tuple[float, float], u: float, v: float, angle: int) -> tuple[float, float]:
    """The page point of ``(u, v)`` of a text frame that starts at ``origin``."""
    x, y = origin
    return {0: (x + u, y + v), 90: (x + v, y - u), 180: (x - u, y - v), 270: (x - v, y + u)}[angle]


def _text(page: Any, origin: tuple[float, float], text: str, angle: int = 0) -> None:
    """``text`` in strokes, one path per character, its top left (in the text's frame) at
    ``origin``."""
    for number, char in enumerate(text):
        if char == " ":
            continue
        shape = page.new_shape()
        for stroke in _FONT[char]:
            points = [_at(origin, number * _PITCH + u * _W, v * _H, angle) for u, v in stroke]
            for a, b in pairwise(points):
                shape.draw_line(a, b)
        shape.finish(closePath=False, width=0.4)
        shape.commit()


def _read(
    draw: Callable[[Any], None], options: lines.LineOptions | None = None
) -> tuple[lines.Isolation, primitives.Table]:
    document = pymupdf.open()
    page = document.new_page(width=600, height=400)
    draw(page)
    table, _member = primitives.build(document, page, primitives.ExtractBudget())
    found = lines.isolate(table.columns, options or lines.LineOptions())
    document.close()
    return found, table


def _box(origin: tuple[float, float], text: str, angle: int = 0) -> tuple[float, ...]:
    """The page box of a text drawn by ``_text`` whose first and last characters are full."""
    right = (len(text) - 1) * _PITCH + _W
    corners = [_at(origin, u, v, angle) for u in (0.0, right) for v in (0.0, _H)]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    return min(xs), min(ys), max(xs), max(ys)


def _strokes_of(text: str) -> int:
    return sum(len(s) - 1 for char in text if char != " " for s in _FONT[char])


def _assert_line(
    line: lines.TextLine,
    origin: tuple[float, float],
    text: str,
    angle: int = 0,
    *,
    words: int = 1,
) -> None:
    assert line.angle == angle
    assert line.box == pytest.approx(_box(origin, text, angle), abs=1.0)
    assert line.height == pytest.approx(_H, abs=0.1)
    assert len(line.prims) == _strokes_of(text)
    assert len(line.words) == words


# ------------------------------------------------------------------------- INC2-AC-8, AC-C-4
@pytest.mark.parametrize("text", ["X12EK", "=A1+K5", "K1-X2", "-K5", "EF27"])
def test_ac_c4_a_horizontal_line_of_strokes(text: str) -> None:
    found, table = _read(lambda page: _text(page, (100, 100), text))
    (line,) = found.lines
    _assert_line(line, (100, 100), text)
    assert line.prims == tuple(range(table.count))
    assert (found.covered, found.truncated, found.uncovered) == (1.0, False, ())


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_ac_c4_a_turned_line_has_its_angle_and_box(angle: int) -> None:
    # half a turn keeps every box, so strokes alone cannot tell 180 from 0: asked for alone
    options = lines.LineOptions(angles=(angle,) if angle == 180 else (0, angle))
    found, _table = _read(lambda page: _text(page, (300, 200), "K12-EX4", angle), options)
    (line,) = found.lines
    _assert_line(line, (300, 200), "K12-EX4", angle)


def test_ac_c4_horizontal_and_vertical_lines_of_one_page_stay_apart() -> None:
    def draw(page: Any) -> None:
        _text(page, (100, 50), "X12EK")
        _text(page, (50, 300), "A1K52", 90)
        _text(page, (100, 90), "FE47")

    found, table = _read(draw)
    assert [line.angle for line in found.lines] == [0, 0, 90]
    _assert_line(found.lines[0], (100, 50), "X12EK")
    _assert_line(found.lines[1], (100, 90), "FE47")
    _assert_line(found.lines[2], (50, 300), "A1K52", 90)
    shared = [p for line in found.lines for p in line.prims]
    assert len(shared) == len(set(shared)) == table.count


def test_words_are_cut_at_word_gaps_and_lines_at_wider_ones() -> None:
    def draw(page: Any) -> None:
        _text(page, (100, 100), "EK1")
        _text(page, (100 + 2 * _PITCH + _W + 5.0, 100), "X27")  # 5 pt: a word gap
        _text(page, (300, 100), "A45")

    found, _table = _read(draw)
    assert len(found.lines) == 2 and [len(line.words) for line in found.lines] == [2, 1]
    first, second = found.lines[0].words
    assert first[2] < second[0]


@pytest.mark.parametrize("kind", ["curves", "polygon", "loose_strokes"])
def test_ac_c4_a_circle_touching_the_text_is_a_bubble_and_no_q(kind: str) -> None:
    """The circle of a terminal right after a tag: it is no character of the line."""
    radius = 6.0
    centre = (100 + 2 * _PITCH + _W + 0.3 + radius, 100 + _H / 2)

    def circle(page: Any) -> None:
        if kind == "curves":
            page.draw_circle(centre, radius, width=0.4)
            return
        points = [
            (
                centre[0] + radius * math.cos(k * math.pi / 8),
                centre[1] + radius * math.sin(k * math.pi / 8),
            )
            for k in range(17)
        ]
        if kind == "polygon":
            page.draw_polyline(points[:-1], closePath=True, width=0.4)
            return
        for a, b in pairwise(points):
            page.draw_line(a, b, width=0.4)

    def draw(page: Any) -> None:
        _text(page, (100, 100), "X12")
        circle(page)

    found, _table = _read(draw)
    (line,) = found.lines
    _assert_line(line, (100, 100), "X12")
    (bubble,) = found.bubbles
    assert (bubble.cx, bubble.cy, bubble.r) == pytest.approx((*centre, radius), abs=0.2)
    assert set(bubble.prims).isdisjoint(line.prims)
    assert found.covered == 1.0  # the circle is not a candidate any more


@pytest.mark.parametrize("text", ["52", "4"])
def test_ac_c4_text_inside_a_bubble_is_read_without_the_bubble(text: str) -> None:
    origin = (200 - ((len(text) - 1) * _PITCH + _W) / 2, 100.0)

    def draw(page: Any) -> None:
        page.draw_circle((200, 100 + _H / 2), 12, width=0.4)
        _text(page, origin, text)

    found, _table = _read(draw)
    assert len(found.bubbles) == 1
    (line,) = found.lines
    assert line.angle == 0 and len(line.prims) == _strokes_of(text)


@pytest.mark.parametrize("rows", [["12", "34", "57", "22", "13", "45"], list("234571")])
def test_ac_c4_a_column_of_numbers_gives_no_vertical_line(rows: list[str]) -> None:
    def draw(page: Any) -> None:
        for number, text in enumerate(rows):
            _text(page, (100, 100 + number * (_H + 3.0)), text)

    found, _table = _read(draw)
    assert {line.angle for line in found.lines} == {0}
    assert len(found.lines) == len(rows)


def test_ac_c4_control_the_column_chains_without_the_rule_for_glyphs_on_their_side(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The wide digits of the column above are within the sizes of a vertical line too."""
    monkeypatch.setattr(lines, "_LYING", 10.0)

    def draw(page: Any) -> None:
        for number, text in enumerate("234571"):
            _text(page, (100, 100 + number * (_H + 3.0)), text)

    found, _table = _read(draw)
    assert 90 in {line.angle for line in found.lines}


def test_ac_c4_the_strokes_of_one_digit_down_a_column_are_not_a_dashed_line() -> None:
    """A terminal strip: the upright of the leading 1 is collinear, equal and evenly spaced in
    every row, as dashes are; a dash stands free, the upright does not."""
    rows = ["12", "13", "14", "15", "17", "12", "13", "14"]

    def draw(page: Any) -> None:
        for number, text in enumerate(rows):
            _text(page, (100, 100 + number * (_H + 3.0)), text)

    found, table = _read(draw)
    assert found.strokes == table.count and len(found.lines) == len(rows)
    assert sum(len(line.prims) for line in found.lines) == table.count


@pytest.mark.parametrize("angle", [0, 33, 90])
def test_ac_c4_a_dashed_line_is_not_text(angle: int) -> None:
    ux, uy = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def draw(page: Any) -> None:
        for k in range(12):  # dashes of 5 pt, gaps of 2: the size of a character's strokes
            page.draw_line(
                (100 + ux * 7 * k, 100 + uy * 7 * k),
                (100 + ux * (7 * k + 5), 100 + uy * (7 * k + 5)),
                width=0.4,
            )
        _text(page, (300, 300), "X12")

    found, table = _read(draw)
    (line,) = found.lines
    _assert_line(line, (300, 300), "X12")
    assert min(line.prims) >= 12 and found.strokes == table.count - 12


def test_ac_c4_the_dashed_attribute_of_one_path_is_one_long_segment() -> None:
    def draw(page: Any) -> None:
        page.draw_line((50, 50), (550, 50), dashes="[5 2] 0", width=0.4)
        _text(page, (100, 100), "X12")

    found, _table = _read(draw)
    assert len(found.lines) == 1 and found.strokes == _strokes_of("X12")


def test_uneven_or_few_collinear_strokes_are_not_dashes() -> None:
    def draw(page: Any) -> None:
        for x in (100, 107, 114):  # three dashes only
            page.draw_line((x, 100), (x + 5, 100), width=0.4)
        for x, length in ((100, 5), (108, 9), (120, 3), (126, 11), (140, 4), (147, 10)):
            page.draw_line((x, 200), (x + length, 200), width=0.4)

    found, table = _read(draw)
    assert found.strokes == table.count


def test_a_stroke_that_continues_a_wire_is_part_of_it() -> None:
    def draw(page: Any) -> None:
        page.draw_line((100, 100), (300, 100), width=0.4)  # a wire
        page.draw_line((300.1, 100), (306, 100), width=0.4)  # its stub, on the same line
        page.draw_line((200, 100), (200, 108), width=0.4)  # a tick across it
        page.draw_line((320, 100), (326, 100), width=0.4)  # on the line, not touching

    found, _table = _read(draw)
    assert found.strokes == 2


def test_text_touching_a_wire_is_still_read() -> None:
    def draw(page: Any) -> None:
        page.draw_line((50, 100 + _H + 0.3), (500, 100 + _H + 0.3), width=0.4)
        _text(page, (100, 100), "X12")

    found, _table = _read(draw)
    (line,) = found.lines
    _assert_line(line, (100, 100), "X12")


def test_small_marks_go_to_the_line_beside_them_and_stay_drawing_far_from_one() -> None:
    def draw(page: Any) -> None:
        _text(page, (100, 100), "X12")
        page.draw_line((100, 97), (108, 97), width=0.4)  # a bar above the first character
        page.draw_line(
            (100 + 2 * _PITCH + _W + 2, 108), (100 + 2 * _PITCH + _W + 2.9, 108)
        )  # a dot
        page.draw_line((400, 300), (401, 300), width=0.4)  # a dot with nothing near

    found, table = _read(draw)
    (line,) = found.lines
    assert line.prims == tuple(range(table.count - 1))
    assert line.box[1] == pytest.approx(97, abs=0.1)


def test_between_angles_that_look_alike_the_first_one_asked_wins() -> None:
    found, _table = _read(
        lambda page: _text(page, (300, 200), "K12", 180), lines.LineOptions(angles=(0, 180))
    )
    assert [line.angle for line in found.lines] == [0]


# --------------------------------------------------------------------------- step 7: one glyph
def test_a_lone_glyph_away_from_any_drawing_is_a_line() -> None:
    found, _table = _read(lambda page: _text(page, (100, 100), "4"))
    (line,) = found.lines
    assert line.angle == 0 and len(line.words) == 1


@pytest.mark.parametrize("near", ["a wire", "a long box"])
def test_a_lone_glyph_beside_a_drawing_is_not_a_line(near: str) -> None:
    def draw(page: Any) -> None:
        _text(page, (100, 100), "4")
        if near == "a wire":
            page.draw_line((50, 100 + _H + 2), (500, 100 + _H + 2), width=0.4)
        else:
            page.draw_rect((97, 98, 200, 140), width=0.4)

    found, _table = _read(draw)
    assert found.lines == ()


def test_a_lone_glyph_in_a_small_box_is_a_line() -> None:
    def draw(page: Any) -> None:
        _text(page, (100, 100), "4")
        page.draw_rect((97, 98, 108, 111), width=0.4)

    found, _table = _read(draw)
    (line,) = found.lines
    assert len(line.prims) == _strokes_of("4")


# ------------------------------------------------------------------------------------- step 11
def test_strokes_outside_every_line_make_regions_and_neighbours_merge() -> None:
    def draw(page: Any) -> None:
        _text(page, (50, 50), "X12EK")
        for x in (300.0, 324.0):  # two neighbouring cells of 24 pt
            for k in range(14):  # hatching: nothing of a line's size
                page.draw_line((x + 1, 193 + k * 1.6), (x + 20, 193 + k * 1.6), width=0.2)
        for k in range(5):  # too few to say so
            page.draw_line((500, 300 + k * 1.6), (520, 300 + k * 1.6), width=0.2)

    options = lines.LineOptions(max_stroke_pt=20, glyph_max_pt=14)
    found, _table = _read(draw, options)
    assert [line.angle for line in found.lines] == [0]
    (region,) = found.uncovered
    assert region.strokes == 28
    assert region.box == pytest.approx((301, 193, 344, 193 + 13 * 1.6), abs=0.1)
    assert found.covered == pytest.approx(_strokes_of("X12EK") / found.strokes, abs=1e-4)


# ----------------------------------------------------------------------- determinism and bounds
def _busy(page: Any) -> None:
    for row in range(8):
        _text(page, (40, 40 + row * 20), "X12-EK4 A5+F7")
        _text(page, (400 + row * 14, 380), "K21E", 90)
        page.draw_circle((300, 40 + row * 30), 9, width=0.4)


def test_ac_c4_two_runs_give_equal_results() -> None:
    first, _table = _read(_busy)
    second, _again = _read(_busy)
    assert first == second and len(first.lines) >= 16 and len(first.bubbles) == 8
    order = [(line.box[1], line.box[0]) for line in first.lines]
    assert order == sorted(order)


def test_past_the_cap_of_strokes_no_line_is_isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    text = "X12"
    monkeypatch.setattr(lines, "MAX_STROKES", _strokes_of(text))
    found, _table = _read(lambda page: _text(page, (100, 100), text))
    assert len(found.lines) == 1 and not found.truncated
    monkeypatch.setattr(lines, "MAX_STROKES", _strokes_of(text) - 1)
    found, _table = _read(lambda page: _text(page, (100, 100), text))
    assert (found.lines, found.bubbles, found.uncovered) == ((), (), ())
    assert (found.truncated, found.strokes, found.covered) == (True, _strokes_of(text), 0.0)


@pytest.mark.parametrize("bound", ["MAX_CELL_ENTRIES", "MAX_PAIRS"])
def test_piled_strokes_cost_the_isolation_not_the_page(
    monkeypatch: pytest.MonkeyPatch, bound: str
) -> None:
    monkeypatch.setattr(lines, bound, 2_000)

    def draw(page: Any) -> None:
        for k in range(400):
            page.draw_line((100 + k * 0.001, 100), (106, 106 + k * 0.001), width=0.1)

    found, _table = _read(draw)
    assert found.truncated and found.lines == ()


def test_more_drawing_than_can_be_looked_at_costs_the_isolation_not_the_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Curves too large to be candidates still have to be walked."""
    monkeypatch.setattr(lines, "MAX_DRAWN", 100)

    def draw(page: Any) -> None:
        _text(page, (100, 100), "X12")
        for k in range(20):
            page.draw_bezier((50, 200 + k), (150, 150), (250, 250), (350, 200 + k), width=0.4)

    found, _table = _read(draw)
    assert found.truncated and found.lines == () and found.strokes == _strokes_of("X12")


@pytest.mark.parametrize(("bound", "drawing"), [("MAX_SAMPLES", "a wire"), ("MAX_PAIRS", "boxes")])
def test_a_bound_of_the_lone_glyphs_costs_them_and_not_the_lines(
    monkeypatch: pytest.MonkeyPatch, bound: str, drawing: str
) -> None:
    def draw(page: Any) -> None:
        _text(page, (100, 100), "X12")
        _text(page, (400, 300), "4")
        if drawing == "a wire":
            page.draw_line((0, 200), (600, 200), width=0.4)
        else:
            for k in range(600):
                page.draw_rect((390 - k * 0.001, 290, 420, 320), width=0.4)

    found, _table = _read(draw)
    assert len(found.lines) == 2
    monkeypatch.setattr(lines, bound, 10 if bound == "MAX_SAMPLES" else 500)
    found, _table = _read(draw)
    assert not found.truncated and len(found.lines) == 1


@pytest.mark.parametrize(("away", "read"), [(20.0, False), (40.0, True)])
def test_the_clearance_of_a_tall_lone_glyph_reaches_past_a_cell(away: float, read: bool) -> None:
    """Text of 50 pt wants 25 pt around it."""
    options = lines.LineOptions(
        line_height_min=5, line_height_max=60, glyph_max_pt=60, max_stroke_pt=40
    )

    def draw(page: Any) -> None:
        page.draw_line((200, 100), (200, 138), width=0.4)
        page.draw_line((200, 138), (200, 150), width=0.4)
        page.draw_line((200 + away, 0), (200 + away, 390), width=0.4)

    found, _table = _read(draw, options)
    assert bool(found.lines) is read


def test_an_empty_page_has_nothing() -> None:
    found, _table = _read(lambda page: None)
    assert found == lines.Isolation((), (), (), 0, 0.0, False)


def test_rectangles_quads_and_curves_are_strokes_of_their_sides() -> None:
    def draw(page: Any) -> None:
        page.draw_rect((100, 100, 108, 108), width=0.4)
        page.draw_quad(pymupdf.Rect(200, 100, 208, 108).quad * pymupdf.Matrix(1, 0.1, 0, 1, 0, -20))
        page.draw_bezier((300, 100), (303, 96), (306, 104), (308, 100), width=0.4)
        page.draw_rect((400, 100, 430, 108), width=0.4)  # larger than a stroke: no candidate

    found, _table = _read(draw)
    assert found.strokes == 4 + 4 + 8


def test_lines_and_numpy_are_loaded_by_nothing_yet() -> None:
    """Without recognition a child imports neither (design 3.4)."""
    program = (
        "import sys; from services.ele_parse import app, child, contract, page_runner, primitives;"
        " import services.ele_parse.__main__;"
        " print('numpy' in sys.modules, 'services.ele_parse.lines' in sys.modules)"
    )
    done = subprocess.run(
        [sys.executable, "-c", program],
        cwd=sandbox.ROOT,
        env=sandbox.child_env(),
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert done.stdout.split() == ["False", "False"]


# ---------------------------------------------------- a filled outline and its hole (design 3.9)
def _filled_o(page: Any, origin: tuple[float, float], angle: int = 0) -> None:
    """A filled ``O``: one path of two closed contours, the inner one the hole, at ``origin`` as
    ``_text`` places a character."""
    shape = page.new_shape()
    for margin in (0.0, 1.4):
        low, right, bottom = margin, _W - margin, _H - margin
        corners = [(low, low), (right, low), (right, bottom), (low, bottom), (low, low)]
        points = [_at(origin, u, v, angle) for u, v in corners]
        for a, b in pairwise(points):
            shape.draw_line(a, b)
    shape.finish(color=None, fill=(0, 0, 0), even_odd=True)
    shape.commit()


@pytest.mark.parametrize("angle", [0, 90])
def test_the_hole_of_a_filled_character_is_no_line_of_its_own(angle: int) -> None:
    origin = (100.0, 200.0)

    def draw(page: Any) -> None:
        _text(page, origin, "X1", angle)
        _filled_o(page, _at(origin, 2 * _PITCH, 0.0, angle), angle)

    found, table = _read(draw)
    (line,) = found.lines
    assert line.angle == angle and line.prims == tuple(range(table.count))
    assert found.covered == 1.0


def test_a_filled_character_alone_is_one_line_with_its_hole() -> None:
    found, table = _read(lambda page: _filled_o(page, (100, 100)))
    (line,) = found.lines
    assert line.prims == tuple(range(table.count))
    assert line.box == pytest.approx((100, 100, 100 + _W, 100 + _H), abs=0.1)


def test_only_a_line_of_the_same_angle_takes_a_contained_one() -> None:
    def line(angle: int, box: lines.Box, prim: int) -> lines.TextLine:
        return lines.TextLine(angle, box, 8.0, (prim,), (box,))

    holder = line(0, (10.0, 10.0, 90.0, 20.0), 3)
    inside = line(0, (40.0, 12.0, 45.0, 18.0), 1)
    turned = line(90, (50.0, 12.0, 55.0, 18.0), 2)
    across = line(0, (85.0, 12.0, 95.0, 18.0), 4)  # reaches past the holder
    far = line(0, (400.0, 12.0, 405.0, 18.0), 5)
    one_path = np.zeros(6, dtype=np.int64)
    merged = lines._merge_contained([holder, inside, turned, across, far], 16.0, one_path)
    assert [(m.angle, m.box, m.prims) for m in merged] == [
        (0, holder.box, (1, 3)),
        (90, turned.box, (2,)),
        (0, across.box, (4,)),
        (0, far.box, (5,)),
    ]
    # of another path, what stands in the holder is a line of its own (a number in a symbol)
    other_path = np.arange(6)
    assert len(lines._merge_contained([holder, inside], 16.0, other_path)) == 2
