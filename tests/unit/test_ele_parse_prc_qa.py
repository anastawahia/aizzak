"""INC-2 ``PR-C`` QA (``inc-2/pr-c/test-plan.md``). Synthetic pages only.

Two kinds of test:

* AC-C-6: without ``recognize`` the page is shaped as 2.2.0 shaped it, over every kind of
  primitive (nothing else failed when a key was added or a primitive was marked as text).
* QA-C-1 to QA-C-5: text that comes out wrong. Each is a strict ``xfail`` with its bug id: it
  turns red the day the fault is fixed, and the marker goes. The first four need no model.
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


def _bug(number: int, why: str) -> pytest.MarkDecorator:
    return pytest.mark.xfail(strict=True, reason=f"QA-C-{number}: {why}")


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


@_bug(1, "the inner contour of a filled 0 takes the link of the letter before it")
def test_qa_c1_no_placement_of_a_filled_identifier_loses_its_first_letters() -> None:
    """``-M08`` in 10 pt Helvetica: at some sub-point positions the line starts at ``0``."""
    table, starts = _outlined("-M08", 10, "helv", places=24)
    found = _isolated(table)
    assert len(found) == len(starts)
    assert sorted(line.box[0] for line in found) == pytest.approx(sorted(starts), abs=1.5)


@_bug(2, "the two bars of = become a vertical line of their own and leave the identifier")
def test_qa_c2_the_equals_sign_stays_in_its_line() -> None:
    table, (start,) = _outlined("=B2", 12, "helv")
    found = _isolated(table)
    assert [line.angle for line in found] == [0]
    assert found[0].box[0] == pytest.approx(start, abs=1.5)


@_bug(3, "one character after a colon or a dot is left out of the line before it")
def test_qa_c3_a_terminal_number_after_a_colon_is_one_line() -> None:
    table, _starts = _outlined("-X12:3", 10, "cour")
    assert len(_isolated(table)) == 1


@_bug(4, "a glyph wider than glyph_max_pt is dropped and the rest is reported as the line")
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


@_bug(4, "a stroke longer than max_stroke_pt (12) is dropped from a line 14 pt high")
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
@_bug(5, "text that reads downwards is accepted upside down, read upwards")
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
