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
every path element and every decoded byte it reads, a form invoked again counting again. A
budget that runs out (tokens, decoded bytes, path elements, form depth, a form invoking itself,
a stream that could not be measured) ends the scan with ``Scan.exhausted`` set to the reason, and
the caller judges the page ``too_complex`` without asking MuPDF to draw it (fail closed).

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
# Operators that put nothing on the page and leave the geometry alone: between a fill and the
# stroke that MuPDF merges with it only these may stand (anything else ends the merge).
_TRANSPARENT: Final = _PATH_OPS | frozenset(
    {b"n", b"q", b"g", b"G", b"rg", b"RG", b"k", b"K", b"cs", b"CS", b"sc", b"SC", b"scn", b"SCN"}
    | {b"w", b"J", b"j", b"M", b"d", b"ri", b"i", b"gs"}
)
_MAX_MC_DEPTH: Final = 64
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


class BudgetExhausted(Exception):
    """A budget of the scan ran out; ``reason`` is the ``TooComplex`` reason the page gets."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ScanBudget:
    """Cumulative bounds of one page's scan. ``max_tokens`` is sized so the element bound is
    always reached first: 1,500,000 elements of up to seven tokens, with their paint operators."""

    max_tokens: int = 16_000_000
    max_content_bytes: int = 64 * _MIB
    max_depth: int = 12
    max_elements: int = 1_500_000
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


def _tokens(data: bytes) -> Iterator[tuple[str, bytes]]:
    """``(kind, text)``: ``n`` number, ``o`` operator, ``/`` name, ``s`` string (literal or hex),
    ``[`` ``]`` ``<`` ``>`` delimiters. Comments and white space are skipped. A word longer than
    ``_MAX_NUMBER_BYTES`` is never a number (and no pattern here backtracks)."""
    pos, size = 0, len(data)
    search, number = _TOKEN.search, _NUMBER.fullmatch
    while pos < size:
        hit = search(data, pos)
        if hit is None:
            return
        group, pos = hit.lastgroup, hit.end()
        if group == "word":
            word = hit.group()
            yield ("n" if len(word) <= _MAX_NUMBER_BYTES and number(word) else "o"), word
        elif group == "name":
            yield "/", hit.group()[1:]
        elif group == "string":
            pos = _string_end(data, pos)
            yield "s", b""
        elif group == "hexstring":
            yield "s", b""
        elif group != "comment":
            yield hit.group()[:1].decode(), b""


def _decode_name(raw: bytes) -> str:
    """The name as PyMuPDF spells it (``#xx`` escapes resolved), cut to ``_MAX_NAME_BYTES``: a
    longer name cannot be a key of the page's resources."""
    decoded = _NAME_ESCAPE.sub(lambda hit: bytes([int(hit.group(1), 16)]), raw[:_MAX_NAME_BYTES])
    return decoded.decode("latin-1")


def _display(name: str) -> str:
    """What leaves the service: ``contract.clean`` and no path separator inside the name."""
    return contract.clean(name, _MAX_NAME_CHARS).replace("/", _SLASH_STAND_IN)


@dataclass(slots=True)
class _State:
    """Where one content stream stands: the XObject it runs in, its marked-content stack (a copy
    of the invoker's, with ``floor`` entries that this stream may not pop) and the operands of
    the operator being read."""

    invoker: int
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


class _Scanner:
    def __init__(self, document: Any, forms: dict[tuple[int, str], int], budget: ScanBudget):
        self.document = document
        self.forms = forms
        self.budget = budget
        self.scan = Scan()
        self.attributable = True
        self._group_index: dict[tuple[str, str], int] = {("", ""): 0}
        self._invocations = 0
        self._bodies: dict[int, bytes] = {}
        self._fill_sig: int | None = None  # the last paint, when it was a fill alone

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
            elif kind == "/":
                if state.first is None:
                    state.first = text
                state.last = text
            elif kind == "n" and len(state.numbers) < _MAX_NUMBERS:
                state.numbers.append(text)

    def _operator(self, text: bytes, state: _State) -> None:
        if text in _PAINT:
            self._paint(text, state)
            return
        if text not in _TRANSPARENT:
            self._fill_sig = None
        if text in _PATH_OPS:
            state.path_sig = hash((state.path_sig, text, tuple(state.numbers)))
            if text in _ELEMENT:
                self.scan.elements += 1
                if self.scan.elements > self.budget.max_elements:
                    raise BudgetExhausted(REASON_ELEMENTS)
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
        elif text == b"BI":
            # Inline image data is binary and ends outside the tokenizer's grammar: a page that
            # holds one is read as not attributable rather than mis-tokenised.
            self.attributable = False

    def _paint(self, text: bytes, state: _State) -> None:
        scan = self.scan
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
        if not self.attributable:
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
        xref = self.forms.get((state.invoker, name))
        if xref is None:
            return  # an image, or a form that could not be resolved (the count decides)
        if xref in state.stack or len(state.stack) >= self.budget.max_depth:
            raise BudgetExhausted(REASON_BUDGET)  # a form inside itself, or too deep
        self._invocations += 1
        path = (*state.xpath, _display(name))
        group = self.group("x", "/".join(path))
        self.scan.uses[group] = self.scan.uses.get(group, 0) + 1
        body = self._body(xref)
        self.charge(len(body))
        self.run(
            body,
            _State(
                xref,
                path,
                (*state.stack, xref),
                self._invocations,
                marked=list(state.marked),
                floor=len(state.marked),
            ),
        )


def scan_page(document: Any, page: Any, budget: ScanBudget) -> Scan:
    """The scan of ``page``; ``exact`` is still False: the caller sets it after comparing
    ``paints`` with the number of paths MuPDF returned (``trusted``). When a budget ran out,
    ``exhausted`` says which and the caller judges the page without drawing it."""
    forms: dict[tuple[int, str], int] = {}
    try:
        for xref, name, invoker, _bbox in document.get_page_xobjects(page.number):
            forms[(int(invoker), str(name))] = int(xref)
    except Exception:  # no resources, or damaged ones: no form can be followed
        forms = {}
    scanner = _Scanner(document, forms, budget)
    try:
        try:
            data = page.read_contents() or b""
        except Exception:
            raise BudgetExhausted(REASON_BUDGET) from None
        scanner.charge(len(data))
        scanner.run(data, _State(0, (), (), 0))
    except BudgetExhausted as stop:
        scanner.scan.exhausted = stop.reason
    scan = scanner.scan
    if scan.exhausted is not None or not scanner.attributable:
        scan.paints = -1  # never equals a path count
    return scan


def trusted(scan: Scan, paths: int) -> bool:
    """True when the scan's operator count is the number of paths MuPDF returned."""
    return scan.exhausted is None and scan.paints == paths and len(scan.x) == paths
