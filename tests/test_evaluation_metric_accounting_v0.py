"""Synthetic declaration accounting; no extraction accuracy or matching claims."""

from dataclasses import FrozenInstanceError, replace
from unittest.mock import patch
import json

import pytest

from evaluation.manifest_schema import DatasetTier
from evaluation.prediction_schema import EvaluationRunScope, PredictionExecutionState
from evaluation.reference_schema import ReferenceAvailability
from evaluation.receipt_join_schema import ReceiptJoinOutcome
from evaluation.row_alignment_schema import RowLinkOutcome
from evaluation.exclusion_ledger import DenominatorAction
from pipeline.contracts import FieldStatus, OutputStage, ReceiptFieldName
from evaluation.metric_accounting_v0 import (
    AccountingCategoryV0 as Category,
    AccountingContractError,
    AccountingStateV0 as State,
    AccountingUnsupportedError,
    DeclaredComparisonV0 as Comparison,
    SyntheticFieldComparisonV0,
    SyntheticFieldUnitV0,
    SyntheticUnitAccountingV0,
    SyntheticMethodAccountingV0,
    SyntheticAccountingResultV0,
    account_synthetic_field_outcomes_v0,
    serialize_synthetic_accounting_v0,
)


def scope(system="B2", **changes):
    values = dict(dataset_id="synthetic-dataset", dataset_tier=DatasetTier.TIER_A,
                  partition_id="synthetic-partition", cohort_id="synthetic-cohort",
                  run_id="synthetic-run", system_id=system,
                  configuration_id="synthetic-config", output_stage=OutputStage.PRE_REVIEW_AUTOMATIC)
    values.update(changes)
    return EvaluationRunScope(**values)


def unit(number=1, system="B2", **changes):
    values = dict(scope=scope(system), reference_snapshot_id="synthetic-reference-v1",
                  reference_receipt_id=f"reference-receipt-{number}",
                  reference_field_id=f"reference-field-{number}",
                  field_name=ReceiptFieldName.STORE_NAME, reference_row_id=None)
    values.update(changes)
    return SyntheticFieldUnitV0(**values)


def declared(target, outcome=Comparison.CORRECT, **changes):
    values = dict(unit=target, reference_availability=ReferenceAvailability.AVAILABLE,
                  comparison=outcome, prediction_execution_state=PredictionExecutionState.STRUCTURED_OUTPUT,
                  prediction_field_status=FieldStatus.EXTRACTED,
                  prediction_receipt_id="prediction-" + target.reference_receipt_id,
                  prediction_field_id="prediction-" + target.reference_field_id,
                  prediction_row_id=None, row_coverage=None,
                  receipt_coverage=ReceiptJoinOutcome.JOINED, reference_pending=False)
    if target.reference_row_id is not None:
        values.update(prediction_row_id="prediction-" + target.reference_row_id,
                      row_coverage=RowLinkOutcome.MATCHED)
    values.update(changes)
    return SyntheticFieldComparisonV0(**values)


def no_output(target, execution=PredictionExecutionState.EXECUTION_FAILED, **changes):
    return declared(target, Comparison.NOT_COMPARED, prediction_execution_state=execution,
                    prediction_field_status=None, prediction_field_id=None,
                    prediction_row_id=None, row_coverage=None, **changes)


def count(units, comparisons):
    return account_synthetic_field_outcomes_v0(units=tuple(units), comparisons=tuple(comparisons))


def test_independent_population_oracle_and_no_performance_values():
    units = tuple(unit(i) for i in range(1, 9))
    declarations = (
        declared(units[0]), declared(units[1], Comparison.INCORRECT),
        declared(units[2], Comparison.NOT_COMPARED, prediction_field_status=FieldStatus.MISSING),
        declared(units[3], Comparison.NOT_COMPARED, prediction_field_status=FieldStatus.UNRESOLVED),
        no_output(units[4]),
        no_output(units[5], PredictionExecutionState.FALLBACK_NO_UPDATE),
        declared(units[6], Comparison.NOT_COMPARED, reference_availability=ReferenceAvailability.UNAVAILABLE),
        declared(units[7], Comparison.NOT_COMPARED, reference_availability=None, reference_pending=True),
    )
    result = count(units, declarations)
    method = result.methods[0]
    # Eight separately constructed events, one in each named category.
    for category in (Category.DECLARED_CORRECT, Category.DECLARED_INCORRECT,
                     Category.MISSING_PREDICTION, Category.UNRESOLVED_PREDICTION,
                     Category.EXECUTION_FAILED, Category.FALLBACK_NO_UPDATE,
                     Category.TRUTH_UNAVAILABLE, Category.ADJUDICATION_PENDING):
        assert method.count(category) == 1
    assert method.count(Category.UNMATCHED_REFERENCE) == 0
    assert method.count(Category.MISSING_TERMINAL_RESULT) == 0
    assert result.expected_total == result.declared_total == 8
    assert result.missing_terminal_total == 0
    assert method.reference_available_total == 6
    assert result.state is State.BLOCKED
    payload = json.loads(serialize_synthetic_accounting_v0(result))
    assert payload["metric_implementation"] == "NOT_IMPLEMENTED"
    assert payload["metric_values"] is None
    assert all(name not in payload for name in ("precision", "recall", "f1", "accuracy"))


def test_independently_tabulated_unequal_counts_for_two_methods():
    # Hand-tabulated population: B2 has 10 expected / 9 declared; proposed has
    # 5 expected / 5 declared. No per-field correctness is inferred from text.
    baseline = tuple(unit(i) for i in range(1, 11))
    proposed = tuple(unit(i, system="PROPOSED") for i in range(1, 6))
    declarations = (
        declared(baseline[0]), declared(baseline[1]),
        declared(baseline[2], Comparison.INCORRECT),
        declared(baseline[3], Comparison.INCORRECT),
        declared(baseline[4], Comparison.INCORRECT),
        declared(baseline[5], Comparison.NOT_COMPARED, prediction_field_status=FieldStatus.MISSING),
        declared(baseline[6], Comparison.NOT_COMPARED, prediction_field_status=FieldStatus.MISSING),
        no_output(baseline[7]),
        declared(baseline[8], Comparison.NOT_COMPARED, reference_availability=ReferenceAvailability.UNAVAILABLE),
        declared(proposed[0]), declared(proposed[1], Comparison.INCORRECT),
        declared(proposed[2]), declared(proposed[3]),
        no_output(proposed[4], PredictionExecutionState.FALLBACK_NO_UPDATE),
    )
    result = count(baseline + proposed, declarations)
    b2, corrected = result.methods
    assert b2.scope.system_id == "B2" and corrected.scope.system_id == "PROPOSED"
    assert (result.expected_total, result.declared_total, result.missing_terminal_total) == (15, 14, 1)
    assert (b2.count(Category.DECLARED_CORRECT), b2.count(Category.DECLARED_INCORRECT),
            b2.count(Category.MISSING_PREDICTION), b2.count(Category.EXECUTION_FAILED),
            b2.count(Category.TRUTH_UNAVAILABLE), b2.count(Category.MISSING_TERMINAL_RESULT)) == (2, 3, 2, 1, 1, 1)
    assert b2.reference_available_total == 8
    assert (b2.output_count("EMITTED"), b2.output_count("MISSING"),
            b2.output_count("EXECUTION_FAILED"), b2.output_count("MISSING_TERMINAL_RESULT")) == (6, 2, 1, 1)
    assert (corrected.count(Category.DECLARED_CORRECT), corrected.count(Category.DECLARED_INCORRECT),
            corrected.count(Category.FALLBACK_NO_UPDATE)) == (3, 1, 1)
    assert corrected.reference_available_total == 5
    assert corrected.state is State.COUNTED_ONLY and result.state is State.BLOCKED


@pytest.mark.parametrize("role", list(ReceiptFieldName))
def test_seven_existing_roles_keep_distinct_reference_and_prediction_ids(role):
    row = None if role in (ReceiptFieldName.STORE_NAME, ReceiptFieldName.PURCHASE_DATE,
                           ReceiptFieldName.RECEIPT_TOTAL) else "reference-row"
    target = unit(field_name=role, reference_row_id=row)
    declaration = declared(target)
    result = count((target,), (declaration,))
    entry = result.methods[0].entries[0]
    assert entry.unit is target and entry.comparison is declaration
    assert entry.category is Category.DECLARED_CORRECT
    assert entry.ledger_action is None
    assert result.state is State.COUNTED_ONLY


@pytest.mark.parametrize("field_status,category", [
    (FieldStatus.MISSING, Category.MISSING_PREDICTION),
    (FieldStatus.UNRESOLVED, Category.UNRESOLVED_PREDICTION),
])
def test_available_truth_missing_output_is_not_an_exclusion(field_status, category):
    target = unit()
    result = count((target,), (declared(target, Comparison.NOT_COMPARED,
                                       prediction_field_status=field_status),))
    entry = result.methods[0].entries[0]
    assert entry.category is category
    assert entry.ledger_action is DenominatorAction.INCLUDE_AS_EVALUATION_ERROR
    assert result.methods[0].reference_available_total == 1


@pytest.mark.parametrize("execution", [PredictionExecutionState.EXECUTION_FAILED,
                                      PredictionExecutionState.FALLBACK_NO_UPDATE])
def test_explicit_terminal_failure_remains_recorded(execution):
    target = unit()
    result = count((target,), (no_output(target, execution),))
    assert result.declared_total == 1 and result.missing_terminal_total == 0
    assert result.methods[0].entries[0].ledger_action is DenominatorAction.RETAIN_IN_APPLICABLE_DENOMINATORS
    assert result.methods[0].reference_available_total == 1


def test_unavailable_truth_does_not_hide_a_failed_output():
    target = unit()
    declaration = no_output(target, reference_availability=ReferenceAvailability.UNAVAILABLE)
    result = count((target,), (declaration,))
    method = result.methods[0]
    assert method.count(Category.TRUTH_UNAVAILABLE) == 1
    assert method.output_count("EXECUTION_FAILED") == 1
    assert method.reference_available_total == 0
    assert method.entries[0].ledger_action is DenominatorAction.EXCLUDE_TRUTH_DEPENDENT_FIELD
    assert result.state is State.NOT_ESTIMABLE


def test_pending_adjudication_blocks_instead_of_becoming_unavailable():
    target = unit()
    declaration = declared(target, Comparison.NOT_COMPARED,
                           reference_availability=None, reference_pending=True)
    result = count((target,), (declaration,))
    assert result.methods[0].count(Category.ADJUDICATION_PENDING) == 1
    assert result.methods[0].count(Category.TRUTH_UNAVAILABLE) == 0
    assert result.methods[0].entries[0].ledger_action is DenominatorAction.BLOCK_AFFECTED_EVALUATION
    assert result.state is State.BLOCKED


@pytest.mark.parametrize("item", [False, True])
def test_explicit_reference_only_receipt_is_recorded_without_inference(item):
    target = unit(field_name=ReceiptFieldName.QUANTITY if item else ReceiptFieldName.STORE_NAME,
                  reference_row_id="reference-row" if item else None)
    declaration = declared(target, Comparison.NOT_COMPARED,
                           receipt_coverage=ReceiptJoinOutcome.REFERENCE_ONLY,
                           prediction_execution_state=None, prediction_field_status=None,
                           prediction_receipt_id=None, prediction_field_id=None,
                           prediction_row_id=None, row_coverage=None)
    result = count((target,), (declaration,))
    assert result.methods[0].count(Category.UNMATCHED_REFERENCE) == 1
    assert result.methods[0].entries[0].ledger_action is DenominatorAction.INCLUDE_AS_EVALUATION_ERROR


def test_declared_reference_only_row_keeps_reference_row_identity():
    target = unit(field_name=ReceiptFieldName.QUANTITY, reference_row_id="reference-row")
    declaration = declared(target, Comparison.NOT_COMPARED, row_coverage=RowLinkOutcome.REFERENCE_ONLY,
                           prediction_field_status=None, prediction_field_id=None, prediction_row_id=None)
    result = count((target,), (declaration,))
    assert result.methods[0].entries[0].unit.reference_row_id == "reference-row"
    assert result.methods[0].count(Category.UNMATCHED_REFERENCE) == 1


def test_missing_terminal_result_is_explicit_and_reconciles_expected_population():
    first, second = unit(1), unit(2)
    result = count((first, second), (declared(first),))
    assert (result.expected_total, result.declared_total, result.missing_terminal_total) == (2, 1, 1)
    missing = next(e for e in result.methods[0].entries if e.unit == second)
    assert missing.comparison is None
    assert missing.category is Category.MISSING_TERMINAL_RESULT
    assert missing.ledger_action is DenominatorAction.BLOCK_RUN_OR_METRIC
    assert result.state is State.BLOCKED


def test_methods_are_not_pooled_and_complete_scopes_are_preserved():
    baseline, proposed = unit(system="B2"), unit(system="PROPOSED")
    result = count((proposed, baseline), (declared(proposed, Comparison.INCORRECT), declared(baseline)))
    assert len(result.methods) == 2 and result.expected_total == 2
    by_system = {m.scope.system_id: m for m in result.methods}
    assert by_system["B2"].count(Category.DECLARED_CORRECT) == 1
    assert by_system["PROPOSED"].count(Category.DECLARED_INCORRECT) == 1
    assert by_system["B2"].count(Category.DECLARED_INCORRECT) == 0


def test_reordered_inputs_have_identical_result_and_serialized_bytes():
    units = tuple(unit(i, system=s) for s in ("B2", "PROPOSED") for i in (1, 2))
    declarations = tuple(declared(u) for u in units)
    first = count(units, declarations)
    second = count(reversed(units), reversed(declarations))
    assert first == second
    assert serialize_synthetic_accounting_v0(first) == serialize_synthetic_accounting_v0(second)


def test_empty_population_has_no_numeric_performance_value():
    result = count((), ())
    assert result.methods == () and result.expected_total == result.declared_total == 0
    assert result.state is State.NOT_ESTIMABLE
    assert json.loads(serialize_synthetic_accounting_v0(result))["metric_values"] is None


@pytest.mark.parametrize("changes", [
    {"reference_availability": ReferenceAvailability.UNAVAILABLE},
    {"reference_pending": True}, {"reference_availability": None},
    {"comparison": Comparison.NOT_COMPARED},
    {"prediction_field_status": FieldStatus.MISSING},
    {"prediction_execution_state": PredictionExecutionState.EXECUTION_FAILED},
    {"prediction_receipt_id": None}, {"prediction_field_id": None},
    {"prediction_row_id": "unexpected-row"}, {"row_coverage": RowLinkOutcome.MATCHED},
    {"reference_pending": 1}, {"comparison": "CORRECT"},
    {"reference_availability": "AVAILABLE"}, {"prediction_field_status": "EXTRACTED"},
    {"prediction_execution_state": "STRUCTURED_OUTPUT"},
])
def test_contradictory_and_wrong_typed_declarations_are_rejected(changes):
    with pytest.raises(AccountingContractError):
        declared(unit(), **changes)


@pytest.mark.parametrize("changes", [
    {"field_name": ReceiptFieldName.QUANTITY}, {"reference_row_id": "wrong-row"},
    {"reference_field_id": ""}, {"reference_receipt_id": "bad id"},
    {"reference_snapshot_id": ""}, {"scope": None}, {"field_name": "STORE_NAME"},
])
def test_invalid_unit_contract_is_rejected(changes):
    with pytest.raises(AccountingContractError):
        unit(**changes)


@pytest.mark.parametrize("which", ["units", "comparisons"])
def test_duplicate_keys_are_rejected(which):
    target = unit(); declaration = declared(target)
    with pytest.raises(AccountingContractError):
        count((target, target) if which == "units" else (target,),
              (declaration, declaration) if which == "comparisons" else (declaration,))


def test_extra_unplanned_declaration_is_rejected():
    with pytest.raises(AccountingContractError):
        count((unit(1),), (declared(unit(2)),))


def test_same_reference_field_cannot_change_role_or_row_under_another_method():
    baseline = unit()
    changed = unit(system="PROPOSED", field_name=ReceiptFieldName.PURCHASE_DATE)
    with pytest.raises(AccountingContractError):
        count((baseline, changed), (declared(baseline), declared(changed)))


def test_methods_cannot_disagree_on_the_same_reference_availability():
    baseline, proposed = unit(), unit(system="PROPOSED")
    with pytest.raises(AccountingContractError):
        count((baseline, proposed), (declared(baseline), declared(proposed, Comparison.NOT_COMPARED,
              reference_availability=ReferenceAvailability.UNAVAILABLE)))


def test_one_scope_cannot_mix_reference_snapshot_versions():
    first, second = unit(1), unit(2, reference_snapshot_id="different-version")
    with pytest.raises(AccountingContractError):
        count((first, second), (declared(first), declared(second)))


def test_duplicate_semantic_field_slot_is_rejected_even_with_different_field_id():
    first, second = unit(), unit(reference_field_id="another-field")
    with pytest.raises(AccountingContractError):
        count((first, second), (declared(first), declared(second)))


def test_prediction_field_cannot_be_reused_for_two_reference_fields():
    first = unit()
    second = unit(field_name=ReceiptFieldName.PURCHASE_DATE, reference_field_id="another-field")
    with pytest.raises(AccountingContractError):
        count((first, second), (declared(first), declared(second, prediction_field_id="prediction-reference-field-1")))


def test_tampered_frozen_declaration_is_revalidated():
    target = unit(); declaration = declared(target)
    object.__setattr__(declaration, "comparison", "CORRECT")
    with pytest.raises(AccountingContractError):
        count((target,), (declaration,))


def test_original_inputs_are_preserved_and_all_public_results_are_immutable():
    target = unit(); declaration = declared(target)
    before = (repr(target), repr(declaration))
    result = count((target,), (declaration,))
    assert (repr(target), repr(declaration)) == before
    assert result.methods[0].entries[0].unit is target
    assert result.methods[0].entries[0].comparison is declaration
    for record, attribute, value in ((target, "reference_field_id", "changed"),
                                     (declaration, "reference_pending", True),
                                     (result, "methods", ())):
        with pytest.raises(FrozenInstanceError):
            setattr(record, attribute, value)


@pytest.mark.parametrize("coverage", ["receipt", "row"])
def test_prediction_only_accounting_is_explicitly_unimplemented(coverage):
    target = unit(field_name=ReceiptFieldName.QUANTITY, reference_row_id="reference-row")
    with pytest.raises(AccountingUnsupportedError):
        declared(target, **({"receipt_coverage": ReceiptJoinOutcome.PREDICTION_ONLY}
                            if coverage == "receipt" else {"row_coverage": RowLinkOutcome.PREDICTION_ONLY}))


def test_no_extraction_or_runtime_projection_is_called():
    from pipeline import baseline_b1, baseline_b3, layout_b2, ocr_adapter
    from pipeline import backend_synthetic_coordinator_v0 as coordinator
    from pipeline.presentation_v1 import b2_synthetic_projection_v0 as projection
    with patch.object(baseline_b1, "extract_b1", side_effect=AssertionError("forbidden")), \
         patch.object(baseline_b3, "apply_b3", side_effect=AssertionError("forbidden")), \
         patch.object(layout_b2, "extract_b2", side_effect=AssertionError("forbidden")), \
         patch.object(ocr_adapter, "attach_gate_result", side_effect=AssertionError("forbidden")), \
         patch.object(coordinator, "coordinate_synthetic_receipt_v0", side_effect=AssertionError("forbidden")), \
         patch.object(projection, "project_retained_b2_fixture_presentation_v1", side_effect=AssertionError("forbidden")):
        target = unit()
        assert count((target,), (declared(target),)).expected_total == 1


@pytest.mark.parametrize("execution", [PredictionExecutionState.EXECUTION_FAILED,
                                      PredictionExecutionState.FALLBACK_NO_UPDATE])
def test_one_receipt_cannot_be_both_structured_and_failed_or_fallback(execution):
    first = unit()
    second = unit(reference_field_id="date-field", field_name=ReceiptFieldName.PURCHASE_DATE)
    with pytest.raises(AccountingContractError):
        count((first, second), (declared(first), no_output(second, execution)))


def test_one_receipt_cannot_be_both_joined_and_reference_only():
    first = unit()
    second = unit(reference_field_id="date-field", field_name=ReceiptFieldName.PURCHASE_DATE)
    absent = declared(second, Comparison.NOT_COMPARED,
                      receipt_coverage=ReceiptJoinOutcome.REFERENCE_ONLY,
                      prediction_execution_state=None, prediction_field_status=None,
                      prediction_receipt_id=None, prediction_field_id=None)
    with pytest.raises(AccountingContractError):
        count((first, second), (declared(first), absent))


def test_one_reference_row_cannot_be_both_matched_and_absent():
    quantity = unit(field_name=ReceiptFieldName.QUANTITY, reference_row_id="row-1")
    total = unit(field_name=ReceiptFieldName.LINE_TOTAL, reference_row_id="row-1", reference_field_id="total")
    absent = declared(total, Comparison.NOT_COMPARED, row_coverage=RowLinkOutcome.REFERENCE_ONLY,
                      prediction_field_status=None, prediction_row_id=None, prediction_field_id=None)
    with pytest.raises(AccountingContractError):
        count((quantity, total), (declared(quantity), absent))


@pytest.mark.parametrize("direction", ["prediction_to_references", "reference_to_predictions"])
def test_receipt_associations_are_one_to_one(direction):
    first = unit()
    second = unit(2) if direction == "prediction_to_references" else unit(
        reference_field_id="date", field_name=ReceiptFieldName.PURCHASE_DATE)
    change = {"prediction_receipt_id": "prediction-reference-receipt-1"} if direction == "prediction_to_references" else {
        "prediction_receipt_id": "other-prediction-receipt"}
    with pytest.raises(AccountingContractError):
        count((first, second), (declared(first), declared(second, **change)))


def test_two_reference_rows_cannot_share_one_prediction_row():
    first = unit(field_name=ReceiptFieldName.QUANTITY, reference_row_id="row-1")
    second = unit(field_name=ReceiptFieldName.QUANTITY, reference_row_id="row-2", reference_field_id="qty-2")
    with pytest.raises(AccountingContractError):
        count((first, second), (declared(first), declared(second, prediction_row_id="prediction-row-1")))


@pytest.mark.parametrize("scope_change", [
    {"run_id": "another-run"}, {"configuration_id": "another-configuration"},
    {"output_stage": OutputStage.HUMAN_REVIEWED}, {"partition_id": "another-partition"},
    {"cohort_id": "another-cohort"},
])
def test_every_existing_scope_dimension_remains_separate(scope_change):
    first = unit()
    second = unit(scope=scope(**scope_change))
    result = count((first, second), (declared(first), declared(second)))
    assert len(result.methods) == 2
    assert all(len(method.entries) == 1 for method in result.methods)


def test_all_missing_terminal_records_stay_blocked_not_empty_success():
    result = count((unit(1), unit(2)), ())
    assert result.state is State.BLOCKED
    assert (result.expected_total, result.declared_total, result.missing_terminal_total) == (2, 0, 2)


def test_blocked_method_does_not_remove_an_independent_methods_counts():
    first, second = unit(), unit(system="PROPOSED")
    result = count((first, second), (declared(first),))
    assert result.state is State.BLOCKED
    assert next(m for m in result.methods if m.scope.system_id == "B2").state is State.COUNTED_ONLY
    assert next(m for m in result.methods if m.scope.system_id == "PROPOSED").state is State.BLOCKED


@pytest.mark.parametrize("bad", [[], None, {}, "not-a-population"])
def test_only_immutable_tuple_populations_are_accepted(bad):
    with pytest.raises(AccountingContractError):
        account_synthetic_field_outcomes_v0(units=bad, comparisons=())
    with pytest.raises(AccountingContractError):
        account_synthetic_field_outcomes_v0(units=(), comparisons=bad)


def test_exact_types_exclude_declaration_subclasses():
    class ForeignUnit(SyntheticFieldUnitV0):
        pass
    with pytest.raises(AccountingContractError):
        ForeignUnit(scope=scope(), reference_snapshot_id="synthetic-reference-v1",
                    reference_receipt_id="receipt", reference_field_id="field",
                    field_name=ReceiptFieldName.STORE_NAME)


def test_forged_output_group_is_not_serialized_as_a_valid_audit():
    target = unit()
    result = count((target,), (declared(target),))
    with pytest.raises(AccountingContractError):
        # Stronger constructor validation may reject before serialization.
        method = replace(result.methods[0], reference_snapshot_id="forged")
        serialize_synthetic_accounting_v0(replace(result, methods=(method,)))


def test_serialization_retains_declared_predicted_state_and_original_identifiers():
    target = unit()
    declaration = declared(target, Comparison.INCORRECT)
    payload = json.loads(serialize_synthetic_accounting_v0(count((target,), (declaration,))))
    entry = payload["methods"][0]["entries"][0]
    assert entry["reference_field_id"] == "reference-field-1"
    assert entry["declaration"]["prediction_field_id"] == "prediction-reference-field-1"
    assert entry["declaration"]["comparison"] == "INCORRECT"
    assert payload["synthetic_only"] is True


# Deferred test-plan requirements: approved TP/FP/FN mapping for every terminal
# case; prediction-only field identity; value comparison/normalization profiles;
# item/receipt metric populations; correction harm, calibration and paired CIs.
# No executable test below asserts a guessed precision/recall/F1 convention.


def sfa_entry(number=1, **changes):
    target = unit(number, **changes)
    return SyntheticUnitAccountingV0(target, declared(target))


def sfa_method(entry=None):
    entry = sfa_entry() if entry is None else entry
    return SyntheticMethodAccountingV0(entry.unit.scope, entry.unit.reference_snapshot_id, (entry,))


@pytest.mark.parametrize("collection", ["entries", "methods"])
def test_sfa_cr01_mutable_constructor_collections_are_rejected(collection):
    entry = sfa_entry()
    if collection == "entries":
        original = [entry]
        with pytest.raises(AccountingContractError):
            SyntheticMethodAccountingV0(entry.unit.scope, entry.unit.reference_snapshot_id, original)
        assert original == [entry]  # No conversion, clearing or mutation.
    else:
        method = sfa_method(entry)
        original = [method]
        with pytest.raises(AccountingContractError):
            SyntheticAccountingResultV0(original)
        assert original == [method]


@pytest.mark.parametrize("collection", ["entries", "methods"])
def test_sfa_cr01_tuple_subclasses_are_rejected_without_iteration(collection):
    class ForeignTuple(tuple):
        def __iter__(self):
            raise AssertionError("Must reject the container before traversal")
    entry = sfa_entry()
    with pytest.raises(AccountingContractError):
        if collection == "entries":
            SyntheticMethodAccountingV0(entry.unit.scope, entry.unit.reference_snapshot_id, ForeignTuple((entry,)))
        else:
            SyntheticAccountingResultV0(ForeignTuple((sfa_method(entry),)))


@pytest.mark.parametrize("bad", [None, object(), (), "invalid"])
def test_sfa_cr01_wrong_unit_types_are_rejected(bad):
    with pytest.raises(AccountingContractError):
        SyntheticUnitAccountingV0(bad, None)


@pytest.mark.parametrize("bad", [object(), (), "CORRECT"])
def test_sfa_cr01_wrong_comparison_types_are_rejected(bad):
    with pytest.raises(AccountingContractError):
        SyntheticUnitAccountingV0(unit(), bad)


def test_sfa_cr01_wrong_unit_comparison_binding_is_rejected():
    with pytest.raises(AccountingContractError):
        SyntheticUnitAccountingV0(unit(1), declared(unit(2)))


def test_sfa_cr01_equal_immutable_unit_copies_keep_existing_binding_semantics():
    target = unit()
    equal_copy = replace(target)
    comparison = declared(equal_copy)
    entry = SyntheticUnitAccountingV0(target, comparison)
    assert entry.unit is target and entry.comparison is comparison


@pytest.mark.parametrize("kind", ["unit", "comparison"])
def test_sfa_cr01_nested_records_are_revalidated(kind):
    target = unit()
    comparison = declared(target)
    if kind == "unit":
        object.__setattr__(target, "reference_field_id", None)
    else:
        object.__setattr__(comparison, "comparison", "CORRECT")
    with pytest.raises(AccountingContractError):
        SyntheticUnitAccountingV0(target, comparison)


@pytest.mark.parametrize("level", ["method", "result"])
@pytest.mark.parametrize("bad", [None, object(), (), "invalid"])
def test_sfa_cr01_wrong_nested_output_types_are_rejected(level, bad):
    with pytest.raises(AccountingContractError):
        if level == "method":
            SyntheticMethodAccountingV0(scope(), "synthetic-reference-v1", (bad,))
        else:
            SyntheticAccountingResultV0((bad,))


@pytest.mark.parametrize("changes", [
    {"scope": None}, {"scope": scope("PROPOSED")},
    {"reference_snapshot_id": None}, {"reference_snapshot_id": "bad id"},
    {"reference_snapshot_id": "another-reference"},
])
def test_sfa_cr01_method_metadata_must_match_its_entries(changes):
    entry = sfa_entry()
    values = dict(scope=entry.unit.scope, reference_snapshot_id=entry.unit.reference_snapshot_id, entries=(entry,))
    values.update(changes)
    with pytest.raises(AccountingContractError):
        SyntheticMethodAccountingV0(**values)


def test_sfa_cr01_empty_method_group_is_rejected_but_empty_top_level_is_valid():
    with pytest.raises(AccountingContractError):
        SyntheticMethodAccountingV0(scope(), "synthetic-reference-v1", ())
    result = SyntheticAccountingResultV0(())
    assert result.expected_total == result.declared_total == result.missing_terminal_total == 0
    assert result.state is State.NOT_ESTIMABLE
    assert result == count((), ())


@pytest.mark.parametrize("kind", ["same_entry", "same_slot", "receipt_state", "row_state"])
def test_sfa_cr01_duplicate_or_contradictory_entries_are_rejected(kind):
    first = sfa_entry()
    if kind == "same_entry":
        second = first
    elif kind == "same_slot":
        second = sfa_entry(reference_field_id="different-field")
    elif kind == "receipt_state":
        target = unit(reference_field_id="date", field_name=ReceiptFieldName.PURCHASE_DATE)
        second = SyntheticUnitAccountingV0(target, no_output(target))
    else:
        first = sfa_entry(field_name=ReceiptFieldName.QUANTITY, reference_row_id="row")
        target = unit(field_name=ReceiptFieldName.LINE_TOTAL, reference_field_id="total", reference_row_id="row")
        comparison = declared(target, Comparison.NOT_COMPARED, row_coverage=RowLinkOutcome.REFERENCE_ONLY,
                              prediction_field_status=None, prediction_row_id=None, prediction_field_id=None)
        second = SyntheticUnitAccountingV0(target, comparison)
    with pytest.raises(AccountingContractError):
        SyntheticMethodAccountingV0(first.unit.scope, first.unit.reference_snapshot_id, (first, second))


@pytest.mark.parametrize("disjoint_entries", [False, True])
def test_sfa_cr01_duplicate_method_scopes_cannot_be_split_into_groups(disjoint_entries):
    first = sfa_method(sfa_entry(1))
    second = sfa_method(sfa_entry(2)) if disjoint_entries else first
    with pytest.raises(AccountingContractError):
        SyntheticAccountingResultV0((first, second))


@pytest.mark.parametrize("conflict", ["reference_shape", "reference_truth"])
def test_sfa_cr01_cross_method_reference_contradictions_are_rejected(conflict):
    first = sfa_method()
    target = unit(system="PROPOSED", **({"field_name": ReceiptFieldName.PURCHASE_DATE}
                                        if conflict == "reference_shape" else {}))
    comparison = (declared(target) if conflict == "reference_shape" else declared(
        target, Comparison.NOT_COMPARED, reference_availability=ReferenceAvailability.UNAVAILABLE))
    second = sfa_method(SyntheticUnitAccountingV0(target, comparison))
    with pytest.raises(AccountingContractError):
        SyntheticAccountingResultV0((first, second))


@pytest.mark.parametrize("level", ["entry", "method"])
def test_sfa_cr01_nested_output_tampering_is_revalidated_at_next_constructor(level):
    entry = sfa_entry()
    if level == "entry":
        object.__setattr__(entry, "comparison", declared(unit(2)))
        with pytest.raises(AccountingContractError):
            sfa_method(entry)
    else:
        method = sfa_method(entry)
        object.__setattr__(method, "reference_snapshot_id", "other-reference")
        with pytest.raises(AccountingContractError):
            SyntheticAccountingResultV0((method,))


def test_sfa_cr01_valid_outputs_retain_original_objects_and_cannot_be_aliased():
    target = unit()
    comparison = declared(target)
    entry = SyntheticUnitAccountingV0(target, comparison)
    entries = (entry,)
    method = SyntheticMethodAccountingV0(target.scope, target.reference_snapshot_id, entries)
    methods = (method,)
    result = SyntheticAccountingResultV0(methods)
    assert result.methods is methods and method.entries is entries
    assert entry.unit is target and entry.comparison is comparison and method.scope is target.scope
    for record, name, value in ((entry, "comparison", None), (method, "entries", ()), (result, "methods", ())):
        with pytest.raises(FrozenInstanceError):
            setattr(record, name, value)
    with pytest.raises(TypeError):
        entries[0] = entry
    with pytest.raises(TypeError):
        methods[0] = method
    assert result == count((target,), (comparison,))


def test_sfa_cr01_hand_specified_serialization_oracles_are_unchanged():
    # Literal review oracle: one declared-correct STORE_NAME, no exclusions or
    # missing events. Neither expected string is computed with production code.
    expected = (
        '{"declared_total":1,"expected_total":1,"methods":[{"categories":{'
        '"ADJUDICATION_PENDING":0,"DECLARED_CORRECT":1,"DECLARED_INCORRECT":0,'
        '"EXECUTION_FAILED":0,"FALLBACK_NO_UPDATE":0,"MISSING_PREDICTION":0,'
        '"MISSING_TERMINAL_RESULT":0,"TRUTH_UNAVAILABLE":0,"UNMATCHED_REFERENCE":0,'
        '"UNRESOLVED_PREDICTION":0},"entries":[{"category":"DECLARED_CORRECT",'
        '"declaration":{"comparison":"CORRECT","prediction_execution_state":"STRUCTURED_OUTPUT",'
        '"prediction_field_id":"prediction-reference-field-1","prediction_field_status":"EXTRACTED",'
        '"prediction_receipt_id":"prediction-reference-receipt-1","prediction_row_id":null,'
        '"receipt_coverage":"JOINED","reference_availability":"AVAILABLE",'
        '"reference_pending":false,"row_coverage":null},"field_name":"STORE_NAME",'
        '"ledger_action":null,"output_status":"EMITTED","reference_field_id":"reference-field-1",'
        '"reference_receipt_id":"reference-receipt-1","reference_row_id":null}],'
        '"expected_total":1,"outputs":{"EMITTED":1,"EXECUTION_FAILED":0,"FALLBACK_NO_UPDATE":0,'
        '"MISSING":0,"MISSING_TERMINAL_RESULT":0,"UNMATCHED_REFERENCE":0,"UNRESOLVED":0},'
        '"reference_available_total":1,"reference_snapshot_id":"synthetic-reference-v1",'
        '"scope":{"cohort_id":"synthetic-cohort","configuration_id":"synthetic-config",'
        '"dataset_id":"synthetic-dataset","dataset_tier":"TIER_A","output_stage":"PRE_REVIEW_AUTOMATIC",'
        '"partition_id":"synthetic-partition","run_id":"synthetic-run","schema_version":"0",'
        '"system_id":"B2"},"state":"COUNTED_ONLY"}],"metric_implementation":"NOT_IMPLEMENTED",'
        '"metric_values":null,"missing_terminal_total":0,"schema":"synthetic-field-outcome-accounting-v0",'
        '"state":"COUNTED_ONLY","synthetic_only":true}'
    )
    target = unit()
    assert serialize_synthetic_accounting_v0(count((target,), (declared(target),))) == expected
    assert serialize_synthetic_accounting_v0(count((), ())) == (
        '{"declared_total":0,"expected_total":0,"methods":[],"metric_implementation":"NOT_IMPLEMENTED",'
        '"metric_values":null,"missing_terminal_total":0,"schema":"synthetic-field-outcome-accounting-v0",'
        '"state":"NOT_ESTIMABLE","synthetic_only":true}'
    )
