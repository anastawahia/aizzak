"""A bounded scan of a page's content operators (FR-VEC-02, LLD 3.1.3, ``INC2-R-4``).

PyMuPDF returns a page's paths without saying which Form XObject or marked-content section drew
them. This module reads the content streams itself (the page's, and the Form XObjects it
invokes with ``Do``) and notes, for every path-painting operator in painting order, the XObject
path and the marked-content path it ran under.

``attribution`` decides whether that is TRUSTED, and it fails closed: ``exact`` needs all of
(1) a CLOSED vocabulary -- every operator, the operands it is given, and every resource name and
resource kind of what the page paints is one the scan knows it follows the way MuPDF does; a name
a nested dictionary does not hold (MuPDF looks further out), a pattern, a soft
mask or Type 3 glyph that paints a path, a font set by ``gs``, an inline image, a name that cannot
be addressed, an unknown word, and annotations or fields that paint a path (MuPDF itself is asked,
``annotations_paint``) are all outside it; (2) the number of painting operators equals the number
of paths MuPDF returned (a hidden layer makes MuPDF's smaller); (3) a WITNESS for every path: the
k-th path has the kind (``f``, ``s``, ``fs``) and starts at the point the scan computed for its
k-th operator, following ``cm``, ``q``/``Q`` and the ``/Matrix`` of a form. Otherwise every
membership is zero and ``unavailable``, with the reason. No membership is ever guessed. This is not
a proof: a file that got past (1) by an unknown way and also matched every shifted path's kind and
start would still be believed. MuPDF merges a path filled and then stroked with the same elements
into ONE ``fs`` path; the scan models that merge (``_Scanner._paint``).

The scan is also the pre-check of F0 S-2 that runs BEFORE MuPDF draws (``primitives.build``). It
therefore counts over the whole page, cumulatively and whatever it can attribute: every token,
every path element, every decoded byte and every byte of text shown that it reads, a form
invoked again counting again. A budget that runs out (tokens, decoded bytes, path elements,
text bytes, form depth, a form invoking itself, a stream that could not be measured, a resource
it cannot resolve) ends the scan with ``Scan.exhausted`` set to the reason, and the caller
judges the page ``too_complex`` without asking MuPDF to draw it (fail closed). The budgets bound
the scan, MuPDF's drawing and the emit of the rows together: a page at 99% of every one of them
is read in well under the page's wall-clock limit (``test_ele_parse_prb_rework2``); the verdict
itself never depends on a clock.

What ``get_cdrawings`` draws beyond the page's own operators is accounted for here too (S-12),
each in a way that can only OVER-count:

* appearance streams (``/AP /N``) of every annotation (hidden ones too) are scanned as forms;
* Type 3 fonts: the largest number of elements of one glyph procedure times the bytes of text
  shown with that font. This is an estimate far above what is drawn, so it has a bound of its own
  (``max_glyph_elements``) and is not added to the elements; MuPDF's drawing is still bounded by
  ``max_elements`` afterwards (``primitives.build``);
* inline images (``BI ... ID <data> EI``): the data is skipped to ``EI`` by bytes, and the
  stream's elements are bounded from above by a count of its element-like words in C;
* ``Do`` resolves names with the inheritance of resources (a form without ``/Resources`` uses
  its invoker's);
* soft masks (``/SMask`` of an ExtGState): the elements of the mask form times the number of
  paints made while it is set.

The scan is a cheap filter, not the guard: a page it under-counts costs its own child, which ends
with a verdict on that page alone (``page_runner``).

Marked content: a Form XObject invoked inside ``BDC ... EMC`` runs inside that sequence (PDF
14.6), so it starts with a copy of the invoker's stack and an ``EMC`` of its own cannot pop below
it. Names (XObject names, marked-content tags) leave ``contract.clean``-ed, with ``/`` replaced
by U+2215 so the ``/`` that joins a path is unambiguous. Runs ONLY inside the child, which imports
it BEFORE its limits hold: PyMuPDF is imported inside the functions that ask it.
"""

from __future__ import annotations

import importlib
import math
import re
import zlib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from services.ele_parse import contract

_MIB: Final = 1024 * 1024
_CHUNK: Final = _MIB
_MAX_NUMBER_BYTES: Final = 64
# linear: no digit run is matched by two alternatives; used with ``fullmatch`` on <= 64 bytes
_NUMBER: Final = re.compile(rb"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
_NAME_ESCAPE: Final = re.compile(rb"#([0-9A-Fa-f]{2})")
# painting operators that put ONE path on the page: stroke, close+stroke, fill (three spellings),
# fill+stroke (four)
_PAINT: Final = frozenset({b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"})
_FILL_ONLY: Final = frozenset({b"f", b"F", b"f*"})
_STROKE_ONLY: Final = frozenset({b"S", b"s"})
_CLOSING: Final = frozenset({b"s", b"b", b"b*"})  # they close the path first
# path-construction operators: the elements of a path (``h`` closes, it adds none)
_ELEMENT: Final = frozenset({b"l", b"c", b"v", b"y", b"re"})
_PATH_OPS: Final = _ELEMENT | {b"m", b"h"}
_SHOW: Final = frozenset({b"Tj", b"TJ", b"'", b'"'})  # operators that show the strings before them
# operators that put something on the page besides a path: a soft mask is redrawn for each
_MARKS: Final = frozenset({b"sh", b"Do"}) | _SHOW
# Operators that put nothing on the page and leave the geometry alone: between a fill and the
# stroke that MuPDF merges with it only these may stand (anything else ends the merge).
_TRANSPARENT: Final = _PATH_OPS | frozenset(
    {b"n", b"q", b"g", b"G", b"rg", b"RG", b"k", b"K", b"cs", b"CS", b"sc", b"SC", b"scn", b"SCN"}
    | {b"w", b"J", b"j", b"M", b"d", b"ri", b"i", b"gs"}
)
_MAX_MC_DEPTH: Final = 64
_MAX_GSTATE_DEPTH: Final = 4096  # ``q`` nesting followed; a deeper one ends the scan
_MAX_ANNOTATIONS: Final = 100_000
_MAX_GLYPHS: Final = 65_536
_WHITE: Final = b"\x00\t\n\x0c\r "
# the end of inline image data: ``EI`` between white space (or the end of the stream)
_EI: Final = re.compile(rb"[\x00\t\n\x0c\r ]EI(?![^\x00\t\n\x0c\r ])")
# a word that is a path-element operator, a count in C that is used as an upper bound only
_RAW_ELEMENT: Final = re.compile(
    rb"(?<![^\x00\t\n\x0c\r \])>])(?:l|c|v|y|re)(?![^\x00\t\n\x0c\r /\[<(%])"
)
_REF: Final = re.compile(rb"(\d+)\s+\d+\s+R")
_REF_TEXT: Final = re.compile(r"(\d+)\s+\d+\s+R")
_MAX_NUMBERS: Final = 8
_MAX_NAME_BYTES: Final = 256
# MuPDF keeps the name operand in 256 bytes with its NUL: a longer name is cut, and names another
# resource than the one the key path finds
_MAX_ADDRESSABLE_NAME_BYTES: Final = 255
_BACKSLASH: Final = 0x5C
_OPEN_PAREN: Final = 0x28
_CLOSE_PAREN: Final = 0x29
# Whitespace is never matched: ``search`` steps over it in C. A stray delimiter is ``junk``.
_TOKEN: Final = re.compile(
    rb"(?P<comment>%[^\r\n]*)"
    rb"|(?P<name>/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*)"
    rb"|(?P<dict><<|>>)"
    rb"|(?P<hexstring><[^>]*>?)"
    rb"|(?P<array>[\[\]])"
    rb"|(?P<string>\()"
    rb"|(?P<junk>[){}>])"
    rb"|(?P<word>[^\x00\t\n\x0c\r ()<>\[\]{}/%]+)"
)
_MAX_NAME_CHARS: Final = 96
_ESCAPE: Final = re.compile(rb"\\(?:[0-7]{1,3}|.)", re.S)  # one byte of a literal string
_MAX_ESCAPE_CHARS: Final = 4  # ``\ddd``
_OPERANDS: Final = frozenset({b"true", b"false", b"null"})  # words that are not operators
# THE CLOSED VOCABULARY of an ``exact`` page: what is not here ends it, so a new or unknown
# construct fails closed. ``BI`` is not here; ``d0``/``d1`` belong to glyph procedures only.
_KNOWN: Final = (
    _PATH_OPS
    | _PAINT
    | _SHOW
    | frozenset(
        {b"n", b"W", b"W*", b"q", b"Q", b"cm", b"w", b"J", b"j", b"M", b"d", b"ri", b"i", b"gs"}
        | {b"CS", b"cs", b"SC", b"SCN", b"sc", b"scn", b"G", b"g", b"RG", b"rg", b"K", b"k"}
        | {b"BT", b"ET", b"Tc", b"Tw", b"Tz", b"TL", b"Tf", b"Tr", b"Ts", b"Td", b"TD", b"Tm"}
        | {b"T*", b"BDC", b"BMC", b"EMC", b"MP", b"DP", b"Do", b"sh"}
    )
)
_GLYPH_ONLY: Final = frozenset({b"d0", b"d1"})
# the font kinds MuPDF draws as text; anything else with ``/CharProcs`` it draws as Type 3
_TEXT_FONTS: Final = frozenset(
    {"/Type0", "/Type1", "/MMType1", "/TrueType", "/CIDFontType0", "/CIDFontType2"}
)
# THE OPERANDS each known operator takes, one letter each: ``n`` number, ``/`` name, ``s`` string,
# ``d`` dictionary, ``A`` array of numbers (or empty), ``T`` array of strings and numbers. Any
# other shape is outside the vocabulary: MuPDF may read it as something the scan does not.
_MAX_SHAPE: Final = 9  # one more than the longest shape below, so a cut shape matches none
_SHAPES: Final[dict[bytes, frozenset[str]]] = {
    operator: frozenset(shapes)
    for operators, shapes in (
        (_PAINT | {b"h", b"n", b"W", b"W*", b"q", b"Q", b"BT", b"ET", b"T*", b"EMC"}, ("",)),
        ({b"w", b"J", b"j", b"M", b"i", b"g", b"G", b"Tc", b"Tw", b"Tz", b"TL"}, ("n",)),
        ({b"Tr", b"Ts"}, ("n",)),
        ({b"m", b"l", b"Td", b"TD", b"d0"}, ("nn",)),
        ({b"rg", b"RG"}, ("nnn",)),
        ({b"v", b"y", b"re", b"k", b"K"}, ("nnnn",)),
        ({b"c", b"cm", b"Tm", b"d1"}, ("nnnnnn",)),
        # colours: numbers only (a name selects a pattern), as many as a colour space can have
        ({b"SC", b"sc", b"SCN", b"scn"}, tuple("n" * count for count in range(1, 9))),
        ({b"ri", b"gs", b"Do", b"sh", b"cs", b"CS", b"BMC", b"MP"}, ("/",)),
        ({b"BDC", b"DP"}, ("//", "/d")),
        ({b"Tf"}, ("/n",)),
        ({b"d"}, ("An",)),
        ({b"Tj", b"'"}, ("s",)),
        ({b'"'}, ("nns",)),
        ({b"TJ"}, ("A", "T")),
    )
    for operator in operators
}
_COLOR: Final = frozenset({b"SC", b"sc", b"SCN", b"scn"})
_DEVICE_SPACES: Final = ("/DeviceGray", "/DeviceRGB", "/DeviceCMYK")
# the heads of a colour space array that only choose a colour: none of them paints
_PLAIN_SPACES: Final = frozenset(
    {"DeviceGray", "DeviceRGB", "DeviceCMYK", "CalGray", "CalRGB", "Lab", "ICCBased", "Indexed"}
    | {"Separation", "DeviceN"}
)
_ARRAY_HEAD: Final = re.compile(r"\[\s*/([^\s/\[\]<>()]+)")
# the reasons a page is ``unavailable`` (``stats.unattributed``)
VOCABULARY: Final = "vocabulary"
PATTERN: Final = "pattern"
NAME: Final = "name"
GS_FONT: Final = "gs_font"
INLINE_IMAGE: Final = "inline_image"
TYPE3: Final = "type3"
SOFT_MASK: Final = "soft_mask"
ANNOTATION: Final = "annotation"
GROUPS: Final = "groups"
COUNT: Final = "count"
WITNESS: Final = "witness"
UNATTRIBUTED_REASONS: Final = frozenset(
    {VOCABULARY, PATTERN, NAME, GS_FONT, INLINE_IMAGE, TYPE3, SOFT_MASK, ANNOTATION, GROUPS}
    | {COUNT, WITNESS}
)
# a path's first point as the scan computed it may differ from MuPDF's single-precision one by
# this much, in points: a fixed part and a part that grows with the coordinate
_WITNESS_POINTS: Final = 0.05
_WITNESS_RELATIVE: Final = 1e-5
_IDENTITY: Final = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_Matrix = tuple[float, float, float, float, float, float]
_SLASH_STAND_IN: Final = "\u2215"  # DIVISION SLASH: a name never carries the path separator
REASON_BUDGET: Final = "scan_budget"
REASON_BYTES: Final = "content_length"
REASON_ELEMENTS: Final = "elements"
REASON_TEXT: Final = "text_bytes"
REASON_GLYPHS: Final = "glyph_elements"
REASON_UNACCOUNTED: Final = "unaccounted"


class BudgetExhausted(Exception):
    """A budget of the scan ran out; ``reason`` is the ``TooComplex`` reason the page gets."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ScanBudget:
    """Cumulative bounds of one page's scan. They are counts, never times. They are sized so that
    a page at 99% of the element and text budgets together is still read inside the page's
    wall-clock limit (``page_wall_s``) on the development host, with room to spare; the opt-in
    test ``test_s13_a_page_at_99_percent_of_the_budgets_finishes_well_inside_the_page_limit``
    (``RUN_ELE_PARSE_TIMING=1``, tests/unit/test_ele_parse_prb_rework2.py) re-measures that.
    The text budget was raised from 100,000 to 300,000 bytes by the owner (2026-12-21) so that
    dense legitimate drawings are read; a page near every limit is then a few seconds slower.
    ``max_tokens`` is sized so a page of ``max_elements`` single-line paths (seven tokens each)
    still fits; ``max_text_bytes`` is the string bytes of ``Tj``/``TJ``/``'``/``"`` that
    ``get_text("rawdict")`` will be asked to read: what the strings hold, without their
    delimiters, an escape being one byte and two hex digits one byte. ``max_glyph_elements``
    bounds the Type 3 estimate (largest glyph times bytes shown)."""

    max_tokens: int = 4_000_000
    max_content_bytes: int = 64 * _MIB
    max_depth: int = 12
    max_elements: int = 500_000
    max_text_bytes: int = 300_000
    max_glyph_elements: int = 2_000_000
    max_groups: int = 0xFFFF  # the group columns are u16 in the bundle


@dataclass(slots=True)
class Scan:
    """What the scan found. ``groups`` is the shared table the primitive columns point into
    (index 0 is "none"); ``x``/``m``/``inv`` hold, per painting operator in order, the XObject
    group, the marked-content group and the id of the innermost ``Do`` invocation (0 = the
    page's own content); ``kinds`` and ``starts`` its witness: ``f``, ``s`` or ``fs``, and the
    first point of its path in default user space (NaN when it has none). ``unattributed`` is why
    the vocabulary does not cover the page, else ``None``. ``exhausted`` is the reason a budget
    ran out, else ``None``."""

    paints: int = 0
    elements: int = 0
    glyph_elements: int = 0
    tokens: int = 0
    bytes_read: int = 0
    text_bytes: int = 0
    exhausted: str | None = None
    unattributed: str | None = None
    groups: list[tuple[str, str]] = field(default_factory=lambda: [("", "")])
    x: list[int] = field(default_factory=list)
    m: list[int] = field(default_factory=list)
    inv: list[int] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    starts: list[tuple[float, float]] = field(default_factory=list)
    uses: dict[int, int] = field(default_factory=dict)  # XObject group -> invocations


def stream_size(document: Any, xref: int, limit: int) -> int:
    """The decoded length of one stream, ``limit + 1`` as soon as it is past ``limit``. A plain or
    single-``FlateDecode`` stream is measured in chunks, without holding the decoded bytes; any
    other filter chain is decoded by MuPDF (the child's address-space limit is the guard).

    A stream that cannot be measured (MuPDF's decompression-bomb guard, ``MemoryError``, any other
    failure) is past the limit: the page is judged, never read on trust. The one exception is a
    damaged Flate stream, which is as long as what it yielded before it broke (MuPDF reads the
    same prefix)."""
    try:
        kind, value = document.xref_get_key(xref, "Filter")
        raw = document.xref_stream_raw(xref) or b""
        if kind == "null":
            return min(len(raw), limit + 1)
        if value.replace(" ", "") not in ("/FlateDecode", "[/FlateDecode]"):
            return min(len(document.xref_stream(xref) or b""), limit + 1)
        inflater = zlib.decompressobj()
        total = 0
        pending = raw
        try:
            while pending:
                out = inflater.decompress(pending, _CHUNK)
                total += len(out)
                if total > limit:
                    return limit + 1
                pending = inflater.unconsumed_tail
                if not out and not pending:
                    break
            return total + len(inflater.flush()) if total <= limit else limit + 1
        except zlib.error:
            return total
    except Exception:
        return limit + 1


def content_size(document: Any, page: Any, limit: int) -> int:
    """The decoded size of everything the page draws from its own content streams, ``limit + 1``
    as soon as it is past ``limit`` (or when it cannot be measured)."""
    total = 0
    try:
        xrefs = [int(xref) for xref in page.get_contents()]
    except Exception:
        return limit + 1
    for xref in xrefs:
        total += stream_size(document, xref, limit - total)
        if total > limit:
            return limit + 1
    return total


def _string_end(data: bytes, start: int) -> int:
    """The index just past the literal string whose ``(`` is at ``start - 1``: parentheses nest,
    a backslash escapes the next byte."""
    depth, end, size = 1, start, len(data)
    while end < size and depth:
        step = data[end]
        if step == _BACKSLASH:
            end += 1
        elif step == _OPEN_PAREN:
            depth += 1
        elif step == _CLOSE_PAREN:
            depth -= 1
        end += 1
    return end


def _inline_end(data: bytes, pos: int) -> int:
    """The index just past the ``EI`` of the inline image whose ``BI`` ends at ``pos``. The
    dictionary up to ``ID`` is tokenised (it can hold strings); the data after ``ID`` is skipped
    by bytes to the first ``EI`` between white space, so a ``(``, ``<`` or ``%`` in the data
    cannot swallow the rest of the stream. No ``ID`` or no ``EI``: the rest of the stream."""
    search, size = _TOKEN.search, len(data)
    while pos < size:
        hit = search(data, pos)
        if hit is None:
            return size
        group, pos = hit.lastgroup, hit.end()
        if group == "string":
            pos = _string_end(data, pos)
        elif group == "word" and hit.group() == b"ID":
            found = _EI.search(data, pos)
            return size if found is None else found.end()
    return size


def _tokens(data: bytes) -> Iterator[tuple[str, bytes]]:
    """``(kind, text)``: ``n`` number, ``o`` operator, ``/`` name, ``s`` literal string (its
    text with its delimiters), ``x`` hex string, ``!`` a stray delimiter, ``[`` ``]`` ``<``
    ``>`` delimiters. Comments and white space are
    skipped. A word longer than ``_MAX_NUMBER_BYTES`` is never a number (and no pattern here
    backtracks). The data of an inline image is skipped after its ``BI`` operator."""
    pos, size = 0, len(data)
    search, number = _TOKEN.search, _NUMBER.fullmatch
    while pos < size:
        hit = search(data, pos)
        if hit is None:
            return
        group, pos = hit.lastgroup, hit.end()
        if group == "word":
            word = hit.group()
            if len(word) <= _MAX_NUMBER_BYTES and number(word):
                yield "n", word
            else:
                yield "o", word
                if word == b"BI":
                    pos = _inline_end(data, pos)
        elif group == "name":
            yield "/", hit.group()[1:]
        elif group == "string":
            begin = hit.start()
            pos = _string_end(data, pos)
            yield "s", data[begin:pos]
        elif group == "hexstring":
            yield "x", hit.group()
        elif group == "junk":
            yield "!", hit.group()
        elif group != "comment":
            yield hit.group()[:1].decode(), b""


def _raw_elements(data: bytes, cap: int) -> int:
    """How many words of ``data`` look like path-element operators, stopping above ``cap``: a
    count in C that ignores strings, comments and inline images, used only as an upper bound."""
    found = 0
    for _hit in _RAW_ELEMENT.finditer(data):
        found += 1
        if found > cap:
            break
    return found


def _decode_name(raw: bytes) -> str:
    """The name as PyMuPDF spells it (``#xx`` escapes resolved, read as UTF-8 and, when the bytes
    are not UTF-8, as latin-1), cut to ``_MAX_NAME_BYTES``: a longer name cannot be a key of the
    page's resources."""
    decoded = _NAME_ESCAPE.sub(lambda hit: bytes([int(hit.group(1), 16)]), raw[:_MAX_NAME_BYTES])
    try:
        return decoded.decode("utf-8")
    except UnicodeDecodeError:
        return decoded.decode("latin-1")


def _spelled(raw: bytes) -> bool:
    """Whether MuPDF and the scan read the same name: UTF-8 (the latin-1 fallback of
    ``_decode_name`` may name ANOTHER resource), no NUL and no longer than MuPDF keeps."""
    if len(raw) > 3 * _MAX_ADDRESSABLE_NAME_BYTES:
        return False
    decoded = _NAME_ESCAPE.sub(lambda hit: bytes([int(hit.group(1), 16)]), raw)
    if not 0 < len(decoded) <= _MAX_ADDRESSABLE_NAME_BYTES or 0 in decoded:
        return False
    try:
        decoded.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _literal_bytes(token: bytes, budget: int) -> int:
    """The bytes a literal string ``( ... )`` shows: no delimiters, an escape is one byte (never
    fewer than are shown: a line continuation counts too). A string so long that it is past
    ``budget`` whatever its escapes (four characters each at most) is not read for them: the
    substitution would hold a fragment per escape."""
    inner = token[1:-1] if token.endswith(b")") else token[1:]
    if len(inner) > _MAX_ESCAPE_CHARS * budget:
        return len(inner) // _MAX_ESCAPE_CHARS
    if _BACKSLASH not in inner:
        return len(inner)
    return len(_ESCAPE.sub(b"x", inner))


def _hex_bytes(token: bytes) -> int:
    """The bytes a hex string ``< ... >`` shows: two digits are one, an odd one is one more."""
    inner = token[1:-1] if token.endswith(b">") else token[1:]
    return (len(inner.translate(None, _WHITE)) + 1) // 2


def _concat(first: _Matrix, then: _Matrix) -> _Matrix:
    """The matrix that applies ``first`` and then ``then`` (PDF row vectors)."""
    a, b, c, d, e, f = first
    g, h, i, j, k, n = then
    return (
        a * g + b * i,
        a * h + b * j,
        c * g + d * i,
        c * h + d * j,
        e * g + f * i + k,
        e * h + f * j + n,
    )


def _operands(numbers: list[bytes], count: int) -> list[float]:
    """The first ``count`` numbers of an operator, as MuPDF reads them: a missing one is 0."""
    found = [float(n) for n in numbers[:count]]
    return found + [0.0] * (count - len(found))


def _display(name: str) -> str:
    """What leaves the service: ``contract.clean`` and no path separator inside the name."""
    return contract.clean(name, _MAX_NAME_CHARS).replace("/", _SLASH_STAND_IN)


@dataclass(slots=True)
class _State:
    """Where one content stream stands: the XObject it runs in, the object whose ``/Resources``
    it uses (``owner``, 0 = the page's), its marked-content stack (a copy of the invoker's, with
    ``floor`` entries that this stream may not pop), the graphics state the scan follows (the
    font, the elements of the soft mask that is set, and what ``q`` saved) and the operands of
    the operator being read."""

    owner: int
    xpath: tuple[str, ...]
    stack: tuple[int, ...]
    inv: int
    marked: list[str] = field(default_factory=list)
    floor: int = 0
    ctm: _Matrix = _IDENTITY
    shape: str = ""  # the operands since the last operator (``_SHAPES``)
    nest: int = 0  # arrays and dictionaries open among them
    container: str = ""  # the letter the outermost open one will get
    move: list[bytes] | None = None  # the last ``m`` before the path's first segment
    origin: list[bytes] | None = None  # the first point of the path under construction
    mc_index: int = 0
    mc_dirty: bool = True
    first: bytes | None = None  # the first name operand: the tag of ``BDC`` / ``BMC``
    last: bytes | None = None  # the last one: the name of ``Do``
    numbers: list[bytes] = field(default_factory=list)
    path_sig: int = 0  # the elements of the path under construction
    font: int = 0  # xref of the font set by ``Tf`` (0 = none)
    mask: int = 0  # elements of the soft mask form that is set (0 = none)
    saved: list[tuple[int, int, _Matrix]] = field(default_factory=list)
    shown: int = 0  # string bytes since the last operator
    elements: int = 0  # elements counted in this stream itself
    inline: bool = False
    # a measured stream (mask, glyph procedure) that reads names from resources neither it nor its
    # font holds: what it names depends on who uses it, and it is measured only once
    borrowed: bool = False


def _page_holder(document: Any, page: Any) -> int:
    """The xref of the node that holds the page's ``/Resources`` (the page, or an ancestor in the
    page tree when they are inherited)."""
    node = int(page.xref)
    for _hop in range(64):
        if document.xref_get_key(node, "Resources")[0] != "null":
            return node
        kind, value = document.xref_get_key(node, "Parent")
        if kind != "xref":
            break
        node = int(value.split()[0])
    return int(page.xref)


def _space_reason(text: str) -> str | None:
    """``None`` for a colour space that only chooses a colour."""
    text = text.strip()
    if text in _DEVICE_SPACES:
        return None
    head = _ARRAY_HEAD.match(text)
    found = head.group(1) if head else text.removeprefix("/")
    if found == "Pattern":
        return PATTERN
    return None if head and found in _PLAIN_SPACES else VOCABULARY


class _Resources:
    """Names of a content stream's resources, resolved with the inheritance MuPDF applies: the
    ``owner`` of a stream is the object whose ``/Resources`` it uses. A name that cannot be
    addressed ends the scan (``REASON_UNACCOUNTED``). A name that is not there is nothing only
    in the page's own dictionary: from a nested one MuPDF looks further out (``present``)."""

    def __init__(self, document: Any, page: Any) -> None:
        self.document = document
        self.holder = _page_holder(document, page)
        self.forms: dict[tuple[int, str], int] = {}
        self.fonts: dict[tuple[int, str], int] = {}
        try:
            for xref, name, invoker, _bbox in document.get_page_xobjects(page.number):
                self.forms[(int(invoker), str(name))] = int(xref)
        except Exception:  # no resources, or damaged ones: the keys below decide
            self.forms = {}
        try:
            for entry in document.get_page_fonts(page.number, full=True):
                self.fonts[(int(entry[6]), str(entry[4]))] = int(entry[0])
        except Exception:
            self.fonts = {}
        self._own: dict[int, bool] = {}
        self._matrices: dict[int, _Matrix] = {}
        self._memo: dict[tuple[str, int, str], Any] = {}  # answers of the key-path lookups
        self._spaces: dict[int, str | None] = {}  # colour space object -> why it is not plain

    def has_resources(self, xref: int) -> bool:
        known = self._own.get(xref)
        if known is None:
            try:
                known = self.document.xref_get_key(xref, "Resources")[0] != "null"
            except Exception:
                raise BudgetExhausted(REASON_UNACCOUNTED) from None
            self._own[xref] = known
        return known

    def _get(self, owner: int, category: str, name: str, tail: str = "") -> tuple[str, str]:
        if "/" in name:
            raise BudgetExhausted(REASON_UNACCOUNTED)  # a key path cannot spell it
        base = self.holder if owner == 0 else owner
        try:
            kind, value = self.document.xref_get_key(base, f"Resources/{category}/{name}{tail}")
        except Exception:
            raise BudgetExhausted(REASON_UNACCOUNTED) from None
        return str(kind), str(value)

    def present(self, owner: int, category: str, name: str) -> bool:
        """Whether the dictionary of ``owner`` itself names it. MuPDF goes on to the dictionaries
        of the streams that invoked this one when it does not."""
        listed = {"XObject": self.forms, "Font": self.fonts}.get(category, {})
        if (owner, name) in listed:
            return True
        if "/" in name:
            return False
        key = (category, owner, name)
        if key not in self._memo:
            self._memo[key] = self._get(owner, category, name)[0] != "null"
        found: bool = self._memo[key]
        return found

    def color_space(self, owner: int, name: str) -> str | None:
        """Why the colour space resource is outside the vocabulary; ``None`` when it only chooses
        a colour, or ``owner`` does not name it (``present``)."""
        key = ("c", owner, name)
        if key not in self._memo:
            self._memo[key] = self._color_space(owner, name)
        found: str | None = self._memo[key]
        return found

    def _color_space(self, owner: int, name: str) -> str | None:
        if "/" in name:
            return NAME
        kind, value = self._get(owner, "ColorSpace", name)
        if kind == "null":
            return None
        if kind != "xref":
            return _space_reason(value)
        xref = int(value.split()[0])
        if xref not in self._spaces:  # once per object, whatever the number of names for it
            try:
                text = self.document.xref_object(xref, compressed=True)
            except Exception:
                raise BudgetExhausted(REASON_UNACCOUNTED) from None
            self._spaces[xref] = _space_reason(str(text))
        return self._spaces[xref]

    def xobject(self, owner: int, name: str) -> tuple[int, bool] | None:
        """``(xref, is_form)`` of the XObject, ``None`` when there is none by that name."""
        known = self.forms.get((owner, name))
        if known is not None:
            return known, True
        key = ("x", owner, name)
        if key not in self._memo:
            self._memo[key] = self._xobject_by_key(owner, name)
        found: tuple[int, bool] | None = self._memo[key]
        return found

    def _xobject_by_key(self, owner: int, name: str) -> tuple[int, bool] | None:
        kind, value = self._get(owner, "XObject", name)
        if kind == "null":
            return None
        if kind != "xref":
            raise BudgetExhausted(REASON_UNACCOUNTED)
        xref = int(value.split()[0])
        try:
            subtype = self.document.xref_get_key(xref, "Subtype")[1]
        except Exception:
            raise BudgetExhausted(REASON_UNACCOUNTED) from None
        return xref, subtype == "/Form"

    def font(self, owner: int, name: str) -> int:
        """The xref of the font (0 when there is none, or it is a direct dictionary that is not
        Type 3)."""
        known = self.fonts.get((owner, name))
        if known is not None:
            return known
        key = ("f", owner, name)
        if key not in self._memo:
            self._memo[key] = self._font_by_key(owner, name)
        found: int = self._memo[key]
        return found

    def _font_by_key(self, owner: int, name: str) -> int:
        kind, value = self._get(owner, "Font", name)
        if kind == "xref":
            return int(value.split()[0])
        if kind == "null":
            return 0
        if self._get(owner, "Font", name, "/Subtype")[1] == "/Type3":
            raise BudgetExhausted(REASON_UNACCOUNTED)  # a Type 3 font with no xref to measure
        return 0

    def odd_font(self, owner: int, name: str, xref: int) -> bool:
        """Whether the font may paint paths the scan does not measure: MuPDF draws as Type 3 a
        font with ``/CharProcs`` whose kind it does not know, so only a text font, a Type 3 font
        with an object of its own (which ``_glyph_elements`` measures) or a font with no glyph
        procedures is plain."""
        key = ("o", owner, name)
        if key not in self._memo:
            self._memo[key] = self._odd_font(owner, name, xref)
        found: bool = self._memo[key]
        return found

    def _odd_font(self, owner: int, name: str, xref: int) -> bool:
        if xref:
            try:
                subtype = tuple(self.document.xref_get_key(xref, "Subtype"))
                procs = self.document.xref_get_key(xref, "CharProcs")[0]
            except Exception:
                raise BudgetExhausted(REASON_UNACCOUNTED) from None
        elif "/" in name:
            return True  # a font with no object of its own, and no key path to read it by
        else:
            subtype = self._get(owner, "Font", name, "/Subtype")
            procs = self._get(owner, "Font", name, "/CharProcs")[0]
        if subtype[0] == "name" and subtype[1] in _TEXT_FONTS:
            return False
        if xref and subtype == ("name", "/Type3"):
            return False  # measured (``_glyph_elements``)
        return bool(procs != "null")

    def gs_sets_font(self, owner: int, name: str) -> bool:
        key = ("t", owner, name)
        if key not in self._memo:
            self._memo[key] = self._get(owner, "ExtGState", name, "/Font")[0] != "null"
        found: bool = self._memo[key]
        return found

    def is_image(self, xref: int) -> bool:
        try:
            return str(self.document.xref_get_key(xref, "Subtype")[1]) == "/Image"
        except Exception:
            raise BudgetExhausted(REASON_UNACCOUNTED) from None

    def matrix(self, xref: int) -> _Matrix:
        """The ``/Matrix`` of a form; the identity when it has none or it is not six numbers (the
        witness then judges whether that was right)."""
        found = self._matrices.get(xref)
        if found is None:
            found = _IDENTITY
            try:
                kind, value = self.document.xref_get_key(xref, "Matrix")
                if kind == "xref":
                    value = self.document.xref_object(int(value.split()[0]), compressed=True)
                if kind != "null":
                    numbers = [float(n) for n in str(value).strip("[] ").split()]
                    if len(numbers) == len(_IDENTITY):
                        a, b, c, d, e, f = numbers
                        found = (a, b, c, d, e, f)
            except ValueError:
                pass
            except Exception:
                raise BudgetExhausted(REASON_UNACCOUNTED) from None
            self._matrices[xref] = found
        return found

    def smask(self, owner: int, name: str) -> int | None:
        """What the ExtGState does to the soft mask: ``None`` leaves it, 0 clears it, an xref
        sets the mask form."""
        key = ("g", owner, name)
        if key not in self._memo:
            self._memo[key] = self._smask_by_key(owner, name)
        found: int | None = self._memo[key]
        return found

    def _smask_by_key(self, owner: int, name: str) -> int | None:
        kind, value = self._get(owner, "ExtGState", name, "/SMask")
        if kind == "null":
            return None
        if kind == "name" and value == "/None":
            return 0
        kind, value = self._get(owner, "ExtGState", name, "/SMask/G")
        if kind == "xref":
            return int(value.split()[0])
        raise BudgetExhausted(REASON_UNACCOUNTED)

    def refs(self, xref: int, key: str) -> list[int]:
        """The objects a dictionary or array entry points at (``/Annots``, ``/CharProcs``, the
        states of ``/AP /N``), read from its text: an upper bound, never a guess of membership."""
        try:
            kind, value = self.document.xref_get_key(xref, key)
            if kind == "xref":
                value = self.document.xref_object(int(value.split()[0]), compressed=True)
            elif kind not in ("dict", "array"):
                return []
        except Exception:
            raise BudgetExhausted(REASON_UNACCOUNTED) from None
        return [int(found) for found in _REF_TEXT.findall(str(value))]


class _Scanner:
    def __init__(self, document: Any, res: _Resources, budget: ScanBudget):
        self.document = document
        self.res = res
        self.budget = budget
        self.scan = Scan()
        self.unattributed: str | None = None  # the first reason the vocabulary does not cover
        self._group_index: dict[tuple[str, str], int] = {("", ""): 0}
        self._invocations = 0
        self._bodies: dict[int, bytes] = {}
        self._fill_sig: int | None = None  # the last paint, when it was a fill alone
        self._measuring = 0  # > 0 while a stream is only measured (a mask, a glyph, an appearance)
        self._active: set[int] = set()  # streams being measured now (a cycle ends the scan)
        self._type3: dict[
            int, tuple[int, bool]
        ] = {}  # font -> (elements of its largest glyph, paints)
        self._masks: dict[int, tuple[int, bool]] = {}  # mask form -> (elements, paints)

    def flag(self, reason: str) -> None:
        if self.unattributed is None:
            self.unattributed = reason

    def group(self, kind: str, path: str) -> int:
        key = (kind, path)
        index = self._group_index.get(key)
        if index is None:
            if len(self.scan.groups) >= self.budget.max_groups:
                self.flag(GROUPS)  # the u16 column cannot say it: membership unknown
                return 0
            index = len(self.scan.groups)
            self._group_index[key] = index
            self.scan.groups.append(key)
        return index

    def charge(self, size: int) -> None:
        """Count ``size`` decoded bytes read, again each time the same stream is read."""
        self.scan.bytes_read += size
        if self.scan.bytes_read > self.budget.max_content_bytes:
            raise BudgetExhausted(REASON_BYTES)

    def add_elements(self, count: int) -> None:
        self.scan.elements += count
        if self.scan.elements > self.budget.max_elements:
            raise BudgetExhausted(REASON_ELEMENTS)

    def run(self, data: bytes, state: _State) -> None:
        scan = self.scan
        limit = self.budget.max_tokens
        for kind, text in _tokens(data):
            scan.tokens += 1
            if scan.tokens > limit:
                raise BudgetExhausted(REASON_BUDGET)
            if kind != "o":
                self._operand(kind, text, state)
            elif text in _OPERANDS:
                self._operand("k", text, state)
            else:
                self._operator(text, state)
                state.first = state.last = None
                state.shape = ""
                state.nest = 0
                state.numbers.clear()
                state.shown = 0
        if state.inline:  # the words of the stream bound what the image skip may have hidden
            raw = _raw_elements(data, self.budget.max_elements)
            if raw > state.elements:
                self.add_elements(raw - state.elements)

    def _operand(self, kind: str, text: bytes, state: _State) -> None:
        """One operand token: the shape of what the next operator is given, and the values the
        scan reads (those inside an array or a dictionary are no operands of their own)."""
        if kind == "s":
            state.shown += _literal_bytes(text, self.budget.max_text_bytes)
        elif kind == "x":
            state.shown += _hex_bytes(text)
            kind = "s"
        elif kind == "!":
            self.flag(VOCABULARY)
            return
        if kind in ("[", "<", "]", ">") or state.nest:
            closed = self._container(kind, state)
            if closed is None:
                return
            kind = closed
        if kind == "/":
            if state.first is None:
                state.first = text
            state.last = text
        elif kind == "n" and len(state.numbers) < _MAX_NUMBERS:
            state.numbers.append(text)
        if len(state.shape) < _MAX_SHAPE:
            state.shape += kind

    def _container(self, kind: str, state: _State) -> str | None:
        """A token of an array or a dictionary: the letter of the outermost one when it closes,
        ``None`` while it is open."""
        if kind in ("[", "<"):
            if not state.nest:
                state.container = "A" if kind == "[" else "d"
            elif state.container != "d":
                state.container = "?"  # nothing takes an array inside an array
            state.nest += 1
        elif kind in ("]", ">"):
            if not state.nest:
                self.flag(VOCABULARY)
                return None
            state.nest -= 1
            return None if state.nest else state.container
        elif state.container in ("A", "T") and kind != "n":
            state.container = "T" if kind == "s" else "?"
        return None

    def _check_shape(self, text: bytes, state: _State) -> None:
        shapes = _SHAPES.get(text)
        if shapes is None or (state.shape in shapes and not state.nest):
            return  # an unknown operator is judged by its name
        self.flag(PATTERN if text in _COLOR and "/" in state.shape else VOCABULARY)

    def _operator(self, text: bytes, state: _State) -> None:
        self._check_shape(text, state)
        if text in _PAINT:
            self._paint(text, state)
            return
        if text not in _TRANSPARENT:
            self._fill_sig = None
        if text in _PATH_OPS:
            self._path(text, state)
            return
        if text not in _KNOWN and not (self._measuring and text in _GLYPH_ONLY):
            self.flag(INLINE_IMAGE if text == b"BI" else VOCABULARY)
        if text == b"n":
            state.path_sig = 0
            state.move = state.origin = None
        elif text in (b"BDC", b"BMC", b"EMC"):
            self._marked(text, state)
        elif text == b"Do" and state.last is not None:
            self._check_name(state.last, state)
            self._invoke(state.last, state)
            self._check_local("XObject", state.last, state)
        elif text in _SHOW:
            self._show(state)
        elif text == b"DP" and state.shape == "//" and state.last is not None:
            self._property(state.last, state)
        else:
            self._graphics(text, state)

    def _path(self, text: bytes, state: _State) -> None:
        state.path_sig = hash((state.path_sig, text, tuple(state.numbers)))
        if state.origin is None:  # the witness: where the path's first segment starts
            if text == b"m":
                state.move = state.numbers[:2]
            elif text == b"re":
                state.origin = state.numbers[:2]
            elif text != b"h":
                state.origin = state.move
        if text in _ELEMENT:
            state.elements += 1
            self.add_elements(1)

    def _marked(self, text: bytes, state: _State) -> None:
        if text == b"EMC":
            if len(state.marked) > state.floor:
                state.marked.pop()
                state.mc_dirty = True
            return
        if len(state.marked) >= _MAX_MC_DEPTH:
            self.flag(GROUPS)
            return
        if text == b"BDC" and state.shape == "//" and state.last is not None:
            self._property(state.last, state)
        tag = _display(_decode_name(state.first)) if state.first is not None else ""
        state.marked.append(tag)
        state.mc_dirty = True

    def _check_name(self, raw: bytes, state: _State) -> None:
        """A resource name must be one MuPDF reads as the scan does. (A name that is not listed
        must also be one a key path can spell: ``_Resources._get`` ends the scan for a ``/`` in
        it.)"""
        if not _spelled(raw) or (self._measuring and state.borrowed):
            self.flag(NAME)

    def _check_local(self, category: str, raw: bytes, state: _State) -> None:
        """In a nested dictionary a name that is not there is NOT nothing: MuPDF looks it up in
        the dictionaries further out, which the scan does not follow."""
        if self.unattributed is not None:
            return  # nothing left to decide: no lookup for the rest of a hostile page
        if state.owner and not self.res.present(state.owner, category, _decode_name(raw)):
            self.flag(NAME)

    def _property(self, raw: bytes, state: _State) -> None:
        """``/Tag /Name BDC|DP``: the property list is a resource too (it can hide a layer)."""
        self._check_name(raw, state)
        self._check_local("Properties", raw, state)

    def _color_space(self, raw: bytes, state: _State) -> None:
        """``cs``/``CS``: a device space or a resource that only chooses a colour."""
        name = _decode_name(raw)
        if name == "Pattern":
            self.flag(PATTERN)
        elif f"/{name}" not in _DEVICE_SPACES:
            self._check_name(raw, state)
            self._check_local("ColorSpace", raw, state)
            if self.unattributed is not None:
                return
            reason = self.res.color_space(state.owner, name)
            if reason is not None:
                self.flag(reason)

    def _graphics(self, text: bytes, state: _State) -> None:
        """The operators that change what a later one costs or where it is drawn: ``q``/``Q`` (the
        font, the soft mask and the matrix they save), ``cm``, ``Tf``, ``gs`` and the ones that
        paint besides a path."""
        if text == b"q":
            if len(state.saved) >= _MAX_GSTATE_DEPTH:
                raise BudgetExhausted(REASON_BUDGET)
            state.saved.append((state.font, state.mask, state.ctm))
        elif text == b"Q":
            if state.saved:
                state.font, state.mask, state.ctm = state.saved.pop()
        elif text == b"cm":
            a, b, c, d, e, f = _operands(state.numbers, 6)
            state.ctm = _concat((a, b, c, d, e, f), state.ctm)
        elif text == b"Tf" and state.first is not None:
            self._font(state.first, state)
        elif text == b"gs" and state.first is not None:
            self._gstate(state.first, state)
        elif text in (b"cs", b"CS") and state.first is not None:
            self._color_space(state.first, state)
        elif text == b"sh":
            self._shade(state)
        elif text == b"BI":
            # The data is skipped to ``EI`` by the tokenizer; a page that holds an inline image
            # is read as not attributable (``_KNOWN``).
            state.inline = True
            if state.mask:
                self.add_elements(state.mask)

    def _shade(self, state: _State) -> None:
        if state.first is not None:
            self._check_name(state.first, state)
            self._check_local("Shading", state.first, state)
        if state.mask:
            self.add_elements(state.mask)

    def _font(self, raw: bytes, state: _State) -> None:
        self._check_name(raw, state)
        name = _decode_name(raw)
        state.font = self.res.font(state.owner, name)
        if self.res.odd_font(state.owner, name, state.font):
            self.flag(TYPE3)
        self._check_local("Font", raw, state)

    def _gstate(self, raw: bytes, state: _State) -> None:
        self._check_name(raw, state)
        name = _decode_name(raw)
        mask = self.res.smask(state.owner, name)
        if self.res.gs_sets_font(state.owner, name):
            self.flag(GS_FONT)
        self._check_local("ExtGState", raw, state)
        if mask is not None:
            state.mask = self._mask_elements(mask, state.owner) if mask else 0

    def _show(self, state: _State) -> None:
        """A text-showing operator: its string bytes against the text budget, the soft mask drawn
        again, and for a Type 3 font the elements of its largest glyph for every byte: against
        their own bound for the page, among the elements of a stream that is only measured (which
        its caller multiplies)."""
        shown = state.shown
        if not shown:
            return
        scan = self.scan
        scan.text_bytes += shown
        if scan.text_bytes > self.budget.max_text_bytes:
            raise BudgetExhausted(REASON_TEXT)
        if state.mask:
            self.add_elements(state.mask)
        if state.font:
            glyph, paints = self._glyph_elements(state.font, state.owner)
            if paints:
                self.flag(TYPE3)  # MuPDF returns the glyph's paths among the page's
            if not glyph:
                return
            if self._measuring:
                self.add_elements(glyph * shown)
            else:
                scan.glyph_elements += glyph * shown
                if scan.glyph_elements > self.budget.max_glyph_elements:
                    raise BudgetExhausted(REASON_GLYPHS)

    def _paint(self, text: bytes, state: _State) -> None:
        scan = self.scan
        if state.mask:
            self.add_elements(state.mask)
        if text in _CLOSING:  # ``s`` is ``h S``: MuPDF returns the same path either way
            state.path_sig = hash((state.path_sig, b"h", ()))
        sig = state.path_sig
        state.path_sig = 0
        origin = state.origin
        state.move = state.origin = None
        if text in _STROKE_ONLY and self._fill_sig == sig:
            self._fill_sig = None  # MuPDF returns this stroke inside the fill's ``fs`` path
            if not self._measuring and scan.kinds:
                scan.kinds[-1] = "fs"
            return
        self._fill_sig = sig if text in _FILL_ONLY else None
        scan.paints += 1
        if scan.paints > self.budget.max_elements:
            raise BudgetExhausted(REASON_ELEMENTS)
        if self._measuring:
            return
        scan.kinds.append("f" if text in _FILL_ONLY else "s" if text in _STROKE_ONLY else "fs")
        if origin is None:
            scan.starts.append((math.nan, math.nan))
        else:
            x, y = _operands(origin, 2)
            a, b, c, d, e, f = state.ctm
            scan.starts.append((a * x + c * y + e, b * x + d * y + f))
        if state.mc_dirty:
            path = "/".join(state.marked)
            state.mc_index = self.group("m", path) if state.marked else 0
            state.mc_dirty = False
        scan.x.append(self.group("x", "/".join(state.xpath)) if state.xpath else 0)
        scan.m.append(state.mc_index)
        scan.inv.append(state.inv)

    def _body(self, xref: int) -> bytes:
        body = self._bodies.get(xref)
        if body is None:
            limit = self.budget.max_content_bytes
            if stream_size(self.document, xref, limit) > limit:
                raise BudgetExhausted(REASON_BYTES)
            try:
                body = self.document.xref_stream(xref) or b""
            except Exception:
                raise BudgetExhausted(REASON_BUDGET) from None
            self._bodies[xref] = body
        return body

    def _invoke(self, raw: bytes, state: _State) -> None:
        name = _decode_name(raw)
        found = self.res.xobject(state.owner, name)
        if found is None:
            return  # nothing by that name: MuPDF draws nothing either (``_check_name``)
        xref, is_form = found
        if state.mask:
            self.add_elements(state.mask)
        if not is_form:
            if not self.res.is_image(xref):
                self.flag(NAME)  # neither a form nor an image as far as the scan can tell
            return
        if xref in state.stack or len(state.stack) >= self.budget.max_depth:
            raise BudgetExhausted(REASON_BUDGET)  # a form inside itself, or too deep
        self._invocations += 1
        path = (*state.xpath, _display(name))
        if not self._measuring:
            group = self.group("x", "/".join(path))
            self.scan.uses[group] = self.scan.uses.get(group, 0) + 1
        body = self._body(xref)
        self.charge(len(body))
        self.run(
            body,
            _State(
                xref if self.res.has_resources(xref) else state.owner,
                path,
                (*state.stack, xref),
                self._invocations,
                marked=list(state.marked),
                floor=len(state.marked),
                font=state.font,
                mask=state.mask,
                ctm=_concat(self.res.matrix(xref), state.ctm),
                borrowed=state.borrowed and not self.res.has_resources(xref),
            ),
        )
        # MuPDF leaves the form with ``Q``: the fill a form ended with cannot merge with the
        # stroke of the page that follows it (review #13)
        self._fill_sig = None

    # ---- streams that are measured, not attributed: masks, glyph procedures, appearances
    def measure(self, xref: int, owner: int, *, held: bool = False) -> tuple[int, int]:
        """``(elements, paints)`` of one stream run on its own, charged to the cumulative token
        and byte budgets. The caller decides how often it counts. ``held``: ``owner``'s resources
        belong to the stream itself (a glyph procedure and its font), not to whoever uses it."""
        if xref in self._active or len(self._active) >= self.budget.max_depth:
            raise BudgetExhausted(REASON_BUDGET)
        body = self._body(xref)
        self.charge(len(body))
        outer, fill = self.scan, self._fill_sig
        inner = Scan()
        inner.tokens, inner.bytes_read = outer.tokens, outer.bytes_read
        inner.text_bytes = outer.text_bytes
        self.scan, self._fill_sig = inner, None
        self._measuring += 1
        self._active.add(xref)
        try:
            own = self.res.has_resources(xref)
            state = _State(xref if own else owner, (), (xref,), 0, borrowed=not (own or held))
            self.run(body, state)
        finally:
            self._active.discard(xref)
            self._measuring -= 1
            self.scan, self._fill_sig = outer, fill
            outer.tokens, outer.bytes_read = inner.tokens, inner.bytes_read
            outer.text_bytes = inner.text_bytes
        return inner.elements, inner.paints

    def _mask_elements(self, form: int, owner: int) -> int:
        known = self._masks.get(form)
        if known is None:
            elements, paints = self.measure(form, owner)
            known = self._masks[form] = (elements, paints > 0)
        if known[1]:
            self.flag(SOFT_MASK)  # MuPDF returns the mask's paths among the page's
        return known[0]

    def _glyph_elements(self, font: int, owner: int) -> tuple[int, bool]:
        known = self._type3.get(font)
        if known is not None:
            return known
        try:
            subtype = self.document.xref_get_key(font, "Subtype")[1]
        except Exception:
            raise BudgetExhausted(REASON_UNACCOUNTED) from None
        if subtype != "/Type3":
            known = (0, False)
        else:
            procs = self.res.refs(font, "CharProcs")
            if len(procs) > _MAX_GLYPHS or font in self._active:
                raise BudgetExhausted(REASON_BUDGET)
            holder = font if self.res.has_resources(font) else owner
            largest, painted = 0, False
            self._active.add(font)  # a glyph that shows text in its own font is a cycle
            try:
                for proc in procs:
                    elements, paints = self.measure(proc, holder, held=holder == font)
                    largest, painted = max(largest, elements), painted or paints > 0
            finally:
                self._active.discard(font)
            known = (largest, painted)
        self._type3[font] = known
        return known

    def annotations(self, page: Any) -> None:
        """Every annotation's appearance streams (``/AP /N``, every state of a dictionary of them)
        counted once, as MuPDF draws them after the page's own content."""
        annots = self.res.refs(int(page.xref), "Annots")
        if len(annots) > _MAX_ANNOTATIONS:
            raise BudgetExhausted(REASON_BUDGET)
        covered = self.unattributed
        for annot in annots:
            for stream in self._appearances(annot):
                self.add_elements(self.measure(stream, 0)[0])
        # an appearance is counted here; whether it paints is asked of MuPDF
        # (``annotations_paint``), so what it says about the vocabulary is not the page's
        self.unattributed = covered

    def _appearances(self, annot: int) -> list[int]:
        kind, value = self.document.xref_get_key(annot, "AP/N")
        if kind != "xref":
            return self.res.refs(annot, "AP/N") if kind == "dict" else []
        target = int(value.split()[0])
        try:
            if self.document.xref_is_stream(target):
                return [target]
        except Exception:
            raise BudgetExhausted(REASON_UNACCOUNTED) from None
        return self.res.refs(annot, "AP/N")


def scan_page(document: Any, page: Any, budget: ScanBudget) -> Scan:
    """The scan of ``page``. When a budget ran out, ``exhausted`` says which and the caller judges
    the page without drawing it; else ``attribution`` says whether the membership is known."""
    scanner: _Scanner | None = None
    try:
        scanner = _Scanner(document, _Resources(document, page), budget)
        try:
            data = page.read_contents() or b""
        except Exception:
            raise BudgetExhausted(REASON_BUDGET) from None
        scanner.charge(len(data))
        scanner.run(data, _State(0, (), (), 0))
        scanner.annotations(page)
    except BudgetExhausted as stop:
        if scanner is None:  # the page's resources could not even be reached
            return Scan(exhausted=stop.reason)
        scanner.scan.exhausted = stop.reason
    except Exception:
        if scanner is None:
            return Scan(exhausted=REASON_UNACCOUNTED)
        raise
    assert scanner is not None
    scanner.scan.unattributed = scanner.unattributed
    return scanner.scan


def _mupdf() -> Any:
    """``pymupdf.mupdf``, imported on first use (the module docstring says why)."""
    return importlib.import_module("pymupdf.mupdf")


def _paint_probe() -> type:
    """A device class that notes the first path painted and stops the run (``cookie.abort``:
    raising through MuPDF would print on stderr, which the parent bounds)."""
    mupdf = _mupdf()

    class PaintProbe(mupdf.FzDevice2):  # type: ignore[misc]
        def __init__(self, cookie: Any) -> None:
            super().__init__()
            self.cookie = cookie
            self.painted = False
            self.use_virtual_fill_path()
            self.use_virtual_stroke_path()

        def fill_path(self, *_args: Any) -> None:
            self._note()

        def stroke_path(self, *_args: Any) -> None:
            self._note()

        def _note(self) -> None:
            self.painted = True
            self.cookie.m_internal.abort = 1

    return PaintProbe


def annotations_paint(page: Any) -> bool:
    """Whether an annotation or a field of ``page`` paints a path. MuPDF itself is asked, by
    running them alone: it sees what a reading of ``/Annots`` cannot (an annotation written in the
    array itself, an appearance it generates). A run that fails counts as painting."""
    mupdf = _mupdf()

    try:
        holder = page._pdf_page()
        if mupdf.pdf_dict_gets(holder.obj(), "Annots").m_internal is None:
            return False
        cookie = mupdf.FzCookie()
        probe = _paint_probe()(cookie)
        loaded = mupdf.FzPage(holder.super())
        mupdf.fz_run_page_annots(loaded, probe, mupdf.FzMatrix(), cookie)
        if not probe.painted:
            mupdf.fz_run_page_widgets(loaded, probe, mupdf.FzMatrix(), cookie)
        mupdf.fz_close_device(probe)
    except MemoryError:
        raise
    except Exception:
        return True
    return bool(probe.painted)


def _page_matrix(page: Any) -> _Matrix:
    """Default user space to the space of ``get_cdrawings``: MuPDF's page transform with the
    rotation taken off, as ``get_cdrawings`` itself takes it off."""
    mupdf = _mupdf()

    rotation = int(page.rotation)
    if rotation:
        page.set_rotation(0)
    try:
        ctm = mupdf.FzMatrix()
        page._pdf_page().pdf_page_transform(mupdf.FzRect(mupdf.FzRect.Fixed_UNIT), ctm)
    finally:
        if rotation:
            page.set_rotation(rotation)
    return (ctm.a, ctm.b, ctm.c, ctm.d, ctm.e, ctm.f)


def _starts_at(path: Mapping[str, Any], x: float, y: float) -> bool:
    """Whether MuPDF's ``path`` starts at ``(x, y)``: the start of its first item, or for a
    rectangle or quad (which MuPDF also makes of four lines) any of its corners."""
    items = path.get("items") or ()
    if not items:
        return False
    tag, value = items[0][0], items[0][1]
    if tag == "re":
        x0, y0, x1, y1 = value[0], value[1], value[2], value[3]
        points: Sequence[Any] = ((x0, y0), (x1, y0), (x0, y1), (x1, y1))
    elif tag == "qu":
        points = value
    else:
        points = (value,)
    for px, py in points:
        room = _WITNESS_POINTS + _WITNESS_RELATIVE * (abs(px) + abs(py))
        if abs(px - x) <= room and abs(py - y) <= room:  # False for NaN and infinity
            return True
    return False


def attribution(page: Any, scan: Scan, paths: Sequence[Mapping[str, Any]]) -> str | None:
    """``None`` when the k-th painting operator of ``scan`` IS the k-th path of ``paths``
    (``get_cdrawings``), so its membership can be written; otherwise why it is not known, one of
    ``UNATTRIBUTED_REASONS``. In order of cost: the vocabulary the scan already judged, the count,
    the witness of every path, and only for a page that passed them MuPDF's annotations."""
    if scan.unattributed is not None:
        return scan.unattributed
    if scan.exhausted is not None or not scan.paints == len(scan.x) == len(paths):
        return COUNT
    a, b, c, d, e, f = _page_matrix(page)
    for path, kind, (x, y) in zip(paths, scan.kinds, scan.starts, strict=True):
        if path.get("type") != kind or not _starts_at(path, a * x + c * y + e, b * x + d * y + f):
            return WITNESS
    return ANNOTATION if annotations_paint(page) else None
