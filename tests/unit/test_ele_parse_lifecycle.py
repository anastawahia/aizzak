"""INC-2 ``PR-B2``: what a page child may leave behind, and what it may cost the server
(review #2, #3, #5; S-21, S-23, S-24, S-25). Real processes; synthetic PDFs only."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
import tracemalloc
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import app, contract, frames, page_runner, sandbox

from tests.unit.support_ele_parse import same_descriptors
from tests.unit.support_ele_parse_lock import _free_port

_APPLY: Final = (
    "import os, signal, sys, threading, time; from services.ele_parse import sandbox; "
    "sandbox.apply_limits(sandbox.Limits(256, 30)); sys.stdin.read()\n"
)
_LIMITS: Final = sandbox.Limits(256, 30)
_NOT_ROOT: Final = pytest.mark.skipif(
    sys.platform != "linux" or os.getuid() == 0,
    reason="root is bound by neither RLIMIT_NPROC nor PR_SET_DUMPABLE",
)


def _run(program: str, **kwargs: Any) -> sandbox.ChildResult:
    kwargs.setdefault("timeout_s", 20.0)
    kwargs.setdefault("answer_bytes", 1 << 20)
    return sandbox.run({}, limits=_LIMITS, argv=[sys.executable, "-c", program], **kwargs)


def _survivor(tmp_path: Path, then: str) -> str:
    """A stub (no limits, so it may fork) that leaves a process in a session of its own holding
    the answer pipes, which ``killpg`` does not reach."""
    marker = tmp_path / "survivor"
    return (
        "import os, sys, time\n"
        "sys.stdin.read()\n"
        "if os.fork() == 0:\n"
        "    os.setsid()\n"
        f"    open({str(marker)!r}, 'w').write(str(os.getpid()))\n"
        f"    {then}\n"
        "    time.sleep(60)\n"
        "os._exit(0)\n"
    )


@pytest.fixture
def survivors(tmp_path: Path) -> Any:
    yield tmp_path
    marker = tmp_path / "survivor"
    if marker.exists():
        with contextlib.suppress(ProcessLookupError):  # a late writer has ended by itself
            os.kill(int(marker.read_text()), signal.SIGKILL)


def _readers() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if isinstance(t, sandbox._BoundedReader)]


# ------------------------------------------------------------------ review #2 = S-23
def test_s23_a_process_left_behind_holds_neither_the_slot_nor_a_reader(survivors: Path) -> None:
    started = time.monotonic()
    result = _run(_survivor(survivors, "pass"), timeout_s=1.5)
    assert result.outcome is sandbox.Outcome.TIMEOUT
    assert time.monotonic() - started < 3.0, "the pipes it holds must not extend the deadline"
    assert _readers() == []


def test_s23_a_late_writer_takes_nothing_from_the_next_child(
    survivors: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one left behind writes into the pipe of its own, finished request while the next child
    is answering: no reader of that request may still be there to read the reused descriptor."""
    # the code this replaces gave up on its readers after ``_JOIN_S``; shortened so that the
    # late write lands after that code has returned, as it would after its full five seconds
    monkeypatch.setattr(sandbox, "_JOIN_S", 0.2, raising=False)
    late = "time.sleep(1.5); os.write(1, b'x')"
    assert _run(_survivor(survivors, late), timeout_s=0.5).outcome is sandbox.Outcome.TIMEOUT
    chunk, count = 100_000, 30
    healthy = (
        "import os, sys, time\n"
        "sys.stdin.read()\n"
        f"for i in range({count}):\n"
        f"    os.write(1, bytes([65 + i]) * {chunk})\n"
        "    time.sleep(0.1)\n"
    )
    result = _run(healthy, answer_bytes=chunk * count)
    assert result.outcome is sandbox.Outcome.OK
    assert result.stdout == b"".join(bytes([65 + i]) * chunk for i in range(count))


def test_s23_no_descriptor_is_left_open() -> None:
    with same_descriptors():
        for _ in range(3):
            answered = _run("import sys; sys.stdin.read(); print('ok')")
            assert answered.outcome is sandbox.Outcome.OK
            _run("import time; time.sleep(30)", timeout_s=0.2)


# ------------------------------------------------------------------ S-24
def test_s24_the_answer_costs_the_parent_little_more_than_its_size() -> None:
    size = 60_000
    dribble = (
        f"import os, sys\nsys.stdin.read()\nfor _ in range({size // 2}):\n    os.write(1, b'ab')\n"
    )
    tracemalloc.start()
    try:
        result = _run(dribble, answer_bytes=size)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result.outcome is sandbox.Outcome.OK and result.stdout == b"ab" * (size // 2)
    # one object per read costs ~35 bytes and more each: 30,000 of them are past this
    assert peak < 6 * size + 400_000, peak


def test_s24_the_open_child_may_answer_a_few_kilobytes_only(tmp_path: Path) -> None:
    opening = sandbox.OP_LIMITS["open"]
    assert opening.answer_bytes == 4 * 1024
    big = (
        "import sys; sys.stdin.read(); "
        'sys.stdout.write(\'{"ok": true, "result": {"page_count": 1, "x": [%s]}}\' '
        "% ','.join(['{}'] * 100_000))"
    )

    def run(request: Mapping[str, Any], **kwargs: Any) -> sandbox.ChildResult:
        return sandbox.run(request, **kwargs, argv=[sys.executable, "-c", big])

    path = _pdf(tmp_path, 1)
    with pytest.raises(contract.ContractError) as raised:
        page_runner.extract(path, [1], run=run)
    assert (raised.value.status, raised.value.code) == (500, "parse_error")


# ------------------------------------------------------------------ S-21 (the cheap part)
@_NOT_ROOT
@pytest.mark.parametrize(
    "attempt",
    ["os.fork()", "threading.Thread(target=int).start()"],
    ids=["fork", "thread"],
)
def test_s21_a_child_can_neither_fork_nor_start_a_thread(attempt: str) -> None:
    program = _APPLY + (
        f"try:\n    {attempt}\nexcept (OSError, RuntimeError):\n    print('refused')\n"
        "else:\n    print('allowed')\n"
    )
    result = _run(program)
    assert result.stdout.split() == [b"refused"]


def test_s21_the_process_limit_is_the_operations() -> None:
    threaded = {name for name, limit in sandbox.OP_LIMITS.items() if limit.threads}
    assert threaded == {"extract_ocr", "scan"}
    other = sandbox.OpLimits(memory_mb=256, page_wall_s=1.0, threads=True).limits_for(1.0)
    assert sandbox.child_argv(other)[-1] == "--threads"


@_NOT_ROOT
def test_s21_the_servers_descriptors_are_closed_to_its_children(tmp_path: Path) -> None:
    port = _free_port()
    server = subprocess.Popen(
        [sys.executable, "-m", "services.ele_parse"],
        cwd=sandbox.ROOT,
        env={
            **sandbox.child_env(),
            "ELE_PARSE_PORT": str(port),
            "ELE_PARSE_STAGE_ROOT": str(tmp_path),
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("the server did not start")
        look = (
            f"try:\n    os.listdir('/proc/{server.pid}/fd')\n"
            "except PermissionError:\n    print('closed')\nelse:\n    print('open')\n"
        )
        assert _run(_APPLY + look).stdout.split() == [b"closed"]
    finally:
        server.terminate()
        server.wait(timeout=10)


# ------------------------------------------------------------------ S-25, review #3 and #5
def _pdf(tmp_path: Path, pages: int) -> Path:
    doc = pymupdf.open()
    for number in range(pages):
        doc.new_page(width=300, height=200).draw_line((10, 10 + number), (100, 10 + number))
    path = tmp_path / "staged.pdf"
    path.write_bytes(doc.tobytes())
    return path


def test_s25_a_file_rewritten_in_place_with_its_old_mtime_is_a_503(tmp_path: Path) -> None:
    path = _pdf(tmp_path, 2)

    def run(request: Mapping[str, Any], **kwargs: Any) -> sandbox.ChildResult:
        if request.get("page") == 2:
            found = path.stat()
            time.sleep(0.05)  # past the grain of the file system's clock
            path.write_bytes(path.read_bytes())  # same inode, same size
            os.utime(path, ns=(found.st_atime_ns, found.st_mtime_ns))
        return sandbox.run(request, **kwargs)

    with pytest.raises(contract.ContractError) as raised:
        page_runner.extract(path, [1, 2], run=run)
    assert (raised.value.status, raised.value.code) == (503, contract.SOURCE_CHANGED)


def _no_process_from(monkeypatch: pytest.MonkeyPatch, call: int) -> None:
    """The ``call``-th ``Popen`` (and only it) fails as when the system has no process to give."""
    real, calls = subprocess.Popen, []

    def popen(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == call:
            raise BlockingIOError(11, "Resource temporarily unavailable")
        return real(*args, **kwargs)

    monkeypatch.setattr(sandbox.subprocess, "Popen", popen)


def _verdicts(blob: bytes) -> dict[int, str]:
    frame = frames.decode(blob, op="extract")
    return {
        part.page: contract.json.loads(part.data).get("failed", "ok")
        for part in frame.parts
        if part.kind == "page_json"
    }


def test_r3_a_page_child_that_cannot_start_costs_its_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_process_from(monkeypatch, 3)  # open, page 1, page 2
    blob = page_runner.extract(_pdf(tmp_path, 3), [1, 2, 3])
    assert _verdicts(blob) == {1: "ok", 2: "not_attempted", 3: "ok"}


@pytest.mark.parametrize(
    ("operation", "call"),
    [("extract", 1), ("extract", 2), ("render", 1), ("summary", 1)],
    ids=["extract", "extract_its_only_page", "render", "summary"],
)
def test_r3_a_request_that_cannot_start_a_child_is_answered_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str, call: int
) -> None:
    """A request of one page whose page child cannot start is ``busy`` too, never
    ``not_attempted``: there is nothing to keep, and the caller would only ask for it again."""
    name = "00000000-0000-0000-0000-000000000001/00000000-0000-0000-0000-000000000002.pdf"
    (tmp_path / name).parent.mkdir()
    _pdf(tmp_path, 1).rename(tmp_path / name)
    server = app.make_server(app.Config(stage_root=tmp_path, port=0), host="127.0.0.1")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    body = {"file": name, "pages": [1], "page": 1, "levels": [0]}
    if operation == "summary":
        body = {"file": name}
    elif operation == "extract":
        body = {"file": name, "pages": [1]}
    else:
        body = {"file": name, "page": 1, "levels": [2]}
    _no_process_from(monkeypatch, call)
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/v1/documents/{operation}",
            data=contract.json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        with pytest.raises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request, timeout=10)
        assert raised.value.code == 503
        assert raised.value.headers["Retry-After"]
        assert contract.json.loads(raised.value.read())["code"] == "busy"
        assert server.children.acquire(blocking=False), "the slot was not given back"
    finally:
        server.shutdown()
        server.server_close()


def test_r5_room_is_kept_for_the_verdicts_still_to_come(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Page 2 is exactly as large as what is left: without the reserve it would be taken and
    page 3's verdict would put the answer past its bound."""
    bundle = b"EPP1" + bytes(1_000)

    def parts(number: int) -> list[frames.Part]:
        return [
            frames.Part(number, "page_json", f"p{number}.json", b"{}"),
            frames.Part(number, "primitives", f"p{number}.epp1", bundle),
        ]

    size = len(bundle) + 2
    bound = frames.MAX_HEADER_BYTES + len(frames.MAGIC) + 4 + 2 * size
    monkeypatch.setattr(frames, "MAX_EXTRACT_ANSWER", bound)

    def run(request: Mapping[str, Any], **_kwargs: Any) -> sandbox.ChildResult:
        if request["op"] == "open":
            answer = b'{"ok": true, "result": {"page_count": 3}}'
            return sandbox.ChildResult(sandbox.Outcome.OK, answer)
        data = frames.encode("extract", parts(request["page"]), "t")
        return sandbox.ChildResult(sandbox.Outcome.OK, data)

    blob = page_runner.extract(_pdf(tmp_path, 3), [1, 2, 3], run=run)
    frame = frames.decode(blob, max_bytes=bound, op="extract")
    taken = sum(len(part.data) for part in frame.parts)
    assert taken <= bound - frames.MAX_HEADER_BYTES - len(frames.MAGIC) - 4
    assert [part.kind for part in frame.parts if part.page == 2] == ["page_json"]


# ------------------------------------------------ AC-C-9: the CPU limit of an operation's threads
@pytest.mark.parametrize(
    ("cpus", "timeout_s", "seconds"),
    [(1, 25.0, 25), (1, 0.2, 1), (2, 45.0, 90), (2, 44.6, 90), (4, 90.0, 360)],
)
def test_ac_c9_the_cpu_limit_is_the_deadline_times_the_threads(
    cpus: int, timeout_s: float, seconds: int
) -> None:
    op = sandbox.OpLimits(memory_mb=256, page_wall_s=timeout_s, cpus=cpus)
    assert op.limits_for(timeout_s).cpu_seconds == seconds


def test_ac_c9_the_operations_of_today_keep_their_cpu_limit() -> None:
    for name, op in sandbox.OP_LIMITS.items():
        if name in ("extract_ocr", "scan"):  # two threads are busy: twice the CPU time
            assert (op.cpus, op.limits_for(45.0).cpu_seconds) == (2, 90)
            continue
        assert op.cpus == 1, name
        for timeout_s in (op.page_wall_s, 3 * op.page_wall_s + 0.5):
            assert op.limits_for(timeout_s).cpu_seconds == sandbox.cpu_seconds_for(timeout_s)


_TWO_BUSY_THREADS: Final = """
import sys, threading, time
from services.ele_parse import sandbox
sandbox.apply_limits(sandbox.OpLimits(512, 1.0, threads=True, cpus={cpus}).limits_for(1.0))
sys.stdin.read()
import hashlib


def busy():
    block = bytes(1 << 20)
    while time.process_time() < 1.6:  # of all threads: past one deadline, under two
        hashlib.sha256(block).digest()  # releases the GIL, so both threads are busy at once


threads = [threading.Thread(target=busy) for _ in range(2)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
print("done")
"""


@pytest.mark.parametrize(
    ("cpus", "outcome"), [(1, sandbox.Outcome.TIMEOUT), (2, sandbox.Outcome.OK)]
)
def test_ac_c9_the_kernel_adds_up_the_time_of_both_threads(
    cpus: int, outcome: sandbox.Outcome
) -> None:
    limits = sandbox.OpLimits(512, 1.0, threads=True, cpus=cpus).limits_for(1.0)
    program = _TWO_BUSY_THREADS.format(cpus=cpus)
    done = sandbox.run(
        {}, timeout_s=30.0, limits=limits, answer_bytes=64, argv=[sys.executable, "-c", program]
    )
    assert done.outcome is outcome
