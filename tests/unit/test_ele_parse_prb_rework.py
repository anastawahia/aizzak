"""``services/ele_parse`` PR-B rework round 1: one test (at least) per finding of the code review
(#1..#12), the security review (S-1..S-7, S-10) and the QA bugs (QA-B-1..7) that the round fixes.
Every test here fails on ``e7fd944`` (the head of the reviewed change) and passes after the fix.

Synthetic PDFs only, generated in ``tmp_path``; nothing here reads a real drawing.
"""

from __future__ import annotations

import array
import hashlib
import json
import math
import struct
import time
import types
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
    links,
    membership,
    native_text,
    page_runner,
    primitives,
    render,
    reuse,
    sandbox,
)

from tests.unit.support_ele_parse import extract as _extract


# ------------------------------------------------------------------------------ helpers
def _raw_page(doc: Any, content: bytes, width: float = 300, height: float = 200) -> Any:
    """A page whose content stream is exactly ``content``."""
    page = doc.new_page(width=width, height=height)
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, content, compress=True)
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


def _page_json(frame: frames.Frame, number: int = 1) -> dict[str, Any]:
    part = next(p for p in frame.parts if p.page == number and p.kind == "page_json")
    result: dict[str, Any] = json.loads(part.data)
    return result


def _bundle(frame: frames.Frame, number: int = 1) -> dict[str, Any]:
    """The EPP1 bundle of a page, read the way the module docstring of ``primitives`` says."""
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


def _path_of(parsed: dict[str, Any], column: str, row: int) -> str:
    return str(parsed["groups"][parsed["cols"][column][row]][1])


# ------------------------------------------------------------------------------ review #1
def test_r1_a_form_invoked_inside_a_marked_section_carries_the_tag(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, b"/OC /L1 BDC /Fm0 Do 5 5 m 50 50 l S EMC")
    # an EMC inside the form belongs to the invoker's section: it must not pop the outer tag
    _use_forms(doc, page, {"Fm0": _form(doc, b"EMC 20 20 m 90 90 l S")})
    frame = _extract(_save(doc, tmp_path / "form-in-bdc.pdf"))
    parsed = _bundle(frame)
    assert _page_json(frame)["attribution"] == "exact" and parsed["n"] == 2
    assert [_path_of(parsed, "mc", row) for row in (0, 1)] == ["OC", "OC"]
    assert _path_of(parsed, "xobject", 0) == "Fm0" and _path_of(parsed, "xobject", 1) == ""


def test_r1_a_form_adds_its_own_tags_under_the_invokers(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, b"/OC BMC /Fm0 Do EMC /Fm0 Do")
    _use_forms(doc, page, {"Fm0": _form(doc, b"/Inner BMC 20 20 m 90 90 l S EMC")})
    parsed = _bundle(_extract(_save(doc, tmp_path / "nested-tags.pdf")))
    assert [_path_of(parsed, "mc", row) for row in (0, 1)] == ["OC/Inner", "Inner"]


def test_r1_a_property_list_with_many_names_does_not_evict_the_tag(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _raw_page(
        doc,
        b"/Artifact <</Type /Pagination /Subtype /Header /Attached [/Top /Left] "
        b"/BBox [0 0 1 1] /O /Layout /A /B /C /D>> BDC 5 5 m 50 50 l S EMC",
    )
    frame = _extract(_save(doc, tmp_path / "long-dict.pdf"))
    assert _page_json(frame)["attribution"] == "exact"
    assert _path_of(_bundle(frame), "mc", 0) == "Artifact"


def test_r1_a_property_list_mupdf_cannot_read_loses_the_name_and_says_so(tmp_path: Path) -> None:
    """A key with no value is a syntax error: MuPDF drops the whole ``BDC``, and only its ``EMC``
    is left to tell that a section was there."""
    doc = pymupdf.open()
    _raw_page(doc, b"/Artifact <</A /B /C>> BDC 5 5 m 50 50 l S EMC")
    frame = _extract(_save(doc, tmp_path / "broken-dict.pdf"))
    assert _page_json(frame)["attribution"] == "unavailable"
    assert _page_json(frame)["stats"]["unattributed"] == "tag"


# ------------------------------------------------------------------------------ review #2, S-1
def _flooded_pdf(tmp_path: Path, content: bytes, name: str = "flood.pdf") -> Path:
    doc = pymupdf.open()
    _raw_page(doc, content)
    healthy = doc.new_page(width=300, height=200)
    healthy.draw_line((10, 10), (100, 10))
    return _save(doc, tmp_path / name)


def _forbid_drawing(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []

    def refuse(self: Any, *_a: Any, **_k: Any) -> Any:
        calls.append(self.number)
        if self.number == 0:
            raise AssertionError("get_cdrawings must not be called for this page")
        return real(self, *_a, **_k)

    real = pymupdf.Page.get_cdrawings
    monkeypatch.setattr(pymupdf.Page, "get_cdrawings", refuse)
    return calls


def test_s1_the_default_element_bound_is_reached_before_mupdf_draws(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1.6 million elements: past the element budget (500,000 since round 2)
    pdf = _flooded_pdf(tmp_path, b"1 2 l\n" * 1_600_000)
    calls = _forbid_drawing(monkeypatch)
    frame = _extract(pdf, [1, 2])
    assert _page_json(frame, 1) == {"page_no": 1, "failed": "too_complex"}
    assert _page_json(frame, 2)["stats"]["primitives"] == 1  # the neighbour is read
    assert calls == [1]


def test_s1_a_flood_of_operators_ends_the_scan_before_mupdf_draws(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = _flooded_pdf(tmp_path, b"q Q\n" * 200_000)
    calls = _forbid_drawing(monkeypatch)
    small = primitives.ExtractBudget(scan=content_ops.ScanBudget(max_tokens=100_000))
    monkeypatch.setattr(primitives, "ExtractBudget", lambda: small)
    frame = _extract(pdf, [1, 2])
    assert _page_json(frame, 1) == {"page_no": 1, "failed": "too_complex"}
    assert _page_json(frame, 2)["stats"]["primitives"] == 1
    assert calls == [1]


@pytest.mark.parametrize(
    ("budget", "reason"),
    [
        ({"max_tokens": 50}, "scan_budget"),
        ({"max_content_bytes": 1_000}, "content_length"),
        ({"max_depth": 1}, "scan_budget"),
    ],
)
def test_s1_every_exhausted_budget_is_a_verdict_before_mupdf_draws(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, budget: dict[str, int], reason: str
) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, b"/A Do " * 100 + b"0 0 m 5 5 l S")
    inner = _form(doc, b"/B Do")
    doc.xref_set_key(inner, "Resources", f"<</XObject<</B {_form(doc, b'1 1 m 2 2 l S')} 0 R>>>>")
    _use_forms(doc, page, {"A": inner})
    pdf = pymupdf.open("pdf", doc.tobytes())
    monkeypatch.setattr(
        pymupdf.Page, "get_cdrawings", lambda *_a, **_k: pytest.fail("MuPDF was asked to draw")
    )
    with pytest.raises(primitives.TooComplex) as caught:
        primitives.build(
            pdf, pdf[0], primitives.ExtractBudget(scan=content_ops.ScanBudget(**budget))
        )
    assert caught.value.reason == reason


def test_s1_a_form_inside_itself_is_a_verdict_not_a_silent_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, b"/A Do")
    form = _form(doc, b"/A Do")
    doc.xref_set_key(form, "Resources", f"<</XObject<</A {form} 0 R>>>>")
    _use_forms(doc, page, {"A": form})
    pdf = pymupdf.open("pdf", doc.tobytes())
    monkeypatch.setattr(
        pymupdf.Page, "get_cdrawings", lambda *_a, **_k: pytest.fail("MuPDF was asked to draw")
    )
    with pytest.raises(primitives.TooComplex):
        primitives.build(pdf, pdf[0], primitives.ExtractBudget())


def test_s1_a_stream_that_cannot_be_measured_is_past_the_limit() -> None:
    class Broken:
        def xref_get_key(self, *_a: Any) -> Any:
            raise MemoryError

    assert content_ops.stream_size(Broken(), 1, 1_000) == 1_001


def test_s1_a_content_that_cannot_be_read_is_a_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = pymupdf.open()
    _raw_page(doc, b"0 0 m 5 5 l S")
    pdf = pymupdf.open("pdf", doc.tobytes())

    def bomb(self: Any, *_a: Any) -> Any:
        raise RuntimeError("compression bomb detected")

    monkeypatch.setattr(pymupdf.Page, "read_contents", bomb)
    with pytest.raises(primitives.TooComplex):
        primitives.build(pdf, pdf[0], primitives.ExtractBudget())


# ------------------------------------------------------------------------------ S-2
def test_s2_a_long_run_of_digits_ending_in_a_letter_is_read_in_linear_time() -> None:
    started = time.process_time()
    tokens = list(content_ops._tokens(b"1" * 1_000_000 + b"x 1 2 l"))
    short = list(content_ops._tokens((b"1" * 60 + b"x ") * 20_000))
    assert time.process_time() - started < 2.0  # quadratic: hours
    assert tokens[0][0] == "o" and [t[0] for t in tokens[1:]] == ["n", "n", "o"]
    assert len(short) == 20_000


@pytest.mark.parametrize("word", [b"12", b"-3.5", b"+.5", b"7.", b"0"])
def test_s2_numbers_are_still_numbers(word: bytes) -> None:
    assert list(content_ops._tokens(word)) == [("n", word)]


# ------------------------------------------------------------------------------ review #3, S-3
def _raw_line(text: str, x: float, baseline: float, size: float, step: float) -> dict[str, Any]:
    chars = []
    for i, c in enumerate(text):
        x0 = x + i * step
        chars.append(
            {
                "c": c,
                "bbox": (x0, baseline - 0.8 * size, x0 + step, baseline + 0.2 * size),
                "origin": (x0, baseline),
            }
        )
    span = {"font": "F", "size": size, "color": 0, "chars": chars}
    return {"dir": (1.0, 0.0), "wmode": 0, "spans": [span]}


def _text(lines: list[dict[str, Any]]) -> native_text.TextResult:
    identity = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
    return native_text.from_rawdict({"blocks": [{"type": 0, "lines": lines}]}, identity, [])


def test_s3_long_lines_that_touch_vertically_are_compared_in_linear_time() -> None:
    word = "".join("ab"[i % 2] for i in range(2_400))
    lines = [_raw_line(word, 0.0, 10 + 0.4 * k, 0.5, 0.3) for k in range(8)]
    started = time.monotonic()
    result = _text(lines)
    assert time.monotonic() - started < 4.0  # 16.6 s before
    assert len(result.lines) == 8 and result.overlaps == []


def test_s3_a_column_of_twenty_thousand_short_lines_is_capped_before_the_overlap_pass() -> None:
    lines = [_raw_line("ab", 10.0, 5 + 0.25 * k, 0.2, 0.15) for k in range(20_000)]
    started = time.monotonic()
    result = _text(lines)
    assert time.monotonic() - started < 15.0  # 33 s in the overlap pass alone before
    assert len(result.lines) == native_text.MAX_LINES and "lines" in result.truncated


def test_s3_the_overlap_pass_has_a_budget_and_says_when_it_ran_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lines = [_raw_line("abcdef", 10.0, 20.0 + 3 * k, 12.0, 6.0) for k in range(6)]
    assert _text(lines).overlaps  # the lines do overlap, and the pass finds them
    monkeypatch.setattr(native_text, "MAX_OVERLAP_WORK", 5)
    assert "overlaps" in _text(lines).truncated


def _joined(lines: list[dict[str, Any]]) -> list[native_text.Joined]:
    identity = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    raw_lines = native_text._read({"blocks": [{"type": 0, "lines": lines}]}, identity)
    return native_text._joined_lines([[s for s in spans if s.chars] for spans in raw_lines])


def test_s3_the_overlap_index_agrees_with_the_plain_comparison() -> None:
    random = __import__("random").Random(7)
    raw = [
        _raw_line(
            "".join(random.choice("abcdefgh") for _ in range(random.randint(3, 12))),
            random.uniform(0, 30),
            20 + random.uniform(0, 12),
            random.uniform(6, 12),
            random.uniform(2, 7),
        )
        for _ in range(40)
    ]
    joined = _joined(raw)
    crossed = 0
    for i, a in enumerate(joined):
        for b in joined[i + 1 :]:
            plain = any(
                (area := native_text._overlap_area(ca, cb)) > 0
                and area
                >= native_text.OVERLAP_MIN_AREA
                * min((ca.x1 - ca.x0) * (ca.y1 - ca.y0), (cb.x1 - cb.x0) * (cb.y1 - cb.y0))
                for ca in a.chars
                for cb in b.chars
            )
            native_text._index(a)
            native_text._index(b)
            assert native_text._crossed(a, b, native_text._Work(10**9)) == plain
            crossed += plain
    assert crossed > 0  # the sample holds pairs that cross and pairs that do not


# ------------------------------------------------------------------------------ review #4, S-5
def test_r4_names_leave_clean_and_without_the_path_separator(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = _raw_page(
        doc, b"/X#0Aevil Do /A#2FB Do /Tag#1b#5b31m#0aX BMC 5 5 m 50 50 l S EMC /Fm#2F Do"
    )
    _use_forms(
        doc,
        page,
        {
            "X#0Aevil": _form(doc, b"1 1 m 9 9 l S"),
            "A#2FB": _form(doc, b"2 2 m 8 8 l S"),
            "Fm#2F": _form(doc, b"3 3 m 7 7 l S"),
        },
    )
    frame = _extract(_save(doc, tmp_path / "names.pdf"))
    meta, parsed = _page_json(frame), _bundle(frame)
    assert meta["attribution"] == "exact"
    names = sorted(x["name"] for x in meta["xobjects"])
    slash = chr(0x2215)
    assert names == [f"A{slash}B", f"Fm{slash}", "Xevil"]
    texts = names + [str(g[1]) for g in parsed["groups"]]
    assert all(not any(ord(c) < 32 or ord(c) == 127 for c in t) for t in texts)
    assert "Tag[31mX" in [str(g[1]) for g in parsed["groups"]]  # the ESC is gone, the rest stays
    assert not any("/" in str(g[1]) for g in parsed["groups"] if g[0] == "m")


# ------------------------------------------------------------------------------ review #5
ARC = b"10 10 m 10 110 110 110 110 10 c S"


def test_r5_the_box_of_a_form_holds_the_control_points_of_its_curves(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, b"/Fm0 Do 1 0 0 1 100 0 cm /Fm0 Do")
    _use_forms(doc, page, {"Fm0": _form(doc, ARC)})
    frame = _extract(_save(doc, tmp_path / "arc.pdf"))
    (xobject,) = _page_json(frame)["xobjects"]
    x0, y0, x1, y1 = xobject["box"]
    assert y1 - y0 >= 99.0 and x1 - x0 >= 199.0  # the arc's control polygon, not a flat line
    (group,) = [g for g in _page_json(frame)["groups"] if g["kind"] == "xobject"]
    assert all(box[3] - box[1] >= 99.0 for box in group["boxes"])


def test_r5_one_box_function_serves_the_xobject_and_the_reuse_boxes() -> None:
    cols = {
        "kind": [contract.KIND_CURVE, contract.KIND_QUAD, contract.KIND_LINE],
        "x0": [0, 5, 0],
        "y0": [0, 5, 0],
        "x1": [10, 6, 3],
        "y1": [0, 6, 4],
        "cx0": [2, 1, 99],
        "cy0": [-7, 9, 99],
        "cx1": [8, 4, 99],
        "cy1": [7, -3, 99],
    }
    assert reuse.extent(cols, 0) == (0, -7, 10, 7)
    assert reuse.extent(cols, 1) == (1, -3, 6, 9)
    assert reuse.extent(cols, 2) == (0, 0, 3, 4)  # a line has no controls: the columns hold zeros


# ------------------------------------------------------------------------------ review #6
@pytest.mark.parametrize(
    "content",
    [
        b"10 10 20 20 re f 10 10 20 20 re S 50 50 m 60 60 l S",
        b"0 0 m 10 0 l 10 10 l f 0 0 m 10 0 l 10 10 l S 5 5 m 6 6 l S",
        b"0 0 m 10 0 l 10 10 l h f 0 0 m 10 0 l 10 10 l s 5 5 m 6 6 l S",
        b"1 0 0 rg 10 10 20 20 re f 0 0 1 RG 4 w 10 10 20 20 re S",
        b"10 10 20 20 re f q 10 10 20 20 re S Q",
        # fill then stroke of DIFFERENT paths stay two paths
        b"10 10 20 20 re f 10 10 21 20 re S",
        b"0 0 m 10 0 l 10 10 l f 0 0 m 10 0 l 10 10 l s",
    ],
)
def test_r6_a_fill_then_a_stroke_of_one_path_takes_both_paints(content: bytes) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, content)
    paths = [p for p in page.get_cdrawings(extended=True) if p.get("type") in primitives.PATH_TYPES]
    member = membership.trace(page, paths, 1_000_000)
    assert member.reason is None, ([p["type"] for p in paths], member.reason)
    assert len(member.x) == len(paths)


def test_r6_the_attribution_of_an_exported_style_page_is_exact(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _raw_page(doc, b"/Sym BMC 10 10 20 20 re f 10 10 20 20 re S EMC 50 50 m 60 60 l S")
    assert _page_json(_extract(_save(doc, tmp_path / "fs.pdf")))["attribution"] == "exact"


# ------------------------------------------------------------------------------ review #7, S-7
def test_r7_the_frame_never_passes_the_answer_cap_even_when_pages_fill_it(tmp_path: Path) -> None:
    body, bundle = b"j" * frames.MAX_PAGE_JSON_BYTES_V2, b"EPP1" + b"p" * (12 * 1024 * 1024 - 4)

    def run(request: Any, **_kwargs: Any) -> sandbox.ChildResult:
        if request["op"] == "open":
            return sandbox.ChildResult(sandbox.Outcome.OK, b'{"ok":true,"result":{"page_count":8}}')
        number = request["page"]
        parts = [
            frames.Part(number, "page_json", f"p{number}.json", body),
            frames.Part(number, "primitives", f"p{number}.epp1", bundle),
        ]
        return sandbox.ChildResult(sandbox.Outcome.OK, frames.encode("extract", parts, "x"))

    path = tmp_path / "any.pdf"
    path.write_bytes(b"%PDF-")
    blob = page_runner.extract(path, [1, 2, 3, 4, 5], run=run)
    assert len(blob) <= frames.MAX_EXTRACT_ANSWER  # 1,361 bytes over before
    got = frames.decode(blob)
    verdicts = {
        p.page: json.loads(p.data) for p in got.parts if p.kind == "page_json" and p.page > 3
    }
    assert verdicts == {
        4: {"page_no": 4, "failed": "not_attempted"},
        5: {"page_no": 5, "failed": "not_attempted"},
    }
    assert {p.page for p in got.parts if p.kind == "primitives"} == {1, 2, 3}


# ------------------------------------------------------------------------------ review #8, S-10
def _frame_with_header(head: bytes, data: bytes = b"") -> bytes:
    return frames.MAGIC + struct.pack(">I", len(head)) + head + data


def test_r8_a_header_nested_past_the_parser_is_a_frame_error() -> None:
    with pytest.raises(frames.FrameError):
        frames.decode(_frame_with_header(b'{"a":' + b"[" * 200_000))
    with pytest.raises(frames.FrameError):
        frames.decode(_frame_with_header(b"[" * 200_000))


def _entry(name: str, data: bytes, page: int = 1) -> dict[str, Any]:
    return {
        "page": page,
        "kind": "page_json",
        "name": name,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _header(parts: list[dict[str, Any]], op: str = "extract") -> bytes:
    head = {"schema": 2, "op": op, "service_version": "x", "parts": parts}
    return json.dumps(head, sort_keys=True, separators=(",", ":")).encode()


def test_r8_a_part_name_used_twice_is_refused() -> None:
    entries = [_entry("p1.json", b"{}"), _entry("p1.json", b"{}", page=2)]
    with pytest.raises(frames.FrameError):
        frames.decode(_frame_with_header(_header(entries), b"{}{}"))
    with pytest.raises(frames.FrameError):
        frames.encode(
            "extract",
            [
                frames.Part(1, "page_json", "a.json", b"{}"),
                frames.Part(2, "page_json", "a.json", b""),
            ],
            "x",
        )


@pytest.mark.parametrize("page", [0, -1, 1_000_001])
def test_r8_a_page_number_out_of_range_is_refused(page: int) -> None:
    entries = [_entry("p1.json", b"{}", page=page)]
    with pytest.raises(frames.FrameError):
        frames.decode(_frame_with_header(_header(entries), b"{}"))
    with pytest.raises(frames.FrameError):
        frames.encode("extract", [frames.Part(page, "page_json", "p.json", b"{}")], "x")


def test_r8_the_frame_must_be_the_operation_that_was_asked_for() -> None:
    blob = _frame_with_header(_header([_entry("p1.json", b"{}")]), b"{}")
    assert frames.decode(blob, op="extract").parts
    with pytest.raises(frames.FrameError):
        frames.decode(blob, op="render")


# ------------------------------------------------------------------------------ review #9, S-7
def _fake_page(width: float, height: float) -> Any:
    return types.SimpleNamespace(rect=types.SimpleNamespace(width=width, height=height))


@pytest.mark.parametrize("levels", [(0, 1), (2,)])
@pytest.mark.parametrize("shape", [(250_000.0, 20.0), (20.0, 250_000.0), (30_000.0, 30_000.0)])
def test_r9_the_tiles_of_a_request_never_pass_the_part_bound(
    levels: tuple[int, ...], shape: tuple[float, float]
) -> None:
    page = _fake_page(*shape)
    base = 1 if 1 in levels else 2
    scale = render._scale_for(page, render.LEVEL_DPI[base], levels)
    assert render._tile_count(shape[0], shape[1], scale, levels) <= frames.MAX_PARTS
    assert 0 < scale <= render.LEVEL_DPI[base] / render.POINTS_PER_INCH


def test_r9_a_very_wide_page_renders_at_a_lower_scale_and_says_so(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=250_000, height=20)
    page.draw_line((0, 10), (250_000, 10))
    path = _save(doc, tmp_path / "wide.pdf")
    answer = child.handle({"op": "render", "path": str(path), "page": 1, "levels": [0, 1]})
    assert isinstance(answer, bytes)
    frame = frames.decode(answer, op="render")
    assert len(frame.parts) <= frames.MAX_PARTS
    deep = {lv["level"]: lv for lv in frame.header["levels"]}[1]
    assert deep["dpi"] < 100.0 and deep["cols"] * deep["rows"] <= 256


# ------------------------------------------------------------------------------ review #10
def test_r10_page_zero_is_refused_by_the_child() -> None:
    document = types.SimpleNamespace(page_count=3)
    with pytest.raises(contract.ContractError) as caught:
        child._extract(document, {"page": 0})
    assert (caught.value.status, caught.value.code) == (422, contract.BAD_RANGE)
    with pytest.raises(contract.ContractError):
        child._render(document, {"page": 0, "levels": [0, 1]})


@pytest.mark.parametrize("pages", ["0", "0-2", "1-20", "3-1", "x", "1,2,3,4,5,6,7,8,9"])
def test_r10_the_command_line_validates_pages_like_the_contract(
    pages: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as caught:
        cli.main(["extract", str(tmp_path / "x.pdf"), "--pages", pages, "--out", str(tmp_path)])
    assert caught.value.code == 2


def test_r10_the_command_line_accepts_the_pages_the_contract_accepts() -> None:
    assert cli._pages_argument("1-3,5") == [1, 2, 3, 5]
    assert cli._pages_argument("8") == [8]


def test_r10_render_page_zero_is_refused_on_the_command_line(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as caught:
        cli.main(["render", str(tmp_path / "x.pdf"), "--page", "0", "--out", str(tmp_path)])
    assert caught.value.code == 2


# ------------------------------------------------------------------------------ S-10 (writer)
def _fake_frame(names: list[str]) -> bytes:
    parts = [frames.Part(1, "page_json", name, b"{}") for name in names]
    return frames.encode("extract", parts, "x")


def test_s10_a_part_named_like_the_header_file_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(page_runner, "extract", lambda *_a, **_k: _fake_frame(["frame.json"]))
    out = tmp_path / "out"
    request: dict[str, object] = {"op": "extract", "path": "x.pdf", "pages": [1]}
    assert cli._run_frame_command("extract", request, 1, out) == 2
    assert not (out / "frame.json").exists()


def test_s10_a_symbolic_link_under_the_output_is_not_followed(tmp_path: Path) -> None:
    out, secret = tmp_path / "out", tmp_path / "secret.txt"
    out.mkdir()
    secret.write_text("keep")
    (out / "p1.json").symlink_to(secret)
    with pytest.raises(OSError):
        cli._write_part(out, "p1.json", b"overwritten")
    assert secret.read_text() == "keep"
    (out / "L0").symlink_to(tmp_path)
    with pytest.raises(OSError):
        cli._write_part(out, "L0/r000c000.png", b"x")


# ------------------------------------------------------------------------------ review #11
def test_r11_the_wire_widths_are_fixed_and_the_docstring_names_every_column() -> None:
    for name, code in primitives.COLUMNS:
        assert array.array(code).itemsize == primitives.COLUMN_WIDTH[code], name
        assert name in (primitives.__doc__ or "")
    doc = primitives.__doc__ or ""
    for word in ("upper-left", "control 1", "closed marker", "``line``", "U+2215", "groups[].n"):
        assert word in doc, word


def test_r11_xobject_g_and_reuse_group_number_are_two_different_keys(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, b"/Fm0 Do 1 0 0 1 100 0 cm /Fm0 Do")
    _use_forms(doc, page, {"Fm0": _form(doc, b"10 10 20 20 re S 30 30 m 40 40 l S 5 5 m 6 9 l S")})
    meta = _page_json(_extract(_save(doc, tmp_path / "reuse.pdf")))
    assert all("g" in x for x in meta["xobjects"])
    assert meta["groups"] and all("n" in g and "g" not in g for g in meta["groups"])


# ------------------------------------------------------------------------------ QA-B-3
def test_qa3_a_link_into_another_file_has_its_own_kind(tmp_path: Path) -> None:
    doc = pymupdf.open()
    doc.new_page(width=300, height=200)
    doc.new_page(width=300, height=200)
    doc[0].insert_link(
        {
            "kind": pymupdf.LINK_GOTOR,
            "from": pymupdf.Rect(10, 10, 50, 25),
            "file": "other.pdf",
            "page": 1,
        }
    )
    (link,) = _page_json(_extract(_save(doc, tmp_path / "gotor.pdf")))["links"]
    assert (link["kind"], link["dest"], link["page"]) == ("gotor", "other.pdf", 2)
    assert links.LINK_KINDS[pymupdf.LINK_GOTO] == "goto"


# ------------------------------------------------------------------------------ QA-B-4, S-4
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1.5, (150, False)),
        (3e9, (2**31 - 1, True)),
        (-3e9, (-(2**31), True)),
        (math.inf, (2**31 - 1, True)),
        (-math.inf, (-(2**31), True)),
        (math.nan, (0, True)),
    ],
)
def test_qa4_a_coordinate_past_the_i32_range_is_held_and_flagged(
    value: float, expected: tuple[int, bool]
) -> None:
    assert primitives._hundredths(value) == expected


def test_qa4_a_huge_media_box_does_not_overflow_a_clipped_line(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = _raw_page(doc, b"0 0 m 3e7 3e7 l S 10 10 m 20 20 l S", width=200, height=200)
    doc.xref_set_key(page.xref, "MediaBox", "[0 0 3e7 3e7]")
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    frame = _extract(_save(doc, tmp_path / "huge.pdf"), [1, 2])
    assert _page_json(frame, 2)["stats"]["primitives"] == 1
    assert "failed" not in _page_json(frame, 1) or _page_json(frame, 1)["failed"] == "too_complex"


# ------------------------------------------------------------------------------ QA-B-5
def test_qa5_one_page_that_fails_does_not_fail_its_neighbours(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = primitives.extract_page

    def flaky(document: Any, number: int, budget: Any, *, outline: bool) -> tuple[bytes, bytes]:
        if number == 1:
            raise RuntimeError("syntax error: cannot parse")
        return real(document, number, budget, outline=outline)

    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    path = _save(doc, tmp_path / "two.pdf")
    monkeypatch.setattr(primitives, "extract_page", flaky)

    def run(request: Any, **_kwargs: Any) -> sandbox.ChildResult:
        try:  # the failure ends the page's child (exit 4); the parent gives the verdict
            answer = child.handle(dict(request))
        except RuntimeError:
            return sandbox.ChildResult(sandbox.Outcome.FAILED)
        data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        return sandbox.ChildResult(sandbox.Outcome.OK, data)

    frame = frames.decode(page_runner.extract(path, [1, 2], run=run))
    assert _page_json(frame, 1) == {"page_no": 1, "failed": "parse_error"}
    assert _page_json(frame, 2)["stats"]["primitives"] == 1


@pytest.mark.parametrize("error", [MemoryError(), RuntimeError("code=2: realloc (9 bytes) failed")])
def test_qa5_a_memory_failure_ends_the_pages_child_as_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def fail(*_a: Any, **_k: Any) -> Any:
        raise error

    doc = pymupdf.open()
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    path = _save(doc, tmp_path / "one.pdf")
    monkeypatch.setattr(primitives, "extract_page", fail)
    with pytest.raises(type(error)):
        child.handle({"op": "extract", "path": str(path), "page": 1})
    assert child.is_allocation_failure(error)  # ``child.main`` exits 3 for it


# ------------------------------------------------------------------------------ S-4
def test_s4_seventy_thousand_marked_sections_are_not_a_500(tmp_path: Path) -> None:
    doc = pymupdf.open()
    _raw_page(doc, b"".join(b"/T%d BMC 0 0 m 1 1 l S EMC\n" % i for i in range(70_000)))
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    frame = _extract(_save(doc, tmp_path / "sections.pdf"), [1, 2])
    assert _page_json(frame, 2)["stats"]["primitives"] == 1
    meta = _page_json(frame, 1)
    assert meta.get("failed") == "too_complex" or meta["attribution"] == "unavailable"


def test_s4_a_group_table_past_the_column_is_unavailable_not_an_overflow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(membership, "_MAX_GROUPS", 5)
    doc = pymupdf.open()
    page = _raw_page(doc, b"".join(b"/T%d BMC 0 0 m 1 1 l S EMC\n" % i for i in range(20)))
    paths = [p for p in page.get_cdrawings(extended=True) if p.get("type") in primitives.PATH_TYPES]
    member = membership.trace(page, paths, 1_000_000)
    assert member.reason == "groups" and list(member.m) == []


# ------------------------------------------------------------------------------ S-6
def test_s6_a_lone_surrogate_never_reaches_the_text() -> None:
    result = _text([_raw_line("a\ud800b\udfffc", 10.0, 20.0, 12.0, 6.0)])
    for text in [s["text"] for s in result.spans] + [line["text"] for line in result.lines]:
        text.encode("utf-8")  # a surrogate would raise here
        assert "\ud800" not in text and "\udfff" not in text
    assert "�" in result.lines[0]["text"]
    assert contract.clean("a\ud800b", 10) == "ab"
    json.dumps(result.lines, ensure_ascii=False).encode("utf-8")


# ------------------------------------------------------------------------------ QA-B-6 (a, b)
def test_qa6_the_spans_and_the_line_characters_have_caps_and_say_when_they_cut() -> None:
    lines = []
    for k in range(1_500):  # twelve spans per line, apart: 18,000 span entries
        spans = [
            _raw_line("abcd", 10.0 + 2 * n, 5 + 0.5 * k, 0.4, 0.3)["spans"][0] for n in range(12)
        ]
        lines.append({"dir": (1.0, 0.0), "wmode": 0, "spans": spans})
    result = _text(lines)
    assert len(result.spans) <= native_text.MAX_SPANS and "spans" in result.truncated
    assert all(o["a"] < len(result.lines) and o["b"] < len(result.lines) for o in result.overlaps)
    carried = sum(len(line["chars"]) for line in result.lines)
    assert carried <= native_text.MAX_SPAN_CHARS


def test_qa6_a_line_cut_at_the_text_cap_is_flagged() -> None:
    text = "".join("ab"[i % 2] for i in range(native_text.MAX_TEXT_CHARS + 50))
    result = _text([_raw_line(text, 0.0, 20.0, 0.5, 0.4)])
    assert len(result.lines[0]["text"]) == native_text.MAX_TEXT_CHARS
    assert "line_text" in result.truncated
    assert "line_text" not in _text([_raw_line("ab", 0.0, 20.0, 0.5, 0.4)]).truncated


# ------------------------------------------------------------------------------ QA-B-1
def test_qa1_the_style_table_is_indexed_not_searched() -> None:
    table = primitives.Interned()
    started = time.process_time()
    for i in range(30_000):
        primitives._intern(table, [round(0.001 + i * 0.0001, 4), 0, -1, "[] 0", 0, 0, 1.0])
    assert time.process_time() - started < 1.0
    assert len(table) == 30_000
    assert primitives._intern(table, [0.001, 0, -1, "[] 0", 0, 0, 1.0]) == 0
    assert (
        primitives._intern(table, [0.001, 0, -1, "[] 0", 0, 0, 1.0]) == 0 and len(table) == 30_000
    )


def test_qa1_the_table_still_refuses_a_value_past_the_u16_index() -> None:
    table = primitives.Interned(range(primitives.MAX_TABLE))
    with pytest.raises(primitives.TooComplex):
        primitives._intern(table, "one more")


# ------------------------------------------------------------------------------ the corners
def test_r11_the_corner_columns_mean_what_the_docstring_says(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.draw_bezier((10, 100), (30, 80), (60, 120), (90, 100))
    page.draw_quad(pymupdf.Quad((10, 150), (60, 150), (10, 170), (60, 170)))
    rows = _bundle(_extract(_save(doc, tmp_path / "kinds.pdf")))["cols"]
    curve, quad = (
        {name: rows[name][i] for name in rows if name not in ("seq", "item")}
        for i in (rows["kind"].index(contract.KIND_CURVE), rows["kind"].index(contract.KIND_QUAD))
    )
    assert (curve["x0"], curve["y0"], curve["x1"], curve["y1"]) == (1000, 10000, 9000, 10000)
    assert (curve["cx0"], curve["cy0"], curve["cx1"], curve["cy1"]) == (3000, 8000, 6000, 12000)
    # upper-left, upper-right, lower-left, lower-right of the quad as PyMuPDF labels them
    assert [quad[k] for k in ("x0", "y0", "x1", "y1", "cx0", "cy0", "cx1", "cy1")] == [
        1000, 15000, 6000, 15000, 1000, 17000, 6000, 17000,
    ]  # fmt: skip
