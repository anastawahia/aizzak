"""QA of the child's lock (PR-B3, ``inc-2/pr-b3/design.md``): what AC-B3-1..12 leave untried.

Escape routes outside the design's table, the filter-less half of Landlock, images, fonts and
repaired or encrypted files locked against unlocked, awkward paths, concurrent requests, the
command line's exit codes, and the two defects found: a file replaced under a locked child
(QA-B3-1) and a font written in the page (QA-B3-2, strict ``xfail``).

As in ``test_ele_parse_lockdown``, every attempt is made inside a real child of ``child.main``.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import select
import subprocess
import sys
import threading
import time
import uuid
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import __main__ as command_line
from services.ele_parse import app, contract, frames, lockdown, page_runner, sandbox

from tests.unit.support_ele_parse_lock import (
    _free_port,
    _output,
    _probe,
    _requests,
    _start_victim,
)

ROOT: Final = sandbox.ROOT


# ------------------------------------------------------------ escape routes outside the table
_ESCAPES: Final = """
def probes(request):
    pid, me = request["victim"], os.getpid()
    own, other = request["path"], request["other"]

    def reopen_a_path_descriptor():
        read(f"/proc/self/fd/{os.open(other, os.O_PATH)}")

    def writable_mapping():
        descriptor = os.open(own, os.O_RDONLY)
        address = raw(nr(9, 222), 0, 4096, mmap.PROT_READ, mmap.MAP_SHARED, descriptor, 0)
        raw(nr(10, 226), address, 4096, mmap.PROT_READ | mmap.PROT_WRITE)

    return outcomes({
        "tgkill own group, another's thread": lambda: raw(nr(234, 131), me, pid, 9),
        "kill with high bits": lambda: raw(nr(62, 129), pid | (1 << 32), 9),
        "F_SETOWN with high bits": lambda: raw(nr(72, 25), 2, 8 | (1 << 32), pid),
        "O_PATH then reopen": reopen_a_path_descriptor,
        "through /proc/self/root": lambda: read("/proc/self/root" + other),
        "through /usr/..": lambda: read("/usr/.." + other),
        "access mode 3": lambda: use(3, own),
        "reopen stderr for writing": lambda: use(os.O_WRONLY, "/proc/self/fd/2"),
        "make a shared mapping writable": writable_mapping,
    })
"""
_ESCAPE_REFUSALS: Final = {
    "tgkill own group, another's thread": "ESRCH",  # the kernel: that thread is not in the group
    "kill with high bits": "ENOSYS",
    "F_SETOWN with high bits": "ENOSYS",
    "O_PATH then reopen": "EACCES",
    "through /proc/self/root": "EACCES",
    "through /usr/..": "EACCES",
    "access mode 3": "ENOSYS",
    "reopen stderr for writing": "ENOSYS",
    "make a shared mapping writable": "EACCES",  # the descriptor is read-only
}


def _two_files(tmp_path: Path) -> dict[str, str]:
    paths = {}
    for key, workspace in (("path", "ws1"), ("other", "ws2")):
        folder = tmp_path / workspace
        folder.mkdir()
        (folder / "a.pdf").write_bytes(b"%PDF-1.7\n" + b"x" * 8192)
        paths[key] = str(folder / "a.pdf")
    return paths


def test_no_side_route_reaches_a_neighbour_or_another_file(tmp_path: Path) -> None:
    victim = _start_victim()
    try:
        found = _probe(_ESCAPES, {**_two_files(tmp_path), "victim": victim.pid})
        assert found == _ESCAPE_REFUSALS
        assert victim.poll() is None
    finally:
        victim.kill()
        victim.wait(timeout=10)


def test_control_those_routes_are_open_without_the_lock(tmp_path: Path) -> None:
    victim = _start_victim()
    try:
        found = _probe(_ESCAPES, {**_two_files(tmp_path), "victim": victim.pid}, unlocked=True)
        for name in (
            "kill with high bits", "O_PATH then reopen", "through /proc/self/root",
            "through /usr/..", "access mode 3", "reopen stderr for writing",
        ):  # fmt: skip
            assert found[name] == "OK", (name, found[name])
    finally:
        victim.kill()
        victim.wait(timeout=10)


def test_landlock_alone_also_refuses_to_run_a_program() -> None:
    """No rule grants EXECUTE, so a gap in the filter would still start nothing."""
    probes = """
def probes(request):
    program = text("/usr/bin/true")
    argv = (ctypes.c_long * 2)(ctypes.addressof(program), 0)
    return outcomes({"execve": lambda: raw(nr(59, 221), program, ctypes.addressof(argv), 0)})
"""
    found = _probe(probes, {}, before="lockdown._install_filter = lambda *a, **k: None\n")
    assert found == {"execve": "EACCES"}


# ------------------------------------------------- images, fonts, repaired and encrypted files
# a 32 x 32 gray JPEG 2000 (JP2), its left half black
_JP2: Final = base64.b64decode(
    "AAAADGpQICANCocKAAAAFGZ0eXBqcDIgAAAAAGpwMiAAAAAtanAyaAAAABZpaGRyAAAAIAAAACAAAQcHAAAAAAAP"
    "Y29scgEAAAAAABEAAADJanAyY/9P/1EAKQAAAAAAIAAAACAAAAAAAAAAAAAAACAAAAAgAAAAAAAAAAAAAQcBAf9S"
    "AAwAAAABAAUEBAAB/1wAE0BASEhQSEhQSEhQSEhQSEhQ/2QAJQABQ3JlYXRlZCBieSBPcGVuSlBFRyB2ZXJzaW9u"
    "IDIuNS40/5AACgAAAAAASAAB/5PPtAgGx8/ACAF3x9oKAAgVrQ1vz8AgFyxzgmCwStvPwEAhbg0YvnpISucBD3C5"
    "2hw/x9oKADXyP6q9/9k="
)


def _group4(rows: int) -> bytes:
    """CCITT Group 4 of a black picture 64 wide: the first row in horizontal mode (white 0,
    black 64), every other row the same as the one above (two "V0")."""
    bits = "001" + "00110101" + "0000001111" + "0000110111" + "11" * (rows - 1)
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def _jbig2() -> bytes:
    """An embedded JBIG2 stream: page information, then one MMR generic region."""

    def segment(number: int, kind: int, data: bytes) -> bytes:
        head = number.to_bytes(4, "big") + bytes([kind, 0, 1])
        return head + len(data).to_bytes(4, "big") + data

    def numbers(*values: int) -> bytes:
        return b"".join(v.to_bytes(4, "big") for v in values)

    page = numbers(64, 64, 0, 0) + bytes(3)
    region = numbers(64, 64, 0, 0) + bytes([0, 1]) + _group4(64)
    return segment(0, 48, page) + segment(1, 38, region)


def _image_pdf(path: Path, data: bytes, keys: dict[str, str]) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    image = doc.get_new_xref()
    doc.update_object(image, "<<>>")
    doc.update_stream(image, data, compress=False)
    for key, value in {"Type": "/XObject", "Subtype": "/Image", **keys}.items():
        doc.xref_set_key(image, key, value)
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(content, b"q 160 0 0 160 20 20 cm /Im Do Q")
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    doc.xref_set_key(page.xref, "Resources", f"<</XObject<</Im {image} 0 R>>>>")
    path.write_bytes(doc.tobytes())


def _bilevel(**extra: str) -> dict[str, str]:
    return {"Width": "64", "Height": "64", "BitsPerComponent": "1",
            "ColorSpace": "/DeviceGray", **extra}  # fmt: skip


def _codec(name: str, path: Path) -> None:
    if name == "jpx":
        keys = {"Width": "32", "Height": "32", "Filter": "/JPXDecode"}
        _image_pdf(path, _JP2, keys)
    elif name == "jbig2":
        _image_pdf(path, _jbig2(), _bilevel(Filter="/JBIG2Decode"))
    elif name == "ccitt":
        parms = "<</K -1/Columns 64/Rows 64>>"
        _image_pdf(path, _group4(64), _bilevel(Filter="/CCITTFaxDecode", DecodeParms=parms))
    else:
        keys = {"Width": "8", "Height": "8", "BitsPerComponent": "8", "Filter": "/FlateDecode",
                "ColorSpace": "/DeviceCMYK"}  # fmt: skip
        _image_pdf(path, zlib.compress(bytes([0, 0, 0, 255]) * 64), keys)


@pytest.mark.parametrize("codec", ["ccitt", "cmyk", "jbig2", "jpx"])
def test_an_image_is_decoded_under_the_lock_as_without_it(tmp_path: Path, codec: str) -> None:
    """A decoder refused a call could draw nothing and still succeed: the pixels are compared, and
    the picture must not be blank."""
    path = tmp_path / f"{codec}.pdf"
    _codec(codec, path)
    request = {"op": "render", "path": str(path), "page": 1, "levels": [0, 1]}
    locked = _output(request, unlocked=False)
    assert locked == _output(request, unlocked=True)
    frame = frames.decode(locked, op="render")
    darkest = min(min(pymupdf.Pixmap(part.data).samples) for part in frame.parts)
    assert darkest < 100, darkest


def _text_pdf(path: Path, kind: str) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    if kind == "arabic and fallback glyphs":
        page.insert_htmlbox(
            (20, 20, 580, 380),
            "<p>لوحة التوزيع ١٢٣</p><p>עברית ไทย हिन्दी</p><p>⚡ ∑ ≤ ∂</p><p>中文 かな 한글</p>",
        )
    else:  # CID fonts that are not embedded, over the predefined CMaps
        fonts = ""
        content = b""
        for index, (cmap, ordering) in enumerate(
            [("UniGB-UCS2-H", "GB1"), ("UniJIS-UCS2-H", "Japan1"), ("Identity-H", "Identity")]
        ):
            font = doc.get_new_xref()
            doc.update_object(
                font,
                f"<</Type/Font/Subtype/Type0/BaseFont/Missing/Encoding/{cmap}/DescendantFonts"
                "[<</Type/Font/Subtype/CIDFontType0/BaseFont/Missing/CIDSystemInfo"
                f"<</Registry(Adobe)/Ordering({ordering})/Supplement 2>>>>]>>",
            )
            fonts += f"/C{index} {font} 0 R"
            content += b"BT /C%d 20 Tf 30 %d Td <4E2D65870041> Tj ET " % (index, 300 - 40 * index)
        stream = doc.get_new_xref()
        doc.update_object(stream, "<<>>")
        doc.update_stream(stream, content)
        doc.xref_set_key(page.xref, "Contents", f"{stream} 0 R")
        doc.xref_set_key(page.xref, "Resources", f"<</Font<<{fonts}>>>>")
    path.write_bytes(doc.tobytes())


def _damaged_or_protected(path: Path, kind: str) -> None:
    doc = pymupdf.open()
    doc.new_page().insert_text((40, 40), "=A1 -K1 X1:14")
    if kind == "owner password only":
        data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o")
    elif kind == "user password":
        data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    else:
        data = doc.tobytes()
        cut = data.rfind(b"xref") if kind == "no xref" else len(data) // 2
        data = data[:cut]
    path.write_bytes(data)


def _timeless(blob: bytes) -> list[tuple[str, Any]]:
    """The parts of an ``extract`` frame without its times; a failed page's record, which a
    damaged file may get, has no ``stats``."""
    parts: list[tuple[str, Any]] = []
    for part in frames.decode(blob, op="extract").parts:
        data: Any = part.data
        if part.kind == "page_json":
            data = json.loads(data)
            data.get("stats", {}).pop("extract_ms", None)
            data.get("stats", {}).pop("recognize_ms", None)
        parts.append((part.name, data))
    return parts


@pytest.mark.parametrize("op", sorted(sandbox.OP_LIMITS))
@pytest.mark.parametrize(
    "kind",
    [
        "arabic and fallback glyphs",
        "unembedded cid fonts",
        "owner password only",
        "user password",
        "no xref",
        "truncated",
    ],
)
def test_fonts_and_damaged_files_get_the_same_answer_locked_and_unlocked(
    tmp_path: Path, kind: str, op: str
) -> None:
    path = tmp_path / "f.pdf"
    if kind in ("arabic and fallback glyphs", "unembedded cid fonts"):
        _text_pdf(path, kind)
    else:
        _damaged_or_protected(path, kind)
    request = _requests(str(path))[op]
    if op == "pages":
        request["last"] = 1
    locked, unlocked = _output(request, unlocked=False), _output(request, unlocked=True)
    if op.startswith("extract") and locked.startswith(frames.MAGIC):
        assert _timeless(locked) == _timeless(unlocked)
    else:
        assert locked == unlocked


# -------------------------------------------------------------------------------------- paths
@pytest.mark.parametrize("shape", ["arabic and spaces", "linked parent", "dot dot", "not utf-8"])
def test_the_request_file_is_readable_however_its_path_is_written(
    tmp_path: Path, shape: str
) -> None:
    folder = tmp_path / "مساحة العمل 1 (copy)"
    folder.mkdir()
    name = os.fsdecode(b"\xff\xfe.pdf") if shape == "not utf-8" else "لوحة رئيسية 中 #1.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((40, 40), "=A1")
    (folder / name).write_bytes(doc.tobytes())
    if shape == "linked parent":
        (tmp_path / "linked").symlink_to(folder, target_is_directory=True)
        path = str(tmp_path / "linked" / name)
    elif shape == "dot dot":
        path = f"{folder}/../{folder.name}/{name}"
    else:
        path = str(folder / name)
    summary = sandbox.run_child(
        {"op": "summary", "path": path}, timeout_s=30, limits=sandbox.Limits(1024, 30)
    )
    assert summary["page_count"] == 1
    frame = frames.decode(page_runner.extract(Path(path), [1]), op="extract")
    assert [part.kind for part in frame.parts] == ["page_json", "primitives"]


# -------------------------------------------------------------------------- concurrent requests
def test_concurrent_requests_of_two_workspaces_each_get_their_own_answer(tmp_path: Path) -> None:
    workspaces = {str(uuid.UUID(int=1)): ("=A1", 1), str(uuid.UUID(int=2)): ("=B2", 3)}
    name = f"{uuid.UUID(int=3)}.pdf"
    for workspace, (token, pages) in workspaces.items():
        (tmp_path / workspace).mkdir()
        doc = pymupdf.open()
        for number in range(pages):
            doc.new_page().insert_text((40, 40), f"{token} -K{number}")
        (tmp_path / workspace / name).write_bytes(doc.tobytes())
    port = _free_port()
    server = subprocess.Popen(
        [sys.executable, "-m", "services.ele_parse"],
        cwd=ROOT,
        env={
            **sandbox.child_env(),
            "ELE_PARSE_PORT": str(port),
            "ELE_PARSE_STAGE_ROOT": str(tmp_path),
            "ELE_PARSE_MAX_CHILDREN": "4",
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def call(method: str, url: str, body: object = None) -> tuple[int, Any]:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        try:
            connection.request(method, url, body=None if body is None else json.dumps(body))
            answer = connection.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            connection.close()

    answers: list[tuple[str, int, Any]] = []

    def ask(workspace: str) -> None:
        for _ in range(3):
            body = {"file": f"{workspace}/{name}", "first_page": 1, "last_page": 3,
                    "token_sample": 50}  # fmt: skip
            status, answer = call("POST", "/v1/documents/pages", body)
            answers.append((workspace, status, answer))

    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                call("GET", "/health")
                break
            except OSError:
                assert server.poll() is None and time.monotonic() < deadline
                time.sleep(0.1)
        threads = [
            threading.Thread(target=ask, args=(workspace,)) for workspace in [*workspaces] * 4
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)
    finally:
        server.terminate()
        server.wait(timeout=10)
    assert len(answers) == 24 and {status for _, status, _ in answers} <= {200, 503}
    served = [(workspace, answer) for workspace, status, answer in answers if status == 200]
    assert served
    for workspace, answer in served:
        tokens = {token for page in answer["pages"] for token in page["tokens"]}
        token, pages = workspaces[workspace]
        assert token in tokens and len(answer["pages"]) == pages


# ------------------------------------------------------------------------------ the command line
@pytest.mark.parametrize(
    ("content", "code"), [(b"hello", "not_pdf"), (b"%PDF-1.7\n", "corrupt"), (None, "encrypted")]
)
def test_the_command_line_keeps_exit_2_and_a_clean_stdout(
    tmp_path: Path, content: bytes | None, code: str
) -> None:
    path = tmp_path / "ملف.pdf"
    if content is None:
        _damaged_or_protected(path, "user password")
    else:
        path.write_bytes(content)
    done = subprocess.run(
        [sys.executable, "-m", "services.ele_parse", "inspect", str(path)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=sandbox.child_env(),
        timeout=60,
        check=False,
    )
    assert (done.returncode, done.stdout) == (2, "")
    locked, refusal = done.stderr.splitlines()
    abi = lockdown.landlock_abi()
    assert locked == f"ele-parse: children are locked (landlock abi {abi})"
    assert refusal.startswith(f"{code}: ")


# ---------------------------------------------------------------------------------- the defects
# QA-B3-1: the first child locks itself (its rule is on the file it was given), says so and waits
# for the test to publish another file under the same name; only then does it open it
_WAITS_AFTER_THE_LOCK: Final = """
import os, sys
from services.ele_parse import child

pipe = os.open({pipe!r}, os.O_WRONLY)  # before the lock, which would refuse it
real = child.handle


def waiting(request):
    os.write(pipe, b".")
    while os.path.exists(request["path"] + ".part"):
        pass
    return real(request)


child.handle = waiting
sys.exit(child.main())
"""

_OPERATION_BODIES: Final[dict[str, dict[str, Any]]] = {
    "summary": {},
    "pages": {"first_page": 1, "last_page": 1},
    "extract": {"pages": [1]},
    "render": {"page": 1, "levels": [0, 1]},
}
_WORKSPACE: Final = str(uuid.UUID(int=1))
_STAGED: Final = f"{_WORKSPACE}/{uuid.UUID(int=2)}.pdf"


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[Path, Callable[[str], tuple[int, Any]]]]:
    """The HTTP server in this process (its children are real), the staged file's path and a
    call of one operation on it: ``(status, the JSON body or the frame's bytes)``."""
    (tmp_path / _WORKSPACE).mkdir()
    server = app.make_server(app.Config(stage_root=tmp_path, port=0), host="127.0.0.1")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def call(operation: str) -> tuple[int, Any]:
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=60)
        try:
            body = {"file": _STAGED, **_OPERATION_BODIES[operation]}
            connection.request("POST", f"/v1/documents/{operation}", body=json.dumps(body))
            answer = connection.getresponse()
            data = answer.read()
            return answer.status, data if data.startswith(frames.MAGIC) else json.loads(data)
        finally:
            connection.close()

    try:
        yield tmp_path / _STAGED, call
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _one_page() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    data: bytes = doc.tobytes()
    return data


@pytest.mark.parametrize("change", ["replaced", "deleted"])
@pytest.mark.parametrize("operation", sorted(_OPERATION_BODIES))
def test_qa_b3_1_a_staged_file_changed_after_the_lock_is_a_503_not_corrupt(
    served: tuple[Path, Callable[[str], tuple[int, Any]]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    change: str,
) -> None:
    """The stager publishes with ``os.replace``. The rule is on the old file's inode, so the new
    one is not readable to the child, which says ``corrupt``; the parent sees the file changed."""
    path, call = served
    path.write_bytes(_one_page())
    Path(f"{path}.part").write_bytes(_one_page())
    pipe = tmp_path / "locked"
    os.mkfifo(pipe)
    reader = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK)
    program = _WAITS_AFTER_THE_LOCK.format(pipe=str(pipe))
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", program))

    def publish() -> None:
        ready, _, _ = select.select([reader], [], [], 30)
        if ready:
            if change == "deleted":
                path.unlink()
                Path(f"{path}.part").unlink()  # what lets the child go on
            else:
                os.replace(f"{path}.part", path)

    stager = threading.Thread(target=publish)
    stager.start()
    try:
        status, answer = call(operation)
    finally:
        stager.join(timeout=60)
        os.close(reader)
    assert not Path(f"{path}.part").exists(), "the file was not changed"
    assert (status, answer["code"]) == (503, "source_changed")
    monkeypatch.undo()
    # the caller asks again: it reads the new file, or learns that there is none
    assert call(operation)[0] == (200 if change == "replaced" else 404)


_PAST_THE_END: Final[dict[str, dict[str, Any]]] = {
    "pages": {"first_page": 2, "last_page": 2},
    "extract": {"pages": [2]},
    "render": {"page": 2, "levels": [0, 1]},
}


@pytest.mark.parametrize("operation", sorted(_PAST_THE_END))
def test_qa_b3_1_a_page_past_the_end_of_an_unchanged_file_keeps_its_bad_range(
    served: tuple[Path, Callable[[str], tuple[int, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    path, call = served
    path.write_bytes(_one_page())
    monkeypatch.setitem(_OPERATION_BODIES, operation, _PAST_THE_END[operation])
    status, answer = call(operation)
    assert (status, answer["code"]) == (422, "bad_range")


# a check at start that did not run to an answer, or that a step of the lock failed
_NO_PROOF: Final = {
    "timeout": ("import time; time.sleep(60)", "could not check that children can be locked"),
    "no memory": ("import sys; sys.exit(3)", "could not check that children can be locked"),
    "a step failed": (
        'print(\'{"ok": false, "code": "not_locked", "detail": "a step failed"}\')',
        "children cannot be locked: a step failed",
    ),
}


@pytest.mark.parametrize("why", sorted(_NO_PROOF))
def test_no_port_is_opened_when_the_check_at_start_gives_no_proof(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], why: str
) -> None:
    program, said = _NO_PROOF[why]
    quick = sandbox.OpLimits(memory_mb=1024, page_wall_s=2.0, answer_bytes=4096)
    monkeypatch.setattr(sandbox, "OP_LIMITS", {**sandbox.OP_LIMITS, "open": quick})
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", program))
    monkeypatch.setattr(
        command_line, "make_server", lambda *_a, **_k: pytest.fail("a port was opened")
    )
    assert command_line.main([]) == command_line.EXIT_NOT_LOCKED == 78
    (line,) = capsys.readouterr().err.splitlines()
    assert said in line


@pytest.mark.parametrize(("content", "code"), [(b"hello", "not_pdf"), (b"%PDF-1.7\n", "corrupt")])
@pytest.mark.parametrize("operation", sorted(_OPERATION_BODIES))
def test_qa_b3_1_a_bad_file_that_did_not_change_keeps_its_422(
    served: tuple[Path, Callable[[str], tuple[int, Any]]],
    operation: str,
    content: bytes,
    code: str,
) -> None:
    path, call = served
    path.write_bytes(content)
    status, answer = call(operation)
    assert (status, answer["code"]) == (422, code)


@pytest.mark.parametrize(("content", "code"), [(b"hello", "not_pdf"), (b"%PDF-1.7\n", "corrupt")])
@pytest.mark.parametrize(
    "arguments", [["extract", "--pages", "1"], ["render", "--page", "1"]], ids=["extract", "render"]
)
def test_qa_b3_1_the_command_line_still_refuses_a_bad_file(
    tmp_path: Path, arguments: list[str], content: bytes, code: str
) -> None:
    path = tmp_path / "bad.pdf"
    path.write_bytes(content)
    command, *options = arguments
    done = subprocess.run(
        [sys.executable, "-m", "services.ele_parse", command, str(path), *options,
         "--out", str(tmp_path / "out")],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=sandbox.child_env(),
        timeout=60,
        check=False,
    )  # fmt: skip
    assert (done.returncode, done.stdout) == (2, "")
    assert done.stderr.splitlines()[-1].startswith(f"{code}: ")


@pytest.mark.xfail(
    strict=True,
    raises=contract.ContractError,
    reason="QA-B3-2 (on master too): pages fails for a font dictionary written in the page",
)
def test_qa_b3_2_pages_reads_a_page_whose_font_is_a_direct_object(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    stream = doc.get_new_xref()
    doc.update_object(stream, "<<>>")
    doc.update_stream(stream, b"BT /F0 12 Tf 40 40 Td (=A1) Tj ET")
    doc.xref_set_key(page.xref, "Contents", f"{stream} 0 R")
    font = "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"
    doc.xref_set_key(page.xref, "Resources", f"<</Font<</F0{font}>>>>")
    path = tmp_path / "direct.pdf"
    path.write_bytes(doc.tobytes())
    request = {"op": "pages", "path": str(path), "first": 1, "last": 1, "token_sample": 50}
    found = sandbox.run_child(request, timeout_s=30, limits=sandbox.Limits(1024, 30))
    assert [p["page_no"] for p in found["pages"]] == [1]
