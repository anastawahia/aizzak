"""FR-VEC-07: deterministic identifiers (uuid5 over ONE fixed namespace).

The same file, page and position give the same identifier in two runs, on two hosts, after a
reprocess: that is what lets a fact, a piece of evidence or a correction point at a primitive or a
text block across runs (FR-VEC-07, DATA-01, NFR-REP-02). Each function joins its inputs with the
unit separator ``\\x1f`` after a short kind tag (so a primitive and a region with the same
numbers can never collide) and hashes the result into ``WIRETWIN_NAMESPACE``.

``text_id`` and ``evidence_id`` take the pipeline (and the engine) as inputs: the same text read
by another version of the pipeline gets another identifier, so an old piece of evidence is never
attributed to a new text.

Inputs are checked: a text field that holds the separator would blur the boundary between two
fields (``("a\\x1fb", "c")`` against ``("a", "b\\x1fc")``), and a number must be a plain
non-negative ``int`` below 2**31 (the width of the stored column). A bad input is a
``ValueError``: it is a bug of the caller, never an untrusted value (the inputs are the
platform's own file ids and the pipeline's own counters). Stdlib only.
"""

from __future__ import annotations

from typing import Final
from uuid import UUID, uuid5

# Generated once, here, and NEVER changed: changing it changes every identifier ever stored.
# (The value the LLD printed was an invention; the first build generated this one.)
WIRETWIN_NAMESPACE: Final = UUID("2aca9eb2-eb8c-4e6a-aa36-6c76d50f5c13")
SEPARATOR: Final = "\x1f"
MAX_NUMBER: Final = 2**31 - 1


def _text(value: str) -> str:
    if not isinstance(value, str) or SEPARATOR in value:
        raise ValueError("a deterministic id input must be text without the unit separator")
    return value


def _number(value: int) -> str:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_NUMBER:
        raise ValueError("a deterministic id number must be an int from 0 to 2**31-1")
    return str(value)


def _make(tag: str, *parts: str) -> str:
    return str(uuid5(WIRETWIN_NAMESPACE, SEPARATOR.join((tag, *parts))))


def primitive_id(file_id: str, page: int, seq: int, item: int) -> str:
    """One drawing primitive: its page, the sequence number of its drawing and its item in it."""
    return _make("primitive", _text(file_id), _number(page), _number(seq), _number(item))


def text_id(file_id: str, page: int, method: str, index: int, pipeline: str) -> str:
    """One text block of a page, by the method that read it (``vector`` / ``line`` / ``scan``)."""
    return _make(
        "text", _text(file_id), _number(page), _text(method), _number(index), _text(pipeline)
    )


def evidence_id(file_id: str, page: int, method: str, refs: str, pipeline: str, engine: str) -> str:
    """One piece of evidence (DATA-01): the method, the references it rests on, the pipeline and
    the engine that made it (so another engine's reading is another piece)."""
    return _make(
        "evidence",
        _text(file_id),
        _number(page),
        _text(method),
        _text(refs),
        _text(pipeline),
        _text(engine),
    )


def occurrence_id(
    file_id: str, page: int, text_id: str, kind: str, canonical: str, ordinal: int
) -> str:
    """One identifier occurrence (DATA-06): its text block, its kind and canonical form, and its
    ordinal among the same ones in that block."""
    return _make(
        "occurrence",
        _text(file_id),
        _number(page),
        _text(text_id),
        _text(kind),
        _text(canonical),
        _number(ordinal),
    )


def region_id(file_id: str, page: int, kind: str, index: int) -> str:
    """One region of a page (frame, title block, table, ...)."""
    return _make("region", _text(file_id), _number(page), _text(kind), _number(index))
