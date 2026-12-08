"""A bounded scan of a page's content operators (FR-VEC-02, LLD 3.1.3, ``INC2-R-4``).

PyMuPDF returns a page's paths without saying which Form XObject or marked-content section drew
them. This module reads the content streams itself (the page's, and the Form XObjects it
invokes with ``Do``) and notes, for every path-painting operator in painting order, the XObject
path and the marked-content path it ran under.

The result is TRUSTED only when its count of painting operators equals the number of paths
MuPDF returned (``Scan.paints``): the k-th operator is then the k-th path. A different count (a
pattern, a Type 3 font, a hidden layer MuPDF skipped, a budget that ran out, a form that could
not be found) gives ``exact = False`` and the caller writes zeros and ``unavailable``. No
membership is ever guessed.

Bounds (the file is hostile): at most ``max_operands`` operands, a Form XObject depth of
``max_depth``, no form on its own invocation stack, and the decoded content measured in chunks
(``content_size``) before anything large is decoded. Runs ONLY inside the child.
"""

from __future__ import annotations

import re
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Final

_MIB: Final = 1024 * 1024
_CHUNK: Final = _MIB
_NUMBER: Final = re.compile(rb"[+-]?(?:\d+\.?\d*|\.\d+)\Z")
_NAME_ESCAPE: Final = re.compile(rb"#([0-9A-Fa-f]{2})")
# painting operators that put ONE path on the page: stroke, close+stroke, fill (three spellings),
# fill+stroke (four)
_PAINT: Final = frozenset({b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"})
# path-construction operators: the elements of a path (``h`` closes, it adds none)
_ELEMENT: Final = frozenset({b"l", b"c", b"v", b"y", b"re"})
_MAX_MC_DEPTH: Final = 64
_MAX_NAMES: Final = 8
_BACKSLASH: Final = 0x5C
_OPEN_PAREN: Final = 0x28
_CLOSE_PAREN: Final = 0x29
_TOKEN: Final = re.compile(
    rb"(?P<skip>[\x00\t\n\x0c\r ]+|%[^\r\n]*)"
    rb"|(?P<name>/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*)"
    rb"|(?P<dict><<|>>)"
    rb"|(?P<hexstring><[^>]*>?)"
    rb"|(?P<array>[\[\]])"
    rb"|(?P<string>\()"
    rb"|(?P<word>[^\x00\t\n\x0c\r ()<>\[\]{}/%]+)"
)
_MAX_NAME_CHARS: Final = 96


@dataclass(frozen=True, slots=True)
class ScanBudget:
    max_operands: int = 2_000_000
    max_content_bytes: int = 64 * _MIB
    max_depth: int = 12
    max_elements: int = 1_500_000


@dataclass(slots=True)
class Scan:
    """What the scan found. ``groups`` is the shared table the primitive columns point into
    (index 0 is "none"); ``x``/``m``/``inv`` hold, per painting operator in order, the XObject
    group, the marked-content group and the id of the innermost ``Do`` invocation (0 = the
    page's own content)."""

    exact: bool = False
    paints: int = 0
    elements: int = 0
    operands: int = 0
    groups: list[tuple[str, str]] = field(default_factory=lambda: [("", "")])
    x: list[int] = field(default_factory=list)
    m: list[int] = field(default_factory=list)
    inv: list[int] = field(default_factory=list)
    uses: dict[int, int] = field(default_factory=dict)  # XObject group -> invocations


def stream_size(document: Any, xref: int, limit: int) -> int:
    """The decoded length of one stream, ``limit + 1`` as soon as it is past ``limit``. A plain or
    single-``FlateDecode`` stream is measured in chunks, without holding the decoded bytes; any
    other filter chain is decoded by MuPDF (the child's address-space limit is the guard)."""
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
        while pending:
            out = inflater.decompress(pending, _CHUNK)
            total += len(out)
            if total > limit:
                return limit + 1
            pending = inflater.unconsumed_tail
            if not out and not pending:
                break
        return total + len(inflater.flush()) if total <= limit else limit + 1
    except Exception:  # a damaged stream: MuPDF will treat it as empty or fail on its own
        return 0


def content_size(document: Any, page: Any, limit: int) -> int:
    """The decoded size of everything the page draws from its own content streams, ``limit + 1``
    as soon as it is past ``limit``."""
    total = 0
    for xref in page.get_contents():
        total += stream_size(document, int(xref), limit - total)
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
    ``[`` ``]`` ``<`` ``>`` delimiters. Comments and white space are skipped."""
    pos, size = 0, len(data)
    while pos < size:
        hit = _TOKEN.match(data, pos)
        if hit is None:  # a stray closing delimiter
            pos += 1
            continue
        group, pos = hit.lastgroup, hit.end()
        if group == "word":
            word = hit.group()
            yield ("n" if _NUMBER.match(word) else "o"), word
        elif group == "name":
            yield "/", hit.group()[1:]
        elif group == "string":
            pos = _string_end(data, pos)
            yield "s", b""
        elif group == "hexstring":
            yield "s", b""
        elif group in ("dict", "array"):
            yield hit.group()[:1].decode(), b""


def _name(raw: bytes) -> str:
    decoded = _NAME_ESCAPE.sub(lambda hit: bytes([int(hit.group(1), 16)]), raw)
    return decoded.decode("latin-1")[:_MAX_NAME_CHARS]


@dataclass(slots=True)
class _State:
    """Where one content stream stands: the XObject it runs in and its marked-content stack."""

    invoker: int
    xpath: tuple[str, ...]
    stack: tuple[int, ...]
    inv: int
    names: list[str] = field(default_factory=list)
    marked: list[str] = field(default_factory=list)
    mc_index: int = 0
    mc_dirty: bool = True


class _Scanner:
    def __init__(self, document: Any, forms: dict[tuple[int, str], int], budget: ScanBudget):
        self.document = document
        self.forms = forms
        self.budget = budget
        self.scan = Scan()
        self.failed = False
        self._group_index: dict[tuple[str, str], int] = {("", ""): 0}
        self._invocations = 0

    def group(self, kind: str, path: str) -> int:
        key = (kind, path)
        index = self._group_index.get(key)
        if index is None:
            index = len(self.scan.groups)
            self._group_index[key] = index
            self.scan.groups.append(key)
        return index

    def run(self, data: bytes, state: _State) -> None:
        for kind, text in _tokens(data):
            if kind == "o":
                self._operator(text, state)
                state.names.clear()
            else:
                self._operand(kind, text, state)
            if self.failed:
                return

    def _operand(self, kind: str, text: bytes, state: _State) -> None:
        self.scan.operands += 1
        if self.scan.operands > self.budget.max_operands:
            self.failed = True
        elif kind == "/":
            state.names.append(_name(text))
            if len(state.names) > _MAX_NAMES:
                del state.names[0]

    def _operator(self, text: bytes, state: _State) -> None:
        scan = self.scan
        if text in _PAINT:
            self._paint(state)
        elif text in _ELEMENT:
            scan.elements += 1
        elif text in (b"BDC", b"BMC"):
            if len(state.marked) >= _MAX_MC_DEPTH:
                self.failed = True
                return
            state.marked.append(state.names[0] if state.names else "")
            state.mc_dirty = True
        elif text == b"EMC":
            if state.marked:
                state.marked.pop()
            state.mc_dirty = True
        elif text == b"Do" and state.names:
            self._invoke(state.names[-1], state)
        elif text == b"BI":
            # Inline image data is binary and ends outside the tokenizer's grammar: a page that
            # holds one is read as not attributable rather than mis-tokenised.
            self.failed = True

    def _paint(self, state: _State) -> None:
        scan = self.scan
        scan.paints += 1
        if state.mc_dirty:
            state.mc_index = self.group("m", "/".join(state.marked)) if state.marked else 0
            state.mc_dirty = False
        scan.x.append(self.group("x", "/".join(state.xpath)) if state.xpath else 0)
        scan.m.append(state.mc_index)
        scan.inv.append(state.inv)

    def _invoke(self, name: str, state: _State) -> None:
        xref = self.forms.get((state.invoker, name))
        if xref is None:
            return  # an image, or a form that could not be resolved (the count decides)
        if xref in state.stack or len(state.stack) >= self.budget.max_depth:
            self.failed = True
            return
        self._invocations += 1
        path = (*state.xpath, name)
        group = self.group("x", "/".join(path))
        self.scan.uses[group] = self.scan.uses.get(group, 0) + 1
        limit = self.budget.max_content_bytes
        if stream_size(self.document, xref, limit) > limit:
            self.failed = True
            return
        body = self.document.xref_stream(xref) or b""
        self.run(body, _State(xref, path, (*state.stack, xref), self._invocations))


def scan_page(document: Any, page: Any, budget: ScanBudget) -> Scan:
    """The scan of ``page``; ``exact`` is still False: the caller sets it after comparing
    ``paints`` with the number of paths MuPDF returned (``trusted``)."""
    forms: dict[tuple[int, str], int] = {}
    try:
        for xref, name, invoker, _bbox in document.get_page_xobjects(page.number):
            forms[(int(invoker), str(name))] = int(xref)
    except Exception:  # no resources, or damaged ones: no form can be followed
        forms = {}
    scanner = _Scanner(document, forms, budget)
    data = page.read_contents() or b""
    if len(data) > budget.max_content_bytes:
        scanner.failed = True
    else:
        scanner.run(data, _State(0, (), (), 0))
    scan = scanner.scan
    if scanner.failed:
        scan.paints = -1  # never equals a path count
    return scan


def trusted(scan: Scan, paths: int) -> bool:
    """True when the scan's operator count is the number of paths MuPDF returned."""
    return scan.paints == paths and len(scan.x) == paths
