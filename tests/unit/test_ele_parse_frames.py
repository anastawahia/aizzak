"""``services/ele_parse/frames.py`` (BT3; INC2-AC-6): the binary answer of ``extract`` and
``render`` -- its wire layout, its bounds, and a reader that checks every length and digest
before anything is trusted."""

from __future__ import annotations

import hashlib
import json
import struct
from typing import Any

import pytest
from services.ele_parse import frames

PARTS = (
    frames.Part(1, "page_json", "p1.json", b'{"page_no":1}'),
    frames.Part(1, "primitives", "p1.epp1", b"EPP1" + bytes(40)),
    frames.Part(2, "page_json", "p2.json", b'{"page_no":2,"failed":"too_complex"}'),
)


def _frame(parts: tuple[frames.Part, ...] = PARTS, **extra: Any) -> bytes:
    return frames.encode("extract", parts, "2.0.0", extra or None)


def test_the_wire_layout_is_magic_header_length_header_then_the_parts_in_order() -> None:
    blob = _frame()
    assert blob[:4] == b"EPF1"
    (size,) = struct.unpack(">I", blob[4:8])
    header = json.loads(blob[8 : 8 + size])
    assert header["schema"] == 2 and header["op"] == "extract"
    assert header["service_version"] == "2.0.0"
    assert [(p["page"], p["kind"], p["name"], p["bytes"]) for p in header["parts"]] == [
        (1, "page_json", "p1.json", 13),
        (1, "primitives", "p1.epp1", 44),
        (2, "page_json", "p2.json", 36),
    ]
    body = blob[8 + size :]
    assert body == b"".join(part.data for part in PARTS)
    first = header["parts"][0]
    assert first["sha256"] == hashlib.sha256(PARTS[0].data).hexdigest()


def test_a_frame_round_trips_and_the_same_parts_give_the_same_bytes() -> None:
    blob = _frame()
    assert blob == _frame()
    frame = frames.decode(blob)
    assert frame.parts == PARTS
    assert frame.header["parts"][1]["name"] == "p1.epp1"


def test_extra_header_keys_travel_but_cannot_replace_the_core_ones() -> None:
    blob = _frame(levels=[{"level": 0}], schema=99, op="render")
    header = frames.decode(blob).header
    assert header["levels"] == [{"level": 0}]
    assert header["schema"] == 2 and header["op"] == "extract"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b"EPF2" + b[4:],  # not a frame
        lambda b: b[:-1],  # a part cut short
        lambda b: b + b"x",  # bytes after the last part
        lambda b: b[:-1] + bytes([b[-1] ^ 1]),  # a part whose digest no longer matches
        lambda b: b[:4] + struct.pack(">I", 10**9) + b[8:],  # a header past its bound
        lambda b: b[:6],  # shorter than the fixed head
    ],
)
def test_the_reader_refuses_a_damaged_frame(mutate: Any) -> None:
    with pytest.raises(frames.FrameError):
        frames.decode(mutate(_frame()))


def test_the_reader_refuses_a_header_that_lies_about_a_length_or_a_kind() -> None:
    def forge(edit: Any) -> bytes:
        blob = _frame()
        (size,) = struct.unpack(">I", blob[4:8])
        header = json.loads(blob[8 : 8 + size])
        edit(header)
        head = json.dumps(header, sort_keys=True).encode()
        return blob[:4] + struct.pack(">I", len(head)) + head + blob[8 + size :]

    with pytest.raises(frames.FrameError):
        frames.decode(forge(lambda h: h["parts"][0].__setitem__("bytes", -1)))
    with pytest.raises(frames.FrameError):
        frames.decode(forge(lambda h: h["parts"][0].__setitem__("kind", "executable")))
    with pytest.raises(frames.FrameError):
        frames.decode(forge(lambda h: h["parts"][0].__setitem__("name", "../escape")))
    with pytest.raises(frames.FrameError):
        frames.decode(forge(lambda h: h.__setitem__("schema", 1)))


def test_the_reader_bounds_the_whole_frame() -> None:
    with pytest.raises(frames.FrameError):
        frames.decode(_frame(), max_bytes=20)


def test_the_writer_refuses_a_part_past_its_kind_bound_or_a_bad_name() -> None:
    too_big = frames.Part(1, "page_json", "p1.json", bytes(frames.MAX_PAGE_JSON_BYTES_V2 + 1))
    with pytest.raises(frames.FrameError):
        frames.encode("extract", (too_big,), "2.0.0")
    with pytest.raises(frames.FrameError):
        frames.encode("extract", (frames.Part(1, "page_json", "../x", b"{}"),), "2.0.0")
    with pytest.raises(frames.FrameError):
        frames.encode("extract", (frames.Part(1, "blob", "p1.json", b"{}"),), "2.0.0")
    with pytest.raises(frames.FrameError):
        frames.encode("scan", PARTS, "2.0.0")


def test_the_writer_bounds_the_number_of_parts() -> None:
    many = tuple(frames.Part(1, "tile", f"L0/r000c{i:03d}.png", b"x") for i in range(321))
    with pytest.raises(frames.FrameError):
        frames.encode("render", many, "2.0.0")
    ok = many[: frames.MAX_PARTS]
    assert len(frames.decode(frames.encode("render", ok, "2.0.0")).parts) == frames.MAX_PARTS


def test_the_bounds_are_the_ones_of_the_design() -> None:
    assert frames.MAX_HEADER_BYTES == 256 * 1024 and frames.MAX_PARTS == 320
    assert frames.MAX_PAGE_JSON_BYTES_V2 == 4 * 1024 * 1024
    assert frames.MAX_PRIMITIVES_BYTES == 12 * 1024 * 1024
    assert frames.MAX_TILE_BYTES == 4 * 1024 * 1024
    assert frames.MAX_EXTRACT_ANSWER == frames.MAX_RENDER_ANSWER == 64 * 1024 * 1024
    assert frames.MAX_SCAN_ANSWER == 2 * 1024 * 1024
