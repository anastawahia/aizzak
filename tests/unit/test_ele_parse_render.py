"""``services/ele_parse/render.py`` (BT3; INC2-AC-7, the ele-parse share): the three levels, the
tiles of 1,024 pixels, the 64 MP cap, the page's rotation, and the CJK fallback.

PDFs are generated in ``tmp_path``. The signed links and the ``no-store`` header of the AC belong
to the worker's change; this file proves the bytes that change will store.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pymupdf
import pytest
from services.ele_parse import child, frames, render


def _pdf(
    tmp_path: Path, width: float, height: float, *, rotate: int = 0, name: str = "p.pdf"
) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=width, height=height)
    page.draw_rect(pymupdf.Rect(20, 20, width - 20, height - 20), fill=(0.8, 0.8, 0.8))
    page.draw_line((10, 10), (width - 10, height - 10), width=3)
    page.insert_text((40, 60), "-K5 =A1+P2-X1.14", fontsize=14)
    if rotate:
        page.set_rotation(rotate)
    path = tmp_path / name
    doc.save(str(path))
    doc.close()
    return path


def run(path: Path, levels: list[int], page: int = 1) -> frames.Frame:
    answer = child.handle({"op": "render", "path": str(path), "page": page, "levels": levels})
    assert isinstance(answer, bytes), answer
    return frames.decode(answer, max_bytes=frames.MAX_RENDER_ANSWER)


def tiles(frame: frames.Frame, level: int) -> list[frames.Part]:
    return [p for p in frame.parts if p.kind == "tile" and p.name.startswith(f"L{level}/")]


def png_size(part: frames.Part) -> tuple[int, int]:
    pix = pymupdf.Pixmap(part.data)
    assert pix.colorspace.n == 1 and not pix.alpha  # 8-bit gray
    return pix.width, pix.height


def test_ac7_levels_zero_and_one_come_in_tiles_of_at_most_1024_pixels(tmp_path: Path) -> None:
    frame = run(_pdf(tmp_path, 1000, 800), [0, 1])
    header = {level["level"]: level for level in frame.header["levels"]}
    assert set(header) == {0, 1} and frame.header["tile"] == 1024 and frame.header["op"] == "render"
    one = header[1]
    assert (one["width"], one["height"]) == (1389, 1112)  # 100 dpi
    assert (one["cols"], one["rows"], one["dpi"]) == (2, 2, 100.0)
    zero = header[0]
    assert (zero["width"], zero["height"], zero["cols"], zero["rows"]) == (695, 556, 1, 1)
    assert zero["dpi"] == 50.0
    for level in (0, 1):
        parts = tiles(frame, level)
        assert len(parts) == header[level]["cols"] * header[level]["rows"]
        assert all(max(png_size(p)) <= 1024 for p in parts)
    sizes = sorted(png_size(p) for p in tiles(frame, 1))
    assert sizes == [(365, 88), (365, 1024), (1024, 88), (1024, 1024)]


def test_ac7_level_two_is_a_request_of_its_own_at_200_dpi(tmp_path: Path) -> None:
    frame = run(_pdf(tmp_path, 1000, 800), [2])
    (level,) = frame.header["levels"]
    assert (level["level"], level["dpi"], level["width"], level["height"]) == (2, 200.0, 2778, 2223)
    assert (level["cols"], level["rows"]) == (3, 3) and len(tiles(frame, 2)) == 9
    assert [p.name for p in tiles(frame, 2)][:2] == ["L2/r000c000.png", "L2/r000c001.png"]
    assert all(p.page == 1 for p in frame.parts)


def test_ac7_the_tiles_put_back_together_are_the_drawing(tmp_path: Path) -> None:
    path = _pdf(tmp_path, 1000, 800)
    frame = run(path, [0, 1])
    one = next(level for level in frame.header["levels"] if level["level"] == 1)
    whole = pymupdf.open(str(path))[0].get_pixmap(
        matrix=pymupdf.Matrix(one["scale"], one["scale"]), colorspace=pymupdf.csGRAY, alpha=False
    )
    canvas = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, whole.width, whole.height), False)
    for part in tiles(frame, 1):
        row, col = int(part.name[4:7]), int(part.name[8:11])
        tile = pymupdf.Pixmap(part.data)
        tile.set_origin(col * 1024, row * 1024)
        canvas.copy(tile, tile.irect)
    assert canvas.samples == whole.samples


def test_ac7_the_pixel_cap_lowers_the_resolution_and_the_header_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(render, "MAX_PIXELS", 1_000_000)
    frame = run(_pdf(tmp_path, 1000, 800), [2])
    (level,) = frame.header["levels"]
    assert level["width"] * level["height"] <= 1_000_000
    assert level["dpi"] < 200.0 and level["scale"] == pytest.approx(level["dpi"] / 72, rel=1e-3)
    both = run(_pdf(tmp_path, 1000, 800), [0, 1])
    pixels = {lv["level"]: lv["width"] * lv["height"] for lv in both.header["levels"]}
    assert pixels[1] <= 1_000_000 and pixels[0] < pixels[1] / 3  # level 0 is half the size of 1


def test_ac7_the_cap_of_the_design_is_64_million_pixels() -> None:
    assert render.MAX_PIXELS == 64_000_000 and render.TILE_PX == 1024
    assert render.LEVEL_DPI == {0: 50.0, 1: 100.0, 2: 200.0}

    # an A0 sheet at 200 dpi is about 62 MP: inside the cap, drawn as asked
    sheet = SimpleNamespace(rect=SimpleNamespace(width=2384.0, height=3370.0))
    assert render._scale_for(sheet, 200.0) == pytest.approx(200 / 72)
    huge = SimpleNamespace(rect=SimpleNamespace(width=5000.0, height=5000.0))
    scale = render._scale_for(huge, 200.0)
    assert (5000 * scale) ** 2 <= 64_000_000 and scale < 200 / 72


def test_ac7_the_pages_rotation_is_applied(tmp_path: Path) -> None:
    frame = run(_pdf(tmp_path, 600, 300, rotate=90), [0, 1])
    one = next(level for level in frame.header["levels"] if level["level"] == 1)
    assert (one["width"], one["height"]) == (417, 834)  # the displayed page is 300 x 600


def test_ac7_two_runs_give_byte_identical_frames(tmp_path: Path) -> None:
    path = _pdf(tmp_path, 700, 500)
    first = child.handle({"op": "render", "path": str(path), "page": 1, "levels": [0, 1]})
    second = child.handle({"op": "render", "path": str(path), "page": 1, "levels": [0, 1]})
    assert first == second and isinstance(first, bytes)


def test_ac7_a_font_that_is_not_embedded_is_drawn_with_the_builtin_cjk_font(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=100)
    page.insert_text((20, 60), "断路器 电机", fontsize=24, fontname="china-s")
    path = tmp_path / "zh.pdf"
    doc.save(str(path))
    frame = run(path, [1])
    pix = pymupdf.Pixmap(tiles(frame, 1)[0].data)
    assert min(pix.samples) < 128  # ink: the text was not left blank (NFR-I18N-04)


def test_a_page_past_the_document_is_bad_range(tmp_path: Path) -> None:
    answer = child.handle(
        {"op": "render", "path": str(_pdf(tmp_path, 300, 200)), "page": 4, "levels": [0, 1]}
    )
    assert isinstance(answer, dict) and answer["code"] == "bad_range"


def test_the_frame_holds_nothing_but_tiles_for_the_asked_page(tmp_path: Path) -> None:
    frame: Any = run(_pdf(tmp_path, 400, 300), [0, 1], page=1)
    assert {p.kind for p in frame.parts} == {"tile"}
    assert [p.page for p in frame.parts] == [1] * len(frame.parts)
