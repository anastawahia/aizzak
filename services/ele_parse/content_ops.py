"""A bounded scan of a page's content operators (FR-VEC-02, LLD 3.1.3, ``INC2-R-4``).

PyMuPDF returns a page's paths without saying which Form XObject or marked-content section drew
them. This module reads the content streams itself (the page's, and the Form XObjects it
invokes with ``Do``) and notes, for every path-painting operator in painting order, the XObject
path and the marked-content path it ran under.

The result is TRUSTED only when its count of painting operators equals the number of paths
MuPDF returned (``Scan.paints``): the k-th operator is then the k-th path. A different count (a
pattern, a Type 3 font, a hidden layer MuPDF skipped, an inline image, a form that could not be
found) gives ``exact = False`` and the caller writes zeros and ``unavailable``. No membership is
ever guessed. MuPDF merges a path filled and then stroked with the same elements into ONE ``fs``
path; the scan models that merge (``_Scanner._paint``).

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
  shown with that font;
* inline images (``BI ... ID <data> EI``): the data is skipped to ``EI`` by bytes, and the
  stream's elements are bounded from above by a count of its element-like words in C;
* ``Do`` resolves names with the inheritance of resources (a form without ``/Resources`` uses
  its invoker's); a name that cannot be addressed ends the scan;
* soft masks (``/SMask`` of an ExtGState): the elements of the mask form times the number of
  paints made while it is set.

A page that draws anything the scan cannot match to its own paint operators (an appearance
stream, a glyph procedure or a mask form that paints a path) is ``attribution: "unavailable"``.

Marked content: a Form XObject invoked inside ``BDC ... EMC`` runs inside that sequence (PDF
14.6), so it starts with a copy of the invoker's stack and an ``EMC`` of its own cannot pop below
it. Names (XObject names, marked-content tags) leave ``contract.clean``-ed, with ``/`` replaced
by U+2215 so the ``/`` that joins a path is unambiguous. Runs ONLY inside the child.
"""

from __future__ import annotations

import re
import zlib
from collections.abc import Iterator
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
_BACKSLASH: Final = 0x5C
_OPEN_PAREN: Final = 0x28
_CLOSE_PAREN: Final = 0x29
# Whitespace and stray delimiters are never matched: ``search`` steps over them in C.
_TOKEN: Final = re.compile(
    rb"(?P<comment>%[^\r\n]*)"
    rb"|(?P<name>/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*)"
    rb"|(?P<dict><<|>>)"
    rb"|(?P<hexstring><[^>]*>?)"
    rb"|(?P<array>[\[\]])"
    rb"|(?P<string>\()"
    rb"|(?P<word>[^\x00\t\n\x0c\r ()<>\[\]{}/%]+)"
)
_MAX_NAME_CHARS: Final = 96
_SLASH_STAND_IN: Final = "\u2215"  # DIVISION SLASH: a name never carries the path separator
REASON_BUDGET: Final = "scan_budget"
REASON_BYTES: Final = "content_length"
REASON_ELEMENTS: Final = "elements"
REASON_TEXT: Final = "text_bytes"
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
    ``get_text("rawdict")`` will be asked to read."""

    max_tokens: int = 4_000_000
    max_content_bytes: int = 64 * _MIB
    max_depth: int = 12
    max_elements: int = 500_000
    max_text_bytes: int = 300_000
    max_groups: int = 0xFFFF  # the group columns are u16 in the bundle


@dataclass(slots=True)
class Scan:
    """What the scan found. ``groups`` is the shared table the primitive columns point into
    (index 0 is "none"); ``x``/``m``/``inv`` hold, per painting operator in order, the XObject
    group, the marked-content group and the id of the innermost ``Do`` invocation (0 = the
    page's own content). ``exhausted`` is the reason a budget ran out, else ``None``."""

    exact: bool = False
    paints: int = 0
    elements: int = 0
    tokens: int = 0
    bytes_read: int = 0
    text_bytes: int = 0
    exhausted: str | None = None
    groups: list[tuple[str, str]] = field(default_factory=lambda: [("", "")])
    x: list[int] = field(default_factory=list)
    m: list[int] = field(default_factory=list)
    inv: list[int] = field(default_factory=list)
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
    text, delimiters included, is an upper bound of the bytes it shows), ``x`` hex string (two
    digits are one byte), ``[`` ``]`` ``<`` ``>`` delimiters. Comments and white space are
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
    mc_index: int = 0
    mc_dirty: bool = True
    first: bytes | None = None  # the first name operand: the tag of ``BDC`` / ``BMC``
    last: bytes | None = None  # the last one: the name of ``Do``
    numbers: list[bytes] = field(default_factory=list)
    path_sig: int = 0  # the elements of the path under construction
    font: int = 0  # xref of the font set by ``Tf`` (0 = none)
    mask: int = 0  # elements of the soft mask form that is set (0 = none)
    saved: list[tuple[int, int]] = field(default_factory=list)
    shown: int = 0  # string bytes since the last operator
    elements: int = 0  # elements counted in this stream itself
    inline: bool = False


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


class _Resources:
    """Names of a content stream's resources, resolved with the inheritance MuPDF applies: the
    ``owner`` of a stream is the object whose ``/Resources`` it uses. A name that cannot be
    addressed ends the scan (``REASON_UNACCOUNTED``); a name that is not there is nothing."""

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
        self._memo: dict[tuple[str, int, str], Any] = {}  # answers of the key-path lookups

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
        self.attributable = True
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

    def group(self, kind: str, path: str) -> int:
        key = (kind, path)
        index = self._group_index.get(key)
        if index is None:
            if len(self.scan.groups) >= self.budget.max_groups:
                self.attributable = False  # the u16 column cannot say it: membership unknown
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
            if kind == "o":
                self._operator(text, state)
                state.first = state.last = None
                state.numbers.clear()
                state.shown = 0
            elif kind == "/":
                if state.first is None:
                    state.first = text
                state.last = text
            elif kind == "n":
                if len(state.numbers) < _MAX_NUMBERS:
                    state.numbers.append(text)
            elif kind == "s":
                state.shown += len(text)
            elif kind == "x":
                state.shown += len(text) // 2
        if state.inline:  # the words of the stream bound what the image skip may have hidden
            raw = _raw_elements(data, self.budget.max_elements)
            if raw > state.elements:
                self.add_elements(raw - state.elements)

    def _operator(self, text: bytes, state: _State) -> None:
        if text in _PAINT:
            self._paint(text, state)
            return
        if text not in _TRANSPARENT:
            self._fill_sig = None
        if text in _PATH_OPS:
            state.path_sig = hash((state.path_sig, text, tuple(state.numbers)))
            if text in _ELEMENT:
                state.elements += 1
                self.add_elements(1)
        elif text == b"n":
            state.path_sig = 0
        elif text in (b"BDC", b"BMC"):
            if len(state.marked) >= _MAX_MC_DEPTH:
                self.attributable = False
                return
            tag = _display(_decode_name(state.first)) if state.first is not None else ""
            state.marked.append(tag)
            state.mc_dirty = True
        elif text == b"EMC":
            if len(state.marked) > state.floor:
                state.marked.pop()
                state.mc_dirty = True
        elif text == b"Do" and state.last is not None:
            self._invoke(_decode_name(state.last), state)
        elif text in _SHOW:
            self._show(state)
        else:
            self._graphics(text, state)

    def _graphics(self, text: bytes, state: _State) -> None:
        """The operators that change what a later one costs: ``q``/``Q`` (the font and the soft
        mask they save), ``Tf``, ``gs`` and the ones that paint besides a path."""
        if text == b"q":
            if len(state.saved) >= _MAX_GSTATE_DEPTH:
                raise BudgetExhausted(REASON_BUDGET)
            state.saved.append((state.font, state.mask))
        elif text == b"Q":
            if state.saved:
                state.font, state.mask = state.saved.pop()
        elif text == b"Tf" and state.first is not None:
            state.font = self.res.font(state.owner, _decode_name(state.first))
        elif text == b"gs" and state.first is not None:
            mask = self.res.smask(state.owner, _decode_name(state.first))
            if mask is not None:
                state.mask = self._mask_elements(mask, state.owner) if mask else 0
        elif text == b"sh":
            if state.mask:
                self.add_elements(state.mask)
        elif text == b"BI":
            # The data is skipped to ``EI`` by the tokenizer; a page that holds an inline image
            # is still read as not attributable (the paint count is what vouches for it).
            self.attributable = False
            state.inline = True
            if state.mask:
                self.add_elements(state.mask)

    def _show(self, state: _State) -> None:
        """A text-showing operator: its string bytes against the text budget, the soft mask drawn
        again, and for a Type 3 font the elements of its largest glyph for every byte."""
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
                self.attributable = False  # MuPDF returns the glyph's paths among the page's
            if glyph:
                self.add_elements(glyph * shown)

    def _paint(self, text: bytes, state: _State) -> None:
        scan = self.scan
        if state.mask:
            self.add_elements(state.mask)
        if text in _CLOSING:  # ``s`` is ``h S``: MuPDF returns the same path either way
            state.path_sig = hash((state.path_sig, b"h", ()))
        sig = state.path_sig
        state.path_sig = 0
        if text in _STROKE_ONLY and self._fill_sig == sig:
            self._fill_sig = None  # MuPDF returns this stroke inside the fill's ``fs`` path
            return
        self._fill_sig = sig if text in _FILL_ONLY else None
        scan.paints += 1
        if scan.paints > self.budget.max_elements:
            raise BudgetExhausted(REASON_ELEMENTS)
        if self._measuring or not self.attributable:
            return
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

    def _invoke(self, name: str, state: _State) -> None:
        found = self.res.xobject(state.owner, name)
        if found is None:
            return  # nothing by that name: MuPDF draws nothing either
        xref, is_form = found
        if state.mask:
            self.add_elements(state.mask)
        if not is_form:
            return  # an image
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
            ),
        )
        # MuPDF leaves the form with ``Q``: the fill a form ended with cannot merge with the
        # stroke of the page that follows it (review #13)
        self._fill_sig = None

    # ---- streams that are measured, not attributed: masks, glyph procedures, appearances
    def measure(self, xref: int, owner: int) -> tuple[int, int]:
        """``(elements, paints)`` of one stream run on its own, charged to the cumulative token
        and byte budgets. The caller decides how often it counts."""
        if xref in self._active or len(self._active) >= self.budget.max_depth:
            raise BudgetExhausted(REASON_BUDGET)
        body = self._body(xref)
        self.charge(len(body))
        outer, fill, attributable = self.scan, self._fill_sig, self.attributable
        inner = Scan()
        inner.tokens, inner.bytes_read = outer.tokens, outer.bytes_read
        inner.text_bytes = outer.text_bytes
        self.scan, self._fill_sig = inner, None
        self._measuring += 1
        self._active.add(xref)
        try:
            state = _State(xref if self.res.has_resources(xref) else owner, (), (xref,), 0)
            self.run(body, state)
        finally:
            self._active.discard(xref)
            self._measuring -= 1
            self.scan, self._fill_sig, self.attributable = outer, fill, attributable
            outer.tokens, outer.bytes_read = inner.tokens, inner.bytes_read
            outer.text_bytes = inner.text_bytes
        return inner.elements, inner.paints

    def _mask_elements(self, form: int, owner: int) -> int:
        known = self._masks.get(form)
        if known is None:
            elements, paints = self.measure(form, owner)
            known = self._masks[form] = (elements, paints > 0)
        if known[1]:
            self.attributable = False  # MuPDF returns the mask's paths among the page's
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
                    elements, paints = self.measure(proc, holder)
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
        for annot in annots:
            for stream in self._appearances(annot):
                elements, paints = self.measure(stream, 0)
                self.add_elements(elements)
                if paints:
                    self.attributable = False  # drawn after the page, outside its paint count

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
    """The scan of ``page``; ``exact`` is still False: the caller sets it after comparing
    ``paints`` with the number of paths MuPDF returned (``trusted``). When a budget ran out,
    ``exhausted`` says which and the caller judges the page without drawing it."""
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
            scan = Scan(exhausted=stop.reason, paints=-1)
            return scan
        scanner.scan.exhausted = stop.reason
    except Exception:
        if scanner is None:
            return Scan(exhausted=REASON_UNACCOUNTED, paints=-1)
        raise
    assert scanner is not None
    scan = scanner.scan
    if scan.exhausted is not None or not scanner.attributable:
        scan.paints = -1  # never equals a path count
    return scan


def trusted(scan: Scan, paints: int) -> bool:
    """True when the scan's operator count is the number of paths MuPDF returned."""
    return scan.exhausted is None and scan.paints == paints and len(scan.x) == paints
