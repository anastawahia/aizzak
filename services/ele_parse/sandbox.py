"""Run one request in a fresh, resource-limited child process (LLD 3.3.10).

Every request gets its own ``python -m services.ele_parse.child``, which calls ``apply_limits``
as the FIRST thing it does -- before it imports PyMuPDF or opens the file: ``RLIMIT_AS``
(memory), ``RLIMIT_CPU``, ``RLIMIT_FSIZE = 0`` (no file writes) and ``RLIMIT_NOFILE``. The limits
travel as arguments of the child. (``subprocess``'s ``preexec_fn`` would set them one step
earlier, between ``fork`` and ``exec``, but Python documents it as unsafe in a threaded parent
-- this server is threaded -- so the child sets its own, which costs nothing the file could
exploit: the PDF is not touched until they are in force.) The parent waits with a timeout and
kills the whole process group when it runs out.

Outcomes are the contract's statuses: a rejection from the child is ``422`` with its code; a
timeout (or the CPU limit) ``504``; running out of memory (``MemoryError``, exit code 3, or a
signal kill) ``507``; anything else unexpected ``500 parse_error``. ``BoundedSemaphore`` in
``app.py`` bounds how many children run at once.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import resource
import signal
import subprocess
import sys
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
# environment); extract and render are the schema-2 operations. ``scan`` and ``extract`` with
# recognition arrive with the recogniser.
OP_LIMITS: Final[Mapping[str, OpLimits]] = MappingProxyType(
    {
        "summary": OpLimits(memory_mb=1024, page_wall_s=10.0),
        "pages": OpLimits(memory_mb=1024, page_wall_s=10.0),
        "extract": OpLimits(
            memory_mb=1536, page_wall_s=15.0, answer_bytes=frames.MAX_EXTRACT_ANSWER
        ),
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
    unprivileged process (the hard limit is lowered with the soft one)."""
    memory = limits.memory_mb * _MIB
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_seconds, limits.cpu_seconds))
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


def run_child(
    request: dict[str, Any],
    *,
    timeout_s: float,
    limits: Limits,
    argv: Sequence[str] | None = None,
    answer_bytes: int = contract.MAX_ANSWER_BYTES,
) -> dict[str, Any]:
    """The child's ``result`` for ``request``; ``contract.ContractError`` otherwise. ``argv``
    replaces the real child (tests use a stub that applies the limits itself)."""
    code, stdout = _execute(request, timeout_s, limits, argv, answer_bytes)
    return _answer(code, stdout)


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
    code, stdout = _execute(request, timeout_s, limits, argv, answer_bytes)
    if code == 0 and stdout.startswith(frames.MAGIC):
        return stdout
    _answer(code, stdout)  # raises for a refusal or a fault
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


def _execute(
    request: dict[str, Any],
    timeout_s: float,
    limits: Limits,
    argv: Sequence[str] | None,
    answer_bytes: int,
) -> tuple[int, bytes]:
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
        return _collect(process, request, timeout_s, out, err)
    finally:
        # the readers use the descriptors directly: nobody else closes the child's pipes
        for pipe in (process.stdin, process.stdout, process.stderr):
            with contextlib.suppress(OSError, ValueError):
                pipe.close()


def _collect(
    process: subprocess.Popen[bytes],
    request: dict[str, Any],
    timeout_s: float,
    out: _BoundedReader,
    err: _BoundedReader,
) -> tuple[int, bytes]:
    assert process.stdin is not None
    try:
        with contextlib.suppress(OSError):  # a child that is already gone cannot be written to
            process.stdin.write(json.dumps(request).encode())
            process.stdin.close()
        process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _kill(process)
        out.join(_JOIN_S)
        err.join(_JOIN_S)
        raise contract.ContractError(
            504, "timeout", "the request exceeded its time limit"
        ) from None
    out.join(_JOIN_S)
    err.join(_JOIN_S)
    if out.overflowed or err.overflowed:
        raise contract.ContractError(500, "parse_error", "the child's answer exceeded its bound")
    code = process.returncode
    if code < 0:
        if -code == signal.SIGXCPU:
            raise contract.ContractError(504, "timeout", "the request exceeded its CPU limit")
        raise contract.ContractError(507, "memory_limit", f"the child was killed by signal {-code}")
    if code == _EXIT_MEMORY:
        raise contract.ContractError(507, "memory_limit", "the request exceeded its memory limit")
    return code, out.data()


def _answer(code: int, stdout: bytes) -> dict[str, Any]:
    if code != 0:
        raise contract.ContractError(500, "parse_error", f"the child exited with {code}")
    try:
        answer = json.loads(stdout)
    except ValueError:
        raise contract.ContractError(500, "parse_error", "the child sent no answer") from None
    if answer.get("ok") is True and isinstance(answer.get("result"), dict):
        result: dict[str, Any] = answer["result"]
        return result
    reason = str(answer.get("code"))
    if reason in _REJECTIONS or reason == contract.BAD_RANGE:
        # a fixed text per code: nothing the child wrote (it ran the file's bytes) is repeated
        raise contract.ContractError(422, reason, _REJECTION_TEXT.get(reason, reason))
    raise contract.ContractError(500, "parse_error", "the child refused the request")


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
