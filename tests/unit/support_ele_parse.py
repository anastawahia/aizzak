"""``extract`` of ele-parse inside the test process, for the tests that ask what a PAGE looks like.

The service runs one child per page under ``page_runner`` (``test_ele_parse_page_isolation`` tests
that). Here the same two pieces, ``child.handle`` for each page and ``page_runner`` around it, run
in this process, so that a test can patch a budget or spy on PyMuPDF. A failure that would end a
page child (memory, a bug) is raised to the test instead of becoming the page's verdict.
"""

from __future__ import annotations

import contextlib
import gc
import os
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from services.ele_parse import child, frames, page_runner, sandbox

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


def _descriptors() -> dict[int, str]:
    """Every open descriptor of this process and what it names."""
    found: dict[int, str] = {}
    for name in os.listdir("/proc/self/fd"):
        with contextlib.suppress(OSError):  # the one ``listdir`` itself held
            found[int(name)] = os.readlink(f"/proc/self/fd/{name}")
    return found


@contextlib.contextmanager
def same_descriptors(*, settle_s: float = 0.0) -> Iterator[None]:
    """The body leaves the same descriptors open as it found: none added, none closed, none
    swapped. What earlier tests left in reference cycles is closed first, and no collection runs
    while the body does, so that it cannot close one in the middle. ``settle_s`` is how long
    another thread may still take to close its own."""
    gc.collect()
    collecting = gc.isenabled()
    gc.disable()
    try:
        before = _descriptors()
        yield
        deadline = time.monotonic() + settle_s
        while (after := _descriptors()) != before and time.monotonic() < deadline:
            time.sleep(0.05)
        assert after == before, (
            f"opened {sorted(after.items() - before.items())}, "
            f"closed {sorted(before.items() - after.items())}"
        )
    finally:
        if collecting:
            gc.enable()
