"""QA re-check 2 of INC-2 ``PR-B`` (rework round 2): over-blocking and the seven blind spots.

The round lowered the scan budgets (500,000 elements, 4,000,000 tokens; the text budget was
100,000 bytes and is 300,000 since the owner's decision of 2026-12-21) and
closed seven blind spots by failing closed. The risk that is left is a LEGITIMATE page judged
``too_complex``. This file:

* builds realistic dense drawing pages (A1, ~190,000 elements, thousands of labels, a form reused
  hundreds of times, annotations with appearance streams, a Type 3 font, an inline image, images
  with and without a soft mask) and requires that they are READ, with the healthy neighbour, well
  inside the page wall;
* re-checks each blind spot with shapes other than the developer's (a hostile page is
  ``too_complex`` without ``get_cdrawings`` ever being called, its neighbour is returned, and the
  same shape just under the budget is read);
* records ``QA-B-10`` (the text budget counts the string delimiters, so it is worth less than its
  documented "string bytes") as a STRICT ``xfail``.

Synthetic PDFs only, generated in ``tmp_path``.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from services.ele_parse import child, content_ops, frames, sandbox

_FONT = "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
_FORM = "<</Type/XObject/Subtype/Form/BBox[0 0 2400 1700]>>"
_WALL = sandbox.OP_LIMITS["extract"].page_wall_s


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


def _lines(count: int) -> bytes:
    """``count`` distinct line elements in paths of at most 1,000 segments (one path of hundreds
    of thousands is past ``max_path_items``, an older and separate bound)."""
    chunks = []
    for start in range(0, count, 1_000):
        steps = b" ".join(
            b"%d %d l" % (i % 250, (i * 7) % 190 + 1)
            for i in range(start, min(start + 1_000, count))
        )
        chunks.append(b"0 0 m " + steps + b" S")
    return b"\n".join(chunks)


def _save(doc: Any, path: Path) -> Path:
    pymupdf.open("pdf", doc.tobytes()).save(str(path))
    return path


def _read(path: Path, pages: list[int]) -> tuple[list[dict[str, Any]], float]:
    started = time.monotonic()
    answer = child.handle({"op": "extract", "path": str(path), "pages": pages})
    elapsed = time.monotonic() - started
    assert isinstance(answer, bytes)
    frame = frames.decode(answer, op="extract")
    metas = [json.loads(p.data) for p in frame.parts if p.kind == "page_json"]
    return metas, elapsed


def _neighbour(doc: Any) -> None:
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))


# ------------------------------------------------------------------------------ legitimate pages
def _dense_page(
    doc: Any,
    *,
    paths: int,
    labels: int,
    label_len: int,
    type3_labels: int = 0,
    inline_image: bool = False,
    soft_mask: bool = False,
    annotations: int = 30,
) -> None:
    """An A1-sized schematic-like page: wires of four segments, a symbol form of 40 elements and a
    frame form drawn hundreds of times, short text labels, a title block, images (one with alpha),
    free-text annotations with appearance streams."""
    state = 12345

    def rnd(limit: int) -> int:  # a fixed pseudo-random stream: the page is the same every run
        nonlocal state
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        return state % limit

    symbol = _stream(
        doc,
        b"0 0 m " + b" ".join(b"%d %d l" % (i % 10, (i * 3) % 10 + 1) for i in range(40)) + b" S",
        _FORM,
    )
    frame = _stream(doc, b"0 0 10 10 re S 2 2 m 8 8 l S", _FORM)
    glyph = _stream(doc, b"10 0 0 0 10 10 d1 0 0 m 10 10 l S 0 10 m 10 0 l S")
    type3 = doc.get_new_xref()
    doc.update_object(
        type3,
        "<</Type/Font/Subtype/Type3/FontBBox[0 0 10 10]/FontMatrix[0.1 0 0 0.1 0 0]"
        f"/CharProcs<</a {glyph} 0 R>>/Encoding<</Type/Encoding/Differences[97/a]>>"
        "/FirstChar 97/LastChar 97/Widths[10]>>",
    )
    parts: list[bytes] = []
    for _ in range(paths):
        x, y = rnd(2300), rnd(1600)
        parts.append(
            b"%d %d m %d %d l %d %d l %d %d l S"
            % (x, y, x + 1 + rnd(60), y, x + 60, y + 1 + rnd(40), x + 70, y + 45)
        )
    for _ in range(300):
        parts.append(b"q 1 0 0 1 %d %d cm /Sym Do /Frm Do Q" % (rnd(2300), rnd(1600)))
    parts.append(b"BT /F1 8 Tf")
    for i in range(labels):
        label = (b"C%d" % i).ljust(label_len, b"x")[:label_len]
        parts.append(b"1 0 0 1 %d %d Tm (%s) Tj" % (rnd(2300), rnd(1600), label))
    parts.append(b"ET")
    if type3_labels:
        parts.append(b"BT /T3 10 Tf")
        for _ in range(type3_labels):
            parts.append(b"1 0 0 1 %d %d Tm (aaa) Tj" % (rnd(2300), rnd(1600)))
        parts.append(b"ET")
    if soft_mask:
        parts.append(b"/GS0 gs")
        parts.extend(b"%d %d 20 20 re f" % (rnd(2300), rnd(1600)) for _ in range(300))
    if inline_image:
        parts.append(b"q 20 0 0 20 40 40 cm BI /W 2 /H 2 /BPC 8 /CS /G ID \x00(\xff< EI Q")
    # the title block: ruled box and a few big words
    parts.append(b"10 10 500 120 re S 10 60 m 510 60 l S BT /F1 24 Tf 20 80 Td (TITLE) Tj ET")
    page = _raw_page(doc, b"\n".join(parts), 2384, 1684)
    for rect in ((10, 10, 60, 60), (100, 10, 140, 50)):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), rect[0] == 100)
        pix.set_rect(pix.irect, (0, 0, 200, 128) if rect[0] == 100 else (200, 10, 10))
        page.insert_image(pymupdf.Rect(*rect), pixmap=pix)
    images = " ".join(f"/Im{i + 1} {im[0]} 0 R" for i, im in enumerate(page.get_images()))
    mask = _stream(
        doc,
        b"0 0 1200 800 re f",
        "<</Type/XObject/Subtype/Form/BBox[0 0 2400 1700]/Group<</S/Transparency/CS/DeviceGray>>>>",
    )
    extgstate = (
        f"/ExtGState<</GS0<</SMask<</Type/Mask/S/Luminosity/G {mask} 0 R>>>>>>" if soft_mask else ""
    )
    doc.xref_set_key(
        page.xref,
        "Resources",
        f"<</XObject<</Sym {symbol} 0 R/Frm {frame} 0 R {images}>>"
        f"/Font<</F1 {_FONT}/T3 {type3} 0 R>>{extgstate}>>",
    )
    for i in range(annotations):
        page.add_freetext_annot((100 + i * 20, 300, 110 + i * 20, 320), "n")
    _neighbour(doc)


def test_legit_a_dense_a1_page_is_read_exactly_with_its_neighbour(tmp_path: Path) -> None:
    """~190,000 elements, 9,000 labels of 8 characters (90,190 text bytes counted: 30% of the
    budget), a form used 300 times, annotations and images with alpha: NOT ``too_complex``,
    attribution ``exact``, the neighbour returned, in a fraction of the page wall."""
    doc = pymupdf.open()
    _dense_page(doc, paths=60_000, labels=9_000, label_len=8)
    path = _save(doc, tmp_path / "dense.pdf")
    reopened = pymupdf.open(str(path))
    scan = content_ops.scan_page(reopened, reopened[0], content_ops.ScanBudget())
    assert scan.exhausted is None
    assert 150_000 < scan.elements < 300_000
    assert 80_000 < scan.text_bytes < 100_000  # 30% of the 300,000 budget
    metas, elapsed = _read(path, [1, 2])
    assert "failed" not in metas[0] and metas[0]["attribution"] == "exact"
    assert metas[0]["stats"]["primitives"] > 150_000
    assert "failed" not in metas[1] and metas[1]["stats"]["primitives"] == 1
    assert elapsed < _WALL * 0.5, elapsed


@pytest.mark.parametrize(("labels", "label_len"), [(12_000, 8), (15_000, 6)])
def test_legit_dense_label_pages_over_the_old_text_budget_are_read(
    tmp_path: Path, labels: int, label_len: int
) -> None:
    """12,000 labels of 8 characters and 15,000 of 6 (about 120,000 text bytes counted, past the
    old 100,000 budget, 40% of the new one) are READ with their geometry, not ``too_complex``."""
    doc = pymupdf.open()
    _dense_page(doc, paths=30_000, labels=labels, label_len=label_len)
    path = _save(doc, tmp_path / "labels.pdf")
    reopened = pymupdf.open(str(path))
    scan = content_ops.scan_page(reopened, reopened[0], content_ops.ScanBudget())
    assert scan.exhausted is None
    assert 100_000 < scan.text_bytes < 300_000
    metas, elapsed = _read(path, [1, 2])
    assert "failed" not in metas[0] and metas[0]["stats"]["primitives"] > 30_000
    assert "failed" not in metas[1]
    assert elapsed < _WALL * 0.5, elapsed


def test_an_over_budget_text_page_is_refused_before_get_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One show past the 300,000-byte budget is ``too_complex`` and ``get_text`` is never called."""
    doc = pymupdf.open()
    _labels_page(doc, [b"(%s) Tj" % (b"a" * 49_000)] * 7)  # 7 x 49,002 = 343,014
    _neighbour(doc)
    path = _save(doc, tmp_path / "over.pdf")
    _NoDrawing(monkeypatch)
    metas, _ = _read(path, [1, 2])
    assert metas[0] == {"page_no": 1, "failed": "too_complex"}
    assert "failed" not in metas[1]


def test_legit_a_page_with_every_unusual_feature_is_read_and_says_unavailable(
    tmp_path: Path,
) -> None:
    """A Type 3 font used for labels, an inline image, a soft mask over 300 fills: the page is
    READ (never ``too_complex``); attribution is ``unavailable`` for it, which is the behaviour
    before the round too (no regression), and the neighbour is returned."""
    doc = pymupdf.open()
    _dense_page(
        doc,
        paths=30_000,
        labels=4_000,
        label_len=8,
        type3_labels=40,
        inline_image=True,
        soft_mask=True,
    )
    path = _save(doc, tmp_path / "features.pdf")
    metas, elapsed = _read(path, [1, 2])
    assert "failed" not in metas[0]
    assert metas[0]["attribution"] == "unavailable"
    assert metas[0]["stats"]["primitives"] > 100_000
    assert "failed" not in metas[1]
    assert elapsed < _WALL * 0.5, elapsed


# ------------------------------------------------------------------------------ QA-B-10
def _labels_page(doc: Any, shows: list[bytes]) -> None:
    page = _raw_page(doc, b"BT /F1 6 Tf\n" + b"\n".join(shows) + b"\nET", 2384, 1684)
    doc.xref_set_key(page.xref, "Resources", f"<</Font<</F1 {_FONT}>>>>")


def _scan_text(shows: list[bytes]) -> int:
    doc = pymupdf.open()
    _labels_page(doc, shows)
    reopened = pymupdf.open("pdf", doc.tobytes())
    return content_ops.scan_page(reopened, reopened[0], content_ops.ScanBudget()).text_bytes


def test_text_bytes_are_the_string_bytes_without_their_delimiters() -> None:
    """The budget is documented (LLD 3.1.8, ``ScanBudget``) as the string BYTES shown. Today
    ``(abcdefgh) Tj`` counts 10 and a label drawn glyph by glyph with kerning counts three times
    its characters, so the budget is worth 80% (or 33%) of what it says. This guard passes now
    and pins the documented unit of the exact cases that do not depend on the delimiters."""
    assert _scan_text([b"(abcdefgh) Tj"] * 100) >= 800


@pytest.mark.xfail(
    strict=True,
    reason="QA-B-10: the text budget counts the ( ) < > delimiters of each string",
)
def test_qa10_a_label_counts_its_characters_not_its_parentheses() -> None:
    assert _scan_text([b"(abcdefgh) Tj"] * 100) == 800


@pytest.mark.xfail(
    strict=True,
    reason="QA-B-10: a label drawn glyph by glyph (a kerned TJ) is counted three times over",
)
def test_qa10_a_kerned_label_counts_its_characters_not_its_delimiters() -> None:
    kerned = b"[(a)-20(b)-20(c)-20(d)-20(e)-20(f)-20(g)-20(h)] TJ"
    assert _scan_text([kerned] * 100) == 800


@pytest.mark.xfail(
    strict=True,
    reason="QA-B-10: 33,000 labels of 8 bytes (264,000, under the budget) are judged too complex",
)
def test_qa10_264000_bytes_of_labels_are_under_a_budget_of_300000(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _labels_page(
        doc, [b"1 0 0 1 %d %d Tm (abcdefgh) Tj" % (i % 2300, (i * 3) % 1600) for i in range(33_000)]
    )
    metas, _ = _read(_save(doc, tmp_path / "labels.pdf"), [1])
    assert "failed" not in metas[0]


# ------------------------------------------------------------------------------ blind spots
class _NoDrawing:
    """``get_cdrawings`` and ``get_text`` of the first page must never be called."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real_drawings, real_text = pymupdf.Page.get_cdrawings, pymupdf.Page.get_text

        def drawings(page: Any, *args: Any, **kwargs: Any) -> Any:
            if page.number == 0:
                raise AssertionError("get_cdrawings was called on the hostile page")
            return real_drawings(page, *args, **kwargs)

        def text(page: Any, *args: Any, **kwargs: Any) -> Any:
            if page.number == 0:
                raise AssertionError("get_text was called on the hostile page")
            return real_text(page, *args, **kwargs)

        monkeypatch.setattr(pymupdf.Page, "get_cdrawings", drawings)
        monkeypatch.setattr(pymupdf.Page, "get_text", text)


def _annotations(doc: Any, count: int, each: int) -> None:
    page = _raw_page(doc, b"")
    for i in range(count):
        annot = page.add_freetext_annot((10 + i * 5, 10, 60 + i * 5, 50), "x")
        appearance = int(doc.xref_get_key(annot.xref, "AP/N")[1].split()[0])
        doc.update_stream(appearance, _lines(each), compress=True)
        doc.xref_set_key(appearance, "Resources", "<<>>")


def _type3_two_glyphs(doc: Any, count: int, shown: int) -> None:
    page = _raw_page(doc, b"BT /F1 12 Tf 10 10 Td (" + b"ab" * (shown // 2) + b") Tj ET")
    small = _stream(doc, b"10 0 0 0 10 10 d1 0 0 m 5 5 l S")
    big = _stream(doc, b"10 0 0 0 10 10 d1 " + _lines(count))
    font = doc.get_new_xref()
    doc.update_object(
        font,
        "<</Type/Font/Subtype/Type3/FontBBox[0 0 10 10]/FontMatrix[0.1 0 0 0.1 0 0]"
        f"/CharProcs<</a {small} 0 R/b {big} 0 R>>"
        "/Encoding<</Type/Encoding/Differences[97/a/b]>>/FirstChar 97/LastChar 98/Widths[10 10]>>",
    )
    doc.xref_set_key(page.xref, "Resources", f"<</Font<</F1 {font} 0 R>>>>")


def _inline_mixed(doc: Any, count: int, lead: bytes) -> None:
    junk = lead + b" ) > ( < % \n" * 3
    _raw_page(
        doc, b"q 1 0 0 1 0 0 cm BI /W 1 /H 1 /BPC 8 /CS /G ID " + junk + b" EI Q " + _lines(count)
    )


def _inherited_two_levels(doc: Any, count: int, calls: int) -> None:
    """Three forms deep, none with its own resources: the names are the page's."""
    page = _raw_page(doc, b"/A Do " * calls)
    leaf = _stream(doc, _lines(count), _FORM)
    middle = _stream(doc, b"/Leaf Do", _FORM)
    top = _stream(doc, b"/Mid Do", _FORM)
    doc.xref_set_key(
        page.xref,
        "Resources",
        f"<</XObject<</A {top} 0 R/Mid {middle} 0 R/Leaf {leaf} 0 R>>>>",
    )


def _mask_with_text_paints(doc: Any, count: int, paints: int) -> None:
    page = _raw_page(doc, b"/GS0 gs " + b"0 0 5 5 re S " * paints)
    mask = _stream(
        doc,
        _lines(count),
        "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]/Group<</S/Transparency/CS/DeviceGray>>>>",
    )
    doc.xref_set_key(
        page.xref,
        "Resources",
        f"<</ExtGState<</GS0<</SMask<</Type/Mask/S/Luminosity/G {mask} 0 R>>>>>>>>",
    )


_CASES: dict[str, tuple[Any, tuple[Any, ...], tuple[Any, ...]]] = {
    # name: (builder, hostile args, just-under args)
    "annotations": (_annotations, (4, 150_000), (4, 100_000)),
    "type3": (_type3_two_glyphs, (20_000, 60), (20_000, 20)),
    "inline_image": (_inline_mixed, (700_000, b"("), (400_000, b"(")),
    "inherited_resources": (_inherited_two_levels, (20_000, 50), (20_000, 20)),
    "soft_mask": (_mask_with_text_paints, (30_000, 100), (30_000, 10)),
}


@pytest.mark.parametrize("way", sorted(_CASES))
def test_blind_spot_hostile_is_too_complex_before_drawing_and_neighbour_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    build, hostile, _ = _CASES[way]
    doc = pymupdf.open()
    build(doc, *hostile)
    _neighbour(doc)
    path = _save(doc, tmp_path / "hostile.pdf")
    _NoDrawing(monkeypatch)
    metas, elapsed = _read(path, [1, 2])
    assert metas[0] == {"page_no": 1, "failed": "too_complex"}
    assert "failed" not in metas[1] and metas[1]["stats"]["primitives"] == 1
    assert elapsed < _WALL * 0.5, elapsed


@pytest.mark.parametrize("way", sorted(_CASES))
def test_blind_spot_same_shape_under_the_budget_is_read(tmp_path: Path, way: str) -> None:
    """The over-blocking guard of each blind spot: the shape one step below the budget is read."""
    build, _, healthy = _CASES[way]
    doc = pymupdf.open()
    build(doc, *healthy)
    _neighbour(doc)
    metas, elapsed = _read(_save(doc, tmp_path / "healthy.pdf"), [1, 2])
    assert "failed" not in metas[0], metas[0]
    assert "failed" not in metas[1]
    assert elapsed < _WALL * 0.8, elapsed


# ------------------------------------------------------------------------------ near the budgets
def _timed_scan(content: bytes, resources: str = "<<>>") -> tuple[content_ops.Scan, float]:
    doc = pymupdf.open()
    page = _raw_page(doc, content, 2384, 1684)
    doc.xref_set_key(page.xref, "Resources", resources)
    started = time.monotonic()
    scan = content_ops.scan_page(doc, page, content_ops.ScanBudget())
    return scan, time.monotonic() - started


def test_near_the_token_budget_the_scan_alone_is_fast_and_one_past_is_refused() -> None:
    under, took = _timed_scan(b"q Q " * 1_950_000)
    assert under.exhausted is None and took < _WALL * 0.5
    over, took = _timed_scan(b"q Q " * 2_050_000)
    assert over.exhausted == content_ops.REASON_BUDGET and took < _WALL * 0.5


def test_the_text_budget_is_a_hard_edge() -> None:
    """At the budget the page is read, one show past it is refused; the unit is measured, so the
    test holds whether or not the delimiters (QA-B-10) are counted."""
    font = f"<</Font<</F1 {_FONT}>>>>"
    one = b"(%s) Tj " % (b"a" * 98)
    cost = _scan_text([one])
    count = 300_000 // cost

    def shows(times: int) -> bytes:
        return b"BT /F1 6 Tf " + one * times + b"ET"

    under, _ = _timed_scan(shows(count), font)
    assert under.exhausted is None and under.text_bytes == count * cost <= 300_000
    over, _ = _timed_scan(shows(300_000 // cost + 1), font)
    assert over.exhausted == content_ops.REASON_TEXT
