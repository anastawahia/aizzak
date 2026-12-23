"""INC-2 ``PR-B2``, ``INC2-AC-3``: a generator with an oracle that reads no PDF (design 5.2).

Every path carries its identity in its geometry (``x = 10 x its number``) and stands in a marked
section of its own, ``/M<number>``. While it writes a page the generator remembers, for each
number, the Form XObjects and the marked sections it wrote it under -- or that it wrote it where no
row may come from (a glyph, a soft mask, a pattern cell, an annotation, a hidden layer). On a page
the service calls ``exact``, every row must say exactly that. The oracle counts nothing, scans
nothing and models no merge: it knows only what the generator wrote.

What the pages hold: resources inherited through forms and up to 70 nodes of the page tree,
escaped and long names, ``/CharProcs`` in all four font kinds, glyph streams with resources of
their own, soft masks, tiling patterns, ``/OC`` and ``/Subtype2`` forms, layers that are off,
painting with no path, damaged tokens, and sections whose property list is damaged, with or
without their ``EMC``. (A damaged TOKEN never holds ``<<``, ``>>`` or ``cm``, which would move or
swallow the very identity the oracle reads; a damaged property list is written whole.)
"""

from __future__ import annotations

import json
import os
import random
import struct
import zlib
from collections import Counter
from pathlib import Path
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import membership, primitives

from tests.unit.support_ele_parse import add_object, add_stream, extract

_CI_SEEDS: Final = 600
_SEEDS: Final = 6_000 if os.environ.get("RUN_ELE_PARSE_TIMING") == "1" else _CI_SEEDS
_FORM: Final = "/Type/XObject/Subtype/Form/BBox[0 0 9000 300]"
_PATH_WIDTH: Final = 500  # hundredths: a path lies in ``10n .. 10n + 5``
_SHOWN_CHARS: Final = 96  # the contract cuts a longer name
_HELVETICA: Final = "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
_JUNK: Final = (
    ")", "]", "xyz", "1e3", "(abc)", "true", "[1 2]", "/No Do", "/No gs", "/No cs", "1 sc", "S",
    "f", "W", "1 2", "/x", "--5", "BX /y unknown EX", "/No sh", "/T /No DP", "[3] 0 d", "Q", "d0",
)  # fmt: skip
Labels = tuple[str, str]  # (XObject path, marked-content path)


class _Page:
    """One random page and what the generator knows about it."""

    def __init__(self, seed: int) -> None:
        self.random = random.Random(seed)
        self.doc = pymupdf.open()
        self.page = self.doc.new_page(width=9000, height=300)
        self.off = self.doc.add_ocg("off", on=False)
        self.truth: dict[int, Labels] = {}
        self.next = 0
        self.forms = 0
        self.defined: list[tuple[str, str, str]] = []  # (category, name, value) of the page
        self.hostile = self.random.random() < 0.6
        self.damaged = self.random.random() < 0.3
        self.broken = self.random.random() < 0.15  # a damaged property list may open a section

    # -- pieces -----------------------------------------------------------------
    def number(self) -> int:
        self.next += 1
        return self.next

    def path(self, number: int) -> str:
        x = 10 * number
        return self.random.choice(
            [f"{x} 10 m {x} 20 l", f"{x} 10 5 5 re", f"{x} 10 m {x} 20 {x + 3} 20 {x + 4} 9 c"]
        )

    def name(self) -> tuple[str, str]:
        """A fresh resource name: (as the content writes it, as the dictionary does)."""
        self.forms += 1
        base = f"R{self.forms}"
        kind = self.random.random()
        if kind < 0.15:  # escaped
            return "#52" + base[1:], base
        if kind < 0.25:  # long, escaped to three bytes a letter
            long = base + "A" * self.random.choice((100, 200))
            return "".join(f"#{ord(c):02X}" for c in long), long
        return base, base

    def define(self, category: str, value: str) -> str:
        """A resource of the PAGE (or of an ancestor of it), used by whoever inherits it."""
        written, name = self.name()
        self.defined.append((category, name, value))
        return written

    def resources(self, entries: list[tuple[str, str, str]]) -> str:
        by_category: dict[str, list[str]] = {}
        for category, name, value in entries:
            by_category.setdefault(category, []).append(f"/{name} {value}")
        return "<<" + "".join(f"/{c}<<{''.join(v)}>>" for c, v in by_category.items()) + ">>"

    def form(self, body: str, held: list[tuple[str, str, str]] | None, extra: str = "") -> str:
        """A Form XObject; ``held`` None: without ``/Resources`` (it inherits)."""
        own = "" if held is None else f"/Resources{self.resources(held)}"
        xref = add_stream(self.doc, body.encode(), f"<<{_FORM}{extra}{own}>>")
        return f"{xref} 0 R"

    # -- things no row may come from -------------------------------------------
    def type3(self, body: str, glyph_resources: str = "", font_resources: str = "") -> str:
        glyph = add_stream(
            self.doc, f"9000 0 0 0 9000 300 d1 {body}".encode(), f"<<{glyph_resources}>>"
        )
        subtype = self.random.choice(
            ("/Subtype/Type3", "/Subtype/CIDFontType0", "/Subtype/CIDFontType2", "")
        )
        font = add_object(
            self.doc,
            f"<</Type/Font{subtype}/FontBBox[0 0 9000 300]/FontMatrix[1 0 0 1 0 0]"
            f"/CharProcs<</a {glyph} 0 R>>/Encoding<</Type/Encoding/Differences[97/a]>>"
            f"/FirstChar 97/LastChar 97/Widths[1]{font_resources}>>",
        )
        return f"{font} 0 R"

    def intruder(self, number: int) -> str:
        """Something that draws a path the page's own sections did not write."""
        r, drawn = self.random, f"{self.path(number)} S"
        kind = r.choice(("glyph", "glyph_gs", "mask", "cell", "annotation", "ink", "glyph_res"))
        if kind in ("glyph", "glyph_gs", "glyph_res"):
            own = font_own = ""
            if kind == "glyph_res":  # the glyph's own dictionary names a quiet form
                quiet = self.form("", [])
                loud = self.form(drawn, [])
                own = f"/Resources<</XObject<</G {quiet}>>>>"
                font_own = f"/Resources<</XObject<</G {loud}>>>>"
                font = self.type3("/G Do", own, font_own)
            else:
                font = self.type3(drawn)
            if kind == "glyph_gs":
                state = add_object(self.doc, f"<</Type/ExtGState/Font[{font} 1]>>")
                return f"BT /{self.define('ExtGState', f'{state} 0 R')} gs (a) Tj ET"
            return f"BT /{self.define('Font', font)} 1 Tf (a) Tj ET"
        if kind == "mask":
            mask = self.form(drawn, [], "/Group<</S/Transparency/CS/DeviceGray>>")
            state = add_object(self.doc, f"<</Type/ExtGState/SMask<</S/Luminosity/G {mask}>>>>")
            used = self.define("ExtGState", f"{state} 0 R")
            return f"q /{used} gs {10 * number} 10 5 5 re f Q"
        if kind == "cell":
            cell = add_stream(
                self.doc,
                drawn.encode(),
                "<</Type/Pattern/PatternType 1/PaintType 1/TilingType 1/BBox[0 0 9000 300]"
                "/XStep 9000/YStep 300/Resources<<>>>>",
            )
            used = self.define("Pattern", f"{cell} 0 R")
            operator = r.choice(("sc", "scn"))
            return f"q /Pattern cs /{used} {operator} 0 0 9000 300 re f Q"
        if kind == "ink":
            annotation = add_object(
                self.doc,
                f"<</Type/Annot/Subtype/Ink/Rect[0 0 9000 300]/C[0 0 0]"
                f"/InkList[[{10 * number} 10 {10 * number} 20]]>>",
            )
        else:
            appearance = self.form(drawn, [])
            annotation = add_object(
                self.doc,
                f"<</Type/Annot/Subtype/Square/Rect[0 0 9000 300]/AP<</N {appearance}>>>>",
            )
        self.doc.xref_set_key(self.page.xref, "Annots", f"[{annotation} 0 R]")
        return ""

    def compensator(self, number: int) -> str:
        """A path the page writes and MuPDF does not draw."""
        drawn = f"{self.path(number)} S"
        kind = self.random.choice(("layer", "layer", "oc_form", "subtype2", "no_pattern"))
        if kind == "layer":
            used = self.define("Properties", f"{self.off} 0 R")
            return f"/OC /{used} BDC {drawn} EMC"
        if kind == "no_pattern":
            return f"q /Pattern cs {self.path(number)} f Q"
        extra = f"/OC {self.off} 0 R" if kind == "oc_form" else "/Subtype2/PS"
        return f"/{self.define('XObject', self.form(drawn, [], extra))} Do"

    # -- the page ---------------------------------------------------------------
    def block(self, depth: int, xpath: list[str], marked: list[str]) -> str:
        r, out = self.random, []
        for _ in range(r.randint(1, 5)):
            kind = r.choice(("path", "path", "path", "section", "form", "quiet", "bare"))
            if kind in ("section", "form") and depth >= 4:
                kind = "path"
            if kind == "path":
                number = self.number()
                self.truth[number] = ("/".join(xpath), "/".join([*marked, f"M{number}"]))
                paint = r.choice(("S", "s", "f", "f*", "B", "b*", "fS"))
                drawn = self.path(number)
                body = f"{drawn} f {drawn} S" if paint == "fS" else f"{drawn} {paint}"
                out.append(f"/M{number} BMC {body} EMC")
            elif kind == "section":
                tag = r.choice("ABC")
                body = self.block(depth + 1, xpath, [*marked, tag])
                if self.broken and r.random() < 0.5:  # a key with no value: MuPDF drops the BDC
                    out.append(f"/{tag} <</X/Y/Z>> BDC {body}{r.choice((' EMC', ' EMC', ''))}")
                else:
                    out.append(f"/{tag} BMC {body} EMC")
            elif kind == "form":
                written, name = self.name()
                body = self.block(depth + 1, [*xpath, name[:_SHOWN_CHARS]], marked)
                held: list[tuple[str, str, str]] | None = None if r.random() < 0.4 else []
                reference = self.form(body, held)
                self.defined.append(("XObject", name, reference))
                out.append(f"/{written} Do")
            elif kind == "quiet":
                used = self.define("ExtGState", "<</ca 0.5/LW 2/SMask/None>>")
                font = self.define("Font", _HELVETICA)
                out.append(f"q /{used} gs BT /{font} 9 Tf 10 200 Td (x) Tj ET Q")
            else:
                out.append(r.choice(("S", "1 1 m S", "h f", "2 2 l B", "10 10 m h S")))
            if self.damaged and r.random() < 0.3:
                out.append(f"{r.choice(_JUNK)} n")
        return " ".join(out)

    def build(self) -> pymupdf.Document:
        r = self.random
        pieces = [self.block(0, [], []) for _ in range(r.randint(1, 3))]
        if self.hostile:
            for _ in range(r.choice((1, 1, 2))):
                number = self.number()
                at = r.randint(0, len(pieces))
                pieces.insert(at, self.intruder(number))
                # most often the compensator paints the very same geometry, right after
                twin = number if r.random() < 0.7 else self.number()
                if r.random() < 0.8:
                    pieces.insert(r.randint(at + 1, len(pieces)), self.compensator(twin))
        content = add_stream(self.doc, " ".join(pieces).encode())
        self.page.set_contents(content)
        self._place(self.resources(self.defined))
        return self.doc

    def _place(self, resources: str) -> None:
        """On the page, or inherited from a node up to 70 above it."""
        doc, r = self.doc, self.random
        if r.random() < 0.8:
            doc.xref_set_key(self.page.xref, "Resources", resources)
            return
        kind, parent = doc.xref_get_key(self.page.xref, "Parent")
        assert kind == "xref"
        top = int(parent.split()[0])
        chain = [add_object(doc, "<</Type/Pages>>") for _ in range(r.choice((0, 2, 10, 70)))]
        below = self.page.xref
        for node in chain:
            doc.xref_set_key(below, "Parent", f"{node} 0 R")
            doc.xref_set_key(node, "Kids", f"[{below} 0 R]")
            doc.xref_set_key(node, "Count", "1")
            below = node
        doc.xref_set_key(below, "Parent", f"{top} 0 R")
        doc.xref_set_key(top, "Kids", f"[{below} 0 R]")
        doc.xref_set_key(self.page.xref, "Resources", "null")
        doc.xref_set_key(below if chain else top, "Resources", resources)


def _rows(frame: Any) -> list[tuple[int, Labels]]:
    """``(x0 in hundredths, labels)`` of each row of the page's bundle."""
    blob = next(p for p in frame.parts if p.kind == "primitives").data
    _magic, _version, count, *_rest, n_blocks = struct.unpack_from("<4sIIIIII", blob)
    offset, blocks = 28 + 8 * n_blocks, []
    for i in range(n_blocks):
        _raw, size = struct.unpack_from("<II", blob, 28 + 8 * i)
        blocks.append(zlib.decompress(blob[offset : offset + size]))
        offset += size
    groups = json.loads(blocks[-1])
    names = [name for name, _code in primitives.COLUMNS]
    x0 = struct.unpack(f"<{count}i", blocks[names.index("x0")])
    x = struct.unpack(f"<{count}H", blocks[names.index("xobject")])
    m = struct.unpack(f"<{count}H", blocks[names.index("mc")])
    return [(a, (groups[b][1], groups[c][1])) for a, b, c in zip(x0, x, m, strict=True)]


def _judge(seeds: range, tmp_path: Path) -> tuple[Counter[str], list[tuple[int, int, Labels]]]:
    """How many pages got which answer, and every row of an ``exact`` page that is wrong."""
    tally: Counter[str] = Counter()
    wrong: list[tuple[int, int, Labels]] = []
    path = tmp_path / "page.pdf"
    for seed in seeds:
        page = _Page(seed)
        path.write_bytes(page.build().tobytes())
        frame = extract(path)
        meta = json.loads(frame.parts[0].data)
        if "failed" in meta:
            tally["failed:" + meta["failed"]] += 1
            continue
        reason = meta["stats"]["unattributed"]
        tally[reason or "exact"] += 1
        if reason is None:
            for x0, labels in _rows(frame):
                number, rest = divmod(x0, 1000)
                if rest > _PATH_WIDTH or page.truth.get(number) != labels:
                    wrong.append((seed, number, labels))
    return tally, wrong


def test_ac3_every_exact_row_names_the_section_that_wrote_it(tmp_path: Path) -> None:
    tally, wrong = _judge(range(_SEEDS), tmp_path)
    print(dict(tally))
    assert wrong == [], (len(wrong), wrong[:5], dict(tally))
    # not vacuous: a good share is exact, and the hostile features were met
    assert tally["exact"] > _SEEDS // 5, dict(tally)


def test_the_oracle_sees_a_shift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the refusals and the witness switched off the oracle must find wrong rows: it is not
    passing because it cannot fail."""
    monkeypatch.setattr(membership, "REFUSED_AT_SELECTION", frozenset())
    monkeypatch.setattr(membership, "_starts_at", lambda *_args: True)
    _tally, wrong = _judge(range(_CI_SEEDS), tmp_path)
    assert wrong
