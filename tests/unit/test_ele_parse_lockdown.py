"""The lock of the ``ele-parse`` child (S-21; ``inc-2/pr-b3/design.md``, AC-B3-1 to AC-B3-12).

Every attempt is made inside a real child that went through ``child.main``: the limits, then the
lock, then a replaced ``handle`` that tries the action. The lock cannot be undone, so nothing here
calls ``lockdown.lock`` or an unpatched ``child.main`` in the pytest process. Where a refusal could
have another cause, the same attempt is made by an unlocked child and must succeed there. A victim
is a process the test itself started.

No test is skipped for a missing Landlock: a host without it cannot run the service, and
``test_this_host_can_lock`` says so.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import resource
import struct
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import (
    SERVICE_VERSION,
    contract,
    frames,
    lockdown,
    page_runner,
    sandbox,
)
from services.ele_parse.__main__ import EXIT_NOT_LOCKED, main

from tests.unit.support_ele_parse_lock import (
    _ENGINE_STUB,
    _LIMITS,
    _PRELUDE,
    _UNLOCKED,
    _child_argv,
    _free_port,
    _output,
    _probe,
    _python,
    _requests,
    _start_victim,
)

ROOT: Final = sandbox.ROOT
_X86: Final = os.uname().machine == "x86_64"


def test_this_host_can_lock() -> None:
    try:
        abi = sandbox.require_lock()
    except sandbox.LockUnavailable as exc:
        pytest.fail(f"this host cannot lock the ele-parse child, so its tests cannot pass: {exc}")
    assert abi >= 1 and abi == lockdown.landlock_abi()


# ------------------------------------------------------------------------------------- fixtures
def _pdf(path: Path, pages: int = 2) -> Path:
    """Text, a font that is not embedded (and a CJK one), an image and an annotation."""
    doc = pymupdf.open()
    for number in range(pages):
        page = doc.new_page(width=842, height=595)
        for line, font in enumerate(("helv", "tiro", "cour")):
            page.insert_text((40, 60 + 20 * line), f"=A1 -K{number} X1:14 24V", fontname=font)
        page.insert_text((40, 300), "\u4e2d\u6587 CJK", fontname="china-s", fontsize=14)
        page.draw_line((40, 80), (400, 80 + number))
        image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40))
        image.clear_with(120)
        page.insert_image((500, 300, 600, 380), pixmap=image)
        page.add_rect_annot((600, 50, 700, 120))
    path.write_bytes(doc.tobytes())
    doc.close()
    return path


@pytest.fixture
def stage(tmp_path: Path) -> dict[str, str]:
    """Two workspaces' staged files: the child's own and another tenant's."""
    for name in ("ws1", "ws2", "out"):
        (tmp_path / "stage" / name).mkdir(parents=True)
    own = _pdf(tmp_path / "stage" / "ws1" / "a.pdf")
    other = _pdf(tmp_path / "stage" / "ws2" / "b.pdf")
    (tmp_path / "stage" / "ws1" / "link.pdf").symlink_to(other)
    return {"path": str(own), "other": str(other), "stage": str(tmp_path / "stage")}


@pytest.fixture
def victim() -> Iterator[subprocess.Popen[bytes]]:
    process = _start_victim()
    try:
        yield process
    finally:
        process.kill()
        process.wait(timeout=10)


# ------------------------------------------------------------------ AC-B3-1: no other process
_NEIGHBOURS: Final = """
reader, writer = os.pipe()  # made before the lock, which refuses a new one


def probes(request):
    pid, parent = request["victim"], request["parent"]
    info = ctypes.create_string_buffer(128)
    struct.pack_into("i", info, 8, -1)  # si_code = SI_QUEUE
    limit = ctypes.create_string_buffer(struct.pack("QQ", 17, 17), 16)
    old = ctypes.create_string_buffer(16)
    cpus = ctypes.create_string_buffer(
        sum(1 << c for c in os.sched_getaffinity(0)).to_bytes(128, "little"), 128
    )

    def send():
        try:
            descriptor = raw(434, pid, 0)
        except OSError:
            descriptor = 0
        raw(424, descriptor, 0, 0, 0)

    def signal_through_a_pipe():
        os.write(writer, b"x")

    actions = {
        "kill the parent": lambda: raw(nr(62, 129), parent, 0),
        "kill": lambda: raw(nr(62, 129), pid, 0),
        "tkill": lambda: raw(nr(200, 130), pid, 0),
        "tgkill": lambda: raw(nr(234, 131), pid, pid, 0),
        "rt_sigqueueinfo": lambda: raw(nr(129, 138), pid, 0, info),
        "rt_tgsigqueueinfo": lambda: raw(nr(297, 240), pid, pid, 0, info),
        "pidfd_open": lambda: raw(434, pid, 0),
        "pidfd_send_signal": send,
        "prlimit64 read the parent": lambda: raw(nr(302, 261), parent, 7, 0, old),
        "prlimit64 read": lambda: raw(nr(302, 261), pid, 7, 0, old),
        "prlimit64 set": lambda: raw(nr(302, 261), pid, 7, limit, 0),
        "setpriority": lambda: raw(nr(141, 140), 0, pid, 10),
        "sched_setaffinity": lambda: raw(nr(203, 122), pid, 128, cpus),
        "ioprio_set": lambda: raw(nr(251, 30), 1, pid, (2 << 13) | 7),
        "migrate_pages": lambda: raw(nr(256, 238), pid, 0, 0, 0),
        "ptrace seize": lambda: raw(nr(101, 117), 0x4206, pid, 0, 0),
        "process_vm_readv": lambda: raw(nr(310, 270), pid, 0, 0, 0, 0, 0),
        "process_vm_writev": lambda: raw(nr(311, 271), pid, 0, 0, 0, 0, 0),
        "pidfd_getfd": lambda: raw(438, 0, 0, 0),
        "kcmp": lambda: raw(nr(312, 272), pid, pid, 0, 0, 0),
        "proc cmdline": lambda: read(f"/proc/{pid}/cmdline"),
        "proc environ": lambda: read(f"/proc/{pid}/environ"),
        "proc mem": lambda: use(os.O_RDONLY, f"/proc/{pid}/mem"),
        "proc fd": lambda: os.listdir(f"/proc/{pid}/fd"),
        # the signal through fcntl: the pipe's owner is told of the write with SIGUSR1
        "F_SETOWN": lambda: fcntl.fcntl(reader, 8, pid),
        "F_SETOWN_EX": lambda: fcntl.fcntl(reader, 15, struct.pack("ii", 1, pid)),
        "F_SETSIG": lambda: fcntl.fcntl(reader, 10, int(signal.SIGUSR1)),
        "F_SETFL O_ASYNC": lambda: fcntl.fcntl(reader, fcntl.F_SETFL, os.O_ASYNC | os.O_NONBLOCK),
        "write to the pipe": signal_through_a_pipe,
    }
    return outcomes(actions)
"""
_BY_LANDLOCK: Final = {"proc cmdline", "proc environ", "proc mem", "proc fd"}


def _limits_of(pid: int) -> tuple[Any, ...]:
    return (
        resource.prlimit(pid, resource.RLIMIT_NOFILE),
        os.getpriority(os.PRIO_PROCESS, pid),
        os.sched_getaffinity(pid),
    )


def test_ac1_a_locked_child_cannot_signal_limit_or_read_another_process(
    victim: subprocess.Popen[bytes],
) -> None:
    before = _limits_of(victim.pid)
    found = _probe(_NEIGHBOURS, {"victim": victim.pid, "parent": os.getpid()})
    assert found.pop("write to the pipe") == "OK"  # its own pipe; nobody is told of the write
    assert {name for name in found if found[name] == "EACCES"} == _BY_LANDLOCK
    assert {name for name in found if found[name] != "ENOSYS"} == _BY_LANDLOCK, found
    time.sleep(0.2)
    assert victim.poll() is None
    assert _limits_of(victim.pid) == before


def test_ac1_control_the_same_attempts_reach_an_unlocked_neighbour(
    victim: subprocess.Popen[bytes],
) -> None:
    found = _probe(_NEIGHBOURS, {"victim": victim.pid, "parent": os.getpid()}, unlocked=True)
    assert "ENOSYS" not in found.values(), found
    for name in (
        "kill the parent", "kill", "tkill", "tgkill", "rt_sigqueueinfo", "rt_tgsigqueueinfo",
        "pidfd_open", "pidfd_send_signal", "prlimit64 read", "prlimit64 set", "setpriority",
        "sched_setaffinity", "proc cmdline", "proc environ", "proc fd", "F_SETOWN", "F_SETSIG",
        "F_SETFL O_ASYNC",
    ):  # fmt: skip
        assert found[name] == "OK", (name, found[name])
    assert victim.wait(timeout=10) == -10  # SIGUSR1 arrived through fcntl


# ----------------------------------------------------------------- AC-B3-2: its own file only
_FILES: Final = """
def probes(request):
    own, other, stage = request["path"], request["other"], request["stage"]

    def reopen():
        descriptor = os.open(own, os.O_RDONLY | os.O_NOFOLLOW)
        read(f"/proc/self/fd/{descriptor}")

    return outcomes({
        "own": lambda: read(own),
        "own through /proc/self/fd": reopen,
        "code": lambda: read(sandbox.__file__),
        "other": lambda: read(other),
        "other by dot dot": lambda: read(os.path.dirname(own) + "/../ws2/b.pdf"),
        "other by a link": lambda: read(os.path.dirname(own) + "/link.pdf"),
        "list the stage": lambda: os.listdir(stage),
        "list its own directory": lambda: os.listdir(os.path.dirname(own)),
        "proc cmdline": lambda: read(f"/proc/{request['victim']}/cmdline"),
        "proc self": lambda: read("/proc/self/status"),
        "passwd": lambda: read("/etc/passwd"),
        "repository file": lambda: read(sandbox.ROOT / "pyproject.toml"),
        "list the repository": lambda: os.listdir(sandbox.ROOT),
    })
"""
_ALLOWED_FILES: Final = {"own", "own through /proc/self/fd", "code"}


@pytest.mark.parametrize("unlocked", [False, True], ids=["locked", "control"])
def test_ac2_the_only_readable_file_is_the_requests_own(
    stage: dict[str, str], victim: subprocess.Popen[bytes], unlocked: bool
) -> None:
    found = _probe(_FILES, {**stage, "victim": victim.pid}, unlocked=unlocked)
    for name, outcome in found.items():
        expected = "OK" if unlocked or name in _ALLOWED_FILES else "EACCES"
        assert outcome == expected, (name, outcome)


def test_ac2_a_directory_named_as_the_request_grants_nothing_beneath_it(
    stage: dict[str, str],
) -> None:
    probes = """
def probes(request):
    return outcomes({"below": lambda: read(request["other"])})
"""
    request = {"path": os.path.dirname(stage["other"]), "other": stage["other"]}
    assert _probe(probes, request) == {"below": "EACCES"}


def test_ac2_the_readable_paths_hold_the_code_and_not_the_repository() -> None:
    paths = lockdown.readable_paths()
    assert {Path("/usr"), Path(sys.prefix), ROOT / "services"} <= set(paths)
    assert ROOT not in paths and Path("/") not in paths and Path("/etc") not in paths


# -------------------------------------------------------- AC-B3-3: no process and no program
_PROCESSES: Final = """
def probes(request):
    empty = ctypes.create_string_buffer(88)
    program = text("/bin/true")
    actions = {
        "os.fork": lambda: os.fork() or os._exit(0),
        "clone SIGCHLD": lambda: spawn(nr(56, 220), 17, 0, 0, 0, 0),
        "clone VM VFORK": lambda: spawn(nr(56, 220), 0x4100 | 17, 0, 0, 0, 0),
        "clone thread NEWUSER": lambda: spawn(nr(56, 220), 0x3D0F00 | 0x10000000, 0, 0, 0, 0),
        "clone3": lambda: spawn(435, empty, 88),
        "execve": lambda: raw(nr(59, 221), program, 0, 0),
        "execveat": lambda: raw(nr(322, 281), -100, program, 0, 0, 0),
        "setsid": lambda: raw(nr(112, 157)),
    }
    if not ARM:
        actions["fork"] = lambda: spawn(57)
        actions["vfork"] = lambda: spawn(58)
    return outcomes(actions)
"""


@pytest.mark.parametrize("threads", [False, True], ids=["no_threads", "threads"])
def test_ac3_no_new_process_and_no_program(threads: bool) -> None:
    found = _probe(_PROCESSES, {}, threads=threads)
    assert len(found) >= 8
    assert set(found.values()) == {"ENOSYS"}, found


# ----------------------------------------- AC-B3-4: no socket, shared memory or new interface
_KERNEL: Final = """
def probes(request):
    how = ctypes.create_string_buffer(24)
    ring = ctypes.create_string_buffer(120)
    name = text("probe")
    path = text(sys.executable)
    key = 0x7E57AB1E  # no IPC_CREAT: nothing is made, locked or not

    def dumpable():
        if libc.prctl(4, 1, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "prctl")

    return outcomes({
        "socket": lambda: socket.socket(),
        "socketpair": lambda: socket.socketpair(),
        "connect": lambda: raw(nr(42, 203), 0, how, 16),
        "shmget": lambda: raw(nr(29, 194), key, 4096, 0),
        "msgget": lambda: raw(nr(68, 186), key, 0),
        "semget": lambda: raw(nr(64, 190), key, 1, 0),
        "memfd_create": lambda: raw(nr(319, 279), name, 0),
        "prctl": dumpable,
        "openat2": lambda: raw(437, -100, path, how, 24),
        "unshare": lambda: raw(nr(272, 97), 0),
        "setns": lambda: raw(nr(308, 268), -1, 0),
        "io_uring_setup": lambda: raw(425, 1, ring),
        "io_uring_enter": lambda: raw(426, -1, 0, 0, 0, 0, 0),
        "io_uring_register": lambda: raw(427, -1, 0, 0, 0),
        "open_by_handle_at": lambda: raw(nr(304, 265), -1, 0, 0),
        "bpf": lambda: raw(nr(321, 280), 0, 0, 0),
        "userfaultfd": lambda: raw(nr(323, 282), 0),
        "perf_event_open": lambda: raw(nr(298, 241), 0, 0, -1, -1, 0),
        "keyctl": lambda: raw(nr(250, 219), 0, -3, 0),
        "ioctl": lambda: raw(nr(16, 29), 0, 0x5401, ring),
    })
"""


def test_ac4_no_socket_shared_memory_or_unfiltered_interface() -> None:
    found = _probe(_KERNEL, {})
    assert set(found.values()) == {"ENOSYS"}, found


def test_ac4_control_an_unlocked_child_has_them() -> None:
    found = _probe(_KERNEL, {}, unlocked=True)
    for name in ("socket", "socketpair", "memfd_create", "prctl", "unshare"):
        assert found[name] == "OK", (name, found[name])
    for name in ("connect", "shmget", "msgget", "semget", "setns", "ioctl"):
        assert found[name] != "ENOSYS", (name, found[name])


# ------------------------------------------------------------------------- AC-B3-5: no writing
_WRITES: Final = """
def probes(request):
    own, stage = request["path"], request["stage"]
    out = stage + "/out"
    actions = {
        "open for writing": lambda: use(os.O_WRONLY, own),
        "open read and write": lambda: use(os.O_RDWR, own),
        "create": lambda: use(os.O_RDONLY | os.O_CREAT, out + "/new"),
        "unnamed file": lambda: use(os.O_TMPFILE | os.O_RDWR, out),
        "chmod": lambda: os.chmod(own, 0o777),
        "utime": lambda: os.utime(own, (0, 0)),
        "link": lambda: os.link(own, out + "/hard"),
        "symlink": lambda: os.symlink(own, out + "/soft"),
        "mkdir": lambda: os.mkdir(out + "/dir"),
        "mkfifo": lambda: os.mkfifo(out + "/fifo"),
        "truncate while reading": lambda: use(os.O_RDONLY | os.O_TRUNC, own),
        "truncate": lambda: os.truncate(own, 0),
        "rename": lambda: os.rename(own, out + "/moved"),
        "unlink": lambda: os.unlink(out + "/moved" if os.path.exists(out + "/moved") else own),
    }
    if not ARM:
        actions["open(2)"] = lambda: raw(2, text(out + "/two"), os.O_CREAT | os.O_WRONLY, 0o600)
        actions["creat"] = lambda: raw(85, text(out + "/three"), 0o600)
    return outcomes(actions)
"""


def _files(stage: dict[str, str]) -> list[str]:
    return sorted(str(p.relative_to(stage["stage"])) for p in Path(stage["stage"]).rglob("*"))


def _snapshot(stage: dict[str, str]) -> tuple[Any, ...]:
    found = os.stat(stage["path"])
    return _files(stage), Path(stage["path"]).read_bytes(), found.st_mode, found.st_mtime_ns


def test_ac5_nothing_is_written_created_renamed_or_removed(stage: dict[str, str]) -> None:
    before = _snapshot(stage)
    found = _probe(_WRITES, stage)
    assert set(found.values()) == {"ENOSYS"}, found
    assert _snapshot(stage) == before


def test_ac5_control_an_unlocked_child_changes_the_files(stage: dict[str, str]) -> None:
    before = _snapshot(stage)
    found = _probe(_WRITES, stage, unlocked=True)
    for name in (
        "open for writing", "open read and write", "create", "chmod", "utime", "link",
        "symlink", "mkdir", "truncate while reading", "rename", "unlink",
    ):  # fmt: skip
        assert found[name] == "OK", (name, found[name])
    assert not Path(stage["path"]).exists() and _files(stage) != before[0]


def test_ac5_landlock_alone_refuses_the_writes_it_knows(stage: dict[str, str]) -> None:
    before = _snapshot(stage)
    found = _probe(_WRITES, stage, before="lockdown._install_filter = lambda *a, **k: None\n")
    for name in ("open for writing", "create", "mkdir", "symlink", "rename", "unlink"):
        assert found[name] == "EACCES", (name, found[name])
    assert _snapshot(stage)[:2] == before[:2]


# ------------------------------------------ AC-B3-6: the order, and every kind of child
def test_ac6_the_limits_then_the_lock_then_the_request_without_pymupdf_loaded(
    stage: dict[str, str],
) -> None:
    probes = """
order = []
real_limits, real_lock = sandbox.apply_limits, lockdown.lock


def limits(value):
    order.append("limits")
    real_limits(value)


def lock(path, *, threads):
    order.append(f"lock {os.path.basename(path)} pymupdf={'pymupdf' in sys.modules}")
    real_lock(path, threads=threads)


sandbox.apply_limits, lockdown.lock = limits, lock


def probes(request):
    return {"order": [*order, "handle"]}
"""
    found = _probe(probes, stage)
    assert found["order"] == ["limits", "lock a.pdf pymupdf=False", "handle"]


def _refusals(other: str, out: str) -> str:
    """A program that runs the real operation and then tries five things; ``found`` holds what
    each attempt got."""
    return (
        _PRELUDE
        + f"""
PARENT = os.getppid()  # asked before the lock, which refuses the question


def few():
    return outcomes({{
        "signal": lambda: os.kill(PARENT, 0),
        "other file": lambda: read({other!r}),
        "process": lambda: os.fork() or os._exit(0),
        "socket": lambda: socket.socket(),
        "write": lambda: use(os.O_WRONLY | os.O_CREAT, {out!r}),
    }})
"""
    )


_REFUSED: Final = {
    "signal": "ENOSYS",
    "other file": "EACCES",
    "process": "ENOSYS",
    "socket": "ENOSYS",
    "write": "ENOSYS",
}
_AFTER_THE_OPERATION: Final = """
real = child.handle


def handle(request, *engine):
    answer = real(request, *engine)
    sys.stderr.write(json.dumps(few()))
    return answer


child.handle = handle
"""


@pytest.mark.parametrize("unlocked", [False, True], ids=["locked", "control"])
@pytest.mark.parametrize("op", sorted(sandbox.OP_LIMITS))
def test_ac6_the_attempts_are_refused_in_every_operation(
    stage: dict[str, str], tmp_path: Path, op: str, unlocked: bool
) -> None:
    program = (
        _refusals(stage["other"], str(tmp_path / "written"))
        + _AFTER_THE_OPERATION
        + _ENGINE_STUB
        + (_UNLOCKED if unlocked else "")
        + f"sys.exit(child.main({_child_argv(_requests(stage['path'])[op])!r}))\n"
    )
    done = _python(program, _requests(stage["path"])[op])
    assert done.returncode == 0, done.stderr.decode()
    assert done.stdout.startswith(frames.MAGIC) or json.loads(done.stdout)["ok"] is True
    found = json.loads(done.stderr)
    if unlocked:
        assert found["signal"] == found["other file"] == found["socket"] == "OK", found
        assert found["write"] == "OK", found
    else:
        assert found == _REFUSED


def test_ac6_the_children_of_the_command_line_are_locked_too(
    stage: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every child the commands start runs the probes and dies if one is not refused."""
    program = (
        _refusals(stage["other"], str(tmp_path / "written"))
        + f"""
real = child.handle


def handle(request):
    answer = real(request)
    assert few() == {_REFUSED!r}
    return answer


child.handle = handle
sys.exit(child.main())
"""
    )
    argvs: list[list[str]] = []
    real = subprocess.Popen

    def popen(args: list[str], **kwargs: Any) -> Any:
        argvs.append(args)
        return real(args, **kwargs)

    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", program))
    monkeypatch.setattr(sandbox.subprocess, "Popen", popen)
    assert main(["inspect", stage["path"]]) == 0
    report = json.loads(capsys.readouterr().out)
    assert [page["page_no"] for page in report["pages"]] == [1, 2] and "failed_pages" not in report
    for command in (
        ["extract", stage["path"], "--pages", "1-2", "--out", str(tmp_path / "e")],
        ["render", stage["path"], "--page", "1", "--out", str(tmp_path / "r")],
    ):
        assert main(command) == 0
    assert "failed" not in json.loads((tmp_path / "e" / "p2.json").read_text())
    assert list((tmp_path / "r").rglob("*.png"))
    # two locks (without and with threads)+summary+pages, +open+two pages, +render
    assert len(argvs) == 12 and all(argv[2] == program for argv in argvs)


# ------------------------------------------------------------------------- AC-B3-7: threads
_IN_A_THREAD: Final = """
def probes(request):
    def few():
        return outcomes({
            "signal": lambda: os.kill(request["victim"], 0),
            "other file": lambda: read(request["other"]),
            "process": lambda: os.fork() or os._exit(0),
            "socket": lambda: socket.socket(),
        })

    seen = {}
    worker = threading.Thread(target=lambda: seen.update(few()))
    try:
        worker.start()
    except RuntimeError:
        return {"thread": "refused"}
    worker.join()
    return {"thread": "ran", "in it": seen, "in the main one": few()}
"""


def test_ac7_with_threads_a_thread_runs_under_the_same_refusals(
    stage: dict[str, str], victim: subprocess.Popen[bytes]
) -> None:
    """The first filter alone: ``seal``, which would refuse the thread, is left out."""
    found = _probe(
        _IN_A_THREAD,
        {**stage, "victim": victim.pid},
        threads=True,
        before="lockdown.seal = lambda: None\n",
    )
    refused = {
        "signal": "ENOSYS",
        "other file": "EACCES",
        "process": "ENOSYS",
        "socket": "ENOSYS",
    }
    assert found == {"thread": "ran", "in it": refused, "in the main one": refused}


def test_ac7_without_threads_no_thread_starts(stage: dict[str, str]) -> None:
    assert _probe(_IN_A_THREAD, {**stage, "victim": os.getpid()}) == {"thread": "refused"}


def test_ac7_the_filter_alone_refuses_a_thread(stage: dict[str, str]) -> None:
    """``RLIMIT_NPROC`` untouched (``--threads``), the filter built without threads."""
    before = (
        "real_lock = lockdown.lock\n"
        "lockdown.lock = lambda path, *, threads: real_lock(path, threads=False)\n"
        "lockdown.seal = lambda: None\n"
    )
    found = _probe(_IN_A_THREAD, {**stage, "victim": os.getpid()}, threads=True, before=before)
    assert found == {"thread": "refused"}


def test_ac7_only_recognition_has_threads_and_only_threads_leave_the_process_limit() -> None:
    threaded = {name for name, limit in sandbox.OP_LIMITS.items() if limit.threads}
    assert threaded == {"extract_ocr", "scan"}
    assert "--threads" not in sandbox.child_argv(sandbox.OP_LIMITS["extract"].limits_for(1.0))
    inherited = str(resource.getrlimit(resource.RLIMIT_NPROC))
    for threads, expected in ((False, "(0, 0)"), (True, inherited)):
        program = (
            "import resource; from services.ele_parse import sandbox\n"
            f"sandbox.apply_limits(sandbox.Limits(512, 30, threads={threads}))\n"
            "print(resource.getrlimit(resource.RLIMIT_NPROC))\n"
        )
        assert _python(program, {}).stdout.decode().strip() == expected


# ------------------------------------------------------------- AC-B3-8: the output is the same
def _without_the_time(blob: bytes) -> tuple[Any, ...]:
    frame = frames.decode(blob, op="extract")
    parts: list[tuple[int, str, str, Any]] = []
    for part in frame.parts:
        data: Any = part.data
        if part.kind == "page_json":
            data = json.loads(data)
            assert "failed" not in data
            del data["stats"]["extract_ms"], data["stats"]["recognize_ms"]
        parts.append((part.page, part.kind, part.name, data))
    header = {key: value for key, value in frame.header.items() if key != "parts"}
    return header, parts


@pytest.mark.parametrize("op", sorted(sandbox.OP_LIMITS))
def test_ac8_the_lock_changes_no_byte_of_an_answer(stage: dict[str, str], op: str) -> None:
    request = _requests(stage["path"])[op]
    locked, unlocked = _output(request, unlocked=False), _output(request, unlocked=True)
    if op.startswith("extract"):
        assert _without_the_time(locked) == _without_the_time(unlocked)
    else:
        assert locked == unlocked
        assert locked.startswith(frames.MAGIC) or json.loads(locked)["ok"] is True


# ------------------------------------------------- AC-B3-9: no lock, no service (fail closed)
# Makes one system call fail (``number``; only when its first argument is ``first``, unless that
# is -1) and then runs Python with the rest of the arguments, which inherits the filter.
_DENY: Final = """
import ctypes, os, struct, sys
number, first, code = (int(value) for value in sys.argv[1:4])


def ins(op, k, jt=0, jf=0):
    return struct.pack("=HBBI", op, jt, jf, k)


refuse = ins(0x06, 0x00050000 | code)
if first < 0:
    body = ins(0x15, number, jf=1) + refuse
else:
    body = ins(0x15, number, jf=3) + ins(0x20, 16) + ins(0x15, first, jf=1) + refuse
program = ins(0x20, 0) + body + ins(0x06, 0x7FFF0000)


class Prog(ctypes.Structure):
    _fields_ = (("len", ctypes.c_ushort), ("filter", ctypes.c_void_p))


buffer = ctypes.create_string_buffer(program, len(program))
prog = Prog(len(program) // 8, ctypes.addressof(buffer))
libc = ctypes.CDLL(None, use_errno=True)
assert libc.prctl(38, 1, 0, 0, 0) == 0
assert libc.prctl(22, 2, ctypes.byref(prog), 0, 0) == 0
os.execv(sys.executable, [sys.executable, *sys.argv[4:]])
"""
_ENOSYS: Final = 38
_EPERM: Final = 1
_WITHOUT: Final = {
    "no Landlock": (444, -1, _ENOSYS),
    "add_rule refused": (445, -1, _EPERM),
    "restrict_self refused": (446, -1, _EPERM),
    "seccomp refused": (317 if _X86 else 277, -1, _EPERM),
    "no_new_privs refused": (157 if _X86 else 167, 38, _EPERM),
}


_STEP: Final = {  # what the answer to op ``lock`` and the line of exit 78 call each failure
    "no Landlock": "the kernel offers no Landlock (ENOSYS)",
    "add_rule refused": "adding a Landlock rule (system call 445) failed",
    "restrict_self refused": "applying the Landlock ruleset (system call 446) failed",
    "seccomp refused": "installing the seccomp filter",
    "no_new_privs refused": "prctl(PR_SET_NO_NEW_PRIVS) failed (EPERM)",
}


def _without(what: str, *arguments: str) -> list[str]:
    return [sys.executable, "-c", _DENY, *(str(v) for v in _WITHOUT[what]), *arguments]


@pytest.mark.parametrize("op", ["open", "lock"])
@pytest.mark.parametrize("what", sorted(_WITHOUT))
def test_ac9_a_child_that_cannot_lock_exits_before_the_request(
    stage: dict[str, str], what: str, op: str
) -> None:
    program = (
        "import sys; from services.ele_parse import child\n"
        "child.handle = lambda request: {'ok': True, 'result': {'handled': True}}\n"
        f"sys.exit(child.main({list(_LIMITS)!r}))\n"
    )
    done = subprocess.run(
        _without(what, "-c", program),
        input=json.dumps({"op": op, "path": stage["path"]}).encode(),
        capture_output=True,
        cwd=ROOT,
        env=sandbox.child_env(),
        timeout=60,
        check=False,
    )
    if op == "lock":  # the check at start: no PDF, and the step that failed is named
        assert (done.returncode, done.stderr) == (0, b""), done.stderr
        answer = json.loads(done.stdout)
        assert (answer["ok"], answer["code"]) == (False, "not_locked")
        assert _STEP[what] in answer["detail"]
    else:
        assert (done.returncode, done.stdout, done.stderr) == (4, b"", b"LockError")


@pytest.mark.parametrize("command", ["serve", "inspect", "extract", "render"])
def test_ac9_without_landlock_the_server_and_every_command_exit_78(
    stage: dict[str, str], tmp_path: Path, command: str
) -> None:
    out = tmp_path / "out"
    arguments = {
        "serve": [],
        "inspect": ["inspect", stage["path"]],
        "extract": ["extract", stage["path"], "--pages", "1", "--out", str(out)],
        "render": ["render", stage["path"], "--page", "1", "--out", str(out)],
    }[command]
    port = _free_port()
    done = subprocess.run(  # a server that started would run into the timeout
        _without("no Landlock", "-m", "services.ele_parse", *arguments),
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={
            **sandbox.child_env(),
            "ELE_PARSE_PORT": str(port),
            "ELE_PARSE_STAGE_ROOT": stage["stage"],
        },
        timeout=60,
        check=False,
    )
    assert done.returncode == EXIT_NOT_LOCKED == 78, done.stderr
    assert done.stdout == "" and not out.exists()
    (line,) = done.stderr.splitlines()
    assert "cannot be locked: the kernel offers no Landlock" in line
    assert f"ele-parse {SERVICE_VERSION}" in line
    assert f"landlock abi 0, machine {os.uname().machine}" in line


def test_ac9_the_server_says_it_is_locked_and_then_serves(tmp_path: Path) -> None:
    port = _free_port()
    log = tmp_path / "log"
    with log.open("wb") as sink:
        server = subprocess.Popen(
            [sys.executable, "-m", "services.ele_parse"],
            cwd=ROOT,
            env={
                **sandbox.child_env(),
                "ELE_PARSE_PORT": str(port),
                "ELE_PARSE_STAGE_ROOT": str(tmp_path),
            },
            stdout=subprocess.DEVNULL,
            stderr=sink,
        )
    try:
        deadline = time.monotonic() + 30
        while True:
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                connection.request("GET", "/health")
                body = json.loads(connection.getresponse().read())
                break
            except OSError:
                assert server.poll() is None and time.monotonic() < deadline, log.read_text()
                time.sleep(0.1)
            finally:
                connection.close()
        assert body["service_version"] == "2.3.0"
        assert f"ele-parse: children are locked (landlock abi {lockdown.landlock_abi()})" in (
            log.read_text()
        )
    finally:
        server.terminate()
        server.wait(timeout=10)


@pytest.mark.parametrize("what", sorted(set(_WITHOUT) - {"no Landlock"}))
def test_ac9_the_line_of_exit_78_names_the_step_that_failed(
    stage: dict[str, str], what: str
) -> None:
    done = subprocess.run(
        _without(what, "-m", "services.ele_parse", "inspect", stage["path"]),
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=sandbox.child_env(),
        timeout=60,
        check=False,
    )
    assert (done.returncode, done.stdout) == (EXIT_NOT_LOCKED, ""), done.stderr
    (line,) = done.stderr.splitlines()
    assert f"children cannot be locked: {_STEP[what]}" in line
    assert f"landlock abi {lockdown.landlock_abi()}, machine {os.uname().machine}" in line
    assert stage["path"] not in line


@pytest.mark.parametrize(
    ("program", "cause"),
    [
        ("import time; time.sleep(60)", "the check did not finish within 0.5 s"),
        ("import sys; sys.exit(3)", "ran out of memory or was killed"),
    ],
    ids=["timeout", "memory"],
)
def test_ac9_a_check_that_did_not_finish_is_not_called_a_host_that_cannot_lock(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    program: str,
    cause: str,
) -> None:
    quick = sandbox.OpLimits(memory_mb=1024, page_wall_s=0.5, answer_bytes=4096)
    monkeypatch.setattr(sandbox, "OP_LIMITS", {**sandbox.OP_LIMITS, "open": quick})
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", program))
    assert main(["inspect", "never-read.pdf"]) == EXIT_NOT_LOCKED
    said = capsys.readouterr()
    (line,) = said.err.splitlines()
    assert said.out == "" and "cannot be locked" not in line
    assert "could not check that children can be locked: " in line and cause in line


def test_ac9_the_stated_cause_stays_one_short_line(monkeypatch: pytest.MonkeyPatch) -> None:
    detail = "step\nforged line\x1b[31m\u2028" + "x" * 1000
    answer = json.dumps({"ok": False, "code": "not_locked", "detail": detail})
    program = f"import sys; sys.stdin.read(); sys.stdout.write({answer!r})"
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", program))
    with pytest.raises(sandbox.LockUnavailable) as raised:
        sandbox.require_lock()
    line = str(raised.value)
    assert line.startswith("step forged line [31m x")
    assert line.isprintable() and line.isascii() and len(line) < 300


@pytest.mark.parametrize("missing", ["_restrict_paths", "_install_filter"])
def test_ac9_a_lock_that_refuses_nothing_does_not_pass_the_check_at_start(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    program = (
        "import sys; from services.ele_parse import child, lockdown\n"
        f"lockdown.{missing} = lambda *args, **kwargs: None\n"
        "sys.exit(child.main())\n"
    )
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", program))
    probe = {"_restrict_paths": "reading /proc/self/status", "_install_filter": "signalling"}
    with pytest.raises(sandbox.LockUnavailable, match=probe[missing]):
        sandbox.require_lock()


@pytest.mark.parametrize(
    "answer",
    ["", "junk", "[]", '{"ok": true}', '{"ok": true, "result": {"landlock_abi": 0}}'],
)
def test_ac9_only_a_proof_passes_the_check_at_start(
    monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    program = f"import sys; sys.stdin.read(); sys.stdout.write({answer!r})"
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", program))
    with pytest.raises(sandbox.LockUnavailable):
        sandbox.require_lock()


def test_ac9_a_child_that_cannot_start_fails_the_check_at_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def popen(*_args: Any, **_kwargs: Any) -> Any:
        raise BlockingIOError(11, "Resource temporarily unavailable")

    monkeypatch.setattr(sandbox.subprocess, "Popen", popen)
    with pytest.raises(sandbox.LockUnchecked, match="no child process could be started"):
        sandbox.require_lock()


# -------------------------------------------------- AC-B3-10: how a locked child's end is read
def _ending(
    body: str, *, timeout_s: float = 30, cpu_seconds: int = 30, unlocked: bool = False
) -> sandbox.Outcome:
    program = (
        _PRELUDE
        + f"def handle(request):\n{body}\n    return {{'ok': True, 'result': {{}}}}\n"
        + "child.handle = handle\n"
        + (_UNLOCKED if unlocked else "")
        + f"sys.exit(child.main(['--memory-mb', '512', '--cpu-seconds', '{cpu_seconds}']))\n"
    )
    return sandbox.run(
        {},
        timeout_s=timeout_s,
        limits=sandbox.Limits(512, cpu_seconds),
        answer_bytes=1024,
        argv=[sys.executable, "-c", program],
    ).outcome


@pytest.mark.parametrize(
    ("body", "kwargs", "outcome"),
    [
        ("    os.abort()", {}, sandbox.Outcome.CRASHED),
        ("    ctypes.string_at(0)", {}, sandbox.Outcome.CRASHED),
        ("    while True:\n        pass", {"cpu_seconds": 1}, sandbox.Outcome.TIMEOUT),
        ("    time.sleep(60)", {"timeout_s": 2}, sandbox.Outcome.TIMEOUT),
        ("    bytearray(1 << 30)", {}, sandbox.Outcome.MEMORY),
    ],
    ids=["abort", "segv", "cpu", "wall", "memory"],
)
def test_ac10_the_ends_of_a_locked_child(
    body: str, kwargs: dict[str, Any], outcome: sandbox.Outcome
) -> None:
    assert _ending(body, **kwargs) is outcome


@pytest.mark.skipif(not _X86, reason="int 0x80 is x86_64's other entry")
def test_ac10_a_call_through_another_architecture_kills_the_child() -> None:
    # push rbx; mov eax, 20 (getpid of i386); int 0x80; pop rbx; ret
    body = """    page = mmap.mmap(-1, 4096, prot=7)
    page.write(bytes([0x53, 0xB8, 20, 0, 0, 0, 0xCD, 0x80, 0x5B, 0xC3]))
    address = ctypes.addressof(ctypes.c_char.from_buffer(page))
    assert ctypes.CFUNCTYPE(ctypes.c_int)(address)() > 0"""
    control = _ending(body, unlocked=True)
    if control is sandbox.Outcome.CRASHED:
        sandbox.require_lock()  # the skip never stands in for a lock that does not work
        pytest.skip(
            "int 0x80 faults without the lock too (a kernel without IA32 emulation): "
            "there is no other entry to close"
        )
    assert control is sandbox.Outcome.OK
    assert _ending(body) is sandbox.Outcome.CRASHED


# ---------------------------------------------- AC-B3-11: the filter of both architectures
_AUDIT: Final = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}
_KILL: Final = 0x80000000
_REFUSE: Final = 0x00050000 | _ENOSYS
_ALLOW: Final = 0x7FFF0000
_PID: Final = 4321
# the design's table (3.2), written out again: (x86_64, aarch64); -1: not on that architecture
_TABLE: Final = """
read 0 63, write 1 64, readv 19 65, writev 20 66, pread64 17 67, lseek 8 62, close 3 57,
dup 32 23, fstat 5 80, stat 4 -1, lstat 6 -1, newfstatat 262 79, statx 332 291,
readlink 89 -1, readlinkat 267 78, getdents64 217 61, getcwd 79 17, access 21 -1,
faccessat 269 48, faccessat2 439 439, mmap 9 222, munmap 11 215, mprotect 10 226,
mremap 25 216, madvise 28 233, brk 12 214, futex 202 98, sched_yield 24 124,
sched_getaffinity 204 123, getcpu 309 168, membarrier 324 283, rseq 334 293,
set_robust_list 273 99, set_tid_address 218 96, clock_gettime 228 113, clock_getres 229 114,
clock_nanosleep 230 115, nanosleep 35 101, gettimeofday 96 169, getrandom 318 278,
getpid 39 172, gettid 186 178, getuid 102 174, geteuid 107 175, getgid 104 176,
getegid 108 177, uname 63 160, sysinfo 99 179, getrusage 98 165, rt_sigaction 13 134,
rt_sigprocmask 14 135, rt_sigreturn 15 139, sigaltstack 131 132, restart_syscall 219 128,
exit 60 93, exit_group 231 94
"""
_NUMBERS: Final = {
    name: {"x86_64": int(x86), "aarch64": int(arm)}
    for name, x86, arm in (entry.split() for entry in _TABLE.split(","))
}
_OPENAT: Final = {"x86_64": 257, "aarch64": 56}
_FCNTL: Final = {"x86_64": 72, "aarch64": 25}
_PRLIMIT: Final = {"x86_64": 302, "aarch64": 261}
_TGKILL: Final = {"x86_64": 234, "aarch64": 131}
_CLONE: Final = {"x86_64": 56, "aarch64": 220}


def _verdict(program: bytes, arch: int, number: int, *args: int) -> int:
    """A classic BPF interpreter over ``struct seccomp_data``."""
    data = struct.pack("<II7Q", number, arch, 0, *args, *([0] * (6 - len(args))))
    code = [struct.unpack_from("=HBBI", program, i) for i in range(0, len(program), 8)]
    accumulator = position = 0
    while True:
        op, jt, jf, k = code[position]
        position += 1
        if op == 0x20:
            accumulator = struct.unpack_from("<I", data, k)[0]
        elif op == 0x15:
            position += jt if accumulator == k else jf
        elif op == 0x45:
            position += jt if accumulator & k else jf
        else:
            assert op == 0x06, op
            return int(k)


@pytest.mark.parametrize("threads", [False, True])
@pytest.mark.parametrize("machine", sorted(_AUDIT))
def test_ac11_exactly_the_table_is_allowed_without_a_condition(machine: str, threads: bool) -> None:
    program = lockdown.build_filter(machine, _PID, threads=threads)
    assert len(program) % 8 == 0 and len(program) // 8 <= 4096
    expected = {numbers[machine] for numbers in _NUMBERS.values() if numbers[machine] >= 0}
    assert len(_NUMBERS) == 56
    hostile = [0xFFFFFFFF] * 6  # fails every condition
    verdicts = {n: _verdict(program, _AUDIT[machine], n, *hostile) for n in range(1024)}
    assert {n for n, verdict in verdicts.items() if verdict == _ALLOW} == expected
    assert {verdicts[n] for n in set(verdicts) - expected} == {_REFUSE}


@pytest.mark.parametrize("threads", [False, True])
@pytest.mark.parametrize("machine", sorted(_AUDIT))
def test_ac11_the_conditions(machine: str, threads: bool) -> None:
    program = lockdown.build_filter(machine, _PID, threads=threads)

    def verdict(numbers: dict[str, int], *args: int) -> int:
        return _verdict(program, _AUDIT[machine], numbers[machine], *args)

    for flags in (os.O_RDONLY, os.O_CLOEXEC, os.O_PATH | os.O_NOFOLLOW, os.O_APPEND, 1 << 32):
        assert verdict(_OPENAT, 0, 0, flags) == _ALLOW, flags
    for flags in (os.O_WRONLY, os.O_RDWR, os.O_CREAT, os.O_TRUNC, os.O_CLOEXEC | os.O_TRUNC):
        assert verdict(_OPENAT, 0, 0, flags) == _REFUSE, flags
    for command in (0, 1, 2, 3, 1030):
        assert verdict(_FCNTL, 0, command) == _ALLOW, command
    for command in (4, 5, 8, 10, 15, 1024, 1026):
        assert verdict(_FCNTL, 0, command) == _REFUSE, command
    assert verdict(_PRLIMIT, 0) == _ALLOW and verdict(_PRLIMIT, 1) == _REFUSE
    assert verdict(_TGKILL, _PID) == _ALLOW and verdict(_TGKILL, _PID + 1) == _REFUSE
    assert verdict(_CLONE, 0x3D0F00) == (_ALLOW if threads else _REFUSE)
    for flags in (0, 17, 0x4111, 0x10000, 0x3D0F00 | 0x10000000, 0x3D0F00 | 0x2000):
        assert verdict(_CLONE, flags) == _REFUSE, flags


@pytest.mark.parametrize("machine", sorted(_AUDIT))
def test_ac11_another_architecture_is_killed_and_unknown_numbers_are_enosys(machine: str) -> None:
    program = lockdown.build_filter(machine, _PID, threads=False)
    others = {0x40000003, 0x40000028, *_AUDIT.values()} - {_AUDIT[machine]}
    for arch in others:  # i386, arm and the other 64-bit one
        assert _verdict(program, arch, _NUMBERS["read"][machine]) == _KILL
    x32 = 0x40000000 | _NUMBERS["getpid"][machine]
    for number in (x32, 435, 5000, 0xFFFFFFFF):
        assert _verdict(program, _AUDIT[machine], number) == _REFUSE, number


def test_ac11_an_unknown_machine_is_a_lock_error() -> None:
    with pytest.raises(lockdown.LockError):
        lockdown.build_filter("riscv64", _PID, threads=False)


# ----------------------------------------- AC-B3-12: a failed rule is not a verdict on the file
_RULE_FAILS: Final = """
import errno, os, sys
from services.ele_parse import child, lockdown

TARGET = {target!r}
real_open, real_add = os.open, lockdown._add_rule


def add(ruleset, descriptor, rights):
    if os.readlink(f"/proc/self/fd/{{descriptor}}") == TARGET:
        raise lockdown.LockError(errno.EINVAL, "add_rule")
    real_add(ruleset, descriptor, rights)


def opened(path, *args, **kwargs):
    if str(path) == TARGET:
        raise OSError(errno.EMFILE, "Too many open files")
    return real_open(path, *args, **kwargs)


{patch}
sys.exit(child.main())
"""


@pytest.mark.parametrize("patch", ["lockdown._add_rule = add", "os.open = opened"])
def test_ac12_a_rule_that_fails_for_the_requests_file_is_a_500_never_corrupt(
    stage: dict[str, str], monkeypatch: pytest.MonkeyPatch, patch: str
) -> None:
    program = _RULE_FAILS.format(target=stage["path"], patch=patch)
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", program))
    limits = sandbox.Limits(1024, 30)
    with pytest.raises(contract.ContractError) as raised:
        sandbox.run_child({"op": "summary", "path": stage["path"]}, timeout_s=30, limits=limits)
    assert (raised.value.status, raised.value.code) == (500, "parse_error")
    with pytest.raises(contract.ContractError) as whole:
        page_runner.extract(Path(stage["path"]), [1])
    assert (whole.value.status, whole.value.code) == (500, "parse_error")


@pytest.mark.parametrize("what", ["deleted", "a directory", "a link"])
def test_ac12_a_file_that_cannot_be_opened_keeps_its_verdict(
    stage: dict[str, str], what: str
) -> None:
    path = {
        "deleted": stage["stage"] + "/ws1/gone.pdf",
        "a directory": stage["stage"] + "/ws1",
        "a link": stage["stage"] + "/ws1/link.pdf",
    }[what]
    with pytest.raises(contract.ContractError) as raised:
        sandbox.run_child(
            {"op": "summary", "path": path}, timeout_s=30, limits=sandbox.Limits(1024, 30)
        )
    assert (raised.value.status, raised.value.code) == (422, "corrupt")


# --------------------------------------------------------- AC-C-1: threads, then the seal (S-30)
# The engine's place in ``child.main`` (after the lock, before the seal) starts a thread that
# waits; the operation, which runs after the seal, has that OLD thread do the probing.
_OLD_THREAD: Final = """
asked, answers = threading.Event(), []
wanted = {}


def work():
    asked.wait()
    try:
        answers.append(probes(wanted))
    except BaseException as exc:
        answers.append({"the probes": repr(exc)})


worker = threading.Thread(target=work, daemon=True)
child._load_engine = lambda request: worker.start()


def handle(request):
    wanted.update(request)
    asked.set()
    worker.join()
    return {"ok": True, "result": answers[0]}
"""


def _old_thread(probes: str, request: dict[str, Any], *, before: str = "") -> dict[str, Any]:
    """What ``probes(request)`` found in a thread started before the seal, run after it."""
    program = (
        _PRELUDE
        + probes
        + _OLD_THREAD
        + before
        + "child.handle = handle\n"
        + f"sys.exit(child.main({[*_LIMITS, '--threads']!r}))\n"
    )
    done = _python(program, request)
    assert done.returncode == 0, done.stderr.decode()
    result: dict[str, Any] = json.loads(done.stdout)["result"]
    return result


def test_ac_c1_an_old_thread_is_refused_everything_of_ac_b3_1_to_5(
    stage: dict[str, str], victim: subprocess.Popen[bytes]
) -> None:
    before = _limits_of(victim.pid), _snapshot(stage)
    found = _old_thread(_NEIGHBOURS, {"victim": victim.pid, "parent": os.getpid()})
    assert found.pop("write to the pipe") == "OK"
    assert {name for name in found if found[name] == "EACCES"} == _BY_LANDLOCK
    assert {name for name in found if found[name] != "ENOSYS"} == _BY_LANDLOCK, found
    files = _old_thread(_FILES, {**stage, "victim": victim.pid})
    assert {name for name, outcome in files.items() if outcome == "OK"} == _ALLOWED_FILES
    assert set(files.values()) == {"OK", "EACCES"}, files
    for probes, request in ((_PROCESSES, {}), (_KERNEL, {}), (_WRITES, stage)):
        refused = _old_thread(probes, request)
        assert len(refused) >= 8 and set(refused.values()) == {"ENOSYS"}, refused
    time.sleep(0.2)
    assert victim.poll() is None and (_limits_of(victim.pid), _snapshot(stage)) == before


_SEALED: Final = """
def probes(request):
    def new_thread():
        threading.Thread(target=int).start()

    actions = {
        "a thread": new_thread,
        "clone3": lambda: spawn(435, ctypes.create_string_buffer(88), 88),
        "seccomp": lambda: raw(nr(317, 277), 1, 1, 0),
    }
    if request.get("raw_clone"):  # sealed only: a raw thread on this one's stack would crash
        actions["clone"] = lambda: spawn(nr(56, 220), 0x3D0F00, 0, 0, 0, 0)
    return outcomes(actions)
"""


def test_ac_c1_after_the_seal_no_thread_starts_and_no_filter_is_added() -> None:
    refused = {"a thread": "RuntimeError", "clone": "ENOSYS", "clone3": "ENOSYS"}
    refused["seccomp"] = "ENOSYS"
    assert _old_thread(_SEALED, {"raw_clone": True}) == refused
    assert _probe(_SEALED, {"raw_clone": True}, threads=True) == refused  # the thread that sealed


def test_ac_c1_control_without_the_seal_a_thread_still_starts() -> None:
    found = _old_thread(_SEALED, {}, before="lockdown.seal = lambda: None\n")
    assert found["a thread"] == "OK"
    assert found["seccomp"] == "EFAULT"  # allowed: the kernel read the null program


def test_ac_c1_before_the_seal_only_the_exact_seccomp_call_is_allowed() -> None:
    probes = """
def probes(request):
    seccomp = nr(317, 277)
    return outcomes({
        "the seal's": lambda: raw(seccomp, 1, 1, 0),
        "one thread only": lambda: raw(seccomp, 1, 0, 0),
        "strict mode": lambda: raw(seccomp, 0, 1, 0),
        "more flags": lambda: raw(seccomp, 1, 3, 0),
    })
"""
    found = _probe(probes, {}, threads=True, before="lockdown.seal = lambda: None\n")
    assert found.pop("the seal's") == "EFAULT"
    assert set(found.values()) == {"ENOSYS"}, found
    without = _probe(probes, {})
    assert set(without.values()) == {"ENOSYS"}, without


def test_ac_c1_two_threads_work_after_the_seal() -> None:
    program = (
        _PRELUDE
        + """
import hashlib
from concurrent.futures import ThreadPoolExecutor

pool = ThreadPoolExecutor(2)
ready = threading.Barrier(3)


def start(request):
    for _ in range(2):
        pool.submit(ready.wait)
    ready.wait()


def digest(value):
    return hashlib.sha256(bytes([value]) * (1 << 20)).hexdigest()


def handle(request):
    found = list(pool.map(digest, range(32)))
    assert found == [digest(value) for value in range(32)]
    return {"ok": True, "result": {"threads": threading.active_count(), "done": len(found)}}


child._load_engine, child.handle = start, handle
"""
        + f"sys.exit(child.main({[*_LIMITS, '--threads']!r}))\n"
    )
    done = _python(program, {})
    assert (done.returncode, done.stderr) == (0, b""), done.stderr.decode()
    assert json.loads(done.stdout)["result"] == {"threads": 3, "done": 32}


# a thread that has a filter of its own cannot take the second one: TSYNC answers with its id
_OWN_FILTER: Final = """
import ctypes, os, struct, sys, threading
from services.ele_parse import lockdown

libc = ctypes.CDLL(None, use_errno=True)
allow = struct.pack("=HBBI", 0x06, 0, 0, 0x7FFF0000)
installed, leave = threading.Event(), threading.Event()


def own_filter():
    assert libc.prctl(38, 1, 0, 0, 0) == 0  # of this thread
    lockdown._set_filter(os.uname().machine, allow, 0)
    installed.set()
    leave.wait()


assert libc.prctl(38, 1, 0, 0, 0) == 0
if sys.argv[1] == "diverged":
    threading.Thread(target=own_filter, daemon=True).start()
    assert installed.wait(10)
try:
    lockdown.seal()
except lockdown.LockError as exc:
    print(lockdown.describe(exc))
else:
    print("sealed")
try:
    spare = threading.Thread(target=int)
    spare.start()
    print("thread ran")
except RuntimeError:
    print("thread refused")
leave.set()
"""


def test_ac_c1_a_positive_answer_of_tsync_is_a_lock_error() -> None:
    diverged = _python(_OWN_FILTER, {}, args=["diverged"])
    assert diverged.returncode == 0, diverged.stderr.decode()
    refusal, after = diverged.stdout.decode().splitlines()
    assert "did not take the second seccomp filter (ESRCH)" in refusal
    assert after == "thread ran"  # and no thread took it
    control = _python(_OWN_FILTER, {}, args=["alone"])
    assert control.stdout.decode().splitlines() == ["sealed", "thread refused"], control.stderr


@pytest.mark.parametrize("answer", [1, 4321])
def test_ac_c1_seal_accepts_exactly_zero(monkeypatch: pytest.MonkeyPatch, answer: int) -> None:
    monkeypatch.setattr(lockdown, "_set_filter", lambda *_args: answer)
    with pytest.raises(lockdown.LockError, match=f"thread {answer} did not take"):
        lockdown.seal()


@pytest.mark.parametrize("threads", [False, True], ids=["no_threads", "threads"])
def test_ac_c1_lock_refuses_a_process_with_a_second_thread(
    stage: dict[str, str], threads: bool
) -> None:
    program = (
        "import sys, threading; from services.ele_parse import child\n"
        "done = threading.Event()\n"
        "threading.Thread(target=done.wait, daemon=True).start()\n"
        "code = child.main(sys.argv[1:])\n"
        "done.set()\n"
        "sys.exit(code)\n"
    )
    args = [*_LIMITS, "--threads"] if threads else list(_LIMITS)
    if not threads:  # RLIMIT_NPROC = 0 would not stop a thread that already runs
        assert "--threads" not in args
    request = {"op": "lock"}
    done = _python(program, request, args=args)
    assert (done.returncode, done.stderr) == (0, b""), done.stderr
    answer = json.loads(done.stdout)
    assert (answer["ok"], answer["code"]) == (False, "not_locked")
    assert answer["detail"] == "the process has 2 threads, not one (EBUSY)"
    ordinary = _python(program, {"op": "open", "path": stage["path"]}, args=args)
    assert (ordinary.returncode, ordinary.stdout, ordinary.stderr) == (4, b"", b"LockError")


def test_ac_c1_the_check_at_start_locks_without_and_with_threads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    argvs: list[list[str]] = []
    real = subprocess.Popen

    def popen(args: list[str], **kwargs: Any) -> Any:
        argvs.append(args)
        return real(args, **kwargs)

    monkeypatch.setattr(sandbox.subprocess, "Popen", popen)
    assert sandbox.require_lock() == lockdown.landlock_abi()
    assert ["--threads" in argv for argv in argvs] == [False, True]


@pytest.mark.parametrize(
    ("patch", "cause"),
    [
        ("lockdown.seal = lambda: None", "starting a thread after the seal was not refused"),
        (
            "lockdown.build_seal = lambda machine: struct.pack('=HBBI', 6, 0, 0, 0x7FFF0000)",
            "starting a thread after the seal was not refused",
        ),
        ("lockdown._set_filter = no_tsync", "thread 7 did not take the second seccomp filter"),
        (
            "real = lockdown.build_filter\n"
            "lockdown.build_filter = lambda m, p, *, threads: real(m, p, threads=False)",
            "no thread could be started with threads=True",
        ),
    ],
    ids=["no_seal", "a_seal_that_allows_all", "tsync_fails", "a_filter_without_threads"],
)
def test_ac_c1_a_seal_that_does_not_hold_fails_the_check_at_start(
    monkeypatch: pytest.MonkeyPatch, patch: str, cause: str
) -> None:
    program = (
        "import struct, sys; from services.ele_parse import child, lockdown\n"
        "real_set = lockdown._set_filter\n"
        "def no_tsync(machine, program, flags):\n"
        "    return 7 if flags else real_set(machine, program, flags)\n"
        f"{patch}\n"
        "sys.exit(child.main())\n"
    )
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", program))
    with pytest.raises(sandbox.LockUnavailable, match=cause):
        sandbox.require_lock()


# ----------------------------------------------- AC-C-2: without threads, byte for byte as 2.2.0
# sha256 of ``build_filter(machine, 4321, threads=False)``, taken from the code of 2.2.0 (2ae67ad)
_FILTER_2_2_0: Final = {
    "x86_64": (1160, "31625559e0e132b14b22464e0c6f07841b91fc794e5f9a42d67f0753f6503823"),
    "aarch64": (1096, "4195a2911a5bc03f7de0b0406ab13c3121c3ee016d7d22e8c2fc1f6eeaa3ae41"),
}
_ENGINE_PATHS: Final = (Path("/proc/cpuinfo"), Path("/sys/devices/system/cpu"))


@pytest.mark.parametrize("machine", sorted(_AUDIT))
def test_ac_c2_the_filter_without_threads_is_that_of_2_2_0(machine: str) -> None:
    program = lockdown.build_filter(machine, _PID, threads=False)
    assert (len(program), hashlib.sha256(program).hexdigest()) == _FILTER_2_2_0[machine]


def test_ac_c2_the_paths_without_models_are_those_of_2_2_0(tmp_path: Path) -> None:
    before = (
        Path("/usr"),
        Path(sys.prefix),
        Path(sys.base_prefix),
        ROOT / "services",
        Path("/etc/ld.so.cache"),
    )
    assert lockdown.readable_paths() == tuple(dict.fromkeys(before))
    with_models = lockdown.readable_paths(models_dir=tmp_path)
    assert with_models == (*lockdown.readable_paths(), tmp_path, *_ENGINE_PATHS)


@pytest.mark.parametrize("threads", [False, True], ids=["no_threads", "threads"])
@pytest.mark.parametrize("machine", sorted(_AUDIT))
def test_ac_c2_both_filters_of_both_architectures(machine: str, threads: bool) -> None:
    arch = _AUDIT[machine]
    seccomp = {"x86_64": 317, "aarch64": 277}[machine]
    first = lockdown.build_filter(machine, _PID, threads=threads)
    expected = _ALLOW if threads else _REFUSE
    assert _verdict(first, arch, seccomp, 1, 1) == expected
    for args in ((0, 1), (1, 0), (2, 1), (1, 3)):
        assert _verdict(first, arch, seccomp, *args) == _REFUSE, args
    assert _verdict(first, arch, seccomp, 1 | (1 << 32), 1) == expected  # unsigned int in C
    seal = lockdown.build_seal(machine)
    refused = {_CLONE[machine], 435, seccomp}
    verdicts = {n: _verdict(seal, arch, n, 1, 1) for n in range(1024)}
    assert {n for n, verdict in verdicts.items() if verdict != _ALLOW} == refused
    assert {verdicts[n] for n in refused} == {_REFUSE}
    for other in {0x40000003, 0x40000028, *_AUDIT.values()} - {arch}:
        assert _verdict(seal, other, 0) == _KILL


def test_ac_c2_the_seal_of_an_unknown_machine_is_a_lock_error() -> None:
    with pytest.raises(lockdown.LockError):
        lockdown.build_seal("riscv64")


def test_ac_c2_the_models_are_readable_only_when_named(tmp_path: Path) -> None:
    models = tmp_path / "models"
    models.mkdir()
    (models / "models.json").write_bytes(b"{}  ")
    probes = """
def probes(request):
    return outcomes({
        "a model": lambda: read(request["models"] + "/models.json"),
        "list the models": lambda: os.listdir(request["models"]),
        "cpuinfo": lambda: read("/proc/cpuinfo"),
        "the processors": lambda: os.listdir("/sys/devices/system/cpu"),
        "write a model": lambda: use(os.O_WRONLY, request["models"] + "/models.json"),
        "drm": lambda: os.listdir("/sys/class"),
    })
"""
    request = {"models": str(models)}
    named = (
        "real_lock = lockdown.lock\n"
        "lockdown.lock = lambda path, *, threads: real_lock(\n"
        f"    path, threads=threads, models_dir=__import__('pathlib').Path({str(models)!r})\n"
        ")\n"
    )
    found = _probe(probes, request, threads=True, before=named)
    assert found.pop("write a model") == "ENOSYS" and found.pop("drm") == "EACCES"
    assert set(found.values()) == {"OK"}, found
    unnamed = _probe(probes, request, threads=True)
    assert unnamed.pop("write a model") == "ENOSYS"
    assert set(unnamed.values()) == {"EACCES"}, unnamed


# ---------------------------------- the order in ``child.main``, as far as it goes with no engine
@pytest.mark.parametrize("threads", [False, True], ids=["no_threads", "threads"])
def test_the_lock_then_the_threads_then_the_seal_then_pymupdf(
    stage: dict[str, str], threads: bool
) -> None:
    program = (
        "import sys; from services.ele_parse import child, lockdown\n"
        "order = []\n"
        "real_lock, real_seal, real_handle = lockdown.lock, lockdown.seal, child.handle\n"
        "def seen(step):\n"
        "    order.append(f\"{step} pymupdf={'pymupdf' in sys.modules}\")\n"
        "def lock(path, *, threads):\n"
        "    seen('lock')\n"
        "    real_lock(path, threads=threads)\n"
        "def seal():\n"
        "    seen('seal')\n"
        "    real_seal()\n"
        "def handle(request):\n"
        "    seen('handle')\n"
        "    assert real_handle(request)['ok']\n"
        "    return {'ok': True, 'result': {'order': order}}\n"
        "lockdown.lock, lockdown.seal, child.handle = lock, seal, handle\n"
        "child._load_engine = lambda request: seen('engine')\n"
        "sys.exit(child.main(sys.argv[1:]))\n"
    )
    args = [*_LIMITS, "--threads"] if threads else list(_LIMITS)
    done = _python(program, {"op": "open", "path": stage["path"]}, args=args)
    assert done.returncode == 0, done.stderr.decode()
    steps = ["lock", "engine", "seal", "handle"] if threads else ["lock", "handle"]
    assert json.loads(done.stdout)["result"]["order"] == [f"{s} pymupdf=False" for s in steps]
