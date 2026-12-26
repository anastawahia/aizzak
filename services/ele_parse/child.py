"""The child process: ONE request, then exit (``python -m services.ele_parse.child``).

Reads one JSON object on stdin, writes one on stdout. It first puts itself under the limits of
``sandbox.py`` (address space, CPU seconds, no file writes, few descriptors), then, once it has
read the request, locks itself (``lockdown.py``: it can read the request's file and the code and
nothing else, and cannot signal, start or reach another process); only then is PyMuPDF imported
and the file opened. So whatever a hostile PDF does is bounded to this process. With
``--threads`` it starts what needs threads right after the lock and then seals itself
(``lockdown.seal``: no further thread), still before PyMuPDF is imported.

Schema-2 operations (``extract``, ``render``) answer with a BINARY frame (``frames.py``) instead,
written to the same channel; a refusal is still the JSON ``{"ok": false, ...}``.

Arguments: ``--memory-mb``, ``--cpu-seconds``, ``--nofile``, ``--threads`` (the limits it
applies to itself first; without ``--threads`` it can start none). Request: ``{"op": "lock"}``
(the server's check at start: lock, prove it, answer;
a step that fails is answered ``not_locked`` with its name), ``{"op": "engine", "models_dir":
..., "ocr_threads": n, "detector": bool}`` (the other check at start, with ``--threads``: the
sessions are built under the lock), ``{"op": "open", "path": ...}``,
``{"op": "summary", "path": ...}``, ``{"op": "pages", "path": ..., "first": n, "last": m,
"token_sample": k}``, ``{"op": "extract", "path": ..., "page": n, "outline": bool}`` (ONE page,
``page_runner.py``) or ``{"op": "render", "path": ..., "page": n, "levels": [...]}``. ``extract``
with recognition also carries ``recognize: true``, ``lines``, ``angles``, ``models_dir`` and
``ocr_threads``, and needs ``--threads``. ``{"op": "scan", "path": ..., "page": n, "regions":
[{"id", "box"}], "scan_confidence_factor": f, "models_dir": ..., "ocr_threads": n}`` needs
``--threads`` too and answers JSON (``scan.py``). Answer:
``{"ok": true, "result": ...}`` or ``{"ok": false, "code": not_pdf|corrupt|encrypted|bad_range,
"detail": ...}``. Exit code 3 is
"out of memory"; anything else unexpected is exit 4 with only the exception type on stderr (a
PDF's text never reaches a log).
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import signal
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

from services.ele_parse import (
    SERVICE_VERSION,
    contract,
    frames,
    lockdown,
    models,
    primitives,
    sandbox,
)
from services.ele_parse.contract import is_allocation_failure

EXIT_MEMORY = 3
EXIT_FAILED = 4


def _reader(request: dict[str, Any], engine: Any) -> Callable[..., Any] | None:
    """What reads the drawn text of a page, when the request asks for it."""
    if not request.get("recognize"):
        return None
    if engine is None:  # never answer as if nothing had been asked
        raise RuntimeError("recognition without an engine")
    recognize = importlib.import_module("services.ele_parse.recognize")
    options = recognize.Options.of(request["lines"], request["angles"])
    return lambda table, **room: recognize.read_page(table, engine, options, **room)


def _extract(document: Any, request: dict[str, Any], engine: Any = None) -> bytes:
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
    reader = _reader(request, engine)
    try:
        body, bundle = primitives.extract_page(
            document,
            number,
            primitives.ExtractBudget(),
            outline=bool(request.get("outline")),
            **({} if reader is None else {"reader": reader}),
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


def _scan(document: Any, request: dict[str, Any], engine: Any) -> dict[str, Any]:
    if engine is None:
        raise RuntimeError("a scan without an engine")
    number = int(request["page"])
    count = int(document.page_count)
    if number < 1:
        raise contract.ContractError(422, contract.BAD_RANGE, "a page is an integer from 1")
    if number > count:
        raise contract.ContractError(422, contract.BAD_RANGE, f"the PDF has {count} pages")
    scan = importlib.import_module("services.ele_parse.scan")
    regions = [(str(r["id"]), tuple(float(v) for v in r["box"])) for r in request["regions"]]
    result = scan.scan_page(
        document, number, regions, engine, float(request["scan_confidence_factor"])
    )
    return {"ok": True, "result": result}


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
    "render": _render,
}


def handle(request: dict[str, Any], engine: Any = None) -> dict[str, Any] | bytes:
    """The pure part: a request in, an answer out (a dict, or a frame for the schema-2
    operations). PyMuPDF is imported here, on first use, which in the child is after ``main``
    has applied the limits and locked the process."""
    inspect = importlib.import_module("services.ele_parse.inspect")
    try:
        with inspect.open_document(Path(str(request["path"]))) as document:
            if request["op"] == "extract":
                return _extract(document, request, engine)
            if request["op"] == "scan":
                return _scan(document, request, engine)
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


def _request_file(request: dict[str, Any]) -> Path | None:
    """The one file the request lets the child read."""
    return Path(str(request["path"])) if "path" in request else None


def _reads(request: dict[str, Any]) -> bool:
    """Whether the request runs the models: ``extract`` with ``recognize``, and ``scan``."""
    return bool(request.get("recognize")) or request.get("op") == "scan"


def _load_engine(request: dict[str, Any]) -> Any:
    """Where a child with ``--threads`` starts all its threads: after ``lock``, before ``seal``,
    and before any byte of the request's file is read. NumPy and ONNX Runtime are imported here
    and nowhere earlier. ``None`` when the request needs no engine; a ``scan`` needs the
    detector too."""
    if not _reads(request):
        return None
    recognize = importlib.import_module("services.ele_parse.recognize")
    return recognize.load(
        Path(str(request["models_dir"])),
        int(request["ocr_threads"]),
        detector=request.get("op") == "scan",
    )


def _models_dir(request: dict[str, Any]) -> dict[str, Path]:
    """The extra argument of ``lock`` for a child that recognises: its models are readable."""
    return {"models_dir": Path(str(request["models_dir"]))} if _reads(request) else {}


def _check_lock(request: dict[str, Any], *, threads: bool) -> dict[str, Any]:
    """The answer to op ``lock``: the proof, or which step failed. No PDF is ever opened for
    it, so the words are this code's and the kernel's (``sandbox.require_lock`` prints them)."""
    try:
        lockdown.lock(_request_file(request), threads=threads)
        return {"ok": True, "result": lockdown.proof(threads=threads)}
    except lockdown.LockError as exc:
        return {"ok": False, "code": sandbox.NOT_LOCKED, "detail": lockdown.describe(exc)}


def _check_engine(request: dict[str, Any]) -> dict[str, Any]:
    """The answer to op ``engine``, the server's check at start: lock, build the sessions, seal.
    No PDF is opened. A model or list that does not fit is ``bad_engine``; a library that cannot
    be imported ``no_engine``. Anything else ends this child, as for a page."""
    directory = Path(str(request["models_dir"]))
    try:
        lockdown.lock(None, threads=True, models_dir=directory)
        recognize = importlib.import_module("services.ele_parse.recognize")
        recognize.load(directory, int(request["ocr_threads"]), detector=bool(request["detector"]))
        lockdown.seal()
    except lockdown.LockError as exc:
        return {"ok": False, "code": sandbox.NOT_LOCKED, "detail": lockdown.describe(exc)}
    except models.ModelsError as exc:
        return {"ok": False, "code": sandbox.BAD_ENGINE, "detail": str(exc)}
    except ImportError as exc:
        detail = f"cannot import {exc.name or 'a library of the recogniser'}"
        return {"ok": False, "code": sandbox.NO_ENGINE, "detail": detail}
    except Exception as exc:
        # ONNX Runtime's own refusal of the bytes of a model (their hash did match)
        refused = type(exc).__module__.partition(".")[0] == "onnxruntime"
        if is_allocation_failure(exc) or not refused:
            raise
        detail = f"onnxruntime refuses a model ({type(exc).__name__})"
        return {"ok": False, "code": sandbox.BAD_ENGINE, "detail": detail}
    return {"ok": True}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ele-parse-child")
    parser.add_argument("--memory-mb", type=int, required=True)
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--nofile", type=int, default=64)
    parser.add_argument("--threads", action="store_true")
    args = parser.parse_args(argv)
    # The limits come first: nothing below touches a PDF or imports PyMuPDF before they hold.
    sandbox.apply_limits(
        sandbox.Limits(args.memory_mb, args.cpu_seconds, args.nofile, args.threads)
    )
    # A write to a regular file would raise SIGXFSZ under RLIMIT_FSIZE=0 and kill us; make it
    # an ordinary error instead. Nothing here writes a file anyway (no bytecode, read-only fs).
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    sys.dont_write_bytecode = True
    answer_fd = _claim_answer_channel()
    try:
        request = json.loads(sys.stdin.buffer.read())  # the parent's JSON, no byte of a PDF
        answer: dict[str, Any] | bytes
        if request.get("op") == "lock":
            answer = _check_lock(request, threads=args.threads)
        elif request.get("op") == "engine":
            answer = _check_engine(request)
        else:
            readable = _models_dir(request) if args.threads else {}
            lockdown.lock(_request_file(request), threads=args.threads, **readable)
            engine = None
            if args.threads:
                engine = _load_engine(request)
                lockdown.seal()
            answer = handle(request) if engine is None else handle(request, engine)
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
