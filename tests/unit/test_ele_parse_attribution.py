"""INC-2 ``PR-B2``: membership is ``exact`` only when nothing drawn is unaccounted for
(``INC2-AC-3``; S-16; design section 3.6).

Membership comes from MuPDF's own interpreter (``membership.py``). Here: one fixed page for every
way a wrong ``exact`` was found, healthy pages that must stay ``exact``, and the bounds of the
pre-scan. The generated differential is ``test_ele_parse_membership_diff``.

Synthetic PDFs only, generated in ``tmp_path``.
"""

from __future__ import annotations

import json
import re
import struct
import sys
import time
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import content_ops, frames, membership, page_runner, primitives, sandbox

from tests.unit.support_ele_parse import add_object as _object
from tests.unit.support_ele_parse import add_stream as _stream
from tests.unit.support_ele_parse import extract

_FORM: Final = "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]>>"
_HELVETICA: Final = "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
# a path in a layer that is off: the scan counts it, MuPDF does not draw it
_HIDDEN: Final = b"/OC /Off BDC 10 100 m 200 100 l S EMC\n"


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
# A route page: something that draws, then a path in a layer that is off (the same first point),
# then a path of section B. Each was once, or could be, a wrong ``exact``.
_DRAWN: Final = b"10 100 m 120 30 l S"
_B: Final = b"/B BMC 10 150 m 200 150 l S EMC"
_PATTERN: Final = (
    "<</Type/Pattern/PatternType 1/PaintType 1/TilingType 1/BBox[0 0 300 200]"
    "/XStep 300/YStep 200/Resources<<>>>>"
)


def _sections(intruder: bytes) -> bytes:
    """Two tagged sections around a hidden path."""
    return intruder + _HIDDEN + b"/B BMC 10 150 m 200 150 l S EMC"


def _form(doc: Any, content: bytes, resources: str | None = None, extra: str = "") -> int:
    own = "" if resources is None else f"/Resources<<{resources}>>"
    return _stream(doc, content, f"<</Type/XObject/Subtype/Form/BBox[0 0 300 200]{extra}{own}>>")


def _route(doc: Any, intruder: bytes, resources: str = "", *, compensator: bytes = _HIDDEN) -> Any:
    body = b"/A BMC " + intruder + b" EMC\n" + compensator + b"\n" + _B
    return _page(doc, body, resources)


def _glyph_font(
    doc: Any, subtype: str = "/Subtype/Type3", glyph: bytes = _DRAWN, extra: str = "",
    glyph_resources: str = "",
) -> int:  # fmt: skip
    proc = _stream(doc, b"300 0 0 0 300 200 d1 " + glyph, f"<<{glyph_resources}>>")
    return _object(
        doc,
        f"<</Type/Font{subtype}/FontBBox[0 0 300 200]/FontMatrix[1 0 0 1 0 0]"
        f"/CharProcs<</a {proc} 0 R>>/Encoding<</Type/Encoding/Differences[97/a]>>"
        f"/FirstChar 97/LastChar 97/Widths[1]{extra}>>",
    )


_SHOW_A: Final = b"BT /F1 1 Tf (a) Tj ET"


def _mask_state(doc: Any) -> int:
    mask = _form(doc, _DRAWN, "", "/Group<</S/Transparency/CS/DeviceGray>>")
    return _object(doc, f"<</Type/ExtGState/SMask<</S/Luminosity/G {mask} 0 R>>>>")


def _tiling(doc: Any) -> None:
    cell = _stream(doc, _DRAWN, _PATTERN)
    _route(doc, b"/Pattern cs /P1 scn 0 0 300 200 re f", f"/Pattern<</P1 {cell} 0 R>>")


def _annotate(doc: Any, page: Any, annotation: str) -> None:
    doc.xref_set_key(page.xref, "Annots", f"[{annotation}]")


def _ink(doc: Any) -> None:
    page = _route(doc, b"")
    ink = "<</Type/Annot/Subtype/Ink/Rect[0 0 300 200]/C[0 0 0]/InkList[[10 100 120 30]]>>"
    _annotate(doc, page, f"{_object(doc, ink)} 0 R")


def _square(doc: Any) -> str:
    appearance = _form(doc, _DRAWN)
    return f"<</Type/Annot/Subtype/Square/Rect[0 0 300 200]/AP<</N {appearance} 0 R>>>>"


def _direct_annotation(doc: Any) -> None:
    _annotate(doc, _route(doc, b""), _square(doc))


def _same_geometry(doc: Any) -> None:
    square = f"{_object(doc, _square(doc))} 0 R"
    _annotate(doc, _route(doc, b""), square)


def _bad_name(doc: Any) -> None:
    _route(doc, b"/A#e9 Do", f"/XObject<</A#e9 {_form(doc, _DRAWN)} 0 R>>")


def _gs_type3(doc: Any) -> None:
    state = _object(doc, f"<</Type/ExtGState/Font[{_glyph_font(doc)} 0 R 1]>>")
    _route(doc, b"/GS0 gs BT (a) Tj ET", f"/ExtGState<</GS0 {state} 0 R>>")


def _nested(doc: Any, content: bytes, resources: str) -> None:
    """``content`` in a form with empty ``/Resources``: its names are the page's."""
    outer = _form(doc, content, "")
    _route(doc, b"/Out Do", f"/XObject<</Out {outer} 0 R/In {_form(doc, _DRAWN)} 0 R>>{resources}")


def _nested_do(doc: Any) -> None:
    _nested(doc, b"/In Do", "")


def _nested_tf(doc: Any) -> None:
    _nested(doc, _SHOW_A, f"/Font<</F1 {_glyph_font(doc)} 0 R>>")


def _nested_gs_font(doc: Any) -> None:
    state = _object(doc, f"<</Type/ExtGState/Font[{_glyph_font(doc)} 0 R 1]>>")
    _nested(doc, b"/GS0 gs BT (a) Tj ET", f"/ExtGState<</GS0 {state} 0 R>>")


def _nested_gs_smask(doc: Any) -> None:
    resources = f"/ExtGState<</GS0 {_mask_state(doc)} 0 R>>"
    _nested(doc, b"/GS0 gs 0 0 9 9 re f", resources)


def _pattern_by(operator: bytes) -> Callable[[Any], None]:
    def build(doc: Any) -> None:
        cell = _stream(doc, _DRAWN, _PATTERN)
        content = b"/Pattern cs /P1 " + operator + b" 20 20 50 50 re f"
        _route(doc, content, f"/Pattern<</P1 {cell} 0 R>>")

    return build


_LONG: Final = "A" * 100
_ESCAPED: Final = ("#41" * 100).encode()


def _escaped_long_do(doc: Any) -> None:
    form = _form(doc, _DRAWN)
    _route(doc, b"/" + _ESCAPED + b" Do", f"/XObject<</{_LONG} {form} 0 R>>")


def _escaped_long_tf(doc: Any) -> None:
    content = b"BT /" + _ESCAPED + b" 1 Tf (a) Tj ET"
    _route(doc, content, f"/Font<</{_LONG} {_glyph_font(doc)} 0 R>>")


def _charprocs(subtype: str) -> Callable[[Any], None]:
    def build(doc: Any) -> None:
        _route(doc, _SHOW_A, f"/Font<</F1 {_glyph_font(doc, subtype)} 0 R>>")

    return build


def _glyph_resources(doc: Any) -> None:
    """The glyph's own dictionary names an empty form; MuPDF takes the font's, which draws."""
    quiet, loud = _form(doc, b""), _form(doc, _DRAWN)
    font = _glyph_font(
        doc,
        glyph=b"/X Do",
        extra=f"/Resources<</XObject<</X {loud} 0 R>>>>",
        glyph_resources=f"/Resources<</XObject<</X {quiet} 0 R>>>>",
    )
    _route(doc, _SHOW_A, f"/Font<</F1 {font} 0 R>>")


def _inherit(doc: Any, page: Any, levels: int, *, direct: bool = False) -> None:
    """Move the page's resources ``levels`` nodes up the page tree (``direct``: into a
    ``/Parent`` written in the page itself)."""
    resources = doc.xref_get_key(page.xref, "Resources")[1]
    doc.xref_set_key(page.xref, "Resources", "null")
    top = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
    if direct:
        doc.xref_set_key(page.xref, "Parent", f"<</Type/Pages/Resources{resources}>>")
        return
    below = page.xref
    for _level in range(levels):
        node = _object(doc, "<</Type/Pages/Count 1>>")
        doc.xref_set_key(below, "Parent", f"{node} 0 R")
        doc.xref_set_key(node, "Kids", f"[{below} 0 R]")
        below = node
    doc.xref_set_key(below, "Parent", f"{top} 0 R")
    doc.xref_set_key(top, "Kids", f"[{below} 0 R]")
    doc.xref_set_key(below, "Resources", resources)


def _inherited(levels: int, *, mask: bool = False, direct: bool = False) -> Callable[[Any], None]:
    def build(doc: Any) -> None:
        if mask:
            state, content = _mask_state(doc), b"/GS0 gs 0 0 9 9 re f"
        else:
            font = _glyph_font(doc)
            state = _object(doc, f"<</Type/ExtGState/Font[{font} 0 R 1]>>")
            content = b"/GS0 gs BT (a) Tj ET"
        page = _route(doc, content, f"/ExtGState<</GS0 {state} 0 R>>")
        _inherit(doc, page, levels, direct=direct)

    return build


def _type3_selected_then_restored(doc: Any) -> None:
    font = _glyph_font(doc)
    _route(doc, b"q BT /F1 1 Tf ET Q " + _DRAWN, f"/Font<</F1 {font} 0 R>>")


def _compensated(extra: str) -> Callable[[Any], None]:
    """An annotation draws; a form that MuPDF does not draw stands where the hidden path did."""

    def build(doc: Any, *, intruder: bool = True) -> None:
        form = _form(doc, b"10 100 m 200 100 l S", None, extra.format(off=_off_layer(doc)))
        page = _route(
            doc, b"10 50 m 90 50 l S", f"/XObject<</Fm {form} 0 R>>", compensator=b"/Fm Do"
        )
        if intruder:
            _annotate(doc, page, _square(doc))

    return build


def _off_layer(doc: Any) -> str:
    return f"{doc.add_ocg('off form', on=False)} 0 R"


def _path_open_at_do(doc: Any) -> None:
    form = _form(doc, b"S")
    _route(doc, b"10 100 m 120 30 l /Fm Do", f"/XObject<</Fm {form} 0 R>>", compensator=b"")


def _fill_and_stroke_in_two_tags(doc: Any) -> None:
    path = b"10 10 m 50 50 l 50 10 l "
    body = b"/X BMC " + path + b"f EMC /Y BMC " + path + b"S EMC"
    _route(doc, body, compensator=b"")


_form_oc_off: Final = _compensated("/OC {off}")
_subtype2: Final = _compensated("/Subtype2/PS")
_ROUTES: Final[dict[str, tuple[Callable[[Any], None], str]]] = {
    # acceptance.md, item 7
    "tiling": (_tiling, "pattern"),
    "ink": (_ink, "hidden"),
    "direct_annotation": (_direct_annotation, "hidden"),
    "bad_name": (_bad_name, "hidden"),
    # the first design
    "same_geometry": (_same_geometry, "hidden"),
    "gs_type3": (_gs_type3, "type3"),
    # QA-B2-1, QA-B2-2
    "nested_do": (_nested_do, "hidden"),
    "nested_tf": (_nested_tf, "type3"),
    "nested_gs_font": (_nested_gs_font, "type3"),
    "nested_gs_smask": (_nested_gs_smask, "soft_mask"),
    "pattern_by_sc": (_pattern_by(b"sc"), "pattern"),
    "pattern_by_scn": (_pattern_by(b"scn"), "pattern"),
    # review.md #1
    "escaped_long_do": (_escaped_long_do, "hidden"),
    "escaped_long_tf": (_escaped_long_tf, "type3"),
    "cidfont0_charprocs": (_charprocs("/Subtype/CIDFontType0"), "type3"),
    "cidfont2_charprocs": (_charprocs("/Subtype/CIDFontType2"), "type3"),
    "glyph_resources": (_glyph_resources, "type3"),
    "direct_parent": (_inherited(0, direct=True), "type3"),
    "inherited_70_levels": (_inherited(70), "type3"),
    # S-22
    "inherited_64_gs_font": (_inherited(64), "type3"),
    "inherited_71_smask": (_inherited(71, mask=True), "soft_mask"),
    "form_oc_off": (_form_oc_off, "annotation"),
    "subtype2": (_subtype2, "annotation"),
    # this review
    "type3_selected_then_restored": (_type3_selected_then_restored, "type3"),
    "path_open_at_do": (_path_open_at_do, "form"),
    "fill_and_stroke_in_two_tags": (_fill_and_stroke_in_two_tags, "merged"),
}


@pytest.mark.parametrize("way", sorted(_ROUTES))
def test_s16_a_known_route_is_never_a_wrong_exact(tmp_path: Path, way: str) -> None:
    build, reason = _ROUTES[way]
    doc = pymupdf.open()
    build(doc)
    path = _reopen(doc, tmp_path)
    meta = _meta(path)
    assert meta["attribution"] == "unavailable"
    assert meta["stats"]["unattributed"] == reason
    assert meta["xobjects"] == [] and set(_memberships(path)) == {("", "")}


@pytest.mark.parametrize("build", [_form_oc_off, _subtype2], ids=["form_oc_off", "subtype2"])
def test_s16_a_form_mupdf_does_not_draw_is_exact_on_its_own(
    tmp_path: Path, build: Callable[..., None]
) -> None:
    doc = pymupdf.open()
    build(doc, intruder=False)
    path = _reopen(doc, tmp_path)
    assert _meta(path)["attribution"] == "exact"
    assert _memberships(path) == [("", "A"), ("", "B")]


def test_s16_a_path_drawn_under_a_layer_that_is_off_is_hidden(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _route(doc, b"10 50 m 200 50 l S")
    assert _meta(_reopen(doc, tmp_path))["stats"]["unattributed"] == "hidden"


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
    """An ordinary ExtGState (alpha, width, dash, blend), every operator that a drawing program
    writes, marked content with booleans, text and clipping."""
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


def _inline_image(doc: Any) -> None:
    _page(doc, b"BI /W 1 /H 1 /BPC 8 /CS /G ID x EI " + _PLAIN)


def _device_n_nine(doc: Any) -> None:
    names = "".join(f"/c{i}" for i in range(9))
    tint = _stream(
        doc,
        b"{ " + b"pop " * 9 + b"0 }",
        f"<</FunctionType 4/Domain[{'0 1 ' * 9}]/Range[0 1]>>",
    )
    _page(
        doc,
        b"/CS cs " + b"0 " * 9 + b"scn /CS CS " + b"1 " * 9 + b"SCN " + _PLAIN,
        f"/ColorSpace<</CS[/DeviceN[{names}]/DeviceGray {tint} 0 R]>>",
    )


def _zero_size(doc: Any) -> None:
    _page(doc, b"10 10 0 0 re f 20 20 m 20 20 l S 30 30 0 0 re S " + _PLAIN)


def _paint_without_path(doc: Any) -> None:
    _page(doc, b"S 1 1 m S h f 2 2 l B m S " + _PLAIN)


def _form_in_a_hidden_layer(doc: Any) -> None:
    form = _stream(
        doc,
        b"0 0 m 9 9 l S",
        f"<</Type/XObject/Subtype/Form/BBox[0 0 300 200]/OC {doc.add_ocg('f', on=False)} 0 R>>",
    )
    _page(doc, b"/Fm Do " + _PLAIN, f"/XObject<</Fm {form} 0 R>>")


def _fill_then_stroke(doc: Any) -> None:
    _page(doc, b"10 10 5 5 re f 10 10 5 5 re S q Q 20 20 5 5 re f q Q 20 20 5 5 re h S")


def _shadowed_name(doc: Any) -> None:
    """``/N`` of a form without ``/Resources``: its invoker's and not the page's, to MuPDF when
    it draws and to the tracer alike."""
    own = _form(doc, b"10 10 m 20 20 l S")
    other = _form(doc, b"70 70 m 80 80 l S")
    inner = _form(doc, b"/N Do")
    outer = _form(doc, b"/In Do", f"/XObject<</N {own} 0 R/In {inner} 0 R>>")
    _page(doc, b"/Out Do", f"/XObject<</Out {outer} 0 R/N {other} 0 R>>")


def _indirect_subtype(doc: Any) -> None:
    kind = _object(doc, "/Form")
    form = _stream(
        doc, b"20 20 m 120 20 l S", f"<</Type/XObject/Subtype {kind} 0 R/BBox[0 0 300 200]>>"
    )
    _page(doc, b"/Fm Do", f"/XObject<</Fm {form} 0 R>>")


def _surplus_emc(doc: Any) -> None:
    """``EMC`` with nothing open closes nothing: no error, and no section is lost."""
    _page(doc, b"EMC " + _PLAIN + b" EMC EMC")


def _nothing_read_is_an_error(doc: Any) -> None:
    """A compatibility section and a property list that is not there: MuPDF counts no error."""
    _page(doc, b"BX /x unknown EX /T /Missing BDC " + _PLAIN + b" EMC /T /Missing DP")


_HEALTHY: Final[dict[str, Callable[[Any], None]]] = {
    "layers_on": _layers_on,
    "forms": _forms,
    "gstate": _gstate,
    "text_annotation": _text_annotation,
    "crop": _crop,
    "rotation": _rotation,
    "user_unit": _user_unit,
    "escaped_slash": _escaped_slash,
    "surplus_emc": _surplus_emc,
    "nothing_read_is_an_error": _nothing_read_is_an_error,
    "shadowed_name": _shadowed_name,
    "indirect_subtype": _indirect_subtype,
    "inline_image": _inline_image,
    "device_n_nine": _device_n_nine,
    "zero_size": _zero_size,
    "paint_without_path": _paint_without_path,
    "form_in_a_hidden_layer": _form_in_a_hidden_layer,
    "fill_then_stroke": _fill_then_stroke,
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


# ------------------------------------------------------------------------------ the guards
def _traced(path: Path, change: Callable[[list[dict[str, Any]]], None] | None = None) -> Any:
    page = pymupdf.open(path)[0]
    paths = [p for p in page.get_cdrawings(extended=True) if p["type"] in ("f", "s", "fs")]
    if change is not None:
        change(paths)
    return membership.trace(page, paths, 1_000_000)


def test_s16_the_witness_alone_catches_a_shift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the refusals switched off, equal counts still do not make it exact."""
    monkeypatch.setattr(membership, "REFUSED_AT_SELECTION", frozenset())
    doc = pymupdf.open()
    cell = _stream(doc, _DRAWN, _PATTERN)
    # one paint recorded, one path returned: the cell's, which starts elsewhere
    _page(
        doc,
        b"/Pattern CS /P1 SCN 10 10 m 200 10 l S",
        f"/Pattern<</P1 {cell} 0 R>>",
        hidden=False,
    )
    assert _traced(_reopen(doc, tmp_path)).reason == "witness"


def _as_fill(paths: list[dict[str, Any]]) -> None:
    paths[0]["type"] = "f"


def _moved(x: float) -> Callable[[list[dict[str, Any]]], None]:
    def change(paths: list[dict[str, Any]]) -> None:
        tag, start, end = paths[0]["items"][0]
        paths[0]["items"][0] = (tag, (x, start[1]), end)

    return change


@pytest.mark.parametrize(
    ("change", "reason"),
    [(_as_fill, "count"), (_moved(10.2), "witness"), (_moved(float("nan")), "witness")],
    ids=["kind", "start", "no_start"],
)
def test_s16_a_path_of_another_kind_or_start_is_not_the_traced_one(
    tmp_path: Path, change: Callable[[list[dict[str, Any]]], None], reason: str
) -> None:
    doc = pymupdf.open()
    _page(doc, b"10 100 m 200 100 l S", hidden=False)
    path = _reopen(doc, tmp_path)
    assert _traced(path).reason is None
    assert _traced(path, change).reason == reason


def test_s16_a_page_with_more_paints_than_the_limit_stops(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _page(doc, b"1 1 m 2 2 l S " * 50, hidden=False)
    page = pymupdf.open(_reopen(doc, tmp_path))[0]
    paths = page.get_cdrawings(extended=True)
    assert membership.trace(page, paths, 10).reason == "count"


def test_s16_the_reason_is_one_of_the_fixed_list(tmp_path: Path) -> None:
    assert {
        "pattern", "type3", "soft_mask", "hidden", "form", "merged", "tag", "groups", "count",
        "witness", "annotation", "interpreter", "damaged",
    } == membership.REASONS  # fmt: skip
    assert {reason for _build, reason in _ROUTES.values()} <= membership.REASONS


@pytest.mark.parametrize("failure", ["ValueError", "MemoryError"])
def test_s16_a_callback_that_fails_is_not_exact(tmp_path: Path, failure: str) -> None:
    """In a real child, inside nested forms: the answer is a page that is ``unavailable`` (and
    stderr stays under its bound, or the child would be ``failed``); running out of memory stays
    a memory verdict."""
    doc = pymupdf.open()
    inner = _form(doc, _DRAWN)
    for _level in range(3):
        inner = _form(doc, b"/In Do", f"/XObject<</In {inner} 0 R>>")
    _page(doc, b"/In Do", f"/XObject<</In {inner} 0 R>>", hidden=False)
    path = _reopen(doc, tmp_path)
    program = (
        "import sys\n"
        "from services.ele_parse import child, membership, sandbox\n"
        "def broken(*_args):\n"
        f"    raise {failure}('x' * 10_000)\n"
        "membership._paint_of = broken\n"
        "sys.exit(child.main(['--memory-mb', '1024', '--cpu-seconds', '30']))\n"
    )
    result = sandbox.run(
        {"op": "extract", "path": str(path), "page": 1},
        timeout_s=30,
        limits=sandbox.Limits(1024, 30),
        answer_bytes=sandbox.PAGE_ANSWER_BYTES,
        argv=[sys.executable, "-c", program],
    )
    if failure == "MemoryError":
        assert result.outcome is sandbox.Outcome.MEMORY
        return
    assert result.outcome is sandbox.Outcome.OK
    frame = frames.decode(result.stdout, op="extract")
    assert json.loads(frame.parts[0].data)["stats"]["unattributed"] == "interpreter"


def test_s16_the_verified_release_is_the_pinned_one() -> None:
    """The five places MuPDF paints a path from (design 3.6) were read in this release. Raising
    the pin means reading them again."""
    requirements = Path(membership.__file__).with_name("requirements.txt").read_text()
    pinned = re.search(r"(?im)^pymupdf==([0-9.]+)", requirements)
    assert pinned is not None and pinned.group(1) == membership.VERIFIED_PYMUPDF


def test_s16_the_annotation_probe_is_silent_on_stderr(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    doc = pymupdf.open()
    page = _page(doc, _PLAIN)
    for y in (20, 60, 100):
        page.add_ink_annot([[(20, y), (120, y)]])
    path = _reopen(doc, tmp_path)
    assert membership.annotations_paint(pymupdf.open(path)[0]) is True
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
    assert membership.annotations_paint(loaded) is True
    assert time.monotonic() - started < 2.0

    def broken() -> Any:
        raise RuntimeError("the probe failed")

    monkeypatch.setattr(membership, "_paint_probe", broken)
    assert membership.annotations_paint(loaded) is True


def test_s16_the_child_imports_no_pymupdf_before_its_limits() -> None:
    program = (
        "import sys; from services.ele_parse import child, content_ops, membership, page_runner\n"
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


# ------------------------------------------------------------------ names from further out
_LINE: Final = b"10 100 m 120 30 l S"


def _mask_over(doc: Any) -> str:
    mask = _form(doc, _LINE)
    return f"/ExtGState<</N<</SMask<</S/Luminosity/G {mask} 0 R>>>>>>"


# how a name is used -> (content of the innermost form, the page's resources that define it)
_USES: Final[dict[str, tuple[bytes, Callable[[Any], str]]]] = {
    "do": (b"/N Do", lambda doc: f"/XObject<</N {_form(doc, _LINE)} 0 R>>"),
    "tf": (b"BT /N 1 Tf (a) Tj ET", lambda doc: f"/Font<</N {_glyph_font(doc)} 0 R>>"),
    "gs": (b"/N gs " + _LINE, lambda doc: "/ExtGState<</N<</ca 0.5>>>>"),
    "gs_smask": (b"/N gs " + _LINE, _mask_over),
    "cs": (b"/N cs 1 sc " + _LINE, lambda doc: "/ColorSpace<</N/DeviceGray>>"),
    "sh": (
        b"/N sh " + _LINE,
        lambda doc: (
            "/Shading<</N<</ShadingType 2/ColorSpace/DeviceGray/Coords[0 0 9 9]"
            "/Function<</FunctionType 2/Domain[0 1]/N 1>>>>>>"
        ),
    ),
    "bdc": (b"/T /N BDC " + _LINE + b" EMC", lambda doc: "/Properties<</N<</MCID 1>>>>"),
    "dp": (b"/T /N DP " + _LINE, lambda doc: "/Properties<</N<</MCID 1>>>>"),
}


# what a page is when a nested form uses the name and only the page defines it
_REFUSED: Final = {"tf": "type3", "gs_smask": "soft_mask"}


@pytest.mark.parametrize("between", ["", "/Font<<>>", "/XObject<</Zz null>>"])
@pytest.mark.parametrize("depth", [1, 2, 3])
@pytest.mark.parametrize("use", sorted(_USES))
def test_b21_a_name_a_nested_dictionary_does_not_hold_is_read_as_mupdf_reads_it(
    tmp_path: Path, use: str, depth: int, between: str
) -> None:
    content, define = _USES[use]
    doc = pymupdf.open()
    child = _form(doc, content, between)
    for _level in range(depth - 1):
        child = _form(doc, b"/In Do", f"/XObject<</In {child} 0 R>>")
    resources = define(doc)
    own = f"/In {child} 0 R"
    merged = (
        resources.replace("/XObject<<", f"/XObject<<{own} ")
        if resources.startswith("/XObject")
        else resources + f"/XObject<<{own}>>"
    )
    _page(doc, b"/In Do", merged, hidden=False)
    path = _reopen(doc, tmp_path)
    assert _meta(path)["stats"]["unattributed"] == _REFUSED.get(use)
    if use == "do":
        inner = "/".join(["In"] * depth + ["N"])
        assert _memberships(path) == [(inner, "")]


@pytest.mark.parametrize("operator", ["sc", "scn", "SC", "SCN"])
@pytest.mark.parametrize(
    ("space", "defined"),
    [
        ("/Pattern", ""),
        ("/P#61ttern", ""),
        ("/CS", "[/Pattern]"),
        ("/CS", "[/Pattern/DeviceRGB]"),
        ("/CS", "/Pattern"),
        ("/CS", "indirect"),
    ],
)
def test_b22_a_pattern_is_unavailable_however_it_is_selected(
    tmp_path: Path, operator: str, space: str, defined: str
) -> None:
    doc = pymupdf.open()
    if defined == "indirect":
        defined = f"{_object(doc, '[/Pattern]')} 0 R"
    cell = _stream(doc, b"20 20 50 50 re f " + _LINE, _PATTERN)
    resources = f"/Pattern<</P1 {cell} 0 R>>"
    if defined:
        resources += f"/ColorSpace<</CS {defined}>>"
    select = f"{space} {'CS' if operator.isupper() else 'cs'} /P1 {operator} ".encode()
    _page(doc, select + b"20 20 50 50 re f", resources, hidden=False)
    assert _meta(_reopen(doc, tmp_path))["stats"]["unattributed"] == "pattern"


_TINT: Final = "<</FunctionType 2/Domain[0 1]/N 1>>"


@pytest.mark.parametrize(
    ("defined", "components"),
    [
        ("", "1"),  # a device space, named directly
        ("/DeviceRGB", "1 0 0"),
        ("[/CalGray<</WhitePoint[1 1 1]>>]", "1"),
        ("[/CalRGB<</WhitePoint[1 1 1]>>]", "1 0 0"),
        ("[/Lab<</WhitePoint[1 1 1]>>]", "50 0 0"),
        ("[/Indexed/DeviceRGB 1<000000ffffff>]", "1"),
        (f"[/Separation/Spot/DeviceGray {_TINT}]", "1"),
        (f"[/DeviceN[/a]/DeviceGray {_TINT}]", "1"),
        ("indirect", "1"),
    ],
)
def test_b22_an_ordinary_colour_space_stays_exact(
    tmp_path: Path, defined: str, components: str
) -> None:
    doc = pymupdf.open()
    if defined == "indirect":
        defined = f"{_object(doc, '[/CalGray<</WhitePoint[1 1 1]>>]')} 0 R"
    space = "/CS" if defined else "/DeviceGray"
    content = f"{space} cs {components} sc {space} CS {components} SCN ".encode()
    resources = f"/ColorSpace<</CS {defined}>>" if defined else ""
    _page(doc, content + b"20 20 50 50 re B", resources, hidden=False)
    assert _meta(_reopen(doc, tmp_path))["attribution"] == "exact"


def test_b22_every_operator_with_its_own_operands_stays_exact(tmp_path: Path) -> None:
    doc = pymupdf.open()
    content = (
        b"q 1 0 0 1 2 3 cm 0.5 w 1 J 1 j 4 M [3 2] 0 d [] 0 d /Perceptual ri 1 i /GS gs "
        b"0.5 g 0 G 1 0 0 rg 0 0 1 RG 0 0 0 1 k 1 0 0 0 K /DeviceRGB cs 1 0 0 sc 1 0 0 scn "
        b"/DeviceRGB CS 1 0 0 SC 1 0 0 SCN /T MP /T <</K[1(a)<<>>true null]>> DP "
        b"/T BMC 10 10 m 20 20 l 30 30 40 40 50 50 c 60 60 70 70 v 80 80 90 90 y h S EMC "
        b"/T <</MCID 1>> BDC 10 10 20 20 re W n 10 10 20 20 re W* n EMC "
        b"BT /F1 9 Tf 0 Tc 0 Tw 100 Tz 9 TL 0 Tr 0 Ts 10 10 Td 0 -9 TD 1 0 0 1 9 9 Tm T* "
        b"(a) Tj <61> Tj [(a)-20<62>] TJ (c) ' 1 2 (d) \" ET "
        + b" ".join(b"10 10 30 30 re " + paint for paint in (b"s", b"F", b"f*", b"B*", b"b", b"b*"))
        + b" Q"
    )
    _page(doc, content, f"/ExtGState<</GS<</ca 0.5>>>>/Font<</F1 {_HELVETICA}>>", hidden=False)
    assert _meta(_reopen(doc, tmp_path))["attribution"] == "exact"


# ------------------------------------------------------------------ fonts and annotations
@pytest.mark.parametrize("subtype", ["", "/Subtype/Guess", "indirect"])
def test_s16_a_font_mupdf_would_draw_as_type3_is_unavailable(tmp_path: Path, subtype: str) -> None:
    """MuPDF draws as Type 3 a font with ``/CharProcs`` whose kind it does not know, and one
    whose ``/Subtype`` is an object of its own: the loaded font is asked, not the dictionary."""
    doc = pymupdf.open()
    if subtype == "indirect":
        subtype = f"/Subtype {_object(doc, '/Type3')} 0 R"
    font = _glyph_font(doc, subtype)
    _page(doc, _SHOW_A, f"/Font<</F1 {font} 0 R>>", hidden=False)
    assert _meta(_reopen(doc, tmp_path))["stats"]["unattributed"] == "type3"


def test_s16_an_annotation_that_draws_is_named_not_counted(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _annotate(doc, _page(doc, _LINE, hidden=False), _square(doc))
    assert _meta(_reopen(doc, tmp_path))["stats"]["unattributed"] == "annotation"


# ------------------------------------------------------------------ what MuPDF could not read
_INNER: Final = b"/B <</X/Y/Z>> BDC 10 10 m 90 10 l S EMC"  # a key with no value: no ``BDC``


def _inner_section_in_a_form(doc: Any) -> None:
    """S-27: the form's ``EMC`` is left over, under a section of its invoker."""
    _page(doc, b"/A BMC /F Do EMC", f"/XObject<</F {_form(doc, _INNER)} 0 R>>", hidden=False)


def _inner_section_one_emc_short(doc: Any) -> None:
    """S-27: the left-over ``EMC`` closes the outer section, and no ``EMC`` is left over."""
    _page(doc, b"/A BMC " + _INNER + b" " + _LINE, hidden=False)


def _absent(content: bytes) -> Callable[[Any], None]:
    def build(doc: Any) -> None:
        _page(doc, content + b" " + _LINE, "/XObject<<>>", hidden=False)

    return build


def _colour_space_that_is_not_there(doc: Any) -> None:
    _page(doc, b"/CS cs 1 sc " + _LINE, "/ColorSpace<</CS 99999 0 R>>", hidden=False)


_DAMAGED: Final[dict[str, Callable[[Any], None]]] = {
    "inner_section_in_a_form": _inner_section_in_a_form,
    "inner_section_one_emc_short": _inner_section_one_emc_short,
    "absent_xobject": _absent(b"/Nothing Do"),
    "absent_gstate": _absent(b"/Nothing gs"),
    "absent_colour_space": _absent(b"/Nothing cs"),
    "absent_pattern": _absent(b"/Pattern cs /Nothing scn"),
    "absent_shading": _absent(b"/Nothing sh"),
    "broken_colour_space": _colour_space_that_is_not_there,
    "unknown_operator": _absent(b"unknown"),
}


@pytest.mark.parametrize("way", sorted(_DAMAGED))
def test_s27_a_page_mupdf_counted_an_error_on_is_damaged(tmp_path: Path, way: str) -> None:
    """In real children. The geometry is all there; only the membership is not vouched for."""
    doc = pymupdf.open()
    _DAMAGED[way](doc)
    frame = frames.decode(page_runner.extract(_reopen(doc, tmp_path), [1]), op="extract")
    meta = json.loads(frame.parts[0].data)
    assert meta["attribution"] == "unavailable" and meta["stats"]["unattributed"] == "damaged"
    assert meta["stats"]["primitives"] >= 1 and meta["xobjects"] == []


def test_s16_a_forms_emc_cannot_close_its_invokers_section(tmp_path: Path) -> None:
    doc = pymupdf.open()
    form = _form(doc, b"EMC EMC " + _LINE)
    _page(doc, b"/A BMC /F Do " + _LINE + b" EMC", f"/XObject<</F {form} 0 R>>", hidden=False)
    path = _reopen(doc, tmp_path)
    assert _meta(path)["attribution"] == "exact"
    assert _memberships(path) == [("F", "A"), ("", "A")]


def test_s16_mupdf_restores_what_a_form_leaves_saved(tmp_path: Path) -> None:
    """For a form's unclosed ``q`` MuPDF sends the ``Q`` before ``Do`` returns. The page's own
    ``Q`` then finds the page's state."""
    doc = pymupdf.open()
    form = _form(doc, b"q q 1 0 0 1 7 7 cm " + _LINE)
    content = b"q 1 0 0 1 50 0 cm /F Do Q " + _LINE
    _page(doc, content, f"/XObject<</F {form} 0 R>>", hidden=False)
    path = _reopen(doc, tmp_path)
    assert membership._interpret(pymupdf.open(path)[0], 100).saved == []
    assert _meta(path)["attribution"] == "exact"


def test_s16_a_state_a_form_leaves_saved_is_not_its_invokers_to_restore(tmp_path: Path) -> None:
    """A surplus ``Q`` then an unclosed ``q``: the counts are even, so MuPDF sends no ``Q``, and
    the page's own would restore what the form saved."""
    doc = pymupdf.open()
    form = _form(doc, b"Q q " + _LINE)
    content = b"q 1 0 0 1 50 0 cm /F Do Q " + _LINE
    _page(doc, content, f"/XObject<</F {form} 0 R>>", hidden=False)
    meta = _meta(_reopen(doc, tmp_path))
    assert meta["attribution"] == "exact", meta["stats"]


def test_s16_annotations_are_asked_when_the_counts_agree_too(tmp_path: Path) -> None:
    """A fill the page writes and MuPDF does not draw (a pattern space with no pattern), and an
    annotation that fills the same place: one recorded, one returned, same start."""
    doc = pymupdf.open()
    page = _page(doc, b"/Pattern cs 10 100 m 120 30 l 10 30 l f", hidden=False)
    appearance = _form(doc, b"10 100 m 120 30 l 10 30 l f")
    _annotate(
        doc,
        page,
        f"<</Type/Annot/Subtype/Square/Rect[0 0 300 200]/AP<</N {appearance} 0 R>>>>",
    )
    path = _reopen(doc, tmp_path)
    reopened = pymupdf.open(path)[0]
    assert len(reopened.get_cdrawings()) == 1
    assert _meta(path)["stats"]["unattributed"] == "annotation"


# ------------------------------------------------------------------ QA-B2-3: /UserUnit
_CROP: Final = (5.0, 7.0, 290.0, 180.0)


def _shown(unit: float, rotate: int, x: float, y: float) -> tuple[float, float]:
    """Default user space to displayed space, computed from the page boxes alone."""
    x0, y0, x1, y1 = _CROP
    across, down = unit * (x - x0), unit * (y1 - y)
    width, height = unit * (x1 - x0), unit * (y1 - y0)
    return {
        0: (across, down),
        90: (height - down, across),
        180: (width - across, height - down),
        270: (down, width - across),
    }[rotate]


def _around(unit: float, rotate: int, x0: float, y0: float, x1: float, y1: float) -> list[float]:
    a, b = _shown(unit, rotate, x0, y0), _shown(unit, rotate, x1, y1)
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])]


def _turned(tmp_path: Path, unit: float, rotate: int) -> Path:
    doc = pymupdf.open()
    form = _form(doc, b"200 30 m 240 60 l S", "")
    page = _page(
        doc,
        b"10 20 m 100 20 l S 250 150 m 280 170 l S /Fm Do BT /F1 10 Tf 100 50 Td (AB) Tj ET",
        f"/Font<</F1 {_HELVETICA}>>/XObject<</Fm {form} 0 R>>",
        hidden=False,
    )
    appearance = _form(doc, b"", "")
    stamp = _object(
        doc,
        f"<</Type/Annot/Subtype/Stamp/Rect[15 100 60 120]/AP<</N {appearance} 0 R>>>>",
    )
    link = _object(
        doc,
        "<</Type/Annot/Subtype/Link/Rect[15 150 40 170]/A<</S/URI/URI(http://x.example)>>>>",
    )
    doc.xref_set_key(page.xref, "Annots", f"[{stamp} 0 R {link} 0 R]")
    doc.xref_set_key(page.xref, "CropBox", f"[{' '.join(str(v) for v in _CROP)}]")
    doc.xref_set_key(page.xref, "Rotate", str(rotate))
    doc.xref_set_key(page.xref, "UserUnit", str(unit))
    return _reopen(doc, tmp_path, f"u{unit}r{rotate}.pdf")


def _column(path: Path, *names: str) -> list[list[float]]:
    blob = next(p for p in extract(path).parts if p.kind == "primitives").data
    table = [name for name, _code in primitives.COLUMNS]
    _magic, _version, count, *_rest, n_blocks = struct.unpack_from("<4sIIIIII", blob)
    offset, blocks = 28 + 8 * n_blocks, []
    for i in range(n_blocks):
        _raw, size = struct.unpack_from("<II", blob, 28 + 8 * i)
        blocks.append(zlib.decompress(blob[offset : offset + size]))
        offset += size
    columns = [struct.unpack(f"<{count}i", blocks[table.index(name)]) for name in names]
    return [[value / 100 for value in row] for row in zip(*columns, strict=True)]


@pytest.mark.parametrize("unit", [1, 2, 1.5, 0.5])
@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_b23_every_geometry_is_where_the_page_shows_it(
    tmp_path: Path, unit: float, rotate: int
) -> None:
    path = _turned(tmp_path, unit, rotate)
    meta = _meta(path)
    assert meta["attribution"] == "exact"

    lines = [(10, 20, 100, 20), (250, 150, 280, 170), (200, 30, 240, 60)]
    drawn = _column(path, "x0", "y0", "x1", "y1")
    assert len(drawn) == len(lines)
    for got, (x0, y0, x1, y1) in zip(drawn, lines, strict=True):
        expected = [*_shown(unit, rotate, x0, y0), *_shown(unit, rotate, x1, y1)]
        assert got == pytest.approx(expected, abs=0.02)
    assert meta["xobjects"][0]["box"] == pytest.approx(_around(unit, rotate, 200, 30, 240, 60))
    assert meta["links"][0]["box"] == pytest.approx(_around(unit, rotate, 15, 150, 40, 170))
    assert meta["annotations"][0]["box"] == pytest.approx(
        _around(unit, rotate, 15, 100, 60, 120), abs=0.02
    )
    # the text: its displayed box, taken back to default space, is the same on every page
    plain = _meta(_turned(tmp_path, 1, 0))["lines"][0]["box"]
    x0, y1 = plain[0] + _CROP[0], _CROP[3] - plain[1]
    x1, y0 = plain[2] + _CROP[0], _CROP[3] - plain[3]
    assert x0 == pytest.approx(100, abs=0.5) and y0 < 50 < y1
    assert meta["lines"][0]["box"] == pytest.approx(_around(unit, rotate, x0, y0, x1, y1), abs=0.05)
