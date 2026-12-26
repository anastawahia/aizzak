"""INC-2 ``PR-C`` step 2: reading the lines drawn as strokes (``recognize.py``, ``models.py``),
the request that asks for it, and the settings of the service (AC-C-3, AC-C-5 to AC-C-8, and the
line part of AC-C-11).

The unit tests use a fake engine, or a fake ``onnxruntime``: ``.venv`` has no ONNX Runtime. The
``live_ocr`` tests run the real one under the child's lock, from a throwaway environment outside
the repository (``inc-2/pr-c/design.md`` 3.3)::

    python -m venv /tmp/ocr && /tmp/ocr/bin/pip install -r services/ele_parse/requirements.txt \\
        pytest pytest-asyncio
    ELE_PARSE_TEST_MODELS_DIR=<models.json and its files> \\
        /tmp/ocr/bin/python -m pytest -m live_ocr tests/unit/test_ele_parse_recognize.py
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import zlib
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from http.client import HTTPConnection
from pathlib import Path
from typing import Any, Final

import numpy as np
import pymupdf
import pytest
from services.ele_parse import (
    __main__ as cli,
)
from services.ele_parse import (
    app,
    child,
    contract,
    frames,
    lines,
    models,
    native_text,
    primitives,
    recognize,
    sandbox,
)

from tests.unit.test_ele_parse_lines import _strokes_of, _text

ROOT: Final = sandbox.ROOT
FILE: Final = "0b0b0b0b-0000-4000-8000-000000000001/0b0b0b0b-0000-4000-8000-000000000002.pdf"
CHARSET: Final = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-+="
_LIMITS: Final = ["--memory-mb", "1024", "--cpu-seconds", "60"]


# ---------------------------------------------------------------------------------------- helpers
Script = Sequence[tuple[str, float]]


class _Session:
    """A stand-in for a recogniser's ONNX session: ``answer(picture number)`` says what each
    picture reads, as ``(character, probability)``; the rest of a step's probability goes to
    ``second``."""

    def __init__(self, answer: Callable[[int], Script], charset: str = CHARSET, second: str = "Z"):
        self.classes = ["", *charset, " "]
        self.answer = answer
        self.second = second
        self.batches: list[np.ndarray[Any, Any]] = []
        self.pictures = 0

    def get_inputs(self) -> list[Any]:
        return [type("Input", (), {"name": "x"})()]

    def run(self, _outputs: None, feed: dict[str, np.ndarray[Any, Any]]) -> list[Any]:
        batch = feed["x"]
        self.batches.append(batch.copy())
        steps = max(batch.shape[3] // 8, 1)
        found = np.zeros((len(batch), steps, len(self.classes)), dtype=np.float32)
        found[:, :, 0] = 1.0
        for row in range(len(batch)):
            for place, (char, probability) in enumerate(self.answer(self.pictures)):
                step = 2 * place  # a blank between two characters
                if step < steps:
                    found[row, step] = 0.0
                    found[row, step, self.classes.index(char)] = probability
                    found[row, step, self.classes.index(self.second)] = 1.0 - probability
            self.pictures += 1
        return [found]


def _engine(answer: Callable[[int], Script], **kwargs: Any) -> tuple[recognize.Engine, _Session]:
    session = _Session(answer, **kwargs)
    return recognize.Engine(session, CHARSET), session


def _says(text: str, confidence: float = 0.99) -> Callable[[int], Script]:
    return lambda _n: [(char, confidence) for char in text]


def _pdf(tmp_path: Path, draw: Callable[[Any], None], name: str = "p.pdf") -> Path:
    path = tmp_path / name
    with pymupdf.open() as document:
        draw(document.new_page(width=600, height=400))
        document.save(path)
    return path


def _request(path: Path, **options: Any) -> dict[str, Any]:
    """The request a page child gets for ``recognize``."""
    asked = contract.parse_extract(
        {"file": FILE, "pages": [1], "recognize": True, "options": options}
    )
    return {
        "op": "extract",
        "path": str(path),
        "page": 1,
        "recognize": True,
        "lines": asked.lines,
        "angles": list(asked.angles),
    }


def _page(request: dict[str, Any], engine: Any) -> tuple[dict[str, Any], bytes]:
    """``(page JSON, primitive bundle)`` of one page, read in this process."""
    answer = child.handle(request, engine)
    assert isinstance(answer, bytes), answer
    parts = frames.decode(answer, op="extract").parts
    return json.loads(parts[0].data), parts[1].data


def _line_column(bundle: bytes) -> list[int]:
    """The ``line`` column of an ``EPP1`` bundle."""
    head = np.frombuffer(bundle, dtype="<u4", count=6, offset=4)
    blocks = int(np.frombuffer(bundle, dtype="<u4", count=1, offset=24)[0])
    sizes = np.frombuffer(bundle, dtype="<u4", count=2 * blocks, offset=28).reshape(-1, 2)
    start = 28 + 8 * blocks + int(sizes[:15, 1].sum())  # ``line`` is the sixteenth column
    raw = zlib.decompress(bundle[start : start + int(sizes[15, 1])])
    values = np.frombuffer(raw, dtype="<u4").tolist()
    assert len(values) == int(head[1])
    return [int(v) for v in values]


# ------------------------------------------------------------------- AC-C-5: the line's contract
def test_ac_c5_a_line_read_carries_box_characters_alternative_and_marks(tmp_path: Path) -> None:
    def draw(page: Any) -> None:
        page.insert_text((300, 300), "native text", fontsize=9)
        _text(page, (100, 100), "X12EK")

    engine, _session = _engine(_says("X12EK", 0.9))
    page, bundle = _page(_request(_pdf(tmp_path, draw)), engine)
    native, drawn = page["lines"]
    assert (native["i"], native["source"], native["prims"]) == (0, "native", [])
    assert set(drawn) == set(native) | {"doubtful"}  # one shape, and the doubt of a line read
    assert drawn["doubtful"] is False
    assert (drawn["i"], drawn["source"], drawn["method"]) == (1, "ocr", "isolated_line")
    assert (drawn["text"], drawn["angle"], drawn["reading"], drawn["spans"]) == (
        "X12EK",
        0.0,
        None,
        [],
    )
    x0, y0, x1, y1 = drawn["box"]
    assert (x0, y0) == pytest.approx((100, 100), abs=0.5) and y1 - y0 == pytest.approx(8, abs=0.5)
    assert drawn["quad"] == [x0, y0, x1, y0, x1, y1, x0, y1]
    assert drawn["height"] == pytest.approx(8, abs=0.1) and drawn["conf"] == 0.9
    assert [c["c"] for c in drawn["chars"]] == list("X12EK")
    assert all(c["conf"] == 0.9 and c["alt"] == ["Z", 0.1] for c in drawn["chars"])
    places = [(c["x0"], c["x1"]) for c in drawn["chars"]]
    assert places == sorted(places) and all(0 <= a <= b <= x1 - x0 + 0.01 for a, b in places)
    column = _line_column(bundle)
    ((first, last),) = drawn["prims"]  # one run, both ends included
    assert (first, last) == (0, len(column) - 1) and column == [2] * len(column)  # id + 1
    stats = page["stats"]
    assert (stats["lines"], stats["covered_strokes"], stats["truncated"]) == (2, 1.0, [])
    assert stats["recognize_ms"] >= 0 and page["uncovered"] == [] and page["bubbles"] == []


@pytest.mark.parametrize(
    ("confidence", "marked", "uncovered"),
    [(0.80, True, False), (0.79, False, False), (0.60, False, False), (0.59, False, True)],
)
def test_ac_c5_the_two_thresholds(
    tmp_path: Path, confidence: float, marked: bool, uncovered: bool
) -> None:
    """Below ``min_accept_confidence`` a line marks no primitive; below ``min_line_confidence``
    it is also a region that is not covered. It comes out either way."""
    pdf = _pdf(tmp_path, lambda page: _text(page, (100, 100), "X12EK"))
    engine, _session = _engine(_says("X12EK", confidence))
    page, bundle = _page(_request(pdf), engine)
    assert [line["conf"] for line in page["lines"]] == [confidence]
    assert set(_line_column(bundle)) == {1 if marked else 0}
    assert [r["why"] for r in page["uncovered"]] == (["low_confidence"] if uncovered else [])
    if uncovered:
        assert (
            page["uncovered"][0]["strokes"] == _strokes_of("X12EK")
            and page["uncovered"][0]["i"] == 0
        )


def test_ac_c5_a_line_that_reads_as_nothing_is_no_line_but_is_not_covered(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path, lambda page: _text(page, (100, 100), "X12EK"))
    engine, _session = _engine(lambda _n: [])
    page, bundle = _page(_request(pdf), engine)
    assert page["lines"] == [] and set(_line_column(bundle)) == {0}
    assert [r["why"] for r in page["uncovered"]] == ["low_confidence"]


@pytest.mark.parametrize(
    ("up", "down", "reading", "angle"),
    [
        (0.99, 0.95, "up", 90.0),
        (0.95, 0.99, "down", 270.0),  # read both ways however sure upwards is
        (0.55, 0.90, "down", 270.0),
        (0.58, 0.52, "up", 90.0),  # both weak: the surer one
    ],
)
def test_ac_c5_a_vertical_line_is_read_both_ways_and_the_surer_stays(
    tmp_path: Path, up: float, down: float, reading: str, angle: float
) -> None:
    pdf = _pdf(tmp_path, lambda page: _text(page, (200, 300), "A1K52", 90))
    engine, session = _engine(lambda n: [("A", up if n == 0 else down)])
    page, _bundle = _page(_request(pdf), engine)
    (line,) = page["lines"]
    assert (line["reading"], line["angle"], session.pictures) == (reading, angle, 2)
    assert line["conf"] == max(up, down)
    x0, y0, x1, y1 = line["box"]
    if angle == 90.0:  # the text's top left is the box's bottom left
        assert line["quad"] == [x0, y1, x0, y0, x1, y0, x1, y1]
    else:
        assert line["quad"] == [x1, y0, x1, y1, x0, y1, x0, y0]


def test_ac_c5_the_pictures_hold_the_line_alone_turned_and_padded(tmp_path: Path) -> None:
    """48 px high, black text 40 px high on white, its neighbours not in it; past the picture the
    batch is zero."""

    def draw(page: Any) -> None:
        _text(page, (100, 100), "H1")
        _text(page, (100, 130), "X12EKX12")
        page.draw_circle((140, 104), 30, width=1)  # a drawing around the first line

    engine, session = _engine(_says("A"))
    _page(_request(_pdf(tmp_path, draw)), engine)
    (batch,) = session.batches
    assert batch.shape[:3] == (2, 3, 48) and batch.shape[3] % 32 == 0
    assert np.array_equal(batch[:, 0], batch[:, 1]) and np.array_equal(batch[:, 0], batch[:, 2])
    assert batch.min() == -1.0 and batch.max() == 1.0
    narrow = batch[0, 0]  # the narrower line comes first
    used = np.flatnonzero((narrow != 0).any(axis=0))
    width = int(used[-1]) + 1
    assert width < 96 and np.all(narrow[:, width:] == 0)
    ink = np.argwhere(narrow[:, :width] < 0)
    assert 2 <= ink[:, 0].min() <= 5 and 43 <= ink[:, 0].max() <= 46
    assert 2 <= ink[:, 1].min() <= 5 and width - 6 <= ink[:, 1].max() <= width - 3


def test_a_filled_outline_is_drawn_filled(tmp_path: Path) -> None:
    def draw(page: Any) -> None:
        shape = page.new_shape()
        shape.draw_rect(pymupdf.Rect(100, 100, 108, 108))
        shape.finish(fill=(0, 0, 0), color=None)
        shape.commit()

    with pymupdf.open(_pdf(tmp_path, draw)) as document:
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())
    line = lines.TextLine(0, (100, 100, 108, 108), 8.0, (0,), ((100, 100, 108, 108),))
    with pymupdf.open() as scratch:
        (piece,) = recognize._pictures(scratch, table, line, 0, 0.45)
    assert piece.picture.shape == (48, 48) and piece.picture[24, 24] == 0


def test_a_line_too_wide_for_the_model_is_cut_at_a_word_gap(tmp_path: Path) -> None:
    text = "X12EKX12EKX12EKX12EK X12EKX12EKX12EKX12EK"  # two words, far past 1,280 px together
    pdf = _pdf(tmp_path, lambda page: _text(page, (20, 100), text))
    engine, session = _engine(lambda n: [("A" if n == 0 else "B", 0.9)])
    request = _request(pdf, lines={"gap_ratio": 3, "column_gap_ratio": 5})
    page, _bundle = _page(request, engine)
    (line,) = page["lines"]
    assert session.pictures == 2 and all(b.shape[3] <= 1280 for b in session.batches)
    assert line["text"] == "A B" and [c["alt"] for c in line["chars"]] == [
        ["Z", 0.1],
        None,
        ["Z", 0.1],
    ]
    assert line["conf"] == 0.9  # the space between the two pictures is not counted
    assert line["chars"][2]["x0"] > (line["box"][2] - line["box"][0]) / 2


def test_batches_hold_16_lines_and_10240_pixels_narrow_first() -> None:
    widths = [1280] * 9 + [33] * 20
    found = recognize.batches(widths)
    assert sorted(i for batch in found for i in batch) == list(range(29))
    # the second holds four narrow ones and four of 1,280: eight of 1,280 are 10,240
    assert [len(batch) for batch in found] == [16, 8, 5]
    assert found[0][0] == 9  # the narrow ones first, ties by position
    for batch in found:
        wide = max(recognize._padded(widths[i]) for i in batch)
        assert wide % 32 == 0 and len(batch) * wide <= 10_240


def test_ctc_collapses_repeats_and_names_the_second_character() -> None:
    classes = ("", "A", "B", " ")
    steps = np.array(
        [
            [0.0, 0.6, 0.4, 0.0],
            [0.0, 0.9, 0.0, 0.1],  # the peak of this A: its alternative is the space
            [0.9, 0.1, 0.0, 0.0],  # a blank: the next A is another one
            [0.0, 0.7, 0.3, 0.0],
            [0.2, 0.0, 0.8, 0.0],
        ]
    )
    found = recognize._decode(steps, classes, 8.0)
    assert [(c.c, c.conf, c.x0, c.x1) for c in found] == [
        ("A", 0.9, 0.0, 16.0),
        ("A", 0.7, 24.0, 32.0),
        ("B", 0.8, 32.0, 40.0),
    ]
    assert found[0].alt == (" ", 0.1) and found[1].alt == ("B", 0.3)


def test_the_cap_of_1500_lines_counts_vector_text_and_is_applied_before_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def draw(page: Any) -> None:
        page.insert_text((300, 300), "native", fontsize=9)
        for row in range(4):
            _text(page, (100, 50 + 30 * row), "X12EK")

    assert native_text.MAX_LINES == 1_500
    monkeypatch.setattr(native_text, "MAX_LINES", 3)
    engine, session = _engine(_says("X12EK"))
    page, _bundle = _page(_request(_pdf(tmp_path, draw)), engine)
    assert session.pictures == 2  # the two past the cap were never read
    assert [line["i"] for line in page["lines"]] == [0, 1, 2]
    tops = [line["box"][1] for line in page["lines"][1:]]
    assert tops == pytest.approx([50, 80], abs=0.5)  # the first in reading order
    assert page["stats"]["truncated"] == ["lines"]


def test_past_the_character_budget_a_line_keeps_its_text_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def draw(page: Any) -> None:
        _text(page, (100, 50), "X12EK")
        _text(page, (100, 90), "X12EK")

    monkeypatch.setattr(native_text, "MAX_SPAN_CHARS", 5)
    engine, _session = _engine(_says("X12EK"))
    page, _bundle = _page(_request(_pdf(tmp_path, draw)), engine)
    assert [(line["text"], len(line["chars"])) for line in page["lines"]] == [
        ("X12EK", 5),
        ("X12EK", 0),
    ]
    assert page["stats"]["truncated"] == ["line_chars"]


def test_a_page_past_the_stroke_cap_says_strokes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lines, "MAX_STROKES", 5)
    pdf = _pdf(tmp_path, lambda page: _text(page, (100, 100), "X12EK"))
    engine, session = _engine(_says("X12EK"))
    page, _bundle = _page(_request(pdf), engine)
    assert page["lines"] == [] and session.pictures == 0
    assert page["stats"]["truncated"] == ["strokes"]


def test_control_and_direction_characters_of_a_model_never_leave(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path, lambda page: _text(page, (100, 100), "X12EK"))
    session = _Session(lambda _n: [("A", 0.9), ("\u202e", 0.9), ("B", 0.9)], "AB\u202eZ")
    page, _bundle = _page(_request(pdf), recognize.Engine(session, "AB\u202eZ"))
    assert page["lines"][0]["text"] == "AB" and len(page["lines"][0]["chars"]) == 2


def test_recognition_without_an_engine_is_a_failure_not_a_quiet_answer(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path, lambda page: _text(page, (100, 100), "X12EK"))
    with pytest.raises(RuntimeError):
        child.handle(_request(pdf))


# --------------------------------------------------------------- AC-C-3 and the path under lock
_FAKE_ORT: Final = """
import json, sys, types
from services.ele_parse import child, lockdown
order = []
def seen(step):
    order.append([step, 'pymupdf' in sys.modules, 'numpy' in sys.modules])
class Session:
    def __init__(self, data, sess_options, providers):
        assert providers == ['CPUExecutionProvider'] and isinstance(data, bytes)
        self.data = data
        seen('session ' + data.decode())
    def get_inputs(self):
        return [types.SimpleNamespace(name='x')]
    def get_modelmeta(self):
        return types.SimpleNamespace(custom_metadata_map={'character': 'A\\nB'})
    def run(self, outputs, feed):
        import numpy as np
        batch = feed['x']
        if self.data == b'detector':  # its map: wherever there is ink
            return [(batch[:, :1] < 0).astype(np.float32)]
        found = np.zeros((len(batch), batch.shape[3] // 8, 4), dtype=np.float32)
        found[:, :, 0] = 1
        found[:, 0] = (0, 0.95, 0.05, 0)
        return [found]
sys.modules['onnxruntime'] = types.SimpleNamespace(
    SessionOptions=types.SimpleNamespace,
    ExecutionMode=types.SimpleNamespace(ORT_SEQUENTIAL=0),
    InferenceSession=Session,
    disable_telemetry_events=lambda: seen('telemetry off'),
)
real_lock, real_seal, real_handle = lockdown.lock, lockdown.seal, child.handle
def lock(path, **kwargs):
    seen('lock')
    real_lock(path, **kwargs)
def seal():
    seen('seal')
    real_seal()
def handle(request, engine=None):
    seen('handle')
    answer = real_handle(request, engine)
    seen('done')
    print(json.dumps(order), file=sys.stderr)
    return answer
lockdown.lock, lockdown.seal, child.handle = lock, seal, handle
sys.exit(child.main(sys.argv[1:]))
"""


def _models_dir(tmp_path: Path, **change: Any) -> Path:
    """A models directory with made-up models; ``change`` replaces keys of ``models.json``."""
    directory = tmp_path / "models"
    directory.mkdir(exist_ok=True)
    (directory / "rec.onnx").write_bytes(b"recognizer")
    (directory / "det.onnx").write_bytes(b"detector")
    record: dict[str, Any] = {
        "schema": 1,
        "recognizer": {
            "name": "fake_rec",
            "file": "rec.onnx",
            "sha256": hashlib.sha256(b"recognizer").hexdigest(),
            "charset_file": None,
            "charset_sha256": hashlib.sha256(b"A\nB").hexdigest(),
        },
        "detector": {
            "name": "fake_det",
            "file": "det.onnx",
            "sha256": hashlib.sha256(b"detector").hexdigest(),
        },
    }
    record.update(change)
    if record["detector"] is None:  # nothing may lie there that ``models.json`` does not name
        (directory / "det.onnx").unlink()
    (directory / "models.json").write_text(json.dumps(record))
    return directory


def _config(tmp_path: Path, directory: Path) -> app.Config:
    stage = tmp_path / "stage"
    stage.mkdir(exist_ok=True)
    return app.Config(stage_root=stage, port=0, models_dir=directory)


def test_ac_c3_lock_then_sessions_then_seal_then_pymupdf_in_a_real_child(tmp_path: Path) -> None:
    """The real lock, the real seal and the real ``recognize.load``; only ONNX Runtime is made
    up. NumPy is not there before the lock, PyMuPDF not before the seal."""
    pdf = _pdf(tmp_path, lambda page: _text(page, (100, 100), "X12EK"))
    directory = _models_dir(tmp_path)
    request = {**_request(pdf), "models_dir": str(directory), "ocr_threads": 2}
    done = subprocess.run(
        [sys.executable, "-c", _FAKE_ORT, *_LIMITS, "--threads"],
        input=json.dumps(request).encode(),
        capture_output=True,
        cwd=ROOT,
        env=sandbox.child_env(),
        check=False,
    )
    assert done.returncode == 0, done.stderr.decode()
    steps = json.loads(done.stderr.splitlines()[-1])
    assert [step for step, _m, _n in steps] == [
        "lock",
        "telemetry off",
        "session recognizer",
        "seal",
        "handle",
        "done",
    ]
    assert [mupdf for _s, mupdf, _n in steps] == [False, False, False, False, False, True]
    assert steps[0][2] is False  # no NumPy before the lock
    page = json.loads(frames.decode(done.stdout, op="extract").parts[0].data)
    assert [(line["text"], line["conf"]) for line in page["lines"]] == [("A", 0.95)]


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[app.EleParseServer]:
    """A server whose children run with the made-up ONNX Runtime."""
    directory = _models_dir(tmp_path)
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", _FAKE_ORT))
    made = app.make_server(_config(tmp_path, directory), host="127.0.0.1")
    thread = threading.Thread(target=made.serve_forever, daemon=True)
    thread.start()
    yield made
    made.shutdown()
    made.server_close()


def _ask(made: app.EleParseServer, method: str, path: str, body: Any = None) -> tuple[int, bytes]:
    connection = HTTPConnection("127.0.0.1", made.server_address[1], timeout=60)
    try:
        connection.request(method, path, None if body is None else json.dumps(body).encode())
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def test_the_server_reads_drawn_text_when_asked_and_says_what_reads_it(
    server: app.EleParseServer, tmp_path: Path
) -> None:
    stage = server.config.stage_root
    (stage / FILE).parent.mkdir(parents=True)
    pdf = _pdf(tmp_path, lambda page: _text(page, (100, 100), "X12EK"))
    (stage / FILE).write_bytes(pdf.read_bytes())
    status, data = _ask(server, "GET", "/health")
    health = json.loads(data)
    assert status == 200 and health["service_version"] == "2.3.0"
    assert health["recognizer"] == {
        "engine": "onnxruntime",
        "engine_version": health["recognizer"]["engine_version"],
        "model": "fake_rec",
        "model_sha256": hashlib.sha256(b"recognizer").hexdigest(),
        "charset_sha256": hashlib.sha256(b"A\nB").hexdigest(),
        "threads": 2,
    }
    assert health["detector"] == {
        "model": "fake_det",
        "model_sha256": hashlib.sha256(b"detector").hexdigest(),
    }
    body = {"file": FILE, "pages": [1], "recognize": True}
    status, data = _ask(server, "POST", "/v1/documents/extract", body)
    assert status == 200, data
    page = json.loads(frames.decode(data, op="extract").parts[0].data)
    assert [line["source"] for line in page["lines"]] == ["ocr"]
    status, data = _ask(server, "POST", "/v1/documents/extract", {**body, "recognize": False})
    assert json.loads(frames.decode(data, op="extract").parts[0].data)["lines"] == []


def test_a_model_replaced_after_the_start_is_a_verdict_on_the_page(
    server: app.EleParseServer, tmp_path: Path
) -> None:
    stage = server.config.stage_root
    (stage / FILE).parent.mkdir(parents=True)
    (stage / FILE).write_bytes(_pdf(tmp_path, lambda page: _text(page, (9, 9), "A1")).read_bytes())
    (server.config.models_dir / "rec.onnx").write_bytes(b"another")
    status, data = _ask(
        server, "POST", "/v1/documents/extract", {"file": FILE, "pages": [1], "recognize": True}
    )
    assert status == 200
    page = json.loads(frames.decode(data, op="extract").parts[0].data)
    assert page == {"page_no": 1, "failed": "parse_error"}


# -------------------------------------------------- AC-C-6: without recognition, nothing changes
def test_ac_c6_a_child_that_does_not_recognise_imports_no_numpy(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path, lambda page: _text(page, (100, 100), "X12EK"))
    program = (
        "import sys; from services.ele_parse import child\n"
        "code = child.main(sys.argv[1:])\n"
        "names = ('numpy', 'onnxruntime', 'services.ele_parse.lines',\n"
        "         'services.ele_parse.recognize')\n"
        "sys.stderr.write(str([n for n in names if n in sys.modules]))\n"
        "sys.exit(code)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", program, *_LIMITS],
        input=json.dumps({"op": "extract", "path": str(pdf), "page": 1}).encode(),
        capture_output=True,
        cwd=ROOT,
        env=sandbox.child_env(),
        check=False,
    )
    assert (done.returncode, done.stderr) == (0, b"[]"), done.stderr
    parts = frames.decode(done.stdout, op="extract").parts
    page = json.loads(parts[0].data)
    assert (page["lines"], page["bubbles"], page["uncovered"]) == ([], [], [])
    assert (page["stats"]["recognize_ms"], page["stats"]["covered_strokes"]) == (0, 0.0)
    assert set(_line_column(parts[1].data)) == {0}


# -------------------------------------------------------------------- AC-C-7: the request's options
def _extract_body(**over: Any) -> dict[str, Any]:
    return {"file": FILE, "pages": [1], **over}


def _refusal(body: dict[str, Any]) -> tuple[int, str]:
    with pytest.raises(contract.ContractError) as raised:
        contract.parse_extract(body)
    return raised.value.status, raised.value.code


@pytest.mark.parametrize(("name", "spec"), sorted(contract.LINE_OPTIONS.items()))
def test_ac_c7_each_line_option_at_its_bounds_and_past_them(
    name: str, spec: tuple[float, float, float]
) -> None:
    _default, low, high = spec
    # the ordered pairs need their partner out of the way
    partner: dict[str, tuple[dict[str, float], dict[str, float]]] = {
        "line_height_min": ({}, {"line_height_max": 60}),
        "line_height_max": ({"line_height_min": 2}, {}),
        "glyph_min_pt": ({}, {"glyph_max_pt": 60}),
        "glyph_max_pt": ({"glyph_min_pt": 0.05}, {}),
    }
    with_low, with_high = partner.get(name, ({}, {}))
    for value, others in ((low, with_low), (high, with_high)):
        if name in ("line_height_min", "glyph_min_pt") and value == high:
            continue  # nothing may be above its own highest
        if name in ("line_height_max", "glyph_max_pt") and value == low:
            continue
        asked = contract.parse_extract(_extract_body(options={"lines": {**others, name: value}}))
        assert asked.lines[name] == value
    past = 1 if name == "uncovered_min_strokes" else 0.001
    for value in (low - past, high + past, float("nan"), float("inf"), True, "1", None):
        assert _refusal(_extract_body(options={"lines": {name: value}})) == (400, "bad_request")


def test_ac_c7_the_pairs_whole_numbers_unknown_keys_and_angles() -> None:
    for lines_ in (
        {"line_height_min": 16},  # not below the default maximum
        {"line_height_max": 5},
        {"line_height_min": 9, "line_height_max": 9},
        {"glyph_min_pt": 24},
        {"uncovered_min_strokes": 12.0},
        {"min_stroke_coverage": 0.5},  # the worker's, not the service's
        {"a": 1},
    ):
        assert _refusal(_extract_body(options={"lines": lines_})) == (400, "bad_request"), lines_
    # checked even when nothing will use them
    assert _refusal(_extract_body(recognize=False, options={"lines": {"a": 1}}))[0] == 400
    for angles in ([], [45], [360], [0, 0], [0.0], ["0"], [True], "0", None):
        assert _refusal(_extract_body(options={"angles": angles})) == (400, "bad_request"), angles
    assert contract.parse_extract(_extract_body(options={"angles": [270, 0]})).angles == (0, 270)
    assert contract.parse_extract(_extract_body()).angles == (0, 90)


def test_ac_c7_at_most_five_pages_with_recognition() -> None:
    five = _extract_body(pages=[1, 2, 3, 4, 5], recognize=True)
    assert contract.parse_extract(five).pages == (1, 2, 3, 4, 5)
    assert _refusal(_extract_body(pages=[1, 2, 3, 4, 5, 6], recognize=True)) == (422, "bad_range")
    assert len(contract.parse_extract(_extract_body(pages=list(range(1, 9)))).pages) == 8


def test_the_defaults_of_the_contract_are_those_of_the_isolation() -> None:
    read = recognize.Options.of({}, contract.DEFAULT_ANGLES)
    assert read.lines == lines.LineOptions()
    assert (read.min_line_confidence, read.min_accept_confidence) == (0.60, 0.80)


# --------------------------------------------------------------------------------- AC-C-8: models
def test_ac_c8_no_directory_or_no_models_json_is_no_recogniser(tmp_path: Path) -> None:
    assert models.verify(tmp_path / "absent") is None
    assert models.verify(tmp_path) is None
    server = app.make_server(_config(tmp_path, tmp_path / "absent"), host="127.0.0.1")
    try:
        assert app.recognizer_status(server.models) is None
        assert app.detector_status(server.models) is None
    finally:
        server.server_close()


def test_ac_c8_a_recogniser_without_a_detector(tmp_path: Path) -> None:
    found = models.verify(_models_dir(tmp_path, detector=None))
    assert found is not None and app.detector_status(found) is None
    status = app.recognizer_status(found, 3)
    assert status is not None and (status["model"], status["threads"]) == ("fake_rec", 3)


def _broken(tmp_path: Path, how: str) -> Path:
    directory = _models_dir(tmp_path)
    record = json.loads((directory / "models.json").read_text())
    if how == "hash":
        (directory / "rec.onnx").write_bytes(b"another")
    elif how == "detector_hash":
        (directory / "det.onnx").write_bytes(b"another")
    elif how == "missing_file":
        (directory / "rec.onnx").unlink()
    elif how == "link":
        (directory / "rec.onnx").unlink()
        (directory / "rec.onnx").symlink_to(directory / "det.onnx")
    elif how == "not_json":
        (directory / "models.json").write_text("{")
        return directory
    elif how == "unknown_key":
        record["extra"] = 1
    elif how == "unknown_recognizer_key":
        record["recognizer"]["url"] = "x"
    elif how == "path":
        record["recognizer"]["file"] = "../rec.onnx"
    elif how == "schema":
        record["schema"] = 2
    elif how == "no_recognizer":
        record["recognizer"] = None
    elif how == "digest":
        record["recognizer"]["sha256"] = "A" * 64
    elif how == "charset_file":
        (directory / "keys.txt").write_text("A\nC")
        record["recognizer"]["charset_file"] = "keys.txt"
    (directory / "models.json").write_text(json.dumps(record))
    return directory


@pytest.mark.parametrize(
    "how",
    [
        "hash",
        "detector_hash",
        "missing_file",
        "link",
        "not_json",
        "unknown_key",
        "unknown_recognizer_key",
        "path",
        "schema",
        "no_recognizer",
        "digest",
        "charset_file",
    ],
)
def test_ac_c8_a_wrong_models_json_stops_the_start_with_65(
    tmp_path: Path, how: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = _broken(tmp_path, how)
    with pytest.raises(models.ModelsError):
        models.verify(directory)
    monkeypatch.setenv("ELE_PARSE_MODELS_DIR", str(directory))
    monkeypatch.setenv("ELE_PARSE_STAGE_ROOT", str(tmp_path / "stage"))
    monkeypatch.setenv("ELE_PARSE_PORT", "0")
    monkeypatch.setattr(cli, "_children_can_lock", lambda: True)
    monkeypatch.setattr(sandbox, "forbid_dumping", lambda: None)
    assert cli.main([]) == 65
    said = capsys.readouterr().err
    assert said.startswith("ele-parse 2.3.0: bad models: ") and said.count("\n") == 1


def test_a_character_list_of_its_own_file(tmp_path: Path) -> None:
    directory = _models_dir(tmp_path)
    record = json.loads((directory / "models.json").read_text())
    (directory / "keys.txt").write_text("A\nB\n")  # the hash is of the lines, not of the file
    record["recognizer"]["charset_file"] = "keys.txt"
    (directory / "models.json").write_text(json.dumps(record))
    assert models.verify(directory) is not None
    assert models.read_charset(directory / "keys.txt", record["recognizer"]["charset_sha256"]) == [
        "A",
        "B",
    ]


def test_the_session_is_built_from_the_bytes_that_were_hashed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[tuple[bytes, Any]] = []
    calls: list[str] = []

    class Session(_Session):
        def __init__(self, data: bytes, sess_options: Any, providers: list[str]) -> None:
            super().__init__(_says(""), "AB", "B")
            built.append((data, sess_options))

        def get_modelmeta(self) -> Any:
            return type("Meta", (), {"custom_metadata_map": {"character": "A\nB"}})()

    fake = type(sys)("onnxruntime")
    fake.__dict__.update(
        SessionOptions=type("Options", (), {}),
        ExecutionMode=type("Mode", (), {"ORT_SEQUENTIAL": "sequential"}),
        InferenceSession=Session,
        disable_telemetry_events=lambda: calls.append("off"),
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", fake)
    directory = _models_dir(tmp_path)
    engine = recognize.load(directory, 3)
    assert engine.classes == ("", "A", "B", " ") and engine.detector is None and calls == ["off"]
    ((data, options),) = built
    assert data == b"recognizer"
    assert (options.intra_op_num_threads, options.inter_op_num_threads) == (3, 1)
    assert (options.execution_mode, options.enable_mem_pattern) == ("sequential", False)
    built.clear()
    assert recognize.load(directory, 1, detector=True).detector is not None
    assert [data for data, _o in built] == [b"recognizer", b"detector"]
    (directory / "rec.onnx").write_bytes(b"another")
    with pytest.raises(models.ModelsError):
        recognize.load(directory, 1)
    (directory / "rec.onnx").write_bytes(b"recognizer")
    with pytest.raises(models.ModelsError):  # no detector there
        recognize.load(_models_dir(tmp_path, detector=None), 1, detector=True)
    record = json.loads((directory / "models.json").read_text())
    record["recognizer"]["charset_sha256"] = "0" * 64
    (directory / "models.json").write_text(json.dumps(record))
    with pytest.raises(models.ModelsError):
        recognize.load(directory, 1)


def test_ac_c8_there_is_no_address_and_no_client_to_fetch_a_model_with() -> None:
    source = ROOT / "services" / "ele_parse"
    server_side = {"app.py", "__main__.py"}
    for path in sorted(source.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"https?://", text), path.name
        imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", text, re.MULTILINE)
        banned = {"requests", "urllib", "urllib3", "httpx", "ftplib", "http.client"}
        if path.name not in server_side:
            banned |= {"http", "socket"}
        assert not {name for name in imports if name in banned or name.split(".")[0] in banned}


def test_the_settings_have_defaults_and_ranges(tmp_path: Path) -> None:
    config = app.Config.from_env({})
    assert (config.models_dir, config.ocr_threads) == (Path("/app/models"), 2)
    assert (config.extract_memory_mb, config.ocr_memory_mb) == (1280, 2560)
    assert (config.page_timeout_ocr_s, config.page_timeout_scan_s) == (45, 90)
    assert config.op_limits() == dict(sandbox.OP_LIMITS)
    for name, (_default, low, high) in app.RANGES.items():
        app.Config.from_env({name: str(low)}), app.Config.from_env({name: str(high)})
        for bad in (str(low - 1), str(high + 1), "2.5", "many"):
            with pytest.raises(app.ConfigError, match=name):
                app.Config.from_env({name: bad})
    stage = {"ELE_PARSE_STAGE_ROOT": str(tmp_path / "stage")}
    for bad_dir in ("models", "/", str(tmp_path), str(tmp_path / "stage" / "models")):
        with pytest.raises(app.ConfigError, match="ELE_PARSE_MODELS_DIR"):
            app.Config.from_env({**stage, "ELE_PARSE_MODELS_DIR": bad_dir})


def test_the_settings_reach_the_limits_of_the_two_extracts() -> None:
    config = app.Config.from_env(
        {
            "ELE_PARSE_OCR_THREADS": "4",
            "ELE_PARSE_EXTRACT_MEMORY_MB": "900",
            "ELE_PARSE_OCR_MEMORY_MB": "2000",
            "ELE_PARSE_PAGE_TIMEOUT_OCR_S": "60",
        }
    )
    limits = config.op_limits()
    assert limits["extract"] == replace(sandbox.OP_LIMITS["extract"], memory_mb=900)
    ocr = limits["extract_ocr"]
    assert (ocr.memory_mb, ocr.page_wall_s, ocr.cpus, ocr.threads) == (2000, 60, 4, True)
    assert ocr.limits_for(60.0) == sandbox.Limits(2000, 240, 64, True)
    default = sandbox.OP_LIMITS["extract_ocr"]
    assert (default.memory_mb, default.page_wall_s, default.range_cap_s) == (2560, 45.0, 300.0)


def test_a_setting_out_of_range_stops_the_start(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ELE_PARSE_OCR_THREADS", "9")
    assert cli.main([]) == 78
    assert "ELE_PARSE_OCR_THREADS" in capsys.readouterr().err


def test_the_command_line_recognises_and_takes_the_options_from_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pdf = _pdf(tmp_path, lambda page: _text(page, (100, 100), "X12EK"))
    options = tmp_path / "options.json"
    options.write_text(json.dumps({"lines": {"min_accept_confidence": 1.0}}))
    monkeypatch.setenv("ELE_PARSE_STAGE_ROOT", str(tmp_path / "stage"))
    monkeypatch.setenv("ELE_PARSE_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(cli, "_children_can_lock", lambda: True)
    out = tmp_path / "out"
    command = ["extract", str(pdf), "--pages", "1", "--out", str(out), "--recognize"]
    assert cli.main(command) == 2  # no models yet
    assert capsys.readouterr().err.startswith("recognizer_unavailable")
    _models_dir(tmp_path)
    monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", _FAKE_ORT))
    assert cli.main([*command, "--options", str(options)]) == 0
    page = json.loads((out / "p1.json").read_text())
    assert [(line["text"], line["conf"]) for line in page["lines"]] == [("A", 0.95)]
    assert set(_line_column((out / "p1.epp1").read_bytes())) == {0}  # the option of the file
    options.write_text("{")
    assert cli.main([*command, "--options", str(options)]) == 2
    (tmp_path / "models" / "rec.onnx").write_bytes(b"another")
    assert cli.main(command) == 65


# -------------------------------- design 3.9: the sessions are tried before the port opens
class _Served:
    def serve_forever(self) -> None:
        return None

    def server_close(self) -> None:
        return None


def _start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, program: str | None
) -> tuple[int, list[app.Config]]:
    """``python -m services.ele_parse`` with the models directory of ``tmp_path``: the real
    check child (running ``program`` when given), a server that is never bound."""
    opened: list[app.Config] = []
    monkeypatch.setenv("ELE_PARSE_STAGE_ROOT", str(tmp_path / "stage"))
    monkeypatch.setenv("ELE_PARSE_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(cli, "_children_can_lock", lambda: True)
    monkeypatch.setattr(sandbox, "forbid_dumping", lambda: None)
    monkeypatch.setattr(cli, "make_server", lambda config: opened.append(config) or _Served())
    if program is not None:
        monkeypatch.setattr(sandbox, "DEFAULT_ARGV", (sys.executable, "-c", program))
    return cli.main([]), opened


def test_the_sessions_of_good_models_are_built_before_the_port_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _models_dir(tmp_path)
    code, opened = _start(tmp_path, monkeypatch, _FAKE_ORT)
    assert (code, len(opened), capsys.readouterr().err) == (0, 1, "")


def test_no_models_json_means_no_check_at_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox, "run", lambda *a, **k: pytest.fail("a child was started"))
    code, opened = _start(tmp_path, monkeypatch, None)
    assert (code, len(opened)) == (0, 1)


_REFUSING_ORT: Final = _FAKE_ORT.replace(
    "        seen('session ' + data.decode())\n",
    "        raise type('InvalidProtobuf', (Exception,), "
    "{'__module__': 'onnxruntime.capi.state'})('secret')\n",
)


@pytest.mark.parametrize(
    ("how", "said"),
    [
        ("list_of_the_model", "the character list does not have the hash"),
        ("list_too_short", "the character list does not fit the model"),
        ("not_a_model", "onnxruntime refuses a model (InvalidProtobuf)"),
    ],
)
def test_a_model_or_list_that_does_not_match_stops_the_start_with_65(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    how: str,
    said: str,
) -> None:
    """Regression: the hashes of the files match, so only a child that builds the sessions
    can tell."""
    directory = _models_dir(tmp_path)
    record = json.loads((directory / "models.json").read_text())
    program = _FAKE_ORT
    if how == "list_of_the_model":
        record["recognizer"]["charset_sha256"] = "0" * 64
    elif how == "list_too_short":
        (directory / "keys.txt").write_text("A")
        record["recognizer"]["charset_file"] = "keys.txt"
        record["recognizer"]["charset_sha256"] = hashlib.sha256(b"A").hexdigest()
    else:
        program = _REFUSING_ORT
    (directory / "models.json").write_text(json.dumps(record))
    assert models.verify(directory) is not None  # the parent's own check passes
    code, opened = _start(tmp_path, monkeypatch, program)
    error = capsys.readouterr().err
    assert (code, opened) == (65, [])
    assert error.startswith("ele-parse 2.3.0: bad models: ") and said in error
    assert error.count("\n") == 1 and "secret" not in error


def test_a_missing_package_stops_the_start_with_78(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real child: ``.venv`` has no ONNX Runtime."""
    if importlib.util.find_spec("onnxruntime") is not None:
        pytest.skip("this environment has ONNX Runtime")
    _models_dir(tmp_path)
    code, opened = _start(tmp_path, monkeypatch, None)
    assert (code, opened) == (78, [])
    assert capsys.readouterr().err == (
        "ele-parse 2.3.0: could not check the recogniser: cannot import onnxruntime\n"
    )


@pytest.mark.parametrize(
    ("outcome", "said"),
    [
        (None, "no child process could be started"),
        (sandbox.Outcome.TIMEOUT, "the check did not finish within 30 s"),
        (sandbox.Outcome.MEMORY, "the child of the check ran out of memory or was killed"),
        (sandbox.Outcome.CRASHED, "the child of the check ended crashed"),
        (sandbox.Outcome.FAILED, "the child of the check ended failed"),
    ],
)
def test_a_check_that_could_not_be_carried_out_stops_the_start_with_78(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    outcome: sandbox.Outcome | None,
    said: str,
) -> None:
    def run(request: dict[str, Any], **kwargs: Any) -> sandbox.ChildResult:
        assert request["op"] == "engine" and request["detector"] is True
        assert kwargs["limits"] == sandbox.Limits(2560, 60, 64, True)
        if outcome is None:
            raise sandbox.NotStarted
        return sandbox.ChildResult(outcome)

    _models_dir(tmp_path)
    monkeypatch.setattr(sandbox, "run", run)
    code, opened = _start(tmp_path, monkeypatch, None)
    assert (code, opened) == (78, [])
    assert capsys.readouterr().err == f"ele-parse 2.3.0: could not check the recogniser: {said}\n"


# -------------------------------------------------------------- live_ocr: the real engine (AC-C-11)
def _live_models() -> Path | None:
    directory = os.environ.get("ELE_PARSE_TEST_MODELS_DIR")
    if not directory or importlib.util.find_spec("onnxruntime") is None:
        return None
    return Path(directory) if (Path(directory) / "models.json").is_file() else None


_NEEDS_OCR: Final = pytest.mark.skipif(
    _live_models() is None,
    reason="needs onnxruntime and ELE_PARSE_TEST_MODELS_DIR with models.json",
)


def _live_read(tmp_path: Path, draw: Callable[[Any], None], **options: Any) -> dict[str, Any]:
    """One page through the service's own path: real children, real lock, real seal."""
    directory = _live_models()
    assert directory is not None
    pdf = _pdf(tmp_path, draw)
    asked = contract.parse_extract(
        {"file": FILE, "pages": [1], "recognize": True, "options": options}
    )
    blob = app.extract_pages(pdf, asked, _config(tmp_path, directory))
    page: dict[str, Any] = json.loads(frames.decode(blob, op="extract").parts[0].data)
    assert "failed" not in page, page
    return page


@pytest.mark.live_ocr
@_NEEDS_OCR
def test_live_the_real_engine_reads_lines_drawn_as_strokes(tmp_path: Path) -> None:
    drawn = ["X12EK", "=A1+K5", "K1-X2", "-K5", "EF27"]

    def draw(page: Any) -> None:
        for row, text in enumerate(drawn):
            _text(page, (100, 50 + 30 * row), text)
        _text(page, (50, 350), "A1K52", 90)

    page = _live_read(tmp_path, draw)
    found = {(line["text"], line["angle"], line["reading"]) for line in page["lines"]}
    print(sorted(found), page["stats"])
    assert found == {(text, 0.0, None) for text in drawn} | {("A1K52", 90.0, "up")}
    assert all(line["conf"] >= 0.8 and line["prims"] for line in page["lines"])


@pytest.mark.live_ocr
@_NEEDS_OCR
def test_live_a_weak_upward_reading_is_read_downwards(tmp_path: Path) -> None:
    page = _live_read(
        tmp_path,
        lambda p: _text(p, (300, 100), "EF27-K1X", 270),
        lines={"min_accept_confidence": 0.99},
        angles=[0, 270],
    )
    print([(line["text"], line["reading"], line["conf"]) for line in page["lines"]])
    assert [(line["text"], line["angle"], line["reading"]) for line in page["lines"]] == [
        ("EF27-K1X", 270.0, "down")
    ]
