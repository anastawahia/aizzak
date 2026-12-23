"""QA of INC-2 ``PR-B2``, rework round 1: the whole classes behind ``QA-B2-1`` to ``QA-B2-3``.

* Broken entries of a nested resource dictionary, and marked content with an inline property list.
* The geometry of ``/UserUnit`` x ``/Rotate`` x media box and crop box, against coordinates
  computed here from the PDF's own definition.
* ``QA-B2-4`` (closed) and ``QA-B2-5`` (a strict ``xfail``).

The generator of random pages that stood here compared MuPDF with the scan, which no longer says
anything about membership; its shapes are in ``test_ele_parse_membership_diff``.

Synthetic PDFs only, generated in ``tmp_path`` or in memory.
"""

from __future__ import annotations

import functools
import itertools
import json
import struct
import zlib
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import content_ops, inspect, membership, primitives

from tests.unit.support_ele_parse import add_object as _object
from tests.unit.support_ele_parse import add_stream

_BOX: Final = "/Type/XObject/Subtype/Form/BBox[0 0 300 200]"
_stream = functools.partial(add_stream, compress=False)


def _open(doc: Any) -> Any:
    return pymupdf.open("pdf", doc.tobytes())


def _type3(doc: Any) -> int:
    glyph = _stream(doc, b"10 0 0 0 10 10 d1 0 0 m 5 5 l S")
    return _object(
        doc,
        "<</Type/Font/Subtype/Type3/FontBBox[0 0 10 10]/FontMatrix[1 0 0 1 0 0]"
        f"/CharProcs<</a {glyph} 0 R>>/Encoding<</Type/Encoding/Differences[97/a]>>"
        "/FirstChar 97/LastChar 97/Widths[10]>>",
    )


def _painted(page: Any) -> list[dict[str, Any]]:
    return [p for p in page.get_cdrawings(extended=True) if p["type"] in ("f", "s", "fs")]


def _traced(page: Any) -> membership.Membership:
    return membership.trace(page, _painted(page), 1_000_000)


@pytest.mark.parametrize("value", ["9999 0 R", "null", "<<>>", "5", "/Name", "(s)"])
@pytest.mark.parametrize("category", ["Font", "ExtGState"])
def test_ac3_a_broken_entry_of_a_nested_dictionary_is_never_wrongly_exact(
    category: str, value: str
) -> None:
    """MuPDF stops at most broken entries but goes past a ``null`` one, to the page's Type 3 font
    of the same name. Either way: a page on which the glyph is painted is not ``exact``."""
    doc = pymupdf.open()
    font = _type3(doc)
    select = b"/N 1 Tf" if category == "Font" else b"/N gs"
    form = _stream(
        doc,
        b"BT " + select + b" 1 0 0 1 10 100 Tm (a) Tj ET",
        f"<<{_BOX}/Resources<</{category}<</N {value}>>>>>>",
    )
    page = doc.new_page(width=300, height=200)
    page.set_contents(_stream(doc, b"/Fm Do"))
    outer = f"{font} 0 R" if category == "Font" else f"<</Font[{font} 0 R 1]>>"
    doc.xref_set_key(
        page.xref, "Resources", f"<</XObject<</Fm {form} 0 R>>/{category}<</N {outer}>>>>"
    )
    document = _open(doc)
    page = document[0]
    scan = content_ops.scan_page(document, page, content_ops.ScanBudget())
    if scan.exhausted is not None:
        return  # an out-of-range reference: the page is judged, nothing is claimed of it
    paths = _painted(page)
    reason = _traced(page).reason
    assert reason == (membership.TYPE3 if paths else None), (reason, paths)
    assert bool(paths) == (value == "null")


@pytest.mark.parametrize(
    "content",
    [
        b"/Span <</MCID 0/ActualText <FEFF0041>/A[/B <</C 1>>]>> BDC",
        b"/Artifact <</Type/Pagination/BBox[0 0 1 1]>> BDC",
        b"/Span BDC",
        b"/Span <</MCID 0>> 1 BDC",
    ],
    ids=["nested_dictionary", "artifact", "one_operand", "three_operands"],
)
def test_ac3_marked_content_is_named_as_mupdf_reads_it(content: bytes) -> None:
    """A property list, or too few or too many operands: whatever tag MuPDF reads is the section
    of the path, and it is never exact under no section."""
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.set_contents(_stream(doc, content + b" 10 10 m 90 10 l S EMC"))
    doc.xref_set_key(page.xref, "Resources", "<<>>")
    document = _open(doc)
    member = _traced(document[0])
    if member.reason is None:
        kind, name = member.groups[member.m[0]]
        assert kind == "m" and name
        print(name)
    else:
        assert member.reason == membership.TAG


# ------------------------------------------------------------------ geometry
_BOXES: Final = (
    ((0, 0, 300, 200), (0, 0, 300, 200)),
    ((0, 0, 300, 200), (30, 20, 280, 190)),
    ((-100, -50, 300, 250), (-100, -50, 300, 250)),
    ((50, 70, 450, 370), (60, 90, 360, 290)),
    ((-500, 200, -100, 500), (-480, 220, -150, 470)),
)


def _shown(
    x: float, y: float, crop: tuple[int, ...], unit: float, rotate: int
) -> tuple[float, float]:
    """PDF user space to the displayed page: origin top-left, ``/Rotate`` clockwise."""
    x0, y0, x1, y1 = crop
    turned = {
        0: (x - x0, y1 - y),
        90: (y - y0, x - x0),
        180: (x1 - x, y - y0),
        270: (y1 - y, x1 - x),
    }[rotate % 360]
    return turned[0] * unit, turned[1] * unit


def _around(*points: tuple[float, float]) -> list[float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


@pytest.mark.parametrize("unit", [0.5, 1, 2, 3.5])
@pytest.mark.parametrize("rotate", [0, 90, 180, 270, -90, 450])
def test_ac3_every_coordinate_follows_the_unit_the_turn_and_the_boxes(
    unit: float, rotate: int
) -> None:
    for media, crop in _BOXES:
        ox, oy = crop[0], crop[1]
        doc = pymupdf.open()
        page = doc.new_page(width=300, height=200)
        form = _stream(doc, b"0 0 m 20 0 l 20 10 l h S", f"<<{_BOX}>>")
        content = f"{ox + 20} {oy + 30} m {ox + 90} {oy + 40} l S "
        content += f"{ox + 100} {oy + 50} 30 15 re f "
        content += "".join(f"q 1 0 0 1 {ox + a} {oy + 80} cm /F Do Q " for a in (40, 90, 140))
        content += f"BT /H 10 Tf 1 0 0 1 {ox + 50} {oy + 120} Tm (TAG12) Tj ET"
        page.set_contents(_stream(doc, content.encode()))
        doc.xref_set_key(
            page.xref,
            "Resources",
            f"<</XObject<</F {form} 0 R>>"
            "/Font<</H<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>",
        )
        doc.xref_set_key(page.xref, "MediaBox", "[{} {} {} {}]".format(*media))
        doc.xref_set_key(page.xref, "CropBox", "[{} {} {} {}]".format(*crop))
        link = _object(
            doc,
            f"<</Type/Annot/Subtype/Link/Rect[{ox + 10} {oy + 10} {ox + 40} {oy + 25}]"
            "/A<</S/URI/URI(http://example.invalid)>>>>",
        )
        doc.xref_set_key(page.xref, "Annots", f"[{link} 0 R]")
        doc.xref_set_key(page.xref, "Rotate", str(rotate))
        doc.xref_set_key(page.xref, "UserUnit", str(unit))

        body, bundle = primitives.extract_page(
            _open(doc), 1, primitives.ExtractBudget(), outline=False
        )
        meta = json.loads(body)

        def at(dx: float, dy: float, o: tuple[int, ...] = crop) -> tuple[float, float]:
            return _shown(o[0] + dx, o[1] + dy, o, unit, rotate)

        size = [(crop[2] - crop[0]) * unit, (crop[3] - crop[1]) * unit]
        if rotate % 180:
            size.reverse()
        assert [meta["width_pt"], meta["height_pt"]] == pytest.approx(size, abs=0.05)
        assert meta["attribution"] == "exact", meta["stats"]

        _magic, _version, count, *_tables, blocks_count = struct.unpack_from("<4sIIIIII", bundle)
        offset, blocks = 28 + 8 * blocks_count, []
        for i in range(blocks_count):
            packed = struct.unpack_from("<II", bundle, 28 + 8 * i)[1]
            blocks.append(zlib.decompress(bundle[offset : offset + packed]))
            offset += packed
        names = [name for name, _code in primitives.COLUMNS]
        cols = {
            name: struct.unpack(f"<{count}{code}", blocks[names.index(name)])
            for name, code in primitives.COLUMNS
        }
        rows = [[cols[n][i] / 100 for n in ("x0", "y0", "x1", "y1")] for i in range(count)]
        line = [*at(20, 30), *at(90, 40)]
        rect = _around(at(100, 50), at(130, 65))
        for wanted in (line, rect):
            assert any(row == pytest.approx(wanted, abs=0.05) for row in rows), (crop, wanted)
        assert meta["xobjects"][0]["box"] == pytest.approx(
            _around(at(40, 80), at(160, 90)), abs=0.05
        )
        forms = {tuple(box) for group in meta["groups"] for box in group["boxes"]}
        wanted_forms = sorted(_around(at(a, 80), at(a + 20, 90)) for a in (40, 90, 140))
        assert [list(f) for f in sorted(forms)] == [
            pytest.approx(w, abs=0.05) for w in wanted_forms
        ]
        assert meta["links"][0]["box"] == pytest.approx(_around(at(10, 10), at(40, 25)), abs=0.1)
        chars = [c for span in meta["spans"] for c in span["chars"]]
        text = _around(*[(c[1], c[2]) for c in chars], *[(c[3], c[4]) for c in chars])
        inside = at(51, 123)
        assert text[0] <= inside[0] <= text[2] and text[1] <= inside[1] <= text[3], (crop, text)
        assert max(text[2] - text[0], text[3] - text[1]) < 45 * unit


# ------------------------------------------------------------------ defects
def test_ac6_a_colour_space_mupdf_ignores_does_not_cost_the_page() -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.set_contents(_stream(doc, b"/C cs 0 scn 10 10 m 90 10 l S"))
    doc.xref_set_key(page.xref, "Resources", "<</ColorSpace<</C 9999 0 R>>>>")
    body, _bundle = primitives.extract_page(
        _open(doc), 1, primitives.ExtractBudget(), outline=False
    )
    meta = json.loads(body)
    assert meta["stats"]["primitives"] == 1
    assert meta["stats"]["unattributed"] == "damaged"  # read, and its membership not vouched for


@pytest.mark.xfail(
    strict=True,
    reason="QA-B2-5: inspect.py cuts unrotated image boxes by the rotated page.rect (on master)",
)
@pytest.mark.parametrize(("rotate", "unit"), list(itertools.product((90, 270), (1, 2))))
def test_ac3_a_full_page_scan_covers_a_turned_page(rotate: int, unit: int) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=200)
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 8), False)
    page.insert_image(page.rect, pixmap=pixmap, keep_proportion=False)
    doc.xref_set_key(page.xref, "Rotate", str(rotate))
    doc.xref_set_key(page.xref, "UserUnit", str(unit))
    signals = inspect.page_signals(_open(doc), 1, 10)
    assert signals["image_area_ratio"] == pytest.approx(1.0)
