"""Independent numeric oracles and source-binding checks for synthetic E01."""

from dataclasses import replace
from decimal import Decimal, ROUND_UP, localcontext
from hashlib import sha256
import json

import pytest

from pipeline.contracts import ReceiptFieldName
from pipeline.proposed.contracts import CandidateRole, FeatureSlot
from pipeline.proposed.feature_construction import (
    FeatureSlotValueV0,
    FeatureValueAvailabilityV0,
    FeatureValueReasonV0,
    construct_purchase_date_features_v0,
)
from pipeline.proposed.scoring_core_v0 import (
    SYNTHETIC_SCORING_ARTIFACT_V0,
    SyntheticScoringError,
    _score_slots,
    score_synthetic_purchase_date_v0,
)
from test_proposed_feature_construction_replay_meter_v1 import graph


def _features(*, confidence=0.8, values=("15/10/2026",)):
    with graph(own=False, confidence=confidence, values=values) as (audit, results, _):
        return construct_purchase_date_features_v0(
            operand_audit=audit, constraint_results=results
        )


@pytest.mark.parametrize(("confidence", "expected"), [(0.8, "1.100000"), (None, "0.800000")])
def test_eligible_altered_candidate_scores_with_exact_provenance(confidence, expected):
    features = _features(confidence=confidence)
    before = repr(features)
    original, altered = features.candidate_features
    assert original.candidate.role is CandidateRole.ORIGINAL
    assert altered.candidate.role is CandidateRole.ALTERED
    assert altered.slot_values[0].value == (
        None if confidence is None else Decimal("0.8")
    )
    assert altered.slot_values[2].value == Decimal("0.9")

    result = score_synthetic_purchase_date_v0(
        feature_vector=altered, artifact_bytes=SYNTHETIC_SCORING_ARTIFACT_V0
    )
    assert format(result.raw_score, "f") == expected
    assert result == score_synthetic_purchase_date_v0(feature_vector=altered)
    assert result.artifact_version == "0.1.0"
    assert result.artifact_id == "pantryproof.theta-a.e01.purchase-date.synthetic"
    assert result.feature_vector is altered
    assert result.feature_vector.constraint_result.c0_candidate is original.candidate
    assert result.feature_vector.slot_values is altered.slot_values
    assert result.feature_vector.feature_provenance_refs == altered.feature_provenance_refs
    assert repr(features) == before


@pytest.fixture
def slots():
    return _features(values=()).candidate_features[0].slot_values


def _with_active_values(slots, ocr, lexical):
    values = list(slots)
    for index, value in ((0, ocr), (2, lexical)):
        slot = values[index]
        values[index] = replace(slot, value=Decimal(value))
    return tuple(values)


@pytest.mark.parametrize(("ocr", "lexical", "expected"), [
    ("0.5", "0.5", "0.000000"),
    ("0", "0", "-1.500000"),
    ("1", "1", "1.500000"),
    ("0.5000005", "0.5", "0.000000"),
    ("0.4999995", "0.5", "0.000000"),
    ("0.5000015", "0.5", "0.000002"),
    ("0.4999985", "0.5", "-0.000002"),
    ("1E-400", "0", "-1.500000"),
])
def test_numeric_oracles(slots, ocr, lexical, expected):
    result = _score_slots(
        _with_active_values(slots, ocr, lexical), json.loads(SYNTHETIC_SCORING_ARTIFACT_V0)
    )
    assert format(result, "f") == expected
    assert result.as_tuple().exponent == -6


def test_score_is_independent_of_the_ambient_decimal_context():
    altered = _features().candidate_features[1]
    with localcontext() as ambient:
        ambient.prec = 1
        ambient.rounding = ROUND_UP
        result = score_synthetic_purchase_date_v0(feature_vector=altered)
        assert format(result.raw_score, "f") == "1.100000"
        assert ambient.prec == 1 and ambient.rounding == ROUND_UP


def test_approved_artifact_is_exact_and_alternates_are_refused():
    payload = SYNTHETIC_SCORING_ARTIFACT_V0
    assert len(payload) == 438
    assert sha256(payload).hexdigest() == (
        "9ebc6fbf9c1bea13215dc2cf455eb1bc4193c98ba134ea3e0ba52186da486ce1"
    )
    (vector,) = _features(values=()).candidate_features
    for wrong in (payload + b"\n", payload.replace(b'"intercept":"0"', b'"intercept":"1"'), payload.decode()):
        with pytest.raises(SyntheticScoringError, match="artifact identity"):
            score_synthetic_purchase_date_v0(feature_vector=vector, artifact_bytes=wrong)


@pytest.mark.parametrize("value", [
    True, 0.5, "0.5", Decimal("NaN"), Decimal("Infinity"), Decimal("-0.01"),
    Decimal("1.01"), Decimal("0E+1"), Decimal("1E-401"), Decimal("0." + "1" * 65),
])
def test_invalid_active_values_are_refused(slots, value):
    ocr = replace(slots[0])
    object.__setattr__(ocr, "value", value)
    with pytest.raises(SyntheticScoringError, match="q_o"):
        _score_slots((ocr, *slots[1:]), json.loads(SYNTHETIC_SCORING_ARTIFACT_V0))


def test_active_not_applicable_and_no_active_evidence_are_refused(slots):
    active_na = FeatureSlotValueV0(
        slot=FeatureSlot.OCR_EVIDENCE,
        value="NOT_APPLICABLE",
        availability=FeatureValueAvailabilityV0.NOT_APPLICABLE,
        provenance_references=slots[0].provenance_references,
        reason=FeatureValueReasonV0.PURCHASE_DATE_ARITHMETIC_NOT_APPLICABLE,
    )
    parameters = json.loads(SYNTHETIC_SCORING_ARTIFACT_V0)
    with pytest.raises(SyntheticScoringError, match="cannot be NOT_APPLICABLE"):
        _score_slots((active_na, *slots[1:]), parameters)

    missing = list(slots)
    for index in (0, 2):
        missing[index] = replace(
            missing[index],
            value=None,
            availability=FeatureValueAvailabilityV0.MISSING,
            reason=FeatureValueReasonV0.OCR_CONFIDENCE_MISSING,
        )
    with pytest.raises(SyntheticScoringError, match="No usable active feature"):
        _score_slots(tuple(missing), parameters)


def test_ineligible_candidate_or_detached_source_cannot_receive_a_score():
    features = _features(values=("31/02/2026",))
    (original,) = features.candidate_features
    rejected = features.constraint_results[1]
    with pytest.raises(SyntheticScoringError, match="source-bound FC01"):
        score_synthetic_purchase_date_v0(feature_vector=rejected)
    object.__setattr__(original, "constraint_result", rejected)
    with pytest.raises(SyntheticScoringError, match="source revalidation"):
        score_synthetic_purchase_date_v0(feature_vector=original)


def test_non_purchase_date_and_wrong_slot_order_are_refused(slots):
    vector = _features(values=()).candidate_features[0]
    object.__setattr__(vector.candidate_audit.target_field, "field_name", ReceiptFieldName.STORE_NAME)
    with pytest.raises(SyntheticScoringError, match="only for purchase dates"):
        score_synthetic_purchase_date_v0(feature_vector=vector)

    reordered = (slots[2], slots[1], slots[0], *slots[3:])
    with pytest.raises(SyntheticScoringError, match="slot order"):
        _score_slots(reordered, json.loads(SYNTHETIC_SCORING_ARTIFACT_V0))
