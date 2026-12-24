"""INC-2 ``PR-C`` step 3: the arithmetic and the refusals of F1-MS-1 (AC-C-12).

Everything is made up here: the "PDFs" are a few bytes, the models too, and a fake runner stands
for the containers. The tool is run on real drawings only by a human, outside the repository.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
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


def _sets(tmp_path: Path) -> tuple[list[f1_ms1.TruthPage], list[f1_ms1.TruthPage]]:
    held = [
        _page(1, ["-K5", "-K7"], lines=[{"text": "PUMPHOUSE", "box": [0, 0, 50, 10]}]),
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
    seconds = {"extract": [1.0, 3.0], "recognize": [4.0], "scan_uncovered": [10.0],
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
    assert len(f1_ms1.regions_of(many)) == 8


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
    command = f1_ms1.container_command("image:tag", job, "1000:1000")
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

    def __init__(self, copies: bool = False) -> None:
        self.copies = copies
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
            if number == 1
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


def _measure(tmp_path: Path, runner: f1_ms1.Runner, **over: Any) -> dict[str, Any]:
    held, tuning = _sets(tmp_path)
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
    assert old["chosen_route"] == "F" and old["mean_page_s"] == pytest.approx(4.0 + 1.0 + 1.0)
    assert old["seconds_by_threads"]["4"]["recognize"] == {"mean": 3.0, "p95": 3.0, "max": 3.0}
    assert old["peak_child_rss_mib"] == 700.0 and old["model_bytes"] == 240
    assert old["license"] == "Apache-2.0"
    assert old["max_primitives_of_a_page"] == 200 and old["two_at_once_s"] == 2.0
    assert old["t500_minutes"] == pytest.approx(500 * (6.0 + 2.0) / 2 / 60, abs=0.01)
    assert old["t500_over_25_minutes"] is True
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
