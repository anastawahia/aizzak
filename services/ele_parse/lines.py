"""Text drawn as strokes: find the lines, the bubbles and what is left (LLD 3.1.4, steps 1 to 7
and 11). Runs ONLY inside a child, and only when recognition is asked for (it imports NumPy).

``isolate`` reads the primitive columns of one page (``primitives.Table.columns``) and nothing
else. A *stroke* is a straight segment: a line, a side of a rectangle or quad, or one of the eight
chords of a curve, of a primitive no larger than ``max_stroke_pt``. Strokes that touch make a
*group* (a glyph, a mark, or a drawing); groups that follow each other in a direction make a line.

A line's *frame* for the angle of its text: ``along`` grows in reading direction and ``across``
grows downwards from the text's own point of view, so height is always the ``across`` extent.

A line that may be missing a part (a drawing of a character's size left at one of its ends) is
``doubtful``: it is read, and never accepted.

Deterministic: every order is total and every tie goes to the smallest index. Bounded: past
``MAX_STROKES`` or ``MAX_DRAWN``, or when the strokes are piled so that looking for neighbours
would not end (``MAX_CELL_ENTRIES``, ``MAX_PAIRS``), no line is isolated and ``truncated`` says
so.
"""

from __future__ import annotations

import gc
import math
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from itertools import combinations, pairwise
from typing import Any, Final

import numpy as np

from services.ele_parse.contract import (
    FLAG_FILL,
    FLAG_STROKE,
    KIND_CLOSED,
    KIND_CURVE,
    KIND_LINE,
    KIND_QUAD,
    KIND_RECT,
)

MAX_STROKES: Final = 200_000  # candidate strokes of one page
MAX_DRAWN: Final = 2_000_000  # strokes of any primitive that are looked at around them
MAX_CELL_ENTRIES: Final = 6_000_000  # (stroke, grid cell) entries of the glyph grid
MAX_PAIRS: Final = 30_000_000  # neighbours examined in one search
MAX_SAMPLES: Final = 4_000_000  # points walked along drawings to judge lone glyphs
_CHUNK: Final = 1_000_000
_HUNDREDTHS: Final = 100.0
_CHORDS: Final = 8
_CELL_PT: Final = 2.0
_UNCOVERED_CELL_PT: Final = 24.0
MAX_BUBBLES: Final = 2_000
MAX_UNCOVERED: Final = 64

_DEVIATION_PT: Final = 0.15  # off the straight line, for a dashed line
_TOUCH_PT: Final = 0.2  # a stroke's end on a wire's end
_EQUAL: Final = 0.15  # dashes and gaps are equal within this
_MIN_DASHES: Final = 4
_DASH_SPAN: Final = 3.0  # times line_height_max
_LONG: Final = 4.0  # times line_height_max: a wire
_BUBBLE_STROKES: Final = 8
_LOOP_DEGREE: Final = 2
_NOT_A_POINT_PT: Final = 0.1
_ROUNDNESS: Final = 0.08  # deviation of the radius over its mean
_BUBBLE_MIN: Final = 0.6  # diameter, times line_height_max
_BUBBLE_MAX: Final = 6.0
_HEIGHT_RATIO: Final = (0.6, 1.6)
# the centre of the next glyph is at least this far along, times the lower height: side by side
# letters seen from the side are not a line
_ADVANCE: Final = 0.2
# the safety net looks at drawings up to this many times line_height_max: a letter above the range
_TALL: Final = 3.0
# a line this short along itself, times its height, may be a fragment of a text that reads another
# way or is out of the size range: the safety net then looks over and under it too, and as far as
# the letter gap of a large drawing at its ends
_FRAGMENT: Final = 2.5
# such a drawing is at least this thick, times the line's height (over or under) or its own (at an
# end): a contact's bars or a ground symbol are flat and are no letters
_THICK: Final = 0.3
# glyphs of a line are on average not longer along it than they are high; past this factor the
# chain is a column of upright glyphs read sideways
_LYING: Final = 1.25
# a mark stands at most this far over or under the characters of its line, times their height
_MARK_OFF: Final = 0.4
# a bare segment over or under a character may be its dash, turned, up to this times its height
_DASH_STACKED: Final = 0.7
# a glyph of more filled paths than this is not looked at for stacking
_MOST_PATHS: Final = 8
_TWO: Final = 2
# a rectangle that lies under this much of a glyph is its background
_MOSTLY: Final = 0.7
# a glyph with more rings times paths than this is not compared: its line is doubtful
_MOST_RINGED: Final = 4096
_MOST_STUBS: Final = 8  # primitives of a wire beyond the circle at an end of a line
# a path of at least this many curves may be a ring around characters
_RING_CURVES: Final = 3
# two lines that share this much of the lower one, across, can be beside each other
_SHARED: Final = 0.3
# two paths of one glyph that share at most this of the lower one, across, are stacked
_STACKED: Final = 0.25
# a level segment this far under every other stroke of its line is no piece of it
_DETACHED_PT: Final = 1.0
_HALF_TURN: Final = 180
# a border between two labels stands at least this far past them on both sides
_PAST_PT: Final = 0.5
_PAST: Final = 0.06  # times the line's height, when that is more
# the share of a line's primitives that end at its baseline or above it: tails are fewer
_BASE_SHARE: Final = 0.85
# a separator covers the characters' height up to this much of it
_SHORT_OF: Final = 0.1
_THIN_PT: Final = 1.2  # the widest filled bar that is a ruling
_AT_PT: Final = 0.2  # a stroke this near a segment touches it
# a round loop: its box near a square, and at least this many chords
_SQUARE: Final = 0.2
_ROUND_CHORDS: Final = 8
_DOT_MIN_PT: Final = 0.8
# a round loop this unlike its line in height differs from the characters, plainly so past the
# second pair
_ROUND_SIZE: Final = (0.85, 1.15)
_ROUND_SIZE_PLAIN: Final = (0.75, 1.35)
_ROUND_DROP: Final = 0.15  # off the others' baseline, times the line's height
_ROUND_GAP: Final = 0.3  # further from the others than this times the height, and than they are
_WIRE_PT: Final = 0.5  # a wire this near a round loop is attached to it
# a segment that reaches this far past the rest of its line, times the rest's extent, sticks out
_STICKS_OUT: Final = 0.1
# two lines whose boxes share more than this along both axes cross each other
_CROSSED_PT: Final = 0.3
# a line of more glyphs than this is not looked through for a box around some of them
_MOST_FRAMED: Final = 64
# two filled outlines that touch are one glyph when one is smaller than this, times the lowest
# line height (a part of a glyph, a dot), or their boxes share this much of the smaller one
_PART: Final = 0.6
_ONE_GLYPH: Final = 0.5
_MARK_REACH: Final = 0.6  # times the line's height
# the largest mark, whatever ``glyph_max_pt`` allows a character: a longer flat stroke is a wire
_MARK_MAX_PT: Final = 14.0
# past this size a stroked shape is a character only with a letter's proportions, at most this
# much wider than high (a W is 1.45): a symbol beside a text must not join its chain and spoil
# it. Filled outlines that touch are one wider shape, and stay
_WIDE_PT: Final = 14.0
_LETTER_WIDE: Final = 1.6
# a single straight segment at an end of a line is a character only if it is no higher than the
# other characters times this, and, lying along the line, no longer than this times its height
_BAR_HIGH: Final = 1.15
_DASH_LONG: Final = 0.9
# a flat drawing left at an end of a line may be its dash or colon from this length, times the
# line's height, up to _DASH_LONG
_DASH_SHORT: Final = 0.08
# a "character" this much thinner along the line than it is high is a bar; a chain of at most
# this many bars may be the bars of a sign of the text beside it
_BAR: Final = 0.35
_BARS_MAX: Final = 3
# a plain rectangle up to this thin, standing alone, is a dash and not a turned letter
_PLAIN_BAR: Final = 0.6
# a rectangle or quad larger than this, alone in its path, is a stroke of text only when it is a
# bar (``_BAR``): a drawn box is no character
_BOX_PT: Final = 12.0
# a filled, unstroked circle up to this many times line_height_max is the outline of a letter
# (the outer contour of an O or Q), not a bubble
_LETTER_ROUND: Final = 1.2
_CLEARANCE: Final = 0.5  # times the glyph's height, for a lone glyph
_SMALL_RECT: Final = 3.0  # times line_height_max: the sides of a box around a lone glyph
_INSIDE_PT: Final = 0.1  # how far a contained line may reach past the one that holds it
# the containers one line is compared with, so that a pile of lines stays linear
_MAX_HOLDERS: Final = 256

Box = tuple[float, float, float, float]
Array = np.ndarray[Any, Any]


@dataclass(frozen=True, slots=True)
class LineOptions:
    """The thresholds of ``options.lines`` and ``options.angles`` (LLD 3.2.5); points."""

    max_stroke_pt: float = 18.0
    line_height_min: float = 5.0
    line_height_max: float = 16.0
    glyph_join_pt: float = 0.6
    glyph_min_pt: float = 0.8
    glyph_max_pt: float = 24.0
    gap_ratio: float = 0.9
    overlap_ratio: float = 0.6
    word_gap_ratio: float = 0.45
    column_gap_ratio: float = 2.2
    uncovered_min_strokes: int = 12
    angles: tuple[int, ...] = (0, 90)


@dataclass(frozen=True, slots=True)
class TextLine:
    angle: int  # 0, 90 (reads upwards), 180, 270 (reads downwards)
    box: Box  # points, displayed page space
    height: float  # median height of its glyphs, across the line
    prims: tuple[int, ...]  # rows of the primitive table, ascending; in no other line
    words: tuple[Box, ...]  # in reading order
    # a drawing of a character's size stands at an end of the line and is in no line: the text
    # may be incomplete, and must not be accepted
    doubtful: bool = False


@dataclass(frozen=True, slots=True)
class Bubble:
    cx: float
    cy: float
    r: float
    prims: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Region:
    box: Box
    strokes: int


@dataclass(frozen=True, slots=True)
class Isolation:
    lines: tuple[TextLine, ...]
    bubbles: tuple[Bubble, ...]
    uncovered: tuple[Region, ...]
    strokes: int  # candidate strokes
    covered: float  # the share of them that is in a line, 0..1
    truncated: bool  # a bound was met: there are no lines


class _Overload(Exception):
    """A bound of the module was met."""


# -------------------------------------------------------------------------------------- strokes
@dataclass(slots=True)
class _Strokes:
    """Segments in points, in the order of their primitive row; ``box`` per primitive row."""

    a: Array  # (n, 2) start
    b: Array  # (n, 2) end
    prim: Array  # (n,) row of the primitive
    curve: Array  # (n,) bool: a chord of a curve

    def take(self, keep: Array) -> _Strokes:
        return _Strokes(self.a[keep], self.b[keep], self.prim[keep], self.curve[keep])

    @property
    def count(self) -> int:
        return len(self.prim)

    @property
    def length(self) -> Array:
        return np.asarray(np.hypot(*(self.b - self.a).T))


def _column(columns: Mapping[str, Sequence[int]], name: str) -> Array:
    return np.asarray(columns[name], dtype=np.float64)


def _corners(columns: Mapping[str, Sequence[int]]) -> Array:
    """``(rows, 4, 2)``: x0y0, x1y1, c0, c1 of every primitive in points."""
    names = (("x0", "y0"), ("x1", "y1"), ("cx0", "cy0"), ("cx1", "cy1"))
    pairs = [np.stack([_column(columns, x), _column(columns, y)], axis=1) for x, y in names]
    return np.stack(pairs, axis=1) / _HUNDREDTHS


def _extent(kind: Array, corners: Array) -> Array:
    """The largest side of each primitive's box (a curve's includes its control points)."""
    wide = (kind == KIND_CURVE) | (kind == KIND_QUAD)
    used = np.where(wide[:, None, None], corners, corners[:, [0, 1, 0, 1]])
    return np.asarray((used.max(axis=1) - used.min(axis=1)).max(axis=1))


def _segments(kind: Array, corners: Array, rows: Array) -> _Strokes:
    """The segments of the primitives ``rows``."""
    starts: list[Array] = []
    ends: list[Array] = []
    owners: list[Array] = []
    curves: list[Array] = []

    def add(owner: Array, a: Array, b: Array, curve: bool = False) -> None:
        starts.append(a)
        ends.append(b)
        owners.append(owner)
        curves.append(np.full(len(owner), curve))

    line = rows[kind[rows] == KIND_LINE]
    add(line, corners[line, 0], corners[line, 1])
    rect = rows[kind[rows] == KIND_RECT]
    low, high = corners[rect, 0], corners[rect, 1]
    top_right = np.stack([high[:, 0], low[:, 1]], axis=1)
    bottom_left = np.stack([low[:, 0], high[:, 1]], axis=1)
    for a, b in ((low, top_right), (top_right, high), (high, bottom_left), (bottom_left, low)):
        add(rect, a, b)
    quad = rows[kind[rows] == KIND_QUAD]
    for first, second in ((0, 1), (1, 3), (3, 2), (2, 0)):
        add(quad, corners[quad, first], corners[quad, second])
    curve = rows[kind[rows] == KIND_CURVE]
    if len(curve):
        p0, p3, p1, p2 = (corners[curve, i] for i in range(4))
        t = np.linspace(0.0, 1.0, _CHORDS + 1)[None, :, None]
        points = (
            (1 - t) ** 3 * p0[:, None]
            + 3 * (1 - t) ** 2 * t * p1[:, None]
            + 3 * (1 - t) * t**2 * p2[:, None]
            + t**3 * p3[:, None]
        )
        add(
            np.repeat(curve, _CHORDS),
            points[:, :-1].reshape(-1, 2),
            points[:, 1:].reshape(-1, 2),
            curve=True,
        )
    owner = np.concatenate(owners)
    order = np.argsort(owner, kind="stable")
    return _Strokes(
        np.concatenate(starts)[order],
        np.concatenate(ends)[order],
        owner[order],
        np.concatenate(curves)[order],
    )


def _stroke_count(kind: Array, rows: Array) -> int:
    found = kind[rows]
    per_kind = ((KIND_LINE, 1), (KIND_RECT, 4), (KIND_QUAD, 4), (KIND_CURVE, _CHORDS))
    return int(sum(np.count_nonzero(found == k) * n for k, n in per_kind))


def stroke_count(columns: Mapping[str, Sequence[int]], rows: Sequence[int]) -> int:
    """The strokes of the primitives ``rows``."""
    kind = np.asarray(columns["kind"], dtype=np.int64)
    return _stroke_count(kind, np.asarray(rows, dtype=np.int64))


# ------------------------------------------------------------------------------------ neighbours
def ranges(starts: Array, counts: Array) -> Array:
    """``starts[0] .. starts[0]+counts[0]-1, starts[1] ..``, concatenated."""
    total = int(counts.sum())
    shift = np.repeat(starts - np.concatenate(([0], np.cumsum(counts)[:-1])), counts)
    return np.asarray(shift + np.arange(total))


def _chunks(counts: Array) -> list[tuple[int, int]]:
    """Slices of ``counts`` that add up to about ``_CHUNK`` each."""
    total = np.cumsum(counts)
    if not len(total) or total[-1] > MAX_PAIRS:
        if len(total):
            raise _Overload
        return []
    cuts = np.searchsorted(total, np.arange(_CHUNK, int(total[-1]), _CHUNK), side="right")
    edges = np.unique(np.concatenate(([0], cuts, [len(counts)])))
    return [(int(i), int(j)) for i, j in pairwise(edges)]


def _key(x: Array, y: Array) -> Array:
    return np.asarray(x.astype(np.int64) * (1 << 32) + y.astype(np.int64))


def _cells(low: Array, high: Array, size: float) -> tuple[Array, Array, Array, Array]:
    """``(item, cell key, first cell x, first cell y)`` for every cell each box covers."""
    first = np.floor(low / size).astype(np.int64)
    span = np.floor(high / size).astype(np.int64) - first + 1
    counts = span[:, 0] * span[:, 1]
    if int(counts.sum()) > MAX_CELL_ENTRIES:
        raise _Overload
    item = np.repeat(np.arange(len(low)), counts)
    offset = ranges(np.zeros(len(low), dtype=np.int64), counts)
    x = first[item, 0] + offset % span[item, 0]
    y = first[item, 1] + offset // span[item, 0]
    return item, _key(x, y), first[:, 0], first[:, 1]


def components(count: int, a: Array, b: Array, labels: Array | None = None) -> Array:
    """The smallest member of each item's connected component under the pairs ``a[i] - b[i]``."""
    parent = np.arange(count) if labels is None else labels
    while len(a):
        first, second = parent[a], parent[b]
        differ = first != second
        a, b, first, second = a[differ], b[differ], first[differ], second[differ]
        if not len(a):
            break
        low = np.minimum(first, second)
        np.minimum.at(parent, first, low)
        np.minimum.at(parent, second, low)
        while True:
            jumped = parent[parent]
            if np.array_equal(jumped, parent):
                break
            parent = jumped
    return parent


def _to_segment(point: Array, a: Array, b: Array) -> Array:
    """The distance of each point to its segment."""
    along = b - a
    squared = (along**2).sum(axis=1)
    t = np.clip(((point - a) * along).sum(axis=1) / np.where(squared > 0, squared, 1.0), 0, 1)
    return np.asarray(np.hypot(*(point - a - t[:, None] * along).T))


def _cross(a: Array, b: Array) -> Array:
    return np.asarray(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])


def _near(strokes: _Strokes, i: Array, j: Array, limit: float) -> Array:
    """Whether segments ``i`` and ``j`` cross or come within ``limit``."""
    a, b, c, d = strokes.a[i], strokes.b[i], strokes.a[j], strokes.b[j]
    crossing = (_cross(b - a, c - a) * _cross(b - a, d - a) < 0) & (
        _cross(d - c, a - c) * _cross(d - c, b - c) < 0
    )
    closest = np.minimum(
        np.minimum(_to_segment(a, c, d), _to_segment(b, c, d)),
        np.minimum(_to_segment(c, a, b), _to_segment(d, a, b)),
    )
    return np.asarray(crossing | (closest <= limit))


@dataclass(slots=True)
class _Ink:
    """What of each stroke's path says whether two strokes that touch are one glyph."""

    path: Array  # per stroke, its path
    filled: Array  # per stroke, its path is filled
    low: Array  # per stroke, the box of its path
    high: Array
    whole: Array  # per stroke, its path is large enough to be a letter of its own
    box: Array  # per stroke, its path is one rectangle or quad and nothing else

    def one_glyph(self, a: Array, b: Array) -> Array:
        """A filled outline is no part of a stroked drawing that touches it (a wire, a border),
        and two letters of filled text that touch are two letters: their outlines are joined
        only when one is a small part or the boxes lie in each other by half."""
        shared = np.clip(
            np.minimum(self.high[a], self.high[b]) - np.maximum(self.low[a], self.low[b]), 0, None
        ).prod(axis=1)
        smaller = np.minimum(
            (self.high[a] - self.low[a]).prod(axis=1), (self.high[b] - self.low[b]).prod(axis=1)
        )
        apart = self.whole[a] & self.whole[b] & (shared < _ONE_GLYPH * smaller)
        boxed = (self.box[a] & self._holds(a, b)) | (self.box[b] & self._holds(b, a))
        return np.asarray(
            ~boxed  # what stands wholly in a small box is no part of the box
            & (self.filled[a] == self.filled[b])
            & ((self.path[a] == self.path[b]) | ~(self.filled[a] & apart))
        )

    def _holds(self, a: Array, b: Array) -> Array:
        """Whether most of the path of ``b`` lies in the smaller-than-it path box of ``a``."""
        own = np.clip(self.high[b] - self.low[b], _INSIDE_PT, None)
        shared = np.clip(
            np.minimum(self.high[a], self.high[b]) - np.maximum(self.low[a], self.low[b]),
            0,
            None,
        )
        return np.asarray((np.minimum(shared, own) / own).prod(axis=1) >= _MOSTLY) & np.asarray(
            own.prod(axis=1) < (self.high[a] - self.low[a]).prod(axis=1)
        )


def _ink(strokes: _Strokes, path: Array, kind: Array, filled: Array, options: LineOptions) -> _Ink:
    _, number = np.unique(path[strokes.prim], return_inverse=True)
    count = int(number.max()) + 1
    low, high = np.full((count, 2), np.inf), np.full((count, 2), -np.inf)
    np.minimum.at(low, number, np.minimum(strokes.a, strokes.b))
    np.maximum.at(high, number, np.maximum(strokes.a, strokes.b))
    whole = (high - low).max(axis=1) >= _PART * options.line_height_min
    of_path = np.bincount(path[kind != KIND_CLOSED], minlength=int(path.max()) + 1)
    box = np.isin(kind, (KIND_RECT, KIND_QUAD)) & (of_path[path] == 1)
    prim = strokes.prim
    return _Ink(number, filled[prim], low[number], high[number], whole[number], box[prim])


def _groups(strokes: _Strokes, join: float, ink: _Ink) -> Array:
    """Step 2: a group label per stroke, strokes within ``join`` of each other together."""
    low = np.minimum(strokes.a, strokes.b) - join / 2
    high = np.maximum(strokes.a, strokes.b) + join / 2
    item, key, first_x, first_y = _cells(low, high, _CELL_PT)
    order = np.lexsort((item, key))
    item, key = item[order], key[order]
    ends = np.searchsorted(key, key, side="right")
    counts = ends - np.arange(len(key)) - 1
    labels = np.arange(strokes.count)
    for start, stop in _chunks(counts):
        here = np.arange(start, stop)
        i = np.repeat(here, counts[start:stop])
        j = ranges(here + 1, counts[start:stop])
        a, b = item[i], item[j]
        # a pair is looked at in one cell only: the first that both boxes cover
        shared = _key(np.maximum(first_x[a], first_x[b]), np.maximum(first_y[a], first_y[b]))
        keep = (shared == key[i]) & np.all((low[a] <= high[b]) & (low[b] <= high[a]), axis=1)
        a, b = a[keep], b[keep]
        apart = labels[a] != labels[b]
        a, b = a[apart], b[apart]
        close = ink.one_glyph(a, b) & _near(strokes, a, b, join)
        labels = components(strokes.count, a[close], b[close], labels)
    return labels


def _plain(strokes: _Strokes, group: Array, low: Array, high: Array) -> Array:
    """Per group, whether all its strokes lie on the edges of its box: a bar or a frame."""
    on = [np.abs(end - edge[group]) <= _INSIDE_PT for end in (strokes.a, strokes.b)
          for edge in (low, high)]  # fmt: skip
    a_low, a_high, b_low, b_high = on
    along_edge = ((a_low & b_low) | (a_high & b_high)).any(axis=1)
    plain = np.ones(len(low), dtype=bool)
    np.logical_and.at(plain, group, along_edge)
    return plain


def _counters(
    strokes: _Strokes, group: Array, low: Array, high: Array, path: Array, options: LineOptions
) -> Array:
    """A group label per group: a group whose box lies in the box of a larger group of its own
    path follows it (the inner contour of a filled ``0``), so that it is neither before nor after
    anything on a line. A number in a drawn box or symbol is of another path and stays a number
    of its own. ``path`` is per primitive row."""
    count = len(low)
    size = high - low
    fits = (size.max(axis=1) <= options.glyph_max_pt) & (
        size.min(axis=1) <= options.line_height_max
    )
    rows = np.flatnonzero(fits)
    labels = np.arange(count)
    if len(rows) <= 1:
        return labels
    of_path = np.unique(np.column_stack([group, path[strokes.prim]]), axis=0)
    paths: dict[int, set[int]] = {}
    for member, number in of_path.tolist():
        paths.setdefault(member, set()).add(number)
    order = rows[np.lexsort((rows, -(size[rows, 0] * size[rows, 1])))]
    cell = options.glyph_max_pt
    boxes = np.concatenate([low, high], axis=1).tolist()
    holders: dict[tuple[int, int], list[int]] = {}
    looked = 0
    for index in order.tolist():
        x0, y0, x1, y1 = boxes[index]
        found = holders.get((math.floor(x0 / cell), math.floor(y0 / cell)), [])
        looked += len(found) + 1
        if looked > MAX_PAIRS // 10:
            raise _Overload
        for other in found:
            a0, b0, a1, b1 = boxes[other]
            if (
                x0 >= a0 - _INSIDE_PT
                and y0 >= b0 - _INSIDE_PT
                and x1 <= a1 + _INSIDE_PT
                and y1 <= b1 + _INSIDE_PT
                and not paths[other].isdisjoint(paths[index])
            ):
                labels[index] = other
                break
        else:
            for column in range(
                math.floor((x0 - _INSIDE_PT) / cell), math.floor((x1 + _INSIDE_PT) / cell) + 1
            ):
                for row in range(
                    math.floor((y0 - _INSIDE_PT) / cell), math.floor((y1 + _INSIDE_PT) / cell) + 1
                ):
                    holders.setdefault((column, row), []).append(index)
    return labels


# ------------------------------------------------------------------ step 1: dashes and wire ends
def _on_line(strokes: _Strokes, i: Array, j: Array, limit: float) -> Array:
    """Whether both ends of segment ``j`` lie on the straight line of segment ``i``."""
    origin = strokes.a[i]
    along = strokes.b[i] - origin
    along = along / np.maximum(np.hypot(*along.T), 1e-9)[:, None]
    return np.asarray(
        (np.abs(_cross(along, strokes.a[j] - origin)) <= limit)
        & (np.abs(_cross(along, strokes.b[j] - origin)) <= limit)
    )


def _dash_links(strokes: _Strokes, rows: Array, shift: float, gap_max: float) -> Array:
    """``(k, 2)`` pairs of strokes that follow each other on one straight line: ``rows`` sorted
    by the line they lie on (direction and offset in bins, ``shift`` moving their edges) and by
    their place along it."""
    delta = strokes.b[rows] - strokes.a[rows]
    theta = np.mod(np.arctan2(delta[:, 1], delta[:, 0]) + shift * math.radians(1), math.pi)
    angle_bin = np.floor(theta / math.radians(1)).astype(np.int64) % 180
    phi = (angle_bin + 0.5 - shift) * math.radians(1)
    unit = np.stack([np.cos(phi), np.sin(phi)], axis=1)
    middle = (strokes.a[rows] + strokes.b[rows]) / 2
    offset = np.floor(_cross(unit, middle) / 0.5 + shift).astype(np.int64)
    place = (unit * middle).sum(axis=1)
    order = np.lexsort((rows, place, offset, angle_bin))
    i, j = rows[order[:-1]], rows[order[1:]]
    same = (np.diff(angle_bin[order]) == 0) & (np.diff(offset[order]) == 0)
    length = strokes.length
    gap = np.diff(place[order]) - (length[i] + length[j]) / 2
    same &= (gap > _TOUCH_PT) & (gap <= gap_max) & _on_line(strokes, i, j, _DEVIATION_PT)
    same &= np.abs(length[i] - length[j]) <= _EQUAL * np.maximum(length[i], length[j])
    return np.stack([i[same], j[same]], axis=1)


def _equal(value: float, to: float) -> bool:
    return abs(value - to) <= _EQUAL * to + 0.02


def _chain_dashes(strokes: _Strokes, links: Array, options: LineOptions) -> Array:
    """The strokes of every chain of at least four equal dashes with equal gaps and a span past
    three line heights."""
    following: dict[int, int] = dict(links.tolist())
    preceded = set(following.values())
    length = strokes.length
    middle = (strokes.a + strokes.b) / 2
    dashed: list[int] = []
    for head in sorted(set(following) - preceded):
        chain = [head]
        while chain[-1] in following:
            chain.append(following[chain[-1]])
        dashed += _dashes_of(chain, length, middle, _DASH_SPAN * options.line_height_max)
    return np.asarray(dashed, dtype=np.int64)


def _dashes_of(chain: list[int], length: Array, middle: Array, span_min: float) -> list[int]:
    lengths = length[chain]
    centres = middle[chain]
    apart = np.hypot(*np.diff(centres, axis=0).T)
    gaps = (apart - (lengths[:-1] + lengths[1:]) / 2).tolist()
    dashes = lengths.tolist()
    found: list[int] = []
    start = 0
    while start + _MIN_DASHES <= len(chain):
        stop = start + 1
        while (
            stop < len(chain)
            and _equal(dashes[stop], dashes[start])
            and _equal(gaps[stop - 1], gaps[start])
        ):
            stop += 1
        span = float(np.hypot(*(centres[stop - 1] - centres[start]))) + dashes[start]
        if stop - start >= _MIN_DASHES and span > span_min:
            found += chain[start:stop]
        start = max(stop - 1, start + 1)
    return found


def _dashed(strokes: _Strokes, group: Array, options: LineOptions) -> Array:
    """A mask of the strokes that are the dashes of a dashed line. A dash stands free: a stroke
    that touches another (``group``) is part of a glyph, however regularly it repeats (the
    upright of the 1 down a column of numbers)."""
    mask = np.zeros(strokes.count, dtype=bool)
    free = np.bincount(group, minlength=strokes.count)[group] == 1
    rows = np.flatnonzero(free & ~strokes.curve & (strokes.length > _TOUCH_PT))
    if len(rows) < _MIN_DASHES:
        return mask
    # the same segment drawn twice would break its chain: one of them is looked at
    ends = np.round(np.concatenate([strokes.a[rows], strokes.b[rows]], axis=1), 1)
    swap = (ends[:, 0] > ends[:, 2]) | ((ends[:, 0] == ends[:, 2]) & (ends[:, 1] > ends[:, 3]))
    ends[swap] = ends[swap][:, [2, 3, 0, 1]]
    _, first, inverse = np.unique(ends, axis=0, return_index=True, return_inverse=True)
    single = rows[np.sort(first)]
    for shift in (0.0, 0.5):
        links = _dash_links(strokes, single, shift, options.max_stroke_pt)
        if len(links):
            mask[_chain_dashes(strokes, links, options)] = True
    mask[rows] = mask[rows[first]][inverse.reshape(-1)]
    return mask


def _wire_ends(strokes: _Strokes, long: _Strokes) -> Array:
    """A mask of the strokes that continue a wire: on its straight line, an end on its end."""
    mask = np.zeros(strokes.count, dtype=bool)
    if not strokes.count or not long.count:
        return mask
    ends = np.concatenate([long.a, long.b])
    cell = np.floor(ends / 0.5).astype(np.int64)
    key = _key(cell[:, 0], cell[:, 1])
    order = np.argsort(key, kind="stable")
    key = key[order]
    straight = np.flatnonzero(~strokes.curve)
    for points in (strokes.a, strokes.b):
        at = np.floor(points[straight] / 0.5).astype(np.int64)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                wanted = _key(at[:, 0] + dx, at[:, 1] + dy)
                start = np.searchsorted(key, wanted, side="left")
                counts = np.searchsorted(key, wanted, side="right") - start
                for first, stop in _chunks(counts):
                    i = np.repeat(straight[first:stop], counts[first:stop])
                    end = order[ranges(start[first:stop], counts[first:stop])]
                    wire = end % long.count
                    origin = long.a[wire]
                    along = long.b[wire] - origin
                    along = along / np.maximum(np.hypot(*along.T), 1e-9)[:, None]
                    held = np.hypot(*(points[i] - ends[end]).T) <= _TOUCH_PT
                    for other in (strokes.a[i], strokes.b[i]):
                        held &= np.abs(_cross(along, other - origin)) <= _DEVIATION_PT
                    mask[i[held]] = True
    return mask


# ------------------------------------------------------------------------------- step 3: bubbles
def _round(a: Array, b: Array, options: LineOptions) -> tuple[float, float, float] | None:
    """``(cx, cy, r)`` when the segments lie on a circle of a bubble's size."""
    points = np.concatenate([a, b])
    centre = (points.min(axis=0) + points.max(axis=0)) / 2
    radii = np.hypot(*(np.concatenate([points, (a + b) / 2]) - centre).T)
    mean = float(radii.mean())
    low, high = (k * options.line_height_max for k in (_BUBBLE_MIN, _BUBBLE_MAX))
    if not low <= 2 * mean <= high or float(radii.std()) > _ROUNDNESS * mean:
        return None
    return float(centre[0]), float(centre[1]), mean


def _loops(strokes: _Strokes) -> list[Array]:
    """Closed loops of strokes drawn apart: joined end to end, two at every joint."""
    ends = np.round(np.concatenate([strokes.a, strokes.b]) * 10).astype(np.int64)
    _, joint = np.unique(_key(ends[:, 0], ends[:, 1]), return_inverse=True)
    first, second = joint[: strokes.count], joint[strokes.count :]
    degree = np.bincount(joint)
    label = components(len(degree), first, second)[first]
    ragged = np.zeros(len(degree), dtype=bool)
    np.logical_or.at(
        ragged, label, (degree[first] != _LOOP_DEGREE) | (degree[second] != _LOOP_DEGREE)
    )
    rows = np.flatnonzero(~ragged[label])
    return _split(rows, label[rows])


def _split(rows: Array, label: Array) -> list[Array]:
    """``rows`` by ``label``, in label order, rows ascending in each."""
    if not len(rows):
        return []
    order = np.argsort(label, kind="stable")
    cuts = np.flatnonzero(np.diff(label[order])) + 1
    return np.split(rows[order], cuts)


def _bubbles(
    columns: Mapping[str, Sequence[int]], kind: Array, strokes: _Strokes, options: LineOptions
) -> list[Bubble]:
    """Step 3. A bubble is one closed path (so that text touching it does not hide it), or a
    loop of separate strokes."""
    strokes = strokes.take(strokes.length >= _NOT_A_POINT_PT)
    if not strokes.count:
        return []
    seq = np.asarray(columns["seq"], dtype=np.int64)
    closed = np.zeros(strokes.count, dtype=bool)
    closed[np.isin(seq[strokes.prim], seq[kind == KIND_CLOSED])] = True
    paths = _split(np.flatnonzero(closed), seq[strokes.prim[closed]])
    flags = np.asarray(columns["flags"], dtype=np.int64)
    letter = flags & (FLAG_FILL | FLAG_STROKE) == FLAG_FILL
    found: list[Bubble] = []
    used = np.zeros(len(kind), dtype=bool)
    loops = _loops(strokes)
    # a filled path that draws more than the one circle is a letter and its counter
    path_of = seq[strokes.prim]
    drawn = np.bincount(path_of)
    closed_loops = np.bincount([int(path_of[rows[0]]) for rows in loops], minlength=len(drawn))
    for group in (paths, loops):
        for rows in group:
            if len(rows) < _BUBBLE_STROKES or used[strokes.prim[rows]].any():
                continue
            circle = _round(strokes.a[rows], strokes.b[rows], options)
            if circle is None:
                continue
            prims = np.unique(strokes.prim[rows])
            number = path_of[rows[0]]
            countered = (flags[prims] & FLAG_FILL).all() and (
                len(rows) < drawn[number] or closed_loops[number] > 1
            )
            small = 2 * circle[2] <= _LETTER_ROUND * options.line_height_max
            if (letter[prims].all() or countered) and small:
                continue
            used[prims] = True
            found.append(Bubble(*circle, tuple(prims.tolist())))
    found.sort(key=lambda b: (b.cy, b.cx, b.prims))
    return found


# ----------------------------------------------------------------------- steps 4 to 6: the lines
def _framed(low: Array, high: Array, angle: int) -> Array:
    """``(n, 4)`` boxes in the frame of ``angle``: along low, across low, along high, across
    high."""
    x0, y0, x1, y1 = low[:, 0], low[:, 1], high[:, 0], high[:, 1]
    sides = {
        0: (x0, y0, x1, y1),
        90: (-y1, x0, -y0, x1),
        180: (-x1, -y1, -x0, -y0),
        270: (y0, -x1, y1, -x0),
    }[angle]
    return np.stack(sides, axis=1)


def _strangers(glyphs: _Glyphs) -> tuple[Array, Array]:
    """Per glyph: filled, and stroked as one straight segment. A segment is no character of a
    line of filled text, nor a filled glyph of one of segments."""
    none = np.zeros(glyphs.count, dtype=bool)
    return (
        none if glyphs.inked is None else glyphs.inked,
        none if glyphs.segment is None else glyphs.segment,
    )


def _successors(
    ends: Array,
    bands: Array,
    rows: Array,
    options: LineOptions,
    *,
    back: float,
    strangers: tuple[Array, Array] | None = None,
) -> list[tuple[int, int, float]]:
    """``(a, b, overlap)``: for each of ``rows`` its nearest neighbour further along, and each
    ``b`` taken by its nearest ``a`` only. ``ends`` holds the along-extent of every item,
    ``bands`` its across-extent (the height); ``back`` is how far before the centre of ``a`` a
    successor may begin."""
    if len(rows) <= 1:
        return []
    size = options.line_height_max * _HEIGHT_RATIO[1]
    height = bands[:, 1] - bands[:, 0]
    bucket = np.floor((bands[:, 0] + bands[:, 1]) / 2 / size).astype(np.int64)
    scale = 2**20
    value = np.round(ends[:, 0] * 100).astype(np.int64)
    key = bucket * (scale * 2**16) + value
    order = rows[np.lexsort((rows, key[rows]))]
    sorted_key = key[order]
    reach = ends[:, 1] + options.gap_ratio * height
    centre = (ends[:, 0] + ends[:, 1]) / 2
    found: list[Array] = []
    for step in (-1, 0, 1):
        base = (bucket[rows] + step) * (scale * 2**16)
        low = base + np.round((centre[rows] - back) * 100).astype(np.int64)
        high = base + np.round(reach[rows] * 100).astype(np.int64) + 1
        start = np.searchsorted(sorted_key, low, side="left")
        counts = np.maximum(np.searchsorted(sorted_key, high, side="right") - start, 0)
        for first, stop in _chunks(counts):
            a = np.repeat(rows[first:stop], counts[first:stop])
            b = order[ranges(start[first:stop], counts[first:stop])]
            if strangers is not None:  # no outline follows a bare segment, nor the reverse
                inked, segment = strangers
                alike = ~(inked[a] & segment[b] | segment[a] & inked[b])
                a, b = a[alike], b[alike]
            found.append(_fits(ends, bands, a, b, options))
    if not found:
        return []
    pairs = np.concatenate(found)  # a, b, gap, overlap
    for of, by in ((0, 1), (1, 0)):
        pairs = pairs[np.lexsort((pairs[:, by], pairs[:, 2], pairs[:, of]))]
        pairs = pairs[np.unique(pairs[:, of], return_index=True)[1]]
    return [(int(a), int(b), overlap) for a, b, _gap, overlap in pairs.tolist()]


def _fits(ends: Array, bands: Array, a: Array, b: Array, options: LineOptions) -> Array:
    """The pairs that may follow each other, as rows ``(a, b, gap, overlap)``."""
    ha, hb = bands[a, 1] - bands[a, 0], bands[b, 1] - bands[b, 0]
    smaller = np.maximum(np.minimum(ha, hb), 1e-9)
    overlap = (
        np.minimum(bands[a, 1], bands[b, 1]) - np.maximum(bands[a, 0], bands[b, 0])
    ) / smaller
    gap = ends[b, 0] - ends[a, 1]
    ratio = ha / np.maximum(hb, 1e-9)
    keep = (
        (ends[b].sum(axis=1) - ends[a].sum(axis=1) > 2 * _ADVANCE * smaller)  # no cycle
        & (gap <= options.gap_ratio * smaller)
        & (overlap >= options.overlap_ratio)
        & (ratio >= _HEIGHT_RATIO[0])
        & (ratio <= _HEIGHT_RATIO[1])
    )
    return np.stack([a[keep], b[keep], gap[keep], np.minimum(overlap[keep], 1.0)], axis=1)


@dataclass(slots=True)
class _Glyphs:
    """The groups of strokes: their boxes."""

    low: Array
    high: Array
    plain: Array | None = None  # per glyph: nothing but the edges of its own box
    filled: Array | None = None  # per glyph: every stroke of it belongs to a filled path
    inked: Array | None = None  # per glyph: some stroke of it does
    segment: Array | None = None  # per glyph: stroked, and one straight segment
    _frames: dict[int, Array] = field(default_factory=dict)

    def framed(self, angle: int) -> Array:
        """``_framed`` of every glyph, computed once for each angle."""
        if angle not in self._frames:
            self._frames[angle] = _framed(self.low, self.high, angle)
        return self._frames[angle]

    @property
    def count(self) -> int:
        return len(self.low)

    @property
    def side(self) -> Array:
        return np.asarray((self.high - self.low).max(axis=1))


@dataclass(slots=True)
class _Chain:
    angle: int
    members: list[int]  # glyphs, in reading order
    rank: tuple[bool, float, int] = (False, 0.0, 0)


def _eligible(framed: Array, glyphs: _Glyphs, options: LineOptions) -> Array:
    height = framed[:, 3] - framed[:, 1]
    shaped = (glyphs.side <= _WIDE_PT) | (framed[:, 2] - framed[:, 0] <= _LETTER_WIDE * height)
    if glyphs.filled is not None:
        shaped |= glyphs.filled
    return np.asarray(
        (glyphs.side >= options.glyph_min_pt)
        & (glyphs.side <= options.glyph_max_pt)
        & shaped
        & (height >= options.line_height_min)
        & (height <= options.line_height_max)
    )


def _chains(glyphs: _Glyphs, options: LineOptions) -> list[_Chain]:
    """Step 4: for each angle, the chains of at least two glyphs."""
    found: list[_Chain] = []
    for priority, angle in enumerate(options.angles):
        framed = glyphs.framed(angle)
        ends, bands = framed[:, [0, 2]], framed[:, [1, 3]]
        rows = np.flatnonzero(_eligible(framed, glyphs, options))
        links = _successors(
            ends, bands, rows, options, back=options.glyph_max_pt / 2, strangers=_strangers(glyphs)
        )
        following = {a: (b, overlap) for a, b, overlap in links}
        preceded = {b for _a, b, _overlap in links}
        for head in sorted(set(following) - preceded):
            members, overlaps = [head], []
            while members[-1] in following:
                member, overlap = following[members[-1]]
                members.append(member)
                overlaps.append(overlap)
            along = float((ends[members, 1] - ends[members, 0]).mean())
            across = float((bands[members, 1] - bands[members, 0]).mean())
            if along > _LYING * across:
                continue
            score = len(members) * sum(overlaps) / len(overlaps)
            rank = (along <= across, round(score, 6), -priority)
            found.append(_Chain(angle, members, rank))
    return found


def _without_bar_stacks(
    chains: list[_Chain], glyphs: _Glyphs, options: LineOptions
) -> list[_Chain]:
    """The bars of ``=`` (or of the CJK numbers two and three) stand on each other, and seen from
    the side they are a line of two or three letters ``I``. A turned chain of such bars alone is
    no line. In the first direction it is none when text of the other direction, or another such
    stack, stands beside it. Its bars are left to step 6."""
    first = options.angles[0]
    stacks: list[int] = []  # positions in ``chains`` of the stacks of the first direction
    dropped: set[int] = set()
    for place, chain in enumerate(chains):
        boxes = glyphs.framed(chain.angle)[chain.members]
        if len(chain.members) <= _BARS_MAX and np.all(
            boxes[:, 2] - boxes[:, 0] <= _BAR * (boxes[:, 3] - boxes[:, 1])
        ):
            if (chain.angle - first) % 180:
                dropped.add(place)
            else:
                stacks.append(place)
    if stacks:
        beside = 90 if first in (0, 180) else 0
        framed = glyphs.framed(beside)
        own = {g for p in stacks for g in chains[p].members}
        near = [
            g for g in np.flatnonzero(_eligible(framed, glyphs, options)).tolist() if g not in own
        ]
        items = [tuple(box) for box in framed[near].tolist()]
        items += [_union(framed[chains[p].members]) for p in stacks]
        size = options.line_height_max * (1 + options.gap_ratio) + options.glyph_max_pt
        grid: dict[tuple[int, int], list[int]] = {}
        for number, (a0, c0, a1, c1) in enumerate(items):
            grid.setdefault(
                (math.floor((a0 + a1) / 2 / size), math.floor((c0 + c1) / 2 / size)), []
            ).append(number)
        looked = 0
        for offset, place in enumerate(stacks):
            own_number = len(near) + offset
            u0, v0, u1, v1 = items[own_number]
            x = math.floor((u0 + u1) / 2 / size)
            y = math.floor((v0 + v1) / 2 / size)
            for dx, dy in ((i, j) for i in (-1, 0, 1) for j in (-1, 0, 1)):
                found = grid.get((x + dx, y + dy), ())
                looked += len(found) + 1
                if looked > MAX_PAIRS // 10:
                    raise _Overload
                for number in found:
                    a0, c0, a1, c1 = items[number]
                    height = max(c1 - c0, v1 - v0)
                    if (
                        number != own_number
                        and max(a0 - u1, u0 - a1) <= options.gap_ratio * height
                        and min(c1, v1) - max(c0, v0) >= options.overlap_ratio * (v1 - v0)
                    ):
                        dropped.add(place)
    return [chain for place, chain in enumerate(chains) if place not in dropped]


def _resolve(chains: list[_Chain]) -> list[_Chain]:
    """Step 5: each glyph goes to its best chain (upright glyphs before glyphs on their side,
    then the score, then the first angle); what is left of a chain in pieces of two or more
    stays."""
    best: dict[int, int] = {}
    order = sorted(range(len(chains)), key=lambda i: (chains[i].rank, -i), reverse=True)
    for index in order:
        for member in chains[index].members:
            best.setdefault(member, index)
    kept: list[_Chain] = []
    for index, chain in enumerate(chains):
        run: list[int] = []
        for member in (*chain.members, -1):
            if member >= 0 and best[member] == index:
                run.append(member)
                continue
            if len(run) > 1:
                kept.append(_Chain(chain.angle, run))
            run = []
    return kept


@dataclass(slots=True)
class _Line:
    angle: int
    glyphs: list[int]
    marks: list[int]
    height: float
    lone: bool = False  # one glyph that no chain holds: step 7 judges it unless it is joined
    doubtful: bool = False


def _grid_of(points: Array, rows: Array, size: float) -> dict[tuple[int, int], list[int]]:
    grid: dict[tuple[int, int], list[int]] = {}
    cells = np.floor(points[rows] / size).astype(np.int64).tolist()
    for row, (x, y) in zip(rows.tolist(), cells, strict=True):
        grid.setdefault((x, y), []).append(row)
    return grid


def _attach_marks(
    lines: list[_Line], glyphs: _Glyphs, free: Array, options: LineOptions
) -> list[_Line]:
    """Step 6: a free group that is flat in the line's frame (a dot, a dash, a bar) goes to the
    nearest line within ``_MARK_REACH`` of its height, or within a letter gap when it stands in
    the line's band (the dot of a font of one width stands in the middle of a wide cell). A line
    in whose band it stands goes before one that only reaches it from over or under. Returns the
    lines that gained one."""
    size = options.line_height_max
    flat = glyphs.side < options.glyph_min_pt
    for angle in options.angles:  # lower than any line's mark may be
        framed = glyphs.framed(angle)
        lowest = max(options.line_height_min, _HEIGHT_RATIO[0] * options.line_height_max)
        flat |= framed[:, 3] - framed[:, 1] < lowest
    rows = np.flatnonzero(free & flat & (glyphs.side <= min(options.glyph_max_pt, _MARK_MAX_PT)))
    if not len(rows):
        return []
    grid = _grid_of((glyphs.low + glyphs.high) / 2, rows, size)
    framed = {angle: glyphs.framed(angle) for angle in options.angles}
    boxes = {angle: framed[angle].tolist() for angle in options.angles}
    small = (glyphs.side < options.glyph_min_pt).tolist()
    inked, segment = (flags.tolist() for flags in _strangers(glyphs))
    sides = glyphs.side.tolist()
    page_boxes = np.concatenate([glyphs.low, glyphs.high], axis=1).tolist()
    # per mark: out of the band, how far, which line, wholly over or under the characters
    nearest: dict[int, tuple[bool, float, int, bool]] = {}
    looked = 0
    for index, line in enumerate(lines):
        reach = _MARK_REACH * line.height
        in_band = max(reach, options.gap_ratio * line.height)
        # along, as far as its marks already reach (the dash before a low first letter)
        u0, _, u1, _ = _span(boxes[line.angle], line.glyphs + line.marks)
        _, v0, _, v1 = _span(boxes[line.angle], line.glyphs)
        a0, c0, a1, c1 = _span(page_boxes, line.glyphs + line.marks)
        margin = in_band + _MARK_MAX_PT / 2
        low, high = (a0 - margin, c0 - margin), (a1 + margin, c1 + margin)
        for x in range(math.floor(low[0] / size), math.floor(high[0] / size) + 1):
            for y in range(math.floor(low[1] / size), math.floor(high[1] / size) + 1):
                found = grid.get((x, y), ())
                looked += len(found) + 1
                if looked > MAX_PAIRS // 10:
                    raise _Overload
                for mark in found:
                    a0, c0, a1, c1 = boxes[line.angle][mark]
                    lowest = max(options.line_height_min, _HEIGHT_RATIO[0] * line.height)
                    first = line.glyphs[0]
                    if not (small[mark] or c1 - c0 < lowest) or (
                        (inked[mark] and segment[first]) or (segment[mark] and inked[first])
                    ):
                        continue
                    along, across = max(a0 - u1, u0 - a1, 0.0), max(c0 - v1, v0 - c1, 0.0)
                    away = math.hypot(along, across)
                    # nothing of a line stands far over or under its characters: what does
                    # is another line's, on a page of close lines
                    held = across <= _MARK_OFF * line.height and (
                        away <= reach or (across == 0.0 and along <= in_band)
                    )
                    # a long bare segment is no dash of a turned line
                    dash = not segment[mark] or sides[mark] <= _DASH_STACKED * line.height
                    rank = (across > 0.0, away, index, dash and across > 0.0 and along == 0.0)
                    if held and rank < nearest.get(mark, (True, math.inf, 0, False)):
                        nearest[mark] = rank
    for mark in sorted(nearest):
        _out, _away, index, stacked = nearest[mark]
        lines[index].marks.append(mark)
        # a dot or a dash of a level line stands before or after a character: one that stands
        # over or under it says the line may be a turned one
        lines[index].doubtful |= stacked
    return [lines[index] for index in sorted({entry[2] for entry in nearest.values()})]


def _beside_lines(
    lines: list[_Line], glyphs: _Glyphs, free: Array, options: LineOptions
) -> dict[int, int]:
    """``{glyph: angle}`` of the free glyphs of a line's height that stand in the band of a line,
    within two letter gaps of one of its ends."""
    found: dict[int, int] = {}
    size = options.line_height_max * _HEIGHT_RATIO[1]
    inked, segment = (flags.tolist() for flags in _strangers(glyphs))
    looked = 0
    for angle in options.angles:
        mine = [line for line in lines if line.angle == angle]
        if not mine:
            continue
        framed = glyphs.framed(angle)
        rows = np.flatnonzero(free & _eligible(framed, glyphs, options))
        grid = _grid_of((glyphs.low + glyphs.high) / 2, rows, size)
        boxes = framed.tolist()
        for line in mine:
            u0, v0, u1, v1 = _union(framed[line.glyphs + line.marks])
            reach = 2 * options.gap_ratio * line.height
            low = glyphs.low[line.glyphs].min(axis=0) - reach - size
            high = glyphs.high[line.glyphs].max(axis=0) + reach + size
            for x in range(math.floor(low[0] / size), math.floor(high[0] / size) + 1):
                for y in range(math.floor(low[1] / size), math.floor(high[1] / size) + 1):
                    held = grid.get((x, y), ())
                    looked += len(held) + 1
                    if looked > MAX_PAIRS // 3:
                        return found
                    for row in held:
                        a0, c0, a1, c1 = boxes[row]
                        first = line.glyphs[0]
                        if (inked[row] and segment[first]) or (segment[row] and inked[first]):
                            continue
                        if max(a0 - u1, u0 - a1) <= reach and min(c1, v1) - max(
                            c0, v0
                        ) >= options.overlap_ratio * min(c1 - c0, v1 - v0):
                            found.setdefault(row, angle)
    return found


def _not_in_a_row(lines: list[_Line], glyphs: _Glyphs, options: LineOptions) -> list[_Line]:
    """Without the lone glyphs that would be a turned line but stand, within a letter gap, beside
    a letter of their height in the first direction: a wide letter a little under the lowest
    height is high enough seen from the side, and is no line of its own."""
    if not options.angles:
        return lines
    first = options.angles[0]
    turned = [line for line in lines if line.lone and (line.angle - first) % 180]
    if not turned:
        return lines
    framed = glyphs.framed(first)
    height = framed[:, 3] - framed[:, 1]
    letters = np.flatnonzero(
        (height >= _HEIGHT_RATIO[0] * options.line_height_min)
        & (height <= options.line_height_max)
        & (glyphs.side <= options.glyph_max_pt)
    )
    size = options.line_height_max
    grid = _grid_of((glyphs.low + glyphs.high) / 2, letters, size)
    boxes = framed.tolist()
    page_boxes = np.concatenate([glyphs.low, glyphs.high], axis=1).tolist()
    reach = (1 + options.gap_ratio) * options.line_height_max + options.glyph_max_pt / 2
    dropped: set[int] = set()
    looked = 0
    for line in turned:
        glyph = line.glyphs[0]
        u0, v0, u1, v1 = boxes[glyph]
        x0, y0, x1, y1 = page_boxes[glyph]
        near = (
            other
            for x in range(math.floor((x0 - reach) / size), math.floor((x1 + reach) / size) + 1)
            for y in range(math.floor((y0 - reach) / size), math.floor((y1 + reach) / size) + 1)
            for other in grid.get((x, y), ())
        )
        for other in near:
            looked += 1
            a0, c0, a1, c1 = boxes[other]
            tall = max(c1 - c0, v1 - v0)
            if (
                other != glyph
                and max(a0 - u1, u0 - a1) <= options.gap_ratio * tall
                and abs((c0 + c1) - (v0 + v1)) <= (1 - options.overlap_ratio) * tall
                and min(c1 - c0, v1 - v0) >= _HEIGHT_RATIO[0] * tall
                and a0 + a1 != u0 + u1
            ) or looked > MAX_PAIRS // 3:  # past the budget a turned glyph is not trusted
                dropped.add(glyph)
                break
    return [line for line in lines if not (line.lone and line.glyphs[0] in dropped)]


def _span(boxes: list[list[float]], members: list[int]) -> tuple[float, float, float, float]:
    """``_union`` of the ``members`` of framed boxes held as lists."""
    if len(members) == 1:
        a0, c0, a1, c1 = boxes[members[0]]
        return a0, c0, a1, c1
    a0s, c0s, a1s, c1s = zip(*(boxes[member] for member in members), strict=True)
    return min(a0s), min(c0s), max(a1s), max(c1s)


def _union(boxes: Array) -> Box:
    low, high = boxes[:, :2].min(axis=0), boxes[:, 2:].max(axis=0)
    return float(low[0]), float(low[1]), float(high[0]), float(high[1])


def _rejoin(lines: list[_Line], glyphs: _Glyphs, options: LineOptions) -> list[_Line]:
    """Two lines that an attached mark brought within the gap of each other are one (the dash of
    ``A1-K5`` is wider than a letter gap)."""
    merged: list[_Line] = []
    for angle in options.angles:
        mine = [line for line in lines if line.angle == angle]
        if not mine:
            continue
        framed = glyphs.framed(angle)
        whole = np.asarray([_union(framed[line.glyphs + line.marks]) for line in mine])
        body = np.asarray([_union(framed[line.glyphs]) for line in mine])
        ends, bands = whole[:, [0, 2]], body[:, [1, 3]]
        links = _successors(ends, bands, np.arange(len(mine)), options, back=0.0)
        bridged = [(a, b) for a, b, _o in links if mine[a].marks or mine[b].marks]
        pairs = np.asarray(bridged, dtype=np.int64).reshape(-1, 2)
        labels = components(len(mine), pairs[:, 0], pairs[:, 1])
        for group in _split(np.arange(len(mine)), labels):
            parts = [mine[i] for i in group.tolist()]
            members = [g for part in parts for g in part.glyphs]
            members.sort(key=lambda g: (framed[g, 0] + framed[g, 2], g))
            marks = sorted(m for part in parts for m in part.marks)
            lone = len(parts) == 1 and parts[0].lone
            doubt = any(part.doubtful for part in parts)
            merged.append(_Line(angle, members, marks, _height(framed, members), lone, doubt))
    return merged


def _height(framed: Array, members: list[int]) -> float:
    if len(members) == 1:  # most lines of a crowded page: no median to take
        return float(framed[members[0], 3] - framed[members[0], 1])
    return float(np.median(framed[members, 3] - framed[members, 1]))


# ----------------------------------------------------------------------- step 7: the lone glyphs
def _inside_bubble(glyphs: _Glyphs, rows: Array, bubbles: list[Bubble]) -> Array:
    centre = (glyphs.low[rows] + glyphs.high[rows]) / 2
    held = np.zeros(len(rows), dtype=bool)
    for bubble in bubbles[:MAX_BUBBLES]:
        held |= np.hypot(centre[:, 0] - bubble.cx, centre[:, 1] - bubble.cy) < bubble.r
    return held


def _inside_box(glyphs: _Glyphs, rows: Array, boxes: Array, options: LineOptions) -> Array:
    """Whether a small rectangle holds each glyph strictly."""
    limit = _SMALL_RECT * options.line_height_max
    boxes = boxes[np.all(boxes[:, 2:] - boxes[:, :2] <= limit, axis=1)]
    boxes = boxes[np.lexsort((boxes[:, 1], boxes[:, 0]))]
    held = np.zeros(len(rows), dtype=bool)
    looked = 0
    for place, row in enumerate(rows.tolist()):
        low, high = glyphs.low[row], glyphs.high[row]
        first = np.searchsorted(boxes[:, 0], high[0] - limit, side="left")
        last = np.searchsorted(boxes[:, 0], low[0], side="left")
        near = boxes[first:last]
        looked += len(near)
        if looked > MAX_PAIRS:
            raise _Overload
        held[place] = bool(
            np.any((near[:, 1] < low[1]) & (near[:, 2] > high[0]) & (near[:, 3] > high[1]))
        )
    return held


def _clear(glyphs: _Glyphs, rows: Array, margin: Array, drawing: _Strokes, owner: Array) -> Array:
    """Whether no stroke of ``drawing`` comes within ``margin`` of each glyph's box; ``owner`` is
    the glyph of each stroke (its own strokes do not count)."""
    # cells wide enough that a stroke within a margin of a box is sampled in a cell next to the
    # box's own: the reach is the margin and half the box, the samples are a quarter cell apart
    half = (glyphs.high[rows] - glyphs.low[rows]).max() / 2
    size = max(16.0, 1.25 * float(margin.max() + half))
    clear = np.ones(len(rows), dtype=bool)
    steps = np.ceil(drawing.length / (size / 4)).astype(np.int64) + 1
    if int(steps.sum()) > MAX_SAMPLES:
        raise _Overload
    stroke = np.repeat(np.arange(drawing.count), steps)
    at = ranges(np.zeros(drawing.count, dtype=np.int64), steps) / np.maximum(steps - 1, 1)[stroke]
    points = drawing.a[stroke] + at[:, None] * (drawing.b - drawing.a)[stroke]
    cells = np.floor(points / size).astype(np.int64)
    visited = np.unique(np.column_stack([stroke, cells]), axis=0)
    centre = np.floor((glyphs.low[rows] + glyphs.high[rows]) / 2 / size).astype(np.int64)
    key = _key(centre[:, 0], centre[:, 1])
    order = np.argsort(key, kind="stable")
    key = key[order]
    examined = 0
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            wanted = _key(visited[:, 1] + dx, visited[:, 2] + dy)
            start = np.searchsorted(key, wanted, side="left")
            counts = np.searchsorted(key, wanted, side="right") - start
            examined += int(counts.sum())
            if examined > MAX_PAIRS:
                raise _Overload
            for first, stop in _chunks(counts):
                index = np.repeat(visited[first:stop, 0], counts[first:stop])
                glyph = order[ranges(start[first:stop], counts[first:stop])]
                other = owner[index] != rows[glyph]
                glyph, index = glyph[other], index[other]
                row = rows[glyph]
                near = _to_box(
                    drawing.a[index], drawing.b[index], glyphs.low[row], glyphs.high[row]
                )
                clear[glyph[near < margin[glyph]]] = False
    return clear


def _to_box(a: Array, b: Array, low: Array, high: Array) -> Array:
    """The distance between each segment and its box (0 when they meet)."""
    delta = b - a
    with np.errstate(divide="ignore", invalid="ignore"):
        first, second = (low - a) / delta, (high - a) / delta
    flat = delta == 0
    inside = (a >= low) & (a <= high)
    enter = np.where(flat, np.where(inside, -np.inf, np.inf), np.minimum(first, second))
    leave = np.where(flat, np.where(inside, np.inf, -np.inf), np.maximum(first, second))
    meets = np.maximum(enter.max(axis=1), 0) <= np.minimum(leave.min(axis=1), 1)
    closest = np.minimum(
        np.hypot(*np.maximum(np.maximum(low - a, a - high), 0).T),
        np.hypot(*np.maximum(np.maximum(low - b, b - high), 0).T),
    )
    for x, y in ((0, 0), (0, 1), (1, 0), (1, 1)):
        corner = np.stack([(high if x else low)[:, 0], (high if y else low)[:, 1]], axis=1)
        closest = np.minimum(closest, _to_segment(corner, a, b))
    return np.asarray(np.where(meets, 0.0, closest))


def _lone_angles(glyphs: _Glyphs, free: Array, options: LineOptions) -> dict[int, int]:
    """``{glyph: angle}`` of the free glyphs that could be a line of their own: the first angle
    in which the glyph has a line's height and does not lie on its side."""
    angles: dict[int, int] = {}
    for angle in options.angles:
        framed = glyphs.framed(angle)
        upright = framed[:, 2] - framed[:, 0] <= _LYING * (framed[:, 3] - framed[:, 1])
        for row in np.flatnonzero(free & upright & _eligible(framed, glyphs, options)).tolist():
            angles.setdefault(row, angle)
    return angles


# ----------------------------------------------------------------------------------------- all
def _words(boxes: Array, height: float, options: LineOptions) -> list[list[int]]:
    """Positions of ``boxes`` (framed, ordered along) cut at word gaps."""
    words: list[list[int]] = [[0]]
    reach = boxes[0, 2]
    for i in range(1, len(boxes)):
        if boxes[i, 0] - reach > options.word_gap_ratio * height:
            words.append([])
        words[-1].append(i)
        reach = max(reach, boxes[i, 2])
    return words


def _text_lines(
    line: _Line,
    glyphs: _Glyphs,
    options: LineOptions,
    prims_of: list[Array],
) -> list[TextLine]:
    """The line in the shape of the result, cut where a gap is a column's."""
    framed = glyphs.framed(line.angle)
    members = sorted(line.glyphs + line.marks, key=lambda g: (framed[g, 0], framed[g, 2], g))
    boxes = framed[members]
    columns: list[list[int]] = [[0]]
    reach = boxes[0, 2]
    for i in range(1, len(members)):
        if boxes[i, 0] - reach > options.column_gap_ratio * line.height:
            columns.append([])
        columns[-1].append(i)
        reach = max(reach, boxes[i, 2])

    def page_box(rows: list[int]) -> Box:
        low, high = glyphs.low[rows].min(axis=0), glyphs.high[rows].max(axis=0)
        return float(low[0]), float(low[1]), float(high[0]), float(high[1])

    found: list[TextLine] = []
    for column in columns:
        rows = [members[i] for i in column]
        words = _words(boxes[column], line.height, options)
        prims = np.unique(np.concatenate([prims_of[g] for g in rows]))
        found.append(
            TextLine(
                angle=line.angle,
                box=page_box(rows),
                height=line.height,
                prims=tuple(prims.tolist()),
                words=tuple(page_box([rows[i] for i in word]) for word in words),
                doubtful=line.doubtful,
            )
        )
    return found


def _disjoint(lines: list[TextLine]) -> list[TextLine]:
    """In reading order of the page; a primitive two lines share (a rectangle's sides) stays in
    the first."""
    lines.sort(key=lambda t: (t.box[1], t.box[0], t.angle, t.prims))
    taken: set[int] = set()
    found: list[TextLine] = []
    for line in lines:
        prims = tuple(p for p in line.prims if p not in taken)
        if prims:
            taken.update(prims)
            found.append(
                TextLine(line.angle, line.box, line.height, prims, line.words, line.doubtful)
            )
    return found


def _merge_contained(lines: list[TextLine], cell: float, path: Array) -> list[TextLine]:
    """A line whose box lies in the box of another line of the same angle and shares a path with
    it is part of it (the inner contour of a filled ``0`` or ``O``): its primitives go to the
    holder. The order of ``lines`` is kept; of two equal boxes the earlier line holds."""

    def area(box: Box) -> float:
        return (box[2] - box[0]) * (box[3] - box[1])

    holders: dict[tuple[int, int, int], list[int]] = {}
    seen: dict[int, set[int]] = {}

    def paths(index: int) -> set[int]:
        if index not in seen:
            seen[index] = set(path[list(lines[index].prims)].tolist())
        return seen[index]

    prims: dict[int, list[int]] = {}
    for index in sorted(range(len(lines)), key=lambda i: (-area(lines[i].box), i)):
        line = lines[index]
        x0, y0, x1, y1 = line.box
        # a holder covers this line's corner, so it is filed under the corner's cell
        corner = (line.angle, math.floor(x0 / cell), math.floor(y0 / cell))
        for other in holders.get(corner, [])[:_MAX_HOLDERS]:
            a0, b0, a1, b1 = lines[other].box
            if (
                x0 >= a0 - _INSIDE_PT
                and y0 >= b0 - _INSIDE_PT
                and x1 <= a1 + _INSIDE_PT
                and y1 <= b1 + _INSIDE_PT
                and not paths(other).isdisjoint(paths(index))
            ):
                prims[other].extend(line.prims)
                break
        else:
            prims[index] = list(line.prims)
            columns = range(
                math.floor((x0 - _INSIDE_PT) / cell), math.floor((x1 + _INSIDE_PT) / cell) + 1
            )
            rows = range(
                math.floor((y0 - _INSIDE_PT) / cell), math.floor((y1 + _INSIDE_PT) / cell) + 1
            )
            for column in columns:
                for row in rows:
                    holders.setdefault((line.angle, column, row), []).append(index)
    found = []
    for i, line in enumerate(lines):
        if i in prims:
            held = tuple(sorted(prims[i]))
            found.append(
                TextLine(line.angle, line.box, line.height, held, line.words, line.doubtful)
            )
    return found


def _of_bubbles(bubbles: list[Bubble], rows: int) -> Array:
    """A mask of the primitive rows that a bubble holds: one pass, however many bubbles."""
    held = np.zeros(rows, dtype=bool)
    for bubble in bubbles:
        held[list(bubble.prims)] = True
    return held


def _tall_paths(page: _Page, options: LineOptions) -> tuple[Array, Array, Array, Array, Array]:
    """``(low, high, strokes, filled, path)`` of the paths that lost a primitive for being
    longer than ``max_stroke_pt`` and could still be a letter above the range: no larger than
    ``_TALL`` line heights, and filled or with a curve or a slanted line (a wire or a frame is
    neither)."""
    kind, corners, path = page.kind, page.corners, page.path
    drawn = np.flatnonzero(kind != KIND_CLOSED)
    none = (
        np.zeros((0, 2)),
        np.zeros((0, 2)),
        np.zeros(0, dtype=np.int64),
        np.zeros(0, dtype=bool),
        np.zeros(0, dtype=np.int64),
    )
    long = drawn[_extent(kind, corners)[drawn] > options.max_stroke_pt]
    if not len(long):
        return none
    rows = drawn[np.isin(path[drawn], path[long])]
    rows = rows[~_of_bubbles(page.bubbles, len(kind))[rows]]
    if not len(rows):
        return none
    paths, number = np.unique(path[rows], return_inverse=True)
    count = len(paths)
    wide = (kind[rows] == KIND_CURVE) | (kind[rows] == KIND_QUAD)
    used = np.where(wide[:, None, None], corners[rows], corners[rows][:, [0, 1, 0, 1]])
    low, high = np.full((count, 2), np.inf), np.full((count, 2), -np.inf)
    np.minimum.at(low, number, used.min(axis=1))
    np.maximum.at(high, number, used.max(axis=1))
    delta = np.abs(corners[rows, 1] - corners[rows, 0]).min(axis=1)
    lettered = (kind[rows] == KIND_CURVE) | ((kind[rows] == KIND_LINE) & (delta > _TOUCH_PT))
    lettered |= page.filled[rows]
    letter = np.zeros(count, dtype=bool)
    np.logical_or.at(letter, number, lettered)
    letter &= (high - low).max(axis=1) <= _TALL * options.line_height_max
    per = np.select([kind[rows] == KIND_CURVE, kind[rows] == KIND_LINE], [_CHORDS, 1], 4)
    strokes = np.bincount(number, weights=per, minlength=count).astype(np.int64)
    filled = np.zeros(count, dtype=bool)
    np.logical_or.at(filled, number, page.filled[rows])
    return low[letter], high[letter], strokes[letter], filled[letter], paths[letter]


def _around(
    centres: Array, rows: Array, low: Array, high: Array, size: float
) -> tuple[list[tuple[Array, Array]], Array]:
    """``(line, drawing)`` of every drawing of ``rows`` whose centre lies in a cell that the box
    ``low``..``high`` of a line covers, in chunks; and a mask of the lines left unjudged, those
    past ``MAX_PAIRS // 3`` cells and drawings looked at."""
    budget = MAX_PAIRS // 3
    cells = np.floor(centres[rows] / size).astype(np.int64)
    keys = _key(cells[:, 0], cells[:, 1])
    order = np.argsort(keys, kind="stable")
    keys, rows = keys[order], rows[order]
    first = np.floor(low / size).astype(np.int64)
    span = np.floor(high / size).astype(np.int64) - first + 1
    count = span[:, 0] * span[:, 1]
    unjudged = np.cumsum(count) > budget
    count[unjudged] = 0
    line = np.repeat(np.arange(len(low)), count)
    offset = ranges(np.zeros(len(low), dtype=np.int64), count)
    wanted = _key(first[line, 0] + offset // span[line, 1], first[line, 1] + offset % span[line, 1])
    start = np.searchsorted(keys, wanted, side="left")
    held = np.searchsorted(keys, wanted, side="right") - start
    unjudged |= np.cumsum(np.bincount(line, weights=held + 1, minlength=len(low))) > budget
    held[unjudged[line]] = 0
    pairs = [
        (np.repeat(line[i:j], held[i:j]), rows[ranges(start[i:j], held[i:j])])
        for i, j in _chunks(held)
    ]
    return pairs, unjudged


@dataclass(slots=True)
class _Beside:
    """What the safety net knows of the lines and the pieces, and what it found so far."""

    options: LineOptions
    own: Array  # per line, its box in its own frame
    height: Array
    short: Array
    inked: Array  # per line
    filled: Array  # per piece
    side: Array  # per piece, 0 for a line
    glued: Array  # per piece, a drawing that several paths make
    lettered: Array  # per piece, glued and with a path of several straight lines among them
    loosely: int  # the pieces before this one are drawings, the rest the lines
    doubtful: Array  # per line
    left: Array  # per piece

    def judge(self, line: Array, piece: Array, box: Array) -> None:
        """Doubt the lines ``line`` that the pieces ``piece``, framed as ``box``, stand beside."""
        options, height, short, inked = self.options, self.height, self.short, self.inked
        filled, loosely, loose_side = self.filled, self.loosely, self.side
        size = _TALL * options.line_height_max
        u0, v0, u1, v1 = self.own[line].T
        a0, c0, a1, c1 = box.T
        wide, tall = a1 - a0, c1 - c0
        mine = height[line]
        is_line = piece >= loosely
        of = np.where(is_line, piece - loosely, line)
        theirs = np.where(is_line, height[of], tall)
        apart = np.maximum(a0 - u1, u0 - a1)
        over = np.maximum(c0 - v1, v0 - c1)
        in_band = np.minimum(c1, v1) - np.maximum(c0, v0) >= options.overlap_ratio * np.minimum(
            tall, v1 - v0
        )
        under = np.minimum(a1, u1) - np.maximum(a0, u0) >= options.overlap_ratio * np.minimum(
            wide, u1 - u0
        )
        # another line: either of the two sees the other
        near = options.gap_ratio * np.maximum(mine, theirs)
        # between two lines, and for a drawing of several paths, a smaller share of the band is
        # enough to be beside
        level = np.minimum(c1, v1) - np.maximum(c0, v0) >= _SHARED * np.minimum(tall, v1 - v0)
        # a long straight segment over or under a line is a drawing, not a piece of it
        longest = _DASH_STACKED * np.where(is_line, np.minimum(mine, v1 - v0), mine)
        bar = (np.minimum(wide, tall) <= _INSIDE_PT) & (np.maximum(wide, tall) > longest)
        bar |= (np.minimum(u1 - u0, v1 - v0) <= _INSIDE_PT) & (
            np.maximum(u1 - u0, v1 - v0) > _DASH_STACKED * theirs
        )
        stacked_line = under & (over <= near) & (short[line] | short[of]) & ~bar
        # two lines whose boxes cross: a piece of one may well be the other's
        crossed = (apart < -_CROSSED_PT) & (over < -_CROSSED_PT)
        met = is_line & (of != line) & ((level & (apart <= near)) | stacked_line | crossed)
        # a drawing that holds the whole line is its background or its frame, no lost letter
        holds = (
            (a0 <= u0 + _INSIDE_PT)
            & (c0 <= v0 + _INSIDE_PT)
            & (a1 >= u1 - _INSIDE_PT)
            & (c1 >= v1 - _INSIDE_PT)
        )
        stroked = ~filled[piece]
        # a stroked drawing is no character of filled text
        other = ~is_line & ~holds & ~(inked[line] & stroked)
        gap = options.gap_ratio * mine
        at_end = (
            other
            & in_band
            & (apart <= gap)
            & (tall >= _HEIGHT_RATIO[0] * mine)
            & (piece < loosely)
            & (loose_side[piece] <= size)
            # a stroked shape of the range's height and much wider is a symbol
            & ~(stroked & (tall <= options.line_height_max) & (wide > _LETTER_WIDE * tall))
        )
        # several paths grown together at an end: a stroke of a character and the wire it
        # touches, maybe
        glued = other & level & (apart <= gap) & self.glued[piece]
        dash = (
            ~is_line
            & ~holds
            & (apart <= gap)
            & (c0 >= v0 - _INSIDE_PT)
            & (c1 <= v1 + _INSIDE_PT)
            & (tall < _HEIGHT_RATIO[0] * mine)
            & (wide >= _DASH_SHORT * mine)
            & (wide <= _DASH_LONG * mine)
        )
        large = (
            other
            & in_band
            & (tall > options.line_height_max)
            & (wide >= _THICK * tall)
            & (apart <= options.gap_ratio * np.minimum(tall, size))
        )
        stacked = (
            other
            & under
            & (over <= gap)
            & (np.maximum(wide, tall) >= _HEIGHT_RATIO[0] * mine)
            & (np.minimum(wide, tall) >= _THICK * mine)
        )
        # such a drawing around a line is no plain frame: a character and the borders it touches
        swallowed = holds & ~(self.inked[line]) & self.lettered[piece] & (piece < loosely)
        beside = met | at_end | glued | swallowed | dash | (short[line] & (large | stacked))
        # of two lines, the stroked one is the drawing beside filled text
        self.doubtful[line[beside & ~(met & inked[line] & ~inked[of])]] = True
        self.doubtful[of[met & ~(inked[of] & ~inked[line])]] = True
        self.left[piece[beside]] = True


def _left_beside(
    lines: list[TextLine],
    loose: _Glyphs,
    strokes: Array,
    inked: Array,
    options: LineOptions,
    glued: Array | None = None,
    lettered: Array | None = None,
) -> tuple[list[TextLine], list[Region]]:
    """The safety net. A line is ``doubtful`` when a piece stands beside it that was not put
    together with it: within the letter gap at one of its ends, or over or under it when one of
    the two is short (``_FRAGMENT``). A piece is another line, or a drawing in no line that could
    be a character; the drawings found are returned as regions. ``loose`` holds those drawings
    and ``strokes`` counts the strokes of each; ``inked`` says of each line whether it is filled
    text, which a stroked drawing is no part of."""
    if not lines:
        return lines, []
    size = _TALL * options.line_height_max
    low = np.asarray([line.box[:2] for line in lines])
    high = np.asarray([line.box[2:] for line in lines])
    angles = np.asarray([line.angle for line in lines])
    height = np.asarray([line.height for line in lines])
    own = np.zeros((len(lines), 4))
    for angle in np.unique(angles).tolist():
        own[angles == angle] = _framed(low[angles == angle], high[angles == angle], angle)
    short = own[:, 2] - own[:, 0] <= _FRAGMENT * height
    # the pieces: the loose drawings, then the lines themselves
    loosely = loose.count
    pieces = _Glyphs(np.concatenate([loose.low, low]), np.concatenate([loose.high, high]))
    filled = np.concatenate(
        [np.zeros(loosely, dtype=bool) if loose.inked is None else loose.inked, inked]
    )
    net = _Beside(
        options,
        own,
        height,
        short,
        inked,
        filled,
        np.concatenate([loose.side, np.zeros(len(lines))]),
        np.concatenate(
            [np.zeros(loosely, dtype=bool) if glued is None else glued, np.zeros(len(lines), bool)]
        ),
        np.concatenate(
            [np.zeros(loosely, bool) if lettered is None else lettered, np.zeros(len(lines), bool)]
        ),
        loosely,
        np.zeros(len(lines), dtype=bool),
        np.zeros(pieces.count, dtype=bool),
    )
    rows = np.flatnonzero(net.side <= size)
    # the centre of a drawing is at most half of its side further than the drawing; the second
    # search is for large drawings alone, which a short line meets from further away
    wide_gap = options.gap_ratio * np.maximum(height, height.max(initial=0.0))
    tall_rows = rows[pieces.side[rows] > options.line_height_max]
    searches = [(np.arange(len(lines)), rows, np.minimum(wide_gap, size) + size / 2)]
    searches.append(
        (np.flatnonzero(short), tall_rows, np.full(len(lines), options.gap_ratio * size + size / 2))
    )
    centres = (pieces.low + pieces.high) / 2
    boxes = {angle: pieces.framed(angle) for angle in np.unique(angles).tolist()}
    for mine, drawings, reach in searches:
        if not len(mine) or not len(drawings):
            continue
        around = reach[mine][:, None]
        pairs, unjudged = _around(centres, drawings, low[mine] - around, high[mine] + around, size)
        net.doubtful[mine[unjudged]] = True
        for place, piece in pairs:
            line = mine[place]
            for angle, framed in boxes.items():
                chosen = angles[line] == angle
                if chosen.any():
                    net.judge(line[chosen], piece[chosen], framed[piece[chosen]])
    found = [
        replace(line, doubtful=True) if doubt else line
        for line, doubt in zip(lines, net.doubtful.tolist(), strict=True)
    ]
    regions = [
        Region(
            (
                float(loose.low[g, 0]),
                float(loose.low[g, 1]),
                float(loose.high[g, 0]),
                float(loose.high[g, 1]),
            ),
            int(strokes[g]),
        )
        for g in np.flatnonzero(net.left[:loosely]).tolist()
    ]
    return found, regions


def _uncovered(strokes: _Strokes, options: LineOptions) -> list[Region]:
    """Step 11: cells of 24 pt with many strokes outside every line, neighbours merged."""
    if not strokes.count:
        return []
    middle = (strokes.a + strokes.b) / 2
    cells = np.floor(middle / _UNCOVERED_CELL_PT).astype(np.int64)
    unique, inverse, counts = np.unique(cells, axis=0, return_inverse=True, return_counts=True)
    dense = counts >= options.uncovered_min_strokes
    place = {(x, y): i for i, (x, y) in enumerate(unique.tolist()) if dense[i]}
    pairs = [
        (i, place[x + dx, y + dy])
        for (x, y), i in place.items()
        for dx, dy in ((1, -1), (1, 0), (1, 1), (0, 1))
        if (x + dx, y + dy) in place
    ]
    joined = np.asarray(pairs, dtype=np.int64).reshape(-1, 2)
    label = components(len(unique), joined[:, 0], joined[:, 1])
    of_stroke = inverse.reshape(-1)
    rows = np.flatnonzero(dense[of_stroke])
    regions: list[Region] = []
    for group in _split(rows, label[of_stroke[rows]]):
        points = np.concatenate([strokes.a[group], strokes.b[group]])
        low, high = points.min(axis=0), points.max(axis=0)
        box = (float(low[0]), float(low[1]), float(high[0]), float(high[1]))
        regions.append(Region(box, len(group)))
    regions.sort(key=lambda r: (-r.strokes, r.box[1], r.box[0]))
    return sorted(regions[:MAX_UNCOVERED], key=lambda r: (r.box[1], r.box[0]))


@dataclass(slots=True)
class _Page:
    """What steps 1 to 3 leave: the candidates and the glyph each belongs to, and what is
    around them."""

    candidates: _Strokes
    group: Array  # per candidate stroke, the label of its group (step 2)
    kind: Array  # per primitive row
    corners: Array  # per primitive row
    rects: Array  # boxes of the rectangles and quads
    bubbles: list[Bubble]
    path: Array  # per primitive row, the number of its path
    filled: Array  # per primitive row
    style: Array  # per primitive row


@dataclass(slots=True)
class _Rows:
    """The primitives of the page, and those small enough to be strokes of text."""

    kind: Array
    corners: Array
    extent: Array
    drawn: Array  # rows that draw something (not a closed marker)
    short: Array  # of ``drawn``, the candidates
    strokes: int  # the strokes of ``short``


def _boxes(columns: Mapping[str, Sequence[int]], kind: Array, corners: Array, rows: Array) -> Array:
    """Those of the rectangles and quads ``rows`` that are drawn boxes: larger than ``_BOX_PT``,
    not thin, and nothing else in their path (the square of a ``Q`` has its tail beside it)."""
    used = np.where(
        (kind[rows] == KIND_QUAD)[:, None, None], corners[rows], corners[rows][:, [0, 1, 0, 1]]
    )
    side = used.max(axis=1) - used.min(axis=1)
    big = (side.max(axis=1) > _BOX_PT) & (side.min(axis=1) > _BAR * side.max(axis=1))
    path = np.asarray(columns["seq"], dtype=np.int64)
    of_path = np.bincount(path[kind != KIND_CLOSED], minlength=int(path.max()) + 1)
    return np.asarray(rows[big & (of_path[path[rows]] == 1)])


def _rows(columns: Mapping[str, Sequence[int]], options: LineOptions) -> _Rows:
    kind = np.asarray(columns["kind"], dtype=np.int64)
    corners = _corners(columns)
    extent = _extent(kind, corners)
    drawn = np.flatnonzero(kind != KIND_CLOSED)
    short = drawn[extent[drawn] <= options.max_stroke_pt]
    four_sided = short[np.isin(kind[short], (KIND_RECT, KIND_QUAD))]
    short = np.setdiff1d(short, _boxes(columns, kind, corners, four_sided))
    return _Rows(kind, corners, extent, drawn, short, _stroke_count(kind, short))


def _page(columns: Mapping[str, Sequence[int]], rows: _Rows, options: LineOptions) -> _Page:
    """Steps 1 to 3."""
    if rows.strokes > MAX_STROKES:
        raise _Overload
    kind, corners, extent = rows.kind, rows.corners, rows.extent
    drawn, short = rows.drawn, rows.short
    around = drawn[extent[drawn] <= _BUBBLE_MAX * options.line_height_max]
    if _stroke_count(kind, drawn) > MAX_DRAWN:
        raise _Overload
    bubbles = _bubbles(columns, kind, _segments(kind, corners, around), options)
    in_bubble = _of_bubbles(bubbles, len(kind))
    candidates = _segments(kind, corners, short[~in_bubble[short]])
    long = drawn[(extent[drawn] > _LONG * options.line_height_max) & (kind[drawn] != KIND_CURVE)]
    wires = _segments(kind, corners, long)
    wires = wires.take(wires.length > _LONG * options.line_height_max)
    candidates = candidates.take(~_wire_ends(candidates, wires))
    path = np.asarray(columns["seq"], dtype=np.int64)
    filled = np.asarray(columns["flags"], dtype=np.int64) & FLAG_FILL > 0
    group = candidates.prim
    if candidates.count:
        ink = _ink(candidates, path, kind, filled, options)
        group = _groups(candidates, options.glyph_join_pt, ink)
    dashed = _dashed(candidates, group, options)
    candidates, group = candidates.take(~dashed), group[~dashed]
    boxed = corners[(kind == KIND_RECT) | (kind == KIND_QUAD)]
    rects = np.concatenate([boxed[:, :2].min(axis=1), boxed[:, :2].max(axis=1)], axis=1)
    style = np.asarray(columns["style"], dtype=np.int64)
    return _Page(candidates, group, kind, corners, rects, bubbles, path, filled, style)


def _glyphs_of(page: _Page, options: LineOptions) -> tuple[Array, _Glyphs]:
    """The glyph of each candidate stroke, and the boxes of the glyphs."""
    strokes = page.candidates
    _, group = np.unique(page.group, return_inverse=True)

    def boxes() -> _Glyphs:
        count = int(group.max()) + 1
        low, high = np.full((count, 2), np.inf), np.full((count, 2), -np.inf)
        np.minimum.at(low, group, np.minimum(strokes.a, strokes.b))
        np.maximum.at(high, group, np.maximum(strokes.a, strokes.b))
        return _Glyphs(low, high)

    glyphs = boxes()
    holder = _counters(strokes, group, glyphs.low, glyphs.high, page.path, options)
    _, group = np.unique(holder[group], return_inverse=True)
    glyphs = boxes()
    glyphs.plain = _plain(strokes, group, glyphs.low, glyphs.high)
    stroked = np.bincount(group, weights=~page.filled[strokes.prim], minlength=glyphs.count)
    glyphs.filled = stroked == 0
    of_glyph = np.bincount(group, minlength=glyphs.count)
    glyphs.inked = stroked < of_glyph
    flat = (glyphs.high - glyphs.low).min(axis=1) <= _INSIDE_PT
    glyphs.segment = ~glyphs.inked & (flat | (of_glyph == 1))
    return group, glyphs


def _lines_of(glyphs: _Glyphs, options: LineOptions) -> tuple[list[_Line], Array]:
    """Steps 4 to 6: the chains, their marks, and the single glyphs a mark joins to them; with
    a mask of the glyphs still free."""
    chains = _without_bar_stacks(_chains(glyphs, options), glyphs, options)
    lines = [
        _Line(c.angle, c.members, [], _height(glyphs.framed(c.angle), c.members))
        for c in _resolve(chains)
    ]
    free = np.ones(glyphs.count, dtype=bool)
    free[[g for line in lines for g in line.glyphs]] = False
    _attach_marks(lines, glyphs, free, options)
    free[[m for line in lines for m in line.marks]] = False
    alone = _lone_angles(glyphs, free, options)
    # a glyph beside a line may be its next character whatever its shape (two letters that touch
    # are one group, wider than it is high): it may join it over a mark, like a lone one
    provisional = {**alone, **_beside_lines(lines, glyphs, free, options)}
    single = [
        _Line(angle, [row], [], _height(glyphs.framed(angle), [row]), lone=True)
        for row, angle in sorted(provisional.items())
    ]
    free[[line.glyphs[0] for line in single]] = False
    lines += single
    grown = _attach_marks(lines, glyphs, free, options)
    free[[m for line in grown for m in line.marks]] = False
    _attach_marks(grown, glyphs, free, options)  # a mark may stand beyond another one
    lines = _rejoin(lines, glyphs, options)
    # the glyphs that have the shape of a line's character in the first angle
    level = set()
    if options.angles:
        eligible = _eligible(glyphs.framed(options.angles[0]), glyphs, options)
        level = set(np.flatnonzero(eligible).tolist())
    kept: list[_Line] = []
    for line in lines:
        if line.lone:  # still alone: a line of its own only where it could stand as one
            angle = alone.get(line.glyphs[0])
            if angle is None:
                continue
            height = _height(glyphs.framed(angle), line.glyphs)
            turned = angle != options.angles[0] and line.glyphs[0] in level
            kept.append(replace(line, angle=angle, height=height, doubtful=line.doubtful or turned))
        else:
            kept.append(line)
    lines = _not_in_a_row(kept, glyphs, options)
    free[:] = True
    free[[g for line in lines if not line.lone for g in line.glyphs + line.marks]] = False
    return lines, free


def _isolate(page: _Page, options: LineOptions) -> tuple[list[TextLine], Array, list[Region]]:
    """The lines, a mask of the candidate strokes in them, and the drawings the safety net
    found beside them."""
    strokes = page.candidates
    if not strokes.count:
        return [], np.zeros(0, dtype=bool), []
    group, glyphs = _glyphs_of(page, options)
    count = glyphs.count
    lines, free = _lines_of(glyphs, options)
    alone = [line for line in lines if line.lone]
    lines = [line for line in lines if not line.lone]
    lines += _lone(page, glyphs, group, free, alone, options)
    _attach_freed(lines, alone, glyphs, options)
    lines, drawn = _without_drawn_ends(lines, page, glyphs, group, options)
    _doubt_stacked(lines, page, glyphs, group)
    _doubt_ringed(lines, page, glyphs, group)
    prims_of = _prims_of(strokes, group, count)
    apart = _disjoint([t for line in lines for t in _text_lines(line, glyphs, options, prims_of)])
    text = _merge_contained(apart, options.line_height_max, page.path)
    text = _glued(_without_detached(_without_boxes(text, page), page, options), page)
    used = np.zeros(int(strokes.prim.max()) + 1, dtype=bool)
    used[[p for line in text for p in line.prims]] = True
    covered = used[strokes.prim]
    unlined = np.ones(count, dtype=bool)
    unlined[group[covered]] = False
    unlined[drawn] = False  # a border or a wire is no lost character
    tall_low, tall_high, tall_strokes, tall_filled, tall_of = _tall_paths(page, options)
    loose = _Glyphs(
        np.concatenate([glyphs.low[unlined], tall_low]),
        np.concatenate([glyphs.high[unlined], tall_high]),
        inked=None
        if glyphs.inked is None
        else np.concatenate([glyphs.inked[unlined], tall_filled]),
    )
    of_each = np.concatenate([np.bincount(group, minlength=count)[unlined], tall_strokes])
    lettered = np.zeros(int(strokes.prim.max()) + 1, dtype=bool)
    lettered[strokes.prim] = page.filled[strokes.prim]
    inked = np.zeros(len(text), dtype=bool)
    if lettered.any():
        inked[:] = [bool(lettered[list(line.prims)].any()) for line in text]
    of_glyph = np.zeros(count, dtype=np.int64)
    of_glyph[group] = page.path[strokes.prim]
    text = _pieces_of_letters(text, page.path, loose, np.concatenate([of_glyph[unlined], tall_of]))
    several = _several_paths(group, page.path[strokes.prim], count)[unlined]
    glued = np.concatenate([several, np.zeros(len(tall_low), dtype=bool)])
    worded = _of_worded_paths(page, group, count)[unlined] & several
    worded = np.concatenate([worded, np.zeros(len(tall_low), dtype=bool)])
    text, beside = _left_beside(text, loose, of_each, inked, options, glued, worded)
    # after the net: the two sides of a border are not pieces of each other
    text = _rounded(_separated(text, page, options), page, options)
    return text, covered, beside


def _touching(page: _Page, glyphs: _Glyphs, group: Array, rows: Array, join: float) -> Array:
    """Whether a drawing outside each of the glyphs ``rows`` touches it."""
    if not len(rows):
        return np.zeros(0, dtype=bool)
    drawn = np.flatnonzero(page.kind != KIND_CLOSED)
    drawing = _segments(page.kind, page.corners, drawn)
    owner_of_prim = np.full(len(page.kind), -1)
    owner_of_prim[page.candidates.prim] = group
    try:
        return ~_clear(glyphs, rows, np.full(len(rows), join), drawing, owner_of_prim[drawing.prim])
    except _Overload:  # they cannot be judged: each may be touched
        return np.ones(len(rows), dtype=bool)


def _of_long_paths(page: _Page, glyphs: _Glyphs, group: Array, options: LineOptions) -> Array:
    """Per glyph: stroked, and of a path that also draws a segment longer than any stroke of a
    character (the sides of a hexagon, the leg of a wire)."""
    drawn = np.flatnonzero(page.kind != KIND_CLOSED)
    drawing = _segments(page.kind, page.corners, drawn)
    long = drawing.prim[np.hypot(*(drawing.b - drawing.a).T) > options.max_stroke_pt]
    of_long = np.zeros(int(page.path.max()) + 1, dtype=bool)
    of_long[page.path[long]] = True
    found = np.zeros(glyphs.count, dtype=bool)
    np.logical_or.at(found, group, of_long[page.path[page.candidates.prim]])
    return found if glyphs.inked is None else np.asarray(found & ~glyphs.inked)


def _frames(page: _Page, glyphs: _Glyphs, group: Array) -> tuple[Array, Array]:
    """Per glyph: nothing but one rectangle or quad, and stroked only. Either may be a box
    around characters rather than one of them."""
    prim = page.candidates.prim
    first, last = np.full(glyphs.count, len(page.kind)), np.full(glyphs.count, -1)
    np.minimum.at(first, group, prim)
    np.maximum.at(last, group, prim)
    rect = (first == last) & np.isin(page.kind[last], (KIND_RECT, KIND_QUAD))
    stroked = ~_strangers(glyphs)[0]
    return np.asarray(rect), np.asarray(stroked)


def _framing(
    members: list[int], frame: list[list[float]], rect: list[bool], stroked: list[bool]
) -> list[int]:
    """Those of a line's glyphs that hold another of them and are its box, not a character: a
    rectangle, or a stroked drawing around a filled character."""
    if len(members) > _MOST_FRAMED:
        return []
    held = []
    for g in members:
        if not (rect[g] or stroked[g]):
            continue
        a0, c0, a1, c1 = frame[g]
        for other in members:
            b0, d0, b1, d1 = frame[other]
            area = (b1 - b0) * (d1 - d0)
            if other == g or (a1 - a0) * (c1 - c0) <= area:
                continue
            inside = (
                a0 - _INSIDE_PT <= b0
                and c0 - _INSIDE_PT <= d0
                and b1 <= a1 + _INSIDE_PT
                and d1 <= c1 + _INSIDE_PT
            )
            # a rectangle under most of a character is its background, though a tail hangs out
            under = max(min(a1, b1) - max(a0, b0), 0.0) * max(min(c1, d1) - max(c0, d0), 0.0)
            # a bare segment has no area to lie under, so it must be inside altogether
            background = rect[g] and area > 0 and under >= _MOSTLY * area
            if background or (inside and (rect[g] or not stroked[other])):
                held.append(g)
                break
    return held


def _trim_ends(
    line: _Line,
    members: list[int],
    frame: list[list[float]],
    segment: list[bool],
    odd: list[bool],
    touched: dict[int, bool],
) -> list[int]:
    """Take from the ends of ``members``, in order along the line, what is a drawing and no
    character, and doubt the line where no one can say. Returns what was taken."""
    taken: list[int] = []
    others = [frame[g][3] - frame[g][1] for g in members if not segment[g]]
    if not others:
        line.doubtful = bool(members)
    high = max(others, default=0.0)
    for end in (0, -1) if others else ():
        while members and odd[members[end]]:
            glyph = members[end]
            if not segment[glyph]:
                if not touched[glyph]:
                    break
                members.pop(end)
                taken.append(glyph)
                continue
            a0, c0, a1, c1 = frame[glyph]
            lying = c1 - c0 < a1 - a0
            outsized = c1 - c0 > _BAR_HIGH * high or (lying and a1 - a0 > _DASH_LONG * high)
            if not outsized:
                # of a character's size: an "I" or a border that only stands there or touches,
                # no one can say. It stays, and the line is not certain
                line.doubtful |= touched[glyph] or (
                    not lying and c1 - c0 >= _HEIGHT_RATIO[0] * high
                )
                break
            members.pop(end)
            taken.append(glyph)
            # no drawing proves it was none of the line's: it may have been an "I" or an "l"
            line.doubtful |= not touched[glyph]
    return taken


def _without_drawn_ends(
    lines: list[_Line], page: _Page, glyphs: _Glyphs, group: Array, options: LineOptions
) -> tuple[list[_Line], list[int]]:
    """The lines without the single segments at their ends that are no characters of theirs (a
    border, a wire), without a rectangle that holds another of their characters (a small box
    around them), and without an end glyph of a long path that a drawing touches. A single
    segment goes when a drawing touches it, that stands higher than the characters, or that
    lies along the line and is longer than a dash. An upright one of the characters' height in
    stroked text cannot be told from an ``I``: the line is ``doubtful``, and so are a line of
    nothing but single segments and one that lost a segment of a character's size for touching
    alone (the bar of an ``=`` that reaches its box). Returns the glyphs taken out too."""
    segment = [False] * glyphs.count if glyphs.segment is None else glyphs.segment.tolist()
    compared = []
    for line in lines:
        if all(segment[g] for g in line.glyphs + line.marks):  # nothing to compare them with
            line.doubtful = True
        else:
            compared.append(line)
    if not compared:
        return lines, []
    sides = _of_long_paths(page, glyphs, group, options).tolist()
    rect, stroked = (flags.tolist() for flags in _frames(page, glyphs, group))
    filled_text = not all(stroked)
    odd = [s or d for s, d in zip(segment, sides, strict=True)]
    mixed = [
        line
        for line in compared
        if any(odd[g] or rect[g] or (filled_text and stroked[g]) for g in line.glyphs + line.marks)
    ]
    if not mixed:
        return lines, []
    removable = [o or r or (filled_text and t) for o, r, t in zip(odd, rect, stroked, strict=True)]
    rows = np.asarray(
        sorted({g for ln in mixed for g in ln.glyphs + ln.marks if removable[g]}), dtype=np.int64
    )
    touched = dict(
        zip(rows.tolist(), _touching(page, glyphs, group, rows, options.glyph_join_pt), strict=True)
    )
    boxes = {angle: glyphs.framed(angle).tolist() for angle in {ln.angle for ln in mixed}}
    taken: list[int] = []
    for line in mixed:
        frame = boxes[line.angle]
        members = sorted(line.glyphs + line.marks, key=lambda g: (frame[g][0] + frame[g][2], g))
        framing = _framing(members, frame, rect, stroked) if len(members) > 1 else []
        for glyph in framing:
            members.remove(glyph)
            taken.append(glyph)
            line.doubtful |= not touched[glyph]  # a box, or a "0" around its dot
        trimmed = _trim_ends(line, members, frame, segment, odd, touched)
        taken += trimmed
        # a turned line cut down to one character had its angle from what was no character
        line.doubtful |= bool(trimmed) and len(members) == 1 and line.angle != options.angles[0]
        gone = set(taken)
        line.glyphs = [g for g in line.glyphs if g not in gone]
        line.marks = [g for g in line.marks if g not in gone]
        if not line.glyphs:  # what is left are marks: they are its characters now
            # they were never judged to be a line, nor at what angle they read
            line.doubtful = True
            line.glyphs, line.marks = line.marks, []
    return [line for line in lines if line.glyphs], taken


def _doubt_stacked(lines: list[_Line], page: _Page, glyphs: _Glyphs, group: Array) -> None:
    """A line of one filled glyph that several paths make, one wholly over or under another, may
    be a turned line of as many characters (the dash under a turned ``4``): it is ``doubtful``."""
    if glyphs.inked is None:
        return
    one = {
        (line.glyphs + line.marks)[0]: line
        for line in lines
        if len(line.glyphs) + len(line.marks) == 1 and glyphs.inked[(line.glyphs + line.marks)[0]]
    }
    if not one:
        return
    strokes = page.candidates
    path = page.path[strokes.prim]
    wanted = np.flatnonzero(np.isin(group, list(one)))
    boxes: dict[int, dict[int, list[float]]] = {}
    low = np.minimum(strokes.a, strokes.b)[wanted].tolist()
    high = np.maximum(strokes.a, strokes.b)[wanted].tolist()
    for glyph, of, (x0, y0), (x1, y1) in zip(
        group[wanted].tolist(), path[wanted].tolist(), low, high, strict=True
    ):
        box = boxes.setdefault(glyph, {}).setdefault(of, [x0, y0, x1, y1])
        box[:] = [min(box[0], x0), min(box[1], y0), max(box[2], x1), max(box[3], y1)]
    for glyph, held in boxes.items():
        if (
            len(held) < _TWO or len(held) > _MOST_PATHS
        ):  # more are no glyph that could be read either way
            continue
        line = one[glyph]
        parts = np.asarray(list(held.values()))
        framed = _framed(parts[:, :2], parts[:, 2:], line.angle).tolist()
        line.doubtful |= any(
            min(a[3], b[3]) - max(a[1], b[1]) <= _STACKED * min(a[3] - a[1], b[3] - b[1])
            and min(a[2], b[2]) > max(a[0], b[0])
            for a, b in combinations(framed, 2)
        )


def _doubt_ringed(lines: list[_Line], page: _Page, glyphs: _Glyphs, group: Array) -> None:
    """A line with a glyph in which a ring holds another path is ``doubtful``: the ring may be
    no part of a character. A ring is a stroked path of curves (a circle that touches the number
    in it), or the single segments of the glyph taken together (the four borders of a cell).
    Only the glyphs of lines are looked at, and of those only the rings against the paths."""
    if not lines:
        return
    strokes = page.candidates
    curves = np.bincount(page.path[page.kind == KIND_CURVE], minlength=int(page.path.max()) + 1)
    round_ = (curves[page.path] >= _RING_CURVES) & ~page.filled
    of_path = np.bincount(page.path[page.kind != KIND_CLOSED], minlength=len(curves))
    single = (page.kind == KIND_LINE) & (of_path[page.path] == 1) & ~page.filled
    with_round, with_single, with_other = (np.zeros(glyphs.count, dtype=bool) for _ in range(3))
    with_round[group[round_[strokes.prim]]] = True
    with_single[group[single[strokes.prim]]] = True
    with_other[group[~single[strokes.prim]]] = True
    lined = np.zeros(glyphs.count, dtype=bool)
    lined[[g for line in lines for g in line.glyphs + line.marks]] = True
    ringed = lined & (with_round | (with_single & with_other))
    wanted = np.flatnonzero(ringed[group])
    if not len(wanted):
        return
    path = np.where(single, -1, page.path)[strokes.prim][wanted]  # the single segments as one
    pairs, part = np.unique(np.column_stack([group[wanted], path]), axis=0, return_inverse=True)
    part = part.ravel()
    low, high = np.full((len(pairs), 2), np.inf), np.full((len(pairs), 2), -np.inf)
    np.minimum.at(low, part, np.minimum(strokes.a, strokes.b)[wanted])
    np.maximum.at(high, part, np.maximum(strokes.a, strokes.b)[wanted])
    is_round = np.zeros(int(page.path.max()) + 1, dtype=bool)
    is_round[page.path[round_]] = True
    ring = (pairs[:, 1] < 0) | is_round[np.maximum(pairs[:, 1], 0)]
    starts = np.flatnonzero(np.r_[True, pairs[1:, 0] != pairs[:-1, 0], True])
    holding: set[int] = set()
    for i, j in pairwise(starts.tolist()):
        rings = i + np.flatnonzero(ring[i:j])
        if not len(rings) or j - i < _TWO:
            continue
        if len(rings) * (j - i) > _MOST_RINGED:  # too much to judge: in doubt
            holding.add(int(pairs[i, 0]))
            continue
        inside = np.all(low[rings, None] <= low[None, i:j] + _INSIDE_PT, axis=2)
        inside &= np.all(high[rings, None] >= high[None, i:j] - _INSIDE_PT, axis=2)
        inside[np.arange(len(rings)), rings - i] = False
        if inside.any():
            holding.add(int(pairs[i, 0]))
    for line in lines:
        line.doubtful |= not holding.isdisjoint(line.glyphs + line.marks)


def _pieces_of_letters(
    lines: list[TextLine], path: Array, loose: _Glyphs, of: Array
) -> list[TextLine]:
    """A line that lies in a filled drawing of its own path, in no line, is what is left of a
    letter above the range (the holes of a large ``8``): it is ``doubtful``. ``of`` is the path
    of each drawing of ``loose``."""
    if loose.inked is None or not loose.inked.any():
        return lines
    boxes: dict[int, list[list[float]]] = {}
    corners = np.concatenate([loose.low, loose.high], axis=1)[loose.inked]
    for number, box in zip(of[loose.inked].tolist(), corners.tolist(), strict=True):
        boxes.setdefault(number, []).append(box)
    found = []
    looked = 0
    for line in lines:
        x0, y0, x1, y1 = line.box
        held = False
        for number in set(path[list(line.prims)].tolist()):
            near = boxes.get(number, [])
            looked += len(near)
            if looked > MAX_PAIRS:  # they cannot all be judged: each may be a piece
                held = True
                break
            held |= any(
                a0 <= x0 + _INSIDE_PT
                and b0 <= y0 + _INSIDE_PT
                and a1 >= x1 - _INSIDE_PT
                and b1 >= y1 - _INSIDE_PT
                for a0, b0, a1, b1 in near
            )
        found.append(replace(line, doubtful=True) if held else line)
    return found


def _several_paths(group: Array, path: Array, count: int) -> Array:
    """Per glyph, whether its strokes are of more than one path."""
    first, last = np.full(count, np.iinfo(np.int64).max), np.full(count, -1)
    np.minimum.at(first, group, path)
    np.maximum.at(last, group, path)
    return np.asarray(first < last)


def _of_worded_paths(page: _Page, group: Array, count: int) -> Array:
    """Per glyph, whether a stroke of it is of a stroked path of several straight lines."""
    lines_of = np.bincount(page.path[page.kind == KIND_LINE], minlength=int(page.path.max()) + 1)
    worded = (lines_of[page.path] > 1) & (page.kind == KIND_LINE) & ~page.filled
    found = np.zeros(count, dtype=bool)
    np.logical_or.at(found, group, worded[page.candidates.prim])
    return found


def _attach_freed(
    lines: list[_Line], alone: list[_Line], glyphs: _Glyphs, options: LineOptions
) -> None:
    """The dots and dashes that went to a lone glyph which then proved to be no line (a piece of
    a symbol) are offered to the lines again, or they would be lost in silence."""
    marks = [mark for line in alone for mark in line.marks]
    if not marks:
        return
    free = np.zeros(glyphs.count, dtype=bool)
    free[marks] = True
    free[[g for line in lines for g in line.glyphs + line.marks]] = False
    if not free.any() or not lines:
        return
    # only the lines that one of them may reach are looked at again: a page has many lines
    counts = [len(line.glyphs) + len(line.marks) for line in lines]
    of_line = np.repeat(np.arange(len(lines)), counts)
    held = np.asarray([g for line in lines for g in line.glyphs + line.marks], dtype=np.int64)
    low, high = np.full((len(lines), 2), np.inf), np.full((len(lines), 2), -np.inf)
    np.minimum.at(low, of_line, glyphs.low[held])
    np.maximum.at(high, of_line, glyphs.high[held])
    height = np.asarray([line.height for line in lines])
    margin = (max(_MARK_REACH, options.gap_ratio) * height + _MARK_MAX_PT / 2)[:, None]
    low, high = low - margin, high + margin
    centres = (glyphs.low + glyphs.high) / 2
    pairs, unjudged = _around(centres, np.flatnonzero(free), low, high, options.line_height_max)
    near = unjudged.copy()
    for line_of, mark in pairs:
        at = centres[mark]
        near[line_of[np.all((at >= low[line_of]) & (at <= high[line_of]), axis=1)]] = True
    chosen = [lines[index] for index in np.flatnonzero(near).tolist()]
    _attach_marks(chosen, glyphs, free, options)


def _glued(lines: list[TextLine], page: _Page) -> list[TextLine]:
    """A line that a single straight segment, a path of its own, sticks out of across, ends
    with as a bar of its height, or runs along for longer than a dash, is ``doubtful``: a wire or
    a border within the join distance became part of a glyph, where the test of the ends cannot
    see it."""
    prim = page.candidates.prim
    if not lines or not len(prim):
        return lines
    of_path = np.bincount(page.path[page.kind != KIND_CLOSED], minlength=int(page.path.max()) + 1)
    single = (page.kind == KIND_LINE) & (of_path[page.path] == 1) & ~page.filled
    held = np.concatenate([np.asarray(line.prims, dtype=np.int64) for line in lines])
    of_line = np.repeat(np.arange(len(lines)), [len(line.prims) for line in lines])
    bare = single[held]
    if not bare.any() or bare.all():
        return lines
    ends = page.corners[held][:, :2]
    low, high = ends.min(axis=1), ends.max(axis=1)
    upright = np.asarray([line.angle % 180 != 0 for line in lines])[of_line]
    top = np.where(upright, low[:, 0], low[:, 1])
    bottom = np.where(upright, high[:, 0], high[:, 1])
    first, last = np.full(len(lines), np.inf), np.full(len(lines), -np.inf)
    np.minimum.at(first, of_line[~bare], top[~bare])
    np.maximum.at(last, of_line[~bare], bottom[~bare])
    margin = _STICKS_OUT * (last - first)
    out = bare & np.isfinite(first[of_line])
    out &= (top < first[of_line] - margin[of_line]) | (bottom > last[of_line] + margin[of_line])
    # a bar of the line's height at one of its two ends: an "I", or what only stands there
    left = np.where(upright, low[:, 1], low[:, 0])
    right = np.where(upright, high[:, 1], high[:, 0])
    start, stop = np.full(len(lines), np.inf), np.full(len(lines), -np.inf)
    np.minimum.at(start, of_line, left)
    np.maximum.at(stop, of_line, right)
    out |= (
        bare
        & (right - left <= _INSIDE_PT)
        & (bottom - top >= _HEIGHT_RATIO[0] * (last - first)[of_line])
        & ((left <= start[of_line] + _INSIDE_PT) | (right >= stop[of_line] - _INSIDE_PT))
    )
    out |= (
        bare
        & (bottom - top <= _INSIDE_PT)
        & (right - left > _DASH_LONG * (last - first)[of_line])
        & np.isfinite(first[of_line])
    )
    doubted = set(of_line[out].tolist())
    return [
        replace(line, doubtful=True) if number in doubted else line
        for number, line in enumerate(lines)
    ]


def _nearby(
    low: Array, high: Array, wanted_low: Array, wanted_high: Array, size: float
) -> tuple[Array, Array, Array]:
    """``(query, item)`` of every item box ``low``..``high`` that shares a cell with a wanted
    box, each pair once; and a mask of the queries left unjudged for the budget."""
    none = np.zeros(0, dtype=np.int64)
    every = np.ones(len(wanted_low), dtype=bool)
    if not len(low) or not len(wanted_low):
        return none, none, ~every
    first = np.floor(low / size).astype(np.int64)
    span = np.floor(high / size).astype(np.int64) - first + 1
    count = span[:, 0] * span[:, 1]
    if count.sum() > MAX_PAIRS // 3:
        return none, none, every
    item = np.repeat(np.arange(len(low)), count)
    offset = ranges(np.zeros(len(low), dtype=np.int64), count)
    cell = np.stack(
        [first[item, 0] + offset // span[item, 1], first[item, 1] + offset % span[item, 1]], axis=1
    )
    centres = (cell + 0.5) * size
    pairs, unjudged = _around(centres, np.arange(len(item)), wanted_low, wanted_high, size)
    if not pairs:
        return none, none, unjudged
    found = np.unique(
        np.concatenate([query * len(low) + item[held] for query, held in pairs]).astype(np.int64)
    )
    return found // len(low), found % len(low), unjudged


def _stroke_boxes(page: _Page) -> tuple[Array, Array]:
    """The box of each primitive row that has candidate strokes."""
    strokes = page.candidates
    low, high = np.full((len(page.kind), 2), np.inf), np.full((len(page.kind), 2), -np.inf)
    np.minimum.at(low, strokes.prim, np.minimum(strokes.a, strokes.b))
    np.maximum.at(high, strokes.prim, np.maximum(strokes.a, strokes.b))
    return low, high


def _unstacked(
    lines: list[TextLine],
    page: _Page,
    options: LineOptions,
    held: Array,
    of_line: Array,
    gone: Array,
    turned: Array,
) -> set[int]:
    """The lines that lost a bar with no second bar under it: nothing shows it was a drawing."""
    drawn = np.flatnonzero((page.kind == KIND_LINE) & ~np.isin(np.arange(len(page.kind)), held))
    ends = page.corners[drawn][:, :2]
    low, high = ends.min(axis=1), ends.max(axis=1)
    rows = np.flatnonzero(gone)
    numbers = of_line[rows]
    height = np.asarray([lines[n].height for n in numbers.tolist()])
    upright = np.asarray([lines[n].angle % 180 != 0 for n in numbers.tolist()])
    at = page.corners[held[rows]][:, :2]
    mine_low, mine_high = at.min(axis=1), at.max(axis=1)
    reach = (options.gap_ratio * height)[:, None]
    query, item, unjudged = _nearby(
        low, high, mine_low - reach, mine_high + reach, options.line_height_max
    )
    stacked = np.zeros(len(rows), dtype=bool)
    u = np.where(upright[query], 1, 0)
    v = 1 - u
    level = high[item, v] - low[item, v] <= _INSIDE_PT
    shared = np.minimum(high[item, u], mine_high[query, u]) - np.maximum(
        low[item, u], mine_low[query, u]
    )
    shorter = np.minimum(high[item, u] - low[item, u], mine_high[query, u] - mine_low[query, u])
    under = np.where(
        turned[rows][query],
        mine_low[query, v] - high[item, v],
        low[item, v] - mine_high[query, v],
    )
    good = level & (shared >= _SHARED * shorter) & (under > _INSIDE_PT)
    good &= under <= reach[query, 0]
    stacked[query[good]] = True
    stacked &= ~unjudged
    return set(numbers[~stacked].tolist())


def _cut(line: TextLine, prims: Array, low: Array, high: Array, doubtful: bool) -> TextLine:
    """``line`` with only ``prims``, its box and words drawn in to them."""
    x0, y0 = low[prims].min(axis=0).tolist()
    x1, y1 = high[prims].max(axis=0).tolist()

    def within(box: Box) -> Box:
        return (max(box[0], x0), max(box[1], y0), min(box[2], x1), min(box[3], y1))

    box = within(line.box)
    words = tuple(w for w in map(within, line.words) if w[0] <= w[2] and w[1] <= w[3])
    return replace(
        line, box=box, words=words or (box,), prims=tuple(prims.tolist()), doubtful=doubtful
    )


def _crossings(
    lines: list[TextLine], seg_low: Array, seg_high: Array, options: LineOptions
) -> tuple[dict[int, list[int]], set[int]]:
    """Per line, the upright segments that stand inside it and reach across its middle for most
    of its height; and the lines left unjudged for the budget."""
    box = np.asarray([line.box for line in lines])
    height = np.asarray([line.height for line in lines])
    upright = np.asarray([line.angle % 180 != 0 for line in lines])
    several = np.asarray([len(line.prims) > 1 for line in lines])
    crossing: dict[int, list[int]] = {}
    doubted: set[int] = set()
    for axis in (0, 1):  # the page axis the lines of this turn read along
        mine = np.flatnonzero(several & (upright == bool(axis)))
        other = 1 - axis
        across = np.flatnonzero(
            (seg_high[:, axis] - seg_low[:, axis] <= _AT_PT)
            & (seg_high[:, other] - seg_low[:, other] >= _HEIGHT_RATIO[0] * options.line_height_min)
        )
        if not len(mine) or not len(across):
            continue
        middle = (box[mine, :2] + box[mine, 2:]) / 2
        wanted_low, wanted_high = middle.copy(), middle.copy()
        wanted_low[:, axis], wanted_high[:, axis] = box[mine, axis], box[mine, axis + 2]
        query, item, unjudged = _nearby(
            seg_low[across], seg_high[across], wanted_low, wanted_high, options.line_height_max
        )
        doubted.update(mine[unjudged].tolist())
        row, seg = mine[query], across[item]
        u = seg_low[seg, axis]
        met = (u > box[row, axis] + _INSIDE_PT) & (u < box[row, axis + 2] - _INSIDE_PT)
        met &= seg_low[seg, other] <= middle[query, other]
        met &= seg_high[seg, other] >= middle[query, other]
        met &= seg_high[seg, other] - seg_low[seg, other] >= _HEIGHT_RATIO[0] * height[row]
        for number, which in zip(row[met].tolist(), seg[met].tolist(), strict=True):
            crossing.setdefault(number, []).append(which)
    return crossing, doubted


def _separated(lines: list[TextLine], page: _Page, options: LineOptions) -> list[TextLine]:
    """No line holds characters from both sides of a line drawn across its whole height (the
    border between two cells): it is cut there. A bar that stroked text cannot be told from
    (``I``, ``1``, ``|``) leaves the line whole and ``doubtful``."""
    drawn = np.flatnonzero(np.isin(page.kind, (KIND_LINE, KIND_RECT, KIND_QUAD)))
    if not lines or not len(drawn):
        return lines
    drawing = _segments(page.kind, page.corners, drawn)
    seg_low = np.minimum(drawing.a, drawing.b)
    seg_high = np.maximum(drawing.a, drawing.b)
    low, high = _stroke_boxes(page)
    crossing, doubted = _crossings(lines, seg_low, seg_high, options)
    looked = 0
    cuts: dict[int, list[int]] = {}
    for number, found in crossing.items():
        line = lines[number]
        looked += len(found) * len(line.prims)
        if looked > MAX_PAIRS // 10:
            doubted.add(number)
            continue
        for which in found:
            verdict = _separator(line, page, drawing, which, seg_low, seg_high, low, high)
            if verdict > 0:
                cuts.setdefault(number, []).append(which)
            elif verdict < 0:
                doubted.add(number)
    loose = _loose_ends(lines, cuts, drawing, seg_low, seg_high, options)
    result: list[TextLine] = []
    for number, line in enumerate(lines):
        doubtful = line.doubtful or number in doubted or number in loose
        if number not in cuts:
            result.append(replace(line, doubtful=True) if number in doubted else line)
            continue
        axis = 1 if line.angle % 180 else 0
        where = sorted({float(seg_low[which, axis]) for which in cuts[number]})
        prims = np.asarray(line.prims, dtype=np.int64)
        separators = drawing.prim[cuts[number]]
        prims = prims[~(np.isin(prims, separators) & (page.kind[prims] == KIND_LINE))]
        side = np.searchsorted(where, (low[prims, axis] + high[prims, axis]) / 2)
        result += [
            _cut(line, prims[side == k], low, high, doubtful) for k in np.unique(side).tolist()
        ]
    return result


def _separator(
    line: TextLine,
    page: _Page,
    drawing: _Strokes,
    which: int,
    seg_low: Array,
    seg_high: Array,
    low: Array,
    high: Array,
) -> int:
    """What the segment ``which``, across ``line``, is to it: 1 a border between two of its
    characters, -1 perhaps one of them, 0 nothing to it."""
    axis = 1 if line.angle % 180 else 0
    other = 1 - axis
    own = int(drawing.prim[which])
    u, s0, s1 = (
        float(seg_low[which, axis]),
        float(seg_low[which, other]),
        float(seg_high[which, other]),
    )
    height = line.height
    prims = np.asarray(line.prims, dtype=np.int64)
    prims = prims[prims != own]
    long_across = high[prims, other] - low[prims, other]
    long_along = high[prims, axis] - low[prims, axis]
    # the text the segment stands in: not the other borders around it
    body = prims[
        ~((long_along <= _AT_PT) & (long_across >= _BAR_HIGH * height))
        & ~((long_across <= _INSIDE_PT) & (long_along >= _WIDE_PT))
    ]
    centre = (low[body, axis] + high[body, axis]) / 2
    if not (centre < u).any() or not (centre > u).any():
        return 0
    turned = line.angle >= _HALF_TURN
    top = np.sort(high[body, other] if turned else low[body, other])
    foot = np.sort(low[body, other] if turned else high[body, other])
    # the characters' height, a tail below the baseline left aside
    if turned:
        first, last = float(np.quantile(foot, 1 - _BASE_SHARE)), float(top[-1])
    else:
        first, last = float(top[0]), float(np.quantile(foot, _BASE_SHARE))
    past = max(_PAST_PT, _PAST * height)
    # over marks alone nothing is of the characters' height, and nothing is judged
    tall = last - first >= _HEIGHT_RATIO[0] * height
    sticks = tall and s0 <= first - past and s1 >= last + past and s1 - s0 >= _BAR_HIGH * height
    covers = tall and s0 <= first + _SHORT_OF * height and s1 >= last - _SHORT_OF * height
    if not (sticks or covers):
        return 0
    if page.filled[own]:
        # a filled ruling is thin; a filled "I" or "l" stands no higher than the others
        thin = high[own, axis] - low[own, axis] <= _THIN_PT
        return 1 if sticks and thin else 0
    strokes = page.candidates
    # the strokes of this line alone: a mask over those of the page would cost the page per line
    every = np.asarray(line.prims, dtype=np.int64)
    start = np.searchsorted(strokes.prim, every)
    held = ranges(start, np.searchsorted(strokes.prim, every, side="right") - start)
    a = np.minimum(strokes.a[held], strokes.b[held])
    b = np.maximum(strokes.a[held], strokes.b[held])
    at = (a[:, axis] <= u + _AT_PT) & (b[:, axis] >= u - _AT_PT)
    at &= (a[:, other] <= s1 + _AT_PT) & (b[:, other] >= s0 - _AT_PT)
    itself = (b[:, axis] - a[:, axis] <= _AT_PT) & (np.abs(a[:, axis] - u) <= _AT_PT)
    alone = not (at & ~itself).any()
    if alone and page.filled[body].all():  # a stroked segment apart is no part of filled text
        return 1
    if sticks:
        return 1 if alone else -1
    return -1 if alone else 0


def _loose_ends(
    lines: list[TextLine],
    cuts: dict[int, list[int]],
    drawing: _Strokes,
    seg_low: Array,
    seg_high: Array,
    options: LineOptions,
) -> set[int]:
    """The lines that lose a border which no other drawing touches: nothing shows that it was
    none of theirs."""
    taken = [
        (number, which)
        for number, found in cuts.items()
        for own in (set(lines[number].prims),)
        for which in found
        if int(drawing.prim[which]) in own
    ]
    if not taken:
        return set()
    rows = np.asarray([which for _number, which in taken])
    query, item, unjudged = _nearby(
        seg_low,
        seg_high,
        seg_low[rows] - _AT_PT,
        seg_high[rows] + _AT_PT,
        options.line_height_max,
    )
    meets = np.all(seg_low[item] <= seg_high[rows[query]] + _AT_PT, axis=1)
    meets &= np.all(seg_high[item] >= seg_low[rows[query]] - _AT_PT, axis=1)
    meets &= drawing.prim[item] != drawing.prim[rows[query]]
    touched = np.zeros(len(rows), dtype=bool)
    touched[query[meets]] = True
    touched &= ~unjudged
    return {number for (number, _which), found in zip(taken, touched, strict=True) if not found}


def _round_loops(page: _Page, options: LineOptions) -> tuple[Array, Array, Array]:
    """Per path number, whether its candidate strokes are one circle or disc, with its box."""
    strokes = page.candidates
    paths = int(page.path.max()) + 1
    number = page.path[strokes.prim]
    low, high = np.full((paths, 2), np.inf), np.full((paths, 2), -np.inf)
    np.minimum.at(low, number, np.minimum(strokes.a, strokes.b))
    np.maximum.at(high, number, np.maximum(strokes.a, strokes.b))
    count = np.bincount(number, minlength=paths)
    with np.errstate(invalid="ignore"):
        centre = (low + high) / 2
        size = high - low
    total, square = np.zeros(paths), np.zeros(paths)
    for points in (strokes.a, strokes.b, (strokes.a + strokes.b) / 2):
        radius = np.hypot(*(points - centre[number]).T)
        total += np.bincount(number, weights=radius, minlength=paths)
        square += np.bincount(number, weights=radius**2, minlength=paths)
    mean = total / np.maximum(3 * count, 1)
    spread = np.sqrt(np.maximum(square / np.maximum(3 * count, 1) - mean**2, 0.0))
    with np.errstate(invalid="ignore"):
        round_ = (
            (count >= _ROUND_CHORDS)
            & (spread <= _ROUNDNESS * mean)
            & (np.abs(size[:, 0] - size[:, 1]) <= _SQUARE * size.max(axis=1))
            & (size.max(axis=1) >= _DOT_MIN_PT)
            & (size.max(axis=1) <= options.glyph_max_pt)
        )
    return round_, low, high


def _stubs(
    line: TextLine,
    page: _Page,
    box: tuple[Array, Array],
    rest: Array,
    low: Array,
    high: Array,
) -> Array:
    """A mask of the primitives of ``rest`` that are the wire of the round loop in ``box``: level
    straight segments that start on it and lead away from the others."""
    axis = 1 if line.angle % 180 else 0
    other = 1 - axis
    a0, a1 = float(box[0][axis]), float(box[1][axis])
    c0, c1 = float(box[0][other]), float(box[1][other])
    level = (page.kind[rest] == KIND_LINE) & ~page.filled[rest]
    level &= high[rest, other] - low[rest, other] <= _INSIDE_PT
    level &= (low[rest, other] >= c0 - _INSIDE_PT) & (high[rest, other] <= c1 + _INSIDE_PT)
    if not level.any() or level.all():
        return np.zeros(len(rest), dtype=bool)
    before = np.median((low[rest[~level], axis] + high[rest[~level], axis]) / 2) < (a0 + a1) / 2
    near = low[rest, axis] - a1 if before else a0 - high[rest, axis]
    past = high[rest, axis] > a1 if before else low[rest, axis] < a0
    return np.asarray(level & (np.abs(near) <= _WIRE_PT) & past)


def _unlike(
    line: TextLine,
    page: _Page,
    box: tuple[Array, Array],
    first: int,
    rest: Array,
    low: Array,
    high: Array,
) -> tuple[bool, bool] | None:
    """For a round loop at an end of ``line``, whether it differs from the other primitives
    ``rest``, and whether plainly; None where it stands at no end, or over or under one of them
    (the dot of an ``i`` or of a colon)."""
    axis = 1 if line.angle % 180 else 0
    other = 1 - axis
    a0, a1 = float(box[0][axis]), float(box[1][axis])
    wide = a1 - a0
    middle = (a0 + a1) / 2
    if not len(rest):
        return None
    starts, stops = low[rest, axis], high[rest, axis]
    at_end = middle >= stops.max() - wide / 4 or middle <= starts.min() + wide / 4
    if not at_end or (np.minimum(stops, a1) - np.maximum(starts, a0)).max() > _ONE_GLYPH * wide:
        return None
    height = line.height
    size = float(box[1][other] - box[0][other]) / height
    foot = (
        float(low[rest, other].min() - box[0][other])
        if line.angle >= _HALF_TURN
        else float(box[1][other] - high[rest, other].max())
    )
    order = np.argsort(starts)
    reach = np.maximum.accumulate(stops[order])
    apart = np.maximum(starts[order][1:] - reach[:-1], 0.0)
    own_gap = max(a0 - float(stops.max()), float(starts.min()) - a1, 0.0)
    gap = own_gap > max(_ROUND_GAP * height, float(apart.max(initial=0.0)) + _PAST_PT)
    drawn_alike = np.any(
        (page.filled[rest] == page.filled[first]) & (page.style[rest] == page.style[first])
    )
    # a circle of curves among straight strokes is drawn otherwise, if not plainly
    curved = page.kind[first] != KIND_CURVE or bool((page.kind[rest] == KIND_CURVE).any())
    differs = (
        not drawn_alike
        or not curved
        or not _ROUND_SIZE[0] <= size <= _ROUND_SIZE[1]
        or abs(foot) > _ROUND_DROP * height
        or gap
    )
    plainly = not drawn_alike or not _ROUND_SIZE_PLAIN[0] <= size <= _ROUND_SIZE_PLAIN[1]
    return bool(differs), bool(plainly)


def _rounded(lines: list[TextLine], page: _Page, options: LineOptions) -> list[TextLine]:
    """A circle or a dot at an end of a line is judged against its characters. One that differs
    plainly from them and has a wire on it is taken off; one that differs, or has a wire, leaves
    the line ``doubtful``; one that is in every way like them is a ``0``, an ``O`` or a dot."""
    if not lines or not page.candidates.count:
        return lines
    round_, round_low, round_high = _round_loops(page, options)
    if not round_.any():
        return lines
    low, high = _stroke_boxes(page)
    ends: list[tuple[int, int, bool, bool]] = []  # line, path, differs, plainly
    unjudged: set[int] = set()
    looked = 0
    leads: dict[int, list[int]] = {}  # position in ``ends`` to the paths of the wire stubs
    for index, line in enumerate(lines):
        prims = np.asarray(line.prims, dtype=np.int64)
        numbers = page.path[prims]
        if not round_[numbers].any():
            continue
        for number in _at_an_end(
            line, numbers, round_, (round_low, round_high), low[prims], high[prims]
        ):
            looked += len(prims)
            if looked > MAX_PAIRS // 10:
                unjudged.add(index)
                break
            mine, rest = prims[numbers == number], prims[numbers != number]
            box = (round_low[number], round_high[number])
            stubs = _stubs(line, page, box, rest, low, high)
            verdict = _unlike(line, page, box, int(mine[0]), rest[~stubs], low, high)
            if verdict is not None:
                if stubs.any():
                    leads[len(ends)] = page.path[rest[stubs]].tolist()
                ends.append((index, number, *verdict))
    if not ends:
        return _without_rounds(list(lines), page, {}, unjudged, low, high)
    wired = _wired(lines, page, options, ends, round_low, round_high)
    result = list(lines)
    gone: dict[int, list[int]] = {}
    doubted = set(unjudged)
    for position, ((index, number, differs, plainly), wire) in enumerate(
        zip(ends, wired, strict=True)
    ):
        attached = wire or position in leads
        if attached and plainly:
            gone.setdefault(index, []).extend([number, *leads.get(position, [])])
        elif attached or differs:
            doubted.add(index)
    return _without_rounds(result, page, gone, doubted, low, high)


def _at_an_end(
    line: TextLine,
    numbers: Array,
    round_: Array,
    boxes: tuple[Array, Array],
    low: Array,
    high: Array,
) -> list[int]:
    """The round paths among ``numbers``, those of the primitives of ``line`` (boxed by ``low``
    and ``high``), past whose middle few others reach: it spares judging every one of a long row
    of circles against the whole row."""
    axis = 1 if line.angle % 180 else 0
    paths, own = np.unique(numbers[round_[numbers]], return_counts=True)
    start, stop = boxes[0][paths, axis], boxes[1][paths, axis]
    middle, quarter = (start + stop) / 2, (stop - start) / 4
    after = len(numbers) - np.searchsorted(np.sort(high[:, axis]), middle + quarter, side="right")
    before = np.searchsorted(np.sort(low[:, axis]), middle - quarter, side="left")
    return [int(p) for p in paths[np.minimum(after, before) <= own + _MOST_STUBS].tolist()]


def _without_rounds(
    lines: list[TextLine],
    page: _Page,
    gone: dict[int, list[int]],
    doubted: set[int],
    low: Array,
    high: Array,
) -> list[TextLine]:
    """``lines`` with the ``doubted`` in doubt, and without the paths ``gone`` of each."""
    for index in doubted:
        lines[index] = replace(lines[index], doubtful=True)
    for index, numbers in gone.items():
        prims = np.asarray(lines[index].prims, dtype=np.int64)
        kept = prims[~np.isin(page.path[prims], numbers)]
        if len(kept):
            lines[index] = _cut(lines[index], kept, low, high, lines[index].doubtful)
    return lines


def _wired(
    lines: list[TextLine],
    page: _Page,
    options: LineOptions,
    ends: list[tuple[int, int, bool, bool]],
    low: Array,
    high: Array,
) -> list[bool]:
    """Whether a drawing that is not of its line is attached to each round loop; yes where it
    cannot be told."""
    drawn = np.flatnonzero(page.kind != KIND_CLOSED)
    drawing = _segments(page.kind, page.corners, drawn)
    numbers = np.asarray([number for _index, number, _differs, _plainly in ends])
    centre = (low[numbers] + high[numbers]) / 2
    radius = (high[numbers] - low[numbers]).max(axis=1) / 2
    reach = (radius + _WIRE_PT)[:, None]
    query, item, unjudged = _nearby(
        np.minimum(drawing.a, drawing.b),
        np.maximum(drawing.a, drawing.b),
        centre - reach,
        centre + reach,
        options.line_height_max,
    )
    near = _to_segment(centre[query], drawing.a[item], drawing.b[item]) <= radius[query] + _WIRE_PT
    near &= page.path[drawing.prim[item]] != numbers[query]
    wired: list[bool] = unjudged.tolist()
    mine: dict[int, set[int]] = {}
    for q, prim in zip(query[near].tolist(), drawing.prim[item[near]].tolist(), strict=True):
        index = ends[q][0]
        if index not in mine:
            mine[index] = set(lines[index].prims)
        if prim not in mine[index]:
            wired[q] = True
    return wired


def _without_detached(lines: list[TextLine], page: _Page, options: LineOptions) -> list[TextLine]:
    """Without the level segments, each a path of its own, that lie clear under every other
    stroke of their line, as read, and under some of them along it: the bar of a contact or a
    ruling below a label, within the join distance of one of its characters. A sign of an
    identifier stays among the other characters or in a place of its own along the line, and a
    bar over a character is its mark. The line is ``doubtful`` unless a second level bar under
    the one taken off shows it to be of a drawing (contact bars, a ground symbol)."""
    if not lines:
        return lines
    of_path = np.bincount(page.path[page.kind != KIND_CLOSED], minlength=int(page.path.max()) + 1)
    single = (page.kind == KIND_LINE) & (of_path[page.path] == 1) & ~page.filled
    held = np.concatenate([np.asarray(line.prims, dtype=np.int64) for line in lines])
    of_line = np.repeat(np.arange(len(lines)), [len(line.prims) for line in lines])
    if not single[held].any():
        return lines
    strokes = page.candidates
    low, high = np.full((len(page.kind), 2), np.inf), np.full((len(page.kind), 2), -np.inf)
    np.minimum.at(low, strokes.prim, np.minimum(strokes.a, strokes.b))
    np.maximum.at(high, strokes.prim, np.maximum(strokes.a, strokes.b))
    upright = np.asarray([line.angle % 180 != 0 for line in lines])[of_line]
    along0 = np.where(upright, low[held, 1], low[held, 0])
    along1 = np.where(upright, high[held, 1], high[held, 0])
    across0 = np.where(upright, low[held, 0], low[held, 1])
    across1 = np.where(upright, high[held, 0], high[held, 1])
    level = single[held] & (across1 - across0 <= _INSIDE_PT)
    other = ~level
    top, bottom = np.full(len(lines), np.inf), np.full(len(lines), -np.inf)
    left, right = np.full(len(lines), np.inf), np.full(len(lines), -np.inf)
    np.minimum.at(top, of_line[other], across0[other])
    np.maximum.at(bottom, of_line[other], across1[other])
    np.minimum.at(left, of_line[other], along0[other])
    np.maximum.at(right, of_line[other], along1[other])
    # under, as read: towards larger coordinates at 0 and 90 degrees, smaller at 180 and 270
    turned = np.asarray([line.angle >= _HALF_TURN for line in lines])[of_line]
    clear = np.where(
        turned,
        across1 <= top[of_line] - _DETACHED_PT,
        across0 >= bottom[of_line] + _DETACHED_PT,
    )
    shared = np.minimum(along1, right[of_line]) - np.maximum(along0, left[of_line])
    gone = level & clear & np.isfinite(top[of_line]) & (shared >= _SHARED * (along1 - along0))
    if not gone.any():
        return lines
    unproven = _unstacked(lines, page, options, held, of_line, gone, turned)
    kept = list(lines)
    for number in np.unique(of_line[gone]).tolist():
        line = lines[number]
        prims = held[(of_line == number) & ~gone]
        x0, y0 = low[prims].min(axis=0).tolist()
        x1, y1 = high[prims].max(axis=0).tolist()

        def cut(
            box: tuple[float, float, float, float], x0: float, y0: float, x1: float, y1: float
        ) -> tuple[float, float, float, float]:
            return (max(box[0], x0), max(box[1], y0), min(box[2], x1), min(box[3], y1))

        kept[number] = replace(
            line,
            doubtful=line.doubtful or number in unproven,
            prims=tuple(prims.tolist()),
            box=cut(line.box, x0, y0, x1, y1),
            words=tuple(cut(word, x0, y0, x1, y1) for word in line.words),
        )
    return kept


def _without_boxes(lines: list[TextLine], page: _Page) -> list[TextLine]:
    """Without the lines that are one rectangle around another line: a small box around a
    character is no character."""
    boxes = [
        line
        for line in lines
        if len(line.prims) == 1 and page.kind[line.prims[0]] in (KIND_RECT, KIND_QUAD)
    ]
    if not boxes or len(boxes) * len(lines) > MAX_PAIRS:
        return lines
    low = np.asarray([line.box[:2] for line in lines])
    high = np.asarray([line.box[2:] for line in lines])
    gone = set()
    for box in boxes:
        inside = np.all(low >= np.asarray(box.box[:2]) - _INSIDE_PT, axis=1)
        inside &= np.all(high <= np.asarray(box.box[2:]) + _INSIDE_PT, axis=1)
        inside &= np.prod(high - low, axis=1) < (box.box[2] - box.box[0]) * (
            box.box[3] - box.box[1]
        )
        if inside.any():
            gone.add(box.prims)
    return [line for line in lines if line.prims not in gone]


def _prims_of(strokes: _Strokes, group: Array, count: int) -> list[Array]:
    order = np.argsort(group, kind="stable")
    cuts = np.searchsorted(group[order], np.arange(1, count))
    return np.split(strokes.prim[order], cuts)


def _no_turned_line(glyphs: _Glyphs, row: int, angle: int, options: LineOptions) -> bool:
    """A glyph that alone makes no turned line: a flat stroke (a dash, a bar of ``=``, not an
    ``I``), or one that stands taller than the range in the first direction."""
    first = options.angles[0]
    if not (angle - first) % 180:
        return False
    a0, c0, a1, c1 = glyphs.framed(angle)[row].tolist()
    upright = glyphs.framed(first)[row].tolist()
    thin = _PLAIN_BAR if glyphs.plain is not None and glyphs.plain[row] else _BAR
    return a1 - a0 <= thin * (c1 - c0) or upright[3] - upright[1] > options.line_height_max


def _lone(
    page: _Page,
    glyphs: _Glyphs,
    group: Array,
    free: Array,
    single: list[_Line],
    options: LineOptions,
) -> list[_Line]:
    """Step 7: a lone glyph is a line inside a bubble or a small box, or away from any drawing
    that is not text. ``single`` holds those glyphs with their marks."""
    of_glyph = {line.glyphs[0]: line for line in single}
    angles = {row: line.angle for row, line in of_glyph.items()}
    if not angles:
        return []
    rows = np.asarray(sorted(angles), dtype=np.int64)
    accepted = _inside_bubble(glyphs, rows, page.bubbles)
    try:
        accepted |= _inside_box(glyphs, rows, page.rects, options)
        refused = np.asarray([_no_turned_line(glyphs, row, angles[row], options) for row in rows])
        rest = rows[~accepted & ~refused]
        if len(rest):
            # the drawing that is not text: every stroke but those of the glyphs that are in a line
            # or could be one (a column of single digits is text, each beside the next)
            drawn = np.flatnonzero(page.kind != KIND_CLOSED)
            drawing = _segments(page.kind, page.corners, drawn)
            owner_of_prim = np.full(len(page.kind), -1)
            owner_of_prim[page.candidates.prim] = group
            owner = owner_of_prim[drawing.prim]
            lined = np.zeros(glyphs.count + 1, dtype=bool)
            lined[:-1] = ~free
            lined[rows] = True
            lined[[m for line in single for m in line.marks]] = True
            other = ~lined[owner]
            height = np.asarray([_height(glyphs.framed(angles[r]), [r]) for r in rest.tolist()])
            clear = _clear(glyphs, rest, _CLEARANCE * height, drawing.take(other), owner[other])
            accepted[~accepted & ~refused] = clear
    except _Overload:  # they cannot be judged: none of the rest is taken
        pass
    return [of_glyph[r] for r in rows[accepted].tolist()]


@contextmanager
def _no_cycle_collection() -> Iterator[None]:
    """The cycle collector held off: a page makes objects by the hundred thousand, none of them
    in a cycle, and walking them again and again is a tenth of the time of a crowded page."""
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


def isolate(columns: Mapping[str, Sequence[int]], options: LineOptions) -> Isolation:
    """The lines of text drawn as strokes on a page, its bubbles, and the regions where strokes
    remain that are in no line (steps 1 to 7 and 11). A line with a low confidence is added to
    the regions by the caller, once it has been read."""
    if not len(columns["kind"]):
        return Isolation((), (), (), 0, 0.0, False)
    rows = _rows(columns, options)
    try:
        with _no_cycle_collection():
            page = _page(columns, rows, options)
            text, covered, beside = _isolate(page, options)
    except _Overload:
        return Isolation((), (), (), rows.strokes, 0.0, True)
    left = page.candidates.take(~covered)
    share = float(covered.mean()) if len(covered) else 0.0
    return Isolation(
        lines=tuple(text),
        bubbles=tuple(page.bubbles[:MAX_BUBBLES]),
        uncovered=tuple(_uncovered(left, options) + beside),
        strokes=page.candidates.count,
        covered=round(share, 4),
        truncated=False,
    )
