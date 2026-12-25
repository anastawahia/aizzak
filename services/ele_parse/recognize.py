"""Read the lines ``lines.py`` isolated (LLD 3.1.4, steps 8 to 11). Runs ONLY inside a child
that was asked to recognise: it imports NumPy, and ``load`` imports ONNX Runtime.

The order in the child is ``lockdown.lock``, ``load`` (every thread of the sessions starts here),
``lockdown.seal``, and only then the request's file (``child.main``). ``load`` therefore touches
nothing but the models directory, and PyMuPDF is imported where a picture is drawn, after it.

* The picture of a line holds its own primitives only, turned to read left to right, black on
  white, ``TEXT_PX`` high with ``MARGIN_PX`` around. A line wider than the model takes is cut at
  its widest gaps.
* Batches of like widths, padded to a multiple of ``WIDTH_STEP``. CTC is decoded greedily: a
  character's confidence is its highest probability over its steps, its alternative the best
  other character at that step.
* A vertical line is always read upwards and downwards; the better reading stays. Two different
  texts that would both be accepted leave it below ``min_accept_confidence``
  (``inc-2/pr-c/design.md`` 3.11), and so do two close readings of stroked text
  (``STROKED_MARGIN``).
* A line with a drawing of a character's size left at an end stays below it too.
* Every line read here says ``doubtful``: true when one of these two rules held it back. Its
  confidence is only lowered below the acceptance of its primitives, which a reader with a lower
  threshold of its own would still pass, so the doubt is said in so many words. A native text
  line has no such key.

Text read from a drawing is returned to the caller and goes nowhere else: nothing here logs.
"""

from __future__ import annotations

import importlib
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path
from typing import Any, Final

import numpy as np

from services.ele_parse import contract, lines, models

HEIGHT_PX: Final = 48  # the input height of the PP-OCR recognisers
TEXT_PX: Final = 40
MARGIN_PX: Final = 4
MIN_STROKE_PX: Final = 1.4
MAX_STROKE_PX: Final = 8.0
WIDTH_STEP: Final = 32
MAX_WIDTH_PX: Final = 1_280
BATCH_LINES: Final = 16
BATCH_PIXELS: Final = 10_240  # the padded widths of one batch added up
# a "line" piled higher than this is a drawing, not text: it is not drawn or read
MAX_LINE_PRIMS: Final = 4_000
MAX_TEXT_CHARS: Final = 4_096
UNCOVERED_MAX: Final = lines.MAX_UNCOVERED
# Stroked text only (no filled outline): the two readings of a vertical line also count as equal
# claims when their confidences are closer than this. A single-stroke "E5" read upwards is "53"
# at 0.99 while the true reading scores 0.78, under the accept threshold
STROKED_MARGIN: Final = 0.22
_OUTPUT_AXES: Final = 3  # pictures, steps, classes
_HUNDREDTHS: Final = 100.0
_BLANK: Final = 0
_VERTICAL: Final = {90: "up", 270: "down"}
# (along, down) of a text frame for the page point (x, y), per angle of the text
_FRAME: Final = {
    0: ((1.0, 0.0), (0.0, 1.0)),
    90: ((0.0, -1.0), (1.0, 0.0)),
    180: ((-1.0, 0.0), (0.0, -1.0)),
    270: ((0.0, 1.0), (-1.0, 0.0)),
}

Array = np.ndarray[Any, Any]


class Engine:
    """The sessions of one child. ``classes`` is what an output class means: the CTC blank (an
    empty string), the characters of the model, a space."""

    def __init__(self, recognizer: Any, charset: Sequence[str], detector: Any = None) -> None:
        self.classes: tuple[str, ...] = ("", *charset, " ")
        self._recognizer = recognizer
        self.detector = detector  # ``scan`` alone uses it

    def detect(self, batch: Array) -> Array:
        """``(1, 3, height, width)`` to the detector's text map ``(1, 1, height, width)``."""
        if self.detector is None:
            raise models.ModelsError("no detector was loaded")
        name = self.detector.get_inputs()[0].name
        return np.asarray(self.detector.run(None, {name: batch})[0])

    def infer(self, batch: Array) -> Array:
        """``(n, 3, 48, width)`` in -1..1 to ``(n, steps, classes)`` probabilities."""
        name = self._recognizer.get_inputs()[0].name
        return np.asarray(self._recognizer.run(None, {name: batch})[0])


def _session(ort: Any, data: bytes, threads: int) -> Any:
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.enable_mem_pattern = False
    return ort.InferenceSession(data, sess_options=options, providers=["CPUExecutionProvider"])


def load(models_dir: Path, threads: int, *, detector: bool = False) -> Engine:
    """The sessions, each built from the very bytes whose hash was compared."""
    found = models.read(models_dir)
    if found is None:
        raise models.ModelsError("no recogniser in the models directory")
    data = models.load(found.recognizer.path, found.recognizer.sha256)
    ort = importlib.import_module("onnxruntime")
    ort.disable_telemetry_events()
    session = _session(ort, data, threads)
    expected = found.recognizer.charset_sha256
    if found.recognizer.charset_path is None:
        text = session.get_modelmeta().custom_metadata_map.get("character", "")
        charset = models.charset_lines(text, expected)
    else:
        charset = models.read_charset(found.recognizer.charset_path, expected)
    det = None
    if detector:
        if found.detector is None:
            raise models.ModelsError("no detector in the models directory")
        det = _session(ort, models.load(found.detector.path, found.detector.sha256), threads)
    engine = Engine(session, charset, det)
    # one blank picture: whatever the first run would start, it starts before the seal; and the
    # list must be as long as the model's output
    probe = engine.infer(np.zeros((1, 3, HEIGHT_PX, WIDTH_STEP), dtype=np.float32))
    if probe.ndim != _OUTPUT_AXES or probe.shape[2] != len(engine.classes):
        raise models.ModelsError("the character list does not fit the model")
    if det is not None:
        engine.detect(np.zeros((1, 3, WIDTH_STEP, WIDTH_STEP), dtype=np.float32))
    return engine


# ------------------------------------------------------------------------------------ the reading
@dataclass(frozen=True, slots=True)
class Char:
    c: str
    conf: float
    alt: tuple[str, float] | None
    x0: float  # pixels of its picture
    x1: float


def _decode(probabilities: Array, classes: tuple[str, ...], stride: float) -> list[Char]:
    """Greedy CTC of one picture: ``(steps, classes)``."""
    best = probabilities.argmax(axis=1)
    edges = [0, *(np.flatnonzero(np.diff(best)) + 1).tolist(), len(best)]
    found: list[Char] = []
    for start, stop in pairwise(edges):
        chosen = int(best[start])
        if chosen == _BLANK:
            continue
        peak = start + int(probabilities[start:stop, chosen].argmax())
        others = np.array(probabilities[peak], dtype=np.float64)
        confidence = float(others[chosen])
        others[[_BLANK, chosen]] = -1.0
        second = int(others.argmax())
        alt = (
            (classes[second], round(min(max(float(others[second]), 0.0), 1.0), 4))
            if others[second] >= 0.0
            else None
        )
        conf = round(min(max(confidence, 0.0), 1.0), 4)
        found.append(Char(classes[chosen], conf, alt, start * stride, stop * stride))
    return found


def _padded(width: int) -> int:
    return min(MAX_WIDTH_PX, math.ceil(max(width, 1) / WIDTH_STEP) * WIDTH_STEP)


def batches(widths: Sequence[int]) -> list[list[int]]:
    """Positions of ``widths`` in batches, narrow first: at most ``BATCH_LINES`` pictures and
    ``BATCH_PIXELS`` of padded width in each."""
    found: list[list[int]] = []
    for position in sorted(range(len(widths)), key=lambda i: (widths[i], i)):
        wide = _padded(widths[position])
        if found and len(found[-1]) < BATCH_LINES and (len(found[-1]) + 1) * wide <= BATCH_PIXELS:
            found[-1].append(position)
        else:
            found.append([position])
    return found


def transcribe(engine: Engine, pictures: Sequence[Array]) -> list[list[Char]]:
    """The characters of every picture (``(48, width)`` gray bytes, width at most 1,280), in the
    order given; their places are in the picture's pixels."""
    found: list[list[Char]] = [[] for _ in pictures]
    for members in batches([picture.shape[1] for picture in pictures]):
        wide = max(_padded(pictures[i].shape[1]) for i in members)
        # past a picture's end the input is 0, the middle gray, as the models were trained
        batch = np.zeros((len(members), 3, HEIGHT_PX, wide), dtype=np.float32)
        for row, position in enumerate(members):
            picture = pictures[position]
            batch[row, :, :, : picture.shape[1]] = picture.astype(np.float32) / 127.5 - 1.0
        output = engine.infer(batch)
        stride = wide / output.shape[1]
        for row, position in enumerate(members):
            found[position] = _decode(output[row], engine.classes, stride)
    return found


# ----------------------------------------------------------------------------------- the pictures
@dataclass(frozen=True, slots=True)
class Piece:
    """One picture of a line, or of a part of a long one."""

    rows: tuple[int, ...]
    spaced: bool  # a word gap comes before it
    start: float  # points along the line where the picture's text starts
    scale: float  # pixels per point
    picture: Array


def _framed(box: lines.Box, angle: int) -> tuple[float, float, float, float]:
    """A page box as ``(u0, v0, u1, v1)`` of the text frame of ``angle``."""
    (ux, uy), (vx, vy) = _FRAME[angle]
    corners = [(x, y) for x in (box[0], box[2]) for y in (box[1], box[3])]
    along = [x * ux + y * uy for x, y in corners]
    down = [x * vx + y * vy for x, y in corners]
    return min(along), min(down), max(along), max(down)


def _points(columns: Any, row: int, angle: int) -> list[tuple[float, float]]:
    """The points of a primitive in the text frame: start, end and controls for a line, a curve
    or a rectangle's two corners; the four corners of a quad."""
    (ux, uy), (vx, vy) = _FRAME[angle]
    kind = columns["kind"][row]
    names = (("x0", "y0"), ("x1", "y1"), ("cx0", "cy0"), ("cx1", "cy1"))
    used = names if kind in (contract.KIND_CURVE, contract.KIND_QUAD) else names[:2]
    page = [(columns[x][row] / _HUNDREDTHS, columns[y][row] / _HUNDREDTHS) for x, y in used]
    if kind == contract.KIND_RECT:
        (x0, y0), (x1, y1) = page
        page = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return [(x * ux + y * uy, x * vx + y * vy) for x, y in page]


def _cut(
    spans: list[tuple[float, float, int]], limit: float, word_gap: float
) -> list[tuple[list[int], bool, float, float]]:
    """``(rows, a word gap before, u0, u1)`` of the parts of a line that are at most ``limit``
    points long, cut at the widest gap between primitives (the middlemost of equal ones). A part
    with no gap stays whole and is squeezed."""
    spans.sort()
    found: list[tuple[list[int], bool, float, float]] = []
    pending = [(0, len(spans), False)]
    while pending:
        first, stop, spaced = pending.pop()
        part = spans[first:stop]
        low, high = part[0][0], max(s[1] for s in part)
        best: tuple[float, float, int] | None = None
        if high - low > limit:
            reach = part[0][1]
            for place in range(1, len(part)):
                gap = part[place][0] - reach
                if gap > 0:
                    rank = (round(gap, 2), -abs(part[place][0] - (low + high) / 2), place)
                    if best is None or rank > best:
                        best = rank
                reach = max(reach, part[place][1])
        if best is None:
            found.append(([s[2] for s in part], spaced, low, high))
            continue
        middle = first + best[2]
        pending.append((middle, stop, best[0] > word_gap))
        pending.append((first, middle, spaced))  # popped first: the parts stay in order
    return found


def _draw(document: Any, table: Any, rows: Sequence[int], angle: int, to_px: Any, scale: float,
          width: int) -> Array:  # fmt: skip
    """The picture of the primitives ``rows``: each path keeps its width (at least
    ``MIN_STROKE_PX``) and its fill, everything black on white."""
    pymupdf = importlib.import_module("pymupdf")
    columns = table.columns
    page = document.new_page(width=width, height=HEIGHT_PX)
    shape = page.new_shape()
    key: tuple[float, bool, bool, int] | None = None

    def finish() -> None:
        if key is not None:
            stroke, filled, even_odd, _path = key
            shape.finish(
                width=stroke,
                color=(0, 0, 0),
                fill=(0, 0, 0) if filled else None,
                even_odd=even_odd,
                closePath=False,
                lineCap=1,
                lineJoin=1,
            )

    for row in sorted(rows):
        style = table.styles[columns["style"][row]]
        flags = columns["flags"][row]
        stroke = min(max(style[0] * scale, MIN_STROKE_PX), MAX_STROKE_PX)
        filled = bool(flags & contract.FLAG_FILL)
        # the stroked paths of one width are one drawing; a filled path is filled by itself
        mine = (
            round(stroke, 2),
            filled,
            bool(flags & contract.FLAG_EVEN_ODD),
            table.owner[row] if filled else -1,
        )
        if mine != key:
            finish()
            key = mine
        points = [to_px(u, v) for u, v in _points(columns, row, angle)]
        kind = columns["kind"][row]
        if kind == contract.KIND_LINE:
            shape.draw_line(points[0], points[1])
        elif kind == contract.KIND_CURVE:
            shape.draw_bezier(points[0], points[2], points[3], points[1])
        else:  # a rectangle's corners go round; a quad's are upper left, upper right, lower two
            order = (0, 1, 2, 3, 0) if kind == contract.KIND_RECT else (0, 1, 3, 2, 0)
            shape.draw_polyline([points[i] for i in order])
    finish()
    shape.commit()
    pixmap = page.get_pixmap(colorspace=pymupdf.csGRAY, alpha=False)
    picture = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.stride)
    picture = picture[:, : pixmap.width].copy()
    document.delete_page(-1)
    return np.asarray(picture)


def _pictures(
    document: Any, table: Any, line: lines.TextLine, angle: int, word_gap_ratio: float
) -> list[Piece]:
    u0, v0, u1, v1 = _framed(line.box, angle)
    across = max(v1 - v0, line.height, 0.5)
    scale = TEXT_PX / across
    top = v0 - (across - (v1 - v0)) / 2  # a flat line sits in the middle of its height
    spans = []
    for row in line.prims:
        along = [u for u, _v in _points(table.columns, row, angle)]
        spans.append((min(along), max(along), row))
    room = (MAX_WIDTH_PX - 2 * MARGIN_PX) / scale
    pieces: list[Piece] = []
    for rows, spaced, first, last in _cut(spans, room, word_gap_ratio * line.height):
        # a primitive kept whole past the page may reach beyond the line's box
        low, high = max(first, u0), min(last, u1)
        text_px = max(1.0, min((high - low) * scale, MAX_WIDTH_PX - 2.0 * MARGIN_PX))
        along_scale = text_px / (high - low) if high > low else scale

        def to_px(u: float, v: float, low: float = low, sx: float = along_scale) -> Any:
            return (MARGIN_PX + (u - low) * sx, MARGIN_PX + (v - top) * scale)

        width = math.ceil(text_px) + 2 * MARGIN_PX
        picture = _draw(document, table, rows, angle, to_px, scale, width)
        pieces.append(Piece(tuple(rows), spaced, low - u0, along_scale, picture))
    return pieces


# --------------------------------------------------------------------------------------- the page
@dataclass(frozen=True, slots=True)
class Options:
    lines: lines.LineOptions
    min_line_confidence: float
    min_accept_confidence: float

    @classmethod
    def of(cls, values: dict[str, float], angles: Sequence[int]) -> Options:
        """From ``options.lines`` and ``options.angles`` of a request the contract accepted."""
        chosen: dict[str, Any] = dict(contract.line_options(values))
        line, accept = chosen.pop("min_line_confidence"), chosen.pop("min_accept_confidence")
        chosen["uncovered_min_strokes"] = int(chosen["uncovered_min_strokes"])
        return cls(lines.LineOptions(angles=tuple(angles), **chosen), line, accept)


@dataclass(frozen=True, slots=True)
class Drawn:
    """What recognition adds to one page (the shapes of the page JSON)."""

    lines: list[dict[str, Any]]
    marks: dict[int, tuple[int, ...]]  # line id to the rows that say they are that text
    bubbles: list[dict[str, Any]]
    uncovered: list[dict[str, Any]]
    covered: float
    truncated: list[str]
    recognize_ms: int


@dataclass(frozen=True, slots=True)
class Read:
    """One reading of one line: its characters (places in points along it) and their mean."""

    angle: int
    chars: list[dict[str, Any]]
    conf: float
    doubtful: bool = False  # the safety net or the direction rule held it back


def assemble(pieces: list[Piece], read: list[list[Char]], angle: int, length: float) -> Read:
    chars: list[dict[str, Any]] = []
    scores: list[float] = []
    for piece, found in zip(pieces, read, strict=True):
        mine: list[dict[str, Any]] = []
        for char in found:
            text = contract.clean(char.c, MAX_TEXT_CHARS)
            if not text:
                continue
            low, high = (
                min(max(piece.start + (x - MARGIN_PX) / piece.scale, 0.0), length)
                for x in (char.x0, char.x1)
            )
            alt = None
            if char.alt is not None:
                alt = [contract.clean(char.alt[0], MAX_TEXT_CHARS), char.alt[1]]
            mine.append(
                {"c": text, "conf": char.conf, "alt": alt, "x0": round(low, 2),
                 "x1": round(high, 2)}
            )  # fmt: skip
            scores.append(char.conf)
        if mine and chars and piece.spaced and mine[0]["c"] != " " and chars[-1]["c"] != " ":
            # the gap the line was cut at: between two words, and in neither picture
            chars.append(
                {
                    "c": " ",
                    "conf": min(chars[-1]["conf"], mine[0]["conf"]),
                    "alt": None,
                    "x0": chars[-1]["x1"],
                    "x1": mine[0]["x0"],
                }
            )
        chars += mine
    while chars and chars[0]["c"].isspace():
        del chars[0]
    while chars and chars[-1]["c"].isspace():
        del chars[-1]
    del chars[MAX_TEXT_CHARS:]
    confidence = round(sum(scores) / len(scores), 4) if chars else 0.0
    return Read(angle, chars, confidence)


def _read_at(
    document: Any,
    table: Any,
    engine: Engine,
    wanted: Sequence[tuple[lines.TextLine, int]],
    word_gap_ratio: float,
) -> list[Read]:
    """Each line read at the angle beside it."""
    pieces = [_pictures(document, table, line, angle, word_gap_ratio) for line, angle in wanted]
    found = iter(transcribe(engine, [piece.picture for mine in pieces for piece in mine]))
    results = []
    for (line, angle), mine in zip(wanted, pieces, strict=True):
        u0, _v0, u1, _v1 = _framed(line.box, angle)
        results.append(assemble(mine, [next(found) for _ in mine], angle, u1 - u0))
    return results


def _text_of(read: Read) -> str:
    return "".join(char["c"] for char in read.chars)


def _doubted(read: Read, min_accept: float) -> Read:
    """The reading marked, with a confidence that does not accept it."""
    held = min(read.conf, max(round(min_accept - 0.01, 4), 0.0))
    return replace(read, conf=held, doubtful=True)


def either_way(up: Read, down: Read, min_accept: float, margin: float) -> Read:
    """Of the two readings of a vertical line or box (``scan.py`` asks it too): the better one,
    ``down`` only when it is strictly surer; not to be accepted when the other says something else
    and would be accepted too, or is less than ``margin`` behind."""
    best, other = (down, up) if down.conf > up.conf else (up, down)
    close = other.conf >= min_accept or best.conf - other.conf < margin
    if close and _text_of(up) != _text_of(down):
        return _doubted(best, min_accept)
    return best


def _transcribe_lines(
    table: Any, engine: Engine, found: Sequence[lines.TextLine], options: Options
) -> list[Read]:
    pymupdf = importlib.import_module("pymupdf")
    ratio = options.lines.word_gap_ratio
    accept = options.min_accept_confidence
    with pymupdf.open() as document:
        first = [(line, 90 if line.angle in _VERTICAL else line.angle) for line in found]
        read = _read_at(document, table, engine, first, ratio)
        upright = [i for i, line in enumerate(found) if line.angle in _VERTICAL]
        down = _read_at(document, table, engine, [(found[i], 270) for i in upright], ratio)
    for place, result in zip(upright, down, strict=True):
        flags = table.columns["flags"]
        filled = any(flags[row] & contract.FLAG_FILL for row in found[place].prims)
        read[place] = either_way(read[place], result, accept, 0.0 if filled else STROKED_MARGIN)
    return [
        _doubted(result, accept) if line.doubtful else result
        for line, result in zip(found, read, strict=True)
    ]


def _quad(box: lines.Box, angle: int) -> list[float]:
    """The corners of the line as its text sees them: top left, top right, bottom right, bottom
    left."""
    (ux, uy), (vx, vy) = _FRAME[angle]
    u0, v0, u1, v1 = _framed(box, angle)
    corners: list[float] = []
    for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1)):
        # the frame is a quarter turn: its inverse is its transpose
        corners += [round(u * ux + v * vx, 2) + 0.0, round(u * uy + v * vy, 2) + 0.0]
    return corners


def runs(rows: Sequence[int]) -> list[list[int]]:
    """Ascending row numbers as ``[first, last]`` runs, both ends included."""
    found: list[list[int]] = []
    for row in rows:
        if found and row == found[-1][1] + 1:
            found[-1][1] = row
        else:
            found.append([row, row])
    return found


def _line_json(
    index: int, line: lines.TextLine, read: Read, chars: list[dict[str, Any]], text: str
) -> dict[str, Any]:
    return {
        "i": index,
        "source": "ocr",
        "method": "isolated_line",
        "text": text,
        "box": [round(v, 2) for v in line.box],
        "quad": _quad(line.box, read.angle),
        "angle": float(read.angle),
        "height": round(line.height, 2),
        "conf": read.conf,
        "doubtful": read.doubtful,
        "chars": chars,
        "spans": [],
        "prims": runs(line.prims),
        "reading": _VERTICAL.get(read.angle),
    }


def read_page(
    table: Any,
    engine: Engine,
    options: Options,
    *,
    first_index: int,
    line_room: int,
    char_room: int,
) -> Drawn:
    """The drawn lines of a page (``table`` is its ``primitives.Table``), with ids from
    ``first_index``. At most ``line_room`` of them are read, the first in reading order; past
    ``char_room`` characters a line keeps its text and loses its per-character records."""
    started = time.monotonic()
    found = lines.isolate(table.columns, options.lines)
    truncated = ["strokes"] if found.truncated else []
    chosen = list(found.lines[: max(line_room, 0)])
    if len(found.lines) > len(chosen):
        truncated.append("lines")
    readable = [line for line in chosen if len(line.prims) <= MAX_LINE_PRIMS]
    unread = [line for line in chosen if len(line.prims) > MAX_LINE_PRIMS]
    emitted: list[dict[str, Any]] = []
    marks: dict[int, tuple[int, ...]] = {}
    for line, read in zip(
        readable, _transcribe_lines(table, engine, readable, options), strict=True
    ):
        if read.conf < options.min_line_confidence or not read.chars:
            unread.append(line)
        if not read.chars:
            continue
        index = first_index + len(emitted)
        text = "".join(char["c"] for char in read.chars)[:MAX_TEXT_CHARS]
        carried = read.chars if len(read.chars) <= char_room else []
        char_room -= len(carried)
        if not carried and "line_chars" not in truncated:
            truncated.append("line_chars")
        emitted.append(_line_json(index, line, read, carried, text))
        if read.conf >= options.min_accept_confidence:
            marks[index] = line.prims
    return Drawn(
        lines=emitted,
        marks=marks,
        bubbles=[
            {
                "i": i,
                "cx": round(bubble.cx, 2),
                "cy": round(bubble.cy, 2),
                "r": round(bubble.r, 2),
                "prims": runs(bubble.prims),
            }
            for i, bubble in enumerate(found.bubbles)
        ],
        uncovered=_uncovered(table, found.uncovered, unread),
        covered=found.covered,
        truncated=truncated,
        recognize_ms=round((time.monotonic() - started) * 1000),
    )


def _uncovered(
    table: Any, regions: Sequence[lines.Region], weak: Sequence[lines.TextLine]
) -> list[dict[str, Any]]:
    """Step 11: the regions with strokes in no line, and every line read with low confidence; at
    most ``UNCOVERED_MAX``, those with the most strokes, in reading order."""
    entries = [(region.box, region.strokes, "no_line") for region in regions]
    entries += [
        (line.box, lines.stroke_count(table.columns, line.prims), "low_confidence") for line in weak
    ]
    entries.sort(key=lambda e: (-e[1], e[0][1], e[0][0]))
    kept = sorted(entries[:UNCOVERED_MAX], key=lambda e: (e[0][1], e[0][0], e[2]))
    return [
        {"i": i, "box": [round(v, 2) for v in box], "strokes": strokes, "why": why}
        for i, (box, strokes, why) in enumerate(kept)
    ]
