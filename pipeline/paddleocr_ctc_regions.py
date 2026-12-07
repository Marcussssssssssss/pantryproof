"""Canonicalize the documented blank CTC region in PaddleX OCR results."""

from pipeline.backend_local_image_receipt_v0 import _geometry, _number
from pipeline.gate_c_live_source_gate_v0 import (
    MAX_POINTS, MAX_REGIONS, check_image_dimensions_v0,
)
from pipeline.subprocess_ocr_provider import recognition_payload


def canonicalize_paddleocr_ctc_regions(result, width, height):
    """Return validated recognition and the raw indices of retained regions."""
    check_image_dimensions_v0(width, height)
    if not isinstance(result, dict) or "error" in result:
        raise ValueError("Unexpected PaddleOCR result")
    keys = ("rec_texts", "rec_scores", "rec_polys")
    texts, scores, polygons = (result.get(key) for key in keys)
    if not all(type(values) is list for values in (texts, scores, polygons)) or not (
        len(texts) == len(scores) == len(polygons) <= MAX_REGIONS
    ):
        raise ValueError("Invalid recognition arrays")

    kept, geometry = [], []
    point_count = 0
    for index, (text, score, polygon) in enumerate(zip(texts, scores, polygons, strict=True)):
        _number(score, 1)
        if hasattr(polygon, "tolist"):
            if polygon.ndim != 2 or polygon.shape[1] != 2:
                raise ValueError("Invalid recognition polygon")
            polygon = polygon.tolist()
        points = _geometry(polygon, "rec_polys", width, height)
        if not points or len({x for x, _ in points}) < 2 or len({y for _, y in points}) < 2:
            raise ValueError("Missing or degenerate recognition polygon")
        point_count += len(points)
        geometry.append(points)
        # A CTC crop can decode to no characters at the default zero cutoff.
        # Other strings (including whitespace) still go to the strict gate.
        if not (type(text) is str and text == "" and score == 0):
            kept.append(index)
    if point_count > MAX_POINTS:
        raise ValueError("Recognition geometry exceeds the evidence limit")

    canonical = {key: [values[i] for i in kept] for key, values in zip(keys, (texts, scores, geometry), strict=True)}
    return recognition_payload(canonical, width, height), tuple(kept)
