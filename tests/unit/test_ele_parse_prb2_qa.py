"""QA of INC-2 ``PR-B2``: whole classes of failure, not one example each.

* ``INC2-AC-6``: eight pages with hostile ones first, in the middle, last and several at once, each
  failing in its own way; every page gets exactly one verdict or its primitives, no child is left
  behind, and a file replaced between two page children is a ``503``.
* ``INC2-AC-3``: ``exact`` must not be said of a page whose paths the scan does not count. The two
  ways found by QA are strict ``xfail`` (``QA-B2-1``, ``QA-B2-2``); a second, passing test keeps
  proving that each page really is what it claims to be.
* ``QA-B2-3``: ``/Rotate`` together with ``/UserUnit`` (present before this PR).

Synthetic PDFs only, generated in ``tmp_path``.
"""

from __future__ import annotations

import json
import math
import random
import struct
import sys
import time
import zlib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import content_ops, contract, frames, page_runner, primitives, sandbox

from tests.unit.support_ele_parse import extract
from tests.unit.test_ele_parse_page_isolation import _CI_LIMITS, _ROUTES

_FORM: Final = "/Type/XObject/Subtype/Form/BBox[0 0 300 200]"
_HIDDEN_TAG: Final = b"/OC /Off BDC "


def _stream(doc: Any, content: bytes, dictionary: str = "<<>>") -> int:
    xref: int = doc.get_new_xref()
    doc.update_object(xref, dictionary)
    doc.update_stream(xref, content, compress=True)
    return xref


def _object(doc: Any, text: str) -> int:
    xref: int = doc.get_new_xref()
    doc.update_object(xref, text)
    return xref


def _page(doc: Any, content: bytes, resources: str = "") -> Any:
    """A 300 x 200 page whose ``/Properties`` name a layer that is off (``/Off``)."""
    page = doc.new_page(width=300, height=200)
    off = doc.add_ocg("hidden", on=False)
    page.set_contents(_stream(doc, content))
    doc.xref_set_key(page.xref, "Resources", f"<</Properties<</Off {off} 0 R>>{resources}>>")
    return page


def _save(doc: Any, path: Path) -> Path:
    path.write_bytes(doc.tobytes())
    return path


def _metas(blob: bytes) -> dict[int, dict[str, Any]]:
    frame = frames.decode(blob, op="extract")
    found = [p for p in frame.parts if p.kind == "page_json"]
    assert len({p.page for p in found}) == len(found), "one page JSON per page"
    return {p.page: json.loads(p.data) for p in found}


# ------------------------------------------------------------------- INC2-AC-6: whole classes
_APPLY: Final = (
    "import os, signal, sys; from services.ele_parse import sandbox; "
    "sandbox.apply_limits(sandbox.Limits(256, 30)); sys.stdin.read()\n"
)
# how a child can end badly -> the verdict its page must get
_ENDINGS: Final[dict[str, tuple[str, str]]] = {
    "segv": ("os.kill(os.getpid(), signal.SIGSEGV)", "crashed"),
    "oom_exit": ("sys.exit(3)", "memory_limit"),
    "oom_kill": ("os.kill(os.getpid(), signal.SIGKILL)", "memory_limit"),
    "hang": ("import time; time.sleep(30)", "timeout"),
    "bug": ("sys.exit(4)", "parse_error"),
    "half_a_frame": ("os.write(1, b'EPF1' + bytes(3))", "parse_error"),
    "a_refusal": ('os.write(1, b\'{"ok": false, "code": "not_pdf"}\')', "parse_error"),
    "silence": ("sys.exit(0)", "parse_error"),
}


def _eight_pages(tmp_path: Path) -> Path:
    doc = pymupdf.open()
    for number in range(1, 9):
        page = doc.new_page(width=300, height=200)
        page.draw_line((10, 10 + number), (100, 10 + number))
    return _save(doc, tmp_path / "eight.pdf")


@pytest.mark.parametrize(
    "bad",
    [
        {1: "segv"},
        {4: "hang"},
        {8: "oom_kill"},
        {1: "oom_exit", 4: "bug", 8: "segv"},
        {2: "half_a_frame", 3: "a_refusal", 4: "silence", 5: "hang"},
        dict.fromkeys(range(1, 9), "segv"),
    ],
    ids=["first", "middle", "last", "first_middle_last", "several_in_a_row", "all"],
)
def test_ac6_hostile_pages_anywhere_among_eight_cost_only_themselves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: dict[int, str]
) -> None:
    """Real processes: the healthy pages run the real child, a hostile one a stub that ends the
    way named. The wall is 4 s so that ``hang`` does not take the real 25."""
    started: list[Any] = []
    real_popen = sandbox.subprocess.Popen

    def popen(*args: Any, **kwargs: Any) -> Any:
        started.append(real_popen(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(sandbox.subprocess, "Popen", popen)

    def run(request: Mapping[str, Any], **kwargs: Any) -> sandbox.ChildResult:
        ending = bad.get(request.get("page", 0))
        if ending is None:
            return sandbox.run(request, **kwargs)
        argv = [sys.executable, "-c", _APPLY + _ENDINGS[ending][0]]
        return sandbox.run(request, **kwargs, argv=argv)

    limits = {
        "open": sandbox.OpLimits(memory_mb=1024, page_wall_s=10.0),
        "extract": sandbox.OpLimits(
            memory_mb=1280, page_wall_s=4.0, answer_bytes=page_runner.PAGE_ANSWER_BYTES
        ),
    }
    numbers = list(range(1, 9))
    metas = _metas(page_runner.extract(_eight_pages(tmp_path), numbers, limits=limits, run=run))

    assert sorted(metas) == numbers
    for number in numbers:
        if number in bad:
            assert metas[number] == {"page_no": number, "failed": _ENDINGS[bad[number]][1]}
        else:
            assert metas[number]["stats"]["primitives"] == 1, number
    assert len(started) == 9
    assert all(process.returncode is not None for process in started), "a child was left behind"


def test_ac6_real_hostile_files_first_middle_and_last_through_real_children(
    tmp_path: Path,
) -> None:
    """Three routes past the pre-scan, at pages 1, 3 and 5 of one file, real children only."""
    doc = pymupdf.open()
    for number, route in enumerate((
        "gs_type3_font", None, "tiling_pattern", None, "long_dash_array"
    )):  # fmt: skip
        if route is None:
            doc.new_page(width=300, height=200).draw_line((10, 10 + number), (100, 10 + number))
        else:
            _ROUTES[route](doc, True)
    path = tmp_path / "mixed.pdf"
    path.write_bytes(doc.tobytes(deflate=True))

    metas = _metas(page_runner.extract(path, [1, 2, 3, 4, 5], limits=_CI_LIMITS))

    assert sorted(metas) == [1, 2, 3, 4, 5]
    for number in (1, 3, 5):
        assert metas[number]["failed"] in contract.PAGE_VERDICTS - {contract.NOT_ATTEMPTED}
    assert [metas[number]["stats"]["primitives"] for number in (2, 4)] == [1, 1]


def test_ac6_a_file_that_shrinks_between_two_page_children_is_a_503(tmp_path: Path) -> None:
    path = _eight_pages(tmp_path)

    def run(request: Mapping[str, Any], **kwargs: Any) -> sandbox.ChildResult:
        if request.get("page") == 2:
            doc = pymupdf.open()
            doc.new_page()
            doc.save(str(tmp_path / "short.pdf"))
            (tmp_path / "short.pdf").replace(path)
        return sandbox.run(request, **kwargs)

    with pytest.raises(contract.ContractError) as raised:
        page_runner.extract(path, [1, 2], run=run)
    assert (raised.value.status, raised.value.code) == (503, contract.SOURCE_CHANGED)


# ------------------------------------------------------------------- INC2-AC-3: ``exact``
# Every page below is: something MuPDF draws and the scan does not count, then a path in a layer
# that is off (counted and not drawn: it makes the two counts equal again), then a tagged path.
def _end(start: bytes) -> bytes:
    """The hidden path (same first point as the uncounted one), then the tagged one."""
    return _HIDDEN_TAG + start + b" l S EMC\n/B BMC 10 150 m 200 150 l S EMC"


def _inherited_xobject(doc: Any) -> None:
    inner = _stream(doc, b"10 100 m 120 30 l S", f"<<{_FORM}>>")
    outer = _stream(doc, b"/In Do", f"<<{_FORM}/Resources<<>>>>")
    _page(
        doc,
        b"/A BMC /Out Do EMC\n" + _end(b"10 100 m 200 100"),
        f"/XObject<</Out {outer} 0 R/In {inner} 0 R>>",
    )


def _type3(doc: Any) -> int:
    glyph = _stream(doc, b"10 0 0 0 10 10 d1 0 0 m 5 5 l S")
    return _object(
        doc,
        "<</Type/Font/Subtype/Type3/FontBBox[0 0 10 10]/FontMatrix[1 0 0 1 0 0]"
        f"/CharProcs<</a {glyph} 0 R>>/Encoding<</Type/Encoding/Differences[97/a]>>"
        "/FirstChar 97/LastChar 97/Widths[10]>>",
    )


def _inherited_type3(doc: Any, select: bytes) -> None:
    font = _type3(doc)
    state = _object(doc, f"<</Type/ExtGState/Font[{font} 0 R 1]>>")
    outer = _stream(
        doc, b"BT " + select + b" 1 0 0 1 10 100 Tm (a) Tj ET", f"<<{_FORM}/Resources<<>>>>"
    )
    _page(
        doc,
        b"/A BMC /Out Do EMC\n" + _end(b"10 100 m 200 100"),
        f"/XObject<</Out {outer} 0 R>>/Font<</T3 {font} 0 R>>/ExtGState<</GS0 {state} 0 R>>",
    )


def _inherited_type3_tf(doc: Any) -> None:
    _inherited_type3(doc, b"/T3 1 Tf")


def _inherited_type3_gs(doc: Any) -> None:
    _inherited_type3(doc, b"/GS0 gs")


def _inherited_soft_mask(doc: Any) -> None:
    mask = _stream(doc, b"20 20 m 50 50 l S", f"<<{_FORM}/Group<</S/Transparency/CS/DeviceGray>>>>")
    state = _object(doc, f"<</Type/ExtGState/SMask<</S/Luminosity/G {mask} 0 R>>>>")
    outer = _stream(doc, b"/GS0 gs 20 20 m 100 20 l S", f"<<{_FORM}/Resources<<>>>>")
    _page(
        doc,
        b"/A BMC /Out Do EMC\n" + _end(b"20 20 m 90 90"),
        f"/XObject<</Out {outer} 0 R>>/ExtGState<</GS0 {state} 0 R>>",
    )


def _pattern_sc(doc: Any) -> None:
    """A tiling pattern selected with ``sc`` (MuPDF paints its cell as it does for ``scn``). No
    hidden layer is needed to shift it: the cell's two paths stand for the fill and the hidden
    path."""
    cell = _stream(
        doc,
        b"20 20 50 50 re f 10 100 m 120 30 l S",
        "<</Type/Pattern/PatternType 1/PaintType 1/TilingType 1/BBox[0 0 300 200]"
        "/XStep 300/YStep 200/Resources<<>>>>",
    )
    _page(
        doc,
        b"/A BMC /Pattern cs /P1 sc 20 20 50 50 re f EMC\n" + _end(b"10 100 m 200 100"),
        f"/Pattern<</P1 {cell} 0 R>>",
    )


_UNCOUNTED: Final[dict[str, tuple[str, Callable[[Any], None]]]] = {
    "inherited_xobject": ("QA-B2-1", _inherited_xobject),
    "inherited_type3_tf": ("QA-B2-1", _inherited_type3_tf),
    "inherited_type3_gs_font": ("QA-B2-1", _inherited_type3_gs),
    "inherited_soft_mask": ("QA-B2-1", _inherited_soft_mask),
    "pattern_by_sc": ("QA-B2-2", _pattern_sc),
}


def _mc_names(blob: bytes) -> list[str]:
    """The marked-content path of each row of the first page's bundle."""
    data = next(p for p in frames.decode(blob).parts if p.kind == "primitives").data
    _magic, _version, count, *_rest, n_blocks = struct.unpack_from("<4sIIIIII", data)
    offset, blocks = 28 + 8 * n_blocks, []
    for i in range(n_blocks):
        _raw, size = struct.unpack_from("<II", data, 28 + 8 * i)
        blocks.append(zlib.decompress(data[offset : offset + size]))
        offset += size
    groups = json.loads(blocks[-1])
    column = [name for name, _code in primitives.COLUMNS].index("mc")
    return [groups[g][1] for g in struct.unpack(f"<{count}H", blocks[column])]


@pytest.mark.parametrize("way", sorted(_UNCOUNTED))
def test_ac3_mupdf_draws_what_the_scan_does_not_count(tmp_path: Path, way: str) -> None:
    """The premise of the next test, about MuPDF alone: it draws the path inside ``/A`` and the
    one of ``/B`` (and, for the mask and the pattern, one more), never the hidden one."""
    doc = pymupdf.open()
    _UNCOUNTED[way][1](doc)
    document = pymupdf.open(_save(doc, tmp_path / "page.pdf"))
    drawn = [p for p in document[0].get_cdrawings(extended=True) if p["type"] in ("f", "s", "fs")]
    assert len(drawn) == (3 if way in ("inherited_soft_mask", "pattern_by_sc") else 2)


@pytest.mark.parametrize(
    "way",
    [
        pytest.param(
            way,
            marks=pytest.mark.xfail(
                strict=True,
                raises=AssertionError,
                reason=f"{bug}: MuPDF draws what the scan does not count, and the page is "
                "still called exact",
            ),
        )
        for way, (bug, _build) in sorted(_UNCOUNTED.items())
    ],
)
def test_ac3_no_exact_for_a_path_the_scan_did_not_count(tmp_path: Path, way: str) -> None:
    doc = pymupdf.open()
    _UNCOUNTED[way][1](doc)
    path = _save(doc, tmp_path / "page.pdf")
    blob = page_runner.extract(path, [1])
    meta = _metas(blob)[1]
    assert meta["attribution"] == "unavailable", _mc_names(blob)


def test_ac3_an_annotation_that_paints_with_a_type3_glyph_is_not_exact(tmp_path: Path) -> None:
    """The annotation probe must see the glyph's paths, not only plain path operators."""
    doc = pymupdf.open()
    font = _type3(doc)
    appearance = _stream(
        doc,
        b"BT /T3 1 Tf 1 0 0 1 10 100 Tm (a) Tj ET",
        f"<<{_FORM}/Resources<</Font<</T3 {font} 0 R>>>>>>",
    )
    page = _page(doc, _end(b"10 100 m 200 100"))
    annot = _object(
        doc, f"<</Type/Annot/Subtype/Square/Rect[0 0 300 200]/AP<</N {appearance} 0 R>>>>"
    )
    doc.xref_set_key(page.xref, "Annots", f"[{annot} 0 R]")
    meta = json.loads(extract(_save(doc, tmp_path / "page.pdf")).parts[0].data)
    assert meta["attribution"] == "unavailable"


@pytest.mark.parametrize(("length", "expected"), [(255, "exact"), (256, "unavailable")])
def test_ac3_the_longest_name_mupdf_keeps_is_255_bytes(
    tmp_path: Path, length: int, expected: str
) -> None:
    name = "N" * length
    doc = pymupdf.open()
    form = _stream(doc, b"10 100 m 120 30 l S", f"<<{_FORM}>>")
    _page(doc, f"/{name} Do".encode(), f"/XObject<</{name} {form} 0 R>>")
    meta = json.loads(extract(_save(doc, tmp_path / "page.pdf")).parts[0].data)
    assert meta["attribution"] == expected, meta["stats"]


def _transformed_page(seed: int) -> Any:
    """A healthy page under a random rotation, scale, shift, form matrix, media box origin and
    page rotation."""
    rng = random.Random(seed)
    span = rng.choice((200.0, 2_000.0, 200_000.0))
    angle, scale = rng.uniform(0, 2 * math.pi), rng.choice((0.01, 1.0, 2.834645, 100.0))
    cos, sin = scale * math.cos(angle), scale * math.sin(angle)

    def point() -> str:
        return f"{rng.uniform(-span, span):.4f} {rng.uniform(-span, span):.4f}"

    body = f"{cos:.6f} {sin:.6f} {-sin:.6f} {cos:.6f} {point()} cm\n"
    body += f"{point()} m {point()} l S\n{point()} m {point()} {point()} {point()} c f\n"
    body += f"{point()} 30 20 re B"
    doc = pymupdf.open()
    form = _stream(doc, body.encode(), f"<<{_FORM}/Matrix[0.7 0.2 -0.3 1.4 {point()}]>>")
    page = _page(doc, b"q /Fm Do Q " + body.encode(), f"/XObject<</Fm {form} 0 R>>")
    origin = f"{rng.uniform(-span, 0):.3f} {rng.uniform(-span, 0):.3f}"
    doc.xref_set_key(page.xref, "MediaBox", f"[{origin} 900 700]")
    doc.xref_set_key(page.xref, "Rotate", str(rng.choice((0, 90, 180, 270))))
    return doc


def test_ac3_the_witness_does_not_refuse_healthy_transformed_pages(tmp_path: Path) -> None:
    refused: dict[int, str] = {}
    for seed in range(60):
        document = pymupdf.open("pdf", _transformed_page(seed).tobytes())
        page = document[0]
        scan = content_ops.scan_page(document, page, content_ops.ScanBudget())
        paths = [p for p in page.get_cdrawings(extended=True) if p["type"] in ("f", "s", "fs")]
        reason = content_ops.attribution(page, scan, paths)
        if reason is not None:
            refused[seed] = reason
    assert refused == {}


# ------------------------------------------------------------------- QA-B2-3 (before this PR)
def _lines_and_rect(tmp_path: Path, rotate: int, unit: int) -> primitives.Table:
    doc = pymupdf.open()
    page = _page(doc, b"10 20 m 100 20 l S 250 180 m 290 190 l S 200 30 40 20 re S")
    doc.xref_set_key(page.xref, "Rotate", str(rotate))
    doc.xref_set_key(page.xref, "UserUnit", str(unit))
    document = pymupdf.open(_save(doc, tmp_path / f"r{rotate}u{unit}.pdf"))
    table, _scan = primitives.build(document, document[0], primitives.ExtractBudget())
    return table


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="QA-B2-3: with /Rotate and /UserUnit paths are shifted or dropped (also on master)",
)
@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_ac3_a_user_unit_scales_a_rotated_page_and_loses_nothing(
    tmp_path: Path, rotate: int
) -> None:
    once = _lines_and_rect(tmp_path, rotate, 1)
    twice = _lines_and_rect(tmp_path, rotate, 2)
    assert once.count == 3 and twice.count == 3
    for name in ("x0", "y0", "x1", "y1"):
        assert list(twice.columns[name]) == [2 * value for value in once.columns[name]], name


@pytest.mark.skipif(sys.platform != "linux", reason="counts processes under /proc")
def test_ac6_no_process_survives_a_request_that_timed_out(tmp_path: Path) -> None:
    """A page child that forks before it hangs: the whole process group goes."""
    marker = tmp_path / "grandchild"
    program = (
        "import os, sys, time\n"
        "pid = os.fork()\n"
        "if pid == 0:\n"
        "    time.sleep(60)\n"
        "else:\n"
        f"    open({str(marker)!r}, 'w').write(str(pid))\n"
        "    time.sleep(60)\n"
    )
    result = sandbox.run(
        {},
        timeout_s=2.0,
        limits=sandbox.Limits(256, 30),
        answer_bytes=100,
        argv=[sys.executable, "-c", program],
    )
    assert result.outcome is sandbox.Outcome.TIMEOUT
    status = Path(f"/proc/{int(marker.read_text())}/status")
    for _ in range(100):  # the grandchild is reaped by init, not by us
        if not status.exists() or "State:\tZ" in status.read_text():
            break
        time.sleep(0.02)
    assert not status.exists() or "State:\tZ" in status.read_text()
