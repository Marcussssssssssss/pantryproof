"""Exercise D1 through D2, D3, FC01 and recommendation on stored OCR evidence."""

from copy import copy
from dataclasses import replace

import pytest

from pipeline.contracts import ReceiptFieldName
from pipeline.proposed.backend_observational_path import execute_purchase_date_discovery_graph_v0
from pipeline.proposed.candidate_generation import (
    CandidateGenerationIntegrityError,
    DateDiscoveryCandidateProposalV0,
    generate_candidate_drafts_from_date_discovery_v0,
)
from pipeline.proposed.candidate_identity import DateDiscoveryProvenanceAuditV0
from pipeline.proposed.candidate_limiting import CandidateLimitingConfigurationV0
from pipeline.proposed.candidate_ranking import CandidateRankingConfigurationV0
from pipeline.proposed.feature_construction import construct_purchase_date_features_v0
from pipeline.proposed.hard_constraint_contracts_v2 import ConstraintAggregateStateV2
from pipeline.proposed.identity_replay_meter_v1 import IdentityReplayMeterScopeV1
from pipeline.proposed.purchase_date_calendar_validity import PURCHASE_DATE_GRAMMAR_REFERENCE
from pipeline.proposed.purchase_date_recommendation_v0 import (
    PurchaseDateRecommendationReasonV0 as Reason,
    PurchaseDateRecommendationStatusV0 as Status,
    recommend_purchase_date_v0,
)
from pipeline.proposed.purchase_date_source_contracts_v1 import DateDiscoveryError, DateObservationKindV1
from pipeline.proposed.purchase_date_source_discovery_v1 import discover_purchase_date_sources_v1
from pipeline.proposed.suspicion import SuspicionReasonCode
import test_proposed_backend_observational_path as graph_fixtures
from test_proposed_hard_constraint_operands import _LayoutCandidateFixture
from test_proposed_identity_replay_meter_v1 import profile as identity_profile
from test_proposed_purchase_date_source_discovery_v1 import _profile


class _DateLayout(_LayoutCandidateFixture):
    def token(self, token_id, *args):
        token = super().token(token_id, *args)
        return replace(token, raw_confidence=self.original_confidence) if token_id == "automatic-date" else token


def _inputs(*, original="2026-10-14", anchored=("2026-10-15",), limit=4, confidence=0.25):
    specs = [
        ("store", "TEST MART", 10, 0, 120),
        ("automatic-date", original, 10, 20, 120),
        ("item", "MILK 2 3.00 6.00", 10, 99, 250),
        ("total", "TOTAL 6.00", 140, 120, 110),
        ("unanchored-date", "2026-10-17", 10, 145, 120),
    ]
    for index, date in enumerate(anchored):
        y = 38 + 18 * index
        # B2 sees a whole line beginning with REFERENCE. D1 examines each
        # original OCR region and sees the separately recognized date anchor.
        specs.extend((
            (f"reference-{index}", "REFERENCE", 10, y, 74),
            (f"printed-date-{index}", f"PURCHASE DATE: {date}".rstrip(), 85, y, 230),
        ))
    fixture = _DateLayout("d1-d2-date-intake", tuple(specs))
    fixture.original_confidence = confidence
    adapter, method = fixture.adapter_and_method(ReceiptFieldName.PURCHASE_DATE)
    assert method.original_b2_field.value == original
    assert method.b3_seed_ids == ()
    suspicion = fixture.suspicion(method, suspicious=False)
    theta = suspicion.theta_a_ref
    b2 = adapter.original_b2_result
    discovery = discover_purchase_date_sources_v1(
        source_evidence=b2.receipt_output.source_evidence,
        b2_result=b2,
        theta_a_reference=theta,
        method_profile=_profile(theta),
    )
    return dict(
        adapter_result=adapter,
        suspicion_result=suspicion,
        ranking_configuration=CandidateRankingConfigurationV0(theta_a_ref=theta),
        limiting_configuration=CandidateLimitingConfigurationV0(
            theta_a_ref=theta, candidate_limit=limit, fixture_reference="synthetic:d1-d2-intake",
        ),
        rule_profile_reference=graph_fixtures.ProposedBackendObservationalPathTests.profile(theta),
        grammar_reference=PURCHASE_DATE_GRAMMAR_REFERENCE,
        date_discovery=discovery,
    )


def _drafts(inputs):
    return generate_candidate_drafts_from_date_discovery_v0(
        suspicion_result=inputs["suspicion_result"],
        adapter_result=inputs["adapter_result"],
        date_discovery=inputs["date_discovery"],
    )


def _evaluate(inputs):
    audit, constraints = execute_purchase_date_discovery_graph_v0(**inputs)
    features = construct_purchase_date_features_v0(operand_audit=audit, constraint_results=constraints)
    recommendation = recommend_purchase_date_v0(
        features=features, discovery_profile=inputs["date_discovery"].method_profile,
    )
    return features, recommendation


def test_natural_anchored_alternative_beats_eligible_wrong_original():
    inputs = _inputs()
    assert inputs["suspicion_result"].reasons == (SuspicionReasonCode.LOW_OCR_CONFIDENCE,)
    discovery = inputs["date_discovery"]
    source = discovery.source_evidence
    features, result = _evaluate(inputs)
    assert result.status is Status.PREFER_ALTERNATIVE
    assert result.reason is Reason.ANCHOR_SUPPORTS_ALTERNATIVE
    assert result.original.value == "2026-10-14"
    assert result.preferred.value == "2026-10-15"
    assert all(rule.aggregate_state is ConstraintAggregateStateV2.ELIGIBLE for rule in features.constraint_results)

    context = features.operand_audit.hard_constraint_input
    materialized = context.finalization_result.limit_result.ranking_result.provenance_result
    assert result.original is materialized.original_candidate
    assert result.original.provenance[0].source_token_ids == ("automatic-date",)
    assert result.original.provenance[0].original_observed_value == "2026-10-14"
    assert result.preferred is features.candidate_features[1].candidate
    (altered,) = materialized.materialized_candidates
    (contribution,) = altered.source_audit.contributions
    assert type(contribution) is DateDiscoveryProvenanceAuditV0
    assert contribution.b3_seed is contribution.b3_ruleset_id is contribution.adapter_seed_position is None
    assert contribution.b3_event_ids == contribution.b3_rule_ids == ()
    proposal = contribution.proposal
    assert type(proposal) is DateDiscoveryCandidateProposalV0
    assert proposal.date_proposal is next(p for p in discovery.proposals if p.normalized_value == "2026-10-15")
    assert proposal.derivation is next(d for d in discovery.derivations if d.derivation_id == contribution.proposal_reference)
    assert proposal.observation is next(o for o in discovery.observations if o.observation_id == proposal.derivation.observation_id)
    assert proposal.observation.source_token is next(t for t in source.tokens if t.token_id == "printed-date-0")
    (member,) = altered.members
    assert member.contributing_proposal_references == (proposal.derivation.derivation_id,)
    assert result.preferred.provenance[0] is member.provenance
    assert member.provenance.source_spans[0] is proposal.observation.body_span


def test_already_correct_original_deduplicates_discovery_to_c0():
    features, result = _evaluate(_inputs(original="2026-10-15"))
    assert result.status is Status.KEEP_ORIGINAL
    assert result.preferred is result.original is features.candidate_features[0].candidate
    assert result.original.value == "2026-10-15"
    audit = features.operand_audit.hard_constraint_input
    materialized = audit.finalization_result.limit_result.ranking_result.provenance_result
    assert materialized.materialized_candidates == ()
    (equivalent,) = materialized.equivalent_to_c0.equivalent_proposals
    assert type(equivalent) is DateDiscoveryCandidateProposalV0
    assert equivalent.proposed_value == "2026-10-15"


def test_repeated_valid_date_retains_both_source_regions_in_one_candidate():
    features, result = _evaluate(_inputs(anchored=("2026-10-15", "15/10/2026")))
    assert result.status is Status.PREFER_ALTERNATIVE
    assert len(features.candidate_features) == 2
    assert {p.source_token_ids for p in result.preferred.provenance} == {
        ("printed-date-0",), ("printed-date-1",),
    }


@pytest.mark.parametrize(("anchors", "admitted"), [
    (("11/12/2026",), ()),
    (("2026-10-15", "2026-10-16"), ("2026-10-15", "2026-10-16")),
    (("",), ()),
])
def test_ambiguous_conflicting_or_incomplete_anchors_require_review(anchors, admitted):
    inputs = _inputs(anchored=anchors)
    assert tuple(draft.proposed_value for draft in _drafts(inputs).altered_proposals) == admitted
    _, result = _evaluate(inputs)
    assert result.status is Status.MANUAL_REVIEW
    assert result.reason is Reason.AMBIGUOUS_DATE_ANCHORS
    assert result.preferred is None
    assert result.original.value == "2026-10-14"


def test_unanchored_values_do_not_become_alternatives():
    inputs = _inputs(anchored=())
    assert any(proposal.normalized_value == "2026-10-17" for proposal in inputs["date_discovery"].proposals)
    assert _drafts(inputs).altered_proposals == ()
    _, result = _evaluate(inputs)
    assert result.status is Status.MANUAL_REVIEW
    assert result.reason is Reason.NO_DATE_ANCHOR
    assert result.preferred is None


def test_retention_limit_suppresses_the_discovered_alternative():
    features, result = _evaluate(_inputs(limit=1))
    context = features.operand_audit.hard_constraint_input
    (overflow,) = context.finalization_result.overflow_records
    assert overflow.value == "2026-10-15"
    assert context.candidates == (result.original,)
    assert result.status is Status.MANUAL_REVIEW
    assert result.reason is Reason.NO_UNIQUE_ELIGIBLE_MATCH
    assert result.preferred is None


def test_suspicion_gate_still_controls_admission():
    inputs = _inputs(confidence=0.91)
    assert not inputs["suspicion_result"].is_suspicious
    assert _drafts(inputs).altered_proposals == ()
    _, result = _evaluate(inputs)
    assert result.status is Status.MANUAL_REVIEW
    assert result.reason is Reason.NO_UNIQUE_ELIGIBLE_MATCH


def test_equal_but_stale_b2_and_source_are_refused():
    inputs = _inputs()
    stale = _inputs()["date_discovery"]
    assert stale.b2_result == inputs["date_discovery"].b2_result
    assert stale.b2_result is not inputs["date_discovery"].b2_result
    inputs["date_discovery"] = stale
    with pytest.raises(CandidateGenerationIntegrityError, match="current purchase-date"):
        _drafts(inputs)


def test_forged_body_span_is_refused_before_any_candidate_can_be_used():
    inputs = _inputs()
    original = inputs["date_discovery"]
    forged = copy(original)
    observation = next(o for o in original.observations if o.observation_kind is DateObservationKindV1.ANCHORED_BODY)
    modified = copy(observation)
    object.__setattr__(modified, "body_span", replace(observation.body_span, token_id="unanchored-date"))
    object.__setattr__(forged, "observations", tuple(modified if o is observation else o for o in original.observations))
    inputs["date_discovery"] = forged
    with pytest.raises(DateDiscoveryError):
        execute_purchase_date_discovery_graph_v0(**inputs)


def test_existing_identity_meter_refuses_opt_in_before_discovery_replay():
    inputs = _inputs()
    with IdentityReplayMeterScopeV1(profile=identity_profile()):
        with pytest.raises(CandidateGenerationIntegrityError, match="outside the existing replay profiles"):
            _drafts(inputs)
