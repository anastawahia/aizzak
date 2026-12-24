"""``python -m services.ele_parse``: serve (default), ``inspect``, ``extract`` or ``render``.

``inspect`` is the mode that works OFF the stack: it runs the same limited child over any local
PDF and prints ``{"schema": 1, "summary": ..., "pages": [...]}`` on stdout. The characterization
tool and the pinned test files are built from it, and the owner's samples are inspected with it
on a throwaway container with no network (INC1 section 1.4).

``extract <file.pdf> --pages 1-8 --out DIR`` and ``render <file.pdf> --page N --levels 0,1 --out
DIR`` run the schema-2 operations the same way as the service (limited children -- ``extract``
one per page -- and the frame checked) and write what they return into DIR: one file per part
(``p3.json``, ``p3.epp1``, ``L0/r000c000.png``) and ``frame.json``, the frame header. They too work
off the stack.

Every mode first checks that a child can lock itself (``sandbox.require_lock``). Exit code 78
when it cannot, or when the check itself could not be carried out (the line says which): nothing
is served and no file is read. 2 stays "the file is refused".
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

from services.ele_parse import SERVICE_VERSION, contract, frames, page_runner, sandbox
from services.ele_parse.app import Config, make_server
from services.ele_parse.contract import ContractError

EXIT_NOT_LOCKED: Final = 78  # EX_CONFIG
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


def _run_frame_command(op: str, request: dict[str, object], units: int, out: Path) -> int:
    """Run ``op`` for the local file in ``request`` and write the parts into ``out``.
    ``extract`` runs as the service runs it, one child per page (``page_runner``); ``units`` is
    the number of pages or levels asked for."""
    try:
        if op == "extract":
            pages = cast("list[int]", request["pages"])
            blob = page_runner.extract(Path(str(request["path"])), pages)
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
    render_parser = commands.add_parser("render", help="render one page of one local PDF")
    render_parser.add_argument("pdf", type=Path)
    render_parser.add_argument("--page", type=_page_argument, required=True)
    render_parser.add_argument("--levels", choices=("0,1", "2"), default="0,1")
    render_parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    config = Config.from_env()
    if not _children_can_lock():
        return EXIT_NOT_LOCKED
    if args.command == "extract":
        request: dict[str, object] = {
            "op": "extract",
            "path": str(args.pdf.resolve()),
            "pages": args.pages,
        }
        return _run_frame_command("extract", request, len(args.pages), args.out)
    if args.command == "render":
        levels = [int(level) for level in args.levels.split(",")]
        request = {
            "op": "render",
            "path": str(args.pdf.resolve()),
            "page": args.page,
            "levels": levels,
        }
        return _run_frame_command("render", request, len(levels), args.out)
    if args.command == "inspect":
        try:
            report = inspect_file(args.pdf, config)
        except contract.ContractError as exc:
            sys.stderr.write(f"{exc.code}: {exc.detail}\n")
            return 2
        sys.stdout.write(json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n")
        return 0
    sandbox.forbid_dumping()  # a child of the same user must not reach the server's pipes
    server = make_server(config)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
