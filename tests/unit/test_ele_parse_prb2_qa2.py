"""QA of INC-2 ``PR-B2``, rework round 1: the whole classes behind ``QA-B2-1`` to ``QA-B2-3``.

* A generator of pages whose resources sit, or are missing or broken, at any depth, with every
  colour operator and with junk among the operands. It asserts the property behind ``exact``:
  every path MuPDF returns on a page inside the vocabulary is one the scan counted, in order,
  with its kind and start.
* The geometry of ``/UserUnit`` x ``/Rotate`` x media box and crop box, against coordinates
  computed here from the PDF's own definition.
* Two defects found on the way are strict ``xfail``: ``QA-B2-4`` and ``QA-B2-5``.

Synthetic PDFs only, generated in ``tmp_path`` or in memory.
"""

from __future__ import annotations

import itertools
import json
import random
import struct
import zlib
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import content_ops, inspect, primitives

_BOX: Final = "/Type/XObject/Subtype/Form/BBox[0 0 300 200]"
_JUNK: Final = (
    b"/P1 /X1 /F1 /C1 /Pattern 1 0 [ ] << >> (x) <41> true null q Q cm Do gs scn sc cs Tf Tj TJ "
    b"BT ET BDC BMC EMC BX EX d n h W re m l S f 1e3 1.2.3 --1 { } BI ID EI ' sh DP MP d0 )"
).split()


def _stream(doc: Any, content: bytes, dictionary: str = "<<>>") -> int:
    xref: int = doc.get_new_xref()
    doc.update_object(xref, dictionary)
    doc.update_stream(xref, content, compress=False)
    return xref


def _object(doc: Any, text: str) -> int:
    xref: int = doc.get_new_xref()
    doc.update_object(xref, text)
    return xref


def _open(doc: Any) -> Any:
    return pymupdf.open("pdf", doc.tobytes())


class _Soup:
    """One random page. Every path has its own start point."""

    def __init__(self, seed: int, junk: float) -> None:
        self.rng, self.junk, self.doc, self.used = random.Random(seed), junk, pymupdf.open(), 0

    def point(self) -> tuple[int, int]:
        self.used += 1
        return 7 + (self.used * 13) % 280, 7 + (self.used * 29) % 180

    def path(self) -> bytes:
        x, y = self.point()
        return self.rng.choice(
            (
                b"%d %d m %d %d l S" % (x, y, x + 5, y + 3),
                b"%d %d 6 4 re f" % (x, y),
                b"%d %d m %d %d l %d %d l B" % (x, y, x + 5, y, x + 5, y + 5),
            )
        )

    def type3(self) -> int:
        glyph = _stream(self.doc, b"10 0 0 0 10 10 d1 0 0 m 5 5 l S")
        return _object(
            self.doc,
            "<</Type/Font/Subtype/Type3/FontBBox[0 0 10 10]/FontMatrix[1 0 0 1 0 0]"
            f"/CharProcs<</a {glyph} 0 R>>/Encoding<</Type/Encoding/Differences[97/a]>>"
            "/FirstChar 97/LastChar 97/Widths[10]>>",
        )

    def state(self) -> str:
        if self.rng.random() < 0.5:
            return f"<</Font[{self.type3()} 0 R 1]>>"
        x, y = self.point()
        mask = _stream(
            self.doc,
            b"%d %d m %d %d l S" % (x, y, x + 9, y + 9),
            f"<<{_BOX}/Group<</S/Transparency/CS/DeviceGray>>>>",
        )
        return f"<</SMask<</S/Luminosity/G {mask} 0 R>>>>"

    def pattern(self) -> str:
        x, y = self.point()
        cell = _stream(
            self.doc,
            b"%d %d m %d %d l S" % (x, y, x + 9, y + 2),
            "<</Type/Pattern/PatternType 1/PaintType 1/TilingType 1/BBox[0 0 300 200]"
            "/XStep 300/YStep 200/Resources<<>>>>",
        )
        return f"{cell} 0 R"

    def resources(self, depth: int) -> str:
        rng, found = self.rng, dict[str, list[str]]()

        def put(category: str, name: str, value: str) -> None:
            found.setdefault(category, []).append(f"/{name} {value}")

        broken = ("9999 0 R", "null", "<<>>", "5")
        for name in ("X1", "X2"):
            if rng.random() < 0.45:
                good = depth < 3 and rng.random() < 0.8
                put("XObject", name, f"{self.form(depth + 1)} 0 R" if good else rng.choice(broken))
        if rng.random() < 0.45:
            put("Font", "F1", f"{self.type3()} 0 R" if rng.random() < 0.6 else rng.choice(broken))
        if rng.random() < 0.45:
            put("ExtGState", "G1", self.state() if rng.random() < 0.6 else rng.choice(broken))
        for name in ("C1", "DefaultRGB"):
            if rng.random() < 0.25:
                spaces = ("/Pattern", "[/Pattern/DeviceRGB]", "/DeviceRGB", "null", "/C1")
                put("ColorSpace", name, rng.choice(spaces))
        if rng.random() < 0.5:
            put("Pattern", "P1", self.pattern())
        return "<<" + "".join(f"/{c}<<{''.join(e)}>>" for c, e in found.items()) + ">>"

    def chunk(self) -> bytes:
        x, y = self.point()
        select = self.rng.choice((b"/F1 1 Tf", b"/G1 gs"))
        common = (
            self.path(),
            self.path(),
            self.path(),
            b"/X1 Do",
            b"/X2 Do",
            b"BT %s 1 0 0 1 %d %d Tm (a) Tj ET" % (select, x, y),
            b"/G1 gs " + self.path(),
            b"/A BMC " + self.path() + b" EMC",
        )
        if self.rng.random() < 0.85:
            return self.rng.choice(common)
        operator = self.rng.choice((b"sc", b"scn"))
        return self.rng.choice(
            (
                b"q /C1 cs /P1 %s %d %d 20 20 re f Q" % (operator, x, y),
                b"q /C1 CS /P1 %s %d %d m 9 9 l S Q" % (operator.upper(), x, y),
                b"q /Pattern cs /P1 %s %d %d 20 20 re f Q" % (operator, x, y),
                b"q /C1 cs 0 sc %d %d 20 20 re f Q" % (x, y),
                b"/P1 sh",
            )
        )

    def content(self) -> bytes:
        data = b"\n".join(self.chunk() for _ in range(self.rng.randint(1, 6)))
        if self.rng.random() >= self.junk:
            return data
        tokens = data.split(b" ")
        for _ in range(self.rng.randint(1, 3)):
            tokens.insert(self.rng.randrange(len(tokens) + 1), self.rng.choice(_JUNK))
        return b" ".join(tokens)

    def form(self, depth: int) -> int:
        dictionary = _BOX
        body = self.content()
        if self.rng.random() < 0.7:
            resources = self.resources(depth)
            if self.rng.random() < 0.3:
                resources = f"{_object(self.doc, resources)} 0 R"
            dictionary += f"/Resources {resources}"
        return _stream(self.doc, body, f"<<{dictionary}>>")

    def build(self) -> Any:
        page = self.doc.new_page(width=300, height=200)
        content, resources = self.content(), self.resources(0)
        page.set_contents(_stream(self.doc, content))
        where = self.rng.choice(("page", "indirect", "pages"))
        if where == "pages":
            parent = int(self.doc.xref_get_key(page.xref, "Parent")[1].split()[0])
            self.doc.xref_set_key(page.xref, "Resources", "null")
            self.doc.xref_set_key(parent, "Resources", resources)
        else:
            if where == "indirect":
                resources = f"{_object(self.doc, resources)} 0 R"
            self.doc.xref_set_key(page.xref, "Resources", resources)
        return _open(self.doc)


def _painted(page: Any) -> list[dict[str, Any]]:
    return [p for p in page.get_cdrawings(extended=True) if p["type"] in ("f", "s", "fs")]


def _unexplained(page: Any, scan: content_ops.Scan, paths: list[dict[str, Any]]) -> bool:
    """Whether MuPDF returned a path that no counted paint, taken in order, accounts for. A paint
    MuPDF did not return is allowed (a hidden layer does that); the reverse is what a hidden
    layer turns into a wrong ``exact``."""
    a, b, c, d, e, f = content_ops._page_matrix(page)
    counted = zip(scan.kinds, scan.starts, strict=True)
    for path in paths:
        for kind, (x, y) in counted:
            same = path["type"] in (kind, "fs")
            if same and content_ops._starts_at(path, a * x + c * y + e, b * x + d * y + f):
                break
        else:
            return True
    return False


@pytest.mark.parametrize("junk", [0.0, 0.5])
def test_ac3_the_vocabulary_covers_no_random_page_whose_paths_it_did_not_count(
    junk: float,
) -> None:
    """Judged on the vocabulary alone, before the count and the witness: those two must not be
    what saves a page, because a hidden layer can make them agree."""
    holes, covered = [], 0
    for seed in range(600):
        document = _Soup(seed, junk).build()
        page = document[0]
        scan = content_ops.scan_page(document, page, content_ops.ScanBudget())
        if scan.exhausted is not None or scan.unattributed is not None:
            continue
        covered += 1
        if _unexplained(page, scan, _painted(page)):
            holes.append(seed)
    assert holes == []
    assert covered > 50, "the generator must still make pages inside the vocabulary"


@pytest.mark.parametrize("value", ["9999 0 R", "null", "<<>>", "5", "/Name", "(s)"])
@pytest.mark.parametrize("category", ["Font", "ExtGState"])
def test_ac3_a_broken_entry_of_a_nested_dictionary_is_never_wrongly_exact(
    category: str, value: str
) -> None:
    """MuPDF stops at most broken entries but goes past a ``null`` one, to the page's Type 3 font
    of the same name. Either way: a page on which the glyph is painted is not ``exact``."""
    soup = _Soup(0, 0.0)
    doc = soup.doc
    font = soup.type3()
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
    reason = content_ops.attribution(page, scan, paths)
    assert (reason == content_ops.NAME) if paths else (reason is None), (reason, paths)
    assert bool(paths) == (value == "null")


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"/Span <</MCID 0/ActualText <FEFF0041>/A[/B <</C 1>>]>> BDC", None),
        (b"/Artifact <</Type/Pagination/BBox[0 0 1 1]>> BDC", None),
        (b"/Span BDC", content_ops.VOCABULARY),
        (b"/Span <</MCID 0>> 1 BDC", content_ops.VOCABULARY),
    ],
    ids=["nested_dictionary", "artifact", "one_operand", "three_operands"],
)
def test_ac3_marked_content_with_an_inline_property_list_keeps_its_membership(
    content: bytes, expected: str | None
) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.set_contents(_stream(doc, content + b" 10 10 m 90 10 l S EMC"))
    doc.xref_set_key(page.xref, "Resources", "<<>>")
    document = _open(doc)
    scan = content_ops.scan_page(document, document[0], content_ops.ScanBudget())
    assert content_ops.attribution(document[0], scan, _painted(document[0])) == expected
    if expected is None:
        assert scan.groups[scan.m[0]][0] == "m"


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
@pytest.mark.xfail(
    strict=True,
    raises=primitives.TooComplex,
    reason="QA-B2-4: a dangling colour space reference now costs the whole page",
)
def test_ac6_a_colour_space_mupdf_ignores_does_not_cost_the_page() -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.set_contents(_stream(doc, b"/C cs 0 scn 10 10 m 90 10 l S"))
    doc.xref_set_key(page.xref, "Resources", "<</ColorSpace<</C 9999 0 R>>>>")
    body, _bundle = primitives.extract_page(
        _open(doc), 1, primitives.ExtractBudget(), outline=False
    )
    assert json.loads(body)["stats"]["primitives"] == 1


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
