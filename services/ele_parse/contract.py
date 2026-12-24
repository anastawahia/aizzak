"""The ele-parse JSON contract (schema 1 and 2): names, bounds and validators. Pure: no PyMuPDF,
no I/O.

Schema 1 is ``summary`` and ``pages`` (INC-1, unchanged); schema 2 is ``extract`` and ``render``
(INC-2, LLD 3.1): their requests are JSON up to 16 KiB and their answers are binary frames
(``frames.py``). ``scan`` (schema 2 too) belongs to a later change.

The client (``drawings/adapters/ele_parse_client.py``) reads these shapes and the test double
(``tests/unit/support_electrical.py``) replays them; this module is the service's side of the
same agreement. Everything is bounded and ordered, and no field carries a time, so the same file
gives the same bytes on every run (FR-ING-05).
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import pairwise
from typing import Final

SCHEMA: Final = 1
SCHEMAS: Final = (1, 2)
SCHEMA_V2: Final = 2
MAX_BODY_BYTES: Final = 4_096
MAX_BODY_BYTES_V2: Final = 16_384  # extract / render (LLD 3.1.1)
MAX_EXTRACT_PAGES: Final = 8
MAX_RECOGNIZE_PAGES: Final = 5  # with ``recognize``: five pages fit the range cap (LLD 3.1.6)
MAX_PAGE_NUMBER: Final = 1_000_000
FULL_TURN: Final = 360
TEXT_ANGLES: Final = (0, 90, 180, 270)
DEFAULT_ANGLES: Final = (0, 90)
# ``options.lines``: name to (default, lowest, highest) (LLD 3.2.5; ``lines.LineOptions`` has
# the same defaults, and a test holds them together)
LINE_OPTIONS: Final[Mapping[str, tuple[float, float, float]]] = {
    "max_stroke_pt": (12.0, 2.0, 40.0),
    "line_height_min": (5.0, 2.0, 60.0),
    "line_height_max": (16.0, 2.0, 60.0),
    "glyph_join_pt": (0.6, 0.05, 3.0),
    "glyph_min_pt": (0.8, 0.05, 60.0),
    "glyph_max_pt": (14.0, 0.05, 60.0),
    "gap_ratio": (0.9, 0.05, 10.0),
    "overlap_ratio": (0.6, 0.05, 1.0),
    "word_gap_ratio": (0.45, 0.05, 10.0),
    "column_gap_ratio": (2.2, 0.05, 10.0),
    "uncovered_min_strokes": (12, 1, 1000),
    "min_line_confidence": (0.60, 0.0, 1.0),
    "min_accept_confidence": (0.80, 0.0, 1.0),
}
_INTEGER_LINE_OPTIONS: Final = frozenset({"uncovered_min_strokes"})
_ORDERED_LINE_OPTIONS: Final = (
    ("line_height_min", "line_height_max"),
    ("glyph_min_pt", "glyph_max_pt"),
)
# the level sets ``render`` accepts: 0 and 1 come from one drawing, 2 (the deep one) alone
RENDER_LEVEL_SETS: Final = ((0, 1), (2,))
MAX_RANGE_PAGES: Final = 1_000
MAX_FONTS: Final = 32
MAX_TOKEN_CHARS: Final = 32
# F3 (gap 39): a word longer than MAX_TOKEN_CHARS is split at these characters (U+002C, U+FF0C,
# U+3001, U+3002, U+FF1B, U+003B) and its pieces that fit are kept: a long list of tags is not
# prose, it is several identifiers
LONG_TOKEN_SPLIT: Final = frozenset(",\uff0c\u3001\u3002\uff1b;")
MAX_FONT_NAME_CHARS: Final = 96
MAX_METADATA_CHARS: Final = 512
MAX_FONT_TYPE_CHARS: Final = 32
# One page's signals as JSON: 200 tokens of 32 characters, all non-ASCII (6 bytes each when
# escaped), plus 32 fonts, come to about 40 KiB, so a page past this is not a drawing page.
MAX_PAGE_JSON_BYTES: Final = 64 * 1024
# The child's whole answer (a range of up to 200 pages in the worker): bigger is a fault.
MAX_ANSWER_BYTES: Final = 16 * 1024 * 1024
MAX_STDERR_BYTES: Final = 4 * 1024

_UUID: Final = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
FILE_PATTERN: Final = re.compile(rf"{_UUID}/{_UUID}\.pdf", re.ASCII)

# the primitive bundle's kind column and flag bits (``primitives.py``, ``reuse.py``)
KIND_LINE: Final = 1
KIND_CURVE: Final = 2
KIND_RECT: Final = 3
KIND_QUAD: Final = 4
KIND_CLOSED: Final = 5
FLAG_CLIPPED: Final = 1
FLAG_FILL: Final = 2
FLAG_STROKE: Final = 4
FLAG_EVEN_ODD: Final = 8
FLAG_REUSED: Final = 16

# error codes of a 422: the file is refused
NOT_PDF: Final = "not_pdf"
CORRUPT: Final = "corrupt"
ENCRYPTED: Final = "encrypted"
BAD_RANGE: Final = "bad_range"
# a page judged too heavy to read: a verdict on the page inside the frame, never an HTTP code
TOO_COMPLEX: Final = "too_complex"
# a page that could not be read at all (MuPDF or the extraction failed on it): also a verdict
# inside the frame, so that one page does not fail its neighbours
PARSE_ERROR: Final = "parse_error"
# the other verdicts of a page (the child per page, LLD 3.1.1): its deadline or CPU limit, its
# memory, a crash of the library, and a page the answer or the request had no room left for
TIMEOUT: Final = "timeout"
MEMORY_LIMIT: Final = "memory_limit"
CRASHED: Final = "crashed"
NOT_ATTEMPTED: Final = "not_attempted"
PAGE_VERDICTS: Final = frozenset(
    {TOO_COMPLEX, PARSE_ERROR, TIMEOUT, MEMORY_LIMIT, CRASHED, NOT_ATTEMPTED}
)
# the staged file was replaced while its pages were being read (503: the caller asks again)
SOURCE_CHANGED: Final = "source_changed"
RECOGNIZER_UNAVAILABLE: Final = "recognizer_unavailable"


class ContractError(Exception):
    """A request the service refuses; ``status`` and ``code`` are what it answers."""

    def __init__(self, status: int, code: str, detail: str = "") -> None:
        super().__init__(f"{status} {code}: {detail}" if detail else f"{status} {code}")
        self.status = status
        self.code = code
        self.detail = detail or code


@dataclass(frozen=True, slots=True)
class PagesRequest:
    file: str
    first_page: int
    last_page: int


@dataclass(frozen=True, slots=True)
class ExtractRequest:
    file: str
    pages: tuple[int, ...]
    recognize: bool
    lines: dict[str, float]
    angles: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class RenderRequest:
    file: str
    page: int
    levels: tuple[int, ...]


def parse_file(body: object) -> str:
    """The ``file`` of a request: ``<workspace>/<document>.pdf``, nothing else (400)."""
    if not isinstance(body, dict):
        raise ContractError(400, "bad_request", "the body must be a JSON object")
    name = body.get("file")
    if not isinstance(name, str) or FILE_PATTERN.fullmatch(name) is None:
        raise ContractError(400, "bad_path", "file must be <workspace-uuid>/<document-uuid>.pdf")
    return name


def parse_pages(body: object) -> PagesRequest:
    name = parse_file(body)
    assert isinstance(body, dict)
    first, last = body.get("first_page"), body.get("last_page")
    if (
        isinstance(first, bool)
        or isinstance(last, bool)
        or not isinstance(first, int)
        or not isinstance(last, int)
    ):
        raise ContractError(422, BAD_RANGE, "first_page and last_page must be integers")
    if first < 1 or last < first or last - first + 1 > MAX_RANGE_PAGES:
        raise ContractError(
            422, BAD_RANGE, f"the range must be 1 <= first <= last, at most {MAX_RANGE_PAGES} pages"
        )
    return PagesRequest(file=name, first_page=first, last_page=last)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def page_number(value: object) -> int:
    """One page number: an integer from 1 (a bound the child and the command line share)."""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_PAGE_NUMBER:
        raise ContractError(422, BAD_RANGE, "a page is an integer from 1")
    return value


def check_pages(pages: object) -> tuple[int, ...]:
    """``pages`` of ``extract``: 1 to 8 ascending integers from 1 (``ContractError`` otherwise)."""
    if not isinstance(pages, list | tuple) or not 1 <= len(pages) <= MAX_EXTRACT_PAGES:
        raise ContractError(
            422, BAD_RANGE, f"pages is a list of 1 to {MAX_EXTRACT_PAGES} page numbers"
        )
    numbers = tuple(page_number(page) for page in pages)
    if any(later <= earlier for earlier, later in pairwise(numbers)):
        raise ContractError(422, BAD_RANGE, "pages must ascend with no repeat")
    return numbers


def line_options(values: Mapping[str, float]) -> dict[str, float]:
    """Every option of ``LINE_OPTIONS``: what ``values`` says over the default."""
    return {name: values.get(name, default) for name, (default, _l, _h) in LINE_OPTIONS.items()}


def _parse_lines(lines: object) -> dict[str, float]:
    """``options.lines``: the known names, each inside its range (400 otherwise)."""
    if not isinstance(lines, dict) or any(key not in LINE_OPTIONS for key in lines):
        raise ContractError(400, "bad_request", "options.lines holds the known options only")
    for key, value in lines.items():
        _default, low, high = LINE_OPTIONS[key]
        whole = key in _INTEGER_LINE_OPTIONS
        if (
            isinstance(value, bool)
            or not isinstance(value, int if whole else int | float)
            or not low <= value <= high  # false for NaN and the infinities too
        ):
            kind = "an integer" if whole else "a number"
            raise ContractError(
                400, "bad_request", f"options.lines.{key} is {kind} from {low:g} to {high:g}"
            )
    given = {str(key): float(value) for key, value in sorted(lines.items())}
    merged = line_options(given)
    for smaller, larger in _ORDERED_LINE_OPTIONS:
        if merged[smaller] >= merged[larger]:
            raise ContractError(400, "bad_request", f"{smaller} must be below {larger}")
    return given


def parse_extract(body: object) -> ExtractRequest:
    """``{file, pages: [1..8 ascending integers], recognize: bool, options: {lines, angles}}``;
    with ``recognize`` at most five pages. ``options`` carries what the profile says about reading
    drawn text; it is checked whether or not it is used, and an unknown key is a ``400`` (the
    contract grows by version, not by accident)."""
    name = parse_file(body)
    assert isinstance(body, dict)
    unknown = set(body) - {"file", "pages", "recognize", "options"}
    if unknown:
        raise ContractError(400, "bad_request", "unknown field in the request")
    numbers = check_pages(body.get("pages"))
    recognize = body.get("recognize", False)
    if not isinstance(recognize, bool):
        raise ContractError(400, "bad_request", "recognize must be a boolean")
    if recognize and len(numbers) > MAX_RECOGNIZE_PAGES:
        raise ContractError(
            422, BAD_RANGE, f"with recognize, pages is at most {MAX_RECOGNIZE_PAGES} page numbers"
        )
    options = body.get("options", {})
    if not isinstance(options, dict) or set(options) - {"lines", "angles"}:
        raise ContractError(400, "bad_request", "options holds lines and angles only")
    lines = _parse_lines(options.get("lines", {}))
    angles = options.get("angles", list(DEFAULT_ANGLES))
    if (
        not isinstance(angles, list)
        or not angles
        or not all(_is_int(angle) and angle in TEXT_ANGLES for angle in angles)
        or len(set(angles)) != len(angles)
    ):
        raise ContractError(400, "bad_request", "options.angles is 0, 90, 180 or 270, no repeat")
    return ExtractRequest(
        file=name,
        pages=numbers,
        recognize=recognize,
        lines=lines,
        angles=tuple(sorted(angles)),
    )


def parse_render(body: object) -> RenderRequest:
    """``{file, page, levels: [0, 1] | [2]}``."""
    name = parse_file(body)
    assert isinstance(body, dict)
    if set(body) - {"file", "page", "levels"}:
        raise ContractError(400, "bad_request", "unknown field in the request")
    page = page_number(body.get("page"))
    levels = body.get("levels")
    if not isinstance(levels, list) or tuple(levels) not in RENDER_LEVEL_SETS:
        raise ContractError(400, "bad_request", "levels is [0, 1] or [2]")
    if not all(_is_int(level) for level in levels):
        raise ContractError(400, "bad_request", "levels is [0, 1] or [2]")
    return RenderRequest(file=name, page=page, levels=tuple(levels))


def clip(text: str | None, limit: int) -> str | None:
    """A metadata string cut to ``limit`` characters; empty is ``None``."""
    if text is None:
        return None
    text = text.strip()
    return text[:limit] if text else None


_DROPPED: Final = frozenset({"Cc", "Cf", "Cs"})


def clean(text: object, limit: int) -> str:
    """A string from the PDF as the contract carries it: control, format and lone-surrogate
    characters (Cc, Cf, Cs: line breaks, bidi marks, zero-width characters, halves of a surrogate
    pair that no UTF-8 text can hold) dropped, then cut to ``limit``. The cut comes
    last, so the result never holds more than ``limit`` characters."""
    kept = "".join(c for c in str(text) if unicodedata.category(c) not in _DROPPED)
    return kept[:limit]


def failed_page(number: int, verdict: str) -> bytes:
    """The page JSON of a page that was judged and not read (LLD 3.1.1): the verdict alone, one of
    ``PAGE_VERDICTS``, no reason a file could shape, so that one page never fails its
    neighbours."""
    record = {"page_no": number, "failed": verdict}
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode()


_ALLOCATION_FAILURE = re.compile(
    r"\b(?:malloc|calloc|realloc|alloc)\b.*\bfailed\b|out of memory", re.I
)


_MAX_CAUSES: Final = 16


def _carries_message(exc: BaseException) -> bool:
    """Whether ``exc`` is of a kind that reports an allocation failure by text: a
    ``RuntimeError`` or ``SystemError`` (what C extensions raise) or any PyMuPDF
    ``FzErrorBase`` (``FzErrorSystem`` is one; it is an ``Exception``, not a ``RuntimeError``)."""
    return isinstance(exc, RuntimeError | SystemError) or any(
        cls.__name__ == "FzErrorBase" for cls in type(exc).__mro__
    )


def is_allocation_failure(exc: BaseException) -> bool:
    """Whether ``exc`` is "out of memory": a ``MemoryError`` anywhere along its ``__cause__`` /
    ``__context__`` chain (a ``SystemError`` raised from one carries it there), or an error of
    MuPDF or of a C extension whose text says an allocation failed (the address-space limit
    refuses ``realloc``; MuPDF writes ``code=2: realloc (N bytes) failed``)."""
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    while pending and len(seen) < _MAX_CAUSES:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, MemoryError):
            return True
        if _carries_message(current) and _ALLOCATION_FAILURE.search(str(current)):
            return True
        pending.extend(e for e in (current.__cause__, current.__context__) if e is not None)
    return False
