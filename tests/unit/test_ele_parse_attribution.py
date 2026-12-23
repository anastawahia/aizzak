"""INC-2 ``PR-B2``: membership is ``exact`` only when nothing drawn is unaccounted for
(``INC2-AC-3``; S-16; design section 3.6).

The old condition was one equality of two counts. A path in a switched-off layer is counted by
the scan and not drawn by MuPDF; anything MuPDF draws that the scan does not count then makes the
numbers equal again, and the membership is shifted while it says ``exact``. Each such page here is
first shown to have equal counts, so that the test cannot pass on a page that only fails to count.

Synthetic PDFs only, generated in ``tmp_path``.
"""

from __future__ import annotations

import json
import struct
import sys
import time
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import content_ops, primitives, sandbox

from tests.unit.support_ele_parse import extract

_FORM: Final = "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]>>"
_HELVETICA: Final = "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
# a path in a layer that is off: the scan counts it, MuPDF does not draw it
_HIDDEN: Final = b"/OC /Off BDC 10 100 m 200 100 l S EMC\n"


def _stream(doc: Any, content: bytes, dictionary: str = "<<>>") -> int:
    xref: int = doc.get_new_xref()
    doc.update_object(xref, dictionary)
    doc.update_stream(xref, content, compress=True)
    return xref


def _object(doc: Any, text: str) -> int:
    xref: int = doc.get_new_xref()
    doc.update_object(xref, text)
    return xref


def _page(doc: Any, content: bytes, resources: str = "", *, hidden: bool = True) -> Any:
    """A 300 x 200 page of ``content`` whose ``/Properties`` name a layer that is off
    (``/Off``) and one that is on (``/On``)."""
    page = doc.new_page(width=300, height=200)
    off = doc.add_ocg("hidden", on=not hidden)
    on = doc.add_ocg("shown", on=True)
    page.set_contents(_stream(doc, content))
    doc.xref_set_key(
        page.xref, "Resources", f"<</Properties<</Off {off} 0 R/On {on} 0 R>>{resources}>>"
    )
    return page


def _reopen(doc: Any, tmp_path: Path, name: str = "page.pdf") -> Path:
    path = tmp_path / name
    path.write_bytes(doc.tobytes())
    return path


def _counts(path: Path) -> tuple[content_ops.Scan, list[dict[str, Any]], Any]:
    document = pymupdf.open(path)
    page = document[0]
    scan = content_ops.scan_page(document, page, content_ops.ScanBudget())
    paths = [p for p in page.get_cdrawings(extended=True) if p["type"] in ("f", "s", "fs")]
    return scan, paths, page


def _attribution(path: Path) -> str | None:
    scan, paths, page = _counts(path)
    return content_ops.attribution(page, scan, paths)


def _meta(path: Path) -> dict[str, Any]:
    part = next(p for p in extract(path).parts if p.kind == "page_json")
    result: dict[str, Any] = json.loads(part.data)
    return result


def _memberships(path: Path) -> list[tuple[str, str]]:
    """``(xobject path, marked-content path)`` of each row of the page's bundle."""
    blob = next(p for p in extract(path).parts if p.kind == "primitives").data
    _magic, _version, count, *_rest, n_blocks = struct.unpack_from("<4sIIIIII", blob)
    offset, blocks = 28 + 8 * n_blocks, []
    for i in range(n_blocks):
        _raw, size = struct.unpack_from("<II", blob, 28 + 8 * i)
        blocks.append(zlib.decompress(blob[offset : offset + size]))
        offset += size
    groups = json.loads(blocks[-1])
    names = [name for name, _code in primitives.COLUMNS]
    xobject = struct.unpack(f"<{count}H", blocks[names.index("xobject")])
    marked = struct.unpack(f"<{count}H", blocks[names.index("mc")])
    return [(groups[x][1], groups[m][1]) for x, m in zip(xobject, marked, strict=True)]


# ------------------------------------------------------------------------------ S-16
def _sections(intruder: bytes) -> bytes:
    """Two tagged sections around a hidden path, the thing the scan does not count first."""
    return intruder + _HIDDEN + b"/B BMC 10 150 m 200 150 l S EMC"


def _tiling(doc: Any) -> None:
    cell = _stream(
        doc,
        b"1 1 m 9 9 l S 2 1 m 9 8 l S",
        "<</Type/Pattern/PatternType 1/PaintType 1/TilingType 1/BBox[0 0 300 200]"
        "/XStep 300/YStep 200/Resources<<>>>>",
    )
    # the fill itself is counted and not returned; the two paths of its cell are returned
    _page(
        doc,
        _sections(b"/A BMC /Pattern cs /P1 scn 0 0 300 200 re f EMC\n"),
        f"/Pattern<</P1 {cell} 0 R>>",
    )


def _ink(doc: Any) -> None:
    page = _page(doc, _sections(b""))
    page.add_ink_annot([[(20, 20), (120, 20)]])


def _direct_annotation(doc: Any) -> None:
    appearance = _stream(doc, b"20 20 m 120 20 l S", _FORM)
    page = _page(doc, _sections(b""))
    doc.xref_set_key(
        page.xref,
        "Annots",
        f"[<</Type/Annot/Subtype/Square/Rect[0 0 300 200]/AP<</N {appearance} 0 R>>>>]",
    )


def _same_geometry(doc: Any) -> None:
    """The annotation paints exactly the hidden path, after B's: kind and start of every path the
    scan counts can then be matched in order only if the hidden one is the last."""
    appearance = _stream(doc, b"10 100 m 200 100 l S", _FORM)
    page = _page(doc, b"/A BMC 10 50 m 200 50 l S EMC\n" + _HIDDEN)
    annot = _object(
        doc, f"<</Type/Annot/Subtype/Square/Rect[0 0 300 200]/AP<</N {appearance} 0 R>>>>"
    )
    doc.xref_set_key(page.xref, "Annots", f"[{annot} 0 R]")


def _bad_name(doc: Any) -> None:
    form = _stream(doc, b"20 20 m 120 20 l S", _FORM)
    _page(doc, _sections(b"/A#e9 Do\n"), f"/XObject<</A#e9 {form} 0 R>>")


def _gs_type3(doc: Any) -> None:
    glyph = _stream(doc, b"10 0 0 0 10 10 d1 0 0 m 10 10 l S")
    font = _object(
        doc,
        "<</Type/Font/Subtype/Type3/FontBBox[0 0 10 10]/FontMatrix[0.1 0 0 0.1 0 0]"
        f"/CharProcs<</a {glyph} 0 R>>/Encoding<</Type/Encoding/Differences[97/a]>>"
        "/FirstChar 97/LastChar 97/Widths[10]>>",
    )
    state = _object(doc, f"<</Type/ExtGState/Font[{font} 0 R 12]>>")
    _page(
        doc,
        _sections(b"/GS0 gs BT 20 20 Td (a) Tj ET\n"),
        f"/ExtGState<</GS0 {state} 0 R>>",
    )


_SHIFTED: Final[dict[str, tuple[Callable[[Any], None], str]]] = {
    "tiling": (_tiling, "pattern"),
    "ink": (_ink, "witness"),
    "direct_annotation": (_direct_annotation, "witness"),
    "bad_name": (_bad_name, "name"),
    "same_geometry": (_same_geometry, "annotation"),
    "gs_type3": (_gs_type3, "gs_font"),
}


@pytest.mark.parametrize("way", sorted(_SHIFTED))
def test_s16_no_exact_when_mupdf_draws_what_the_scan_does_not_count(
    tmp_path: Path, way: str
) -> None:
    build, reason = _SHIFTED[way]
    doc = pymupdf.open()
    build(doc)
    path = _reopen(doc, tmp_path)
    scan, paths, page = _counts(path)
    assert scan.paints == len(paths) == len(scan.x), "the two counts are equal"
    assert content_ops.attribution(page, scan, paths) == reason
    meta = _meta(path)
    assert meta["attribution"] == "unavailable" and meta["stats"]["unattributed"] == reason
    assert meta["xobjects"] == [] and set(_memberships(path)) == {("", "")}


@pytest.mark.parametrize("way", sorted(_SHIFTED))
def test_s16_the_same_page_without_the_hidden_path_is_not_exact_either(
    tmp_path: Path, way: str
) -> None:
    """The vocabulary does not wait for a layer to line the counts up."""
    doc = pymupdf.open()
    _SHIFTED[way][0](doc)
    body = doc.xref_stream(doc[0].get_contents()[0]).replace(_HIDDEN, b"")
    doc.update_stream(doc[0].get_contents()[0], body)
    assert _attribution(_reopen(doc, tmp_path)) is not None


def test_s16_a_hidden_layer_alone_makes_the_count_differ(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _page(doc, _sections(b"/A BMC 10 50 m 200 50 l S EMC\n"))
    assert _attribution(_reopen(doc, tmp_path)) == "count"


# ------------------------------------------------------------------------------ healthy pages
def _layers_on(doc: Any) -> None:
    _page(doc, _sections(b"/A BMC 10 50 m 200 50 l S EMC\n"), hidden=False)


def _forms(doc: Any) -> None:
    """Forms with a ``/Matrix``, nested, invoked under ``cm`` with a rotation and ``q``/``Q``."""
    inner = _stream(
        doc,
        b"0 0 m 5 0 l 5 5 l S 1 1 2 2 re f",
        "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]/Matrix[2 0 0 2 7 3]>>",
    )
    outer = _stream(
        doc,
        b"q 0.8 0.6 -0.6 0.8 30 10 cm /In Do Q 3 3 m 4 9 l S /In Do",
        "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]/Matrix[1 0 0 1 11 13]"
        f"/Resources<</XObject<</In {inner} 0 R>>>>>>",
    )
    _page(
        doc,
        b"q 1 0 0 1 40 40 cm /Out Do Q q 0 1 -1 0 250 20 cm /Out Do Q 9 9 m 90 9 l S",
        f"/XObject<</Out {outer} 0 R>>",
    )


def _gstate(doc: Any) -> None:
    """An ordinary ExtGState (alpha, width, dash, blend), every operator of the closed list that
    a drawing program writes, marked content with booleans, text and clipping."""
    state = _object(doc, "<</Type/ExtGState/ca 0.5/CA 0.5/LW 2/D[[3 1] 0]/BM/Normal/SMask/None>>")
    _page(
        doc,
        b"/GS0 gs /Span <</MCID 0/Hidden false/Note null>> BDC q 2 J 1 j 4 M 0.5 w [2 2] 0 d "
        b"/RelativeColorimetric ri 1 i 1 0 0 RG 0 g /DeviceRGB CS 0 0 1 SC 0 0 0 0 K "
        b"10 10 m 20 20 30 10 40 20 c 50 30 60 40 v 70 50 80 60 y h B "
        b"0 0 300 200 re W n 5 5 10 10 re b* 20 20 m 30 30 l s 40 40 m 50 45 l 60 40 l f* "
        b"70 70 m 80 80 l f 70 70 m 80 80 l S Q EMC /P MP /P /On DP "
        b"BT /F1 8 Tf 1 Tc 2 Tw 90 Tz 9 TL 0 Tr 0 Ts 10 180 Td 0 -9 TD 1 0 0 1 10 170 Tm T* "
        b"(a\\(b\\)) Tj [<0041> -20 (c)] TJ (d) ' 1 2 (e) \" ET",
        f"/ExtGState<</GS0 {state} 0 R>>/Font<</F1 {_HELVETICA}>>",
    )


def _text_annotation(doc: Any) -> None:
    page = _page(doc, _sections(b""), hidden=False)
    page.add_freetext_annot((100, 20, 200, 60), "checked")
    widget = pymupdf.Widget()
    widget.field_type, widget.field_name = pymupdf.PDF_WIDGET_TYPE_TEXT, "field"
    widget.rect, widget.field_value = pymupdf.Rect(10, 10, 90, 30), "value"
    page.add_widget(widget)


_PLAIN: Final = b"/A BMC 30 40 m 100 90 l S EMC 50 60 20 10 re f"


def _crop(doc: Any) -> None:
    page = _page(doc, _PLAIN)
    doc.xref_set_key(page.xref, "MediaBox", "[-50 -30 400 300]")
    doc.xref_set_key(page.xref, "CropBox", "[10 20 250 180]")


def _rotation(doc: Any) -> None:
    for turn in (90, 180, 270):
        page = _page(doc, _PLAIN)
        doc.xref_set_key(page.xref, "CropBox", "[10 20 250 180]")
        doc.xref_set_key(page.xref, "Rotate", str(turn))


def _user_unit(doc: Any) -> None:
    page = _page(doc, _PLAIN)
    doc.xref_set_key(page.xref, "UserUnit", "2.5")
    doc.xref_set_key(page.xref, "CropBox", "[10 20 250 180]")


def _escaped_slash(doc: Any) -> None:
    form = _stream(doc, b"0 0 m 3 3 l S", _FORM)
    spaced = _stream(doc, b"0 0 m 4 4 l S", _FORM)
    _page(doc, b"/A#2FB Do /Fm#20x Do", f"/XObject<</A#2FB {form} 0 R/Fm#20x {spaced} 0 R>>")


def _absent_name(doc: Any) -> None:
    _page(doc, b"/Nothing Do /NoState gs " + _PLAIN, "/XObject<<>>")


_HEALTHY: Final[dict[str, Callable[[Any], None]]] = {
    "layers_on": _layers_on,
    "forms": _forms,
    "gstate": _gstate,
    "text_annotation": _text_annotation,
    "crop": _crop,
    "rotation": _rotation,
    "user_unit": _user_unit,
    "escaped_slash": _escaped_slash,
    "absent_name": _absent_name,
}


@pytest.mark.parametrize("way", sorted(_HEALTHY))
def test_s16_healthy_pages_stay_exact(tmp_path: Path, way: str) -> None:
    doc = pymupdf.open()
    _HEALTHY[way](doc)
    path = _reopen(doc, tmp_path)
    pages = list(range(1, pymupdf.open(path).page_count + 1))
    frame = extract(path, pages)
    metas = [json.loads(p.data) for p in frame.parts if p.kind == "page_json"]
    assert [m["attribution"] for m in metas] == ["exact"] * len(pages), metas[0]["stats"]
    assert all(m["stats"]["unattributed"] is None for m in metas)
    assert all(m["stats"]["primitives"] > 0 for m in metas)


def test_s16_healthy_membership_is_the_section_that_drew_the_path(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _layers_on(doc)
    assert _memberships(_reopen(doc, tmp_path)) == [("", "A"), ("", "OC"), ("", "B")]


# ------------------------------------------------------------------------------ the vocabulary
def _type3_font(doc: Any, subtype: str) -> int:
    glyph = _stream(doc, b"10 0 0 0 10 10 d1 0 0 m 10 10 l S")
    return _object(
        doc,
        f"<</Type/Font{subtype}/FontBBox[0 0 10 10]/FontMatrix[0.1 0 0 0.1 0 0]"
        f"/CharProcs<</a {glyph} 0 R>>/Encoding<</Type/Encoding/Differences[97/a]>>"
        "/FirstChar 97/LastChar 97/Widths[10]>>",
    )


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"BX /x unknown EX ", "vocabulary"),
        (b"d0 ", "vocabulary"),
        (b"1e3 w ", "vocabulary"),
        (b") ", "vocabulary"),
        (b"} ", "vocabulary"),
        (b"/A /B gs ", "vocabulary"),
        (b"BI /W 1 /H 1 /BPC 8 /CS /G ID x EI ", "inline_image"),
        (b"/Pattern cs /None scn ", "pattern"),
        (b"/#ff gs ", "name"),
        (b"/A#00 Do ", "name"),
    ],
    ids=[
        "compatibility", "glyph_only", "exponent", "paren", "brace", "two_names", "inline",
        "pattern", "not_utf8", "nul",
    ],
)  # fmt: skip
def test_s16_an_unknown_operator_is_unavailable(
    tmp_path: Path, content: bytes, reason: str
) -> None:
    doc = pymupdf.open()
    _page(doc, content + _PLAIN)
    path = _reopen(doc, tmp_path)
    assert _attribution(path) == reason
    assert _meta(path)["attribution"] == "unavailable"


@pytest.mark.parametrize("subtype", ["", "/Subtype/Guess", "indirect"])
def test_s16_a_font_mupdf_would_draw_as_type3_is_unavailable(tmp_path: Path, subtype: str) -> None:
    """MuPDF draws as Type 3 a font with ``/CharProcs`` whose kind it does not know, and one
    whose ``/Subtype`` is an object of its own; the scan measures neither."""
    doc = pymupdf.open()
    if subtype == "indirect":
        subtype = f"/Subtype {_object(doc, '/Type3')} 0 R"
    font = _type3_font(doc, subtype)
    _page(doc, _sections(b"BT /F1 12 Tf 20 20 Td (a) Tj ET\n"), f"/Font<</F1 {font} 0 R>>")
    path = _reopen(doc, tmp_path)
    scan, paths, page = _counts(path)
    assert scan.paints == len(paths), "MuPDF draws the glyph"
    assert content_ops.attribution(page, scan, paths) == "type3"


def test_s16_a_name_longer_than_mupdf_keeps_is_not_looked_up(tmp_path: Path) -> None:
    """MuPDF cuts a name at 255 bytes: ``/AAA...`` of 256 draws the form of 255."""
    doc = pymupdf.open()
    short = _stream(doc, b"20 20 m 120 20 l S", _FORM)
    long = _stream(doc, b"1 1 m 2 2 l n", _FORM)
    resources = f"/XObject<</{'A' * 255} {short} 0 R/{'A' * 256} {long} 0 R>>"
    _page(doc, _sections(b"/" + b"A" * 256 + b" Do\n"), resources)
    assert _attribution(_reopen(doc, tmp_path)) == "name"


def test_s16_an_xobject_whose_kind_cannot_be_read_is_unavailable(tmp_path: Path) -> None:
    doc = pymupdf.open()
    kind = _object(doc, "/Form")
    form = _stream(
        doc, b"20 20 m 120 20 l S", f"<</Type/XObject/Subtype {kind} 0 R/BBox[0 0 300 200]>>"
    )
    _page(doc, _sections(b"/Fm Do\n"), f"/XObject<</Fm {form} 0 R>>")
    assert _attribution(_reopen(doc, tmp_path)) is not None


@pytest.mark.parametrize("kind", ["mask", "glyph"])
def test_s16_a_name_in_a_shared_stream_without_resources_is_unavailable(
    tmp_path: Path, kind: str
) -> None:
    """A soft mask or glyph procedure with no ``/Resources`` reads its names from whoever uses
    it, and is measured once: used first where ``/N`` is harmless, it would be remembered as
    painting nothing where ``/N`` paints."""
    doc = pymupdf.open()
    paint = _stream(doc, b"10 100 m 200 100 l S", _FORM)
    quiet = _stream(doc, b"", _FORM)
    if kind == "mask":
        mask = _stream(
            doc,
            b"/N Do",
            "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]/Group<</S/Transparency>>>>",
        )
        state = _object(doc, f"<</Type/ExtGState/SMask<</Type/Mask/S/Luminosity/G {mask} 0 R>>>>")
        use, resources = b"q /GS gs 0 0 0 0 re f Q", f"/ExtGState<</GS {state} 0 R>>"
    else:
        glyph = _stream(doc, b"10 0 0 0 10 10 d1 /N Do")
        font = _object(
            doc,
            "<</Type/Font/Subtype/Type3/FontBBox[0 0 10 10]/FontMatrix[0.1 0 0 0.1 0 0]"
            f"/CharProcs<</a {glyph} 0 R>>/Encoding<</Type/Encoding/Differences[97/a]>>"
            "/FirstChar 97/LastChar 97/Widths[10]>>",
        )
        use, resources = b"BT /F1 1 Tf (a) Tj ET", f"/Font<</F1 {font} 0 R>>"
    first = _stream(
        doc,
        use,
        "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]"
        f"/Resources<<{resources}/XObject<</N {quiet} 0 R>>>>>>",
    )
    body = b"/First Do " + _HIDDEN + use
    _page(doc, body, f"{resources}/XObject<</First {first} 0 R/N {paint} 0 R>>")
    path = _reopen(doc, tmp_path)
    assert _attribution(path) == "name"
    assert _meta(path)["attribution"] == "unavailable"


def test_s16_the_witness_alone_catches_a_shift(tmp_path: Path) -> None:
    """With the vocabulary's judgement thrown away, equal counts still do not make it exact."""
    doc = pymupdf.open()
    _tiling(doc)
    scan, paths, page = _counts(_reopen(doc, tmp_path))
    assert scan.unattributed == "pattern" and scan.paints == len(paths)
    scan.unattributed = None
    assert content_ops.attribution(page, scan, paths) == "witness"


@pytest.mark.parametrize(
    ("kind", "start"),
    [("f", (10.0, 100.0)), ("s", (10.2, 100.0)), ("s", (float("nan"), 100.0))],
    ids=["kind", "start", "no_start"],
)
def test_s16_a_path_of_another_kind_or_start_is_not_the_scans(
    tmp_path: Path, kind: str, start: tuple[float, float]
) -> None:
    doc = pymupdf.open()
    _page(doc, b"10 100 m 200 100 l S", hidden=False)
    scan, paths, page = _counts(_reopen(doc, tmp_path))
    assert content_ops.attribution(page, scan, paths) is None
    scan.kinds[0], scan.starts[0] = kind, start
    assert content_ops.attribution(page, scan, paths) == "witness"


def test_s16_the_annotation_probe_is_silent_on_stderr(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    doc = pymupdf.open()
    page = _page(doc, _PLAIN)
    for y in (20, 60, 100):
        page.add_ink_annot([[(20, y), (120, y)]])
    path = _reopen(doc, tmp_path)
    assert content_ops.annotations_paint(pymupdf.open(path)[0]) is True
    program = (
        "from services.ele_parse import child, sandbox\n"
        "sandbox.apply_limits(sandbox.Limits(1024, 30))\n"
        f"child.handle({{'op': 'extract', 'path': {str(path)!r}, 'page': 1}})\n"
        "import os; os.write(1, b'done')\n"
    )
    result = sandbox.run(
        {},
        timeout_s=30,
        limits=sandbox.Limits(1024, 30),
        answer_bytes=100,
        argv=[sys.executable, "-c", program],
    )
    assert result.stdout == b"done"
    assert capfd.readouterr().err == ""


def test_s16_the_probe_stops_at_the_first_path_and_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = pymupdf.open()
    appearance = _stream(doc, b"0 0 m 5 5 l S " * 200_000, _FORM)
    page = _page(doc, _PLAIN)
    doc.xref_set_key(
        page.xref,
        "Annots",
        f"[<</Type/Annot/Subtype/Square/Rect[0 0 300 200]/AP<</N {appearance} 0 R>>>>]",
    )
    loaded = pymupdf.open(_reopen(doc, tmp_path))[0]
    started = time.monotonic()
    assert content_ops.annotations_paint(loaded) is True
    assert time.monotonic() - started < 2.0

    def broken() -> Any:
        raise RuntimeError("the probe failed")

    monkeypatch.setattr(content_ops, "_paint_probe", broken)
    assert content_ops.annotations_paint(loaded) is True


def test_s16_the_reason_is_one_of_the_fixed_list(tmp_path: Path) -> None:
    fixed = {
        "vocabulary", "pattern", "name", "gs_font", "inline_image", "type3", "soft_mask",
        "annotation", "groups", "count", "witness",
    }  # fmt: skip
    assert fixed == content_ops.UNATTRIBUTED_REASONS
    for number, (build, _reason) in enumerate(_SHIFTED.values()):
        doc = pymupdf.open()
        build(doc)
        meta = _meta(_reopen(doc, tmp_path, f"{number}.pdf"))
        assert meta["stats"]["unattributed"] in content_ops.UNATTRIBUTED_REASONS


def test_s16_the_child_imports_no_pymupdf_before_its_limits() -> None:
    program = (
        "import sys; from services.ele_parse import child, content_ops, page_runner\n"
        "print(int('pymupdf' in sys.modules))\n"
    )
    result = sandbox.run(
        {},
        timeout_s=30,
        limits=sandbox.Limits(1024, 30),
        answer_bytes=100,
        argv=[sys.executable, "-c", program],
    )
    assert result.stdout.strip() == b"0"


# ------------------------------------------------------------------------------ 3.7: the budgets
@pytest.mark.parametrize(
    ("show", "counted"),
    [
        (b"(abc) Tj", 3),
        (b"(a\\(b\\)c) Tj", 5),
        (b"(\\101\\7\\\\) Tj", 3),
        (b"(a(b)c) Tj", 5),
        (b"<41 42\n43> Tj", 3),
        (b"<414> Tj", 2),
        (b"[(ab) -20 <4344>] TJ", 4),
        (b"() Tj", 0),
    ],
)
def test_r25_the_text_unit_is_the_bytes_the_strings_hold(show: bytes, counted: int) -> None:
    doc = pymupdf.open()
    _page(doc, b"BT /F1 6 Tf " + show + b" ET", f"/Font<</F1 {_HELVETICA}>>")
    reopened = pymupdf.open("pdf", doc.tobytes())
    scan = content_ops.scan_page(reopened, reopened[0], content_ops.ScanBudget())
    assert scan.text_bytes == counted


def _dense_type3(doc: Any, characters: int) -> None:
    """A font of 26 glyphs, one of 40 elements and the others of 11 (about 12 on average), as a
    CAD program's stroke font is; the text shows mostly the small ones."""
    procs = []
    names = [chr(ord("a") + i) for i in range(26)]
    for index, name in enumerate(names):
        steps = 40 if index == 25 else 11
        body = b"10 0 0 0 10 10 d1 0 0 m " + b" ".join(
            b"%d %d l" % (i % 9, (i * 3) % 9 + 1) for i in range(steps)
        )
        procs.append(f"/{name} {_stream(doc, body + b' S')} 0 R")
    font = _object(
        doc,
        "<</Type/Font/Subtype/Type3/FontBBox[0 0 10 10]/FontMatrix[0.1 0 0 0.1 0 0]"
        f"/CharProcs<<{''.join(procs)}>>/Encoding<</Type/Encoding/Differences[97/"
        f"{'/'.join(names)}]>>/FirstChar 97/LastChar 122/Widths[{'10 ' * 26}]>>",
    )
    rows = [
        b"1 0 0 1 %d %d Tm (abcdef) Tj" % (10 + (i % 8) * 36, 10 + (i // 8) % 180)
        for i in range(characters // 6)
    ]
    _page(doc, b"BT /F1 3 Tf " + b" ".join(rows) + b" ET", f"/Font<</F1 {font} 0 R>>")


def test_r23_a_dense_type3_page_is_read(tmp_path: Path) -> None:
    """13,002 characters: 520,080 by the estimate (past the 500,000 it used to be added to),
    about 140,000 drawn."""
    doc = pymupdf.open()
    _dense_type3(doc, 13_002)
    path = _reopen(doc, tmp_path)
    reopened = pymupdf.open(path)
    scan = content_ops.scan_page(reopened, reopened[0], content_ops.ScanBudget())
    drawn = sum(len(p["items"]) for p in reopened[0].get_cdrawings())
    assert scan.exhausted is None and scan.elements == 0
    assert 500_000 < scan.glyph_elements < 2_000_000 and drawn <= scan.glyph_elements
    meta = _meta(path)
    assert "failed" not in meta and meta["stats"]["primitives"] >= drawn
    assert meta["stats"]["unattributed"] == "type3"


def test_r23_the_glyph_estimate_has_a_hard_bound_of_its_own(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _dense_type3(doc, 600)
    reopened = pymupdf.open(_reopen(doc, tmp_path))
    for bound, exhausted in ((24_000, None), (23_999, "glyph_elements")):
        budget = content_ops.ScanBudget(max_glyph_elements=bound)
        scan = content_ops.scan_page(reopened, reopened[0], budget)
        assert scan.exhausted == exhausted
