"""Source-bound synthetic checks for structural scoring preparation."""

from dataclasses import replace
from unittest.mock import patch

import pytest

from pipeline.proposed import scoring_input_preparation as preparation
from pipeline.proposed.contracts import FEATURE_SLOT_ORDER, CandidateRole, FeatureSlot
from pipeline.proposed.feature_construction import (
    FeatureConstructionResultV0,
    FeatureValueAvailabilityV0,
    construct_purchase_date_features_from_readiness_v0,
)
from pipeline.proposed.feature_readiness import inspect_feature_input_readiness
from pipeline.proposed.hard_constraint_contracts_v2 import ConstraintAggregateStateV2
from pipeline.proposed.scoring_codec_v2 import (
    expected_source_snapshot_id,
    scoring_operation_result_v2_from_json_bytes,
    scoring_operation_result_v2_to_json_bytes,
)
from pipeline.proposed.scoring_contracts_v2 import (
    AdmissionStateV2,
    FieldScoringCompletionStateV2,
    ScoreNotApplicableReasonV2,
    ScoreStatusV2,
    ScorerInvocationStateV2,
    ScoringAuditIntegrityError,
)
from pipeline.proposed.scoring_operation_assembly import ScoringOperationDeferredError
from test_proposed_feature_construction_replay_meter_v1 import graph


def _feature_result(**options):
    with graph(own=False, **options) as (audit, results, _):
        readiness = inspect_feature_input_readiness(operand_audit=audit)
        return construct_purchase_date_features_from_readiness_v0(
            operand_audit=audit,
            constraint_results=results,
            input_readiness=readiness,
        )


def test_prepared_source_keeps_exact_seven_slot_data_and_v2_order():
    features = _feature_result(
        confidence=None,
        values=("31/02/2026", "2026-10-25"),
    )
    before = repr(features)
    snapshot = preparation.prepare_scoring_source_snapshot_v2(
        feature_construction_result=features
    )
    second = preparation.prepare_scoring_source_snapshot_v2(
        feature_construction_result=features
    )

    assert snapshot.source_snapshot_id == second.source_snapshot_id
    assert snapshot.source_snapshot_id == expected_source_snapshot_id(snapshot)
    assert snapshot.feature_construction_result is features
    assert snapshot.candidate_audits is features.operand_audit.candidate_audits
    assert snapshot.c0_candidate is features.operand_audit.candidate_audits[0].candidate
    assert snapshot.c0_candidate.role is CandidateRole.ORIGINAL
    assert snapshot.constraint_results is features.constraint_results
    assert snapshot.candidate_features is features.candidate_features
    assert len(snapshot.constraint_results) == 3
    assert len(snapshot.candidate_features) == 2
    eligible = tuple(
        result for result in snapshot.constraint_results
        if result.aggregate_state is ConstraintAggregateStateV2.ELIGIBLE
    )
    for vector, result in zip(snapshot.candidate_features, eligible, strict=True):
        assert vector.candidate is result.candidate
        assert vector.constraint_result is result
        assert vector.theta_a_reference is snapshot.theta_a_reference
        assert vector.feature_slots == FEATURE_SLOT_ORDER
        slots = {slot.slot: slot for slot in vector.slot_values}
        ocr = slots[FeatureSlot.OCR_EVIDENCE]
        arithmetic = slots[FeatureSlot.ARITHMETIC_SUPPORT]
        assert ocr.availability is FeatureValueAvailabilityV0.MISSING
        assert ocr.value is None
        assert ocr.provenance_references
        assert arithmetic.availability is FeatureValueAvailabilityV0.NOT_APPLICABLE
        assert arithmetic.value == "NOT_APPLICABLE"

    assert repr(features) == before


@pytest.mark.parametrize("changes", ["readiness", "theta", "missing_vector", "v2_order"])
def test_invalid_source_is_refused_before_bypass_or_policy_deferral(changes):
    features = _feature_result(values=("31/02/2026", "2026-10-25"))
    if changes == "readiness":
        detached = _feature_result(values=("31/02/2026", "2026-10-25"))
        object.__setattr__(features, "input_readiness", detached.input_readiness)
    elif changes == "theta":
        vector = features.candidate_features[0]
        wrong_theta = replace(vector.theta_a_reference, content_hash="different")
        object.__setattr__(vector, "theta_a_reference", wrong_theta)
    elif changes == "missing_vector":
        object.__setattr__(features, "candidate_features", ())
    else:
        object.__setattr__(features, "constraint_results", features.constraint_results[::-1])

    with pytest.raises(ScoringAuditIntegrityError, match="nested-record revalidation"):
        preparation.assemble_constraint_only_scoring_operation_v0(
            feature_construction_result=features
        )


@pytest.mark.parametrize("value", [None, object.__new__(FeatureConstructionResultV0)])
def test_incomplete_source_gets_typed_integrity_error(value):
    with pytest.raises(ScoringAuditIntegrityError):
        preparation.prepare_scoring_source_snapshot_v2(
            feature_construction_result=value
        )


@pytest.mark.parametrize(
    ("invalid_original", "value", "eligible_role"),
    [
        (False, "31/02/2026", CandidateRole.ORIGINAL),
        (True, "2026-10-25", CandidateRole.ALTERED),
    ],
)
def test_eligible_field_defers_without_assembling_an_audit(
    invalid_original, value, eligible_role
):
    features = _feature_result(invalid_original=invalid_original, values=(value,))
    snapshot = preparation.prepare_scoring_source_snapshot_v2(
        feature_construction_result=features
    )
    assert snapshot.c0_candidate is features.constraint_results[0].c0_candidate
    assert snapshot.c0_candidate.role is CandidateRole.ORIGINAL
    (vector,) = snapshot.candidate_features
    assert vector.candidate.role is eligible_role
    with patch.object(preparation, "assemble_zero_admitted_scoring_operation_v0") as assemble:
        with pytest.raises(ScoringOperationDeferredError, match="pre-score admission"):
            preparation.assemble_constraint_only_scoring_operation_v0(
                feature_construction_result=features
            )
    assemble.assert_not_called()


def test_constraint_only_audit_keeps_c0_and_reports_both_constraint_states():
    features = _feature_result(
        invalid_original=True,
        values=("10/11/2026",),
    )
    before = repr(features)
    assert features.candidate_features == ()
    expected = (
        (
            ConstraintAggregateStateV2.CONSTRAINT_REJECTED,
            AdmissionStateV2.NOT_APPLICABLE_CONSTRAINT_REJECTED,
            ScoreNotApplicableReasonV2.CONSTRAINT_REJECTED,
        ),
        (
            ConstraintAggregateStateV2.CONSTRAINT_UNAVAILABLE,
            AdmissionStateV2.NOT_APPLICABLE_CONSTRAINT_UNAVAILABLE,
            ScoreNotApplicableReasonV2.CONSTRAINT_UNAVAILABLE,
        ),
    )

    operation = preparation.assemble_constraint_only_scoring_operation_v0(
        feature_construction_result=features
    )
    audit = operation.outcome
    assert audit.completion_state is FieldScoringCompletionStateV2.COMPLETE_ZERO_ADMITTED_BYPASS
    assert audit.resolver_invocation is ScorerInvocationStateV2.NOT_INVOKED_ZERO_ADMITTED
    assert audit.resolver_result is audit.trusted_scorer_binding is None
    assert audit.admitted_candidate_ids == ()
    assert audit.admitted_candidate_count == 0
    assert audit.source_snapshot.feature_construction_result is features
    assert audit.candidate_scores[0].candidate is audit.source_snapshot.c0_candidate

    for record, original, states in zip(
        audit.candidate_scores, features.constraint_results, expected, strict=True
    ):
        constraint_state, admission_state, score_reason = states
        assert record.constraint_result is original
        assert record.candidate is original.candidate
        assert original.c0_candidate is audit.source_snapshot.c0_candidate
        assert original.aggregate_state is constraint_state
        assert record.admission.state is admission_state
        assert record.score_status is ScoreStatusV2.NOT_APPLICABLE
        assert record.not_applicable_reason is score_reason
        assert record.feature_vector is record.raw_score is None
        assert record.admission.policy_id is record.admission.policy_version is None
        assert record.admission.evidence_references == ()

    payload = scoring_operation_result_v2_to_json_bytes(operation)
    repeat = preparation.assemble_constraint_only_scoring_operation_v0(
        feature_construction_result=features
    )
    assert scoring_operation_result_v2_to_json_bytes(repeat) == payload
    decoded = scoring_operation_result_v2_from_json_bytes(
        payload, source_snapshot=audit.source_snapshot
    )
    assert decoded == operation
    assert decoded.outcome.source_snapshot is audit.source_snapshot
    assert repr(features) == before
