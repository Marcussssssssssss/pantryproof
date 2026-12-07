"""Verify positional filtering without calling an OCR engine."""

import unittest

from pipeline.gate_c_live_source_gate_v0 import LiveSourceGateRefusal, validate_ocr_texts_v0
from pipeline.contracts import SourceProcessingStatus
from pipeline.ocr_adapter import adapt_paddleocr_result
from pipeline.paddleocr_ctc_regions import canonicalize_paddleocr_ctc_regions


def recognition():
    return {
        "rec_texts": ["MILK", "", "JUICE"],
        "rec_scores": [0.92, 0.0, 0.83],
        "rec_polys": [
            [[x, 2], [x + 2, 2], [x + 2, 4], [x, 4]] for x in (1, 5, 9)
        ],
    }


class PaddleCtcRegionTests(unittest.TestCase):
    def test_blank_ctc_region_preserves_position_and_provenance(self):
        raw = recognition()
        canonical, indices = canonicalize_paddleocr_ctc_regions(raw, 20, 20)
        self.assertEqual(indices, (0, 2))
        self.assertEqual(canonical["rec_texts"], ("MILK", "JUICE"))
        self.assertEqual(canonical["rec_scores"], (0.92, 0.83))
        self.assertEqual([p[0] for p in canonical["rec_polys"]], [(1, 2), (9, 2)])
        source = adapt_paddleocr_result(
            canonical, receipt_id="r", image_id="i",
            source_system="test-provider", source_reference="test-image",
            processing_status=SourceProcessingStatus.OCR_COMPLETED,
        )
        self.assertEqual(source.provenance.source_reference, "test-image")
        self.assertEqual([token.original_text for token in source.tokens], ["MILK", "JUICE"])
        self.assertEqual([token.token_id for token in source.tokens], ["r:paddleocr:000000", "r:paddleocr:000001"])
        self.assertEqual(raw["rec_texts"][1], "")
        with self.assertRaisesRegex(LiveSourceGateRefusal, "MALFORMED_EVIDENCE"):
            validate_ocr_texts_v0(tuple(raw["rec_texts"]))


    def test_invalid_dimensions_scores_and_geometry_fail_before_filtering(self):
        for scores in ([0.92], [0.92, float("nan"), 0.83], [0.92, None, 0.83], [0.92, 0.0, 1.01]):
            with self.subTest(scores=scores), self.assertRaises(ValueError):
                canonicalize_paddleocr_ctc_regions(recognition() | {"rec_scores": scores}, 20, 20)
        raw = recognition()
        with self.assertRaises(ValueError):
            canonicalize_paddleocr_ctc_regions(raw | {"rec_polys": []}, 20, 20)
        for polygon in (None, [[2, 7], [2, 8], [2, 9]], [[2, 7], [25, 8], [4, 9]]):
            with self.subTest(polygon=polygon), self.assertRaises(ValueError):
                raw["rec_polys"][1] = polygon
                canonicalize_paddleocr_ctc_regions(raw, 20, 20)


    def test_malformed_recognition_is_still_refused(self):
        for text, score in (("", 0.4), (" \t", 0), (None, 0), ("\ud800", 0)):
            with self.subTest(text=text, score=score), self.assertRaisesRegex(LiveSourceGateRefusal, "MALFORMED_EVIDENCE"):
                raw = recognition()
                raw["rec_texts"][1] = text
                raw["rec_scores"][1] = score
                canonicalize_paddleocr_ctc_regions(raw, 20, 20)


    def test_provider_may_return_no_usable_recognition(self):
        raw = {key: [val[1]] for key, val in recognition().items()}
        canonical, indices = canonicalize_paddleocr_ctc_regions(raw, 20, 20)
        self.assertEqual(canonical, {"rec_texts": (), "rec_scores": (), "rec_polys": ()})
        self.assertEqual(indices, ())
