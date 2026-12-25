"""INC-2 ``PR-C`` rework round 1 (``inc-2/pr-c/design.md`` 3.11): the causes behind QA-C-1 to
QA-C-5, over a small deterministic part of the sweep that found them. Synthetic pages only, and
no model: isolation alone says which primitives a line holds, so a line that holds a part of an
identifier and is not ``doubtful`` is text that would be accepted wrong.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import lines, primitives

from tests.unit.test_ele_parse_lines import _FONT, _at
from tests.unit.test_ele_parse_recognize import _engine, _page, _pdf, _request, _says

_IDS: Final = (
    "-W0815", "-M08", "=B2", "=A1+K5", "-X12:3", "-X1.14", "K1.2", "-Q0.1", "K1-X2", "+H1/4.2",
)  # fmt: skip
_PLACES: Final = 4
_PITCH: Final = (130, 40)

# what the small font of ``test_ele_parse_lines`` does not have
_MORE: Final[dict[str, list[list[tuple[float, float]]]]] = {
    "M": [[(0, 1), (0, 0), (0.5, 0.6), (1, 0), (1, 1)]],
    "Q": [[(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)], [(0.6, 0.6), (1, 1)]],
    "W": [[(0, 0), (0.25, 1), (0.5, 0.3), (0.75, 1), (1, 0)]],
    "B": [[(0, 0), (0, 1), (0.8, 1), (1, 0.75), (0.8, 0.5), (0, 0.5)], [(0, 0), (1, 0.25)]],
    "0": [
        [(0.2, 0), (0.8, 0), (1, 0.2), (1, 0.8), (0.8, 1)],
        [(0.8, 1), (0.2, 1), (0, 0.8), (0, 0.2), (0.2, 0)],
    ],
    "6": [[(1, 0), (0, 0.5), (0, 1), (1, 1), (1, 0.55), (0, 0.55)]],
    "8": [[(0.2, 0), (0.8, 0), (0.2, 1), (0.8, 1), (0.2, 0)]],
    ".": [[(0.45, 0.93), (0.55, 1)]],
    ":": [[(0.45, 0.3), (0.55, 0.37)], [(0.45, 0.93), (0.55, 1)]],
    "/": [[(0.1, 1), (0.9, 0)]],
}  # fmt: skip
_GLYPHS: Final = {**_FONT, **_MORE}


def _strokes(page: Any, x: float, base: float, text: str, size: float, angle: int) -> None:
    """``text`` in single strokes of one path per character, baseline at ``base``."""
    height = 0.72 * size
    width = 0.65 * height
    for number, char in enumerate(text):
        shape = page.new_shape()
        for stroke in _GLYPHS[char]:
            points = [
                _at(
                    (x, base), number * (width + height / 4) + u * width, v * height - height, angle
                )
                for u, v in stroke
            ]
            for a, b in pairwise(points):
                shape.draw_line(a, b)
        shape.finish(closePath=False, width=0.4)
        shape.commit()


def _sweep(text: str, size: float, font: str, angle: int) -> list[str]:
    """``text`` at ``_PLACES`` positions that differ by fractions of a point; the faults."""
    wide, high = _PITCH[0] * _PLACES + 60, 90
    turned = angle == 90
    origins: list[tuple[float, float]] = []
    with pymupdf.open() as source:
        page = source.new_page(width=high if turned else wide, height=wide if turned else high)
        for j in range(_PLACES):
            along, across = 30 + _PITCH[0] * j + 0.137 * j, 50 + 0.071 * j
            x, y = (across, wide - along) if turned else (along, across)
            origins.append((x, y))
            if font == "single":
                _strokes(page, x, y, text, size, angle)
            else:
                page.insert_text((x, y), text, fontsize=size, fontname=font, rotate=angle)
        data = source.tobytes()
        svg = page.get_svg_image(text_as_path=True) if font != "single" else ""
    if svg:  # text drawn as filled outlines: no text operator is left
        with pymupdf.open(stream=svg.encode(), filetype="svg") as as_svg:
            data = as_svg.convert_to_pdf()
    with pymupdf.open(stream=data, filetype="pdf") as document:
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())
    c = table.columns
    own: list[set[int]] = [set() for _ in range(_PLACES)]
    for row in range(table.count):
        if c["kind"][row] == 5:  # a closed marker draws nothing
            continue
        x, y = (c["x0"][row] + c["x1"][row]) / 200, (c["y0"][row] + c["y1"][row]) / 200
        along = wide - y if turned else x
        own[int((along - 20) // _PITCH[0])].add(row)
    found = lines.isolate(c, lines.LineOptions()).lines
    faults = []
    for j, rows in enumerate(own):
        hit = [line for line in found if rows & set(line.prims)]
        whole = len(hit) == 1 and rows <= set(hit[0].prims) and hit[0].angle == angle
        if not whole or hit[0].doubtful:
            faults.append(
                f"{text} {font} {size} at {angle}, place {j}: "
                f"{[(line.angle, len(rows & set(line.prims)), len(rows)) for line in hit]}"
            )
    return faults


@pytest.mark.parametrize(
    ("font", "size"),
    [
        ("helv", 10),
        ("helv", 16),
        ("hebo", 11),
        ("tiro", 9),
        ("tiro", 12),
        ("cour", 10),
        ("cour", 14),
        ("single", 9),
        ("single", 16),
    ],
)
@pytest.mark.parametrize("angle", [0, 90])
def test_every_identifier_is_one_whole_line_wherever_it_stands(
    font: str, size: float, angle: int
) -> None:
    assert [fault for text in _IDS for fault in _sweep(text, size, font, angle)] == []


def _found(draw: Any) -> tuple[lines.Isolation, primitives.Table]:
    with pymupdf.open() as document:
        page = document.new_page(width=300, height=200)
        draw(page)
        table, _member = primitives.build(document, page, primitives.ExtractBudget())
    return lines.isolate(table.columns, lines.LineOptions()), table


@pytest.mark.parametrize("size", [22, 28, 36])
def test_a_lone_dash_or_bar_of_a_large_text_is_no_turned_line(size: float) -> None:
    """Above the range the letters are no line; the bars beside them must not be read as ``I``."""
    for text in ("-W0815", "=W3"):

        def draw(page: Any, text: str = text) -> None:
            _strokes(page, 40, 100, text, size, 0)

        found, _table = _found(draw)
        assert [line for line in found.lines if line.angle == 90 and not line.doubtful] == []


def test_a_character_left_beside_a_line_makes_it_doubtful_and_is_declared() -> None:
    """A letter too high for the range right after a line: the line may be incomplete."""

    def draw(page: Any) -> None:
        _strokes(page, 40, 100, "K12", 12, 0)
        page.draw_polyline([(63, 82), (67, 100), (70, 90), (73, 100), (77, 82)], width=0.4)

    found, _table = _found(draw)
    (line,) = found.lines
    assert line.doubtful
    assert any(region.box[0] == pytest.approx(63, abs=0.1) for region in found.uncovered)


@pytest.mark.parametrize(
    "drawing", ["long wire", "bubble", "table border", "stroked symbol", "stub below"]
)
def test_a_drawing_that_is_no_letter_leaves_the_line_accepted(drawing: str) -> None:
    def draw(page: Any) -> None:
        _strokes(page, 40, 100, "K12", 12, 0)
        if drawing == "long wire":
            page.draw_line((61, 96), (200, 96))
        elif drawing == "bubble":
            page.draw_circle((68, 96), 6)
        elif drawing == "table border":
            for x in (38, 61):
                page.draw_line((x, 40), (x, 160))
        elif drawing == "stroked symbol":  # a resistor: 21 by 8 points
            # 1.8 pt clear of the label: from 61 pt it reached into the "2", which was then
            # lost to it while the "K1" left over was accepted
            page.draw_polyline([(63 + 3 * i, 100 if i % 2 else 92) for i in range(8)])
        else:
            page.draw_line((50, 103), (50, 113))

    found, _table = _found(draw)
    assert [(line.angle, line.doubtful) for line in found.lines][:1] == [(0, False)]


def test_a_doubtful_line_is_read_and_not_accepted(tmp_path: Path) -> None:
    def draw(page: Any) -> None:
        _strokes(page, 40, 100, "K12", 12, 0)
        page.draw_polyline([(63, 82), (67, 100), (70, 90), (73, 100), (77, 82)], width=0.4)

    engine, _session = _engine(_says("K12"))
    page, _bundle = _page(_request(_pdf(tmp_path, draw)), engine)
    (line,) = page["lines"]
    assert (line["text"], line["conf"], line["doubtful"]) == ("K12", 0.79, True)
    assert any(entry["why"] == "no_line" for entry in page["uncovered"])


@pytest.mark.parametrize(
    ("up", "down", "kept", "conf"),
    [
        (("LX", 0.99), ("X7", 0.99), "LX", 0.79),  # two texts, both sure: neither is accepted
        (("LX", 0.95), ("X7", 0.99), "X7", 0.79),
        (("LX", 0.70), ("X7", 0.99), "X7", 0.99),  # far behind: no claim
        (("53", 0.99), ("E5", 0.78), "53", 0.79),  # stroked text, close: not accepted
        (("X7", 0.99), ("X7", 0.90), "X7", 0.99),  # the same text either way
    ],
)
def test_two_sure_readings_of_a_vertical_line_that_differ_are_not_accepted(
    tmp_path: Path, up: tuple[str, float], down: tuple[str, float], kept: str, conf: float
) -> None:
    pdf = _pdf(tmp_path, lambda page: _strokes(page, 200, 300, "K12", 12, 90))
    engine, _session = _engine(lambda n: _says(*(up if n == 0 else down))(n))
    page, _bundle = _page(_request(pdf), engine)
    (line,) = page["lines"]
    assert (line["text"], line["conf"], line["doubtful"]) == (kept, conf, conf == 0.79)


def test_a_close_second_reading_does_not_doubt_filled_text(tmp_path: Path) -> None:
    """Outline fonts read upside down score low enough for the accept threshold alone."""

    def draw(page: Any) -> None:
        for y in range(0, 60, 8):  # seven filled bars of a turned "text"
            page.draw_rect((200, 200 + y, 209, 203 + y), color=None, fill=(0, 0, 0))

    engine, _session = _engine(lambda n: _says(*(("53", 0.99) if n == 0 else ("E5", 0.78)))(n))
    page, _bundle = _page(_request(_pdf(tmp_path, draw)), engine)
    assert [(line["text"], line["conf"]) for line in page["lines"]] == [("53", 0.99)]
    assert page["lines"][0]["doubtful"] is False


def test_a_native_text_line_has_no_doubtful_key(tmp_path: Path) -> None:
    def draw(page: Any) -> None:
        page.insert_text((300, 100), "TERMINAL -X1", fontsize=10)
        _strokes(page, 40, 100, "K12", 12, 0)

    engine, _session = _engine(_says("K12"))
    page, _bundle = _page(_request(_pdf(tmp_path, draw)), engine)
    said = {line["method"]: line.get("doubtful", "no key") for line in page["lines"]}
    assert said == {"isolated_line": False, "vector_text": "no key"}
