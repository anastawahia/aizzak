"""Round 4 of PR-C: the five findings of design 3.14.

The pages here add to the random pages of the third round what they did not draw: single-stroke
``I`` and ``l``, lowercase letters, letters from 0.65 to 1.2 of their height in width, two cells
side by side, a terminal circle or a junction dot at the end of a label, and filled-and-stroked
``Q`` (the last in the tests of QA).
"""

from __future__ import annotations

import random
from itertools import pairwise
from typing import Any, Final

import numpy as np
import pymupdf
import pytest
from services.ele_parse import lines, primitives, scan

from tests.unit.test_ele_parse_prc_rework import _found

_Strokes = list[list[tuple[float, float]]]
_XH: Final = 0.28  # the top of a lowercase letter, of the height of a capital
_GLYPHS: Final[dict[str, _Strokes]] = {
    "K": [[(0, 0), (0, 1)], [(1, 0), (0, 0.6)], [(0.3, 0.45), (1, 1)]],
    "I": [[(0.5, 0), (0.5, 1)]],
    "1": [[(0.1, 0.2), (0.5, 0), (0.5, 1)], [(0.1, 1), (0.9, 1)]],
    "2": [[(0, 0.2), (0.3, 0), (0.8, 0), (1, 0.3), (0, 1), (1, 1)]],
    "-": [[(0.1, 0.55), (0.8, 0.55)]],
    "c": [[(0.9, _XH), (0.2, _XH), (0, 0.5), (0, 0.8), (0.2, 1), (0.9, 1)]],
    "s": [[(0.9, _XH), (0, _XH), (0, 0.64), (0.9, 0.64), (0.9, 1), (0, 1)]],
    "n": [[(0, _XH), (0, 1)], [(0, 0.45), (0.3, _XH), (0.8, _XH), (1, 0.45), (1, 1)]],
}
_Point = tuple[float, float]


def _singles(
    page: Any, x: float, base: float, text: str, height: float, wide: float
) -> tuple[float, int]:
    """``text`` in single strokes, each character advanced by its own width. Returns where it
    ends and how many strokes it has."""
    width = 0.65 * height * wide
    drawn = 0
    for char in text:
        strokes = _GLYPHS[char]
        left = min(u for stroke in strokes for u, _v in stroke)
        right = max(u for stroke in strokes for u, _v in stroke)
        shape = page.new_shape()
        for stroke in strokes:
            points = [(x + (u - left) * width, base + (v - 1) * height) for u, v in stroke]
            for a, b in pairwise(points):
                shape.draw_line(a, b)
                drawn += 1
        shape.finish(closePath=False, width=0.4)
        shape.commit()
        x += (right - left) * width + height / 4
    return x - height / 4, drawn


def _accepted(found: lines.Isolation) -> list[set[int]]:
    return [set(line.prims) for line in found.lines if not line.doubtful]


@pytest.mark.parametrize(
    ("text", "wide", "size"),
    [("-K12", 1.5, 10), ("Ics", 1.0, 12), ("In", 1.0, 12)],
)
@pytest.mark.parametrize("angle", [0, 90])
def test_cr_c_20_a_character_of_one_stroke_is_not_dropped_in_silence(
    text: str, wide: float, size: float, angle: int
) -> None:
    def draw(page: Any) -> None:
        page.set_rotation(0)
        _singles(page, 100, 100, text, 0.72 * size, wide)

    with pymupdf.open() as document:
        page = document.new_page(width=300, height=200)
        draw(page)
        if angle:  # the same strokes, turned with their page
            with pymupdf.open() as turned:
                other = turned.new_page(width=200, height=300)
                other.show_pdf_page(other.rect, document, 0, rotate=angle)
                table, _member = primitives.build(turned, other, primitives.ExtractBudget())
        else:
            table, _member = primitives.build(document, page, primitives.ExtractBudget())
    rows = set(range(table.count))
    found = lines.isolate(table.columns, lines.LineOptions())
    assert all(rows <= part for part in _accepted(found))


def test_cr_c_21_isolation_drops_a_turned_glyph_beside_a_letter_of_its_height() -> None:
    def draw(page: Any) -> None:
        for x, width in ((100.0, 3.5), (105.5, 5.2)):
            shape = page.new_shape()
            corners = [(x, 100.0), (x, 95.4), (x + width, 100.0), (x + width, 95.4)]
            for a, b in pairwise(corners):
                shape.draw_line(a, b)
            shape.finish(closePath=False, width=0.4)
            shape.commit()

    found, _table = _found(draw)
    assert found.lines == ()


@pytest.mark.parametrize(("over", "accepted"), [(0.0, 0), (6.0, 2)], ids=["as I", "past both"])
def test_two_labels_with_a_bar_between_them_are_never_one_accepted_line(
    over: float, accepted: int
) -> None:
    height = 7.2
    members: list[range] = []

    def draw(page: Any) -> None:
        end, first = _singles(page, 40, 100, "K1", height, 1.0)
        bar = end + 2.0
        page.draw_line((bar, 100 + over), (bar, 100 - height - over), width=0.4)
        _end, second = _singles(page, bar + 2.0, 100, "K2", height, 1.0)
        members[:] = [range(first), range(first + 1, first + 1 + second)]

    found, _table = _found(draw)
    taken = _accepted(found)
    assert not any(part & set(members[0]) and part & set(members[1]) for part in taken)
    assert len(taken) == accepted


def _outlined(draw: Any) -> primitives.Table:
    """What ``draw(page)`` draws, its text turned into filled outlines."""
    with pymupdf.open() as source:
        page = source.new_page(width=300, height=200)
        draw(page)
        svg = page.get_svg_image(text_as_path=True)
    with pymupdf.open(stream=svg.encode(), filetype="svg") as as_svg:
        data = as_svg.convert_to_pdf()
    with pymupdf.open(stream=data, filetype="pdf") as document:
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())
    return table


def _isolated(table: primitives.Table) -> tuple[lines.TextLine, ...]:
    return lines.isolate(table.columns, lines.LineOptions()).lines


@pytest.mark.parametrize("font", ["helv", "tiro", "cour"])
@pytest.mark.parametrize("text", ["R10", "=Q0", "-X20", "0V", "+A10", "KO"])
def test_an_identifier_that_ends_in_a_nought_or_an_o_stays_accepted(text: str, font: str) -> None:
    end = 40 + pymupdf.get_text_length(text, font, 10)
    table = _outlined(lambda page: page.insert_text((40, 100), text, fontsize=10, fontname=font))
    taken = [line for line in _isolated(table) if not line.doubtful]
    assert len(taken) == 1
    assert taken[0].box[2] > end - 3


@pytest.mark.parametrize("lead", [3.0, 5.0, 9.0, 30.0])
def test_a_circle_with_a_short_wire_after_a_label_stays_out(lead: float) -> None:
    end = 40 + pymupdf.get_text_length("R13", "helv", 10)
    centre = (end + 5.0, 96.4)

    def draw(page: Any) -> None:
        page.insert_text((40, 100), "R13", fontsize=10, fontname="helv")
        page.draw_circle(centre, 2.0, width=0.5)
        page.draw_line((centre[0] + 2, centre[1]), (centre[0] + 2 + lead, centre[1]), width=0.5)

    past = [
        line.box
        for line in _isolated(_outlined(draw))
        if not line.doubtful and line.box[2] > end + 1.5
    ]
    assert past == []


@pytest.mark.parametrize("seed", range(40))
def test_no_random_pair_of_cells_or_mark_gives_more_than_one_label(seed: int) -> None:
    r = random.Random(seed)
    font = r.choice(("helv", "hebo", "tiro", "cour"))
    size = r.choice((8, 9, 10, 11, 12, 14, 16))
    pad = r.uniform(1.2, 4.0)
    texts = [
        r.choice(("", "-", "=", "+")) + r.choice("KQRXI") + str(r.randrange(10, 1000))
        for _ in range(2)
    ]
    context = r.choice(("cells", "circle", "dot"))
    first_end = 40 + pymupdf.get_text_length(texts[0], font, size)
    border = first_end + pad

    def draw(page: Any) -> None:
        page.insert_text((40, 100), texts[0], fontsize=size, fontname=font)
        if context == "cells":
            page.insert_text((border + pad, 100), texts[1], fontsize=size, fontname=font)
            right = border + 2 * pad + pymupdf.get_text_length(texts[1], font, size)
            top, bottom = 100 - 0.72 * size - pad, 100 + pad
            for level in (top, bottom):
                page.draw_line((40 - pad, level), (right, level), width=0.5)
            for across in (40 - pad, border, right):
                page.draw_line((across, top), (across, bottom), width=0.5)
            return
        radius = r.uniform(1.2, 2.5)
        centre = (first_end + pad + radius, 100 - 0.36 * size)
        page.draw_circle(
            centre,
            radius,
            width=0.5,
            fill=(0, 0, 0) if context == "dot" else None,
            color=(0, 0, 0),
        )
        page.draw_line((centre[0] + radius, centre[1]), (centre[0] + 30, centre[1]), width=0.5)

    reach = border if context == "cells" else first_end + pad / 2
    for line in _isolated(_outlined(draw)):
        if not line.doubtful and line.box[0] < reach - 1:
            assert line.box[2] <= reach + 0.5


def test_a_ring_with_too_many_paths_to_compare_leaves_its_line_in_doubt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def draw(page: Any) -> None:
        end, _drawn = _singles(page, 40, 100, "K1", 7.2, 1.0)
        # a last 1 of two paths: its stem and flag, and its foot alone
        page.draw_polyline([(end + 2, 94.2), (end + 4, 92.8), (end + 4, 100)], width=0.4)
        page.draw_line((end + 2, 100), (end + 6, 100), width=0.4)

    before, _table = _found(draw)
    monkeypatch.setattr(lines, "_MOST_RINGED", 0)
    after, _table = _found(draw)
    assert any(not line.doubtful for line in before.lines)
    assert all(line.doubtful for line in after.lines)


def test_nested_boxes_of_one_text_are_not_all_compared(monkeypatch: pytest.MonkeyPatch) -> None:
    count = 400
    found = [
        (
            np.array(
                [
                    [i * 0.01, i * 0.01],
                    [500 - i * 0.01, i * 0.01],
                    [500 - i * 0.01, 100 - i * 0.01],
                    [i * 0.01, 100 - i * 0.01],
                ]
            ),
            "K1",
            0.9,
        )
        for i in range(count)
    ]
    real = scan.overlap
    calls = [0]

    def counted(a: np.ndarray, b: np.ndarray) -> float:
        calls[0] += 1
        return real(a, b)

    monkeypatch.setattr(scan, "overlap", counted)
    assert len(scan.unique(found)) == 1
    assert calls[0] <= count * (scan._MOST_HOLDERS + 2)


def test_only_the_circles_near_an_end_of_a_long_row_are_judged() -> None:
    count, strokes = 100, 8
    numbers = np.repeat(np.arange(count), strokes)
    boxes = (
        np.array([[10.0 * i, 0.0] for i in range(count)]),
        np.array([[10.0 * i + 8, 8.0] for i in range(count)]),
    )
    low, high = boxes[0][numbers], boxes[1][numbers]
    line = lines.TextLine(0, (0, 0, 998, 8), 8.0, tuple(range(len(numbers))), ((0, 0, 998, 8),))
    judged = lines._at_an_end(line, numbers, np.ones(count, dtype=bool), boxes, low, high)
    assert {0, count - 1} <= set(judged)
    assert len(judged) <= 2 * (1 + lines._MOST_STUBS // strokes + 1)
