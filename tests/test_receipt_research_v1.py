"""Focused offline integration using synthetic OCR and the public resource snapshot."""

from dataclasses import replace
from decimal import Decimal
import json
from hashlib import sha256

import pytest
from pathlib import Path

from evaluation.research_policy_v0 import (
    FitConfiguration, FrozenCalibration, FrozenScorer, VerificationPolicy,
)
from pipeline.contracts import PolicyState, ReceiptFieldName as Name
from pipeline.proposed.receipt_correction_v1 import PriceStatus, correct_receipt_v1
from pipeline.proposed.receipt_research_v1 import (
    FieldVerificationSettings, ReceiptVerification, ResearchMethodState,
    policy_candidate_evidence, run_proposed_receipt_v1,
)
from pipeline.proposed.receipt_resources_v1 import PriceDiscrepancyRule, load_receipt_resources
from tests.test_receipt_correction_v1 import FIXTURE, REGION, field, low_ocr, resources, simple
from test_research_workstream_v0 import build_prediction, runner_inputs


def verification(*, prefer_lower_similarity=False):
    configuration = FitConfiguration(iterations=1, learning_rate=0.1, l2=0.1)
    weights = [0.0] * 15
    weights[0] = 4.0
    if prefer_lower_similarity:
        weights[3] = -4.0
    scorer = FrozenScorer("synthetic-assembly", "synthetic-assembly", configuration, tuple(weights))
    calibration = FrozenCalibration(scorer.sha256, "synthetic-assembly", configuration, 0, 1, 0, 1)

    def settings_for(row):
        return FieldVerificationSettings(row.original.item_row_id is not None,
                                         VerificationPolicy(0.5, False, conflict_tolerance=0.0), 0.0, False)
    return ReceiptVerification(scorer, calibration, settings_for)


def test_not_ready_preserves_correction_and_exact_candidate_inputs():
    baseline = low_ocr(simple(description="MLK"), "description")
    result = run_proposed_receipt_v1(baseline, resources=resources())
    assert result.state is ResearchMethodState.NOT_READY
    assert result.output is None and result.audits == ()
    assert result.correction.baseline is baseline
    item = field(result.correction, Name.ITEM_DESCRIPTION)
    candidates = policy_candidate_evidence(result.correction)[item.original.field_id]
    assert [candidate.value for candidate in candidates] == ["MLK", "MILK"]
    assert candidates[0].is_original and candidates[0].source_reference != candidates[1].source_reference
    assert not candidates[1].price_supports_change and candidates[1].features[-1] is None


def test_runner_applies_injected_policy_and_freezes_common_predictions():
    manifest, scopes, inputs = runner_inputs()
    policy = verification()

    def proposed(source, b2, scope):
        result = run_proposed_receipt_v1(b2, verification=policy)
        assert result.state is ResearchMethodState.POLICY_APPLIED
        assert result.correction.baseline.receipt_output.source_evidence is source
        assert len(result.audits) == len(result.correction.fields)
        return result.output

    frozen = build_prediction(manifest, scopes, inputs, proposed)
    packet = json.loads(frozen.payload)
    methods = {method["scope"]["system_id"]: method for method in packet["methods"]}
    assert set(methods) == {"B1", "B2", "B3", "PROPOSED"}
    output, = methods["PROPOSED"]["outputs"]
    assert output["prediction"]["structured_output_present"]
    assert all(decision["decision_evidence_sha256"] for decision in output["decisions"])


def test_missing_original_has_no_probability_or_substitution():
    tokens = (*FIXTURE.simple_tokens()[:4], *FIXTURE.simple_tokens()[7:])
    result = run_proposed_receipt_v1(FIXTURE.b2_result(tokens), verification=verification())
    item = field(result.correction, Name.UNIT_PRICE)
    audit = next(value for value in result.audits if value.decision.field_id == item.original.field_id)
    assert audit.reason == "ORIGINAL_NOT_SCORING_ELIGIBLE"
    assert audit.selected_candidate_id == item.c0.candidate_id and audit.verifier_result is None
    assert audit.decision.state is PolicyState.REVIEW_REQUIRED
    assert audit.decision.prediction is audit.decision.correctness_probability is None


def test_calibrated_selector_projects_supported_alternate_with_original_intact():
    baseline = low_ocr(simple(description="MLK"), "description")
    result = run_proposed_receipt_v1(baseline, resources=resources(),
                                     verification=verification(prefer_lower_similarity=True))
    item = field(result.correction, Name.ITEM_DESCRIPTION)
    audit = next(value for value in result.audits if value.decision.field_id == item.original.field_id)
    assert audit.decision.state is PolicyState.AUTO_RESOLVED
    assert audit.decision.original_value == "MLK" and audit.decision.prediction == "MILK"
    assert result.output.prediction.rows[0].fields[0].value == "MILK"
    assert result.output.prediction.rows[0].fields[0].source_token_ids == item.original.source_token_ids


def test_public_snapshot_preserves_retailer_scope_pantry_target_and_exact_price_basis():
    path = Path(__file__).resolve().parents[1] / "resources" / "receipt_pricecatcher_kl_v1.json"
    resource = load_receipt_resources(path, discrepancy_rule=PriceDiscrepancyRule("test-exact", Decimal(0)))
    assert len(resource.terminology.entries) == 14 and len(resource.prices.entries) == 16
    assert resource.terminology.retailer_id("AEON Alpha Angle") == "aeon:pricecatcher:11622"
    semantic, = resource.terminology.pantry_matches("BAYAM HIJAU", "lotuss:pricecatcher:176")
    assert semantic.receipt_value == "BAYAM HIJAU" and semantic.pantry_identity == "pricecatcher:item:1556"

    def baseline(rate):
        b2 = simple(store="LOTUS'S CHERAS", date_value="2025-11-01", description="BAYAM HIJAU",
                    quantity="1.000", unit_price=rate, line_total=rate, receipt_total=rate)
        output = b2.receipt_output
        with_basis = {"quantity": "1.000 kg", "unit-price": f"RM {rate}/kg"}
        tokens = tuple(replace(token, original_text=with_basis[token.token_id])
                       if token.token_id in with_basis else token for token in output.source_evidence.tokens)
        return replace(b2, receipt_output=replace(
            output, source_evidence=replace(output.source_evidence, tokens=tokens),
        ))

    observed = correct_receipt_v1(baseline("3.49"), resources=resource, region="W.P. Kuala Lumpur")
    item = field(observed, Name.ITEM_DESCRIPTION)
    assert item.c0.value == semantic.receipt_value
    assert len(item.candidates) == 1
    assert item.c0.price.status is PriceStatus.PRICE_SUPPORTED
    assert item.c0.price.entry_ids == ("pricecatcher:2025-11-01:176:1556",)
    different = correct_receipt_v1(baseline("4.00"), resources=resource, region="W.P. Kuala Lumpur")
    different_item = field(different, Name.ITEM_DESCRIPTION)
    assert different_item.c0.price.status is PriceStatus.PRICE_INCONCLUSIVE
    assert different_item.c0.missing_mask[-1]

def test_ineligible_original_does_not_suppress_eligible_alternative_score():
    baseline = simple(quantity="4", unit_price="3.00", line_total="6.00", receipt_total="6.00")
    baseline = FIXTURE.with_extra_source_tokens(baseline, FIXTURE.token("qty-alt", "QTY: 2", 340, 45, width=80))
    result = run_proposed_receipt_v1(baseline, verification=verification())
    quantity = field(result.correction, Name.QUANTITY)
    audit = next(a for a in result.audits if a.decision.field_id == quantity.original.field_id)
    original, alternative = audit.verifier_result.audit
    assert original.status == "CONSTRAINT_REJECTED" and original.raw_score is original.probability is None
    assert alternative.status == "SCORED" and alternative.probability is not None
    assert audit.selected_candidate_id == quantity.c0.candidate_id
    assert audit.reason == "ORIGINAL_NOT_SCORING_ELIGIBLE" and audit.unresolved_conflict


@pytest.mark.parametrize(("original_qty", "alternate_price", "reason", "residual"), (
    ("2", "1.50", "ACCEPTED", False),
    ("2", "2.00", "JOINT_ARITHMETIC_CONFLICT", False),
    ("3", "2.00", "JOINT_ARITHMETIC_CONFLICT", True),
))
def test_joint_numeric_selection_and_reversion_preserve_field_history(
        monkeypatch, original_qty, alternate_price, reason, residual):
    # Isolate the receipt controller with two independently scored proposals.
    # Individual generation constraints are exercised in test_receipt_correction_v1.
    from pipeline.proposed import receipt_research_v1 as method
    from pipeline.proposed.contracts import CandidateSourceKind, SourceCharacterSpanV1
    from pipeline.proposed.receipt_correction_v1 import CandidateOrigin

    baseline = simple(quantity=original_qty, unit_price="3.00", line_total="6.00", receipt_total="6.00")
    baseline = FIXTURE.with_extra_source_tokens(
        baseline, FIXTURE.token("alt-qty", "4", 340, 45, width=40),
        FIXTURE.token("alt-price", alternate_price, 425, 45, width=120))
    correction = correct_receipt_v1(baseline)
    # Use genuine seven-slot inputs from a consistent generated equation.
    reference = correct_receipt_v1(simple(quantity="2", unit_price="3.00", line_total="6.00", receipt_total="6.00"))
    injected = []
    alternatives = {Name.QUANTITY: ("alt-qty", "4"), Name.UNIT_PRICE: ("alt-price", alternate_price)}
    for evidence in correction.fields:
        role = evidence.original.field_name
        if role in alternatives:
            token_id, literal = alternatives[role]
            template = field(reference, role).c0
            c0 = replace(evidence.c0, features=template.features, audit_status=template.audit_status,
                         constraint_reasons=())
            origin = CandidateOrigin(CandidateSourceKind.SOURCE_TOKEN_OR_NEIGHBOUR, token_id, literal,
                                     (token_id,), (SourceCharacterSpanV1(token_id, 0, len(literal), literal),))
            alternative = replace(c0, candidate_id=token_id, value=literal, normalized_key=literal,
                                  output_value=literal, output_token_ids=(token_id,), provenance=(origin,),
                                  replacement_support=("ROLE_BOUND_SOURCE",))
            evidence = replace(evidence, candidates=(c0, alternative), reason="JOINT_ARITHMETIC_CONFLICT")
        injected.append(evidence)
    monkeypatch.setattr(method, "correct_receipt_v1", lambda *a, **kw: replace(correction, fields=tuple(injected)))
    monkeypatch.setattr(FrozenScorer, "raw", lambda self, c: 0.1 if c.is_original else 3.0)
    result = run_proposed_receipt_v1(baseline, verification=verification())
    for role, (alt_id, alternate) in alternatives.items():
        evidence = field(result.correction, role)
        audit = next(a for a in result.audits if a.decision.field_id == evidence.original.field_id)
        packed = audit.decision_evidence_json
        assert sha256(packed.encode()).hexdigest() == audit.decision.decision_evidence_sha256
        trace = json.loads(packed)
        assert trace["provisional_candidate_id"] == alt_id
        assert audit.unresolved_conflict is trace["arithmetic_conflict"] is residual
        assert audit.verifier_result.decision == audit.decision and audit.reason == reason
        assert trace["candidates"][1]["provenance"][0]["spans"][0]["text"] == alternate
        output = getattr(result.receipt_output.items[0], role.value.lower())
        if reason == "ACCEPTED":
            assert audit.decision.state is PolicyState.AUTO_RESOLVED
            assert output.value == alternate and output.source_token_ids == (alt_id,)
            assert audit.selected_candidate_id == alt_id and trace["reversion"] is None
        else:
            assert audit.decision.state is PolicyState.REVIEW_REQUIRED
            assert output.value == audit.decision.original_value == evidence.original.value
            assert output.source_token_ids == evidence.original.source_token_ids
            assert audit.selected_candidate_id == trace["final_candidate_id"] == evidence.c0.candidate_id
            assert trace["reversion"] == reason and trace["scores"][1]["status"] == "SCORED"


def test_selected_price_disagreement_routes_pantry_field_to_review():
    baseline = low_ocr(simple(store="TEST MRT", description="MLK"), "store", "description")
    result = run_proposed_receipt_v1(baseline, resources=resources(with_prices=True), region=REGION,
                                     verification=verification(prefer_lower_similarity=True))
    item = field(result.correction, Name.ITEM_DESCRIPTION)
    audit = next(a for a in result.audits if a.decision.field_id == item.original.field_id)
    assert audit.unresolved_conflict and audit.decision.state is PolicyState.REVIEW_REQUIRED
    assert json.loads(audit.decision_evidence_json)["consequential_price_conflict"]

def test_changed_price_context_reverts_to_original_with_an_explainable_frozen_decision(monkeypatch):
    from pipeline.proposed import receipt_research_v1 as method

    snapshot = resources(with_prices=True)
    baseline = low_ocr(simple(store="TEST MRT", description="MLK"), "description", "store")
    correction = correct_receipt_v1(baseline, resources=snapshot, region=REGION)
    item = field(correction, Name.ITEM_DESCRIPTION)
    original, altered = item.candidates
    # Simulate a candidate scored against a different observed amount.
    old_price = replace(altered.price, actual_myr=Decimal("1.50"), status=PriceStatus.PRICE_SUPPORTED)
    inputs = replace(item, candidates=(original, replace(altered, price=old_price)))
    generated = replace(correction, fields=tuple(inputs if f is item else f for f in correction.fields))
    monkeypatch.setattr(method, "correct_receipt_v1", lambda *args, **kwargs: generated)
    result = run_proposed_receipt_v1(baseline, resources=snapshot, region=REGION,
                                     verification=verification(prefer_lower_similarity=True))
    audit = next(a for a in result.audits if a.decision.field_id == item.original.field_id)
    assert audit.reason == "PRICE_CONTEXT_CHANGED" and audit.unresolved_conflict is True
    assert audit.decision.state is PolicyState.REVIEW_REQUIRED
    assert audit.decision.prediction == original.value and audit.selected_candidate_id == original.candidate_id
    trace = json.loads(audit.decision_evidence_json)
    assert trace["provisional_candidate_id"] == altered.candidate_id
    assert trace["final_candidate_id"] == original.candidate_id and trace["price_context_changed"]
    assert trace["scores"][1]["raw_score"] is not None
    assert trace["candidates"][1]["provenance"][0]["spans"]
