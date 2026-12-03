"""Count explicitly declared synthetic field outcomes; compute no metrics.

Authority: proposed_evaluation_protocol_v0.md §§3.3, 6.1, 6.2 and the existing
exclusion-ledger actions. Evaluation decision-log schema approvals do not freeze
all metric semantics. This authorized subset therefore returns declaration
counts only: no TP/FP/FN, precision, recall, F1, accuracy or denominators for an
empirical metric. NOT_ESTIMABLE never carries a numeric performance value.

The caller supplies a complete expected population and pre-established synthetic
associations/outcomes. Neither an identity nor CORRECT authenticates its source.
There are no values, OCR observations, normalization, matching, data access,
runtime execution or file exports here. A reference snapshot ID is an opaque
declaration, not a digest verification or a new shared-schema member.

Pending adjudication uses a component-local flag and no availability value;
ReferenceAvailability itself is unchanged. Unavailable truth is counted apart
from output failures, so an exclusion never hides a declared execution failure.
Missing terminal records block accounting rather than becoming predictions.

Deferred contract/test-plan: prediction-only field populations; exact metric
event mapping and approval; normalization and matcher profiles; item/receipt
metrics, correction harm, calibration and statistical inference. This module
cannot establish real completeness, eligibility, adjudication or frozen runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
import re

from evaluation.exclusion_ledger import DenominatorAction
from evaluation.manifest_schema import DatasetTier
from evaluation.prediction_schema import EvaluationRunScope, PredictionExecutionState
from evaluation.receipt_join_schema import ReceiptJoinOutcome
from evaluation.reference_schema import (
    ITEM_LEVEL_FIELD_NAMES, RECEIPT_LEVEL_FIELD_NAMES, ReferenceAvailability,
)
from evaluation.row_alignment_schema import RowLinkOutcome
from pipeline.contracts import FieldStatus, OutputStage, ReceiptFieldName


class AccountingContractError(ValueError):
    """Malformed or contradictory declaration; no partial result is returned."""


class AccountingUnsupportedError(NotImplementedError):
    """A population outside this reference-field-only subset was requested."""


class DeclaredComparisonV0(str, Enum):
    CORRECT = "CORRECT"
    INCORRECT = "INCORRECT"
    NOT_COMPARED = "NOT_COMPARED"


class AccountingCategoryV0(str, Enum):
    DECLARED_CORRECT = "DECLARED_CORRECT"
    DECLARED_INCORRECT = "DECLARED_INCORRECT"
    MISSING_PREDICTION = "MISSING_PREDICTION"
    UNRESOLVED_PREDICTION = "UNRESOLVED_PREDICTION"
    EXECUTION_FAILED = "EXECUTION_FAILED"
    FALLBACK_NO_UPDATE = "FALLBACK_NO_UPDATE"
    UNMATCHED_REFERENCE = "UNMATCHED_REFERENCE"
    TRUTH_UNAVAILABLE = "TRUTH_UNAVAILABLE"
    ADJUDICATION_PENDING = "ADJUDICATION_PENDING"
    MISSING_TERMINAL_RESULT = "MISSING_TERMINAL_RESULT"


class AccountingStateV0(str, Enum):
    COUNTED_ONLY = "COUNTED_ONLY"
    BLOCKED = "BLOCKED"
    NOT_ESTIMABLE = "NOT_ESTIMABLE"


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*", re.ASCII)
_OUTPUTS = ("EMITTED", "MISSING", "UNRESOLVED", "EXECUTION_FAILED",
            "FALLBACK_NO_UPDATE", "UNMATCHED_REFERENCE", "MISSING_TERMINAL_RESULT")
_ACTIONS = {
    AccountingCategoryV0.DECLARED_CORRECT: None,
    AccountingCategoryV0.DECLARED_INCORRECT: None,
    AccountingCategoryV0.MISSING_PREDICTION: DenominatorAction.INCLUDE_AS_EVALUATION_ERROR,
    AccountingCategoryV0.UNRESOLVED_PREDICTION: DenominatorAction.INCLUDE_AS_EVALUATION_ERROR,
    AccountingCategoryV0.EXECUTION_FAILED: DenominatorAction.RETAIN_IN_APPLICABLE_DENOMINATORS,
    AccountingCategoryV0.FALLBACK_NO_UPDATE: DenominatorAction.RETAIN_IN_APPLICABLE_DENOMINATORS,
    AccountingCategoryV0.UNMATCHED_REFERENCE: DenominatorAction.INCLUDE_AS_EVALUATION_ERROR,
    AccountingCategoryV0.TRUTH_UNAVAILABLE: DenominatorAction.EXCLUDE_TRUTH_DEPENDENT_FIELD,
    AccountingCategoryV0.ADJUDICATION_PENDING: DenominatorAction.BLOCK_AFFECTED_EVALUATION,
    AccountingCategoryV0.MISSING_TERMINAL_RESULT: DenominatorAction.BLOCK_RUN_OR_METRIC,
}


def _require(condition: bool) -> None:
    if not condition:
        raise AccountingContractError("Invalid synthetic accounting record.")


def _identifier(value: object) -> None:
    _require(type(value) is str and _ID.fullmatch(value) is not None)


def _runtime_identifier(value: object) -> None:
    # Existing prediction identities promise nonblank text, not normalized IDs.
    _require(type(value) is str and bool(value.strip()))


def _scope(value: object) -> None:
    _require(type(value) is EvaluationRunScope)
    for name in ("dataset_id", "partition_id", "cohort_id", "run_id", "system_id", "configuration_id"):
        _identifier(getattr(value, name))
    _require(type(value.dataset_tier) is DatasetTier and type(value.output_stage) is OutputStage)
    _require(type(value.schema_version) is str and value.schema_version == "0")


@dataclass(frozen=True, slots=True, kw_only=True)
class SyntheticFieldUnitV0:
    """Expected reference field under one complete existing method/run scope."""

    scope: EvaluationRunScope
    reference_snapshot_id: str
    reference_receipt_id: str
    reference_field_id: str
    field_name: ReceiptFieldName
    reference_row_id: str | None = None

    def __post_init__(self) -> None:
        _unit(self)

    @property
    def identity_key(self) -> tuple[str, ...]:
        return (*self.scope.identity_key, self.reference_snapshot_id,
                self.reference_receipt_id, self.reference_field_id)


def _unit(value: object) -> None:
    _require(type(value) is SyntheticFieldUnitV0)
    _scope(value.scope)
    for name in ("reference_snapshot_id", "reference_receipt_id", "reference_field_id"):
        _identifier(getattr(value, name))
    _require(type(value.field_name) is ReceiptFieldName)
    if value.field_name in RECEIPT_LEVEL_FIELD_NAMES:
        _require(value.reference_row_id is None)
    else:
        _require(value.field_name in ITEM_LEVEL_FIELD_NAMES)
        _identifier(value.reference_row_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class SyntheticFieldComparisonV0:
    """Caller-declared association and outcome, never a comparison producer.

    Explicit None is required for inapplicable execution/field state. Receipt-
    only coverage declares absent prediction evidence, not a successful run.
    Item fields with structured predictions require an explicit MATCHED row;
    REFERENCE_ONLY rows declare absence without deriving any association.
    """

    unit: SyntheticFieldUnitV0
    reference_availability: ReferenceAvailability | None
    comparison: DeclaredComparisonV0
    prediction_execution_state: PredictionExecutionState | None
    prediction_field_status: FieldStatus | None
    reference_pending: bool = False
    receipt_coverage: ReceiptJoinOutcome = ReceiptJoinOutcome.JOINED
    row_coverage: RowLinkOutcome | None = None
    prediction_receipt_id: str | None = None
    prediction_row_id: str | None = None
    prediction_field_id: str | None = None

    def __post_init__(self) -> None:
        _comparison(self)


def _comparison(value: object) -> None:
    _require(type(value) is SyntheticFieldComparisonV0)
    _unit(value.unit)
    _require(type(value.comparison) is DeclaredComparisonV0)
    _require(type(value.reference_pending) is bool)
    if value.reference_pending:
        _require(value.reference_availability is None)
    else:
        _require(type(value.reference_availability) is ReferenceAvailability)
    _require(type(value.receipt_coverage) is ReceiptJoinOutcome)
    _require(value.row_coverage is None or type(value.row_coverage) is RowLinkOutcome)
    if (value.receipt_coverage is ReceiptJoinOutcome.PREDICTION_ONLY
            or value.row_coverage is RowLinkOutcome.PREDICTION_ONLY):
        raise AccountingUnsupportedError("Prediction-only field accounting is not implemented.")
    item = value.unit.field_name in ITEM_LEVEL_FIELD_NAMES
    if value.receipt_coverage is ReceiptJoinOutcome.REFERENCE_ONLY:
        _require(all(part is None for part in (
            value.prediction_execution_state, value.prediction_field_status,
            value.prediction_receipt_id, value.prediction_row_id,
            value.prediction_field_id, value.row_coverage)))
    else:
        _runtime_identifier(value.prediction_receipt_id)
        _require(type(value.prediction_execution_state) is PredictionExecutionState)
        if value.prediction_execution_state is PredictionExecutionState.STRUCTURED_OUTPUT:
            if value.row_coverage is RowLinkOutcome.REFERENCE_ONLY:
                _require(item and value.prediction_field_status is None
                         and value.prediction_row_id is None and value.prediction_field_id is None)
            else:
                _require(type(value.prediction_field_status) is FieldStatus)
                _runtime_identifier(value.prediction_field_id)
                if item:
                    _require(value.row_coverage is RowLinkOutcome.MATCHED)
                    _runtime_identifier(value.prediction_row_id)
                else:
                    _require(value.row_coverage is None and value.prediction_row_id is None)
        else:
            _require(value.prediction_field_status is None and value.prediction_field_id is None
                     and value.prediction_row_id is None and value.row_coverage is None)
    comparable = (not value.reference_pending
                  and value.reference_availability is ReferenceAvailability.AVAILABLE
                  and value.prediction_field_status is FieldStatus.EXTRACTED)
    _require((value.comparison in (DeclaredComparisonV0.CORRECT, DeclaredComparisonV0.INCORRECT))
             if comparable else value.comparison is DeclaredComparisonV0.NOT_COMPARED)


def _output(value: SyntheticFieldComparisonV0 | None) -> str:
    if value is None:
        return "MISSING_TERMINAL_RESULT"
    if (value.receipt_coverage is ReceiptJoinOutcome.REFERENCE_ONLY
            or value.row_coverage is RowLinkOutcome.REFERENCE_ONLY):
        return "UNMATCHED_REFERENCE"
    if value.prediction_execution_state is not PredictionExecutionState.STRUCTURED_OUTPUT:
        return value.prediction_execution_state.value
    return "EMITTED" if value.prediction_field_status is FieldStatus.EXTRACTED else value.prediction_field_status.value


def _category(value: SyntheticFieldComparisonV0 | None) -> AccountingCategoryV0:
    if value is None:
        return AccountingCategoryV0.MISSING_TERMINAL_RESULT
    if value.reference_pending:
        return AccountingCategoryV0.ADJUDICATION_PENDING
    if value.reference_availability is ReferenceAvailability.UNAVAILABLE:
        return AccountingCategoryV0.TRUTH_UNAVAILABLE
    output = _output(value)
    if output == "EMITTED":
        return (AccountingCategoryV0.DECLARED_CORRECT if value.comparison is DeclaredComparisonV0.CORRECT
                else AccountingCategoryV0.DECLARED_INCORRECT)
    return {"MISSING": AccountingCategoryV0.MISSING_PREDICTION,
            "UNRESOLVED": AccountingCategoryV0.UNRESOLVED_PREDICTION,
            "EXECUTION_FAILED": AccountingCategoryV0.EXECUTION_FAILED,
            "FALLBACK_NO_UPDATE": AccountingCategoryV0.FALLBACK_NO_UPDATE,
            "UNMATCHED_REFERENCE": AccountingCategoryV0.UNMATCHED_REFERENCE}[output]


@dataclass(frozen=True, slots=True)
class SyntheticUnitAccountingV0:
    unit: SyntheticFieldUnitV0
    comparison: SyntheticFieldComparisonV0 | None

    def __post_init__(self) -> None:
        _unit_accounting(self)

    @property
    def category(self) -> AccountingCategoryV0:
        return _category(self.comparison)

    @property
    def ledger_action(self) -> DenominatorAction | None:
        return _ACTIONS[self.category]

    @property
    def output_status(self) -> str:
        return _output(self.comparison)


@dataclass(frozen=True, slots=True)
class SyntheticMethodAccountingV0:
    scope: EvaluationRunScope
    reference_snapshot_id: str
    entries: tuple[SyntheticUnitAccountingV0, ...]

    def __post_init__(self) -> None:
        _method_accounting(self)

    def count(self, category: AccountingCategoryV0) -> int:
        _require(type(category) is AccountingCategoryV0)
        return sum(entry.category is category for entry in self.entries)

    def output_count(self, status: str) -> int:
        _require(type(status) is str and status in _OUTPUTS)
        return sum(entry.output_status == status for entry in self.entries)

    @property
    def reference_available_total(self) -> int:
        """Declaration count, not an approved empirical-metric denominator."""
        return sum(entry.comparison is not None
                   and entry.comparison.reference_availability is ReferenceAvailability.AVAILABLE
                   for entry in self.entries)

    @property
    def state(self) -> AccountingStateV0:
        if self.count(AccountingCategoryV0.ADJUDICATION_PENDING) or self.count(AccountingCategoryV0.MISSING_TERMINAL_RESULT):
            return AccountingStateV0.BLOCKED
        return (AccountingStateV0.COUNTED_ONLY if self.reference_available_total
                else AccountingStateV0.NOT_ESTIMABLE)


@dataclass(frozen=True, slots=True)
class SyntheticAccountingResultV0:
    methods: tuple[SyntheticMethodAccountingV0, ...]

    def __post_init__(self) -> None:
        _result_accounting(self)

    @property
    def expected_total(self) -> int:
        return sum(len(method.entries) for method in self.methods)

    @property
    def missing_terminal_total(self) -> int:
        return sum(method.count(AccountingCategoryV0.MISSING_TERMINAL_RESULT) for method in self.methods)

    @property
    def declared_total(self) -> int:
        return self.expected_total - self.missing_terminal_total

    @property
    def state(self) -> AccountingStateV0:
        if any(method.state is AccountingStateV0.BLOCKED for method in self.methods):
            return AccountingStateV0.BLOCKED
        return (AccountingStateV0.COUNTED_ONLY
                if any(method.state is AccountingStateV0.COUNTED_ONLY for method in self.methods)
                else AccountingStateV0.NOT_ESTIMABLE)


def _validated_population(
    units: tuple[SyntheticFieldUnitV0, ...],
    comparisons: tuple[SyntheticFieldComparisonV0, ...],
) -> tuple[dict, dict]:
    """Shared input/output graph validation; constructs no output records."""
    _require(type(units) is tuple and type(comparisons) is tuple)
    expected, slots, versions, reference_shapes = {}, set(), {}, {}
    for unit in units:
        _unit(unit)
        key = unit.identity_key
        _require(key not in expected)
        expected[key] = unit
        scope_key = unit.scope.identity_key
        slot = (scope_key, unit.reference_receipt_id, unit.reference_row_id, unit.field_name)
        _require(slot not in slots)
        slots.add(slot)
        _require(versions.setdefault(scope_key, unit.reference_snapshot_id) == unit.reference_snapshot_id)
        ref_key = (unit.scope.dataset_id, unit.scope.dataset_tier.value, unit.reference_snapshot_id,
                   unit.reference_receipt_id, unit.reference_field_id)
        shape = (unit.reference_row_id, unit.field_name)
        _require(reference_shapes.setdefault(ref_key, shape) == shape)
    declared, truths, receipt_forward, receipt_reverse, row_forward, row_reverse = {}, {}, {}, {}, {}, {}
    receipt_states, row_states = {}, {}
    prediction_fields = set()
    for comparison in comparisons:
        _comparison(comparison)
        unit = comparison.unit
        key = unit.identity_key
        _require(key in expected and expected[key] == unit and key not in declared)
        declared[key] = comparison
        ref_key = (unit.scope.dataset_id, unit.scope.dataset_tier.value, unit.reference_snapshot_id,
                   unit.reference_receipt_id, unit.reference_field_id)
        truth = (comparison.reference_availability, comparison.reference_pending)
        _require(truths.setdefault(ref_key, truth) == truth)
        receipt_key = (unit.scope.identity_key, unit.reference_receipt_id)
        receipt_state = (comparison.receipt_coverage, comparison.prediction_execution_state,
                         comparison.prediction_receipt_id)
        _require(receipt_states.setdefault(receipt_key, receipt_state) == receipt_state)
        if (unit.reference_row_id is not None
                and comparison.prediction_execution_state is PredictionExecutionState.STRUCTURED_OUTPUT):
            row_key = (*receipt_key, unit.reference_row_id)
            row_state = (comparison.row_coverage, comparison.prediction_row_id)
            _require(row_states.setdefault(row_key, row_state) == row_state)
        if comparison.receipt_coverage is ReceiptJoinOutcome.JOINED:
            scope_key = unit.scope.identity_key
            prediction_receipt = (scope_key, comparison.prediction_receipt_id)
            reference_receipt = (scope_key, unit.reference_receipt_id)
            _require(receipt_forward.setdefault(prediction_receipt, unit.reference_receipt_id) == unit.reference_receipt_id)
            _require(receipt_reverse.setdefault(reference_receipt, comparison.prediction_receipt_id) == comparison.prediction_receipt_id)
            if comparison.prediction_field_id is not None:
                prediction_field = (*prediction_receipt, comparison.prediction_field_id)
                _require(prediction_field not in prediction_fields)
                prediction_fields.add(prediction_field)
            if comparison.prediction_row_id is not None:
                prediction_row = (*prediction_receipt, comparison.prediction_row_id)
                reference_row = (*reference_receipt, unit.reference_row_id)
                _require(row_forward.setdefault(prediction_row, unit.reference_row_id) == unit.reference_row_id)
                _require(row_reverse.setdefault(reference_row, comparison.prediction_row_id) == comparison.prediction_row_id)
    return expected, declared


def _unit_accounting(value: object) -> None:
    _require(type(value) is SyntheticUnitAccountingV0)
    _unit(value.unit)
    if value.comparison is not None:
        _comparison(value.comparison)
        _require(value.comparison.unit == value.unit)


def _method_accounting(value: object) -> None:
    _require(type(value) is SyntheticMethodAccountingV0)
    _scope(value.scope)
    _identifier(value.reference_snapshot_id)
    _require(type(value.entries) is tuple and bool(value.entries))
    for entry in value.entries:
        _unit_accounting(entry)
        _require(entry.unit.scope == value.scope
                 and entry.unit.reference_snapshot_id == value.reference_snapshot_id)
    _validated_population(
        tuple(entry.unit for entry in value.entries),
        tuple(entry.comparison for entry in value.entries if entry.comparison is not None),
    )


def _result_accounting(value: object) -> None:
    _require(type(value) is SyntheticAccountingResultV0 and type(value.methods) is tuple)
    scopes = set()
    for method in value.methods:
        _method_accounting(method)
        key = method.scope.identity_key
        _require(key not in scopes)
        scopes.add(key)
    _validated_population(
        tuple(entry.unit for method in value.methods for entry in method.entries),
        tuple(entry.comparison for method in value.methods for entry in method.entries
              if entry.comparison is not None),
    )


def account_synthetic_field_outcomes_v0(
    *,
    units: tuple[SyntheticFieldUnitV0, ...],
    comparisons: tuple[SyntheticFieldComparisonV0, ...],
) -> SyntheticAccountingResultV0:
    """Reconcile a caller-frozen synthetic population; never infer completeness.

    Validate expected units before declarations. Reject duplicates, extra
    declarations and contradictions atomically. Preserve original objects,
    report absent declarations explicitly, and sort only for representation.
    No integer total pools correctness across different method/run scopes.
    """
    expected, declared = _validated_population(units, comparisons)
    grouped = {}
    for key, unit in sorted(expected.items()):
        grouped.setdefault(unit.scope.identity_key, []).append(SyntheticUnitAccountingV0(unit, declared.get(key)))
    result = SyntheticAccountingResultV0(tuple(
        SyntheticMethodAccountingV0(entries[0].unit.scope, entries[0].unit.reference_snapshot_id, tuple(entries))
        for _, entries in sorted(grouped.items())
    ))
    _require(result.expected_total == len(units) and result.declared_total == len(comparisons))
    return result


def serialize_synthetic_accounting_v0(result: SyntheticAccountingResultV0) -> str:
    """Deterministic in-memory audit JSON; no research-result file export."""
    _require(type(result) is SyntheticAccountingResultV0 and type(result.methods) is tuple)
    for method in result.methods:
        _require(type(method) is SyntheticMethodAccountingV0 and type(method.entries) is tuple)
        _scope(method.scope)
        _identifier(method.reference_snapshot_id)
        for entry in method.entries:
            _require(type(entry) is SyntheticUnitAccountingV0)
    rebuilt = account_synthetic_field_outcomes_v0(
        units=tuple(entry.unit for method in result.methods for entry in method.entries),
        comparisons=tuple(entry.comparison for method in result.methods for entry in method.entries
                          if entry.comparison is not None),
    )
    _require(rebuilt == result)
    methods = []
    for method in result.methods:
        methods.append({
            "scope": {name: (value.value if isinstance(value, Enum) else value)
                      for name in ("dataset_id", "dataset_tier", "partition_id", "cohort_id", "run_id",
                                   "system_id", "configuration_id", "output_stage", "schema_version")
                      for value in (getattr(method.scope, name),)},
            "reference_snapshot_id": method.reference_snapshot_id,
            "state": method.state.value,
            "expected_total": len(method.entries),
            "reference_available_total": method.reference_available_total,
            "categories": {category.value: method.count(category) for category in AccountingCategoryV0},
            "outputs": {output: method.output_count(output) for output in _OUTPUTS},
            "entries": [{"reference_receipt_id": entry.unit.reference_receipt_id,
                         "reference_field_id": entry.unit.reference_field_id,
                         "reference_row_id": entry.unit.reference_row_id,
                         "field_name": entry.unit.field_name.value,
                         "category": entry.category.value, "output_status": entry.output_status,
                         "ledger_action": None if entry.ledger_action is None else entry.ledger_action.value,
                         "declaration": None if entry.comparison is None else {
                             name: (value.value if isinstance(value, Enum) else value)
                             for name in ("reference_availability", "reference_pending", "comparison",
                                          "prediction_execution_state", "prediction_field_status", "receipt_coverage",
                                          "row_coverage", "prediction_receipt_id", "prediction_row_id", "prediction_field_id")
                             for value in (getattr(entry.comparison, name),)}} for entry in method.entries],
        })
    return json.dumps({"schema": "synthetic-field-outcome-accounting-v0", "synthetic_only": True,
                       "state": result.state.value, "expected_total": result.expected_total,
                       "declared_total": result.declared_total,
                       "missing_terminal_total": result.missing_terminal_total,
                       "metric_implementation": "NOT_IMPLEMENTED", "metric_values": None,
                       "methods": methods}, sort_keys=True, ensure_ascii=True,
                      allow_nan=False, separators=(",", ":"))
