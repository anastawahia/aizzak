"""``services/ele_parse`` extraction (BT3; INC2-AC-3, AC-4, AC-5, AC-6, AC-7 share): primitives,
vector text, links and reuse over PDFs generated with PyMuPDF in ``tmp_path`` (synthetic only:
the drawings carry invented values and no real identifier).

``child.handle`` runs in-process, as in ``test_ele_parse_service.py``: the questions here are
about what a PDF yields, not about the process around it.
"""

from __future__ import annotations

import array
import json
import struct
import zlib
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from services.ele_parse import (
    child,
    content_ops,
    contract,
    frames,
    membership,
    native_text,
    primitives,
)

from tests.unit.support_ele_parse import extract

FONT = pymupdf.Font("cjk").buffer


# ------------------------------------------------------------------------------ helpers
def _save(doc: Any, path: Path) -> Path:
    doc.save(str(path))
    doc.close()
    return path


def _reopen(doc: Any, path: Path) -> Path:
    """Links and annotations are read back from a saved file, as the service reads them."""
    return _save(pymupdf.open("pdf", doc.tobytes()), path)


def _raw_page(
    doc: Any, content: bytes, width: float = 300, height: float = 200, compress: bool = True
) -> Any:
    """A page whose content stream is exactly ``content``."""
    page = doc.new_page(width=width, height=height)
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, content, compress=compress)
    page.set_contents(xref)
    return page


def page_json(frame: frames.Frame, number: int = 1) -> dict[str, Any]:
    part = next(p for p in frame.parts if p.page == number and p.kind == "page_json")
    result: dict[str, Any] = json.loads(part.data)
    return result


def bundle(frame: frames.Frame, number: int = 1) -> dict[str, Any]:
    """The EPP1 bundle of a page, read the way the layout in ``primitives.py`` says."""
    blob = next(p for p in frame.parts if p.page == number and p.kind == "primitives").data
    magic, version, count, n_styles, n_layers, n_groups, n_blocks = struct.unpack_from(
        "<4sIIIIII", blob
    )
    assert magic == b"EPP1" and version == 1
    sizes = [struct.unpack_from("<II", blob, 28 + 8 * i) for i in range(n_blocks)]
    offset = 28 + 8 * n_blocks
    blocks = []
    for raw, compressed in sizes:
        data = zlib.decompress(blob[offset : offset + compressed])
        assert len(data) == raw
        blocks.append(data)
        offset += compressed
    assert offset == len(blob)
    columns: dict[str, list[int]] = {}
    for (name, code), data in zip(primitives.COLUMNS, blocks, strict=False):
        values = array.array(code)
        values.frombytes(data)
        columns[name] = list(values)
        assert len(values) == count
    tables = [json.loads(b) for b in blocks[len(primitives.COLUMNS) :]]
    assert [len(t) for t in tables] == [n_styles, n_layers, n_groups]
    return {
        "n": count,
        "cols": columns,
        "styles": tables[0],
        "layers": tables[1],
        "groups": tables[2],
    }


def rows(parsed: dict[str, Any]) -> list[dict[str, int]]:
    cols = parsed["cols"]
    return [{name: cols[name][i] for name in cols} for i in range(parsed["n"])]


def near(value: int, expected: float, tolerance: float = 0.01) -> bool:
    return abs(value / 100 - expected) <= tolerance


# ------------------------------------------------------------------------------ AC-3
def test_ac3_a_line_a_rectangle_a_curve_and_their_properties(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.draw_line((10, 10), (100, 10), color=(1, 0, 0), width=2)
    page.draw_rect(pymupdf.Rect(20, 20, 60, 50), fill=(0, 1, 0), color=(0, 0, 1), width=0.5)
    page.draw_bezier((10, 100), (30, 80), (60, 120), (90, 100), color=(0, 0, 0))
    page.draw_line((10, 150), (200, 150), dashes="[3 2] 0")
    parsed = bundle(extract(_save(doc, tmp_path / "a.pdf")))
    line, rect, curve, dashed = rows(parsed)
    assert line["kind"] == primitives.KIND_LINE
    assert (near(line["x0"], 10), near(line["y0"], 10)) == (True, True)
    assert (near(line["x1"], 100), near(line["y1"], 10)) == (True, True)
    assert rect["kind"] == primitives.KIND_RECT
    assert [
        near(rect[k], v) for k, v in zip(("x0", "y0", "x1", "y1"), (20, 20, 60, 50), strict=True)
    ] == [True] * 4
    assert rect["flags"] & primitives.FLAG_FILL and rect["flags"] & primitives.FLAG_STROKE
    assert curve["kind"] == primitives.KIND_CURVE
    assert near(curve["x0"], 10) and near(curve["x1"], 90)
    assert near(curve["cx0"], 30) and near(curve["cy0"], 80)
    assert near(curve["cx1"], 60) and near(curve["cy1"], 120)
    # properties: width, colour, dash, through the style table
    width, stroke, fill, _dash, _cap, _join, opacity = parsed["styles"][line["style"]]
    assert (width, stroke, fill, opacity) == (2.0, 0xFF0000, -1, 1.0)
    assert parsed["styles"][rect["style"]][1:3] == [0x0000FF, 0x00FF00]
    assert parsed["styles"][dashed["style"]][3] == "[ 3 2 ] 0"
    assert parsed["styles"][line["style"]][3] == "[] 0"


def test_ac3_a_path_closed_by_its_operator_gets_a_closed_marker(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _raw_page(doc, b"10 10 m 50 10 l 50 50 l h S 70 10 m 90 10 l S\n")
    parsed = bundle(extract(_save(doc, tmp_path / "closed.pdf")))
    assert [r["kind"] for r in rows(parsed)] == [1, 1, 1, 5, 1]  # the open path has no marker
    marker = rows(parsed)[3]
    # its bounding box, in displayed space (the raw content is in PDF space, y up)
    assert [near(marker[k], v) for k, v in (("x0", 10), ("y0", 150), ("x1", 50), ("y1", 190))] == [
        True
    ] * 4
    assert marker["item"] == 3 and rows(parsed)[0]["seq"] == marker["seq"]


def test_ac3_a_page_turned_ninety_degrees_comes_out_in_the_displayed_space(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.draw_line((10, 10), (100, 10))
    page.set_rotation(90)
    frame = extract(_save(doc, tmp_path / "r.pdf"))
    meta = page_json(frame)
    assert (meta["rotation"], meta["width_pt"], meta["height_pt"]) == (90, 200.0, 300.0)
    (line,) = rows(bundle(frame))
    # the unrotated (10,10)-(100,10) lies on the right edge of the displayed page, going down
    assert near(line["x0"], 190) and near(line["y0"], 10)
    assert near(line["x1"], 190) and near(line["y1"], 100)


def test_ac3_the_crop_box_cuts_a_line_and_flags_it_and_drops_what_is_outside(
    tmp_path: Path,
) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.draw_line((60, 60), (100, 60))  # inside
    page.draw_line((40, 80), (120, 80))  # crosses the left edge of the crop
    page.draw_line((10, 120), (30, 120))  # wholly outside
    page.draw_rect(pymupdf.Rect(30, 90, 70, 110))  # crosses the left and the top-left corner
    page.set_cropbox(pymupdf.Rect(50, 50, 250, 150))
    parsed = bundle(extract(_save(doc, tmp_path / "c.pdf")))
    inside, crossing, rect = rows(parsed)
    assert near(inside["x0"], 10) and near(inside["y0"], 10) and not inside["flags"] & 1
    assert crossing["flags"] & primitives.FLAG_CLIPPED
    assert near(crossing["x0"], 0) and near(crossing["x1"], 70) and near(crossing["y0"], 30)
    assert rect["flags"] & primitives.FLAG_CLIPPED and near(rect["x0"], 0) and near(rect["x1"], 20)
    assert parsed["n"] == 3  # the line outside the crop is gone


def test_ac3_the_ocg_layer_travels_with_the_primitive(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    wires = doc.add_ocg("Wires")
    page.draw_line((10, 10), (100, 10), oc=wires)
    page.draw_line((10, 20), (100, 20))
    parsed = bundle(extract(_save(doc, tmp_path / "l.pdf")))
    first, second = rows(parsed)
    assert parsed["layers"][first["layer"]] == "Wires" and second["layer"] == 0
    assert parsed["layers"][0] == ""


def _forms_pdf(tmp_path: Path) -> Path:
    inner = pymupdf.open()
    sheet = inner.new_page(width=100, height=100)
    sheet.draw_line((0, 0), (50, 50))
    sheet.draw_rect(pymupdf.Rect(10, 10, 20, 20))
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.show_pdf_page(pymupdf.Rect(0, 0, 100, 100), inner, 0)
    page.show_pdf_page(pymupdf.Rect(150, 0, 250, 100), inner, 0)
    page.draw_line((5, 190), (6, 190))
    return _save(doc, tmp_path / "forms.pdf")


def test_ac3_xobject_membership_is_exact_when_the_operator_count_matches(tmp_path: Path) -> None:
    frame = extract(_forms_pdf(tmp_path))
    parsed, meta = bundle(frame), page_json(frame)
    assert meta["attribution"] == "exact"
    names = [parsed["groups"][r["xobject"]][1] for r in rows(parsed)]
    assert names.count("") == 1  # the page's own line
    assert {n for n in names if n} == {"fzFrm0/fullpage", "fzFrm1/fullpage"}
    assert all(parsed["groups"][r["xobject"]][0] in ("x", "") for r in rows(parsed))
    uses = {x["name"]: x["uses"] for x in meta["xobjects"]}
    assert uses["fzFrm0/fullpage"] == uses["fzFrm1/fullpage"] == 1


def test_ac3_marked_content_membership_is_exact_too(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _raw_page(
        doc, b"/Artifact BMC 0 0 m 10 10 l S EMC /Span /MC0 BDC 0 5 m 9 9 l S EMC 1 1 m 2 2 l S"
    )
    frame = extract(_save(doc, tmp_path / "mc.pdf"))
    parsed = bundle(frame)
    assert page_json(frame)["attribution"] == "exact"
    tags = [parsed["groups"][r["mc"]] for r in rows(parsed)]
    assert tags == [["m", "Artifact"], ["m", "Span"], ["", ""]]


def test_ac3_a_count_that_differs_gives_zero_columns_and_unavailable(tmp_path: Path) -> None:
    doc = pymupdf.open()
    # a pattern space with no pattern: the fill is an operator MuPDF returns no path for
    _raw_page(doc, b"/Artifact BMC 0 0 m 10 10 l S EMC q /Pattern cs 5 5 9 9 re f Q 1 1 m 2 2 l S")
    frame = extract(_save(doc, tmp_path / "mismatch.pdf"))
    parsed = bundle(frame)
    assert page_json(frame)["attribution"] == "unavailable"
    assert page_json(frame)["stats"]["unattributed"] == "count"
    assert parsed["n"] == 2 and {r["xobject"] for r in rows(parsed)} == {0} == {
        r["mc"] for r in rows(parsed)
    }
    assert page_json(frame)["xobjects"] == []


def test_ac3_the_paints_match_what_mupdf_returns_or_say_nothing(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, b"0 0 m 5 5 l S 0 0 m 6 6 l S 0 0 10 10 re B")
    scan = content_ops.scan_page(doc, page, content_ops.ScanBudget())
    paths = [p for p in page.get_cdrawings(extended=True) if p.get("type") in primitives.PATH_TYPES]
    assert scan.paints == len(paths) == 3 and scan.exhausted is None
    assert membership.trace(page, paths, 100).reason is None
    assert membership.trace(page, paths[:2], 100).reason == "count"
    tight = content_ops.scan_page(doc, page, content_ops.ScanBudget(max_tokens=3))
    assert tight.exhausted == "scan_budget"  # a scan that ran out of budget judges the page


def test_ac3_the_ids_are_built_from_values_that_do_not_change_between_runs(tmp_path: Path) -> None:
    pdf = _forms_pdf(tmp_path)
    first, second = extract(pdf), extract(pdf)
    one, two = bundle(first), bundle(second)
    assert one["cols"]["seq"] == two["cols"]["seq"] and one["cols"]["item"] == two["cols"]["item"]
    keys = list(zip(one["cols"]["seq"], one["cols"]["item"], strict=True))
    assert len(set(keys)) == len(keys)  # (seq, item) is unique inside a page
    assert keys == sorted(keys)  # in painting order


def test_ac3_two_runs_give_byte_identical_primitive_bundles_and_page_json(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.draw_circle((100, 100), 20)
    page.draw_circle((200, 100), 20)
    page.insert_text((20, 30), "-K5 =A1+P2-X1.14", fontsize=10)
    pdf = _save(doc, tmp_path / "det.pdf")
    runs = [extract(pdf) for _ in range(2)]
    pairs = [[p.data for p in run.parts if p.kind == "primitives"] for run in runs]
    assert pairs[0] == pairs[1] and pairs[0][0]
    jsons = []
    for run in runs:
        meta = page_json(run)
        meta["stats"].pop("extract_ms")  # the only field that is a time
        jsons.append(json.dumps(meta, sort_keys=True))
    assert jsons[0] == jsons[1]


# ------------------------------------------------------------------------------ AC-4
def _text_pdf(tmp_path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.insert_text((20, 50), "-K5 =A1+P2-X1.14", fontsize=10, color=(1, 0, 0))
    page.insert_text(
        (20, 100), "ROT37", fontsize=10, morph=(pymupdf.Point(20, 100), pymupdf.Matrix(37))
    )
    page.insert_text(
        (20, 150),
        "TURNED",
        fontsize=10,
        morph=(pymupdf.Point(100, 150), pymupdf.Matrix(-1, 0, 0, 1, 0, 0)),
    )
    page.insert_text((250, 60), "VERT", fontsize=10, rotate=90)
    return _save(doc, tmp_path / "text.pdf")


def _lines(meta: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {line["text"]: line for line in meta["lines"]}


def test_ac4_characters_words_angle_and_colour(tmp_path: Path) -> None:
    meta = page_json(extract(_text_pdf(tmp_path)))
    line = _lines(meta)["-K5 =A1+P2-X1.14"]
    assert line["source"] == "native" and line["method"] == "vector_text"
    assert line["angle"] == 0.0 and line["height"] == 10.0 and line["conf"] == 1.0
    assert [c["c"] for c in line["chars"]][:3] == ["-", "K", "5"]
    assert (
        line["chars"][0]["x0"] == 0.0
        and line["chars"][1]["x0"] > 0
        and line["chars"][0]["alt"] is None
    )
    assert len(line["quad"]) == 8 and line["box"][0] == 20.0
    span = meta["spans"][line["spans"][0]]
    assert span["color"] == "#ff0000" and span["wmode"] == 0 and span["mirrored"] is False
    assert [c[0] for c in span["chars"]][:3] == ["-", "K", "5"]
    assert span["chars"][0][1:] == pytest.approx([20.0, 39.25, 23.33, 52.99], abs=0.01)
    assert line["text"].split(" ") == ["-K5", "=A1+P2-X1.14"]  # a compound identifier is one word


def test_ac4_a_line_rotated_thirty_seven_degrees_keeps_its_angle_and_its_text(
    tmp_path: Path,
) -> None:
    lines = _lines(page_json(extract(_text_pdf(tmp_path))))
    assert lines["ROT37"]["angle"] == pytest.approx(37.0, abs=0.1)


def test_ac4_text_pointing_left_and_text_turned_a_quarter(tmp_path: Path) -> None:
    lines = _lines(page_json(extract(_text_pdf(tmp_path))))
    assert lines["TURNED"]["angle"] == 180.0  # logical order, direction left
    assert lines["VERT"]["angle"] == 90.0  # reads upward on the displayed page


def test_ac4_text_on_a_rotated_page_is_in_the_displayed_space(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.insert_text((20, 50), "ABC", fontsize=10)
    page.set_rotation(90)
    meta = page_json(extract(_save(doc, tmp_path / "rt.pdf")))
    (line,) = meta["lines"]
    assert line["angle"] == 270.0  # the text now runs down the page
    assert line["box"][0] > 100  # and sits on the right-hand side


def _raw(lines: list[dict[str, Any]]) -> dict[str, Any]:
    return {"blocks": [{"type": 0, "lines": lines}]}


def _raw_line(
    text: str,
    x: float,
    y: float,
    *,
    wmode: int = 0,
    direction: tuple[float, float] = (1.0, 0.0),
    step: float = 5.0,
    font: str = "Helvetica",
    size: float = 10.0,
) -> dict[str, Any]:
    chars = []
    for index, char in enumerate(text):
        along = index * step
        ox = x + (0 if wmode else along * direction[0])
        oy = y + (along if wmode else along * direction[1])
        chars.append({"c": char, "origin": (ox, oy), "bbox": (ox, oy - 8, ox + step, oy + 2)})
    return {
        "wmode": wmode,
        "dir": direction,
        "bbox": (x, y - 8, x + step * len(text), y + 2),
        "spans": [{"font": font, "size": size, "color": 0, "flags": 0, "chars": chars}],
    }


class _Identity:
    a, b, c, d, e, f = 1.0, 0.0, 0.0, 1.0, 0.0, 0.0


def _read(
    raw: dict[str, Any], fonts: list[native_text.FontInfo] | None = None
) -> native_text.TextResult:
    return native_text.from_rawdict(raw, _Identity(), fonts or [])


def test_ac4_the_pieces_of_one_tag_are_one_line_and_a_gap_makes_two() -> None:
    near_pieces = _read(_raw([_raw_line("-K", 20, 50), _raw_line("5.A1", 30.5, 50)]))
    assert [line["text"] for line in near_pieces.lines] == ["-K5.A1"]  # no split at '.' or '-'
    far_pieces = _read(_raw([_raw_line("-K", 20, 50), _raw_line("5", 60, 50)]))
    assert [line["text"] for line in far_pieces.lines] == ["-K", "5"]
    spaced = _read(_raw([_raw_line("-K", 20, 50), _raw_line("5", 32.5, 50)]))
    assert [line["text"] for line in spaced.lines] == ["-K 5"]  # a real gap becomes one space
    other_row = _read(_raw([_raw_line("-K", 20, 50), _raw_line("5", 30, 70)]))
    assert len(other_row.lines) == 2


def test_ac4_a_character_drawn_twice_is_one_character() -> None:
    result = _read(_raw([_raw_line("BOLD", 20, 50), _raw_line("BOLD", 20.2, 50)]))
    assert [line["text"] for line in result.lines] == ["BOLD"]


def test_ac4_a_line_written_against_its_direction_is_read_in_logical_order_and_marked() -> None:
    line = _raw_line("WORLD", 100, 50)  # origins advance to the right ...
    line["spans"][0]["chars"].reverse()  # ... but the stream wrote them right to left
    result = _read(_raw([line]))
    assert result.lines[0]["text"] == "WORLD" and result.spans[0]["mirrored"] is True
    ahead = _read(_raw([_raw_line("WORLD", 100, 50)]))
    assert ahead.lines[0]["text"] == "WORLD" and ahead.spans[0]["mirrored"] is False


def test_ac4_vertical_writing_is_read_downwards_and_carries_wmode() -> None:
    result = _read(_raw([_raw_line("ABC", 100, 20, wmode=1)]))
    assert result.lines[0]["text"] == "ABC" and result.spans[0]["wmode"] == 1
    assert result.lines[0]["box"][3] - result.lines[0]["box"][1] > 10  # it extends downwards


def test_ac4_control_and_format_characters_never_reach_the_output() -> None:
    result = _read(_raw([_raw_line("A\u200b\u202eB", 20, 50)]))
    assert result.lines[0]["text"] == "AB" and result.hidden == 2


def test_ac4_two_texts_over_each_other_stay_two_lines_and_the_overlap_is_listed() -> None:
    result = _read(_raw([_raw_line("ABCDEFGH", 20, 50), _raw_line("12345678", 22, 52, step=5.0)]))
    assert [line["text"] for line in result.lines] == ["ABCDEFGH", "12345678"]
    (overlap,) = result.overlaps
    assert (overlap["a"], overlap["b"]) == (0, 1) and overlap["box"][2] > overlap["box"][0]
    apart = _read(_raw([_raw_line("ABCDEFGH", 20, 50), _raw_line("12345678", 20, 90)]))
    assert apart.overlaps == []


def test_ac4_crossing_texts_at_two_angles_overlap_without_merging(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.insert_text((20, 100), "HORIZONTAL", fontsize=12)
    page.insert_text((60, 130), "VERTICAL", fontsize=12, rotate=90)
    meta = page_json(extract(_save(doc, tmp_path / "x.pdf")))
    assert sorted(line["text"] for line in meta["lines"]) == ["HORIZONTAL", "VERTICAL"]
    assert len(meta["overlaps"]) == 1


def test_ac4_private_use_and_unmapped_characters_make_a_garbled_region_that_is_not_text() -> None:
    garbage = "".join(chr(0xE000 + i) for i in range(10))
    result = _read(_raw([_raw_line(garbage, 20, 50), _raw_line("-K5 =A1", 20, 120)]))
    assert [line["text"] for line in result.lines] == ["-K5 =A1"]
    (region,) = result.garbled
    assert region["chars"] == 10 and region["why"] == "pua" and region["box"][0] == 20.0
    broken = _read(_raw([_raw_line("\ufffd" * 9, 20, 50)]))
    assert broken.garbled[0]["why"] == "unmapped" and broken.lines == []


def test_ac4_a_short_or_mostly_sound_line_is_not_garbled() -> None:
    short = _read(_raw([_raw_line("\ufffd\ufffd", 20, 50)]))  # 2 characters: below 8
    assert short.garbled == [] and len(short.lines) == 1
    sound = _read(_raw([_raw_line("-K5 =A1+P2-X1.14\ufffd", 20, 50)]))  # 1 of 17
    assert sound.garbled == [] and len(sound.lines) == 1


def _cid_pdf(tmp_path: Path, *, strip_map: bool) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.insert_font(fontname="EMB", fontbuffer=FONT)
    page.insert_text((20, 60), "ABCDEFGHIJKLMNOP", fontsize=12, fontname="EMB")
    page.insert_text((20, 120), "-K5 =A1+P2-X1.14", fontsize=10)
    saved = pymupdf.open("pdf", doc.tobytes())
    if strip_map:
        for font in saved[0].get_fonts(full=True):
            if "EMB" in font[4]:
                saved.xref_set_key(font[0], "ToUnicode", "null")
    return _save(saved, tmp_path / f"cid-{strip_map}.pdf")


def test_ac4_a_cid_font_without_tounicode_makes_its_region_garbled(tmp_path: Path) -> None:
    meta = page_json(extract(_cid_pdf(tmp_path, strip_map=True)))
    assert [line["text"] for line in meta["lines"]] == ["-K5 =A1+P2-X1.14"]
    (region,) = meta["garbled"]
    assert region["chars"] == 16 and region["why"] == "unmapped"
    assert meta["stats"]["garbled_chars"] == 16


def test_ac4_the_same_font_with_its_map_is_ordinary_text(tmp_path: Path) -> None:
    meta = page_json(extract(_cid_pdf(tmp_path, strip_map=False)))
    assert meta["garbled"] == []
    assert sorted(line["text"] for line in meta["lines"]) == [
        "-K5 =A1+P2-X1.14",
        "ABCDEFGHIJKLMNOP",
    ]


def test_ac4_the_limits_on_lines_and_characters_are_flagged_not_silent() -> None:
    many = [_raw_line("AB", 10, 5 + i * 20) for i in range(native_text.MAX_LINES + 5)]
    result = _read(_raw(many))
    assert len(result.lines) == native_text.MAX_LINES and "lines" in result.truncated


# ------------------------------------------------------------------------------ AC-5
def test_ac5_links_named_destinations_bookmarks_are_read_and_nothing_is_opened(
    tmp_path: Path,
) -> None:
    doc = pymupdf.open()
    doc.new_page(width=300, height=200)
    doc.new_page(width=300, height=200)
    first = doc[0]  # a page object taken before another page is added goes stale
    first.insert_link(
        {
            "kind": pymupdf.LINK_GOTO,
            "from": pymupdf.Rect(20, 40, 60, 55),
            "page": 1,
            "to": pymupdf.Point(10, 20),
        }
    )
    first.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": pymupdf.Rect(20, 70, 60, 85),
            "uri": "https://example.invalid/" + "a" * 600,
        }
    )
    first.insert_link(
        {"kind": pymupdf.LINK_NAMED, "from": pymupdf.Rect(20, 90, 60, 105), "name": "next"}
    )
    doc.set_toc([[1, "First", 1], [2, "Second", 2], [1, "Third", 2]])
    frame = extract(_reopen(doc, tmp_path / "links.pdf"))
    meta = page_json(frame)
    kinds = [link["kind"] for link in meta["links"]]
    assert kinds == ["goto", "uri", "named"]
    goto, uri, named = meta["links"]
    assert (
        goto["page"] == 2 and goto["to"] == [10.0, 20.0] and goto["box"] == [20.0, 40.0, 60.0, 55.0]
    )
    assert uri["dest"].startswith("https://example.invalid/") and len(uri["dest"]) == 512
    assert named["dest"] == "next"
    assert [(o["level"], o["title"], o["page"]) for o in meta["outline"]] == [
        (1, "First", 1),
        (2, "Second", 2),
        (1, "Third", 2),
    ]


def test_ac5_the_outline_comes_once_per_request_on_its_first_page(tmp_path: Path) -> None:
    doc = pymupdf.open()
    doc.new_page()
    doc.new_page()
    doc.set_toc([[1, "First", 1]])
    frame = extract(_save(doc, tmp_path / "o.pdf"), [1, 2])
    assert len(page_json(frame, 1)["outline"]) == 1 and page_json(frame, 2)["outline"] == []


def test_ac5_a_link_on_a_rotated_page_and_its_target_are_in_displayed_space(tmp_path: Path) -> None:
    doc = pymupdf.open()
    doc.new_page(width=300, height=200)
    doc.new_page(width=300, height=200)
    first = doc[0]  # a page object taken before another page is added goes stale
    first.insert_link(
        {
            "kind": pymupdf.LINK_GOTO,
            "from": pymupdf.Rect(10, 10, 50, 30),
            "page": 1,
            "to": pymupdf.Point(10, 20),
        }
    )
    first.set_rotation(90)
    doc[1].set_rotation(90)
    meta = page_json(extract(_reopen(doc, tmp_path / "rl.pdf")))
    (link,) = meta["links"]
    assert link["box"] == [170.0, 10.0, 190.0, 50.0]
    assert link["to"] == [180.0, 10.0]


def test_ac5_ink_freetext_and_stamp_annotations_are_listed(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.add_ink_annot([[(100, 100), (150, 120)]])
    page.add_freetext_annot(pymupdf.Rect(150, 20, 250, 50), "note text")
    page.add_stamp_annot(pymupdf.Rect(200, 100, 260, 130))
    meta = page_json(extract(_reopen(doc, tmp_path / "an.pdf")))
    assert [a["kind"] for a in meta["annotations"]] == ["ink", "freetext", "stamp"]
    assert meta["annotations"][1]["text"] == "note text"


def test_ac5_identical_circles_and_repeated_forms_are_reuse_groups(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    for x in (50, 120, 190):
        page.draw_circle((x, 100), 15)
    frame = extract(_save(doc, tmp_path / "circles.pdf"))
    meta, parsed = page_json(frame), bundle(frame)
    (group,) = meta["groups"]
    assert (group["kind"], group["instances"], group["prims"]) == (
        "shape",
        3,
        5,
    )  # 4 curves + marker
    assert len(group["boxes"]) == 3 and len(group["signature"]) == 16
    assert all(r["flags"] & contract.FLAG_REUSED for r in rows(parsed))


def test_ac5_a_form_used_twice_is_a_reuse_group_of_its_primitives(tmp_path: Path) -> None:
    inner = pymupdf.open()
    sheet = inner.new_page(width=100, height=100)
    sheet.draw_line((0, 0), (50, 50))
    sheet.draw_rect(pymupdf.Rect(10, 10, 20, 20))
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.show_pdf_page(pymupdf.Rect(0, 0, 100, 100), inner, 0)
    page.show_pdf_page(pymupdf.Rect(150, 0, 250, 100), inner, 0)
    frame = extract(_save(doc, tmp_path / "twice.pdf"))
    groups = [g for g in page_json(frame)["groups"] if g["kind"] == "xobject"]
    assert groups and groups[0]["instances"] == 2 and groups[0]["prims"] == 2
    assert all(r["flags"] & contract.FLAG_REUSED for r in rows(bundle(frame)))


def test_ac5_every_font_that_is_not_embedded_is_marked_substituted(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.insert_text((20, 50), "LATIN TEXT", fontsize=12)  # Helvetica, not embedded
    page.insert_text((20, 90), "断路器 电机", fontsize=12, fontname="china-s")
    page.insert_font(fontname="EMB", fontbuffer=FONT)
    page.insert_text((20, 130), "EMBEDDED", fontsize=12, fontname="EMB")
    fonts = {f["name"]: f for f in page_json(extract(_save(doc, tmp_path / "f.pdf")))["fonts"]}
    assert (
        fonts["Helvetica"]["substituted"] == "builtin_latin" and not fonts["Helvetica"]["embedded"]
    )
    assert fonts["Heiti"]["substituted"] == "builtin_cjk" and fonts["Heiti"]["cid"] is True
    embedded = fonts["Droid Sans Fallback Regular"]
    assert embedded["embedded"] is True and embedded["substituted"] is None
    assert [f["name"] for f in page_json(extract(tmp_path / "f.pdf"))["fonts"]] == sorted(fonts)


# ------------------------------------------------------------------------------ AC-6 (B part)
def _heavy_pdf(tmp_path: Path, paths: int = 3000) -> Path:
    doc = pymupdf.open()
    _raw_page(doc, b"0 0 m 1 1 l S\n" * paths)
    light = doc.new_page(width=300, height=200)
    light.draw_line((10, 10), (100, 10))
    return _save(doc, tmp_path / "heavy.pdf")


def test_ac6_a_page_past_the_content_cap_is_too_complex_before_mupdf_draws_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = _heavy_pdf(tmp_path)
    called: list[int] = []
    real = pymupdf.Page.get_cdrawings

    def spy(self: Any, *args: Any, **kwargs: Any) -> Any:
        called.append(self.number)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_cdrawings", spy)
    small = primitives.ExtractBudget(scan=content_ops.ScanBudget(max_content_bytes=10_000))
    monkeypatch.setattr(primitives, "ExtractBudget", lambda: small)
    frame = extract(pdf, [1, 2])
    assert page_json(frame, 1) == {"page_no": 1, "failed": "too_complex"}
    assert [p.kind for p in frame.parts if p.page == 1] == ["page_json"]
    assert called == [1]  # only the second page was drawn: page 0 (number 0) is page 1
    assert page_json(frame, 2)["stats"]["primitives"] == 1  # the neighbour is unaffected
    assert any(p.kind == "primitives" and p.page == 2 for p in frame.parts)


def test_ac6_a_page_past_the_element_budget_is_too_complex_before_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = _heavy_pdf(tmp_path)

    def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("get_cdrawings must not be called")

    monkeypatch.setattr(pymupdf.Page, "get_cdrawings", never)
    small = primitives.ExtractBudget(scan=content_ops.ScanBudget(max_elements=100))
    doc = pymupdf.open(str(pdf))
    with pytest.raises(primitives.TooComplex) as caught:
        primitives.build(doc, doc[0], small)
    assert caught.value.reason == "elements"


def test_ac6_the_elements_mupdf_returned_are_checked_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = pymupdf.open(str(_heavy_pdf(tmp_path)))
    # a scan that counted nothing (as for a page it could not follow): only the elements MuPDF
    # returned can say "too many"
    monkeypatch.setattr(content_ops, "scan_page", lambda *_a: content_ops.Scan())
    budget = primitives.ExtractBudget(scan=content_ops.ScanBudget(max_elements=100))
    with pytest.raises(primitives.TooComplex) as caught:
        primitives.build(doc, doc[0], budget)
    assert caught.value.reason == "elements"


def test_ac6_a_path_with_too_many_items_is_too_complex(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = _raw_page(
        doc, b"0 0 m " + b"".join(b"%d %d l " % (i, i * 2) for i in range(1, 51)) + b"S"
    )
    with pytest.raises(primitives.TooComplex) as caught:
        primitives.build(doc, page, primitives.ExtractBudget(max_path_items=10))
    assert caught.value.reason == "path_items"


@pytest.mark.parametrize("deflate", [False, True])
def test_ac6_the_content_is_measured_in_chunks_without_holding_the_decoded_bytes(
    tmp_path: Path, deflate: bool
) -> None:
    source = pymupdf.open()
    _raw_page(source, b"0 0 m 1 1 l S\n" * 100_000, compress=deflate)
    path = tmp_path / f"big-{deflate}.pdf"
    source.save(str(path), deflate=deflate)
    doc = pymupdf.open(str(path))
    xref = doc[0].get_contents()[0]
    flate = doc.xref_get_key(xref, "Filter")[1] == "/FlateDecode"
    assert flate is deflate
    assert content_ops.stream_size(doc, xref, 10**9) == 14 * 100_000
    assert content_ops.stream_size(doc, xref, 1_000) == 1_001  # stops as soon as it is past
    assert content_ops.content_size(doc, doc[0], 5_000) == 5_001


def test_ac6_a_frame_whose_pages_would_pass_the_answer_cap_fails_only_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    path = _save(doc, tmp_path / "cap.pdf")
    first = sum(len(p.data) for p in extract(path, [1]).parts)
    reserved = frames.MAX_HEADER_BYTES + len(frames.MAGIC) + 4
    monkeypatch.setattr(frames, "MAX_EXTRACT_ANSWER", reserved + first + 100)
    frame = extract(path, [1, 2])
    assert "failed" not in page_json(frame, 1)
    assert page_json(frame, 2) == {"page_no": 2, "failed": "not_attempted"}


def test_ac6_a_page_number_past_the_document_is_bad_range(tmp_path: Path) -> None:
    doc = pymupdf.open()
    doc.new_page()
    path = _save(doc, tmp_path / "one.pdf")
    answer = child.handle({"op": "extract", "path": str(path), "page": 3})
    assert answer == {"ok": False, "code": "bad_range", "detail": "the PDF has 1 pages"}
    with pytest.raises(contract.ContractError) as raised:
        extract(path, [3])
    assert (raised.value.status, raised.value.code) == (422, "bad_range")


def test_the_contract_names_every_part_of_the_page_json(tmp_path: Path) -> None:
    meta = page_json(extract(_text_pdf(tmp_path)))
    assert set(meta) == {
        "page_no", "width_pt", "height_pt", "rotation", "attribution", "spans", "lines",
        "bubbles", "uncovered", "garbled", "overlaps", "fonts", "links", "outline", "xobjects",
        "groups", "annotations", "stats",
    }  # fmt: skip
    assert set(meta["stats"]) == {
        "primitives", "lines", "covered_strokes", "recognize_ms", "extract_ms",
        "hidden_characters", "garbled_chars", "truncated", "unattributed",
    }  # fmt: skip
    assert meta["bubbles"] == [] and meta["uncovered"] == []  # the line isolator is a later change
    assert contract.SCHEMA_V2 == 2
