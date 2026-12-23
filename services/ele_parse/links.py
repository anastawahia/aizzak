"""Links, named destinations, bookmarks and annotations of a page (FR-VEC-05; LLD 3.1.3).

Runs ONLY inside the child. Everything is READ, nothing is followed: a ``uri`` is a string
for display (cut to 512 characters, controls removed) and a ``launch`` target likewise. A ``gotor``
(a jump into another file) carries that file's name in ``dest`` and the page in THAT file in
``page`` (1-based); the file is never opened.

Spaces (probes on files with a page turned 90 degrees, saved and reopened): ``get_links`` already
returns the box and the destination point in DISPLAYED space (a link on a 300 x 200 page turned
90 degrees: box ``(170, 10, 190, 50)`` for the unrotated ``(10, 10, 50, 30)``, destination
``(180, 10)`` for ``(10, 20)`` on a target turned the same way), so they are copied as they
are, ``/UserUnit`` included. An annotation's ``rect`` is the displayed box taken back through
PyMuPDF's ``derotation_matrix``, the inverse of ``page.rotation_matrix``, so it goes through
THAT one and not the one drawings take (``native_text.rotation_matrix``): with ``/UserUnit`` the
two differ, and only PyMuPDF's undoes what PyMuPDF did.
"""

from __future__ import annotations

from typing import Any, Final

from services.ele_parse import contract

MAX_LINKS: Final = 2_000
MAX_OUTLINE: Final = 5_000
MAX_ANNOTATIONS: Final = 500
MAX_URI_CHARS: Final = 512
MAX_TITLE_CHARS: Final = 256
MAX_ANNOT_TEXT_CHARS: Final = 1_024
DECIMALS: Final = 2
# 5 is a go-to in ANOTHER file: its own kind, never read as a jump inside this document
LINK_KINDS: Final = {1: "goto", 2: "uri", 3: "launch", 4: "named", 5: "gotor"}
ANNOT_KINDS: Final = {"Ink": "ink", "FreeText": "freetext", "Stamp": "stamp"}
Matrix6 = tuple[float, float, float, float, float, float]


def _matrix(page: Any) -> Matrix6:
    m = page.rotation_matrix
    return (float(m.a), float(m.b), float(m.c), float(m.d), float(m.e), float(m.f))


def _point(m: Matrix6, x: float, y: float) -> tuple[float, float]:
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _box(m: Matrix6, rect: Any) -> list[float]:
    a = _point(m, float(rect[0]), float(rect[1]))
    b = _point(m, float(rect[2]), float(rect[3]))
    return [
        round(min(a[0], b[0]), DECIMALS) + 0.0,
        round(min(a[1], b[1]), DECIMALS) + 0.0,
        round(max(a[0], b[0]), DECIMALS) + 0.0,
        round(max(a[1], b[1]), DECIMALS) + 0.0,
    ]


def _link_json(link: dict[str, Any], count: int) -> dict[str, Any]:
    kind = LINK_KINDS.get(int(link.get("kind", 0)), "")
    rect = link["from"]
    entry: dict[str, Any] = {
        "kind": kind,
        "box": [round(float(v), DECIMALS) + 0.0 for v in (rect[0], rect[1], rect[2], rect[3])],
        "page": None,
        "to": None,
        "dest": None,
    }
    page = link.get("page")
    if kind == "goto" and isinstance(page, int) and 0 <= page < count:
        entry["page"] = page + 1
        to = link.get("to")
        if to is not None:
            entry["to"] = [round(float(to[0]), DECIMALS) + 0.0, round(float(to[1]), DECIMALS) + 0.0]
    if kind == "gotor":  # the other file's name (text, never opened) and the page in it
        if isinstance(page, int) and 0 <= page < contract.MAX_PAGE_NUMBER:
            entry["page"] = page + 1
        entry["dest"] = contract.clean(link.get("file") or "", MAX_URI_CHARS)
    elif kind == "named":
        entry["dest"] = contract.clean(
            link.get("name") or link.get("nameddest") or "", MAX_URI_CHARS
        )
    elif kind == "uri":
        entry["dest"] = contract.clean(link.get("uri") or "", MAX_URI_CHARS)
    elif kind == "launch":
        entry["dest"] = contract.clean(link.get("file") or "", MAX_URI_CHARS)
    elif link.get("nameddest"):
        entry["dest"] = contract.clean(link["nameddest"], MAX_URI_CHARS)
    return entry


def page_links(document: Any, page: Any) -> list[dict[str, Any]]:
    """The links of ``page`` in the order MuPDF lists them, at most ``MAX_LINKS``."""
    count = int(document.page_count)
    return [
        _link_json(link, count)
        for link in (page.get_links() or [])[:MAX_LINKS]
        if "from" in link and LINK_KINDS.get(int(link.get("kind", 0)))
    ]


def outline(document: Any) -> list[dict[str, Any]]:
    """Bookmarks as ``{level, title, page}`` (page 1-based, null when it points nowhere), at most
    ``MAX_OUTLINE``."""
    try:
        toc = document.get_toc(simple=True)
    except Exception:
        return []
    count = int(document.page_count)
    return [
        {
            "level": int(level),
            "title": contract.clean(title, MAX_TITLE_CHARS),
            "page": int(number) if 1 <= int(number) <= count else None,
        }
        for level, title, number in toc[:MAX_OUTLINE]
    ]


def page_annotations(page: Any) -> list[dict[str, Any]]:
    """Ink, free-text and stamp annotations (handwriting and review marks; FR-VEC-05): the kind,
    the displayed box and the text, at most ``MAX_ANNOTATIONS``."""
    m = _matrix(page)
    found: list[dict[str, Any]] = []
    for annot in page.annots() or []:
        kind = ANNOT_KINDS.get(str(annot.type[1]))
        if kind is None:
            continue
        info = annot.info or {}
        found.append(
            {
                "kind": kind,
                "box": _box(m, annot.rect),
                "text": contract.clean(info.get("content") or "", MAX_ANNOT_TEXT_CHARS),
            }
        )
        if len(found) >= MAX_ANNOTATIONS:
            break
    return found
