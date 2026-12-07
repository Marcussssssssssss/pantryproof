"""Portable, source-bound inference for the evaluated Proposed Pipeline."""

from dataclasses import dataclass
from hashlib import sha256
import json
from math import exp, fsum
from pathlib import Path

from pipeline.baseline_b3 import apply_b3
from pipeline.contracts import (
    ReceiptOutput,
    ReceiptSourceEvidence,
    SourceEvidenceDecision,
    SourceProcessingStatus,
    StructuredField,
)
from pipeline import layout_b2

from . import row_repair_candidates as candidates, row_repair_pipeline as row_repair


MODEL_SHA256 = "276101ad166c61078b2002a755f827379821cf89cea659885dd14fccee645daf"
RESOURCES_SHA256 = "3d623725f98e0f18eea06e17f9077d3206d3b84a862799b6bfd9e5976e8d7f49"
VERSION = row_repair.VERSION


@dataclass(frozen=True, slots=True)
class SelectedField:
    value: str
    token_ids: tuple[str, ...]
    producer: str
    probability: float | None
    alternatives: int
    eligible: bool


@dataclass(frozen=True, slots=True)
class RowRepairResult:
    headers: dict[str, SelectedField | None]
    items: tuple[dict[str, SelectedField | None], ...]
    store_profile: str
    execution_state: str
    disposition: str


def _pinned_json(raw: bytes, digest: str, name: str) -> dict:
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"{name} does not match the evaluated row-repair configuration.")
    return json.loads(raw)


def extract_reconstruction_baseline(source: ReceiptSourceEvidence) -> layout_b2.B2ExtractionResult:
    """Generate the B2 donor and preserve headers on the evaluated row-evidence failure."""
    try:
        return layout_b2.extract_b2(source)
    except ValueError as error:
        # Preserve the accepted header evidence when B2 tries to emit an
        # unsupported item row. The tested handoff gives reconstruction
        # an empty item donor for this specific B2 exception.
        if error.args != ("An item row requires extracted OCR-backed field evidence.",):
            raise

    graph = layout_b2._build_layout_graph(source.tokens)
    store, _ = layout_b2._store_field(source.receipt_id, graph)
    purchase_date, _ = layout_b2._date_field(source.receipt_id, graph)
    total, _ = layout_b2._total_field(source.receipt_id, graph)
    output = ReceiptOutput(
        receipt_id=source.receipt_id,
        store_name=store,
        purchase_date=purchase_date,
        receipt_total=total,
        items=(),
        source_evidence=source,
        extraction_status=layout_b2._extraction_status(store, purchase_date, (), total),
        extractor_version=layout_b2.EXTRACTOR_VERSION,
    )
    return layout_b2.B2ExtractionResult(output, None)


def _donor_field(field: StructuredField) -> dict:
    return {
        "field_name": field.field_name.value,
        "status": field.status.value,
        "value": field.value,
        "source_token_ids": field.source_token_ids,
    }


def _source_maps(source: ReceiptSourceEvidence, baseline: layout_b2.B2ExtractionResult) -> dict:
    if baseline.receipt_output is None or baseline.receipt_output.source_evidence is not source:
        raise ValueError("The B2 donor does not bind to this receipt's sufficient OCR evidence.")
    donor = apply_b3(baseline).receipt_output
    return {
        "frozen_b3": {
            "receipt_fields": [_donor_field(field) for field in (
                donor.store_name, donor.purchase_date, donor.receipt_total,
            )],
            "rows": [{"fields": [_donor_field(field) for field in row.fields]}
                     for row in donor.items],
        },
    }


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1 / (1 + exp(-value))
    z = exp(value)
    return z / (1 + z)


@dataclass(frozen=True, slots=True)
class RowRepairRuntime:
    """Extract once from already-gated OCR without opening research data."""

    _weights: tuple[float, ...]
    _resources: dict
    _calibration: dict[str, float]
    threshold: float

    @classmethod
    def from_files(cls, model_path: Path, retailer_resources_path: Path) -> "RowRepairRuntime":
        return cls.from_bytes(Path(model_path).read_bytes(), Path(retailer_resources_path).read_bytes())

    @classmethod
    def from_bytes(cls, model: bytes, retailer_resources: bytes) -> "RowRepairRuntime":
        spec = _pinned_json(model, MODEL_SHA256, "Model")
        resources = _pinned_json(retailer_resources, RESOURCES_SHA256, "Retailer resources")
        if (
            spec["version"] != VERSION
            or spec["feature_order"] != ["intercept", *candidates.FEATURES]
            or spec["resource_sha256"] != RESOURCES_SHA256
        ):
            raise ValueError("The evaluated row-repair configuration is incompatible with this runtime.")
        return cls(tuple(spec["weights"]), resources, spec["calibration"], spec["policy_acceptance_threshold"])

    def _score(self, role: str, candidate: candidates.Candidate, options: list[candidates.Candidate]) -> float:
        features = candidates.vector(role, candidate, options)
        return fsum(weight * value for weight, value in zip(self._weights, features, strict=True))

    def _select(self, role: str, options: list[candidates.Candidate]) -> SelectedField | None:
        if not options:
            return None

        def rank(candidate):
            score = self._score(role, candidate, options)
            if role == "purchase_date":
                return candidate.specificity, score, candidate.confidence
            priority = candidate.specificity + 0.10 * candidate.literal
            return score, priority, candidate.confidence

        choice = max(options, key=rank)
        calibration = self._calibration
        probability = _sigmoid(calibration["intercept"] + calibration["slope"] *
                               (self._score(role, choice, options) - calibration["low"]) / calibration["scale"])
        return SelectedField(
            choice.value, choice.token_ids, choice.producer,
            probability, len(options), probability >= self.threshold,
        )

    def extract(
        self, source: ReceiptSourceEvidence, *,
        baseline: layout_b2.B2ExtractionResult | None = None,
        recover_description_first: bool = True,
        recover_price_before_description: bool = False,
        use_corrected_donor: bool = False,
        recover_marked_details: bool = False,
        recover_fmh_details: bool = False,
        refine_settlement_boundaries: bool = False,
        recover_description_spans: bool = False,
        recover_header_candidates: bool = False,
    ) -> RowRepairResult:
        """Extract with the frozen donor, unless configuration F is explicitly selected."""
        if baseline is not None and use_corrected_donor:
            raise ValueError("Specify either an explicit B2 baseline or the corrected donor.")
        if source.processing_status is SourceProcessingStatus.OCR_FAILED:
            return RowRepairResult(dict.fromkeys(candidates.HEADERS), (), "", "EXECUTION_FAILED", "FAILED")
        if source.gate_result.decision is SourceEvidenceDecision.INSUFFICIENT:
            return RowRepairResult(
                dict.fromkeys(candidates.HEADERS), (), "", "FALLBACK_NO_UPDATE", "FALLBACK_NO_UPDATE",
            )
        if use_corrected_donor:
            baseline = layout_b2.extract_b2_corrected(
                source,
                recover_date_spans=True,
                recover_empty_rows=True,
                recover_financial_boundaries=True,
                recover_description_boundaries=True,
                recover_operand_boundaries=True,
                refine_operands=True,
                enhance_date_grammar=True,
            )
        elif baseline is None:
            baseline = extract_reconstruction_baseline(source)
        header_options, row_options, profile = row_repair.one_receipt(
            source, _source_maps(source, baseline), self._resources,
            recover_description_first=recover_description_first,
            recover_price_before_description=recover_price_before_description,
            recover_marked_details=recover_marked_details,
            recover_fmh_details=recover_fmh_details,
            refine_settlement_boundaries=refine_settlement_boundaries,
            recover_description_spans=recover_description_spans,
            recover_header_candidates=recover_header_candidates,
        )
        headers = {role: self._select(role, header_options[role]) for role in candidates.HEADERS}
        items = tuple({role: self._select(role, options.get(role, [])) for role in candidates.ITEMS}
                      for options in row_options)
        eligible = items and all(choice is not None and choice.eligible
                                 for group in (headers, *items) for choice in group.values())
        disposition = "AUTO_RESOLVED" if eligible else "REVIEW_REQUIRED"
        return RowRepairResult(headers, items, profile, "STRUCTURED_OUTPUT", disposition)
