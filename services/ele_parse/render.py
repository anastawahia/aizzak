"""Page rendering by levels and tiles (FR-VEC-09, NFR-I18N-04; LLD 3.1.5).

Runs ONLY inside the child. Three levels of an 8-bit gray PNG cut into tiles of 1,024 pixels:
level 0 is 50 dpi, level 1 is 100 dpi, level 2 is 200 dpi. The page is drawn ONCE per request,
not once per tile (the drawing is the cost, the cut is not): levels ``[0, 1]`` come from one
100 dpi drawing, level 0 being that picture shrunk by half; level ``[2]`` is its own request
because it costs several times more. A level whose pixels would pass the cap of 64 million is
drawn at a lower resolution and the header says which: each level lists its real ``dpi`` and
``scale``. The page's rotation is applied by MuPDF; text in a font the file does not embed is
drawn with MuPDF's built-in fonts, including its CJK fallback.
"""

from __future__ import annotations

import math
from typing import Any, Final

import pymupdf

from services.ele_parse import frames

TILE_PX: Final = 1_024
MAX_PIXELS: Final = 64_000_000
POINTS_PER_INCH: Final = 72.0
LEVEL_DPI: Final = {0: 50.0, 1: 100.0, 2: 200.0}
SCALE_DECIMALS: Final = 6
_SAFETY: Final = 0.999  # a drawing rounds its size up: stay clear of the cap


def _scale_for(page: Any, dpi: float) -> float:
    """The drawing scale for ``dpi``, lowered so the picture stays within ``MAX_PIXELS``."""
    scale = dpi / POINTS_PER_INCH
    width, height = float(page.rect.width), float(page.rect.height)
    pixels = (width * scale) * (height * scale)
    if pixels > MAX_PIXELS:
        scale *= math.sqrt(MAX_PIXELS / pixels) * _SAFETY
    return scale


def _tiles(pix: Any, level: int, page_no: int) -> tuple[list[frames.Part], dict[str, Any]]:
    cols = math.ceil(pix.width / TILE_PX)
    rows = math.ceil(pix.height / TILE_PX)
    parts = []
    for row in range(rows):
        for col in range(cols):
            area = pymupdf.IRect(
                col * TILE_PX,
                row * TILE_PX,
                min((col + 1) * TILE_PX, pix.width),
                min((row + 1) * TILE_PX, pix.height),
            )
            tile = pymupdf.Pixmap(pix.colorspace, area, pix.alpha)
            tile.copy(pix, area)
            parts.append(
                frames.Part(
                    page=page_no,
                    kind="tile",
                    name=f"L{level}/r{row:03d}c{col:03d}.png",
                    data=tile.tobytes("png"),
                )
            )
    info = {"level": level, "width": pix.width, "height": pix.height, "cols": cols, "rows": rows}
    return parts, info


def _draw(page: Any, scale: float) -> Any:
    return page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY, alpha=False
    )


def render(
    page: Any, page_no: int, levels: tuple[int, ...]
) -> tuple[list[frames.Part], dict[str, Any]]:
    """The tiles of ``levels`` (``(0, 1)`` or ``(2,)``) and the extra header keys: ``levels``
    (one entry per level with its pixels, grid, real dpi and scale) and ``tile`` (the edge)."""
    by_level: dict[int, list[frames.Part]] = {}
    entries: list[dict[str, Any]] = []
    base = 1 if 1 in levels else 2
    scale = _scale_for(page, LEVEL_DPI[base])
    pix = _draw(page, scale)
    for level in sorted(levels, reverse=True):
        if level == 0:
            pix.shrink(1)  # in place: half the size of the 100 dpi picture
        level_scale = scale / (2 if level == 0 else 1)
        tiles, info = _tiles(pix, level, page_no)
        info["scale"] = round(level_scale, SCALE_DECIMALS)
        info["dpi"] = round(level_scale * POINTS_PER_INCH, 2)
        by_level[level] = tiles
        entries.append(info)
    entries.sort(key=lambda entry: entry["level"])
    parts = [part for level in sorted(by_level) for part in by_level[level]]
    return parts, {"levels": entries, "tile": TILE_PX, "page": page_no}
