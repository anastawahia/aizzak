"""Which Form XObject and marked-content section drew each path of ``get_cdrawings`` (FR-VEC-02,
``INC2-AC-3``, S-16).

The answer comes from MuPDF's OWN interpreter: the page is run a second time through a
``PdfProcessor2`` of ours, so MuPDF cuts the content into operators, decodes the names, walks the
resources, loads the fonts and decides the optional content, exactly as it does when it draws.
No name and no resource is resolved here.

``exact`` rests on one direction: every path MuPDF draws from page content passed through this
processor. ``pdf_show_path`` is reached from five places: the page's content, a ``Do`` form, a
tiling pattern cell, a soft mask and a Type 3 glyph. The first two are recorded; the other three
are refused when they are SELECTED (``SC``/``sc`` with a pattern, ``gs`` with a mask, ``Tf`` with a
Type 3 font), so no graphics state has to be followed. Annotations are a run of their own and are
asked separately. A run in which MuPDF counted an error is ``damaged``: it drops what it cannot
read, a ``BDC`` with a broken property list for one, and the path then stands in too few sections.
Each path then consumes what its type says (``f`` a fill, ``s`` a stroke, ``fs``
both, under one membership), and its first point must be the recorded one. Otherwise every
membership is zero and ``unavailable``, with the reason. None is ever guessed. The five places were
read in the release ``VERIFIED_PYMUPDF``; raising the pin means reading them again.

Runs ONLY inside the child, which imports it BEFORE its limits hold: PyMuPDF is imported inside
the functions that ask it.
"""

from __future__ import annotations

import importlib
from array import array
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from services.ele_parse import contract

# the release whose ``pdf-op-run.c`` and ``pdf-interpret.c`` the argument above was checked in
VERIFIED_PYMUPDF: Final = "1.28.2"

# the reasons a page is ``unavailable`` (``stats.unattributed``)
PATTERN: Final = "pattern"
TYPE3: Final = "type3"
SOFT_MASK: Final = "soft_mask"
HIDDEN: Final = "hidden"
FORM: Final = "form"
MERGED: Final = "merged"
TAG: Final = "tag"
GROUPS: Final = "groups"
COUNT: Final = "count"
WITNESS: Final = "witness"
ANNOTATION: Final = "annotation"
INTERPRETER: Final = "interpreter"
DAMAGED: Final = "damaged"
REASONS: Final = frozenset(
    {PATTERN, TYPE3, SOFT_MASK, HIDDEN, FORM, MERGED, TAG, GROUPS, COUNT, WITNESS}
    | {ANNOTATION, INTERPRETER, DAMAGED}
)
# what MuPDF could draw without this processor seeing it (a test empties it, to show that the
# oracle of the generated differential is not passing because it cannot fail)
REFUSED_AT_SELECTION: frozenset[str] = frozenset({PATTERN, TYPE3, SOFT_MASK, HIDDEN, FORM})

_MAX_GROUPS: Final = 0xFFFF  # the group columns are u16 in the bundle
_MAX_MC_DEPTH: Final = 64
_MAX_FORM_DEPTH: Final = 12  # the scan's ``max_depth``: a custom processor has no guard of its own
_MAX_GSTATE_DEPTH: Final = 4096
_MAX_NAME_CHARS: Final = 96
_SLASH_STAND_IN: Final = "\u2215"  # DIVISION SLASH: a name never carries the path separator
# a path's first point as computed here may differ from MuPDF's single-precision one by this much,
# in points: a fixed part and a part that grows with the coordinate
_WITNESS_POINTS: Final = 0.05
_WITNESS_RELATIVE: Final = 1e-5
_IDENTITY: Final = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_Matrix = tuple[float, float, float, float, float, float]
_Point = tuple[float, float]
# the painting operators and what each puts on the page: fill, stroke, or both in that order
_PAINTS: Final = {
    "S": "s",
    "s": "s",
    "f": "f",
    "F": "f",
    "fstar": "f",
    "B": "fs",
    "Bstar": "fs",
    "b": "fs",
    "bstar": "fs",
}


@dataclass(slots=True)
class Membership:
    """``reason`` is why the membership is not known (``None``: it is exact); then every column is
    empty. ``groups`` is the shared table the primitive columns point into (index 0 is "none");
    ``x``/``m``/``inv`` hold, per path of ``get_cdrawings``, the XObject group, the marked-content
    group and the id of the innermost ``Do`` invocation (0 = the page's own content)."""

    reason: str | None = None
    groups: list[tuple[str, str]] = field(default_factory=lambda: [("", "")])
    uses: dict[int, int] = field(default_factory=dict)  # XObject group -> invocations
    x: array[int] = field(default_factory=lambda: array("I"))
    m: array[int] = field(default_factory=lambda: array("I"))
    inv: array[int] = field(default_factory=lambda: array("I"))


def _mupdf() -> Any:
    """``pymupdf.mupdf``, imported on first use (the module docstring says why)."""
    return importlib.import_module("pymupdf.mupdf")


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


def _display(name: str) -> str:
    """What leaves the service: ``contract.clean`` and no path separator inside the name. A name
    that is not UTF-8 (PyMuPDF hands its bytes over as surrogates) is read as latin-1."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        name = name.encode("utf-8", "surrogateescape").decode("latin-1")
    return contract.clean(name, _MAX_NAME_CHARS).replace("/", _SLASH_STAND_IN)


class _Trace:
    """What the processor is told, operator by operator, and what it has recorded."""

    def __init__(self, mupdf: Any, document: Any, resources: Any, limit: int) -> None:
        self.mupdf = mupdf
        self.document = document
        self.resources = resources
        self.limit = limit
        self.cookie = mupdf.FzCookie()
        self.processor: Any = None
        self.reason: str | None = None
        self.error: Exception | None = None
        self.found = Membership()
        self._index: dict[tuple[str, str], int] = {("", ""): 0}
        # one entry per paint, in order
        self.kinds = bytearray()  # ``f`` or ``s``
        self.x, self.m, self.inv = array("I"), array("I"), array("I")
        self.start_x, self.start_y = array("d"), array("d")
        # where the interpreter stands
        self.ctm: _Matrix = _IDENTITY
        self.saved: list[_Matrix] = []
        self.floor = 0  # ``Q`` cannot restore past what the stream found
        self.marked: list[str] = []
        self.marked_floor = 0
        self.marked_group: int | None = 0  # of ``marked``; ``None`` until a paint asks
        self.path: tuple[str, ...] = ()  # the names of the forms entered
        self.path_group = 0
        self.invocation = 0
        self.invocations = 0
        self.active: set[int] = set()  # the forms entered and not left
        # the path under construction: the last ``m``, the start of its first segment, and
        # whether it has one (only then does MuPDF return a path for it)
        self.point: _Point | None = None
        self.start: _Point = (0.0, 0.0)
        self.drawn = False

    # -- stopping -----------------------------------------------------------------
    def stop(self, reason: str) -> None:
        """Keep the first reason and abort: raising through MuPDF would print on stderr, which
        the parent bounds."""
        if self.reason is None:
            self.reason = reason
        self.cookie.m_internal.abort = 1

    def refuse(self, reason: str) -> None:
        if reason in REFUSED_AT_SELECTION:
            self.stop(reason)

    @property
    def stopped(self) -> bool:
        return self.reason is not None or self.error is not None

    def fail(self, error: Exception) -> None:
        self.error = self.error or error
        self.cookie.m_internal.abort = 1

    # -- paths --------------------------------------------------------------------
    def move(self, x: float, y: float) -> None:
        self.point = (x, y)

    def segment(self) -> None:
        """``l c v y``: nothing without a current point."""
        if not self.drawn and self.point is not None:
            self.start, self.drawn = self.point, True

    def rectangle(self, x: float, y: float) -> None:
        if not self.drawn:
            self.start, self.drawn = (x, y), True
        self.point = (x, y)

    def end_path(self) -> None:
        self.point, self.drawn = None, False

    def paint(self, kinds: str) -> None:
        if self.drawn:
            if self.processor.m_internal.hidden > 0:
                self.refuse(HIDDEN)
            _paint_of(self, kinds)
        self.end_path()

    # -- graphics state, marked content, forms ------------------------------------
    def save(self) -> None:
        if len(self.saved) >= _MAX_GSTATE_DEPTH:
            self.stop(INTERPRETER)
        else:
            self.saved.append(self.ctm)

    def restore(self) -> None:
        if len(self.saved) > self.floor:
            self.ctm = self.saved.pop()

    def begin(self, tag: str) -> None:
        name = _display(tag)
        if not name:
            self.stop(TAG)  # a tag that was lost names no section
        elif len(self.marked) >= _MAX_MC_DEPTH:
            self.stop(GROUPS)
        else:
            self.marked.append(name)
            self.marked_group = None

    def end(self) -> None:
        # a surplus ``EMC`` closes nothing, and a form cannot close its invoker's sections
        if len(self.marked) > self.marked_floor:
            self.marked.pop()
            self.marked_group = None

    def group(self, kind: str, path: Sequence[str]) -> int:
        if not path:
            return 0
        key = (kind, "/".join(path))
        index = self._index.get(key)
        if index is None:
            if len(self.found.groups) >= _MAX_GROUPS:
                self.stop(GROUPS)
                return 0
            index = self._index[key] = len(self.found.groups)
            self.found.groups.append(key)
        return index

    def form(self, name: str, reference: Any) -> None:
        """``Do`` of a form MuPDF decided to draw: run it through the same processor."""
        if self.point is not None or self.drawn:
            self.refuse(FORM)  # MuPDF's paint and ours may not agree on what is open
        mupdf = self.mupdf
        form = mupdf.PdfObj(mupdf.ll_pdf_keep_obj(reference))
        number = mupdf.pdf_to_num(form)
        if number in self.active or len(self.active) >= _MAX_FORM_DEPTH:
            self.stop(FORM)
        if self.stopped:
            return
        resources = mupdf.pdf_xobject_resources(form)
        if not resources.m_internal:
            resources = self.resources  # MuPDF looks in the invoker's first
        outer = (self.resources, self.ctm, self.floor, self.marked, self.marked_floor)
        outer_path = (self.path, self.path_group, self.invocation)
        matrix = mupdf.pdf_xobject_matrix(form)
        self.resources = resources
        self.ctm = _concat((matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f), self.ctm)
        self.floor = len(self.saved)
        self.marked, self.marked_floor = list(self.marked), len(self.marked)
        self.path = (*self.path, _display(name))
        self.path_group = self.group("x", self.path)
        self.found.uses[self.path_group] = self.found.uses.get(self.path_group, 0) + 1
        self.invocations += 1
        self.invocation = self.invocations
        self.active.add(number)
        mupdf.pdf_process_contents(self.processor, self.document, resources, form, self.cookie)
        self.active.discard(number)
        if self.point is not None or self.drawn:
            self.refuse(FORM)
        # MuPDF evens out only the COUNT of ``q`` and ``Q``: after ``Q q`` a state is left saved
        del self.saved[self.floor :]
        self.resources, self.ctm, self.floor, self.marked, self.marked_floor = outer
        self.path, self.path_group, self.invocation = outer_path
        self.marked_group = None

    # -- the comparison -----------------------------------------------------------
    def match(self, page: Any, paths: Sequence[Mapping[str, Any]]) -> str | None:
        """``None`` when the paints recorded ARE the paths, and ``found``'s columns are filled."""
        expected = "".join(str(path.get("type")) for path in paths)
        if expected.encode() != self.kinds:
            return COUNT
        a, b, c, d, e, f = _page_matrix(page)
        found, at = self.found, 0
        for path in paths:
            member = (self.x[at], self.m[at], self.inv[at])
            size = len(str(path["type"]))
            if size > 1 and member != (self.x[at + 1], self.m[at + 1], self.inv[at + 1]):
                return MERGED
            x, y = self.start_x[at], self.start_y[at]
            if not _starts_at(path, a * x + c * y + e, b * x + d * y + f):
                return WITNESS
            found.x.append(member[0])
            found.m.append(member[1])
            found.inv.append(member[2])
            at += size
        return None


def _paint_of(trace: _Trace, kinds: str) -> None:
    """Record one painted path: a fill, a stroke, or both."""
    if trace.marked_group is None:
        trace.marked_group = trace.group("m", trace.marked)
    a, b, c, d, e, f = trace.ctm
    x, y = trace.start
    for kind in kinds:
        trace.kinds.append(ord(kind))
        trace.x.append(trace.path_group)
        trace.m.append(trace.marked_group)
        trace.inv.append(trace.invocation)
        trace.start_x.append(a * x + c * y + e)
        trace.start_y.append(b * x + d * y + f)
    if len(trace.kinds) > trace.limit:
        trace.stop(COUNT)


# the handlers, by MuPDF's name of the operator; ``args`` are what MuPDF passes after its context
def _cm(trace: _Trace, *args: Any) -> None:
    a, b, c, d, e, f = args
    trace.ctm = _concat((a, b, c, d, e, f), trace.ctm)


def _tf(trace: _Trace, _name: str, font: Any, _size: float) -> None:
    mupdf = trace.mupdf
    loaded = mupdf.FzFont(mupdf.ll_fz_keep_font(font.font))
    if mupdf.fz_font_t3_procs(loaded) is not None:  # any font MuPDF draws from procedures
        trace.refuse(TYPE3)


def _smask(trace: _Trace, mask: Any, *_args: Any) -> None:
    if mask is not None:
        trace.refuse(SOFT_MASK)


def _painting(kinds: str) -> Callable[..., None]:
    def handler(trace: _Trace, *_args: Any) -> None:
        trace.paint(kinds)

    return handler


_HANDLERS: Final[dict[str, Callable[..., None]]] = {
    "q": lambda trace: trace.save(),
    "Q": lambda trace: trace.restore(),
    "cm": _cm,
    "m": lambda trace, x, y: trace.move(x, y),
    "l": lambda trace, *_args: trace.segment(),
    "c": lambda trace, *_args: trace.segment(),
    "v": lambda trace, *_args: trace.segment(),
    "y": lambda trace, *_args: trace.segment(),
    "re": lambda trace, x, y, *_args: trace.rectangle(x, y),
    "n": lambda trace: trace.end_path(),
    **{operator: _painting(kinds) for operator, kinds in _PAINTS.items()},
    "Tf": _tf,
    "SC_pattern": lambda trace, *_args: trace.refuse(PATTERN),
    "sc_pattern": lambda trace, *_args: trace.refuse(PATTERN),
    "SC_shade": lambda trace, *_args: trace.refuse(PATTERN),
    "sc_shade": lambda trace, *_args: trace.refuse(PATTERN),
    "gs_SMask": _smask,
    "Do_form": lambda trace, name, reference: trace.form(name, reference),
    "BMC": lambda trace, tag: trace.begin(tag),
    "BDC": lambda trace, tag, *_args: trace.begin(tag),
    "EMC": lambda trace: trace.end(),
}


def _forward(handler: Callable[..., None]) -> Callable[..., None]:
    """The director method of one operator. NOTHING is raised back into MuPDF: an exception that
    crosses it is printed with every level of forms it was in, past the parent's bound on stderr,
    so it is kept, the run is aborted and ``trace`` judges it afterwards."""

    def method(processor: Any, _context: Any, *args: Any) -> None:
        trace: _Trace = processor.trace
        if trace.stopped:
            return
        try:
            handler(trace, *args)
        except Exception as error:
            trace.fail(error)

    return method


def _tracer(trace: _Trace) -> Any:
    """The processor that tells ``trace`` what MuPDF's interpreter does."""
    mupdf = _mupdf()

    class Tracer(mupdf.PdfProcessor2):  # type: ignore[misc,name-defined]
        def __init__(self) -> None:
            super().__init__()
            self.trace = trace
            for operator in _HANDLERS:
                getattr(self, f"use_virtual_op_{operator}")()

    for operator, handler in _HANDLERS.items():
        setattr(Tracer, f"op_{operator}", _forward(handler))
    processor = Tracer()
    processor.m_internal.usage = "View"  # without it optional content is not evaluated at all
    return processor


def _interpret(page: Any, limit: int) -> _Trace:
    mupdf = _mupdf()
    holder = page._pdf_page()
    resources = holder.pdf_page_resources()
    trace = _Trace(mupdf, holder.doc(), resources, limit)
    trace.processor = _tracer(trace)
    mupdf.pdf_process_contents(
        trace.processor, trace.document, resources, holder.pdf_page_contents(), trace.cookie
    )
    mupdf.pdf_close_processor(trace.processor)
    return trace


def trace(page: Any, paths: Sequence[Mapping[str, Any]], limit: int) -> Membership:
    """The membership of ``paths`` (``get_cdrawings``' fills and strokes) on ``page``; at most
    ``limit`` paints are recorded. Running out of memory is raised, anything else that fails
    makes the membership unknown."""
    try:
        traced = _interpret(page, limit)
        if traced.error is not None:
            raise traced.error
        reason = traced.reason
        if reason is None and traced.cookie.m_internal.errors > 0:
            reason = DAMAGED  # what MuPDF dropped may have named a section
        reason = reason or traced.match(page, paths)
        # annotations are drawn after the page's content and are not seen here: asked when they
        # explain a difference in the count, and before a page is called exact
        if reason in (None, COUNT) and annotations_paint(page):
            reason = ANNOTATION
    except Exception as error:
        if contract.is_allocation_failure(error):
            raise MemoryError("tracing the membership") from error
        return Membership(reason=INTERPRETER)
    if reason is not None:
        return Membership(reason=reason)
    found = traced.found
    return found


def _paint_probe() -> type:
    """A device class that notes the first path painted and stops the run (``cookie.abort``:
    raising through MuPDF would print on stderr, which the parent bounds)."""
    mupdf = _mupdf()

    class PaintProbe(mupdf.FzDevice2):  # type: ignore[misc,name-defined]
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
