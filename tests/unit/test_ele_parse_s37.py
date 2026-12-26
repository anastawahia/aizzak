"""S-37: the tall paths of a page are found with one pass over its rows, however many bubbles it
has. The cost is pinned by the work counted, not by the time taken."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from services.ele_parse import lines

from tests.unit.test_ele_parse_prc_rework import _found


def test_s_37_the_tall_paths_look_at_the_rows_once_however_many_bubbles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def draw(page: Any) -> None:
        for n in range(40):
            x, y = 10 + 14 * (n % 20), 20 + 16 * (n // 20)
            page.draw_circle((x, y), 6)
            page.draw_line((x, y + 60), (x + 14, y + 100))

    _found_all, table = _found(draw)
    options = lines.LineOptions()
    page = lines._page(table.columns, lines._rows(table.columns, options), options)
    assert len(page.bubbles) == 40
    looked: list[int] = []
    isin = np.isin

    def counted(element: Any, test: Any, **how: Any) -> Any:
        looked.append(np.asarray(element).size)
        return isin(element, test, **how)

    monkeypatch.setattr(np, "isin", counted)
    lines._tall_paths(page, options)
    assert sum(looked) <= 2 * table.count
