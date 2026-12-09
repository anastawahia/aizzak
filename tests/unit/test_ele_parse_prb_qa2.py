"""QA re-check 1 of INC-2 ``PR-B`` (after rework round 1, ``e7fd944..f157365``).

Regression and boundary tests for the rework's new code, plus one strict ``xfail`` per new defect
(``QA-B-8``..): the list is in ``docs/delivery/electrical-drawings/inc-2/pr-b/test-plan.md``
(section "re-check 1"). Synthetic PDFs only, generated in ``tmp_path`` (F2-AC-20).
"""

from __future__ import annotations

import array
import json
import random
import struct
import zlib
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from services.ele_parse import child, content_ops, frames, primitives


def _bug(number: int, why: str) -> Any:
    return pytest.mark.xfail(strict=True, reason=f"QA-B-{number}: {why}")


# ------------------------------------------------------------------------------ helpers
def _raw_page(doc: Any, content: bytes, width: float = 300, height: float = 200) -> Any:
    page = doc.new_page(width=width, height=height)
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, content)
    page.set_contents(xref)
    return page


def _form(doc: Any, content: bytes) -> int:
    xref = doc.get_new_xref()
    doc.update_object(xref, "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]/Resources<<>> >>")
    doc.update_stream(xref, content)
    return xref


def _use_forms(doc: Any, page: Any, forms: dict[str, int]) -> None:
    entries = "".join(f"/{name} {xref} 0 R" for name, xref in forms.items())
    doc.xref_set_key(page.xref, "Resources", f"<</XObject<<{entries}>>>>")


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
        blocks.append(zlib.decompress(blob[offset : offset + compressed]))
        assert len(blocks[-1]) == raw
        offset += compressed
    cols: dict[str, list[int]] = {}
    for (name, code), data in zip(primitives.COLUMNS, blocks, strict=False):
        values = array.array(code)
        values.frombytes(data)
        cols[name] = list(values)
    groups = json.loads(blocks[len(primitives.COLUMNS) + 2])
    return {"n": count, "cols": cols, "groups": groups}


# ------------------------------------------------------------------------------ MediaBox clamp
def test_qa_a_huge_media_box_clamps_a_line_the_clip_cannot_cut(tmp_path: Path) -> None:
    """The developer's own MediaBox test spells ``3e7`` (not a PDF number: the page falls back to
    Letter) so it never reaches the clamp. Here the page really is 30,000,000 pt wide: the line
    to its corner is not cut by the clip, its hundredths pass 2**31, and it must be clamped and
    flagged (fails on ``e7fd944`` with ``OverflowError``)."""
    doc = pymupdf.open()
    page = _raw_page(doc, b"0 0 m 30000000 30000000 l S 10 10 m 20 20 l S", width=200, height=200)
    doc.xref_set_key(page.xref, "MediaBox", "[0 0 30000000 30000000]")
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    path = _save(doc, tmp_path / "huge.pdf")
    assert pymupdf.open(str(path))[0].rect.width == 30_000_000  # the page really is that wide
    frame = _extract(path, [1, 2])
    assert "failed" not in _page_json(frame, 1), _page_json(frame, 1)
    assert _page_json(frame, 2)["stats"]["primitives"] == 1
    cols = _bundle(frame, 1)["cols"]
    assert 2**31 - 1 in cols["x1"] or 2**31 - 1 in cols["y1"]  # held at the i32 limit
    held = [i for i, v in enumerate(cols["x1"]) if v == 2**31 - 1]
    assert all(cols["flags"][i] & 1 for i in held)  # and flagged (bit 0: clipped / clamped)


# ------------------------------------------------------------------------------ fs merge model
_MODES = ("f", "S", "B", "b", "fS", "Sf", "f*", "fS_other", "fqS", "n")


def _fs_page(rng: random.Random) -> tuple[bytes, list[str]]:
    parts: list[str] = []
    for i in range(rng.randint(1, 8)):
        x = 10 + i * 7
        geom = rng.choice(
            [f"{x} 10 5 5 re", f"{x} 10 m {x + 3} 20 l {x + 5} 10 l", f"{x} 10 m {x + 3} 20 l"]
        )
        mode = rng.choice(_MODES)
        body = {
            "fS": f"{geom} f {geom} S",
            "Sf": f"{geom} S {geom} f",
            "fS_other": f"{geom} f {geom} {x + 1} 1 l S",
            "fqS": f"{geom} f q {geom} S Q",
            "n": f"{geom} n",
        }.get(mode, f"{geom} {mode}")
        pre = rng.choice(["", "1 0 0 rg ", "2 w ", "0 0 1 RG 3 w "])
        parts.append(f"/T{i} BMC {pre}{body} EMC")
    return " ".join(parts).encode(), parts


def test_qa_the_fill_stroke_merge_model_never_misattributes_and_stays_exact() -> None:
    """300 random pages mixing f, S, B, b, f*, f then S of the same path, of a different path,
    through ``q``, S then f, and ``n``, each path in a marked section of its own with a distinct
    x. For every page the scan must be trusted (the merge is modelled as MuPDF does it) and the
    k-th path must carry the tag of the section that drew it."""
    rng = random.Random(20261209)
    for _ in range(300):
        content, _parts = _fs_page(rng)
        doc = pymupdf.open()
        page = _raw_page(doc, content)
        scan = content_ops.scan_page(doc, page, content_ops.ScanBudget())
        paths = [
            p for p in page.get_cdrawings(extended=True) if p.get("type") in primitives.PATH_TYPES
        ]
        assert content_ops.trusted(scan, len(paths)), (content, scan.paints, len(paths))
        for k, path in enumerate(paths):
            section = round((path["rect"][0] - 10) / 7)
            assert scan.groups[scan.m[k]][1] == f"T{section}", (content, k)


# ------------------------------------------------------------------------------ nesting limits
def _chain(doc: Any, depth: int) -> Any:
    page = _raw_page(doc, b"/F0 Do\n")
    xrefs = []
    for i in range(depth):
        body = f"/F{i + 1} Do\n" if i + 1 < depth else "0 0 m 5 5 l S\n"
        xrefs.append(_form(doc, body.encode()))
    for i in range(depth - 1):
        doc.xref_set_key(xrefs[i], "Resources", f"<</XObject<</F{i + 1} {xrefs[i + 1]} 0 R>>>>")
    _use_forms(doc, page, {"F0": xrefs[0]})
    return page


def test_qa_forms_nested_to_the_depth_bound_are_exact_and_one_deeper_is_a_verdict(
    tmp_path: Path,
) -> None:
    for depth, expected in ((12, "exact"), (13, "too_complex")):
        doc = pymupdf.open()
        _chain(doc, depth)
        meta = _page_json(_extract(_save(doc, tmp_path / f"d{depth}.pdf")))
        assert (meta.get("failed") or meta["attribution"]) == expected, (depth, meta)
    deepest = _bundle(_extract(tmp_path / "d12.pdf"))
    assert deepest["groups"][1][1] == "F0"
    assert any(g[1] == "/".join(f"F{i}" for i in range(12)) for g in deepest["groups"])


def test_qa_a_form_used_many_times_and_a_form_used_by_two_parents_stay_exact(
    tmp_path: Path,
) -> None:
    doc = pymupdf.open()
    content = b"/Sym Do " * 1500 + b"/A Do /B Do"
    page = _raw_page(doc, content)
    sym = _form(doc, b"0 0 m 5 5 l S 1 1 5 5 re f")
    a = _form(doc, b"/Sym Do")
    b = _form(doc, b"/Sym Do /Sym Do")
    for xref in (a, b):
        doc.xref_set_key(xref, "Resources", f"<</XObject<</Sym {sym} 0 R>>>>")
    _use_forms(doc, page, {"Sym": sym, "A": a, "B": b})
    meta = _page_json(_extract(_save(doc, tmp_path / "many.pdf")))
    assert meta["attribution"] == "exact"
    assert meta["stats"]["primitives"] == 2 * (1500 + 1 + 2)


# ------------------------------------------------------------------------------ the overlap pass
def test_qa_a_busy_page_keeps_every_real_overlap_and_is_not_marked_cut(tmp_path: Path) -> None:
    """1,400 ordinary lines in four columns plus five lines written over others: the overlap pass
    must find exactly those five pairs and must not say it ran out of comparisons."""
    doc = pymupdf.open()
    page = doc.new_page(width=2400, height=1000)
    count = 0
    for column in range(14):
        for row in range(100):
            count += 1
            page.insert_text((10 + column * 170, 10 + row * 9.5), f"Lbl{count:04d}", fontsize=6)
    for row in (3, 17, 40, 60, 81):  # five lines over others, in column 0
        page.insert_text((10, 10 + row * 9.5), "XXXXXXX", fontsize=6)
    meta = _page_json(_extract(_save(doc, tmp_path / "busy.pdf")))
    assert meta["stats"]["lines"] == 1405, meta["stats"]
    assert "overlaps" not in meta["stats"]["truncated"]
    assert len(meta["overlaps"]) == 5


# ------------------------------------------------------------------------------ ordinary content
def test_qa_ordinary_unicode_text_and_names_pass_through_unchanged(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    font = pymupdf.Font("cjk")
    page.insert_font(fontname="cjk", fontbuffer=font.buffer)
    page.insert_text((10, 50), "配电柜 A-1 ± 15 Ω", fontname="cjk", fontsize=10)
    meta = _page_json(_extract(_save(doc, tmp_path / "text.pdf")))
    text = " ".join(line["text"] for line in meta["lines"])
    assert "配电柜" in text and "A-1" in text and "Ω" in text
    assert chr(0xFFFD) not in text and chr(0x2215) not in text


def test_qa_a_name_with_an_escaped_slash_is_one_name_and_exact(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, b"/A#2FB Do /Fm#20x Do")
    _use_forms(
        doc,
        page,
        {"A#2FB": _form(doc, b"0 0 m 3 3 l S"), "Fm#20x": _form(doc, b"0 0 m 4 4 l S")},
    )
    frame = _extract(_save(doc, tmp_path / "names.pdf"))
    assert _page_json(frame)["attribution"] == "exact"
    paths = [g[1] for g in _bundle(frame)["groups"]]
    assert f"A{chr(0x2215)}B" in paths and "Fm x" in paths


# ------------------------------------------------------------------------------ new defects
@_bug(8, "a name with non-ASCII bytes (UTF-8 escaped) is read as latin-1: the form is not found")
def test_qa8_a_form_named_with_utf8_bytes_is_followed(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, b"/#E5#9B#BE Do")
    _use_forms(doc, page, {"#E5#9B#BE": _form(doc, b"0 0 m 1 1 l S")})
    meta = _page_json(_extract(_save(doc, tmp_path / "utf8.pdf")))
    assert meta["attribution"] == "exact"
