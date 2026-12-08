"""The binary answer of ``extract`` and ``render`` (schema 2, LLD 3.1.2): standard library only.

Wire: ``b"EPF1" | u32be header_len | header JSON (utf-8) | the parts' bytes, in header order``.
The header is ``{"schema": 2, "op": "extract" | "render", "service_version": str, "parts":
[{"page", "kind": "page_json" | "primitives" | "tile", "name", "bytes", "sha256"}]}``, with the
keys sorted and no spaces, so the same parts give the same bytes. ``render`` adds a ``levels``
list to it (``render.py``).

``encode`` runs in the child, ``decode`` is the reader the tests use and the model for the worker's
(``adapters/bundle_codec.py``, a later change): it checks every length and every SHA-256 BEFORE
anything is decompressed, and bounds what it will accept.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

MAGIC: Final = b"EPF1"
SCHEMA: Final = 2
MAX_HEADER_BYTES: Final = 256 * 1024
MAX_PARTS: Final = 320  # render: up to 256 tiles of one level
MAX_PAGE_JSON_BYTES_V2: Final = 4 * 1024 * 1024  # text, lines, links of ONE page
MAX_PRIMITIVES_BYTES: Final = 12 * 1024 * 1024  # one page, compressed
MAX_TILE_BYTES: Final = 4 * 1024 * 1024
MAX_EXTRACT_ANSWER: Final = 64 * 1024 * 1024  # the child's whole answer
MAX_RENDER_ANSWER: Final = 64 * 1024 * 1024
MAX_SCAN_ANSWER: Final = 2 * 1024 * 1024
OPS: Final = frozenset({"extract", "render"})
KIND_LIMITS: Final = {
    "page_json": MAX_PAGE_JSON_BYTES_V2,
    "primitives": MAX_PRIMITIVES_BYTES,
    "tile": MAX_TILE_BYTES,
}
_LEN: Final = struct.Struct(">I")
# a part name is a short relative path of plain characters: safe to use as a file name
_NAME: Final = re.compile(
    r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}(?:/[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}){0,2}"
)


class FrameError(ValueError):
    """A frame that is malformed or past a bound."""


@dataclass(frozen=True, slots=True)
class Part:
    page: int
    kind: str
    name: str
    data: bytes


@dataclass(frozen=True, slots=True)
class Frame:
    header: dict[str, Any]
    parts: tuple[Part, ...]


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def encode(
    op: str,
    parts: Sequence[Part],
    service_version: str,
    extra: Mapping[str, Any] | None = None,
) -> bytes:
    """The frame of ``parts``. ``FrameError`` for a part past its kind's bound or too many."""
    if op not in OPS:
        raise FrameError(f"unknown op {op!r}")
    if len(parts) > MAX_PARTS:
        raise FrameError("too many parts")
    entries: list[dict[str, Any]] = []
    for part in parts:
        limit = KIND_LIMITS.get(part.kind)
        if limit is None:
            raise FrameError(f"unknown part kind {part.kind!r}")
        if _NAME.fullmatch(part.name) is None or ".." in part.name:
            raise FrameError("bad part name")
        if len(part.data) > limit:
            raise FrameError(f"a {part.kind} part is past its bound")
        entries.append(
            {
                "page": part.page,
                "kind": part.kind,
                "name": part.name,
                "bytes": len(part.data),
                "sha256": hashlib.sha256(part.data).hexdigest(),
            }
        )
    header: dict[str, Any] = {
        **(extra or {}),
        "schema": SCHEMA,
        "op": op,
        "service_version": service_version,
        "parts": entries,
    }
    head = _json(header)
    if len(head) > MAX_HEADER_BYTES:
        raise FrameError("the header is past its bound")
    return b"".join([MAGIC, _LEN.pack(len(head)), head, *(part.data for part in parts)])


def decode(blob: bytes, *, max_bytes: int = MAX_EXTRACT_ANSWER) -> Frame:
    """The parts of ``blob`` after every check: the magic, the header bound, the declared lengths
    adding up to the rest of the blob exactly, and each part's SHA-256."""
    if len(blob) > max_bytes:
        raise FrameError("the frame is past its bound")
    if len(blob) < len(MAGIC) + _LEN.size or blob[: len(MAGIC)] != MAGIC:
        raise FrameError("not a frame")
    (head_len,) = _LEN.unpack_from(blob, len(MAGIC))
    start = len(MAGIC) + _LEN.size
    if head_len > MAX_HEADER_BYTES or start + head_len > len(blob):
        raise FrameError("bad header length")
    try:
        header = json.loads(blob[start : start + head_len])
    except ValueError:
        raise FrameError("the header is not JSON") from None
    if not isinstance(header, dict) or header.get("schema") != SCHEMA:
        raise FrameError("bad header")
    if header.get("op") not in OPS:
        raise FrameError("bad header")
    entries = header.get("parts")
    if not isinstance(entries, list) or len(entries) > MAX_PARTS:
        raise FrameError("bad parts")
    offset = start + head_len
    parts: list[Part] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise FrameError("bad part entry")
        kind, size, page = entry.get("kind"), entry.get("bytes"), entry.get("page")
        name, digest = entry.get("name"), entry.get("sha256")
        limit = KIND_LIMITS.get(kind) if isinstance(kind, str) else None
        if (
            not isinstance(kind, str)
            or limit is None
            or isinstance(size, bool)
            or not isinstance(size, int)
            or not 0 <= size <= limit
            or isinstance(page, bool)
            or not isinstance(page, int)
            or not isinstance(name, str)
            or _NAME.fullmatch(name) is None
            or ".." in name
            or not isinstance(digest, str)
        ):
            raise FrameError("bad part entry")
        data = blob[offset : offset + size]
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise FrameError("a part does not match its length or digest")
        offset += size
        parts.append(Part(page=page, kind=kind, name=name, data=data))
    if offset != len(blob):
        raise FrameError("bytes after the last part")
    return Frame(header=header, parts=tuple(parts))
