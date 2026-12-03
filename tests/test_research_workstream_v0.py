"""Focused synthetic-only verification for the isolated research workstream."""

from dataclasses import replace
from fractions import Fraction
import json
from unittest.mock import Mock

import pytest

from evaluation.manifest_schema import CohortKind, ReceiptManifestEntry, RelatedGroupKind, RelatedRecordGroup
from evaluation.prediction_schema import EvaluationRunScope
from evaluation.research_metrics_v0 import (
    AlignedField, CriticalEvent, Match, PriceAvailability, ReceiptComparison,
    classify_pt1, compare_with_b3, oracle_residual_interval, summarize, summarize_realised,
    summarize_system_latency, validate_comparison_binding,
)
from evaluation.research_policy_v0 import (
    CandidateEvidence, FitConfiguration, LabelledCandidate, NotAssessable, OperatingPoint,
    VerificationPolicy, fit_calibration, fit_scorer, select_operating_points, verify_field,
)
from evaluation.research_runner_v0 import (
    FieldDecision, OcrInput, RealisedOutcome, SystemOutput, resolve_oracle, run_predictions, source_digest,
)
from pipeline.contracts import (
    FieldStatus, OutputStage, PolicyState, PreResolutionDisposition, ReceiptFieldName,
    SourceEvidenceDecision, SourceProcessingStatus,
)
from test_evaluation_manifest import synthetic_manifest
import test_evaluation_prediction_adapters as adapter_fixtures
from evaluation.prediction_adapters import adapt_b2_result_to_prediction_receipt
from evaluation.prediction_schema import PredictionProvenance


def baseline_disposition(prediction):
    return tuple(
        FieldDecision(
            f.runtime_field_id,
            PolicyState.AUTO_RESOLVED if f.status is FieldStatus.EXTRACTED else PolicyState.REVIEW_REQUIRED,
            f.item_row_id is not None,
            f.value,
            f.value,
        )
        for f in prediction.receipt_fields + tuple(f for row in prediction.rows for f in row.fields)
    )


def runner_inputs(insufficient=False):
    fixture = adapter_fixtures.PredictionAdapterTests()
    source = fixture.evidence(
        fixture.b1_tokens(),
        decision=SourceEvidenceDecision.INSUFFICIENT if insufficient else SourceEvidenceDecision.SUFFICIENT,
    )
    current_id = source.receipt_id
    manifest = synthetic_manifest()
    original_id = "receipt-validation"
    manifest = replace(
        manifest,
        receipts=tuple(replace(r, receipt_id=current_id) if r.receipt_id == original_id else r for r in manifest.receipts),
        related_groups=tuple(replace(g, receipt_ids=tuple(current_id if i == original_id else i for i in g.receipt_ids))
                             for g in manifest.related_groups),
        cohorts=tuple(replace(c, receipt_ids=tuple(current_id if i == original_id else i for i in c.receipt_ids))
                      for c in manifest.cohorts),
    )
    scopes = tuple(EvaluationRunScope(manifest.dataset_id, manifest.dataset_tier, "partition-validation",
                                      "cohort-primary", "run", system, "config", OutputStage.PRE_REVIEW_AUTOMATIC)
                   for system in ("B1", "B2", "B3", "PROPOSED"))
    return manifest, scopes, (OcrInput(source, source_digest(source)),)


def proposed(source, b2, scope):
    assert scope.system_id == "PROPOSED"
    prediction = adapt_b2_result_to_prediction_receipt(
        b2, provenance=PredictionProvenance("adapter", "fixture", "adapter-fixture"),
        row_ordinals=tuple((r.row_id, i) for i, r in enumerate(b2.receipt_output.items)),
    )
    decisions = baseline_disposition(prediction)
    status = (PolicyState.REVIEW_REQUIRED if any(d.state is PolicyState.REVIEW_REQUIRED for d in decisions)
              else PolicyState.AUTO_RESOLVED)
    return SystemOutput(prediction, PreResolutionDisposition(status, source.gate_result), decisions)


def build_prediction(manifest, scopes, inputs, proposed_method=proposed):
    return run_predictions(manifest, scopes, inputs, configuration_sha256="c" * 64,
                           baseline_disposition=baseline_disposition, proposed=proposed_method)


def test_baselines_and_injected_method_freeze_deterministically(tmp_path):
    manifest, scopes, inputs = runner_inputs()
    artifact = build_prediction(manifest, scopes, inputs)
    assert artifact == build_prediction(manifest, scopes[::-1], inputs)
    packet = json.loads(artifact.payload)
    assert packet["ocr_sha256_by_receipt"] == {inputs[0].source.receipt_id: inputs[0].approved_sha256}
    assert [m["scope"]["system_id"] for m in packet["methods"]] == ["B1", "B2", "B3", "PROPOSED"]
    assert all(m["outputs"][0]["prediction"]["structured_output_present"] for m in packet["methods"])
    assert all(m["outputs"][0]["prediction"]["receipt_fields"] for m in packet["methods"])
    path = tmp_path / "predictions.json"
    artifact.write_new(path)
    assert path.read_bytes() == artifact.payload
    assert len(artifact.sha256) == 64
    with pytest.raises(FileExistsError):
        artifact.write_new(path)


def test_held_out_and_changed_evidence_are_refused_before_invocation():
    manifest, scopes, inputs = runner_inputs()
    with pytest.raises(ValueError, match="Held-out execution"):
        build_prediction(manifest, tuple(replace(s, partition_id="partition-held-out") for s in scopes), inputs)
    with pytest.raises(ValueError, match="approved identity"):
        build_prediction(manifest, scopes, (replace(inputs[0], approved_sha256="a" * 64),))


def test_original_source_gate_can_bypass_proposed_and_methods_fail_independently():
    def bad(*_):
        raise RuntimeError("fixture")

    artifact = build_prediction(*runner_inputs(), proposed_method=bad)
    outputs = [m["outputs"][0] for m in json.loads(artifact.payload)["methods"]]
    assert outputs[-1]["disposition"]["failure_stage"] == "PRE_RESOLUTION"
    assert all(o["disposition"]["state"] != "FAILED" for o in outputs[:3])
    fallback = build_prediction(*runner_inputs(insufficient=True), proposed_method=bad)
    assert all(m["outputs"][0]["disposition"]["state"] == "FALLBACK_NO_UPDATE"
               for m in json.loads(fallback.payload)["methods"])


def fit_manifest():
    manifest = synthetic_manifest()
    return replace(
        manifest,
        receipts=(*manifest.receipts, ReceiptManifestEntry("fitting-train", "partition-training", "selection")),
        related_groups=(*manifest.related_groups,
                        RelatedRecordGroup("fitting-transaction", RelatedGroupKind.TRANSACTION,
                                           ("fitting-train",), "selection"),
                        RelatedRecordGroup("fitting-contributor", RelatedGroupKind.CONTRIBUTOR,
                                           ("fitting-train",), "selection")),
        cohorts=tuple(replace(c, receipt_ids=(*c.receipt_ids, "fitting-train"))
                      if c.kind is CohortKind.PRIMARY_TIER_A else c for c in manifest.cohorts),
    )


def candidate(identifier, value, feature, *, original=False, constraints=True, non_price=True,
              price_supports=False, replacement_checks=True):
    features = (feature, None, 0, 0, None, None, 1 if price_supports else None)
    return CandidateEvidence(identifier, value, original, constraints, non_price,
                             price_supports, replacement_checks, "evidence-" + identifier, features)


def examples(receipt_id):
    return (LabelledCandidate(receipt_id, "date", candidate("a", "before", 0, original=True), False),
            LabelledCandidate(receipt_id, "date", candidate("b", "after", 1), True))


def fitted_models():
    manifest = fit_manifest()
    config = FitConfiguration(100, 0.25, 0.01)
    scorer = fit_scorer(manifest, examples("fitting-train"), config)
    calibration = fit_calibration(manifest, scorer, examples("receipt-validation"), config)
    return manifest, scorer, calibration, config


def test_fitting_is_partition_bound_and_calibration_uses_the_frozen_scorer():
    manifest, scorer, calibration, config = fitted_models()
    with pytest.raises(ValueError, match="designated partition"):
        fit_scorer(manifest, examples("receipt-train"), config)
    with pytest.raises(ValueError, match="designated partition"):
        fit_calibration(manifest, scorer, examples("receipt-held-out"), config)
    with pytest.raises(NotAssessable):
        fit_scorer(manifest, examples("fitting-train")[:1], config)
    assert scorer == fit_scorer(manifest, examples("fitting-train")[::-1], config)
    assert calibration.probability(scorer, scorer.raw(candidate("a", "before", 0))) < .5
    assert calibration.probability(scorer, scorer.raw(candidate("b", "after", 1))) > .5
    with pytest.raises(ValueError, match="bound frozen scorer"):
        calibration.probability(replace(scorer, weights=tuple(0.0 for _ in scorer.weights)), 2)


def test_policy_preserves_c0_audit_and_rejects_price_only():
    # Fixed increasing scores exercise the controller independently of the fitting tests.
    from evaluation.research_policy_v0 import FrozenScorer, FrozenCalibration
    config = FitConfiguration(1, 0.1, 0.1)
    scorer = FrozenScorer("fixture", "fixture", config, (-2.0, 4.0, *(0.0,) * 13))
    calibration = FrozenCalibration(scorer.sha256, "fixture", config, 0, 1, 0, 1)
    c0 = candidate("a", "before", 0, original=True)
    better = candidate("b", "after", 1)
    price_only = candidate("p", "price", 1, non_price=False, price_supports=True)
    invalid = candidate("i", "invalid", 1, constraints=False)
    policy = VerificationPolicy(.5, False, conflict_tolerance=0.0)
    decision = verify_field("date", True, (c0, price_only, better, invalid), scorer, calibration, policy,
                            replacement_margin=.01, unresolved_conflict=False)
    assert decision.decision.prediction == "after"
    assert decision.decision.original_value == "before"
    assert decision.decision.state is PolicyState.AUTO_RESOLVED
    assert decision.audit[1].status == "REJECTED_PRICE_ONLY" and decision.audit[1].raw_score is None
    assert decision.audit[-1].status == "CONSTRAINT_REJECTED"
    assert len(decision.decision.decision_evidence_sha256) == 64
    block_replacement = replace(better, replacement_checks_pass=False, has_non_price_support=False)
    retained = verify_field("date", True, (c0, block_replacement), scorer, calibration, policy,
                            replacement_margin=.01, unresolved_conflict=False)
    assert retained.audit[1].status == "SCORED"
    assert retained.decision.prediction == "before"
    unavailable = verify_field("date", True, (c0, better), None, None, policy, replacement_margin=.01, unresolved_conflict=False)
    assert unavailable.decision.prediction == "before"
    assert unavailable.decision.correctness_probability is None
    assert unavailable.decision.state is PolicyState.REVIEW_REQUIRED
    raw_only = verify_field("date", True, (c0, better), scorer, None, policy,
                            replacement_margin=.01, unresolved_conflict=False)
    assert raw_only.audit[1].raw_score is not None and raw_only.audit[1].probability is None
    conflicted = verify_field("date", True, (c0, better), scorer, calibration, policy, replacement_margin=.01, unresolved_conflict=True)
    assert conflicted.decision.state is PolicyState.REVIEW_REQUIRED


def test_pt1_common_coverage_and_pt2_residual_bound_choose_distinct_configurations():
    manifest = synthetic_manifest()
    points = (OperatingPoint("pt1", Fraction(8, 10), Fraction(1, 10), .2),
              OperatingPoint("pt2", Fraction(7, 10), Fraction(2, 10), .125),
              OperatingPoint("other", Fraction(5, 10), Fraction(3, 10), .1))
    arguments = dict(predeclared_order=("pt1", "pt2", "other"), validation_points=points,
                     b3_automatic_coverage=Fraction(8, 10), b3_automatic_cier=Fraction(1, 8),
                     pt1_tolerance=Fraction(1, 10))
    result = select_operating_points(manifest, "partition-validation", **arguments)
    assert (result.pt1, result.pt2) == ("pt1", "pt2")
    result = select_operating_points(manifest, "partition-validation",
                                     **(arguments | {"b3_automatic_cier": Fraction(0)}))
    assert result.pt2_status == "NO_VALID_POINT"
    with pytest.raises(ValueError, match="only on validation"):
        select_operating_points(manifest, "partition-held-out", **arguments)


def test_oracle_only_substitutes_actual_reviews_and_persistence_stays_separate():
    _, _, inputs = runner_inputs()
    source = inputs[0].source
    from pipeline.layout_b2 import extract_b2
    from types import SimpleNamespace

    original = proposed(source, extract_b2(source), SimpleNamespace(system_id="PROPOSED"))
    target = original.decisions[0].field_id
    decisions = tuple(replace(d, state=PolicyState.REVIEW_REQUIRED) if d.field_id == target else d
                      for d in original.decisions)
    output = SystemOutput(original.prediction,
                          PreResolutionDisposition(PolicyState.REVIEW_REQUIRED, source.gate_result), decisions)
    with pytest.raises(ValueError, match="actual REVIEW_REQUIRED"):
        resolve_oracle(output, {"hidden-item": "truth"})
    reviewed = {d.field_id: "truth" for d in decisions if d.state is PolicyState.REVIEW_REQUIRED}
    assert resolve_oracle(output, reviewed).completed
    assert not resolve_oracle(output, {}).completed
    write = RealisedOutcome(source.receipt_id, "USER_MODIFIED", "FAILED/INVENTORY_PERSISTENCE")
    assert summarize_realised((write,))["inventory_persistence_failure"].value == 1
    assert output.disposition.state is PolicyState.REVIEW_REQUIRED


def measured_receipt(receipt_id, match=Match.CORRECT, *, omitted=False, original_correct=False):
    d = FieldDecision("quantity", PolicyState.AUTO_RESOLVED, True, "1", "2", .75)
    fields = (AlignedField("quantity", ReceiptFieldName.QUANTITY, match, d, original_correct,
                           PriceAvailability.MISSING),)
    if omitted:
        fields += (AlignedField("extra", ReceiptFieldName.ITEM_DESCRIPTION, Match.MISSED_REFERENCE),)
    critical = (CriticalEvent.OMITTED_PANTRY_ITEM,) if omitted else ()
    return ReceiptComparison(receipt_id, PolicyState.AUTO_RESOLVED, fields, critical, True, critical, "shared")


def test_metrics_keep_hidden_omission_and_harm_in_separate_denominators():
    a = measured_receipt("a", omitted=True)
    b = measured_receipt("b", Match.INCORRECT, original_correct=True)
    stats = summarize((a, b), macro_average_available=None, report_price_opportunities=True)
    assert stats["micro_f1"].value == Fraction(2, 5)
    assert stats["macro_f1"] is None
    assert stats["receipt_exact_match"].value == 0
    assert stats["automatic_coverage"].value == 1
    assert stats["automatic_cier"].value == stats["oracle_residual_cier"].value == Fraction(1, 2)
    assert stats["confirmation"].denominator == 2
    assert stats["correction_precision"].value == stats["introduced_error_rate"].value == Fraction(1, 2)
    assert stats["ece"] == .25 and stats["brier"] == .3125
    assert stats["price_coverage"].denominator == 2 and stats["price_coverage"].value == 0


def test_paired_resampling_pools_fields_and_retains_zero_b3_risk():
    a, b = measured_receipt("a"), measured_receipt("b", omitted=True)
    c, d = measured_receipt("a"), measured_receipt("b")
    result = compare_with_b3((a, b), (d, c), seed=31, cluster_by_contributor=True)
    assert result.micro_f1_difference == Fraction(-1, 5)
    assert result.automatic_cier_difference == Fraction(1, 2)
    assert result.relative_cier_reduction is None
    assert classify_pt1(result, common_coverage_valid=True)["ro2"] == "NOT_ASSESSABLE"
    assert result.micro_f1_ci.low == pytest.approx(-.2)
    assert result.micro_f1_ci.estimable_resamples == 2000
    assert oracle_residual_interval((a, b), seed=1).high == 1
    assert summarize_system_latency((1, 2, 8), tail_quantile=.5)["median_seconds"] == 2


def test_evaluator_cannot_change_frozen_scope_or_field_decisions():
    manifest, scopes, inputs = runner_inputs()
    artifact = build_prediction(manifest, scopes, inputs)
    source = inputs[0].source
    from pipeline.layout_b2 import extract_b2

    output = proposed(source, extract_b2(source), scopes[-1])
    fields = output.prediction.receipt_fields + tuple(f for row in output.prediction.rows for f in row.fields)
    decisions = {d.field_id: d for d in output.decisions}
    compared = ReceiptComparison(
        source.receipt_id, output.disposition.state,
        tuple(AlignedField(f.runtime_field_id, f.field_name, Match.REFERENCE_UNAVAILABLE,
                           decisions[f.runtime_field_id]) for f in fields),
        None,
    )
    validate_comparison_binding(artifact, artifact.sha256, scopes[-1], (compared,))
    with pytest.raises(ValueError, match="dropped frozen field"):
        validate_comparison_binding(artifact, artifact.sha256, scopes[-1],
                                    (replace(compared, fields=compared.fields[1:]),))
    with pytest.raises(ValueError, match="approved prediction digest"):
        validate_comparison_binding(artifact, "a" * 64, scopes[-1], (compared,))

@pytest.mark.parametrize(("alternative_probability", "reason"), (
    (None, "PROBABILITY_UNAVAILABLE"), (float("nan"), "INVALID_PROBABILITY"),
    (float("inf"), "INVALID_PROBABILITY"), (-0.1, "INVALID_PROBABILITY"),
    (1.1, "INVALID_PROBABILITY"), (False, "INVALID_PROBABILITY"), ("0.6", "INVALID_PROBABILITY"),
))
def test_required_probabilities_keep_c0_and_audit_all_candidates(alternative_probability, reason):
    choices = (candidate("c0", "original", 0, original=True), candidate("c1", "first", 1),
               candidate("c2", "second", 0.4), candidate("cx", "rejected", 0.1, constraints=False))
    scorer = Mock(sha256="generated-scorer")
    scorer.raw.side_effect = [0.5, 2.0, 1.0]
    mapping = Mock(scorer_sha256=scorer.sha256, sha256="generated-mapping")
    mapping.probability.side_effect = [0.90, 0.99, alternative_probability]
    result = verify_field("field", True, choices, scorer, mapping, VerificationPolicy(0.5, False, 0.0),
                          replacement_margin=0.0, unresolved_conflict=False)
    assert result.decision.state is PolicyState.REVIEW_REQUIRED and result.reason == reason
    assert result.selected_candidate_id == "c0" and result.decision.prediction == "original"
    assert result.candidate_inputs == choices
    assert result.decision.correctness_probability == 0.90
    assert [a.candidate_id for a in result.audit] == ["c0", "c1", "c2", "cx"]
    assert [a.status for a in result.audit] == ["SCORED", "SCORED", reason, "CONSTRAINT_REJECTED"]
    assert result.audit[2].probability is None and result.audit[2].raw_score == 1.0
    assert result.audit[3].raw_score is result.audit[3].probability is None
    assert [call.args[0] for call in scorer.raw.call_args_list] == list(choices[:3])


@pytest.mark.parametrize(("tolerance", "normalized", "state", "selected"), (
    (None, "different", PolicyState.REVIEW_REQUIRED, "c0"),
    (0.0, "different", PolicyState.AUTO_RESOLVED, "c1"),
    (0.25, "different", PolicyState.REVIEW_REQUIRED, "c1"),
    (0.25, "same", PolicyState.AUTO_RESOLVED, "c1"),
))
def test_conflict_interface_preserves_prediction_on_review(tolerance, normalized, state, selected):
    choices = (replace(candidate("c0", "original", 0, original=True), normalized_key="same"),
               replace(candidate("c1", "different", 1), normalized_key=normalized),
               candidate("c2", "low", 0.2))
    scorer = Mock(sha256="generated", raw=Mock(side_effect=[0, 1, -2]))
    mapping = Mock(scorer_sha256="generated", sha256="generated-map")
    mapping.probability.side_effect = [0.625, 0.875, 0.0]
    result = verify_field("field", True, choices, scorer, mapping, VerificationPolicy(0.5, False, tolerance),
                          replacement_margin=0.0, unresolved_conflict=False)
    assert result.selected_candidate_id == selected and result.decision.state is state
    assert result.audit[-1].status == "SCORED" and result.audit[-1].probability == 0
    if tolerance is None:
        assert result.reason == "CONFLICT_TOLERANCE_UNAVAILABLE"


def test_all_methods_account_for_each_eligible_receipt_once():
    manifest, scopes, (normal,) = runner_inputs()
    _, _, (insufficient,) = runner_inputs(insufficient=True)
    inputs = [normal]
    keys = ("generated-failure", "generated-empty", "generated-insufficient", "generated-method-failure")
    for key in keys:
        source = normal.source if key == keys[-1] else insufficient.source
        tokens = () if key in keys[:2] else tuple(replace(t, receipt_id=key) for t in source.tokens)
        source = replace(source, receipt_id=key, gate_result=replace(source.gate_result, receipt_id=key),
                         tokens=tokens, processing_status=(SourceProcessingStatus.OCR_FAILED if key == keys[0]
                                                          else SourceProcessingStatus.OCR_COMPLETED))
        inputs.append(OcrInput(source, source_digest(source)))
    extra = tuple(ReceiptManifestEntry(k, scopes[0].partition_id, "synthetic") for k in keys)
    groups = tuple(RelatedRecordGroup(f"{kind.value}-{k}", kind, (k,), "generated") for k in keys
                   for kind in (RelatedGroupKind.CONTRIBUTOR, RelatedGroupKind.TRANSACTION))
    manifest = replace(manifest, receipts=(*manifest.receipts, *extra), related_groups=(*manifest.related_groups, *groups),
                       cohorts=tuple(replace(c, receipt_ids=(*c.receipt_ids, *keys))
                                     if c.cohort_id == scopes[0].cohort_id else c for c in manifest.cohorts))
    dispatched = []

    def method(source, b2, scope):
        dispatched.append(source.receipt_id)
        if source.receipt_id == keys[-1]:
            raise ArithmeticError("PRIVATE_SCORING_DETAIL")
        return proposed(source, b2, scope)

    frozen = build_prediction(manifest, scopes, tuple(inputs), method)
    packet = json.loads(frozen.payload)
    assert b"PRIVATE_SCORING_DETAIL" not in frozen.payload
    assert sorted(dispatched) == sorted((normal.source.receipt_id, keys[-1]))
    assert packet["ocr_status_by_receipt"] == {i.source.receipt_id: i.source.processing_status.value for i in inputs}
    assert {m["scope"]["system_id"] for m in packet["methods"]} == {"B1", "B2", "B3", "PROPOSED"}
    for entry in packet["methods"]:
        outcomes = entry["outputs"]
        by_id = {o["prediction"]["runtime_receipt_id"]: o for o in outcomes}
        assert len(outcomes) == len(by_id) == len(inputs) == 5
        for item in inputs:
            key = item.source.receipt_id
            out = by_id[key]
            prediction, disp = out["prediction"], out["disposition"]
            assert prediction["provenance"]["source_record_reference"] == item.approved_sha256
            assert disp["gate_result"]["decision"] == item.source.gate_result.decision.value
            assert disp["gate_result"]["gate_result_id"] == item.source.gate_result.gate_result_id
            if key == keys[0] or (key == keys[-1] and entry["scope"]["system_id"] == "PROPOSED"):
                expected = "OCR_FAILED" if key == keys[0] else "METHOD_PRE_RESOLUTION_FAILURE"
                assert disp["state"] == "FAILED" and disp["failure_stage"] == "PRE_RESOLUTION"
                assert disp["failure_reason"] == prediction["state_detail"] == expected
            elif key in keys[1:3]:
                assert disp["state"] == "FALLBACK_NO_UPDATE" and disp["failure_stage"] is None
                assert prediction["state_detail"] == ("OCR_COMPLETED_EMPTY" if key == keys[1]
                                                      else "SOURCE_EVIDENCE_INSUFFICIENT")
            else:
                assert prediction["structured_output_present"] and disp["failure_stage"] is None
                continue
            assert not prediction["structured_output_present"]
            assert prediction["rows"] == prediction["receipt_fields"] == out["decisions"] == []

    from test_research_execution_v1 import RULES, bind, produce_comparison, reference, selection

    matcher = selection(manifest)  # Fixed synthetic alignment, with no selection run.
    references = tuple(reference(i.source.receipt_id) for i in inputs)
    for scope in scopes:
        bound = bind(manifest, scope, frozen, references)
        compared = produce_comparison(bound, matcher, alignment_sha256=matcher.sha256, rules=RULES)
        rates = summarize(compared.receipts, macro_average_available=False, report_price_opportunities=False)
        assert rates["receipt_exact_match"].denominator == rates["pre_resolution_failure"].denominator == 5
        assert rates["fallback"].denominator == 5 and rates["fallback"].numerator == 2
        assert rates["pre_resolution_failure"].numerator == (2 if scope.system_id == "PROPOSED" else 1)


def test_completeness_exception_is_a_pre_resolution_outcome():
    manifest, scopes, inputs = runner_inputs()
    callback = Mock(side_effect=ValueError("PRIVATE_COMPLETENESS_DETAIL"))
    frozen = run_predictions(manifest, scopes, inputs, configuration_sha256="c" * 64,
                             baseline_disposition=baseline_disposition, proposed=proposed,
                             completeness_issues=callback)
    assert callback.call_count == 4 and b"PRIVATE_COMPLETENESS_DETAIL" not in frozen.payload
    for method in json.loads(frozen.payload)["methods"]:
        outcome, = method["outputs"]
        assert outcome["disposition"]["failure_reason"] == "METHOD_PRE_RESOLUTION_FAILURE"
        assert outcome["disposition"]["failure_stage"] == "PRE_RESOLUTION"
        assert not outcome["prediction"]["rows"] and not outcome["decisions"]


def test_malformed_decision_evidence_is_a_method_failure_before_freeze():
    from hashlib import sha256

    def bad_trace(source, b2, scope):
        output = proposed(source, b2, scope)
        trace = "PRIVATE_INVALID_JSON"
        evidence = tuple(trace for _ in output.decisions)
        decisions = tuple(replace(d, decision_evidence_sha256=sha256(trace.encode()).hexdigest())
                          for d in output.decisions)
        return replace(output, decisions=decisions, decision_evidence=evidence)

    frozen = build_prediction(*runner_inputs(), proposed_method=bad_trace)
    records = json.loads(frozen.payload)["methods"]
    assert b"PRIVATE_INVALID_JSON" not in frozen.payload
    for entry in records:
        output, = entry["outputs"]
        if entry["scope"]["system_id"] == "PROPOSED":
            assert output["disposition"]["failure_stage"] == "PRE_RESOLUTION"
            assert output["disposition"]["failure_reason"] == "METHOD_PRE_RESOLUTION_FAILURE"
            assert not output["decisions"] and "evidence_by_field" not in output
        else:
            assert output["prediction"]["structured_output_present"]
