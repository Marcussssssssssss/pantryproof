"""In-memory recognition records with the real Gate C, B2 and V1 path."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from pipeline import backend_generated_paddleocr_v0 as backend
from pipeline import backend_synthetic_coordinator_v0 as coordinator
from pipeline.contracts import PolicyState, SourceEvidenceDecision, SourceProvenance
from pipeline.presentation_v1.conformance import decode_and_validate_presentation_v1
from pipeline.presentation_v1.synthetic_failure_projection_v0 import SyntheticFailureContextV0


_RECEIPT = "rct-" + "1" * 32
_IMAGE = "img-" + "2" * 32
_GATE = "gat-" + "3" * 32
_REQUEST = "req-" + "4" * 32
_CONTEXT = SyntheticFailureContextV0(_REQUEST, _IMAGE, "5" * 32, "FIXTURE")
_PROVENANCE = SourceProvenance("GENERATED_TEST_OCR", "generated-receipt", "ab" * 32)


def _recognition(date="2026-10-13"):
    return {
        "rec_texts": ["TEST MART", f"DATE: {date}", "MILK 2 X 3.00 6.00", "TOTAL 6.00"],
        "rec_scores": [0.875, None, 0.75, 0.9375],
        "rec_boxes": [(10, 0, 200, 12), (10, 22, 200, 34),
                      (10, 54, 305, 66), (170, 86, 300, 98)],
    }


class GeneratedPaddleOcrBackendTests(unittest.TestCase):
    def process(self, **overrides):
        return backend.process_generated_paddleocr_result_v0(**({
            "result": _recognition(),
            "receipt_id": _RECEIPT,
            "result_request_id": _REQUEST,
            "result_image_id": _IMAGE,
            "provenance": _PROVENANCE,
            "gate_result_id": _GATE,
            "context": _CONTEXT,
        } | overrides))

    def decode(self, run):
        self.assertIsInstance(run, coordinator.SyntheticCoordinatorResultV0)
        self.assertIsInstance(run.result, bytes)
        return decode_and_validate_presentation_v1(
            run.result, expected_request_id=_REQUEST, expected_image_id=_IMAGE,
            consumer_mode="FIXTURE",
        )

    def test_completed_ocr_preserves_values_and_evidence_through_v1(self):
        recognition = _recognition()
        with (
            patch.object(backend, "evaluate_gate_c_source_v0", wraps=backend.evaluate_gate_c_source_v0) as gate,
            patch.object(coordinator, "attach_gate_result", wraps=coordinator.attach_gate_result) as attach,
            patch.object(coordinator, "extract_b2", wraps=coordinator.extract_b2) as b2,
        ):
            run = self.process(result=recognition)
        presentation = self.decode(run)
        trace = run.trace
        source = trace.adapted_source
        evidence = trace.source_evidence
        prediction = trace.b2_result.receipt_output
        gate.assert_called_once_with(source=source, gate_result_id=_GATE, policy=backend.GATE_C_SOURCE_GATE_V0)
        attach.assert_called_once_with(source, trace.gate_result)
        b2.assert_called_once_with(evidence)
        self.assertIs(evidence.gate_result, trace.gate_result)
        self.assertIs(evidence.tokens, source.tokens)
        self.assertIs(evidence.provenance, _PROVENANCE)
        self.assertIs(prediction.source_evidence, evidence)
        self.assertEqual([token.original_text for token in evidence.tokens], recognition["rec_texts"])
        self.assertEqual([token.raw_confidence for token in evidence.tokens], recognition["rec_scores"])
        self.assertEqual(tuple((p.x, p.y) for p in evidence.tokens[2].polygon),
                         ((10, 54), (305, 54), (305, 66), (10, 66)))
        self.assertEqual(presentation.source.type, "SYNTHETIC_FIXTURE")
        self.assertIsNone(presentation.source.provenance.content_sha256)
        self.assertNotIn(_PROVENANCE.source_reference.encode(), run.result)
        self.assertEqual(presentation.outcome.status, "RESULT_AVAILABLE")
        self.assertEqual(presentation.automatic_extraction.extraction_status, "EXTRACTED")
        self.assertEqual(presentation.automatic_extraction.producer.producer_version,
                         prediction.extractor_version)

        fields = presentation.receipt.receipt_fields
        item_fields = presentation.receipt.item_rows[0].fields
        self.assertEqual(tuple(field.original_automatic_value for field in fields),
                         ("TEST MART", "2026-10-13", "6.00"))
        self.assertEqual(tuple(field.original_automatic_value for field in item_fields),
                         ("MILK", "2", "3.00", "6.00"))
        aliases = dict(zip((token.token_id for token in evidence.tokens), presentation.source_evidence.token_ids))
        original_fields = (prediction.store_name, prediction.purchase_date, prediction.receipt_total)
        for original, wire in zip(original_fields + prediction.items[0].fields, fields + item_fields, strict=True):
            self.assertTrue(original.source_token_ids)
            self.assertEqual(wire.source_token_ids, tuple(aliases[token_id] for token_id in original.source_token_ids))

    def test_empty_ocr_output_preserves_insufficient_fallback(self):
        run = self.process(result={"rec_texts": []})
        presentation = self.decode(run)
        trace = run.trace
        self.assertEqual(presentation.outcome.status, "SOURCE_EVIDENCE_INSUFFICIENT")
        self.assertEqual(presentation.source_evidence.source_processing_status, "OCR_COMPLETED")
        self.assertIsNone(presentation.receipt)
        self.assertIsNone(presentation.automatic_extraction)
        self.assertIsNone(trace.b2_result.receipt_output)
        self.assertIs(trace.gate_result.decision, SourceEvidenceDecision.INSUFFICIENT)
        self.assertEqual(presentation.source_gate.reasons, trace.gate_result.reasons)
        self.assertIs(trace.b2_result.pre_resolution_disposition.state, PolicyState.FALLBACK_NO_UPDATE)
        self.assertIs(trace.b2_result.pre_resolution_disposition.gate_result, trace.gate_result)

    def test_wrong_identities_and_live_mode_are_refused_before_adaptation(self):
        with patch.object(backend, "adapt_paddleocr_result") as adapt:
            for context in (
                replace(_CONTEXT, request_id="req-" + "6" * 32),
                replace(_CONTEXT, image_id="img-" + "6" * 32),
                replace(_CONTEXT, consumer_mode="LIVE"),
            ):
                with self.subTest(context=context):
                    self.assertIs(self.process(context=context), backend.GeneratedPaddleOcrRefusalV0.INVALID_CONTEXT)
        adapt.assert_not_called()

    def test_malformed_recognition_does_not_reach_processing(self):
        with patch.object(backend, "coordinate_synthetic_receipt_v0") as coordinate:
            result = self.process(result={"rec_texts": ["TEST MART"], "rec_scores": []})
        self.assertIs(result, backend.GeneratedPaddleOcrRefusalV0.OCR_INPUT_REJECTED)
        coordinate.assert_not_called()

    def test_ambiguous_evidence_is_a_typed_gate_refusal(self):
        with patch.object(coordinator, "extract_b2") as b2:
            run = self.process(result={"rec_texts": ["DATE: 2026-10-13"], "rec_boxes": [(10, 0, 150, 12)]})
        self.assertIs(run.result.reason, coordinator.SyntheticCoordinatorRejectionReasonV0.GATE_EXCEPTION)
        self.assertIsNone(run.trace.b2_result)
        b2.assert_not_called()

    def test_b2_exception_does_not_emit_a_receipt_or_reveal_the_exception(self):
        with patch.object(coordinator, "extract_b2", side_effect=RuntimeError("private-detail")) as b2:
            run = self.process()
        self.assertIsInstance(run.result, coordinator.SyntheticCoordinatorRejectionV0)
        self.assertIs(run.result.reason, coordinator.SyntheticCoordinatorRejectionReasonV0.B2_EXCEPTION)
        self.assertIsNone(run.trace.b2_result)
        self.assertNotIn("private-detail", repr(run.result))
        b2.assert_called_once_with(run.trace.source_evidence)

    def test_nonrepresentable_date_preserves_b2_prediction_without_emitting_v1(self):
        run = self.process(result=_recognition(date="13 OCT 2026"))
        self.assertIsInstance(run.result, coordinator.SyntheticCoordinatorRejectionV0)
        self.assertIs(run.result.reason, coordinator.SyntheticCoordinatorRejectionReasonV0.PROJECTION_REJECTED)
        self.assertEqual(run.trace.b2_result.receipt_output.purchase_date.value, "13 OCT 2026")


if __name__ == "__main__":
    unittest.main()
