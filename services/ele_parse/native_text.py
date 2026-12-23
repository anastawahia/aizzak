"""The text layer of a page: characters, spans, lines, overlaps, garbled regions (LLD 3.1.3 and
3.1.4 "the vector text"; FR-VEC-03, 04, 11).

``from_rawdict`` is PURE over the dictionary ``page.get_text("rawdict")`` returns (plus the page's
rotation and its font table), so every rule here is tested on real PDFs and on hand-made
dictionaries alike. Runs ONLY inside the child.

What it does, in order:

* Moves every box and direction through ``rotation_matrix(page)``: MuPDF text, like its drawings,
  is in the page's UNROTATED space (probe: a page turned 90 degrees keeps its text boxes).
* Drops a character drawn twice at the same place with the same code (a producer's fake bold):
  same character, origins at most ``0.3 x size`` apart (FR-VEC-04).
* Drops control and format characters (``contract.clean``) and counts them as
  ``stats.hidden_characters``: the original text is never emitted.
* Reads a line whose characters advance AGAINST its direction in logical order, and marks it
  ``mirrored`` (``dir`` says where the text points; the order of the origins says what was
  written first).
* Joins the pieces of one tag: raw lines on the same baseline, the same direction, with a gap of
  at most ``0.3 x size`` become ONE line (a space is added only when the gap is at least a fifth
  of the size and neither side holds one). A compound identifier is therefore never split at
  ``=``, ``+``, ``-``, ``:``, ``.`` or ``/``: those are ordinary characters of the line.
* Two lines whose characters overlap (two texts written over each other, at different angles or
  in two languages) stay TWO lines and the overlap is listed in ``overlaps`` (gap 37); nothing is
  merged and nothing is dropped.
* Marks a region ``garbled`` where at least 8 characters hold a share of 0.20 or more of
  unmapped (U+FFFD, NUL), Private Use Area characters, or characters of a CID font that has no
  ToUnicode map (MuPDF then reports the glyph ids as if they were Unicode, which looks plausible
  and is wrong). The lines of such a region do NOT enter as text. The branch that tests CJK
  bigrams against a frequency list is not built: no list under a permitted licence is available
  (``INC2-R-9``); it is stated as "not measured" in M-29.

Caps (each cut is named in ``stats.truncated``, never silent): ``lines`` (more than 1,500 lines),
``spans`` (a page of at most 10,000 span entries: the lines that would pass it are dropped),
``chars`` (spans' characters beyond 20,000 lose their boxes), ``line_chars`` (likewise for the
characters of ``lines``), ``line_text`` (a line text cut at 4,096 characters) and ``overlaps``
(the overlap pass spent its comparisons, or more than 512 pairs), ``chars_raw`` (more than
200,000 characters on the page: the rest are not read) and ``overlay`` (the doubled-character
pass spent its comparisons: the characters after that point are kept as they are). A lone
surrogate becomes U+FFFD.

Line geometry. ``angle`` is the direction of the text in degrees, counter-clockwise as the page
is shown, in [0, 360). ``box`` is the axis-aligned box; ``quad`` is the oriented box (start-top,
end-top, end-bottom, start-bottom) of height ``size``: 0.8 above the baseline, 0.2 below.
``height`` is the font size. A character's ``x0``/``x1`` in ``Line.chars`` are its offsets along
the line from its start, in points. A native character has ``conf`` 1.0 and ``alt`` null.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any, Final, NamedTuple

from services.ele_parse import contract

MAX_SPAN_CHARS: Final = 20_000  # characters carried with their boxes (spans, and apart, lines)
MAX_SPANS: Final = 10_000  # span entries of one page
MAX_LINES: Final = 1_500
MAX_OVERLAP_WORK: Final = 2_000_000  # comparisons the overlap pass may make on one page
MAX_OVERLAY_WORK: Final = 2_000_000  # comparisons of the doubled-character pass on one page
MAX_RAW_CHARS: Final = 200_000  # characters read from MuPDF's raw text before any pass runs
MIN_OVERLAY_CELL: Final = 1e-3  # pt: the grid of the doubled-character pass is never finer
MAX_OVERLAP_FOUND: Final = 5_000  # overlapping pairs it keeps before it stops looking
MAX_REGIONS: Final = 64
MAX_OVERLAPS: Final = 512
OVERLAY_EM: Final = 0.3
MIN_ORIENT_CHARS: Final = 2
MERGE_GAP_EM: Final = 0.3
MERGE_BACK_EM: Final = 0.1  # adjacent glyph boxes may overlap a little
SPACE_GAP_EM: Final = 0.2
BASELINE_EM: Final = 0.25
ANGLE_TOLERANCE_DEG: Final = 0.5
GARBLED_RATIO: Final = 0.20
GARBLED_MIN_CHARS: Final = 8
OVERLAP_MIN_AREA: Final = 0.25  # of the smaller character box
ASCENT_EM: Final = 0.8
DESCENT_EM: Final = 0.2
DECIMALS: Final = 2
FULL_TURN: Final = 360.0
MAX_FONT_NAME_CHARS: Final = 96
MAX_TEXT_CHARS: Final = 4_096
_PUA: Final = ((0xE000, 0xF8FF), (0xF0000, 0xFFFFD), (0x100000, 0x10FFFD))
_CJK: Final = ((0x2E80, 0x9FFF), (0xF900, 0xFAFF), (0xFF00, 0xFFEF), (0x20000, 0x2FA1F))
_SUBSET: Final = re.compile(r"^[A-Z]{6}\+")
_UNMAPPED: Final = frozenset({"\ufffd", "\x00"})
_SPACES: Final = frozenset({" ", "\u00a0", "\t"})
_CJK_ENCODINGS: Final = ("uni", "gb", "b5", "cns", "eten", "ksc", "jis", "euc", "hkscs")


@dataclass(slots=True)
class Char:
    c: str
    x0: float
    y0: float
    x1: float
    y1: float
    ox: float
    oy: float


@dataclass(slots=True)
class Span:
    font: str
    size: float
    color: int
    wmode: int
    dx: float
    dy: float
    chars: list[Char] = field(default_factory=list)
    mirrored: bool = False


@dataclass(slots=True)
class Joined:
    """One logical line: spans in reading order, on one baseline."""

    spans: list[Span]
    dx: float
    dy: float
    wmode: int
    mirrored: bool
    size: float
    u0: float = 0.0
    u1: float = 0.0
    v: float = 0.0
    text: str = ""
    chars: list[Char] = field(default_factory=list)
    box: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    bad: int = 0
    text_cut: bool = False  # the text was longer than ``MAX_TEXT_CHARS``
    by_x: list[Char] = field(default_factory=list)  # the overlap index: chars by ``x0``
    x0s: list[float] = field(default_factory=list)
    widest: float = 0.0


@dataclass(frozen=True, slots=True)
class FontInfo:
    name: str
    kind: str
    cid: bool
    embedded: bool
    has_tounicode: bool
    identity: bool


@dataclass(slots=True)
class TextResult:
    spans: list[dict[str, Any]] = field(default_factory=list)
    lines: list[dict[str, Any]] = field(default_factory=list)
    overlaps: list[dict[str, Any]] = field(default_factory=list)
    garbled: list[dict[str, Any]] = field(default_factory=list)
    fonts: list[dict[str, Any]] = field(default_factory=list)
    hidden: int = 0
    truncated: list[str] = field(default_factory=list)
    garbled_chars: int = 0


def _in(code: int, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(low <= code <= high for low, high in ranges)


def _round(value: float) -> float:
    return round(value, DECIMALS) + 0.0


def _apply(m: tuple[float, ...], x: float, y: float) -> tuple[float, float]:
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _norm(name: str) -> str:
    return _SUBSET.sub("", name)


# ------------------------------------------------------------------------------------ fonts
def font_infos(document: Any, page: Any) -> list[FontInfo]:
    """The page's fonts, sorted by (name, kind): what each one declares."""
    found: dict[tuple[str, str], FontInfo] = {}
    for xref, ext, raw_kind, basefont, _name, encoding, *_ in page.get_fonts(full=True):
        name = contract.clean(_norm(str(basefont)), MAX_FONT_NAME_CHARS)
        kind = contract.clean(raw_kind, contract.MAX_FONT_TYPE_CHARS)
        try:
            has_map = document.xref_get_key(int(xref), "ToUnicode")[0] != "null"
        except Exception:
            has_map = True  # cannot tell: do not accuse the font
        found.setdefault(
            (name, kind),
            FontInfo(
                name=name,
                kind=kind,
                cid=kind in ("Type0", "CIDFontType0", "CIDFontType2"),
                embedded=str(ext) != "n/a",
                has_tounicode=has_map,
                identity=str(encoding).startswith("Identity"),
            ),
        )
    return [found[key] for key in sorted(found)]


def _suspect_names(fonts: list[FontInfo]) -> frozenset[str]:
    """Font names whose every declaration is a CID font with an Identity encoding and no
    ToUnicode map: their text is not Unicode, whatever MuPDF printed."""
    by_name: dict[str, list[FontInfo]] = {}
    for font in fonts:
        by_name.setdefault(font.name, []).append(font)
    return frozenset(
        name
        for name, group in by_name.items()
        if all(f.cid and f.identity and not f.has_tounicode for f in group)
    )


def font_table(fonts: list[FontInfo], used_cjk: set[str]) -> list[dict[str, Any]]:
    """``fonts`` of the page JSON: a font that is not embedded is substituted by MuPDF's built-in
    one, which is the CJK fallback when the font's text is CJK (NFR-I18N-04)."""
    table = []
    for font in fonts:
        substituted = None
        if not font.embedded:
            substituted = "builtin_cjk" if font.name in used_cjk else "builtin_latin"
        table.append(
            {
                "name": font.name,
                "cid": font.cid,
                "embedded": font.embedded,
                "substituted": substituted,
            }
        )
    return table


# ------------------------------------------------------------------------------------ reading
def _no_surrogates(text: str) -> str:
    """A lone surrogate (a ToUnicode map can name one) is not text any UTF-8 consumer accepts:
    it becomes U+FFFD, which the garbled-region test counts as unmapped."""
    if text.isascii() or all(unicodedata.category(c) != "Cs" for c in text):
        return text
    return "".join("\ufffd" if unicodedata.category(c) == "Cs" else c for c in text)


def _read_span(raw: dict[str, Any], dx: float, dy: float, wmode: int, m: Any, limit: int) -> Span:
    span = Span(
        font=_norm(str(raw.get("font", ""))),
        size=float(raw.get("size", 0.0)),
        color=int(raw.get("color", 0)),
        wmode=wmode,
        dx=dx,
        dy=dy,
    )
    for char in raw.get("chars", ())[: max(limit, 0)]:
        x0, y0, x1, y1 = char["bbox"]
        corners = [_apply(m, x, y) for x in (x0, x1) for y in (y0, y1)]
        ox, oy = _apply(m, *char["origin"])
        span.chars.append(
            Char(
                c=_no_surrogates(str(char["c"])),
                x0=min(p[0] for p in corners),
                y0=min(p[1] for p in corners),
                x1=max(p[0] for p in corners),
                y1=max(p[1] for p in corners),
                ox=ox,
                oy=oy,
            )
        )
    return span


def _read_bounded(raw: dict[str, Any], m: Any) -> tuple[list[list[Span]], bool]:
    """Raw lines as lists of spans, directions moved to displayed space, and whether the read
    stopped at ``MAX_RAW_CHARS`` characters (the rest of the page's text is not read)."""
    lines: list[list[Span]] = []
    left = MAX_RAW_CHARS
    cut = False
    for block in raw.get("blocks", ()):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", ()):
            if left <= 0:
                return lines, True
            dx, dy = line.get("dir", (1.0, 0.0))
            dx, dy = _apply((m[0], m[1], m[2], m[3], 0.0, 0.0), dx, dy)
            wmode = int(line.get("wmode", 0))
            spans = []
            for raw_span in line.get("spans", ()):
                if len(raw_span.get("chars", ())) > left:
                    cut = True
                span = _read_span(raw_span, dx, dy, wmode, m, left)
                left -= len(span.chars)
                spans.append(span)
            if any(s.chars for s in spans):
                lines.append(spans)
    return lines, cut


def _read(raw: dict[str, Any], m: Any) -> list[list[Span]]:
    """Raw lines as lists of spans (see ``_read_bounded``)."""
    return _read_bounded(raw, m)[0]


def _reading(span: Span) -> tuple[float, float]:
    """The unit vector the text advances along: ``dir``, or ``dir`` turned clockwise (y down) for
    vertical writing."""
    return (span.dx, span.dy) if span.wmode == 0 else (-span.dy, span.dx)


def _drop_overlay(lines: list[list[Span]]) -> bool:
    """A character with the same code as an earlier one at almost the same origin is that
    character drawn twice (simulated bold): the later copy goes. The grid is never finer than
    ``MIN_OVERLAY_CELL`` and the comparisons are bounded (``MAX_OVERLAY_WORK``): True when they
    ran out, the characters after that point stay as they are."""
    seen: dict[tuple[str, int, int], list[tuple[float, float]]] = {}
    work = _Work(MAX_OVERLAY_WORK)
    try:
        for spans in lines:
            for span in spans:
                reach = OVERLAY_EM * span.size
                cell = max(reach, MIN_OVERLAY_CELL)
                kept: list[Char] = []
                for char in span.chars:
                    gx, gy = int(char.ox // cell), int(char.oy // cell)
                    near = False
                    for dx in (-1, 0, 1):
                        for dy in (-1, 0, 1):
                            origins = seen.get((char.c, gx + dx, gy + dy))
                            if origins:
                                work.spend(len(origins))
                                near = near or any(
                                    math.hypot(o[0] - char.ox, o[1] - char.oy) <= reach
                                    for o in origins
                                )
                    if near and char.c not in _SPACES:
                        continue
                    seen.setdefault((char.c, gx, gy), []).append((char.ox, char.oy))
                    kept.append(char)
                span.chars = kept
    except _OutOfWork:
        return True
    return False


def _strip_hidden(lines: list[list[Span]]) -> int:
    """Remove control and format characters; their number."""
    hidden = 0
    for spans in lines:
        for span in spans:
            kept = []
            for char in span.chars:
                if unicodedata.category(char.c) in ("Cc", "Cf") and char.c not in _SPACES:
                    hidden += 1
                else:
                    kept.append(char)
            span.chars = kept
    return hidden


def _orient(spans: list[Span]) -> None:
    """Put one raw line's characters in logical order. The origins of a line written against its
    own direction advance backwards along it: the line is then read in the reverse order and
    marked mirrored."""
    flat = [char for span in spans for char in span.chars]
    if len(flat) < MIN_ORIENT_CHARS:
        return
    ux, uy = _reading(spans[0])
    progress = sum((b.ox - a.ox) * ux + (b.oy - a.oy) * uy for a, b in pairwise(flat))
    if progress >= 0:
        return
    spans.reverse()
    for span in spans:
        span.chars.reverse()
        span.mirrored = True


def _axes(span: Span) -> tuple[float, float, float]:
    """(unit x, unit y, angle) of the way ``span`` advances; the angle is the text direction."""
    ux, uy = _reading(span)
    return ux, uy, math.degrees(math.atan2(-span.dy, span.dx)) % FULL_TURN


def _baseline(spans: list[Span]) -> tuple[float, float]:
    """(u of the first character's origin, v of its baseline) along the line's own axes."""
    ux, uy, _angle = _axes(spans[0])
    first = spans[0].chars[0]
    return first.ox * ux + first.oy * uy, -first.ox * uy + first.oy * ux


def _extent(spans: list[Span]) -> tuple[float, float]:
    """(start u, end u) of one raw line's characters along its axis."""
    ux, uy, _angle = _axes(spans[0])
    values = [
        x * ux + y * uy
        for span in spans
        for c in span.chars
        for x, y in ((c.x0, c.y0), (c.x1, c.y1), (c.x0, c.y1), (c.x1, c.y0))
    ]
    return min(values), max(values)


def _size(spans: list[Span]) -> float:
    return max((s.size for s in spans), default=1.0) or 1.0


def _rows(lines: list[list[Span]]) -> list[list[tuple[int, list[Span]]]]:
    """Raw lines (with their stream index) grouped by baseline: same writing mode, same angle
    bucket, baselines within a quarter of the size."""
    keyed = []
    for index, spans in enumerate(lines):
        _u, v = _baseline(spans)
        angle = _axes(spans[0])[2]
        bucket = round(angle / ANGLE_TOLERANCE_DEG) % round(FULL_TURN / ANGLE_TOLERANCE_DEG)
        keyed.append(((spans[0].wmode, bucket, v), index, spans))
    keyed.sort(key=lambda entry: entry[0])
    rows: list[list[tuple[int, list[Span]]]] = []
    anchor: tuple[int, int, float] | None = None
    for key, index, spans in keyed:
        tolerance = BASELINE_EM * _size(spans)
        if anchor is not None and key[:2] == anchor[:2] and abs(key[2] - anchor[2]) <= tolerance:
            rows[-1].append((index, spans))
        else:
            rows.append([(index, spans)])
            anchor = key
    return rows


def _runs(row: list[tuple[int, list[Span]]]) -> list[list[tuple[int, list[Span]]]]:
    """One baseline's raw lines split into the runs that touch: by start along the line, a new
    run where the gap exceeds ``MERGE_GAP_EM x size`` (or the lines overlap)."""
    ordered = sorted(row, key=lambda item: _extent(item[1])[0])
    runs: list[list[tuple[int, list[Span]]]] = []
    end = -math.inf
    for item in ordered:
        start, stop = _extent(item[1])
        size = _size(item[1])
        if runs and -MERGE_BACK_EM * size <= start - end <= MERGE_GAP_EM * size:
            runs[-1].append(item)
        else:
            runs.append([item])
        end = stop
    return runs


def _joined(run: list[tuple[int, list[Span]]]) -> Joined:
    spans = [span for _index, line in run for span in line]
    first = spans[0]
    _ux, _uy, _angle = _axes(first)
    joined = Joined(
        spans=spans,
        dx=first.dx,
        dy=first.dy,
        wmode=first.wmode,
        mirrored=any(s.mirrored for s in spans),
        size=_size(spans),
    )
    joined.u0, joined.v = _baseline(run[0][1])
    joined.u1 = _extent(run[-1][1])[1]
    text: list[str] = []
    gap_end: float | None = None
    for _index, line in run:
        start, stop = _extent(line)
        piece = "".join(c.c for s in line for c in s.chars)
        if (
            text
            and gap_end is not None
            and start - gap_end >= SPACE_GAP_EM * joined.size
            and text[-1][-1:] not in _SPACES
            and piece[:1] not in _SPACES
        ):
            text.append(" ")
        text.append(piece)
        gap_end = stop
        joined.chars.extend(c for s in line for c in s.chars)
    full = "".join(text)
    joined.text = full[:MAX_TEXT_CHARS]
    joined.text_cut = len(full) > MAX_TEXT_CHARS
    joined.box = (
        min(c.x0 for c in joined.chars),
        min(c.y0 for c in joined.chars),
        max(c.x1 for c in joined.chars),
        max(c.y1 for c in joined.chars),
    )
    return joined


def _is_bad(char: str) -> bool:
    return char in _UNMAPPED or _in(ord(char[0]), _PUA)


def _count_bad(joined: Joined, suspect: frozenset[str]) -> None:
    joined.bad = sum(
        len(span.chars) if span.font in suspect else sum(_is_bad(c.c) for c in span.chars)
        for span in joined.spans
    )


def _near(a: Joined, b: Joined) -> bool:
    reach = max(a.size, b.size)
    return not (
        a.box[0] - reach > b.box[2]
        or b.box[0] - reach > a.box[2]
        or a.box[1] - reach > b.box[3]
        or b.box[1] - reach > a.box[3]
    )


def _clusters(bad: list[int], lines: list[Joined]) -> list[list[int]]:
    """Garbled lines that sit within one line height of each other (union-find)."""
    parent = {i: i for i in bad}

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in pairwise(sorted(bad, key=lambda i: lines[i].box[1])):
        if _near(lines[a], lines[b]):
            parent[find(b)] = find(a)
    groups: dict[int, list[int]] = {}
    for i in bad:
        groups.setdefault(find(i), []).append(i)
    return [sorted(group) for _root, group in sorted(groups.items())]


def _pass_garbled(
    lines: list[Joined], suspect: frozenset[str]
) -> tuple[list[Joined], list[dict[str, Any]], int]:
    """Split ``lines`` into those that enter as text and the garbled regions."""
    for joined in lines:
        _count_bad(joined, suspect)
    bad = [i for i, j in enumerate(lines) if j.chars and j.bad / len(j.chars) >= GARBLED_RATIO]
    dropped: set[int] = set()
    regions: list[dict[str, Any]] = []
    total = 0
    for group in _clusters(bad, lines):
        members = [lines[i] for i in group]
        chars = sum(len(m.chars) for m in members)
        if chars < GARBLED_MIN_CHARS:
            continue
        dropped.update(group)
        total += chars
        unmapped = sum(
            1
            for m in members
            for s in m.spans
            for c in s.chars
            if c.c in _UNMAPPED or s.font in suspect
        )
        regions.append(
            {
                "box": [
                    _round(min(m.box[0] for m in members)),
                    _round(min(m.box[1] for m in members)),
                    _round(max(m.box[2] for m in members)),
                    _round(max(m.box[3] for m in members)),
                ],
                "chars": chars,
                "why": "unmapped" if unmapped * 2 >= sum(m.bad for m in members) else "pua",
            }
        )
    kept = [j for i, j in enumerate(lines) if i not in dropped]
    return kept, regions[:MAX_REGIONS], total


def _overlap_area(a: Char, b: Char) -> float:
    width = min(a.x1, b.x1) - max(a.x0, b.x0)
    height = min(a.y1, b.y1) - max(a.y0, b.y0)
    return width * height if width > 0 and height > 0 else 0.0


class _OutOfWork(Exception):
    """The overlap pass spent its comparisons."""


@dataclass(slots=True)
class _Work:
    left: int

    def spend(self, amount: int = 1) -> None:
        self.left -= amount
        if self.left < 0:
            raise _OutOfWork


def _index(joined: Joined) -> None:
    """Order the characters of ``joined`` by ``x0``, once, for the overlap search."""
    joined.by_x = sorted(joined.chars, key=lambda c: c.x0)
    joined.x0s = [c.x0 for c in joined.by_x]
    joined.widest = max((c.x1 - c.x0 for c in joined.chars), default=0.0)


def _first_at_least(values: list[float], bound: float) -> int:
    """Index of the first of the ascending ``values`` that is >= ``bound`` (``bisect_left``)."""
    low, high = 0, len(values)
    while low < high:
        middle = (low + high) // 2
        if values[middle] < bound:
            low = middle + 1
        else:
            high = middle
    return low


def _first_above(values: list[float], bound: float) -> int:
    """Index of the first of the ascending ``values`` that is > ``bound`` (``bisect_right``)."""
    low, high = 0, len(values)
    while low < high:
        middle = (low + high) // 2
        if values[middle] <= bound:
            low = middle + 1
        else:
            high = middle
    return low


def _crossed(a: Joined, b: Joined, work: _Work) -> bool:
    """True when a character of ``a`` and one of ``b`` overlap by a quarter of the smaller's area.
    The shorter line is walked and the other searched by ``x0`` (the candidates start no more
    than ``widest`` before the character ends), every step paid for from ``work``."""
    small, big = (a, b) if len(a.chars) <= len(b.chars) else (b, a)
    for ca in small.chars:
        work.spend()
        low = _first_at_least(big.x0s, ca.x0 - big.widest)
        high = _first_above(big.x0s, ca.x1)
        work.spend(high - low)
        for cb in big.by_x[low:high]:
            area = _overlap_area(ca, cb)
            small_area = min((ca.x1 - ca.x0) * (ca.y1 - ca.y0), (cb.x1 - cb.x0) * (cb.y1 - cb.y0))
            if area > 0 and area >= OVERLAP_MIN_AREA * small_area:
                return True
    return False


def _overlaps(lines: list[Joined]) -> tuple[list[dict[str, Any]], bool]:
    """The overlapping pairs of ``lines`` (the caller passes at most ``MAX_LINES``) and whether
    the list is cut short: the pass has a budget of comparisons for the page, and keeps at most
    ``MAX_OVERLAP_FOUND`` pairs, at most ``MAX_OVERLAPS`` of which leave."""
    found: list[dict[str, Any]] = []
    work = _Work(MAX_OVERLAP_WORK)
    cut = False
    order = sorted(range(len(lines)), key=lambda i: lines[i].box[0])
    try:
        for position, i in enumerate(order):
            a = lines[i]
            for j in order[position + 1 :]:
                work.spend()
                b = lines[j]
                if b.box[0] > a.box[2]:
                    break
                low_y, high_y = max(a.box[1], b.box[1]), min(a.box[3], b.box[3])
                if low_y >= high_y:
                    continue
                if not a.by_x:
                    _index(a)
                if not b.by_x:
                    _index(b)
                if not _crossed(a, b, work):
                    continue
                first, second = sorted((i, j))
                box = [
                    _round(max(a.box[0], b.box[0])),
                    _round(low_y),
                    _round(min(a.box[2], b.box[2])),
                    _round(high_y),
                ]
                found.append({"a": first, "b": second, "box": box})
                if len(found) >= MAX_OVERLAP_FOUND:
                    raise _OutOfWork
    except _OutOfWork:
        cut = True
    found.sort(key=lambda o: (o["a"], o["b"]))
    return found[:MAX_OVERLAPS], cut or len(found) > MAX_OVERLAPS


def _hex(color: int) -> str:
    return f"#{color & 0xFFFFFF:06x}"


def _joined_lines(lines: list[list[Span]]) -> list[Joined]:
    runs = [run for row in _rows(lines) for run in _runs(row)]
    runs.sort(key=lambda run: min(index for index, _spans in run))
    return [_joined(run) for run in runs]


def _line_axes(joined: Joined) -> tuple[float, float, float, float]:
    """(ux, uy, start u, end u) of the characters of ``joined`` along its reading axis."""
    ux, uy = _reading(joined.spans[0])
    values = [
        x * ux + y * uy
        for c in joined.chars
        for x, y in ((c.x0, c.y0), (c.x1, c.y1), (c.x0, c.y1), (c.x1, c.y0))
    ]
    return ux, uy, min(values), max(values)


def _quad(joined: Joined, ux: float, uy: float, start: float, end: float) -> list[float]:
    top = joined.v - ASCENT_EM * joined.size
    bottom = joined.v + DESCENT_EM * joined.size
    out: list[float] = []
    for u, v in ((start, top), (end, top), (end, bottom), (start, bottom)):
        out.extend((_round(u * ux - v * uy), _round(u * uy + v * ux)))
    return out


def _line_json(
    index: int, joined: Joined, span_ids: list[int], with_chars: bool = True
) -> dict[str, Any]:
    ux, uy, start, end = _line_axes(joined)
    angle = math.degrees(math.atan2(-joined.dy, joined.dx)) % FULL_TURN
    chars = []
    for c in joined.chars if with_chars else ():
        values = [
            x * ux + y * uy for x, y in ((c.x0, c.y0), (c.x1, c.y1), (c.x0, c.y1), (c.x1, c.y0))
        ]
        chars.append(
            {
                "c": c.c,
                "conf": 1.0,
                "alt": None,
                "x0": _round(min(values) - start),
                "x1": _round(max(values) - start),
            }
        )
    return {
        "i": index,
        "source": "native",
        "method": "vector_text",
        "text": joined.text,
        "box": [_round(v) for v in joined.box],
        "quad": _quad(joined, ux, uy, start, end),
        "angle": _round(angle),
        "height": _round(joined.size),
        "conf": 1.0,
        "chars": chars,
        "spans": span_ids,
        "prims": [],
        "reading": None,
    }


def _span_json(
    index: int, span: Span, font_ids: dict[str, int], suspect: frozenset[str], with_chars: bool
) -> dict[str, Any]:
    bad = len(span.chars) if span.font in suspect else sum(_is_bad(c.c) for c in span.chars)
    return {
        "i": index,
        "text": "".join(c.c for c in span.chars),
        "chars": (
            [[c.c, _round(c.x0), _round(c.y0), _round(c.x1), _round(c.y1)] for c in span.chars]
            if with_chars
            else []
        ),
        "font": font_ids.get(span.font, -1),
        "size": _round(span.size),
        "color": _hex(span.color),
        "angle": _round(math.degrees(math.atan2(-span.dy, span.dx)) % FULL_TURN),
        "wmode": span.wmode,
        "mirrored": span.mirrored,
        "layer": 0,
        "garbled": bool(span.chars) and bad / len(span.chars) >= GARBLED_RATIO,
    }


def _cleaned(raw: dict[str, Any], m: Any, result: TextResult) -> list[list[Span]]:
    """The raw lines read (at most ``MAX_RAW_CHARS`` characters), stripped of hidden characters
    and of doubled ones, each line in logical order; the cuts are named in ``result``."""
    raw_lines, raw_cut = _read_bounded(raw, m)
    if raw_cut:
        result.truncated.append("chars_raw")
    result.hidden = _strip_hidden(raw_lines)
    if _drop_overlay(raw_lines):
        result.truncated.append("overlay")
    cleaned = []
    for spans in raw_lines:
        kept = [s for s in spans if s.chars]
        if kept:
            _orient(kept)
            cleaned.append(kept)
    return cleaned


class Turn(NamedTuple):
    """A matrix in PDF row vectors, with the attribute names of ``pymupdf.Matrix``."""

    a: float
    b: float
    c: float
    d: float
    e: float
    f: float


def rotation_matrix(page: Any) -> Turn:
    """Unrotated page space (where MuPDF reports drawings and text) to DISPLAYED space. Not
    ``page.rotation_matrix``: PyMuPDF builds that from the box sizes without ``/UserUnit``, while
    the coordinates it is applied to and ``page.rect`` are scaled by it."""
    width, height = float(page.rect.width), float(page.rect.height)
    turns = {
        90: Turn(0.0, 1.0, -1.0, 0.0, width, 0.0),
        180: Turn(-1.0, 0.0, 0.0, -1.0, width, height),
        270: Turn(0.0, -1.0, 1.0, 0.0, 0.0, height),
    }
    return turns.get(int(page.rotation) % 360, Turn(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))


def from_rawdict(raw: dict[str, Any], matrix: Any, fonts: list[FontInfo]) -> TextResult:
    """The text of a page: ``raw`` is ``page.get_text("rawdict")``, ``matrix`` what
    ``rotation_matrix(page)`` gives and ``fonts`` its ``font_infos``."""
    m = (
        float(matrix.a),
        float(matrix.b),
        float(matrix.c),
        float(matrix.d),
        float(matrix.e),
        float(matrix.f),
    )
    result = TextResult()
    cleaned = _cleaned(raw, m, result)
    suspect = _suspect_names(fonts)
    lines, result.garbled, result.garbled_chars = _pass_garbled(_joined_lines(cleaned), suspect)
    kept_lines = lines[:MAX_LINES]
    result.overlaps, overlaps_cut = _overlaps(kept_lines)
    if overlaps_cut:
        result.truncated.append("overlaps")
    font_ids: dict[str, int] = {}
    for position, font in enumerate(fonts):
        font_ids.setdefault(font.name, position)
    budget = MAX_SPAN_CHARS  # characters carried with boxes: spans' and lines', each its own
    line_budget = MAX_SPAN_CHARS
    emitted = 0
    for index, joined in enumerate(kept_lines):
        if len(result.spans) + len(joined.spans) > MAX_SPANS:
            result.truncated.append("spans")
            break
        ids = []
        for span in joined.spans:
            with_chars = len(span.chars) <= budget
            budget -= len(span.chars) if with_chars else 0
            if not with_chars and "chars" not in result.truncated:
                result.truncated.append("chars")
            ids.append(len(result.spans))
            result.spans.append(_span_json(len(result.spans), span, font_ids, suspect, with_chars))
        line_chars = len(joined.chars) <= line_budget
        line_budget -= len(joined.chars) if line_chars else 0
        if not line_chars and "line_chars" not in result.truncated:
            result.truncated.append("line_chars")
        if joined.text_cut and "line_text" not in result.truncated:
            result.truncated.append("line_text")
        result.lines.append(_line_json(index, joined, ids, line_chars))
        emitted += 1
    if len(lines) > MAX_LINES:
        result.truncated.append("lines")
    result.overlaps = [o for o in result.overlaps if o["a"] < emitted and o["b"] < emitted]
    cjk = {s.font for j in lines for s in j.spans if any(_in(ord(c.c[0]), _CJK) for c in s.chars)}
    result.fonts = font_table(fonts, cjk)
    return result
