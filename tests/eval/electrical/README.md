# WireTwin evaluation framework (FR-EVAL-01)

Tools for measuring the electrical module, not tests. No file here is named `test_*`,
so pytest collects nothing from this directory; the pure functions are unit-tested in
`tests/unit/test_electrical_eval_framework.py`.

| file | what it is |
|---|---|
| `framework.py` | the report shape (`MetricResult`, `EvalReport`), `write_report` (JSON, sorted keys), `compare` (deltas between two runs), `fingerprint` (sha256 over the inputs' own hashes) |
| `m04_identifiers.py` | metric M-04 for INC-1: the exact-match rate of the identifier parser on `cases/identifiers.toml`, with a breakdown by kind, convention, script and source |
| `recovery.py` | metric M-30: exact identifiers, wrong forms and character accuracy of the text recovered from drawn strokes; pure functions |
| `f1_ms1.py` | the acceptance measurement `F1-MS-1` (gate `G2`): runs `ele-parse` per candidate model in an isolated container over a held-out set and judges the thresholds |
| `cases/identifiers.toml` | the core case set: every format of SRS Appendix A with the exact shape the parser must return, plus other spellings of the same forms and the malformed forms that must be flagged |

## M-04 in INC-1

`tests/unit/test_electrical_shared_parser.py` reads the same cases, so a case that no
longer matches fails CI; the value in the report is 1.0 by construction (target R1:
at least 0.995). The vector-text part of M-04 arrives with INC-2.

```
.venv/bin/python -m tests.eval.electrical.m04_identifiers --out /tmp/m04.json
```

## Adding a case

A case lists `text` (and `hint` when the caller knows the kind), then the expected
`kind` (`"none"` = no identifier at all), `valid`, `convention`, `aspects`,
`connection_point`, `device_class`, `pole_role`, `variant`, `issues`, `plc`, and the
`canonical` form and `search_keys` (and, for F2, `kks`, `ansi` and `alternatives`; for F3,
`group`: its `form`, `separator` and `members`, each with `text`, `kind` and `valid`). An absent
optional field means none. `select` (optional) names the `RuleSelection` fields the case is
parsed under (`conventions`, `cross_reference_format`, `extra_ansi_suffixes` and, F3,
`wire_number_patterns`); a case without it is parsed with the packaged rules as they are, and
so never reads an opt-in wire pattern. When the rules
change, bump `version` in `shared/rules/identifiers.toml` and `SHARED_VERSION`.

## F1-MS-1

Run by a human on the host, on real drawings, once the image can carry a model. Truth files,
PDFs, models and the work directory stay **outside the repository** (the tool refuses a path
inside it); the report holds counts, times and hashes, never text of a drawing or a file name.
The shapes of its inputs are in the docstring of `f1_ms1.py`; its arithmetic is pinned by
`tests/unit/test_electrical_f1_ms1.py` on made-up data.

```
.venv/bin/python -m tests.eval.electrical.f1_ms1 --truth held-out.json --tuning tuning.json \
    --samples <pdf dir> --candidates candidates.json --work <dir> --out report.json \
    --image aizzak/ele-parse:<tag>
```
