"""``image_area_ratio`` is measured in one space (``QA-B2-5``): the same page gives the same value
at every ``/Rotate``, whatever its ``/UserUnit`` and CropBox. Synthetic PDFs only."""

from __future__ import annotations

from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import inspect

from app.modules.electrical.drawings.adapters.ele_parse_client import signals_from_json
from app.modules.electrical.drawings.domain.classification import classify_page
from app.modules.electrical.drawings.domain.pages import (
    ClassificationThresholds,
    PageKind,
    StageStatus,
)
from tests.unit.support_ele_parse import add_stream

_TURNS: Final = (0, 90, 180, 270)
_Box = tuple[int, int, int, int]


def _document(
    image: _Box,
    *,
    rotate: int,
    unit: float = 1,
    media: _Box = (0, 0, 600, 200),
    crop: _Box | None = None,
) -> Any:
    """One page with one image placed at ``image`` (x0, y0, x1, y1 in PDF user space)."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=200)
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 8), False)
    page.insert_image(page.rect, pixmap=pixmap, keep_proportion=False)
    name = page.get_images()[0][7]
    x0, y0, x1, y1 = image
    content = f"q {x1 - x0} 0 0 {y1 - y0} {x0} {y0} cm /{name} Do Q".encode()
    doc.xref_set_key(page.xref, "Contents", f"{add_stream(doc, content)} 0 R")
    doc.xref_set_key(page.xref, "MediaBox", "[{} {} {} {}]".format(*media))
    if crop is not None:
        doc.xref_set_key(page.xref, "CropBox", "[{} {} {} {}]".format(*crop))
    doc.xref_set_key(page.xref, "Rotate", str(rotate))
    doc.xref_set_key(page.xref, "UserUnit", str(unit))
    return pymupdf.open("pdf", doc.tobytes())


_CROPPED: Final[dict[str, _Box]] = {"media": (50, 70, 650, 270), "crop": (150, 90, 600, 250)}
_CASES: Final[dict[str, tuple[_Box, dict[str, _Box], float]]] = {
    # name: (image, boxes, the share of the visible page it covers)
    "middle": ((200, 50, 350, 150), {}, 0.125),
    "far_end": ((500, 10, 580, 190), {}, 0.12),
    "far_corner": ((520, 120, 600, 200), {}, 80 * 80 / 120_000),
    "over_the_edge": ((500, -50, 700, 250), {}, 100 * 200 / 120_000),
    "off_the_page": ((700, 10, 780, 90), {}, 0.0),
    "offset_boxes_inside": ((500, 100, 590, 180), _CROPPED, 90 * 80 / 72_000),
    "offset_boxes_partly_cropped": ((550, 80, 640, 170), _CROPPED, 50 * 80 / 72_000),
    "offset_boxes_wholly_cropped": ((60, 75, 140, 85), _CROPPED, 0.0),
    "smaller_crop_full_cover": ((0, 0, 600, 200), {"crop": (300, 0, 600, 200)}, 1.0),
}


@pytest.mark.parametrize("unit", [0.5, 1, 3])
@pytest.mark.parametrize("name", list(_CASES))
def test_the_ratio_does_not_depend_on_the_turn(name: str, unit: float) -> None:
    image, boxes, wanted = _CASES[name]
    found = {
        rotate: inspect.page_signals(_document(image, rotate=rotate, unit=unit, **boxes), 1, 10)[
            "image_area_ratio"
        ]
        for rotate in _TURNS
    }
    assert found == dict.fromkeys(_TURNS, pytest.approx(wanted, abs=1e-5))


@pytest.mark.parametrize("rotate", [45, 91, -90, 450])
def test_an_odd_rotate_value_keeps_boxes_and_page_in_one_space(rotate: int) -> None:
    """MuPDF rounds 45 and 91 to a quarter turn that ``page.rotation`` reports as 0, and then
    the boxes come turned, like ``page.rect``."""
    signals = inspect.page_signals(_document((0, 0, 600, 200), rotate=rotate), 1, 10)
    assert signals["image_area_ratio"] == pytest.approx(1.0)


@pytest.mark.parametrize("unit", [1, 2])
@pytest.mark.parametrize("rotate", _TURNS)
def test_a_turned_elongated_scan_is_classified_raster(rotate: int, unit: int) -> None:
    signals = inspect.page_signals(_document((0, 0, 600, 200), rotate=rotate, unit=unit), 1, 10)
    result = classify_page(signals_from_json(signals), ClassificationThresholds())
    assert (result.kind, result.needs_ocr) == (PageKind.RASTER, True)
    assert result.status is StageStatus.SUCCEEDED


@pytest.mark.parametrize("rotate", _TURNS)
def test_a_turn_inherited_from_the_page_tree_is_undone_too(rotate: int) -> None:
    doc = _document((500, 10, 580, 190), rotate=0)
    page = doc[0]
    parent = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
    doc.xref_set_key(page.xref, "Rotate", "null")
    doc.xref_set_key(parent, "Rotate", str(rotate))
    doc = pymupdf.open("pdf", doc.tobytes())
    assert doc[0].rotation == rotate  # the page itself says nothing
    signals = inspect.page_signals(doc, 1, 10)
    assert signals["image_area_ratio"] == pytest.approx(0.12, abs=1e-5)
