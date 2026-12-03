"""Purchase-date decisions over real B2, candidate, D1, D3, and FC01 stages."""

import pytest

from pipeline.contracts import ReceiptFieldName
from pipeline.proposed.backend_observational_path import _execute_purchase_date_observational_graph_v0
from pipeline.proposed.candidate_limiting import CandidateLimitingConfigurationV0
from pipeline.proposed.candidate_ranking import CandidateRankingConfigurationV0
from pipeline.proposed.contracts import CandidateSourceKind, SourceCharacterSpanV1
from pipeline.proposed.feature_construction import construct_purchase_date_features_v0
from pipeline.proposed.hard_constraint_contracts_v2 import ConstraintAggregateStateV2
from pipeline.proposed.purchase_date_calendar_validity import PURCHASE_DATE_GRAMMAR_REFERENCE
from pipeline.proposed.purchase_date_recommendation_v0 import (
    PurchaseDateRecommendationReasonV0 as Reason,
    PurchaseDateRecommendationStatusV0 as Status,
    recommend_purchase_date_v0,
)
from pipeline.proposed.scoring_core_v0 import score_synthetic_purchase_date_v0
import test_proposed_backend_integration as integration_fixtures
import test_proposed_backend_observational_path as graph_fixtures
from test_proposed_hard_constraint_operands import _LayoutCandidateFixture
from test_proposed_purchase_date_source_discovery_v1 import _profile


def _graph(
    *, original="2026-10-14", anchor_bodies=("2026-10-15",), seeds=(), candidate_limit=4,
):
    # B2 sees the purchase-date region on a line starting with REFERENCE and
    # extracts the standalone value. D1 sees the original individual regions.
    token_specs = [
        ("store", "TEST MART", 10, 0, 120),
        ("automatic-date", original, 10, 20, 120),
        ("item", "MILK 2 3.00 6.00", 10, 99, 250),
        ("total", "TOTAL 6.00", 140, 120, 110),
        ("footer-date", "2026-10-17", 10, 145, 120),
    ]
    bodies = {"automatic-date": original, "footer-date": "2026-10-17"}
    for index, body in enumerate(anchor_bodies):
        top = 38 + 18 * index
        token_id = f"printed-date-{index}"
        token_specs.extend((
            (f"prefix-{index}", "REFERENCE", 10, top, 74),
            (token_id, f"PURCHASE DATE: {body}", 85, top, 230),
        ))
        bodies[token_id] = body
    fixture = _LayoutCandidateFixture("date-recommendation", tuple(token_specs))
    adapter, method = fixture.adapter_and_method(ReceiptFieldName.PURCHASE_DATE)
    assert method.original_b2_field.value == original
    source = adapter.original_b2_result.receipt_output.source_evidence
    texts = {token.token_id: token.original_text for token in source.tokens}
    test_seeds = []
    for index, (value, token_id) in enumerate(seeds):
        # Supply the existing D2 test intake with independently specified
        # candidates and exact OCR spans. This does not simulate D1->D2 intake.
        body = bodies[token_id]
        start = texts[token_id].rindex(body)
        test_seeds.append(fixture.seed(
            method, suffix=f"recommendation-{index}",
            source_kind=CandidateSourceKind.SOURCE_TOKEN_OR_NEIGHBOUR,
            proposed_value=value,
            spans=(SourceCharacterSpanV1(token_id, start, start + len(body), body),),
        ))
    if test_seeds:
        adapter, method = fixture.with_seeds(adapter, method, tuple(test_seeds))

    suspicion = integration_fixtures.ProposedBackendIntegrationTests.suspicion(method)
    theta = suspicion.theta_a_ref
    audit, constraints = _execute_purchase_date_observational_graph_v0(
        adapter_result=adapter,
        suspicion_result=suspicion,
        ranking_configuration=CandidateRankingConfigurationV0(theta_a_ref=theta),
        limiting_configuration=CandidateLimitingConfigurationV0(
            theta_a_ref=theta, candidate_limit=candidate_limit,
            fixture_reference="synthetic:purchase-date-recommendation-test",
        ),
        rule_profile_reference=graph_fixtures.ProposedBackendObservationalPathTests.profile(theta),
        grammar_reference=PURCHASE_DATE_GRAMMAR_REFERENCE,
    )
    features = construct_purchase_date_features_v0(operand_audit=audit, constraint_results=constraints)
    return features, _profile(theta), source


def test_anchored_alternative_beats_calendar_valid_wrong_original():
    # The printed purchase date is the independent oracle for this witness.
    features, profile, source = _graph(seeds=(("2026-10-15", "printed-date-0"),))
    original, alternative = features.candidate_features
    before = (original.candidate.value, original.candidate.provenance)
    assert original.candidate.value == "2026-10-14"
    assert alternative.candidate.value == "2026-10-15"
    assert all(item.aggregate_state is ConstraintAggregateStateV2.ELIGIBLE for item in features.constraint_results)
    assert original.feature_values[0] == alternative.feature_values[0]
    old_c0 = score_synthetic_purchase_date_v0(feature_vector=original)
    old_alt = score_synthetic_purchase_date_v0(feature_vector=alternative)
    assert old_c0.raw_score > old_alt.raw_score

    result = recommend_purchase_date_v0(features=features, discovery_profile=profile)
    assert result.status is Status.PREFER_ALTERNATIVE
    assert result.reason is Reason.ANCHOR_SUPPORTS_ALTERNATIVE
    assert result.preferred is alternative.candidate
    assert result.original is original.candidate
    (anchor,) = result.anchors
    assert anchor.source_token is next(token for token in source.tokens if token.token_id == "printed-date-0")
    assert anchor.body_span.text == "2026-10-15"
    assert result.original.value == before[0]
    assert result.original.provenance is before[1]
    repeated = recommend_purchase_date_v0(features=features, discovery_profile=profile)
    assert repeated == result


def test_already_correct_original_is_preserved_even_with_an_eligible_alternative():
    features, profile, _ = _graph(
        original="15/10/2026", seeds=(("2026-10-17", "footer-date"),),
    )
    original, alternative = features.candidate_features
    assert alternative.candidate.value == "2026-10-17"
    result = recommend_purchase_date_v0(features=features, discovery_profile=profile)
    assert result.status is Status.KEEP_ORIGINAL
    assert result.reason is Reason.ANCHOR_CONFIRMS_ORIGINAL
    assert result.preferred is result.original is original.candidate
    assert result.original.value == "15/10/2026"


@pytest.mark.parametrize(("anchor_bodies", "seeds"), [
    (("11/12/2026",), (("2026-12-11", "printed-date-0"), ("2026-11-12", "printed-date-0"))),
    (("2026-10-15", "2026-10-16"), (("2026-10-15", "printed-date-0"), ("2026-10-16", "printed-date-1"))),
])
def test_ambiguous_or_conflicting_anchors_require_manual_review(anchor_bodies, seeds):
    features, profile, _ = _graph(anchor_bodies=anchor_bodies, seeds=seeds)
    assert len(features.candidate_features) == 3
    result = recommend_purchase_date_v0(features=features, discovery_profile=profile)
    assert result.status is Status.MANUAL_REVIEW
    assert result.reason is Reason.AMBIGUOUS_DATE_ANCHORS
    assert result.preferred is None
    assert result.original is features.candidate_features[0].candidate


@pytest.mark.parametrize("seeds", [(), (("2026-10-15", "printed-date-0"),)])
def test_anchored_date_outside_retained_candidate_set_requires_review(seeds):
    features, profile, _ = _graph(seeds=seeds, candidate_limit=1)
    assert len(features.candidate_features) == 1
    result = recommend_purchase_date_v0(features=features, discovery_profile=profile)
    assert result.status is Status.MANUAL_REVIEW
    assert result.reason is Reason.NO_UNIQUE_ELIGIBLE_MATCH
    assert result.preferred is None


def test_value_match_without_supporting_candidate_span_requires_review():
    features, profile, _ = _graph(seeds=(("2026-10-15", "footer-date"),))
    assert len(features.candidate_features) == 2
    result = recommend_purchase_date_v0(features=features, discovery_profile=profile)
    assert result.status is Status.MANUAL_REVIEW
    assert result.reason is Reason.ALTERNATIVE_LACKS_ANCHOR_PROVENANCE
    assert result.preferred is None
