"""INC-2 PR-A (INC2-AC-1): the shared kernel's additions, on invented examples only.

N-2 (``-X1.14`` is a terminal), the aspect keys (FR-IDX-01), the quantities (DATA-05), the
deterministic identifiers (FR-VEC-07), the wire sequence (khaa-24), the near-miss shape as data
(khaa-13), the opt-in terminal masks (khaa-26) and the ratio followers (khaa-7, khaa-9)."""

from __future__ import annotations

import re
import time
import tomllib
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from importlib import resources
from typing import Any
from uuid import UUID, uuid5

import pytest

from app.modules.electrical.shared import deterministic_ids as ids
from app.modules.electrical.shared.aspects import MAX_ASPECT_KEYS, aspect_keys
from app.modules.electrical.shared.groups import WireSequence, wire_range_members
from app.modules.electrical.shared.kinds import (
    Aspect,
    Convention,
    IdentifierKind,
    ParsedIdentifier,
)
from app.modules.electrical.shared.kks import _outer
from app.modules.electrical.shared.parser import IdentifierParser
from app.modules.electrical.shared.quantities import MAX_QUANTITY_CHARS, Quantity, read_quantity
from app.modules.electrical.shared.ratings import is_ratio_follower
from app.modules.electrical.shared.rules import IdentifierRules, RuleError
from app.modules.electrical.shared.rules.systems import DEFAULT_NEAR_MISS_SHAPE, NearMissShape
from tests.eval.electrical.m04_identifiers import load_rules
from tests.unit.support_electrical_shared import _selection, aspects, fw, parse, parser_for

RULES = load_rules()
_TERMINAL = IdentifierKind.TERMINAL
_RD = IdentifierKind.REFERENCE_DESIGNATION


def _raw() -> dict[str, Any]:
    text = (
        resources.files("app.modules.electrical.shared.rules")
        .joinpath("identifiers.toml")
        .read_text(encoding="utf-8")
    )
    return tomllib.loads(text)


def _mutated(change: Callable[[dict[str, Any]], object]) -> IdentifierRules:
    data = _raw()
    change(data)
    return IdentifierRules.from_mapping(data)


# ------------------------------------------------------------------------------ N-2
@pytest.mark.parametrize(
    ("text", "chain", "point", "keys"),
    [
        ("-X1.14", ["-X1"], "14", ["-X1.14", "X1.14", "X1:14"]),
        ("=A1+P2-X1.14", ["=A1", "+P2", "-X1"], "14", ["=A1+P2-X1.14", "X1:14"]),
        ("-XT1.5", ["-XT1"], "5", ["-XT1.5", "XT1.5", "XT1:5"]),
        ("-X01.14", ["-X01"], "14", ["-X01.14", "X01.14", "X1.14", "X01:14", "X1:14"]),
        (fw("-X1.14"), ["-X1"], "14", ["-X1.14", "X1.14", "X1:14"]),
        ("-X1.٣", ["-X1"], "3", ["-X1.3", "X1.3", "X1:3"]),  # an Arabic-Indic digit folds
    ],
)
def test_inc2_ac_1_a_dot_after_a_strip_written_as_an_aspect_is_a_terminal(
    text: str, chain: list[str], point: str, keys: list[str]
) -> None:
    found = parse(text)
    assert found.kind is _TERMINAL and found.valid and found.issues == ()
    assert aspects(found) == chain and found.connection_point == point
    assert list(found.forms.search_keys) == keys
    assert found.device_class == "terminal_strip"


def test_inc2_ac_1_the_terminal_meets_the_same_terminal_written_with_a_colon() -> None:
    assert "X1:14" in parse("-X1.14").forms.search_keys
    assert "X1:14" in parse("-X1:14").forms.search_keys


@pytest.mark.parametrize(
    "text", ["-K5.A1", "-K5.1", "+P2.1", "-X1.K5", "-X1.14.2", "-X1-14", "-X1.", "-X1.14X7Y8Z9"]
)
def test_inc2_ac_1_the_shapes_next_to_it_keep_their_reading(text: str) -> None:
    found = parse(text)
    assert found.kind is _RD
    assert found.valid == (text == "-X1-14")  # only the dash is a valid designation


def test_inc2_ac_1_n2_changes_the_plain_terminal_only_not_the_bridge() -> None:
    # the owner decided the dot of a terminal; a bridge with such a left side stays as it was
    assert PARSER_DEFAULT.parse("-X1.1~2") is None
    assert PARSER_DEFAULT.parse("-X1:1~2") is not None  # and the colon form still bridges


PARSER_DEFAULT = IdentifierParser(RULES)


def test_inc2_ac_1_n2_is_linear_on_hostile_text() -> None:
    started = time.perf_counter()
    for text in ("-X1." + "9" * 150, "-X1" + ".1" * 90, "=A1+" * 40 + "-X1.14", "-X1." + "٣" * 150):
        PARSER_DEFAULT.parse(text)
    assert PARSER_DEFAULT.parse("-X1." + "9" * 5000) is None  # longer than the text bound
    assert time.perf_counter() - started < 1


# ------------------------------------------------------------------------ aspect keys
def _chain(*codes: str) -> list[Aspect]:
    return [Aspect(code[0], code[1:]) for code in codes]


def test_aspect_keys_are_the_aspects_then_the_prefix_runs() -> None:
    assert aspect_keys(_chain("=A1", "+P2", "-K5")) == (
        "=A1",
        "+P2",
        "-K5",
        "=A1+P2",
        "=A1+P2-K5",
    )
    assert aspect_keys(_chain("-K5")) == ("-K5",)
    assert aspect_keys([]) == ()


def test_aspect_keys_are_deduplicated_and_bounded() -> None:
    assert aspect_keys(_chain("-K5", "-K5")) == ("-K5", "-K5-K5")
    long = _chain(*(f"-K{i}" for i in range(1, 60)))
    keys = aspect_keys(long)
    assert len(keys) == MAX_ASPECT_KEYS == 16 and len(set(keys)) == 16
    assert keys[:3] == ("-K1", "-K2", "-K3")


def test_aspect_keys_of_a_parsed_designation_find_the_chain() -> None:
    found = parse("==PLANT=A1++SITE+P2-K5")
    keys = aspect_keys(found.aspects)
    assert {"==PLANT", "=A1", "++SITE", "+P2", "-K5"} <= set(keys)
    assert "==PLANT=A1" in keys and keys[-1] == "==PLANT=A1++SITE+P2-K5"


# ------------------------------------------------------------------------- quantities
@pytest.mark.parametrize(
    ("text", "value", "si", "unit"),
    [
        ("24kV", "24000", "V", "kV"),
        ("0.5kV", "500", "V", "kV"),
        ("7.5 mA", "0.0075", "A", "mA"),
        ("0.001mA", "0.000001", "A", "mA"),
        ("50Hz", "50", "Hz", "Hz"),
        ("30VA", "30", "VA", "VA"),
        ("2.5MVA", "2500000", "VA", "MVA"),
        ("0kV", "0", "V", "kV"),
        ("999999.999kV", "999999999", "V", "kV"),
        ("3PH", "3", "PH", "PH"),
        (fw("24kV"), "24000", "V", "kV"),
        ("٢٤kV", "24000", "V", "kV"),
    ],
)
def test_inc2_ac_1_a_quantity_keeps_its_unit_and_gets_an_si_value(
    text: str, value: str, si: str, unit: str
) -> None:
    assert read_quantity(text, RULES) == Quantity(text, value, si, unit)


@pytest.mark.parametrize(
    "text",
    [
        *[
            "24",
            "kV",
            "24 xyz",
            "-24V",
            "+24V",
            "1e3V",
            "7-29kV",
            "1,5kV",
            "9999999V",
            "24kVA2",
            "24KV",
        ],
        *["", "1" * 40 + "V", "9" * 7 + "V", "0.1234kV", "1.kV"],
    ],
)
def test_inc2_ac_1_what_is_no_single_quantity_is_none(text: str) -> None:
    assert read_quantity(text, RULES) is None


def test_inc2_ac_1_a_quantity_text_is_bounded_before_it_is_folded() -> None:
    assert read_quantity("1" * (MAX_QUANTITY_CHARS + 1) + "V", RULES) is None
    started = time.perf_counter()
    assert read_quantity(chr(0x661) * 100_000 + "V", RULES) is None
    assert time.perf_counter() - started < 0.5


def test_inc2_ac_1_the_si_value_is_plain_decimal_text_never_an_exponent() -> None:
    for text in ("0.001mA", "999999.999MVA", "0.001kV", "100000kV"):
        found = read_quantity(text, RULES)
        assert found is not None and re.fullmatch(r"\d+(?:\.\d+)?", found.value_si), text
        assert Decimal(found.value_si) >= 0


def test_inc2_ac_1_the_quantities_are_a_superset_of_the_rating_units() -> None:
    assert set(RULES.ratings.units) <= set(RULES.quantities.units)
    for unit in RULES.ratings.units:
        assert read_quantity(f"2{unit}", RULES) is not None, unit


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(quantities={}),
        lambda d: d["quantities"].update(V={"si": "V"}),
        lambda d: d["quantities"].update(V={"si": "V", "factor": 1}),
        lambda d: d["quantities"].update(V={"si": "V", "factor": "1e3"}),
        lambda d: d["quantities"].update(V={"si": "V", "factor": "0"}),
        lambda d: d["quantities"].update(V={"si": "V", "factor": "-1"}),
        lambda d: d["quantities"].update(V={"si": "V", "factor": "1" * 10}),
        lambda d: d["quantities"].update(V={"si": "volts and more", "factor": "1"}),
        lambda d: d["quantities"].update(V={"si": "V", "factor": "1", "extra": 1}),
        lambda d: d["quantities"].update(**{"1V": {"si": "V", "factor": "1"}}),
        lambda d: d["quantities"].update(V="1"),
    ],
)
def test_inc2_ac_1_a_bad_quantities_table_is_a_rule_error(
    change: Callable[[dict[str, Any]], object],
) -> None:
    with pytest.raises(RuleError):
        _mutated(change)


# --------------------------------------------------------------------- deterministic ids
def test_fr_vec_07_the_namespace_is_fixed_and_the_golden_outputs_are_pinned() -> None:
    assert UUID("2aca9eb2-eb8c-4e6a-aa36-6c76d50f5c13") == ids.WIRETWIN_NAMESPACE
    golden = {
        "primitive": ids.primitive_id("file-1", 3, 14, 2),
        "text": ids.text_id("file-1", 3, "vector", 9, "1.3.0"),
        "evidence": ids.evidence_id("file-1", 3, "vector", "t1,t2", "1.3.0", "none"),
        "occurrence": ids.occurrence_id("file-1", 3, "t1", "terminal", "X1:14", 0),
        "region": ids.region_id("file-1", 3, "frame", 0),
    }
    assert golden == GOLDEN


GOLDEN = {  # computed once by the first build; a change here is a change of every stored id
    "primitive": "3d606772-1de3-507c-bb00-2d43db33007d",
    "text": "132c67c2-3d8a-568b-bb54-947b7838f787",
    "evidence": "fbdc2a67-3a86-5c20-8fcf-761618602edc",
    "occurrence": "cea4bc22-ee00-5bbc-8e80-3239c322493a",
    "region": "d5e57f8d-34bb-5367-bc5d-1a4cdea88c3a",
}


def test_fr_vec_07_an_id_is_a_uuid5_of_its_tagged_inputs_in_the_one_namespace() -> None:
    name = "\x1f".join(("primitive", "file-1", "3", "14", "2"))
    assert ids.primitive_id("file-1", 3, 14, 2) == str(uuid5(ids.WIRETWIN_NAMESPACE, name))
    assert UUID(ids.region_id("f", 1, "frame", 0)).version == 5


def test_fr_vec_07_the_same_inputs_give_the_same_id_and_any_input_changes_it() -> None:
    base = ids.text_id("file-1", 3, "vector", 9, "1.3.0")
    assert base == ids.text_id("file-1", 3, "vector", 9, "1.3.0")
    others = {
        ids.text_id("file-2", 3, "vector", 9, "1.3.0"),
        ids.text_id("file-1", 4, "vector", 9, "1.3.0"),
        ids.text_id("file-1", 3, "line", 9, "1.3.0"),
        ids.text_id("file-1", 3, "vector", 10, "1.3.0"),
        ids.text_id("file-1", 3, "vector", 9, "2.0.0"),  # another pipeline, another text id
    }
    assert base not in others and len(others) == 5
    assert ids.evidence_id("f", 1, "m", "r", "p", "e1") != ids.evidence_id(
        "f", 1, "m", "r", "p", "e2"
    )


def test_fr_vec_07_ids_of_different_kinds_never_collide() -> None:
    assert ids.primitive_id("f", 1, 2, 3) != ids.region_id("f", 1, "2", 3)
    assert ids.text_id("f", 1, "m", 2, "p") != ids.occurrence_id("f", 1, "m", "2", "p", 0)


@pytest.mark.parametrize(
    "call",
    [
        lambda: ids.primitive_id("a\x1fb", 1, 1, 1),
        lambda: ids.region_id("f", 1, "a\x1fb", 1),
        lambda: ids.primitive_id("f", -1, 1, 1),
        lambda: ids.primitive_id("f", True, 1, 1),
        lambda: ids.primitive_id("f", 1, 2**31, 1),
        lambda: ids.primitive_id(5, 1, 1, 1),  # type: ignore[arg-type]
        lambda: ids.primitive_id("f", "1", 1, 1),  # type: ignore[arg-type]
    ],
)
def test_fr_vec_07_a_bad_input_is_refused_never_blurred(call: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        call()


def test_fr_vec_07_the_joined_fields_cannot_blur_into_each_other() -> None:
    assert ids.region_id("a", 1, "bc", 1) != ids.region_id("ab", 1, "c", 1)


# ----------------------------------------------------------------------- wire sequence
_LETTER_FAST = WireSequence(("Y", "Z"), 38, 43, "letter")
_NUMBER_FAST = WireSequence(("Y", "Z"), 38, 43, "number")


def test_khaa_24_the_letter_changes_first() -> None:
    members, too_many = wire_range_members("38Y", "40Z", _LETTER_FAST, 64) or ((), True)
    assert not too_many
    assert members == ("38Y", "38Z", "39Y", "39Z", "40Y", "40Z")


def test_khaa_24_the_number_changes_first() -> None:
    got = wire_range_members("42Y", "40Z", _NUMBER_FAST, 64)
    assert got is not None and got[0] == (
        "42Y",
        "43Y",
        "38Z",
        "39Z",
        "40Z",
    )


def test_khaa_24_the_whole_sequence_and_the_member_cap() -> None:
    whole = wire_range_members("38Y", "43Z", _LETTER_FAST, 64)
    assert whole is not None and len(whole[0]) == 12 and whole[1] is False
    assert wire_range_members("38Y", "43Z", _LETTER_FAST, 11) == ((), True)
    assert wire_range_members("38Y", "43Z", _LETTER_FAST, 12) == (whole[0], False)
    huge = WireSequence(tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ"), 1, 999, "letter")
    started = time.perf_counter()
    assert wire_range_members("1A", "999Z", huge, 64) == ((), True)  # nothing is generated
    assert time.perf_counter() - started < 0.1


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("43Z", "38Y"),  # right is before left
        ("38Y", "38Y"),  # not after
        ("38Y", "38X"),  # a letter the sequence does not list
        ("37Y", "40Z"),  # a number it does not cover
        ("38Y", "44Z"),
        ("38", "40Z"),  # no letter
        ("Y38", "40Z"),
        ("38YY", "40Z"),
        ("1038Y", "40Z"),  # four digits
        ("38y", "40Z"),  # canonical text is upper-case
        ("38Y", ""),
        ("٣٨Y", "40Z"),  # not folded here: the parser folds first
    ],
)
def test_khaa_24_what_is_not_on_the_sequence_is_none(left: str, right: str) -> None:
    assert wire_range_members(left, right, _LETTER_FAST, 64) is None


def test_khaa_24_members_keep_the_width_of_the_first_number() -> None:
    seq = WireSequence(("A", "B"), 1, 12, "letter")
    got = wire_range_members("08A", "10B", seq, 64)
    assert got is not None and got[0] == ("08A", "08B", "09A", "09B", "10A", "10B")


def _sequence_parser(sequence: WireSequence | None, *patterns: str) -> IdentifierParser:
    return parser_for(Convention.IEC_81346, wire_sequence=sequence, wire_number_patterns=patterns)


def _members(found: ParsedIdentifier) -> list[str]:
    assert found.group is not None
    return [m.text for m in found.group.members]


def test_inc2_ac_1_with_a_sequence_the_parser_expands_the_range_in_the_vendors_order() -> None:
    found = _sequence_parser(_LETTER_FAST, "digits_letter").parse("38Y-43Z")
    assert found is not None and found.kind is IdentifierKind.IDENTIFIER_GROUP and found.valid
    assert _members(found) == [
        "38Y", "38Z", "39Y", "39Z", "40Y", "40Z", "41Y", "41Z", "42Y", "42Z", "43Y", "43Z",
    ]  # fmt: skip
    assert all(m.identifier is not None for m in found.group.members)  # type: ignore[union-attr]


def test_inc2_ac_1_the_sequence_is_tried_before_the_one_letter_rule() -> None:
    plain = _sequence_parser(None, "digits_letter").parse("38Y-40Y")
    wired = _sequence_parser(_LETTER_FAST, "digits_letter").parse("38Y-40Y")
    assert plain is not None and _members(plain) == ["38Y", "39Y", "40Y"]
    assert wired is not None and _members(wired) == ["38Y", "38Z", "39Y", "39Z", "40Y"]


def test_inc2_ac_1_without_a_sequence_the_range_stays_as_before() -> None:
    assert _sequence_parser(None, "digits_letter").parse("38Y-43Z") is None
    assert PARSER_DEFAULT.parse("38Y-43Z") is None


def test_inc2_ac_1_a_wire_range_over_the_cap_is_flagged_and_expands_nothing() -> None:
    tight = replace(RULES, groups=replace(RULES.groups, max_members=4)).narrowed(
        _selection(wire_sequence=_LETTER_FAST, wire_number_patterns=("digits_letter",))
    )
    found = IdentifierParser(tight).parse("38Y-43Z")
    assert found is not None and found.group is not None
    assert found.group.members == () and "group.too_many_members" in found.issues


def test_inc2_ac_1_members_that_are_not_wires_are_reported_unreadable() -> None:
    found = _sequence_parser(_LETTER_FAST).parse("38Y-43Z")  # no wire pattern named
    assert found is not None and not found.valid and "group.member_unreadable" in found.issues


@pytest.mark.parametrize(
    "bad",
    [
        WireSequence((), 1, 2, "letter"),
        WireSequence(("A", "A"), 1, 2, "letter"),
        WireSequence(("a",), 1, 2, "letter"),
        WireSequence(("AB",), 1, 2, "letter"),
        WireSequence((*"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "A"), 1, 2, "letter"),
        WireSequence(("A",), 0, 2, "letter"),
        WireSequence(("A",), 3, 2, "letter"),
        WireSequence(("A",), 1, 1000, "letter"),
        WireSequence(("A",), 1, 2, "both"),  # type: ignore[arg-type]
    ],
)
def test_inc2_ac_1_a_bad_sequence_is_a_rule_error_that_echoes_nothing(
    bad: WireSequence,
) -> None:
    with pytest.raises(RuleError) as caught:
        RULES.narrowed(_selection(wire_sequence=bad))
    assert "ZZZ" not in str(caught.value)


def test_inc2_ac_1_a_selection_without_a_sequence_keeps_the_ones_the_rules_carry() -> None:
    carried = RULES.narrowed(_selection(wire_sequence=_LETTER_FAST))
    assert carried.narrowed(_selection()).wire_sequence == _LETTER_FAST
    assert RULES.wire_sequence is None


# ------------------------------------------------------------------ near-miss shape
_OLD_OUTER = re.compile(r"\d{1,3}[A-Z]{1,4}\d{1,3}(?:[A-Z]{1,3}\d{1,4}[A-Z]?){0,3}", re.ASCII)


def test_khaa_13_the_packaged_shape_is_the_value_of_inc_1() -> None:
    assert RULES.kks.near_miss_shape == DEFAULT_NEAR_MISS_SHAPE
    assert (
        NearMissShape(
            (("N", 1, 3), ("A", 1, 4), ("N", 1, 3)), (("A", 1, 3), ("N", 1, 4), ("A", 0, 1)), 3
        )
        == DEFAULT_NEAR_MISS_SHAPE
    )


def test_khaa_13_the_built_pattern_reads_every_text_as_the_old_constant_did() -> None:
    built = _outer(DEFAULT_NEAR_MISS_SHAPE)
    samples = [
        "20XYZ10AB12", "20XYZ10", "2X1", "20XYZ10AB123CD45", "20XYZ10AB123C", "1234XYZ10",
        "20XYZZZZZ10", "20XYZ1000", "20XYZ10A", "20XYZ10AB12CD34EF56GH78", "", "XYZ", "20",
        "20XYZ10AB12CD34EF56GH78IJ90", "9A9", "99AAAA999AAA9999A", "99AAAA999AAA9999AB",
    ]  # fmt: skip
    for text in samples:
        assert (built.fullmatch(text) is not None) == (_OLD_OUTER.fullmatch(text) is not None), text


def test_khaa_13_a_data_change_of_the_shape_changes_the_near_miss_reading() -> None:
    def no_tail(data: dict[str, Any]) -> None:
        data["kks"]["near_miss_shape"]["tail_max"] = 0

    selection = _selection(conventions={Convention.KKS})
    narrow = IdentifierParser(_mutated(no_tail).narrowed(selection))
    wide = IdentifierParser(RULES.narrowed(selection))
    text = "20XYZ10AB12"  # an equipment part with two digits where the structure wants three
    reading = wide.parse(text)
    assert reading is not None and not reading.valid and reading.kind is IdentifierKind.KKS_TAG
    assert narrow.parse(text) is None  # outside the narrower outer shape: no reading at all


@pytest.mark.parametrize(
    "shape",
    [
        {"head": [], "tail": ["A1-1"], "tail_max": 1},
        {"head": ["N1-3"], "tail": [], "tail_max": 1},
        {"head": ["N1-3"] * 7, "tail": ["A1-1"], "tail_max": 1},
        {"head": ["X1-3"], "tail": ["A1-1"], "tail_max": 1},
        {"head": ["N3-1"], "tail": ["A1-1"], "tail_max": 1},
        {"head": ["N1-9"], "tail": ["A1-1"], "tail_max": 1},
        {"head": ["N0-0"], "tail": ["A1-1"], "tail_max": 1},
        {"head": ["N1-3"], "tail": ["A1-1"], "tail_max": 5},
        {"head": ["N1-3"], "tail": ["A1-1"], "tail_max": -1},
        {"head": ["N1-3"], "tail": ["A1-1"]},
        {"head": ["N1-3"], "tail": ["A1-1"], "tail_max": 1, "other": 1},
        {"head": [1], "tail": ["A1-1"], "tail_max": 1},
        {"head": "N1-3", "tail": ["A1-1"], "tail_max": 1},
        {"head": ["N1-3)(+"], "tail": ["A1-1"], "tail_max": 1},  # a pattern is never a run
    ],
)
def test_khaa_13_a_bad_shape_is_a_rule_error(shape: dict[str, Any]) -> None:
    with pytest.raises(RuleError):
        _mutated(lambda d: d["kks"].update(near_miss_shape=shape))


def test_khaa_13_the_key_is_required_like_its_siblings() -> None:
    with pytest.raises(RuleError):
        _mutated(lambda d: d["kks"].pop("near_miss_shape"))


# ------------------------------------------------------------------ opt-in terminal masks
_MASK = "digit_two_letters_two_digits"


def test_khaa_26_a_mask_reads_nothing_unless_a_profile_names_it() -> None:
    assert RULES.terminal_masks == () and _MASK in RULES.terminal_masks_opt_in
    unnamed = PARSER_DEFAULT.parse("1AB12")
    assert unnamed is None or unnamed.kind is not _TERMINAL
    named = parser_for(Convention.IEC_81346, terminal_patterns=(_MASK,))
    found = named.parse("1AB12")
    assert found is not None and found.kind is _TERMINAL and found.valid
    assert found.connection_point == "12" and "1AB:12" in found.forms.search_keys
    assert found.convention is Convention.IEC_81346 and found.device_class == "terminal_strip"


def test_khaa_26_a_named_mask_reads_only_its_own_shape() -> None:
    named = parser_for(Convention.IEC_81346, terminal_patterns=(_MASK,))
    for text in ("1AB1", "1AB123", "AB112", "1A12", "1AB-12", "1ab12X"):
        found = named.parse(text)
        assert found is None or found.kind is not _TERMINAL, text


def test_khaa_26_naming_a_mask_changes_no_other_reading() -> None:
    plain = parser_for(Convention.IEC_81346)
    named = parser_for(Convention.IEC_81346, terminal_patterns=(_MASK,))
    for text in ("-X1:14", "X1.14", "-X1.14", "KM1", "12", "20XYZ10AB123", "X7:41,42", "1XT-5"):
        assert repr(plain.parse(text)) == repr(named.parse(text)), text


def test_khaa_26_an_unknown_mask_name_is_a_rule_error() -> None:
    with pytest.raises(RuleError):
        RULES.narrowed(_selection(terminal_patterns=("no_such_mask",)))


@pytest.mark.parametrize(
    "entry",
    [
        {"strip": "NAA", "point": ""},
        {"strip": "", "point": "NN"},
        {"strip": "N" * 7, "point": "NN"},
        {"strip": "NAA", "point": "N" * 7},
        {"strip": "NAx", "point": "NN"},
        {"strip": "N.*", "point": "NN"},
        {"strip": "NAA", "point": "NN", "separator": ":"},
        {"strip": "NAA", "point": "NN", "separator": "--"},
        {"strip": "NAA", "point": "NN", "other": 1},
        {"strip": "NAA"},
        "NAANN",
    ],
)
def test_khaa_26_a_bad_mask_is_a_rule_error(entry: Any) -> None:
    with pytest.raises(RuleError):
        _mutated(lambda d: d.update(terminals_opt_in={"bad_mask": entry}))


def test_khaa_26_masks_are_bounded_in_number_and_named_like_the_others() -> None:
    many = {f"m{chr(97 + i)}": {"strip": "NA", "point": "N"} for i in range(17)}
    with pytest.raises(RuleError):
        _mutated(lambda d: d.update(terminals_opt_in=many))
    with pytest.raises(RuleError):
        _mutated(lambda d: d.update(terminals_opt_in={"Bad Name": {"strip": "NA", "point": "N"}}))


def test_khaa_26_a_separator_mask_is_read_with_its_separator() -> None:
    rules = _mutated(
        lambda d: d.update(
            terminals_opt_in={"dashed": {"strip": "AAN", "separator": "-", "point": "NN"}}
        )
    )
    parser = IdentifierParser(rules.narrowed(_selection(terminal_patterns=("dashed",))))
    found = parser.parse("AB1-23")
    assert found is not None and found.kind is _TERMINAL and found.connection_point == "23"


# ------------------------------------------------------------------- ratio followers
@pytest.mark.parametrize("text", ["5P20", "10P10", "0.5", "0.2S", "9.9", "30VA", "30va", "2.5VA"])
def test_khaa_7_the_shapes_that_follow_a_ratio_are_recognised(text: str) -> None:
    assert is_ratio_follower(text, RULES)


@pytest.mark.parametrize(
    "text",
    ["", "12", "VA", "5P", "P20", "100P20", "1.5kV", "30kVA", "A1", "KM1", "5P20X", "x" * 40],
)
def test_khaa_7_other_text_is_no_follower(text: str) -> None:
    assert not is_ratio_follower(text, RULES)


def test_khaa_7_only_the_shapes_the_rules_name_count() -> None:
    only_burden = _mutated(lambda d: d["ratings"].update(ratio_followers=["burden"]))
    assert is_ratio_follower("30VA", only_burden) and not is_ratio_follower("5P20", only_burden)
    none = _mutated(lambda d: d["ratings"].update(ratio_followers=[]))
    assert not is_ratio_follower("30VA", none)


@pytest.mark.parametrize("names", [["unknown_shape"], ["burden", "burden"], "burden", [1]])
def test_khaa_7_a_bad_follower_list_is_a_rule_error(names: Any) -> None:
    with pytest.raises(RuleError):
        _mutated(lambda d: d["ratings"].update(ratio_followers=names))


# --------------------------------------------------------------------- range words
def test_khaa_24_the_range_words_are_data_of_the_rules() -> None:
    assert RULES.groups.range_words == frozenset({"to", "至", "~"})
    assert _mutated(lambda d: d["groups"].update(range_words=[])).groups.range_words == frozenset()
    for bad in (["a b"], ["x1"], ["toolong"], [""], ["to", "to"], "to", [1], ["to"] * 9):
        with pytest.raises(RuleError):
            _mutated(lambda d, bad=bad: d["groups"].update(range_words=bad))


# ------------------------------------------------- near-miss shape: no super-linear pattern
def _shape(head: list[str], tail: list[str], tail_max: int) -> dict[str, Any]:
    return {"head": head, "tail": tail, "tail_max": tail_max}


@pytest.mark.parametrize(
    "shape",
    [
        _shape(["A0-8"], ["A0-8"] * 6, 4),  # the reviewer's CWE-1333 shape
        _shape(["A0-8"] * 6, ["A0-8"] * 6, 4),
        _shape(["N1-3", "N1-3"], ["A1-3"], 1),  # adjacent in the head
        _shape(["N1-3"], ["A1-3", "A1-3"], 1),  # adjacent in the tail
        _shape(["N1-3", "A1-4"], ["A1-3", "N1-4"], 2),  # the head ends where the tail begins
        _shape(["N1-3"], ["A1-3", "N1-4", "A1-2"], 2),  # the tail wraps into itself (A, then A)
        _shape(["A1-3"], ["N1-2", "A1-2", "N0-2", "A1-2"], 1),  # only an optional run between
        _shape(["N1-3", "A1-4", "N1-3"], ["A1-3", "N1-4", "A0-2"], 3),  # single position: 2 max
        _shape(["A0-1", "A1-3", "N1-3"], ["A0-1", "A1-3", "N1-4"], 3),  # two exception boundaries
    ],
)
def test_cwe_1333_a_shape_that_could_backtrack_badly_is_refused_by_the_loader(
    shape: dict[str, Any],
) -> None:
    with pytest.raises(RuleError):
        _mutated(lambda d: d["kks"].update(near_miss_shape=shape))


def test_cwe_1333_the_packaged_shape_and_its_single_position_exception_are_accepted() -> None:
    assert RULES.kks.near_miss_shape == DEFAULT_NEAR_MISS_SHAPE
    ok = _shape(["N1-3", "A1-4", "N1-3"], ["A1-3", "N1-4", "A0-1"], 4)
    assert _mutated(lambda d: d["kks"].update(near_miss_shape=ok)).kks.near_miss_shape.tail_max == 4


def test_cwe_1333_the_worst_accepted_shape_is_fast_on_an_adversarial_token() -> None:
    worst = _shape(["N1-8", "A1-8", "N1-8"], ["A1-8", "N1-8", "A0-1"], 4)
    shape = _mutated(lambda d: d["kks"].update(near_miss_shape=worst)).kks.near_miss_shape
    pattern = _outer(shape)
    for token in (
        "1" + "A" * 3999,
        "1A1" + "A1" * 1998 + "!",
        "1A1" + "A1A" * 1300 + "!",
        "11A" * 1300 + "A",
        "1A1A1A1" * 570 + "!",
    ):
        started = time.perf_counter()
        pattern.fullmatch(token)
        assert time.perf_counter() - started < 0.05, token[:12]
    packaged = _outer(DEFAULT_NEAR_MISS_SHAPE)
    started = time.perf_counter()
    packaged.fullmatch("1A1" + "AA1A" * 1000 + "!")
    assert time.perf_counter() - started < 0.05
