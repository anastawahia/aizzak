"""INC-2 ``PR-C`` rework round 2 (``inc-2/pr-c/design.md`` 3.12): the findings of the code and
security reviews in the service (CR-C-4, CR-C-10, S-32, rule 9). Synthetic pages only and no
model; CR-C-9 is in ``test_ele_parse_drawing.py``, CR-C-1 and CR-C-3 are in
``test_ele_parse_scan.py``, the measuring tool's findings in ``test_electrical_f1_ms1.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import __main__ as command_line
from services.ele_parse import app, contract, lines, models, primitives, recognize, sandbox

from tests.unit.test_ele_parse_prc_rework import _strokes
from tests.unit.test_ele_parse_recognize import _models_dir


# ------------------------------------------------------------------- 3.12 rule 9: out of the range
def _accepted_parts(text: str, size: float, font: str, angle: int) -> list[tuple[int, int, int]]:
    """``text`` alone on a page: ``(angle, held, of)`` of every line that would be accepted and is
    not the whole text read the way it stands."""
    turned = angle == 90
    with pymupdf.open() as source:
        page = source.new_page(width=200 if turned else 600, height=600 if turned else 200)
        x, y = (100.3, 500.1) if turned else (40.3, 100.1)
        if font == "single":
            _strokes(page, x, y, text, size, angle)
        else:
            page.insert_text((x, y), text, fontsize=size, fontname=font, rotate=angle)
        data = source.tobytes()
        svg = page.get_svg_image(text_as_path=True) if font != "single" else ""
    if svg:
        with pymupdf.open(stream=svg.encode(), filetype="svg") as as_svg:
            data = as_svg.convert_to_pdf()
    with pymupdf.open(stream=data, filetype="pdf") as document:
        table, _member = primitives.build(document, document[0], primitives.ExtractBudget())
    rows = {row for row in range(table.count) if table.columns["kind"][row] != 5}
    return [
        (line.angle, len(rows & set(line.prims)), len(rows))
        for line in lines.isolate(table.columns, lines.LineOptions()).lines
        if not line.doubtful and not (rows <= set(line.prims) and line.angle == angle)
    ]


@pytest.mark.parametrize(
    ("font", "size", "angle", "texts"),
    [
        # a short line with a letter over or under it: a large text read the wrong way
        ("helv", 22, 90, ("-W0815", "-M08", "=B2")),
        ("helv", 28, 90, ("-X12:3", "-Q0.1", "K1-X2")),
        ("tiro", 24, 90, ("-X1.14", "-M08", "=B2")),
        ("single", 36, 90, ("-X12:3", "=A1+K5", "-Q0.1")),
        ("cour", 28, 90, ("-W0815", "=A1+K5", "K1-X2")),
        # a short line with a large letter at the letter gap of that size
        ("cour", 36, 0, ("-X12:3", "-X1.14", "K1.2")),
    ],
)
def test_rule_9_a_text_above_the_range_is_whole_or_not_accepted(
    font: str, size: float, angle: int, texts: tuple[str, ...]
) -> None:
    assert {text: _accepted_parts(text, size, font, angle) for text in texts} == {
        text: [] for text in texts
    }


def _beside_a_label(draw: Any) -> list[lines.TextLine]:
    """The lines of ``-K1`` in single strokes with ``draw(page)`` around it."""
    with pymupdf.open() as document:
        page = document.new_page(width=300, height=200)
        _strokes(page, 100, 100, "-K1", 11, 0)
        draw(page)
        table, _member = primitives.build(document, page, primitives.ExtractBudget())
    return list(lines.isolate(table.columns, lines.LineOptions()).lines)


@pytest.mark.parametrize("drawing", ["contact bars", "ground symbol"])
def test_rule_9_a_flat_drawing_under_a_label_leaves_it_accepted(drawing: str) -> None:
    def draw(page: Any) -> None:
        widths = (10, 10) if drawing == "contact bars" else (10, 7, 4)
        for number, width in enumerate(widths):
            y = 102 + 3 * number
            page.draw_line((108 - width / 2, y), (108 + width / 2, y), width=0.4)

    label = _beside_a_label(draw)[0]
    assert not label.doubtful


# ------------------------------------------------------------------------- CR-C-4: out of memory
def _engine_error(name: str, text: str) -> Exception:
    """An exception as ONNX Runtime raises it: its own type, in its own module."""
    made = type(name, (Exception,), {"__module__": "onnxruntime.capi.onnxruntime_pybind11_state"})
    return made(text)  # type: ignore[no-any-return]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Fail", "[ONNXRuntimeError] : 1 : FAIL : ... AllocateRawInternal(size_t) Failed to "
                 "allocate memory for requested buffer of size 81425920"),
        ("RuntimeException", "Non-zero status code returned: std::bad_alloc"),
    ],
)  # fmt: skip
def test_cr_c_4_the_engine_out_of_memory_is_an_allocation_failure(name: str, text: str) -> None:
    assert contract.is_allocation_failure(_engine_error(name, text))
    assert not contract.is_allocation_failure(_engine_error(name, "invalid input shape"))
    assert not contract.is_allocation_failure(ValueError(text))  # not the engine's


_OPENBLAS: Final = (
    "OpenBLAS error: Memory allocation still failed after 10 retries, giving up.",
    "OpenBLAS : Program is Terminated. Because you tried to allocate too many memory regions.",
)


@pytest.mark.parametrize(
    ("said", "status", "outcome"),
    [
        (_OPENBLAS[0], 1, sandbox.Outcome.MEMORY),
        (_OPENBLAS[1], 1, sandbox.Outcome.MEMORY),
        ("ImportError", 1, sandbox.Outcome.FAILED),
        ("OpenBLAS warning: precompiled NUM_THREADS exceeded", 1, sandbox.Outcome.FAILED),
        (_OPENBLAS[0], 4, sandbox.Outcome.FAILED),
    ],
)
def test_cr_c_4_openblas_giving_up_is_out_of_memory(
    said: str, status: int, outcome: sandbox.Outcome
) -> None:
    code = f"import sys; sys.stderr.write({said!r}); sys.exit({status})"
    done = sandbox.run(
        {"op": "none"},
        timeout_s=30,
        limits=sandbox.Limits(512, 30),
        answer_bytes=1024,
        argv=[sys.executable, "-c", code],
    )
    assert (done.outcome, done.stdout) == (outcome, b"")


# ------------------------------------------------------------------------- CR-C-10: the deadlines
@pytest.mark.parametrize("name", ["ELE_PARSE_PAGE_TIMEOUT_OCR_S", "ELE_PARSE_PAGE_TIMEOUT_SCAN_S"])
def test_cr_c_10_a_page_deadline_leaves_the_request_time(name: str) -> None:
    assert app.RANGES[name][1:] == (10, 290)
    assert app._bounded({name: "290"}, name) == 290
    with pytest.raises(app.ConfigError, match=name):
        app._bounded({name: "291"}, name)
    assert app.RANGES[name][2] < sandbox.OP_LIMITS["extract_ocr"].range_cap_s


# ----------------------------------------------------------------- S-32: nothing unnamed beside it
def _extra(directory: Path, what: str) -> None:
    if what == "a file":
        (directory / "weights.bin").write_bytes(b"external")
    elif what == "a hidden file":
        (directory / ".weights").write_bytes(b"external")
    elif what == "a directory":
        (directory / "data").mkdir()
    elif what == "a link":
        (directory / "data").symlink_to(directory / "rec.onnx")
    else:  # left over from a model with a list of its own
        (directory / "keys.txt").write_bytes(b"A\nB")


@pytest.mark.parametrize(
    "what", ["a file", "a hidden file", "a directory", "a link", "a list nothing names"]
)
def test_s_32_a_file_that_models_json_does_not_name_stops_the_start(
    tmp_path: Path, what: str, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = _models_dir(tmp_path)
    assert models.verify(directory) is not None
    _extra(directory, what)
    with pytest.raises(models.ModelsError, match="does not name"):
        models.verify(directory)
    with pytest.raises(models.ModelsError, match="does not name"):
        recognize.load(directory, 1)  # the child asks the same
    config = app.Config(stage_root=tmp_path, port=0, models_dir=directory)
    with pytest.raises(models.ModelsError):
        app.make_server(config, host="127.0.0.1")
    assert command_line.EXIT_BAD_MODELS == 65


def test_s_32_a_directory_without_models_json_is_still_no_recogniser(tmp_path: Path) -> None:
    (tmp_path / "lost+found").mkdir()
    assert models.verify(tmp_path) is None
