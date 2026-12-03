"""Reference-side production of research metric inputs from frozen predictions."""

from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from hashlib import sha256
import json

from evaluation.manifest_schema import DatasetTier, EvaluationManifest, PartitionRole, RelatedGroupKind, serialize_evaluation_manifest
from evaluation.prediction_schema import (
    EvaluationRunScope, PredictionBundle, PredictionExecutionState, PredictionField, PredictionItemRow,
    PredictionProvenance, PredictionReceipt,
)
from evaluation.receipt_join_schema import (
    ReceiptJoinAuthorizationState, ReceiptJoinOutcome, ReceiptJoinSet, ReceiptJoinVerificationState,
    serialize_receipt_join_set,
)
from evaluation.reference_schema import ReferenceAvailability, ReferenceField, TierAReferenceReceipt, serialize_reference_collection
from evaluation.research_alignment_v1 import (
    UNICODE_PROFILE, AlignmentSelection, MaskedAlignmentLabels, PredictionOrder, RowMatches, align_rows,
    normalize_description, select_alignment_threshold,
)
from evaluation.research_metrics_v0 import AlignedField, CriticalEvent, Match, ReceiptComparison, validate_comparison_binding
from evaluation.research_runner_v0 import (
    FieldDecision, FrozenPredictions, HeldOutFreeze, SystemOutput, canonical_bytes, comparison_decision, resolve_oracle, scope_digest,
)
from pipeline.baseline_b3 import parse_generic_date, parse_money, parse_positive_quantity
from pipeline.contracts import (
    FailureStage, FieldStatus, OutputStage, PolicyState, PreResolutionDisposition, ReceiptExtractionStatus,
    ReceiptFieldName as Name, SourceEvidenceDecision, SourceEvidenceGateResult,
)


def manifest_digest(manifest: EvaluationManifest) -> str:
    return sha256(serialize_evaluation_manifest(manifest).encode()).hexdigest()


def _prediction_field(record: dict) -> PredictionField:
    return PredictionField(**{
        **record, "field_name": Name(record["field_name"]), "status": FieldStatus(record["status"]),
        "source_token_ids": tuple(record["source_token_ids"]),
    })


def _decode_output(record: dict, scope=None, configuration_sha256=None) -> SystemOutput:
    raw = record["prediction"]
    extraction = raw["extraction_status"]
    prediction = PredictionReceipt(**{
        **raw, "execution_state": PredictionExecutionState(raw["execution_state"]),
        "extraction_status": None if extraction is None else ReceiptExtractionStatus(extraction),
        "receipt_fields": tuple(_prediction_field(f) for f in raw["receipt_fields"]),
        "rows": tuple(PredictionItemRow(**{**row, "fields": tuple(_prediction_field(f) for f in row["fields"])})
                      for row in raw["rows"]),
        "provenance": PredictionProvenance(**raw["provenance"]),
    })
    raw = record["disposition"]
    gate = raw["gate_result"]
    disposition = PreResolutionDisposition(
        PolicyState(raw["state"]),
        SourceEvidenceGateResult(**{
            **gate, "decision": SourceEvidenceDecision(gate["decision"]), "reasons": tuple(gate["reasons"]),
        }),
        None if raw["failure_stage"] is None else FailureStage(raw["failure_stage"]), raw["failure_reason"],
    )
    decisions = tuple(FieldDecision(**{"original_value": None, **d, "state": PolicyState(d["state"])})
                      for d in record["decisions"])
    evidence_key = "b3_provenance_by_field" if "b3_provenance_by_field" in record else "evidence_by_field"
    traces = record.get(evidence_key, {})
    if "b3_provenance_by_field" in record and "evidence_by_field" in record:
        raise ValueError("An output cannot carry both baseline and scorer traces.")
    if evidence_key in record and (not isinstance(traces, dict) or set(traces) != {d.field_id for d in decisions}):
        raise ValueError("Frozen evidence must cover the recorded field decisions exactly.")
    evidence = tuple(canonical_bytes(traces[d.field_id]).decode("utf-8") for d in decisions) if traces else ()
    if scope is not None:
        binding = {"receipt_id": prediction.runtime_receipt_id, "scope": asdict(scope),
                   "configuration_sha256": configuration_sha256}
        for d in decisions:
            if d.field_id not in traces:
                continue
            trace = traces[d.field_id]
            if (not isinstance(trace, dict) or trace.get("field_id") != d.field_id
                    or trace.get("source") != prediction.provenance.source_record_reference
                    or ("binding" in trace and trace["binding"] != binding)):
                raise ValueError("Decision evidence has the wrong receipt, field, source or method configuration.")
            if evidence_key == "b3_provenance_by_field":
                if (scope.system_id != "B3" or trace.get("binding") != binding
                        or trace["original_value"] != d.original_value or trace["prediction"] != d.prediction):
                    raise ValueError("B3 field values differ from the bound transformation.")
            elif scope.system_id != "PROPOSED":
                raise ValueError("Scorer evidence belongs to a different method.")
        decisions = tuple(comparison_decision(d, scope.system_id, traces.get(d["field_id"]))
                          for d in record["decisions"])
    return SystemOutput(prediction, disposition, decisions, tuple(record.get("completeness_issues", ())), evidence)


def _scoring_reach(system, decision, trace):
    if system in {"B1", "B2", "B3"}:
        return "FALSE"
    if trace is None:
        return "UNKNOWN"
    final = trace.get("final_decision")
    if final is not None and comparison_decision(final, system, trace) != replace(
        decision, decision_evidence_sha256=final.get("decision_evidence_sha256")
    ):
        raise ValueError("Candidate evidence differs from the final frozen decision.")
    scores = trace.get("scores")
    if scores is None:
        if decision.correctness_probability is not None:
            raise ValueError("A probability needs the exact final candidate score.")
        return "UNKNOWN"
    retained = [c for c in trace["candidates"] if c["limit_status"] == "RETAINED"]
    candidates = {c["candidate_id"]: c for c in retained}
    audits = {s["candidate_id"]: s for s in scores}
    inputs = {c["candidate_id"]: c for c in trace["score_inputs"]}
    rejected = {"CONSTRAINT_REJECTED", "REJECTED_PRICE_ONLY"}
    if (len(candidates) != len(retained) or len(inputs) != len(trace["score_inputs"])
            or len(audits) != len(scores) or set(audits) != set(candidates)
            or set(inputs) != {k for k, s in audits.items() if s["status"] not in rejected}
            or any(audits[k]["source_reference"] != c["source_reference"]
                   or candidates[k]["value"] != c["value"] for k, c in inputs.items())):
        raise ValueError("Score evidence differs from the retained candidate population.")
    selected = trace["final_candidate_id"]
    if (final is None or selected not in candidates or trace["original_candidate_id"] not in candidates
            or candidates[selected]["value"] != decision.prediction
            or candidates[trace["original_candidate_id"]]["value"] != decision.original_value):
        raise ValueError("Scoring evidence belongs to a different candidate.")
    if decision.correctness_probability is not None and (
        selected not in inputs or audits[selected]["status"] != "SCORED"
        or type(audits[selected]["probability"]) not in (float, int)
        or audits[selected]["probability"] != decision.correctness_probability
    ):
        raise ValueError("Probability differs from the exact frozen candidate score.")
    if any(s["status"] in {"SCORED", "INVALID_RAW_SCORE", "INVALID_PROBABILITY"}
           or s.get("raw_score") is not None for s in scores):
        return "TRUE"
    if (scores and all(s["status"] in rejected for s in scores)
            or "scorer" in trace and trace["scorer"] is None):
        return "FALSE"
    return "UNKNOWN"


@dataclass(frozen=True)
class BoundReceipt:
    output: SystemOutput
    reference: TierAReferenceReceipt
    order: PredictionOrder
    ocr_sha256: str
    contributor_id: str


@dataclass(frozen=True)
class BoundComparison:
    frozen: FrozenPredictions
    bundle: PredictionBundle
    manifest_sha256: str
    partition_role: PartitionRole
    references_sha256: str
    join_sha256: str
    orders_sha256: str
    receipts: tuple[BoundReceipt, ...]
    held_out_freeze: HeldOutFreeze | None = None


def bind_comparison(
    frozen: FrozenPredictions, *, prediction_sha256: str, manifest: EvaluationManifest,
    scope: EvaluationRunScope, references: tuple[TierAReferenceReceipt, ...], references_sha256: str,
    join: ReceiptJoinSet, join_sha256: str, orders: tuple[PredictionOrder, ...], orders_sha256: str,
    held_out_freeze: HeldOutFreeze | None = None, approved_held_out_sha256: str | None = None,
    baseline_trace_configuration: str | None = None,
) -> BoundComparison:
    """Join one authorized partition artifact to independently frozen references."""
    role = next((p.role for p in manifest.partitions if p.partition_id == scope.partition_id), None)
    if (manifest.dataset_tier is not DatasetTier.TIER_A or scope.output_stage is not OutputStage.PRE_REVIEW_AUTOMATIC
            or role is None):
        raise ValueError("Comparison input must be an authorized Tier A partition.")
    if role is PartitionRole.HELD_OUT_TEST and (held_out_freeze is None or approved_held_out_sha256 is None):
        raise ValueError("Held-out comparison requires the separate freeze and authorization.")
    if role is not PartitionRole.HELD_OUT_TEST and (held_out_freeze is not None or approved_held_out_sha256 is not None):
        raise ValueError("A held-out freeze cannot authorize a development comparison.")
    if frozen.sha256 != prediction_sha256:
        raise ValueError("Prediction bytes differ from the approved digest.")
    payload = json.loads(frozen.payload)
    membership = manifest_digest(manifest)
    if (payload["schema"] != "research-predictions-v0" or payload["manifest_sha256"] != membership
            or canonical_bytes(payload) != frozen.payload):
        raise ValueError("Prediction freeze has inconsistent schema, manifest or encoding.")
    if held_out_freeze is not None:
        scopes = tuple(EvaluationRunScope(**{
            **m["scope"], "dataset_tier": DatasetTier(m["scope"]["dataset_tier"]),
            "output_stage": OutputStage(m["scope"]["output_stage"]),
        }) for m in payload["methods"])
        held_out_freeze.check(approved_held_out_sha256, partition_id=scope.partition_id, cohort_id=scope.cohort_id,
                              manifest_sha256=membership, configuration_sha256=payload["configuration_sha256"],
                              scopes_sha256=scope_digest(scopes), ocr_sha256_by_receipt=payload["ocr_sha256_by_receipt"])
        if (payload.get("held_out_freeze_sha256") != approved_held_out_sha256
                or held_out_freeze.references_sha256 != references_sha256):
            raise ValueError("Held-out references and predictions must belong to the same approved freeze.")
    method, = (record for record in payload["methods"] if record["scope"] == asdict(scope))
    trace_configuration = payload["configuration_sha256"]
    if baseline_trace_configuration is not None:
        origin = payload["baseline_origins"][scope.system_id]
        if (role is not PartitionRole.VALIDATION or scope.system_id not in ("B1", "B2", "B3")
                or origin["configuration_sha256"] != baseline_trace_configuration
                or sha256(canonical_bytes(method)).hexdigest() != origin["method_sha256"]):
            raise ValueError("Imported baseline trace configuration differs from its original batch.")
        trace_configuration = baseline_trace_configuration
    outputs = tuple(_decode_output(record, scope, trace_configuration) for record in method["outputs"])
    bundle = PredictionBundle(method["bundle_id"], scope, tuple(o.prediction for o in outputs),
                              PredictionProvenance("configuration", payload["configuration_sha256"], "research-runner-v0"))
    if (join.authorization.state is not ReceiptJoinAuthorizationState.INDEPENDENTLY_VERIFIED
            or any(entry.outcome is not ReceiptJoinOutcome.JOINED
                   or entry.evidence.state is not ReceiptJoinVerificationState.INDEPENDENTLY_VERIFIED
                   or entry.reference_receipt_id != entry.runtime_receipt_id for entry in join.entries)):
        raise ValueError("Runner comparisons require verified joins preserving the shared receipt identity.")
    if sha256(serialize_receipt_join_set(join, manifest=manifest, prediction_bundle=bundle,
                                        reference_receipts=references).encode()).hexdigest() != join_sha256:
        raise ValueError("Receipt join differs from the approved version.")
    by_ref = {ref.receipt_id: ref for ref in references}
    by_order = {order.receipt_id: order for order in orders}
    receipt_ids = {o.prediction.runtime_receipt_id for o in outputs}
    if (not receipt_ids or any(not ref.items for ref in references)
            or set(by_ref) != receipt_ids or set(by_order) != receipt_ids or len(by_order) != len(orders)
            or set(payload["ocr_sha256_by_receipt"]) != receipt_ids):
        raise ValueError("References, order evidence and OCR must each cover exactly the frozen population.")
    if sha256(serialize_reference_collection(references).encode()).hexdigest() != references_sha256:
        raise ValueError("Finalized references differ from the approved digest.")
    if sha256(canonical_bytes([asdict(by_order[key]) for key in sorted(by_order)])).hexdigest() != orders_sha256:
        raise ValueError("Prediction order evidence differs from the approved digest.")
    contributors = {i: group.group_id for group in manifest.related_groups
                    if group.kind is RelatedGroupKind.CONTRIBUTOR for i in group.receipt_ids}
    receipts = []
    for output in outputs:
        prediction = output.prediction
        key = prediction.runtime_receipt_id
        ocr_sha = payload["ocr_sha256_by_receipt"][key]
        if prediction.provenance.source_record_reference != ocr_sha:
            raise ValueError("Frozen receipt does not bind to its shared OCR package.")
        by_order[key].check(prediction, prediction_sha256=prediction_sha256, bundle_id=bundle.bundle_id)
        receipts.append(BoundReceipt(output, by_ref[key], by_order[key], ocr_sha, contributors[key]))
    return BoundComparison(frozen, bundle, membership, role, references_sha256, join_sha256, orders_sha256,
                           tuple(receipts), held_out_freeze)


def select_bound_alignment(manifest: EvaluationManifest, training: tuple[BoundComparison, ...],
                           labels_by_bundle: dict[str, tuple[MaskedAlignmentLabels, ...]], grid: tuple[Fraction, ...],
                           *, grid_reference: str) -> AlignmentSelection:
    """Use only labelled subset receipts from approved, frozen baseline methods."""
    subset = manifest.alignment_subset
    if subset is None or not training:
        raise ValueError("Dedicated alignment-development inputs are required.")
    if set(labels_by_bundle) != {run.bundle.bundle_id for run in training}:
        raise ValueError("Masked label sets must cover exactly the supplied bundles.")
    cases = []
    for run in training:
        if (run.partition_role is not PartitionRole.TRAINING or run.manifest_sha256 != manifest_digest(manifest)
                or run.bundle.scope.system_id not in {"B1", "B2", "B3"}):
            raise ValueError("Alignment uses frozen training comparators from the same manifest only.")
        labels = labels_by_bundle[run.bundle.bundle_id]
        by_receipt = {item.receipt_id: item for item in labels}
        if set(by_receipt) != set(subset.receipt_ids) or len(by_receipt) != len(labels):
            raise ValueError("Each comparator requires masked labels for every subset receipt exactly once.")
        selected = [r for r in run.receipts if r.reference.receipt_id in by_receipt]
        if len(selected) != len(labels):
            raise ValueError("Training comparator does not cover the complete alignment subset.")
        cases.extend((r.output.prediction, r.reference, r.order, by_receipt[r.reference.receipt_id]) for r in selected)
    return select_alignment_threshold(manifest, tuple(cases), grid, grid_reference=grid_reference)


@dataclass(frozen=True)
class ComparisonRules:
    normalization_version: str
    normalization_approval_reference: str
    matcher_approval_reference: str
    cier_rubric_reference: str
    date_order: str = "UNAMBIGUOUS_ONLY"
    stock_quantity_rule_reference: str | None = None
    monetary_consequence_rule_reference: str | None = None
    semantic_output_reference: str | None = None

    def __post_init__(self) -> None:
        if not all((self.normalization_version, self.normalization_approval_reference,
                    self.matcher_approval_reference, self.cier_rubric_reference)):
            raise ValueError("Comparison needs the frozen normalization, alignment and CIER specifications.")
        if self.date_order not in ("UNAMBIGUOUS_ONLY", "DAY_FIRST", "MONTH_FIRST"):
            raise ValueError("Use the frozen four-digit calendar-date interpretation rule.")

    @property
    def sha256(self) -> str:
        return sha256(canonical_bytes(asdict(self))).hexdigest()


def _canonical_field(name: Name, value: str, rules: ComparisonRules):
    if name is Name.PURCHASE_DATE:
        parsed = parse_generic_date(value)
        if len(parsed.interpretations) == 2 and rules.date_order != "UNAMBIGUOUS_ONLY":
            return parsed.interpretations[0 if rules.date_order == "DAY_FIRST" else 1]
        return parsed.normalized_value
    if name is Name.QUANTITY:
        return parse_positive_quantity(value).decimal_value
    if name in (Name.UNIT_PRICE, Name.LINE_TOTAL, Name.RECEIPT_TOTAL):
        money = parse_money(value)
        return money.decimal_value if money.currency_marker in (None, "RM", "MYR") else None
    try:
        return normalize_description(value)
    except ValueError:
        return None


def reference_value(field: ReferenceField, rules: ComparisonRules) -> str | None:
    value = field.value
    if field.availability is ReferenceAvailability.UNAVAILABLE:
        return None
    if value.normalized_value is not None and value.normalization_spec_version != rules.normalization_version:
        raise ValueError("Reference normalization version differs from the frozen rule.")
    # The common item-description target is the literal receipt description.
    chosen = (value.adjudicated_value if field.field_name is Name.ITEM_DESCRIPTION
              else value.normalized_value or value.adjudicated_value)
    if _canonical_field(field.field_name, chosen, rules) is None:
        raise ValueError("An available reference does not satisfy the frozen field grammar.")
    return chosen


def field_correct(field: ReferenceField, value: str, truth: str, rules: ComparisonRules) -> bool:
    expected = _canonical_field(field.field_name, truth, rules)
    return expected is not None and _canonical_field(field.field_name, value, rules) == expected


def aligned_field_pairs(receipt: BoundReceipt, selection: AlignmentSelection):
    return align_prediction_fields(receipt.output.prediction, receipt.reference, receipt.order, selection.threshold)


def align_prediction_fields(predicted, reference, order, threshold):
    rows = align_rows(predicted, reference, order, threshold)
    pred_rows = {r.runtime_row_id: r.fields for r in predicted.rows}
    ref_rows = {r.row_id: r.fields for r in reference.items}

    def pair(pred, ref):
        p = {f.field_name: f for f in pred}
        r = {f.field_name: f for f in ref}
        return tuple((p.get(name), r.get(name)) for name in Name if name in p or name in r)

    fields = list(pair(predicted.receipt_fields, reference.receipt_fields))
    for p, r in rows.pairs:
        fields.extend(pair(pred_rows[p], ref_rows[r]))
    for p in rows.prediction_only:
        fields.extend(pair(pred_rows[p], ()))
    for r in rows.reference_only:
        fields.extend(pair((), ref_rows[r]))
    return rows, tuple(fields)


@dataclass(frozen=True)
class CriticalAdjudication:
    receipt_id: str
    bundle_id: str
    prediction_sha256: str
    references_sha256: str
    alignment_sha256: str
    cier_rubric_reference: str
    stage: str
    events: tuple[CriticalEvent, ...]
    evidence_reference: str


def _critical(events: set[CriticalEvent], assessment: CriticalAdjudication | None, rules: ComparisonRules):
    if assessment is None:
        return tuple(sorted(events)) if events else None
    if (not assessment.evidence_reference or any(not isinstance(e, CriticalEvent) for e in assessment.events)
            or CriticalEvent.WRONG_IMPLEMENTED_PANTRY_IDENTITY in assessment.events and not rules.semantic_output_reference
            or CriticalEvent.PREDEFINED_CONSEQUENTIAL_MONETARY_ERROR in assessment.events
            and not rules.monetary_consequence_rule_reference):
        raise ValueError("Critical event lacks applicable frozen inventory evidence.")
    return tuple(sorted(events.union(assessment.events)))


@dataclass(frozen=True)
class ComparisonPacket:
    prediction_sha256: str
    execution_sha256: str
    references_sha256: str
    join_sha256: str
    orders_sha256: str
    alignment_sha256: str
    scope: EvaluationRunScope
    rules: ComparisonRules
    receipts: tuple[ReceiptComparison, ...]
    row_matches: tuple[tuple[str, RowMatches], ...]
    critical_adjudications: tuple[CriticalAdjudication, ...]
    oracle_enabled: bool

    @property
    def sha256(self) -> str:
        return sha256(canonical_bytes(asdict(self))).hexdigest()


def check_alignment_selection(bound: BoundComparison, selection: AlignmentSelection, approved_sha256: str) -> None:
    if (selection.sha256 != approved_sha256 or selection.membership_sha256 != bound.manifest_sha256
            or selection.unicode_profile != UNICODE_PROFILE or selection.threshold not in selection.grid):
        raise ValueError("Matcher selection differs from the approved manifest or Unicode profile.")


def produce_comparison(
    bound: BoundComparison, selection: AlignmentSelection, *, alignment_sha256: str, rules: ComparisonRules,
    critical_adjudications: tuple[CriticalAdjudication, ...] = (), oracle_enabled: bool = False,
) -> ComparisonPacket:
    check_alignment_selection(bound, selection, alignment_sha256)
    if type(oracle_enabled) is not bool or (oracle_enabled and bound.bundle.scope.system_id != "PROPOSED"):
        raise ValueError("Oracle resolution applies only to the selective proposed method.")
    freeze = bound.held_out_freeze
    if freeze is not None and (freeze.alignment_sha256 != alignment_sha256
                               or freeze.comparison_rules_sha256 != rules.sha256
                               or (oracle_enabled and freeze.pt2_configuration_id != bound.bundle.scope.configuration_id)):
        raise ValueError("Held-out comparison must use the approved matcher, rubric and selected PT2 policy.")
    approved = {}
    for record in critical_adjudications:
        key = (record.receipt_id, record.stage)
        if (key in approved or (record.bundle_id, record.prediction_sha256, record.references_sha256,
                               record.alignment_sha256, record.cier_rubric_reference) != (
                bound.bundle.bundle_id, bound.frozen.sha256, bound.references_sha256,
                alignment_sha256, rules.cier_rubric_reference,
            )
                or record.stage not in ("AUTOMATIC", "ORACLE")):
            raise ValueError("Critical adjudication must uniquely bind to the frozen method and stage.")
        approved[key] = record

    receipts = []
    matches = []
    for receipt in bound.receipts:
        output = receipt.output
        receipt_id = receipt.reference.receipt_id
        rows, pairs = aligned_field_pairs(receipt, selection)
        matches.append((receipt_id, rows))
        system = bound.bundle.scope.system_id
        traces = {d.field_id: json.loads(text) for d, text in zip(output.decisions, output.decision_evidence)}
        decisions = {d.field_id: d for d in output.decisions}
        fields = []
        review_truth = {}
        wrong_qty = set()
        for p, r in pairs:
            decision = None if p is None else decisions[p.runtime_field_id]
            value = None if p is None else p.value
            truth = None if r is None else reference_value(r, rules)
            original_correct = (field_correct(r, decision.original_value, truth, rules)
                                if truth is not None and decision is not None and decision.original_value is not None
                                else None)
            if r is None:
                state = Match.NOT_APPLICABLE if value is None else Match.UNMATCHED_PREDICTION
            elif truth is None:
                state = Match.REFERENCE_UNAVAILABLE
            elif value is None:
                state = Match.MISSED_REFERENCE
            else:
                state = Match.CORRECT if field_correct(r, value, truth, rules) else Match.INCORRECT
                if (rules.stock_quantity_rule_reference and r.field_name is Name.QUANTITY
                        and state is Match.INCORRECT and _canonical_field(Name.QUANTITY, value, rules) is not None):
                    wrong_qty.add(p.runtime_field_id)
            if truth is not None and decision is not None and decision.state is PolicyState.REVIEW_REQUIRED:
                review_truth[decision.field_id] = truth
            unit_id = "p:" + p.runtime_field_id if p is not None else "r:" + r.field_id
            fields.append(AlignedField(unit_id, p.field_name if r is None else r.field_name,
                                       state, decision, original_correct,
                                       scoring_reach=(_scoring_reach(system, decision, traces.get(decision.field_id))
                                                      if decision is not None else "UNKNOWN"),
                                       original_provenance_available=(system != "B3" or decision is None
                                                                      or decision.field_id in traces)))

        omitted = {CriticalEvent.OMITTED_PANTRY_ITEM} if rows.reference_only else set()
        qty = {CriticalEvent.STOCK_CHANGING_QUANTITY} if wrong_qty else set()
        state = output.disposition.state
        auto = (_critical(omitted | qty, approved.pop((receipt_id, "AUTOMATIC"), None), rules)
                if state is PolicyState.AUTO_RESOLVED else None)
        oracle = resolve_oracle(output, review_truth) if oracle_enabled else None
        residual = None
        if oracle is not None and oracle.completed:
            remaining_qty = qty if wrong_qty.difference(dict(oracle.substitutions)) else set()
            residual = _critical(omitted | remaining_qty, approved.pop((receipt_id, "ORACLE"), None), rules)
        receipts.append(ReceiptComparison(receipt_id, state, tuple(fields), auto,
                                          None if oracle is None else oracle.completed, residual, receipt.contributor_id))
    if approved:
        raise ValueError("Critical adjudication targets an out-of-scope receipt or outcome stage.")
    receipts = tuple(receipts)
    validate_comparison_binding(bound.frozen, bound.frozen.sha256, bound.bundle.scope, receipts)
    return ComparisonPacket(
        bound.frozen.sha256, bound.bundle.provenance.source_record_reference,
        bound.references_sha256, bound.join_sha256, bound.orders_sha256,
        alignment_sha256, bound.bundle.scope, rules, receipts, tuple(matches),
        tuple(sorted(critical_adjudications, key=lambda c: (c.receipt_id, c.stage))), oracle_enabled,
    )
