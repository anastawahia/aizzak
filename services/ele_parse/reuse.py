"""Reused drawing groups (FR-VEC-06; LLD 3.1.3): the signal that a symbol is drawn many times.

Two kinds, both found from the primitives and nothing else (no symbol is named here):

* ``xobject``: the primitives one invocation of a Form XObject painted (the innermost form), when
  at least two invocations of a form of that name painted the same shape up to translation
  (needs exact attribution, ``membership``);
* ``shape``: a single path of at least ``MIN_SHAPE_PRIMS`` primitives (a circle of four curves,
  a symbol outline) that occurs at least twice with the same shape and style.

A shape is compared translated to its own corner and quantised to 0.1 pt, so two copies of one
symbol match although their coordinates round differently. Every member primitive gets flag
bit 4 (``reused group member``). Groups are listed by size, then signature, so equal pages give
equal output. Runs ONLY inside the child.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final

from services.ele_parse import contract

if TYPE_CHECKING:  # the table is only annotated here: primitives imports this module
    from services.ele_parse import membership, primitives

MIN_SHAPE_PRIMS: Final = 3
MIN_INSTANCES: Final = 2
MAX_GROUPS: Final = 500
MAX_BOXES: Final = 64
QUANTUM: Final = 10  # hundredths of a point: 0.1 pt
DIGEST_CHARS: Final = 16
_GEOMETRY: Final = ("x0", "y0", "x1", "y1", "cx0", "cy0", "cx1", "cy1")


def extent(cols: Mapping[str, Sequence[int]], i: int) -> tuple[int, int, int, int]:
    """The box of primitive ``i`` in hundredths of a point (x0, y0, x1, y1). A curve and a quad
    carry four more coordinates (control points, the other two corners): they are inside the box,
    which is the control polygon's, so it holds the whole curve."""
    xs = [cols["x0"][i], cols["x1"][i]]
    ys = [cols["y0"][i], cols["y1"][i]]
    if cols["kind"][i] in (contract.KIND_CURVE, contract.KIND_QUAD):
        xs += [cols["cx0"][i], cols["cx1"][i]]
        ys += [cols["cy0"][i], cols["cy1"][i]]
    return min(xs), min(ys), max(xs), max(ys)


def _signature(table: primitives.Table, members: list[int]) -> tuple[str, list[int]]:
    """The digest of ``members`` as a shape and its box in hundredths of a point."""
    cols = table.columns
    boxes = [extent(cols, i) for i in members]
    low_x, low_y = min(b[0] for b in boxes), min(b[1] for b in boxes)
    rows = []
    for i in members:
        kind = cols["kind"][i]
        row: list[int] = [kind, cols["style"][i]]
        # a curve and a quad carry four more coordinates; the other kinds hold zeros there
        names = _GEOMETRY if kind in (contract.KIND_CURVE, contract.KIND_QUAD) else _GEOMETRY[:4]
        for name in names:
            origin = low_x if name.endswith(("x0", "x1")) else low_y
            row.append(round((cols[name][i] - origin) / QUANTUM))
        rows.append(tuple(row))
    digest = hashlib.sha256(repr(rows).encode()).hexdigest()[:DIGEST_CHARS]
    return digest, [
        low_x,
        low_y,
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def _by_path(table: primitives.Table) -> dict[int, list[int]]:
    paths: dict[int, list[int]] = defaultdict(list)
    for position, owner in enumerate(table.owner):
        paths[owner].append(position)
    return paths


def _collect(
    table: primitives.Table, member: membership.Membership | None
) -> dict[tuple[str, str, str], list[tuple[list[int], list[int]]]]:
    """``(kind, name, signature) -> [(member positions, box), ...]``."""
    found: dict[tuple[str, str, str], list[tuple[list[int], list[int]]]] = defaultdict(list)
    paths = _by_path(table)
    for members in paths.values():
        if len(members) >= MIN_SHAPE_PRIMS:
            digest, box = _signature(table, members)
            found[("shape", "", digest)].append((members, box))
    if member is not None and table.attribution == "exact":
        instances: dict[int, list[int]] = defaultdict(list)
        names: dict[int, str] = {}
        for owner, members in paths.items():
            invocation = member.inv[owner]
            if invocation:
                instances[invocation].extend(members)
                # the form that was reused is the innermost one: its own name, not the path
                names[invocation] = member.groups[member.x[owner]][1].rsplit("/", 1)[-1]
        for invocation, members in instances.items():
            digest, box = _signature(table, sorted(members))
            found[("xobject", names[invocation], digest)].append((sorted(members), box))
    return found


def detect(table: primitives.Table, member: membership.Membership | None) -> list[dict[str, Any]]:
    """The reuse groups of the page; sets flag bit 4 on every member primitive."""
    found = _collect(table, member)
    kept = [(key, found[key]) for key in found if len(found[key]) >= MIN_INSTANCES]
    kept.sort(key=lambda item: (-len(item[1]), item[0]))
    groups: list[dict[str, Any]] = []
    flags = table.columns["flags"]
    for number, ((kind, name, digest), instances) in enumerate(kept[:MAX_GROUPS]):
        groups.append(
            {
                "n": number,
                "kind": kind,
                "name": name,
                "signature": digest,
                "instances": len(instances),
                "prims": len(instances[0][0]),
                "boxes": [[v / 100 for v in box] for _members, box in instances[:MAX_BOXES]],
            }
        )
        for members, _box in instances:
            for position in members:
                flags[position] |= contract.FLAG_REUSED
    return groups
