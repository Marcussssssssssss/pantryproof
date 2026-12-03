"""Bounded D1 input admission and the unchanged operational replay hold."""

from dataclasses import replace
from unittest.mock import patch

import pytest

from pipeline.proposed import backend_observational_path as backend
from pipeline.proposed.candidate_generation import CandidateGenerationIntegrityError
from pipeline.proposed.identity_replay_meter_v1 import IdentityReplayMeterScopeV1
from pipeline.proposed.purchase_date_recommendation_v0 import PurchaseDateRecommendationStatusV0 as Recommendation
from pipeline.proposed.purchase_date_whole_graph_admission_v1 import (
    PreflightRefusalV1 as Refusal,
    PreflightStatusV1 as Status,
    preflight_date_discovery_intake_v1,
)
from test_proposed_identity_replay_meter_v1 import profile as identity_profile
from test_proposed_purchase_date_discovery_intake_v0 import _evaluate, _inputs
from test_proposed_purchase_date_whole_graph_admission_v1 import LIMITS


def test_prospective_counts_and_replay_work_without_dispatch():
    inputs = _inputs()
    with patch("pipeline.proposed.purchase_date_source_contracts_v1._build_result") as replay:
        result = preflight_date_discovery_intake_v1(**inputs, limits=LIMITS)
    replay.assert_not_called()
    assert result.status is Status.SUPPORTED_CHECKS_PASSED
    demand = result.discovery_demand
    assert (demand.observations, demand.derivations, demand.grouped_proposals) == (7, 7, 3)
    assert demand.derivation_references == 3
    assert (demand.span_occurrences, demand.possible_d1_drafts) == (8, 1)
    assert demand.span_codepoints == sum(
        len(token.original_text) for token in inputs["date_discovery"].source_evidence.tokens
    )
    assert demand.parser_calls_for_d2_replay == 14
    assert demand.hash_calls_for_d2_replay == 64
    assert demand.canonical_bytes_for_d2_replay == 3 * 64 * 16_777_216
    width = 18 * 25
    assert demand.matcher_work_for_d2_replay == 14 * (7896 + 33248 * width + 33120 * width**2)
    assert (result.ready_path.possible_proposals, result.ready_path.possible_retained) == (1, 2)


@pytest.mark.parametrize(("options", "expected"), [
    ({}, Recommendation.PREFER_ALTERNATIVE),
    ({"original": "2026-10-15"}, Recommendation.KEEP_ORIGINAL),
    ({"anchored": ("11/12/2026",)}, Recommendation.MANUAL_REVIEW),
    ({"limit": 1}, Recommendation.MANUAL_REVIEW),
])
def test_admitted_synthetic_graph_keeps_its_advisory_semantics(options, expected):
    inputs = _inputs(**options)
    features, result = _evaluate(inputs | {"d1_input_limits": LIMITS})
    assert result.status is expected
    assert result.original is features.constraint_results[0].c0_candidate
    if expected is Recommendation.PREFER_ALTERNATIVE:
        assert result.preferred.value == "2026-10-15"
        assert result.preferred.provenance[0].source_spans[0].text == "2026-10-15"


def test_raw_candidate_limit_refuses_before_d2_dispatch_even_if_dates_deduplicate():
    single = _inputs()
    assert len(single["adapter_result"].b3_seeds) == 2
    limits = replace(LIMITS, max_seeds=3)
    admitted = preflight_date_discovery_intake_v1(**single, limits=limits)
    assert admitted.status is Status.SUPPORTED_CHECKS_PASSED
    inputs = _inputs(anchored=("2026-10-15", "15/10/2026"))
    with patch.object(backend, "generate_candidate_drafts_from_date_discovery_v0") as d2:
        with pytest.raises(CandidateGenerationIntegrityError, match="preflight refused: INPUT_LIMIT"):
            backend.execute_purchase_date_discovery_graph_v0(**inputs, d1_input_limits=limits)
    d2.assert_not_called()


def test_reconstruction_span_allowance_uses_source_population():
    inputs = _inputs()
    equal = preflight_date_discovery_intake_v1(**inputs, limits=replace(LIMITS, max_spans=14))
    assert equal.status is Status.SUPPORTED_CHECKS_PASSED
    assert equal.discovery_demand.span_occurrences == 8
    refused = preflight_date_discovery_intake_v1(**inputs, limits=replace(LIMITS, max_spans=13))
    assert (refused.status, refused.refusal) == (Status.REFUSED, Refusal.INPUT_LIMIT)


def test_replay_arithmetic_refuses_one_short():
    inputs = _inputs()
    result = preflight_date_discovery_intake_v1(**inputs, limits=LIMITS)
    work = result.discovery_demand.matcher_work_for_d2_replay
    assert preflight_date_discovery_intake_v1(
        **inputs, limits=replace(LIMITS, max_arithmetic=work),
    ).status is Status.SUPPORTED_CHECKS_PASSED
    refused = preflight_date_discovery_intake_v1(**inputs, limits=replace(LIMITS, max_arithmetic=work - 1))
    assert (refused.status, refused.refusal) == (Status.REFUSED, Refusal.ARITHMETIC_LIMIT)


def test_stale_discovery_refused_without_revalidation():
    inputs = _inputs()
    inputs["date_discovery"] = _inputs()["date_discovery"]
    with patch("pipeline.proposed.purchase_date_source_contracts_v1._build_result") as replay:
        refused = preflight_date_discovery_intake_v1(**inputs, limits=LIMITS)
    replay.assert_not_called()
    assert (refused.status, refused.refusal) == (Status.REFUSED, Refusal.SOURCE_BINDING)


def test_supported_preflight_cannot_open_existing_replay_scopes_to_d1():
    inputs = _inputs()
    with IdentityReplayMeterScopeV1(profile=identity_profile()):
        with pytest.raises(CandidateGenerationIntegrityError, match="outside the existing replay profiles"):
            backend.execute_purchase_date_discovery_graph_v0(**inputs, d1_input_limits=LIMITS)
