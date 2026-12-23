"""The inspection itself, over PyMuPDF: what is on a page, not what it means (LLD 3.3.10).

Runs ONLY inside the child process (``child.py``), under its ``resource`` limits. A page's signals
are counts and a sample of tokens: the characters (mapped, unmapped, Private Use Area, CJK,
Latin), words, vector paths and the stroke-sized curves that mark outlined or SHX text, images and
the share of the page they cover, links, fonts (embedded? a Unicode map?) and up to
``token_sample`` distinct whitespace-delimited tokens in reading order. Floats are rounded and
every list is ordered, so two runs over the same bytes give the same JSON.

This module imports ``pymupdf`` at the top. ``child.py`` imports THIS module only after it has
applied its resource limits, and ``contract.py`` and ``sandbox.py`` never import it, so the
parent server stays free of PyMuPDF.
"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final

import pymupdf

from services.ele_parse import contract

# Second layer after the child's fd 1 redirect (QA-1): MuPDF's own error/warning printing off.
pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

_CURVE_MAX_EXTENT_PT: Final = 10.0  # a curve this small is a stroke of a glyph, not a drawing
_PDF_HEADER: Final = b"%PDF-"
_HEADER_WINDOW: Final = 1_024  # a PDF may be preceded by junk; the header sits within it
_PUA_RANGES: Final = ((0xE000, 0xF8FF), (0xF0000, 0xFFFFD), (0x100000, 0x10FFFD))
_CJK_RANGES: Final = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0x20000, 0x2FA1F),
)
_REPLACEMENT: Final = 0xFFFD
_CID_FONT_TYPES: Final = frozenset({"Type0", "CIDFontType0", "CIDFontType2"})
_TOKEN_TRIM: Final = ".,;()[]{}\"'"


class Rejected(Exception):
    """The file is refused: ``code`` is ``not_pdf``, ``corrupt`` or ``encrypted``."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _in(code: int, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(low <= code <= high for low, high in ranges)


_LATIN_LIMIT: Final = 0x250  # Basic Latin through Latin Extended-B


def _is_latin_letter(char: str) -> bool:
    return char.isalpha() and ord(char) < _LATIN_LIMIT


@contextmanager
def open_document(path: Path) -> Iterator[Any]:
    """The opened ``pymupdf.Document``, closed after. ``Rejected`` for a file that is not a PDF,
    is damaged, or is encrypted.

    The file is opened ONCE, without following a symbolic link in its last component
    (``O_NOFOLLOW``), checked on that descriptor (a regular file, the header) and handed to
    PyMuPDF as ``/proc/self/fd/N``: what is checked is what is parsed, and the format is
    declared (``filetype="pdf"``) so a polyglot file cannot pick another parser."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as exc:
        raise Rejected(contract.CORRUPT, f"the file cannot be read: {exc.strerror}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Rejected(contract.CORRUPT, "the file cannot be read: not a regular file")
        if _PDF_HEADER not in os.pread(fd, _HEADER_WINDOW, 0):
            raise Rejected(contract.NOT_PDF, "the file is not a PDF (no %PDF- header)")
        try:
            document = pymupdf.open(f"/proc/self/fd/{fd}", filetype="pdf")
        except Exception as exc:  # PyMuPDF raises several types for a damaged file
            raise Rejected(
                contract.CORRUPT, f"the PDF cannot be opened: {type(exc).__name__}"
            ) from exc
        try:
            if document.needs_pass or document.is_encrypted:
                raise Rejected(contract.ENCRYPTED, "the PDF is encrypted")
            yield document
        finally:
            document.close()
    finally:
        os.close(fd)


def summarize(document: Any) -> dict[str, Any]:
    """``PdfSummary`` (schema 1)."""
    metadata = document.metadata or {}
    form = str(metadata.get("format") or "").removeprefix("PDF").strip()
    try:
        outline = len(document.get_toc(simple=True))
    except Exception:
        outline = 0
    return {
        "page_count": int(document.page_count),
        "pdf_version": form,
        "encrypted": False,
        "creator": contract.clip(metadata.get("creator"), contract.MAX_METADATA_CHARS),
        "producer": contract.clip(metadata.get("producer"), contract.MAX_METADATA_CHARS),
        "outline_count": outline,
    }


def _characters(page: Any) -> tuple[int, int, int, int, int]:
    """(chars, unmapped, private-use, CJK, Latin letters) over the page's text."""
    chars = unmapped = pua = cjk = latin = 0
    text = page.get_text("text") or ""
    for char in text:
        if char.isspace():
            continue
        code = ord(char)
        chars += 1
        if code in (_REPLACEMENT, 0):
            unmapped += 1
        elif _in(code, _PUA_RANGES):
            pua += 1
        elif _in(code, _CJK_RANGES):
            cjk += 1
        elif _is_latin_letter(char):
            latin += 1
    return chars, unmapped, pua, cjk, latin


def _pieces(word: str) -> Iterator[str]:
    """The tokens one word yields: itself when it fits ``MAX_TOKEN_CHARS``; else its pieces that
    fit, cut at ``LONG_TOKEN_SPLIT`` (a long word without one is prose or noise: none). A
    generator, so the caller can stop reading a long word as soon as its sample is full."""
    token = word.strip(_TOKEN_TRIM)
    if len(token) <= contract.MAX_TOKEN_CHARS:
        if token:
            yield token
        return
    start = 0
    for index, char in enumerate(token + ","):
        if char in contract.LONG_TOKEN_SPLIT or index == len(token):
            piece = token[start:index].strip(_TOKEN_TRIM)
            if piece and len(piece) <= contract.MAX_TOKEN_CHARS:
                yield piece
            start = index + 1


def _tokens(words: list[Any], sample: int) -> list[str]:
    """Distinct tokens, at most ``sample``, each at most ``MAX_TOKEN_CHARS``: first the tokens
    with a digit in reading order (the words come sorted by block, line, word), then the others
    in reading order (F3: identifiers almost always hold a digit, so the sample fills with
    candidates, not with prose). A word longer than ``MAX_TOKEN_CHARS`` is split at
    ``LONG_TOKEN_SPLIT`` first and its pieces that fit are kept; a long word without one is
    skipped, as before."""
    digits: dict[str, None] = {}
    others: dict[str, None] = {}
    for word in words:
        for token in _pieces(str(word[4])):
            if token in digits or token in others:
                continue
            if any(char.isdigit() for char in token):
                digits[token] = None
                if len(digits) >= sample:
                    break  # S-3: never past the sample, not even inside one long word
            elif len(others) < sample:
                others[token] = None
        if len(digits) >= sample:
            break
    return [*digits, *others][:sample]


def _paths(page: Any) -> tuple[int, int]:
    """(vector paths, stroke-sized curves)."""
    paths = page.get_cdrawings()
    curves = 0
    for path in paths:
        for item in path.get("items", ()):
            if item[0] != "c":
                continue
            xs = [point[0] for point in item[1:]]  # cdrawings gives tuples, not Points
            ys = [point[1] for point in item[1:]]
            if max(max(xs) - min(xs), max(ys) - min(ys)) <= _CURVE_MAX_EXTENT_PT:
                curves += 1
    return len(paths), curves


def _image_area_ratio(page: Any) -> float:
    """The share of the visible page (the CropBox) that images cover. ``get_image_info`` boxes
    are in UNROTATED page space, origin at the CropBox corner, ``/UserUnit`` applied (PyMuPDF
    takes ``/Rotate`` off to read them), while ``page.rect`` is the turned page: so its sides are
    swapped back for a quarter turn before the boxes are cut to it."""
    width, height = float(page.rect.width), float(page.rect.height)
    if page.rotation % 180:
        width, height = height, width
    area = width * height
    if area <= 0:
        return 0.0
    visible = pymupdf.Rect(0, 0, width, height)
    covered = 0.0
    for info in page.get_image_info():
        box = visible & info["bbox"]
        if not box.is_empty:
            covered += box.width * box.height
    return round(min(1.0, covered / area), 6)


def _fonts(document: Any, page: Any) -> list[dict[str, Any]]:
    fonts: dict[tuple[str, str], dict[str, Any]] = {}
    for xref, ext, raw_kind, basefont, _name, encoding, *_ in page.get_fonts(full=True):
        # /Subtype and /BaseFont are the file's own text (MuPDF allows 4,095 characters): both
        # are cleaned and cut, so a font table cannot make a page's answer large.
        name = contract.clean(basefont, contract.MAX_FONT_NAME_CHARS)
        kind = contract.clean(raw_kind, contract.MAX_FONT_TYPE_CHARS)
        key = (name, kind)
        if key in fonts:
            continue
        has_map = document.xref_get_key(xref, "ToUnicode")[0] != "null"
        fonts[key] = {
            "name": name,
            "font_type": kind,
            "cid": kind in _CID_FONT_TYPES or str(encoding).startswith("Identity"),
            "embedded": str(ext) != "n/a",
            "has_tounicode": has_map,
        }
    return [fonts[key] for key in sorted(fonts)][: contract.MAX_FONTS]


def page_signals(document: Any, number: int, token_sample: int) -> dict[str, Any]:
    """``PageSignals`` (schema 1) of the 1-based page ``number``."""
    page = document[number - 1]
    chars, unmapped, pua, cjk, latin = _characters(page)
    words = page.get_text("words") or []
    vector_paths, short_curves = _paths(page)
    return {
        "page_no": number,
        "width_pt": round(float(page.rect.width), 2),
        "height_pt": round(float(page.rect.height), 2),
        "rotation": int(page.rotation),
        "char_count": chars,
        "unmapped_char_count": unmapped,
        "pua_char_count": pua,
        "cjk_char_count": cjk,
        "latin_char_count": latin,
        "word_count": len(words),
        "vector_path_count": vector_paths,
        "short_curve_path_count": short_curves,
        "image_count": len(page.get_images(full=True)),
        "image_area_ratio": _image_area_ratio(page),
        "link_count": len(page.get_links()),
        "fonts": _fonts(document, page),
        "tokens": _tokens(words, token_sample),
    }


def page_json_bytes(signals: dict[str, Any]) -> int:
    return len(json.dumps(signals, sort_keys=True, separators=(",", ":")).encode())


def inspect_pages(document: Any, first: int, last: int, token_sample: int) -> list[dict[str, Any]]:
    """Signals of pages ``first..last`` (clamped to the document); a range wholly beyond it is
    ``bad_range``. A page whose signals would not fit ``MAX_PAGE_JSON_BYTES`` is left OUT: the
    caller reads a missing page as one that failed to parse, and the rest of the range stands."""
    count = int(document.page_count)
    if first > count:
        raise contract.ContractError(422, contract.BAD_RANGE, f"the PDF has {count} pages")
    pages = (page_signals(document, n, token_sample) for n in range(first, min(last, count) + 1))
    return [p for p in pages if page_json_bytes(p) <= contract.MAX_PAGE_JSON_BYTES]
