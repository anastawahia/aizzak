"""Run one request in a fresh, resource-limited child process (LLD 3.3.10).

Every request gets its own ``python -m services.ele_parse.child``, which calls ``apply_limits``
as the FIRST thing it does -- before it imports PyMuPDF or opens the file: ``RLIMIT_AS``
(memory), ``RLIMIT_CPU``, ``RLIMIT_FSIZE = 0`` (no file writes) and ``RLIMIT_NOFILE``. The limits
travel as arguments of the child. (``subprocess``'s ``preexec_fn`` would set them one step
earlier, between ``fork`` and ``exec``, but Python documents it as unsafe in a threaded parent
-- this server is threaded -- so the child sets its own, which costs nothing the file could
exploit: the PDF is not touched until they are in force.) The parent waits with a timeout and
kills the whole process group when it runs out.

``run`` says how the child ended (``Outcome``); it never raises for what the child did. The
schema-1 operations and ``render`` turn an outcome into the contract's status (``run_child``,
``run_child_frame``): a rejection from the child is ``422`` with its code; the parent's deadline
or the CPU limit (SIGXCPU) ``504``; running out of memory (``MemoryError``, exit code 3, a SIGKILL
the parent did not send) or any other signal ``507``; anything else ``500 parse_error``. The
``extract`` operation turns it into a verdict on one page instead (``page_runner.py``).
``BoundedSemaphore`` in ``app.py`` bounds how many requests run a child at once.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import math
import os
import resource
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from services.ele_parse import contract, frames

_MIB: Final = 1024 * 1024
ROOT: Final = Path(__file__).resolve().parents[2]  # the directory that holds ``services``
DEFAULT_ARGV: Final = (sys.executable, "-m", "services.ele_parse.child")
_NOFILE: Final = 64
_REJECTIONS: Final = frozenset({contract.NOT_PDF, contract.CORRUPT, contract.ENCRYPTED})
_EXIT_MEMORY: Final = 3
_REJECTION_TEXT: Final = {
    contract.NOT_PDF: "the file is not a PDF",
    contract.CORRUPT: "the PDF is damaged and cannot be read",
    contract.ENCRYPTED: "the PDF is encrypted",
    contract.BAD_RANGE: "the page range is outside the document",
}
_READ_CHUNK: Final = 64 * 1024
_JOIN_S: Final = 5.0
_CANCEL_POLL_S: Final = 0.25  # how often a running child's caller is asked whether it still waits
_PR_SET_DUMPABLE: Final = 4
_MAX_REFUSAL_BYTES: Final = 4 * 1024  # a refusal is a short JSON object, never a result
# one page's frame: its page JSON and its bundle, each at its bound, and the header around them
PAGE_ANSWER_BYTES: Final = (
    len(frames.MAGIC)
    + 4
    + frames.MAX_HEADER_BYTES
    + frames.MAX_PAGE_JSON_BYTES_V2
    + frames.MAX_PRIMITIVES_BYTES
)


class Outcome(StrEnum):
    """How a child ended."""

    OK = "ok"  # exit 0: ``stdout`` is its answer, not yet checked
    REFUSED = "refused"  # the file or the page range was refused (``code``)
    TIMEOUT = "timeout"  # the parent's deadline, or the CPU limit (SIGXCPU)
    MEMORY = "memory"  # exit 3, or a SIGKILL the parent did not send (the container's OOM)
    CRASHED = "crashed"  # any other signal
    FAILED = "failed"  # another exit code, an answer past its bound, a broken refusal


@dataclass(frozen=True, slots=True)
class ChildResult:
    outcome: Outcome
    stdout: bytes = b""  # only when OK
    code: str | None = None  # only when REFUSED: not_pdf | corrupt | encrypted | bad_range
    elapsed_s: float = 0.0


class Cancelled(Exception):
    """The client left while the child was working; the child is already killed."""


@dataclass(frozen=True, slots=True)
class Limits:
    memory_mb: int
    cpu_seconds: int
    nofile: int = _NOFILE


@dataclass(frozen=True, slots=True)
class OpLimits:
    """What one operation of the service may cost (LLD 3.1.6). ``page_wall_s`` is multiplied by the
    pages (or levels) asked for and capped by ``range_cap_s``; ``answer_bytes`` is what the
    parent reads from the child before it kills it."""

    memory_mb: int  # RLIMIT_AS
    page_wall_s: float
    nofile: int = _NOFILE  # RLIMIT_NOFILE
    answer_bytes: int = contract.MAX_ANSWER_BYTES
    range_cap_s: float = 300.0

    def timeout_for(self, units: int) -> float:
        return min(self.page_wall_s * units, self.range_cap_s)

    def limits_for(self, timeout_s: float) -> Limits:
        return Limits(self.memory_mb, cpu_seconds_for(timeout_s), self.nofile)


# summary and pages keep today's numbers (``app.Config`` can still override them from the
# environment); extract and render are the schema-2 operations. ``extract`` costs one child per
# PAGE (``page_runner.py``), after one ``open`` child per request; its wall is the page's, to which
# the parent adds the time the file took to open. ``scan`` and ``extract`` with recognition arrive
# with the recogniser.
OP_LIMITS: Final[Mapping[str, OpLimits]] = MappingProxyType(
    {
        "summary": OpLimits(memory_mb=1024, page_wall_s=10.0),
        "pages": OpLimits(memory_mb=1024, page_wall_s=10.0),
        "open": OpLimits(memory_mb=1024, page_wall_s=10.0),
        "extract": OpLimits(memory_mb=1280, page_wall_s=25.0, answer_bytes=PAGE_ANSWER_BYTES),
        "render": OpLimits(
            memory_mb=1024,
            page_wall_s=30.0,
            answer_bytes=frames.MAX_RENDER_ANSWER,
            range_cap_s=60.0,
        ),
    }
)
# one thread per numeric library: the container's CPU cap is the budget, not the host's cores
THREAD_ENV: Final = {
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
}


def apply_limits(limits: Limits) -> None:
    """Called by the child before it touches any PDF; the limits cannot be raised again by an
    unprivileged process (the hard limit is lowered with the soft one). The CPU hard limit is one
    second above the soft one: at the soft limit the kernel sends SIGXCPU (a timeout), at the hard
    one SIGKILL, which would read as out of memory. The child cannot dump core, neither to a file
    nor to the pipe program ``core_pattern`` may name (``PR_SET_DUMPABLE``)."""
    libc = ctypes.CDLL(None, use_errno=True)  # before the address-space limit holds
    if libc.prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_DUMPABLE) failed")
    memory = limits.memory_mb * _MIB
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_seconds, limits.cpu_seconds + 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (limits.nofile, limits.nofile))


def child_argv(limits: Limits) -> list[str]:
    """The command line of the real child, limits included."""
    return [
        *DEFAULT_ARGV,
        "--memory-mb",
        str(limits.memory_mb),
        "--cpu-seconds",
        str(limits.cpu_seconds),
        "--nofile",
        str(limits.nofile),
    ]


def run(
    request: Mapping[str, Any],
    *,
    timeout_s: float,
    limits: Limits,
    answer_bytes: int,
    argv: Sequence[str] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> ChildResult:
    """Run one child and say how it ended. ``argv`` replaces the real child (tests use a stub that
    applies the limits itself). ``cancelled`` is asked every ``_CANCEL_POLL_S`` while the child
    works; when it says yes the child is killed and ``Cancelled`` raised."""
    started = time.monotonic()
    process = subprocess.Popen(
        list(child_argv(limits) if argv is None else argv),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=ROOT,
        env=child_env(),
        start_new_session=True,
        close_fds=True,
    )
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    # Both pipes are read with a ceiling: a hostile child cannot fill this server's memory with
    # an answer (or a diagnostic) of any size; past the ceiling it is killed.
    out = _BoundedReader(process, process.stdout, answer_bytes)
    err = _BoundedReader(process, process.stderr, contract.MAX_STDERR_BYTES)
    out.start()
    err.start()
    try:
        with contextlib.suppress(OSError):  # a child that is already gone cannot be written to
            process.stdin.write(json.dumps(request).encode())
            process.stdin.close()
        timed_out = not _wait(process, out, started + timeout_s, cancelled)
        if timed_out:
            _kill(process)
        out.join(_JOIN_S)
        err.join(_JOIN_S)
    except BaseException:
        _kill(process)
        out.join(_JOIN_S)
        err.join(_JOIN_S)
        raise
    finally:
        # the readers use the descriptors directly: nobody else closes the child's pipes
        for pipe in (process.stdin, process.stdout, process.stderr):
            with contextlib.suppress(OSError, ValueError):
                pipe.close()
    elapsed = time.monotonic() - started
    if timed_out:
        return ChildResult(Outcome.TIMEOUT, elapsed_s=elapsed)
    if out.overflowed or err.overflowed:
        return ChildResult(Outcome.FAILED, elapsed_s=elapsed)
    return _classify(process.returncode, out.data(), elapsed)


def _wait(
    process: subprocess.Popen[bytes],
    out: _BoundedReader,
    deadline: float,
    cancelled: Callable[[], bool] | None,
) -> bool:
    """Wait for the child until ``deadline``; False when it ran out. The wait is on the end of the
    answer pipe (the reader thread), which wakes the moment the child exits; ``Popen.wait`` with a
    timeout would poll in steps of up to 50 ms."""
    while out.is_alive():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        out.join(remaining if cancelled is None else min(remaining, _CANCEL_POLL_S))
        if cancelled is not None and out.is_alive() and cancelled():
            raise Cancelled
    while True:  # the pipe is closed; the process is exiting (or closed it and lives on)
        remaining = max(0.0, deadline - time.monotonic())
        try:
            process.wait(remaining if cancelled is None else min(remaining, _CANCEL_POLL_S))
            return True
        except subprocess.TimeoutExpired:
            if time.monotonic() >= deadline:
                return False
            if cancelled is not None and cancelled():
                raise Cancelled from None


def _classify(returncode: int, stdout: bytes, elapsed: float) -> ChildResult:
    if returncode < 0:
        if -returncode == signal.SIGXCPU:
            outcome = Outcome.TIMEOUT
        elif -returncode == signal.SIGKILL:
            outcome = Outcome.MEMORY
        else:
            outcome = Outcome.CRASHED
        return ChildResult(outcome, elapsed_s=elapsed)
    if returncode == _EXIT_MEMORY:
        return ChildResult(Outcome.MEMORY, elapsed_s=elapsed)
    if returncode != 0:
        return ChildResult(Outcome.FAILED, elapsed_s=elapsed)
    refusal = _refusal(stdout)
    if refusal is None:
        return ChildResult(Outcome.OK, stdout=stdout, elapsed_s=elapsed)
    if refusal in _REJECTIONS or refusal == contract.BAD_RANGE:
        return ChildResult(Outcome.REFUSED, code=refusal, elapsed_s=elapsed)
    return ChildResult(Outcome.FAILED, stdout=stdout, elapsed_s=elapsed)


def _refusal(stdout: bytes) -> str | None:
    """The code of a ``{"ok": false, ...}`` answer; ``None`` when the answer is not one (a frame,
    a result, or something broken that the caller's own check refuses)."""
    if len(stdout) > _MAX_REFUSAL_BYTES or not stdout.startswith(b"{"):
        return None
    try:
        answer = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    if not isinstance(answer, dict) or answer.get("ok") is not False:
        return None
    return str(answer.get("code"))


def raise_for(result: ChildResult) -> None:
    """``contract.ContractError`` for a child that did not end well; nothing for ``OK``."""
    if result.outcome is Outcome.OK:
        return
    if result.outcome is Outcome.REFUSED:
        # a fixed text per code: nothing the child wrote (it ran the file's bytes) is repeated
        reason = str(result.code)
        raise contract.ContractError(422, reason, _REJECTION_TEXT.get(reason, reason))
    if result.outcome is Outcome.TIMEOUT:
        raise contract.ContractError(504, "timeout", "the request exceeded its time limit")
    if result.outcome in (Outcome.MEMORY, Outcome.CRASHED):
        raise contract.ContractError(507, "memory_limit", "the request exceeded its memory limit")
    if _refusal(result.stdout) is not None:  # a code this parent does not know
        raise contract.ContractError(500, "parse_error", "the child refused the request")
    raise contract.ContractError(500, "parse_error", "the child failed")


def run_child(
    request: dict[str, Any],
    *,
    timeout_s: float,
    limits: Limits,
    argv: Sequence[str] | None = None,
    answer_bytes: int = contract.MAX_ANSWER_BYTES,
) -> dict[str, Any]:
    """The child's ``result`` for ``request``; ``contract.ContractError`` otherwise."""
    done = run(request, timeout_s=timeout_s, limits=limits, answer_bytes=answer_bytes, argv=argv)
    raise_for(done)
    try:
        answer = json.loads(done.stdout)
    except (ValueError, RecursionError):
        raise contract.ContractError(500, "parse_error", "the child sent no answer") from None
    if isinstance(answer, dict) and answer.get("ok") is True:
        result = answer.get("result")
        if isinstance(result, dict):
            return result
    raise contract.ContractError(500, "parse_error", "the child refused the request")


def run_child_frame(
    request: dict[str, Any],
    *,
    timeout_s: float,
    limits: Limits,
    argv: Sequence[str] | None = None,
    answer_bytes: int = frames.MAX_EXTRACT_ANSWER,
) -> bytes:
    """The binary frame the child wrote for a schema-2 operation (``frames.py``), unread: the
    parent checks that it is one and forwards it; the reader verifies it. A child that answers
    with JSON instead is a refusal (``422``) or a fault (``500``), as for ``run_child``."""
    done = run(request, timeout_s=timeout_s, limits=limits, answer_bytes=answer_bytes, argv=argv)
    raise_for(done)
    if done.stdout.startswith(frames.MAGIC):
        return done.stdout
    raise contract.ContractError(500, "parse_error", "the child sent no frame")


def child_env() -> dict[str, str]:
    """The child's whole environment: nothing inherited but ``PATH``; one thread per numeric
    library; no secret, no proxy, no home."""
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONPATH": str(ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "LANG": "C.UTF-8",
        **THREAD_ENV,
    }


class _BoundedReader(threading.Thread):
    """Reads one pipe of the child up to ``limit`` bytes; on the first byte past it the child's
    process group is killed and ``overflowed`` is set."""

    def __init__(self, process: subprocess.Popen[bytes], stream: Any, limit: int) -> None:
        super().__init__(daemon=True)
        self._process = process
        self._fd = stream.fileno()  # taken now: the stream is closed by the caller later
        self._limit = limit
        self._chunks: list[bytes] = []
        self.overflowed = False

    def run(self) -> None:
        total = 0
        fd = self._fd
        while True:
            try:
                chunk = os.read(fd, _READ_CHUNK)
            except OSError:
                break
            if not chunk:
                break
            total += len(chunk)
            if total > self._limit:
                self.overflowed = True
                _kill_group(self._process)
                break
            self._chunks.append(chunk)

    def data(self) -> bytes:
        return b"".join(self._chunks)


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)


def _kill(process: subprocess.Popen[bytes]) -> None:
    _kill_group(process)
    process.wait()


def cpu_seconds_for(timeout_s: float) -> int:
    """The CPU limit that goes with a wall-clock timeout: the same, rounded up (the wall-clock
    timeout is the usual limit; the CPU one catches a child that is busy beyond it)."""
    return max(1, math.ceil(timeout_s))
