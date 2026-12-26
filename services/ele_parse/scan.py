"""Read the text of regions of a page from its picture (LLD 3.1.4, "scan"): for what the
isolation of drawn lines cannot reach. Runs ONLY inside a child, after ``lockdown.seal``; it
imports NumPy, and PyMuPDF where the page is drawn.

* Each region, cut to the page, is drawn at 200 dpi and looked at in tiles of 960 pixels that
  overlap by 96. A request has ``MAX_TILES`` tiles, taken in the order of its regions and row by
  row; a region that loses tiles is ``truncated``.
* The detector (PP-OCR, a DB model) gives a map of where text is. ``boxes_of`` turns it into
  boxes with NumPy (``inc-2/pr-c/design.md`` 7.1, no OpenCV): the connected parts above
  ``THRESHOLD``, the smallest rectangle around each, grown by ``UNCLIP_RATIO``.
* Two boxes that a tile's edge cut out of one line become one (``merge_cut``). Each box is cut
  out of the picture, turned level, and read by the recogniser as an isolated line is. A box that
  stands upright is read upwards and downwards, and judged as a vertical drawn line is
  (``recognize.either_way``).
* The same text found twice is kept once (``unique``): of a box inside another that reads a part
  of its text, the outer one; of other boxes that overlap by half and read alike, or lie one in
  the other, the surer.

A line's confidence is the recogniser's times ``scan_confidence_factor``: a scan is always below
an isolated line that was read as surely. ``doubtful`` is true on a line the direction rule held
back (``recognize.either_way``). Text read from a drawing is returned to the caller and
goes nowhere else: nothing here logs.
"""

from __future__ import annotations

import importlib
import json
import math
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

import numpy as np

from services.ele_parse import contract, frames, lines, recognize

DPI: Final = 200.0
SCALE: Final = DPI / 72.0  # pixels per point
TILE_PX: Final = 960
OVERLAP_PX: Final = 96
MAX_TILES: Final = 40  # of one request
THRESHOLD: Final = 0.3  # of the detector's map
BOX_THRESHOLD: Final = 0.5  # the mean of the map over a box
UNCLIP_RATIO: Final = 1.6
MIN_SIDE_PX: Final = 3.0  # of the rectangle around a part, before it is grown
MAX_CANDIDATES: Final = 1_000  # boxes of one tile
MAX_LINES: Final = 1_000  # boxes of one request that are read
MAX_CHARS: Final = 16_000  # per-character records of one answer
_MULTIPLE: Final = 32  # the detector takes sides that are multiples of this
_WHITE: Final = 255
_DARK: Final = 128
_UPRIGHT: Final = 1.5  # a box this much higher than wide holds text that stands upright
_SNAP_DEG: Final = 2.0
_QUARTER: Final = 90
_TURN: Final = 360.0
_SAME_LINE_SHIFT: Final = 0.5  # times the height: the centres of two halves of a line
_SAME_LINE_GAP: Final = 0.5  # times the height
_HEIGHTS: Final = (0.6, 1.67)
_LEVEL_COS: Final = math.cos(math.radians(5.0))
_LONG: Final = 2.0  # a box longer than this times its height has a direction of its own
_SAME_IOU: Final = 0.5
_INSIDE: Final = 0.9  # of the smaller box: it is "contained"
# of the boxes one lies in, no more than this are told apart
_MOST_HOLDERS: Final = 32
_MAX_CROP_PX: Final = 8 * recognize.MAX_WIDTH_PX
_CUT_FROM_PX: Final = recognize.MAX_WIDTH_PX // 2
_SPACE_PX: Final = 14  # a blank this wide, at 48 pixels of height, is a space between words
_ANSWER_ROOM: Final = 1_024  # the wrapper of the child around the result

Array = np.ndarray[Any, Any]
Box = tuple[float, float, float, float]


# --------------------------------------------------------------------------------------- the boxes
@dataclass(frozen=True, slots=True)
class Rect:
    """A rectangle in pixels: ``(ux, uy)`` is its reading direction, ``length`` along it and
    ``height`` across."""

    cx: float
    cy: float
    ux: float
    uy: float
    length: float
    height: float

    def corners(self) -> Array:
        """Top left, top right, bottom right, bottom left as its text sees them."""
        along = np.array([self.ux, self.uy]) * self.length / 2
        down = np.array([-self.uy, self.ux]) * self.height / 2
        centre = np.array([self.cx, self.cy])
        return np.asarray(
            [
                centre - along - down,
                centre + along - down,
                centre + along + down,
                centre - along + down,
            ]
        )

    @property
    def upright(self) -> bool:
        return abs(self.uy) > abs(self.ux)

    def turned(self) -> Rect:
        """The same place read the other way round."""
        return Rect(self.cx, self.cy, -self.ux, -self.uy, self.length, self.height)


def _oriented(cx: float, cy: float, ex: float, ey: float, one: float, two: float) -> Rect:
    """The rectangle with side ``one`` along ``(ex, ey)`` and ``two`` across, turned to read:
    along its more level side, left to right, unless it stands upright, then upwards."""
    if abs(ex) < abs(ey):
        ex, ey, one, two = -ey, ex, two, one
    if ex < 0:
        ex, ey = -ex, -ey
    if two >= _UPRIGHT * one:
        ex, ey, one, two = ey, -ex, two, one
    return Rect(cx, cy, ex + 0.0, ey + 0.0, one, two)


def _runs(binary: Array) -> tuple[Array, Array, Array]:
    """``(row, start, stop)`` of the runs of set pixels of each row, in that order."""
    padded = np.zeros((binary.shape[0], binary.shape[1] + 2), dtype=np.int8)
    padded[:, 1:-1] = binary
    step = np.diff(padded, axis=1)
    row, start = np.nonzero(step == 1)
    _row, stop = np.nonzero(step == -1)
    return row, start, stop


def _labels(row: Array, start: Array, stop: Array, width: int) -> Array:
    """The connected part (8 neighbours) of every run, numbered from 0 in scan order."""
    key = width + 2
    above = (row - 1) * key
    first = np.searchsorted(row * key + stop, above + start, side="left")
    last = np.searchsorted(row * key + start, above + stop, side="right")
    counts = np.maximum(last - first, 0)
    mine = np.repeat(np.arange(len(row)), counts)
    theirs = lines.ranges(first, counts)
    label = lines.components(len(row), mine, theirs)
    return np.asarray(np.unique(label, return_inverse=True)[1]).reshape(-1)


def _hull(points: list[tuple[float, float]]) -> Array:
    """The convex hull (monotone chain) of ``points``."""
    points = sorted(set(points))

    def half(run: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
        kept: list[tuple[float, float]] = []
        for x, y in run:
            while len(kept) > 1:
                (ax, ay), (bx, by) = kept[-2], kept[-1]
                if (bx - ax) * (y - ay) - (by - ay) * (x - ax) > 0:
                    break
                kept.pop()
            kept.append((x, y))
        return kept[:-1]

    return np.asarray(half(points) + half(points[::-1]), dtype=np.float64)


def _smallest(hull: Array) -> tuple[float, float, float, float, float, float]:
    """``(cx, cy, ex, ey, along, across)`` of the smallest rectangle around a convex hull: one of
    its sides lies on an edge of the hull."""
    edges = np.roll(hull, -1, axis=0) - hull
    edges /= np.hypot(edges[:, 0], edges[:, 1])[:, None]
    normals = np.stack([-edges[:, 1], edges[:, 0]], axis=1)
    along, across = hull @ edges.T, hull @ normals.T  # (points, edges)
    one = along.max(axis=0) - along.min(axis=0)
    two = across.max(axis=0) - across.min(axis=0)
    best = int((one * two).argmin())
    middle_along = (along[:, best].max() + along[:, best].min()) / 2
    middle_across = (across[:, best].max() + across[:, best].min()) / 2
    centre = edges[best] * middle_along + normals[best] * middle_across
    return (
        float(centre[0]),
        float(centre[1]),
        float(edges[best, 0]),
        float(edges[best, 1]),
        float(one[best]),
        float(two[best]),
    )


@dataclass(frozen=True, slots=True)
class Found:
    rect: Rect  # already grown
    bounds: tuple[int, int, int, int]  # x0, y0, x1, y1 of the pixels of its part, ends excluded


def boxes_of(probability: Array) -> list[Found]:
    """The boxes of one map of the detector, ``(height, width)`` in 0..1; at most
    ``MAX_CANDIDATES``, the first in scan order."""
    binary = probability > THRESHOLD
    if not binary.any():
        return []
    row, start, stop = _runs(binary)
    label = _labels(row, start, stop, binary.shape[1])
    total = np.zeros((probability.shape[0], probability.shape[1] + 1))
    np.cumsum(probability, axis=1, out=total[:, 1:])
    count = int(label.max()) + 1
    mass = np.bincount(label, total[row, stop] - total[row, start], count)
    size = np.bincount(label, stop - start, count)
    order = np.argsort(label, kind="stable")
    cuts = np.searchsorted(label[order], np.arange(count + 1))
    found: list[Found] = []
    for part in np.flatnonzero(mass >= BOX_THRESHOLD * size).tolist():
        mine = order[cuts[part] : cuts[part + 1]]
        rows, first = np.unique(row[mine], return_index=True)  # the runs are in row order
        left = np.minimum.reduceat(start[mine], first).tolist()
        right = np.maximum.reduceat(stop[mine], first).tolist()
        corners = [
            (float(x), float(y))
            for y0, x0, x1 in zip(rows.tolist(), left, right, strict=True)
            for x in (x0, x1)
            for y in (y0, y0 + 1)
        ]
        cx, cy, ex, ey, one, two = _smallest(_hull(corners))
        if min(one, two) < MIN_SIDE_PX:
            continue
        grow = one * two * UNCLIP_RATIO / (one + two)  # twice area * ratio / perimeter
        rect = _oriented(cx, cy, ex, ey, one + grow, two + grow)
        bounds = (min(left), int(rows[0]), max(right), int(rows[-1]) + 1)
        found.append(Found(rect, bounds))
        if len(found) == MAX_CANDIDATES:
            break
    return found


def _aabb(rect: Rect) -> Box:
    corners = rect.corners()
    low, high = corners.min(axis=0), corners.max(axis=0)
    return float(low[0]), float(low[1]), float(high[0]), float(high[1])


def _in_frame(rect: Rect, points: Array) -> tuple[Array, Array]:
    """``points`` along and across ``rect``, from its centre."""
    moved = points - np.array([rect.cx, rect.cy])
    return moved @ np.array([rect.ux, rect.uy]), moved @ np.array([-rect.uy, rect.ux])


def same_line(a: Rect, b: Rect) -> bool:
    """Whether ``b`` carries on the line of ``a`` (the longer of the two): level with it, about
    as high, and no farther than half a height."""
    if b.length >= _LONG * b.height and abs(a.ux * b.ux + a.uy * b.uy) < _LEVEL_COS:
        return False
    along, across = _in_frame(a, b.corners())
    height = float(across.max() - across.min())
    gap = max(float(along.min()) - a.length / 2, -a.length / 2 - float(along.max()))
    return (
        abs(float(across.max() + across.min()) / 2) <= _SAME_LINE_SHIFT * a.height
        and _HEIGHTS[0] <= height / a.height <= _HEIGHTS[1]
        and gap <= _SAME_LINE_GAP * a.height
    )


def _union(members: Sequence[Rect]) -> Rect:
    """The rectangle around ``members`` in the frame of the longest."""
    base = max(members, key=lambda r: (r.length, -r.cx, -r.cy))
    along, across = _in_frame(base, np.concatenate([r.corners() for r in members]))
    u, v = float(along.max() + along.min()) / 2, float(across.max() + across.min()) / 2
    return Rect(
        base.cx + u * base.ux - v * base.uy,
        base.cy + u * base.uy + v * base.ux,
        base.ux,
        base.uy,
        float(along.max() - along.min()),
        float(across.max() - across.min()),
    )


def merge_cut(found: Sequence[tuple[Rect, int, bool]]) -> list[Rect]:
    """``(box, tile, cut by the tile's edge)`` to boxes: a cut box is joined with every box of
    another tile that is the same line."""
    if not found:
        return []
    rects = [rect for rect, _tile, _cut in found]
    boxes = np.asarray([_aabb(rect) for rect in rects])
    tiles = np.asarray([tile for _rect, tile, _cut in found])
    first: list[int] = []
    second: list[int] = []
    for i, (rect, tile, cut) in enumerate(found):
        if not cut:
            continue
        reach = _SAME_LINE_GAP * rect.height
        near = (
            (tiles != tile)
            & (boxes[:, 0] <= boxes[i, 2] + reach)
            & (boxes[:, 2] >= boxes[i, 0] - reach)
            & (boxes[:, 1] <= boxes[i, 3] + reach)
            & (boxes[:, 3] >= boxes[i, 1] - reach)
        )
        for j in np.flatnonzero(near).tolist():
            a, b = sorted((rect, rects[j]), key=lambda r: -r.length)
            if same_line(a, b):
                first.append(i)
                second.append(j)
    label = lines.components(
        len(rects), np.asarray(first, dtype=np.int64), np.asarray(second, dtype=np.int64)
    )
    groups: dict[int, list[Rect]] = {}
    for rect, group in zip(rects, label.tolist(), strict=True):
        groups.setdefault(group, []).append(rect)
    return [members[0] if len(members) == 1 else _union(members) for members in groups.values()]


# ------------------------------------------------------------------------------------- the picture
def starts(size: int) -> list[int]:
    """Where the tiles of a side of ``size`` pixels start."""
    step = TILE_PX - OVERLAP_PX
    count = 1 if size <= TILE_PX else 1 + math.ceil((size - TILE_PX) / step)
    return [i * step for i in range(count)]


def detect(engine: recognize.Engine, tile: Array) -> list[Found]:
    """The boxes of one tile of gray bytes; white is added up to a multiple of 32."""
    if tile.min() == tile.max():  # nothing but paper
        return []
    height, width = tile.shape
    padded = np.full(
        tuple(math.ceil(side / _MULTIPLE) * _MULTIPLE for side in tile.shape),
        _WHITE,
        dtype=np.uint8,
    )
    padded[:height, :width] = tile
    values = padded.astype(np.float32) / 127.5 - 1.0  # mean and deviation of one half
    batch = np.broadcast_to(values, (1, 3, *values.shape))
    probability = engine.detect(np.ascontiguousarray(batch))
    return boxes_of(np.asarray(probability[0, 0][:height, :width], dtype=np.float64))


def crop(gray: Array, rect: Rect) -> Array:
    """The pixels of ``rect`` turned level, ``recognize.HEIGHT_PX`` high (bilinear); what lies
    outside the picture is white."""
    rows = recognize.HEIGHT_PX
    down = rows / rect.height
    width = max(1, min(math.ceil(rect.length * down), _MAX_CROP_PX))
    along = width / rect.length
    u = (np.arange(width) + 0.5) / along - rect.length / 2
    v = ((np.arange(rows) + 0.5) / down - rect.height / 2)[:, None]
    # pixel centres are at whole numbers from here on
    x = rect.cx + u * rect.ux - v * rect.uy - 0.5
    y = rect.cy + u * rect.uy + v * rect.ux - 0.5
    x0, y0 = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = x - x0, y - y0
    high, wide = gray.shape

    def at(column: Array, line: Array) -> Array:
        inside = (column >= 0) & (column < wide) & (line >= 0) & (line < high)
        values = gray[np.clip(line, 0, high - 1), np.clip(column, 0, wide - 1)]
        return np.where(inside, values, _WHITE)

    top = at(x0, y0) * (1 - fx) + at(x0 + 1, y0) * fx
    bottom = at(x0, y0 + 1) * (1 - fx) + at(x0 + 1, y0 + 1) * fx
    return np.asarray(np.rint(top * (1 - fy) + bottom * fy), dtype=np.uint8)


def split(picture: Array) -> list[tuple[int, Array, bool]]:
    """``(offset, part, a space before it)`` of a picture that is wider than the recogniser
    takes, cut in the middle of the widest blank of the second half of each part."""
    found: list[tuple[int, Array, bool]] = []
    offset, spaced = 0, False
    while picture.shape[1] - offset > recognize.MAX_WIDTH_PX:
        window = picture[:, offset + _CUT_FROM_PX : offset + recognize.MAX_WIDTH_PX].min(axis=0)
        blank = np.concatenate(([False], window >= _DARK, [False]))
        edges = np.flatnonzero(np.diff(blank.astype(np.int8)))
        if len(edges):
            widths = edges[1::2] - edges[::2]
            best = int(widths.argmax())
            cut = int(edges[2 * best]) + int(widths[best]) // 2
            gap = int(widths[best]) >= _SPACE_PX
        else:  # no blank column: where there is least ink
            cut, gap = int(window.argmax()), False
        cut = offset + _CUT_FROM_PX + max(cut, 1)
        found.append((offset, picture[:, offset:cut], spaced))
        offset, spaced = cut, gap
    found.append((offset, picture[:, offset:], spaced))
    return found


def _read(engine: recognize.Engine, gray: Array, rects: Sequence[Rect]) -> list[recognize.Read]:
    """Each box of one region read along its direction."""
    pieces: list[list[recognize.Piece]] = []
    for rect in rects:
        picture = crop(gray, rect)
        per_point = picture.shape[1] / rect.length * SCALE  # pixels of the picture per point
        pieces.append(
            [
                # the crop has no margin of its own: cancel the one ``assemble`` takes off
                recognize.Piece(
                    (), spaced, (offset + recognize.MARGIN_PX) / per_point, per_point, part
                )
                for offset, part, spaced in split(picture)
            ]
        )
    read = iter(recognize.transcribe(engine, [p.picture for mine in pieces for p in mine]))
    return [
        # the angle of a reading is not used here: the box carries it
        recognize.assemble(mine, [next(read) for _ in mine], 0, rect.length / SCALE)
        for mine, rect in zip(pieces, rects, strict=True)
    ]


def read_boxes(
    engine: recognize.Engine, gray: Array, rects: Sequence[Rect]
) -> list[tuple[Rect, recognize.Read]]:
    """Each box with what it reads; an upright box is always read upwards and downwards, and
    ``recognize.either_way`` judges the two as it does for a drawn line."""
    accept = contract.LINE_OPTIONS["min_accept_confidence"][0]
    found = list(zip(rects, _read(engine, gray, rects), strict=True))
    upright = [i for i, (rect, _read_up) in enumerate(found) if rect.upright]
    turned = [found[i][0].turned() for i in upright]
    for place, rect, down in zip(upright, turned, _read(engine, gray, turned), strict=True):
        as_drawn, up = found[place]
        # no margin (``recognize.STROKED_MARGIN``): a scan cannot know whether the text was
        # filled or stroked, and on made-up pages of both the margin stopped no wrong reading
        # that the rule without it accepted
        best = recognize.either_way(up, down, accept, 0.0)
        found[place] = (rect if down.conf > up.conf else as_drawn, best)
    return found


# ---------------------------------------------------------------------------------------- the same
def _area(polygon: Sequence[tuple[float, float]]) -> float:
    if not polygon:
        return 0.0
    pairs = zip(polygon, [*polygon[1:], polygon[0]], strict=True)
    return abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in pairs)) / 2


def overlap(a: Array, b: Array) -> float:
    """The area that two rectangles share, given their four corners in order."""
    shape = [(float(x), float(y)) for x, y in a]
    centre = b.mean(axis=0)
    for i in range(len(b)):
        (px, py), (qx, qy) = b[i - 1], b[i]
        ex, ey = qx - px, qy - py
        sign = 1.0 if ex * (centre[1] - py) - ey * (centre[0] - px) >= 0 else -1.0
        sides = [sign * (ex * (y - py) - ey * (x - px)) for x, y in shape]
        kept: list[tuple[float, float]] = []
        for j, (point, side) in enumerate(zip(shape, sides, strict=True)):
            before, was = shape[j - 1], sides[j - 1]
            if (side >= 0) != (was >= 0):
                t = was / (was - side)
                kept.append(
                    (before[0] + t * (point[0] - before[0]), before[1] + t * (point[1] - before[1]))
                )
            if side >= 0:
                kept.append(point)
        shape = kept
        if not shape:
            return 0.0
    return _area(shape)


def _alike(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def unique(found: Sequence[tuple[Array, str, float]]) -> list[int]:
    """The positions of ``(corners, text, confidence)`` that stay. First, among the boxes that lie
    in no other whose text holds theirs, surest first: two that overlap by half and read alike
    are one, and so are two of which one lies in the other. Then a box that does lie in one is a
    part of it and goes, however sure it is (a part of an identifier must not replace it), if
    that one stayed; if it did not, the part is judged like the rest."""
    corners = [item[0] for item in found]
    texts = [_alike(item[1]) for item in found]
    areas = [_area([(float(x), float(y)) for x, y in c]) for c in corners]
    boxes = np.asarray([[*c.min(axis=0), *c.max(axis=0)] for c in corners]).reshape(-1, 4)

    def near(i: int, others: Array) -> list[int]:
        meets = (
            (boxes[others, 0] < boxes[i, 2])
            & (boxes[others, 2] > boxes[i, 0])
            & (boxes[others, 1] < boxes[i, 3])
            & (boxes[others, 3] > boxes[i, 1])
        )
        return [int(j) for j in others[meets].tolist()]

    def part_of(i: int, j: int) -> bool:
        """Whether ``i`` lies in ``j`` and says only what ``j`` says too (of two that say the
        same, the smaller one, and neither of two of one size)."""
        if texts[i] not in texts[j] or (texts[i] == texts[j] and areas[i] >= areas[j]):
            return False
        return overlap(corners[i], corners[j]) >= _INSIDE * areas[i]

    every = np.arange(len(found))
    sizes = np.asarray(areas)

    def holders_of(i: int) -> set[int]:
        """The boxes ``i`` lies in, the largest first and no more than ``_MOST_HOLDERS``."""
        others = every[every != i]
        # what two boxes share is no more than what their upright outlines share
        wide = np.minimum(boxes[others, 2], boxes[i, 2]) - np.maximum(boxes[others, 0], boxes[i, 0])
        high = np.minimum(boxes[others, 3], boxes[i, 3]) - np.maximum(boxes[others, 1], boxes[i, 1])
        others = others[(wide > 0) & (high > 0) & (wide * high >= _INSIDE * areas[i])]
        held: set[int] = set()
        for j in others[np.argsort(-sizes[others], kind="stable")].tolist():
            if part_of(i, j):
                held.add(j)
                if len(held) == _MOST_HOLDERS:
                    break
        return held

    holders = [holders_of(i) for i in range(len(found))]
    kept: list[int] = []

    # a box lies in fewer boxes than any part of it does: a holder is judged before its parts
    def turn(i: int) -> tuple[int, float, float, int]:
        # past the cap the number says nothing of which holds which: the larger go first
        if len(holders[i]) == _MOST_HOLDERS:
            return _MOST_HOLDERS, -areas[i], -found[i][2], i
        return len(holders[i]), -found[i][2], -areas[i], i

    for i in sorted(range(len(found)), key=turn):
        if not holders[i].isdisjoint(kept):
            continue
        for j in near(i, np.asarray(kept, dtype=np.int64)):
            shared = overlap(corners[i], corners[j])
            if shared >= _INSIDE * min(areas[i], areas[j]):
                break
            joined = areas[i] + areas[j] - shared
            if shared >= _SAME_IOU * joined and texts[i] == texts[j]:
                break
        else:
            kept.append(i)
    return sorted(kept)


# ------------------------------------------------------------------------------------- the request
@dataclass(slots=True)
class _Region:
    id: str
    clip: Box  # points, inside the page
    width: int  # pixels
    height: int
    tiles: list[tuple[int, int]]  # where each tile it got starts
    truncated: bool


def _plan(page: Any, regions: Sequence[tuple[str, Box]]) -> list[_Region]:
    """Each region cut to the page with its share of the tiles; ``bad_range`` for one that does
    not touch the page."""
    on = page.rect
    planned: list[_Region] = []
    budget = MAX_TILES
    for name, (x0, y0, x1, y1) in regions:
        clip = (max(x0, on.x0), max(y0, on.y0), min(x1, on.x1), min(y1, on.y1))
        if clip[2] <= clip[0] or clip[3] <= clip[1]:
            raise contract.ContractError(422, contract.BAD_RANGE, "a region is outside the page")
        width = math.ceil((clip[2] - clip[0]) * SCALE)
        height = math.ceil((clip[3] - clip[1]) * SCALE)
        across, down = starts(width), starts(height)
        total = len(across) * len(down)
        take = min(total, budget)
        budget -= take
        tiles = [(across[i % len(across)], down[i // len(across)]) for i in range(take)]
        planned.append(_Region(name, clip, width, height, tiles, take < total))
    return planned


def _picture(drawn: Any, region: _Region) -> tuple[Array, float, float]:
    """The pixels of the tiles of ``region`` and the page point of their first pixel."""
    pymupdf = importlib.import_module("pymupdf")
    width = min(region.width, max(x for x, _y in region.tiles) + TILE_PX)
    height = min(region.height, max(y for _x, y in region.tiles) + TILE_PX)
    x0, y0 = region.clip[0], region.clip[1]
    pix = drawn.get_pixmap(
        matrix=pymupdf.Matrix(SCALE, SCALE),
        colorspace=pymupdf.csGRAY,
        alpha=False,
        clip=pymupdf.Rect(x0, y0, x0 + width / SCALE, y0 + height / SCALE),
    )
    gray = np.frombuffer(pix.samples_mv, dtype=np.uint8).reshape(pix.height, pix.stride)
    return gray[:, : pix.width].copy(), pix.x / SCALE, pix.y / SCALE


def near_edge(rect: Rect, at: tuple[int, int], size: tuple[int, int], region: _Region) -> bool:
    """Whether a box of the tile at ``at``, of ``size`` pixels, may be a part of a line that goes
    on past the tile: it comes within its own height of an edge inside the region. The detector's
    map fades well before the edge that cuts a line, so touching the edge is not asked."""
    x0, y0, x1, y1 = _aabb(rect)
    (x, y), (wide, high), reach = at, size, rect.height
    return (
        (x > 0 and x0 <= reach)
        or (y > 0 and y0 <= reach)
        or (x + wide < region.width - 1 and x1 >= wide - reach)
        or (y + high < region.height - 1 and y1 >= high - reach)
    )


def _boxes(engine: recognize.Engine, gray: Array, region: _Region) -> list[Rect]:
    """The boxes of a region in the pixels of its picture, in reading order."""
    candidates: list[tuple[Rect, int, bool]] = []
    for number, (x, y) in enumerate(region.tiles):
        tile = gray[y : y + TILE_PX, x : x + TILE_PX]
        if not tile.size:
            continue
        high, wide = tile.shape
        for found in detect(engine, tile):
            r = found.rect
            moved = Rect(r.cx + x, r.cy + y, r.ux, r.uy, r.length, r.height)
            candidates.append((moved, number, near_edge(found.rect, (x, y), (wide, high), region)))
    return sorted(merge_cut(candidates), key=lambda r: (_aabb(r)[1], _aabb(r)[0]))


def _angle(rect: Rect) -> float:
    """Degrees of the reading direction (90 reads upwards), a quarter turn when within one."""
    degrees = math.degrees(math.atan2(-rect.uy, rect.ux)) % _TURN
    nearest = round(degrees / _QUARTER) * _QUARTER
    return float(nearest % _TURN) if abs(degrees - nearest) <= _SNAP_DEG else round(degrees, 2)


def _line_json(
    corners: Array, rect: Rect, read: recognize.Read, confidence: float
) -> dict[str, Any]:
    """A line of the page JSON (``corners`` and the result are in the page's points)."""
    low, high = corners.min(axis=0), corners.max(axis=0)
    angle = _angle(rect)
    reading = None
    if rect.upright:
        reading = "up" if rect.uy < 0 else "down"
    return {
        "source": "ocr",
        "method": "scan",
        "text": "".join(char["c"] for char in read.chars)[: recognize.MAX_TEXT_CHARS],
        "box": [round(float(v), 2) for v in (*low, *high)],
        "quad": [round(float(v), 2) + 0.0 for v in corners.reshape(-1)],
        "angle": angle,
        "height": round(rect.height / SCALE, 2),
        "conf": confidence,
        "doubtful": read.doubtful,
        "chars": read.chars,
        "spans": [],
        "prims": [],
        "reading": reading,
    }


def _size(value: object) -> int:
    return len(json.dumps(value, sort_keys=True, separators=(",", ":")))


def fit(result: dict[str, Any], limit: int) -> dict[str, Any]:
    """``result`` within ``limit`` bytes of JSON: the last lines lose their per-character records
    and then the lines themselves, and their regions say ``truncated``."""
    size = _size(result)
    for keep_lines in (True, False):
        for region in reversed(result["regions"]):
            for place in range(len(region["lines"]) - 1, -1, -1):
                if size <= limit:
                    return result
                line = region["lines"][place]
                if not keep_lines:
                    size -= _size(line) + 1
                    del region["lines"][place]
                elif line["chars"]:
                    size -= _size(line["chars"]) - 2
                    line["chars"] = []
                region["truncated"] = True
    return result


def scan_page(
    document: Any,
    number: int,
    regions: Sequence[tuple[str, Box]],
    engine: recognize.Engine,
    factor: float,
) -> dict[str, Any]:
    """The answer of ``scan`` for page ``number`` (from 1, checked by the caller)."""
    page = document[number - 1]
    planned = _plan(page, regions)  # every region is judged before any is drawn
    drawn = page.get_displaylist()  # the page is interpreted once, however many regions
    line_room, char_room, index = MAX_LINES, MAX_CHARS, 0
    answered: list[dict[str, Any]] = []
    for region in planned:
        truncated = region.truncated
        emitted: list[dict[str, Any]] = []
        rects: list[Rect] = []
        if region.tiles and line_room > 0:
            gray, left, top = _picture(drawn, region)
            rects = _boxes(engine, gray, region)
            truncated = truncated or len(rects) > line_room
            rects = rects[:line_room]
            line_room -= len(rects)
        else:
            truncated = True
        if rects:
            found = [
                (np.asarray(rect.corners() / SCALE + np.array([left, top])), rect, read)
                for rect, read in read_boxes(engine, gray, rects)
                if read.chars
            ]
            keep = unique(
                [(c, "".join(x["c"] for x in read.chars), read.conf) for c, _r, read in found]
            )
            for corners, rect, read in (found[i] for i in keep):
                line = _line_json(corners, rect, read, round(read.conf * factor, 4))
                if len(line["chars"]) > char_room:
                    line["chars"], truncated = [], True
                char_room -= len(line["chars"])
                emitted.append(line)
        emitted.sort(key=lambda line: (line["box"][1], line["box"][0]))
        for line in emitted:
            line["i"] = index
            index += 1
        answered.append({"id": region.id, "lines": emitted, "truncated": truncated})
    result = {"schema": contract.SCHEMA_V2, "page": number, "regions": answered}
    return fit(result, frames.MAX_SCAN_ANSWER - _ANSWER_ROOM)
