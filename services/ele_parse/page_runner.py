"""``extract`` in the parent: the file opened in one child, then one child per page (LLD 3.1.1).

The parent opens no PDF, decompresses nothing and parses no page JSON. It asks a short ``open``
child for the page count (the only child whose refusal fails the whole request), then one
``extract`` child for each page, one at a time, so a request never runs more than one child. What
a page child does is a verdict on ITS page and nothing else: a crash, a timeout, running out of
memory or an answer that is not exactly what was asked (``page_parts``) leaves its neighbours
untouched. The parts that were accepted are encoded again here, so no header field a child wrote
reaches the client.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from services.ele_parse import SERVICE_VERSION, contract, frames, sandbox

PAGE_ANSWER_BYTES: Final = sandbox.PAGE_ANSWER_BYTES
_BUNDLE_MAGIC: Final = b"EPP1"  # ``primitives.MAGIC``; this module must not import PyMuPDF
# room kept for the verdict of each page still to come, so that one always fits
_VERDICT_ROOM: Final = 64
_VERDICTS: Final[Mapping[sandbox.Outcome, str]] = {
    sandbox.Outcome.TIMEOUT: contract.TIMEOUT,
    sandbox.Outcome.MEMORY: contract.MEMORY_LIMIT,
    sandbox.Outcome.CRASHED: contract.CRASHED,
    sandbox.Outcome.REFUSED: contract.PARSE_ERROR,  # one page's child cannot refuse the file
    sandbox.Outcome.FAILED: contract.PARSE_ERROR,
}

Runner = Callable[..., sandbox.ChildResult]


def file_identity(path: Path) -> tuple[int, int, int, int, int] | None:
    """What tells one version of the staged file from another; ``None`` when it is gone."""
    try:
        found = os.stat(path)
    except OSError:
        return None
    # ctime too: a writer can put the old mtime back, never the old ctime
    return found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns, found.st_ctime_ns


def check_unchanged(path: Path, before: tuple[int, int, int, int, int] | None) -> None:
    """503 ``source_changed`` when the file at ``path`` is no longer the one ``before`` names.

    Also asked before a refusal stands: a locked child may read only the file that was there when
    it locked itself, so one replaced right after reads to it as damaged (a permanent 422)."""
    if file_identity(path) != before:
        raise contract.ContractError(
            503, contract.SOURCE_CHANGED, "the file changed while it was read"
        )


def _page_count(opened: sandbox.ChildResult) -> int:
    """The page count of the ``open`` child, or the ``ContractError`` that fails the request."""
    sandbox.raise_for(opened)
    try:
        answer = json.loads(opened.stdout)
    except (ValueError, RecursionError):
        answer = None
    result = answer.get("result") if isinstance(answer, dict) else None
    count = result.get("page_count") if isinstance(result, dict) else None
    if not isinstance(answer, dict) or answer.get("ok") is not True:
        count = None
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise contract.ContractError(500, "parse_error", "the child sent no page count")
    return count


def _verdict(number: int, verdict: str) -> tuple[frames.Part, ...]:
    data = contract.failed_page(number, verdict)
    return (frames.Part(number, "page_json", f"p{number}.json", data),)


def page_parts(number: int, result: sandbox.ChildResult) -> tuple[frames.Part, ...]:
    """The parts page ``number`` puts in the answer. A child that ended well must have written
    exactly the page JSON and the bundle of THIS page, or the ``too_complex`` record of it, byte
    for byte; anything else it wrote is ``parse_error``. Never raises for what a child did."""
    if result.outcome is not sandbox.Outcome.OK:
        return _verdict(number, _VERDICTS[result.outcome])
    try:
        frame = frames.decode(result.stdout, max_bytes=PAGE_ANSWER_BYTES, op="extract")
    except Exception:  # whatever a hostile header makes of the reader is this page's fault
        return _verdict(number, contract.PARSE_ERROR)
    shape = tuple((part.page, part.kind, part.name) for part in frame.parts)
    page_json = (number, "page_json", f"p{number}.json")
    bundle = (number, "primitives", f"p{number}.epp1")
    if shape == (page_json, bundle) and frame.parts[1].data.startswith(_BUNDLE_MAGIC):
        return frame.parts
    if shape == (page_json,) and frame.parts[0].data == contract.failed_page(
        number, contract.TOO_COMPLEX
    ):
        return frame.parts
    return _verdict(number, contract.PARSE_ERROR)


def extract(
    path: Path,
    pages: Sequence[int],
    *,
    op: str = "extract",
    options: Mapping[str, Any] | None = None,
    limits: Mapping[str, sandbox.OpLimits] = sandbox.OP_LIMITS,
    cancelled: Callable[[], bool] | None = None,
    run: Runner = sandbox.run,
) -> bytes:
    """The ``EPF1`` frame of ``pages`` (ascending, already validated) of the file at ``path``.

    ``contract.ContractError`` when the whole request fails: the file cannot be opened (422, or
    504/507/500 from the ``open`` child), a page past its end (422 ``bad_range``) or a file that
    changed while it was read (503 ``source_changed``). ``sandbox.Cancelled`` when ``cancelled``
    says the client left. ``op`` names the limits of a page child; ``options`` is what its
    request carries besides the file and the page. A page's wall is the operation's page wall plus
    the time the file took to open; a page that no longer fits in the range cap, or whose parts no
    longer fit in the answer, or whose child could not be started, is ``not_attempted`` (the first
    page is always attempted and always fits). A request of one page whose child cannot start
    fails instead (``sandbox.NotStarted``, 503 ``busy``)."""
    started = time.monotonic()
    identity = file_identity(path)
    if identity is None:
        raise contract.ContractError(404, "not_found", "no such staged file")

    def child(request: dict[str, Any], limit: sandbox.OpLimits, wall: float) -> sandbox.ChildResult:
        if cancelled is not None and cancelled():
            raise sandbox.Cancelled
        return run(
            request,
            timeout_s=wall,
            limits=limit.limits_for(wall),
            answer_bytes=limit.answer_bytes,
            cancelled=cancelled,
        )

    opening = limits["open"]
    opened = child({"op": "open", "path": str(path)}, opening, opening.page_wall_s)
    if opened.outcome is sandbox.Outcome.REFUSED:
        check_unchanged(path, identity)
    count = _page_count(opened)
    if pages[-1] > count:  # the same status, code and fixed text as a child's refusal
        sandbox.raise_for(sandbox.ChildResult(sandbox.Outcome.REFUSED, code=contract.BAD_RANGE))

    page_op = limits[op]
    wall = page_op.page_wall_s + min(opened.elapsed_s, opening.page_wall_s)
    # the frame is its magic and length, the header and the parts: reserve all but the parts
    room = frames.MAX_EXTRACT_ANSWER - frames.MAX_HEADER_BYTES - len(frames.MAGIC) - 4
    parts: list[frames.Part] = []
    for position, number in enumerate(pages):
        if position and time.monotonic() - started + wall > page_op.range_cap_s:
            found = _verdict(number, contract.NOT_ATTEMPTED)
        else:
            request = {
                **(options or {}),
                "op": "extract",
                "path": str(path),
                "page": number,
                "outline": position == 0,
            }
            try:
                found = page_parts(number, child(request, page_op, wall))
            except sandbox.NotStarted:
                if len(pages) == 1:  # nothing to keep: 503 ``busy``, the caller may try again
                    raise
                # the pages already read are not lost with this one
                found = _verdict(number, contract.NOT_ATTEMPTED)
            later = len(pages) - position - 1
            if sum(len(part.data) for part in found) > room - _VERDICT_ROOM * later:
                found = _verdict(number, contract.NOT_ATTEMPTED)
        room -= sum(len(part.data) for part in found)
        parts.extend(found)
    check_unchanged(path, identity)
    return frames.encode("extract", parts, SERVICE_VERSION)
