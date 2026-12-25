"""INC-2 ``PR-C`` QA (``inc-2/pr-c/test-plan.md``). Synthetic pages only.

Two kinds of test:

* AC-C-6: without ``recognize`` the page is shaped as 2.2.0 shaped it, over every kind of
  primitive (nothing else failed when a key was added or a primitive was marked as text).
* QA-C-1 to QA-C-5: text that came out wrong, fixed in the first rework round
  (``inc-2/pr-c/design.md`` 3.11). The first four need no model.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from services.ele_parse import contract, lines, primitives

from tests.unit.test_ele_parse_lines import _FONT, _at
from tests.unit.test_ele_parse_recognize import (
    _NEEDS_OCR,
    _line_column,
    _live_read,
    _page,
    _pdf,
)

# ------------------------------------------------------------------ AC-C-6: the shape of 2.2.0
_PAGE_KEYS_2_2_0 = {
    "annotations",
    "attribution",
    "bubbles",
    "fonts",
    "garbled",
    "groups",
    "height_pt",
    "lines",
    "links",
    "outline",
    "overlaps",
    "page_no",
    "rotation",
    "spans",
    "stats",
    "uncovered",
    "width_pt",
    "xobjects",
}
_STATS_KEYS_2_2_0 = {
    "covered_strokes",
    "extract_ms",
    "garbled_chars",
    "hidden_characters",
    "lines",
    "primitives",
    "recognize_ms",
    "truncated",
    "unattributed",
}


_LINE_KEYS_2_2_0 = {
    "angle",
    "box",
    "chars",
    "conf",
    "height",
    "i",
    "method",
    "prims",
    "quad",
    "reading",
    "source",
    "spans",
    "text",
}


def test_ac_c6_without_recognition_the_page_keeps_the_shape_of_2_2_0(tmp_path: Path) -> None:
    def draw(page: Any) -> None:
        page.insert_text((300, 300), "-K1 native", fontsize=9)
        page.draw_line((10, 10), (20, 20))
        page.draw_rect(pymupdf.Rect(30, 30, 40, 40))
        page.draw_quad(pymupdf.Quad((50, 50), (60, 52), (50, 60), (60, 62)))
        page.draw_circle((100, 100), 6)

    request = {"op": "extract", "path": str(_pdf(tmp_path, draw)), "page": 1}
    page, bundle = _page(request, None)
    assert set(page) == _PAGE_KEYS_2_2_0
    assert set(page["stats"]) == _STATS_KEYS_2_2_0
    assert [line["source"] for line in page["lines"]] == ["native"]
    # ``doubtful`` belongs to the lines that the recogniser reads, and to them alone
    assert [set(line) for line in page["lines"]] == [_LINE_KEYS_2_2_0]
    assert (page["bubbles"], page["uncovered"]) == ([], [])
    assert (page["stats"]["recognize_ms"], page["stats"]["covered_strokes"]) == (0, 0.0)
    column = _line_column(bundle)
    assert len(column) == page["stats"]["primitives"] >= 8 and set(column) == {0}
    with pymupdf.open(request["path"]) as document:
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())
    kinds = set(table.columns["kind"])
    assert kinds >= {
        contract.KIND_LINE,
        contract.KIND_CURVE,
        contract.KIND_RECT,
        contract.KIND_QUAD,
        contract.KIND_CLOSED,
    }


# ------------------------------------------------------------- text drawn as filled outlines
def _outlined(
    text: str, size: float, font: str, places: int = 1
) -> tuple[primitives.Table, list[float]]:
    """``text`` as filled outline paths (no text operator), ``places`` times at positions that
    differ by fractions of a point, and the x where each copy starts."""
    starts: list[float] = []
    with pymupdf.open() as source:
        page = source.new_page(width=460, height=200)
        for j in range(places):
            x = 40 + 0.137 * j + 100 * (j % 4)
            page.insert_text(
                (x, 30 + 28 * (j // 4) + 0.071 * j), text, fontsize=size, fontname=font
            )
            starts.append(x)
        svg = page.get_svg_image(text_as_path=True)
    with pymupdf.open(stream=svg.encode(), filetype="svg") as as_svg:
        data = as_svg.convert_to_pdf()
    with pymupdf.open(stream=data, filetype="pdf") as document:
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())
    return table, starts


def _isolated(table: primitives.Table) -> tuple[lines.TextLine, ...]:
    return lines.isolate(table.columns, lines.LineOptions()).lines


def test_qa_c_control_a_filled_identifier_is_one_line_from_its_first_character() -> None:
    table, (start,) = _outlined("-K12", 10, "helv")
    (line,) = _isolated(table)
    assert line.angle == 0 and line.box[0] == pytest.approx(start, abs=1.0)


def test_qa_c1_no_placement_of_a_filled_identifier_loses_its_first_letters() -> None:
    """``-M08`` in 10 pt Helvetica: at some sub-point positions the line starts at ``0``."""
    table, starts = _outlined("-M08", 10, "helv", places=24)
    found = _isolated(table)
    assert len(found) == len(starts)
    assert sorted(line.box[0] for line in found) == pytest.approx(sorted(starts), abs=1.5)


def test_qa_c2_the_equals_sign_stays_in_its_line() -> None:
    table, (start,) = _outlined("=B2", 12, "helv")
    found = _isolated(table)
    assert [line.angle for line in found] == [0]
    assert found[0].box[0] == pytest.approx(start, abs=1.5)


def test_qa_c3_a_terminal_number_after_a_colon_is_one_line() -> None:
    table, _starts = _outlined("-X12:3", 10, "cour")
    assert len(_isolated(table)) == 1


def test_qa_c4_a_line_inside_the_height_range_is_whole_or_absent() -> None:
    """16 pt Helvetica: the capitals are 11.6 pt high (range 5 to 16), ``W`` is 15 pt wide."""
    table, (start,) = _outlined("-W0815", 16, "helv")
    for line in _isolated(table):
        assert line.box[0] == pytest.approx(start, abs=1.5)


def _tall(page: Any, origin: tuple[float, float], text: str, height: float) -> int:
    """``text`` in single strokes ``height`` points high; the number of strokes drawn."""
    width, drawn = 0.65 * height, 0
    for number, char in enumerate(text):
        shape = page.new_shape()
        for stroke in _FONT[char]:
            points = [
                _at(origin, number * (width + height / 4) + u * width, v * height, 0)
                for u, v in stroke
            ]
            for a, b in pairwise(points):
                shape.draw_line(a, b)
                drawn += 1
        shape.finish(closePath=False, width=0.4)
        shape.commit()
    return drawn


def test_qa_c4_single_strokes_14_points_high_are_whole_or_absent() -> None:
    with pymupdf.open() as document:
        page = document.new_page(width=300, height=100)
        drawn = _tall(page, (40, 40), "K1-X2", 14)
        table, _member = primitives.build(document, page, primitives.ExtractBudget())
    for line in _isolated(table):
        assert len(line.prims) == drawn


# ------------------------------------------------------------------ live_ocr: the real engine
@pytest.mark.live_ocr
@_NEEDS_OCR
@pytest.mark.parametrize("text", ["X7", "E5"])
def test_qa_c5_live_downward_text_is_not_accepted_upside_down(tmp_path: Path, text: str) -> None:
    def draw(page: Any) -> None:
        _tall_down(page, (300, 100), text, 8)

    page = _live_read(tmp_path, draw)
    accepted = [line["text"] for line in page["lines"] if line["conf"] >= 0.8]
    assert accepted in ([], [text])


def _tall_down(page: Any, origin: tuple[float, float], text: str, height: float) -> None:
    """``_tall`` turned to read downwards."""
    width = 0.65 * height
    for number, char in enumerate(text):
        shape = page.new_shape()
        for stroke in _FONT[char]:
            points = [
                _at(origin, number * (width + 1.8) + u * width, v * height, 270) for u, v in stroke
            ]
            for a, b in pairwise(points):
                shape.draw_line(a, b)
        shape.finish(closePath=False, width=0.4)
        shape.commit()


# ------------------------------------------------------------------ QA round 2: QA-C-6, QA-C-7
def _filled(
    text: str, size: float, font: str, angle: int, cell_gap: float | None = None
) -> tuple[primitives.Table, set[int], set[int]]:
    """``text`` as filled outlines, alone or in a table cell of four separate stroked borders
    ``cell_gap`` points away: the table, the rows of the text and the rows of the borders."""
    with pymupdf.open() as source:
        page = source.new_page(width=300, height=300)
        x, y = (100.3, 100.1) if angle == 0 else (100.3, 220.1)
        page.insert_text((x, y), text, fontsize=size, fontname=font, rotate=angle)
        if cell_gap is not None:
            right = x + pymupdf.get_text_length(text, fontname=font, fontsize=size) + cell_gap
            left, top, bottom = x - cell_gap, y - 0.73 * size - cell_gap, y + cell_gap
            corners = [(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]
            for a, b in pairwise(corners):
                page.draw_line(a, b, width=0.5)
        svg = page.get_svg_image(text_as_path=True)
    with pymupdf.open(stream=svg.encode(), filetype="svg") as as_svg:
        data = as_svg.convert_to_pdf()
    with pymupdf.open(stream=data, filetype="pdf") as document:
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())
    kinds, flags = table.columns["kind"], table.columns["flags"]
    rows = {row for row in range(table.count) if kinds[row] != contract.KIND_CLOSED}
    inked = {row for row in rows if flags[row] & contract.FLAG_FILL}
    return table, inked, rows - inked


@pytest.mark.parametrize(
    ("text", "size", "font"),
    [
        ("W3-BN", 8, "cobo"),
        ("-QF12", 9, "cobo"),
        ("-W0408", 9, "tibo"),
        ("=F4+A2", 10, "tiro"),
        ("-M12:PE", 11, "cobo"),
    ],
)
def test_qa_c6_a_turned_filled_identifier_is_whole_or_not_accepted(
    text: str, size: float, font: str
) -> None:
    table, inked, _borders = _filled(text, size, font, 90)
    parts = [
        (line.angle, len(line.prims))
        for line in _isolated(table)
        if not line.doubtful and not inked <= set(line.prims)
    ]
    assert parts == []


def test_qa_c6_the_leading_dash_of_a_level_identifier_is_kept() -> None:
    table, inked, _borders = _filled("-F10", 8, "cobo", 0)
    assert all(line.doubtful or inked <= set(line.prims) for line in _isolated(table))


@pytest.mark.parametrize(
    ("text", "size", "gap"), [("-C47", 13, 1.2), ("-S1.4", 9, 2.0), ("24V", 13, 2.0)]
)
def test_qa_c7_the_borders_of_a_cell_stay_out_of_an_accepted_line(
    text: str, size: float, gap: float
) -> None:
    table, inked, borders = _filled(text, size, "helv", 0, cell_gap=gap)
    assert inked and borders
    assert [
        line.box for line in _isolated(table) if not line.doubtful and set(line.prims) & borders
    ] == []


# ------------------------------------------------- QA round 3: QA-C-9, QA-C-10 and QA-C-12
def _converted(draw: Any) -> primitives.Table:
    """What ``draw(page)`` draws, its text turned into filled outlines."""
    with pymupdf.open() as source:
        page = source.new_page(width=300, height=300)
        draw(page)
        svg = page.get_svg_image(text_as_path=True)
    with pymupdf.open(stream=svg.encode(), filetype="svg") as as_svg:
        data = as_svg.convert_to_pdf()
    with pymupdf.open(stream=data, filetype="pdf") as document:
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())
    return table


@pytest.mark.parametrize(
    ("first", "second", "size", "pad"),
    [("577", "+F97", 11, 1.2), ("-K577", "+F97", 16, 3.0)],
)
def test_qa_c9_identifiers_of_adjacent_cells_are_not_one_accepted_line(
    first: str, second: str, size: float, pad: float
) -> None:
    x, y = 40.3, 100.2
    a = pymupdf.get_text_length(first, fontname="helv", fontsize=size)
    b = pymupdf.get_text_length(second, fontname="helv", fontsize=size)
    border = x + a + pad

    def draw(page: Any) -> None:
        page.insert_text((x, y), first, fontsize=size, fontname="helv")
        page.insert_text((border + pad, y), second, fontsize=size, fontname="helv")
        top, bottom = y - 0.72 * size - pad, y + pad
        for level in (top, bottom):
            page.draw_line((x - pad, level), (border + pad + b + pad, level), width=0.5)
        for across in (x - pad, border, border + pad + b + pad):
            page.draw_line((across, top), (across, bottom), width=0.5)

    both = [
        line.box
        for line in _isolated(_converted(draw))
        if not line.doubtful and line.box[0] < border - 1 and line.box[2] > border + 1
    ]
    assert both == []


@pytest.mark.parametrize("filled", [False, True], ids=["terminal circle", "junction dot"])
def test_qa_c10_a_terminal_or_a_dot_after_a_label_stays_out(filled: bool) -> None:
    x, y, size, gap, radius = 40.3, 100.2, 10, 3.0, 2.0
    end = x + pymupdf.get_text_length("R13", fontname="helv", fontsize=size)

    def draw(page: Any) -> None:
        page.insert_text((x, y), "R13", fontsize=size, fontname="helv")
        centre = (end + gap + radius, y - 0.36 * size)
        page.draw_circle(
            centre, radius, width=0.5, fill=(0, 0, 0) if filled else None, color=(0, 0, 0)
        )
        page.draw_line((centre[0] + radius, centre[1]), (centre[0] + 30, centre[1]), width=0.5)

    padded = [
        line.box
        for line in _isolated(_converted(draw))
        if not line.doubtful and line.box[2] > end + gap / 2
    ]
    assert padded == []


def test_qa_c12_a_filled_and_stroked_letter_keeps_its_counter() -> None:
    with pymupdf.open() as source:
        page = source.new_page(width=300, height=300)
        page.insert_text((60.3, 100.2), "Q8254", fontsize=16, fontname="helv")
        svg = page.get_svg_image(text_as_path=True)
    with pymupdf.open(stream=svg.encode(), filetype="svg") as as_svg:
        data = as_svg.convert_to_pdf()
    with pymupdf.open(stream=data, filetype="pdf") as document:
        glyphs = document[0].get_drawings()
    with pymupdf.open() as document:
        page = document.new_page(width=300, height=300)
        for glyph in glyphs:  # one path per character, each filled and stroked
            shape = page.new_shape()
            for item in glyph["items"]:
                if item[0] == "l":
                    shape.draw_line(item[1], item[2])
                elif item[0] == "c":
                    shape.draw_bezier(*item[1:5])
                elif item[0] == "re":
                    shape.draw_rect(item[1])
                else:
                    shape.draw_quad(item[1])
            shape.finish(
                fill=(0, 0, 0),
                color=(0, 0, 0),
                width=0.08,
                even_odd=glyph.get("even_odd", False),
                closePath=False,
            )
            shape.commit()
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())
    rows = {row for row in range(table.count) if table.columns["kind"][row] != contract.KIND_CLOSED}
    assert all(line.doubtful or rows <= set(line.prims) for line in _isolated(table))


# --------------------------------------------------------- QA round 4: QA-C-13 and CR-C-20
def _rounded_bar(shape: Any, x: float, top: float, bottom: float, width: float) -> None:
    """The outline of an upright bar with rounded corners, as the stem of a font like Calibri."""
    r = 0.4
    right = x + width
    shape.draw_line((x, bottom - r), (x, top + r))
    shape.draw_bezier((x, top + r), (x, top + 0.18), (x + 0.18, top), (x + r, top))
    shape.draw_line((x + r, top), (right, top))
    shape.draw_line((right, top), (right, bottom))
    shape.draw_line((right, bottom), (x + r, bottom))
    shape.draw_bezier((x + r, bottom), (x + 0.18, bottom), (x, bottom - 0.18), (x, bottom - r))


@pytest.mark.xfail(
    strict=True,
    reason="QA-C-13: the outline of a rounded stem in filled and stroked text cuts the line",
)
def test_qa_c13_filled_and_stroked_text_is_not_cut_at_a_rounded_stem() -> None:
    def word(page: Any, *, skip_arm: bool, **style: Any) -> None:
        shape = page.new_shape()
        # an "A", then a "K": its rounded stem and one arm
        for a, b in pairwise([(100, 100), (102.5, 93), (105, 100), (103.5, 100), (101.5, 100)]):
            shape.draw_line(a, b)
        shape.draw_line((101.5, 100), (100, 100))
        _rounded_bar(shape, 106.5, 93, 100, 1.0)
        arm = [(107.5, 96.5), (111, 93), (112, 93), (108.3, 96.5), (112, 100), (111, 100)]
        for a, b in list(pairwise([*arm, arm[0]]))[: -1 if skip_arm else None]:
            shape.draw_line(a, b)
        shape.finish(width=0.08, closePath=False, **style)
        shape.commit()

    with pymupdf.open() as document:
        page = document.new_page(width=300, height=300)
        word(page, skip_arm=False, color=None, fill=(0, 0, 0))
        # the stroked copy: one segment fewer, so it stays a row of its own
        word(page, skip_arm=True, color=(0, 0, 0), fill=None)
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())

    filled = [line for line in _isolated(table) if not line.doubtful]
    assert all(line.box[0] < 101 and line.box[2] > 111 for line in filled)


def test_qa_c13_the_same_word_filled_only_is_one_line() -> None:
    with pymupdf.open() as document:
        page = document.new_page(width=300, height=300)
        shape = page.new_shape()
        for a, b in pairwise([(100, 100), (102.5, 93), (105, 100), (100, 100)]):
            shape.draw_line(a, b)
        _rounded_bar(shape, 106.5, 93, 100, 1.0)
        shape.finish(width=0.08, closePath=False, color=None, fill=(0, 0, 0))
        shape.commit()
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())

    (line,) = _isolated(table)
    assert not line.doubtful and line.box[0] < 101 and line.box[2] > 107


# own single-stroke "I" and "n", in a unit box, y downwards
_I_AND_N = {
    "I": [[(0.5, 0.0), (0.5, 1.0)]],
    "n": [
        [(0.0, 0.3), (0.0, 1.0)],
        [(0.0, 0.5), (0.35, 0.3), (0.75, 0.3), (1.0, 0.5), (1.0, 1.0)],
    ],
}


@pytest.mark.xfail(
    strict=True, reason="CR-C-20 (remainder): a wide vertical 'In' is accepted without its 'I'"
)
def test_cr_c_20_a_wide_vertical_in_keeps_its_first_stroke() -> None:
    height, wide, space = 6.0, 1.5, 0.18
    with pymupdf.open() as document:
        page = document.new_page(width=300, height=300)
        along = 0.0
        for letter in "In":
            strokes = _I_AND_N[letter]
            left = min(a for stroke in strokes for a, _b in stroke)
            span = max(a for stroke in strokes for a, _b in stroke) - left
            width = 0.62 * height * wide
            for stroke in strokes:
                points = [
                    (100.3 + b * height - height, 200.2 - (along + (a - left) * width))
                    for a, b in stroke
                ]
                for first, second in pairwise(points):
                    page.draw_line(first, second, width=0.35)
            along += span * width + space * height
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())

    rows = {row for row in range(table.count) if table.columns["kind"][row] != contract.KIND_CLOSED}
    assert all(line.doubtful or rows <= set(line.prims) for line in _isolated(table))
