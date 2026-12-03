"""Frozen comparison configuration and the Session 1 research-method adapter."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from fractions import Fraction
from hashlib import sha256

from evaluation.manifest_schema import EvaluationManifest, PartitionRole
from evaluation.prediction_adapters import adapt_b2_result_to_prediction_receipt
from evaluation.prediction_schema import EvaluationRunScope, PredictionReceipt
from evaluation.reference_schema import (
    ITEM_LEVEL_FIELD_NAMES, RECEIPT_LEVEL_FIELD_NAMES, ReferenceAvailability, ReferenceField,
)
from evaluation.research_alignment_v1 import AlignmentSelection
from evaluation.research_comparison_v1 import (
    BoundComparison, ComparisonPacket, ComparisonRules, aligned_field_pairs, check_alignment_selection, field_correct,
    manifest_digest, reference_value,
)
from evaluation.research_metrics_v0 import oracle_residual_interval, summarize
from evaluation.research_policy_v0 import (
    FrozenCalibration, FrozenScorer, LabelledCandidate, OperatingPoint, ValidationSelection, VerificationPolicy,
    _checked_examples, select_operating_points,
)
from evaluation.research_runner_v0 import (
    BaselineHeldOutFreeze, FieldDecision, FrozenPredictions, HeldOutFreeze, OcrInput, bind_decision_evidence, canonical_bytes, run_predictions, source_digest,
)
from evaluation.research_training_row_linkage_v1 import APPROVAL_REFERENCE, TrainingRowLinkageAdjudication
from pipeline.contracts import FieldStatus, PolicyState, ReceiptFieldName
from pipeline.layout_b2 import extract_b2
from pipeline.proposed.contracts import to_json_compatible
from pipeline.proposed.receipt_correction_v1 import ReceiptMethodConfig
from pipeline.proposed.receipt_research_v1 import (
    FieldVerificationSettings, ReceiptVerification, ResearchMethodState, policy_candidate_evidence,
    run_proposed_receipt_v1,
)
from pipeline.proposed.receipt_resources_v1 import ReceiptResources


@dataclass(frozen=True)
class CommonCompleteness:
    """One reference-blind shape and disposition rule for all four systems."""

    version: str
    approval_reference: str
    minimum_item_rows: int
    pantry_relevant_fields: tuple[ReceiptFieldName, ...]

    def __post_init__(self) -> None:
        if (not self.version or not self.approval_reference or type(self.minimum_item_rows) is not int
                or self.minimum_item_rows < 0 or type(self.pantry_relevant_fields) is not tuple
                or not self.pantry_relevant_fields
                or any(not isinstance(name, ReceiptFieldName) for name in self.pantry_relevant_fields)
                or len(set(self.pantry_relevant_fields)) != len(self.pantry_relevant_fields)):
            raise ValueError("Completeness needs a versioned common rule and declared pantry workload scope.")

    def issues(self, prediction: PredictionReceipt) -> tuple[str, ...]:
        issues = []
        if len(prediction.rows) < self.minimum_item_rows:
            issues.append("MINIMUM_EMITTED_ITEM_ROWS")
        if {field.field_name for field in prediction.receipt_fields} != set(RECEIPT_LEVEL_FIELD_NAMES):
            issues.append("RECEIPT_FIELD_ROLE_ABSENT")
        if any({field.field_name for field in row.fields} != set(ITEM_LEVEL_FIELD_NAMES)
               for row in prediction.rows):
            issues.append("ITEM_FIELD_ROLE_ABSENT")
        return tuple(issues)

    def baseline_decisions(self, prediction: PredictionReceipt) -> tuple[FieldDecision, ...]:
        fields = prediction.receipt_fields + tuple(f for row in prediction.rows for f in row.fields)
        return tuple(FieldDecision(
            f.runtime_field_id,
            PolicyState.AUTO_RESOLVED if f.status is FieldStatus.EXTRACTED else PolicyState.REVIEW_REQUIRED,
            f.field_name in self.pantry_relevant_fields, f.value, f.value,
            automatic_commit_status="PERMITTED" if f.status is FieldStatus.EXTRACTED else "NOT_PERMITTED",
        ) for f in fields)


@dataclass(frozen=True)
class CandidateContext:
    resources: ReceiptResources
    correction: ReceiptMethodConfig
    resource_approval_reference: str
    region: str | None = None

    def __post_init__(self) -> None:
        if not self.resource_approval_reference:
            raise ValueError("Candidate resources need their frozen provenance/approval record.")

    @property
    def sha256(self) -> str:
        terminology = self.resources.terminology
        prices = self.resources.prices
        return sha256(canonical_bytes(to_json_compatible({
            "terminology": None if terminology is None else terminology.reference,
            "prices": None if prices is None else prices.reference,
            "discrepancy_rule": self.resources.discrepancy_rule,
            "correction": self.correction,
            "region": self.region,
            "approval_reference": self.resource_approval_reference,
        }))).hexdigest()

    def run(self, baseline, verification: ReceiptVerification | None = None):
        return run_proposed_receipt_v1(baseline, resources=self.resources, region=self.region,
                                       correction_config=self.correction, verification=verification)


@dataclass(frozen=True)
class FieldPolicy:
    name: ReceiptFieldName
    policy: VerificationPolicy
    replacement_margin: float

    def __post_init__(self) -> None:
        if (not isinstance(self.name, ReceiptFieldName) or not isinstance(self.policy, VerificationPolicy)
                or type(self.replacement_margin) not in (float, int) or not 0 <= self.replacement_margin <= 1):
            raise ValueError("Field rules require an applicable role, policy and bounded margin.")


@dataclass(frozen=True)
class ProposedPolicy:
    configuration_id: str
    fields: tuple[FieldPolicy, ...]

    def __post_init__(self) -> None:
        if not self.configuration_id or type(self.fields) is not tuple or (
            len(self.fields) != len(ReceiptFieldName) or {rule.name for rule in self.fields} != set(ReceiptFieldName)
        ):
            raise ValueError("Each named policy must declare all seven field roles exactly once.")


@dataclass(frozen=True)
class ResearchExecution:
    completeness: CommonCompleteness
    baseline_freeze_reference: str
    candidate_context: CandidateContext | None = None
    scorer: FrozenScorer | None = None
    calibration: FrozenCalibration | None = None
    proposed_policies: tuple[ProposedPolicy, ...] = ()

    def __post_init__(self) -> None:
        ids = [p.configuration_id for p in self.proposed_policies]
        if not self.baseline_freeze_reference or len(ids) != len(set(ids)):
            raise ValueError("Execution requires one baseline freeze and unique proposed policies.")
        supplied = (self.candidate_context, self.scorer, self.calibration)
        if (any(item is None for item in supplied) if ids else any(item is not None for item in supplied)):
            raise ValueError("Supply the candidate context, scorer and calibration together with a policy.")
        if self.calibration is not None and self.calibration.scorer_sha256 != self.scorer.sha256:
            raise ValueError("Calibration must bind the configured scorer.")

    @property
    def sha256(self) -> str:
        return sha256(canonical_bytes({
            "schema": "research-execution-v1", "completeness": asdict(self.completeness),
            "baseline_freeze_reference": self.baseline_freeze_reference,
            "candidate_context_sha256": None if self.candidate_context is None else self.candidate_context.sha256,
            "scorer_sha256": None if self.scorer is None else self.scorer.sha256,
            "calibration_sha256": None if self.calibration is None else self.calibration.sha256,
            "policies": [asdict(p) for p in self.proposed_policies],
        })).hexdigest()

    def run(self, manifest: EvaluationManifest, scopes: tuple[EvaluationRunScope, ...],
            inputs: tuple[OcrInput, ...], *, approved_sha256: str,
            held_out_freeze: HeldOutFreeze | BaselineHeldOutFreeze | None = None,
            approved_held_out_sha256: str | None = None,
            validation_selection: ValidationOperatingPoints | None = None, imported=None) -> FrozenPredictions:
        if approved_sha256 != self.sha256:
            raise ValueError("Execution configuration differs from the approved digest.")
        if self.scorer is not None and self.scorer.membership_sha256 != manifest_digest(manifest):
            raise ValueError("The fitted scorer belongs to another dataset membership.")
        policies = {p.configuration_id: {rule.name: rule for rule in p.fields} for p in self.proposed_policies}
        scoped = {s.configuration_id for s in scopes if s.system_id == "PROPOSED"}
        if not scoped <= policies.keys() or (held_out_freeze is None and scoped != policies.keys()):
            raise ValueError("Run scopes must use the declared proposed policies.")
        if sorted(s.system_id for s in scopes if s.system_id != "PROPOSED") != ["B1", "B2", "B3"]:
            raise ValueError("Use one fixed run per baseline for all proposed policies.")
        if isinstance(held_out_freeze, BaselineHeldOutFreeze):
            if policies or scoped or validation_selection is not None:
                raise ValueError("Baseline-only custody does not authorize Proposed policies or selections.")
        elif held_out_freeze is not None:
            if (validation_selection is None or validation_selection.sha256 != held_out_freeze.validation_selection_sha256
                    or validation_selection.execution_sha256 != approved_sha256
                    or validation_selection.pt1.membership_sha256 != manifest_digest(manifest)
                    or validation_selection.pt2.membership_sha256 != manifest_digest(manifest)
                    or validation_selection.pt1.pt1 != held_out_freeze.pt1_configuration_id
                    or validation_selection.pt2.pt2 != held_out_freeze.pt2_configuration_id
                    or not set(filter(None, (held_out_freeze.pt1_configuration_id,
                                            held_out_freeze.pt2_configuration_id))) <= scoped):
                raise ValueError("Held-out policy scopes must bind the frozen validation selections.")

        def proposed(source, b2, scope):
            field_rules = policies[scope.configuration_id]

            def settings_for(field):
                name = field.original.field_name
                rule = field_rules[name]
                return FieldVerificationSettings(name in self.completeness.pantry_relevant_fields,
                                                 rule.policy, rule.replacement_margin, False)

            verification = ReceiptVerification(self.scorer, self.calibration, settings_for)
            result = self.candidate_context.run(b2, verification)
            if (result.state is not ResearchMethodState.POLICY_APPLIED or result.output is None
                    or result.correction.baseline is not b2 or b2.receipt_output.source_evidence is not source
                    or len(result.output.decision_evidence) != len(result.output.decisions)):
                raise ValueError("Proposed output lacks evidence bound to the shared B2/OCR input.")
            return bind_decision_evidence(result.output, scope, approved_sha256)

        return run_predictions(manifest, scopes, inputs, configuration_sha256=approved_sha256,
                               baseline_disposition=self.completeness.baseline_decisions,
                               completeness_issues=self.completeness.issues,
                               proposed=proposed if scoped else None, held_out_freeze=held_out_freeze,
                               approved_held_out_sha256=approved_held_out_sha256, imported=imported)


@dataclass(frozen=True)
class CandidateLabelBatch:
    configuration_sha256: str
    prediction_sha256: str
    references_sha256: str
    alignment_sha256: str
    join_sha256: str
    orders_sha256: str
    partition_role: PartitionRole
    normalization: ComparisonRules
    examples: tuple[LabelledCandidate, ...]
    reference_evidence: tuple[tuple[str, str, str, str], ...]

    @property
    def sha256(self) -> str:
        return sha256(canonical_bytes(asdict(self))).hexdigest()


@dataclass(frozen=True)
class AdjudicatedCandidateLabelBatch(CandidateLabelBatch):
    training_row_linkage: TrainingRowLinkageAdjudication
    unavailable_gold_descriptions: tuple[ReferenceField, ...]
    candidate_example_counts: dict[str, int]


def _verified_training_row_linkage(bound, selection, receipts, adjudication):
    if (adjudication.approval_reference != APPROVAL_REFERENCE
            or bound.partition_role is not PartitionRole.TRAINING
            or selection.threshold != Fraction(3, 5)
            or adjudication.fitting_complement_sha256 != sha256(canonical_bytes(sorted(receipts))).hexdigest()
            or (adjudication.matcher_sha256, adjudication.bundle_id,
                adjudication.prediction_sha256, adjudication.references_sha256, adjudication.join_sha256,
                adjudication.orders_sha256) != (
                    selection.sha256, bound.bundle.bundle_id, bound.frozen.sha256,
                    bound.references_sha256, bound.join_sha256, bound.orders_sha256)):
        raise ValueError("The row-linkage adjudication must bind the approved B2 TRAINING comparison and matcher.")
    cases = adjudication.cases
    links = {case.prediction_order.receipt_id: case for case in cases}
    if (len(cases) != 3 or {case.case_id for case in cases} != {"c054", "c059", "c016"}
            or len(links) != 3 or not links.keys() <= receipts.keys()):
        raise ValueError("Supply the three adjudicated cases on distinct fitting-eligible receipts.")

    unavailable = []
    for key, case in sorted(links.items()):
        receipt = receipts[key]
        prediction = receipt.output.prediction
        if (case.pairs or not prediction.structured_output_present or case.ocr_sha256 != receipt.ocr_sha256
                or case.prediction_order != receipt.order):
            raise ValueError("The adjudication requires the exact structured B2 receipt, OCR and verified prediction order.")
        receipt.order.check(prediction, prediction_sha256=bound.frozen.sha256, bundle_id=bound.bundle.bundle_id)
        gold = receipt.reference.items
        if (case.prediction_only != receipt.order.row_ids
                or case.reference_only != tuple(row.row_id for row in gold)
                or len(case.gold_descriptions) != len(gold)):
            raise ValueError("The adjudication must account for every frozen prediction and Gold row exactly once.")
        for disposition, row in zip(case.gold_descriptions, gold, strict=True):
            description = row.description
            if (disposition.row_id, disposition.source_order, disposition.field_id,
                    disposition.adopted_availability, disposition.adopted_adjudication_event_id) != (
                        row.row_id, row.source_order, description.field_id,
                        description.availability, description.adjudication_event_id):
                raise ValueError("The adjudication differs from a frozen Gold description identity or state.")
        missing = [row.description for row in gold
                   if row.description.availability is ReferenceAvailability.UNAVAILABLE]
        if not missing:
            raise ValueError("Every adjudicated case must preserve its unavailable Gold description evidence.")
        unavailable.extend(missing)
    if (sum(len(rows.reference_only) for rows in links.values()),
            sum(len(rows.prediction_only) for rows in links.values()), len(unavailable)) != (9, 4, 4):
        raise ValueError("The adjudication must account for nine Gold-only rows, four prediction-only rows and four unavailable descriptions.")
    return links, tuple(unavailable)


def label_candidates(
    manifest: EvaluationManifest, bound: BoundComparison, selection: AlignmentSelection,
    inputs: tuple[OcrInput, ...], *, alignment_sha256: str, rules: ComparisonRules,
    context: CandidateContext, approved_context_sha256: str, intermediates=None,
    training_row_linkage: TrainingRowLinkageAdjudication | None = None,
) -> CandidateLabelBatch:
    """Label admitted candidates against independent truth on frozen B2 field identities."""
    check_alignment_selection(bound, selection, alignment_sha256)
    if (context.sha256 != approved_context_sha256 or bound.bundle.scope.system_id != "B2"
            or manifest_digest(manifest) != bound.manifest_sha256
            or bound.partition_role not in (PartitionRole.TRAINING, PartitionRole.VALIDATION)):
        raise ValueError("Candidate labels require the approved candidate context and frozen B2 development run.")
    if manifest.fitting_exclusion_evidence is None:
        raise ValueError("Candidate labelling requires the alignment fitting-exclusion record.")
    excluded = manifest.fitting_exclusion_evidence.excluded_receipt_ids
    receipts = {r.reference.receipt_id: r for r in bound.receipts if r.reference.receipt_id not in excluded}
    by_id = {item.source.receipt_id: item for item in inputs}
    if not receipts or set(by_id) != set(receipts) or len(by_id) != len(inputs):
        raise ValueError("Supply OCR only for the fitting-eligible receipts in this development run.")

    adjudicated_receipts, unavailable = ({}, ()) if training_row_linkage is None else (
        _verified_training_row_linkage(bound, selection, receipts, training_row_linkage)
    )
    examples = []
    evidence = []
    for key, receipt in sorted(receipts.items()):
        item = by_id[key]
        if item.approved_sha256 != receipt.ocr_sha256 or source_digest(item.source) != receipt.ocr_sha256:
            raise ValueError("Candidate generation must reuse the B2 run's pinned OCR package.")
        prediction = receipt.output.prediction
        if not prediction.structured_output_present:
            continue
        baseline = extract_b2(item.source) if intermediates is None else intermediates[key]
        if baseline.receipt_output is None:
            raise ValueError("Current B2 cannot reproduce the frozen structured output.")
        repro = adapt_b2_result_to_prediction_receipt(
            baseline, provenance=prediction.provenance,
            row_ordinals=tuple((row.row_id, i) for i, row in enumerate(baseline.receipt_output.items)),
        )
        if repro != prediction:
            raise ValueError("B2 replay differs from the frozen candidate linkage identities.")
        result = context.run(baseline)
        candidates = policy_candidate_evidence(result.correction)
        if key in adjudicated_receipts:
            # The verified receipt join supports headers. Zero matched item rows
            # leave no independent item-field pair to supervise.
            headers = {field.field_name: field for field in receipt.reference.receipt_fields}
            predicted_headers = {field.field_name: field for field in prediction.receipt_fields}
            pairs = tuple((predicted_headers.get(name), headers.get(name)) for name in ReceiptFieldName)
        else:
            _, pairs = aligned_field_pairs(receipt, selection)
        for p, r in pairs:
            if p is None or r is None:
                continue
            truth = reference_value(r, rules)
            if truth is None:
                continue
            field_id = p.runtime_field_id
            for candidate in candidates.get(field_id, ()):
                examples.append(LabelledCandidate(key, field_id, candidate, field_correct(r, candidate.value, truth, rules)))
            if candidates.get(field_id):
                evidence.append((key, field_id, r.field_id, r.adjudication_event_id))
    batch = CandidateLabelBatch(
        approved_context_sha256, bound.frozen.sha256, bound.references_sha256, alignment_sha256,
        bound.join_sha256, bound.orders_sha256, bound.partition_role, rules, tuple(examples), tuple(evidence),
    )
    if training_row_linkage is None:
        return batch

    checked = _checked_examples(manifest, batch.examples, PartitionRole.TRAINING)
    positive = sum(example.correct for example in checked)
    return AdjudicatedCandidateLabelBatch(
        **{field.name: getattr(batch, field.name) for field in fields(batch)},
        training_row_linkage=training_row_linkage,
        unavailable_gold_descriptions=unavailable,
        candidate_example_counts={"denominator": len(checked), "positive": positive, "negative": len(checked) - positive},
    )


@dataclass(frozen=True)
class ValidationOperatingPoints:
    pt1: ValidationSelection
    pt2: ValidationSelection
    execution_sha256: str
    packet_sha256s: tuple[str, ...]
    bootstrap_seed: int
    grid_reference: str

    @property
    def sha256(self) -> str:
        return sha256(canonical_bytes(asdict(self))).hexdigest()


def select_validation_policies(
    manifest: EvaluationManifest, b3: ComparisonPacket, proposed: tuple[ComparisonPacket, ...], *,
    pt1_order: tuple[str, ...], pt2_order: tuple[str, ...], pt1_tolerance: Fraction,
    bootstrap_seed: int, grid_reference: str,
) -> ValidationOperatingPoints:
    """Derive validation inputs from one paired prediction freeze and the predeclared grids."""
    scope = b3.scope
    if (scope.system_id != "B3" or b3.oracle_enabled or not grid_reference
            or type(bootstrap_seed) is not int or not isinstance(pt1_tolerance, Fraction)
            or scope.dataset_id != manifest.dataset_id or scope.dataset_tier is not manifest.dataset_tier
            or not any(p.partition_id == scope.partition_id and p.role is PartitionRole.VALIDATION
                       for p in manifest.partitions)):
        raise ValueError("Operating points require fixed B3 validation output and a predeclared selection protocol.")
    if not pt1_order or not pt2_order or any(len(set(grid)) != len(grid) for grid in (pt1_order, pt2_order)):
        raise ValueError("Each predeclared grid must contain unique named points.")
    by_id = {item.scope.configuration_id: item for item in proposed}
    if set(by_id) != set(pt1_order) | set(pt2_order) or len(by_id) != len(proposed):
        raise ValueError("Supply every point across both validation grids exactly once.")
    receipt_ids = {r.receipt_id for r in b3.receipts}
    if not receipt_ids:
        raise ValueError("Validation selection requires a nonempty paired population.")
    baseline = summarize(b3.receipts, macro_average_available=False, report_price_opportunities=False)
    b3_risk = baseline["automatic_cier"]
    points = {}
    for key, packet in by_id.items():
        current = packet.scope
        if (current.system_id != "PROPOSED" or (current.dataset_id, current.dataset_tier,
                current.partition_id, current.cohort_id, current.output_stage) != (
                    scope.dataset_id, scope.dataset_tier, scope.partition_id, scope.cohort_id, scope.output_stage,
                ) or (packet.prediction_sha256, packet.execution_sha256, packet.references_sha256,
                      packet.alignment_sha256, packet.rules) != (
                    b3.prediction_sha256, b3.execution_sha256, b3.references_sha256, b3.alignment_sha256, b3.rules,
                ) or {r.receipt_id for r in packet.receipts} != receipt_ids
                or (key in pt2_order and not packet.oracle_enabled)):
            raise ValueError("Validation points must share the fixed B3 population, evidence and freeze.")
        metrics = summarize(packet.receipts, macro_average_available=False, report_price_opportunities=False)
        upper = oracle_residual_interval(packet.receipts, seed=bootstrap_seed).high if key in pt2_order else None
        points[key] = OperatingPoint(key, metrics["automatic_coverage"].value, metrics["confirmation"].value, upper)

    def select(order):
        return select_operating_points(
            manifest, scope.partition_id, predeclared_order=order,
            validation_points=tuple(points[key] for key in order),
            b3_automatic_coverage=baseline["automatic_coverage"].value,
            b3_automatic_cier=None if b3_risk is None else b3_risk.value, pt1_tolerance=pt1_tolerance,
        )

    return ValidationOperatingPoints(select(pt1_order), select(pt2_order), b3.execution_sha256,
                                     (b3.sha256, *(by_id[key].sha256 for key in sorted(by_id))),
                                     bootstrap_seed, grid_reference)
