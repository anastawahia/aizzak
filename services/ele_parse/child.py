"""The child process: ONE request, then exit (``python -m services.ele_parse.child``).

Reads one JSON object on stdin, writes one on stdout. It runs under the limits ``sandbox.py``
set before ``exec`` (address space, CPU seconds, no file writes, few descriptors), so whatever a
hostile PDF does is bounded to this process.

Schema-2 operations (``extract``, ``render``) answer with a BINARY frame (``frames.py``) instead,
written to the same channel; a refusal is still the JSON ``{"ok": false, ...}``.

Arguments: ``--memory-mb``, ``--cpu-seconds``, ``--nofile``, ``--nproc`` (the limits it applies
to itself first). Request: ``{"op": "open", "path": ...}``, ``{"op": "summary", "path": ...}``,
``{"op": "pages", "path": ..., "first": n, "last": m, "token_sample": k}``, ``{"op": "extract",
"path": ..., "page": n, "outline": bool}`` (ONE page, ``page_runner.py``) or ``{"op": "render",
"path": ..., "page": n, "levels": [...]}``. (The request of ``extract`` will also carry
``recognize`` and ``options`` once the recogniser exists, ``PR-C``; the parent validates them
today and does not pass them on.) Answer: ``{"ok": true, "result": ...}`` or
``{"ok": false, "code": not_pdf|corrupt|encrypted|bad_range, "detail": ...}``. Exit code 3 is
"out of memory"; anything else unexpected is exit 4 with only the exception type on stderr (a
PDF's text never reaches a log).
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import signal
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

from services.ele_parse import SERVICE_VERSION, contract, frames, primitives, sandbox

EXIT_MEMORY = 3
EXIT_FAILED = 4


def _extract(document: Any, request: dict[str, Any]) -> bytes:
    """The frame of ``extract`` for ONE page: its page JSON and its primitive bundle, or, for a
    page past a bound of LLD 3.1.6, a page JSON that says ``too_complex``. Anything else that goes
    wrong ends this child (exit 3 for memory, 4 otherwise), and the parent gives that page its
    verdict (``page_runner.page_parts``); the neighbours run in children of their own."""
    number = int(request["page"])
    count = int(document.page_count)
    if number < 1:
        raise contract.ContractError(422, contract.BAD_RANGE, "a page is an integer from 1")
    if number > count:
        raise contract.ContractError(422, contract.BAD_RANGE, f"the PDF has {count} pages")
    try:
        body, bundle = primitives.extract_page(
            document, number, primitives.ExtractBudget(), outline=bool(request.get("outline"))
        )
    except primitives.TooComplex:
        failed = contract.failed_page(number, contract.TOO_COMPLEX)
        parts = [frames.Part(number, "page_json", f"p{number}.json", failed)]
    else:
        parts = [
            frames.Part(number, "page_json", f"p{number}.json", body),
            frames.Part(number, "primitives", f"p{number}.epp1", bundle),
        ]
    return frames.encode("extract", parts, SERVICE_VERSION)


def _render(document: Any, request: dict[str, Any]) -> bytes:
    render = importlib.import_module("services.ele_parse.render")
    number = int(request["page"])
    count = int(document.page_count)
    if number < 1:
        raise contract.ContractError(422, contract.BAD_RANGE, "a page is an integer from 1")
    if number > count:
        raise contract.ContractError(422, contract.BAD_RANGE, f"the PDF has {count} pages")
    levels = tuple(int(level) for level in request["levels"])
    parts, extra = render.render(document[number - 1], number, levels)
    return frames.encode("render", parts, SERVICE_VERSION, extra)


def _open(document: Any, _request: dict[str, Any]) -> dict[str, Any]:
    """That the file opens, and how many pages it has; no page is touched."""
    return {"ok": True, "result": {"page_count": int(document.page_count)}}


def _summary(document: Any, request: dict[str, Any]) -> dict[str, Any]:
    inspect = importlib.import_module("services.ele_parse.inspect")
    return {"ok": True, "result": inspect.summarize(document)}


def _pages(document: Any, request: dict[str, Any]) -> dict[str, Any]:
    inspect = importlib.import_module("services.ele_parse.inspect")
    pages = inspect.inspect_pages(
        document, int(request["first"]), int(request["last"]), int(request["token_sample"])
    )
    return {"ok": True, "result": {"pages": pages}}


_OPERATIONS: Final[dict[str, Callable[[Any, dict[str, Any]], dict[str, Any] | bytes]]] = {
    "open": _open,
    "summary": _summary,
    "pages": _pages,
    "extract": _extract,
    "render": _render,
}


def handle(request: dict[str, Any]) -> dict[str, Any] | bytes:
    """The pure part: a request in, an answer out (a dict, or a frame for the schema-2
    operations). PyMuPDF is imported here, on first use, which in the child is after ``main``
    has applied the limits."""
    inspect = importlib.import_module("services.ele_parse.inspect")
    try:
        with inspect.open_document(Path(str(request["path"]))) as document:
            operation = _OPERATIONS.get(str(request["op"]))
            if operation is None:
                return {"ok": False, "code": "bad_request", "detail": "unknown op"}
            return operation(document, request)
    except inspect.Rejected as exc:
        return {"ok": False, "code": exc.code, "detail": exc.detail}
    except contract.ContractError as exc:
        return {"ok": False, "code": exc.code, "detail": exc.detail}


def _claim_answer_channel() -> int:
    """Save the real stdout (the JSON answer channel) on a private descriptor and point fd 1 at
    /dev/null, so anything a native library prints (MuPDF writes "error: ..." lines to fd 1)
    can never mix into the answer. Called before PyMuPDF is imported."""
    answer_fd = os.dup(1)
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.close(devnull)
    return answer_fd


def _write_answer(fd: int, answer: dict[str, Any] | bytes) -> None:
    data = (
        answer
        if isinstance(answer, bytes)
        else json.dumps(answer, sort_keys=True, separators=(",", ":")).encode()
    )
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


_ALLOCATION_FAILURE = re.compile(
    r"\b(?:malloc|calloc|realloc|alloc)\b.*\bfailed\b|out of memory", re.I
)


_MAX_CAUSES: Final = 16


def _carries_message(exc: BaseException) -> bool:
    """Whether ``exc`` is of a kind that reports an allocation failure by text: a
    ``RuntimeError`` or ``SystemError`` (what C extensions raise) or any PyMuPDF
    ``FzErrorBase`` (``FzErrorSystem`` is one; it is an ``Exception``, not a ``RuntimeError``)."""
    return isinstance(exc, RuntimeError | SystemError) or any(
        cls.__name__ == "FzErrorBase" for cls in type(exc).__mro__
    )


def is_allocation_failure(exc: BaseException) -> bool:
    """Whether ``exc`` is "out of memory": a ``MemoryError`` anywhere along its ``__cause__`` /
    ``__context__`` chain (a ``SystemError`` raised from one carries it there), or an error of
    MuPDF or of a C extension whose text says an allocation failed (the address-space limit
    refuses ``realloc``; MuPDF writes ``code=2: realloc (N bytes) failed``)."""
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    while pending and len(seen) < _MAX_CAUSES:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, MemoryError):
            return True
        if _carries_message(current) and _ALLOCATION_FAILURE.search(str(current)):
            return True
        pending.extend(e for e in (current.__cause__, current.__context__) if e is not None)
    return False


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ele-parse-child")
    parser.add_argument("--memory-mb", type=int, required=True)
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--nofile", type=int, default=64)
    parser.add_argument("--nproc", type=int, default=0)
    args = parser.parse_args(argv)
    # The limits come first: nothing below touches a PDF or imports PyMuPDF before they hold.
    sandbox.apply_limits(sandbox.Limits(args.memory_mb, args.cpu_seconds, args.nofile, args.nproc))
    # A write to a regular file would raise SIGXFSZ under RLIMIT_FSIZE=0 and kill us; make it
    # an ordinary error instead. Nothing here writes a file anyway (no bytecode, read-only fs).
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    sys.dont_write_bytecode = True
    answer_fd = _claim_answer_channel()
    try:
        request = json.loads(sys.stdin.buffer.read())
        answer = handle(request)
        _write_answer(answer_fd, answer)
    except MemoryError:
        return EXIT_MEMORY
    except Exception as exc:
        if is_allocation_failure(exc):
            return EXIT_MEMORY
        sys.stderr.write(type(exc).__name__)
        return EXIT_FAILED
    return 0


if __name__ == "__main__":
    sys.exit(main())
