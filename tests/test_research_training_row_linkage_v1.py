"""Focused checks for the B2 TRAINING row-linkage amendment, without an optimizer."""

from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
import os
from types import SimpleNamespace

import pytest

from evaluation import research_execution_v1 as execution
from evaluation import research_policy_v0 as policy
from evaluation import research_workflow as workflow
from evaluation.manifest_schema import CohortKind, PartitionRole, ReceiptManifestEntry
from evaluation.prediction_schema import (
    PredictionExecutionState, PredictionField, PredictionItemRow, PredictionProvenance, PredictionReceipt,
)
from evaluation.reference_schema import ReferenceAvailability
from evaluation.research_alignment_v1 import PredictionOrder
from evaluation.research_comparison_v1 import BoundComparison, BoundReceipt, manifest_digest
from evaluation.research_runner_v0 import FrozenPredictions, OcrInput, canonical_bytes, source_digest
from evaluation.research_training_row_linkage_v1 import (
    APPROVAL_REFERENCE, APPROVED_ZIP_SHA256, AdjudicatedGoldDescription, TrainingRowLinkageAdjudication,
    TrainingRowLinkageCase, read_training_row_linkage,
)
from pipeline.contracts import FieldStatus, ReceiptExtractionStatus, ReceiptFieldName as Name
from pipeline.proposed.receipt_correction_v1 import ReceiptMethodConfig
from pipeline.proposed.receipt_resources_v1 import ReceiptResources
from test_research_execution_v1 import RULES, reference, selection
from test_research_workstream_v0 import candidate, fit_manifest, runner_inputs


# Synthetic capture identifiers. The separately pinned ZIP test uses Tai's exact identities.
CASE_LAYOUTS = (("c054", 3, 2, (0,)), ("c059", 1, 4, (2,)), ("c016", 0, 3, (0, 2)))
ORDINARY = "fitting-train"
MISSING = ReferenceAvailability.UNAVAILABLE


def _unavailable(field):
    return replace(field, availability=MISSING, value=None, unavailable_reason="synthetic unavailable")


@pytest.fixture
def synthetic(monkeypatch):
    manifest = fit_manifest()
    cases_by_id = {f"fixture-{case_id}": (case_id, n_pred, n_gold, missing)
                   for case_id, n_pred, n_gold, missing in CASE_LAYOUTS}
    added_ids = tuple(cases_by_id)
    groups = tuple(replace(group, group_id=f"{group.kind.value}-{identifier}", receipt_ids=(identifier,))
                   for identifier in added_ids for group in manifest.related_groups
                   if group.receipt_ids == (ORDINARY,))
    manifest = replace(
        manifest,
        receipts=(*manifest.receipts, *(ReceiptManifestEntry(rid, "partition-training", "synthetic")
                                        for rid in added_ids)),
        related_groups=(*manifest.related_groups, *groups),
        cohorts=tuple(replace(cohort, receipt_ids=(*cohort.receipt_ids, *added_ids))
                      if cohort.kind is CohortKind.PRIMARY_TIER_A else cohort for cohort in manifest.cohorts),
    )
    _, scopes, (sample,) = runner_inputs()
    scope = replace(scopes[1], partition_id="partition-training")
    matcher = selection(manifest, Fraction(3, 5))
    context = execution.CandidateContext(ReceiptResources(), ReceiptMethodConfig(), "fixture-context")
    frozen = FrozenPredictions(b'{"fixture":"row-linkage"}')
    ocr, receipts, intermediates, cases = [], [], {}, []
    for receipt_id in (*added_ids, ORDINARY):
        case_id, n_pred, n_gold, missing = cases_by_id.get(receipt_id, ("", 2, 2, ()))
        source = replace(sample.source, receipt_id=receipt_id,
                         gate_result=replace(sample.source.gate_result, receipt_id=receipt_id),
                         tokens=tuple(replace(t, receipt_id=receipt_id) for t in sample.source.tokens))
        source_sha = source_digest(source)
        ocr.append(OcrInput(source, source_sha))
        ref = reference(receipt_id, ("MILK", "RICE", "BEANS", "FLOUR")[:n_gold])
        ref = replace(ref, items=tuple(replace(row, description=_unavailable(row.description)) if i in missing else row
                                       for i, row in enumerate(ref.items)))
        if case_id == "c059":
            ref = replace(ref, receipt_total=_unavailable(ref.receipt_total))

        def field(name, value, row_id=None):
            return PredictionField(f"{row_id or 'header'}-{name.value}", receipt_id, name,
                                   FieldStatus.EXTRACTED, item_row_id=row_id, value=value,
                                   source_token_ids=(source.tokens[0].token_id,))

        headers = (field(Name.STORE_NAME, "PANTRYPROOF TEST MART"), field(Name.RECEIPT_TOTAL, "23.90"))
        rows = tuple(PredictionItemRow(f"row-{i}", receipt_id, i,
                                       (field(Name.ITEM_DESCRIPTION, desc, f"row-{i}"),))
                     for i, desc in enumerate(("MILK", "RICE", "BEANS")[:n_pred]))
        provenance = PredictionProvenance("fixture", source_sha, "synthetic-recorder")
        prediction = PredictionReceipt(receipt_id, True, PredictionExecutionState.STRUCTURED_OUTPUT,
                                       ReceiptExtractionStatus.EXTRACTED, headers, rows, provenance)
        order = PredictionOrder(frozen.sha256, "fixture-b2", receipt_id, provenance.recorder_version,
                                "synthetic-producer", "synthetic-b2", tuple(row.runtime_row_id for row in rows),
                                "declared-order", "verified-order")
        receipts.append(BoundReceipt(SimpleNamespace(prediction=prediction), ref, order, source_sha, "synthetic"))
        store, total = headers
        candidates = {
            store.runtime_field_id: (candidate("other", "OTHER STORE", 0),
                                     candidate("c0", store.value, 1, original=True)),
            total.runtime_field_id: (candidate("c0", total.value, 1, original=True),),
        }
        for row in rows:
            description, = row.fields
            candidates[description.runtime_field_id] = (candidate("c0", description.value, 1, original=True),)
        intermediates[receipt_id] = SimpleNamespace(
            prediction=prediction, candidates=candidates,
            receipt_output=SimpleNamespace(items=tuple(SimpleNamespace(row_id=r.runtime_row_id) for r in rows)),
        )
        if case_id:
            descriptions = tuple(AdjudicatedGoldDescription(
                row.row_id, row.source_order, row.description.field_id,
                MISSING if case_id == "c016" and i == 1 else row.description.availability,
                row.description.availability, row.description.adjudication_event_id,
            ) for i, row in enumerate(ref.items))
            cases.append(TrainingRowLinkageCase(
                case_id, order, (), order.row_ids, tuple(row.row_id for row in ref.items), descriptions, source_sha,
            ))

    def forbidden(*_args, **_kwargs):
        pytest.fail("Extraction, fitting and calibration are forbidden in these tests")

    monkeypatch.setattr(execution, "extract_b2", forbidden)
    monkeypatch.setattr(policy, "_logistic_fit", forbidden)
    monkeypatch.setattr(workflow, "_train_model", forbidden)
    monkeypatch.setattr(execution, "adapt_b2_result_to_prediction_receipt",
                        lambda intermediate, **_kwargs: intermediate.prediction)
    monkeypatch.setattr(execution.CandidateContext, "run",
                        lambda _context, intermediate: SimpleNamespace(correction=intermediate.candidates))
    monkeypatch.setattr(execution, "policy_candidate_evidence", lambda candidates: candidates)
    bundle = SimpleNamespace(scope=scope, bundle_id="fixture-b2",
                             provenance=SimpleNamespace(source_record_reference="fixture-baseline"))
    bound = BoundComparison(frozen, bundle,
                            manifest_digest(manifest), PartitionRole.TRAINING,
                            "fixture-references", "fixture-joins", "fixture-orders", tuple(receipts))
    roster = sha256(canonical_bytes(sorted(r.reference.receipt_id for r in receipts))).hexdigest()
    adjudication = TrainingRowLinkageAdjudication(
        APPROVAL_REFERENCE, "fixture-zip", "fixture-json", "fixture-release", "fixture-study", matcher.sha256,
        bound.bundle.bundle_id, frozen.sha256, bound.references_sha256, bound.join_sha256, bound.orders_sha256,
        roster, tuple(cases),
    )

    def build(*, comparison=bound, ocr_inputs=tuple(ocr), linkage=adjudication, selection_record=matcher):
        return execution.label_candidates(
            manifest, comparison, selection_record, ocr_inputs, alignment_sha256=selection_record.sha256,
            rules=RULES, context=context, approved_context_sha256=context.sha256,
            intermediates=intermediates, training_row_linkage=linkage,
        )
    return SimpleNamespace(bound=bound, ocr=tuple(ocr), build=build, linkage=adjudication, matcher=matcher,
                           intermediates=intermediates, manifest=manifest, context=context)


def test_three_zero_match_cases_keep_every_row_and_the_original_gold_provenance(synthetic):
    batch = synthetic.build()
    assert batch.training_row_linkage == synthetic.linkage
    cases = {case.case_id: case for case in batch.training_row_linkage.cases}
    for case_id, n_pred, n_gold, missing in CASE_LAYOUTS:
        case = cases[case_id]
        assert case.pairs == ()
        assert len(set(case.prediction_only)) == n_pred == len(case.prediction_only)
        assert len(set(case.reference_only)) == n_gold == len(case.reference_only)
        assert sum(row.adopted_availability is MISSING for row in case.gold_descriptions) == len(missing)
    unavailable = tuple(row.description for receipt in sorted(synthetic.bound.receipts, key=lambda r: r.reference.receipt_id)
                        for row in receipt.reference.items if row.description.availability is MISSING)
    assert len(unavailable) == 4
    assert batch.unavailable_gold_descriptions == unavailable
    assert all(field.value is None and field.unavailable_reason for field in batch.unavailable_gold_descriptions)
    corrected = cases["c016"].gold_descriptions[1]
    assert corrected.original_availability is MISSING
    assert corrected.adopted_availability is ReferenceAvailability.AVAILABLE


def test_amendment_labels_only_independently_pairable_headers_and_keeps_ordinary_labels(synthetic):
    batch = synthetic.build()
    assert {e.receipt_id for e in batch.examples} == {item.source.receipt_id for item in synthetic.ocr}
    for case_id, *_ in CASE_LAYOUTS:
        affected = [e for e in batch.examples if e.receipt_id == f"fixture-{case_id}"]
        assert all(e.field_id.startswith("header-") for e in affected)
        assert len(affected) == (2 if case_id == "c059" else 3)
    ordinary = replace(synthetic.bound, receipts=(synthetic.bound.receipts[-1],))
    ordinary_batch = synthetic.build(comparison=ordinary, ocr_inputs=(synthetic.ocr[-1],), linkage=None)
    assert tuple(e for e in batch.examples if e.receipt_id == ORDINARY) == ordinary_batch.examples
    assert type(ordinary_batch) is execution.CandidateLabelBatch
    assert batch.candidate_example_counts == {"denominator": 13, "positive": 9, "negative": 4}


def test_ordinary_matcher_still_blocks_unavailable_descriptions_without_amendment(synthetic):
    with pytest.raises(ValueError, match="Unavailable reference description blocks line alignment"):
        synthetic.build(linkage=None)


def test_canonical_label_batch_survives_reordered_receipt_inputs(synthetic):
    first = synthetic.build()
    second = synthetic.build(comparison=replace(synthetic.bound, receipts=synthetic.bound.receipts[::-1]),
                             ocr_inputs=synthetic.ocr[::-1])
    assert first == second
    assert first.sha256 == second.sha256


def test_candidate_counts_require_both_observed_classes_in_complete_batch(synthetic):
    for intermediate in synthetic.intermediates.values():
        intermediate.candidates["header-STORE_NAME"] = tuple(
            value for value in intermediate.candidates["header-STORE_NAME"] if value.is_original
        )
    with pytest.raises(policy.NotAssessable, match="adjudicated positive and negative examples"):
        synthetic.build()


@pytest.mark.parametrize("change,error", [
    ({"pairs": (("row-0", "invented"),)}, "exact structured B2 receipt"),
    ({"prediction_only": ("row-0", "row-0", "row-2")}, "every frozen prediction and Gold row exactly once"),
    ({"reference_only": ()}, "every frozen prediction and Gold row exactly once"),
    ({"ocr_sha256": "wrong-source"}, "exact structured B2 receipt"),
])
def test_incomplete_or_changed_row_evidence_refuses_a_complete_batch(synthetic, change, error):
    first, *other = synthetic.linkage.cases
    swapped = replace(synthetic.linkage, cases=(replace(first, **change), *other))
    with pytest.raises(ValueError, match=error):
        synthetic.build(linkage=swapped)


def test_gold_description_event_must_match_frozen_value(synthetic):
    first, *other = synthetic.linkage.cases
    initial, *gold = first.gold_descriptions
    changed = replace(initial, adopted_adjudication_event_id="different-event")
    swapped = replace(synthetic.linkage, cases=(replace(first, gold_descriptions=(changed, *gold)), *other))
    with pytest.raises(ValueError, match="frozen Gold description identity or state"):
        synthetic.build(linkage=swapped)


def test_train_roster_matcher_and_split_guard(synthetic):
    with pytest.raises(ValueError, match="approved B2 TRAINING comparison and matcher"):
        synthetic.build(linkage=replace(synthetic.linkage, fitting_complement_sha256="wrong-roster"))
    other_matcher = replace(synthetic.matcher, threshold=Fraction(1, 2), grid=(Fraction(1, 2),))
    with pytest.raises(ValueError, match="approved B2 TRAINING comparison and matcher"):
        synthetic.build(selection_record=other_matcher,
                        linkage=replace(synthetic.linkage, matcher_sha256=other_matcher.sha256))
    imported = SimpleNamespace(b2_inputs={"row_linkage_adjudication": {"path": "not-read", "sha256": "0" * 64}})
    with pytest.raises(ValueError, match="TRAINING-only"):
        workflow._label_batch(None, None, imported, None, None, None, PartitionRole.VALIDATION, study_sha256="unused")


def test_fit_label_stage_reads_the_pinned_training_adjudication(synthetic, monkeypatch):
    pin = {"path": "fixture-adjudication", "sha256": APPROVED_ZIP_SHA256}
    imported = SimpleNamespace(
        b2_inputs={"row_linkage_adjudication": pin, "bindings": {"sha256": "fixture-bindings"}},
        origins={"B2": {"order_witness": {"sha256": "fixture-witness"}}},
        ocr=synthetic.ocr, intermediates=synthetic.intermediates,
    )
    monkeypatch.setattr(workflow, "_execution", lambda _study: SimpleNamespace(sha256="fixture-baseline"))
    monkeypatch.setattr(workflow, "_comparisons",
                        lambda *_args, **_kwargs: iter((("fixture-b2", synthetic.bound, ()),)))

    def read(request_pin, **actual):
        assert request_pin == pin
        assert actual == {"study_sha256": "fixture-study", "rules_sha256": RULES.sha256,
                          "bindings_sha256": "fixture-bindings", "order_witness_sha256": "fixture-witness"}
        return synthetic.linkage

    monkeypatch.setattr(workflow, "read_training_row_linkage", read)
    batch = workflow._label_batch(
        synthetic.manifest, {}, imported, synthetic.matcher, RULES, synthetic.context,
        PartitionRole.TRAINING, study_sha256="fixture-study",
    )
    assert batch == synthetic.build()


def test_exact_pinned_protected_handoff():
    archive = os.environ.get("PANTRYPROOF_ROW_LINKAGE_TEST_ARCHIVE")
    if archive is None:
        pytest.skip("Provide the approved protected ZIP for exact intake verification")
    pin = {"path": archive, "sha256": APPROVED_ZIP_SHA256}
    request = {
        "study_sha256": "ef90439b8b920c14a4fcaf88ae5ce24bd211db17c00e9da0394d05f24d1ccc13",
        "rules_sha256": "ec03cabd604fdfcc6875eb42d93a45e01e8b14fcc74f6d666ec8f6036d40fac3",
        "bindings_sha256": "b9782a9f036b344494ef60eda27eda568c47e0f1a1055d35eff4aa78b3a95615",
        "order_witness_sha256": "449ee9ebdbcd653f72752af9b4b171aa887bda4fbedd4ad226b6a54689417e1a",
    }
    result = read_training_row_linkage(pin, **request)
    assert result.approval_reference == APPROVAL_REFERENCE
    assert result.adjudication_sha256 == "c43d2af64cfe9b49bf374bfc3d4aab64467c0f2dee1463a9d036463fcf41da97"
    assert result.training_release_sha256 == "ef19e098fe4188a6086ce8b56810843e44f43cd7b855d26c9a7830474b6002c9"
    cases = {case.case_id: case for case in result.cases}
    assert set(cases) == {row[0] for row in CASE_LAYOUTS}
    for case_id, n_pred, n_gold, missing in CASE_LAYOUTS:
        case = cases[case_id]
        assert case.pairs == ()
        assert len(case.prediction_only) == n_pred
        assert len(case.reference_only) == n_gold
        assert case.prediction_only == case.prediction_order.row_ids
        assert case.reference_only == tuple(row.row_id for row in case.gold_descriptions)
        assert sum(row.adopted_availability is MISSING for row in case.gold_descriptions) == len(missing)
    with pytest.raises(ValueError, match="exact Master Control-approved"):
        read_training_row_linkage({**pin, "sha256": "0" * 64}, **request)
    with pytest.raises(ValueError, match="active study and adopted TRAINING release"):
        read_training_row_linkage(pin, **{**request, "study_sha256": "0" * 64})
