"""Connect the shared B2 receipt to the recovered offline research policy."""

from dataclasses import asdict, dataclass, replace
from enum import Enum
from hashlib import sha256
from typing import Callable

from evaluation.prediction_adapters import adapt_b2_result_to_prediction_receipt
from evaluation.prediction_schema import PredictionProvenance
from evaluation.research_policy_v0 import (
    CandidateEvidence, FrozenCalibration, FrozenScorer, VerificationPolicy, VerifiedField,
    finalize_field, select_field_candidates,
)
from evaluation.research_runner_v0 import FieldDecision, SystemOutput, canonical_bytes, source_digest
from pipeline.contracts import FieldStatus, PolicyState, PreResolutionDisposition, ReceiptFieldName, ReceiptOutput
from pipeline.layout_b2 import B2ExtractionResult
from pipeline.proposed.contracts import CandidateAuditStatus, CandidateLimitStatus, FEATURE_SLOT_ORDER, to_deterministic_json, to_json_compatible
from pipeline.proposed.receipt_context_v1 import replace_fields
from pipeline.proposed.receipt_correction_v1 import (
    PriceStatus, ReceiptCorrectionResult, ReceiptFieldEvidence, ReceiptMethodConfig,
    conflicting_numeric_changes, correct_receipt_v1, final_receipt_conflicts, rebind_item_context,
)
from pipeline.proposed.receipt_resources_v1 import ReceiptResources


VERSION = "proposed-receipt-research-v1"


class ResearchMethodState(str, Enum):
    NOT_READY = "NOT_READY"
    FALLBACK_NO_UPDATE = "FALLBACK_NO_UPDATE"
    POLICY_APPLIED = "POLICY_APPLIED"


@dataclass(frozen=True, slots=True)
class FieldVerificationSettings:
    pantry_relevant: bool
    policy: VerificationPolicy
    replacement_margin: float
    unresolved_conflict: bool

    def __post_init__(self):
        if type(self.unresolved_conflict) is not bool or type(self.pantry_relevant) is not bool:
            raise ValueError("Field settings require explicit scope and conflict flags.")


@dataclass(frozen=True, slots=True)
class ReceiptVerification:
    scorer: FrozenScorer
    calibration: FrozenCalibration
    settings_for: Callable[[ReceiptFieldEvidence], FieldVerificationSettings]

    def __post_init__(self):
        if self.calibration.scorer_sha256 != self.scorer.sha256:
            raise ValueError("Receipt verification requires the scorer bound to its calibration.")


@dataclass(frozen=True, slots=True)
class ProposedFieldAudit:
    decision: FieldDecision
    selected_candidate_id: str
    verifier_result: VerifiedField | None
    reason: str
    unresolved_conflict: bool
    decision_evidence_json: str


@dataclass(frozen=True, slots=True)
class ProposedReceiptResearchResult:
    state: ResearchMethodState
    correction: ReceiptCorrectionResult
    output: SystemOutput | None = None
    audits: tuple[ProposedFieldAudit, ...] = ()
    receipt_output: ReceiptOutput | None = None


def policy_candidate_evidence(result: ReceiptCorrectionResult, *, include_unscored=False) -> dict[str, tuple[CandidateEvidence, ...]]:
    """Project admitted vectors for labelling, or all retained records for a decision audit."""
    if not result.fields:
        return {}
    ocr_sha256 = source_digest(result.baseline.receipt_output.source_evidence)
    inputs = {(row.field_id, row.candidate_id): row for row in result.scoring_inputs()}
    by_field = {}
    for field in result.fields:
        field_id = field.original.field_id
        records = []
        for candidate in field.candidates:
            row = inputs.get((field_id, candidate.candidate_id))
            if candidate.limit_status is not CandidateLimitStatus.RETAINED or (row is None and not include_unscored):
                continue
            original = candidate is field.c0
            audit_payload = to_deterministic_json({
                "method": result.version,
                "ocr_sha256": ocr_sha256,
                "field_id": field_id,
                "c0": field.c0.candidate_id,
                "candidate": candidate,
                "resource_references": result.resource_references,
                "configuration": result.config,
                "region": result.region,
            })
            if candidate.audit_status is None:
                raise ValueError("Retained candidate has no constraint result.")
            features = (tuple(None if missing else float(value) for value, missing in
                              zip(row.values, row.missing_mask, strict=True)) if row
                        else (None,) * len(FEATURE_SLOT_ORDER))
            records.append(CandidateEvidence(
                candidate.candidate_id, candidate.value, original,
                candidate.audit_status is not CandidateAuditStatus.CONSTRAINT_REJECTED,
                bool(candidate.replacement_support),
                (not original and candidate.price is not None and row is not None
                 and candidate.price.status is PriceStatus.PRICE_SUPPORTED),
                original or bool(candidate.replacement_support),
                "sha256:" + sha256(audit_payload.encode("utf-8")).hexdigest(),
                features, candidate.normalized_key, candidate.evidence_rank,
                excluded_as_price_only=candidate.audit_status is CandidateAuditStatus.REJECTED_PRICE_ONLY,
            ))
        by_field[field_id] = tuple(records)
    return by_field


def _project_field(field, selected_id):
    if selected_id == field.c0.candidate_id:
        return replace(field.original, confidence=None)
    candidate = next(item for item in field.candidates if item.candidate_id == selected_id)
    return replace(field.original, value=candidate.value, source_token_ids=candidate.output_token_ids,
                   status=FieldStatus.EXTRACTED, unresolved_reason=None, confidence=None)


def _reconcile_selections(correction, resources, fields, selections):
    original = correction.baseline.receipt_output
    selected_ids = {key: selection.selected.candidate_id for key, selection in selections.items()}
    projected = {key: _project_field(field, selected_ids[key])
                 for key, field in fields.items()}
    changed = {key for key, selection in selections.items() if selection.selected != selection.original}
    reversions = {}
    while True:
        arithmetic, prices, discrepancies = final_receipt_conflicts(correction, resources, projected, selected_ids)
        numeric = conflicting_numeric_changes(original, correction.b3.adjustments, projected,
                                              changed, require_exact=True)
        invalid = changed & (prices | numeric)
        if not invalid:
            return projected, reversions, arithmetic, prices, discrepancies
        for key in invalid:
            reversions[key] = "PRICE_CONTEXT_CHANGED" if key in prices else "JOINT_ARITHMETIC_CONFLICT"
            selected_ids[key] = fields[key].c0.candidate_id
            projected[key] = _project_field(fields[key], selected_ids[key])
        changed -= invalid


def run_proposed_receipt_v1(
    baseline: B2ExtractionResult, *, resources: ReceiptResources = ReceiptResources(),
    region: str | None = None, correction_config: ReceiptMethodConfig = ReceiptMethodConfig(),
    verification: ReceiptVerification | None = None,
) -> ProposedReceiptResearchResult:
    """Produce correction evidence, and apply an externally governed policy when supplied."""
    correction = correct_receipt_v1(baseline, resources=resources, region=region, config=correction_config)
    if correction.fallback_disposition is not None:
        return ProposedReceiptResearchResult(ResearchMethodState.FALLBACK_NO_UPDATE, correction)
    if verification is None:
        return ProposedReceiptResearchResult(ResearchMethodState.NOT_READY, correction)

    original_output = baseline.receipt_output
    source = original_output.source_evidence
    ocr_sha256 = source_digest(source)
    candidates = policy_candidate_evidence(correction, include_unscored=True)
    settings, selections = {}, {}

    def select(field):
        key = field.original.field_id
        rule = settings[key] = verification.settings_for(field)
        selections[key] = select_field_candidates(candidates[key], verification.scorer, verification.calibration,
                                                  rule.policy, rule.replacement_margin)
        return selections[key].selected.value

    store, purchase_date = correction.fields[:2]
    initial_fields = {f.original.field_id: f for f in correction.fields}
    initial = correction
    selected_store = select(store)
    selected_date = select(purchase_date)
    correction = rebind_item_context(correction, resources, selected_store, selected_date)
    if correction is not initial:
        candidates = policy_candidate_evidence(correction, include_unscored=True)
    for field in correction.fields[2:]:
        select(field)
    fields = {f.original.field_id: f for f in correction.fields}
    projected, reversions, arithmetic, prices, discrepancies = _reconcile_selections(
        correction, resources, fields, selections)
    audits = {}
    for key, field in fields.items():
        selection, rule = selections[key], settings[key]
        final_id = field.c0.candidate_id if key in reversions else selection.selected.candidate_id
        final_candidate = next(c for c in field.candidates if c.candidate_id == final_id)
        price_conflict = rule.pantry_relevant and key in discrepancies
        conflict = (rule.unresolved_conflict or field.proposal_limit_exceeded
                    or field.source_conflict or selection.probability_conflict
                    or key in arithmetic or key in prices or price_conflict
                    or "CROSS_ROW_SOURCE_ASSOCIATION" in final_candidate.constraint_reasons)
        reversion = "PRICE_CONTEXT_CHANGED" if key in prices else reversions.get(key)
        verified = finalize_field(key, rule.pantry_relevant, selection, rule.policy,
                                  unresolved_conflict=conflict, reversion=reversion)
        evidence = canonical_bytes({
            "field_id": key, "source": ocr_sha256, "resources": correction.resource_references,
            "initial_context_candidates": (to_json_compatible(initial_fields[key].candidates)
                                           if field.candidates != initial_fields[key].candidates else None),
            "settings": asdict(rule), "scorer": verification.scorer.sha256, "calibration": verification.calibration.sha256,
            "candidates": to_json_compatible(field.candidates), "scores": [asdict(a) for a in verified.audit],
            "score_inputs": [asdict(c) for c in verified.candidate_inputs if c.admitted],
            "original_candidate_id": field.c0.candidate_id, "provisional_candidate_id": selection.selected.candidate_id,
            "final_candidate_id": verified.selected_candidate_id, "reversion": reversions.get(key),
            "final_decision": asdict(verified.decision), "reason": verified.reason, "unresolved_conflict": conflict,
            "source_conflict": field.source_conflict, "probability_conflict": selection.probability_conflict,
            "arithmetic_conflict": key in arithmetic, "price_context_changed": key in prices,
            "consequential_price_conflict": price_conflict, "selection_block": selection.blocking_reason,
        })
        decision = replace(verified.decision, decision_evidence_sha256=sha256(evidence).hexdigest())
        # Retain the legacy absence of a verifier result when no candidate could be scored.
        verifier = replace(verified, decision=decision) if any(c.admitted for c in candidates[key]) else None
        audits[key] = ProposedFieldAudit(decision, verified.selected_candidate_id, verifier, verified.reason,
                                         conflict, evidence.decode("utf-8"))

    output = replace(replace_fields(original_output, projected), extractor_version=VERSION)
    prediction = adapt_b2_result_to_prediction_receipt(
        B2ExtractionResult(output, None),
        provenance=PredictionProvenance("ocr-" + ocr_sha256, ocr_sha256, VERSION),
        row_ordinals=tuple((row.row_id, ordinal) for ordinal, row in enumerate(output.items)),
        expected_version=VERSION,
    )
    decisions = tuple(audit.decision for audit in audits.values())
    state = (PolicyState.REVIEW_REQUIRED if any(
        decision.state is PolicyState.REVIEW_REQUIRED for decision in decisions
    ) else PolicyState.AUTO_RESOLVED)
    return ProposedReceiptResearchResult(
        ResearchMethodState.POLICY_APPLIED, correction,
        SystemOutput(prediction, PreResolutionDisposition(state, source.gate_result), decisions,
                     decision_evidence=tuple(a.decision_evidence_json for a in audits.values())),
        tuple(audits.values()),
        output,
    )
