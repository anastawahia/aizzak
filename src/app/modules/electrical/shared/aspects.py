"""FR-IDX-01: the keys a designation is found by, one per aspect and per prefix-run of its chain.

``=A1+P2-K5:13`` is found by ``-K5``, ``K5``, ``K5:13``, ``=A1`` and ``+P2``: the kernel's
``search_keys`` (``normalization``, ``reference_designation``) give the product forms, and the
keys here give the aspects and the runs of them. Pure and bounded: the chain is cut at
``MAX_ASPECT_KEYS`` keys, and nothing is compiled or parsed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from app.modules.electrical.shared.kinds import Aspect

MAX_ASPECT_KEYS: Final = 16  # the column's own bound (LLD 4.1: cardinality(aspect_keys) <= 16)


def aspect_keys(aspects: Sequence[Aspect]) -> tuple[str, ...]:
    """Every aspect alone, then every prefix-run of the chain from its start (two aspects, three,
    ...), canonical, deduplicated, in that order and at most ``MAX_ASPECT_KEYS``:
    ``=A1+P2-K5`` gives ``("=A1", "+P2", "-K5", "=A1+P2", "=A1+P2-K5")``. A chain of one aspect
    gives its own key only. No aspect gives no key."""
    keys: dict[str, None] = {}
    for aspect in aspects[:MAX_ASPECT_KEYS]:
        keys.setdefault(f"{aspect.prefix}{aspect.code}")
    run = ""
    for count, aspect in enumerate(aspects[:MAX_ASPECT_KEYS], start=1):
        run += f"{aspect.prefix}{aspect.code}"
        if count > 1:
            keys.setdefault(run)
    return tuple(keys)[:MAX_ASPECT_KEYS]
