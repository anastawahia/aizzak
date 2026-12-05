"""INC-2 PR-A, QA (INC2-AC-1, INC2-AC-2, INC2-AC-29): the gaps the developer's own tests leave.

Every example is invented. A defect found here is a STRICT ``xfail`` carrying its bug number
(``QA-A-n`` in ``docs/delivery/electrical-drawings/inc-2/pr-a/test-plan.md``): the day the
product is fixed the test turns XPASS, fails, and the marker comes off.

The groups: the N-2 reading against its colon twin; the quantities; the ratio followers; the
vendor wire order against a brute-force model; the aspect keys; the deterministic ids; the
rules loader on malformed new sections; the stored profile reader under hostile bodies; the
repository adapter; the two places that check a proposal; the layering contract.
"""

from __future__ import annotations

import ast
import copy
import itertools
import random
import re
import time
import tomllib
from collections.abc import Callable
from dataclasses import fields, replace
from decimal import Decimal
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from app.framework.errors import ConflictError, NotFoundError, ValidationError
from app.modules.electrical.drawings.adapters.sql_repository import _profile_version
from app.modules.electrical.drawings.application.projects import checked_proposal
from app.modules.electrical.drawings.domain.document import ProfileState
from app.modules.electrical.drawings.domain.errors import InvalidProfile
from app.modules.electrical.drawings.domain.job import JobStatus
from app.modules.electrical.drawings.domain.pipeline import PIPELINE_VERSION
from app.modules.electrical.drawings.domain.profile import (
    CrossReferenceFormat,
    DeviceFunctionNumbers,
    DrawingProfile,
    JunctionConvention,
    PlantDesignation,
    SymbolStandard,
    _drop_stored_field,
)
from app.modules.electrical.shared import deterministic_ids as ids
from app.modules.electrical.shared.aspects import MAX_ASPECT_KEYS, aspect_keys
from app.modules.electrical.shared.groups import WireSequence, wire_range_members
from app.modules.electrical.shared.kinds import (
    Aspect,
    Convention,
    IdentifierKind,
    ParsedIdentifier,
    PlcFamily,
)
from app.modules.electrical.shared.parser import TALLY_MEMBER_BUDGET, IdentifierParser
from app.modules.electrical.shared.quantities import read_quantity
from app.modules.electrical.shared.ratings import MAX_FOLLOWER_CHARS, is_ratio_follower
from app.modules.electrical.shared.rules import IdentifierRules, RuleError
from app.modules.electrical.shared.version import SHARED_VERSION
from tests.eval.electrical.m04_identifiers import load_cases, load_rules
from tests.unit.support_electrical import build_stack, make_ctx
from tests.unit.support_electrical_shared import _selection, fw, parser_for
from tests.unit.test_electrical_f2_profile import _Rules, ansi_numbers, iec
from tests.unit.test_electrical_inspection import _doc, _job, _pdf, _registered, _run

RULES = load_rules()
PARSER = IdentifierParser(RULES)
KNOWN = frozenset({"sequential", "page_column", "voltage_based"})
_ROOT = Path(__file__).resolve().parents[2]
_TERMINAL = IdentifierKind.TERMINAL
_RD = IdentifierKind.REFERENCE_DESIGNATION


def _raw() -> dict[str, Any]:
    text = (
        resources.files("app.modules.electrical.shared.rules")
        .joinpath("identifiers.toml")
        .read_text(encoding="utf-8")
    )
    return tomllib.loads(text)


def _shape(found: ParsedIdentifier | None) -> Any:
    """What a reading says, without its text forms (they differ by the spelling)."""
    if found is None:
        return None
    return (
        found.kind,
        found.convention,
        found.aspects,
        found.connection_point,
        found.device_class,
        found.valid,
    )


# ======================================================================================
# INC2-AC-1: N-2 against its colon twin and against master's readings
# ======================================================================================
_CHAINS = ("", "=A1", "=A1+P2", "+P2", "=A1=B2", "-W1")
_STRIPS = ("X1", "X01", "X0001", "XT1", "TB2", "X9999")
_POINTS = ("14", "014", "0", "00", "1", "3A", "1234567", "\u0663", "\uff11\uff14", "9B")


def _dotted_and_colon() -> list[tuple[str, str]]:
    out = []
    for chain, strip, point in itertools.product(_CHAINS, _STRIPS, _POINTS):
        joiner = "" if chain == "" or chain.endswith("-") else "-"
        head = f"{chain}{joiner}{strip}" if chain else f"-{strip}"
        out.append((f"{head}.{point}", f"{head}:{point}"))
    return out


@pytest.mark.parametrize(("dotted", "colon"), _dotted_and_colon())
def test_inc2_ac_1_a_dotted_terminal_reads_exactly_as_its_colon_twin(
    dotted: str, colon: str
) -> None:
    """N-2: ``-X1.14`` IS ``-X1:14`` written with the dot; nothing but the spelling differs."""
    twin = PARSER.parse(colon)
    found = PARSER.parse(dotted)
    if twin is None or twin.kind is not _TERMINAL:  # a twin master reads as no terminal
        assert found is None or found.kind is not _TERMINAL or not found.valid
        return
    assert found is not None and _shape(found) == _shape(twin) and found.issues == twin.issues
    bare = {
        k for k in twin.forms.search_keys if ":" in k and not set(k) & set("=+-")
    }  # STRIP:POINT keys
    assert bare and bare <= set(found.forms.search_keys)


@pytest.mark.parametrize(
    ("text", "keys"),
    [  # the LLD table, key for key (3.2.1)
        ("-X1.14", {"-X1.14", "X1.14", "X1:14"}),
        ("=A1+P2-X1.14", {"=A1+P2-X1.14", "X1:14"}),
        ("-XT1.5", {"-XT1.5", "XT1.5", "XT1:5"}),
    ],
)
def test_inc2_ac_1_the_search_keys_are_exactly_the_llds(text: str, keys: set[str]) -> None:
    found = PARSER.parse(text)
    assert found is not None and set(found.forms.search_keys) == keys


@pytest.mark.parametrize(
    ("text", "kind", "issues", "keys"),
    [  # master's reading of every shape the LLD says stays as it is, pinned in full
        ("-K5.A1", _RD, ("aspect.malformed",), ("-K5.A1", "K5.A1", "K5")),
        ("-K5.1", _RD, ("aspect.malformed",), ("-K5.1", "K5.1", "K5")),
        ("+P2.1", _RD, ("aspect.malformed",), ("+P2.1",)),
        ("-X1.K5", _RD, ("aspect.malformed",), ("-X1.K5", "X1.K5", "X1")),
        ("-X1.14.2", _RD, ("aspect.malformed",), ("-X1.14.2", "X1.14.2", "X1")),
        ("-X1.14.", _RD, ("aspect.malformed",), ("-X1.14.", "X1.14.", "X1")),
        ("-X1..14", _RD, ("aspect.malformed",), ("-X1..14", "X1..14", "X1")),
        ("-X1.", _RD, ("aspect.malformed",), ("-X1.", "X1.", "X1")),
        ("-X.14", _RD, ("aspect.malformed",), ("-X.14", "X.14", "X")),
        ("-X1.-14", _RD, ("aspect.malformed",), ("-X1.-14", "X1.-14", "X1")),
        ("-X12345.1", _RD, ("aspect.malformed",), ("-X12345.1", "X12345.1", "X12345")),
        ("-X1.14:3", _RD, ("aspect.malformed",), ("-X1.14:3", "X1.14:3", "X1", "X1:3")),
        ("-X1.14/2", _RD, ("aspect.malformed",), ("-X1.14/2", "X1.14/2", "X1")),
        ("-X1-14", _RD, (), ("-X1-14", "X1-14", "X1")),
    ],
)
def test_inc2_ac_1_the_shapes_n2_leaves_alone_keep_master_reading(
    text: str, kind: IdentifierKind, issues: tuple[str, ...], keys: tuple[str, ...]
) -> None:
    found = PARSER.parse(text)
    assert found is not None and found.kind is kind and found.issues == issues
    assert found.forms.search_keys == keys


def test_inc2_ac_1_n2_follows_the_hint_and_the_conventions() -> None:
    assert _shape(PARSER.parse("-X1.14", hint=_TERMINAL)) == _shape(PARSER.parse("-X1.14"))
    resolved = PARSER.parse("-X1.14", hint=_RD)  # a caller that chose the reading keeps it
    assert resolved is not None and resolved.kind is _RD and not resolved.valid
    for other in (IdentifierKind.WIRE_NUMBER, IdentifierKind.BRIDGE, IdentifierKind.LETTER_CODE):
        assert PARSER.parse("-X1.14", hint=other) is None
    # conventions that do not read a terminal in an aspect chain read neither spelling
    for convention in (Convention.NFPA_JIC, Convention.KKS, Convention.ANSI):
        parser = parser_for(convention)
        assert parser.parse("-X1:14") is None and parser.parse("-X1.14") is None
    for convention in (Convention.IEC_81346, Convention.GBT_5094):
        found = parser_for(convention).parse("-X1.14")
        assert found is not None and found.convention is convention


def test_inc2_ac_1_n2_inside_lists_inherits_like_the_colon_form() -> None:
    for text, members in (
        ("-X1.14,15", ["-X1.14", "-X1.15"]),
        ("=A1+P2-X1.14,15,16", ["=A1+P2-X1.14", "=A1+P2-X1.15", "=A1+P2-X1.16"]),
        ("-X1.14,X2.3", ["-X1.14", "X2.3"]),
    ):
        found = PARSER.parse(text)
        assert found is not None and found.group is not None and found.valid, text
        assert [m.text for m in found.group.members] == members
        assert all(
            m.identifier is not None and m.identifier.kind is _TERMINAL for m in found.group.members
        )
    twin = PARSER.parse("-X1:14,15")
    assert twin is not None and twin.group is not None
    assert [m.text for m in twin.group.members] == ["-X1:14", "-X1:15"]


@pytest.mark.parametrize(
    "text", ["-X1.14-X1.16", "-X1.14-16", "-X1.14~15", "-X1.14~X1.15", "-X1.14/-X1.15"]
)
def test_inc2_ac_1_n2_reads_no_range_and_no_bridge(text: str) -> None:
    """Deviation 1: the dotted bridge and the dotted range stay unread, as on master."""
    found = PARSER.parse(text)
    assert found is None or (found.kind is _RD and not found.valid)


def test_inc2_ac_1_n2_tally_counts_the_members_of_a_dotted_list() -> None:
    assert PARSER.tally(["-X1.14"]).conventions == {Convention.IEC_81346: 1}
    assert PARSER.tally(["-X1.14,15"]).identifiers == 2
    assert PARSER.tally(["=A1+P2-X1.14."]).identifiers == 1  # the full stop of the sentence


def test_inc2_ac_1_n2_text_flags_survive() -> None:
    zero_width = PARSER.parse("-X1.14\u200b")
    assert zero_width is not None and zero_width.kind is _TERMINAL and not zero_width.valid
    assert "text.hidden_character" in zero_width.issues
    bidi = PARSER.parse("-X1.14\u202e")
    assert bidi is not None and bidi.valid and "text.bidi_control" in bidi.issues
    assert _shape(PARSER.parse(fw("-X1.14"))) == _shape(PARSER.parse("-X1.14"))
    lookalike = PARSER.parse("-\u04251.14")  # a Cyrillic Ha: no terminal, never a clean reading
    assert lookalike is None or not lookalike.valid or "text.non_ascii" in lookalike.issues


def test_inc2_ac_1_n2_hostile_text_stays_cheap() -> None:
    rng = random.Random(2)
    atoms = [
        "-X1",
        ".14",
        "=A1",
        "+P2",
        "-",
        "1",
        ".",
        ":",
        "~",
        ",",
        "X",
        "14'",
        "-XT1",
        "/",
        "\\",
    ]
    texts = [
        "".join(rng.choice(atoms) for _ in range(rng.randint(10, 70)))[:200] for _ in range(4000)
    ]
    texts += [
        "-X1." * 50,
        "-" + "X1." * 60,
        "-X1." + "1" * 190,
        "-X1.14," * 28,
        "-X1.1," + "2," * 90,
    ]
    started = time.perf_counter()
    for text in texts:
        PARSER.parse(text)
    assert time.perf_counter() - started < 5


def test_inc2_ac_1_a_primed_point_reads_like_its_colon_twin() -> None:
    assert (PARSER.parse("-X1.14'") is None) == (PARSER.parse("-X1:14'") is None)


def test_inc2_ac_1_the_dotted_form_is_its_colon_twin_in_every_case() -> None:
    """N-2 means the dotted form reads exactly as its colon twin and nothing more (owner)."""
    chains = ["-X1", "=A1+P2-X1", "-XT1", "-X01", "-TB1", "-K5", "-X1-2", "+P2", "=A1", "-X12345"]
    labels = ["14", "1", "A1", "7B", "0", "14'", "1234567", "14.2", "K5", "", "1:2", "9" * 8]
    for chain in chains:
        for label in labels:
            dotted, colon = PARSER.parse(f"{chain}.{label}"), PARSER.parse(f"{chain}:{label}")
            if not label[:1].isdigit():  # N-2 reads a point that starts with a digit only
                assert dotted is None or dotted.kind is not IdentifierKind.TERMINAL
                continue
            if dotted is None or colon is None:
                assert dotted is None and colon is None, (chain, label)
                continue
            if dotted.kind is IdentifierKind.TERMINAL or colon.kind is IdentifierKind.TERMINAL:
                assert dotted.kind is colon.kind and dotted.valid == colon.valid, (chain, label)
                assert dotted.aspects == colon.aspects, (chain, label)
                assert dotted.connection_point == colon.connection_point, (chain, label)
                assert dotted.forms.search_keys[-1] == colon.forms.search_keys[-1], (chain, label)


@pytest.mark.parametrize("text", ["24KV", "24Vdc", "50hz", "1Kohm", "5MM", "5mw", "5Mva", "5MA"])
def test_inc2_ac_1_a_unit_matches_only_as_written(text: str) -> None:
    assert read_quantity(text, RULES) is None


@pytest.mark.parametrize(("small", "big"), [("mW", "MW"), ("mVA", "MVA"), ("mvar", "Mvar")])
def test_inc2_ac_1_prefixes_that_differ_only_in_case_never_meet(small: str, big: str) -> None:
    assert read_quantity(f"5{big}", RULES) is not None
    assert read_quantity(f"5{small}", RULES) is None
    for unit in RULES.quantities.units:
        flipped = unit.swapcase()
        if flipped not in RULES.quantities.units:
            assert read_quantity(f"5{flipped}", RULES) is None, flipped


# ======================================================================================
# INC2-AC-1: quantities (DATA-05)
# ======================================================================================
@pytest.mark.parametrize(
    ("text", "value", "si", "unit"),
    [
        ("24kV", "24000", "V", "kV"),
        ("24 kV", "24000", "V", "kV"),
        ("24\u00a0kV", "24000", "V", "kV"),
        ("24\tkV", "24000", "V", "kV"),
        ("\u0662\u0664kV", "24000", "V", "kV"),
        ("\uff11\uff12kV", "12000", "V", "kV"),
        ("\uff17\uff0e\uff15\uff4d\uff21", "0.0075", "A", "mA"),
        ("0.001mA", "0.000001", "A", "mA"),
        ("999999kV", "999999000", "V", "kV"),
        ("999999.999MVA", "999999999000", "VA", "MVA"),
        ("00024V", "24", "V", "V"),
        ("0V", "0", "V", "V"),
        ("24VDC", "24", "V", "VDC"),
        ("3PH", "3", "PH", "PH"),
    ],
)
def test_inc2_ac_1_quantity_values_are_exact_decimal_text(
    text: str, value: str, si: str, unit: str
) -> None:
    quantity = read_quantity(text, RULES)
    assert quantity is not None
    assert (quantity.value_si, quantity.si_unit, quantity.unit) == (value, si, unit)
    assert quantity.original == text  # exactly as printed, spaces and all


@pytest.mark.parametrize(
    "text",
    [
        "", "kV", "24", "24k", "-24V", "+24V", "24V-", "1e3V", "1E3V", "7,5mA", "24,5V",
        "1234567V", "1.1234V", "0.0001V", ".5V", "24.V", "24.5.5V", "24 kV 24", "5\u03a9", "7-29kV",
        "24kV\u200b24", "V" * 40, "9" * 40 + "V", "24" + "k" * 30,
    ],
)  # fmt: skip
def test_inc2_ac_1_what_is_no_single_quantity_is_none(text: str) -> None:
    assert read_quantity(text, RULES) is None


def test_inc2_ac_1_value_si_is_exact_for_random_values_and_every_unit() -> None:
    rng = random.Random(9)
    units = RULES.quantities.units
    plain = re.compile(r"\d+(?:\.\d*[1-9])?")
    for _ in range(3000):
        unit = rng.choice(sorted(units))
        whole = str(rng.randint(0, 999_999))
        frac = (
            ""
            if rng.random() < 0.4
            else "." + "".join(rng.choice("0123456789") for _ in range(rng.randint(1, 3)))
        )
        quantity = read_quantity(f"{whole}{frac} {unit}", RULES)
        assert quantity is not None and quantity.unit == unit
        assert Decimal(quantity.value_si) == Decimal(whole + frac) * units[unit].factor
        assert plain.fullmatch(quantity.value_si), quantity.value_si  # no exponent, no trailing 0


def test_inc2_ac_1_every_rating_unit_reads_as_a_quantity_and_the_si_set_is_known() -> None:
    for unit in RULES.ratings.units:
        assert read_quantity(f"5{unit}", RULES) is not None, unit
    # the LLD names V, A, W, Hz, VA, var, m, ohm; PH (phases) is the developer's one addition
    assert {u.si for u in RULES.quantities.units.values()} == {
        "V", "A", "W", "Hz", "VA", "var", "m", "ohm", "PH",
    }  # fmt: skip


@pytest.mark.parametrize("text", ["5mW", "5mVA", "5mvar"])
def test_inc2_ac_1_a_milli_unit_is_never_read_as_mega(text: str) -> None:
    quantity = read_quantity(text, RULES)
    assert quantity is None or Decimal(quantity.value_si) < 1


# ======================================================================================
# INC2-AC-1: ratio followers (khaa-7, khaa-9)
# ======================================================================================
@pytest.mark.parametrize(
    "text",
    [
        "5P20", "5p20", "10P10", "15P20", "5P20 ", "\uff15\uff30\uff12\uff10",
        "\u0665P\u0662\u0660", "0.5", "0.2", "0.2S", "0.5S", "30VA", "30va", "30 VA", "7VA",
        "30.5VA",
    ],
)  # fmt: skip
def test_inc2_ac_1_the_followers_of_a_ratio_are_recognised(text: str) -> None:
    assert is_ratio_follower(text, RULES)


@pytest.mark.parametrize(
    "text",
    ["", "P20", "5P", "100P10", "5P1000", "5P2O", "5.P20", "5P20.", "10.5", "0.255", "0.", "-30VA",
     "30kVA", "30W", "30VAr", "30", "VA", "1000000VA", "5P20" * 5, "9" * 17,
     "5P20abcdefghijkl", "1" * (MAX_FOLLOWER_CHARS + 1)],
)  # fmt: skip
def test_inc2_ac_1_other_text_is_no_follower(text: str) -> None:
    assert not is_ratio_follower(text, RULES)


def test_inc2_ac_1_the_follower_check_is_bounded_and_total() -> None:
    rng = random.Random(4)
    alphabet = "0123456789.PVAvaSs -,\u0663\uff21\u200b\n\x00\u00e9"
    started = time.perf_counter()
    for _ in range(20_000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
        assert isinstance(is_ratio_follower(text, RULES), bool)
    assert time.perf_counter() - started < 3


# ======================================================================================
# INC2-AC-1: the vendor wire order (khaa-24) against a brute-force model
# ======================================================================================
def _model(seq: WireSequence) -> list[tuple[int, str]]:
    if seq.fastest == "letter":
        return [(n, c) for n in range(seq.first, seq.last + 1) for c in seq.letters]
    return [(n, c) for c in seq.letters for n in range(seq.first, seq.last + 1)]


def test_inc2_ac_1_the_wire_order_matches_a_brute_force_model() -> None:
    rng = random.Random(3)
    checked = 0
    for _ in range(1500):
        letters = tuple(rng.sample("ABCDEFGHIJKLMNOPQRSTUVWXYZ", rng.randint(1, 26)))  # any order
        first = rng.randint(1, 30)
        seq = WireSequence(
            letters, first, rng.randint(first, first + 40), rng.choice(["letter", "number"])
        )
        order = _model(seq)
        for _ in range(8):
            i, j = rng.randrange(len(order)), rng.randrange(len(order))
            width = rng.choice([0, 1, 2, 3])
            left = f"{str(order[i][0]).zfill(width)}{order[i][1]}"
            right = f"{order[j][0]}{order[j][1]}"
            cap = rng.choice([1, 2, 5, 64, 10_000])
            got = wire_range_members(left, right, seq, cap)
            checked += 1
            if j <= i:
                assert got is None  # reversed or equal ends
            elif j - i + 1 > cap:
                assert got == ((), True)
            else:
                padding = len(left) - 1
                want = tuple(f"{str(n).zfill(padding)}{c}" for n, c in order[i : j + 1])
                assert got == (want, False)
    assert checked == 12_000


@pytest.mark.parametrize("fastest", ["letter", "number"])
def test_inc2_ac_1_the_cap_is_exact_and_checked_before_generating(fastest: str) -> None:
    seq = WireSequence(tuple("ABC"), 1, 999, fastest)  # type: ignore[arg-type]
    at = wire_range_members("1A", "22A" if fastest == "letter" else "64A", seq, 64)
    assert at is not None and len(at[0]) == 64 and at[1] is False
    over = wire_range_members("1A", "22B" if fastest == "letter" else "65A", seq, 64)
    assert over == ((), True)
    started = time.perf_counter()
    assert wire_range_members("1A", "999C", seq, 64) == ((), True)  # 2997 wires, never built
    assert time.perf_counter() - started < 0.05


@pytest.mark.parametrize(
    ("left", "right"),
    [("38y", "43z"), ("38Y ", "43Z"), ("\uff13\uff18Y", "43Z"), ("38", "43"), ("Y38", "Z43"),
     ("38YY", "43Z"), ("-38Y", "43Z"), ("1000Y", "1001Z"), ("0Y", "5Z"), ("", ""),
     ("38Y", "38Y"), ("43Z", "38Y"), ("38Q", "43Z"), ("37Y", "43Z"), ("38Y", "44Z")],
)  # fmt: skip
def test_inc2_ac_1_a_wire_range_off_the_sequence_is_none(left: str, right: str) -> None:
    assert wire_range_members(left, right, WireSequence(("Y", "Z"), 38, 43, "letter"), 64) is None


def test_inc2_ac_1_leading_zeros_pad_to_the_first_end_only() -> None:
    seq = WireSequence(("Y", "Z"), 1, 999, "letter")
    got = wire_range_members("098Y", "100Z", seq, 64)
    assert got is not None and got[0] == ("098Y", "098Z", "099Y", "099Z", "100Y", "100Z")
    got = wire_range_members("8Y", "10Z", seq, 64)
    assert got is not None and got[0] == ("8Y", "8Z", "9Y", "9Z", "10Y", "10Z")


def test_inc2_ac_1_a_sequence_changes_only_what_it_reads() -> None:
    """Over the whole eval corpus and a generated one, setting a sequence moves nothing but the
    ranges written ``<n><letter>-<n><letter>`` (the existing readings keep their order)."""
    names = tuple(RULES.wire_number_pattern_names)
    plain = RULES.narrowed(
        _selection(conventions=frozenset({Convention.IEC_81346}), wire_number_patterns=names)
    )
    wired = RULES.narrowed(
        _selection(
            conventions=frozenset({Convention.IEC_81346}),
            wire_number_patterns=names,
            wire_sequence=WireSequence(tuple("XYZ"), 1, 999, "letter"),
        )
    )
    without, with_sequence = IdentifierParser(plain), IdentifierParser(wired)
    corpus = {str(case["text"]) for case in load_cases()}
    for left, right in itertools.product(
        ["1X", "38Y", "5Z", "07Y", "QS7", "A1", "1", "W5", "L1", "X1:3", "38", "Y"],
        ["3X", "43Z", "9Z", "QS9", "A9", "3", "W9", "L3", "43", "Z"],
    ):
        corpus |= {
            f"{left}-{right}",
            f"{left}~{right}",
            f"{left},{right}",
            f"{left}-{right}-{left}",
        }
    shape = re.compile(r"\d{1,3}[XYZ]-\d{1,3}[XYZ]")
    moved = [t for t in sorted(corpus) if without.parse(t) != with_sequence.parse(t)]
    assert moved and all(shape.fullmatch(t) for t in moved), [
        t for t in moved if not shape.fullmatch(t)
    ]


def test_inc2_ac_1_the_tally_budget_still_bounds_a_wire_range_group() -> None:
    seq = WireSequence(tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ"), 1, 999, "letter")
    parser = IdentifierParser(
        RULES.narrowed(
            _selection(
                conventions=frozenset({Convention.IEC_81346}),
                wire_number_patterns=("digits_letter",),
                wire_sequence=seq,
            )
        )
    )
    tally = parser.tally(["1A-1Z"] * 400)  # 26 wires each: 10,400 against the budget
    assert 0 < tally.identifiers <= TALLY_MEMBER_BUDGET
    assert tally.tokens == 400


# ======================================================================================
# INC2-AC-1: aspect keys (FR-IDX-01)
# ======================================================================================
def _chain(*codes: str) -> list[Aspect]:
    return [Aspect(code[0], code[1:]) for code in codes]


def test_inc2_ac_1_aspect_keys_the_llds_example_and_empty() -> None:
    assert aspect_keys(_chain("=A1", "+P2", "-K5")) == ("=A1", "+P2", "-K5", "=A1+P2", "=A1+P2-K5")
    assert aspect_keys(_chain("-K5")) == ("-K5",)
    assert aspect_keys([]) == ()


def test_inc2_ac_1_aspect_keys_properties_over_random_chains() -> None:
    rng = random.Random(8)
    for _ in range(3000):
        pool = [f"{p}{c}" for p in "=+-" for c in ("A1", "P2", "K5", "X1", "B")]
        codes = [rng.choice(pool) for _ in range(rng.randint(0, 24))]
        keys = aspect_keys(_chain(*codes))
        assert len(keys) <= MAX_ASPECT_KEYS and len(set(keys)) == len(keys)
        singles = list(dict.fromkeys(codes[:MAX_ASPECT_KEYS]))
        assert list(keys[: len(singles)]) == singles[: len(keys)]  # the aspects alone come first
        runs = keys[len(singles) :]
        for count, key in enumerate(runs, start=2):
            assert "".join(codes[:count]).startswith(key[: len(key)]) or key in {
                "".join(codes[:n]) for n in range(2, len(codes) + 1)
            }


def test_inc2_ac_1_the_keys_of_a_real_chain_find_it() -> None:
    found = PARSER.parse("=A1+P2-K5:13")
    assert found is not None
    keys = aspect_keys(found.aspects)
    assert {"=A1", "+P2", "-K5"} <= set(keys)  # FR-IDX-01's own example: =A1 and +P2 and -K5
    assert {"K5:13", "K5"} <= set(found.forms.search_keys) | {k.lstrip("-") for k in keys}


# ======================================================================================
# INC2-AC-1: deterministic ids (FR-VEC-07)
# ======================================================================================
_CALLS: dict[str, Callable[..., str]] = {
    "primitive": lambda t, n: ids.primitive_id(t, n, 2, 3),
    "text": lambda t, n: ids.text_id(t, n, "vector", 4, "1.3.0"),
    "evidence": lambda t, n: ids.evidence_id(t, n, "vector", "a,b", "1.3.0", "eng"),
    "occurrence": lambda t, n: ids.occurrence_id(t, n, "t1", "terminal", "X1:14", 0),
    "region": lambda t, n: ids.region_id(t, n, "frame", 0),
}


@pytest.mark.parametrize("name", sorted(_CALLS))
def test_fr_vec_07_every_text_input_refuses_the_separator(name: str) -> None:
    assert _CALLS[name]("file", 1)
    with pytest.raises(ValueError):
        _CALLS[name]("fi\x1fle", 1)


@pytest.mark.parametrize("bad", [-1, 2**31, 2**63, True, False, 1.0, "1", None, float("nan")])
def test_fr_vec_07_every_number_input_is_a_plain_int_in_range(bad: Any) -> None:
    for name in sorted(_CALLS):
        with pytest.raises(ValueError):
            _CALLS[name]("file", bad)
    assert ids.primitive_id("f", 0, 0, 0) and ids.primitive_id("f", 2**31 - 1, 2**31 - 1, 2**31 - 1)


def test_fr_vec_07_a_separator_in_any_text_argument_is_refused() -> None:
    sep = "\x1f"
    for call in (
        lambda: ids.text_id("f", 1, "a" + sep, 0, "p"),
        lambda: ids.text_id("f", 1, "a", 0, sep),
        lambda: ids.evidence_id("f", 1, "m", sep, "p", "e"),
        lambda: ids.evidence_id("f", 1, "m", "r", "p", sep),
        lambda: ids.occurrence_id("f", 1, sep, "k", "c", 0),
        lambda: ids.occurrence_id("f", 1, "t", sep, "c", 0),
        lambda: ids.occurrence_id("f", 1, "t", "k", sep, 0),
        lambda: ids.region_id("f", 1, sep, 0),
    ):
        with pytest.raises(ValueError):
            call()


def test_fr_vec_07_random_inputs_never_collide_across_kinds_or_fields() -> None:
    rng = random.Random(12)
    seen: dict[str, tuple[Any, ...]] = {}
    pool = ["", "a", "b", "ab", "a-b", "\u00e9", "\u0628", "1", "10", "1.3.0", "x:y", "0"]
    for _ in range(40_000):
        kind = rng.choice(sorted(_CALLS))
        key: tuple[Any, ...]
        if kind == "primitive":
            key = (kind, rng.choice(pool), rng.randint(0, 3), rng.randint(0, 3), rng.randint(0, 3))
            ident = ids.primitive_id(*key[1:])
        elif kind == "text":
            key = (
                kind,
                rng.choice(pool),
                rng.randint(0, 3),
                rng.choice(pool),
                rng.randint(0, 3),
                rng.choice(pool),
            )
            ident = ids.text_id(*key[1:])
        elif kind == "evidence":
            key = (kind, rng.choice(pool), rng.randint(0, 3), *(rng.choice(pool) for _ in range(4)))
            ident = ids.evidence_id(*key[1:])
        elif kind == "occurrence":
            key = (
                kind,
                rng.choice(pool),
                rng.randint(0, 3),
                *(rng.choice(pool) for _ in range(3)),
                rng.randint(0, 3),
            )
            ident = ids.occurrence_id(*key[1:])
        else:
            key = (kind, rng.choice(pool), rng.randint(0, 3), rng.choice(pool), rng.randint(0, 3))
            ident = ids.region_id(*key[1:])
        assert seen.setdefault(ident, key) == key, (key, seen[ident])
        assert re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", ident
        )


# ======================================================================================
# INC2-AC-1: the rules loader on malformed new sections
# ======================================================================================
_JUNK: list[Any] = [
    None, True, False, 0, -1, 1, 2**70, 1.5, float("nan"), "", "x", "1", "N1-3", "NAA", "\u00e9",
    "\x00", "24" * 20, [], [None], [1], ["x"], ["x", "x"], [{}], {}, {"a": 1}, {"si": "V"},
    {"si": "V", "factor": "1"}, {"si": "V", "factor": "0"}, {"si": "V", "factor": "1e5"},
    {"si": 1, "factor": "1"}, {"si": "V", "factor": 1}, {"si": "V", "factor": "1", "x": 1},
    {"strip": "N", "point": "N"}, {"strip": "N", "point": "N", "separator": "x"},
]  # fmt: skip
_PATHS: list[tuple[str, ...]] = [
    ("quantities",), ("quantities", "V"), ("quantities", "kV", "factor"),
    ("quantities", "kV", "si"), ("ratings", "ratio_followers"), ("ratings", "units"),
    ("groups", "range_words"), ("groups", "max_members"), ("kks", "near_miss_shape"),
    ("kks", "near_miss_shape", "head"), ("kks", "near_miss_shape", "tail"),
    ("kks", "near_miss_shape", "tail_max"), ("terminals_opt_in",),
    ("terminals_opt_in", "digit_two_letters_two_digits"),
    ("terminals_opt_in", "digit_two_letters_two_digits", "strip"),
    ("terminals_opt_in", "digit_two_letters_two_digits", "separator"),
    ("terminals_opt_in", "digit_two_letters_two_digits", "point"),
]  # fmt: skip


def _with(path: tuple[str, ...], value: Any) -> dict[str, Any]:
    data = _raw()
    cursor = data
    for key in path[:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = copy.deepcopy(value)
    return data


def test_inc2_ac_1_a_malformed_new_section_is_a_rule_error_never_another_exception() -> None:
    accepted = 0
    for path in _PATHS:
        for junk in _JUNK:
            if path == ("ratings", "ratio_followers") and junk in ([{}],):
                continue  # QA-A-5, the strict xfail below
            try:
                IdentifierRules.from_mapping(_with(path, junk))
                accepted += 1
            except RuleError:
                pass
    assert accepted < len(_PATHS) * len(_JUNK) // 4  # the loader refuses most junk


def test_inc2_ac_1_an_unhashable_ratio_follower_is_a_rule_error() -> None:
    with pytest.raises(RuleError):
        IdentifierRules.from_mapping(_with(("ratings", "ratio_followers"), [{}]))


def test_inc2_ac_1_the_packaged_file_is_consistent_with_its_own_new_keys() -> None:
    raw = _raw()
    assert raw["version"] == RULES.version == "1.3.0"
    assert {u.upper() for u in raw["ratings"]["units"]} <= {u.upper() for u in raw["quantities"]}
    assert set(raw["ratings"]["ratio_followers"]) <= {
        "protection_class",
        "accuracy_class",
        "burden",
    }
    assert all(
        isinstance(v["factor"], str) and Decimal(v["factor"]) > 0
        for v in raw["quantities"].values()
    )


# ======================================================================================
# INC2-AC-2: the stored reader under hostile and future bodies
# ======================================================================================
def stored(**body: Any) -> dict[str, Any]:
    return {"schema": 1, **body}


_FULL: dict[str, Any] = stored(
    symbol_standard="vendor", vendor_library="Acme", identifier_convention="gbt_5094",
    extra_aspects=["&", "#"], cross_reference_format="prefixed_slash",
    junction_convention="no_dot", plc_vendor="siemens", plc_families=["tia"],
    languages=["en", "zh"], wire_number_patterns=["sequential"], voltage_labels=["24V", "L1X"],
    auto_accept_confidence=0.8, classification={"min_text_chars": 5, "garbled_ratio": 0.2},
    plant_designation="kks", device_function_numbers="ansi", ansi_suffixes=["A", "BC"],
)  # fmt: skip
_BASE = DrawingProfile.from_body(_FULL, known_patterns=KNOWN)


def test_inc2_ac_2_every_enum_value_round_trips_with_its_fingerprint() -> None:
    enums: dict[str, Any] = {
        "symbol_standard": SymbolStandard,
        "cross_reference_format": CrossReferenceFormat,
        "junction_convention": JunctionConvention,
        "plant_designation": PlantDesignation,
        "device_function_numbers": DeviceFunctionNumbers,
    }
    for key, kind in enums.items():
        for member in kind:
            body = {k: v for k, v in _FULL.items() if k != "vendor_library"}
            body[key] = member.value
            if body["symbol_standard"] == "vendor":
                body["vendor_library"] = "Acme"
            strict = DrawingProfile.from_body(body, known_patterns=KNOWN)
            tolerant = DrawingProfile.from_stored_body(body, known_patterns=KNOWN)
            assert tolerant == strict and tolerant.fingerprint() == strict.fingerprint()
            assert (
                DrawingProfile.from_stored_body(tolerant.to_body(), known_patterns=KNOWN) == strict
            )
    for family in PlcFamily:
        body = stored(plc_families=[family.value])
        assert DrawingProfile.from_stored_body(
            body, known_patterns=KNOWN
        ) == DrawingProfile.from_body(body, known_patterns=KNOWN)


def test_inc2_ac_2_a_default_body_and_the_f2_bodies_keep_their_fingerprints() -> None:
    default = DrawingProfile.default()
    again = DrawingProfile.from_stored_body(default.to_body(), known_patterns=KNOWN)
    assert again == default and again.fingerprint() == default.fingerprint()
    assert set(default.to_body()) & {"plant_designation", "device_function_numbers"} == set()
    again = DrawingProfile.from_stored_body(_BASE.to_body(), known_patterns=KNOWN)
    assert again == _BASE and again.fingerprint() == _BASE.fingerprint()


@pytest.mark.parametrize(
    "group", ["text_recovery", "layout", "identifiers", "legend", "zzz_future"]
)
def test_inc2_ac_2_a_future_group_is_ignored_by_the_tolerant_reader_and_refused_by_the_client(
    group: str,
) -> None:
    for value in ({"max_stroke_pt": 12}, {}, [], [{"key": "k"}], None, 7, "x", {"a": {"b": [1]}}):
        body = {**_FULL, group: value}
        read = DrawingProfile.from_stored_body(body, known_patterns=KNOWN)
        assert read == _BASE and read.fingerprint() == _BASE.fingerprint()
        with pytest.raises(InvalidProfile) as caught:
            DrawingProfile.from_body(body, known_patterns=KNOWN)
        assert caught.value.path == "body" and group not in str(caught.value).split("allowed")[0]


def test_inc2_ac_2_the_reader_never_mutates_its_input_and_is_idempotent() -> None:
    rng = random.Random(7)
    junk: list[Any] = [
        None, True, 0, -1, 1.5, float("nan"), float("inf"), 10**400, "", "x", "\u00e9", "\x00",
        "\u2603" * 3000, "zh", [], [None], [[]], [{}], {}, {"a": 1}, ["x"] * 100, [1] * 100,
        "\ud800",
    ]  # fmt: skip
    keys = [*(k for k in _FULL if k != "schema"), "zzz", "text_recovery", "layout", "legend"]
    for _ in range(6000):
        body = copy.deepcopy(_FULL)
        for _ in range(rng.randint(1, 6)):
            key = rng.choice(keys)
            if key == "classification" and isinstance(body.get(key), dict) and rng.random() < 0.5:
                body[key][rng.choice(["min_text_chars", "garbled_ratio", "new"])] = rng.choice(junk)
            else:
                body[key] = rng.choice(junk)
        snapshot = copy.deepcopy(body)
        read = DrawingProfile.from_stored_body(body, known_patterns=KNOWN)  # never raises
        assert repr(body) == repr(snapshot)
        again = DrawingProfile.from_stored_body(read.to_body(), known_patterns=KNOWN)
        assert again == read and again.fingerprint() == read.fingerprint()


def test_inc2_ac_2_one_bad_field_costs_only_that_field() -> None:
    junk: list[Any] = [None, True, 0, 1.5, "", "x", [], [None], {}, {"a": 1}, ["x"], [1]]
    names = {f.name for f in fields(_BASE)}
    for key in _FULL:
        if key == "schema":
            continue
        for value in junk:
            body = {**_FULL, key: value}
            read = DrawingProfile.from_stored_body(body, known_patterns=KNOWN)
            changed = {n for n in names if getattr(read, n) != getattr(_BASE, n)}
            allowed = {key} | ({"vendor_library"} if key == "symbol_standard" else set())
            assert changed <= allowed, (key, value, changed)
    for key, bad in (
        ("languages", "fr"),
        ("extra_aspects", "Q"),
        ("voltage_labels", ""),
        ("plc_families", "zz"),
        ("ansi_suffixes", "1"),
        ("wire_number_patterns", 5),
    ):  # one bad ITEM among good ones: the good ones stay
        body = {**_FULL, key: [*_FULL[key], bad]}
        read = DrawingProfile.from_stored_body(body, known_patterns=KNOWN)
        assert getattr(read, key) == getattr(_BASE, key), key
    body = {**_FULL, "classification": {**_FULL["classification"], "cjk_share": "x"}}
    read = DrawingProfile.from_stored_body(body, known_patterns=KNOWN)
    assert (read.classification.min_text_chars, read.classification.garbled_ratio) == (5, 0.2)


def test_inc2_ac_2_a_non_object_or_an_unsupported_schema_is_the_only_refusal() -> None:
    for body in (None, [], "x", 5, 1.5):
        with pytest.raises(InvalidProfile):
            DrawingProfile.from_stored_body(body, known_patterns=KNOWN)  # type: ignore[arg-type]
    for schema in (None, 0, 2, 1.5, "1", True, [1], {}):
        with pytest.raises(InvalidProfile):
            DrawingProfile.from_stored_body({"schema": schema}, known_patterns=KNOWN)
    with pytest.raises(InvalidProfile):
        DrawingProfile.from_stored_body({}, known_patterns=KNOWN)


def test_inc2_ac_2_the_worst_case_is_a_fixed_number_of_reads() -> None:
    big = 1_000_000
    bodies = {
        "bad enums": stored(plc_families=["zz"] * big),
        "bad languages": stored(languages=["zz"] * big),
        "too many labels": stored(voltage_labels=["24V"] * big),
        "every list bad": stored(
            **{k: [None] * 64 for k in ("languages", "plc_families", "extra_aspects",
                                         "voltage_labels", "ansi_suffixes", "wire_number_patterns")}
        ),
        "huge text": stored(voltage_labels=["x" * 20_000_000]),
        "deep": stored(classification={"min_text_chars": [[[[]]] * 1000]}),
        "many unknown keys": stored(**{f"k{i}": i for i in range(big)}),
    }  # fmt: skip
    for name, body in bodies.items():
        started = time.perf_counter()
        DrawingProfile.from_stored_body(body, known_patterns=KNOWN)
        assert time.perf_counter() - started < 3, name


def test_inc2_ac_2_a_bad_item_past_the_millionth_is_still_only_dropped() -> None:
    body = stored(languages=["en"] * 1_000_000 + ["fr"])
    assert DrawingProfile.from_stored_body(body, known_patterns=KNOWN).languages == frozenset(
        {"en"}
    )


# --------------------------------------------------------------------- the repository adapter
def _row(body: Any) -> dict[str, Any]:
    return {
        "id": "v1", "workspace_id": "w1", "project_id": "p1", "document_id": None, "version": 1,
        "source": "user", "body": body, "fingerprint": "f" * 64, "confidence": 0.9,
        "mixed_standards": False, "created_by": None, "created_at": None, "detection": None,
    }  # fmt: skip


@pytest.mark.parametrize(
    "patterns", [{"a": 1}, "sequential", [1, 2], [None], [["x"]], [{"a": 1}], ["sequential", 5]]
)
def test_inc2_ac_2_the_adapter_reads_a_pattern_list_of_any_other_shape(patterns: Any) -> None:
    version = _profile_version(_row(stored(wire_number_patterns=patterns)))  # type: ignore[arg-type]
    assert version.profile.languages == DrawingProfile.default().languages


def test_inc2_ac_2_the_adapter_keeps_a_future_row_and_its_fingerprint_and_rounds_confidence() -> (
    None
):
    row = _row(stored(languages=["zh"], layout={"frame_margin_pt": 60}, a_future=[1]))
    version = _profile_version(row)  # type: ignore[arg-type]
    assert version.fingerprint == "f" * 64  # the stored one, never recomputed from what was read
    assert version.confidence == 0.9 and version.profile.languages == frozenset({"zh"})


@pytest.mark.parametrize("patterns", [None, 5, True, 1.5])
def test_inc2_ac_2_a_row_whose_pattern_list_is_null_or_a_scalar_still_reads(patterns: Any) -> None:
    _profile_version(_row(stored(wire_number_patterns=patterns)))  # type: ignore[arg-type]


@pytest.mark.parametrize("body", [None, [], "x", 5])
def test_inc2_ac_2_a_row_whose_body_is_no_object_raises_only_invalid_profile(body: Any) -> None:
    with pytest.raises(InvalidProfile):
        _profile_version(_row(body))  # type: ignore[arg-type]


# ------------------------------------------------------- the two places that check a proposal
async def _stack_with_proposal(label: str, *, threshold: float = 0.5) -> Any:
    stack = build_stack()
    profile = {"schema": 1, "voltage_labels": [label], "auto_accept_confidence": threshold}
    doc_id, job_id = await _registered(stack, profile=profile)
    await _run(stack, job_id, pdf=_pdf(pages=1, tokens=(*iec(120), *ansi_numbers(120))))
    return stack, doc_id, job_id


async def test_inc2_ac_2_the_happy_path_is_unchanged_events_and_states() -> None:
    stack, doc_id, job_id = await _stack_with_proposal("24V")
    job, document = await _job(stack, job_id), await _doc(stack, doc_id)
    assert job.status is JobStatus.SUCCEEDED and document.profile_state is ProfileState.ACCEPTED
    proposed = stack.outbox.data("electrical.document.profile_proposed.v1")
    assert len(proposed) == 1 and proposed[0]["needs_confirmation"] is False
    assert stack.outbox.types().count("electrical.job.completed.v1") == 1


async def test_inc2_ac_2_the_refusal_leaves_a_waiting_job_one_event_and_no_failure() -> None:
    stack, doc_id, job_id = await _stack_with_proposal("87T")
    job, document = await _job(stack, job_id), await _doc(stack, doc_id)
    assert job.status is JobStatus.AWAITING_CONFIRMATION and job.failure_code is None
    assert document.profile_state is ProfileState.PROPOSED
    assert stack.outbox.types().count("electrical.document.profile_proposed.v1") == 1
    assert "electrical.job.completed.v1" not in stack.outbox.types()
    assert not [t for t in stack.outbox.types() if "failed" in t]
    latest = await stack.profiles.latest(
        stack.ctx, project_id=document.project_id, document_id=doc_id
    )
    assert latest is not None and latest.source.value == "detected"  # the proposal is kept


async def test_inc2_ac_2_a_harmless_proposal_is_confirmed_without_a_body_as_on_master() -> None:
    stack, doc_id, job_id = await _stack_with_proposal("24V", threshold=1.0)  # a person decides
    assert (await _job(stack, job_id)).status is JobStatus.AWAITING_CONFIRMATION
    proposal = await stack.profiles.latest(
        stack.ctx, project_id=(await _doc(stack, doc_id)).project_id, document_id=doc_id
    )
    assert proposal is not None
    stack.outbox.records.clear()
    job = await stack.document_service.confirm_profile(stack.ctx, doc_id, body=None)
    assert job.status is JobStatus.QUEUED
    assert (await _doc(stack, doc_id)).profile_state is ProfileState.CONFIRMED
    assert stack.outbox.types() == ["electrical.job.requested.v1"]
    confirmed = await stack.profiles.latest(
        stack.ctx, project_id=(await _doc(stack, doc_id)).project_id, document_id=doc_id
    )
    assert confirmed is not None and confirmed.source.value == "confirmed"
    assert confirmed.profile == proposal.profile  # the proposal as it was, untouched


async def test_inc2_ac_2_a_refused_confirmation_writes_and_emits_nothing_and_a_retry_works() -> (
    None
):
    stack, doc_id, job_id = await _stack_with_proposal("87T")
    versions = len(stack.profiles.versions) if hasattr(stack.profiles, "versions") else None
    stack.outbox.records.clear()
    for _ in range(2):  # the double submit: the same refusal twice, never a half-write
        with pytest.raises(ValidationError) as caught:
            await stack.document_service.confirm_profile(stack.ctx, doc_id, body=None)
        assert caught.value.code == "electrical.invalid_profile"
        assert str(caught.value.detail).startswith("voltage_labels")
        assert "87T" not in str(caught.value.detail)
    assert stack.outbox.records == []
    assert (await _doc(stack, doc_id)).profile_state is ProfileState.PROPOSED
    assert (await _job(stack, job_id)).status is JobStatus.AWAITING_CONFIRMATION
    if versions is not None:
        assert len(stack.profiles.versions) == versions
    ok = await stack.document_service.confirm_profile(
        stack.ctx, doc_id, body={"schema": 1, "voltage_labels": ["24V"]}
    )
    assert ok.status is JobStatus.QUEUED
    with pytest.raises(ConflictError) as conflict:  # a second confirmation of the same job
        await stack.document_service.confirm_profile(stack.ctx, doc_id, body=None)
    assert conflict.value.code == "electrical.job_conflict"


async def test_inc2_ac_2_another_tenants_document_is_not_found() -> None:
    stack, doc_id, _ = await _stack_with_proposal("87T")
    other = make_ctx("99999999-9999-7999-8999-999999999999")
    with pytest.raises(NotFoundError):
        await stack.document_service.confirm_profile(other, doc_id, body=None)


async def test_inc2_ac_2_the_extra_aspect_check_names_its_own_field_on_confirmation() -> None:
    stack = build_stack()
    doc_id, job_id = await _registered(
        stack, profile={"schema": 1, "extra_aspects": ["&"], "auto_accept_confidence": 1.0}
    )
    await _run(stack, job_id, pdf=_pdf(pages=1, tokens=tuple(iec(120))))
    assert (await _job(stack, job_id)).status is JobStatus.AWAITING_CONFIRMATION

    class _Narrower:  # the packaged rules a later release shrank: "&" is no aspect any more
        def identifier_rules(self) -> IdentifierRules:
            return replace(RULES, extra_aspects=("==",))

    stack.services["documents"]._rules = _Narrower()
    with pytest.raises(ValidationError) as caught:
        await stack.document_service.confirm_profile(stack.ctx, doc_id, body=None)
    assert caught.value.code == "electrical.invalid_profile"
    assert str(caught.value.detail).startswith("extra_aspects")
    assert (await _job(stack, job_id)).status is JobStatus.AWAITING_CONFIRMATION


def test_inc2_ac_2_a_stored_pattern_the_rules_lack_is_named_as_a_pattern() -> None:
    profile = DrawingProfile.from_stored_body(
        stored(wire_number_patterns=["from_a_later_release"]),
        known_patterns=frozenset({"from_a_later_release"}),
    )
    with pytest.raises(InvalidProfile) as caught:
        checked_proposal(_Rules(), profile)
    assert caught.value.path == "wire_number_patterns"


def test_inc2_ac_2_checked_proposal_returns_labels_canonical_and_keeps_the_rest() -> None:
    profile = DrawingProfile.from_body(
        stored(voltage_labels=["+24v", "L1"], languages=["zh"]), known_patterns=KNOWN
    )
    checked = checked_proposal(_Rules(), profile)
    assert checked.languages == profile.languages and len(checked.voltage_labels) == 2
    assert checked.voltage_labels == tuple(sorted(checked.voltage_labels))


# ======================================================================================
# INC2-AC-29: the layering contract, the stdlib floor, the version moves
# ======================================================================================
_SHARED = _ROOT / "src/app/modules/electrical/shared"
_STDLIB = set(__import__("sys").stdlib_module_names)


@pytest.mark.parametrize(
    "name", ["aspects.py", "quantities.py", "deterministic_ids.py", "groups.py"]
)
def test_inc2_ac_29_the_new_shared_modules_import_the_stdlib_and_shared_only(name: str) -> None:
    tree = ast.parse((_SHARED / name).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        modules = (
            [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else []
        )
        for module in modules:
            root = module.split(".")[0]
            assert root in _STDLIB or module.startswith("app.modules.electrical.shared"), (
                name,
                module,
            )


def test_inc2_ac_29_nine_contracts_and_the_wiretwin_floor_have_no_ignore_list() -> None:
    config = (_ROOT / ".importlinter").read_text(encoding="utf-8")
    assert config.count("[importlinter:contract:") == 9
    section = config.split("[importlinter:contract:electrical-contexts]")[1]
    assert "ignore_imports" not in section and "exhaustive = true" in section


def test_inc2_ac_29_the_versions_moved_together() -> None:
    assert (SHARED_VERSION, RULES.version, PIPELINE_VERSION) == ("1.5.0", "1.3.0", "1.3.0")


# ======================================================================================
# Re-check 1: the exact-case unit table, the stored-name reader, the far item index
# ======================================================================================
def test_inc2_ac_1_case_variant_units_in_one_table_never_shadow_each_other() -> None:
    """The loader no longer refuses `v` next to `V`: each entry must then read as itself only."""
    data = _raw()
    data["quantities"]["v"] = {"si": "V", "factor": "1000"}
    data["quantities"]["mV"] = {"si": "V", "factor": "0.001"}
    rules = IdentifierRules.from_mapping(data)
    for text, value, unit in [
        ("5V", "5", "V"),
        ("5v", "5000", "v"),
        ("5mV", "0.005", "mV"),
        ("5kV", "5000", "kV"),
    ]:
        quantity = read_quantity(text, rules)
        assert quantity is not None and (quantity.value_si, quantity.unit) == (value, unit), text
    assert read_quantity("5MV", rules) is None and read_quantity("5mv", rules) is None


@pytest.mark.parametrize(
    ("body", "names"),
    [
        (None, set()),
        ([], set()),
        ("x", set()),
        ({"wire_number_patterns": None}, set()),
        ({"wire_number_patterns": "abc"}, set()),
        ({"wire_number_patterns": {"a": 1}}, set()),
        ({"wire_number_patterns": ["a", 1, None, ["x"], "b"]}, {"a", "b"}),
    ],
)
def test_inc2_ac_2_the_stored_pattern_names_never_raise(body: Any, names: set[str]) -> None:
    assert DrawingProfile.stored_pattern_names(body) == names


@pytest.mark.parametrize("digits", ["9", "999999999", "1000000000", "9" * 40])
def test_inc2_ac_2_a_far_item_index_only_drops_the_field(digits: str) -> None:
    work: dict[str, Any] = {"languages": ["en", "fr"]}
    _drop_stored_field(work, f"languages[{digits}]", True)
    assert "languages" not in work  # out of range or unparsed: the whole field, never an error


def test_inc2_ac_2_every_cross_reference_format_passes_the_proposal_check() -> None:
    profile = DrawingProfile.from_stored_body(stored(), known_patterns=frozenset())
    for fmt in CrossReferenceFormat:
        checked_proposal(_Rules(), replace(profile, cross_reference_format=fmt))
