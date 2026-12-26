"""Run one request in a fresh, resource-limited child process (LLD 3.3.10).

Every request gets its own ``python -m services.ele_parse.child``, which calls ``apply_limits``
as the FIRST thing it does -- before it imports PyMuPDF or opens the file: ``RLIMIT_AS``
(memory), ``RLIMIT_CPU``, ``RLIMIT_FSIZE = 0`` (no file writes), ``RLIMIT_NOFILE`` and, unless
the operation needs threads, ``RLIMIT_NPROC = 0`` (no new process or thread). Once it has read
its request and before it touches the file, the child also locks itself with Landlock and seccomp
(``lockdown.py``, S-21). The server does not start on a host where that lock does not work
(``require_lock``). Neither the child nor the server can be read through
``/proc`` by another process of the same user (``forbid_dumping``). The limits
travel as arguments of the child. (``subprocess``'s ``preexec_fn`` would set them one step
earlier, between ``fork`` and ``exec``, but Python documents it as unsafe in a threaded parent
-- this server is threaded -- so the child sets its own, which costs nothing the file could
exploit: the PDF is not touched until they are in force.) The parent waits with a timeout and
kills the whole process group when it runs out. Nothing reads a child's pipe after ``run`` has
returned: each reader thread owns its descriptor and is stopped and joined first.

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
import select
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from services.ele_parse import contract, frames, lockdown, models

_MIB: Final = 1024 * 1024
ROOT: Final = Path(__file__).resolve().parents[2]  # the directory that holds ``services``
DEFAULT_ARGV: Final = (sys.executable, "-m", "services.ele_parse.child")
_NOFILE: Final = 64
_REJECTIONS: Final = frozenset({contract.NOT_PDF, contract.CORRUPT, contract.ENCRYPTED})
_EXIT_MEMORY: Final = 3
# OpenBLAS (NumPy) does not raise when it gets no memory: it writes this and calls ``exit(1)``
_EXIT_LIBRARY: Final = 1
_BLAS_SAYS: Final = (b"OpenBLAS", b"memory")
_REJECTION_TEXT: Final = {
    contract.NOT_PDF: "the file is not a PDF",
    contract.CORRUPT: "the PDF is damaged and cannot be read",
    contract.ENCRYPTED: "the PDF is encrypted",
    contract.BAD_RANGE: "the page range is outside the document",
}
_READ_CHUNK: Final = 64 * 1024
_DRAIN_S: Final = 1.0  # what is left in a pipe of a child that has exited is read within this
_CANCEL_POLL_S: Final = 0.25  # how often a running child's caller is asked whether it still waits
_PR_SET_DUMPABLE: Final = 4
_MAX_REFUSAL_BYTES: Final = 4 * 1024  # a refusal is a short JSON object, never a result
NOT_LOCKED: Final = "not_locked"  # the code of the answer to op ``lock`` when a step failed
BAD_ENGINE: Final = "bad_engine"  # op ``engine``: a model or character list does not fit
NO_ENGINE: Final = "no_engine"  # op ``engine``: a library of the recogniser cannot be imported
_ENGINE_WALL_S: Final = 30.0  # importing the libraries and building two sessions, on a busy host
_MAX_CAUSE_CHARS: Final = 200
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


class NotStarted(contract.ContractError):
    """No child could be started (no memory, processes, descriptors or threads): the service is
    busy, and nothing is known about the file."""

    def __init__(self) -> None:
        super().__init__(503, "busy", "no child process could be started")


@dataclass(frozen=True, slots=True)
class Limits:
    memory_mb: int
    cpu_seconds: int
    nofile: int = _NOFILE
    threads: bool = False


@dataclass(frozen=True, slots=True)
class OpLimits:
    """What one operation of the service may cost (LLD 3.1.6). ``page_wall_s`` is multiplied by the
    pages (or levels) asked for and capped by ``range_cap_s``; ``answer_bytes`` is what the
    parent reads from the child before it kills it."""

    memory_mb: int  # RLIMIT_AS
    page_wall_s: float
    nofile: int = _NOFILE  # RLIMIT_NOFILE
    # False: RLIMIT_NPROC = 0 and the filter allows no ``clone``. True: threads, never a process
    # (the filter alone holds that; the kernel counts RLIMIT_NPROC over the whole USER, so no
    # number would bound one child).
    threads: bool = False
    answer_bytes: int = contract.MAX_ANSWER_BYTES
    range_cap_s: float = 300.0
    # the threads that can be busy at once: the kernel adds up the CPU time of all of them, so
    # the CPU limit is the deadline that many times
    cpus: int = 1

    def timeout_for(self, units: int) -> float:
        return min(self.page_wall_s * units, self.range_cap_s)

    def limits_for(self, timeout_s: float) -> Limits:
        cpu_seconds = cpu_seconds_for(timeout_s * self.cpus)
        return Limits(self.memory_mb, cpu_seconds, self.nofile, self.threads)


# summary and pages keep today's numbers (``app.Config`` can still override them from the
# environment); extract and render are the schema-2 operations. ``extract`` costs one child per
# PAGE (``page_runner.py``), after one ``open`` child per request; its wall is the page's, to which
# the parent adds the time the file took to open. ``extract_ocr`` is ``extract`` with recognition:
# one of the two children with threads; ``scan`` (one child per request, a JSON answer) is the
# other (``app.Config.op_limits`` can change their numbers from the environment).
OP_LIMITS: Final[Mapping[str, OpLimits]] = MappingProxyType(
    {
        "summary": OpLimits(memory_mb=1024, page_wall_s=10.0),
        "pages": OpLimits(memory_mb=1024, page_wall_s=10.0),
        "open": OpLimits(memory_mb=1024, page_wall_s=10.0, answer_bytes=_MAX_REFUSAL_BYTES),
        "extract": OpLimits(memory_mb=1280, page_wall_s=25.0, answer_bytes=PAGE_ANSWER_BYTES),
        "extract_ocr": OpLimits(
            memory_mb=2560,
            page_wall_s=45.0,
            answer_bytes=PAGE_ANSWER_BYTES,
            threads=True,
            cpus=2,
        ),
        "scan": OpLimits(
            memory_mb=2560,
            page_wall_s=90.0,
            answer_bytes=frames.MAX_SCAN_ANSWER,
            threads=True,
            cpus=2,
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
# (the recogniser's sessions set their own number)
THREAD_ENV: Final = {
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
}


def forbid_dumping() -> None:
    """``PR_SET_DUMPABLE = 0``: no core dump, and no other process of this user can open this
    one's ``/proc`` descriptors or memory. The server calls it at start, a child at its start."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_DUMPABLE) failed")


def apply_limits(limits: Limits) -> None:
    """Called by the child before it touches any PDF; the limits cannot be raised again by an
    unprivileged process (the hard limit is lowered with the soft one). The CPU hard limit is one
    second above the soft one: at the soft limit the kernel sends SIGXCPU (a timeout), at the hard
    one SIGKILL, which would read as out of memory. The child cannot dump core, neither to a file
    nor to the pipe program ``core_pattern`` may name (``forbid_dumping``). Without ``threads`` it
    cannot fork or start a thread (not enforced for root; the lock that follows refuses a new
    process to every child, so nothing of one outlives it)."""
    forbid_dumping()  # before the address-space limit holds
    memory = limits.memory_mb * _MIB
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_seconds, limits.cpu_seconds + 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (limits.nofile, limits.nofile))
    if not limits.threads:
        resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))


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
        *(("--threads",) if limits.threads else ()),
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
    works; when it says yes the child is killed and ``Cancelled`` raised. ``NotStarted`` when
    there is no child to speak of. Returns by the deadline (plus the kill), whatever still holds
    the child's pipes."""
    started = time.monotonic()
    process: subprocess.Popen[bytes] | None = None
    readers: list[_BoundedReader] = []
    try:
        stop_read, stop_write = os.pipe()
    except OSError as exc:
        raise NotStarted from exc
    try:
        try:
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
            assert process.stdin is not None
            assert process.stdout is not None and process.stderr is not None
            # Both pipes are read with a ceiling: a hostile child cannot fill this server's
            # memory with an answer (or a diagnostic) of any size; past it the child is killed.
            out = _start_reader(process, process.stdout, answer_bytes, stop_read)
            readers.append(out)
            err = _start_reader(process, process.stderr, contract.MAX_STDERR_BYTES, stop_read)
            readers.append(err)
        except (OSError, RuntimeError) as exc:  # RuntimeError: no thread could be started
            raise NotStarted from exc
        with contextlib.suppress(OSError):  # a child that is already gone cannot be written to
            process.stdin.write(json.dumps(request).encode())
            process.stdin.close()
        deadline = started + timeout_s
        timed_out = not _wait(process, out, deadline, cancelled)
        if not timed_out:  # the diagnostics that are still in their pipe
            err.join(min(_DRAIN_S, max(0.0, deadline - time.monotonic())))
    finally:
        if process is not None and process.returncode is None:
            _kill(process)
        os.write(stop_write, b"\0")  # never read back: it stops every reader
        for reader in readers:
            reader.join()
        os.close(stop_read)
        os.close(stop_write)
        if process is not None:
            for pipe in (process.stdin, process.stdout, process.stderr):
                if pipe is not None:
                    with contextlib.suppress(OSError, ValueError):
                        pipe.close()
    elapsed = time.monotonic() - started
    if timed_out:
        return ChildResult(Outcome.TIMEOUT, elapsed_s=elapsed)
    if out.overflowed or err.overflowed:
        return ChildResult(Outcome.FAILED, elapsed_s=elapsed)
    return _classify(process.returncode, out.data(), elapsed, err.data())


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


def _blas_gave_up(returncode: int, stderr: bytes) -> bool:
    """The diagnostics are read for these words alone, and are not kept."""
    if returncode != _EXIT_LIBRARY:
        return False
    said = stderr.lower()
    return all(word.lower() in said for word in _BLAS_SAYS)


def _classify(returncode: int, stdout: bytes, elapsed: float, stderr: bytes = b"") -> ChildResult:
    if returncode < 0:
        if -returncode == signal.SIGXCPU:
            outcome = Outcome.TIMEOUT
        elif -returncode == signal.SIGKILL:
            outcome = Outcome.MEMORY
        else:
            outcome = Outcome.CRASHED
        return ChildResult(outcome, elapsed_s=elapsed)
    if returncode == _EXIT_MEMORY or _blas_gave_up(returncode, stderr):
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
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """The child's ``result`` for ``request``; ``contract.ContractError`` otherwise
    (``Cancelled`` as for ``run``)."""
    done = run(
        request,
        timeout_s=timeout_s,
        limits=limits,
        answer_bytes=answer_bytes,
        argv=argv,
        cancelled=cancelled,
    )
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


class LockUnavailable(RuntimeError):
    """No child has shown that it can lock itself here; the text is one line that says why."""


class LockUnchecked(LockUnavailable):
    """The check did not run to an answer (load): nothing is known about the host."""


def require_lock() -> int:
    """Start real children that lock themselves and prove it (``lockdown.proof``), the way every
    child of the service will: one without threads, then one with them (which also seals
    itself). The Landlock ABI, or ``LockUnavailable`` (``LockUnchecked`` when a check could not
    be carried out)."""
    _require_lock_of(threads=False)
    return _require_lock_of(threads=True)


def _require_lock_of(*, threads: bool) -> int:
    wall = OP_LIMITS["open"].page_wall_s
    try:
        done = run(
            {"op": "lock"},
            timeout_s=wall,
            limits=replace(OP_LIMITS["open"], threads=threads).limits_for(wall),
            answer_bytes=_MAX_REFUSAL_BYTES,
        )
    except NotStarted as exc:
        raise LockUnchecked("no child process could be started") from exc
    if done.outcome is Outcome.OK:
        try:
            found = json.loads(done.stdout)["result"]["landlock_abi"]
        except (ValueError, KeyError, TypeError, RecursionError):
            found = None
        if type(found) is int and found > 0:
            return found
    abi = lockdown.landlock_abi()
    where = f"landlock abi {abi}, machine {os.uname().machine}"
    if abi == 0:
        raise LockUnavailable(
            f"the kernel offers no Landlock (it needs Linux 5.13 or newer with Landlock enabled); "
            f"{where}"
        )
    if done.outcome is Outcome.TIMEOUT:
        raise LockUnchecked(f"the check did not finish within {wall:g} s; {where}")
    if done.outcome is Outcome.MEMORY:
        raise LockUnchecked(f"the child of the check ran out of memory or was killed; {where}")
    cause = _stated_cause(done) or f"the child ended {done.outcome.value} without proving its lock"
    raise LockUnavailable(f"{cause}; {where}")


def _stated_cause(done: ChildResult, code: str = NOT_LOCKED) -> str | None:
    """Which step failed, as the child of the check said it. It has opened no PDF; the text is
    still cut and kept to printable ASCII, so the line it goes into stays one line."""
    try:
        answer = json.loads(done.stdout)
        detail = answer["detail"] if answer["code"] == code else None
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    if not isinstance(detail, str):
        return None
    cut = detail[:_MAX_CAUSE_CHARS]
    return "".join(c if c.isascii() and c.isprintable() else " " for c in cut) or None


class EngineUnchecked(RuntimeError):
    """The sessions could not be tried (a package is missing, or the check did not run to an
    answer); the text is one line that says why."""


def require_engine(models_dir: Path, *, threads: int, detector: bool, memory_mb: int) -> None:
    """One locked child builds the sessions of the models in ``models_dir``, exactly as a page
    child will, so that the service does not start when every page would fail.
    ``models.ModelsError`` when a model or a character list does not fit; ``EngineUnchecked``
    when the check could not be carried out."""
    op = OpLimits(memory_mb=memory_mb, page_wall_s=_ENGINE_WALL_S, threads=True, cpus=threads)
    request = {
        "op": "engine",
        "models_dir": str(models_dir),
        "ocr_threads": threads,
        "detector": detector,
    }
    try:
        done = run(
            request,
            timeout_s=_ENGINE_WALL_S,
            limits=op.limits_for(_ENGINE_WALL_S),
            answer_bytes=_MAX_REFUSAL_BYTES,
        )
    except NotStarted as exc:
        raise EngineUnchecked("no child process could be started") from exc
    if done.outcome is Outcome.OK:
        try:
            if json.loads(done.stdout)["ok"] is True:
                return
        except (ValueError, KeyError, TypeError, RecursionError):
            pass
    bad = _stated_cause(done, BAD_ENGINE)
    if bad is not None:
        raise models.ModelsError(bad)
    if done.outcome is Outcome.TIMEOUT:
        raise EngineUnchecked(f"the check did not finish within {_ENGINE_WALL_S:g} s")
    if done.outcome is Outcome.MEMORY:
        raise EngineUnchecked("the child of the check ran out of memory or was killed")
    cause = _stated_cause(done, NO_ENGINE) or _stated_cause(done)
    raise EngineUnchecked(cause or f"the child of the check ended {done.outcome.value}")


def child_env() -> dict[str, str]:
    """The child's whole environment: nothing inherited but ``PATH``; one thread per numeric
    library; no secret, no proxy, no home."""
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONPATH": str(ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "LANG": "C.UTF-8",
        # ONNX Runtime's Linux wheel reports its use to its maker unless told not to
        "ORT_DISABLE_TELEMETRY": "1",
        **THREAD_ENV,
    }


class _BoundedReader(threading.Thread):
    """Reads one pipe of the child up to ``limit`` bytes into one buffer; on the first byte past
    it the child's process group is killed and ``overflowed`` is set. It reads a descriptor of
    its OWN (a duplicate, closed by it alone), so its number cannot come to name another child's
    pipe while it is being read, and it ends when ``stop_fd`` becomes readable even if a process
    the child left behind still holds the pipe."""

    def __init__(
        self, process: subprocess.Popen[bytes], stream: Any, limit: int, stop_fd: int
    ) -> None:
        super().__init__(daemon=True)
        self._process = process
        self._limit = limit
        self._stop_fd = stop_fd
        self._buffer = bytearray()
        self.overflowed = False
        self._fd = os.dup(stream.fileno())
        os.set_blocking(self._fd, False)

    def close(self) -> None:
        os.close(self._fd)

    def run(self) -> None:
        try:
            self._read()
        finally:
            self.close()

    def _read(self) -> None:
        poller = select.poll()
        poller.register(self._fd, select.POLLIN)
        poller.register(self._stop_fd, select.POLLIN)
        while True:
            if any(fd == self._stop_fd for fd, _event in poller.poll()):
                return
            try:
                chunk = os.read(self._fd, _READ_CHUNK)
            except BlockingIOError:
                continue
            except OSError:
                return
            if not chunk:
                return
            if len(self._buffer) + len(chunk) > self._limit:
                self.overflowed = True
                _kill_group(self._process)
                return
            self._buffer += chunk

    def data(self) -> bytes:
        """What was read, once: the buffer is given up."""
        data = bytes(self._buffer)
        self._buffer = bytearray()
        return data


def _start_reader(
    process: subprocess.Popen[bytes], stream: Any, limit: int, stop_fd: int
) -> _BoundedReader:
    reader = _BoundedReader(process, stream, limit, stop_fd)
    try:
        reader.start()
    except BaseException:
        reader.close()
        raise
    return reader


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
