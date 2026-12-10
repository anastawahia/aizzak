"""The child process: ONE request, then exit (``python -m services.ele_parse.child``).

Reads one JSON object on stdin, writes one on stdout. It runs under the limits ``sandbox.py``
set before ``exec`` (address space, CPU seconds, no file writes, few descriptors), so whatever a
hostile PDF does is bounded to this process.

Schema-2 operations (``extract``, ``render``) answer with a BINARY frame (``frames.py``) instead,
written to the same channel; a refusal is still the JSON ``{"ok": false, ...}``.

Arguments: ``--memory-mb``, ``--cpu-seconds``, ``--nofile`` (the limits it applies to itself
first). Request: ``{"op": "summary", "path": ...}`` or ``{"op": "pages", "path": ..., "first": n,
"last": m, "token_sample": k}``, ``{"op": "extract", "path": ..., "pages": [n, ...]}`` or
``{"op": "render", "path": ..., "page": n, "levels": [...]}``. (The request of ``extract`` will
also carry ``recognize`` and ``options`` once the recogniser exists, ``PR-C``; the parent
validates them today and does not pass them on.) Answer: ``{"ok": true, "result": ...}`` or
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
    """The frame of ``extract``: for each page, its page JSON and its primitive bundle; a page
    past a bound of LLD 3.1.6 comes back as a page JSON that says so, a page that could not be
    read at all as one that says ``parse_error``, and their neighbours are unaffected. A
    memory failure is not a verdict on a page: it ends the request (507)."""
    count = int(document.page_count)
    numbers = [int(n) for n in request["pages"]]
    if not numbers or numbers[0] < 1:
        raise contract.ContractError(422, contract.BAD_RANGE, "a page is an integer from 1")
    if numbers[-1] > count:
        raise contract.ContractError(422, contract.BAD_RANGE, f"the PDF has {count} pages")
    budget = primitives.ExtractBudget()
    parts: list[frames.Part] = []
    # the frame is the header, its magic and length, and the parts: reserve all but the parts
    room = frames.MAX_EXTRACT_ANSWER - frames.MAX_HEADER_BYTES - len(frames.MAGIC) - 4
    for position, number in enumerate(numbers):
        verdict = contract.TOO_COMPLEX
        try:
            body, bundle = primitives.extract_page(document, number, budget, outline=position == 0)
            if len(body) + len(bundle) > room:
                raise primitives.TooComplex("answer")
        except primitives.TooComplex:
            pass
        except MemoryError:
            raise
        except Exception as exc:
            if is_allocation_failure(exc):
                raise
            verdict = contract.PARSE_ERROR
        else:
            room -= len(body) + len(bundle)
            parts.append(frames.Part(number, "page_json", f"p{number}.json", body))
            parts.append(frames.Part(number, "primitives", f"p{number}.epp1", bundle))
            continue
        failed = primitives.failed_page(number, verdict)
        room -= len(failed)
        parts.append(frames.Part(number, "page_json", f"p{number}.json", failed))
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
    args = parser.parse_args(argv)
    # The limits come first: nothing below touches a PDF or imports PyMuPDF before they hold.
    sandbox.apply_limits(sandbox.Limits(args.memory_mb, args.cpu_seconds, args.nofile))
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
