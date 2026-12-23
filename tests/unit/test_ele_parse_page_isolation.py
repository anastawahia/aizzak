"""INC-2 ``PR-B2``: one child per page (``INC2-AC-6``; design section 5.1).

A crash, a timeout or running out of memory is a verdict on ITS page, and the neighbour comes back
in the same answer. The hostile files are the routes the reviews found past the pre-scan (S-17,
S-18, S-19, review #21 and #22): each is shown to do what it says on a small copy (MuPDF draws what
the scan did not count) and then sent, at full size, through real children. In CI the limits are
scaled down (3 s, 512 MiB); ``RUN_ELE_PARSE_TIMING=1`` runs the same files under the real ones.

Synthetic PDFs only, generated in ``tmp_path``.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import __main__ as cli
from services.ele_parse import (
    app,
    child,
    content_ops,
    contract,
    frames,
    page_runner,
    primitives,
    sandbox,
)


def _stream(doc: Any, content: bytes, dictionary: str = "<<>>") -> int:
    xref: int = doc.get_new_xref()
    doc.update_object(xref, dictionary)
    doc.update_stream(xref, content, compress=True)
    return xref


def _object(doc: Any, text: str) -> int:
    xref: int = doc.get_new_xref()
    doc.update_object(xref, text)
    return xref


def _raw_page(doc: Any, content: bytes, resources: str = "<<>>") -> Any:
    page = doc.new_page(width=300, height=200)
    page.set_contents(_stream(doc, content))
    doc.xref_set_key(page.xref, "Resources", resources)
    return page


def _lines(count: int) -> bytes:
    """``count`` distinct line elements in paths of at most 1,000 segments."""
    chunks = []
    for start in range(0, count, 1_000):
        steps = b" ".join(
            b"%d %d l" % (i % 250, (i * 7) % 190 + 1)
            for i in range(start, min(start + 1_000, count))
        )
        chunks.append(b"0 0 m " + steps + b" S")
    return b"\n".join(chunks)


_FORM: Final = "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]>>"
_MASK: Final = (
    "<</Type/XObject/Subtype/Form/BBox[0 0 300 200]/Group<</S/Transparency/CS/DeviceGray>>>>"
)
_HELVETICA: Final = "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
_BAD_NAME: Final = "/A#e9"  # one byte, not UTF-8


def _type3(doc: Any, elements: int) -> int:
    """A Type 3 font whose glyph ``a`` paints ``elements`` lines."""
    glyph = _stream(doc, b"10 0 0 0 10 10 d1 " + _lines(elements))
    return _object(
        doc,
        "<</Type/Font/Subtype/Type3/FontBBox[0 0 10 10]/FontMatrix[0.001 0 0 0.001 0 0]"
        f"/CharProcs<</a {glyph} 0 R>>/Encoding<</Type/Encoding/Differences[97/a]>>"
        "/FirstChar 97/LastChar 97/Widths[10]>>",
    )


def _text(shows: int) -> bytes:
    """``shows`` strings of ten characters, each placed on the page (text off it is clipped)."""
    return b"BT /F1 6 Tf " + b"1 0 0 1 10 100 Tm (aaaaaaaaaa) Tj " * shows + b"ET"


# ------------------------------------------------------------------------------ the fifteen routes
# each builder takes (doc, big): ``big`` is the hostile file, else the small proof of the route


def _gs_type3_font(doc: Any, big: bool) -> None:  # S-17 (a)
    font = _type3(doc, 10_000 if big else 100)
    state = _object(doc, f"<</Type/ExtGState/Font[{font} 0 R 12]>>")
    shown = b"a" * (450 if big else 3)
    _raw_page(
        doc, b"/GS0 gs BT 10 10 Td (" + shown + b") Tj ET", f"<</ExtGState<</GS0 {state} 0 R>>>>"
    )


def _direct_annotation(doc: Any, big: bool) -> None:  # S-17 (b)
    form = _stream(doc, _lines(100_000 if big else 100), _FORM)
    appearance = _stream(
        doc,
        b"/Fm Do " * (100 if big else 1),
        f"<</Type/XObject/Subtype/Form/BBox[0 0 300 200]/Resources<</XObject<</Fm {form} 0 R>>>>>>",
    )
    page = _raw_page(doc, b"")
    doc.xref_set_key(
        page.xref,
        "Annots",
        f"[<</Type/Annot/Subtype/Square/Rect[0 0 300 200]/AP<</N {appearance} 0 R>>>>]",
    )


def _bad_name_do(doc: Any, big: bool) -> None:  # S-17 (c), #21 (c)
    form = _stream(doc, _lines(100_000 if big else 100), _FORM)
    _raw_page(
        doc,
        f"{_BAD_NAME} Do ".encode() * (100 if big else 1),
        f"<</XObject<<{_BAD_NAME} {form} 0 R>>>>",
    )


def _bad_name_in_annotation(doc: Any, big: bool) -> None:  # S-17 (c)
    form = _stream(doc, _lines(100_000 if big else 100), _FORM)
    appearance = _stream(
        doc,
        f"{_BAD_NAME} Do ".encode() * (100 if big else 1),
        f"<</Type/XObject/Subtype/Form/BBox[0 0 300 200]"
        f"/Resources<</XObject<<{_BAD_NAME} {form} 0 R>>>>>>",
    )
    page = _raw_page(doc, b"")
    annot = _object(
        doc, f"<</Type/Annot/Subtype/Square/Rect[0 0 300 200]/AP<</N {appearance} 0 R>>>>"
    )
    doc.xref_set_key(page.xref, "Annots", f"[{annot} 0 R]")


def _bad_name_gs_mask(doc: Any, big: bool) -> None:  # S-17 (c)
    mask = _stream(doc, _lines(45_000 if big else 100), _MASK)
    _raw_page(
        doc,
        f"{_BAD_NAME} gs ".encode() + b"0 0 5 5 re f " * (200 if big else 1),
        f"<</ExtGState<<{_BAD_NAME}<</SMask<</Type/Mask/S/Luminosity/G {mask} 0 R>>>>>>>>",
    )


def _bad_name_type3(doc: Any, big: bool) -> None:  # S-17 (c), #21 (c)
    font = _type3(doc, 10_000 if big else 100)
    shown = b"a" * (450 if big else 3)
    _raw_page(
        doc,
        b"BT " + _BAD_NAME.encode() + b" 10 Tf 10 10 Td (" + shown + b") Tj ET",
        f"<</Font<<{_BAD_NAME} {font} 0 R>>>>",
    )


def _tiling_pattern(doc: Any, big: bool) -> None:  # S-17 (d), #22
    cell = _stream(
        doc,
        _lines(100_000 if big else 100),
        "<</Type/Pattern/PatternType 1/PaintType 1/TilingType 1/BBox[0 0 300 200]"
        "/XStep 300/YStep 200/Resources<<>>>>",
    )
    _raw_page(
        doc,
        b"/Pattern cs /P1 scn " + b"0 0 300 200 re f " * (100 if big else 1),
        f"<</Pattern<</P1 {cell} 0 R>>>>",
    )


def _inline(doc: Any, after: bytes, resources: str, *, spaced: bool) -> None:
    """An inline image that MuPDF reads by its length, then ``after``. ``spaced``: the data holds
    a fake ``EI`` and a ``(``; else the real ``EI`` has no white space before it."""
    if spaced:
        image = b"BI /W 5 /H 1 /BPC 8 /CS /G ID  EI (\nEI\n"
    else:
        image = b"BI /W 1 /H 1 /BPC 8 /CS /G ID xEI\n"
    _raw_page(doc, image + after, resources)


def _fake_ei_then_form(doc: Any, big: bool) -> None:  # S-17 (e), #21 (a)
    form = _stream(doc, _lines(100_000 if big else 100), _FORM)
    _inline(doc, b"/Fm Do " * (100 if big else 1), f"<</XObject<</Fm {form} 0 R>>>>", spaced=True)


def _ei_without_space(doc: Any, big: bool) -> None:  # S-17 (e), #21 (a)
    form = _stream(doc, _lines(100_000 if big else 100), _FORM)
    _inline(doc, b"/Fm Do " * (100 if big else 1), f"<</XObject<</Fm {form} 0 R>>>>", spaced=False)


def _fake_ei_then_mask(doc: Any, big: bool) -> None:  # S-17 (e)
    mask = _stream(doc, _lines(45_000 if big else 100), _MASK)
    _inline(
        doc,
        b"/GS0 gs " + b"0 0 5 5 re f " * (200 if big else 3),
        f"<</ExtGState<</GS0<</SMask<</Type/Mask/S/Luminosity/G {mask} 0 R>>>>>>>>",
        spaced=True,
    )


def _fake_ei_then_text(doc: Any, big: bool) -> None:  # S-17 (e)
    _inline(doc, _text(300_000 if big else 30), f"<</Font<</F1 {_HELVETICA}>>>>", spaced=True)


def _ink_without_appearance(doc: Any, big: bool) -> None:  # S-17 (f)
    count = 1_000_000 if big else 1_000
    points = " ".join(f"{i % 290} {(i * 7) % 190}" for i in range(count))
    ink = _object(
        doc, f"<</Type/Annot/Subtype/Ink/Rect[0 0 300 200]/C[1 0 0]/InkList[[{points}]]>>"
    )
    page = _raw_page(doc, b"")
    doc.xref_set_key(page.xref, "Annots", f"[{ink} 0 R]")


def _tounicode_x32(doc: Any, big: bool) -> None:  # S-18
    expansion = "".join(f"{0x41 + i % 26:04X}" for i in range(32))
    cmap = _stream(
        doc,
        b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
        b"1 begincodespacerange <00> <FF> endcodespacerange "
        b"1 beginbfchar <61> <" + expansion.encode() + b"> endbfchar endcmap end end",
    )
    font = _object(doc, f"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/ToUnicode {cmap} 0 R>>")
    _raw_page(doc, _text(24_000 if big else 3), f"<</Font<</F1 {font} 0 R>>>>")


def _long_dash_array(doc: Any, big: bool) -> None:  # S-19
    dash = b"[" + b"1 " * (200_000 if big else 1_000) + b"] 0 d "
    _raw_page(doc, dash + b"0 0 m 5 5 l S " * (20_000 if big else 3))


def _long_layer_name(doc: Any, big: bool) -> None:  # S-19
    page = doc.new_page(width=300, height=200)
    layer = doc.add_ocg("L" * (1_000_000 if big else 10_000))
    page.set_contents(
        _stream(doc, b"/OC /P1 BDC " + b"0 0 m 5 5 l S " * (20_000 if big else 3) + b"EMC")
    )
    doc.xref_set_key(page.xref, "Resources", f"<</Properties<</P1 {layer} 0 R>>>>")


_ROUTES: Final[dict[str, Callable[[Any, bool], None]]] = {
    "gs_type3_font": _gs_type3_font,
    "direct_annotation": _direct_annotation,
    "bad_name_do": _bad_name_do,
    "bad_name_in_annotation": _bad_name_in_annotation,
    "bad_name_gs_mask": _bad_name_gs_mask,
    "bad_name_type3": _bad_name_type3,
    "tiling_pattern": _tiling_pattern,
    "fake_ei_then_form": _fake_ei_then_form,
    "ei_without_space": _ei_without_space,
    "fake_ei_then_mask": _fake_ei_then_mask,
    "fake_ei_then_text": _fake_ei_then_text,
    "ink_without_appearance": _ink_without_appearance,
    "tounicode_x32": _tounicode_x32,
    "long_dash_array": _long_dash_array,
    "long_layer_name": _long_layer_name,
}


def _file(path: Path, build: Callable[[Any, bool], None], big: bool) -> Path:
    """The hostile page, then a healthy neighbour of one line."""
    doc = pymupdf.open()
    build(doc, big)
    doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    path.write_bytes(doc.tobytes(deflate=True))
    return path


_ELEMENT_ROUTES: Final = sorted(
    set(_ROUTES) - {"fake_ei_then_text", "tounicode_x32", "long_dash_array", "long_layer_name"}
)
_CI_LIMITS: Final[Mapping[str, sandbox.OpLimits]] = {
    "open": sandbox.OpLimits(memory_mb=512, page_wall_s=3.0),
    "extract": sandbox.OpLimits(
        memory_mb=512, page_wall_s=3.0, answer_bytes=page_runner.PAGE_ANSWER_BYTES
    ),
}


def _meta(frame: frames.Frame, number: int) -> dict[str, Any]:
    part = next(p for p in frame.parts if p.page == number and p.kind == "page_json")
    result: dict[str, Any] = json.loads(part.data)
    return result


def _drawn(path: Path) -> tuple[content_ops.Scan, list[dict[str, Any]], str]:
    """The scan of the first page, and the paths and text MuPDF makes of it."""
    document = pymupdf.open(path)
    scan = content_ops.scan_page(document, document[0], content_ops.ScanBudget())
    paths = [p for p in document[0].get_cdrawings(extended=True) if p["type"] in ("f", "s", "fs")]
    return scan, paths, document[0].get_text()


@pytest.mark.parametrize("route", _ELEMENT_ROUTES)
def test_ac6_each_route_draws_more_elements_than_the_scan_counts(
    tmp_path: Path, route: str
) -> None:
    scan, paths, _ = _drawn(_file(tmp_path / "small.pdf", _ROUTES[route], False))
    drawn = sum(len(p["items"]) for p in paths)
    assert scan.exhausted is None
    assert drawn >= 100 and scan.elements < drawn // 10, (scan.elements, drawn)


@pytest.mark.parametrize("route", ["fake_ei_then_text", "tounicode_x32"])
def test_ac6_each_text_route_shows_more_characters_than_the_scan_counts(
    tmp_path: Path, route: str
) -> None:
    scan, _paths, text = _drawn(_file(tmp_path / "small.pdf", _ROUTES[route], False))
    shown = len(text.replace("\n", ""))
    assert scan.exhausted is None
    assert shown >= 80 and scan.text_bytes < shown // 10, (scan.text_bytes, shown)


@pytest.mark.parametrize("route", ["long_dash_array", "long_layer_name"])
def test_ac6_each_long_string_is_copied_onto_every_path_unbudgeted(
    tmp_path: Path, route: str
) -> None:
    scan, paths, _ = _drawn(_file(tmp_path / "small.pdf", _ROUTES[route], False))
    carried = [len(p.get("dashes") or "") + len(p.get("layer") or "") for p in paths]
    assert scan.exhausted is None and scan.elements == 3
    assert len(carried) == 3 and min(carried) >= 1_000, carried


@pytest.mark.parametrize("route", sorted(_ROUTES))
def test_ac6_a_hostile_page_costs_only_itself(tmp_path: Path, route: str) -> None:
    path = _file(tmp_path / "hostile.pdf", _ROUTES[route], True)
    limits = sandbox.OP_LIMITS if os.environ.get("RUN_ELE_PARSE_TIMING") == "1" else _CI_LIMITS
    frame = frames.decode(page_runner.extract(path, [1, 2], limits=limits), op="extract")
    assert _meta(frame, 1)["failed"] in contract.PAGE_VERDICTS - {contract.NOT_ATTEMPTED}
    assert _meta(frame, 2)["stats"]["primitives"] == 1


# ------------------------------------------------------------------------------ fake children
def _plain_file(tmp_path: Path, pages: int = 2) -> Path:
    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    path = tmp_path / "plain.pdf"
    path.write_bytes(doc.tobytes())
    return path


def _ok(data: bytes, elapsed: float = 0.0) -> sandbox.ChildResult:
    return sandbox.ChildResult(sandbox.Outcome.OK, data, elapsed_s=elapsed)


def _opened(count: int, elapsed: float = 0.0) -> sandbox.ChildResult:
    return _ok(json.dumps({"ok": True, "result": {"page_count": count}}).encode(), elapsed)


def _parts(number: int, json_data: bytes = b"{}") -> list[frames.Part]:
    return [
        frames.Part(number, "page_json", f"p{number}.json", json_data),
        frames.Part(number, "primitives", f"p{number}.epp1", b"EPP1rest"),
    ]


def _good(number: int) -> sandbox.ChildResult:
    return _ok(frames.encode("extract", _parts(number), "x"))


def _runner(pages: Callable[[int], sandbox.ChildResult], count: int = 2) -> page_runner.Runner:
    def run(request: Mapping[str, Any], **_kwargs: Any) -> sandbox.ChildResult:
        return _opened(count) if request["op"] == "open" else pages(request["page"])

    return run


def _verdicts(blob: bytes) -> dict[int, str | None]:
    frame = frames.decode(blob, op="extract")
    return {p.page: json.loads(p.data).get("failed") for p in frame.parts if p.kind == "page_json"}


_APPLY: Final = (
    "import os, signal, sys; from services.ele_parse import sandbox; "
    "sandbox.apply_limits(sandbox.Limits(256, 30))\n"
)


@pytest.mark.parametrize(
    ("program", "outcome", "verdict"),
    [
        ("sys.exit(3)", sandbox.Outcome.MEMORY, "memory_limit"),
        ("os.kill(os.getpid(), signal.SIGKILL)", sandbox.Outcome.MEMORY, "memory_limit"),
        ("os.kill(os.getpid(), signal.SIGXCPU)", sandbox.Outcome.TIMEOUT, "timeout"),
        ("os.kill(os.getpid(), signal.SIGSEGV)", sandbox.Outcome.CRASHED, "crashed"),
        ("os.kill(os.getpid(), signal.SIGBUS)", sandbox.Outcome.CRASHED, "crashed"),
        ("os.kill(os.getpid(), signal.SIGABRT)", sandbox.Outcome.CRASHED, "crashed"),
        ("sys.exit(4)", sandbox.Outcome.FAILED, "parse_error"),
        ("import time; time.sleep(30)", sandbox.Outcome.TIMEOUT, "timeout"),
        ("os.write(1, b'x' * 5_000)", sandbox.Outcome.FAILED, "parse_error"),
        ("os.write(2, b'x' * 50_000)", sandbox.Outcome.FAILED, "parse_error"),
        (
            "os.close(1); os.close(2); import time; time.sleep(30)",
            sandbox.Outcome.TIMEOUT,
            "timeout",
        ),
    ],
)
def test_ac6_every_outcome_maps_to_its_page_verdict(
    program: str, outcome: sandbox.Outcome, verdict: str
) -> None:
    result = sandbox.run(
        {},
        timeout_s=2.0,
        limits=sandbox.Limits(256, 30),
        answer_bytes=1_000,
        argv=[sys.executable, "-c", _APPLY + program],
    )
    assert result.outcome is outcome
    (part,) = page_runner.page_parts(7, result)
    assert json.loads(part.data) == {"page_no": 7, "failed": verdict}


def test_ac6_a_page_child_cannot_refuse_the_file_for_its_neighbours(tmp_path: Path) -> None:
    def pages(number: int) -> sandbox.ChildResult:
        if number == 1:
            return sandbox.ChildResult(sandbox.Outcome.REFUSED, code=contract.ENCRYPTED)
        return _good(number)

    blob = page_runner.extract(_plain_file(tmp_path), [1, 2], run=_runner(pages))
    assert _verdicts(blob) == {1: "parse_error", 2: None}


def _bad_digest() -> bytes:
    blob = bytearray(frames.encode("extract", _parts(1), "x"))
    blob[-1] ^= 1
    return bytes(blob)


def _odd_header(header: bytes) -> bytes:
    return frames.MAGIC + len(header).to_bytes(4, "big") + header


_LIES: Final[dict[str, bytes]] = {
    "wrong_page": frames.encode("extract", _parts(2), "x"),
    "wrong_name": frames.encode(
        "extract", [_parts(1)[0], frames.Part(1, "primitives", "p2.epp1", b"EPP1")], "x"
    ),
    "wrong_magic": frames.encode(
        "extract", [_parts(1)[0], frames.Part(1, "primitives", "p1.epp1", b"nope")], "x"
    ),
    "wrong_order": frames.encode("extract", _parts(1)[::-1], "x"),
    "extra_part": frames.encode(
        "extract", [*_parts(1), frames.Part(2, "page_json", "p2.json", b"{}")], "x"
    ),
    "no_parts": frames.encode("extract", [], "x"),
    "bad_digest": _bad_digest(),
    "unknown_verdict": frames.encode(
        "extract",
        [frames.Part(1, "page_json", "p1.json", contract.failed_page(1, "encrypted"))],
        "x",
    ),
    "a_verdict_that_is_the_parents": frames.encode(
        "extract",
        [frames.Part(1, "page_json", "p1.json", contract.failed_page(1, "not_attempted"))],
        "x",
    ),
    "render_frame": frames.encode("render", _parts(1), "x"),
    "not_a_frame": b'{"ok": true, "result": {}}',
    # an unhashable ``op`` makes the frame reader raise a TypeError, not a FrameError
    "unhashable_op": _odd_header(b'{"schema":2,"op":[1],"parts":[]}'),
    "nothing": b"",
}


@pytest.mark.parametrize("lie", sorted(_LIES))
def test_ac6_a_lying_child_frame_is_a_parse_error(tmp_path: Path, lie: str) -> None:
    def pages(number: int) -> sandbox.ChildResult:
        return _ok(_LIES[lie]) if number == 1 else _good(number)

    blob = page_runner.extract(_plain_file(tmp_path), [1, 2], run=_runner(pages))
    assert _verdicts(blob) == {1: "parse_error", 2: None}


def test_ac6_a_child_frame_longer_than_a_page_may_be_is_a_parse_error() -> None:
    result = sandbox.run(
        {},
        timeout_s=30,
        limits=sandbox.Limits(256, 30),
        answer_bytes=page_runner.PAGE_ANSWER_BYTES,
        argv=[sys.executable, "-c", f"import os; os.write(1, b'x' * {17 * 1024 * 1024})"],
    )
    assert result.outcome is sandbox.Outcome.FAILED


def test_ac6_no_header_field_a_child_wrote_reaches_the_client(tmp_path: Path) -> None:
    def pages(number: int) -> sandbox.ChildResult:
        return _ok(frames.encode("extract", _parts(number), "forged", {"note": "from the child"}))

    blob = page_runner.extract(_plain_file(tmp_path), [1], run=_runner(pages))
    assert set(frames.decode(blob).header) == {"schema", "op", "service_version", "parts"}
    assert frames.decode(blob).header["service_version"] == "2.1.0"


def test_ac6_a_page_that_does_not_fit_the_answer_is_not_attempted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reserved = frames.MAX_HEADER_BYTES + len(frames.MAGIC) + 4
    monkeypatch.setattr(frames, "MAX_EXTRACT_ANSWER", reserved + 5_000)

    def pages(number: int) -> sandbox.ChildResult:
        size = 4_000 if number < 3 else 100
        return _ok(frames.encode("extract", _parts(number, b"j" * size), "x"))

    blob = page_runner.extract(_plain_file(tmp_path, 3), [1, 2, 3], run=_runner(pages, 3))
    frame = frames.decode(blob, op="extract")
    assert [(p.page, p.kind) for p in frame.parts] == [
        (1, "page_json"),
        (1, "primitives"),
        (2, "page_json"),
        (3, "page_json"),  # the smaller third page still fits after the second did not
        (3, "primitives"),
    ]
    assert _meta(frame, 2) == {"page_no": 2, "failed": "not_attempted"}


def test_ac6_a_page_the_range_cap_has_no_time_for_is_not_attempted(tmp_path: Path) -> None:
    limits = {
        "open": sandbox.OpLimits(512, 1.0),
        "extract": sandbox.OpLimits(512, 1.0, range_cap_s=1.2),
    }

    def pages(number: int) -> sandbox.ChildResult:
        time.sleep(0.3)
        return _good(number)

    path = _plain_file(tmp_path, 3)
    blob = page_runner.extract(path, [1, 2, 3], limits=limits, run=_runner(pages, 3))
    assert _verdicts(blob) == {1: None, 2: "not_attempted", 3: "not_attempted"}


@pytest.mark.parametrize(
    ("data", "page", "expected"),
    [
        (b"not a pdf at all", 1, (422, "not_pdf")),
        (b"%PDF-1.7\n" + b"junk" * 50, 1, (422, "corrupt")),
        ("encrypted", 1, (422, "encrypted")),
        ("one_page", 2, (422, "bad_range")),
    ],
    ids=["not_pdf", "corrupt", "encrypted", "bad_range"],
)
def test_ac6_a_file_that_cannot_be_opened_fails_the_request(
    tmp_path: Path, data: bytes | str, page: int, expected: tuple[int, str]
) -> None:
    if isinstance(data, str):
        doc = pymupdf.open()
        doc.new_page()
        options: dict[str, Any] = {}
        if data == "encrypted":
            options = {"encryption": pymupdf.PDF_ENCRYPT_AES_256, "owner_pw": "o", "user_pw": "u"}
        data = doc.tobytes(**options)
    path = tmp_path / "bad.pdf"
    path.write_bytes(data)
    with pytest.raises(contract.ContractError) as raised:
        page_runner.extract(path, [page])
    assert (raised.value.status, raised.value.code) == expected


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (sandbox.ChildResult(sandbox.Outcome.TIMEOUT), (504, "timeout")),
        (sandbox.ChildResult(sandbox.Outcome.MEMORY), (507, "memory_limit")),
        (sandbox.ChildResult(sandbox.Outcome.CRASHED), (507, "memory_limit")),
        (sandbox.ChildResult(sandbox.Outcome.FAILED), (500, "parse_error")),
        (_ok(b"garbage"), (500, "parse_error")),
        (_ok(b'{"ok": true, "result": {"page_count": true}}'), (500, "parse_error")),
        (_ok(b'{"ok": true, "result": []}'), (500, "parse_error")),
        (_ok(b"[1]"), (500, "parse_error")),
    ],
    ids=["timeout", "memory", "crashed", "failed", "garbage", "bool", "list", "array"],
)
def test_ac6_an_open_child_that_fails_fails_the_request(
    tmp_path: Path, result: sandbox.ChildResult, expected: tuple[int, str]
) -> None:
    def run(request: Mapping[str, Any], **_kwargs: Any) -> sandbox.ChildResult:
        assert request["op"] == "open", "no page child after a failed open"
        return result

    with pytest.raises(contract.ContractError) as raised:
        page_runner.extract(_plain_file(tmp_path), [1], run=run)
    assert (raised.value.status, raised.value.code) == expected


def test_ac6_a_file_replaced_during_the_request_is_a_503(tmp_path: Path) -> None:
    path = _plain_file(tmp_path)

    def pages(number: int) -> sandbox.ChildResult:
        if number == 2:
            replacement = tmp_path / "new.pdf"
            replacement.write_bytes(path.read_bytes())
            replacement.replace(path)
        return _good(number)

    with pytest.raises(contract.ContractError) as raised:
        page_runner.extract(path, [1, 2], run=_runner(pages))
    assert (raised.value.status, raised.value.code) == (503, "source_changed")


def test_ac6_never_more_than_one_child_per_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[Any] = []
    real = sandbox.subprocess.Popen

    def popen(*args: Any, **kwargs: Any) -> Any:
        assert all(p.returncode is not None for p in started), "a child is still running"
        started.append(real(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(sandbox.subprocess, "Popen", popen)
    page_runner.extract(_plain_file(tmp_path, 3), [1, 2, 3])
    assert len(started) == 4  # one ``open`` and one for each page


def test_ac6_the_worst_request_fits_the_range_cap() -> None:
    opening = sandbox.OP_LIMITS["open"].page_wall_s
    op = sandbox.OP_LIMITS["extract"]
    worst = opening + contract.MAX_EXTRACT_PAGES * (op.page_wall_s + opening)
    assert worst <= op.range_cap_s


@pytest.mark.parametrize(("opened_s", "wall"), [(2.0, 27.0), (99.0, 35.0)])
def test_ac6_the_open_time_is_added_to_the_page_wall(
    tmp_path: Path, opened_s: float, wall: float
) -> None:
    walls: list[tuple[float, int]] = []

    def run(request: Mapping[str, Any], **kwargs: Any) -> sandbox.ChildResult:
        walls.append((kwargs["timeout_s"], kwargs["limits"].cpu_seconds))
        return _opened(1, opened_s) if request["op"] == "open" else _good(1)

    page_runner.extract(_plain_file(tmp_path), [1], run=run)
    assert walls == [(10.0, 10), (wall, int(wall))]


def test_ac6_a_healthy_request_gives_the_same_parts_as_one_process(tmp_path: Path) -> None:
    doc = pymupdf.open()
    for i in range(3):
        page = doc.new_page(width=300, height=200)
        page.draw_line((10, 10 + i), (100, 10 + i))
        page.insert_text((20, 100), f"label {i}")
    doc.set_toc([[1, "start", 1]])
    path = tmp_path / "three.pdf"
    path.write_bytes(doc.tobytes())

    def without_stats(body: bytes) -> dict[str, Any]:
        return {k: v for k, v in json.loads(body).items() if k != "stats"}

    frame = frames.decode(page_runner.extract(path, [1, 2, 3]), op="extract")
    together = pymupdf.open(path)
    for number in (1, 2, 3):
        body, bundle = primitives.extract_page(
            together, number, primitives.ExtractBudget(), outline=number == 1
        )
        got = [p.data for p in frame.parts if p.page == number]
        assert without_stats(got[0]) == without_stats(body)
        assert got[1] == bundle
    assert _meta(frame, 1)["outline"] and not _meta(frame, 2)["outline"]


# ------------------------------------------------------------------------------ the client leaves
@pytest.fixture()
def server(tmp_path: Path) -> Iterator[app.EleParseServer]:
    workspace = tmp_path / "00000000-0000-4000-8000-000000000001"
    workspace.mkdir()
    _plain_file(tmp_path).replace(workspace / "00000000-0000-4000-8000-000000000002.pdf")
    config = app.Config(stage_root=tmp_path, port=0, max_children=1)
    running = app.make_server(config, "127.0.0.1")
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    yield running
    running.shutdown()
    running.server_close()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_ac6_a_client_that_leaves_frees_the_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, server: app.EleParseServer
) -> None:
    marker = tmp_path / "page.pid"
    program = (
        "import json, os, sys, time\n"
        "if json.loads(sys.stdin.read())['op'] == 'open':\n"
        "    print(json.dumps({'ok': True, 'result': {'page_count': 2}}))\n"
        "else:\n"
        f"    open({str(marker)!r}, 'w').write(str(os.getpid()))\n"
        "    time.sleep(60)\n"
    )
    monkeypatch.setattr(sandbox, "child_argv", lambda _limits: [sys.executable, "-c", program])
    body = json.dumps(
        {
            "file": "00000000-0000-4000-8000-000000000001/00000000-0000-4000-8000-000000000002.pdf",
            "pages": [1, 2],
        }
    ).encode()
    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
    connection.request("POST", "/v1/documents/extract", body)
    deadline = time.monotonic() + 20
    while not (marker.exists() and marker.read_text()) and time.monotonic() < deadline:
        time.sleep(0.05)
    pid = int(marker.read_text())
    assert server.children.acquire(blocking=False) is False  # the request holds the only slot
    assert connection.sock is not None
    connection.sock.shutdown(socket.SHUT_RDWR)
    connection.close()
    assert server.children.acquire(timeout=10), "the slot was not freed"  # far less than 25 s
    server.children.release()
    assert not _alive(pid), "the page child outlived its client"


def test_ac6_a_client_that_waits_is_not_taken_for_gone(server: app.EleParseServer) -> None:
    body = json.dumps(
        {
            "file": "00000000-0000-4000-8000-000000000001/00000000-0000-4000-8000-000000000002.pdf",
            "pages": [1, 2],
        }
    ).encode()
    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=60)
    for _ in range(2):  # the second request reuses the connection
        connection.request("POST", "/v1/documents/extract", body)
        answer = connection.getresponse()
        assert answer.status == 200
        assert _verdicts(answer.read()) == {1: None, 2: None}
    connection.close()


# ------------------------------------------------------------------------------ S-8, Q-6, S-20
def test_s8_cpu_exhaustion_is_a_timeout_not_memory() -> None:
    program = (
        "from services.ele_parse import sandbox; sandbox.apply_limits(sandbox.Limits(256, 1))\n"
        "while True: pass\n"
    )
    result = sandbox.run(
        {},
        timeout_s=30,
        limits=sandbox.Limits(256, 1),
        answer_bytes=100,
        argv=[sys.executable, "-c", program],
    )
    assert result.outcome is sandbox.Outcome.TIMEOUT and result.elapsed_s < 20
    with pytest.raises(contract.ContractError) as raised:
        sandbox.raise_for(result)
    assert (raised.value.status, raised.value.code) == (504, "timeout")


def test_q6_the_child_cannot_dump_core_and_still_opens_the_file(tmp_path: Path) -> None:
    path = _plain_file(tmp_path)
    program = (
        "import ctypes, json, resource\n"
        "from services.ele_parse import child, sandbox\n"
        "sandbox.apply_limits(sandbox.Limits(1024, 30))\n"
        "dumpable = ctypes.CDLL(None).prctl(3, 0, 0, 0, 0)\n"
        "core = resource.getrlimit(resource.RLIMIT_CORE)\n"
        f"answer = child.handle({{'op': 'open', 'path': {str(path)!r}}})\n"
        "print(json.dumps([dumpable, core, answer]))\n"
    )
    result = sandbox.run(
        {},
        timeout_s=30,
        limits=sandbox.Limits(1024, 30),
        answer_bytes=1_000,
        argv=[sys.executable, "-c", program],
    )
    dumpable, core, answer = json.loads(result.stdout)
    assert (dumpable, core) == (0, [0, 0])
    assert answer == {"ok": True, "result": {"page_count": 2}}
    assert child.handle({"op": "open", "path": str(path)}) == answer


def test_s20_a_directory_swapped_for_a_link_is_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out, outside = tmp_path / "out", tmp_path / "outside"
    out.mkdir()
    outside.mkdir()
    real = os.mkdir

    def mkdir(path: Any, mode: int = 0o777, *, dir_fd: int | None = None) -> None:
        real(path, mode, dir_fd=dir_fd)
        if os.path.basename(path) == "L0":  # swapped right after it was checked and made
            os.rmdir(path, dir_fd=dir_fd)
            os.symlink(outside, path, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", mkdir)
    with pytest.raises(OSError):
        cli._write_part(out, "L0/r000c000.png", b"tile")
    assert list(outside.iterdir()) == []


def test_s20_parts_are_written_under_the_output(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    cli._write_part(out, "L0/r000c000.png", b"first tile")
    cli._write_part(out, "L0/r000c000.png", b"tile")  # an existing directory and file
    cli._write_part(out, "p1.json", b"{}")
    assert (out / "L0" / "r000c000.png").read_bytes() == b"tile"
    assert (out / "p1.json").read_bytes() == b"{}"
