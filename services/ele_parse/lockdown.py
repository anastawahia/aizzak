"""What a child gives up before it looks at a PDF (S-21, ``inc-2/pr-b3/design.md`` section 3).

The adversary is code running inside a child through a fault in MuPDF. The server and every child
are the same user in the same process namespace, so two kernel mechanisms take away what that
code would use:

* **Landlock** leaves readable only the request's own file, the code and the libraries;
* **seccomp** is an allow list: any other system call fails with ``ENOSYS`` (a library that only
  tries a call goes on without it), and a call made through another architecture's entry kills
  the process.

``lock`` is called once by each child (``child.main``), after the limits and the request and
before PyMuPDF is imported. It is irreversible and fails closed: whatever step fails raises
``LockError`` and the caller must exit. It covers the calling thread and those it starts
afterwards, so it refuses a process that has more than one.

A child that needs threads (``threads=True``, the recogniser) starts all of them between ``lock``
and ``seal``, and opens no file of the request before ``seal``: a second filter, on every thread
at once, that refuses a new thread and ``seccomp`` itself (S-30).

Nothing here runs in the server except ``landlock_abi``. Standard library and ``ctypes`` only.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import os
import stat
import struct
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final

# -------------------------------------------------------------------------------------- seccomp
_ARCHES: Final = {  # machine: (AUDIT_ARCH_*, column of the tables below, the number of seccomp)
    "x86_64": (0xC000003E, 0, 317),
    "aarch64": (0xC00000B7, 1, 277),
}
# name: (x86_64, aarch64); None where the architecture has no such call
_ALLOWED: Final[dict[str, tuple[int | None, int | None]]] = {
    # reading and writing an open descriptor
    "read": (0, 63),
    "write": (1, 64),
    "readv": (19, 65),
    "writev": (20, 66),
    "pread64": (17, 67),
    "lseek": (8, 62),
    "close": (3, 57),
    "dup": (32, 23),
    # metadata
    "fstat": (5, 80),
    "stat": (4, None),
    "lstat": (6, None),
    "newfstatat": (262, 79),
    "statx": (332, 291),
    "readlink": (89, None),
    "readlinkat": (267, 78),
    "getdents64": (217, 61),
    "getcwd": (79, 17),
    "access": (21, None),
    "faccessat": (269, 48),
    "faccessat2": (439, 439),
    # memory
    "mmap": (9, 222),
    "munmap": (11, 215),
    "mprotect": (10, 226),
    "mremap": (25, 216),
    "madvise": (28, 233),
    "brk": (12, 214),
    # synchronisation and scheduling
    "futex": (202, 98),
    "sched_yield": (24, 124),
    "sched_getaffinity": (204, 123),
    "getcpu": (309, 168),
    "membarrier": (324, 283),
    "rseq": (334, 293),
    "set_robust_list": (273, 99),
    "set_tid_address": (218, 96),
    # time and randomness
    "clock_gettime": (228, 113),
    "clock_getres": (229, 114),
    "clock_nanosleep": (230, 115),
    "nanosleep": (35, 101),
    "gettimeofday": (96, 169),
    "getrandom": (318, 278),
    # information
    "getpid": (39, 172),
    "gettid": (186, 178),
    "getuid": (102, 174),
    "geteuid": (107, 175),
    "getgid": (104, 176),
    "getegid": (108, 177),
    "uname": (63, 160),
    "sysinfo": (99, 179),
    "getrusage": (98, 165),
    # the process's own signals, and leaving
    "rt_sigaction": (13, 134),
    "rt_sigprocmask": (14, 135),
    "rt_sigreturn": (15, 139),
    "sigaltstack": (131, 132),
    "restart_syscall": (219, 128),
    "exit": (60, 93),
    "exit_group": (231, 94),
}
# allowed only with the argument the filter names
_OPENAT: Final = (257, 56)
_FCNTL: Final = (72, 25)
_PRLIMIT64: Final = (302, 261)
_TGKILL: Final = (234, 131)
_CLONE: Final = (56, 220)
# refused to every thread by the second filter; ``seccomp``'s own number is in ``_ARCHES``
_CLONE3: Final = 435  # the same on both architectures

# An open that asks to write, create or truncate (Landlock cannot refuse a truncation before
# its ABI 3).
_WRITE_FLAGS: Final = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC
# The rest of fcntl includes F_SETOWN and F_SETSIG, which make the kernel signal any process of
# this user.
_FCNTL_COMMANDS: Final = (
    fcntl.F_DUPFD,
    fcntl.F_GETFD,
    fcntl.F_SETFD,
    fcntl.F_GETFL,
    fcntl.F_DUPFD_CLOEXEC,
)
# the flags of glibc's pthread_create, matched whole: no namespace or ptrace flag can be added
_THREAD_FLAGS: Final = 0x3D0F00

_LD_W_ABS: Final = 0x20  # BPF_LD | BPF_W | BPF_ABS
_JEQ_K: Final = 0x15  # BPF_JMP | BPF_JEQ | BPF_K
_JSET_K: Final = 0x45  # BPF_JMP | BPF_JSET | BPF_K
_RET_K: Final = 0x06  # BPF_RET | BPF_K
_RET_KILL_PROCESS: Final = 0x80000000
_RET_ERRNO: Final = 0x00050000
_RET_ALLOW: Final = 0x7FFF0000
_NR_OFFSET: Final = 0  # of ``struct seccomp_data``
_ARCH_OFFSET: Final = 4
_ARGS_OFFSET: Final = 16  # eight bytes each; the low 32 bits come first on both architectures
_SET_MODE_FILTER: Final = 1
_FILTER_FLAG_TSYNC: Final = 1  # the filter goes on every thread of the process, or on none

# ------------------------------------------------------------------------------------- Landlock
_CREATE_RULESET: Final = 444  # the same numbers on both architectures
_ADD_RULE: Final = 445
_RESTRICT_SELF: Final = 446
_CREATE_RULESET_VERSION: Final = 1
_RULE_PATH_BENEATH: Final = 1
_READ_FILE: Final = 1 << 2
_READ_DIR: Final = 1 << 3
_FS_RIGHTS: Final = {1: 13, 2: 14, 3: 15, 4: 15}  # how many an ABI knows; 16 from ABI 5
_NEWEST_FS_RIGHTS: Final = 16
# why a request file cannot be opened at all: ``inspect.open_document`` meets the same
_UNOPENABLE: Final = frozenset(
    {errno.ENOENT, errno.ENOTDIR, errno.EACCES, errno.EPERM, errno.ELOOP, errno.ENAMETOOLONG}
)

_PR_SET_NO_NEW_PRIVS: Final = 38

_libc = ctypes.CDLL(None, use_errno=True)
# Every argument is a C long (64 bits here): a pointer goes as its address and nothing is cut.
_syscall = _libc.syscall
_syscall.argtypes = [ctypes.c_long] * 7
_syscall.restype = ctypes.c_long
_prctl = _libc.prctl
_prctl.argtypes = [ctypes.c_int, *([ctypes.c_ulong] * 4)]
_prctl.restype = ctypes.c_int

_locked: dict[str, int] = {}  # filled by ``lock`` for ``proof``: the ABI and the parent's pid


class LockError(OSError):
    """The process could not be locked; it must not go on."""


def describe(exc: LockError) -> str:
    """The step that failed and the name of its errno, for the answer to op ``lock``."""
    return f"{exc.strerror} ({errno.errorcode.get(exc.errno or 0, str(exc.errno))})"


class _SockFprog(ctypes.Structure):
    _fields_ = (("len", ctypes.c_ushort), ("filter", ctypes.c_void_p))


_STEPS: Final = {
    _CREATE_RULESET: "creating the Landlock ruleset",
    _ADD_RULE: "adding a Landlock rule",
    _RESTRICT_SELF: "applying the Landlock ruleset",
    **{arch[2]: "installing the seccomp filter" for arch in _ARCHES.values()},
}


def _call(number: int, *args: int) -> int:
    """The system call ``number``; ``LockError`` with its errno when it fails."""
    padded = (*args, *([0] * (6 - len(args))))
    ctypes.set_errno(0)
    result = int(_syscall(number, *padded))
    if result < 0:
        code = ctypes.get_errno()
        step = _STEPS.get(number, "the system call")
        raise LockError(code, f"{step} (system call {number}) failed: {os.strerror(code)}")
    return result


def landlock_abi() -> int:
    """The Landlock ABI this kernel offers this process; 0: not available."""
    try:
        return _call(_CREATE_RULESET, 0, 0, _CREATE_RULESET_VERSION)
    except LockError:
        return 0


def readable_paths(*, models_dir: Path | None = None) -> tuple[Path, ...]:
    """What a child may read besides its request's file: Python, the libraries and the service's
    own code. ``services``, never the directory above it: on a development machine that is the
    repository, ``.env`` included. With ``models_dir`` (a child that recognises text): the models,
    and what ONNX Runtime reads to know the processor."""
    paths: tuple[Path, ...] = (
        Path("/usr"),
        Path(sys.prefix),
        Path(sys.base_prefix),
        Path(__file__).resolve().parents[1],
        Path("/etc/ld.so.cache"),
    )
    if models_dir is not None:
        paths += (models_dir, Path("/proc/cpuinfo"), Path("/sys/devices/system/cpu"))
    return tuple(dict.fromkeys(paths))


def _instruction(code: int, k: int, jt: int = 0, jf: int = 0) -> bytes:
    return struct.pack("=HBBI", code, jt, jf, k)


def _arch(machine: str) -> tuple[int, int, int]:
    if machine not in _ARCHES:
        raise LockError(errno.ENOSYS, f"no system call table for the machine {machine!r}")
    return _ARCHES[machine]


def _head(audit_arch: int) -> list[bytes]:
    """Kill a call of another architecture, then load the number of the call."""
    return [
        _instruction(_LD_W_ABS, _ARCH_OFFSET),
        _instruction(_JEQ_K, audit_arch, jt=1),
        _instruction(_RET_K, _RET_KILL_PROCESS),
        _instruction(_LD_W_ABS, _NR_OFFSET),  # an x32 number has bit 30 and matches nothing
    ]


def build_filter(machine: str, pid: int, *, threads: bool) -> bytes:
    """The classic BPF program. Pure: a test runs it for both architectures on any machine.
    ``pid`` is the only process ``tgkill`` may name. With ``threads`` it also allows ``clone`` of
    a thread and the one ``seccomp`` call of ``seal``. ``LockError`` for an unknown machine."""
    audit_arch, column, seccomp_nr = _arch(machine)
    deny = _instruction(_RET_K, _RET_ERRNO | errno.ENOSYS)
    allow = _instruction(_RET_K, _RET_ALLOW)
    program = _head(audit_arch)
    for numbers in _ALLOWED.values():
        number = numbers[column]
        if number is not None:
            program += [_instruction(_JEQ_K, number, jf=1), allow]

    def when(numbers: tuple[int, int], argument: int, tests: list[bytes]) -> None:
        """For one call: ``tests`` run on its argument and end in a return either way; another
        call jumps over them with its number still loaded."""
        block = [_instruction(_LD_W_ABS, _ARGS_OFFSET + 8 * argument), *tests, deny]
        program.append(_instruction(_JEQ_K, numbers[column], jf=len(block)))
        program.extend(block)

    def equal_to(*values: int) -> list[bytes]:
        return [part for v in values for part in (_instruction(_JEQ_K, v, jf=1), allow)]

    when(_OPENAT, 2, [_instruction(_JSET_K, _WRITE_FLAGS, jt=1), allow])
    when(_FCNTL, 1, equal_to(*_FCNTL_COMMANDS))
    when(_PRLIMIT64, 0, equal_to(0))  # its own limits only; glibc reads the stack's for a thread
    when(_TGKILL, 0, equal_to(pid))  # so that ``abort`` stays SIGABRT
    if threads:
        when(_CLONE, 0, equal_to(_THREAD_FLAGS))  # ``clone3`` is ENOSYS: glibc falls back
        # ``seccomp(SET_MODE_FILTER, TSYNC, ...)``, both exact: a filter can only narrow
        exact = [
            _instruction(_LD_W_ABS, _ARGS_OFFSET),
            _instruction(_JEQ_K, _SET_MODE_FILTER, jf=3),
            _instruction(_LD_W_ABS, _ARGS_OFFSET + 8),
            _instruction(_JEQ_K, _FILTER_FLAG_TSYNC, jf=1),
            allow,
            deny,
        ]
        program.append(_instruction(_JEQ_K, seccomp_nr, jf=len(exact)))
        program.extend(exact)
    program.append(deny)
    return b"".join(program)


def build_seal(machine: str) -> bytes:
    """The second filter. Pure. It allows everything but a new thread or process (``clone``,
    ``clone3``) and another filter (``seccomp``): filters add up and the strictest answer wins, so
    what the first one refuses stays refused. ``LockError`` for an unknown machine."""
    audit_arch, column, seccomp_nr = _arch(machine)
    deny = _instruction(_RET_K, _RET_ERRNO | errno.ENOSYS)
    program = _head(audit_arch)
    for number in (_CLONE[column], _CLONE3, seccomp_nr):
        program += [_instruction(_JEQ_K, number, jf=1), deny]
    program.append(_instruction(_RET_K, _RET_ALLOW))
    return b"".join(program)


def _readable_rules(
    request_file: Path | None, models_dir: Path | None
) -> Iterator[tuple[int, int]]:
    """``(descriptor, rights)`` for every rule; each descriptor is closed after its rule."""
    wanted: list[tuple[Path, bool]] = [
        (path, False) for path in readable_paths(models_dir=models_dir)
    ]
    if request_file is not None:
        wanted.append((request_file, True))
    for path, is_request in wanted:
        flags = os.O_PATH | os.O_CLOEXEC | (os.O_NOFOLLOW if is_request else 0)
        try:
            descriptor = os.open(path, flags)
        except FileNotFoundError:
            # A missing library path makes the import fail, closed; a missing request file gets
            # ``open_document``'s verdict.
            continue
        except ValueError:  # an embedded NUL: ``open_document`` raises the same
            continue
        except OSError as exc:
            if is_request and exc.errno in _UNOPENABLE:
                continue
            # anything else (no descriptor, no memory) is the lock's failure, not the file's
            raise LockError(exc.errno, f"cannot open a path of a rule: {exc.strerror}") from exc
        try:
            mode = os.fstat(descriptor).st_mode
            if stat.S_ISDIR(mode):
                # never for the request: a rule on a directory covers everything beneath it
                if not is_request:
                    yield descriptor, _READ_FILE | _READ_DIR
            elif stat.S_ISREG(mode):
                yield descriptor, _READ_FILE
        finally:
            os.close(descriptor)


def _add_rule(ruleset: int, descriptor: int, rights: int) -> None:
    # struct landlock_path_beneath_attr, packed: __u64 allowed_access, __s32 parent_fd
    attribute = ctypes.create_string_buffer(struct.pack("=Qi", rights, descriptor))
    _call(_ADD_RULE, ruleset, _RULE_PATH_BENEATH, ctypes.addressof(attribute))


def _restrict_paths(abi: int, request_file: Path | None, models_dir: Path | None) -> None:
    # struct landlock_ruleset_attr, its first member alone: every file-system right the ABI knows
    handled = (1 << _FS_RIGHTS.get(abi, _NEWEST_FS_RIGHTS)) - 1
    attribute = ctypes.create_string_buffer(struct.pack("=Q", handled), 8)
    ruleset = _call(_CREATE_RULESET, ctypes.addressof(attribute), 8)
    try:
        for descriptor, rights in _readable_rules(request_file, models_dir):
            _add_rule(ruleset, descriptor, rights)
        _call(_RESTRICT_SELF, ruleset)
    finally:
        os.close(ruleset)


def _set_filter(machine: str, program: bytes, flags: int) -> int:
    """What the kernel answered: 0, or with ``TSYNC`` the id of a thread that could not take it."""
    instructions = ctypes.create_string_buffer(program, len(program))
    filter_program = _SockFprog(len(program) // 8, ctypes.addressof(instructions))
    return _call(_ARCHES[machine][2], _SET_MODE_FILTER, flags, ctypes.addressof(filter_program))


def _install_filter(machine: str, *, threads: bool) -> None:
    _set_filter(machine, build_filter(machine, os.getpid(), threads=threads), 0)


def _thread_count() -> int:
    try:
        return len(os.listdir("/proc/self/task"))
    except OSError as exc:
        raise LockError(exc.errno, "cannot count the threads of this process") from exc


def lock(
    request_file: Path | None, *, threads: bool = False, models_dir: Path | None = None
) -> None:
    """Irreversible, for the calling thread and every later one. ``LockError`` when any step
    fails: the caller must exit. ``None``: no file is readable but the code. The process must have
    one thread: neither mechanism reaches another one that already runs."""
    machine = os.uname().machine
    _arch(machine)
    count = _thread_count()
    if count != 1:
        raise LockError(errno.EBUSY, f"the process has {count} threads, not one")
    parent = os.getppid()  # asked now: the filter refuses it
    ctypes.set_errno(0)
    if _prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise LockError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS) failed")
    abi = landlock_abi()
    if abi < 1:
        raise LockError(errno.ENOSYS, "the kernel offers no Landlock")
    _restrict_paths(abi, request_file, models_dir)
    _install_filter(machine, threads=threads)
    _locked.update(abi=abi, parent=parent)


def seal() -> None:
    """After ``lock(threads=True)``, once every thread the child needs has started: the second
    filter, on all of them. Irreversible. ``LockError`` unless the kernel answers exactly 0 (a
    positive answer names a thread that did not take it, and then none did)."""
    machine = os.uname().machine
    answer = _set_filter(machine, build_seal(machine), _FILTER_FLAG_TSYNC)
    if answer != 0:
        raise LockError(errno.ESRCH, f"thread {answer} did not take the second seccomp filter")


def _expect_refusal(probe: Callable[[], object], code: int, what: str) -> None:
    try:
        probe()
    except OSError as exc:
        if exc.errno == code:
            return
        raise LockError(exc.errno, f"{what} failed with another error than expected") from exc
    raise LockError(errno.EPERM, f"{what} was not refused")


def _expect_the_lock(parent: int) -> None:
    """Both mechanisms of ``lock`` refuse a probe to the calling thread."""
    _expect_refusal(lambda: os.kill(parent, 0), errno.ENOSYS, "signalling the parent")
    _expect_refusal(
        lambda: os.close(os.open("/proc/self/status", os.O_RDONLY)),
        errno.EACCES,
        "reading /proc/self/status",
    )


def _expect_the_seal() -> None:
    """The second filter refuses the calling thread a new thread and ``seccomp``."""
    spare = threading.Thread(target=int, daemon=True)
    try:
        spare.start()
    except RuntimeError:
        pass
    else:
        raise LockError(errno.EPERM, "starting a thread after the seal was not refused")
    # a null program: without the second filter the kernel would answer EFAULT
    number = _ARCHES[os.uname().machine][2]
    _expect_refusal(
        lambda: _call(number, _SET_MODE_FILTER, _FILTER_FLAG_TSYNC, 0),
        errno.ENOSYS,
        "another seccomp filter after the seal",
    )


def _prove_the_seal(parent: int) -> None:
    """Start a thread, ``seal``, and have both the old thread and this one show what is refused."""
    sealed = threading.Event()
    seen: list[LockError | None] = []

    def old_thread() -> None:
        sealed.wait()
        try:
            _expect_the_lock(parent)
            _expect_the_seal()
        except LockError as exc:
            seen.append(exc)
        else:
            seen.append(None)

    worker = threading.Thread(target=old_thread, daemon=True)
    try:
        worker.start()
    except RuntimeError as exc:
        raise LockError(errno.EAGAIN, "no thread could be started with threads=True") from exc
    seal()
    sealed.set()
    worker.join()
    if not seen:
        raise LockError(errno.EPERM, "the thread started before the seal did not finish its check")
    if seen[0] is not None:
        raise seen[0]
    _expect_the_seal()


def proof(*, threads: bool = False) -> dict[str, int]:
    """``{"landlock_abi": n}`` after both mechanisms refused a probe; ``LockError`` otherwise.
    With ``threads`` (after ``lock(threads=True)``) it also seals the process and proves that."""
    if not _locked:
        raise LockError(errno.EPERM, "this process was not locked")
    _expect_the_lock(_locked["parent"])
    if threads:
        _prove_the_seal(_locked["parent"])
    return {"landlock_abi": _locked["abi"]}
