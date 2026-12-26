"""INC-2 ``PR-C`` step 3: the arithmetic and the refusals of F1-MS-1 (AC-C-12).

Everything is made up here: the "PDFs" are a few bytes, the models too, and a fake runner stands
for the containers. The tool is run on real drawings only by a human, outside the repository.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

import pytest

from app.modules.electrical.drawings.adapters.rule_files import PackagedRuleSource
from app.modules.electrical.shared.parser import IdentifierParser
from tests.eval.electrical import f1_ms1, recovery

_PARSER: Final = IdentifierParser(PackagedRuleSource().identifier_rules())
# words that must never reach the report: what the drawings say and what their files are called
_SECRETS: Final = ("-K5", "-K7", "-Q1", "-F9", "-M3", "PUMPHOUSE", "customer-drawing")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _one(text: str) -> recovery.Identifier:
    ((identifier, _valid),) = recovery.identifiers(_PARSER, text)
    return identifier


def _score(truth: Sequence[str], found: Sequence[recovery.Line], **kwargs: Any) -> Any:
    lines = kwargs.pop("lines", ())
    return recovery.score_page(_PARSER, [_one(t) for t in truth], lines, found, **kwargs)


# ------------------------------------------------------------------------------------ recovery.py
def test_the_identifiers_of_a_line_are_its_words_that_parse() -> None:
    found = recovery.identifiers(_PARSER, "PUMPHOUSE -K5, (-K7); =A1+S2-Q1:14")
    assert [identifier[2] for identifier, _valid in found][:2] == ["-K5", "-K7"]
    assert len(found) == 3
    assert recovery.identifiers(_PARSER, "  ") == []


def test_exact_matches_and_wrong_forms_are_counted_once_a_page() -> None:
    found = [
        recovery.Line("-K5 -K7", confidence=0.9),
        recovery.Line("-K5", confidence=0.9, method="scan"),  # the same one again
        recovery.Line("-F9", confidence=0.9),  # not on the page: a wrong form
        recovery.Line("-M3", confidence=0.4),  # not sure enough to be accepted
    ]
    page = _score(["-K5", "-K7", "-Q1"], found)
    assert (page.truth, page.exact, page.accepted, page.wrong) == (3, 2, 3, 1)
    assert _score(["-K5"], found, accepted_confidence=0.3).wrong == 3
    whole = recovery.summary([page, page])
    assert (whole["truth_identifiers"], whole["exact"], whole["wrong"]) == (6, 4, 2)
    assert whole["exact_rate"] == pytest.approx(4 / 6, abs=1e-6)
    assert whole["wrong_rate"] == pytest.approx(2 / 6, abs=1e-6)
    by_kind = whole["by_kind"]
    assert isinstance(by_kind, dict) and sum(cell["truth"] for cell in by_kind.values()) == 6
    assert whole["character_accuracy"] is None  # no line of the truth: not measured
    assert recovery.summary([])["exact_rate"] is None


def test_the_characters_of_the_lines_that_have_a_truth() -> None:
    truth = [
        recovery.Line("PUMPHOUSE 1", (0, 0, 100, 10)),
        recovery.Line("MISSED", (0, 50, 100, 60)),
    ]
    found = [
        recovery.Line("PUMPHOUSE  l", (1, 0, 101, 10)),  # one letter wrong, blanks collapsed
        recovery.Line("MISSED", (300, 50, 400, 60)),  # elsewhere: it answers nothing
    ]
    page = _score([], found, lines=truth)
    assert (page.characters, page.edits) == (17, 7)
    assert recovery.summary([page])["character_accuracy"] == pytest.approx(1 - 7 / 17, abs=1e-6)
    assert recovery.distance("kitten", "sitting") == 3
    assert recovery.distance("", "ab") == 2


# ------------------------------------------------------------------------------------ the inputs
def _truth_file(directory: Path, samples: Path, name: str, pages: list[dict[str, Any]]) -> Path:
    samples.mkdir(exist_ok=True)
    pdf = samples / f"customer-drawing-{name}.pdf"
    pdf.write_bytes(f"%PDF {name}".encode())
    path = directory / f"{name}.json"
    path.write_text(
        json.dumps(
            {
                "schema": 1,
                "documents": [{"file": pdf.name, "sha256": _sha(pdf.read_bytes()), "pages": pages}],
            }
        )
    )
    return path


def _page(number: int, identifiers: Sequence[str], **over: Any) -> dict[str, Any]:
    return {"page": number, "type": "control", "identifiers": list(identifiers), **over}


def _sets(
    tmp_path: Path, *, both: bool = False
) -> tuple[list[f1_ms1.TruthPage], list[f1_ms1.TruthPage]]:
    held = [
        _page(
            1,
            ["-K5", "-K7"],
            lines=[{"text": "PUMPHOUSE", "box": [0, 0, 50, 10]}],
            **({"title_block": [500, 700, 590, 790]} if both else {}),
        ),
        _page(2, ["-Q1", "-F9"], type="index", title_block=[500, 700, 590, 790]),
    ]
    truth = _truth_file(tmp_path, tmp_path / "samples", "held", held)
    tuning = _truth_file(tmp_path, tmp_path / "samples", "tuning", [_page(1, [])])
    return (
        f1_ms1.load_truth(truth, tmp_path / "samples", _PARSER),
        f1_ms1.load_truth(tuning, tmp_path / "samples", _PARSER),
    )


def test_a_truth_file_is_checked_and_its_faults_name_no_text(tmp_path: Path) -> None:
    samples = tmp_path / "samples"
    for number, pages in enumerate(
        [
            [_page(1, ["PUMPHOUSE"])],  # no identifier
            [_page(1, ["-K5 -K7"])],  # two
            [_page(0, [])],
            [_page(1, [], type="customer-drawing")],
            [_page(1, [], lines=[{"text": "PUMPHOUSE", "box": [9, 0, 0, 9]}])],
            [{"page": 1}],
        ]
    ):
        path = _truth_file(tmp_path, samples, f"bad{number}", pages)
        with pytest.raises(f1_ms1.F1Error) as raised:
            f1_ms1.load_truth(path, samples, _PARSER)
        assert not any(secret in str(raised.value) for secret in _SECRETS)
    path = _truth_file(tmp_path, samples, "moved", [_page(1, [])])
    (samples / "customer-drawing-moved.pdf").write_bytes(b"another")
    with pytest.raises(f1_ms1.F1Error, match="not the file that was labelled"):
        f1_ms1.load_truth(path, samples, _PARSER)
    path.write_text("[")
    with pytest.raises(f1_ms1.F1Error, match="cannot be read"):
        f1_ms1.load_truth(path, samples, _PARSER)


def test_nothing_of_the_measurement_may_lie_in_the_repository(tmp_path: Path) -> None:
    for path in (f1_ms1.ROOT, f1_ms1.ROOT / "tests" / "x"):
        with pytest.raises(f1_ms1.F1Error, match="outside the repository"):
            f1_ms1.outside_the_repository(path, "--work")
    with pytest.raises(f1_ms1.F1Error, match="comma"):
        f1_ms1.outside_the_repository(tmp_path / "a,b", "--work")
    assert f1_ms1.outside_the_repository(tmp_path, "--work") == tmp_path.resolve()
    arguments = ["--truth", "t", "--tuning", "u", "--samples", "s", "--candidates", "c",
                 "--out", "o", "--image", "i", "--work", str(f1_ms1.ROOT)]  # fmt: skip
    assert f1_ms1.main(arguments) == 2


def test_an_incomplete_or_overlapping_held_out_set_is_refused(tmp_path: Path) -> None:
    held, tuning = _sets(tmp_path)
    f1_ms1.check_held_out(held, tuning, min_pages=2, min_identifiers=4)
    for pages, other, limits, said in (
        (held, tuning, (3, 4), "incomplete"),
        (held, tuning, (2, 5), "incomplete"),
        ([*held, held[0]], tuning, (2, 4), "twice"),
        (held, [held[1]], (2, 4), "tuning"),
    ):
        with pytest.raises(f1_ms1.F1Error, match=said):
            f1_ms1.check_held_out(pages, other, min_pages=limits[0], min_identifiers=limits[1])
    assert (f1_ms1.MIN_PAGES, f1_ms1.MIN_IDENTIFIERS) == (20, 1000)


# ----------------------------------------------------------------------------------- the verdict
def test_a_scan_is_turned_on_only_if_it_finds_more_and_adds_no_wrong_form() -> None:
    routes = {
        "V1": {"exact": 10, "wrong": 1},
        "F_uncovered": {"exact": 12, "wrong": 1},
        "F_title": {"exact": 11, "wrong": 2},
    }
    on = f1_ms1.switches(routes)
    assert on == {"scan_uncovered": True, "scan_title_block": False}
    assert f1_ms1.chosen_route(on) == "F_uncovered"
    routes["F_uncovered"]["exact"] = 10
    assert f1_ms1.chosen_route(f1_ms1.switches(routes)) == "V1"


def test_the_seconds_of_a_page_and_t500() -> None:
    seconds = {"page": [2.0, 10.0], "scan_uncovered": [10.0],
               "scan_title": [20.0]}  # fmt: skip
    assert f1_ms1.page_seconds(seconds, "V1") == 6
    assert f1_ms1.page_seconds(seconds, "F_title") == 26
    assert f1_ms1.page_seconds(seconds, "F") == 36
    assert f1_ms1.project_minutes(5.0, 1.0) == pytest.approx(25.0)


def _result(name: str, generation: int, **over: Any) -> dict[str, Any]:
    base = {"name": name, "generation": generation, "exact": 970, "exact_rate": 0.97, "wrong": 3}
    rest = {"mean_page_s": 5.0, "peak_mib": 900.0, "model_bytes": 20, "failed": 0}
    return {**base, **rest, **over}


def test_a_newer_generation_must_be_no_worse_than_v4() -> None:
    verdict = f1_ms1.judge(
        [
            _result("v4", 4),
            _result("v5", 5, exact=960, exact_rate=0.96, model_bytes=1),
            _result("v6", 6, wrong=4, model_bytes=1),
            _result("v6b", 6, exact=990, exact_rate=0.99, model_bytes=50),
        ]
    )
    assert [n for n, rows in verdict["thresholds"].items() if not rows["no_worse_than_v4"]] == [
        "v5",
        "v6",
    ]
    assert verdict["chosen"] == "v6b"
    alone = f1_ms1.judge([_result("v5", 5)])  # without the baseline no newer one can be taken
    assert alone["chosen"] is None


def test_time_memory_and_closeness_decide_among_the_rest() -> None:
    verdict = f1_ms1.judge(
        [
            _result("v4", 4, model_bytes=30),
            _result("slow", 4, mean_page_s=15.1, model_bytes=1),
            _result("big", 4, peak_mib=2561.0, model_bytes=1),
            _result("broken", 4, failed=1, model_bytes=1),
            _result("small", 4, exact_rate=0.966, model_bytes=10),
            _result("smaller_but_far", 4, exact_rate=0.96, model_bytes=5),
        ]
    )
    rows = verdict["thresholds"]
    assert not rows["slow"]["mean_page_within_15_s"] and not rows["big"]["memory_within_limit"]
    assert not rows["broken"]["every_page_read"]
    assert verdict["chosen"] == "small"  # within 0.005 of the best and smaller


def test_the_scan_of_the_uncovered_parts_is_planned_as_the_worker_will() -> None:
    page = {
        "width_pt": 100,
        "height_pt": 100,
        "uncovered": [
            {"i": 0, "box": [0, 0, 10, 10], "strokes": 5},
            {"i": 1, "box": [20, 20, 90, 90], "strokes": 99},  # more than 35% of the page
            {"i": 2, "box": [30, 30, 60, 60], "strokes": 50},
        ],
    }
    assert f1_ms1.regions_of(page) == [
        {"id": "u2", "box": [26, 26, 64, 64]},
        {"id": "u0", "box": [0, 0, 14, 14]},
    ]
    many = {**page, "uncovered": [{"i": i, "box": [i, 0, i + 1, 1], "strokes": 1}
                                  for i in range(12)]}  # fmt: skip
    (one,) = f1_ms1.regions_of(many)  # padded, they all meet: merged, none left out
    assert one == {"id": "u0", "box": [0, 0, 16, 5]}


# ---------------------------------------------------------------------------------- the container
def test_the_container_has_no_network_no_capability_and_no_log() -> None:
    job = f1_ms1.Job(
        (("extract", "/data/in.pdf"),),
        Path("/s/a.pdf"),
        Path("/w/m"),
        Path("/w/s"),
        Path("/w/o"),
        4,
    )
    command = f1_ms1.container_command("image:tag", job, "1000:1000", name="f1ms1-x")
    text = " ".join(command[: command.index("-c")])
    for flag in (
        "--network none",
        "--read-only",
        "--tmpfs /tmp:size=64m",
        "--cap-drop ALL",
        "no-new-privileges",
        "--log-driver none",
        "--rm",
        "--user 1000:1000",
        "--env ELE_PARSE_OCR_THREADS=4",
        "source=/s/a.pdf,target=/data/in.pdf,readonly",
        "source=/w/m,target=/app/models,readonly",
    ):
        assert flag in text, flag
    assert "source=/w/o,target=/out " in text + " " and "--privileged" not in command
    assert json.loads(command[-1]) == [["extract", "/data/in.pdf"]]


# ------------------------------------------------------------------------------- the whole run
class _Fake:
    """Stands for the containers: writes what the service would into ``out``."""

    def __init__(
        self, copies: bool = False, *, scan_finds: bool = True, both: bool = False
    ) -> None:
        self.copies, self.scan_finds, self.both = copies, scan_finds, both
        self.jobs: list[f1_ms1.Job] = []

    def __call__(self, job: f1_ms1.Job) -> f1_ms1.Measured:
        self.jobs.append(job)
        for command in job.commands:
            op, rest = command[0], list(command[1:])
            out = job.out / Path(rest[rest.index("--out") + 1]).relative_to("/out")
            if op == "extract":
                number = int(rest[rest.index("--pages") + 1])
                if "--recognize" in rest:
                    self._extract(out, number, job.models.name)
                else:
                    seed = b"same" if self.copies else job.pdf.name.encode() + bytes([number])
                    (out / f"p{number}.epp1").write_bytes(seed)
            elif op == "scan":
                regions = json.loads((job.work / "regions.json").read_text())
                word = "-Q1" if regions[0]["id"] == "title" else "-K7"
                # each scan finds its word on one page alone: -K7 on page 1, -Q1 on page 2
                number = int(rest[rest.index("--page") + 1])
                finds = self.scan_finds and number == (2 if word == "-Q1" else 1)
                word = word if finds else "nothing"
                line = {"text": word, "box": [0, 0, 9, 9], "conf": 0.72, "method": "scan"}
                (out / "scan.json").write_text(json.dumps({"regions": [{"lines": [line]}]}))
        return f1_ms1.Measured((0,) * len(job.commands), 2.0, 700.0, "1.32.0")

    def _extract(self, out: Path, number: int, model: str) -> None:
        words = {1: "-K5 PUMPHOUSE", 2: "-F9" if model == "new" else "-F9 -M3"}
        line = {"text": words[number], "box": [0, 0, 50, 10], "conf": 0.9,
                "method": "isolated_line"}  # fmt: skip
        page = {
            "width_pt": 600,
            "height_pt": 800,
            "lines": [line],
            "uncovered": [{"i": 0, "box": [100, 100, 130, 120], "strokes": 40}]
            if number == 1 or self.both
            else [],
            "stats": {
                "extract_ms": 1000,
                "recognize_ms": 3000,
                "covered_strokes": 0.9,
                "primitives": 100 * number,
                "unattributed": None,
            },
        }
        (out / f"p{number}.json").write_text(json.dumps(page))


def _candidates(tmp_path: Path) -> list[f1_ms1.Candidate]:
    entries = []
    for name, generation, size in (("old", 4, 40), ("new", 6, 20)):
        files = {}
        for part in ("rec", "det"):
            path = tmp_path / f"{name}-{part}.onnx"
            path.write_bytes(part.encode() * size)
            files[part] = {"file": str(path), "sha256": _sha(path.read_bytes())}
        files["rec"].update(charset_file=None, charset_sha256="0" * 64)
        entries.append(
            {
                "name": name,
                "generation": generation,
                "recognizer": files["rec"],
                "detector": files["det"],
                "license": "Apache-2.0",
            }
        )
    path = tmp_path / "candidates.json"
    path.write_text(json.dumps({"schema": 1, "candidates": entries}))
    return f1_ms1.load_candidates(path)


def _measure(
    tmp_path: Path, runner: f1_ms1.Runner, *, both: bool = False, **over: Any
) -> dict[str, Any]:
    """``both``: each of the two pages has a title block, so each scan runs twice."""
    held, tuning = _sets(tmp_path, both=both)
    return f1_ms1.measure(
        held,
        tuning,
        _candidates(tmp_path),
        runner=runner,
        work=tmp_path / "work",
        parser=_PARSER,
        min_pages=2,
        min_identifiers=4,
        **over,
    )


def test_a_whole_run_reports_counts_times_and_hashes_only(tmp_path: Path) -> None:
    fake = _Fake()
    report = _measure(tmp_path, fake)
    said = json.dumps(report)
    assert not any(secret in said for secret in _SECRETS)
    assert report["dataset"]["pages"] == 2 and report["dataset"]["distinct_identifiers"] == 4
    assert report["dataset"]["page_types"] == {"control": 1, "index": 1}
    assert (report["onnxruntime_version"], report["threads"]) == ("1.32.0", [1, 2, 4])
    old, new = report["candidates"]
    # -K5 and -F9 by the lines; -K7 by the scan of what was uncovered; -Q1 by the title block
    assert [old["routes"][r]["exact"] for r in f1_ms1.ROUTES] == [2, 3, 3, 4, 2]
    assert (old["routes"]["V1"]["wrong"], new["routes"]["V1"]["wrong"]) == (1, 0)
    assert old["default_scans"] == {"scan_uncovered": True, "scan_title_block": True}
    # the fake command takes 2 s: the page's, and a scan of one of the two pages each
    assert old["chosen_route"] == "F" and old["mean_page_s"] == pytest.approx(2.0 + 1.0 + 1.0)
    assert old["seconds_by_threads"]["4"]["recognize_in_child"] == {
        "mean": 3.0,
        "p95": 3.0,
        "max": 3.0,
    }
    assert old["peak_child_rss_mib"] == 700.0 and old["model_bytes"] == 240
    assert old["license"] == "Apache-2.0"
    assert old["max_primitives_of_a_page"] == 200 and old["two_at_once_s"] == 2.0
    assert old["t500_minutes"] == pytest.approx(500 * (4.0 + 2.0) / 2 / 60, abs=0.01)
    assert old["t500_over_25_minutes"] is False
    assert report["verdict"]["chosen"] == "new"
    # scan seconds: page 1 has uncovered parts, page 2 a title block
    assert old["seconds_by_threads"]["2"]["scan_title"] == {"mean": 1.0, "p95": 2.0, "max": 2.0}
    # nothing read from a drawing stays behind, and the pair of the batch ran in one job
    assert list((tmp_path / "work" / "out").iterdir()) == []
    assert any(len(job.commands) == 2 for job in fake.jobs)


def test_a_candidate_without_the_licence_of_its_model_is_refused(tmp_path: Path) -> None:
    _candidates(tmp_path)
    path = tmp_path / "candidates.json"
    data = json.loads(path.read_text())
    for licence in ("", None):
        data["candidates"][0]["license"] = licence
        path.write_text(json.dumps(data))
        with pytest.raises(f1_ms1.F1Error, match="licence"):
            f1_ms1.load_candidates(path)


def test_pages_that_are_copies_of_each_other_stop_the_run(tmp_path: Path) -> None:
    with pytest.raises(f1_ms1.F1Error, match="copy"):
        _measure(tmp_path, _Fake(copies=True))


def test_a_failed_page_counts_as_nothing_found(tmp_path: Path) -> None:
    fake = _Fake()

    def run(job: f1_ms1.Job) -> f1_ms1.Measured:
        if "--recognize" in job.commands[0]:
            return f1_ms1.Measured((2,), 1.0, 10.0)
        return fake(job)

    report = _measure(tmp_path, run, threads=(2,))
    old = report["candidates"][0]
    assert old["failed_pages"] == 2 and old["routes"]["V1"]["exact"] == 0
    assert report["verdict"]["chosen"] is None


# ---------------------------------------------------------------- CR-C-2: what the verdict reads
def _changed(
    fake: _Fake,
    change: Callable[[str, f1_ms1.Job, f1_ms1.Measured], f1_ms1.Measured],
) -> f1_ms1.Runner:
    """``fake`` with the measures of some jobs replaced; ``change`` gets the operation:
    ``page``, ``scan_uncovered``, ``scan_title``, ``copy``, ``render`` or ``pair``."""

    def run(job: f1_ms1.Job) -> f1_ms1.Measured:
        command = job.commands[0]
        if len(job.commands) > 1:
            operation = "pair"
        elif command[0] == "scan":
            regions = json.loads((job.work / "regions.json").read_text())
            operation = "scan_title" if regions[0]["id"] == "title" else "scan_uncovered"
        elif command[0] == "extract":
            operation = "page" if "--recognize" in command else "copy"
        else:
            operation = command[0]
        return change(operation, job, fake(job))

    return run


def _verdict_of(report: dict[str, Any]) -> dict[str, bool]:
    return dict(report["verdict"]["thresholds"]["old"])


@pytest.mark.parametrize("fault", ["a failure", "too much memory"])
@pytest.mark.parametrize(
    ("operation", "threads", "scan_finds", "judged"),
    [
        ("scan_title", 2, True, True),  # route F runs it
        ("scan_uncovered", 2, True, True),
        ("page", 2, True, True),
        ("scan_title", 2, False, False),  # route V1 does not
        ("scan_uncovered", 2, False, False),
        ("page", 2, False, True),
        ("page", 1, True, False),  # not the thread count of the verdict
        ("scan_title", 4, True, False),
    ],
)
def test_cr_c_2_the_verdict_reads_the_chosen_route_at_the_scored_threads(
    tmp_path: Path, operation: str, threads: int, scan_finds: bool, judged: bool, fault: str
) -> None:
    # the page on which the operation brings nothing the route needs, so the route stays
    idle = {"scan_uncovered": "2", "scan_title": "1", "page": "2"}[operation]

    def change(said: str, job: f1_ms1.Job, measured: f1_ms1.Measured) -> f1_ms1.Measured:
        command = job.commands[0]
        flag = "--pages" if "--pages" in command else "--page"
        if said != operation or job.threads != threads or command[command.index(flag) + 1] != idle:
            return measured
        if fault == "too much memory":
            return replace(measured, max_rss_mib=2_561.0)
        return replace(measured, codes=(2,))

    fake = _Fake(scan_finds=scan_finds, both=True)
    report = _measure(tmp_path, _changed(fake, change), both=True)
    old = report["candidates"][0]
    threshold = "every_page_read" if fault == "a failure" else "memory_within_limit"
    assert old["chosen_route"] == ("F" if scan_finds else "V1")
    assert _verdict_of(report)[threshold] is not judged
    if fault == "a failure":
        assert old["failed_pages"] + old["failed_scans"] >= 1  # reported either way
    else:
        assert old["peak_child_rss_mib_all_runs"] == 2_561.0
        assert old["peak_child_rss_mib"] == (2_561.0 if judged else 700.0)


# -------------------------------------------------------------------- CR-C-5: one way to time all
def test_cr_c_5_every_operation_is_timed_as_its_whole_command(tmp_path: Path) -> None:
    seconds = {"page": 3.0, "scan_uncovered": 5.0, "scan_title": 7.0, "render": 11.0}

    def change(said: str, _job: f1_ms1.Job, measured: f1_ms1.Measured) -> f1_ms1.Measured:
        return replace(measured, seconds=seconds.get(said, measured.seconds))

    report = _measure(tmp_path, _changed(_Fake(), change), threads=(2,))
    old = report["candidates"][0]
    times = old["seconds_by_threads"]["2"]
    assert times["page"]["mean"] == 3.0
    assert (times["scan_uncovered"]["max"], times["scan_title"]["max"]) == (5.0, 7.0)
    assert old["mean_page_s"] == pytest.approx(3.0 + 5.0 / 2 + 7.0 / 2)
    assert report["render_seconds"]["mean"] == 11.0
    # what the child says of itself is beside it and judges nothing
    assert (times["extract_in_child"]["mean"], times["recognize_in_child"]["mean"]) == (1.0, 3.0)


# --------------------------------------------------------------------- CR-C-6: one threshold
def test_cr_c_6_exact_and_wrong_count_at_the_same_confidence() -> None:
    found = [
        recovery.Line("-K5", confidence=0.1),  # right, and far too weak to count
        recovery.Line("-K6", confidence=0.1),  # wrong, and too weak as well
        recovery.Line("-K7", confidence=0.5),
    ]
    page = _score(["-K5", "-K7"], found)
    assert (page.exact, page.exact_any, page.accepted, page.wrong) == (1, 2, 1, 0)
    said = recovery.summary([page])
    assert (said["exact"], said["exact_rate"], said["exact_without_threshold"]) == (1, 0.5, 2)
    assert sum(cell["exact"] for cell in said["by_kind"].values()) == 1  # type: ignore[attr-defined]


# -------------------------------------------------------------- CR-C-7: the scan of LLD 3.6.5
def _title_page(*lines: dict[str, Any]) -> dict[str, Any]:
    return {"width_pt": 600, "height_pt": 800, "lines": list(lines), "uncovered": []}


def _line(box: list[int], conf: float = 0.9, text: str = "TITLE") -> dict[str, Any]:
    return {"box": box, "conf": conf, "text": text}


def test_cr_c_7_the_title_block_is_scanned_only_when_no_line_inside_reads() -> None:
    cell = (500.0, 700.0, 590.0, 790.0)
    wanted = [{"id": "title", "box": list(cell)}]
    assert f1_ms1.title_region(cell, _title_page()) == wanted
    assert f1_ms1.title_region(cell, _title_page(_line([10, 10, 60, 20]))) == wanted
    assert f1_ms1.title_region(cell, _title_page(_line([510, 710, 560, 720], 0.59))) == wanted
    assert f1_ms1.title_region(cell, _title_page(_line([510, 710, 560, 720], text=" "))) == wanted
    assert f1_ms1.title_region(cell, _title_page(_line([510, 710, 560, 720], 0.6))) == []
    assert f1_ms1.title_region(None, _title_page()) == []


def test_cr_c_7_more_than_eight_regions_are_merged_and_stay_within_the_share() -> None:
    corners = [(20 * i, 20 * (i % 2)) for i in range(12)]
    apart = [
        {"i": i, "box": [x, y, x + 2, y + 2], "strokes": 20 - i} for i, (x, y) in enumerate(corners)
    ]
    page = {"width_pt": 600, "height_pt": 600, "uncovered": apart}
    regions = f1_ms1.regions_of(page)
    assert len(regions) == f1_ms1.MAX_REGIONS
    for region in apart:  # none of the twelve is skipped
        x, y = region["box"][0] + 1, region["box"][1] + 1
        assert any(
            r["box"][0] <= x <= r["box"][2] and r["box"][1] <= y <= r["box"][3] for r in regions
        ), region["i"]
    area = sum((r["box"][2] - r["box"][0]) * (r["box"][3] - r["box"][1]) for r in regions)
    assert area <= f1_ms1.MAX_REGION_SHARE * 600 * 600
    # two that meet are one, and what would pass 35% of the page stays out
    page["uncovered"] = [
        {"i": 0, "box": [0, 0, 100, 100], "strokes": 9},
        {"i": 1, "box": [90, 90, 200, 200], "strokes": 8},
        {"i": 2, "box": [300, 0, 600, 600], "strokes": 7},
    ]
    assert f1_ms1.regions_of(page) == [{"id": "u0", "box": [0, 0, 204, 204]}]


# ------------------------------------------------------------------- CR-C-8: cuts are declared
def test_cr_c_8_what_the_service_cut_is_counted(tmp_path: Path) -> None:
    fake = _Fake()

    def change(said: str, job: f1_ms1.Job, measured: f1_ms1.Measured) -> f1_ms1.Measured:
        if said == "page":
            for path in job.out.glob("p*.json"):
                page = json.loads(path.read_text())
                page["stats"]["truncated"] = ["strokes", "lines"]
                path.write_text(json.dumps(page))
        elif said.startswith("scan"):
            path = job.out / "scan.json"
            answer = json.loads(path.read_text())
            answer["regions"][0]["truncated"] = True
            path.write_text(json.dumps(answer))
        return measured

    report = _measure(tmp_path, _changed(fake, change), threads=(2,))
    assert report["candidates"][0]["truncated"] == {
        "pages": {"lines": 2, "strokes": 2},
        "scan_regions": {"scan_title": 1, "scan_uncovered": 1},
    }


# ------------------------------------------------------- CR-C-11 and CR-C-12: the containers
def _job(tmp_path: Path, commands: int = 1) -> f1_ms1.Job:
    return f1_ms1.Job(
        (("extract", "/data/in.pdf"),) * commands,
        tmp_path / "customer-drawing.pdf",
        tmp_path / "m",
        tmp_path / "s",
        tmp_path / "o",
        2,
    )


class _Docker:
    """Stands for ``subprocess.run`` of the docker client."""

    def __init__(self, stdout: bytes = b"", returncode: int = 0, raises: Any = None) -> None:
        self.stdout, self.returncode, self.raises = stdout, returncode, raises
        self.calls: list[list[str]] = []

    def __call__(self, command: list[str], **_kwargs: Any) -> Any:
        self.calls.append(command)
        if command[1] == "run" and self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(command, self.returncode, self.stdout, b"")

    @property
    def name(self) -> str:
        return self.calls[0][self.calls[0].index("--name") + 1]


def test_cr_c_11_the_memory_of_the_child_is_passed_and_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    said = json.dumps({"codes": [0], "seconds": 1, "max_rss_kib": 1024, "onnxruntime": "x"})
    for memory, expected in ((1_536, ["ELE_PARSE_OCR_MEMORY_MB=1536"]), (None, [])):
        docker = _Docker(said.encode())
        monkeypatch.setattr(subprocess, "run", docker)
        f1_ms1.docker_runner("image:tag", memory_mb=memory)(_job(tmp_path))
        assert [a for a in docker.calls[0] if "MEMORY_MB" in a] == expected
        assert docker.calls[0].index("image:tag") > docker.calls[0].index("--env")
    monkeypatch.undo()
    assert _measure(tmp_path, _Fake(), memory_mb=1_536)["ocr_memory_mb"] == 1_536
    arguments = ["--truth", "t", "--tuning", "u", "--samples", "s", "--candidates", "c",
                 "--out", "o", "--image", "i", "--work", str(tmp_path / "w")]  # fmt: skip
    for value in ("1023", "3073"):
        assert f1_ms1.main([*arguments, "--ocr-memory-mb", value]) == 2
        assert "--ocr-memory-mb is from 1024 to 3072" in capsys.readouterr().err


def test_cr_c_12_a_hung_container_is_removed_and_fails_its_job_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker = _Docker(raises=subprocess.TimeoutExpired(["docker"], 5))
    monkeypatch.setattr(subprocess, "run", docker)
    measured = f1_ms1.docker_runner("image:tag", timeout_s=5)(_job(tmp_path, commands=2))
    assert (measured.hung, measured.ok, len(measured.codes)) == (True, False, 2)
    assert docker.calls[1] == ["docker", "rm", "-f", docker.name]
    interrupted = _Docker(raises=KeyboardInterrupt())
    monkeypatch.setattr(subprocess, "run", interrupted)
    with pytest.raises(KeyboardInterrupt):
        f1_ms1.docker_runner("image:tag")(_job(tmp_path))
    assert interrupted.calls[1] == ["docker", "rm", "-f", interrupted.name]
    assert interrupted.name != docker.name


def test_cr_c_12_a_container_without_a_measure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subprocess, "run", _Docker(returncode=137))  # killed: its job failed
    assert f1_ms1.docker_runner("image:tag")(_job(tmp_path)).ok is False
    monkeypatch.setattr(subprocess, "run", _Docker(returncode=125))  # docker's own fault
    with pytest.raises(f1_ms1.F1Error, match="no measure") as raised:
        f1_ms1.docker_runner("image:tag")(_job(tmp_path))
    assert "customer-drawing" not in str(raised.value)


@pytest.mark.parametrize("operation", ["page", "scan_title", "copy", "render", "pair"])
def test_cr_c_12_the_run_goes_on_past_a_hung_container(tmp_path: Path, operation: str) -> None:
    seen: list[str] = []

    def change(said: str, _job: f1_ms1.Job, measured: f1_ms1.Measured) -> f1_ms1.Measured:
        if said != operation or said in seen:
            return measured
        seen.append(said)
        return f1_ms1.Measured((124,) * len(measured.codes), 900.0, 0.0, hung=True)

    report = _measure(tmp_path, _changed(_Fake(), change), threads=(2,))
    old = report["candidates"][0]
    assert seen == [operation] and report["dataset"]["pages"] == 2
    assert report["render_hung"] == (operation == "render")
    # CR-C-16: without every render the time is unknown, and no candidate is taken
    assert (old["t500_minutes"] is None) == (operation == "render")
    assert (old["t500_over_25_minutes"] is None) == (operation == "render")
    if operation == "render":
        assert report["verdict"]["chosen"] is None
        assert "never ended" in report["verdict"]["refused"]
    assert report["copies_unchecked_pages"] == (operation == "copy")
    assert old["hung_containers"] == (operation in ("page", "scan_title"))
    assert (old["two_at_once_s"] is None) == (operation == "pair")


# ------------------------------------------------------------------------------------- S-33
def test_s_33_the_image_is_never_pulled_and_the_container_has_a_name(tmp_path: Path) -> None:
    command = f1_ms1.container_command("image:tag", _job(tmp_path), "1:1", name="f1ms1-abc")
    head = command[: command.index("image:tag")]
    assert head[head.index("--pull") + 1] == "never"
    assert head[head.index("--name") + 1] == "f1ms1-abc"


@pytest.mark.parametrize("mark", [",readonly=false", '"', "\n"])
def test_s_33_nothing_of_a_path_is_read_as_a_mount_option(tmp_path: Path, mark: str) -> None:
    job = replace(_job(tmp_path), pdf=tmp_path / f"a{mark}b.pdf")
    with pytest.raises(f1_ms1.F1Error, match="in the path"):
        f1_ms1.container_command("image:tag", job, "1:1", name="n")
    # the name in the truth, and the file a link leads to
    samples = tmp_path / "samples"
    samples.mkdir()
    real = tmp_path / f"x{mark}.pdf"
    real.write_bytes(b"%PDF x")
    (samples / "plain.pdf").symlink_to(real)
    truth = tmp_path / "t.json"
    for name in ("plain.pdf", f"x{mark}.pdf"):
        document = {"file": name, "sha256": _sha(b"%PDF x"), "pages": []}
        truth.write_text(json.dumps({"schema": 1, "documents": [document]}))
        with pytest.raises(f1_ms1.F1Error, match="in the path") as raised:
            f1_ms1.load_truth(truth, samples, _PARSER)
        assert "x" + mark not in str(raised.value)


@pytest.mark.parametrize("name", [".", ".."])
def test_s_33_a_candidate_is_not_a_step_out_of_its_directory(tmp_path: Path, name: str) -> None:
    _candidates(tmp_path)
    path = tmp_path / "candidates.json"
    data = json.loads(path.read_text())
    data["candidates"][0]["name"] = name
    path.write_text(json.dumps(data))
    with pytest.raises(f1_ms1.F1Error, match="plain name"):
        f1_ms1.load_candidates(path)


def test_s_33_only_an_empty_or_own_work_directory_is_deleted_in(tmp_path: Path) -> None:
    theirs = tmp_path / "work"
    (theirs / "out").mkdir(parents=True)
    (theirs / "out" / "keep.txt").write_text("someone's")
    fake = _Fake()
    with pytest.raises(f1_ms1.F1Error, match="must be empty"):
        _measure(tmp_path, fake)
    assert (theirs / "out" / "keep.txt").read_text() == "someone's" and fake.jobs == []
    (theirs / "out" / "keep.txt").unlink()
    (theirs / "out").rmdir()
    _measure(tmp_path, fake)  # empty
    stale = theirs / "models" / "old" / "keys.txt"
    stale.write_text("left over")  # the service refuses a file models.json does not name
    _measure(tmp_path, _Fake())  # its own, used again
    assert not stale.exists()
    (tmp_path / "file").write_text("x")
    with pytest.raises(f1_ms1.F1Error, match="not a directory"):
        f1_ms1.take_work(tmp_path / "file")


# ------------------------------------------------------------- round 2: a doubtful line, a proof
def test_a_doubtful_line_is_not_accepted_and_is_counted_beside() -> None:
    found = [
        recovery.Line("-K5", confidence=0.99, doubtful=True),  # right, and held back
        recovery.Line("-K6", confidence=0.99, doubtful=True),  # wrong, and held back
        recovery.Line("-K5 -K9", confidence=0.99, doubtful=True),  # one wrong makes it wrong
        recovery.Line("PUMPHOUSE", confidence=0.99, doubtful=True),  # no identifier: neither
        recovery.Line("-K7", confidence=0.79),
    ]
    page = _score(["-K5", "-K7"], found)
    assert (page.exact, page.exact_any, page.accepted, page.wrong) == (1, 2, 1, 0)
    said = recovery.summary([page, page])
    assert said["doubtful"] == {"lines": 8, "right": 2, "wrong": 4}
    assert (said["exact"], said["wrong"]) == (2, 0)


def test_a_doubtful_line_of_the_service_keeps_its_flag_in_the_tool() -> None:
    lines = [
        {"text": "-K5", "box": [0, 0, 9, 9], "conf": 0.632, "method": "scan", "doubtful": True},
        {"text": "-K7", "box": [0, 0, 9, 9], "conf": 0.79, "method": "isolated_line",
         "doubtful": False},
        {"text": "-Q1", "box": [0, 0, 9, 9], "conf": 1.0, "method": "vector_text"},  # no such key
    ]  # fmt: skip
    assert [line.doubtful for line in f1_ms1._found(lines, 0.8)] == [True, False, False]


def test_an_unchecked_copy_takes_every_candidate_out(tmp_path: Path) -> None:
    assert f1_ms1.judge([_result("v4", 4)], unchecked=0)["chosen"] == "v4"
    refused = f1_ms1.judge([_result("v4", 4)], unchecked=2)
    assert refused["chosen"] is None and "condition (1)" in refused["refused"]
    seen: list[str] = []

    def change(said: str, _job: f1_ms1.Job, measured: f1_ms1.Measured) -> f1_ms1.Measured:
        if said != "copy" or seen:
            return measured
        seen.append(said)
        return f1_ms1.Measured((124,), 900.0, 0.0, hung=True)

    report = _measure(tmp_path, _changed(_Fake(), change), threads=(2,))
    assert all(all(rows.values()) for rows in report["verdict"]["thresholds"].values())
    assert report["verdict"]["chosen"] is None
    assert "copy check of 1 page" in report["verdict"]["refused"]
