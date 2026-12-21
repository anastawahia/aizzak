"""``services/ele_parse`` PR-B rework round 2: one test (at least) per finding of the code review
re-check (#13..#20), the security re-check (S-12, S-13, S-14, S-15) and the QA re-check (QA-B-8,
QA-B-9) that the round fixes, and the owner's decisions of 2026-12-10 (lower budgets, the seven
blind spots of the pre-check closed). Every test here fails on ``9065e8b`` (the head of the
re-checked change) and passes after the fix, except the ones named as guards.

Synthetic PDFs only, generated in ``tmp_path``; nothing here reads a real drawing.
"""

from __future__ import annotations

import array
import json
import os
import struct
import time
import zlib
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from services.ele_parse import (
    __main__ as cli,
)
from services.ele_parse import (
    child,
    content_ops,
    contract,
    frames,
    native_text,
    primitives,
    reuse,
    sandbox,
)


# ------------------------------------------------------------------------------ helpers
def _raw_page(doc: Any, content: bytes, width: float = 300, height: float = 200) -> Any:
    page = doc.new_page(width=width, height=height)
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, content, compress=True)
    page.set_contents(xref)
    return page


def _stream(doc: Any, content: bytes, dictionary: str = "<<>>") -> int:
    xref = doc.get_new_xref()
    doc.update_object(xref, dictionary)
    doc.update_stream(xref, content, compress=True)
    return xref


_FORM = "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]>>"
_MASK_FORM = (
    "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]/Group<</S/Transparency/CS/DeviceGray>>>>"
)


def _lines(count: int) -> bytes:
    """One path of ``count`` distinct line elements (MuPDF drops repeated points)."""
    steps = b" ".join(b"%d %d l" % (i % 250, (i * 7) % 190 + 1) for i in range(count))
    return b"0 0 m " + steps + b" S"


def _save(doc: Any, path: Path) -> Path:
    pymupdf.open("pdf", doc.tobytes()).save(str(path))
    return path


def _extract(path: Path, pages: list[int] | None = None) -> frames.Frame:
    answer = child.handle({"op": "extract", "path": str(path), "pages": pages or [1]})
    assert isinstance(answer, bytes), answer
    return frames.decode(answer, op="extract")


def _page_json(frame: frames.Frame, number: int = 1) -> dict[str, Any]:
    part = next(p for p in frame.parts if p.page == number and p.kind == "page_json")
    result: dict[str, Any] = json.loads(part.data)
    return result


def _bundle(frame: frames.Frame, number: int = 1) -> dict[str, Any]:
    blob = next(p for p in frame.parts if p.page == number and p.kind == "primitives").data
    _magic, _version, count, _ns, _nl, _ng, n_blocks = struct.unpack_from("<4sIIIIII", blob)
    sizes = [struct.unpack_from("<II", blob, 28 + 8 * i) for i in range(n_blocks)]
    offset = 28 + 8 * n_blocks
    blocks = []
    for raw, compressed in sizes:
        data = zlib.decompress(blob[offset : offset + compressed])
        assert len(data) == raw
        blocks.append(data)
        offset += compressed
    cols: dict[str, list[int]] = {}
    for (name, code), data in zip(primitives.COLUMNS, blocks, strict=False):
        values = array.array(code)
        values.frombytes(data)
        cols[name] = list(values)
    groups = json.loads(blocks[len(primitives.COLUMNS) + 2])
    return {"n": count, "cols": cols, "groups": groups}


def _healthy_neighbour(doc: Any) -> None:
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))


def _forbid_drawing_of_page_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """``get_cdrawings`` (and ``get_text``) of the first page must never be called: the page is
    judged by the scan alone. The neighbour (page 2) is read as usual."""
    real_drawings, real_text = pymupdf.Page.get_cdrawings, pymupdf.Page.get_text

    def drawings(self: Any, *args: Any, **kwargs: Any) -> Any:
        if self.number == 0:
            raise AssertionError("get_cdrawings was called on the hostile page")
        return real_drawings(self, *args, **kwargs)

    def text(self: Any, *args: Any, **kwargs: Any) -> Any:
        if self.number == 0:
            raise AssertionError("get_text was called on the hostile page")
        return real_text(self, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_cdrawings", drawings)
    monkeypatch.setattr(pymupdf.Page, "get_text", text)


def _judged_before_drawing(doc: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _healthy_neighbour(doc)
    path = _save(doc, tmp_path / "hostile.pdf")
    _forbid_drawing_of_page_one(monkeypatch)
    frame = _extract(path, [1, 2])
    assert _page_json(frame, 1) == {"page_no": 1, "failed": "too_complex"}
    neighbour = _page_json(frame, 2)
    assert "failed" not in neighbour and neighbour["stats"]["primitives"] == 1


# ------------------------------------------------------------------------------ the new budgets
def test_the_budgets_are_the_owners_numbers() -> None:
    budget = content_ops.ScanBudget()
    assert budget.max_elements == 500_000
    assert budget.max_tokens == 4_000_000
    assert budget.max_text_bytes == 300_000


@pytest.mark.parametrize(
    "show",
    [b"(%s) Tj", b"[(%s)] TJ", b"(%s) '", b'1 2 (%s) "', b"[(%s) 20 (%s)] TJ"],
)
def test_text_shown_is_counted_before_get_text_reads_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, show: bytes
) -> None:
    """S-13 (3): the string bytes of Tj, TJ, ' and " against a budget of their own."""
    one = show % ((b"a" * 40_000,) * show.count(b"%s"))
    count = 300_000 // (40_000 * show.count(b"%s")) + 1  # one repeat past the budget
    doc = pymupdf.open()
    page = _raw_page(doc, b"BT /F1 6 Tf 5 190 Td " + b" ".join([one] * count) + b" ET")
    doc.xref_set_key(
        page.xref, "Resources", "<</Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>"
    )
    _judged_before_drawing(doc, tmp_path, monkeypatch)


def test_text_just_under_the_budget_is_read(tmp_path: Path) -> None:
    doc = pymupdf.open()
    shows = b"".join(
        b"1 0 0 1 %d %d Tm (%s) Tj " % (5 + c * 70, 195 - r * 6, b"abcdefgh" * 4)
        for r in range(30)
        for c in range(4)
    )  # 120 strings of 32 bytes: far under the budget
    page = _raw_page(doc, b"BT /F1 6 Tf " + shows + b"ET")
    doc.xref_set_key(
        page.xref, "Resources", "<</Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>"
    )
    meta = _page_json(_extract(_save(doc, tmp_path / "text.pdf")))
    assert "failed" not in meta and meta["lines"]


# ------------------------------------------------------------------------------ S-12: blind spots
def _annotation_page(doc: Any, count: int) -> None:
    """(1) A free-text annotation whose appearance stream draws ``count`` elements."""
    page = _raw_page(doc, b"")
    annot = page.add_freetext_annot((10, 10, 200, 100), "x")
    appearance = int(doc.xref_get_key(annot.xref, "AP/N")[1].split()[0])
    doc.update_stream(appearance, _lines(count), compress=True)
    doc.xref_set_key(appearance, "Resources", "<<>>")


def _type3_page(doc: Any, count: int, shown: int) -> None:
    """(2) A Type 3 font whose glyph draws ``count`` elements, shown ``shown`` times."""
    page = _raw_page(doc, b"BT /F1 12 Tf 10 10 Td (" + b"a" * shown + b") Tj ET")
    glyph = _stream(doc, b"10 0 0 0 10 10 d1 " + _lines(count))
    font = doc.get_new_xref()
    doc.update_object(
        font,
        "<</Type/Font/Subtype/Type3/FontBBox[0 0 10 10]/FontMatrix[0.1 0 0 0.1 0 0]"
        f"/CharProcs<</a {glyph} 0 R>>/Encoding<</Type/Encoding/Differences[97/a]>>"
        "/FirstChar 97/LastChar 97/Widths[10]>>",
    )
    doc.xref_set_key(page.xref, "Resources", f"<</Font<</F1 {font} 0 R>>>>")


def _inline_page(doc: Any, count: int, lead: bytes) -> None:
    """(3)-(5) An inline image whose one data byte is ``lead``, then ``count`` elements."""
    _raw_page(doc, b"BI /W 1 /H 1 /BPC 8 /CS /G ID " + lead + b" EI " + _lines(count))


def _inherited_page(doc: Any, count: int, calls: int) -> None:
    """(6) A form with no /Resources invokes a form named in the PAGE's resources."""
    page = _raw_page(doc, b"/Fm Do " * calls)
    inner = _stream(doc, _lines(count), _FORM)
    outer = _stream(doc, b"/Inner Do", _FORM)
    doc.xref_set_key(page.xref, "Resources", f"<</XObject<</Fm {outer} 0 R/Inner {inner} 0 R>>>>")


def _smask_page(doc: Any, count: int, paints: int) -> None:
    """(7) A soft mask form of ``count`` elements, set, then ``paints`` fills."""
    page = _raw_page(doc, b"/GS0 gs " + b"0 0 5 5 re f " * paints)
    mask = _stream(doc, _lines(count), _MASK_FORM)
    doc.xref_set_key(
        page.xref,
        "Resources",
        f"<</ExtGState<</GS0<</SMask<</Type/Mask/S/Luminosity/G {mask} 0 R>>>>>>>>",
    )


_HOSTILE = {
    "annotation": lambda doc: _annotation_page(doc, 600_000),
    "type3": lambda doc: _type3_page(doc, 10_000, 100),
    "inline_paren": lambda doc: _inline_page(doc, 600_000, b"("),
    "inline_angle": lambda doc: _inline_page(doc, 600_000, b"<"),
    "inline_percent": lambda doc: _inline_page(doc, 600_000, b"%"),
    "inherited_resources": lambda doc: _inherited_page(doc, 10_000, 100),
    "soft_mask": lambda doc: _smask_page(doc, 45_000, 100),
}


@pytest.mark.parametrize("way", sorted(_HOSTILE))
def test_s12_what_the_scan_cannot_account_for_is_judged_before_mupdf_draws(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    """Each of the seven ways the pre-check was blind to is closed: the hostile page is
    ``too_complex`` with ``get_cdrawings`` forbidden, and the healthy neighbour is still read."""
    doc = pymupdf.open()
    _HOSTILE[way](doc)
    started = time.monotonic()
    _judged_before_drawing(doc, tmp_path, monkeypatch)
    assert time.monotonic() - started < 10.0


_SMALL = {
    "annotation": lambda doc: _annotation_page(doc, 50),
    "type3": lambda doc: _type3_page(doc, 50, 7),
    "inline_paren": lambda doc: _inline_page(doc, 50, b"("),
    "inline_angle": lambda doc: _inline_page(doc, 50, b"<"),
    "inline_percent": lambda doc: _inline_page(doc, 50, b"%"),
    "inherited_resources": lambda doc: _inherited_page(doc, 50, 4),
    "soft_mask": lambda doc: _smask_page(doc, 50, 4),
}


@pytest.mark.parametrize("way", sorted(_SMALL))
def test_s12_the_accounting_never_counts_fewer_elements_than_mupdf_draws(way: str) -> None:
    """A differential guard of the accounting itself: on a small page of each kind the scan's
    element count is at least the number of items ``get_cdrawings`` returns (it may over-count)."""
    doc = pymupdf.open()
    _SMALL[way](doc)
    reopened = pymupdf.open("pdf", doc.tobytes())
    page = reopened[0]
    scan = content_ops.scan_page(reopened, page, content_ops.ScanBudget())
    drawn = sum(len(p["items"]) for p in page.get_cdrawings())
    assert scan.exhausted is None
    assert drawn > 0 and scan.elements >= drawn, (way, scan.elements, drawn)


def test_s12_a_name_that_cannot_be_addressed_ends_the_scan() -> None:
    """An appearance stream invokes a form whose name holds a ``/`` (an escaped slash): no key path
    can spell it and the page's own lists do not cover appearance streams, so the scan cannot say
    what it is and fails closed."""
    doc = pymupdf.open()
    page = _raw_page(doc, b"")
    annot = page.add_freetext_annot((10, 10, 200, 100), "x")
    appearance = int(doc.xref_get_key(annot.xref, "AP/N")[1].split()[0])
    inner = _stream(doc, b"0 0 m 5 5 l S", _FORM)
    doc.update_stream(appearance, b"/A#2FB Do", compress=True)
    doc.xref_set_key(appearance, "Resources", f"<</XObject<</A#2FB {inner} 0 R>>>>")
    reopened = pymupdf.open("pdf", doc.tobytes())
    scan = content_ops.scan_page(reopened, reopened[0], content_ops.ScanBudget())
    assert scan.exhausted == content_ops.REASON_UNACCOUNTED


def test_s12_an_unusual_but_honest_page_is_still_attributed(tmp_path: Path) -> None:
    """The guard against over-blocking: an inline image whose data holds a ``(`` and a link
    annotation leave the page read, its one path drawn."""
    doc = pymupdf.open()
    page = _raw_page(doc, b"BI /W 1 /H 1 /BPC 8 /CS /G ID ( EI 10 10 m 90 90 l S")
    page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(5, 5, 50, 50), "uri": "x:y"})
    meta = _page_json(_extract(_save(doc, tmp_path / "honest.pdf")))
    assert "failed" not in meta and meta["stats"]["primitives"] == 1


# ------------------------------------------------------------------------------ S-13, QA-B-9
def test_qa9_a_flood_of_state_operators_is_a_verdict_inside_the_page_limit(
    tmp_path: Path,
) -> None:
    """``1 w`` x 8,050,000 (a 24 KB file) took 14-18 s of scanning: it is now past the token
    budget after about 4 million tokens, and the verdict comes well inside ``page_wall_s``."""
    doc = pymupdf.open()
    _raw_page(doc, b"1 w " * 8_050_000)
    started = time.monotonic()
    meta = _page_json(_extract(_save(doc, tmp_path / "flood.pdf")))
    assert meta == {"page_no": 1, "failed": "too_complex"}
    assert time.monotonic() - started < sandbox.OP_LIMITS["extract"].page_wall_s * 0.5


def test_qa9_a_million_paths_are_a_verdict_inside_the_page_limit(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _raw_page(doc, b"0 0 m 1 1 l S\n" * 1_000_000)
    started = time.monotonic()
    meta = _page_json(_extract(_save(doc, tmp_path / "million.pdf")))
    assert meta == {"page_no": 1, "failed": "too_complex"}
    assert time.monotonic() - started < sandbox.OP_LIMITS["extract"].page_wall_s * 0.5


def _near_budget_page(doc: Any, percent: int = 99) -> None:
    """``percent`` of the element budget as single-line paths (seven tokens each, so 87% of the
    token budget too at 99%) and ``percent`` of the text budget, on one page."""
    budget = content_ops.ScanBudget()
    paths = budget.max_elements * percent // 100
    shows = (budget.max_text_bytes * percent // 100) // 62
    lines = "".join(
        f"{i % 500} {i % 700} m {i % 500 + 5} {i % 700 + 3} l S\n" for i in range(paths)
    )
    text = "BT /F1 1 Tf " + "".join(
        f"1 0 0 1 {10 + (i % 18) * 32} {790 - (i // 18) * 0.11:.2f} Tm ({'abcdefghij' * 6}) Tj\n"
        for i in range(shows)
    )
    page = _raw_page(doc, (lines + text + "ET").encode(), width=600, height=800)
    doc.xref_set_key(
        page.xref, "Resources", "<</Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>"
    )


def _read_near_budget(tmp_path: Path, percent: int) -> tuple[Any, Any, float]:
    doc = pymupdf.open()
    _near_budget_page(doc, percent)
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    path = _save(doc, tmp_path / "near.pdf")
    limits = sandbox.OP_LIMITS["extract"]
    timeout = limits.timeout_for(2)
    started = time.monotonic()
    blob = sandbox.run_child_frame(
        {"op": "extract", "path": str(path), "pages": [1, 2]},
        timeout_s=timeout,
        limits=limits.limits_for(timeout),
        answer_bytes=limits.answer_bytes,
    )
    elapsed = time.monotonic() - started
    frame = frames.decode(blob, max_bytes=limits.answer_bytes, op="extract")
    return _page_json(frame, 1), _page_json(frame, 2), elapsed


def test_s13_a_page_at_half_the_budgets_is_read_by_the_real_child(tmp_path: Path) -> None:
    """Deterministic (no clock): a page at 50% of the element and text budgets is READ, not
    refused, through the REAL child under the REAL limits. The generous margin keeps it stable in
    CI; the strict timing of the 99% page is the opt-in test below."""
    first, second, _ = _read_near_budget(tmp_path, 50)
    assert "failed" not in first and first["stats"]["primitives"] >= 250_000 - 10
    assert "failed" not in second


@pytest.mark.skipif(
    os.environ.get("RUN_ELE_PARSE_TIMING") != "1",
    reason="strict timing of the 99% page: opt in with RUN_ELE_PARSE_TIMING=1",
)
def test_s13_a_page_at_99_percent_of_the_budgets_finishes_well_inside_the_page_limit(
    tmp_path: Path,
) -> None:
    """The calibration test (opt-in, it depends on the host's speed): the heaviest page the budgets
    let through is read by the REAL child under the REAL limits, in at most 80% of
    ``page_wall_s``; the verdict never depends on a clock (the budgets are counts)."""
    first, second, elapsed = _read_near_budget(tmp_path, 99)
    assert "failed" not in first and first["stats"]["primitives"] >= 495_000 - 10
    assert "failed" not in second
    assert elapsed < sandbox.OP_LIMITS["extract"].page_wall_s * 0.8, elapsed


def test_s13_a_page_at_99_percent_of_the_token_budget_is_read_quickly() -> None:
    """Tokens that make few elements (``q Q``): 99% of the token budget is scanned in seconds."""
    budget = content_ops.ScanBudget()
    doc = pymupdf.open()
    page = _raw_page(doc, b"q Q " * (budget.max_tokens * 99 // 100 // 2))
    started = time.monotonic()
    scan = content_ops.scan_page(doc, page, budget)
    assert scan.exhausted is None and scan.tokens >= budget.max_tokens * 98 // 100
    assert time.monotonic() - started < sandbox.OP_LIMITS["extract"].page_wall_s * 0.5


# ------------------------------------------------------------------------------ review #13
def _page_with_form(doc: Any, form: bytes, content: bytes) -> None:
    page = _raw_page(doc, content)
    xref = _stream(doc, form, _FORM)
    doc.xref_set_key(page.xref, "Resources", f"<</XObject<</Fm0 {xref} 0 R>>>>")


def _paths_by_owner(frame: frames.Frame) -> list[tuple[str, str, int]]:
    """``(x path, mc path, flags)`` of the first row of each path of the page, in order."""
    parsed = _bundle(frame)
    cols = parsed["cols"]
    seen: dict[int, tuple[str, str, int]] = {}
    for row in range(parsed["n"]):
        key = cols["seq"][row]
        seen.setdefault(
            key,
            (
                parsed["groups"][cols["xobject"][row]][1],
                parsed["groups"][cols["mc"][row]][1],
                cols["flags"][row],
            ),
        )
    return [seen[k] for k in sorted(seen)]


def test_r13_a_fill_at_the_end_of_a_form_does_not_merge_with_the_pages_stroke(
    tmp_path: Path,
) -> None:
    """The form ends with a fill, the page then strokes the same rectangle: MuPDF returns both as
    one ``fs`` path, the scan used to count them as one too and label it with the FORM's name.
    Now the scan counts the page's stroke as a paint of its own: the counts differ and the page
    says ``unavailable`` rather than guess."""
    doc = pymupdf.open()
    _page_with_form(doc, b"0 0 10 10 re f", b"/Fm0 Do 0 0 10 10 re S 50 50 m 60 60 l S")
    meta = _page_json(_extract(_save(doc, tmp_path / "identity.pdf")))
    if meta["attribution"] == "exact":  # the only acceptable "exact": every stroke is the page's
        for x_path, _mc, flags in _paths_by_owner(_extract(tmp_path / "identity.pdf")):
            assert not (flags & contract.FLAG_STROKE and x_path == "Fm0"), "a guessed membership"
    else:
        assert meta["attribution"] == "unavailable"


def test_r13_the_scan_never_calls_a_paint_exact_with_the_wrong_tag(tmp_path: Path) -> None:
    """The review's second experiment. A form that scales (``2 0 0 2`` cm) ends with a fill; the
    page then strokes a rectangle of the same numbers, and later draws, in a marked section, a
    fill inside ``q Q`` and a stroke of it (MuPDF merges those two, the scan did not). The scan
    used to merge the form's fill with the page's stroke instead, so the counts agreed (3 = 3)
    and the page's stroke got the tag of the later section. Whatever the scan decides now, an
    ``exact`` page must give the page's stroke no form and no tag, and the merged path ``Tag``."""
    doc = pymupdf.open()
    _page_with_form(
        doc,
        b"2 0 0 2 0 0 cm 0 0 10 10 re f",
        b"/Fm0 Do 0 0 10 10 re S /Tag BMC q 100 100 20 20 re f Q 100 100 20 20 re S EMC",
    )
    path = _save(doc, tmp_path / "scaled.pdf")
    meta = _page_json(_extract(path))
    if meta["attribution"] == "exact":
        owners = _paths_by_owner(_extract(path))
        assert len(owners) == 3
        for x_path, mc_path, flags in owners:
            if flags & contract.FLAG_STROKE and not flags & contract.FLAG_FILL:
                assert x_path == "" and mc_path == "", (x_path, mc_path)  # the page's own stroke
            if flags & contract.FLAG_STROKE and flags & contract.FLAG_FILL:
                assert mc_path == "Tag" and x_path == "", (x_path, mc_path)


def test_r13_the_fill_signature_is_forgotten_when_a_form_ends() -> None:
    """The mechanism itself: after ``Do`` of a form that ended with a fill, a stroke of the same
    path on the page is a paint of its own."""
    doc = pymupdf.open()
    _page_with_form(doc, b"0 0 10 10 re f", b"/Fm0 Do 0 0 10 10 re S")
    reopened = pymupdf.open("pdf", doc.tobytes())
    scan = content_ops.scan_page(reopened, reopened[0], content_ops.ScanBudget())
    assert scan.paints == 2


# ------------------------------------------------------------------------------ S-14
def _doubled_text(count: int, size: float, step: float, per_row: int) -> dict[str, Any]:
    chars = [
        {
            "c": "a",
            "bbox": (
                (i % per_row) * step,
                (i // per_row) * step,
                (i % per_row) * step + 0.001,
                (i // per_row) * step + 0.01,
            ),
            "origin": ((i % per_row) * step, (i // per_row) * step),
        }
        for i in range(count)
    ]
    line = {"dir": (1.0, 0.0), "wmode": 0, "spans": [{"font": "F", "size": size, "color": 0}]}
    line["spans"][0]["chars"] = chars  # type: ignore[index]
    return {"blocks": [{"type": 0, "lines": [line]}]}


class _Identity:
    a, b, c, d, e, f = 1.0, 0.0, 0.0, 1.0, 0.0, 0.0


def test_s14_forty_thousand_tiny_characters_in_a_small_box_cost_under_a_second() -> None:
    """40,000 ``a`` at size 0.01 in a 1.5 pt square (distinct origins, more than the reach apart):
    the doubled-character pass was quadratic (66 s); the grid is now as fine as the reach."""
    raw = _doubled_text(40_000, 0.01, 0.003, 500)
    started = time.process_time()
    native_text.from_rawdict(raw, _Identity(), [])
    assert time.process_time() - started < 1.0


def test_s14_the_raw_characters_are_capped_before_any_pass() -> None:
    raw = _doubled_text(native_text.MAX_RAW_CHARS + 5_000, 8.0, 0.5, 10_000)
    result = native_text.from_rawdict(raw, _Identity(), [])
    assert "chars_raw" in result.truncated


def test_s14_the_doubled_character_pass_has_a_work_budget() -> None:
    """Origins closer than the cell but farther than the reach, in a font of size 1e-6: every
    character meets thousands of neighbours; the pass stops at its budget and says so."""
    raw = _doubled_text(60_000, 1e-6, 2e-6, 60_000)
    started = time.process_time()
    result = native_text.from_rawdict(raw, _Identity(), [])
    assert time.process_time() - started < 5.0
    assert "overlay" in result.truncated


# ------------------------------------------------------------------------------ review #16
def test_r16_the_intern_helper_has_no_test_only_fallback() -> None:
    assert not hasattr(primitives, "_PLAIN_INDEXES")
    table = primitives.Table()
    assert isinstance(table.styles, primitives.Interned)
    assert isinstance(table.layers, primitives.Interned)


def test_r16_repeated_values_keep_their_first_position() -> None:
    table = primitives.Interned()
    first = [primitives._intern(table, v) for v in ("a", "b", "a", "c", "b")]
    assert first == [0, 1, 0, 2, 1] and list(table) == ["a", "b", "c"]


# ------------------------------------------------------------------------------ S-15
def _fz_system(text: str) -> Exception:
    return pymupdf.mupdf.FzErrorSystem(text)  # type: ignore[no-any-return]


def _system_error_from_memory() -> Exception:
    try:
        try:
            raise MemoryError
        except MemoryError as inner:
            raise SystemError("<method 'get_text'> returned a result with an exception") from inner
    except SystemError as outer:
        return outer


def _wrapped_in_context() -> Exception:
    try:
        try:
            raise MemoryError
        except MemoryError:
            raise ValueError("while handling") from None
    except ValueError as exc:
        # ``from None`` hides the cause; the context is still there
        return exc


@pytest.mark.parametrize(
    "exc",
    [
        MemoryError(),
        _system_error_from_memory(),
        _wrapped_in_context(),
        _fz_system("code=2: realloc (1207959552 bytes) failed"),
        _fz_system("code=2: malloc of 536870912 bytes failed"),
        RuntimeError("code=2: realloc (1207959552 bytes) failed"),
        SystemError("out of memory"),
    ],
)
def test_s15_every_shape_of_an_allocation_failure_is_one(exc: Exception) -> None:
    assert child.is_allocation_failure(exc)


@pytest.mark.parametrize(
    "exc",
    [
        RuntimeError("cannot find object in xref"),
        ValueError("realloc failed"),  # not a kind that carries MuPDF's text
        _fz_system("code=7: syntax error in content stream"),
        pymupdf.mupdf.FzErrorFormat("code=7: not a PDF"),
        SystemError("bad argument to internal function"),
    ],
)
def test_s15_an_ordinary_failure_is_not_one(exc: Exception) -> None:
    assert not child.is_allocation_failure(exc)


@pytest.mark.parametrize(
    "exc", [_system_error_from_memory(), _fz_system("code=2: realloc (999 bytes) failed")]
)
def test_s15_extract_ends_the_request_instead_of_judging_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exc: Exception
) -> None:
    doc = pymupdf.open()
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    path = _save(doc, tmp_path / "one.pdf")

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise exc

    monkeypatch.setattr(primitives, "extract_page", boom)
    with pytest.raises(type(exc)):
        child.handle({"op": "extract", "path": str(path), "pages": [1]})


def test_s15_a_failure_that_is_not_memory_is_still_the_pages_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = pymupdf.open()
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    path = _save(doc, tmp_path / "one.pdf")

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise _fz_system("code=7: syntax error in content stream")

    monkeypatch.setattr(primitives, "extract_page", boom)
    assert _page_json(_extract(path)) == {"page_no": 1, "failed": "parse_error"}


# ------------------------------------------------------------------------------ QA-B-8 (guard)
def test_qa8_a_name_that_is_not_utf8_falls_back_to_latin1() -> None:
    assert content_ops._decode_name(b"#E5#9B#BE") == "图"
    assert content_ops._decode_name(b"A#E9B") == "AéB"  # a lone latin-1 byte


# ------------------------------------------------------------------------------ review #18
def test_r18_a_link_anywhere_under_the_output_is_refused(tmp_path: Path) -> None:
    out, outside = tmp_path / "out", tmp_path / "outside"
    out.mkdir()
    outside.mkdir()
    (out / "L0").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        cli._write_part(out, "L0/x/y.png", b"escaped")
    assert list(outside.iterdir()) == []  # not even the directory in between was made


def test_r18_a_link_below_a_real_directory_is_refused_too(tmp_path: Path) -> None:
    out, outside = tmp_path / "out", tmp_path / "outside"
    (out / "L0").mkdir(parents=True)
    outside.mkdir()
    (out / "L0" / "x").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        cli._write_part(out, "L0/x/y.png", b"escaped")
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("name", ["../x.png", "/etc/x.png", "a//b.png", "./x.png", ""])
def test_r18_a_name_that_is_not_a_plain_relative_path_is_refused(tmp_path: Path, name: str) -> None:
    with pytest.raises(OSError):
        cli._write_part(tmp_path, name, b"x")


def test_r18_ordinary_nested_parts_are_written(tmp_path: Path) -> None:
    cli._write_part(tmp_path, "L0/a/b.png", b"data")
    assert (tmp_path / "L0" / "a" / "b.png").read_bytes() == b"data"


# ------------------------------------------------------------------------------ review #19
def test_r19_the_styles_table_is_documented_and_the_documentation_is_true(tmp_path: Path) -> None:
    doc = primitives.__doc__ or ""
    for phrase in ("24-bit RGB", "-1", "dash", "stroke opacity", "fill opacity", "points"):
        assert phrase in doc, phrase
    page = pymupdf.open().new_page(width=300, height=200)
    page.draw_line((10, 10), (100, 10), color=(1, 0, 0), width=2.5, dashes="[3 2] 0")
    page.draw_rect((20, 20, 60, 60), fill=(0, 0, 1), color=None, fill_opacity=0.5)
    reopened = pymupdf.open("pdf", page.parent.tobytes())
    paths = [
        p
        for p in reopened[0].get_cdrawings(extended=True)
        if p.get("type") in primitives.PATH_TYPES
    ]
    line_style = primitives._style(paths[0])
    rect_style = primitives._style(paths[1])
    assert line_style[:3] == [2.5, 0xFF0000, -1] and line_style[3] == "[ 3 2 ] 0"
    assert rect_style[:3] == [0.0, -1, 0x0000FF] and rect_style[6] == 0.5
    assert primitives._rgb((0.5,)) == 0x808080 and primitives._rgb((0, 0, 0, 1)) == 0
    assert primitives._rgb(None) == -1


# ------------------------------------------------------------------------------ review #20
def test_r20_the_json_shapes_stay_bounded_by_their_caps(tmp_path: Path) -> None:
    """The caps that bound the page JSON, exercised: more lines than ``MAX_LINES`` give
    ``truncated: ["lines"]`` and exactly that many; more identical shapes than ``MAX_BOXES`` give
    a group that counts them all and lists at most ``MAX_BOXES`` boxes."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=900)
    for i in range(100):
        x = 5 + (i % 50) * 11
        y = 10 + (i // 50) * 15
        page.draw_polyline([(x, y), (x + 3, y + 8), (x + 6, y)], closePath=True)
    for i in range(native_text.MAX_LINES + 100):
        page.insert_text((5 + (i % 8) * 70, 40 + (i // 8) * 4.2), f"L{i}", fontsize=3)
    meta = _page_json(_extract(_save(doc, tmp_path / "caps.pdf")))
    assert "lines" in meta["stats"]["truncated"]
    assert len(meta["lines"]) == native_text.MAX_LINES
    shapes = [g for g in meta["groups"] if g["kind"] == "shape"]
    assert shapes and max(g["instances"] for g in shapes) >= 100
    assert all(len(g["boxes"]) <= reuse.MAX_BOXES for g in meta["groups"])
    assert len(meta["groups"]) <= reuse.MAX_GROUPS
