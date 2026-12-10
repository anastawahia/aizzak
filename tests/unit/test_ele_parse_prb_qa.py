"""QA tests for INC-2 ``PR-B`` (``ele-parse`` 2.0: vector extraction and rendering).

Covers what the developer's files (``test_ele_parse_extract.py``, ``_render.py``, ``_frames.py``,
``_service.py``) leave open, for INC2-AC-3, AC-4, AC-5, the PR-B share of AC-6 and AC-7, and AC-29:

* the ``EPP1`` bundle read by an INDEPENDENT reader written from the module docstring and LLD 3.1.3
  (this is the contract PR-E consumes), not by the developer's helper;
* geometry against an oracle (four rotations, a crop box that does not start at the origin);
* determinism across processes and hash seeds (LLD 5.4);
* the frame reader under truncation, bit flips and hostile headers;
* the request contract (page list 1..8 ascending, levels, body sizes at the exact boundary);
* hostile PDFs generated in ``tmp_path`` (nothing real: every value is invented, F2-AC-20);
* refusal texts that never echo file content.

A real defect is a STRICT ``xfail`` named ``QA-B-n``; the list is in
``docs/delivery/electrical-drawings/inc-2/pr-b/test-plan.md``.
"""

from __future__ import annotations

import array
import ast
import contextlib
import hashlib
import http.client
import json
import os
import random
import socket
import struct
import subprocess
import sys
import threading
import time
import unicodedata
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from services.ele_parse import (
    SERVICE_VERSION,
    app,
    child,
    content_ops,
    contract,
    frames,
    primitives,
    render,
    sandbox,
)

ROOT = Path(__file__).resolve().parents[2]
SERVICE = ROOT / "services" / "ele_parse"
FONT = pymupdf.Font("cjk").buffer
WS_ID = "00000000-0000-4000-8000-000000000001"
DOC_ID = "00000000-0000-4000-8000-000000000002"
FILE = f"{WS_ID}/{DOC_ID}.pdf"
MARKER = "ZZMARKER7431"


def _bug(number: int, why: str) -> Any:
    return pytest.mark.xfail(strict=True, reason=f"QA-B-{number}: {why}")


# ------------------------------------------------------------------------------ helpers
def _save(doc: Any, path: Path) -> Path:
    doc.save(str(path))
    doc.close()
    return path


def _raw_page(doc: Any, content: bytes, width: float = 300, height: float = 200) -> Any:
    page = doc.new_page(width=width, height=height)
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, content)
    page.set_contents(xref)
    return page


def _form(doc: Any, content: bytes, resources: str = "") -> int:
    xref = doc.get_new_xref()
    doc.update_object(
        xref, f"<</Type/XObject/Subtype/Form/BBox[0 0 300 200]/Resources<<{resources}>> >>"
    )
    doc.update_stream(xref, content)
    return xref


def _extract(path: Path, pages: list[int] | None = None) -> frames.Frame:
    answer = child.handle({"op": "extract", "path": str(path), "pages": pages or [1]})
    assert isinstance(answer, bytes), answer
    return frames.decode(answer)


def _page_json(frame: frames.Frame, number: int = 1) -> dict[str, Any]:
    part = next(p for p in frame.parts if p.page == number and p.kind == "page_json")
    result: dict[str, Any] = json.loads(part.data)
    return result


def _bundle_part(frame: frames.Frame, number: int = 1) -> bytes:
    return next(p for p in frame.parts if p.page == number and p.kind == "primitives").data


# The column table of LLD 3.1.3, written out here on purpose: name, struct code, width in bytes.
LLD_COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("kind", "B", 1),
    ("seq", "I", 4),
    ("item", "H", 2),
    ("x0", "i", 4),
    ("y0", "i", 4),
    ("x1", "i", 4),
    ("y1", "i", 4),
    ("cx0", "i", 4),
    ("cy0", "i", 4),
    ("cx1", "i", 4),
    ("cy1", "i", 4),
    ("style", "H", 2),
    ("layer", "H", 2),
    ("xobject", "H", 2),
    ("mc", "H", 2),
    ("line", "I", 4),
    ("flags", "H", 2),
)


def read_epp1(blob: bytes) -> dict[str, Any]:
    """An EPP1 reader written from the module docstring alone: it bounds every decompression by
    the declared raw length, as PR-E must."""
    assert len(blob) >= 28
    magic, version, n, n_styles, n_layers, n_groups, n_blocks = struct.unpack_from(
        "<4sIIIIII", blob
    )
    assert magic == b"EPP1" and version == 1
    assert n_blocks == len(LLD_COLUMNS) + 3
    sizes = [struct.unpack_from("<II", blob, 28 + 8 * i) for i in range(n_blocks)]
    offset = 28 + 8 * n_blocks
    assert offset + sum(comp for _raw, comp in sizes) == len(blob)  # nothing before, nothing after
    blocks: list[bytes] = []
    for raw, comp in sizes:
        inflater = zlib.decompressobj()
        data = inflater.decompress(blob[offset : offset + comp], raw + 1)
        assert len(data) == raw and inflater.eof and inflater.unused_data == b""
        blocks.append(data)
        offset += comp
    columns: dict[str, list[int]] = {}
    for (name, code, width), (raw, _comp), data in zip(LLD_COLUMNS, sizes, blocks, strict=False):
        assert raw == n * width, name
        values = array.array(code)
        assert values.itemsize == width, name
        values.frombytes(data)
        if sys.byteorder == "big":
            values.byteswap()
        columns[name] = list(values)
    styles, layers, groups = (json.loads(b) for b in blocks[len(LLD_COLUMNS) :])
    assert (len(styles), len(layers), len(groups)) == (n_styles, n_layers, n_groups)
    return {"n": n, "cols": columns, "styles": styles, "layers": layers, "groups": groups}


def _rows(parsed: dict[str, Any]) -> list[dict[str, int]]:
    cols = parsed["cols"]
    return [{name: cols[name][i] for name in cols} for i in range(parsed["n"])]


# ------------------------------------------------------------------------------ AC-3: the bundle
def _forms_pdf(tmp_path: Path) -> Path:
    doc = pymupdf.open()
    page = _raw_page(
        doc,
        b"/Tag BDC 10 10 m 100 10 l S EMC\n"
        b"q 0.5 w [3 2] 0 d 10 30 m 100 30 l S Q\n"
        b"20 40 60 30 re f\n"
        b"10 100 m 30 80 60 120 90 100 c S\n"
        b"/F Do\nq 1 0 0 1 150 0 cm /F Do Q\n",
    )
    form = _form(doc, b"0 0 m 20 0 l 20 20 l h S")
    doc.xref_set_key(page.xref, "Resources", f"<</XObject<</F {form} 0 R>>>>")
    return _save(doc, tmp_path / "forms.pdf")


def test_ac3_an_independent_reader_decodes_the_bundle_exactly_as_the_docstring_says(
    tmp_path: Path,
) -> None:
    frame = _extract(_forms_pdf(tmp_path))
    meta = _page_json(frame)
    parsed = read_epp1(_bundle_part(frame))
    assert parsed["n"] == meta["stats"]["primitives"] > 0
    assert meta["attribution"] == "exact"
    rows = _rows(parsed)
    assert {r["kind"] for r in rows} <= {1, 2, 3, 4, 5}
    assert all(
        r["flags"] < 32 and r["line"] == 0 for r in rows
    )  # five flag bits; no text lines yet
    assert all(r["style"] < len(parsed["styles"]) for r in rows)
    assert all(r["layer"] < len(parsed["layers"]) for r in rows)
    assert all(max(r["xobject"], r["mc"]) < len(parsed["groups"]) for r in rows)
    assert parsed["layers"][0] == "" and parsed["groups"][0] == ["", ""]
    assert all(len(style) == 7 for style in parsed["styles"])
    # a primitive is named by (seq, item): the pair is unique inside a page, closed markers too
    pairs = [(r["seq"], r["item"]) for r in rows]
    assert len(pairs) == len(set(pairs))
    # the marked-content and Form XObject columns point into the same group table
    kinds = {parsed["groups"][r["xobject"]][0] for r in rows if r["xobject"]}
    assert kinds == {"x"}
    assert {parsed["groups"][r["mc"]][0] for r in rows if r["mc"]} == {"m"}
    assert (
        sum(1 for r in rows if r["xobject"]) == 4 * 2
    )  # 2 invocations x (3 lines + the closed marker)


def test_ac3_the_docstring_and_the_code_describe_the_same_bundle() -> None:
    doc = primitives.__doc__ or ""
    assert '"EPP1" | u32 version (1) | u32 n | u32 n_styles | u32 n_layers | u32 n_groups' in doc
    assert "u32 n_blocks" in doc and "17 columns" in doc
    assert primitives._HEAD.format == "<4sIIIIII" and primitives._HEAD.size == 28
    assert primitives._BLOCK.format == "<II"
    assert [(n, c) for n, c, _w in LLD_COLUMNS] == list(primitives.COLUMNS)
    assert len(primitives.COLUMNS) == 17
    # the widths the LLD gives are the platform's item sizes: a reader can rely on them
    assert all(array.array(code).itemsize == width for _n, code, width in LLD_COLUMNS)


def test_ac3_an_empty_page_is_a_valid_bundle(tmp_path: Path) -> None:
    doc = pymupdf.open()
    doc.new_page(width=200, height=100)
    parsed = read_epp1(_bundle_part(_extract(_save(doc, tmp_path / "e.pdf"))))
    assert parsed["n"] == 0 and parsed["styles"] == [] and parsed["layers"] == [""]


# ------------------------------------------------------------------------------ AC-3: geometry
CROP = (100.0, 440.0, 420.0, 700.0)  # user space, y up: the page's CropBox
_CONTENT = b"2 w 150 600 m 250 500 l S\n300 480 60 40 re S\n150 460 m 170 520 210 440 240 500 c S\n"


def _display(point: tuple[float, float], rotation: int) -> tuple[float, float]:
    """The oracle: user space -> the displayed page, from the PDF rules and not from the code."""
    cx0, cy0, cx1, cy1 = CROP
    width, height = cx1 - cx0, cy1 - cy0
    u, v = point[0] - cx0, cy1 - point[1]
    return {
        0: (u, v),
        90: (height - v, u),
        180: (width - u, height - v),
        270: (v, width - u),
    }[rotation]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_ac3_coordinates_match_an_oracle_for_every_rotation_with_an_offset_crop_box(
    tmp_path: Path, rotation: int
) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, _CONTENT, 600, 800)
    page.set_cropbox(pymupdf.Rect(100, 100, 420, 360))
    page.set_rotation(rotation)
    parsed = read_epp1(_bundle_part(_extract(_save(doc, tmp_path / f"r{rotation}.pdf"))))
    line, rect, curve = _rows(parsed)
    assert [r["kind"] for r in (line, rect, curve)] == [1, 3, 2]

    def at(row: dict[str, int], a: str, b: str) -> tuple[float, float]:
        return row[a] / 100, row[b] / 100

    def same(got: tuple[float, float], want: tuple[float, float]) -> bool:
        return abs(got[0] - want[0]) <= 0.01 and abs(got[1] - want[1]) <= 0.01

    assert same(at(line, "x0", "y0"), _display((150, 600), rotation))
    assert same(at(line, "x1", "y1"), _display((250, 500), rotation))
    corners = [_display(p, rotation) for p in ((300, 480), (360, 520))]
    low = (min(c[0] for c in corners), min(c[1] for c in corners))
    high = (max(c[0] for c in corners), max(c[1] for c in corners))
    assert same(at(rect, "x0", "y0"), low) and same(at(rect, "x1", "y1"), high)
    assert same(at(curve, "x0", "y0"), _display((150, 460), rotation))
    assert same(at(curve, "x1", "y1"), _display((240, 500), rotation))
    assert same(at(curve, "cx0", "cy0"), _display((170, 520), rotation))
    assert same(at(curve, "cx1", "cy1"), _display((210, 440), rotation))
    assert all(r["flags"] & contract.FLAG_CLIPPED == 0 for r in (line, rect, curve))


@pytest.mark.parametrize("rotation", [0, 270])
def test_ac3_what_leaves_the_page_is_cut_flagged_or_dropped(tmp_path: Path, rotation: int) -> None:
    doc = pymupdf.open()
    page = _raw_page(
        doc,
        b"250 100 100 40 re S\n"  # a rectangle across the right edge
        b"290 150 m 350 150 l S\n"  # a line across it
        b"500 10 m 600 90 l S\n"  # a line wholly outside
        b"280 60 m 340 60 320 90 290 80 c S\n"  # a curve across it: kept whole
        b"10 10 m 40 10 l S\n",  # one fully inside, no flag
    )
    page.set_rotation(rotation)
    rows = _rows(read_epp1(_bundle_part(_extract(_save(doc, tmp_path / f"c{rotation}.pdf")))))
    by_kind = {r["kind"]: r for r in rows if r["kind"] in (2, 3)}
    assert len(rows) == 4  # the outside line is dropped
    width, height = (300.0, 200.0) if rotation == 0 else (200.0, 300.0)
    rect = by_kind[3]
    assert rect["flags"] & contract.FLAG_CLIPPED
    assert min(rect["x0"], rect["x1"]) >= 0 and max(rect["x0"], rect["x1"]) <= width * 100
    assert min(rect["y0"], rect["y1"]) >= 0 and max(rect["y0"], rect["y1"]) <= height * 100
    curve = by_kind[2]
    assert curve["flags"] & contract.FLAG_CLIPPED  # flagged, and its controls stay as they were
    assert max(curve["x0"], curve["x1"], curve["cx0"], curve["cx1"]) > 0
    inside = [r for r in rows if r["kind"] == 1 and not r["flags"] & contract.FLAG_CLIPPED]
    cut = [r for r in rows if r["kind"] == 1 and r["flags"] & contract.FLAG_CLIPPED]
    assert len(inside) == 1 and len(cut) == 1
    for r in cut:
        assert min(r["x0"], r["x1"]) >= 0 and max(r["x0"], r["x1"]) <= width * 100


# ------------------------------------------------------------------------------ AC-3: determinism
def _dense_pdf(tmp_path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    rnd = random.Random(7)
    for i in range(120):
        x, y = rnd.uniform(20, 800), rnd.uniform(20, 560)
        page.draw_circle((x, y), 5, width=0.5 + (i % 5) * 0.25)
        page.draw_rect(pymupdf.Rect(x, y, x + 10, y + 6), fill=(0.9, 0.9, 0.9) if i % 2 else None)
        page.insert_text((x, y + 14), f"-K{i}", fontsize=6 + (i % 4))
    page.draw_bezier((10, 10), (100, 50), (200, 0), (300, 40))
    page.insert_link(
        {"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(5, 5, 60, 20), "uri": "https://x.invalid/"}
    )
    return _save(doc, tmp_path / "dense.pdf")


def _child_blob(request: dict[str, Any], memory: int, seed: str) -> bytes:
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(ROOT), "PYTHONHASHSEED": seed}
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "services.ele_parse.child",
            "--memory-mb",
            str(memory),
            "--cpu-seconds",
            "60",
        ],
        input=json.dumps(request).encode(),
        capture_output=True,
        env=env,
        cwd=ROOT,
        check=True,
    )
    return done.stdout


def test_ac3_ac7_two_processes_under_different_hash_seeds_give_the_same_bytes(
    tmp_path: Path,
) -> None:
    pdf = _dense_pdf(tmp_path)
    seen: set[tuple[str, str, str]] = set()
    for seed in ("0", "1", "random"):
        blob = _child_blob({"op": "extract", "path": str(pdf), "pages": [1]}, 1536, seed)
        frame = frames.decode(blob)
        meta = json.loads(frame.parts[0].data)
        meta["stats"]["extract_ms"] = 0  # the one timing field: deviation 2 of the developer
        tiles = _child_blob(
            {"op": "render", "path": str(pdf), "page": 1, "levels": [0, 1]}, 1024, seed
        )
        seen.add(
            (
                hashlib.sha256(frame.parts[1].data).hexdigest(),
                hashlib.sha256(json.dumps(meta, sort_keys=True).encode()).hexdigest(),
                hashlib.sha256(tiles).hexdigest(),
            )
        )
    assert len(seen) == 1


def test_ac3_the_only_field_of_page_json_that_changes_between_runs_is_a_timing(
    tmp_path: Path,
) -> None:
    pdf = _dense_pdf(tmp_path)
    first, second = (_page_json(_extract(pdf)) for _ in range(2))
    for meta in (first, second):
        meta["stats"]["extract_ms"] = 0
    assert first == second
    assert first["stats"]["recognize_ms"] == 0


# ------------------------------------------------------------------------------ AC-4
@pytest.mark.parametrize(("rotation", "angle"), [(0, 0.0), (90, 270.0), (180, 180.0), (270, 90.0)])
def test_ac4_the_text_angle_follows_the_pages_rotation(
    tmp_path: Path, rotation: int, angle: float
) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_font("F", fontbuffer=FONT)
    page.insert_text((50, 100), "=A1+P2-K5.3/7", fontname="F", fontsize=14)
    page.set_rotation(rotation)
    meta = _page_json(_extract(_save(doc, tmp_path / f"t{rotation}.pdf")))
    (line,) = meta["lines"]
    assert line["text"] == "=A1+P2-K5.3/7"  # one identifier, never split at = + - . /
    assert line["angle"] == angle and meta["spans"][0]["angle"] == angle
    assert line["method"] == "vector_text" and line["source"] == "native" and line["conf"] == 1.0


def test_ac4_hidden_characters_are_dropped_counted_and_never_emitted(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=100)
    page.insert_font("F", fontbuffer=FONT)
    page.insert_text((20, 50), "-K5\u200b=A1\u202e+P2\u2063", fontname="F", fontsize=12)
    meta = _page_json(_extract(_save(doc, tmp_path / "h.pdf")))
    assert [line["text"] for line in meta["lines"]] == ["-K5=A1+P2"]
    assert meta["stats"]["hidden_characters"] == 3
    blob = json.dumps(meta, ensure_ascii=False)
    assert not any(unicodedata.category(c) in ("Cc", "Cf") for c in blob)


def test_ac4_a_tag_next_to_chinese_text_stays_whole(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=100)
    page.insert_font("F", fontbuffer=FONT)
    page.insert_text((20, 50), "\u65ad\u8def\u5668 =A1+P2-X1.14", fontname="F", fontsize=12)
    (line,) = _page_json(_extract(_save(doc, tmp_path / "z.pdf")))["lines"]
    assert "=A1+P2-X1.14" in line["text"] and line["text"].startswith("\u65ad\u8def\u5668")


def test_ac4_the_character_cap_is_flagged_and_the_page_stays_readable(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=3000, height=700)
    page.insert_font("F", fontbuffer=FONT)
    for row in range(60):
        page.insert_text((5, 10 + row * 10), "B" * 500, fontname="F", fontsize=2)
    meta = _page_json(_extract(_save(doc, tmp_path / "many.pdf")))
    assert sum(len(s["chars"]) for s in meta["spans"]) <= 20_000
    assert "chars" in meta["stats"]["truncated"] and len(meta["lines"]) == 60
    assert all(len(line["text"]) == 500 for line in meta["lines"])  # the text itself is whole


# ------------------------------------------------------------------------------ AC-5
def _links_pdf(tmp_path: Path) -> Path:
    doc = pymupdf.open()
    doc.new_page(width=300, height=200)
    doc.new_page(width=300, height=200)
    first = doc[0]

    def box(i: int) -> Any:
        return pymupdf.Rect(10, 10 + 20 * i, 50, 25 + 20 * i)

    first.insert_link({"kind": pymupdf.LINK_URI, "from": box(0), "uri": "javascript:app.alert(1)"})
    first.insert_link({"kind": pymupdf.LINK_URI, "from": box(1), "uri": "file:///etc/passwd"})
    first.insert_link({"kind": pymupdf.LINK_URI, "from": box(2), "uri": "http://169.254.169.254/x"})
    first.insert_link({"kind": pymupdf.LINK_NAMED, "from": box(3), "name": "next"})
    first.insert_link(
        {"kind": pymupdf.LINK_GOTO, "from": box(4), "page": 1, "to": pymupdf.Point(5, 6)}
    )
    return _save(pymupdf.open("pdf", doc.tobytes()), tmp_path / "hostile-links.pdf")


def test_ac5_hostile_link_targets_are_read_as_text_and_nothing_is_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = _links_pdf(tmp_path)

    def forbidden(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("a link target must never be followed")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(subprocess.Popen, "__init__", forbidden)
    monkeypatch.setattr(os, "system", forbidden)
    links = _page_json(_extract(pdf))["links"]
    assert [(link["kind"], link["dest"]) for link in links] == [
        ("uri", "javascript:app.alert(1)"),
        ("launch", "/etc/passwd"),  # MuPDF reads a file: URI as a launch target
        ("uri", "http://169.254.169.254/x"),
        ("named", "next"),
        ("goto", None),
    ]
    assert links[-1]["page"] == 2 and links[-1]["to"] == [5.0, 6.0]
    assert {link["kind"] for link in links} <= {"goto", "named", "uri", "launch"}


def test_ac5_strings_that_come_from_the_file_are_cleaned_and_bounded(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    doc.new_page(width=300, height=200)
    page = doc[0]
    page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": pymupdf.Rect(10, 10, 50, 25),
            "uri": "http://x.invalid/\u202e\u200bpath\n" + "z" * 700,
        }
    )
    page.add_freetext_annot(pymupdf.Rect(60, 60, 200, 100), "hi\u202e\x07 " + "w" * 3000)
    ink = page.add_ink_annot([[(10, 160), (40, 170), (80, 160)]])
    ink.set_info(content="\u202eink\x00note")
    doc.set_toc([[1, "T\u202e\u200bitle\n" + "x" * 1000, 1], [2, "sub", 2], [1, "\u0641\u0647", 1]])
    meta = _page_json(_extract(_save(pymupdf.open("pdf", doc.tobytes()), tmp_path / "meta.pdf")))
    texts = (
        [link["dest"] for link in meta["links"]]
        + [a["text"] for a in meta["annotations"]]
        + [o["title"] for o in meta["outline"]]
    )
    assert texts and all(not any(unicodedata.category(c) in ("Cc", "Cf") for c in t) for t in texts)
    assert max(len(link["dest"]) for link in meta["links"]) == 512
    assert max(len(a["text"]) for a in meta["annotations"]) == 1024
    assert max(len(o["title"]) for o in meta["outline"]) == 256
    assert [o["level"] for o in meta["outline"]] == [1, 2, 1]


def test_ac5_a_link_into_another_file_is_not_a_goto_of_this_document(tmp_path: Path) -> None:
    doc = pymupdf.open()
    doc.new_page(width=300, height=200)
    doc.new_page(width=300, height=200)
    doc[0].insert_link(
        {
            "kind": pymupdf.LINK_GOTOR,
            "from": pymupdf.Rect(10, 10, 50, 25),
            "file": "other.pdf",
            "page": 1,
            "to": pymupdf.Point(1, 2),
        }
    )
    (link,) = _page_json(_extract(_save(pymupdf.open("pdf", doc.tobytes()), tmp_path / "r.pdf")))[
        "links"
    ]
    assert link["kind"] != "goto" or link["page"] is None


# ------------------------------------------------------------------------------ AC-6 (B part)
def _flate(size: int) -> bytes:
    return zlib.compress(b" " * size, 1)


def _page_with_stream(doc: Any, stream: bytes, filters: str | None = None) -> Any:
    page = doc.new_page(width=300, height=200)
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, stream, compress=False)
    if filters:
        doc.xref_set_key(xref, "Filter", filters)
    page.set_contents(xref)
    return page


@pytest.fixture
def stage(tmp_path: Path) -> Path:
    root = tmp_path / "stage"
    (root / WS_ID).mkdir(parents=True)
    return root


@pytest.fixture
def server(stage: Path) -> Iterator[tuple[app.EleParseServer, int]]:
    srv = app.make_server(app.Config(stage_root=stage, port=0, max_children=2), host="127.0.0.1")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield srv, srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _call(port: int, path: str, body: bytes, headers: dict[str, str] | None = None) -> Any:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    try:
        conn.request("POST", path, body, {"Content-Type": "application/json", **(headers or {})})
        response = conn.getresponse()
        return response.status, response.read(), response
    finally:
        conn.close()


def _body(**over: Any) -> bytes:
    return json.dumps(
        {"file": FILE, "pages": [1], "recognize": False, "options": {}, **over}
    ).encode()


def test_ac6_a_real_child_judges_a_page_past_the_content_cap_and_serves_its_neighbour(
    server: Any, stage: Path
) -> None:
    doc = pymupdf.open()
    _page_with_stream(
        doc, _flate(70 * 1024 * 1024), "/FlateDecode"
    )  # 70 MiB decoded, a few hundred KB on disk
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    doc.set_metadata({"title": MARKER})
    path = stage / WS_ID / f"{DOC_ID}.pdf"
    doc.save(str(path))
    assert path.stat().st_size < 1_000_000
    started = time.monotonic()
    status, data, _ = _call(server[1], "/v1/documents/extract", _body(pages=[1, 2]))
    assert status == 200 and time.monotonic() - started < 60
    frame = frames.decode(data)
    assert [(p.page, p.kind) for p in frame.parts] == [
        (1, "page_json"),
        (2, "page_json"),
        (2, "primitives"),
    ]
    assert _page_json(frame, 1) == {"page_no": 1, "failed": "too_complex"}
    assert _page_json(frame, 2)["stats"]["primitives"] == 1
    assert MARKER.encode() not in data


def test_ac6_a_decompression_bomb_in_a_filter_chain_is_a_page_verdict_or_a_507(
    stage: Path,
) -> None:
    doc = pymupdf.open()
    twice = zlib.compress(zlib.compress(b" " * (192 * 1024 * 1024), 9), 9)  # a few hundred bytes
    _page_with_stream(doc, twice, "[/FlateDecode /FlateDecode]")
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    path = stage / WS_ID / f"{DOC_ID}.pdf"
    doc.save(str(path))
    op = sandbox.OP_LIMITS["extract"]
    try:
        blob = sandbox.run_child_frame(
            {"op": "extract", "path": str(path), "pages": [1, 2]},
            timeout_s=60,
            limits=op.limits_for(60),
            answer_bytes=op.answer_bytes,
        )
    except contract.ContractError as exc:
        assert exc.status == 507, (exc.status, exc.code)  # the memory path of LLD 3.1.6
        return
    assert _page_json(frames.decode(blob), 1).get("failed") == "too_complex"


def test_ac6_a_curve_with_absurd_control_points_does_not_crash_the_page(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _raw_page(doc, b"10 10 m 30000000 5 20 40000000 50 50 c S")
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    answer = child.handle(
        {"op": "extract", "path": str(_save(doc, tmp_path / "far.pdf")), "pages": [1, 2]}
    )
    assert isinstance(answer, bytes)
    assert _page_json(frames.decode(answer), 2)["stats"]["primitives"] == 1


def test_ac6_far_away_lines_and_rectangles_are_cut_not_overflowed(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _raw_page(
        doc,
        b"-1e10 -1e10 m 1e10 1e10 l S 1e10 1e10 5 5 re f 0 0 3e9 3e9 re f "
        b"0 0 m 1000000000 1000000000 l S",
    )
    parsed = read_epp1(_bundle_part(_extract(_save(doc, tmp_path / "far.pdf"))))
    assert parsed["n"] > 0
    assert all(abs(v) <= 30_000 for name in ("x0", "x1") for v in parsed["cols"][name])


def test_ac6_distinct_styles_are_interned_in_constant_time() -> None:
    table = primitives.Interned()
    started = time.process_time()
    for i in range(20_000):
        primitives._intern(table, [round(0.001 + i * 0.0001, 4), 0, -1, "[] 0", 0, 0, 1.0])
    assert len(table) == 20_000
    assert time.process_time() - started < 0.5  # linear: ~10 ms; quadratic: about 2 s


def test_ac6_the_scan_reads_at_most_the_decoded_content_budget_in_total(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, b"/F Do\n" * 400)  # one 300 KiB blank form, invoked 400 times
    form = _form(doc, b" " * (300 * 1024))
    doc.xref_set_key(page.xref, "Resources", f"<</XObject<</F {form} 0 R>>>>")
    pdf = pymupdf.open("pdf", doc.tobytes())
    scanned = 0
    real = content_ops._tokens

    def counting(data: bytes) -> Any:
        nonlocal scanned
        scanned += len(data)
        return real(data)

    monkeypatch.setattr(content_ops, "_tokens", counting)
    budget = primitives.ExtractBudget()
    with contextlib.suppress(primitives.TooComplex):
        primitives.build(pdf, pdf[0], budget)
    assert scanned <= budget.scan.max_content_bytes  # 120 MB were scanned


def test_ac6_the_answer_cap_is_enforced_on_the_real_child(tmp_path: Path) -> None:
    pdf = _dense_pdf(tmp_path)
    op = sandbox.OP_LIMITS["extract"]
    started = time.monotonic()
    with pytest.raises(contract.ContractError) as raised:
        sandbox.run_child_frame(
            {"op": "extract", "path": str(pdf), "pages": [1]},
            timeout_s=60,
            limits=op.limits_for(60),
            answer_bytes=2_000,  # the real answer is ~40 KB
        )
    assert (raised.value.status, raised.value.code) == (500, "parse_error")
    assert time.monotonic() - started < 30


def test_ac6_a_real_render_child_fits_a_64_megapixel_page_in_its_memory_limit(
    tmp_path: Path,
) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=14400, height=14400)
    page.draw_rect(pymupdf.Rect(100, 100, 14000, 14000), fill=(0.5, 0.5, 0.5))
    path = _save(doc, tmp_path / "huge.pdf")
    op = sandbox.OP_LIMITS["render"]
    blob = sandbox.run_child_frame(
        {"op": "render", "path": str(path), "page": 1, "levels": [2]},
        timeout_s=op.timeout_for(1),
        limits=op.limits_for(op.timeout_for(1)),
        answer_bytes=op.answer_bytes,
    )
    frame = frames.decode(blob, max_bytes=frames.MAX_RENDER_ANSWER)
    (level,) = frame.header["levels"]
    assert level["width"] * level["height"] <= render.MAX_PIXELS
    assert level["dpi"] < 200 and level["scale"] > 0  # lowered, and the header says so
    assert level["cols"] * level["rows"] == len(frame.parts) <= frames.MAX_PARTS


# ------------------------------------------------------------------------------ AC-7
def test_ac7_a_page_that_fits_the_cap_keeps_the_exact_dpi_and_the_grid_is_complete(
    tmp_path: Path,
) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=2384, height=3370)  # A0 portrait: ~62 MP at 200 dpi, under the cap
    page.draw_line((10, 10), (2000, 3000), width=4)
    path = _save(doc, tmp_path / "a0.pdf")
    answer = child.handle({"op": "render", "path": str(path), "page": 1, "levels": [2]})
    assert isinstance(answer, bytes)
    frame = frames.decode(answer, max_bytes=frames.MAX_RENDER_ANSWER)
    (level,) = frame.header["levels"]
    assert level["dpi"] == 200.0 and level["scale"] == round(200 / 72, 6)
    assert level["width"] * level["height"] <= render.MAX_PIXELS
    assert frame.header["tile"] == 1024
    names = {p.name for p in frame.parts}
    assert names == {
        f"L2/r{r:03d}c{c:03d}.png" for r in range(level["rows"]) for c in range(level["cols"])
    }
    assert all(len(p.data) <= frames.MAX_TILE_BYTES for p in frame.parts)
    sizes = {pymupdf.Pixmap(p.data).width for p in frame.parts}
    assert max(sizes) == 1024 and level["cols"] == -(-level["width"] // 1024)


@pytest.mark.parametrize("rotation", [90, 270])
def test_ac7_a_turned_page_swaps_the_tile_grid_and_stays_deterministic(
    tmp_path: Path, rotation: int
) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=1200, height=400)
    page.draw_line((10, 10), (1100, 300), width=3)
    page.set_rotation(rotation)
    path = _save(doc, tmp_path / "t.pdf")
    request = {"op": "render", "path": str(path), "page": 1, "levels": [0, 1]}
    first, second = (child.handle(dict(request)) for _ in range(2))
    assert isinstance(first, bytes) and first == second
    levels = {lv["level"]: lv for lv in frames.decode(first).header["levels"]}
    assert levels[1]["width"] < levels[1]["height"]  # 400 wide, 1200 tall once turned
    assert levels[0]["width"] * 2 in range(levels[1]["width"] - 1, levels[1]["width"] + 2)


# ------------------------------------------------------------------------------ frames
def _sample_frame() -> bytes:
    parts = [
        frames.Part(1, "page_json", "p1.json", b'{"page_no":1}'),
        frames.Part(1, "primitives", "p1.epp1", b"EPP1" + bytes(40)),
        frames.Part(1, "tile", "L0/r000c000.png", b"\x89PNG" + bytes(30)),
    ]
    return frames.encode("render", parts, "2.0.0", {"levels": [], "tile": 1024, "page": 1})


def test_frames_every_truncation_of_a_frame_is_refused_with_the_frame_error_alone() -> None:
    blob = _sample_frame()
    for cut in range(len(blob)):
        with pytest.raises(frames.FrameError):
            frames.decode(blob[:cut])
    assert frames.decode(blob).parts


def test_frames_random_damage_is_a_frame_error_or_a_frame_that_still_verifies() -> None:
    blob = _sample_frame()
    rnd = random.Random(20261209)
    for _ in range(600):
        damaged = bytearray(blob)
        for _flip in range(rnd.choice((1, 1, 2, 4))):
            damaged[rnd.randrange(len(damaged))] = rnd.randrange(256)
        try:
            frame = frames.decode(bytes(damaged))
        except frames.FrameError:
            continue
        for part in frame.parts:  # a header edit that survived still describes its bytes
            assert part.name and len(part.data) <= frames.KIND_LIMITS[part.kind]


def _forged(header: dict[str, Any], body: bytes = b"") -> bytes:
    head = json.dumps(header).encode()
    return frames.MAGIC + struct.pack(">I", len(head)) + head + body


def _entry(**over: Any) -> dict[str, Any]:
    data = b"{}"
    entry = {
        "page": 1,
        "kind": "page_json",
        "name": "p1.json",
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    return {**entry, **over}


@pytest.mark.parametrize(
    "entry",
    [
        _entry(name="../p1.json"),
        _entry(name="/etc/passwd"),
        _entry(name="a//b.json"),
        _entry(name="a/./b.json"),
        _entry(name="a\\b.json"),
        _entry(name="a\x00b.json"),
        _entry(name="a/b/c/d.json"),
        _entry(name="x" * 65),
        _entry(name=".hidden"),
        _entry(name=""),
        _entry(name="\u0661.json"),
        _entry(bytes=-1),
        _entry(bytes=True),
        _entry(bytes=2.0),
        _entry(bytes=10**30),
        _entry(bytes=frames.MAX_PAGE_JSON_BYTES_V2 + 1),
        _entry(sha256=hashlib.sha256(b"{}").hexdigest().upper()),
        _entry(sha256="0" * 64),
        _entry(sha256=None),
        _entry(page=True),
        _entry(page="1"),
        _entry(kind="scan"),
        _entry(kind=["tile"]),
    ],
)
def test_frames_a_forged_entry_is_refused(entry: dict[str, Any]) -> None:
    header = {"schema": 2, "op": "extract", "service_version": "x", "parts": [entry]}
    with pytest.raises(frames.FrameError):
        frames.decode(_forged(header, b"{}"))


@pytest.mark.parametrize(
    "header",
    [
        {"schema": 1, "op": "extract", "parts": []},
        {"schema": 2, "op": "scan", "parts": []},
        {"schema": 2, "op": "extract", "parts": {}},
        {"schema": 2, "op": "extract", "parts": ["x"]},
        {"schema": 2, "op": "extract", "parts": [_entry()] * (frames.MAX_PARTS + 1)},
        [],
    ],
)
def test_frames_a_forged_header_is_refused(header: Any) -> None:
    with pytest.raises(frames.FrameError):
        frames.decode(_forged(header, b"{}" * (frames.MAX_PARTS + 1)))


def test_frames_the_reader_bounds_what_a_header_may_claim() -> None:
    with pytest.raises(frames.FrameError):  # a header length past the bound, with no header
        frames.decode(frames.MAGIC + struct.pack(">I", frames.MAX_HEADER_BYTES + 1))
    with pytest.raises(frames.FrameError):  # a header longer than the rest of the blob
        frames.decode(frames.MAGIC + struct.pack(">I", 500) + b"{}")
    with pytest.raises(frames.FrameError):  # bytes after the last part
        frames.decode(_forged({"schema": 2, "op": "extract", "parts": []}, b"x"))
    with pytest.raises(frames.FrameError):  # a huge declared length never allocates
        frames.decode(_forged({"schema": 2, "op": "extract", "parts": [_entry(bytes=2**40)]}))
    with pytest.raises(frames.FrameError):
        frames.decode(frames.MAGIC, max_bytes=2)
    with pytest.raises(frames.FrameError):
        frames.decode(b"EPF2" + bytes(8))


def test_frames_the_writer_keeps_the_header_under_its_bound_and_the_keys_sorted() -> None:
    parts = [
        frames.Part(1, "tile", f"L2/r{i // 40:03d}c{i % 40:03d}.png", b"x") for i in range(320)
    ]
    blob = frames.encode("render", parts, "2.0.0")
    (head_len,) = struct.unpack_from(">I", blob, 4)
    assert head_len < frames.MAX_HEADER_BYTES
    header = json.loads(blob[8 : 8 + head_len])
    assert list(header) == sorted(header) and len(header["parts"]) == 320
    with pytest.raises(frames.FrameError):
        frames.encode("render", [*parts, frames.Part(1, "tile", "x.png", b"x")], "2.0.0")


# ------------------------------------------------------------------------------ the contract
@pytest.mark.parametrize(
    "pages",
    [
        [],
        list(range(1, 10)),
        [1, 1],
        [2, 1],
        [1, 3, 2],
        [0],
        [-1],
        [1.0],
        ["1"],
        [True],
        [None],
        [[1]],
        [1_000_001],
        "1",
        None,
        {"1": 1},
    ],
)
def test_contract_extract_refuses_a_bad_page_list(pages: Any) -> None:
    with pytest.raises(contract.ContractError) as raised:
        contract.parse_extract({"file": FILE, "pages": pages})
    assert raised.value.status == 422 and raised.value.code == "bad_range"


def test_contract_extract_accepts_the_edges() -> None:
    assert contract.parse_extract({"file": FILE, "pages": list(range(1, 9))}).pages == tuple(
        range(1, 9)
    )
    assert contract.parse_extract({"file": FILE, "pages": [1_000_000]}).pages == (1_000_000,)
    big = contract.parse_extract({"file": FILE, "pages": [5], "options": {"lines": {"a": 1e9}}})
    assert big.lines == {"a": 1e9} and big.angles == (0, 90) and big.recognize is False


@pytest.mark.parametrize(
    "extra",
    [
        {"recognize": 1},
        {"recognize": "true"},
        {"options": []},
        {"options": {"scan": {}}},
        {"options": {"lines": []}},
        {"options": {"lines": {"a": True}}},
        {"options": {"lines": {"a": "1"}}},
        {"options": {"lines": {"a": float("nan")}}},
        {"options": {"lines": {"a": float("inf")}}},
        {"options": {"lines": {"a": 1e9 + 1}}},
        {"options": {"lines": {"k" * 65: 1}}},
        {"options": {"lines": {f"k{i}": 1 for i in range(65)}}},
        {"options": {"angles": []}},
        {"options": {"angles": list(range(9))}},
        {"options": {"angles": [360]}},
        {"options": {"angles": [-1]}},
        {"options": {"angles": [True]}},
        {"options": {"angles": [1.5]}},
        {"options": {"angles": "0"}},
        {"surprise": 1},
    ],
)
def test_contract_extract_refuses_what_the_contract_does_not_name(extra: dict[str, Any]) -> None:
    with pytest.raises(contract.ContractError) as raised:
        contract.parse_extract({"file": FILE, "pages": [1], **extra})
    assert raised.value.status == 400 and raised.value.code == "bad_request"


@pytest.mark.parametrize("levels", [[0], [1], [0, 1, 2], [1, 0], [0, 0], [2, 2], [], None, "2"])
def test_contract_render_accepts_only_zero_one_or_two_alone(levels: Any) -> None:
    with pytest.raises(contract.ContractError) as raised:
        contract.parse_render({"file": FILE, "page": 1, "levels": levels})
    assert raised.value.status == 400


@pytest.mark.parametrize("levels", [[True], [False, True], [2.0], [0.0, 1.0], ["2"], [[2]]])
def test_contract_render_levels_must_be_plain_integers(levels: Any) -> None:
    with pytest.raises(contract.ContractError):
        contract.parse_render({"file": FILE, "page": 1, "levels": levels})


@pytest.mark.parametrize("page", [0, -1, True, 1.5, "1", None, 1_000_001])
def test_contract_render_refuses_a_bad_page(page: Any) -> None:
    with pytest.raises(contract.ContractError) as raised:
        contract.parse_render({"file": FILE, "page": page, "levels": [2]})
    assert raised.value.code == "bad_range"
    with pytest.raises(contract.ContractError):
        contract.parse_render({"file": FILE, "page": 1, "levels": [2], "dpi": 600})


@pytest.mark.parametrize(
    "name",
    [
        "../x",
        f"{WS_ID}/../{DOC_ID}.pdf",
        f"/{WS_ID}/{DOC_ID}.pdf",
        f"{WS_ID}/{DOC_ID}.PDF",
        f"{'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'.upper()}/{DOC_ID}.pdf",
        f"{WS_ID}/{DOC_ID}.pdf\n",
        f"{WS_ID}/{DOC_ID}.pdf/x",
        f"{WS_ID}\\{DOC_ID}.pdf",
        "",
        None,
        7,
    ],
)
def test_contract_the_file_is_one_pair_of_ids_and_nothing_else(name: Any) -> None:
    with pytest.raises(contract.ContractError) as raised:
        contract.parse_extract({"file": name, "pages": [1]})
    assert (raised.value.status, raised.value.code) == (400, "bad_path")


def _status_of_a_declared_length(port: int, path: str, length: int) -> int:
    """The status of a request that DECLARES ``length`` bytes and sends none of them: a refusal is
    answered from the header alone, so no body is ever written to a socket the server has already
    answered on (a body of 16,385 bytes to a threaded server that answers 400 early is a
    connection-reset race, which made the earlier version of this test flaky)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        conn.putrequest("POST", path)
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(length))
        conn.endheaders()
        return int(conn.getresponse().status)
    finally:
        conn.close()


def test_contract_the_body_limits_are_exact_at_the_boundary(server: Any) -> None:
    port = server[1]

    def sized(size: int, **over: Any) -> bytes:
        base = _body(**over)
        return base + b" " * (size - len(base))

    # a body of exactly the limit is read (then the missing file is a 404): the whole body is sent
    # and read, so there is nothing to race with
    assert _call(port, "/v1/documents/extract", sized(16_384))[0] == 404
    assert _call(port, "/v1/documents/render", sized(16_384, levels=[2], pages=None))[0] in (
        400,
        404,
    )
    summary = json.dumps({"file": FILE}).encode()
    assert _call(port, "/v1/documents/summary", summary + b" " * (4_096 - len(summary)))[0] == 404
    # one byte more is refused from the declared length alone
    assert _status_of_a_declared_length(port, "/v1/documents/extract", 16_385) == 400
    assert _status_of_a_declared_length(port, "/v1/documents/render", 16_385) == 400
    assert _status_of_a_declared_length(port, "/v1/documents/summary", 4_097) == 400


@pytest.mark.parametrize("length", ["-1", "abc", "1e3", " ", "99999999999999999999"])
def test_contract_a_bad_content_length_is_a_400_and_never_a_hang(server: Any, length: str) -> None:
    conn = http.client.HTTPConnection("127.0.0.1", server[1], timeout=20)
    try:
        conn.putrequest("POST", "/v1/documents/extract")
        conn.putheader("Content-Length", length)
        conn.endheaders()
        response = conn.getresponse()
        assert response.status == 400 and json.loads(response.read())["code"] == "bad_request"
    finally:
        conn.close()


def test_contract_a_deeply_nested_body_is_a_400(server: Any) -> None:
    try:
        status = _call(server[1], "/v1/documents/extract", b"[" * 15_000)[0]
    except (ConnectionError, http.client.HTTPException):
        status = None  # the handler thread died: the client got no answer at all
    assert status == 400


def test_contract_the_server_is_still_healthy_after_hostile_bodies(server: Any) -> None:
    for body in (b"[" * 15_000, b"\xff\xfe{", b"{" * 15_000, b"nul\x00l", b'{"file": NaN}'):
        with contextlib.suppress(ConnectionError, http.client.HTTPException):
            _call(server[1], "/v1/documents/extract", body)
    conn = http.client.HTTPConnection("127.0.0.1", server[1], timeout=20)
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        assert response.status == 200 and json.loads(response.read())["schemas"] == [1, 2]
    finally:
        conn.close()


# ------------------------------------------------------------------------------ refusal texts
def test_refusals_never_echo_what_the_file_contains(
    server: Any, stage: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    root = stage / WS_ID
    secret = MARKER * 20
    cases: dict[str, tuple[bytes, str, int]] = {}
    plain = pymupdf.open()
    plain.new_page(width=200, height=100).insert_text((10, 50), secret)
    plain.set_metadata({"title": secret, "author": secret})
    cases["ok"] = (plain.tobytes(), "", 200)
    locked = pymupdf.open()
    locked.new_page(width=200, height=100).insert_text((10, 50), secret)
    cases["locked"] = (
        locked.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o1", user_pw="u1"),
        "encrypted",
        422,
    )
    cases["plain"] = (("not a pdf " + secret).encode() * 5, "not_pdf", 422)
    cases["junk"] = (b"%PDF-1.7\n" + secret.encode() * 50, "corrupt", 422)
    texts: list[bytes] = []
    for number, (name, (data, code, status)) in enumerate(cases.items(), start=1):
        doc_id = f"00000000-0000-4000-8000-0000000001{number:02d}"
        (root / f"{doc_id}.pdf").write_bytes(data)
        body = json.dumps({"file": f"{WS_ID}/{doc_id}.pdf", "pages": [1]}).encode()
        got, answer, _ = _call(server[1], "/v1/documents/extract", body)
        if name == "ok":
            assert got == 200  # the text of an accepted file does travel, in the parts only
            continue
        assert (got, json.loads(answer)["code"]) == (status, code), name
        texts.append(answer)
        # the same file asked for a page it does not have
        body = json.dumps({"file": f"{WS_ID}/{doc_id}.pdf", "pages": [9]}).encode()
        texts.append(_call(server[1], "/v1/documents/extract", body)[1])
    ok_id = "00000000-0000-4000-8000-000000000101"
    body = json.dumps({"file": f"{WS_ID}/{ok_id}.pdf", "pages": [9]}).encode()
    got, answer, _ = _call(server[1], "/v1/documents/extract", body)
    assert (got, json.loads(answer)["code"]) == (422, "bad_range")
    texts.append(answer)
    body = json.dumps({"file": f"{WS_ID}/{ok_id}.pdf", "page": 9, "levels": [2]}).encode()
    got, answer, _ = _call(server[1], "/v1/documents/render", body)
    assert (got, json.loads(answer)["code"]) == (422, "bad_range")
    texts.append(answer)
    for answer in texts:
        detail = json.loads(answer)["detail"]
        assert detail in sandbox._REJECTION_TEXT.values(), detail  # one fixed sentence per code
        assert MARKER.encode() not in answer
    captured = capfd.readouterr()
    assert MARKER not in captured.out and MARKER not in captured.err


# ------------------------------------------------------------------------------ AC-29 / isolation
CHILD_SIDE = (
    "child", "inspect", "primitives", "native_text", "links", "reuse", "content_ops", "render",
    "frames", "contract",
)  # fmt: skip
FORBIDDEN = {
    "socket", "ssl", "urllib", "http", "requests", "httpx", "subprocess", "ctypes",
    "multiprocessing", "shutil", "tempfile", "webbrowser", "pickle", "marshal", "app",
}  # fmt: skip


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return found


@pytest.mark.parametrize("module", CHILD_SIDE)
def test_ac29_ac6_the_modules_that_run_in_the_child_have_no_network_process_or_app_import(
    module: str,
) -> None:
    imported = _imports(SERVICE / f"{module}.py")
    assert not imported & FORBIDDEN, imported & FORBIDDEN
    assert imported <= {
        "__future__", "array", "collections", "contextlib", "dataclasses", "hashlib", "importlib",
        "itertools", "json", "math", "os", "pathlib", "pymupdf", "re", "services", "signal",
        "stat", "struct", "sys", "time", "typing", "unicodedata", "zlib", "argparse",
    }, imported  # fmt: skip


def test_ac29_the_parent_server_never_imports_pymupdf() -> None:
    for module in ("app", "sandbox", "contract", "frames", "__main__"):
        assert "pymupdf" not in _imports(SERVICE / f"{module}.py"), module


def test_ac29_nothing_of_the_service_reaches_into_the_platform() -> None:
    for path in SERVICE.glob("*.py"):
        text = path.read_text()
        assert "from app." not in text and "import app." not in text, path.name


def test_ac29_the_import_contracts_and_the_service_version_moved_together() -> None:
    config = (ROOT / ".importlinter").read_text()
    assert config.count("[importlinter:contract:") == 9
    assert SERVICE_VERSION == "2.0.0" and contract.SCHEMAS == (1, 2)
    assert set(sandbox.OP_LIMITS) == {"summary", "pages", "extract", "render"}
