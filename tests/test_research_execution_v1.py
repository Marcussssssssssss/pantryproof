"""Focused coverage for the executable Tier A development path and intake."""

from dataclasses import asdict, replace
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

import pytest

from evaluation.manifest_schema import CohortKind, FittingExclusionEvidenceState, PartitionRole, ReceiptManifestEntry, RelatedGroupKind, RelatedRecordGroup
from evaluation.prediction_schema import PredictionBundle, PredictionProvenance
from evaluation.receipt_join_schema import (
    ReceiptJoinEntry, ReceiptJoinEvidenceKind, ReceiptJoinOutcome, ReceiptJoinSet, serialize_receipt_join_set,
)
from evaluation.reference_intake_v1 import finalized_reference
from evaluation.reference_schema import (
    ReferenceAvailability, ReferenceRecordStatus, ReferenceValue, TierAReferenceReceipt,
    serialize_reference_collection,
)
from evaluation.research_alignment_v1 import AlignmentSelection, MaskedAlignmentLabels, PredictionOrder, align_rows
from evaluation.research_comparison_v1 import (
    ComparisonRules, CriticalAdjudication, _decode_output, bind_comparison, manifest_digest, produce_comparison,
    select_bound_alignment,
)
from evaluation.research_execution_v1 import (
    CandidateContext, CommonCompleteness, FieldPolicy, ProposedPolicy, ResearchExecution, label_candidates,
    ValidationOperatingPoints, select_validation_policies,
)
from evaluation.research_files import read_json, write_artifact
from evaluation.research_metrics_v0 import CriticalEvent, Match, summarize
from evaluation.research_reporting import _json, _metric_rows, write_report
import evaluation.research_runner_v0 as runner
from evaluation.research_policy_v0 import (
    FitConfiguration, FrozenCalibration, FrozenScorer, ValidationSelection, VerificationPolicy, fit_scorer,
)
from evaluation.research_runner_v0 import HeldOutFreeze, FrozenPredictions, OcrInput, canonical_bytes, scope_digest, source_digest
from pipeline.contracts import FieldStatus, PolicyState, ReceiptFieldName as Name
from pipeline.proposed.receipt_correction_v1 import ReceiptMethodConfig
from pipeline.proposed.receipt_resources_v1 import ReceiptResources, load_receipt_resources
from scripts.sroie_pilot_v1 import select_pilot
from test_evaluation_receipt_join import authorization, evidence, join_provenance
import test_evaluation_reference_schema as reference_fixtures
from test_research_workstream_v0 import proposed as generated_output, runner_inputs


ROOT = Path(__file__).resolve().parents[1]
RULES = ComparisonRules("normalization-v0", "synthetic-normalization", "synthetic-matcher", "synthetic-cier")
COMPLETENESS = CommonCompleteness("test-v1", "synthetic-completeness", 1, tuple(Name))


def digest(value):
    return sha256(canonical_bytes(value)).hexdigest()


def reference(receipt_id, descriptions=("MILK", "RICE")):
    schema = reference_fixtures.TierAReferenceSchemaTests()
    rows = []
    for i, description in enumerate(descriptions, 1):
        row = schema.row(i, receipt_id=receipt_id)
        values = (description, "2" if i == 1 else "1", "5.50" if i == 1 else "12.90",
                  "11.00" if i == 1 else "12.90")
        replacements = {label: replace(field, value=ReferenceValue(value))
                        for label, field, value in zip(("description", "quantity", "unit_price", "line_total"),
                                                      row.fields, values, strict=True)}
        rows.append(replace(row, **replacements))
    receipt_fields = [schema.field(f"field-{name.value}", name, value, receipt_id=receipt_id)
                      for name, value in ((Name.STORE_NAME, "PANTRYPROOF TEST MART"),
                                          (Name.PURCHASE_DATE, "2026-10-13"), (Name.RECEIPT_TOTAL, "23.90"))]
    return TierAReferenceReceipt(receipt_id, "synthetic-image", schema.provenance(),
                                 receipt_fields[0], receipt_fields[1], tuple(rows), receipt_fields[2],
                                 ReferenceRecordStatus.FINALIZED)


def run_baselines(manifest, scopes, inputs, completeness=COMPLETENESS):
    config = ResearchExecution(completeness, "synthetic-baselines")
    return config.run(manifest, scopes, inputs, approved_sha256=config.sha256)


def bind(manifest, scope, frozen, references, *, transform_order=lambda x: x, **access):
    packet = json.loads(frozen.payload)
    method, = (m for m in packet["methods"] if m["scope"] == asdict(scope))
    predictions = tuple(_decode_output(o).prediction for o in method["outputs"])
    bundle_id = method["bundle_id"]
    bundle = PredictionBundle(bundle_id, scope, predictions,
                              PredictionProvenance("configuration", packet["configuration_sha256"], "research-runner-v0"))
    entries = tuple(ReceiptJoinEntry(
        f"join-{p.runtime_receipt_id}", ReceiptJoinOutcome.JOINED, p.runtime_receipt_id, p.runtime_receipt_id,
        evidence(ReceiptJoinEvidenceKind.IDENTITY_ASSOCIATION, p.runtime_receipt_id, verified=True),
        join_provenance(p.runtime_receipt_id),
    ) for p in predictions)
    join = ReceiptJoinSet("join", "1", "revision", manifest.manifest_id, manifest.manifest_version,
                          manifest.dataset_version, bundle_id, scope, entries,
                          authorization(verified=True), join_provenance("test"))
    orders = tuple(PredictionOrder(frozen.sha256, bundle_id, p.runtime_receipt_id, p.provenance.recorder_version,
                                   packet["configuration_sha256"], "synthetic-extractor",
                                   transform_order(tuple(r.runtime_row_id for r in p.rows)), "declared", "verified")
                   for p in predictions)
    return bind_comparison(
        frozen, prediction_sha256=frozen.sha256, manifest=manifest, scope=scope, references=references,
        references_sha256=sha256(serialize_reference_collection(references).encode()).hexdigest(), join=join,
        join_sha256=sha256(serialize_receipt_join_set(join, manifest=manifest, prediction_bundle=bundle,
                                                    reference_receipts=references).encode()).hexdigest(),
        orders=orders, orders_sha256=digest([asdict(o) for o in sorted(orders, key=lambda o: o.receipt_id)]),
        **access,
    )


def selection(manifest, threshold=Fraction(1, 3)):
    return AlignmentSelection(manifest_digest(manifest), manifest.alignment_subset.subset_id,
                              (threshold,), (Fraction(1),), threshold, "synthetic-selection", "synthetic-grid")


def baseline_fixture(*, completeness=COMPLETENESS):
    manifest, scopes, inputs = runner_inputs()
    scopes = scopes[:3]
    frozen = run_baselines(manifest, scopes, inputs, completeness)
    return manifest, scopes, inputs, frozen


def test_matcher_prefers_exact_path_and_respects_verified_order():
    manifest, scopes, inputs, frozen = baseline_fixture()
    receipt_id = inputs[0].source.receipt_id
    ref = reference(receipt_id, ("ＲＩＣＥ", "MILK"))
    bound = bind(manifest, scopes[1], frozen, (ref,))
    prediction = bound.receipts[0].output.prediction
    order = bound.receipts[0].order
    rows = align_rows(prediction, ref, order, Fraction(1))
    assert rows.pairs == ((order.row_ids[1], ref.items[0].row_id),)
    assert rows.prediction_only == (order.row_ids[0],)
    reverse = bind(manifest, scopes[1], frozen, (ref,), transform_order=lambda ids: ids[::-1])
    assert len(align_rows(prediction, ref, reverse.receipts[0].order, Fraction(0)).pairs) == 2


def test_hidden_line_is_false_negative_and_cier_without_synthetic_review():
    manifest, scopes, inputs, frozen = baseline_fixture()
    ref = reference(inputs[0].source.receipt_id, ("MILK", "RICE", "HIDDEN BEANS"))
    bound = bind(manifest, scopes[1], frozen, (ref,))
    matcher = selection(manifest)
    packet = produce_comparison(bound, matcher, alignment_sha256=matcher.sha256, rules=RULES)
    row, = packet.receipts
    assert row.disposition is PolicyState.AUTO_RESOLVED
    assert row.critical == (CriticalEvent.OMITTED_PANTRY_ITEM,)
    missed = [field for field in row.fields if field.match is Match.MISSED_REFERENCE]
    assert len(missed) == 4 and all(field.decision is None for field in missed)
    metrics = summarize(packet.receipts, macro_average_available=False, report_price_opportunities=False)
    assert metrics["automatic_cier"].value == 1 and metrics["automatic_coverage"].value == 1
    assert metrics["receipt_exact_match"].value == 0


def test_paired_correct_original_and_wrong_frozen_output_counts_as_harm():
    manifest, scopes, inputs, frozen = baseline_fixture()
    payload = json.loads(frozen.payload)
    method, = (m for m in payload["methods"] if m["scope"]["system_id"] == "B2")
    output, = method["outputs"]
    quantity, = (f for f in output["prediction"]["rows"][0]["fields"] if f["field_name"] == "QUANTITY")
    decision, = (d for d in output["decisions"] if d["field_id"] == quantity["runtime_field_id"])
    quantity["value"] = decision["prediction"] = "3"
    fixture = FrozenPredictions(canonical_bytes(payload))
    bound = bind(manifest, scopes[1], fixture, (reference(inputs[0].source.receipt_id),))
    matcher = selection(manifest)
    rules = replace(RULES, stock_quantity_rule_reference="synthetic-same-stock-units")
    result = produce_comparison(bound, matcher, alignment_sha256=matcher.sha256, rules=rules)
    assert result.receipts[0].critical == (CriticalEvent.STOCK_CHANGING_QUANTITY,)
    summary = summarize(result.receipts, macro_average_available=False, report_price_opportunities=False)
    assert summary["introduced_error_rate"].value == 1
    assert summary["correction_precision"].value == 0 and summary["net_correction_benefit"] == -1


def test_unavailable_reference_description_blocks_alignment_and_bad_order_is_rejected():
    manifest, scopes, inputs, frozen = baseline_fixture()
    ref = reference(inputs[0].source.receipt_id)
    with pytest.raises(ValueError, match="every prediction row"):
        bind(manifest, scopes[1], frozen, (ref,), transform_order=lambda ids: ids[:-1])
    row, other = ref.items
    description = replace(row.description, availability=ReferenceAvailability.UNAVAILABLE,
                          value=None, unavailable_reason="synthetic-illegible")
    unavailable = replace(ref, items=(replace(row, description=description), other))
    bound = bind(manifest, scopes[1], frozen, (unavailable,))
    matcher = selection(manifest)
    with pytest.raises(ValueError, match="Unavailable reference description"):
        produce_comparison(bound, matcher, alignment_sha256=matcher.sha256, rules=RULES)


def training_runs():
    manifest, scopes, inputs = runner_inputs()
    exclusion = replace(manifest.fitting_exclusion_evidence, state=FittingExclusionEvidenceState.INDEPENDENTLY_VERIFIED,
                        verification_reference="synthetic-exclusion-verification")
    manifest = replace(manifest, fitting_exclusion_evidence=exclusion)
    train_id = manifest.alignment_subset.receipt_ids[0]
    source = inputs[0].source
    train = replace(source, receipt_id=train_id, gate_result=replace(source.gate_result, receipt_id=train_id),
                    tokens=tuple(replace(t, receipt_id=train_id) for t in source.tokens))
    train_scopes = tuple(replace(s, partition_id="partition-training") for s in scopes[:3])
    return manifest, scopes[:3], inputs, train_id, train_scopes, (OcrInput(train, source_digest(train)),)


def test_training_only_selection_and_candidate_label_linkage():
    manifest, scopes, inputs, train_id, train_scopes, train_inputs = training_runs()
    train_predictions = run_baselines(manifest, train_scopes, train_inputs)
    train_ref = reference(train_id, ("MLK", "RICE"))
    train = bind(manifest, train_scopes[1], train_predictions, (train_ref,))
    rows = train.receipts[0].order.row_ids
    gold = MaskedAlignmentLabels(train_id, tuple(zip(rows, (r.row_id for r in train_ref.items))), (), (),
                                 "adjudication", "masking")
    grid = (Fraction(0), Fraction(1, 4), Fraction(1, 2))
    matcher = select_bound_alignment(manifest, (train,), {train.bundle.bundle_id: (gold,)}, grid,
                                     grid_reference="grid")
    assert matcher.threshold == Fraction(1, 4) and matcher.scores == (Fraction(2, 3), Fraction(1), Fraction(1))

    val_predictions = run_baselines(manifest, scopes, inputs)
    val_ref = reference(inputs[0].source.receipt_id, ("MLK", "RICE"))
    val = bind(manifest, scopes[1], val_predictions, (val_ref,))
    with pytest.raises(ValueError, match="training comparators"):
        select_bound_alignment(manifest, (val,), {val.bundle.bundle_id: (gold,)}, grid, grid_reference="grid")
    context = CandidateContext(ReceiptResources(), ReceiptMethodConfig(), "synthetic-resource-scope")
    batch = label_candidates(manifest, val, matcher, inputs, alignment_sha256=matcher.sha256,
                             rules=RULES, context=context, approved_context_sha256=context.sha256)
    assert batch.partition_role is PartitionRole.VALIDATION and len(batch.sha256) == 64
    assert any(row.candidate.value == "MILK" and not row.correct for row in batch.examples)
    assert any(row.correct for row in batch.examples)
    assert all(receipt_id == val_ref.receipt_id for receipt_id, *_ in batch.reference_evidence)
    with pytest.raises(ValueError, match="fitting-eligible"):
        label_candidates(manifest, train, matcher, train_inputs, alignment_sha256=matcher.sha256,
                         rules=RULES, context=context, approved_context_sha256=context.sha256)


def test_linked_training_candidates_feed_existing_fitter_without_alignment_receipts():
    manifest, _, _, align_id, scopes, align_inputs = training_runs()
    fit_id = "receipt-scorer-fit"
    added_groups = tuple(replace(g, group_id=f"{g.kind.value}-{fit_id}", receipt_ids=(fit_id,))
                         for g in manifest.related_groups if g.receipt_ids == (align_id,))
    manifest = replace(
        manifest, receipts=(*manifest.receipts, ReceiptManifestEntry(fit_id, "partition-training", "synthetic-intake")),
        related_groups=(*manifest.related_groups, *added_groups),
        cohorts=tuple(replace(c, receipt_ids=(*c.receipt_ids, fit_id)) if c.kind is CohortKind.PRIMARY_TIER_A else c
                      for c in manifest.cohorts),
    )
    source = align_inputs[0].source
    fit_source = replace(source, receipt_id=fit_id, gate_result=replace(source.gate_result, receipt_id=fit_id),
                         tokens=tuple(replace(t, receipt_id=fit_id) for t in source.tokens))
    fit_input = OcrInput(fit_source, source_digest(fit_source))
    predictions = run_baselines(manifest, scopes, (*align_inputs, fit_input))
    bound = bind(manifest, scopes[1], predictions, (reference(align_id), reference(fit_id, ("MLK", "RICE"))))
    matcher = selection(manifest)
    context = CandidateContext(ReceiptResources(), ReceiptMethodConfig(), "synthetic-resource")
    batch = label_candidates(manifest, bound, matcher, (fit_input,), alignment_sha256=matcher.sha256,
                             rules=RULES, context=context, approved_context_sha256=context.sha256)
    assert batch.partition_role is PartitionRole.TRAINING
    assert {example.receipt_id for example in batch.examples} == {fit_id}
    assert {example.correct for example in batch.examples} == {False, True}
    fitted = fit_scorer(manifest, batch.examples, FitConfiguration(iterations=2, learning_rate=0.1, l2=0.1))
    assert fitted.membership_sha256 == manifest_digest(manifest) and len(fitted.sha256) == 64


def synthetic_verified_run(*, resources=None):
    manifest, scopes, inputs = runner_inputs()
    fit = FitConfiguration(iterations=1, learning_rate=0.1, l2=0.1)
    scorer = FrozenScorer(manifest_digest(manifest), "synthetic-fit", fit, (0.0,) * 15)
    calibration = FrozenCalibration(scorer.sha256, "synthetic-cal", fit, 0, 1, 0, 1)
    if resources is None:
        resources = load_receipt_resources(ROOT / "resources/receipt_pricecatcher_kl_v1.json", discrepancy_rule=None)
    context = CandidateContext(resources, ReceiptMethodConfig(), "synthetic-resource")
    rules = tuple(FieldPolicy(name, VerificationPolicy(0.1, name is Name.QUANTITY, conflict_tolerance=0.0), 0.0) for name in Name)
    config = ResearchExecution(COMPLETENESS, "synthetic-baselines", context, scorer, calibration,
                               (ProposedPolicy("config", rules),))
    frozen = config.run(manifest, scopes, inputs, approved_sha256=config.sha256)
    bound = bind(manifest, scopes[3], frozen, (reference(inputs[0].source.receipt_id),))
    return manifest, scopes, inputs, frozen, bound, config


def test_session_one_callback_runs_offline_through_common_freeze_and_oracle():
    manifest, scopes, inputs, frozen, bound, config = synthetic_verified_run()
    assert bound.receipts[0].output.disposition.state is PolicyState.REVIEW_REQUIRED
    assert all(decision.decision_evidence_sha256 for decision in bound.receipts[0].output.decisions)
    matcher = selection(manifest)
    assessed = CriticalAdjudication(bound.receipts[0].reference.receipt_id, bound.bundle.bundle_id, frozen.sha256,
                                     bound.references_sha256, matcher.sha256, RULES.cier_rubric_reference,
                                     "ORACLE", (), "synthetic-critical-review")
    result = produce_comparison(bound, matcher, alignment_sha256=matcher.sha256, rules=RULES,
                                oracle_enabled=True, critical_adjudications=(assessed,))
    assert result.receipts[0].oracle_complete and result.receipts[0].residual_critical == ()
    baseline = bind(manifest, scopes[2], frozen, (reference(inputs[0].source.receipt_id),))
    b3_assessed = replace(assessed, bundle_id=baseline.bundle.bundle_id, stage="AUTOMATIC")
    b3_packet = produce_comparison(baseline, matcher, alignment_sha256=matcher.sha256, rules=RULES,
                                   critical_adjudications=(b3_assessed,))
    operating = select_validation_policies(manifest, b3_packet, (result,), pt1_order=("config",),
                                           pt2_order=("config",), pt1_tolerance=Fraction(0),
                                           bootstrap_seed=0, grid_reference="synthetic-pt1-pt2-grid")
    assert operating.pt1.pt1_status == "NO_VALID_PAIR"
    assert operating.pt2.pt2 == "config" and len(operating.sha256) == 64


def test_structural_completeness_routes_without_inventing_field_decisions():
    manifest, scopes, inputs, frozen = baseline_fixture(completeness=replace(COMPLETENESS, minimum_item_rows=3))
    bound = bind(manifest, scopes[1], frozen, (reference(inputs[0].source.receipt_id),))
    output = bound.receipts[0].output
    assert output.disposition.state is PolicyState.REVIEW_REQUIRED
    assert output.completeness_issues == ("MINIMUM_EMITTED_ITEM_ROWS",)
    assert all(d.state is PolicyState.AUTO_RESOLVED for d in output.decisions)


def test_synthetic_held_out_entry_requires_exact_scope_ocr_and_comparison_rules():
    manifest, scopes, inputs = runner_inputs()
    scopes = tuple(replace(s, partition_id="partition-held-out") for s in scopes[:3])
    source = inputs[0].source
    key = "receipt-held-out"
    source = replace(source, receipt_id=key, gate_result=replace(source.gate_result, receipt_id=key),
                     tokens=tuple(replace(t, receipt_id=key) for t in source.tokens))
    inputs = (OcrInput(source, source_digest(source)),)
    refs = (reference(key),)
    config = ResearchExecution(COMPLETENESS, "synthetic-baselines")
    matcher = selection(manifest)
    empty_selection = ValidationSelection(None, None, manifest_digest(manifest), "partition-validation", "synthetic-grid")
    validation = ValidationOperatingPoints(empty_selection, empty_selection, config.sha256, (), 0, "synthetic-grid")
    freeze = HeldOutFreeze(
        "partition-held-out", "cohort-primary", manifest_digest(manifest), config.sha256, scope_digest(scopes),
        digest({key: inputs[0].approved_sha256}), sha256(serialize_reference_collection(refs).encode()).hexdigest(),
        matcher.sha256, RULES.sha256, validation.sha256, None, None, "synthetic-software", "synthetic-approval",
    )
    with pytest.raises(ValueError, match="Held-out execution requires"):
        config.run(manifest, scopes, inputs, approved_sha256=config.sha256)
    with pytest.raises(ValueError, match="frozen validation selections"):
        config.run(manifest, scopes, inputs, approved_sha256=config.sha256, held_out_freeze=freeze,
                   approved_held_out_sha256=freeze.sha256)
    with pytest.raises(ValueError, match="custodian-approved freeze"):
        config.run(manifest, scopes, (replace(inputs[0], approved_sha256="a" * 64),),
                   approved_sha256=config.sha256, held_out_freeze=freeze,
                   approved_held_out_sha256=freeze.sha256, validation_selection=validation)
    frozen = config.run(manifest, scopes, inputs, approved_sha256=config.sha256, held_out_freeze=freeze,
                        approved_held_out_sha256=freeze.sha256, validation_selection=validation)
    with pytest.raises(ValueError, match="Held-out comparison requires"):
        bind(manifest, scopes[1], frozen, refs)
    bound = bind(manifest, scopes[1], frozen, refs, held_out_freeze=freeze, approved_held_out_sha256=freeze.sha256)
    with pytest.raises(ValueError, match="approved matcher, rubric"):
        produce_comparison(bound, matcher, alignment_sha256=matcher.sha256,
                           rules=replace(RULES, normalization_version="different"))
    assert len(produce_comparison(bound, matcher, alignment_sha256=matcher.sha256, rules=RULES).receipts) == 1


def test_annotation_template_requires_independent_finalized_reference():
    template = json.loads((ROOT / "data/receipt_annotation_template_v1.json").read_text())
    with pytest.raises(ValueError):
        finalized_reference(template["reference"])
    ref = reference("synthetic-intake-receipt")
    assert finalized_reference(json.loads(serialize_reference_collection((ref,)))[0]) == ref


def test_pilot_metadata_selection_is_capped_reproducible_and_keeps_protected_aliases_out():
    plan = json.loads((ROOT / "data/sroie_pilot_template_v1.json").read_text())
    for key in tuple(plan):
        if plan[key] is None:
            plan[key] = f"synthetic-{key}"
    plan["reviewers"] = ["synthetic-reviewer-1", "synthetic-reviewer-2"]
    protected = plan["cross_split_train_ids"][0]
    ids = [protected, *(f"X{i:06d}" for i in range(40))]
    plan["source_train_allowlist"] = [
        {"source_id": item, "sha256": f"{max(0, i - 1):064x}", "relative_path": f"train/img/{item}.jpg"}
        for i, item in enumerate(ids)
    ]
    draw = select_pilot(plan)
    assert len(draw["selected"]) == 30
    assert {row["source_id"] for row in draw["held"]} == {protected, ids[1]}
    shuffled = {**plan, "source_train_allowlist": plan["source_train_allowlist"][::-1]}
    assert select_pilot(shuffled)["selected"] == draw["selected"]
    plan["source_train_allowlist"][0]["relative_path"] = f"test/img/{protected}.jpg"
    with pytest.raises(ValueError, match="source-train"):
        select_pilot(plan)

def test_research_freeze_preserves_retrievable_candidate_evidence():
    _, _, _, frozen, bound, _ = synthetic_verified_run()
    record = json.loads(frozen.payload)
    proposed, = (m for m in record["methods"] if m["scope"]["system_id"] == "PROPOSED")
    output, = proposed["outputs"]
    for decision in bound.receipts[0].output.decisions:
        trace = output["evidence_by_field"][decision.field_id]
        assert sha256(canonical_bytes(trace)).hexdigest() == decision.decision_evidence_sha256
        assert trace["field_id"] == decision.field_id
        assert {s["candidate_id"] for s in trace["scores"]} == {
            c["candidate_id"] for c in trace["candidates"] if c["limit_status"] == "RETAINED"}
        assert trace["final_decision"]["prediction"] == decision.prediction
    for method in record["methods"]:
        if method["scope"]["system_id"] != "PROPOSED":
            assert all("evidence_by_field" not in o for o in method["outputs"])


def test_current_and_historical_a12_trace_through_comparison(monkeypatch):
    # Exercise the actual A12 evidence producer with fixed synthetic responses.
    monkeypatch.setattr(FrozenScorer, "raw", lambda self, candidate: 0.5)
    monkeypatch.setattr(FrozenCalibration, "probability", lambda self, scorer, raw: 0.8)
    manifest, scopes, inputs, frozen, _, _ = synthetic_verified_run(resources=ReceiptResources())
    ref = reference(inputs[0].source.receipt_id)
    current = metric_packet(manifest, scopes[-1], frozen, ref)
    fields = [f for f in current.receipts[0].fields if f.scoring_reach == "TRUE"]
    assert fields and all(f.decision.correctness_probability == 0.8 for f in fields)
    payload = json.loads(frozen.payload)
    output = next(m["outputs"][0] for m in payload["methods"] if m["scope"]["system_id"] == "PROPOSED")
    for decision in output["decisions"]:
        trace = output["evidence_by_field"][decision["field_id"]]
        trace.pop("binding")
        trace["final_decision"].pop("automatic_commit_status")
        decision.pop("automatic_commit_status")
        decision["decision_evidence_sha256"] = digest(trace)
    legacy = metric_packet(manifest, scopes[-1], FrozenPredictions(canonical_bytes(payload)), ref)
    assert [f.scoring_reach for f in legacy.receipts[0].fields] == [f.scoring_reach for f in current.receipts[0].fields]
    assert all(f.decision.correctness_probability is None for f in legacy.receipts[0].fields if f.decision)


def generated_metric_method(source, b2, scope):
    """Emit deterministic A12-shaped evidence, without invoking a scorer or calibration."""
    output = generated_output(source, b2, scope)
    decisions = []
    evidence = []

    def field_result(field, ordinal=None):
        original = final = field.value
        state = PolicyState.AUTO_RESOLVED
        if field.field_name is Name.STORE_NAME:
            original = "OTHER MART"
        elif field.field_name is Name.PURCHASE_DATE:
            final = "2026-10-14"
        elif field.field_name is Name.QUANTITY and ordinal == 0:
            original = final = "3"
        elif field.field_name is Name.UNIT_PRICE and ordinal == 0:
            original, final = "6.00", "7.00"
        elif field.field_name is Name.LINE_TOTAL and ordinal == 0:
            original, state = "13.00", PolicyState.REVIEW_REQUIRED
        elif field.field_name is Name.QUANTITY and ordinal == 1:
            original, final, state = "9", None, PolicyState.REVIEW_REQUIRED
        elif field.field_name is Name.UNIT_PRICE and ordinal == 1:
            original, state = "19.00", PolicyState.REVIEW_REQUIRED
        elif field.field_name is Name.LINE_TOTAL and ordinal == 1:
            original, final, state = None, None, PolicyState.REVIEW_REQUIRED

        values = [original] if original == final else [original, final]
        candidates, scores, inputs = [], [], []
        for index, value in enumerate(values):
            key = f"{field.runtime_field_id}-c{index}"
            candidate = {"candidate_id": key, "value": value, "limit_status": "RETAINED"}
            candidates.append(candidate)
            admitted = final is not None and value is not None
            probability = 0.8 if admitted else None
            status = "SCORED" if admitted else "CONSTRAINT_REJECTED"
            if field.field_name is Name.QUANTITY and ordinal == 0:
                probability, status = None, "PROBABILITY_UNAVAILABLE"
            source_ref = f"synthetic-{key}"
            scores.append({"candidate_id": key, "source_reference": source_ref, "status": status,
                           "raw_score": 0.5 if admitted else None, "probability": probability})
            if admitted:
                inputs.append({**candidate, "source_reference": source_ref})
        decision = runner.FieldDecision(field.runtime_field_id, state, True, original, final,
                                        scores[-1]["probability"])
        trace = {"field_id": decision.field_id, "source": source_digest(source), "final_decision": asdict(decision),
                 "original_candidate_id": candidates[0]["candidate_id"],
                 "final_candidate_id": candidates[-1]["candidate_id"], "candidates": candidates,
                 "scores": scores, "score_inputs": inputs}
        evidence.append(canonical_bytes(trace).decode())
        decisions.append(replace(decision, decision_evidence_sha256=digest(trace)))
        return replace(field, value=final, status=FieldStatus.MISSING if final is None else field.status,
                       unresolved_reason="synthetic abstention" if final is None else None)

    prediction = replace(output.prediction,
                         receipt_fields=tuple(field_result(f) for f in output.prediction.receipt_fields),
                         rows=tuple(replace(row, fields=tuple(field_result(f, i) for f in row.fields))
                                    for i, row in enumerate(output.prediction.rows)))
    produced = runner.SystemOutput(replace(prediction, provenance=PredictionProvenance("generated", source_digest(source), "fixture")),
                                   replace(output.disposition, state=PolicyState.REVIEW_REQUIRED),
                                   tuple(decisions), decision_evidence=tuple(evidence))
    return runner.bind_decision_evidence(produced, scope, "c" * 64)


@pytest.fixture
def metric_run():
    manifest, scopes, inputs = runner_inputs()
    frozen = runner.run_predictions(manifest, scopes, inputs, configuration_sha256="c" * 64,
                                    baseline_disposition=COMPLETENESS.baseline_decisions,
                                    proposed=generated_metric_method)
    ref = reference(inputs[0].source.receipt_id, ("MILK", "RICE", "HIDDEN"))

    def unavailable(f):
        return replace(f, availability=ReferenceAvailability.UNAVAILABLE, value=None,
                       unavailable_reason="synthetic unreadable reference")

    first, second, hidden = ref.items
    ref = replace(ref, receipt_total=unavailable(ref.receipt_total),
                  items=(first, replace(second, line_total=unavailable(second.line_total)), hidden))
    return manifest, scopes, frozen, ref


def metric_packet(manifest, scope, frozen, ref, *, oracle=False, assessments=()):
    bound = bind(manifest, scope, frozen, (ref,))
    matcher = selection(manifest)
    return produce_comparison(bound, matcher, alignment_sha256=matcher.sha256, rules=RULES,
                              oracle_enabled=oracle, critical_adjudications=assessments)


def test_generated_field_populations_in_written_report(metric_run, tmp_path):
    manifest, scopes, frozen, ref = metric_run
    packets = tuple(metric_packet(manifest, s, frozen, ref, oracle=s.system_id == "PROPOSED") for s in scopes)
    proposed = packets[-1]
    fields = proposed.receipts[0].fields
    hidden = [f for f in fields if f.decision is None]
    assert len(hidden) == 4 and all(f.match is Match.MISSED_REFERENCE for f in hidden)
    missed, = [f for f in fields if f.decision and f.original_correct is False and f.decision.prediction is None]
    assert missed.match is Match.MISSED_REFERENCE and missed.scoring_reach == "FALSE"
    assert all(f.decision.automatic_commit_status == "NOT_PERMITTED" for f in fields
               if f.decision and f.decision.state is PolicyState.REVIEW_REQUIRED)
    assert any(f.scoring_reach == "TRUE" and f.decision.correctness_probability is None for f in fields)
    assert len({f.decision.field_id for f in fields if f.decision}) == 11

    selection_record = ValidationSelection(None, None, manifest_digest(manifest), "partition-validation", "fixture")
    fixed = ValidationOperatingPoints(selection_record, selection_record, proposed.execution_sha256, (), 0, "fixture")
    request = {"validation": {"predictions": write_artifact(tmp_path, "generated-predictions.json", frozen.payload)},
               "resource_observations": write_artifact(tmp_path, "generated-resource.json", {
                   "prediction_sha256": frozen.sha256, "configuration_sha256": proposed.execution_sha256,
                   "receipts": {ref.receipt_id: {"status": "UNAVAILABLE", "retailer_id": None, "items": []}},
               })}
    artifacts = write_report(tmp_path, manifest, packets, "validation",
                             {"macro_average_available": False, "bootstrap_seed": 0, "subgroup_minimum_receipts": 1,
                              "source_mode": "SYNTHETIC", "baseline_configurations": ["config"]},
                             {"mode": "full", "rq1_configuration_id": "config", "design_reference": "synthetic"},
                             fixed, request)
    report = read_json(artifacts["results"])
    result = report["metrics"]["PROPOSED/config"]
    assert result["correction_recall"] == {"numerator": 1, "denominator": 6, "value": "1/6", "state": "AVAILABLE"}
    assert result["successful_automatic_corrections"] == 1 and result["adjudicable_incorrect_original_candidates"] == 6
    assert result["correction_precision"]["value"] == result["introduced_error_rate"]["value"] == "1/3"
    assert result["net_correction_benefit"] == 0
    assert result["probability_availability"] == {"numerator": 7, "denominator": 8, "value": "7/8", "state": "AVAILABLE"}
    assert (result["fields_without_frozen_prediction"], result["fields_with_unadjudicable_reference"],
            result["fields_never_reached_scoring"]) == (2, 2, 2)
    assert result["calibration_bins"] == [0] * 8 + [7, 0]
    assert result["ece"] == pytest.approx(abs(5 / 7 - 0.8))
    assert result["brier"] == pytest.approx((5 * 0.2**2 + 2 * 0.8**2) / 7)
    assert result["automatic_coverage"]["denominator"] == result["oracle_policy_completion"]["denominator"] == 1
    baseline = report["metrics"]["B2/config"]
    assert baseline["correction_recall"]["state"] == "NOT_ESTIMABLE"
    assert baseline["probability_availability"]["numerator"] == 0 and baseline["fields_never_reached_scoring"] == 11
    assert baseline["ece"] is baseline["brier"] is None
    assert {"results", "results_summary", "error_evidence", "comparison_packets"} == set(artifacts)


@pytest.mark.parametrize("change", ["candidate", "score_source", "field", "receipt", "method", "configuration", "config_digest", "post_review", "digest"])
def test_scored_evidence_rejects_misbound_predictions(metric_run, change):
    manifest, scopes, frozen, ref = metric_run
    payload = json.loads(frozen.payload)
    output = next(m["outputs"][0] for m in payload["methods"] if m["scope"]["system_id"] == "PROPOSED")
    decision = output["decisions"][0]
    trace = output["evidence_by_field"][decision["field_id"]]
    if change == "candidate":
        trace["final_candidate_id"] = trace["original_candidate_id"]
    elif change == "score_source":
        trace["scores"][-1]["source_reference"] = trace["scores"][0]["source_reference"]
    elif change == "field":
        trace["field_id"] = output["decisions"][1]["field_id"]
    elif change == "receipt":
        trace["binding"]["receipt_id"] = "another-receipt"
    elif change == "method":
        trace["binding"]["scope"]["system_id"] = "B1"
    elif change == "configuration":
        trace["binding"]["scope"]["configuration_id"] = "another-config"
    elif change == "config_digest":
        trace["binding"]["configuration_sha256"] = "e" * 64
    elif change == "post_review":
        decision["prediction"] = output["prediction"]["receipt_fields"][0]["value"] = "edited after review"
    else:
        trace["reason"] = "unbound edit"
    if change != "digest":
        decision["decision_evidence_sha256"] = digest(trace)
    with pytest.raises(ValueError):
        metric_packet(manifest, scopes[-1], FrozenPredictions(canonical_bytes(payload)), ref)


def test_historical_missing_evidence_keeps_unknown_reach_and_b3_original_unavailable(metric_run):
    manifest, scopes, frozen, ref = metric_run
    payload = json.loads(frozen.payload)
    for method in payload["methods"]:
        output = method["outputs"][0]
        output.pop("b3_provenance_by_field", None)
        output.pop("evidence_by_field", None)
        for decision in output["decisions"]:
            decision.pop("automatic_commit_status")
            decision["decision_evidence_sha256"] = None
            if method["scope"]["system_id"] == "B3":
                if decision["prediction"] == "11.00":
                    decision.pop("original_value")
                else:
                    decision["original_value"] = decision["prediction"]
    historical = FrozenPredictions(canonical_bytes(payload))
    for scope in scopes[2:]:
        packet = metric_packet(manifest, scope, historical, ref)
        runtime = [f for f in packet.receipts[0].fields if f.decision]
        report = _json(_metric_rows(packet.receipts, False))
        assert all(f.decision.correctness_probability is None for f in runtime)
        if scope.system_id == "B3":
            assert all(f.decision.original_value is None and f.scoring_reach == "FALSE" for f in runtime)
            assert report["correction_recall_state"] == "UNAVAILABLE"
            assert report["net_correction_benefit"] is report["harmful_corrections"] is None
            assert report["correction_precision"]["state"] == report["introduced_error_rate"]["state"] == "UNAVAILABLE"
        else:
            assert all(f.scoring_reach == "UNKNOWN" for f in runtime)
            assert report["probability_availability"]["denominator"] == 8
            assert report["fields_never_reached_scoring"] == 0


@pytest.mark.parametrize("truth,success,harm", [("11.00", 1, 0), ("12.00", 0, 1)])
def test_real_b3_transformation_through_reporting(monkeypatch, tmp_path, truth, success, harm):
    manifest, scopes, inputs = runner_inputs()
    extract = runner.extract_b2

    def generated_b2(source):
        b2 = extract(source)
        first, second = b2.receipt_output.items
        first = replace(first, line_total=replace(first.line_total, value="12.00"))
        return replace(b2, receipt_output=replace(b2.receipt_output, items=(first, second)))

    monkeypatch.setattr(runner, "extract_b2", generated_b2)
    frozen = run_baselines(manifest, scopes[:3], inputs)
    ref = reference(inputs[0].source.receipt_id)
    first, second = ref.items
    ref = replace(ref, items=(replace(first, line_total=replace(first.line_total, value=ReferenceValue(truth))), second))
    packet = metric_packet(manifest, scopes[2], frozen, ref)
    row, = packet.receipts
    field, = [f for f in row.fields if f.field_name is Name.LINE_TOTAL and f.decision.original_value == "12.00"]
    d = field.decision
    assert (d.prediction, d.correctness_probability, d.automatic_commit_status) == ("11.00", None, "PERMITTED")
    method = next(m for m in json.loads(frozen.payload)["methods"] if m["scope"]["system_id"] == "B3")
    trace = method["outputs"][0]["b3_provenance_by_field"][d.field_id]
    assert digest(trace) == d.decision_evidence_sha256
    assert trace["binding"] == {"receipt_id": ref.receipt_id, "scope": asdict(scopes[2]),
                                "configuration_sha256": packet.execution_sha256}
    assert trace["original_value"] == "12.00" and trace["prediction"] == "11.00"
    candidate, = trace["candidates"]
    assert candidate["source_slices"] == [{"token_id": "item1-total", "start": 0, "end": 5, "text": "11.00"}]
    assert any(e["outcome"] == "CANDIDATE_APPLIED" and e["message"] for e in trace["events"])
    result = _json(_metric_rows((row,), False))
    assert result["successful_automatic_corrections"] == success
    assert result["introduced_error_rate"]["numerator"] == harm
    assert result["net_correction_benefit"] == success - harm
    write_artifact(tmp_path, "b3-change.json", {"reference": truth, "decision": asdict(d), "trace": trace, "metrics": result})


def test_mixed_cier_populations_retain_unresolved_in_both_denominators(tmp_path):
    from evaluation.research_metrics_v0 import classify_pt1, compare_with_b3, oracle_residual_interval

    manifest, scopes, (original,) = runner_inputs()
    keys = ("generated-adjudicated", "generated-unresolved")
    inputs = [original]
    for key in keys:
        source = original.source
        source = replace(source, receipt_id=key, gate_result=replace(source.gate_result, receipt_id=key),
                         tokens=tuple(replace(t, receipt_id=key) for t in source.tokens))
        inputs.append(OcrInput(source, source_digest(source)))
    manifest = replace(
        manifest, receipts=(*manifest.receipts, *(ReceiptManifestEntry(k, scopes[0].partition_id, "generated") for k in keys)),
        related_groups=(*manifest.related_groups, *(RelatedRecordGroup(f"{kind.value}-{k}", kind, (k,), "generated")
                         for k in keys for kind in (RelatedGroupKind.CONTRIBUTOR, RelatedGroupKind.TRANSACTION))),
        cohorts=tuple(replace(c, receipt_ids=(*c.receipt_ids, *keys)) if c.cohort_id == scopes[0].cohort_id else c
                      for c in manifest.cohorts),
    )
    frozen = runner.run_predictions(manifest, scopes, tuple(inputs), configuration_sha256="f" * 64,
                                    baseline_disposition=COMPLETENESS.baseline_decisions, proposed=generated_output)
    refs = (reference(original.source.receipt_id, ("MILK", "RICE", "HIDDEN")), *(reference(k) for k in keys))
    bound = bind(manifest, scopes[-1], frozen, refs)
    matcher = selection(manifest)
    records = tuple(CriticalAdjudication(keys[0], bound.bundle.bundle_id, frozen.sha256, bound.references_sha256,
                                         matcher.sha256, RULES.cier_rubric_reference, stage, (), "synthetic-reviewed")
                    for stage in ("AUTOMATIC", "ORACLE"))
    packet = produce_comparison(bound, matcher, alignment_sha256=matcher.sha256, rules=RULES,
                                critical_adjudications=records, oracle_enabled=True)
    result = _json(_metric_rows(packet.receipts, False))
    for stage in ("automatic_cier", "oracle_residual_cier"):
        assert result[stage + "_population"] == {"eligible": 3, "known_positive": 1, "confirmed_negative": 1,
                                                "unresolved": 1, "state": "UNASSESSABLE"}
        assert result[stage] is None
    for name in ("automatic_coverage", "oracle_policy_completion"):
        assert result[name]["numerator"] == result[name]["denominator"] == 3
    assert oracle_residual_interval(packet.receipts, seed=0).high is None
    baseline = bind(manifest, scopes[2], frozen, refs)
    b3 = produce_comparison(baseline, matcher, alignment_sha256=matcher.sha256, rules=RULES)
    paired = compare_with_b3(packet.receipts, b3.receipts, seed=0)
    write_artifact(tmp_path, "mixed-cier.json", {"metrics": result, "receipt_states": [
        {"receipt_id": r.receipt_id, "automatic_events": r.critical, "oracle_events": r.residual_critical}
        for r in packet.receipts]})
    assert paired.automatic_cier_difference is None
    assert classify_pt1(paired, common_coverage_valid=True)["automatic_cier_reduction"] == "NOT_ASSESSABLE"


@pytest.mark.parametrize("classification", ["positive", "negative", "unresolved"])
def test_both_cier_stage_populations(classification):
    manifest, scopes, inputs = runner_inputs()
    frozen = runner.run_predictions(manifest, scopes, inputs, configuration_sha256="d" * 64,
                                    baseline_disposition=COMPLETENESS.baseline_decisions, proposed=generated_output)
    ref = reference(inputs[0].source.receipt_id)
    bound = bind(manifest, scopes[-1], frozen, (ref,))
    matcher = selection(manifest)
    events = (CriticalEvent.DUPLICATED_PANTRY_ITEM,) if classification == "positive" else ()
    assessments = tuple(CriticalAdjudication(ref.receipt_id, bound.bundle.bundle_id, frozen.sha256,
                                              bound.references_sha256, matcher.sha256, RULES.cier_rubric_reference,
                                              stage, events, "synthetic independent adjudication")
                        for stage in ("AUTOMATIC", "ORACLE") if classification != "unresolved")
    packet = produce_comparison(bound, matcher, alignment_sha256=matcher.sha256, rules=RULES,
                                critical_adjudications=assessments, oracle_enabled=True)
    result = _json(_metric_rows(packet.receipts, False))
    for key in ("automatic_cier", "oracle_residual_cier"):
        assert result[key + "_population"] == {
            "eligible": 1, "known_positive": int(classification == "positive"),
            "confirmed_negative": int(classification == "negative"), "unresolved": int(classification == "unresolved"),
            "state": "UNASSESSABLE" if classification == "unresolved" else "AVAILABLE"}
        if classification == "unresolved":
            assert result[key] is None
        else:
            assert result[key]["value"] == str(int(classification == "positive"))
    assert result["automatic_coverage"]["value"] == result["oracle_policy_completion"]["value"] == "1"


def test_r01e_proposed_remains_not_ready_without_activation(monkeypatch):
    from evaluation import research_execution_v1 as execution, research_policy_v0 as policy
    from pipeline.proposed import receipt_research_v1 as receipt_method

    def forbidden(*args, **kwargs):
        pytest.fail("Unconfigured research reached dispatch, verification, fitting or policy selection")

    for module, name in (
        (execution, "run_predictions"), (execution, "ReceiptVerification"),
        (receipt_method, "policy_candidate_evidence"), (receipt_method, "select_field_candidates"),
        (receipt_method, "finalize_field"), (policy, "fit_scorer"), (policy, "fit_calibration"),
        (execution, "select_validation_policies"), (execution, "select_operating_points"),
        (policy, "select_operating_points"),
    ):
        monkeypatch.setattr(module, name, forbidden)

    manifest, scopes, inputs = runner_inputs()
    config = ResearchExecution(COMPLETENESS, "synthetic-baselines")
    assert config.candidate_context is config.scorer is config.calibration is None
    assert config.proposed_policies == () and scopes[-1].system_id == "PROPOSED"
    with pytest.raises(ValueError, match="Run scopes must use the declared proposed policies"):
        config.run(manifest, scopes, inputs, approved_sha256=config.sha256)

    # Exercise the real readiness branch with the generated B2 result and no verifier.
    baseline = runner.extract_b2(inputs[0].source)
    context = CandidateContext(ReceiptResources(), ReceiptMethodConfig(), "synthetic-resource")
    result = context.run(baseline)
    assert result.state is receipt_method.ResearchMethodState.NOT_READY
    assert result.correction.baseline is baseline
    assert result.output is None and result.receipt_output is None and result.audits == ()


def r01d_inputs(monkeypatch):
    """An independent byte-level issuer for the synthetic study and its three manifests."""
    from types import SimpleNamespace
    from evaluation import research_files, research_workflow as workflow

    paths = {
        "B1": ("pipeline/baseline_b1.py", "docs/b1_freeze_manifest_v1.yaml"),
        "B2": ("pipeline/layout_b2.py", "docs/b2_freeze_manifest_v0.yaml"),
        "B3": ("pipeline/baseline_b3.py", "docs/b3_freeze_manifest_v0.yaml"),
    }
    files = {"pipeline/contracts.py": b"generated shared contracts\n"}
    profile_path = "config/offline_ocr_batch_runtime_v1.json"
    authority = json.loads((ROOT / profile_path).read_bytes())
    files[profile_path] = canonical_bytes({"runtime": authority["runtime"], "packages": authority["packages"]})
    identities = {}
    for name, (source_path, manifest_path) in paths.items():
        files[source_path] = f"# generated {name}\r\n".encode()
        implementation = sha256(files[source_path]).hexdigest()
        manifest = (f"# generated {name}\r\nalgorithm:\r\n"
                    f'  implementation_sha256: "{implementation}"\r\n'
                    '  manifest_sha256: "__SELF_HASH__"  # preserve this comment\r\n')
        if name == "B3":
            manifest += ("required_upstream:\r\n"
                         f'  manifest_sha256: "{identities["B2"]["manifest_sha256"]}"\r\n'
                         f'  implementation_sha256: "{identities["B2"]["implementation_sha256"]}"\r\n')
        raw = manifest.encode()
        manifest_hash = sha256(raw).hexdigest()
        files[manifest_path] = raw.replace(b"__SELF_HASH__", manifest_hash.encode())
        identities[name] = {"implementation_sha256": implementation, "manifest_sha256": manifest_hash}

    study = {
        "schema": "pantryproof-research-study-v1", "source_mode": "SYNTHETIC_SOFTWARE_VERIFICATION",
        "baseline_freeze_reference": "generated-only", "completeness": asdict(COMPLETENESS),
        "software_identity": {
            "baseline_manifest_sha256": {name: v["manifest_sha256"] for name, v in identities.items()},
            "shared_contract_sha256": sha256(files["pipeline/contracts.py"]).hexdigest(),
            "runtime_profile_sha256": sha256(files[profile_path]).hexdigest(), "matcher_unicode_profile": "16.0.0",
        },
    }
    def pin_study():
        files["generated-study"] = json.dumps(study, indent=2).encode() + b"\n"
        return {"study": {"path": "generated-study", "sha256": sha256(files["generated-study"]).hexdigest()}}

    monkeypatch.setattr(workflow, "_identity_bytes", files.__getitem__)
    monkeypatch.setattr(research_files, "checked_path", lambda path: SimpleNamespace(read_bytes=lambda: files[path]))
    return study, pin_study, files, paths, identities


def test_r01d_identity_binding_accepts_matching_generated_configuration(monkeypatch):
    from evaluation import research_workflow as workflow

    study, pin, files, paths, expected = r01d_inputs(monkeypatch)
    request = pin()
    before = files.copy()
    assert workflow.verify_study_identity(study, request, unicode_profile="16.0.0") == expected
    assert files == before
    b3 = files[paths["B3"][1]].split(b"required_upstream:\r\n")[1]
    assert all(value.encode() in b3 for value in expected["B2"].values())
    configured = workflow._execution(study)
    assert configured.proposed_policies == () and configured.scorer is configured.calibration is None
    assert configured.baseline_freeze_reference == digest([study["baseline_freeze_reference"], study["software_identity"]])


def _r03_binding_record(manifest, scope, frozen, references, monkeypatch):
    # Reuse the accepted synthetic join and order witness factory.
    with monkeypatch.context() as patch:
        patch.setitem(bind.__globals__, "bind_comparison", lambda *_, **kw: {
            "join": asdict(kw["join"]), "join_sha256": kw["join_sha256"],
            "orders": [asdict(order) for order in kw["orders"]], "orders_sha256": kw["orders_sha256"],
        })
        return bind(manifest, scope, frozen, references)


@pytest.mark.parametrize("fault", [None, "witness", "release", "changed-references", "study", "scope",
                                    "ocr-map", "matcher", "rules", "cross-mode", "early-labels"])
def test_r03_generated_baseline_only_held_out(fault, tmp_path, monkeypatch):
    from evaluation import research_workflow as flow
    from evaluation.research_files import read_references

    manifest, _, inputs = runner_inputs()
    key = "receipt-held-out"
    source = inputs[0].source
    source = replace(source, receipt_id=key, gate_result=replace(source.gate_result, receipt_id=key),
                     tokens=tuple(replace(t, receipt_id=key) for t in source.tokens))
    refs = (reference(key, ("MILK", "MILK", "HIDDEN")),)
    refs = (replace(refs[0], receipt_total=replace(refs[0].receipt_total,
                    availability=ReferenceAvailability.UNAVAILABLE, value=None, unavailable_reason="fixture")),)
    matcher = replace(selection(manifest), unicode_profile=flow.UNICODE_PROFILE if hasattr(flow,"UNICODE_PROFILE") else "16.0.0")
    monkeypatch.setattr(flow, "verify_study_identity", lambda *_a, **_kw: None)
    monkeypatch.setattr("evaluation.research_comparison_v1.UNICODE_PROFILE", matcher.unicode_profile)
    study = dict(source_mode="SYNTHETIC_SOFTWARE_VERIFICATION", baseline_freeze_reference="synthetic-baselines",
                 software_identity={}, baseline_configurations={"B1":"b1","B2":"b2","B3":"b3"}, cohort_id="cohort-primary",
                 completeness=asdict(COMPLETENESS), comparison_rules=asdict(RULES), approved_matcher_sha256=matcher.sha256,
                 macro_average_available=True, bootstrap_seed=None, subgroup_minimum_receipts=None)
    def directory(name):
        p=tmp_path/name
        p.mkdir()
        return p
    staging = directory("metadata")
    study_pin = write_artifact(staging, "study.json", study)
    matcher_record = asdict(matcher)
    matcher_record.update(grid=list(map(str,matcher.grid)),scores=list(map(str,matcher.scores)),threshold=str(matcher.threshold))
    matcher_pin = write_artifact(staging, "alignment.json", matcher_record)
    ocr_sha = source_digest(source)
    refs_raw = serialize_reference_collection(refs).encode()
    request = dict(study=study_pin, run_id="generated-baselines", alignment=matcher_pin,
                   authorization_reference="synthetic-execution",
                   held_out_ocr_hashes=write_artifact(staging,"ocr-map.json",{key:ocr_sha}),
                   held_out_references_sha256=sha256(refs_raw).hexdigest(),
                   software_freeze_reference="synthetic-software",
                   held_out_custody_reference="synthetic-custody", held_out_authorization_record_reference="synthetic-heldout")
    def refuse(*_a, **_kw):
        pytest.fail("Gold Reference read before release")
    monkeypatch.setattr(flow, "read_references", refuse)
    prepared = flow.prepare_baseline_held_out_freeze(manifest,study,request,directory("freeze"),matcher.unicode_profile)
    request.update(freeze=prepared["freeze_proposal"],approved_freeze_sha256=prepared["proposed_freeze_sha256"],
                   ocr=write_artifact(staging,"ocr.json",{key:{"source":asdict(source),"approved_sha256":ocr_sha}}))
    if fault == "study":
        request["study"] = dict(study_pin,sha256="4"*64)
    elif fault == "scope":
        request["run_id"] = "different-run"
    elif fault == "ocr-map":
        request["ocr"] = write_artifact(staging,"other-ocr.json",{key:{"source":asdict(source),"approved_sha256":"b"*64}})
    elif fault == "matcher":
        study["approved_matcher_sha256"] = "8"*64
    elif fault == "rules":
        study["comparison_rules"] = asdict(replace(RULES, normalization_version="fixture-other"))
    elif fault == "cross-mode":
        freeze = read_json(request["freeze"])
        for name in ("study_sha256","custody_reference","schema"):
            del freeze[name]
        freeze.update(validation_selection_sha256="7"*64,pt1_configuration_id=None,pt2_configuration_id=None)
        request["freeze"] = write_artifact(staging, "proposed-freeze.json",freeze)
    elif fault == "early-labels":
        request["references"] = {"path": str(staging/"sealed-unavailable.json"),"sha256":"0"*64}
    if fault in ("study","scope","ocr-map","matcher","rules","cross-mode","early-labels"):
        with pytest.raises(ValueError):
            flow.predict_baseline_held_out(manifest,study,request,directory("predictions"),matcher.unicode_profile)
        return

    result = flow.predict_baseline_held_out(manifest,study,request,directory("predictions"),matcher.unicode_profile)
    frozen = FrozenPredictions(Path(result["predictions"]["path"]).read_bytes())
    payload = json.loads(frozen.payload)
    scopes, eligible = flow._scopes(manifest,study,PartitionRole.HELD_OUT_TEST,request["run_id"])
    assert eligible == {key}
    assert [method["scope"]["system_id"] for method in payload["methods"]] == ["B1","B2","B3"]
    bindings = {method["bundle_id"]: _r03_binding_record(manifest,scope,frozen,refs,monkeypatch)
                for method, scope in zip(payload["methods"],scopes,strict=True)}
    data = {"predictions":result["predictions"],"order_witness":result["order_witness"],
            "bindings":write_artifact(staging,"bindings.json",bindings),
            "references":write_artifact(staging,"references.json",refs_raw)}
    report = dict(request, baseline=data, authorization_reference="synthetic-evaluation",
                  evaluation_custody_reference="synthetic-evaluator-custody")
    release = dict(schema="pantryproof-baseline-reference-release-v1",authorization_reference=report["authorization_reference"],
                   custody_reference=report["evaluation_custody_reference"],study_sha256=study_pin["sha256"],
                   configuration_sha256=payload["configuration_sha256"],scopes_sha256=scope_digest(scopes),
                   ocr_manifest_sha256=digest({key:ocr_sha}),prediction_sha256=frozen.sha256,
                   order_witness_sha256=data["order_witness"]["sha256"],bindings_sha256=data["bindings"]["sha256"],
                   references_sha256=data["references"]["sha256"],matcher_sha256=matcher.sha256,comparison_rules_sha256=RULES.sha256,
                   held_out_freeze_sha256=request["approved_freeze_sha256"])
    if fault == "witness":
        data["order_witness"] = write_artifact(staging,"other-order.json",{"prediction_sha256":"0"*64,"bundles":[]})
    if fault == "release":
        release["prediction_sha256"]="0"*64
    if fault == "changed-references":
        data["references"]["sha256"]="4"*64
    report["reference_release"] = write_artifact(staging,"release.json",release)
    if fault:
        with pytest.raises(ValueError):
            flow.report_baseline_held_out(manifest,study,report,directory("report"),matcher.unicode_profile)
        return
    monkeypatch.setattr(flow,"read_references",read_references)
    evidence = flow.report_baseline_held_out(manifest,study,report,directory("report"),matcher.unicode_profile)
    metrics = read_json(evidence["results"])
    assert metrics["partition"] == "HELD_OUT_TEST" and set(metrics["metrics"]) == {"B1","B2","B3"}
    assert all(method["eligible_receipts"]==1 and len(method["fields"])==7 for method in metrics["metrics"].values())
    assert len(Path(evidence["results_csv"]["path"]).read_text().splitlines()) == 22
    b2 = metrics["metrics"]["B2"]
    assert b2["fields"]["RECEIPT_TOTAL"]["unadjudicable"] == 1
    assert b2["fields"]["ITEM_DESCRIPTION"]["fn"] >= 1
    assert b2["receipt_exact_match"]["denominator"] == 1
    assert Path(evidence["chapter_5_tables"]["path"]).is_file()


def test_r03_generated_validation_report_declares_scope_and_cier(metric_run,tmp_path):
    from evaluation.research_reporting import write_baseline_report

    manifest, scopes, frozen, ref = metric_run
    baselines = tuple(metric_packet(manifest,scope,frozen,ref) for scope in scopes if scope.system_id!="PROPOSED")
    clean = json.loads(frozen.payload)
    clean["methods"] = [m for m in clean["methods"] if m["scope"]["system_id"]!="PROPOSED"]
    study = {"macro_average_available": True, "bootstrap_seed": None,"subgroup_minimum_receipts":None,
             "source_mode":"SYNTHETIC_SOFTWARE_VERIFICATION"}
    out = write_baseline_report(tmp_path,manifest,baselines,PartitionRole.VALIDATION,study,canonical_bytes(clean),{})
    result = read_json(out["results"])
    assert result["partition"] == "VALIDATION"
    for method in result["metrics"].values():
        counts = method["fields"]["ITEM_DESCRIPTION"]
        assert counts["recall"]["denominator"] == counts["reference_support"] == counts["tp"] + counts["fn"]
        assert counts["precision"]["denominator"] == counts["tp"] + counts["fp"]
        assert method["fields"]["RECEIPT_TOTAL"]["unadjudicable"] == 1
        assert method["automatic_cier_population"]["eligible"] == method["automatic_coverage"]["numerator"]
        assert method["oracle_residual_cier_population"]["state"] == "NOT_APPLICABLE"


def test_r03_generated_validation_stage_binds_sealed_order_before_gold(tmp_path, monkeypatch):
    from evaluation import research_workflow as flow

    manifest, _, inputs = runner_inputs()
    matcher = replace(selection(manifest), unicode_profile="16.0.0")
    monkeypatch.setattr(flow, "verify_study_identity", lambda *_a, **_kw: None)
    monkeypatch.setattr("evaluation.research_comparison_v1.UNICODE_PROFILE", "16.0.0")
    study = dict(source_mode="SYNTHETIC_SOFTWARE_VERIFICATION", baseline_freeze_reference="fixture",
                 software_identity={}, baseline_configurations={"B1":"b1","B2":"b2","B3":"b3"}, cohort_id="cohort-primary",
                 completeness=asdict(COMPLETENESS), comparison_rules=asdict(RULES), approved_matcher_sha256=matcher.sha256,
                 macro_average_available=False, bootstrap_seed=None, subgroup_minimum_receipts=None)
    study_pin = write_artifact(tmp_path,"study.json",study)
    alignment = asdict(matcher)
    alignment.update(grid=["1/3"],scores=["1"],threshold="1/3")
    ocr = {i.source.receipt_id: {"source":asdict(i.source),"approved_sha256":i.approved_sha256} for i in inputs}
    request = dict(study=study_pin, role="VALIDATION", run_id="frozen-validate", authorization_reference="synthetic-eval",
                   evaluation_custody_reference="evaluator",
                   alignment=write_artifact(tmp_path,"align.json",alignment),
                   ocr=write_artifact(tmp_path,"ocr.json",ocr))
    prediction_dir = tmp_path/"predictions"
    prediction_dir.mkdir()
    prediction = flow.baseline(manifest,study,request,prediction_dir)
    frozen = FrozenPredictions(Path(prediction["predictions"]["path"]).read_bytes())
    payload = json.loads(frozen.payload)
    scopes, keys = flow._scopes(manifest,study,PartitionRole.VALIDATION,request["run_id"])
    assert keys == set(ocr)
    refs = tuple(reference(key) for key in sorted(keys))
    bindings = {m["bundle_id"]:_r03_binding_record(manifest,scope,frozen,refs,monkeypatch)
                for m,scope in zip(payload["methods"],scopes,strict=True)}
    data = dict(predictions=prediction["predictions"], order_witness=prediction["order_witness"],
                references=write_artifact(tmp_path,"references.json",serialize_reference_collection(refs).encode()),
                bindings=write_artifact(tmp_path,"bindings.json",bindings))
    expected = dict(schema="pantryproof-baseline-reference-release-v1",authorization_reference="synthetic-eval",
                    custody_reference="evaluator",study_sha256=study_pin["sha256"],
                    configuration_sha256=payload["configuration_sha256"],scopes_sha256=scope_digest(scopes),
                    ocr_manifest_sha256=digest(payload["ocr_sha256_by_receipt"]),prediction_sha256=frozen.sha256,
                    order_witness_sha256=data["order_witness"]["sha256"],bindings_sha256=data["bindings"]["sha256"],
                    references_sha256=data["references"]["sha256"],matcher_sha256=matcher.sha256,comparison_rules_sha256=RULES.sha256,
                    held_out_freeze_sha256=None)
    request.update(baseline=data, reference_release=write_artifact(tmp_path,"release.json",expected))
    report_dir = tmp_path/"report"
    report_dir.mkdir()
    report = flow.report_baseline(manifest,study,request,report_dir,"16.0.0")
    assert read_json(report["results"])["partition"] == "VALIDATION"
