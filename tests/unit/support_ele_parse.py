"""``extract`` of ele-parse inside the test process, for the tests that ask what a PAGE looks like.

The service runs one child per page under ``page_runner`` (``test_ele_parse_page_isolation`` tests
that). Here the same two pieces, ``child.handle`` for each page and ``page_runner`` around it, run
in this process, so that a test can patch a budget or spy on PyMuPDF. A failure that would end a
page child (memory, a bug) is raised to the test instead of becoming the page's verdict.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from services.ele_parse import child, content_ops, frames, page_runner, sandbox

_OPENED = b'{"ok": true, "result": {"page_count": %d}}'


def extract_blob(path: Path, pages: Sequence[int] | None = None) -> bytes:
    """The frame the service would answer for ``pages`` of ``path``."""

    def run(request: Mapping[str, Any], **_kwargs: Any) -> sandbox.ChildResult:
        answer = child.handle(dict(request))
        if request["op"] == "open":
            assert isinstance(answer, dict), answer
            count = answer["result"]["page_count"]
            return sandbox.ChildResult(sandbox.Outcome.OK, _OPENED % count)
        assert isinstance(answer, bytes), answer
        return sandbox.ChildResult(sandbox.Outcome.OK, answer)

    return page_runner.extract(path, list(pages or [1]), run=run)


def extract(path: Path, pages: Sequence[int] | None = None) -> frames.Frame:
    return frames.decode(extract_blob(path, pages), op="extract")


def trusted(scan: content_ops.Scan, paths: int) -> bool:
    """The scan's side of ``exact``: its vocabulary covers the page and it counted ``paths``
    paths. (``content_ops.attribution`` adds the witness and the annotations.)"""
    covered = scan.exhausted is None and scan.unattributed is None
    return covered and scan.paints == paths == len(scan.x)


def add_stream(doc: Any, content: bytes, dictionary: str = "<<>>", *, compress: bool = True) -> int:
    """A new stream object of ``doc``."""
    xref: int = doc.get_new_xref()
    doc.update_object(xref, dictionary)
    doc.update_stream(xref, content, compress=compress)
    return xref


def add_object(doc: Any, text: str) -> int:
    """A new object of ``doc``, written as ``text``."""
    xref: int = doc.get_new_xref()
    doc.update_object(xref, text)
    return xref
