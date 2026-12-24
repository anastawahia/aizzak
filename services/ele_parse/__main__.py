"""``python -m services.ele_parse``: serve (default), ``inspect``, ``extract``, ``scan`` or
``render``.

``inspect`` is the mode that works OFF the stack: it runs the same limited child over any local
PDF and prints ``{"schema": 1, "summary": ..., "pages": [...]}`` on stdout. The characterization
tool and the pinned test files are built from it, and the owner's samples are inspected with it
on a throwaway container with no network (INC1 section 1.4).

``extract <file.pdf> --pages 1-8 --out DIR [--recognize] [--options FILE]`` and
``render <file.pdf> --page N --levels 0,1 --out DIR`` run the schema-2 operations the same way as
the service (limited children -- ``extract`` one per page -- and the frame checked) and write what
they return into DIR: one file per part (``p3.json``, ``p3.epp1``, ``L0/r000c000.png``) and
``frame.json``, the frame header. They too work off the stack.

``scan <file.pdf> --page N --regions FILE [--options FILE] --out DIR`` reads the regions of
``FILE`` (the ``regions`` list of the request) and writes the answer to ``DIR/scan.json``: text
read from a drawing goes to a file, never to stdout, which a container keeps as its log.

Every mode first checks that a child can lock itself (``sandbox.require_lock``). Exit code 78
when it cannot, or when the check itself could not be carried out (the line says which): nothing
is served and no file is read; 78 too for a setting outside its range. 65 when ``models.json`` of
the models directory is wrong (``models.py``); no ``models.json`` is not a fault. With models,
serving also builds their sessions in one locked child first (``sandbox.require_engine``): 65
when a model or character list does not fit, 78 when that could not be checked or a library is
missing. 2 stays "the file is refused".
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final, cast

from services.ele_parse import SERVICE_VERSION, contract, frames, models, sandbox
from services.ele_parse.app import Config, ConfigError, extract_pages, make_server, scan_page
from services.ele_parse.contract import ContractError

EXIT_NOT_LOCKED: Final = 78  # EX_CONFIG
EXIT_BAD_MODELS: Final = 65  # EX_DATAERR
_MAX_OPTIONS_BYTES: Final = contract.MAX_BODY_BYTES_V2
# the name an options file is checked under: the request's own is a path of the stage volume
_ANY_FILE: Final = "00000000-0000-0000-0000-000000000000/00000000-0000-0000-0000-000000000000.pdf"
_CHUNK_PAGES = 200
_RANGE_FAILURES = {(504, "timeout"): "parse_timeout", (507, "memory_limit"): "memory_limit"}


def _failure_reason(exc: contract.ContractError) -> str | None:
    """The stage reason of a range that failed in a way the worker retries page by page
    (timeout, memory limit, parse error); ``None`` for any other refusal."""
    if (exc.status, exc.code) in _RANGE_FAILURES:
        return _RANGE_FAILURES[(exc.status, exc.code)]
    return "parse_error" if (exc.status, exc.code) == (500, "parse_error") else None


def _inspect_range(
    absolute: str,
    first: int,
    last: int,
    config: Config,
    limits: sandbox.Limits,
    failed: list[dict[str, object]],
) -> list[object]:
    """The signals of ``first..last``. A range that fails (or leaves a page out) is asked again
    page by page, as the worker does (NFR-REL-01): only the page that fails is lost, and it is
    listed in ``failed`` with its reason."""
    try:
        result = sandbox.run_child(
            {
                "op": "pages",
                "path": absolute,
                "first": first,
                "last": last,
                "token_sample": config.token_sample,
            },
            timeout_s=config.timeout_for(last - first + 1),
            limits=limits,
        )
    except contract.ContractError as exc:
        reason = _failure_reason(exc)
        if reason is None:
            raise
        if first == last:
            failed.append({"page_no": first, "reason": reason})
            return []
        pages: list[object] = []
        for number in range(first, last + 1):
            pages.extend(_inspect_range(absolute, number, number, config, limits, failed))
        return pages
    found: list[object] = list(result["pages"])
    got = {page["page_no"] for page in found if isinstance(page, dict)}
    # a page the child left out (its signals did not fit the contract's bound) is a page that
    # failed to parse
    failed.extend(
        {"page_no": n, "reason": "parse_error"} for n in range(first, last + 1) if n not in got
    )
    return found


def inspect_file(path: Path, config: Config) -> dict[str, object]:
    """The whole inspection of ``path``: summary, then every page in ranges of 200, each in
    its own limited child. ``failed_pages`` lists the pages that could not be read (the worker
    records them ``failed`` and leaves them out of the evidence, as this report does)."""
    absolute = str(path.resolve())
    limits = sandbox.Limits(config.memory_mb, sandbox.cpu_seconds_for(config.range_timeout_s))
    summary = sandbox.run_child(
        {"op": "summary", "path": absolute},
        timeout_s=config.page_timeout_s,
        limits=limits,
    )
    pages: list[object] = []
    failed: list[dict[str, object]] = []
    count = int(summary["page_count"])
    for first in range(1, count + 1, _CHUNK_PAGES):
        last = min(first + _CHUNK_PAGES - 1, count)
        pages.extend(_inspect_range(absolute, first, last, config, limits, failed))
    report: dict[str, object] = {"schema": contract.SCHEMA, "summary": summary, "pages": pages}
    if failed:
        report["failed_pages"] = failed
    return report


def _pages_argument(text: str) -> list[int]:
    """``3`` or ``1-8`` or ``1,3,5``: ascending page numbers, validated like the request of the
    service (1 to 8 pages, each from 1). The range is checked before it is expanded."""
    numbers: set[int] = set()
    for piece in text.split(","):
        low_text, _dash, high_text = piece.partition("-")
        try:
            low, high = int(low_text), int(high_text or low_text)
            if high < low or high - low + 1 > contract.MAX_EXTRACT_PAGES:
                raise ContractError(422, contract.BAD_RANGE, "bad range")
            numbers.update(range(low, high + 1))
            if len(numbers) > contract.MAX_EXTRACT_PAGES:
                raise ContractError(422, contract.BAD_RANGE, "too many pages")
        except (ValueError, ContractError):
            raise argparse.ArgumentTypeError(
                f"pages are 1 to {contract.MAX_EXTRACT_PAGES} page numbers from 1, e.g. 1-8"
            ) from None
    try:
        return list(contract.check_pages(sorted(numbers)))
    except ContractError as exc:
        raise argparse.ArgumentTypeError(exc.detail) from None


def _page_argument(text: str) -> int:
    try:
        return contract.page_number(int(text))
    except (ValueError, ContractError):
        raise argparse.ArgumentTypeError("a page is an integer from 1") from None


def _write_part(out: Path, name: str, data: bytes) -> None:
    """Write one part under ``out``. Each directory of its name below ``out`` is created and
    opened relative to the descriptor of its parent, without following a link, and the file is
    opened in the last one the same way: a symbolic link anywhere in the way, even one put there
    while this runs, is refused, never followed (``out`` itself is the operator's choice)."""
    segments = name.split("/")
    if not name or name.startswith("/") or any(part in ("", ".", "..") for part in segments):
        raise OSError("a part name is not a plain relative path")
    directory = os.open(out, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for segment in segments[:-1]:
            with contextlib.suppress(FileExistsError):
                os.mkdir(segment, dir_fd=directory)
            below = os.open(segment, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = below
        descriptor = os.open(
            segments[-1],
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
            0o644,
            dir_fd=directory,
        )
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
    finally:
        os.close(directory)


def _json_file(path: Path, what: str) -> object:
    """The JSON of an ``--options`` or ``--regions`` file, at most the size of a request."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(_MAX_OPTIONS_BYTES + 1)
        if len(raw) > _MAX_OPTIONS_BYTES:
            raise ContractError(400, "bad_request", f"the {what} file is too big")
        found: object = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        raise ContractError(400, "bad_request", f"the {what} file is not JSON") from None
    return found


def _extract_request(
    pages: list[int], recognize: bool, options: Path | None
) -> contract.ExtractRequest:
    """The request of the command, validated as the service validates its own: ``options`` is a
    file holding the ``options`` object of ``extract``."""
    chosen: object = {} if options is None else _json_file(options, "options")
    body = {"file": _ANY_FILE, "pages": pages, "recognize": recognize, "options": chosen}
    return contract.parse_extract(body)


def _run_frame_command(
    op: str, request: dict[str, object], units: int, out: Path, config: Config | None = None
) -> int:
    """Run ``op`` for the local file in ``request`` and write the parts into ``out``.
    ``extract`` runs as the service runs it, one child per page (``page_runner``); ``units`` is
    the number of pages or levels asked for."""
    try:
        if op == "extract":
            config = config or Config.from_env()
            asked = _extract_request(
                cast("list[int]", request["pages"]),
                bool(request.get("recognize")),
                cast("Path | None", request.get("options")),
            )
            if asked.recognize and models.verify(config.models_dir) is None:
                raise ContractError(
                    503, contract.RECOGNIZER_UNAVAILABLE, "no text recogniser is installed"
                )
            blob = extract_pages(Path(str(request["path"])), asked, config)
            answer_bytes = frames.MAX_EXTRACT_ANSWER
        else:
            limits = sandbox.OP_LIMITS[op]
            timeout_s = limits.timeout_for(units)
            blob = sandbox.run_child_frame(
                request,
                timeout_s=timeout_s,
                limits=limits.limits_for(timeout_s),
                answer_bytes=limits.answer_bytes,
            )
            answer_bytes = limits.answer_bytes
        frame = frames.decode(blob, max_bytes=answer_bytes, op=op)
        if any(part.name == "frame.json" for part in frame.parts):
            raise frames.FrameError("a part is named like the header file")
        out.mkdir(parents=True, exist_ok=True)
        _write_part(out, "frame.json", json.dumps(frame.header, sort_keys=True, indent=1).encode())
        for part in frame.parts:
            _write_part(out, part.name, part.data)
    except (contract.ContractError, frames.FrameError) as exc:
        detail = exc.detail if isinstance(exc, contract.ContractError) else str(exc)
        sys.stderr.write(f"{getattr(exc, 'code', 'bad_frame')}: {detail}\n")
        return 2
    except models.ModelsError as exc:
        sys.stderr.write(f"bad_models: {exc}\n")
        return EXIT_BAD_MODELS
    except OSError as exc:
        sys.stderr.write(f"cannot_write: {type(exc).__name__}\n")
        return 2
    return 0


def _scan_command(args: argparse.Namespace, config: Config) -> int:
    try:
        body = {
            "file": _ANY_FILE,
            "page": args.page,
            "regions": _json_file(args.regions, "regions"),
            "options": {} if args.options is None else _json_file(args.options, "options"),
        }
        asked = contract.parse_scan(body)
        found = models.verify(config.models_dir)
        if found is None or found.detector is None:
            raise ContractError(
                503, contract.RECOGNIZER_UNAVAILABLE, "no text detector is installed"
            )
        result = scan_page(args.pdf.resolve(), asked, config)
        args.out.mkdir(parents=True, exist_ok=True)
        data = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
        _write_part(args.out, "scan.json", data)
    except contract.ContractError as exc:
        sys.stderr.write(f"{exc.code}: {exc.detail}\n")
        return 2
    except models.ModelsError as exc:
        sys.stderr.write(f"bad_models: {exc}\n")
        return EXIT_BAD_MODELS
    except OSError as exc:
        sys.stderr.write(f"cannot_write: {type(exc).__name__}\n")
        return 2
    return 0


def _children_can_lock() -> bool:
    """``sandbox.require_lock``, with its one line on stderr."""
    try:
        abi = sandbox.require_lock()
    except sandbox.LockUnavailable as exc:
        # a check that was not carried out is load, not a verdict on the host
        said = (
            "could not check that children can be locked"
            if isinstance(exc, sandbox.LockUnchecked)
            else "children cannot be locked"
        )
        sys.stderr.write(f"ele-parse {SERVICE_VERSION}: {said}: {exc}\n")
        return False
    sys.stderr.write(f"ele-parse: children are locked (landlock abi {abi})\n")
    sys.stderr.flush()
    return True


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m services.ele_parse")
    commands = parser.add_subparsers(dest="command")
    inspect_parser = commands.add_parser("inspect", help="inspect one local PDF, JSON on stdout")
    inspect_parser.add_argument("pdf", type=Path)
    extract_parser = commands.add_parser("extract", help="extract pages of one local PDF")
    extract_parser.add_argument("pdf", type=Path)
    extract_parser.add_argument("--pages", type=_pages_argument, required=True)
    extract_parser.add_argument("--out", type=Path, required=True)
    extract_parser.add_argument("--recognize", action="store_true", help="read drawn text")
    extract_parser.add_argument("--options", type=Path, help="JSON: the request's options")
    scan_parser = commands.add_parser("scan", help="scan regions of one page of one local PDF")
    scan_parser.add_argument("pdf", type=Path)
    scan_parser.add_argument("--page", type=_page_argument, required=True)
    scan_parser.add_argument("--regions", type=Path, required=True, help="JSON: [{id, box}]")
    scan_parser.add_argument("--options", type=Path, help="JSON: the request's options")
    scan_parser.add_argument("--out", type=Path, required=True)
    render_parser = commands.add_parser("render", help="render one page of one local PDF")
    render_parser.add_argument("pdf", type=Path)
    render_parser.add_argument("--page", type=_page_argument, required=True)
    render_parser.add_argument("--levels", choices=("0,1", "2"), default="0,1")
    render_parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        config = Config.from_env()
    except ConfigError as exc:
        sys.stderr.write(f"ele-parse {SERVICE_VERSION}: bad configuration: {exc}\n")
        return EXIT_NOT_LOCKED
    if not _children_can_lock():
        return EXIT_NOT_LOCKED
    if args.command in ("extract", "render"):
        return _frame_command(args, config)
    if args.command == "scan":
        return _scan_command(args, config)
    if args.command == "inspect":
        return _inspect_command(args.pdf, config)
    return _serve(config)


def _frame_command(args: argparse.Namespace, config: Config) -> int:
    if args.command == "extract":
        request: dict[str, object] = {
            "op": "extract",
            "path": str(args.pdf.resolve()),
            "pages": args.pages,
            "recognize": args.recognize,
            "options": args.options,
        }
        return _run_frame_command("extract", request, len(args.pages), args.out, config)
    levels = [int(level) for level in args.levels.split(",")]
    request = {
        "op": "render",
        "path": str(args.pdf.resolve()),
        "page": args.page,
        "levels": levels,
    }
    return _run_frame_command("render", request, len(levels), args.out, config)


def _inspect_command(pdf: Path, config: Config) -> int:
    try:
        report = inspect_file(pdf, config)
    except contract.ContractError as exc:
        sys.stderr.write(f"{exc.code}: {exc.detail}\n")
        return 2
    sys.stdout.write(json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n")
    return 0


def _require_engine(config: Config) -> None:
    """With models installed, one locked child must build their sessions."""
    found = models.verify(config.models_dir)
    if found is not None:
        sandbox.require_engine(
            config.models_dir,
            threads=config.ocr_threads,
            detector=found.detector is not None,
            memory_mb=config.ocr_memory_mb,
        )


def _serve(config: Config) -> int:
    sandbox.forbid_dumping()  # a child of the same user must not reach the server's pipes
    try:
        _require_engine(config)  # before the port opens
        server = make_server(config)
    except models.ModelsError as exc:
        sys.stderr.write(f"ele-parse {SERVICE_VERSION}: bad models: {exc}\n")
        return EXIT_BAD_MODELS
    except sandbox.EngineUnchecked as exc:
        sys.stderr.write(f"ele-parse {SERVICE_VERSION}: could not check the recogniser: {exc}\n")
        return EXIT_NOT_LOCKED
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
