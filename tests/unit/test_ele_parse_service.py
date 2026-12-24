"""``services/ele_parse`` (BT26; INC1-AC-7, INC1-AC-9): the inspection over real PDFs generated
with PyMuPDF in ``tmp_path``, the contract's bounds, the sandbox (limits, time, memory, children)
and the CLI mode that works off the stack.

The child process is real wherever the question is about the process (limits, timeouts, signals);
the in-process ``child.handle`` answers the questions about what a PDF looks like, to keep the
suite fast.
"""

from __future__ import annotations

import http.client
import io
import json
import resource
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pymupdf
import pytest
from services.ele_parse import (
    SERVICE_VERSION,
    app,
    child,
    contract,
    frames,
    lockdown,
    page_runner,
    sandbox,
)
from services.ele_parse import inspect as ele_inspect
from services.ele_parse.__main__ import inspect_file, main

from app.modules.electrical.drawings.domain.pipeline import PIPELINE_VERSION
from tests.unit.support_electrical import FakePdfInspection

WS_ID = "aaaaaaaa-1111-7111-8111-111111111111"
DOC_ID = "22222222-2222-7222-8222-222222222222"
ROOT = sandbox.ROOT


# ------------------------------------------------------------------------------ PDF factories
def _save(doc: Any, path: Path, **kwargs: Any) -> Path:
    doc.save(str(path), **kwargs)
    doc.close()
    return path


def vector_pdf(path: Path, pages: int = 2) -> Path:
    doc = pymupdf.open()
    doc.set_metadata({"creator": "EPLAN Electric P8", "producer": "EPLAN"})
    for n in range(pages):
        page = doc.new_page(width=842, height=595)
        page.insert_text((40, 60), f"-K{n + 1} KM{n + 1} X1:14 /12.3 %I0.0 rated 24V", fontsize=11)
        page.draw_line((40, 80), (400, 80))
        page.draw_rect(pymupdf.Rect(40, 100, 200, 160))
    return _save(doc, path)


def image_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40))
    pix.set_rect(pix.irect, (200, 30, 30))
    page.insert_image(page.rect, pixmap=pix)
    return _save(doc, path)


def empty_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    doc.new_page()
    return _save(doc, path)


def encrypted_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    doc.new_page().insert_text((40, 60), "secret")
    return _save(
        doc, path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="user", owner_pw="owner"
    )


def corrupt_pdf(path: Path) -> Path:
    path.write_bytes(b"%PDF-1.7\n" + bytes(range(256)) * 8)
    return path


def curve_pdf(path: Path, *, extra_shapes: bool = False) -> Path:
    """One page with a real Bezier curve 6 pt across (stroke-sized) and one 200 pt across; with
    ``extra_shapes`` also a line, a rectangle and a quad (``l``, ``re``, ``qu`` items)."""
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    if extra_shapes:
        page.draw_line((40, 80), (400, 80))
        page.draw_rect(pymupdf.Rect(40, 100, 200, 160))
        page.draw_quad(pymupdf.Quad((300, 100), (400, 100), (300, 160), (400, 160)))
    small = page.new_shape()
    small.draw_bezier((100, 300), (102, 296), (105, 296), (106, 300))
    small.finish()
    small.commit()
    if not extra_shapes:
        big = page.new_shape()
        big.draw_bezier((100, 400), (150, 300), (250, 500), (300, 400))
        big.finish()
        big.commit()
    return _save(doc, path)


def request(op: str, path: Path, **extra: Any) -> dict[str, Any]:
    return {"op": op, "path": str(path), "token_sample": 50, **extra}


# ----------------------------------------------------------------------- what a page looks like
def test_a_vector_text_page_reports_its_text_tokens_paths_and_fonts(tmp_path: Path) -> None:
    pdf = vector_pdf(tmp_path / "v.pdf", pages=2)

    summary = child.handle(request("summary", pdf))
    pages = child.handle(request("pages", pdf, first=1, last=2))

    assert summary["ok"] and summary["result"]["page_count"] == 2
    assert summary["result"]["creator"] == "EPLAN Electric P8"
    assert summary["result"]["producer"] == "EPLAN" and summary["result"]["encrypted"] is False
    first = pages["result"]["pages"][0]
    assert first["page_no"] == 1 and (first["width_pt"], first["height_pt"]) == (842.0, 595.0)
    assert first["char_count"] > 20 and first["unmapped_char_count"] == 0
    assert first["pua_char_count"] == 0 and first["cjk_char_count"] == 0
    assert first["latin_char_count"] > 0 and first["word_count"] >= 6
    assert first["vector_path_count"] >= 2 and first["image_count"] == 0
    assert {"-K1", "KM1", "X1:14", "/12.3", "%I0.0"} <= set(first["tokens"])
    assert first["fonts"] and first["fonts"][0]["name"]
    assert set(first["fonts"][0]) == {"name", "font_type", "cid", "embedded", "has_tounicode"}
    assert pages["result"]["pages"][1]["page_no"] == 2


def test_an_image_page_has_no_text_and_covers_the_page(tmp_path: Path) -> None:
    pages = child.handle(request("pages", image_pdf(tmp_path / "i.pdf"), first=1, last=1))
    page = pages["result"]["pages"][0]
    assert page["char_count"] == 0 and page["tokens"] == [] and page["image_count"] == 1
    assert page["image_area_ratio"] >= 0.99


def test_an_empty_page_has_nothing_at_all(tmp_path: Path) -> None:
    page = child.handle(request("pages", empty_pdf(tmp_path / "e.pdf"), first=1, last=1))["result"][
        "pages"
    ][0]
    assert (page["char_count"], page["vector_path_count"], page["image_count"]) == (0, 0, 0)
    assert page["word_count"] == 0 and page["fonts"] == []


def test_an_encrypted_pdf_is_refused_with_its_own_code(tmp_path: Path) -> None:
    answer = child.handle(request("summary", encrypted_pdf(tmp_path / "x.pdf")))
    assert answer["ok"] is False and answer["code"] == "encrypted"


def test_damaged_bytes_and_a_non_pdf_are_refused_with_distinct_codes(tmp_path: Path) -> None:
    corrupt = child.handle(request("summary", corrupt_pdf(tmp_path / "c.pdf")))
    assert corrupt["ok"] is False and corrupt["code"] == "corrupt"
    text = tmp_path / "t.pdf"
    text.write_text("this is not a pdf at all")
    assert child.handle(request("summary", text))["code"] == "not_pdf"
    assert child.handle(request("summary", tmp_path / "missing.pdf"))["code"] == "corrupt"


def test_a_range_beyond_the_document_is_a_bad_range_and_one_overlapping_it_is_clamped(
    tmp_path: Path,
) -> None:
    pdf = vector_pdf(tmp_path / "v.pdf", pages=2)
    assert child.handle(request("pages", pdf, first=3, last=4))["code"] == "bad_range"
    clamped = child.handle(request("pages", pdf, first=2, last=9))["result"]["pages"]
    assert [p["page_no"] for p in clamped] == [2]


def test_the_tokens_are_distinct_bounded_and_in_reading_order(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((40, 60), "title A1 B2 A1 " + "X" * 40 + " C3 D4 E5 F6", fontsize=9)
    pdf = _save(doc, tmp_path / "t.pdf")
    tokens = child.handle(request("pages", pdf, first=1, last=1, token_sample=4))["result"][
        "pages"
    ][0]["tokens"]
    # the repeat and the 40-character word are skipped; F3: the word without a digit (title)
    # comes after every word that has one
    assert tokens == ["A1", "B2", "C3", "D4"]
    wide = child.handle(request("pages", pdf, first=1, last=1, token_sample=20))["result"]
    assert wide["pages"][0]["tokens"] == ["A1", "B2", "C3", "D4", "E5", "F6", "title"]


def _word(text: str) -> tuple[float, float, float, float, str]:
    return (0.0, 0.0, 1.0, 1.0, text)


def test_f3_ac_23_digit_tokens_fill_the_sample_first() -> None:
    plain = [f"word{chr(97 + i // 26)}{chr(97 + i % 26)}" for i in range(150)]
    numbered = [f"K{i}" for i in range(1, 151)]
    words = [_word(t) for t in [*plain, *numbered]]
    tokens = ele_inspect._tokens(words, 200)
    assert len(tokens) == 200 and len(set(tokens)) == 200
    assert tokens[:150] == numbered  # every token with a digit, in reading order
    assert tokens[150:] == plain[:50]  # then the first of the others
    assert all(len(t) <= contract.MAX_TOKEN_CHARS for t in tokens)
    # more digit tokens than the sample: the sample is the first of them, no other at all
    many = [_word(f"K{i}") for i in range(1, 301)] + [_word("title")]
    assert ele_inspect._tokens(many, 200) == [f"K{i}" for i in range(1, 201)]
    assert ele_inspect._tokens([], 200) == []
    assert ele_inspect._tokens([_word("A1"), _word("A1"), _word("(A1)")], 5) == ["A1"]


def test_f3_ac_24_a_long_word_is_split_before_the_bound() -> None:
    tags = ["20XYZ10AB101", "20XYZ10AB102", "20XYZ10AB103", "20XYZ10AB104"]
    ideographic = chr(0x3001)
    word = ideographic.join(tags)
    assert len(word) > contract.MAX_TOKEN_CHARS
    assert ele_inspect._tokens([_word(word)], 200) == tags
    mixed = ",".join(tags) + chr(0x3002) + "x" * 40  # the long piece is dropped, the tags stay
    assert ele_inspect._tokens([_word(mixed)], 200) == tags
    # a long word without a separator is dropped, as before
    assert ele_inspect._tokens([_word("X" * 40 + "1")], 200) == []
    # a word that fits is NOT split: a list of two short items stays one token
    short = "X7:41" + ideographic + "42"
    assert ele_inspect._tokens([_word(short)], 200) == [short]
    assert {",", ideographic, chr(0x3002), chr(0xFF1B), ";"} <= contract.LONG_TOKEN_SPLIT


def test_rework_s3_a_long_word_never_takes_the_sample_past_its_cap() -> None:
    word = chr(0x3001).join(f"20XYZ10AB{i:03d}" for i in range(40))
    assert len(word) > contract.MAX_TOKEN_CHARS
    tokens = ele_inspect._tokens([_word(word)], 5)
    assert len(tokens) == 5 and tokens == [f"20XYZ10AB{i:03d}" for i in range(5)]
    pieces = ele_inspect._pieces(word)
    assert next(pieces) == "20XYZ10AB000"  # a generator: nothing is built ahead


def test_the_service_and_pipeline_versions_are_the_expected_ones() -> None:
    # INC-2 PR-B: schema 2 operations arrive, so the major version moves (LLD 6.1)
    assert SERVICE_VERSION == "2.3.0" and PIPELINE_VERSION == "1.4.0"


def test_two_inspections_of_one_file_are_the_same_bytes(tmp_path: Path) -> None:
    pdf = vector_pdf(tmp_path / "v.pdf", pages=3)
    config = app.Config(stage_root=tmp_path)
    first = json.dumps(inspect_file(pdf, config), sort_keys=True)
    second = json.dumps(inspect_file(pdf, config), sort_keys=True)
    assert first == second


# ------------------------------------------------------------------------------- the contract
def test_the_file_name_must_be_two_uuids_and_a_pdf_extension() -> None:
    good = f"{WS_ID}/{DOC_ID}.pdf"
    assert contract.parse_file({"file": good}) == good
    for bad in (
        "../etc/passwd",
        f"{WS_ID}/../{DOC_ID}.pdf",
        f"/{WS_ID}/{DOC_ID}.pdf",
        f"{WS_ID}/{DOC_ID}.PDF",
        f"{WS_ID}/{DOC_ID}.pdf.part",
        f"{WS_ID}/{DOC_ID}.pdf\n",
        f"{WS_ID.upper()}/{DOC_ID}.pdf",
        "plain.pdf",
        "",
    ):
        with pytest.raises(contract.ContractError) as raised:
            contract.parse_file({"file": bad})
        assert (raised.value.status, raised.value.code) == (400, "bad_path"), bad
    for body in (None, [], "x", {"file": 7}, {}):
        with pytest.raises(contract.ContractError) as raised:
            contract.parse_file(body)
        assert raised.value.status == 400


def test_the_page_range_is_bounded_to_a_thousand_pages() -> None:
    ok = contract.parse_pages({"file": f"{WS_ID}/{DOC_ID}.pdf", "first_page": 1, "last_page": 1000})
    assert (ok.first_page, ok.last_page) == (1, 1000)
    for first, last in ((0, 1), (2, 1), (1, 1001), ("1", 2), (True, 2), (1.5, 2), (None, 2)):
        with pytest.raises(contract.ContractError) as raised:
            contract.parse_pages(
                {"file": f"{WS_ID}/{DOC_ID}.pdf", "first_page": first, "last_page": last}
            )
        assert (raised.value.status, raised.value.code) == (422, "bad_range")


# --------------------------------------------------------------------------- the path rules
def _staged(root: Path) -> Path:
    directory = root / WS_ID
    directory.mkdir()
    return vector_pdf(directory / f"{DOC_ID}.pdf")


def test_a_staged_file_resolves_inside_the_root(tmp_path: Path) -> None:
    staged = _staged(tmp_path)
    assert app.resolve(tmp_path, f"{WS_ID}/{DOC_ID}.pdf") == staged.resolve()


def test_a_missing_file_is_a_404(tmp_path: Path) -> None:
    with pytest.raises(contract.ContractError) as raised:
        app.resolve(tmp_path, f"{WS_ID}/{DOC_ID}.pdf")
    assert (raised.value.status, raised.value.code) == (404, "not_found")


def test_a_symbolic_link_is_refused_even_when_it_points_inside_the_root(tmp_path: Path) -> None:
    staged = _staged(tmp_path)
    link = tmp_path / WS_ID / "33333333-3333-7333-8333-333333333333.pdf"
    link.symlink_to(staged)
    with pytest.raises(contract.ContractError) as raised:
        app.resolve(tmp_path, f"{WS_ID}/{link.name}")
    assert (raised.value.status, raised.value.code) == (400, "bad_path")


def test_a_linked_directory_that_leaves_the_root_is_refused(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    vector_pdf(outside / f"{DOC_ID}.pdf")
    root = tmp_path / "root"
    root.mkdir()
    (root / WS_ID).symlink_to(outside, target_is_directory=True)
    with pytest.raises(contract.ContractError) as raised:
        app.resolve(root, f"{WS_ID}/{DOC_ID}.pdf")
    assert raised.value.status == 400


def test_a_directory_named_like_a_file_is_not_a_file(tmp_path: Path) -> None:
    (tmp_path / WS_ID / f"{DOC_ID}.pdf").mkdir(parents=True)
    with pytest.raises(contract.ContractError) as raised:
        app.resolve(tmp_path, f"{WS_ID}/{DOC_ID}.pdf")
    assert raised.value.status == 404


# ----------------------------------------------------------------------------- the sandbox
def _stub(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def test_the_limits_are_applied_to_the_process_that_applies_them() -> None:
    code = (
        "import resource; from services.ele_parse import sandbox; "
        "sandbox.apply_limits(sandbox.Limits(300, 7, 33)); "
        "print(resource.getrlimit(resource.RLIMIT_AS), resource.getrlimit(resource.RLIMIT_CPU), "
        "resource.getrlimit(resource.RLIMIT_FSIZE), resource.getrlimit(resource.RLIMIT_NOFILE))"
    )
    out = subprocess.run(
        _stub(code),
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={"PYTHONPATH": str(ROOT)},
        check=True,
    ).stdout.strip()
    mib = 1024 * 1024
    assert out == f"({300 * mib}, {300 * mib}) (7, 8) (0, 0) (33, 33)"


def test_the_child_sets_its_limits_before_it_touches_a_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []

    def handle(_request: dict[str, Any]) -> dict[str, Any]:
        order.append("handle")
        return {"ok": True, "result": {}}

    class _Stdin:
        buffer = io.BytesIO(b"{}")

    monkeypatch.setattr(sandbox, "apply_limits", lambda limits: order.append(f"limits:{limits}"))
    monkeypatch.setattr(child, "handle", handle)
    monkeypatch.setattr(sys, "stdin", _Stdin())
    # never the real lock here: it cannot be undone and would lock the pytest process itself
    monkeypatch.setattr(lockdown, "lock", lambda path, *, threads: order.append(f"lock:{path}"))
    assert child.main(["--memory-mb", "256", "--cpu-seconds", "9"]) == 0
    assert order == [f"limits:{sandbox.Limits(256, 9, 64)}", "lock:None", "handle"]


def test_the_real_child_command_line_carries_the_limits() -> None:
    argv = sandbox.child_argv(sandbox.Limits(512, 20, 64))
    assert argv[1:3] == ["-m", "services.ele_parse.child"]
    assert argv[3:] == ["--memory-mb", "512", "--cpu-seconds", "20", "--nofile", "64"]


def test_a_request_through_the_real_child_returns_its_result(tmp_path: Path) -> None:
    pdf = vector_pdf(tmp_path / "v.pdf")
    result = sandbox.run_child(
        request("summary", pdf), timeout_s=30, limits=sandbox.Limits(1024, 30)
    )
    assert result["page_count"] == 2


def test_a_rejection_from_the_real_child_is_a_422_with_its_code(tmp_path: Path) -> None:
    with pytest.raises(contract.ContractError) as raised:
        sandbox.run_child(
            request("summary", corrupt_pdf(tmp_path / "c.pdf")),
            timeout_s=30,
            limits=sandbox.Limits(1024, 30),
        )
    assert (raised.value.status, raised.value.code) == (422, "corrupt")


def test_a_child_that_runs_too_long_is_killed_and_the_answer_is_504() -> None:
    with pytest.raises(contract.ContractError) as raised:
        sandbox.run_child(
            {},
            timeout_s=0.5,
            limits=sandbox.Limits(256, 30),
            argv=_stub("import time; time.sleep(60)"),
        )
    assert (raised.value.status, raised.value.code) == (504, "timeout")


def test_a_child_that_runs_out_of_memory_is_a_507() -> None:
    code = (
        "import sys; from services.ele_parse import sandbox; "
        "sandbox.apply_limits(sandbox.Limits(200, 30))\n"
        "try:\n    bytearray(800 * 1024 * 1024)\nexcept MemoryError:\n    sys.exit(3)\n"
    )
    with pytest.raises(contract.ContractError) as raised:
        sandbox.run_child({}, timeout_s=30, limits=sandbox.Limits(200, 30), argv=_stub(code))
    assert (raised.value.status, raised.value.code) == (507, "memory_limit")


def test_a_child_killed_by_a_signal_is_a_507_and_one_over_its_cpu_limit_a_504() -> None:
    with pytest.raises(contract.ContractError) as killed:
        sandbox.run_child(
            {},
            timeout_s=30,
            limits=sandbox.Limits(256, 30),
            argv=_stub("import os, signal; os.kill(os.getpid(), signal.SIGKILL)"),
        )
    assert killed.value.status == 507
    with pytest.raises(contract.ContractError) as cpu:
        sandbox.run_child(
            {},
            timeout_s=30,
            limits=sandbox.Limits(256, 30),
            argv=_stub("import os, signal; os.kill(os.getpid(), signal.SIGXCPU)"),
        )
    assert cpu.value.status == 504


def test_a_child_that_fails_for_another_reason_is_a_500_parse_error() -> None:
    for program in (
        "raise SystemExit(4)",
        "print('not json')",
        'print(\'{"ok": false, "code": "x"}\')',
    ):
        with pytest.raises(contract.ContractError) as raised:
            sandbox.run_child({}, timeout_s=30, limits=sandbox.Limits(256, 30), argv=_stub(program))
        assert (raised.value.status, raised.value.code) == (500, "parse_error"), program


def test_a_tiny_memory_limit_stops_the_real_child(tmp_path: Path) -> None:
    pdf = vector_pdf(tmp_path / "v.pdf")
    with pytest.raises(contract.ContractError) as raised:
        sandbox.run_child(request("summary", pdf), timeout_s=30, limits=sandbox.Limits(16, 30))
    assert raised.value.status in (500, 507)


def test_the_cpu_limit_follows_the_timeout() -> None:
    assert sandbox.cpu_seconds_for(0.2) == 1 and sandbox.cpu_seconds_for(10) == 10
    assert sandbox.cpu_seconds_for(10.2) == 11
    assert resource.RLIMIT_AS is not None


# ----------------------------------------------------------------------- the HTTP server
@pytest.fixture
def server(tmp_path: Path) -> Iterator[tuple[app.EleParseServer, http.client.HTTPConnection]]:
    config = app.Config(stage_root=tmp_path, port=0, max_children=1, memory_mb=1024)
    srv = app.make_server(config, host="127.0.0.1")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=60)
    try:
        yield srv, conn
    finally:
        conn.close()
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _post(conn: http.client.HTTPConnection, path: str, body: Any) -> tuple[int, Any, Any]:
    payload = body if isinstance(body, bytes) else json.dumps(body).encode()
    conn.request("POST", path, payload, {"Content-Type": "application/json"})
    response = conn.getresponse()
    return response.status, json.loads(response.read() or b"null"), response


def test_health_reports_the_versions_and_the_schema(server: Any) -> None:
    _, conn = server
    conn.request("GET", "/health")
    response = conn.getresponse()
    body = json.loads(response.read())
    assert response.status == 200 and body["status"] == "ok" and body["schema"] == 1
    assert body["pymupdf_version"] == pymupdf.__version__ or body["pymupdf_version"]
    assert body["service_version"]


def test_the_server_answers_summary_and_pages_for_a_staged_file(
    server: Any, tmp_path: Path
) -> None:
    _staged(tmp_path)
    _, conn = server
    name = f"{WS_ID}/{DOC_ID}.pdf"

    status, summary, _ = _post(conn, "/v1/documents/summary", {"file": name})
    assert status == 200 and summary["page_count"] == 2
    status, pages, _ = _post(
        conn, "/v1/documents/pages", {"file": name, "first_page": 1, "last_page": 2}
    )
    assert status == 200 and [p["page_no"] for p in pages["pages"]] == [1, 2]
    # what the server says is what the replayed double understands (the contract, both sides)
    replay = FakePdfInspection.from_json(
        json.dumps({"schema": 1, "summary": summary, "pages": pages["pages"]})
    )
    assert replay is not None


def test_the_server_refuses_what_the_contract_refuses(server: Any, tmp_path: Path) -> None:
    _, conn = server
    cases: list[tuple[str, Any, int, str]] = [
        ("/v1/documents/summary", {"file": "../../etc/passwd"}, 400, "bad_path"),
        ("/v1/documents/summary", {"file": f"{WS_ID}/{DOC_ID}.pdf"}, 404, "not_found"),
        ("/v1/documents/summary", b"not json", 400, "bad_request"),
        (
            "/v1/documents/pages",
            {"file": f"{WS_ID}/{DOC_ID}.pdf", "first_page": 2, "last_page": 1},
            422,
            "bad_range",
        ),
        ("/v1/nothing", {}, 404, "not_found"),
    ]
    for path, body, status, code in cases:
        got, answer, _ = _post(conn, path, body)
        assert (got, answer["code"]) == (status, code), (path, body)


def test_a_damaged_staged_file_is_a_422_with_its_code(server: Any, tmp_path: Path) -> None:
    (tmp_path / WS_ID).mkdir()
    corrupt_pdf(tmp_path / WS_ID / f"{DOC_ID}.pdf")
    _, conn = server
    status, answer, _ = _post(conn, "/v1/documents/summary", {"file": f"{WS_ID}/{DOC_ID}.pdf"})
    assert (status, answer["code"]) == (422, "corrupt")


def test_a_body_over_four_kib_is_refused_unread(server: Any) -> None:
    _, conn = server
    status, answer, _ = _post(conn, "/v1/documents/summary", b"{" + b" " * 5000 + b"}")
    assert (status, answer["code"]) == (400, "bad_request")


def test_when_every_slot_is_taken_the_next_request_is_a_503_with_retry_after(
    server: Any, tmp_path: Path
) -> None:
    _staged(tmp_path)
    srv, conn = server
    assert srv.children.acquire(blocking=False)  # max_children is 1: the one slot is busy
    try:
        status, answer, response = _post(
            conn, "/v1/documents/summary", {"file": f"{WS_ID}/{DOC_ID}.pdf"}
        )
    finally:
        srv.children.release()
    assert (status, answer["code"]) == (503, "busy")
    assert response.getheader("Retry-After") == "5"
    # the slot comes back: the same request now works
    status, _, _ = _post(conn, "/v1/documents/summary", {"file": f"{WS_ID}/{DOC_ID}.pdf"})
    assert status == 200


def test_the_timeout_for_a_range_is_per_page_and_capped() -> None:
    config = app.Config(stage_root=Path("/x"), page_timeout_s=10, range_timeout_s=300)
    assert config.timeout_for(3) == 30 and config.timeout_for(1000) == 300


def test_the_config_reads_the_five_variables_and_nothing_else() -> None:
    config = app.Config.from_env(
        {
            "ELE_PARSE_STAGE_ROOT": "/stage",
            "ELE_PARSE_PORT": "9000",
            "ELE_PARSE_PAGE_TIMEOUT_S": "7",
            "ELE_PARSE_RANGE_TIMEOUT_S": "70",
            "ELE_PARSE_MEMORY_MB": "512",
            "ELE_PARSE_MAX_CHILDREN": "3",
            "ELE_PARSE_TOKEN_SAMPLE": "99",
            "DATABASE_URL": "never read",
        }
    )
    assert (config.stage_root, config.port, config.page_timeout_s) == (Path("/stage"), 9000, 7.0)
    assert (config.range_timeout_s, config.memory_mb, config.max_children) == (70.0, 512, 3)
    assert config.token_sample == 99
    assert app.Config.from_env({}).max_children == 2  # the shipped defaults


# ------------------------------------------------------------------ curves in _paths (F0-AC-1/2)
def test_f0_ac_1_a_real_bezier_page_is_read_and_only_the_small_curve_is_counted(
    tmp_path: Path,
) -> None:
    pdf = curve_pdf(tmp_path / "c.pdf")

    answer = child.handle(request("pages", pdf, first=1, last=1))
    assert answer["ok"], answer
    page = answer["result"]["pages"][0]
    assert page["vector_path_count"] == 2
    assert page["short_curve_path_count"] == 1  # the 6 pt curve, not the 200 pt one

    report = inspect_file(pdf, app.Config(stage_root=tmp_path))  # a real child per range
    assert "failed_pages" not in report
    pages = json.loads(json.dumps(report["pages"]))
    assert pages[0]["short_curve_path_count"] == 1


def test_f0_ac_2_lines_rects_and_quads_do_not_break_the_page_or_count_as_curves(
    tmp_path: Path,
) -> None:
    pdf = curve_pdf(tmp_path / "m.pdf", extra_shapes=True)

    answer = child.handle(request("pages", pdf, first=1, last=1))
    assert answer["ok"], answer
    page = answer["result"]["pages"][0]
    assert page["vector_path_count"] >= 4
    assert page["short_curve_path_count"] == 1  # only the bezier


# ----------------------------------------------------------------------------------- the CLI
def test_the_cli_prints_the_inspection_json_and_the_double_replays_it(tmp_path: Path) -> None:
    pdf = vector_pdf(tmp_path / "v.pdf", pages=2)
    out = subprocess.run(
        [sys.executable, "-m", "services.ele_parse", "inspect", str(pdf)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={"PYTHONPATH": str(ROOT), "PATH": "/usr/bin:/bin"},
        check=True,
    ).stdout
    report = json.loads(out)
    assert report["schema"] == 1 and report["summary"]["page_count"] == 2
    assert [p["page_no"] for p in report["pages"]] == [1, 2]
    assert report == inspect_file(pdf, app.Config(stage_root=tmp_path))  # one code path
    replay = FakePdfInspection.from_json(out)
    assert replay is not None  # the pinned-file format the unit tests replay


def test_the_cli_exits_2_on_a_pdf_it_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["inspect", str(corrupt_pdf(tmp_path / "c.pdf"))]) == 2
    assert "corrupt" in capsys.readouterr().err


def test_the_cli_writes_the_report_on_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["inspect", str(vector_pdf(tmp_path / "v.pdf", pages=1))]) == 0
    assert json.loads(capsys.readouterr().out)["summary"]["page_count"] == 1


# ======================================================================================
# INC-2 PR-B: the schema-2 operations (extract, render), their limits and their refusals
# ======================================================================================
EXTRACT_FILE = f"{WS_ID}/{DOC_ID}.pdf"


def _extract_body(**over: Any) -> dict[str, Any]:
    return {"file": EXTRACT_FILE, "pages": [1], "recognize": False, "options": {}, **over}


def test_extract_request_is_validated_by_the_contract() -> None:
    ok = contract.parse_extract(
        _extract_body(pages=[1, 3, 8], options={"lines": {"max_stroke_pt": 6}, "angles": [0, 90]})
    )
    assert ok.pages == (1, 3, 8) and ok.recognize is False
    assert ok.lines == {"max_stroke_pt": 6.0} and ok.angles == (0, 90)
    assert contract.parse_extract({"file": EXTRACT_FILE, "pages": [2]}).angles == (0, 90)
    for pages in ([], list(range(1, 10)), [2, 2], [3, 1], [0], ["1"], [True], [1.5], "1", None):
        with pytest.raises(contract.ContractError) as raised:
            contract.parse_extract(_extract_body(pages=pages))
        assert (raised.value.status, raised.value.code) == (422, "bad_range"), pages
    for body in (
        _extract_body(recognize="yes"),
        _extract_body(options={"model": "x"}),
        _extract_body(options={"lines": {"a": "b"}}),
        _extract_body(options={"lines": {"a": float("inf")}}),
        _extract_body(options={"lines": {"a": True}}),
        _extract_body(options={"angles": [360]}),
        _extract_body(options={"angles": []}),
        _extract_body(options=[]),
        {**_extract_body(), "extra": 1},
    ):
        with pytest.raises(contract.ContractError) as raised:
            contract.parse_extract(body)
        assert (raised.value.status, raised.value.code) == (400, "bad_request"), body
    with pytest.raises(contract.ContractError) as bad_path:
        contract.parse_extract({"file": "../x", "pages": [1]})
    assert bad_path.value.code == "bad_path"


def test_render_request_is_validated_by_the_contract() -> None:
    for levels in ([0, 1], [2]):
        parsed = contract.parse_render({"file": EXTRACT_FILE, "page": 3, "levels": levels})
        assert parsed.levels == tuple(levels) and parsed.page == 3
    for levels in ([0], [1], [0, 2], [1, 0], [2, 2], [], [False, True], "2", None, [0, 1, 2]):
        with pytest.raises(contract.ContractError) as raised:
            contract.parse_render({"file": EXTRACT_FILE, "page": 1, "levels": levels})
        assert (raised.value.status, raised.value.code) == (400, "bad_request"), levels
    for page in (0, -1, "1", None, True, 1.5):
        with pytest.raises(contract.ContractError) as raised:
            contract.parse_render({"file": EXTRACT_FILE, "page": page, "levels": [2]})
        assert (raised.value.status, raised.value.code) == (422, "bad_range"), page


def test_the_limits_per_operation_are_the_ones_of_the_design() -> None:
    limits = sandbox.OP_LIMITS
    assert set(limits) == {"summary", "pages", "open", "extract", "extract_ocr", "scan", "render"}
    assert (limits["summary"].memory_mb, limits["summary"].page_wall_s) == (1024, 10.0)
    assert (limits["pages"].memory_mb, limits["pages"].range_cap_s) == (1024, 300.0)
    extract = limits["extract"]
    assert (limits["open"].memory_mb, limits["open"].page_wall_s) == (1024, 10.0)
    assert (extract.memory_mb, extract.page_wall_s, extract.range_cap_s) == (1280, 25.0, 300.0)
    # one page's answer: its JSON (4 MiB) and its bundle (12 MiB) with the frame around them
    assert extract.nofile == 64 and extract.answer_bytes == 16 * 1024 * 1024 + 256 * 1024 + 8
    render = limits["render"]
    assert (render.memory_mb, render.page_wall_s, render.range_cap_s) == (1024, 30.0, 60.0)
    assert render.answer_bytes == 64 * 1024 * 1024
    assert extract.timeout_for(8) == 200.0 and extract.timeout_for(1000) == 300.0
    assert render.timeout_for(2) == 60.0 and render.timeout_for(5) == 60.0
    assert extract.limits_for(25.0) == sandbox.Limits(1280, 25, 64)
    with pytest.raises(TypeError):
        cast(Any, limits)["x"] = extract  # a read-only mapping


def test_the_child_environment_pins_one_thread_per_numeric_library_and_leaks_nothing() -> None:
    env = sandbox.child_env()
    assert env["OMP_NUM_THREADS"] == env["OPENBLAS_NUM_THREADS"] == env["MKL_NUM_THREADS"] == "1"
    assert set(env) == {
        "PATH", "PYTHONPATH", "PYTHONDONTWRITEBYTECODE", "PYTHONHASHSEED", "LANG",
        "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "ORT_DISABLE_TELEMETRY",
    }  # fmt: skip


def test_the_real_child_answers_an_extract_with_a_frame_under_its_limits(tmp_path: Path) -> None:
    pdf = vector_pdf(tmp_path / "v.pdf", pages=2)
    frame = frames.decode(page_runner.extract(pdf, [1, 2]))
    assert [(p.page, p.kind) for p in frame.parts] == [
        (1, "page_json"),
        (1, "primitives"),
        (2, "page_json"),
        (2, "primitives"),
    ]
    assert frame.header["service_version"] == SERVICE_VERSION == "2.3.0"
    assert json.loads(frame.parts[0].data)["attribution"] == "exact"


def test_the_real_extract_child_runs_under_rlimit_as(tmp_path: Path) -> None:
    pdf = vector_pdf(tmp_path / "v.pdf")
    with pytest.raises(contract.ContractError) as raised:
        sandbox.run_child_frame(
            {"op": "extract", "path": str(pdf), "page": 1},
            timeout_s=30,
            limits=sandbox.Limits(16, 30),  # far less than the interpreter and PyMuPDF need
        )
    assert raised.value.status in (500, 507)


def test_a_child_with_the_extract_limits_cannot_write_a_file(tmp_path: Path) -> None:
    op = sandbox.OP_LIMITS["extract"]
    target = tmp_path / "x"
    code = (
        "import signal, sys; from services.ele_parse import sandbox; "
        f"sandbox.apply_limits(sandbox.OP_LIMITS['extract'].limits_for(30)); "
        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
        "try:\n"
        f"    with open({str(target)!r}, 'wb') as handle:\n"
        "        handle.write(b'x' * 4096)\n"
        "except OSError:\n    sys.exit(0)\n"
        "sys.exit(9)\n"
    )
    process = subprocess.run(
        _stub(code), cwd=ROOT, env={"PYTHONPATH": str(ROOT)}, capture_output=True, check=False
    )
    assert process.returncode == 0, process.stderr  # the write raised OSError: no bytes land
    assert target.stat().st_size == 0 and op.nofile == 64


def test_an_answer_past_the_operations_cap_kills_the_child_and_is_a_500() -> None:
    marker = "import os, sys, time; sys.stdout.buffer.write(b'EPF1' + b'x' * 200000); "
    with pytest.raises(contract.ContractError) as raised:
        sandbox.run_child_frame(
            {},
            timeout_s=30,
            limits=sandbox.Limits(256, 30),
            argv=_stub(marker + "sys.stdout.flush(); time.sleep(60)"),
            answer_bytes=1_000,
        )
    assert (raised.value.status, raised.value.code) == (500, "parse_error")


def test_a_frame_within_its_cap_is_forwarded_untouched() -> None:
    blob = frames.encode("extract", [frames.Part(1, "page_json", "p1.json", b"{}")], "2.0.0")
    code = f"import sys; sys.stdout.buffer.write({blob!r})"
    got = sandbox.run_child_frame(
        {}, timeout_s=30, limits=sandbox.Limits(256, 30), argv=_stub(code), answer_bytes=10_000
    )
    assert got == blob


def test_a_refusal_in_json_from_a_frame_operation_is_a_422_and_junk_is_a_500() -> None:
    with pytest.raises(contract.ContractError) as refused:
        sandbox.run_child_frame(
            {},
            timeout_s=30,
            limits=sandbox.Limits(256, 30),
            argv=_stub('print(\'{"ok": false, "code": "encrypted"}\')'),
        )
    assert (refused.value.status, refused.value.code) == (422, "encrypted")
    for program in ("print('hello')", "pass", 'print(\'{"ok": true, "result": {}}\')'):
        with pytest.raises(contract.ContractError) as junk:
            sandbox.run_child_frame(
                {}, timeout_s=30, limits=sandbox.Limits(256, 30), argv=_stub(program)
            )
        assert (junk.value.status, junk.value.code) == (500, "parse_error"), program


def test_health_lists_the_schemas_and_no_recogniser_yet(server: Any) -> None:
    _, conn = server
    conn.request("GET", "/health")
    body = json.loads(conn.getresponse().read())
    assert body["schema"] == 1 and body["schemas"] == [1, 2]
    assert body["recognizer"] is None and body["detector"] is None
    assert body["service_version"] == "2.3.0"
    assert app.recognizer_status() is None


def _read_frame(conn: http.client.HTTPConnection, path: str, body: Any) -> tuple[int, Any, Any]:
    conn.request("POST", path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    response = conn.getresponse()
    return response.status, response.read(), response


def test_the_server_answers_extract_and_render_with_frames(server: Any, tmp_path: Path) -> None:
    _staged(tmp_path)
    _, conn = server
    status, data, response = _read_frame(conn, "/v1/documents/extract", _extract_body(pages=[1, 2]))
    assert status == 200 and response.getheader("Content-Type") == "application/octet-stream"
    assert response.getheader("Content-Length") == str(len(data))
    frame = frames.decode(data)
    assert frame.header["op"] == "extract" and len(frame.parts) == 4

    status, data, response = _read_frame(
        conn, "/v1/documents/render", {"file": EXTRACT_FILE, "page": 1, "levels": [0, 1]}
    )
    assert status == 200 and response.getheader("Content-Type") == "application/octet-stream"
    frame = frames.decode(data)
    assert frame.header["op"] == "render" and {p.kind for p in frame.parts} == {"tile"}
    assert [lv["level"] for lv in frame.header["levels"]] == [0, 1]


def test_the_server_refuses_what_the_schema_2_contract_refuses(server: Any, tmp_path: Path) -> None:
    _staged(tmp_path)
    _, conn = server
    cases: list[tuple[str, Any, int, str]] = [
        ("/v1/documents/extract", _extract_body(pages=[3]), 422, "bad_range"),  # past the document
        ("/v1/documents/extract", _extract_body(pages=[2, 1]), 422, "bad_range"),
        ("/v1/documents/extract", _extract_body(file="../x"), 400, "bad_path"),
        ("/v1/documents/extract", b"nope", 400, "bad_request"),
        (
            "/v1/documents/render",
            {"file": EXTRACT_FILE, "page": 5, "levels": [2]},
            422,
            "bad_range",
        ),
        (
            "/v1/documents/render",
            {"file": EXTRACT_FILE, "page": 1, "levels": [1]},
            400,
            "bad_request",
        ),
    ]
    for path, body, status, code in cases:
        got, answer, _ = _post(conn, path, body)
        assert (got, answer["code"]) == (status, code), (path, body)


def test_extract_with_recognition_is_a_503_recognizer_unavailable_without_a_model(
    server: Any, tmp_path: Path
) -> None:
    _staged(tmp_path)
    _, conn = server
    status, answer, response = _post(conn, "/v1/documents/extract", _extract_body(recognize=True))
    assert (status, answer["code"]) == (503, "recognizer_unavailable")
    assert response.getheader("Retry-After") is None  # waiting does not bring a model
    # and the same request without recognition is served
    status, _data, _ = _read_frame(conn, "/v1/documents/extract", _extract_body())
    assert status == 200


def test_the_body_limit_is_4_kib_for_the_old_operations_and_16_kib_for_the_new(
    server: Any,
) -> None:
    srv, _ = server
    padded = json.dumps(_extract_body()).encode() + b" " * 6000  # valid JSON, 6 KiB

    def ask(path: str, body: bytes) -> tuple[int, str]:
        # a refused body is left unread, so the server closes that connection: one each
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=60)
        try:
            status, answer, _ = _post(conn, path, body)
        finally:
            conn.close()
        return status, answer["code"]

    assert ask("/v1/documents/extract", padded) == (404, "not_found")  # read, then no such file
    assert ask("/v1/documents/summary", padded) == (400, "bad_request")  # refused unread
    # a body that DECLARES more than 16 KiB is refused before a byte of it is read
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=60)
    try:
        conn.putrequest("POST", "/v1/documents/extract")
        conn.putheader("Content-Length", "20000")
        conn.endheaders()
        response = conn.getresponse()
        assert response.status == 400 and json.loads(response.read())["code"] == "bad_request"
    finally:
        conn.close()
    assert contract.MAX_BODY_BYTES == 4_096 and contract.MAX_BODY_BYTES_V2 == 16_384


def test_extract_and_render_are_busy_like_the_other_operations(server: Any, tmp_path: Path) -> None:
    _staged(tmp_path)
    srv, conn = server
    assert srv.children.acquire(blocking=False)
    try:
        status, answer, response = _post(conn, "/v1/documents/extract", _extract_body())
    finally:
        srv.children.release()
    assert (status, answer["code"]) == (503, "busy") and response.getheader("Retry-After") == "5"


def test_the_cli_extract_and_render_write_the_parts_of_the_frame(tmp_path: Path) -> None:
    pdf = vector_pdf(tmp_path / "v.pdf", pages=2)
    env = {"PYTHONPATH": str(ROOT), "PATH": "/usr/bin:/bin"}
    out = tmp_path / "extract-out"
    subprocess.run(
        [sys.executable, "-m", "services.ele_parse", "extract", str(pdf), "--pages", "1-2",
         "--out", str(out)],
        cwd=ROOT, env=env, check=True, capture_output=True,
    )  # fmt: skip
    assert json.loads((out / "frame.json").read_text())["op"] == "extract"
    assert json.loads((out / "p2.json").read_text())["page_no"] == 2
    assert (out / "p1.epp1").read_bytes()[:4] == b"EPP1"
    drawn = tmp_path / "render-out"
    subprocess.run(
        [sys.executable, "-m", "services.ele_parse", "render", str(pdf), "--page", "1",
         "--levels", "0,1", "--out", str(drawn)],
        cwd=ROOT, env=env, check=True, capture_output=True,
    )  # fmt: skip
    assert (drawn / "L1" / "r000c000.png").read_bytes()[:4] == b"\x89PNG"
    assert (drawn / "L0" / "r000c000.png").exists()


def test_the_cli_exits_2_when_extract_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = corrupt_pdf(tmp_path / "c.pdf")
    assert main(["extract", str(bad), "--pages", "1", "--out", str(tmp_path / "o")]) == 2
    assert "corrupt" in capsys.readouterr().err
