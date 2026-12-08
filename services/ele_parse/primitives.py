"""Drawing primitives of one page, in displayed page space (FR-VEC-01, 02, 07; LLD 3.1.3).

Runs ONLY inside the child. ``get_cdrawings(extended=True)`` returns paths in the page's
UNROTATED space (a probe on a page turned 90 degrees returned its original points); every point
is therefore moved through ``page.rotation_matrix`` and cut to the displayed page rectangle
(``page.rect``, which is the crop box after the rotation): a primitive wholly outside is dropped,
a line or rectangle partly outside is cut, and a curve or quad partly outside is kept whole;
both are flagged ``clipped`` (bit 0). Coordinates leave as hundredths of a point (an integer,
error <= 0.005 pt).

The bundle is ``EPP1``: fixed-width little-endian columns over the primitives in painting order,
each column compressed with zlib level 6, so equal pages give equal bytes (FR-ING-05, the
determinism test of LLD 5.4). Layout, all integers little-endian::

    "EPP1" | u32 version (1) | u32 n | u32 n_styles | u32 n_layers | u32 n_groups | u32 n_blocks
    then n_blocks x (u32 raw_length, u32 compressed_length), then the blocks in that order

Blocks, in order: the 17 columns of ``COLUMNS`` (name, type, one value per primitive), then the
three tables as UTF-8 JSON: ``styles`` ([width, stroke rgb or -1, fill rgb or -1, dash, cap,
join, opacity] per style), ``layers`` (OCG names, index 0 is "none" = ""), ``groups`` ([kind,
path] pairs, kind "x" for the Form XObject path and "m" for the marked-content path, index 0 is
"none"). A primitive is identified by ``(seq, item)``: MuPDF's drawing sequence number and its
index inside that path. The worker derives the id from them (``primitive_id`` in ``shared``);
this service never sees the file's id and an id is never a permission.
"""

from __future__ import annotations

import json
import struct
import sys
import time
import zlib
from array import array
from dataclasses import dataclass, field
from typing import Any, Final

from services.ele_parse import content_ops, contract, frames, links, native_text, reuse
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
_HEAD: Final = struct.Struct("<4sIIIIII")
_BLOCK: Final = struct.Struct("<II")
Point = tuple[float, float]
Box = tuple[float, float, float, float]
Matrix6 = tuple[float, float, float, float, float, float]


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
    styles: list[list[Any]] = field(default_factory=list)
    layers: list[str] = field(default_factory=lambda: [""])
    groups: list[list[str]] = field(default_factory=lambda: [["", ""]])
    attribution: str = "unavailable"

    @property
    def count(self) -> int:
        return len(self.columns["kind"])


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


def _matrix(page: Any) -> tuple[float, float, float, float, float, float]:
    m = page.rotation_matrix
    return (float(m.a), float(m.b), float(m.c), float(m.d), float(m.e), float(m.f))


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
    bounds = _bounds([a, b])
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


def _intern(table: list[Any], value: Any) -> int:
    try:
        return table.index(value)
    except ValueError:
        if len(table) >= MAX_TABLE:
            raise TooComplex("table") from None
        table.append(value)
        return len(table) - 1


def _push(table: Table, row: dict[str, int], owner: int) -> None:
    for name, _code in COLUMNS:
        table.columns[name].append(row.get(name, 0))
    table.owner.append(owner)


def _hundredths(value: float) -> int:
    return round(value * HUNDREDTHS)


@dataclass(frozen=True, slots=True)
class _View:
    """The page as the primitives see it: the rotation, the displayed rectangle, the scan."""

    matrix: Matrix6
    box: Box
    scan: content_ops.Scan | None


def _row(
    path_row: dict[str, int], tag: int, number: int, points: list[Point], flags: int
) -> dict[str, int]:
    row = {**path_row, "kind": tag, "item": number, "flags": path_row["flags"] | flags}
    corners = (("x0", "y0"), ("x1", "y1"), ("cx0", "cy0"), ("cx1", "cy1"))
    for names, point in zip(corners, points, strict=False):
        row[names[0]] = _hundredths(point[0])
        row[names[1]] = _hundredths(point[1])
    return row


def _closed_marker(path_row: dict[str, int], number: int, bounds: list[Point]) -> dict[str, int]:
    low_x, low_y, high_x, high_y = _bounds(bounds)
    return _row(path_row, KIND_CLOSED, number, [(low_x, low_y), (high_x, high_y)], 0)


def _is_closed(items: Any) -> bool:
    """A path of lines and curves that ends where it began (MuPDF writes the closing segment of
    ``h`` and ``s`` as an ordinary line, so the flag it offers is not enough)."""
    if len(items) < MIN_CLOSED_ITEMS or items[0][0] not in "lc" or items[-1][0] not in "lc":
        return False
    first, last = items[0][1], items[-1][2 if items[-1][0] == "l" else 4]
    return bool(abs(first[0] - last[0]) < CLOSE_EPSILON and abs(first[1] - last[1]) < CLOSE_EPSILON)


def _emit(table: Table, path: dict[str, Any], index: int, view: _View) -> None:
    style_index = _intern(table.styles, _style(path))
    layer = contract.clean(path.get("layer") or "", MAX_NAME_CHARS)
    kind = str(path.get("type", ""))
    flags = (FLAG_FILL if "f" in kind else 0) | (FLAG_STROKE if "s" in kind else 0)
    flags |= FLAG_EVEN_ODD if path.get("even_odd") else 0
    path_row = {
        "seq": int(path.get("seqno", 0)),
        "style": style_index,
        "layer": _intern(table.layers, layer) if layer else 0,
        "xobject": view.scan.x[index] if view.scan else 0,
        "mc": view.scan.m[index] if view.scan else 0,
        "flags": flags,
    }
    items = path.get("items", ())
    bounds: list[Point] = []
    for number, item in enumerate(items):
        shape = _shape(item, view.matrix, view.box)
        if shape is None:
            continue
        tag, points, clipped = shape
        bounds.extend(points)
        _push(table, _row(path_row, tag, number, points, clipped), index)
    if bounds and (path.get("closePath") or _is_closed(items)):
        _push(table, _closed_marker(path_row, len(items), bounds), index)


def build(document: Any, page: Any, budget: ExtractBudget) -> tuple[Table, content_ops.Scan]:
    """The page's primitives. ``TooComplex`` BEFORE MuPDF draws when the page's decoded content
    or its path elements are past the budget; also after, when the elements MuPDF returned are."""
    limit = budget.scan.max_content_bytes
    if content_ops.content_size(document, page, limit) > limit:
        raise TooComplex("content_length")
    scan = content_ops.scan_page(document, page, budget.scan)
    if scan.elements > budget.scan.max_elements:
        raise TooComplex("elements")
    paths = [p for p in page.get_cdrawings(extended=True) if p.get("type") in PATH_TYPES]
    if sum(len(p.get("items", ())) for p in paths) > budget.scan.max_elements:
        raise TooComplex("elements")
    if any(len(p.get("items", ())) > budget.max_path_items for p in paths):
        raise TooComplex("path_items")
    exact = content_ops.trusted(scan, len(paths))
    rect = page.rect
    view = _View(
        _matrix(page),
        (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)),
        scan if exact else None,
    )
    table = Table()
    for index, path in enumerate(paths):
        _emit(table, path, index, view)
    if exact:
        table.attribution = "exact"
        table.groups = [list(group) for group in scan.groups]
        if len(table.groups) > MAX_TABLE:
            raise TooComplex("table")
    return table, scan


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


def _xobjects(table: Table, scan: content_ops.Scan) -> list[dict[str, Any]]:
    """The Form XObjects the page invoked, with the box of what they drew and how often they
    were invoked; empty when the membership is not known."""
    if table.attribution != "exact":
        return []
    cols = table.columns
    boxes: dict[int, list[int]] = {}
    for i in range(table.count):
        group = cols["xobject"][i]
        if group == 0:
            continue
        x0, y0, x1, y1 = cols["x0"][i], cols["y0"][i], cols["x1"][i], cols["y1"][i]
        box = boxes.setdefault(group, [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)])
        box[0], box[1] = min(box[0], x0, x1), min(box[1], y0, y1)
        box[2], box[3] = max(box[2], x0, x1), max(box[3], y0, y1)
    return [
        {
            "g": group,
            "name": path,
            "box": [v / HUNDREDTHS for v in boxes[group]] if group in boxes else None,
            "uses": scan.uses.get(group, 0),
        }
        for group, (kind, path) in enumerate(scan.groups)
        if kind == "x"
    ]


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def extract_page(
    document: Any, number: int, budget: ExtractBudget, *, outline: bool
) -> tuple[bytes, bytes]:
    """``(page_json, primitives bundle)`` of the 1-based page ``number``. ``TooComplex`` when the
    page is past a bound; the caller turns that into the page's verdict."""
    started = time.monotonic()
    page = document[number - 1]
    table, scan = build(document, page, budget)
    groups = reuse.detect(table, scan if table.attribution == "exact" else None)
    fonts = native_text.font_infos(document, page)
    text = native_text.from_rawdict(page.get_text("rawdict"), page.rotation_matrix, fonts)
    bundle = encode(table)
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
        "xobjects": _xobjects(table, scan),
        "groups": groups,
        "annotations": links.page_annotations(page),
        "stats": {
            "primitives": table.count,
            "lines": len(text.lines),
            "covered_strokes": 0.0,
            "recognize_ms": 0,
            "extract_ms": round((time.monotonic() - started) * 1000),
            "hidden_characters": text.hidden,
            "garbled_chars": text.garbled_chars,
            "truncated": text.truncated,
        },
    }
    body = _json_bytes(payload)
    if len(body) > frames.MAX_PAGE_JSON_BYTES_V2:
        raise TooComplex("page_json")
    if len(bundle) > frames.MAX_PRIMITIVES_BYTES:
        raise TooComplex("primitives")
    return body, bundle


def failed_page(number: int) -> bytes:
    """The page JSON of a page that was judged and not read (LLD 3.1.1): the verdict alone, no
    reason a file could shape."""
    return _json_bytes({"page_no": number, "failed": contract.TOO_COMPLEX})
