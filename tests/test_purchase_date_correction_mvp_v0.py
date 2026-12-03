"""Synthetic OCR evidence through the development backend and V1 projection."""

from dataclasses import replace
import json

import pytest

from pipeline.contracts import ReceiptFieldName
from pipeline.proposed.purchase_date_correction_v0 import (
    PRODUCER_ID, PurchaseDateCorrectionOutcomeV0 as Outcome, correct_purchase_date_v0,
)
from pipeline.proposed.suspicion import SuspicionReasonCode
from tests.test_backend_local_image_receipt_v0 import (
    _Request, _context, _decode, _payload, _provider, configure,
)
from test_proposed_hard_constraint_operands import _LayoutCandidateFixture


def receipt_regions(original, anchors):
    """Pair a standalone B2 date with source tokens D1 reads as explicit dates."""
    regions = [("SUNNY MART", 10, 5, 160), (original, 10, 20, 120)]
    for index, anchor in enumerate(anchors):
        top = 38 + 18 * index
        regions.extend([
            ("REFERENCE", 10, top, 84), (f"PURCHASE DATE: {anchor}", 85, top, 315),
        ])
    regions.extend([
        ("MILK 2 x 5.50 11.00", 10, 98, 240),
        ("TOTAL RM 11.00", 130, 125, 260),
    ])
    return {
        "rec_texts": [text for text, *_ in regions],
        "rec_scores": [0.91] * len(regions),
        "rec_boxes": [[left, top, right, top + 10] for _, left, top, right in regions],
    }


def run_correction(configure, payload):
    processor, provider = configure(_provider(payload))
    observed = []
    processor = replace(
        processor, enable_purchase_date_correction=True, correction_observer=observed.append,
    )
    payload = processor(_Request(), _context())
    provider.assert_called_once()
    _decode(payload)
    return json.loads(payload), observed


def test_corrects_one_date_with_deduplicated_source_spans_and_preserves_c0(configure):
    envelope, [evidence] = run_correction(
        configure, receipt_regions("2026-10-14", ("2026-10-15", "15/10/2026")),
    )
    original, corrected = evidence.baseline.receipt_output, evidence.final_output
    assert evidence.outcome is Outcome.CORRECT
    assert evidence.reason == "ANCHOR_SUPPORTS_ALTERNATIVE"
    assert evidence.suspicion.reasons == (SuspicionReasonCode.LINE_ASSOCIATION_CONFLICT,)
    assert evidence.recommendation.original.value == original.purchase_date.value == "2026-10-14"
    assert corrected.purchase_date.value == "2026-10-15"
    assert corrected.purchase_date.field_id == original.purchase_date.field_id
    assert corrected.purchase_date.confidence is None
    assert corrected.store_name is original.store_name
    assert corrected.receipt_total is original.receipt_total
    assert corrected.items is original.items
    assert corrected.source_evidence is original.source_evidence
    assert len(evidence.features.candidate_features) == len(evidence.scores) == 2
    assert all(result.aggregate_state.value == "ELIGIBLE" for result in evidence.features.constraint_results)
    assert evidence.scores[0].raw_score > evidence.scores[1].raw_score

    preferred = evidence.recommendation.preferred
    actual_spans = tuple(p.source_spans[0] for p in preferred.provenance)
    assert {span.text for span in actual_spans} == {"2026-10-15", "15/10/2026"}
    assert set(corrected.purchase_date.source_token_ids) == {span.token_id for span in actual_spans}
    assert envelope["automaticExtraction"]["producer"]["producerId"] == PRODUCER_ID
    date = envelope["receipt"]["receiptFields"][1]
    assert date["originalAutomaticValue"] == date["presentationValue"] == "2026-10-15"
    assert len(date["sourceTokenIds"]) == 2
    assert date["nativeConfidence"] is None
    assert envelope["receipt"]["receiptFields"][0]["presentationValue"] == "SUNNY MART"
    assert envelope["receipt"]["receiptFields"][2]["presentationValue"] == "11.00"


@pytest.mark.parametrize(("anchors", "outcome", "reason"), [
    (("2026-10-14",), Outcome.PRESERVE, "ANCHOR_CONFIRMS_ORIGINAL"),
    (("2026-10-15", "2026-10-16"), Outcome.ABSTAIN, "AMBIGUOUS_DATE_ANCHORS"),
    (("11/12/2026",), Outcome.ABSTAIN, "AMBIGUOUS_DATE_ANCHORS"),
    ((), Outcome.ABSTAIN, "NO_DATE_ANCHOR"),
])
def test_preserves_baseline_when_confirmed_or_evidence_is_insufficient(configure, anchors, outcome, reason):
    envelope, [evidence] = run_correction(configure, receipt_regions("2026-10-14", anchors))
    assert evidence.outcome is outcome
    assert evidence.reason == reason
    assert evidence.final_output is evidence.baseline.receipt_output
    assert evidence.recommendation.original.value == "2026-10-14"
    assert envelope["automaticExtraction"]["producer"]["producerId"] == "B2"
    assert envelope["receipt"]["receiptFields"][1]["presentationValue"] == "2026-10-14"


def test_abstains_when_b2_cannot_extract_a_date(configure):
    payload = _payload()
    payload["rec_texts"][1] = "DATE: 11/12/2026"
    envelope, [evidence] = run_correction(configure, payload)
    assert evidence.outcome is Outcome.ABSTAIN
    assert evidence.reason == "DATE_NOT_EXTRACTED"
    assert evidence.final_output is evidence.baseline.receipt_output
    assert envelope["receipt"]["receiptFields"][1]["status"] == "UNRESOLVED"


def test_anchor_bound_abstains_without_constructing_candidates():
    payload = receipt_regions("2026-10-14", ("2026-10-15",) * 9)
    payload["rec_boxes"][-2][1::2] = [206, 216]
    payload["rec_boxes"][-1][1::2] = [230, 240]
    fixture = _LayoutCandidateFixture("anchor-budget-fixture", tuple(
        (f"region-{index}", text, left, top, right - left)
        for index, (text, (left, top, right, _)) in enumerate(zip(
            payload["rec_texts"], payload["rec_boxes"], strict=True,
        ))
    ))
    adapter, _ = fixture.adapter_and_method(ReceiptFieldName.PURCHASE_DATE)
    evidence = correct_purchase_date_v0(adapter.original_b2_result)
    assert evidence.outcome is Outcome.ABSTAIN
    assert evidence.reason == "DATE_ANCHOR_LIMIT_EXCEEDED"
    assert evidence.features is None
    assert evidence.final_output is evidence.baseline.receipt_output


def test_opt_in_keeps_existing_processor_default_and_skips_insufficiency(configure):
    processor, _ = configure(_provider(receipt_regions("2026-10-14", ("2026-10-15",))))
    evidence = []
    processor = replace(processor, correction_observer=evidence.append)
    payload = json.loads(processor(_Request(), _context()))
    assert payload["receipt"]["receiptFields"][1]["presentationValue"] == "2026-10-14"
    assert evidence == []

    insufficient, traces = run_correction(configure, {"rec_texts": []})
    assert insufficient["outcome"]["status"] == "SOURCE_EVIDENCE_INSUFFICIENT"
    assert traces == []
