"""F1-MS-1 (``inc-1/f1/design.md`` 4.6, LLD 5.5, ``inc-2/pr-c/design.md`` 3.6): which recogniser
reads the drawn text of the held-out pages best, and whether the fallback scan is worth turning
on.

**This is a tool, not a test** (no ``test_`` prefix); ``tests/unit/test_electrical_f1_ms1.py``
pins it on made-up pages and a fake runner. It is run by a human on the host at gate ``G2``, on
real drawings; **everything it reads and everything raw it makes stays outside the repository**,
and the report holds counts, times and hashes only -- no text of a drawing and no file name.

For every candidate model and every page it runs ``python -m services.ele_parse`` in a container
with no network, a read-only root and no capabilities: ``extract --recognize`` (route V1, the
isolated lines), then ``scan`` of what the lines left uncovered and ``scan`` of the title block,
each alone (the F routes). Route V2 (voting) is not measured: nothing of it is built
(INC2-D-19). The corrections of FR-ID-18 are not built either.

* **The verdict** reads one thread count (``scored_at_threads``) and, of it, only the operations
  of the candidate's chosen route. The rest is reported and judges nothing. It takes no candidate
  when the copy check of any page could not be carried out: gate condition (1) is then unproven.
* **Seconds** are the same for every operation: the whole command in the container, by the clock
  of its parent. It includes the start of the command and of its children, which the running
  service pays only in part, so it is not an underestimate.
* **Scans** are planned as LLD 3.6.5 says (``regions_of``, ``title_region``). What differs from
  the worker is in the report (``scan_plan``).

Inputs, all JSON::

    truth   {"schema": 1, "documents": [{"file": "<name in --samples>", "sha256": "<hex64>",
              "pages": [{"page": 1, "type": "index|control|three_line|other",
                         "identifiers": ["<as printed>"],
                         "lines": [{"text": "...", "box": [x0, y0, x1, y1]}],
                         "title_block": [x0, y0, x1, y1]}]}]}          # lines, title_block optional
    tuning  the same shape; only its documents and pages are used (they must not be held out)
    candidates  {"schema": 1, "candidates": [{"name": "PP-OCRv4_mobile", "generation": 4,
                  "recognizer": {"file": "<path>", "sha256": "...", "charset_file": null,
                                 "charset_sha256": "..."},
                  "detector": {"file": "<path>", "sha256": "..."},
                  "license": "Apache-2.0"}]}

Run: ``.venv/bin/python -m tests.eval.electrical.f1_ms1 --truth T --tuning U --samples DIR
--candidates C --work DIR --out report.json --image aizzak/ele-parse:<tag>
[--options FILE] [--ocr-memory-mb N]``. The image is never pulled. ``--work`` is empty, or was
made by this tool: what is in it is deleted.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from services.ele_parse import SERVICE_VERSION, app, contract, models

from app.modules.electrical.drawings.adapters.rule_files import PackagedRuleSource
from app.modules.electrical.shared.parser import IdentifierParser
from tests.eval.electrical import recovery
from tests.eval.electrical.framework import current_commit, fingerprint

ROOT: Final = Path(__file__).resolve().parents[3]

# --------------------------------------------------------------------------- the gate's own numbers
MIN_PAGES: Final = 20
MIN_IDENTIFIERS: Final = 1_000
BASELINE_GENERATION: Final = 4  # (1) a newer one only if it is no worse than v4
CLOSE: Final = 0.005  # (2) exact rates this near count as equal: the smaller and faster wins
MAX_MEAN_PAGE_S: Final = 15.0  # (3)
MAX_CHILD_MIB: Final = 2_560  # (4) the limit of the recognising child
PROJECT_PAGES: Final = 500
PROJECT_CHILDREN: Final = 2
MAX_PROJECT_MIN: Final = 25.0  # NFR-PERF-01
THREADS: Final = (1, 2, 4)
SCORED_THREADS: Final = 2
# the plan of a scan (LLD 3.6.5): the fullest uncovered boxes first
MAX_REGIONS: Final = 8
MAX_REGION_SHARE: Final = 0.35
REGION_PAD_PT: Final = 4.0
# a line read this surely inside the title block's cell makes its scan unneeded (D-19, 2)
READS_CONFIDENCE: Final = contract.LINE_OPTIONS["min_line_confidence"][0]
SCAN_FACTOR: Final = 0.8  # ``scan_confidence_factor`` of a request without options

MEMORY_SETTING: Final = "ELE_PARSE_OCR_MEMORY_MB"
JOB_TIMEOUT_S: Final = 900.0
_KILLED: Final = 137  # the exit status of a container the kernel or ``docker`` killed
_HUNG: Final = 124  # the code given to a command of a container that was removed
_MARKER: Final = ".f1_ms1"  # says that a work directory is this tool's
# what ``--mount`` would read as its own syntax
_NOT_IN_A_MOUNT: Final = (",", '"', "\n", "\r")

PAGE_TYPES: Final = ("index", "control", "three_line", "other")
ROUTES: Final = ("V1", "F_uncovered", "F_title", "F", "scan_only")
_NAME: Final = re.compile(r"[A-Za-z0-9_.-]{1,64}", re.ASCII)
_HEX64: Final = re.compile(r"[0-9a-f]{64}", re.ASCII)

# run in the container: the commands (JSON lists of arguments) at once; numbers alone on stdout
WRAPPER: Final = """
import json, resource, subprocess, sys, time
from importlib import metadata
started = time.monotonic()
running = [subprocess.Popen([sys.executable, '-m', 'services.ele_parse', *arguments],
                            stdout=subprocess.DEVNULL) for arguments in json.loads(sys.argv[1])]
codes = [child.wait() for child in running]
try:
    engine = metadata.version('onnxruntime')
except metadata.PackageNotFoundError:
    engine = 'unknown'
print(json.dumps({'codes': codes, 'seconds': time.monotonic() - started, 'onnxruntime': engine,
                  'max_rss_kib': resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss}))
"""


class F1Error(Exception):
    """The measurement cannot be made; the text names a place (by number), never its content."""


# --------------------------------------------------------------------------------------- the inputs
@dataclass(frozen=True, slots=True)
class TruthPage:
    pdf: Path
    sha256: str
    number: int
    kind: str
    identifiers: frozenset[recovery.Identifier]
    lines: tuple[recovery.Line, ...]
    title_block: tuple[float, float, float, float] | None


@dataclass(frozen=True, slots=True)
class Candidate:
    name: str
    generation: int
    recognizer: Mapping[str, Any]
    detector: Mapping[str, Any]
    license: str  # of the model, as its card states it (NFR-LIC-04)


def _mountable(path: Path, what: str) -> Path:
    """``path``, which goes into a ``--mount`` option; the path itself is never repeated."""
    for mark in _NOT_IN_A_MOUNT:
        if mark in str(path):
            raise F1Error(f"{what}: a comma, a quote or a line break in the path")
    return path


def outside_the_repository(path: Path, what: str) -> Path:
    resolved = path.resolve()
    if resolved.is_relative_to(ROOT):
        raise F1Error(f"{what} must be outside the repository")
    return _mountable(resolved, what)


def _read_json(path: Path, what: str) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise F1Error(f"{what} cannot be read as JSON ({type(exc).__name__})") from None
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise F1Error(f"{what}: not an object of schema 1")
    return data


def _file_sha256(path: Path, where: str) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            while block := handle.read(1 << 20):
                digest.update(block)
    except OSError as exc:
        raise F1Error(f"{where}: the file cannot be read ({type(exc).__name__})") from None
    return digest.hexdigest()


def _box(value: object, where: str) -> tuple[float, float, float, float]:
    if not isinstance(value, list) or len(value) != len(("x0", "y0", "x1", "y1")):
        raise F1Error(f"{where}: a box is four numbers")
    x0, y0, x1, y1 = (float(v) for v in value)
    if not (x1 > x0 and y1 > y0):
        raise F1Error(f"{where}: an empty box")
    return x0, y0, x1, y1


def load_truth(path: Path, samples: Path, parser: IdentifierParser) -> list[TruthPage]:
    """Every page of a truth file, with its PDF found and its hash checked."""
    pages: list[TruthPage] = []
    try:
        for d, document in enumerate(_read_json(path, "the truth")["documents"], 1):
            name, sha256 = document["file"], document["sha256"]
            if Path(name).name != name or _HEX64.fullmatch(sha256) is None:
                raise F1Error(f"truth: document {d} needs a plain file name and a SHA-256")
            # the final path: a link is followed before it is mounted
            pdf = _mountable((samples / name).resolve(), f"truth: document {d}")
            if _file_sha256(pdf, f"truth: document {d}") != sha256:
                raise F1Error(f"truth: document {d} is not the file that was labelled")
            for p, page in enumerate(document["pages"], 1):
                where = f"truth: document {d} page entry {p}"
                number, kind = page["page"], page["type"]
                if not isinstance(number, int) or number < 1 or kind not in PAGE_TYPES:
                    raise F1Error(f"{where}: page is from 1, type is one of {PAGE_TYPES}")
                wanted: set[recovery.Identifier] = set()
                for i, text in enumerate(page.get("identifiers", []), 1):
                    found = recovery.identifiers(parser, str(text))
                    if len(found) != 1:
                        raise F1Error(f"{where}: identifier {i} is not one identifier")
                    wanted.add(found[0][0])
                title = page.get("title_block")
                pages.append(
                    TruthPage(
                        pdf=pdf,
                        sha256=sha256,
                        number=number,
                        kind=kind,
                        identifiers=frozenset(wanted),
                        lines=tuple(
                            recovery.Line(str(line["text"]), _box(line["box"], where))
                            for line in page.get("lines", [])
                        ),
                        title_block=None if title is None else _box(title, where),
                    )
                )
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, F1Error):
            raise
        raise F1Error(f"a truth file has a wrong shape ({type(exc).__name__})") from None
    return pages


def load_candidates(path: Path) -> list[Candidate]:
    found: list[Candidate] = []
    try:
        for i, entry in enumerate(_read_json(path, "the candidates")["candidates"], 1):
            if (
                _NAME.fullmatch(entry["name"]) is None
                or entry["name"] in (".", "..")  # it names a directory under ``--work``
                or not isinstance(entry["generation"], int)
            ):
                raise F1Error(f"candidate {i}: a plain name and a whole generation")
            if not isinstance(entry["license"], str) or not entry["license"].strip():
                raise F1Error(f"candidate {i}: the licence of its model is required")
            found.append(
                Candidate(
                    entry["name"],
                    entry["generation"],
                    entry["recognizer"],
                    entry["detector"],
                    entry["license"],
                )
            )
    except (KeyError, TypeError) as exc:
        raise F1Error(f"the candidates file has a wrong shape ({type(exc).__name__})") from None
    if not found or len({c.name for c in found}) != len(found):
        raise F1Error("the candidates file needs candidates with names of their own")
    return found


def prepare_models(candidate: Candidate, work: Path) -> tuple[Path, dict[str, Any]]:
    """``work/models/<name>``: the candidate's files under fixed names and its ``models.json``,
    checked as the service checks it. Also what the report says of them."""
    directory = _fresh(work / "models" / candidate.name)  # nothing models.json does not name
    record: dict[str, Any] = {"schema": 1}
    bytes_ = 0
    for part, target in (("recognizer", "rec.onnx"), ("detector", "det.onnx")):
        given = getattr(candidate, part)
        try:
            shutil.copyfile(given["file"], directory / target)
            record[part] = {"name": candidate.name, "file": target, "sha256": given["sha256"]}
            if part == "recognizer":
                charset = given["charset_file"]
                if charset is not None:
                    shutil.copyfile(charset, directory / "keys.txt")
                record[part]["charset_file"] = None if charset is None else "keys.txt"
                record[part]["charset_sha256"] = given["charset_sha256"]
        except (OSError, KeyError, TypeError) as exc:
            raise F1Error(
                f"candidate {candidate.name}: its {part} ({type(exc).__name__})"
            ) from None
        bytes_ += (directory / target).stat().st_size
    (directory / models.FILE_NAME).write_text(json.dumps(record))
    try:
        models.verify(directory)
    except models.ModelsError as exc:
        raise F1Error(f"candidate {candidate.name}: {exc}") from None
    said = {
        "license": candidate.license,
        "model_bytes": bytes_,
        "recognizer_sha256": record["recognizer"]["sha256"],
        "detector_sha256": record["detector"]["sha256"],
        "charset_sha256": record["recognizer"]["charset_sha256"],
    }
    return directory, said


# --------------------------------------------------------------------------------------- the runner
@dataclass(frozen=True, slots=True)
class Job:
    """``commands`` (arguments of ``python -m services.ele_parse``, with the paths of the
    container) run at once over one PDF."""

    commands: tuple[tuple[str, ...], ...]
    pdf: Path
    models: Path
    work: Path  # read-only in the container, as /work: options and regions
    out: Path  # writable, as /out
    threads: int


@dataclass(frozen=True, slots=True)
class Measured:
    codes: tuple[int, ...]
    seconds: float
    max_rss_mib: float
    onnxruntime: str = "unknown"
    hung: bool = False  # the container did not end in time and was removed

    @property
    def ok(self) -> bool:
        return not any(self.codes)


Runner = Callable[[Job], Measured]


def container_command(
    image: str, job: Job, user: str, *, name: str, memory_mb: int | None = None
) -> list[str]:
    """The isolated container of ``job`` (``inc-1/f1/design.md`` 4.6): no network, a read-only
    root, no capability, the sample and the models read-only, and no log of its output."""

    def mount(source: Path, target: str, *, read_only: bool = True) -> list[str]:
        option = f"type=bind,source={_mountable(source, 'a mounted path')},target={target}"
        return ["--mount", option + (",readonly" if read_only else "")]

    return [
        "docker",
        "run",
        "--rm",
        "--pull",
        "never",  # a tag that is not on this host is a fault, not an image from a registry
        "--name",
        name,
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:size=64m",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--log-driver",
        "none",
        "--cpus",
        "3",
        "--memory",
        "3g",
        "--memory-swap",
        "3g",
        "--pids-limit",
        "192",
        "--user",
        user,
        *mount(job.pdf, "/data/in.pdf"),
        *mount(job.models, "/app/models"),
        *mount(job.work, "/work"),
        *mount(job.out, "/out", read_only=False),
        "--env",
        "ELE_PARSE_MODELS_DIR=/app/models",
        "--env",
        f"ELE_PARSE_OCR_THREADS={job.threads}",
        *(() if memory_mb is None else ("--env", f"{MEMORY_SETTING}={memory_mb}")),
        image,
        "python",
        "-c",
        WRAPPER,
        json.dumps(job.commands),
    ]


def _remove(name: str) -> None:
    """The container ``name``, running or not. A killed client leaves its container working."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False, timeout=60)


def docker_runner(
    image: str, *, memory_mb: int | None = None, timeout_s: float = JOB_TIMEOUT_S
) -> Runner:
    def run(job: Job) -> Measured:
        name = f"f1ms1-{uuid.uuid4().hex}"
        user = f"{os.getuid()}:{os.getgid()}"
        command = container_command(image, job, user, name=name, memory_mb=memory_mb)
        try:
            done = subprocess.run(command, capture_output=True, check=False, timeout=timeout_s)
        except subprocess.TimeoutExpired:  # its text holds the command and so the paths
            _remove(name)
            return Measured((_HUNG,) * len(job.commands), timeout_s, 0.0, hung=True)
        except BaseException:
            _remove(name)
            raise
        try:
            said = json.loads(done.stdout.splitlines()[-1])
            return Measured(
                tuple(int(code) for code in said["codes"]),
                float(said["seconds"]),
                said["max_rss_kib"] / 1024,
                str(said["onnxruntime"]),
            )
        except (IndexError, ValueError, KeyError, TypeError):
            if done.returncode == _KILLED:  # out of the container's memory: a failed job
                return Measured((_KILLED,) * len(job.commands), 0.0, 0.0)
            raise F1Error(f"the container gave no measure (exit {done.returncode})") from None

    return run


# ------------------------------------------------------------------------------------- one page
def _fresh(directory: Path) -> Path:
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True)
    return directory


Region = tuple[float, float, float, float]


def _area(box: Region) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _union_of(a: Region, b: Region) -> Region:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _merged(regions: list[tuple[str, Region]]) -> list[tuple[str, Region]]:
    """``regions`` with those that meet made one, and then, while there are more than
    ``MAX_REGIONS``, the two whose union adds least; each keeps the name of its first member."""
    found = list(regions)
    while True:
        pairs = [(i, j) for j in range(len(found)) for i in range(j)]
        meeting = [
            (i, j)
            for i, j in pairs
            if found[i][1][0] <= found[j][1][2]
            and found[j][1][0] <= found[i][1][2]
            and found[i][1][1] <= found[j][1][3]
            and found[j][1][1] <= found[i][1][3]
        ]
        if meeting:
            i, j = meeting[0]
        elif len(found) > MAX_REGIONS:
            i, j = min(
                pairs,
                key=lambda p: (
                    _area(_union_of(found[p[0]][1], found[p[1]][1]))
                    - _area(found[p[0]][1])
                    - _area(found[p[1]][1])
                ),
            )
        else:
            return found
        found[i] = (found[i][0], _union_of(found[i][1], found[j][1]))
        del found[j]


def regions_of(page: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The regions a scan of the uncovered parts asks for (LLD 3.6.5): the boxes with most
    strokes first, merged to at most ``MAX_REGIONS`` that cover at most ``MAX_REGION_SHARE`` of
    the page. A box that would pass the share is left out."""
    width, height = float(page["width_pt"]), float(page["height_pt"])
    budget = MAX_REGION_SHARE * width * height
    chosen: list[tuple[str, Region]] = []
    for region in sorted(page["uncovered"], key=lambda r: (-r["strokes"], r["i"])):
        x0, y0, x1, y1 = region["box"]
        box = (
            max(x0 - REGION_PAD_PT, 0.0),
            max(y0 - REGION_PAD_PT, 0.0),
            min(x1 + REGION_PAD_PT, width),
            min(y1 + REGION_PAD_PT, height),
        )
        if min(box[2] - box[0], box[3] - box[1]) < REGION_PAD_PT:
            continue
        trial = _merged([*chosen, (f"u{region['i']}", box)])
        if sum(_area(b) for _name, b in trial) <= budget:
            chosen = trial
    return [{"id": name, "box": list(box)} for name, box in chosen]


def title_region(box: Region | None, page: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The title block's cell, when there is one and no line inside it reads (LLD 3.6.5, a)."""
    if box is None:
        return []
    x0, y0, x1, y1 = box
    for line in page.get("lines", ()):
        lx0, ly0, lx1, ly1 = line["box"]
        inside = x0 <= (lx0 + lx1) / 2 <= x1 and y0 <= (ly0 + ly1) / 2 <= y1
        if inside and line["text"].strip() and line["conf"] >= READS_CONFIDENCE:
            return []
    return [{"id": "title", "box": list(box)}]


def _found(lines: Sequence[Mapping[str, Any]], factor: float = 1.0) -> list[recovery.Line]:
    """Lines of the service, a scanned one with the recogniser's own confidence again."""
    return [
        recovery.Line(
            str(line["text"]),
            (line["box"][0], line["box"][1], line["box"][2], line["box"][3]),
            float(line["conf"]) / (factor if line["method"] == "scan" else 1.0),
            str(line["method"]),
            bool(line.get("doubtful", False)),  # a native text line has no such key
        )
        for line in lines
    ]


_OPERATIONS: Final = ("page", "scan_uncovered", "scan_title")
# what a route runs
_ROUTE_RUNS: Final = {
    "V1": ("page",),
    "F_uncovered": ("page", "scan_uncovered"),
    "F_title": ("page", "scan_title"),
    "F": _OPERATIONS,
}
# ``page`` judges the time; the two the child says of itself are for information
_TIMES: Final = (*_OPERATIONS, "extract_in_child", "recognize_in_child")


@dataclass(slots=True)
class _Tally:
    """One candidate at one thread count."""

    scores: dict[str, list[recovery.PageScore]]
    kinds: list[str]
    seconds: dict[str, list[float]]
    peak_mib: dict[str, float] = field(default_factory=lambda: dict.fromkeys(_OPERATIONS, 0.0))
    failed: Counter[str] = field(default_factory=Counter)  # by operation
    covered: list[float] = field(default_factory=list)
    unattributed: Counter[str] = field(default_factory=Counter)
    truncated_pages: Counter[str] = field(default_factory=Counter)
    truncated_regions: Counter[str] = field(default_factory=Counter)
    hung: int = 0
    primitives: int = 0

    def ran(self, operation: str, measured: Measured) -> None:
        self.seconds[operation].append(measured.seconds)
        self.peak_mib[operation] = max(self.peak_mib[operation], measured.max_rss_mib)
        self.hung += measured.hung


class _Bench:
    def __init__(
        self, runner: Runner, work: Path, parser: IdentifierParser, options: Path | None
    ) -> None:
        self.runner, self.parser = runner, parser
        self.shared = _fresh(work / "shared")
        self.out = work / "out"
        self.options: tuple[str, ...] = ()
        if options is not None:
            shutil.copyfile(options, self.shared / "options.json")
            self.options = ("--options", "/work/options.json")
        self.engine = "unknown"
        self.unchecked = 0  # pages of a hung container, not looked at for copies

    def run(self, commands: Sequence[Sequence[str]], pdf: Path, models_dir: Path,
            threads: int) -> Measured:  # fmt: skip
        job = Job(
            tuple(tuple(c) for c in commands), pdf, models_dir, self.shared, self.out, threads
        )
        measured = self.runner(job)
        if measured.onnxruntime != "unknown":
            self.engine = measured.onnxruntime
        return measured

    def extract_command(self, number: int, out: str, *, recognize: bool = True) -> list[str]:
        command = ["extract", "/data/in.pdf", "--pages", str(number), "--out", out]
        return [*command, "--recognize", *self.options] if recognize else command

    def bundle_sha256(self, page: TruthPage, models_dir: Path) -> str:
        """The hash of the page's primitives: the same drawing on two pages has the same."""
        _fresh(self.out)
        command = self.extract_command(page.number, "/out", recognize=False)
        measured = self.run([command], page.pdf, models_dir, SCORED_THREADS)
        if measured.hung:
            self.unchecked += 1
            return f"unchecked:{page.sha256}:{page.number}"
        if not measured.ok:
            raise F1Error("a page could not be read while looking for copies")
        try:
            return hashlib.sha256((self.out / f"p{page.number}.epp1").read_bytes()).hexdigest()
        except OSError:
            raise F1Error("a page past the service's limits cannot be in the set") from None

    def scan(
        self, operation: str, page: TruthPage, regions: list[dict[str, Any]], models_dir: Path,
        tally: _Tally, threads: int,
    ) -> list[recovery.Line]:  # fmt: skip
        if not regions:
            tally.seconds[operation].append(0.0)
            return []
        _fresh(self.out)
        (self.shared / "regions.json").write_text(json.dumps(regions))
        command = ["scan", "/data/in.pdf", "--page", str(page.number), "--regions",
                   "/work/regions.json", "--out", "/out"]  # fmt: skip
        measured = self.run([command], page.pdf, models_dir, threads)
        tally.ran(operation, measured)
        if not measured.ok:
            tally.failed[operation] += 1
            return []
        answer = json.loads((self.out / "scan.json").read_text(encoding="utf-8"))
        tally.truncated_regions[operation] += sum(
            bool(region.get("truncated")) for region in answer["regions"]
        )
        lines = [line for region in answer["regions"] for line in region["lines"]]
        return _found(lines, SCAN_FACTOR)

    def page(self, page: TruthPage, models_dir: Path, tally: _Tally, threads: int) -> None:
        _fresh(self.out)
        measured = self.run(
            [self.extract_command(page.number, "/out")], page.pdf, models_dir, threads
        )
        tally.ran("page", measured)
        record: dict[str, Any] = {}
        if measured.ok:
            text = (self.out / f"p{page.number}.json").read_text(encoding="utf-8")
            record = json.loads(text)
        lines: list[recovery.Line] = []
        uncovered: list[dict[str, Any]] = []
        title: list[dict[str, Any]] = []
        if not record or "failed" in record:
            tally.failed["page"] += 1
            title = title_region(page.title_block, {})
        else:
            stats = record["stats"]
            lines = _found(record["lines"])
            uncovered = regions_of(record)
            title = title_region(page.title_block, record)
            tally.seconds["extract_in_child"].append(stats["extract_ms"] / 1000)
            tally.seconds["recognize_in_child"].append(stats["recognize_ms"] / 1000)
            tally.covered.append(float(stats["covered_strokes"]))
            tally.primitives = max(tally.primitives, int(stats["primitives"]))
            tally.unattributed[str(stats["unattributed"])] += 1
            tally.truncated_pages.update(set(stats.get("truncated", ())))
        by_uncovered = self.scan("scan_uncovered", page, uncovered, models_dir, tally, threads)
        by_title = self.scan("scan_title", page, title, models_dir, tally, threads)
        _fresh(self.out)  # nothing read from a drawing is left behind
        routes = {
            "V1": lines,
            "F_uncovered": lines + by_uncovered,
            "F_title": lines + by_title,
            "F": lines + by_uncovered + by_title,
            "scan_only": by_uncovered + by_title,
        }
        for route, found in routes.items():
            tally.scores[route].append(
                recovery.score_page(self.parser, page.identifiers, page.lines, found)
            )
        tally.kinds.append(page.kind)


# ----------------------------------------------------------------------------------- the numbers
def _times(values: Sequence[float]) -> dict[str, float | None]:
    if not values:
        return {"mean": None, "p95": None, "max": None}
    ordered = sorted(values)
    return {
        "mean": round(sum(ordered) / len(ordered), 4),
        "p95": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 4),
        "max": round(ordered[-1], 4),
    }


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _routes(tally: _Tally) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for route, scores in tally.scores.items():
        out[route] = recovery.summary(scores)
        out[route]["by_page_type"] = {
            kind: recovery.summary(
                [s for s, k in zip(scores, tally.kinds, strict=True) if k == kind]
            )
            for kind in sorted(set(tally.kinds))
        }
    return out


def switches(routes: Mapping[str, Any]) -> dict[str, bool]:
    """Threshold (5): a scan is on by default only if it finds more and adds no wrong form, each
    of the two judged by itself."""
    base = routes["V1"]
    return {
        name: routes[route]["exact"] > base["exact"] and routes[route]["wrong"] <= base["wrong"]
        for name, route in (("scan_uncovered", "F_uncovered"), ("scan_title_block", "F_title"))
    }


def chosen_route(on: Mapping[str, bool]) -> str:
    return {
        (False, False): "V1",
        (True, False): "F_uncovered",
        (False, True): "F_title",
        (True, True): "F",
    }[(on["scan_uncovered"], on["scan_title_block"])]


def page_seconds(seconds: Mapping[str, Sequence[float]], route: str) -> float:
    """The mean page on the chosen route: its command and those of the scans it turns on."""
    return sum(_mean(seconds[part]) for part in _ROUTE_RUNS[route])


def project_minutes(page_s: float, render_s: float) -> float:
    """``T500`` (LLD 5.5)."""
    return PROJECT_PAGES * (page_s + render_s) / PROJECT_CHILDREN / 60


def judged_of(tally: _Tally, route: str) -> tuple[int, float]:
    """``(failed operations, peak MiB)`` of the operations ``route`` runs, in one tally."""
    runs = _ROUTE_RUNS[route]
    return sum(tally.failed[o] for o in runs), max(tally.peak_mib[o] for o in runs)


def take_work(work: Path) -> None:
    """``work`` for this tool to delete in: empty (or not there), or one it has used."""
    if work.exists():
        if not work.is_dir():
            raise F1Error("--work is not a directory")
        if not (work / _MARKER).is_file() and any(work.iterdir()):
            raise F1Error("--work must be empty or a directory this tool made")
    work.mkdir(parents=True, exist_ok=True)
    (work / _MARKER).touch()


def judge(
    results: Sequence[Mapping[str, Any]],
    memory_mib: int = MAX_CHILD_MIB,
    *,
    unchecked: int = 0,
    render_hung: int = 0,
) -> dict[str, Any]:
    """The thresholds of F1-MS-1 over the candidates' chosen routes, and the one to take. With
    ``unchecked`` pages, not looked at for copies, or ``render_hung`` pages whose render never
    ended, none is taken, and the verdict says why."""
    baseline = [r for r in results if r["generation"] == BASELINE_GENERATION]
    best_old = max(baseline, key=lambda r: (r["exact"], -r["wrong"]), default=None)
    rows: dict[str, dict[str, bool]] = {}
    for r in results:
        newer = r["generation"] > BASELINE_GENERATION
        rows[r["name"]] = {
            "no_worse_than_v4": not newer
            or (
                best_old is not None
                and r["exact"] >= best_old["exact"]
                and r["wrong"] <= best_old["wrong"]
            ),
            "mean_page_within_15_s": r["mean_page_s"] <= MAX_MEAN_PAGE_S,
            "memory_within_limit": r["peak_mib"] <= memory_mib,
            "every_page_read": r["failed"] == 0,
        }
    refused: list[str] = []
    if unchecked:
        refused.append(
            f"gate condition (1) is unproven: the copy check of {unchecked} page(s) could not "
            "be carried out"
        )
    if render_hung:
        refused.append(f"the time is unknown: the render of {render_hung} page(s) never ended")
    fit = [r for r in results if not refused and all(rows[r["name"]].values())]
    chosen = None
    if fit:
        top = max(fit, key=lambda r: (r["exact_rate"], -r["wrong"]))
        close = [
            r
            for r in fit
            if r["exact_rate"] >= top["exact_rate"] - CLOSE and r["wrong"] <= top["wrong"]
        ]
        chosen = min(close, key=lambda r: (r["model_bytes"], r["mean_page_s"], r["name"]))["name"]
    verdict: dict[str, Any] = {"thresholds": rows, "chosen": chosen}
    if refused:
        verdict["refused"] = "; ".join(refused)
    return verdict


def check_held_out(
    pages: Sequence[TruthPage],
    tuning: Sequence[TruthPage],
    *,
    min_pages: int,
    min_identifiers: int,
) -> None:
    """Gate condition (1), before anything runs: big enough, no page twice, none of tuning's."""
    mine = [(p.sha256, p.number) for p in pages]
    if len(set(mine)) != len(mine):
        raise F1Error("the held-out set holds a page twice")
    if set(mine) & {(p.sha256, p.number) for p in tuning}:
        raise F1Error("the held-out set holds a page of the tuning set")
    distinct = {identifier for page in pages for identifier in page.identifiers}
    if len(pages) < min_pages or len(distinct) < min_identifiers:
        raise F1Error(
            f"the held-out set is incomplete: {len(pages)} pages and {len(distinct)} distinct "
            f"identifiers, it needs {min_pages} and {min_identifiers}"
        )


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.partition(":")[2].strip()
    except OSError:
        pass
    return "unknown"


def measure(
    pages: Sequence[TruthPage],
    tuning: Sequence[TruthPage],
    candidates: Sequence[Candidate],
    *,
    runner: Runner,
    work: Path,
    parser: IdentifierParser,
    options: Path | None = None,
    threads: Sequence[int] = THREADS,
    min_pages: int = MIN_PAGES,
    min_identifiers: int = MIN_IDENTIFIERS,
    memory_mb: int | None = None,
) -> dict[str, Any]:
    """The report: counts, times and hashes. ``memory_mb`` is what ``runner`` sets for the
    recognising child, for the report."""
    check_held_out(pages, tuning, min_pages=min_pages, min_identifiers=min_identifiers)
    take_work(work)
    scored = SCORED_THREADS if SCORED_THREADS in threads else threads[0]
    bench = _Bench(runner, work, parser, options)
    prepared = {c.name: prepare_models(c, work) for c in candidates}
    first_models = prepared[candidates[0].name][0]
    held = [bench.bundle_sha256(page, first_models) for page in pages]
    tuned = {bench.bundle_sha256(page, first_models) for page in tuning}
    if len(set(held)) != len(held) or set(held) & tuned:
        raise F1Error("a page of the held-out set is a copy of another, or of a tuning page")

    render: list[float] = []
    render_hung = 0
    for page in pages:
        _fresh(bench.out)
        command = ["render", "/data/in.pdf", "--page", str(page.number), "--levels", "0,1",
                   "--out", "/out"]  # fmt: skip
        measured = bench.run([command], page.pdf, first_models, scored)
        if measured.hung:
            render_hung += 1
            continue
        if not measured.ok:
            raise F1Error("a page could not be rendered")
        render.append(measured.seconds)

    results: list[dict[str, Any]] = []
    for candidate in candidates:
        models_dir, said = prepared[candidate.name]
        tallies: dict[int, _Tally] = {}
        for count in threads:
            tally = _Tally(
                scores={route: [] for route in ROUTES},
                kinds=[],
                seconds={k: [] for k in _TIMES},
            )
            for page in pages:
                bench.page(page, models_dir, tally, count)
            tallies[count] = tally
        main_tally = tallies[scored]
        routes = _routes(main_tally)
        on = switches(routes)
        route = chosen_route(on)
        page_s = page_seconds(main_tally.seconds, route)
        # two children at once on real pages: parallel work does not promise half the time
        same = [p for p in pages if p.pdf == pages[0].pdf]
        pair = [bench.extract_command(same[i % len(same)].number, f"/out/{i}") for i in range(2)]
        _fresh(bench.out)
        for i in range(len(pair)):
            (bench.out / str(i)).mkdir()
        batch = bench.run(pair, pages[0].pdf, models_dir, scored)
        _fresh(bench.out)
        minutes = project_minutes(page_s, _mean(render))
        failed, peak = judged_of(main_tally, route)
        everywhere: Counter[str] = sum((t.failed for t in tallies.values()), Counter())
        results.append(
            {
                "name": candidate.name,
                "generation": candidate.generation,
                **said,
                "routes": routes,
                "default_scans": on,
                "chosen_route": route,
                "mean_page_s": round(page_s, 4),
                "seconds_by_threads": {
                    str(n): {k: _times(v) for k, v in t.seconds.items()} for n, t in tallies.items()
                },
                # what the verdict reads: the chosen route at ``scored_at_threads``
                "failed_judged": failed,
                "peak_child_rss_mib": round(peak, 1),
                # every run, for information
                "peak_child_rss_mib_all_runs": round(
                    max(max(t.peak_mib.values()) for t in tallies.values()), 1
                ),
                "covered_strokes_mean": round(_mean(main_tally.covered), 4),
                "failed_pages": everywhere["page"],
                "failed_scans": everywhere["scan_uncovered"] + everywhere["scan_title"],
                "hung_containers": sum(t.hung for t in tallies.values()),
                # cuts the service declared, at ``scored_at_threads``: a limit, not the model
                "truncated": {
                    "pages": dict(sorted(main_tally.truncated_pages.items())),
                    "scan_regions": dict(sorted(main_tally.truncated_regions.items())),
                },
                "max_primitives_of_a_page": main_tally.primitives,
                "unattributed": dict(sorted(main_tally.unattributed.items())),
                "two_at_once_s": round(batch.seconds, 4) if batch.ok else None,
                # a mean without the pages that never ended would be no time of this set
                "t500_minutes": None if render_hung else round(minutes, 2),
                "t500_over_25_minutes": None if render_hung else minutes > MAX_PROJECT_MIN,
            }
        )
    verdict = judge(
        [
            {
                **{k: r[k] for k in ("name", "generation", "model_bytes", "mean_page_s")},
                "exact": r["routes"][r["chosen_route"]]["exact"],
                "exact_rate": r["routes"][r["chosen_route"]]["exact_rate"] or 0.0,
                "wrong": r["routes"][r["chosen_route"]]["wrong"],
                "peak_mib": r["peak_child_rss_mib"],
                "failed": r["failed_judged"],
            }
            for r in results
        ],
        unchecked=bench.unchecked,
        render_hung=render_hung,
    )
    return {
        "tool": "f1_ms1",
        "service_version": SERVICE_VERSION,
        "onnxruntime_version": bench.engine,
        "cpu_model": _cpu_model(),
        "threads": list(threads),
        "scored_at_threads": scored,
        "ocr_memory_mb": app.RANGES[MEMORY_SETTING][0] if memory_mb is None else memory_mb,
        "seconds_measure": "the whole command in the container, by its parent's clock",
        "scan_plan": {
            "title_block": "the truth's box stands for the cell geometry would find",
            "not_as_the_worker": [
                "every page type is scanned, not vector_outlined and mixed pages alone",
                "route F scans the two apart, so the title block takes none of the 8 regions "
                "and 35% of the uncovered parts",
            ],
        },
        "dataset": {
            "fingerprint": fingerprint(f"{p.sha256}:{p.number}" for p in pages),
            "page_fingerprint": fingerprint(held),
            "tuning_fingerprint": fingerprint(f"{p.sha256}:{p.number}" for p in tuning),
            "documents": len({p.sha256 for p in pages}),
            "pages": len(pages),
            "page_types": dict(sorted(Counter(p.kind for p in pages).items())),
            "distinct_identifiers": len({i for p in pages for i in p.identifiers}),
        },
        "render_seconds": _times(render),
        "render_hung": render_hung,
        "copies_unchecked_pages": bench.unchecked,
        "candidates": results,
        "verdict": verdict,
        "not_measured": ["route V2 (INC2-D-19)", "FR-ID-18 corrections (not built)"],
    }


def main(argv: Sequence[str] | None = None) -> int:
    arguments = argparse.ArgumentParser(description="F1-MS-1 on held-out drawings")
    for name in ("truth", "tuning", "samples", "candidates", "work", "out"):
        arguments.add_argument(f"--{name}", type=Path, required=True)
    arguments.add_argument("--image", required=True)
    arguments.add_argument("--options", type=Path, help="JSON: the options of extract")
    _default, low, high = app.RANGES[MEMORY_SETTING]
    arguments.add_argument(
        "--ocr-memory-mb",
        type=int,
        help=f"address-space limit of a recognising child, {low} to {high}",
    )
    args = arguments.parse_args(argv)
    try:
        if args.ocr_memory_mb is not None and not low <= args.ocr_memory_mb <= high:
            raise F1Error(f"--ocr-memory-mb is from {low} to {high}")
        work = outside_the_repository(args.work, "--work")
        samples = outside_the_repository(args.samples, "--samples")
        parser = IdentifierParser(PackagedRuleSource().identifier_rules())
        truth, tuning = (
            load_truth(outside_the_repository(path, what), samples, parser)
            for path, what in ((args.truth, "--truth"), (args.tuning, "--tuning"))
        )
        report = measure(
            truth,
            tuning,
            load_candidates(args.candidates),
            runner=docker_runner(args.image, memory_mb=args.ocr_memory_mb),
            memory_mb=args.ocr_memory_mb,
            work=work,
            parser=parser,
            options=args.options,
        )
        report["commit"] = current_commit(ROOT)
        report["image"] = args.image
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    except F1Error as exc:
        sys.stderr.write(f"f1_ms1: {exc}\n")
        return 2
    print(f"chosen: {report['verdict']['chosen']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
