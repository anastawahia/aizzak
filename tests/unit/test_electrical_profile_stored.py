"""INC-2 PR-A (INC2-AC-2): the tolerant reader of a STORED profile body, and the check of a
proposal no client's body checked (F2 S-2 and khaa-14).

A body written by a LATER version must still read here (rolling back one step is always safe),
while a client's body stays strictly validated. Every example is invented."""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any

import pytest

from app.framework.errors import ValidationError
from app.modules.electrical.drawings.adapters.sql_repository import _profile_version
from app.modules.electrical.drawings.application.projects import checked_proposal
from app.modules.electrical.drawings.domain.document import ProfileState
from app.modules.electrical.drawings.domain.errors import InvalidProfile
from app.modules.electrical.drawings.domain.job import JobStatus
from app.modules.electrical.drawings.domain.profile import (
    DeviceFunctionNumbers,
    DrawingProfile,
    SymbolStandard,
)
from tests.unit.support_electrical import build_stack
from tests.unit.test_electrical_f2_profile import _Rules, ansi_numbers, iec
from tests.unit.test_electrical_inspection import _doc, _job, _pdf, _registered, _run

KNOWN = frozenset({"sequential", "page_column", "voltage_based"})


def stored(**fields: Any) -> dict[str, Any]:
    return {"schema": 1, **fields}


# ------------------------------------------------------------------ the tolerant reader (AC-2)
def test_a_body_from_a_later_version_reads_and_keeps_what_it_knows() -> None:
    later = stored(
        languages=["zh"],
        voltage_labels=["24V"],
        wire_number_patterns=["sequential"],
        text_recovery={"max_stroke_pt": 12},  # a group a later version added
        a_future_field=[1, 2, 3],
        classification={"min_text_chars": 7, "a_future_threshold": 0.5},
    )
    read = DrawingProfile.from_stored_body(later, known_patterns=KNOWN)
    assert read.languages == frozenset({"zh"})
    assert read.voltage_labels == ("24V",)
    assert read.wire_number_patterns == ("sequential",)
    assert read.classification.min_text_chars == 7
    assert read == DrawingProfile.from_body(
        stored(
            languages=["zh"],
            voltage_labels=["24V"],
            wire_number_patterns=["sequential"],
            classification={"min_text_chars": 7},
        ),
        known_patterns=KNOWN,
    )


def test_the_client_reader_still_refuses_what_the_stored_reader_ignores() -> None:
    later = stored(a_future_field=1)
    with pytest.raises(InvalidProfile) as caught:
        DrawingProfile.from_body(later, known_patterns=KNOWN)
    assert caught.value.path == "body"  # S-8: the unknown name is not echoed
    with pytest.raises(InvalidProfile):
        DrawingProfile.from_body(
            stored(classification={"a_future_threshold": 1}), known_patterns=KNOWN
        )
    assert DrawingProfile.from_stored_body(later, known_patterns=KNOWN) == DrawingProfile.default()


def test_a_value_this_version_does_not_know_takes_the_fields_default() -> None:
    later = stored(
        symbol_standard="a_future_standard",  # an enum member a later version added
        languages=["zh", "xx"],  # one item it cannot read
        wire_number_patterns=["sequential", "a_future_pattern"],
        classification={"garbled_ratio": 7, "cjk_share": 0.4},  # one threshold out of range
        plc_families=[],  # a list the reader refuses whole
        junction_convention="no_dot",
    )
    read = DrawingProfile.from_stored_body(later, known_patterns=KNOWN)
    assert read.symbol_standard is SymbolStandard.IEC_60617
    assert read.languages == frozenset({"zh"})
    assert read.wire_number_patterns == ("sequential",)
    assert (
        read.classification.garbled_ratio == DrawingProfile.default().classification.garbled_ratio
    )
    assert read.classification.cjk_share == 0.4
    assert read.plc_families == DrawingProfile.default().plc_families
    assert read.junction_convention.value == "no_dot"


def test_a_field_that_depends_on_an_unknown_value_falls_back_with_it() -> None:
    later = stored(symbol_standard="a_future_standard", vendor_library="acme library")
    read = DrawingProfile.from_stored_body(later, known_patterns=KNOWN)
    assert read.symbol_standard is SymbolStandard.IEC_60617 and read.vendor_library is None


@pytest.mark.parametrize("body", [{}, {"schema": 2}, {"schema": "1"}, {"schema": True}])
def test_only_an_unsupported_schema_is_refused(body: dict[str, Any]) -> None:
    with pytest.raises(InvalidProfile) as caught:
        DrawingProfile.from_stored_body(body, known_patterns=KNOWN)
    assert caught.value.path == "schema"


def test_a_body_that_is_not_an_object_is_refused() -> None:
    with pytest.raises(InvalidProfile) as caught:
        DrawingProfile.from_stored_body([1], known_patterns=KNOWN)  # type: ignore[arg-type]
    assert caught.value.path == "body"


@pytest.mark.parametrize(
    "profile",
    [
        DrawingProfile.default(),
        DrawingProfile.from_body(
            stored(
                identifier_convention="gbt_5094",
                languages=["zh"],
                device_function_numbers="ansi",
                ansi_suffixes=["TN", "ZZ"],
                voltage_labels=["24V"],
            ),
            known_patterns=KNOWN,
        ),
    ],
)
def test_what_the_strict_reader_wrote_the_tolerant_reader_reads_back_without_loss(
    profile: DrawingProfile,
) -> None:
    again = DrawingProfile.from_stored_body(profile.to_body(), known_patterns=KNOWN)
    assert again == profile and again.fingerprint() == profile.fingerprint()


def test_a_hostile_body_costs_a_bounded_number_of_reads() -> None:
    hostile = stored(
        wire_number_patterns=["x"] * 20_000,
        languages=["x"] * 20_000,
        extra_aspects=["x"] * 20_000,
        voltage_labels=["x" * 99] * 20_000,
        plc_families=["x"] * 20_000,
    )
    started = time.perf_counter()
    read = DrawingProfile.from_stored_body(hostile, known_patterns=KNOWN)
    assert time.perf_counter() - started < 5
    assert read == DrawingProfile.default()


def test_the_repository_reads_a_stored_row_with_the_tolerant_reader() -> None:
    row = {
        "id": "v1",
        "workspace_id": "w1",
        "project_id": "p1",
        "document_id": None,
        "version": 3,
        "source": "user",
        "body": stored(languages=["zh"], a_future_field={"deep": [1]}),
        "fingerprint": "f" * 64,
        "confidence": None,
        "mixed_standards": False,
        "created_by": None,
        "created_at": None,
        "detection": None,
    }
    version = _profile_version(row)  # type: ignore[arg-type]
    assert version.version == 3 and version.profile.languages == frozenset({"zh"})


# ------------------------------------------------------- a proposal nobody's body checked (khaa-14)
def test_checked_proposal_refuses_a_stored_label_that_the_detected_ansi_would_hide() -> None:
    hiding = DrawingProfile.from_body(
        stored(voltage_labels=["87T"], device_function_numbers="ansi"), known_patterns=KNOWN
    )
    assert hiding.device_function_numbers is DeviceFunctionNumbers.ANSI
    with pytest.raises(InvalidProfile) as caught:
        checked_proposal(_Rules(), hiding)
    assert caught.value.path == "voltage_labels" and "87T" not in str(caught.value)
    fine = DrawingProfile.from_body(
        stored(voltage_labels=["87T"]), known_patterns=KNOWN
    )  # ANSI off: as on master
    assert checked_proposal(_Rules(), fine).voltage_labels == ("87T",)


async def _proposal_over(label: str, *, threshold: float) -> Any:
    """A project whose stored profile holds ``label``, and a drawing whose tokens make the
    detector propose ANSI. Returns (stack, document id, job id) after the inspection ran."""
    stack = build_stack()
    profile = {"schema": 1, "voltage_labels": [label], "auto_accept_confidence": threshold}
    doc_id, job_id = await _registered(stack, profile=profile)
    tokens = (*iec(120), *ansi_numbers(120))  # confidence 0.8, above the 0.5 floor
    await _run(stack, job_id, pdf=_pdf(pages=1, tokens=tokens))
    return stack, doc_id, job_id


async def test_an_automatic_acceptance_is_refused_when_the_proposal_would_hide_a_label() -> None:
    stack, doc_id, job_id = await _proposal_over("87T", threshold=0.5)
    job, document = await _job(stack, job_id), await _doc(stack, doc_id)
    assert (
        job.status is JobStatus.AWAITING_CONFIRMATION
    )  # a person decides; the worker did not fail
    assert document.profile_state is ProfileState.PROPOSED
    proposed = stack.outbox.data("electrical.document.profile_proposed.v1")[0]
    assert proposed["needs_confirmation"] is True
    assert "electrical.job.completed.v1" not in stack.outbox.types()


async def test_the_same_drawing_over_a_harmless_label_is_accepted_automatically() -> None:
    stack, doc_id, job_id = await _proposal_over("24V", threshold=0.5)
    job, document = await _job(stack, job_id), await _doc(stack, doc_id)
    assert job.status is JobStatus.SUCCEEDED and document.profile_state is ProfileState.ACCEPTED
    detected = await stack.profiles.latest(
        stack.ctx, project_id=document.project_id, document_id=doc_id
    )
    assert detected is not None
    assert detected.profile.device_function_numbers is DeviceFunctionNumbers.ANSI


async def test_confirming_the_proposal_without_a_body_is_a_422_naming_voltage_labels() -> None:
    stack, doc_id, job_id = await _proposal_over("87T", threshold=0.5)
    with pytest.raises(ValidationError) as caught:
        await stack.document_service.confirm_profile(stack.ctx, doc_id, body=None)
    assert caught.value.code == "electrical.invalid_profile"
    assert str(caught.value.detail).startswith("voltage_labels")
    # nothing was written: the job still waits, and an EDITED body is accepted
    assert (await _job(stack, job_id)).status is JobStatus.AWAITING_CONFIRMATION
    edited = await stack.document_service.confirm_profile(
        stack.ctx, doc_id, body={"schema": 1, "voltage_labels": ["24V"]}
    )
    assert edited.status is JobStatus.QUEUED


async def test_confirming_without_a_body_stores_the_labels_canonical_as_the_body_path_does() -> (
    None
):
    stack, doc_id, job_id = await _proposal_over("24V", threshold=1.0)  # a person decides
    document = await _doc(stack, doc_id)
    proposal = stack.profiles.rows[-1]
    stack.profiles.rows[-1] = replace(
        proposal, profile=replace(proposal.profile, voltage_labels=("+24v", "l1"))
    )
    await stack.document_service.confirm_profile(stack.ctx, doc_id, body=None)
    confirmed = await stack.profiles.latest(
        stack.ctx, project_id=document.project_id, document_id=doc_id
    )
    assert confirmed is not None and confirmed.source.value == "confirmed"
    assert confirmed.profile.voltage_labels == ("+24V", "L1")  # canonical and sorted
    assert (await _job(stack, job_id)).status is JobStatus.QUEUED
