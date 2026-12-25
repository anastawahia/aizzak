"""Round 3 of PR-C: the general rules of the isolation (design 3.13).

The first test is a small fixed part of the generator of random pages that the rework was judged
by: identifiers from a grammar, every base font and a single-stroke one, 8 to 16 points, three
angles, free or in a cell, a symbol, on a background or beside other drawings. Its rule is the
closing criterion: no accepted line holds less or more than one whole identifier at its angle.
"""

from __future__ import annotations

import gc
import math
import random
from itertools import pairwise
from typing import Any, Final

import numpy as np
import pymupdf
import pytest
from services.ele_parse import lines, primitives

from tests.unit.test_ele_parse_prc_rework import _found, _strokes

# ------------------------------------------------------------------------------- the random pages
_ALL: Final[dict[str, list[list[tuple[float, float]]]]] = {
 "A": [[(0,1),(.5,0),(1,1)],[(.2,.6),(.8,.6)]],
 "B": [[(0,0),(0,1),(.8,1),(1,.75),(.8,.5),(0,.5)],[(0,0),(.8,0),(1,.25),(.8,.5)]],
 "E": [[(1,0),(0,0),(0,1),(1,1)],[(0,.5),(.8,.5)]],
 "F": [[(1,0),(0,0),(0,1)],[(0,.5),(.8,.5)]],
 "H": [[(0,0),(0,1)],[(1,0),(1,1)],[(0,.5),(1,.5)]],
 "I": [[(.5,0),(.5,1)],[(.2,0),(.8,0)],[(.2,1),(.8,1)]],
 "K": [[(0,0),(0,1)],[(1,0),(0,.6)],[(.3,.45),(1,1)]],
 "L": [[(0,0),(0,1),(1,1)]],
 "M": [[(0,1),(0,0),(.5,.6),(1,0),(1,1)]],
 "N": [[(0,1),(0,0),(1,1),(1,0)]],
 "Q": [[(0,0),(1,0),(1,1),(0,1),(0,0)],[(.6,.6),(1,1)]],
 "S": [[(1,0),(0,0),(0,.5),(1,.5),(1,1),(0,1)]],
 "T": [[(0,0),(1,0)],[(.5,0),(.5,1)]],
 "W": [[(0,0),(.25,1),(.5,.3),(.75,1),(1,0)]],
 "X": [[(0,0),(1,1)],[(1,0),(0,1)]],
 "0": [[(.2,0),(.8,0),(1,.2),(1,.8),(.8,1),(.2,1),(0,.8),(0,.2),(.2,0)]],
 "1": [[(.1,.2),(.5,0),(.5,1)],[(.1,1),(.9,1)]],
 "2": [[(0,.2),(.3,0),(.8,0),(1,.3),(0,1),(1,1)]],
 "3": [[(0,0),(1,0),(.4,.45),(1,.7),(.6,1),(0,.9)]],
 "4": [[(.7,1),(.7,0),(0,.7),(1,.7)]],
 "5": [[(1,0),(0,0),(0,.45),(1,.6),(.7,1),(0,.9)]],
 "6": [[(1,0),(0,.5),(0,1),(1,1),(1,.55),(0,.55)]],
 "7": [[(0,0),(1,0),(.3,1)]],
 "8": [[(.2,0),(.8,0),(1,.25),(.8,.5),(.2,.5),(0,.25),(.2,0)],
       [(.2,.5),(0,.75),(.2,1),(.8,1),(1,.75),(.8,.5)]],
 "9": [[(1,.45),(0,.45),(0,0),(1,0),(1,.5),(0,1)]],
 "-": [[(.1,.55),(.8,.55)]],
 "+": [[(.1,.55),(.9,.55)],[(.5,.3),(.5,.8)]],
 "=": [[(0,.4),(.9,.4)],[(0,.65),(.9,.65)]],
 ".": [[(.45,.93),(.55,1)]],
 ":": [[(.45,.3),(.55,.37)],[(.45,.93),(.55,1)]],
 "/": [[(.1,1),(.9,0)]],
}  # fmt: skip
_FONTS: Final = ("helv", "hebo", "tiro", "tibo", "cour", "cobo", "single")
_CAPS: Final = {"helv": 0.72, "hebo": 0.72, "tiro": 0.66, "tibo": 0.68, "cour": 0.57, "cobo": 0.59}
_CONTEXTS: Final = (
    "free", "cell4", "rect", "triangle", "hexagon", "oval", "circle", "fill", "fillbox",
    "contacts", "wire_level", "wire_vertical", "text_beside", "text_over",
)  # fmt: skip
_Point = tuple[float, float]


def _written(page: Any, origin: _Point, text: str, size: float, angle: int) -> None:
    """``_strokes`` of the rework tests, with every character the grammar uses."""
    height = 0.72 * size
    width = 0.65 * height
    at = _frame(origin, angle)
    for number, char in enumerate(text):
        shape = page.new_shape()
        for stroke in _ALL[char]:
            points = [
                at(number * (width + height / 4) + u * width, v * height - height)
                for u, v in stroke
            ]
            for a, b in pairwise(points):
                shape.draw_line(a, b)
        shape.finish(closePath=False, width=0.4)
        shape.commit()


def _identifier(r: random.Random) -> str:
    def part() -> str:
        letters = "".join(r.choice("WMHKXQFEILTABNS") for _ in range(r.choice((0, 1, 1, 1, 2, 2))))
        return letters + "".join(
            r.choice("0123456789") for _ in range(r.choice((1, 1, 2, 2, 3, 4)))
        )

    text = r.choice(("", "", "-", "-", "=", "+", ":")) + part()
    if r.random() < 0.45:
        text += r.choice("../:-+=") + (part() if r.random() < 0.6 else r.choice("0123456789"))
    return text


def _size_of(text: str, font: str, size: float) -> tuple[float, float]:
    """``(length, cap height)`` in points."""
    if font == "single":
        height = 0.72 * size
        return len(text) * (0.65 * height + height / 4) - height / 4, height
    return pymupdf.get_text_length(text, font, size), _CAPS[font] * size


def _frame(origin: _Point, angle: int) -> Any:
    """The page point of ``(u along, v down)`` of a text whose baseline starts at ``origin``."""
    x, y = origin
    turns = {0: (1, 0, 0, 1), 90: (0, 1, -1, 0), 270: (0, -1, 1, 0)}[angle]
    return lambda u, v: (x + turns[0] * u + turns[1] * v, y + turns[2] * u + turns[3] * v)


def _render(items: list[tuple[_Point, str, int]], font: str, size: float, width: float) -> bytes:
    with pymupdf.open() as source:
        page = source.new_page(width=500, height=500)
        for origin, text, angle in items:
            if font == "single":
                _written(page, origin, text, size, angle)
            else:
                page.insert_text(origin, text, fontsize=size, fontname=font, rotate=angle)
        if font == "single":
            return bytes(source.tobytes())
        with pymupdf.open(
            stream=page.get_svg_image(text_as_path=True).encode(), filetype="svg"
        ) as s:
            return bytes(s.convert_to_pdf())


def _corners(table: primitives.Table) -> np.ndarray:
    return np.asarray([table.columns[k] for k in ("x0", "y0", "x1", "y1")], dtype=np.int64).T


def _random_page(seed: int) -> tuple[primitives.Table, list[set[int]], int, str]:
    """The table of one page, the rows of each of its identifiers, their angle in an
    ``Isolation``, and what the page is, for a failure to say."""
    r = random.Random(seed)
    font = r.choice(_FONTS)
    size = r.choice((8, 8.5, 9, 9.5, 10, 10, 11, 12, 13, 14, 15, 16))
    angle = r.choice((0, 0, 90, 90, 270))
    context = r.choice(_CONTEXTS)
    text = _identifier(r)
    length, cap = _size_of(text, font, size)
    origin = (200 + r.random(), 200 + r.random())
    at = _frame(origin, angle)
    width = r.choice((0.25, 0.4, 0.5, 0.7))
    items = [(origin, text, angle)]
    gap = r.uniform(0.5, 5.0)
    if context in ("text_beside", "text_over"):
        other = _identifier(r)
        other_length, _ = _size_of(other, font, size)
        if context == "text_beside":
            far = r.uniform(0.95, 3.0) * cap
            start = length + far if r.random() < 0.5 else -far - other_length
            items.append((at(start, 0), other, angle))
        else:
            step = cap + r.uniform(0.35, 2.0) * cap
            over = (r.uniform(-0.3, 0.3) * length, step if r.random() < 0.5 else -step)
            items.append((at(*over), other, angle))
    alone = []
    for item in items[1:]:
        with pymupdf.open(stream=_render([item], font, size, width), filetype="pdf") as document:
            table, _ = primitives.build(document, document[0], primitives.ExtractBudget())
        alone.append(_corners(table))
    with pymupdf.open(stream=_render(items, font, size, width), filetype="pdf") as document:
        page = document[0]
        written = primitives.build(document, page, primitives.ExtractBudget())[0].count
        _surround(page, r, context, at, angle, length, cap, gap, width)
        table, _ = primitives.build(document, page, primitives.ExtractBudget())
    owners: list[set[int]] = [set() for _ in items]
    kinds, corners = table.columns["kind"], _corners(table)
    for row in range(written):
        if kinds[row] != 5:  # a closed marker draws nothing
            held = (i + 1 for i, k in enumerate(alone) if (abs(k - corners[row]).max(1) <= 3).any())
            owners[next(held, 0)].add(row)
    said = f"seed {seed}: {font} {size} at {angle}, {context}, {[t for _, t, _ in items]}"
    return table, owners, 0 if angle == 0 else 90, said


def _surround(
    page: Any,
    r: random.Random,
    context: str,
    at: Any,
    angle: int,
    length: float,
    cap: float,
    gap: float,
    width: float,
) -> None:
    def line(a: _Point, b: _Point) -> None:
        page.draw_line(at(*a), at(*b), width=width)

    def polygon(points: list[_Point]) -> None:
        shape = page.new_shape()
        for a, b in pairwise([at(*p) for p in points + points[:1]]):
            shape.draw_line(a, b)
        shape.finish(width=width, closePath=False)
        shape.commit()

    def rect(u0: float, v0: float, u1: float, v1: float, **how: Any) -> None:
        (x0, y0), (x1, y1) = at(u0, v0), at(u1, v1)
        page.draw_rect(pymupdf.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), **how)

    u0, u1, v0, v1, mid = 0.3, length - 0.3, -cap, 0.0, -cap / 2  # about the ink
    if context in ("contacts", "wire_level", "wire_vertical"):
        _wired(line, r, context, length, cap)
    elif context == "cell4":
        a, b, c, d = u0 - gap, u1 + gap, v0 - r.uniform(0.5, 5), v1 + r.uniform(0.5, 5)
        for start, end in pairwise([(a, c), (b, c), (b, d), (a, d), (a, c)]):
            line(start, end)
    elif context == "rect":
        rect(u0 - gap, v0 - r.uniform(0.8, 5), u1 + gap, v1 + r.uniform(0.8, 5), width=width)
    elif context == "triangle":
        half, centre = (u1 - u0) / 2 + cap * 1.4 + gap, (u0 + u1) / 2
        polygon(
            [
                (centre - half - cap, cap * 0.45),
                (centre, -cap * 3.2),
                (centre + half + cap, cap * 0.45),
            ]
        )
    elif context == "hexagon":
        a, b, c, d = u0 - gap, u1 + gap, v0 - gap - 0.5, v1 + gap + 0.5
        k, m = (d - c) / 2, (c + d) / 2
        polygon([(a - k, m), (a, c), (b, c), (b + k, m), (b, d), (a, d)])
    elif context in ("oval", "circle"):
        rx, ry = (u1 - u0) / 2 * 1.3 + gap + 1.5, cap / 2 * 1.6 + gap
        if context == "circle":
            rx = ry = math.hypot((u1 - u0) / 2, cap / 2) + gap
        x, y = at((u0 + u1) / 2, mid)
        hx, hy = (rx, ry) if angle == 0 else (ry, rx)
        page.draw_oval(pymupdf.Rect(x - hx, y - hy, x + hx, y + hy), width=width)
    elif context in ("fill", "fillbox"):
        mu, mv = r.choice((0.5, 1.5, 3, 6, 15)), r.choice((0.5, 1.5, 3, 6, 10))
        colour = None if context == "fill" else (0, 0, 0)
        fill = r.choice(((1, 1, 1), (0.9, 0.9, 0.5), (0.8, 0.8, 0.8)))
        rect(u0 - mu, v0 - mv, u1 + mu, v1 + mv, color=colour, fill=fill, width=width)


def _wired(line: Any, r: random.Random, context: str, length: float, cap: float) -> None:
    """Contact bars or a wire beside the text, drawn with ``line``."""
    v0, v1, mid = -cap, 0.0, -cap / 2
    if context == "contacts":
        d, side = r.uniform(1, 8), r.choice((-1, 1))
        start = length + d if side > 0 else -d
        high = r.uniform(0.8, 1.6) * cap
        for k in range(2):
            u = start + side * k * r.uniform(2.5, 5)
            line((u, mid - high / 2), (u, mid + high / 2))
        if r.random() < 0.5:
            line((start + side * 6, mid), (start + side * 40, mid))
    elif context == "wire_level":
        d, side = r.uniform(0.3, 6), r.choice((-1, 1))
        start = length + d if side > 0 else -d
        long = r.choice((r.uniform(cap * 1.2, 18), r.uniform(30, 90)))
        v = r.choice((mid, mid, v1, v0, mid + r.uniform(-0.3, 0.3) * cap))
        line((start, v), (start + side * long, v))
    else:
        d, side = r.uniform(0.5, 6), r.choice((-1, 1))
        u = length + d if side > 0 else -d
        long = r.choice((r.uniform(cap * 0.8, 18), r.uniform(30, 90)))
        centre = r.uniform(mid - long / 2, mid + long / 2)
        line((u, centre - long / 2), (u, centre + long / 2))
        if r.random() < 0.5:
            line((u, centre), (u + side * 25, centre))


def _judged(seed: int) -> tuple[int, int, list[str]]:
    """``(identifiers, accepted whole, faults)`` of one random page."""
    table, owners, angle, said = _random_page(seed)
    found = lines.isolate(table.columns, lines.LineOptions()).lines
    written = set().union(*owners)
    faults = [
        f"{said}: an accepted line of no text at {line.box}"
        for line in found
        if not line.doubtful and not set(line.prims) & written
    ]
    whole = 0
    for rows in owners:
        accepted = [line for line in found if set(line.prims) & rows and not line.doubtful]
        for line in accepted:
            held = set(line.prims)
            if (
                held >= rows
                and line.angle == angle
                and held <= written
                and all(o <= held or not o & held for o in owners)
            ):
                whole += 1
            else:
                faults.append(f"{said}: accepted {len(held & rows)} of {len(rows)} at {line.angle}")
    return len(owners), whole, faults


# seeds of the tuning runs that each showed a fault of its own while the rules were written
_ONCE_WRONG: Final = (
    1304, 1490, 1784, 3938, 12217, 20026, 20841, 20880, 21195, 22733, 503717, 504144, 504794,
    505395, 505451, 507491, 515301, 515441, 518725, 523509, 605253, 620537, 711234, 713305,
    717222, 719714, 813970, 905537, 1015902, 1121235, 1208133, 1419587,
)  # fmt: skip


def test_no_random_page_gives_an_accepted_part_of_an_identifier() -> None:
    judged = [_judged(seed) for seed in range(160)]
    assert [fault for _, _, faults in judged for fault in faults] == []
    total, whole = sum(j[0] for j in judged), sum(j[1] for j in judged)
    assert whole >= 0.85 * total  # and not by doubting everything


@pytest.mark.parametrize("seed", _ONCE_WRONG)
def test_a_page_that_once_gave_a_part_of_an_identifier_stays_right(seed: int) -> None:
    assert _judged(seed)[2] == []


# ------------------------------------------------------------------- rule 1: containment by path
def _summary(found: lines.Isolation) -> list[tuple[int, int, bool]]:
    return [(line.angle, len(line.prims), line.doubtful) for line in found.lines]


@pytest.mark.parametrize("symbol", ["triangle", "hexagon", "oval"])
def test_cr_c_13_a_number_in_a_drawn_symbol_is_a_line_of_its_own(symbol: str) -> None:
    def draw(page: Any) -> None:
        _strokes(page, 100, 100, "12", 10, 0)
        if symbol == "triangle":
            page.draw_polyline([(86, 103), (106.5, 73), (127, 103), (86, 103)])
        elif symbol == "hexagon":
            corners = [(96, 96), (100, 89), (114, 89), (118, 96), (114, 103), (100, 103), (96, 96)]
            page.draw_polyline(corners)
        else:
            page.draw_oval(pymupdf.Rect(96, 89, 118, 103))

    _alone, table = _found(lambda page: _strokes(page, 100, 100, "12", 10, 0))
    found, _ = _found(draw)
    text = [line for line in found.lines if set(range(table.count)) <= set(line.prims)]
    assert [(line.angle, len(line.prims)) for line in text] == [(0, table.count)]


# ------------------------------------------------------------------------------ rule 3: the ends
def _outlines(items: str, around: Any) -> tuple[lines.Isolation, int]:
    """``items`` as filled outlines at (100, 100) with ``around(page)``; and its rows."""
    data = _render([((100.0, 100.0), items, 0)], "helv", 11, 0.4)
    with pymupdf.open(stream=data, filetype="pdf") as document:
        page = document[0]
        rows = primitives.build(document, page, primitives.ExtractBudget())[0].count
        around(page)
        table, _ = primitives.build(document, page, primitives.ExtractBudget())
    return lines.isolate(table.columns, lines.LineOptions()), rows


def test_a_bar_beside_filled_text_is_no_character_of_it() -> None:
    end = 100 + pymupdf.get_text_length("K12", "helv", 11)

    def draw(page: Any) -> None:
        page.draw_line((end + 2, 92), (end + 2, 100), width=0.4)

    found, rows = _outlines("K12", draw)
    text = [line for line in found.lines if set(line.prims) & set(range(rows))]
    assert [line.doubtful for line in text] == [False]
    assert max(text[0].prims) < rows  # and no row of the bar


def test_a_bar_of_its_height_beside_stroked_text_leaves_it_in_doubt() -> None:
    def draw(page: Any) -> None:
        _strokes(page, 100, 100, "K12", 11, 0)
        page.draw_line((121, 92.1), (121, 100), width=0.4)

    found, _table = _found(draw)
    assert [line.doubtful for line in found.lines] == [True]


def test_an_equals_sign_lost_to_the_box_it_reaches_leaves_the_line_in_doubt() -> None:
    def draw(page: Any) -> None:
        _strokes(page, 100, 100, "=61", 14, 0)
        page.draw_rect(pymupdf.Rect(100.0, 86, 130, 103), width=0.4)

    found, _table = _found(draw)
    assert all(line.doubtful for line in found.lines)


def test_the_holes_of_a_large_filled_character_are_in_doubt() -> None:
    data = _render([((100.0, 100.0), "8", 0)], "tiro", 36, 0.4)
    with pymupdf.open(stream=data, filetype="pdf") as document:
        table, _ = primitives.build(document, document[0], primitives.ExtractBudget())
    found = lines.isolate(table.columns, lines.LineOptions())
    assert all(line.doubtful for line in found.lines)


# ------------------------------------------------------------------------------- rule 4: beneath
@pytest.mark.parametrize("size", [(22, 12), (30, 14), (30, 20), (40, 30)])
@pytest.mark.parametrize("fill", [(1, 1, 1), (1, 1, 0)])
def test_cr_c_14_a_background_under_a_label_is_no_lost_letter(
    size: tuple[int, int], fill: tuple[int, int, int]
) -> None:
    wide, high = size

    def draw(page: Any) -> None:
        low = (110 - wide / 2, 96 - high / 2)
        rect = pymupdf.Rect(*low, low[0] + wide, low[1] + high)
        page.draw_rect(rect, color=None if fill == (1, 1, 1) else (0, 0, 0), fill=fill)
        _strokes(page, 100, 100, "K12", 11, 0)

    found, _table = _found(draw)
    labels = [line for line in found.lines if line.height < 9]
    assert [line.doubtful for line in labels] == [False]


# ------------------------------------------------------------------------------ CR-C-17: the pins
def _glyphs(*boxes: tuple[float, float, float, float]) -> lines._Glyphs:
    corners = np.asarray(boxes, dtype=np.float64)
    return lines._Glyphs(corners[:, :2], corners[:, 2:])


def test_cr_c_17_a_lone_turned_glyph_beside_a_letter_of_its_height_is_no_line() -> None:
    # a wide letter a little under the lowest height, and a letter of its height a gap before it
    glyphs = _glyphs((100, 100, 104, 104.8), (106, 100, 111.5, 104.8), (300, 100, 305.5, 104.8))
    options = lines.LineOptions()
    beside = lines._Line(90, [1], [], 5.5, lone=True)
    far = lines._Line(90, [2], [], 5.5, lone=True)
    assert lines._not_in_a_row([beside, far], glyphs, options) == [far]


def test_cr_c_17_a_line_left_unjudged_past_the_budget_is_in_doubt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = lines.TextLine(0, (100, 100, 120, 108), 8.0, (0,), ((100, 100, 120, 108),))
    loose = _glyphs((300, 300, 306, 308))
    options = lines.LineOptions()
    judged, _ = lines._left_beside([text], loose, np.ones(1), np.zeros(1, dtype=bool), options)
    assert not judged[0].doubtful
    monkeypatch.setattr(lines, "MAX_PAIRS", 0)
    unjudged, _ = lines._left_beside([text], loose, np.ones(1), np.zeros(1, dtype=bool), options)
    assert unjudged[0].doubtful


@pytest.mark.parametrize("before", [True, False])
def test_isolation_leaves_the_cycle_collector_as_it_found_it(before: bool) -> None:
    table = _random_page(0)[0]
    was = gc.isenabled()
    try:
        gc.enable() if before else gc.disable()
        lines.isolate(table.columns, lines.LineOptions())
        assert gc.isenabled() is before
    finally:
        gc.enable() if was else gc.disable()


def test_a_symbol_that_reaches_into_a_letter_leaves_the_rest_in_doubt() -> None:
    def draw(page: Any) -> None:
        _strokes(page, 40, 100, "K12", 12, 0)
        page.draw_polyline([(61 + 3 * i, 100 if i % 2 else 92) for i in range(8)])

    found, table = _found(draw)
    assert all(line.doubtful for line in found.lines if len(line.prims) < table.count - 1)


# two upright bars are a line of their own, so the second bar is tried under level text only
@pytest.mark.parametrize(("angle", "bars"), [(0, 1), (90, 1), (0, 2)])
def test_rule_3_a_bar_under_a_label_is_taken_off_its_line(angle: int, bars: int) -> None:
    """One bar alone may have been a character's, so the line is in doubt (3.14 rule 1); with a
    second bar under it, it is a contact or a ground symbol."""

    def draw(page: Any) -> None:
        _strokes(page, 100, 100, "-K1", 11, angle)
        for number in range(bars):
            level = 102 + 3 * number
            if angle:
                page.draw_line((level, 85), (level, 95), width=0.4)
            else:
                page.draw_line((105, level), (115, level), width=0.4)

    found, table = _found(draw)
    (line,) = found.lines
    assert len(line.prims) == table.count - bars
    assert line.doubtful is (bars == 1)
    assert line.box[2 if angle else 3] <= 100.0 + 1e-6
