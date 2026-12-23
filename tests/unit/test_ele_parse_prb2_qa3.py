"""QA of INC-2 ``PR-B2``, review round 1 (``99859ea``, ``01352e5``).

* A second generator with an oracle that reads no PDF, for the classes the generator of
  ``test_ele_parse_membership_diff`` does not make: ``merged``, ``form``, ``count``, stray
  ``EMC`` and layers that are on, off or decided by a membership dictionary. Every write paints at
  device ``x = 20 x its number``; the oracle holds, per number, the (form path, marked path) of
  each write that may make a row.
* Failures to start a child other than ``Popen``, and many requests at once on the real server.

Synthetic PDFs only, generated in ``tmp_path``.
"""

from __future__ import annotations

import json
import os
import random
import struct
import threading
import urllib.error
import urllib.request
import zlib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Final

import pymupdf
import pytest
from services.ele_parse import app, frames, membership, primitives, sandbox

from tests.unit.support_ele_parse import add_object, add_stream, extract, same_descriptors

_FORM: Final = "/Type/XObject/Subtype/Form/BBox[0 0 14000 300]"
_STEP: Final = 2000  # hundredths between the starts of two writes; a path is at most 500 wide
Labels = tuple[str, str]  # (XObject path, marked-content path)


class _Page:
    def __init__(self, seed: int) -> None:
        self.random = random.Random(seed)
        self.doc = pymupdf.open()
        self.page = self.doc.new_page(width=14000, height=300)
        on, off = self.doc.add_ocg("on", on=True), self.doc.add_ocg("off", on=False)
        self.layers = [
            f"{on} 0 R",
            f"{off} 0 R",
            f"{self._ocmd(f'/OCGs[{on} 0 R]/P/AllOff')} 0 R",
            f"{self._ocmd(f'/OCGs[{on} 0 R {off} 0 R]/P/AnyOn')} 0 R",
            f"{self._ocmd(f'/VE[/Not {on} 0 R]')} 0 R",
        ]
        self.off = off
        self.resources: dict[str, dict[str, str]] = defaultdict(dict)
        self.truth: dict[int, list[tuple[str, Labels]]] = defaultdict(list)
        self.writes = 0
        self.names = 0
        self.stray = False  # a surplus ``EMC`` on the page itself

    def _ocmd(self, entries: str) -> int:
        return add_object(self.doc, f"<</Type/OCMD{entries}>>")

    def number(self) -> int:
        self.writes += 1
        return self.writes

    def define(self, category: str, value: str) -> str:
        self.names += 1
        self.resources[category][f"N{self.names}"] = value
        return f"N{self.names}"

    def form(self, body: str, extra: str = "", name: str | None = None) -> str:
        xref = add_stream(self.doc, body.encode(), f"<<{_FORM}{extra}>>")
        if name is None:
            return self.define("XObject", f"{xref} 0 R")
        self.resources["XObject"][name] = f"{xref} 0 R"
        return name

    def geometry(self, number: int, shift: int) -> str:
        x = 20 * number - shift
        return self.random.choice(
            (f"{x} 10 m {x} 20 l", f"{x} 10 5 5 re", f"{x} 10 m {x} 20 {x + 3} 20 {x + 4} 9 c")
        )

    def write(self, shift: int, forms: list[str], marked: list[str], out: list[str]) -> None:
        number = self.number()
        path = self.geometry(number, shift)
        xpath = "/".join(forms)
        own = (xpath, "/".join([*marked, f"M{number}"]))
        paint = self.random.choice(("S", "f", "B", "f path S", "split"))
        if paint == "split":  # one path under two sections: get_cdrawings makes one of them
            other = (xpath, "/".join([*marked, f"Q{number}"]))
            self.truth[number] += [("f", own), ("s", other)]
            out.append(f"/M{number} BMC {path} f EMC /Q{number} BMC {path} S EMC")
            return
        kinds = {"S": "s", "f": "f", "B": "fs", "f path S": "fs"}[paint]
        self.truth[number] += [(kind, own) for kind in kinds]
        body = f"{path} f {path} S" if paint == "f path S" else f"{path} {paint}"
        out.append(f"/M{number} BMC {body} EMC")

    def invoke(self, depth: int, shift: int, forms: list[str], marked: list[str]) -> str:
        self.names += 1
        name = f"F{self.names}"
        move = self.random.choice((0, 0, 7))
        variant = self.random.choice(("plain", "plain", "stray_emc", "left_open", "open_path"))
        body = self.block(depth + 1, shift + move, [*forms, name], marked)
        if variant == "stray_emc":  # a form cannot close its invoker's section
            body = f"EMC EMC {body}"
        elif variant == "left_open":  # and what it leaves open ends with it
            body = f"{body} /Z BMC"
        elif variant == "open_path":
            body = f"{body} 5 5 m 9 9 l"
        self.form(body, f"/Matrix[1 0 0 1 {move} 0]" if move else "", name)
        return f"/{name} Do"

    def twin(self, shift: int, forms: list[str], marked: list[str]) -> str:
        """A write MuPDF does not draw, on the geometry of one it may."""
        number = self.number()
        path = self.geometry(number, shift)
        how = self.random.choice(("no_pattern", "layer_off", "form_off", "postscript"))
        if how == "no_pattern":
            hidden = f"q /Pattern cs {path} f Q"
        elif how == "layer_off":
            used = self.define("Properties", f"{self.off} 0 R")
            hidden = f"/OC /{used} BDC {path} f EMC"
        else:
            extra = f"/OC {self.off} 0 R" if how == "form_off" else "/Subtype2/PS"
            hidden = f"/{self.form(f'{path} f', extra)} Do"
        if self.random.random() < 0.5:
            return hidden
        own = ("/".join(forms), "/".join([*marked, f"M{number}"]))
        self.truth[number].append(("f", own))
        return f"{hidden} /M{number} BMC {path} f EMC"

    def open_across_do(self, shift: int, forms: list[str], marked: list[str]) -> str:
        """A path left open across a ``Do``."""
        number = self.number()
        x = 20 * number - shift
        self.names += 1
        name = f"F{self.names}"
        self.form(self.random.choice(("", f"{x} 20 l S", "n", "q Q")), "", name)
        marks = "/".join([*marked, f"M{number}"])
        self.truth[number] += [
            ("s", ("/".join(forms), marks)),
            ("s", ("/".join([*forms, name]), marks)),
        ]
        return f"/M{number} BMC {x} 10 m {x} 15 l /{name} Do S EMC"

    def block(self, depth: int, shift: int, forms: list[str], marked: list[str]) -> str:
        r, out = self.random, []
        for _ in range(r.randint(1, 4)):
            kind = r.choice(("write",) * 8 + ("section", "form", "layer", "twin", "open", "stray"))
            if depth >= 3 and kind in ("section", "form", "layer"):
                kind = "write"
            if kind == "write":
                self.write(shift, forms, marked, out)
            elif kind == "section":
                tag = r.choice("ABC")
                out.append(f"/{tag} BMC {self.block(depth + 1, shift, forms, [*marked, tag])} EMC")
            elif kind == "layer":
                used = self.define("Properties", r.choice(self.layers))
                inner = self.block(depth + 1, shift, forms, [*marked, "OC"])
                out.append(f"/OC /{used} BDC {inner} EMC")
            elif kind == "form":
                out.append(self.invoke(depth, shift, forms, marked))
            elif kind == "twin":
                out.append(self.twin(shift, forms, marked))
            elif kind == "open":
                out.append(self.open_across_do(shift, forms, marked))
            elif not depth and not marked and r.random() < 0.3:
                self.stray = True
                out.append("EMC")
            else:
                out.append("/Z BMC EMC q Q")
        return " ".join(out)

    def build(self) -> pymupdf.Document:
        body = " ".join(self.block(0, 0, [], []) for _ in range(self.random.randint(1, 2)))
        self.page.set_contents(add_stream(self.doc, body.encode()))
        held = "".join(
            f"/{category}<<{''.join(f'/{n} {v}' for n, v in entries.items())}>>"
            for category, entries in self.resources.items()
        )
        self.doc.xref_set_key(self.page.xref, "Resources", f"<<{held}>>")
        return self.doc


def _rows(frame: Any) -> list[tuple[int, list[str], Labels]]:
    """``(x0 in hundredths, paints, labels)`` of each row of the page's bundle."""
    blob = next(p for p in frame.parts if p.kind == "primitives").data
    _magic, _version, count, *_rest, blocks_count = struct.unpack_from("<4sIIIIII", blob)
    offset, blocks = 28 + 8 * blocks_count, []
    for i in range(blocks_count):
        size = struct.unpack_from("<II", blob, 28 + 8 * i)[1]
        blocks.append(zlib.decompress(blob[offset : offset + size]))
        offset += size
    groups = json.loads(blocks[-1])
    names = [name for name, _code in primitives.COLUMNS]
    column = {
        name: struct.unpack(f"<{count}{code}", blocks[names.index(name)])
        for name, code in primitives.COLUMNS
    }
    return [
        (
            column["x0"][i],
            [kind for kind, bit in (("f", 2), ("s", 4)) if column["flags"][i] & bit],
            (groups[column["xobject"][i]][1], groups[column["mc"][i]][1]),
        )
        for i in range(count)
    ]


def test_ac3_no_exact_row_is_mislabelled_by_merges_forms_layers_or_stray_marks(
    tmp_path: Path,
) -> None:
    tally: Counter[str] = Counter()
    wrong: list[Any] = []
    strayed = 0  # exact pages with a surplus ``EMC``: harmless, their labels are judged below
    path = tmp_path / "page.pdf"
    for seed in range(600):
        made = _Page(seed)
        path.write_bytes(made.build().tobytes())
        frame = extract(path)
        meta = json.loads(frame.parts[0].data)
        assert "failed" not in meta, (seed, meta)
        reason = meta["stats"]["unattributed"]
        tally[reason or "exact"] += 1
        if reason is not None:
            continue
        strayed += made.stray
        for x0, paints, labels in _rows(frame):
            number, rest = divmod(x0, _STEP)
            if number and (  # number 0: the open path a form leaves, left of the first write
                rest > 500 or any((kind, labels) not in made.truth[number] for kind in paints)
            ):
                wrong.append((seed, number, paints, labels, made.truth.get(number)))
    assert wrong == [], (len(wrong), wrong[:5], dict(tally))
    # the classes this generator is for were all met, and it did not pass by refusing everything
    assert {"merged", "form", "count", "hidden"} <= set(tally), dict(tally)
    assert strayed > 0
    assert tally["exact"] > 60, dict(tally)


# ------------------------------------------------------------------ refusals no other test held
@pytest.mark.parametrize(("select", "paint"), [("cs /P scn", "f"), ("CS /P SCN", "S")])
def test_ac3_a_shading_pattern_is_refused_by_name(tmp_path: Path, select: str, paint: str) -> None:
    space, rest = select.split(" ", 1)
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    content = f"10 100 m 90 100 l S q /Pattern {space} {rest} 10 10 50 50 re {paint} Q"
    page.set_contents(add_stream(doc, content.encode()))
    doc.xref_set_key(
        page.xref,
        "Resources",
        "<</Pattern<</P<</PatternType 2/Shading<</ShadingType 2/ColorSpace/DeviceGray"
        "/Coords[0 0 100 0]/Function<</FunctionType 2/Domain[0 1]/N 1>>>>>>>>>>",
    )
    (tmp_path / "shading.pdf").write_bytes(doc.tobytes())
    meta = json.loads(extract(tmp_path / "shading.pdf").parts[0].data)
    assert meta["stats"]["unattributed"] == "pattern", meta["stats"]


@pytest.mark.parametrize("left", ["5 5 m 9 9 l", "5 5 m"])
def test_ac3_a_path_a_form_leaves_open_is_refused(tmp_path: Path, left: str) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    form = add_stream(doc, left.encode(), f"<<{_FORM}>>")
    page.set_contents(add_stream(doc, b"/Fm Do 20 20 l S"))
    doc.xref_set_key(page.xref, "Resources", f"<</XObject<</Fm {form} 0 R>>>>")
    (tmp_path / "open.pdf").write_bytes(doc.tobytes())
    meta = json.loads(extract(tmp_path / "open.pdf").parts[0].data)
    assert meta["stats"]["unattributed"] == "form", meta["stats"]


def _traced(content: bytes, forms: list[tuple[str, str]] | None = None) -> str:
    """The reason (or ``exact``) for a page of ``content``; ``forms`` are ``(name, body)``, all
    of them in the page's resources, which a form without its own inherits."""
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    held = "".join(
        f"/{name} {add_stream(doc, body.encode(), f'<<{_FORM}>>')} 0 R"
        for name, body in forms or []
    )
    page.set_contents(add_stream(doc, content))
    doc.xref_set_key(page.xref, "Resources", f"<</XObject<<{held}>>>>")
    opened = pymupdf.open("pdf", doc.tobytes())
    paths = [
        p for p in opened[0].get_cdrawings(extended=True) if p["type"] in primitives.PATH_TYPES
    ]
    return membership.trace(opened[0], paths, 1_000_000).reason or "exact"


_LINE: Final = b"10 10 m 90 10 l S "
_CHAIN: Final = [(f"F{i}", f"/F{i + 1} Do") for i in range(13)] + [("F13", "1 1 m 2 2 l S")]


@pytest.mark.parametrize(
    ("content", "forms", "reason"),
    [
        (b"/A BMC " * 65 + _LINE + b"EMC " * 65, [], "groups"),
        (b"/ BMC " + _LINE, [], "tag"),  # no EMC: only the empty name can refuse it
        (b"/F Do", [("F", "1 1 m 2 2 l S /F Do")], "form"),
        (b"/F0 Do", _CHAIN, "form"),
    ],
    ids=["section_depth", "empty_tag", "self_invoking", "form_depth"],
)
def test_ac3_the_tracers_own_bounds_hold_without_the_pre_scan(
    content: bytes, forms: list[tuple[str, str]], reason: str
) -> None:
    """The pre-scan judges most of these pages first; the tracer must not depend on it."""
    assert _traced(content, forms) == reason


def test_ac3_the_tracer_bounds_the_graphics_states_it_keeps() -> None:
    """MuPDF refuses to draw such a page before the tracer sees it, so the tracer is asked
    alone."""
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.set_contents(add_stream(doc, b"q " * 4097 + _LINE))
    assert membership.trace(page, [], 1_000).reason == "interpreter"


@pytest.mark.parametrize(
    "body",
    ["Q Q 1 0 0 1 50 50 cm", "q 1 0 0 1 50 50 cm q 2 0 0 2 0 0 cm"],
    ids=["restores_too_often", "never_restores"],
)
def test_ac3_a_form_with_unbalanced_q_does_not_cost_its_invoker_exact(body: str) -> None:
    content = b"q 1 0 0 1 5 5 cm q /F Do Q " + _LINE + b"Q " + _LINE
    assert _traced(content, [("F", body)]) == "exact"


def test_ac3_a_name_that_is_not_utf8_is_still_reported(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    form = add_stream(doc, _LINE, f"<<{_FORM}>>")
    page.set_contents(add_stream(doc, b"/A#E9 BMC /F#E9 Do EMC"))
    doc.xref_set_key(page.xref, "Resources", f"<</XObject<</F#E9 {form} 0 R>>>>")
    (tmp_path / "latin.pdf").write_bytes(doc.tobytes())
    frame = extract(tmp_path / "latin.pdf")
    meta = json.loads(frame.parts[0].data.decode("utf-8"))
    assert meta["attribution"] == "exact", meta["stats"]
    assert _rows(frame)[0][2] == ("F\u00e9", "A\u00e9")


# ------------------------------------------------------------------ a child that cannot start
def _children() -> set[str]:
    found: set[str] = set()
    for task in os.listdir("/proc/self/task"):
        try:
            found |= set(Path(f"/proc/self/task/{task}/children").read_text().split())
        except OSError:
            continue
    return found


@pytest.mark.parametrize("fails", ["pipe", "dup", "first_reader", "second_reader"])
def test_ac6_a_child_that_cannot_be_read_leaves_nothing_behind(
    monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    children = _children()
    with same_descriptors():
        if fails in ("pipe", "dup"):

            def refuse(*_args: Any) -> Any:
                raise OSError(24, "Too many open files")

            monkeypatch.setattr(sandbox.os, fails, refuse)
        else:
            real, started = threading.Thread.start, []

            def start(thread: threading.Thread) -> None:
                if isinstance(thread, sandbox._BoundedReader):
                    started.append(thread)
                    if len(started) == (1 if fails == "first_reader" else 2):
                        raise RuntimeError("can't start new thread")
                real(thread)

            monkeypatch.setattr(threading.Thread, "start", start)
        with pytest.raises(sandbox.NotStarted) as raised:
            sandbox.run(
                {},
                timeout_s=20.0,
                limits=sandbox.Limits(256, 30),
                answer_bytes=1024,
                argv=["/bin/cat"],
            )
    monkeypatch.undo()
    assert (raised.value.status, raised.value.code) == (503, "busy")
    assert _children() <= children
    assert not [t for t in threading.enumerate() if isinstance(t, sandbox._BoundedReader)]


def test_ac6_many_requests_at_once_get_an_answer_or_busy_and_give_every_slot_back(
    tmp_path: Path,
) -> None:
    name = "00000000-0000-0000-0000-000000000001/00000000-0000-0000-0000-000000000002.pdf"
    (tmp_path / name).parent.mkdir()
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page(width=300, height=200).draw_line((10, 10), (100, 10))
    (tmp_path / name).write_bytes(doc.tobytes())
    # a handler thread may still be closing its connection when the client has its answer
    with same_descriptors(settle_s=10.0):
        server = app.make_server(app.Config(stage_root=tmp_path, port=0), host="127.0.0.1")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/documents/extract"
        body = json.dumps({"file": name, "pages": [1, 2, 3]}).encode()

        def ask(_number: int) -> str:
            request = urllib.request.Request(
                url, data=body, headers={"Content-Type": "application/json"}
            )
            try:
                with urllib.request.urlopen(request, timeout=60) as answer:
                    frame = frames.decode(answer.read(), op="extract")
            except urllib.error.HTTPError as error:
                return str(json.loads(error.read())["code"])
            pages = [json.loads(p.data) for p in frame.parts if p.kind == "page_json"]
            return "ok" if [p.get("failed") for p in pages] == [None, None, None] else str(pages)

        children = _children()
        try:
            with ThreadPoolExecutor(8) as pool:
                answers = Counter(pool.map(ask, range(8)))
            assert set(answers) <= {"ok", "busy"} and answers["ok"] >= 1, answers
            assert ask(0) == "ok"
            slots = app.Config(stage_root=tmp_path).max_children
            assert [server.children.acquire(timeout=5) for _ in range(slots)] == [True] * slots
            assert _children() <= children
        finally:
            server.shutdown()
            server.server_close()
