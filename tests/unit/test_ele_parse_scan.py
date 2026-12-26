"""INC-2 ``PR-C`` step 3: ``scan`` -- the boxes, the tiles, the duplicates, the request and its
path under the lock (AC-C-10, the scan part of AC-C-3 and of AC-C-11).

The unit tests use maps made by hand and a fake engine whose detector sees ink; ``.venv`` has no
ONNX Runtime. The ``live_ocr`` test runs the real one (see ``test_ele_parse_recognize.py``).
"""

from __future__ import annotations

import http.client
import json
import math
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Final

import numpy as np
import pymupdf
import pytest
from services.ele_parse import __main__ as cli
from services.ele_parse import app, child, contract, frames, recognize, sandbox, scan

from tests.unit.test_ele_parse_lines import _text
from tests.unit.test_ele_parse_recognize import (
    _FAKE_ORT,
    _LIMITS,
    _NEEDS_OCR,
    CHARSET,
    FILE,
    ROOT,
    _ask,
    _config,
    _live_models,
    _models_dir,
    _says,
    _Session,
)

_PT: Final = scan.SCALE


# ---------------------------------------------------------------------------------------- helpers
def _map(size: tuple[int, int] = (200, 400)) -> np.ndarray[Any, Any]:
    return np.zeros(size)


def _turned_block(
    probability: np.ndarray[Any, Any], centre: tuple[float, float], length: float, height: float,
    degrees: float,
) -> None:  # fmt: skip
    """A block of text map turned ``degrees`` (counter-clockwise on the screen)."""
    y, x = np.indices(probability.shape) + 0.5
    ux, uy = math.cos(math.radians(degrees)), -math.sin(math.radians(degrees))
    along = (x - centre[0]) * ux + (y - centre[1]) * uy
    across = -(x - centre[0]) * uy + (y - centre[1]) * ux
    probability[(np.abs(along) <= length / 2) & (np.abs(across) <= height / 2)] = 0.9


class _Detector:
    """The fake detector: its map is wherever there is ink."""

    def __init__(self) -> None:
        self.shapes: list[tuple[int, ...]] = []

    def get_inputs(self) -> list[Any]:
        return [type("Input", (), {"name": "x"})()]

    def run(self, _outputs: None, feed: dict[str, np.ndarray[Any, Any]]) -> list[Any]:
        self.shapes.append(feed["x"].shape)
        return [(feed["x"][:, :1] < 0).astype(np.float32)]


def _engine(
    answer: Callable[[int], Any] | None = None,
) -> tuple[recognize.Engine, _Session, _Detector]:
    session, detector = _Session(answer or _says("X12")), _Detector()
    return recognize.Engine(session, CHARSET, detector), session, detector


def _ink(*boxes: tuple[float, float, float, float]) -> Any:
    """A document of one page with a black block for each box."""
    document = pymupdf.open()
    page = document.new_page(width=600, height=400)
    for box in boxes:
        page.draw_rect(box, color=None, fill=(0, 0, 0))
    return document


def _scanned(
    document: Any, engine: recognize.Engine, *regions: tuple[float, float, float, float]
) -> dict[str, Any]:
    named = [(f"r{i}", box) for i, box in enumerate(regions or [(0, 0, 600, 400)])]
    return scan.scan_page(document, 1, named, engine, 0.8)


def _rect(cx: float, cy: float, length: float = 100, height: float = 20, deg: float = 0) -> Any:
    return scan.Rect(
        cx, cy, math.cos(math.radians(deg)), -math.sin(math.radians(deg)), length, height
    )


# ------------------------------------------------------------- AC-C-10: the map to boxes (NumPy)
def test_an_empty_map_has_no_boxes() -> None:
    assert scan.boxes_of(_map()) == []
    assert scan.boxes_of(np.full((64, 64), scan.THRESHOLD)) == []  # at the threshold is not above


def test_a_level_block_is_one_box_grown_by_the_unclip_ratio() -> None:
    probability = _map()
    probability[50:70, 100:300] = 0.9
    (found,) = scan.boxes_of(probability)
    assert found.bounds == (100, 50, 300, 70)
    grow = 200 * 20 * scan.UNCLIP_RATIO / 220  # twice area * ratio / perimeter
    rect = found.rect
    assert (rect.cx, rect.cy, rect.ux, rect.uy) == pytest.approx((200, 60, 1, 0))
    assert (rect.length, rect.height) == pytest.approx((200 + grow, 20 + grow))
    assert not rect.upright


@pytest.mark.parametrize("degrees", [-30.0, -12.0, 8.0, 20.0, 40.0])
def test_a_slanted_block_keeps_its_direction(degrees: float) -> None:
    probability = _map((300, 400))
    _turned_block(probability, (200, 150), 180, 24, degrees)
    (found,) = scan.boxes_of(probability)
    rect = found.rect
    assert math.degrees(math.atan2(-rect.uy, rect.ux)) == pytest.approx(degrees, abs=1.0)
    assert (rect.cx, rect.cy) == pytest.approx((200, 150), abs=1.0)
    grow = 180 * 24 * scan.UNCLIP_RATIO / 204
    assert rect.length == pytest.approx(180 + grow, abs=5)
    assert rect.height == pytest.approx(24 + grow, abs=5)
    # its own rectangle, not the upright one around it
    assert scan._area([(x, y) for x, y in rect.corners().tolist()]) < 0.75 * np.prod(
        rect.corners().max(axis=0) - rect.corners().min(axis=0)
    ) or abs(degrees) < 15  # fmt: skip


def test_an_upright_block_reads_upwards() -> None:
    probability = _map((300, 100))
    probability[40:240, 30:54] = 0.9
    (found,) = scan.boxes_of(probability)
    assert found.rect.upright and (found.rect.ux, found.rect.uy) == pytest.approx((0, -1))
    assert found.rect.length > found.rect.height
    top_left = found.rect.corners()[0]  # of the text: the bottom left of the block
    assert top_left[0] < 30 and top_left[1] > 240
    block = _map((100, 100))
    block[20:60, 20:30] = 0.9  # the grown box is 1.5 times higher than wide, or more: it stands
    assert scan.boxes_of(block)[0].rect.upright
    block[20:60, 20:50] = 0.9
    assert not scan.boxes_of(block)[0].rect.upright


def test_touching_boxes_stay_apart_and_touching_pixels_are_one() -> None:
    probability = _map()
    probability[50:70, 40:140] = 0.9
    probability[50:70, 141:240] = 0.9  # one blank column between them
    probability[71:91, 40:140] = 0.9  # one blank row
    assert len(scan.boxes_of(probability)) == 3
    corner = _map()
    corner[50:60, 40:100] = 0.9
    corner[60:70, 100:160] = 0.9  # they touch at a corner: one part (8 neighbours)
    assert [f.bounds for f in scan.boxes_of(corner)] == [(40, 50, 160, 70)]
    u_shape = _map()
    u_shape[20:80, 20:30] = u_shape[20:80, 90:100] = u_shape[70:80, 20:100] = 0.9
    assert [f.bounds for f in scan.boxes_of(u_shape)] == [(20, 20, 100, 80)]


def test_a_faint_or_a_tiny_part_is_no_box() -> None:
    probability = _map()
    probability[10:30, 10:100] = 0.49  # above the threshold, mean below the box threshold
    probability[50:52, 10:100] = 0.9  # 2 pixels thin
    assert scan.boxes_of(probability) == []


def test_the_boxes_of_one_map_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scan, "MAX_CANDIDATES", 3)
    probability = _map((400, 400))
    for row in range(10):
        probability[row * 40 : row * 40 + 10, 10:60] = 0.9
    assert [f.bounds[1] for f in scan.boxes_of(probability)] == [0, 40, 80]


# ----------------------------------------------------------------------- AC-C-10: cut and doubled
def test_the_two_halves_a_tile_cut_become_one_box() -> None:
    left, right = _rect(900, 100, 140), _rect(1010, 101, 160, 19)  # overlapping
    ((merged),) = scan.merge_cut([(left, 0, True), (right, 1, False)])
    assert (merged.cx - merged.length / 2, merged.cx + merged.length / 2) == pytest.approx(
        (830, 1090), abs=0.5
    )
    apart = _rect(830 + 70 + 70 + 9 + 80, 100, 160)  # a gap under half a height
    assert len(scan.merge_cut([(_rect(900, 100, 140), 0, True), (apart, 1, True)])) == 1
    chain = [(_rect(x, 100, 100), tile, True) for tile, x in enumerate((100, 195, 290))]
    assert [r.length for r in scan.merge_cut(chain)] == pytest.approx([290])


@pytest.mark.parametrize(
    ("other", "tile", "cut"),
    [
        (_rect(1010, 101, 160), 0, True),  # the same tile: the detector kept them apart
        (_rect(1010, 101, 160), 1, False),  # neither was cut
        (_rect(1010, 130, 160), 1, True),  # the next line down
        (_rect(1011 + 140, 100, 160), 1, True),  # a gap of a column
        (_rect(1010, 100, 160, 45), 1, True),  # another size of text
        (_rect(960, 100, 160, deg=60), 1, True),  # a line that crosses it
    ],
)
def test_other_boxes_are_not_joined(other: Any, tile: int, cut: bool) -> None:
    first = (_rect(900, 100, 140), 0, cut)
    assert len(scan.merge_cut([first, (other, tile, cut)])) == 2


def test_slanted_halves_join_along_their_direction() -> None:
    step = (math.cos(math.radians(20)), -math.sin(math.radians(20)))
    halves = [_rect(500 + d * step[0], 500 + d * step[1], 120, deg=20) for d in (0, 100)]
    (merged,) = scan.merge_cut([(halves[0], 0, True), (halves[1], 1, True)])
    assert (merged.length, merged.height) == pytest.approx((220, 20))


def _quad(cx: float, cy: float, length: float = 100, height: float = 20, deg: float = 0) -> Any:
    return _rect(cx, cy, length, height, deg).corners()


def test_the_same_text_found_twice_is_kept_once() -> None:
    a, b = _quad(100, 100), _quad(120, 100)  # IoU 2/3, neither inside the other
    assert scan.unique([(a, "K1 X2", 0.7), (b, "k1x2", 0.9)]) == [1]  # alike after normalising
    assert scan.unique([(a, "K1", 0.9), (b, "K2", 0.7)]) == [0, 1]  # they do not read alike
    assert scan.unique([(a, "K1", 0.9), (_quad(180, 100), "K1", 0.7)]) == [0, 1]  # IoU < 0.5
    inner = _quad(100, 100, 30, 16)
    assert scan.unique([(a, "LONG", 0.9), (inner, "B7", 0.6)]) == [0]
    assert scan.unique([(a, "LONG", 0.6), (inner, "B7", 0.9)]) == [1]  # another text: the surer


@pytest.mark.parametrize("outer_first", [True, False])
def test_cr_c_3_a_part_of_a_line_never_replaces_the_line(outer_first: bool) -> None:
    outer, inner = _quad(100, 100), _quad(130, 100, 30, 16)
    whole = (outer, "-X12:3", 0.95)
    part = (inner, ":3", 0.99)
    found = [whole, part] if outer_first else [part, whole]
    assert [found[i][1] for i in scan.unique(found)] == ["-X12:3"]
    # said the same by both, the outer box stays, with its own confidence
    assert scan.unique([(inner, "K1", 0.99), (outer, "k1", 0.5)]) == [1]
    # two boxes of one place: the longer text stays, however sure the shorter is
    assert scan.unique([(outer, "K1", 0.99), (_quad(100, 100), "-K12", 0.6)]) == [1]
    # a part that goes takes nothing with it: another box of another text is still judged
    other = (_quad(400, 100), "Q9", 0.4)
    assert scan.unique([*found, other]) == [0 if outer_first else 1, 2]


def test_cr_c_15_a_part_goes_only_for_a_box_that_stayed() -> None:
    outer, first, second = _quad(100, 100), _quad(75, 100, 50, 16), _quad(130, 100, 40, 16)
    # the whole line is read worse than one of its halves, which says other than it does: the
    # whole line goes, and so its other half comes back
    found = [(outer, "-X12:8", 0.70), (first, "-X12", 0.99), (second, ":3", 0.99)]
    assert scan.unique(found) == [1, 2]
    # read as well as its halves say it, the whole line stays and both halves go
    found = [(outer, "-X12:3", 0.70), (first, "-X12", 0.99), (second, ":3", 0.99)]
    assert scan.unique(found) == [0]


def test_slanted_lines_that_share_only_their_upright_boxes_stay() -> None:
    a = _quad(200, 200, 300, 20, 30)
    b = _quad(240, 230, 300, 20, 30)  # parallel, one line below
    word = _quad(280, 250, 40, 20)  # inside the upright box around ``a``, not inside ``a``
    assert scan.unique([(a, "A", 0.9), (b, "A", 0.9), (word, "A", 0.5)]) == [0, 1, 2]
    assert scan.overlap(_quad(0, 0), _quad(50, 0)) == pytest.approx(1000)
    assert scan.overlap(_quad(0, 0), _quad(500, 0)) == 0


# --------------------------------------------------------------------- AC-C-10: tiles and regions
def test_the_tiles_of_a_side_overlap_by_96_pixels() -> None:
    assert scan.starts(1) == scan.starts(960) == [0]
    assert scan.starts(961) == scan.starts(1824) == [0, 864]
    assert scan.starts(1825) == [0, 864, 1728]


def test_a_request_has_40_tiles_in_the_order_of_its_regions() -> None:
    page = pymupdf.open().new_page(width=2000, height=2000)
    side = 900 * 72 / 200  # one tile
    wide = (0.0, 0.0, 6000 * 72 / 200, 6 * 864 * 72 / 200)  # 7 by 6 tiles
    planned = scan._plan(page, [("a", (0, 0, side, side)), ("b", wide), ("c", (0, 0, side, side))])
    assert [(len(r.tiles), r.truncated) for r in planned] == [(1, False), (39, True), (0, True)]
    assert planned[1].tiles[:8] == [(i * 864, 0) for i in range(7)] + [(0, 864)]  # row by row


def test_a_region_is_cut_to_the_page_and_one_outside_it_is_refused() -> None:
    page = pymupdf.open().new_page(width=600, height=400)
    (region,) = scan._plan(page, [("a", (-50, 300, 80, 900))])
    assert region.clip == (0, 300, 80, 400)
    for box in ((600, 0, 700, 100), (-100, 0, 0, 100), (0, 500, 100, 600)):
        with pytest.raises(contract.ContractError) as raised:
            scan._plan(page, [("a", (0, 0, 10, 10)), ("b", box)])
        assert (raised.value.status, raised.value.code) == (422, "bad_range")


def test_the_crop_is_turned_level_and_white_outside() -> None:
    gray = np.full((100, 100), 255, dtype=np.uint8)
    gray[20:80, 40:50] = 0  # an upright bar ...
    gray[20:30, 40:50] = 100  # ... with its upper end marked
    up = scan.Rect(45, 50, 0.0, -1.0, 60, 10)
    picture = scan.crop(gray, up)
    assert picture.shape == (48, 288)
    assert picture[24, 10] == 0 and picture[24, -10] == 100  # read upwards: the top is the end
    assert scan.crop(gray, up.turned())[24, 10] == 100
    outside = scan.crop(gray, scan.Rect(0, 0, 1.0, 0.0, 40, 10))
    assert outside[0, 0] == 255


def test_a_picture_too_wide_for_the_model_is_cut_at_its_widest_blank() -> None:
    picture = np.zeros((48, 3000), dtype=np.uint8)
    picture[:, 900:940] = 255  # a space
    picture[:, 1100:1103] = 255  # a gap between two letters
    picture[:, 2000] = 200
    parts = scan.split(picture)
    assert [(offset, part.shape[1], spaced) for offset, part, spaced in parts] == [
        (0, 920, False),
        (920, 1080, True),
        (2000, 1000, False),
    ]
    assert scan.split(picture[:, :1280])[0][1].shape[1] == 1280
    solid = scan.split(np.zeros((48, 2000), dtype=np.uint8))
    assert sum(part.shape[1] for _o, part, _s in solid) == 2000
    assert all(part.shape[1] <= 1280 for _o, part, _s in solid)


# ------------------------------------------------------------------------- AC-C-10: a whole scan
def test_a_scan_reads_each_box_with_method_scan_and_a_lower_confidence() -> None:
    engine, _session, detector = _engine(_says("X12", 0.9))
    result = _scanned(_ink((100, 50, 200, 60), (400, 300, 410, 380)), engine)
    assert (result["schema"], result["page"]) == (2, 1)
    (region,) = result["regions"]
    assert region["id"] == "r0" and region["truncated"] is False
    level, upright = region["lines"]
    assert [line["i"] for line in region["lines"]] == [0, 1]
    assert (level["source"], level["method"], level["text"]) == ("ocr", "scan", "X12")
    assert level["conf"] == pytest.approx(0.72)  # 0.9 x 0.8, below any isolated line of 0.9
    assert (level["angle"], level["reading"], level["prims"], level["spans"]) == (0.0, None, [], [])
    x0, y0, x1, y1 = level["box"]
    assert (x0, x1) == pytest.approx((100, 200), abs=10) and x0 < 100 and x1 > 200
    assert (y0, y1) == pytest.approx((50, 60), abs=10) and y0 < 50 and y1 > 60
    assert level["quad"] == [x0, y0, x1, y0, x1, y1, x0, y1]
    assert [c["c"] for c in level["chars"]] == list("X12")
    places = [(c["x0"], c["x1"]) for c in level["chars"]]
    assert places == sorted(places) and 0 <= places[0][0] <= places[-1][1] <= x1 - x0
    assert (upright["angle"], upright["reading"]) == (90.0, "up")
    assert upright["box"][3] - upright["box"][1] > upright["box"][2] - upright["box"][0]
    # one tile of 960 and one of what is left, both padded to multiples of 32
    assert {shape[2] % 32 for shape in detector.shapes} == {0}
    assert {shape[3] % 32 for shape in detector.shapes} == {0}


def _upright_line(up: tuple[str, float], down: tuple[str, float]) -> tuple[Any, int]:
    """The one line of an upright box that reads ``up`` and then ``down``; the pictures read."""
    engine, session, _detector = _engine(lambda n: [up if n == 0 else down])
    result = _scanned(_ink((400, 100, 410, 180)), engine)
    ((line,),) = [region["lines"] for region in result["regions"]]
    return line, session.pictures


def test_a_weak_upright_box_is_read_downwards_too() -> None:
    line, pictures = _upright_line(("A", 0.7), ("A", 0.95))
    assert (line["reading"], line["angle"], pictures) == ("down", 270.0, 2)
    assert line["conf"] == pytest.approx(0.76)


@pytest.mark.parametrize(
    ("up", "down", "text", "reading", "confidence"),
    [
        # CR-C-1: a sure reading upwards is read downwards all the same
        (("2", 0.92), ("K", 1.0), "K", "down", 0.79),  # two claims: not to be accepted
        (("K", 0.92), ("K", 1.0), "K", "down", 1.0),  # they agree
        (("K", 0.98), ("2", 0.5), "K", "up", 0.98),  # the other is no claim
        (("2", 0.92), ("K", 0.92), "2", "up", 0.79),  # a tie stays upwards
        # no margin for a scan: it cannot know whether the text was stroked
        (("2", 0.79), ("K", 0.9), "K", "down", 0.9),
    ],
)
def test_cr_c_1_an_upright_box_is_judged_as_a_vertical_line_is(
    up: tuple[str, float], down: tuple[str, float], text: str, reading: str, confidence: float
) -> None:
    line, pictures = _upright_line(up, down)
    assert (line["text"], line["reading"], pictures) == (text, reading, 2)
    assert line["conf"] == pytest.approx(confidence * 0.8)
    # the two claims are the doubted ones
    assert line["doubtful"] is (up[0] != down[0] and confidence == 0.79)


def test_cr_c_1_the_scan_and_the_drawn_lines_share_one_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[float] = []
    real = recognize.either_way

    def spy(up: Any, down: Any, accept: float, margin: float) -> Any:
        asked.append(margin)
        return real(up, down, accept, margin)

    monkeypatch.setattr(recognize, "either_way", spy)
    _upright_line(("A", 0.9), ("A", 0.9))
    assert asked == [0.0]


def test_a_line_over_a_tile_border_is_read_once_and_whole() -> None:
    # 960 pixels are 345.6 points: this block starts in the first tile and ends in the second
    engine, session, _detector = _engine()
    result = _scanned(_ink((200, 100, 480, 112)), engine)
    ((line,),) = [region["lines"] for region in result["regions"]]
    x0, _y0, x1, _y1 = line["box"]  # grown by about three quarters of its height
    assert (x0, x1) == pytest.approx((200, 480), abs=12)
    assert session.pictures == 1


def test_a_block_that_two_tiles_both_see_is_one_line() -> None:
    engine, _session, _detector = _engine()
    result = _scanned(_ink((320, 100, 338, 108)), engine)  # inside the overlap
    assert [len(region["lines"]) for region in result["regions"]] == [1]


def test_nothing_but_paper_runs_no_model() -> None:
    engine, session, detector = _engine()
    result = _scanned(_ink(), engine)
    assert result["regions"] == [{"id": "r0", "lines": [], "truncated": False}]
    assert detector.shapes == [] and session.pictures == 0


def test_the_lines_of_a_request_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scan, "MAX_LINES", 2)
    engine, session, _detector = _engine()
    document = _ink(*[(20, 30 * i + 10, 80, 30 * i + 18) for i in range(3)], (400, 10, 460, 18))
    result = _scanned(document, engine, (0, 0, 200, 400), (300, 0, 600, 400))
    first, second = result["regions"]
    assert (len(first["lines"]), first["truncated"], second["lines"], second["truncated"]) == (
        2,
        True,
        [],
        True,
    )
    assert first["lines"][0]["box"][1] < first["lines"][1]["box"][1] and session.pictures == 2


def test_past_the_character_budget_a_line_keeps_its_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scan, "MAX_CHARS", 4)
    engine, _session, _detector = _engine()
    result = _scanned(_ink((20, 10, 80, 18), (20, 60, 80, 68)), engine)
    (region,) = result["regions"]
    assert [(line["text"], len(line["chars"])) for line in region["lines"]] == [
        ("X12", 3),
        ("X12", 0),
    ]
    assert region["truncated"] is True


def test_the_answer_fits_its_bound() -> None:
    line = {"i": 0, "text": "t" * 50, "chars": [{"c": "x"}] * 100}
    result = {
        "regions": [
            {"id": name, "lines": [dict(line) for _ in range(count)], "truncated": False}
            for name, count in (("a", 1), ("b", 2))
        ]
    }
    whole = scan._size(result)
    assert scan.fit(json.loads(json.dumps(result)), whole) == result
    cut = scan.fit(json.loads(json.dumps(result)), whole - 100)
    assert [len(x["chars"]) for x in cut["regions"][1]["lines"]] == [100, 0]
    assert [r["truncated"] for r in cut["regions"]] == [False, True]
    small = scan.fit(json.loads(json.dumps(result)), 250)
    assert scan._size(small) <= 250 and all(r["truncated"] for r in small["regions"])
    assert sandbox.OP_LIMITS["scan"].answer_bytes == frames.MAX_SCAN_ANSWER


# ------------------------------------------------------------------------------- the request
def _body(**over: Any) -> dict[str, Any]:
    return {"file": FILE, "page": 1, "regions": [{"id": "a", "box": [0, 0, 100, 100]}], **over}


def test_the_request_of_scan() -> None:
    asked = contract.parse_scan(_body())
    assert (asked.page, asked.confidence_factor) == (1, 0.8)
    assert asked.regions == (contract.ScanRegion("a", (0.0, 0.0, 100.0, 100.0)),)
    for factor in (0.1, 1, 1.0):
        body = _body(options={"scan_confidence_factor": factor})
        assert contract.parse_scan(body).confidence_factor == factor
    eight = [{"id": f"r_{i}-", "box": [0, 0, 4, 4]} for i in range(8)]
    assert len(contract.parse_scan(_body(regions=eight)).regions) == 8


@pytest.mark.parametrize(
    ("over", "status"),
    [
        ({"page": 0}, 422),
        ({"page": "1"}, 422),
        ({"regions": []}, 422),
        ({"regions": [{"id": f"r{i}", "box": [0, 0, 9, 9]} for i in range(9)]}, 422),
        ({"regions": None}, 422),
        ({"regions": [{"id": "a", "box": [0, 0, 9, 9]}] * 2}, 400),
        ({"regions": [{"id": "a b", "box": [0, 0, 9, 9]}]}, 400),
        ({"regions": [{"id": "x" * 65, "box": [0, 0, 9, 9]}]}, 400),
        ({"regions": [{"id": "a", "box": [0, 0, 3.9, 9]}]}, 400),
        ({"regions": [{"id": "a", "box": [0, 0, 9, 3.9]}]}, 400),
        ({"regions": [{"id": "a", "box": [9, 0, 0, 9]}]}, 400),
        ({"regions": [{"id": "a", "box": [0, 0, 9]}]}, 400),
        ({"regions": [{"id": "a", "box": [0, 0, 9, float("nan")]}]}, 400),
        ({"regions": [{"id": "a", "box": [0, 0, 9, float("inf")]}]}, 400),
        ({"regions": [{"id": "a", "box": [0, 0, 9, True]}]}, 400),
        ({"regions": [{"id": "a", "box": [0, 0, 9, 9], "x": 1}]}, 400),
        ({"options": {"scan_confidence_factor": 0.09}}, 400),
        ({"options": {"scan_confidence_factor": 1.01}}, 400),
        ({"options": {"scan_confidence_factor": True}}, 400),
        ({"options": {"lines": {}}}, 400),
        ({"recognize": True}, 400),
        ({"file": "x.pdf"}, 400),
    ],
)
def test_a_wrong_request_of_scan_is_refused(over: dict[str, Any], status: int) -> None:
    with pytest.raises(contract.ContractError) as raised:
        contract.parse_scan(_body(**over))
    assert raised.value.status == status


def test_the_settings_reach_the_limits_of_scan() -> None:
    default = sandbox.OP_LIMITS["scan"]
    assert (default.memory_mb, default.page_wall_s, default.cpus, default.threads) == (
        2560,
        90.0,
        2,
        True,
    )
    config = app.Config.from_env(
        {
            "ELE_PARSE_OCR_THREADS": "3",
            "ELE_PARSE_OCR_MEMORY_MB": "2000",
            "ELE_PARSE_PAGE_TIMEOUT_SCAN_S": "120",
        }
    )
    op = config.op_limits()["scan"]
    assert op.limits_for(op.timeout_for(1)) == sandbox.Limits(2000, 360, 64, True)
    assert op.answer_bytes == 2 * 1024 * 1024


# ----------------------------------------------------------------- AC-C-3: the path under lock
def _stage(config: app.Config, pdf: bytes) -> None:
    (config.stage_root / FILE).parent.mkdir(parents=True, exist_ok=True)
    (config.stage_root / FILE).write_bytes(pdf)


def _pdf_bytes() -> bytes:
    with _ink((100, 50, 200, 60)) as document:
        return bytes(document.tobytes())


def test_lock_then_both_sessions_then_seal_then_pymupdf_in_a_real_scan(tmp_path: Path) -> None:
    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(_pdf_bytes())
    config = _config(tmp_path, _models_dir(tmp_path))
    asked = contract.parse_scan(_body(regions=[{"id": "a", "box": [0, 0, 600, 400]}]))
    done = subprocess.run(
        [sys.executable, "-c", _FAKE_ORT, *_LIMITS, "--threads"],
        input=json.dumps(app.scan_request(pdf, asked, config)).encode(),
        capture_output=True,
        cwd=ROOT,
        env=sandbox.child_env(),
        check=False,
    )
    assert done.returncode == 0, done.stderr.decode()
    steps = json.loads(done.stderr.splitlines()[-1])
    assert [step for step, _m, _n in steps] == [
        "lock",
        "telemetry off",
        "session recognizer",
        "session detector",
        "seal",
        "handle",
        "done",
    ]
    assert [mupdf for _s, mupdf, _n in steps] == [False] * 6 + [True]
    assert steps[0][2] is False  # no NumPy before the lock
    answer = json.loads(done.stdout)
    assert answer["ok"] is True
    ((line,),) = [region["lines"] for region in answer["result"]["regions"]]
    assert (line["text"], line["method"]) == ("A", "scan")


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[app.EleParseServer]:
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", _FAKE_ORT))
    made = app.make_server(_config(tmp_path, _models_dir(tmp_path)), host="127.0.0.1")
    thread = threading.Thread(target=made.serve_forever, daemon=True)
    thread.start()
    yield made
    made.shutdown()
    made.server_close()


def test_the_server_answers_scan(server: app.EleParseServer) -> None:
    _stage(server.config, _pdf_bytes())
    path = "/v1/documents/scan"
    body = _body(regions=[{"id": "a", "box": [0, 0, 600, 400]}])
    status, data = _ask(server, "POST", path, body)
    answer = json.loads(data)
    assert status == 200 and set(answer) == {"schema", "page", "regions"}
    assert [line["text"] for line in answer["regions"][0]["lines"]] == ["A"]
    for over, expected in (
        ({"regions": [{"id": "a", "box": [700, 0, 800, 100]}]}, (422, "bad_range")),
        ({"page": 2}, (422, "bad_range")),
        ({"recognize": True}, (400, "bad_request")),
    ):
        status, data = _ask(server, "POST", path, {**body, **over})
        assert (status, json.loads(data)["code"]) == expected
    # a body of schema 2 may be 16 KiB
    long = {**body, "options": {"scan_confidence_factor": 0.5}, "file": FILE + " " * 8_000}
    assert _ask(server, "POST", path, long)[0] == 400
    # one that declares more is refused unread. Only the length is sent: a body still being
    # written when the server closes can lose the answer to a reset of the connection (CR-C-19)
    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=60)
    try:
        connection.putrequest("POST", path)
        connection.putheader("Content-Length", "17000")
        connection.endheaders()
        response = connection.getresponse()
        assert response.status == 400 and b"at most 16384" in response.read()
    finally:
        connection.close()


@pytest.mark.parametrize("models_there", [False, True], ids=["no models", "no detector"])
def test_scan_without_a_detector_is_503(tmp_path: Path, models_there: bool) -> None:
    directory = _models_dir(tmp_path, detector=None) if models_there else tmp_path / "none"
    made = app.make_server(_config(tmp_path, directory), host="127.0.0.1")
    thread = threading.Thread(target=made.serve_forever, daemon=True)
    thread.start()
    try:
        status, data = _ask(made, "POST", "/v1/documents/scan", _body())
        assert (status, json.loads(data)["code"]) == (503, "recognizer_unavailable")
    finally:
        made.shutdown()
        made.server_close()


def test_the_command_line_scans_into_a_file_and_prints_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(_pdf_bytes())
    regions, options = tmp_path / "regions.json", tmp_path / "options.json"
    regions.write_text(json.dumps([{"id": "a", "box": [0, 0, 600, 400]}]))
    options.write_text(json.dumps({"scan_confidence_factor": 0.5}))
    monkeypatch.setenv("ELE_PARSE_STAGE_ROOT", str(tmp_path / "stage"))
    monkeypatch.setenv("ELE_PARSE_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(cli, "_children_can_lock", lambda: True)
    out = tmp_path / "out"
    command = ["scan", str(pdf), "--page", "1", "--regions", str(regions), "--out", str(out)]
    assert cli.main(command) == 2  # no models yet
    assert capsys.readouterr().err.startswith("recognizer_unavailable")
    _models_dir(tmp_path)
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", _FAKE_ORT))
    assert cli.main([*command, "--options", str(options)]) == 0
    said = capsys.readouterr()
    assert said.out == "" and said.err == ""
    answer = json.loads((out / "scan.json").read_text())
    ((line,),) = [region["lines"] for region in answer["regions"]]
    assert (line["text"], line["conf"]) == ("A", pytest.approx(0.95 * 0.5))
    regions.write_text("{")
    assert cli.main(command) == 2


def test_a_scan_without_an_engine_is_a_failure(tmp_path: Path) -> None:
    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(_pdf_bytes())
    asked = contract.parse_scan(_body())
    with pytest.raises(RuntimeError, match="without an engine"):
        child.handle(app.scan_request(pdf, asked, _config(tmp_path, tmp_path / "models")))


def test_a_rotated_page_is_scanned_as_it_is_displayed() -> None:
    document = _ink((100, 50, 200, 60))
    document[0].set_rotation(90)  # the block now stands near the right edge of a 400 x 600 page
    engine, _session, _detector = _engine()
    result = _scanned(document, engine, (0, 0, 400, 600))
    ((line,),) = [region["lines"] for region in result["regions"]]
    x0, y0, x1, y1 = line["box"]
    assert x0 < 340 and x1 > 350 and y0 < 100 and y1 > 200 and line["angle"] == 90.0


# -------------------------------------------------------------- live_ocr: the real engine (AC-C-11)
@pytest.mark.live_ocr
@_NEEDS_OCR
def test_live_the_real_engine_scans_a_scanned_region_and_strokes(tmp_path: Path) -> None:
    """A region that is a picture (a scan), one of lines drawn as strokes, a slanted line and a
    line over a tile border -- through the service's own path: real child, real lock."""
    directory = _live_models()
    assert directory is not None
    with pymupdf.open() as source:
        sheet = source.new_page(width=300, height=100)
        sheet.insert_text((20, 30), "TERMINAL STRIP X12", fontsize=12)
        sheet.insert_text((20, 70), "24VDC SUPPLY -K5", fontsize=12)
        picture = sheet.get_pixmap(dpi=200)
    with pymupdf.open() as document:
        page = document.new_page(width=600, height=400)
        page.insert_image(pymupdf.Rect(0, 0, 300, 100), pixmap=picture)
        _text(page, (50, 180), "K1-X2")
        _text(page, (50, 350), "A1K52", 90)
        start = pymupdf.Point(200, 320)
        page.insert_text(
            start, "SLANTED KF-12", fontsize=12, morph=(start, pymupdf.Matrix(1, 1).prerotate(-20))
        )
        page.insert_text((200, 130), "MOTOR FEEDER PANEL NUMBER 1234567890", fontsize=10)
        pdf = tmp_path / "p.pdf"
        document.save(pdf)
    asked = contract.parse_scan(_body(regions=[{"id": "a", "box": [0, 0, 600, 400]}]))
    result = app.scan_page(pdf, asked, _config(tmp_path, directory))
    (region,) = result["regions"]
    found = {line["text"]: line for line in region["lines"]}
    print(sorted((t, x["angle"], x["reading"], x["conf"]) for t, x in found.items()))
    assert set(found) == {
        "TERMINAL STRIP X12",
        "24VDC SUPPLY -K5",
        "K1-X2",
        "A1K52",
        "SLANTED KF-12",
        "MOTOR FEEDER PANEL NUMBER 1234567890",
    }
    assert found["A1K52"]["reading"] == "up"
    assert found["SLANTED KF-12"]["angle"] == pytest.approx(340, abs=2)
    assert all(line["method"] == "scan" and line["conf"] <= 0.8 for line in region["lines"])
    assert region["truncated"] is False
