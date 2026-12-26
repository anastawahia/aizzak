"""What the tests of the ``ele-parse`` child's lock share (PR-B3; moved here by CR-5).

A probe is Python source that runs inside a real child of ``child.main``: the lock cannot be
undone, so nothing is ever locked in the pytest process itself.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
from collections.abc import Sequence
from typing import Any, Final

from services.ele_parse import sandbox

_LIMITS: Final = ("--memory-mb", "1024", "--cpu-seconds", "30")

# ---------------------------------------------------------------------- what runs in the child
_PRELUDE: Final = """
import ctypes, errno, fcntl, json, mmap, os, resource, signal, socket, struct, sys, threading, time
from services.ele_parse import child, lockdown, sandbox

libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.argtypes = [ctypes.c_long] * 7
libc.syscall.restype = ctypes.c_long
libc.prctl.argtypes = [ctypes.c_int] + [ctypes.c_ulong] * 4
ARM = os.uname().machine == "aarch64"


def nr(x86, arm):
    return arm if ARM else x86


def text(value):
    return ctypes.create_string_buffer(os.fsencode(value))


def raw(number, *args):
    values = [ctypes.addressof(a) if isinstance(a, ctypes.Array) else a for a in args]
    ctypes.set_errno(0)
    result = libc.syscall(number, *values, *[0] * (6 - len(values)))
    if result < 0:
        raise OSError(ctypes.get_errno(), "refused")
    return result


def spawn(number, *args):
    if raw(number, *args) == 0:  # a new process that should not exist: it leaves at once
        os._exit(0)


def attempt(action):
    try:
        action()
    except OSError as exc:
        return errno.errorcode.get(exc.errno, str(exc.errno))
    except RuntimeError:
        return "RuntimeError"
    return "OK"


def outcomes(actions):
    return {name: attempt(action) for name, action in actions.items()}


def read(path):
    with open(path, "rb", buffering=0) as handle:
        handle.read(5)


def use(flags, path):
    os.close(os.open(path, flags, 0o600))
"""

_UNLOCKED: Final = "lockdown.lock = lambda *args, **kwargs: None\nlockdown.seal = lambda: None\n"
# a made-up engine for the recognising child: ``.venv`` has no ONNX Runtime
_ENGINE_STUB: Final = """
def engine(request):
    if not (request.get("recognize") or request["op"] == "scan"):
        return None
    from services.ele_parse import recognize

    class Detector:
        def get_inputs(self):
            return [type("Input", (), {"name": "x"})()]

        def run(self, outputs, feed):
            import numpy as np

            return [np.zeros_like(feed["x"][:, :1])]

    class Session:
        def get_inputs(self):
            return [type("Input", (), {"name": "x"})()]

        def run(self, outputs, feed):
            import numpy as np

            batch = feed["x"]
            return [np.zeros((len(batch), batch.shape[3] // 8, 4), dtype=np.float32)]

    return recognize.Engine(Session(), "AB", Detector())


child._load_engine = engine
"""


def _python(
    program: str, request: object, *, args: Sequence[str] = (), timeout: float = 60
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-c", program, *args],
        input=json.dumps(request).encode(),
        capture_output=True,
        cwd=sandbox.ROOT,
        env=sandbox.child_env(),
        start_new_session=True,
        timeout=timeout,
        check=False,
    )


def _probe(
    probes: str,
    request: dict[str, Any],
    *,
    unlocked: bool = False,
    threads: bool = False,
    before: str = "",
) -> dict[str, Any]:
    """What ``probes(request)`` found inside a child that ran ``child.main``."""
    argv = [*_LIMITS, *(["--threads"] if threads else [])]
    program = (
        _PRELUDE
        + probes
        + "\nchild.handle = lambda request: {'ok': True, 'result': probes(request)}\n"
        + (_UNLOCKED if unlocked else "")
        + before
        + f"sys.exit(child.main({argv!r}))\n"
    )
    done = _python(program, request)
    assert done.returncode == 0, done.stderr.decode()
    result: dict[str, Any] = json.loads(done.stdout)["result"]
    return result


def _start_victim() -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])


def _requests(path: str) -> dict[str, dict[str, Any]]:
    return {
        "open": {"op": "open", "path": path},
        "summary": {"op": "summary", "path": path},
        "pages": {"op": "pages", "path": path, "first": 1, "last": 2, "token_sample": 50},
        "extract": {"op": "extract", "path": path, "page": 1, "outline": True},
        "extract_ocr": {
            "op": "extract",
            "path": path,
            "page": 1,
            "outline": True,
            "recognize": True,
            "lines": {},
            "angles": [0, 90],
            "models_dir": "/nonexistent-models",
            "ocr_threads": 2,
        },
        "render": {"op": "render", "path": path, "page": 1, "levels": [0, 1]},
        "scan": {
            "op": "scan",
            "path": path,
            "page": 1,
            "regions": [{"id": "whole", "box": [0, 0, 842, 595]}],
            "scan_confidence_factor": 0.8,
            "models_dir": "/nonexistent-models",
            "ocr_threads": 2,
        },
    }


def _child_argv(request: dict[str, Any]) -> list[str]:
    """The limits of ``child.main`` for ``request``: a child that runs models has threads."""
    reads = request.get("recognize") or request["op"] == "scan"
    threads = ["--threads"] if reads else []
    return ["--memory-mb", "1280", "--cpu-seconds", "60", *threads]


def _output(request: dict[str, Any], *, unlocked: bool) -> bytes:
    program = (
        "import sys; from services.ele_parse import child, lockdown\n"
        + _ENGINE_STUB
        + (_UNLOCKED if unlocked else "")
        + f"sys.exit(child.main({_child_argv(request)!r}))\n"
    )
    done = _python(program, request)
    assert done.returncode == 0 and done.stderr == b"", done.stderr.decode()
    return done.stdout


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])
