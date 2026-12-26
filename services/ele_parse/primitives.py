"""Drawing primitives of one page, in displayed page space (FR-VEC-01, 02, 07; LLD 3.1.3).

Runs ONLY inside the child. ``get_cdrawings(extended=True)`` returns paths in the page's
UNROTATED space (a probe on a page turned 90 degrees returned its original points); every point
is therefore moved through ``native_text.rotation_matrix`` and cut to the displayed page rectangle
(``page.rect``, which is the crop box after the rotation): a primitive wholly outside is dropped,
a line or rectangle partly outside is cut, and a curve or quad partly outside is kept whole;
both are flagged ``clipped`` (bit 0). Coordinates leave as hundredths of a point (an integer,
error <= 0.005 pt).

The bundle is ``EPP1`` (the spec ``PR-E`` reads). Fixed-width little-endian columns over the
primitives in painting order, each column compressed with zlib level 6, so equal pages give equal
bytes (FR-ING-05, the determinism test of LLD 5.4). Layout, all integers little-endian::

    "EPP1" | u32 version (1) | u32 n | u32 n_styles | u32 n_layers | u32 n_groups | u32 n_blocks
    then n_blocks x (u32 raw_length, u32 compressed_length), then the blocks in that order

Blocks, in order: the 17 columns of ``COLUMNS``, then the three tables as UTF-8 JSON. Each column
holds ``n`` values of one width (``COLUMN_WIDTH``, checked at import: ``array`` typecodes do not
promise a width, so the code does):

    kind u8 | seq u32 | item u16 | x0 y0 x1 y1 cx0 cy0 cx1 cy1 i32 | style u16 | layer u16 |
    xobject u16 | mc u16 | line u32 | flags u16

* Coordinates are hundredths of a point in DISPLAYED page space (origin top-left, y down),
  clamped to the i32 range (a clamped primitive gets the ``clipped`` flag).
* ``kind`` and what the four corners hold (a column that a kind does not use is 0):
  1 line: ``x0,y0`` start, ``x1,y1`` end (cut to the page when it leaves it).
  3 rect: ``x0,y0`` the corner with the smaller coordinates (top-left), ``x1,y1`` the larger
  (bottom-right), cut to the page; MuPDF's ``re`` item.
  2 curve (cubic Bezier): ``x0,y0`` start, ``x1,y1`` end, ``cx0,cy0`` control 1, ``cx1,cy1``
  control 2; kept whole when it leaves the page.
  4 quad: the four corners in PyMuPDF's ``Quad`` order after the rotation: ``x0,y0`` upper-left,
  ``x1,y1`` upper-right, ``cx0,cy0`` lower-left, ``cx1,cy1`` lower-right (labels of the
  unrotated quad); kept whole when it leaves the page.
  5 closed marker: one extra row after the items of a path that ends where it began (``h``,
  ``s``, or an explicit return to the start): ``x0,y0`` / ``x1,y1`` are the min / max corner of
  every point (controls included) of the path's kept items, ``item`` is ``len(items)`` (one past
  the last real item) and the style, layer, groups and flags are the path's.
* ``seq`` and ``item`` identify a primitive: MuPDF's drawing sequence number and the index of
  the item inside its path (a path of at most 65,535 items). The worker derives the id from them
  (``primitive_id`` in ``shared``); this service never sees the file's id and an id is never a
  permission.
* ``line`` is the id of the recognised text line a primitive belongs to (``lines[].i`` of the
  page JSON) plus 1; 0: not text. Only a request with ``recognize`` sets it, and only for a line
  whose confidence reaches ``min_accept_confidence``. A closed marker is never text.
* A run of primitive indexes in the page JSON (``lines[].prims``, ``bubbles[].prims``) is
  ``[first, last]``, both ends included, over the rows of this bundle.
* ``flags``: bit 0 clipped (1), bit 1 fill (2), bit 2 stroke (4), bit 3 even-odd (8), bit 4 member
  of a reused group (16).
* ``xobject`` and ``mc`` index the ``groups`` table (0 = none); both are 0 on every row, and the
  page JSON says ``attribution: "unavailable"``, when the membership is not known
  (``stats.unattributed`` says why, ``membership.trace``).

Tables: ``styles`` (one row per distinct style, ``[width, stroke, fill, dash, cap, join,
opacity]``: ``width`` the line width in points rounded to 4 decimals, 0.0 when the path is not
stroked; ``stroke`` and ``fill`` a colour as a 24-bit RGB integer ``(red << 16) | (green << 8) |
blue`` with each channel 0..255, a gray or CMYK colour converted to it, and -1 for "no such
paint"; ``dash`` PyMuPDF dash text, ``"[ a b ] p"`` (dash array in points, then the phase), ``""``
for a solid line, cleaned and cut to 64 characters; ``cap`` and ``join`` the PDF line cap and
join numbers (cap 0 butt, 1 round, 2 square; join 0 miter, 1 round, 2 bevel); ``opacity`` the
stroke opacity of a path that is stroked (``s``, ``fs``) and the fill opacity of one that is only
filled (``f``), 0..1 rounded to 4 decimals), ``layers`` (OCG names, index 0 is "none" = ""),
``groups`` ([kind, path] pairs, index 0 is "none"). ``kind`` is "x" (Form XObject path) or "m"
(marked-content path). A ``path`` joins the names of the forms (or tags) from the outermost to
the innermost with ``/``; a name never holds a ``/`` itself (it was replaced by U+2215) and has
been through ``contract.clean``. A form invoked inside ``BDC ... EMC`` carries that tag in its
marked-content path.

Two indexes of the page JSON are NOT the same number: ``xobjects[].g`` is the row of the bundle's
``groups`` table (kind "x"); ``groups[].n`` (reuse groups, ``reuse.py``) is the position of the
reuse group in the page's ``groups`` list.
"""

from __future__ import annotations

import json
import math
import struct
import sys
import time
import zlib
from array import array
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final

from services.ele_parse import content_ops, contract, frames, links, membership, native_text, reuse
from services.ele_parse.contract import (
    FLAG_CLIPPED,
    FLAG_EVEN_ODD,
    FLAG_FILL,
    FLAG_STROKE,
    KIND_CLOSED,
    KIND_CURVE,
    KIND_LINE,
    KIND_QUAD,
    KIND_RECT,
)

MAGIC: Final = b"EPP1"
VERSION: Final = 1
ZLIB_LEVEL: Final = 6
HUNDREDTHS: Final = 100
MAX_PATH_ITEMS: Final = 0xFFFF  # ``item`` is a u16
MAX_TABLE: Final = 0xFFFF  # styles, layers and groups are indexed by a u16
MAX_NAME_CHARS: Final = 96
MIN_CLOSED_ITEMS: Final = 2
CLOSE_EPSILON: Final = 0.001
MAX_DASH_CHARS: Final = 64
RGB_MAX: Final = 255
GRAY_LEN: Final = 1
CMYK_LEN: Final = 4
PATH_TYPES: Final = frozenset({"f", "s", "fs"})
_STYLE_KEYS: Final = (
    "type",
    "width",
    "color",
    "fill",
    "dashes",
    "lineCap",
    "lineJoin",
    "stroke_opacity",
    "fill_opacity",
)


# (name, array typecode): the column order of the bundle
COLUMNS: Final = (
    ("kind", "B"),
    ("seq", "I"),
    ("item", "H"),
    ("x0", "i"),
    ("y0", "i"),
    ("x1", "i"),
    ("y1", "i"),
    ("cx0", "i"),
    ("cy0", "i"),
    ("cx1", "i"),
    ("cy1", "i"),
    ("style", "H"),
    ("layer", "H"),
    ("xobject", "H"),
    ("mc", "H"),
    ("line", "I"),
    ("flags", "H"),
)
COLUMN_WIDTH: Final = {"B": 1, "H": 2, "I": 4, "i": 4}  # bytes of each ``array`` typecode used
I32_MIN: Final = -(2**31)
I32_MAX: Final = 2**31 - 1
_HEAD: Final = struct.Struct("<4sIIIIII")
_BLOCK: Final = struct.Struct("<II")
for _name, _code in COLUMNS:  # the wire widths are fixed: refuse a platform that differs
    if array(_code).itemsize != COLUMN_WIDTH[_code]:
        raise ImportError(f"array({_code!r}) is not {COLUMN_WIDTH[_code]} bytes here")
Point = tuple[float, float]
Box = tuple[float, float, float, float]
Matrix6 = tuple[float, float, float, float, float, float]


def _key(value: Any) -> Any:
    return tuple(value) if isinstance(value, list) else value


class Interned(list[Any]):
    """A table of distinct values (styles, layers) with a hash index beside it."""

    def __init__(self, items: Any = ()) -> None:
        super().__init__(items)
        self.lookup: dict[Any, int] = {_key(value): i for i, value in enumerate(self)}


class TooComplex(Exception):
    """The page is past a bound of LLD 3.1.6: it is judged, not read."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ExtractBudget:
    """What one page may cost before MuPDF is asked to draw it (F0 S-2)."""

    scan: content_ops.ScanBudget = field(default_factory=content_ops.ScanBudget)
    max_path_items: int = MAX_PATH_ITEMS


@dataclass(slots=True)
class Table:
    """The primitives of one page as parallel columns, plus the tables the columns index."""

    columns: dict[str, array[int]] = field(
        default_factory=lambda: {name: array(code) for name, code in COLUMNS}
    )
    owner: array[int] = field(default_factory=lambda: array("I"))  # path index, not serialised
    styles: Interned = field(default_factory=Interned)
    layers: Interned = field(default_factory=lambda: Interned([""]))
    groups: list[list[str]] = field(default_factory=lambda: [["", ""]])
    attribution: str = "unavailable"
    unattributed: str | None = membership.COUNT  # why, when it is ``unavailable``
    styles_seen: dict[Any, int] = field(default_factory=dict)  # raw path style -> its row
    layers_seen: dict[str, int] = field(default_factory=dict)  # raw layer name -> its row
    pushers: tuple[Any, ...] = field(init=False)  # the ``append`` of each column, in order

    def __post_init__(self) -> None:
        self.pushers = tuple(self.columns[name].append for name, _code in COLUMNS)

    @property
    def count(self) -> int:
        return len(self.owner)


def _rgb(color: Any) -> int:
    """A PDF colour (gray, RGB or CMYK components in 0..1) as a 24-bit RGB integer; -1 for none."""
    if not color:
        return -1
    parts = [max(0.0, min(1.0, float(c))) for c in color]
    if len(parts) == GRAY_LEN:
        parts = parts * 3
    elif len(parts) == CMYK_LEN:
        cyan, magenta, yellow, black = parts
        parts = [(1 - cyan) * (1 - black), (1 - magenta) * (1 - black), (1 - yellow) * (1 - black)]
    red, green, blue = (round(c * RGB_MAX) for c in parts[:3])
    return (red << 16) | (green << 8) | blue


def _style(path: dict[str, Any]) -> list[Any]:
    kind = str(path.get("type", ""))
    stroke = "s" in kind
    cap = path.get("lineCap") or (0,)
    opacity = path.get("stroke_opacity" if stroke else "fill_opacity")
    return [
        round(float(path.get("width") or 0.0), 4) if stroke else 0.0,
        _rgb(path.get("color")) if stroke else -1,
        _rgb(path.get("fill")) if "f" in kind else -1,
        contract.clean(path.get("dashes") or "", MAX_DASH_CHARS),
        int(cap[0] if isinstance(cap, tuple | list) else cap),
        int(path.get("lineJoin") or 0),
        round(float(1.0 if opacity is None else opacity), 4),
    ]


def _matrix(page: Any) -> Matrix6:
    return native_text.rotation_matrix(page)


def _move(m: tuple[float, float, float, float, float, float], point: Any) -> Point:
    x, y = float(point[0]), float(point[1])
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _clip_line(
    a: Point, b: Point, box: tuple[float, float, float, float]
) -> tuple[Point, Point] | None:
    """Liang-Barsky: the part of segment ``ab`` inside ``box``, or ``None``."""
    x0, y0, x1, y1 = box
    dx, dy = b[0] - a[0], b[1] - a[1]
    low, high = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if p == 0:
            if q < 0:
                return None
            continue
        t = q / p
        if p < 0:
            low = max(low, t)
        else:
            high = min(high, t)
        if low > high:
            return None
    return (a[0] + low * dx, a[1] + low * dy), (a[0] + high * dx, a[1] + high * dy)


def _bounds(points: list[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _inside(
    inner: tuple[float, float, float, float], box: tuple[float, float, float, float]
) -> bool:
    return inner[0] >= box[0] and inner[1] >= box[1] and inner[2] <= box[2] and inner[3] <= box[3]


def _apart(
    inner: tuple[float, float, float, float], box: tuple[float, float, float, float]
) -> bool:
    return inner[0] > box[2] or inner[2] < box[0] or inner[1] > box[3] or inner[3] < box[1]


Shape = tuple[int, list[Point], int]


def _line_shape(item: Any, m: Matrix6, box: Box) -> Shape | None:
    a, b = _move(m, item[1]), _move(m, item[2])
    bounds = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
    if _apart(bounds, box):
        return None
    if _inside(bounds, box):
        return KIND_LINE, [a, b], 0
    cut = _clip_line(a, b, box)
    return None if cut is None else (KIND_LINE, [cut[0], cut[1]], FLAG_CLIPPED)


def _rect_shape(item: Any, m: Matrix6, box: Box) -> Shape | None:
    r = item[1]
    a, b = _move(m, (r[0], r[1])), _move(m, (r[2], r[3]))
    low = (min(a[0], b[0]), min(a[1], b[1]))
    high = (max(a[0], b[0]), max(a[1], b[1]))
    bounds = (*low, *high)
    if _apart(bounds, box):
        return None
    if _inside(bounds, box):
        return KIND_RECT, [low, high], 0
    cut_low = (max(low[0], box[0]), max(low[1], box[1]))
    cut_high = (min(high[0], box[2]), min(high[1], box[3]))
    return KIND_RECT, [cut_low, cut_high], FLAG_CLIPPED


def _other_shape(item: Any, m: Matrix6, box: Box) -> Shape | None:
    """A curve (start, control 1, control 2, end) or a quad (four corners): kept whole, flagged
    when it leaves the page, dropped when wholly outside."""
    curve = item[0] == "c"
    points = [_move(m, p) for p in (item[1:] if curve else item[1])]
    if curve:  # stored as start, end, control 1, control 2
        points = [points[0], points[3], points[1], points[2]]
    bounds = _bounds(points)
    if _apart(bounds, box):
        return None
    return (
        KIND_CURVE if curve else KIND_QUAD,
        points,
        0 if _inside(bounds, box) else FLAG_CLIPPED,
    )


def _shape(item: Any, m: Matrix6, box: Box) -> Shape | None:
    """``(kind, points, clipped flag)`` of one cdrawings item in displayed space, cut to ``box``;
    ``None`` when it lies wholly outside. ``points`` is x0y0, x1y1, then c0, c1 (curve controls or
    a quad's other two corners)."""
    tag = item[0]
    if tag == "l":
        return _line_shape(item, m, box)
    if tag == "re":
        return _rect_shape(item, m, box)
    return _other_shape(item, m, box)


def _intern(table: Interned, value: Any) -> int:
    """The position of ``value`` in ``table``, appended when it is new. The table's own hash
    index keeps N distinct values at O(N), not O(N squared)."""
    key = _key(value)
    found = table.lookup.get(key)
    if found is not None:
        return found
    if len(table) >= MAX_TABLE:
        raise TooComplex("table")
    table.append(value)
    table.lookup[key] = len(table) - 1
    return len(table) - 1


def _push(table: Table, row: tuple[int, ...], owner: int) -> None:
    for append, value in zip(table.pushers, row, strict=True):
        append(value)
    table.owner.append(owner)


def _hundredths(value: float) -> tuple[int, bool]:
    """``value`` in hundredths of a point as an i32 and whether it had to be clamped (a coordinate
    past 2.1e7 pt, or not a number, cannot be carried: it is held at the edge of the range)."""
    scaled = value * HUNDREDTHS
    if I32_MIN < scaled < I32_MAX:
        return round(scaled), False
    if math.isnan(scaled):
        return 0, True
    if scaled >= I32_MAX:
        return I32_MAX, scaled > I32_MAX
    if scaled <= I32_MIN:
        return I32_MIN, scaled < I32_MIN
    return round(scaled), False


@dataclass(frozen=True, slots=True)
class _View:
    """The page as the primitives see it: the rotation, the displayed rectangle, the membership
    (``None`` when it is not known)."""

    matrix: Matrix6
    box: Box
    member: membership.Membership | None


_PathValues = tuple[int, int, int, int, int, int]  # seq, style, layer, xobject, mc, flags


def _row(
    path: _PathValues, tag: int, number: int, points: list[Point], flags: int
) -> tuple[int, ...]:
    """One row of the table, in ``COLUMNS`` order."""
    seq, style, layer, xobject, mc, path_flags = path
    corners = [0] * 8
    for position, point in enumerate(points[:4]):
        x, y = point[0] * HUNDREDTHS, point[1] * HUNDREDTHS
        if I32_MIN < x < I32_MAX and I32_MIN < y < I32_MAX:  # the common case, no clamping
            corners[2 * position], corners[2 * position + 1] = round(x), round(y)
            continue
        corners[2 * position], held_x = _hundredths(point[0])
        corners[2 * position + 1], held_y = _hundredths(point[1])
        if held_x or held_y:
            flags |= FLAG_CLIPPED
    return (tag, seq, number, *corners, style, layer, xobject, mc, 0, path_flags | flags)


def _closed_marker(path: _PathValues, number: int, bounds: list[Point]) -> tuple[int, ...]:
    low_x, low_y, high_x, high_y = _bounds(bounds)
    return _row(path, KIND_CLOSED, number, [(low_x, low_y), (high_x, high_y)], 0)


def _is_closed(items: Any) -> bool:
    """A path of lines and curves that ends where it began (MuPDF writes the closing segment of
    ``h`` and ``s`` as an ordinary line, so the flag it offers is not enough)."""
    if len(items) < MIN_CLOSED_ITEMS or items[0][0] not in "lc" or items[-1][0] not in "lc":
        return False
    first, last = items[0][1], items[-1][2 if items[-1][0] == "l" else 4]
    return bool(abs(first[0] - last[0]) < CLOSE_EPSILON and abs(first[1] - last[1]) < CLOSE_EPSILON)


def _style_index(table: Table, path: dict[str, Any]) -> int:
    """The row of the path style; equal raw styles (the common case) are looked up."""
    raw = tuple(map(path.get, _STYLE_KEYS))
    try:
        known = table.styles_seen.get(raw)
    except TypeError:  # an unhashable value: build it the long way
        return _intern(table.styles, _style(path))
    if known is None:
        known = table.styles_seen[raw] = _intern(table.styles, _style(path))
    return known


def _layer_index(table: Table, raw: Any) -> int:
    if not raw:
        return 0
    known = table.layers_seen.get(raw)
    if known is None:
        name = contract.clean(raw, MAX_NAME_CHARS)
        known = table.layers_seen[raw] = _intern(table.layers, name) if name else 0
    return known


def _emit(table: Table, path: dict[str, Any], index: int, view: _View) -> None:
    kind = str(path.get("type", ""))
    flags = (FLAG_FILL if "f" in kind else 0) | (FLAG_STROKE if "s" in kind else 0)
    flags |= FLAG_EVEN_ODD if path.get("even_odd") else 0
    values: _PathValues = (
        int(path.get("seqno", 0)),
        _style_index(table, path),
        _layer_index(table, path.get("layer")),
        view.member.x[index] if view.member else 0,
        view.member.m[index] if view.member else 0,
        flags,
    )
    items = path.get("items", ())
    bounds: list[Point] = []
    for number, item in enumerate(items):
        shape = _shape(item, view.matrix, view.box)
        if shape is None:
            continue
        tag, points, clipped = shape
        bounds.extend(points)
        _push(table, _row(values, tag, number, points, clipped), index)
    if bounds and (path.get("closePath") or _is_closed(items)):
        _push(table, _closed_marker(values, len(items), bounds), index)


def build(document: Any, page: Any, budget: ExtractBudget) -> tuple[Table, membership.Membership]:
    """The page's primitives. ``TooComplex`` BEFORE MuPDF draws when the page's decoded content,
    its path elements or the work of reading them are past the budget (any budget that ran out,
    or a stream that could not be measured, counts: the check fails closed); also after, when
    the elements MuPDF returned are."""
    limit = budget.scan.max_content_bytes
    if content_ops.content_size(document, page, limit) > limit:
        raise TooComplex(content_ops.REASON_BYTES)
    scan = content_ops.scan_page(document, page, budget.scan)
    if scan.exhausted is not None:
        raise TooComplex(scan.exhausted)
    if scan.elements > budget.scan.max_elements:
        raise TooComplex("elements")
    paths = [p for p in page.get_cdrawings(extended=True) if p.get("type") in PATH_TYPES]
    if sum(len(p.get("items", ())) for p in paths) > budget.scan.max_elements:
        raise TooComplex("elements")
    if any(len(p.get("items", ())) > budget.max_path_items for p in paths):
        raise TooComplex("path_items")
    member = membership.trace(page, paths, 2 * budget.scan.max_elements)
    exact = member.reason is None
    rect = page.rect
    view = _View(
        _matrix(page),
        (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)),
        member if exact else None,
    )
    table = Table(unattributed=member.reason)
    for index, path in enumerate(paths):
        _emit(table, path, index, view)
    if exact:
        table.attribution = "exact"
        table.groups = [list(group) for group in member.groups]
    return table, member


def _packed(table: Table, name: str, code: str) -> bytes:
    column = table.columns[name]
    if sys.byteorder == "big":  # the wire is little-endian on every host
        column = array(code, column)
        column.byteswap()
    return column.tobytes()


def encode(table: Table) -> bytes:
    """The ``EPP1`` bundle of ``table`` (see the module docstring)."""
    blocks = [_packed(table, name, code) for name, code in COLUMNS]
    for rows in (table.styles, table.layers, table.groups):
        blocks.append(json.dumps(rows, separators=(",", ":"), ensure_ascii=False).encode())
    packed = [zlib.compress(block, ZLIB_LEVEL) for block in blocks]
    head = _HEAD.pack(
        MAGIC,
        VERSION,
        table.count,
        len(table.styles),
        len(table.layers),
        len(table.groups),
        len(blocks),
    )
    sizes = b"".join(
        _BLOCK.pack(len(raw), len(comp)) for raw, comp in zip(blocks, packed, strict=True)
    )
    return head + sizes + b"".join(packed)


def _xobjects(table: Table, member: membership.Membership) -> list[dict[str, Any]]:
    """The Form XObjects the page invoked, with the box of what they drew (control points of
    curves and quads included) and how often they were invoked; empty when the membership is not
    known."""
    if table.attribution != "exact":
        return []
    cols = table.columns
    boxes: dict[int, list[int]] = {}
    for i in range(table.count):
        group = cols["xobject"][i]
        if group == 0:
            continue
        x0, y0, x1, y1 = reuse.extent(cols, i)
        box = boxes.setdefault(group, [x0, y0, x1, y1])
        box[0], box[1] = min(box[0], x0), min(box[1], y0)
        box[2], box[3] = max(box[2], x1), max(box[3], y1)
    return [
        {
            "g": group,
            "name": path,
            "box": [v / HUNDREDTHS for v in boxes[group]] if group in boxes else None,
            "uses": member.uses.get(group, 0),
        }
        for group, (kind, path) in enumerate(member.groups)
        if kind == "x"
    ]


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _add_drawn(table: Table, text: native_text.TextResult, payload: dict[str, Any],
               reader: Callable[..., Any]) -> int:  # fmt: skip
    """Put the drawn lines ``reader`` finds (``recognize.read_page``) after the vector ones, mark
    their primitives in the ``line`` column, and fill ``bubbles``, ``uncovered`` and the figures
    of ``stats``. The time recognition took."""
    drawn = reader(
        table,
        first_index=len(text.lines),
        line_room=native_text.MAX_LINES - len(text.lines),
        char_room=native_text.MAX_SPAN_CHARS - sum(len(line["chars"]) for line in text.lines),
    )
    column = table.columns["line"]
    for line_id, rows in drawn.marks.items():
        for row in rows:
            column[row] = line_id + 1
    payload["lines"] = [*text.lines, *drawn.lines]
    payload["bubbles"] = drawn.bubbles
    payload["uncovered"] = drawn.uncovered
    stats = payload["stats"]
    stats["lines"] = len(payload["lines"])
    stats["covered_strokes"] = drawn.covered
    stats["recognize_ms"] = drawn.recognize_ms
    stats["truncated"] = [
        *text.truncated,
        *(name for name in drawn.truncated if name not in text.truncated),
    ]
    return int(drawn.recognize_ms)


def extract_page(
    document: Any,
    number: int,
    budget: ExtractBudget,
    *,
    outline: bool,
    reader: Callable[..., Any] | None = None,
) -> tuple[bytes, bytes]:
    """``(page_json, primitives bundle)`` of the 1-based page ``number``. ``TooComplex`` when the
    page is past a bound; the caller turns that into the page's verdict. ``reader`` reads the text
    drawn as strokes (a request with ``recognize``); without it nothing of that is imported or
    done."""
    started = time.monotonic()
    page = document[number - 1]
    table, member = build(document, page, budget)
    groups = reuse.detect(table, member if table.attribution == "exact" else None)
    fonts = native_text.font_infos(document, page)
    text = native_text.from_rawdict(page.get_text("rawdict"), _matrix(page), fonts)
    payload: dict[str, Any] = {
        "page_no": number,
        "width_pt": round(float(page.rect.width), 2),
        "height_pt": round(float(page.rect.height), 2),
        "rotation": int(page.rotation),
        "attribution": table.attribution,
        "spans": text.spans,
        "lines": text.lines,
        "bubbles": [],
        "uncovered": [],
        "garbled": text.garbled,
        "overlaps": text.overlaps,
        "fonts": text.fonts,
        "links": links.page_links(document, page),
        "outline": links.outline(document) if outline else [],
        "xobjects": _xobjects(table, member),
        "groups": groups,
        "annotations": links.page_annotations(page),
        "stats": {
            "primitives": table.count,
            "unattributed": table.unattributed,
            "lines": len(text.lines),
            "covered_strokes": 0.0,
            "recognize_ms": 0,
            "extract_ms": 0,
            "hidden_characters": text.hidden,
            "garbled_chars": text.garbled_chars,
            "truncated": text.truncated,
        },
    }
    recognize_ms = 0 if reader is None else _add_drawn(table, text, payload, reader)
    bundle = encode(table)  # after the ``line`` column is set
    payload["stats"]["extract_ms"] = max(
        0, round((time.monotonic() - started) * 1000) - recognize_ms
    )
    body = _json_bytes(payload)
    if len(body) > frames.MAX_PAGE_JSON_BYTES_V2:
        raise TooComplex("page_json")
    if len(bundle) > frames.MAX_PRIMITIVES_BYTES:
        raise TooComplex("primitives")
    return body, bundle
