"""Synthetic tests for passing an existing FR01 observation into FC01."""

from dataclasses import replace
from unittest.mock import patch

import pytest

from pipeline.proposed import feature_construction as feature
from pipeline.proposed.feature_readiness import (
    FeatureInputReadinessIntegrityError,
    inspect_feature_input_readiness,
)
from pipeline.proposed.hard_constraint_contracts_v2 import ConstraintAggregateStateV2
from test_proposed_feature_construction_replay_meter_v1 import graph, ledgers, scope
from test_proposed_feature_readiness_replay_meter_v1 import refuse as refuse_readiness


def _construct(audit, results, readiness):
    return feature.construct_purchase_date_features_from_readiness_v0(
        operand_audit=audit,
        constraint_results=results,
        input_readiness=readiness,
    )


@pytest.mark.parametrize(
    ("options", "retained", "eligible"),
    [
        ({"values": ("31/02/2026", "2026-10-25"), "confidence": None}, 3, 2),
        ({"invalid_original": True, "values": ("30/02/2026",)}, 2, 0),
    ],
)
def test_reuse_keeps_readiness_and_v2_audit_with_unchanged_features(
    options, retained, eligible
):
    with graph(own=False, **options) as (audit, results, _):
        readiness = inspect_feature_input_readiness(operand_audit=audit)
        expected = feature.construct_purchase_date_features_v0(
            operand_audit=audit, constraint_results=results
        )

        with patch.object(
            feature, "inspect_feature_input_readiness", wraps=inspect_feature_input_readiness
        ) as inspect:
            output = _construct(audit, results, readiness)

        inspect.assert_called_once_with(operand_audit=audit)
        assert output == expected
        assert output.input_readiness is readiness
        assert output.operand_audit is readiness.operand_audit is audit
        assert output.constraint_results is results
        assert len(readiness.candidate_observations) == len(results) == retained
        assert len(output.candidate_features) == eligible
        assert readiness.candidate_observations[0].candidate is results[0].c0_candidate
        actual = tuple(vector.constraint_result for vector in output.candidate_features)
        expected_results = tuple(
            result for result in results
            if result.aggregate_state is ConstraintAggregateStateV2.ELIGIBLE
        )
        assert all(left is right for left, right in zip(actual, expected_results, strict=True))


def test_wrong_readiness_type_or_detached_parent_is_refused_before_replay():
    with graph(own=False) as (audit, results, _):
        detached_audit = replace(audit)
        assert detached_audit == audit and detached_audit is not audit
        detached_readiness = inspect_feature_input_readiness(operand_audit=detached_audit)

        with patch.object(feature, "_validated_candidate_set") as validate:
            with pytest.raises(TypeError, match="FeatureInputReadinessResultV0"):
                _construct(audit, results, None)
            with pytest.raises(feature.FeatureConstructionIntegrityError, match="exact D3 operand audit"):
                _construct(audit, results, detached_readiness)

        validate.assert_not_called()


def test_modified_readiness_is_replayed_and_rejected():
    with graph(own=False) as (audit, results, _):
        readiness = inspect_feature_input_readiness(operand_audit=audit)
        object.__setattr__(readiness, "_primitive_observation", ())

        with pytest.raises(
            feature.FeatureConstructionIntegrityError, match="failed complete revalidation"
        ) as failure:
            _construct(audit, results, readiness)

        assert isinstance(failure.value.__cause__, FeatureInputReadinessIntegrityError)


def test_reordered_v2_population_remains_an_integrity_error():
    with graph(own=False, values=("2026-10-25",)) as (audit, results, _):
        readiness = inspect_feature_input_readiness(operand_audit=audit)
        assert len(results) == 2
        with pytest.raises(feature.FeatureConstructionIntegrityError, match="candidate order"):
            _construct(audit, results[::-1], readiness)


def test_active_replay_charges_one_saved_replay_and_one_fresh_inspection():
    with graph() as (audit, results, _), ledgers() as (_, _, readiness_meter):
        readiness = inspect_feature_input_readiness(operand_audit=audit)
        before = readiness_meter.usage()
        with scope(max_readiness_inspections=1, max_readiness_replays=1) as construction_meter:
            output = _construct(audit, results, readiness)
            used = construction_meter.usage()

        assert output.input_readiness is readiness
        assert used["max_readiness_replays"] == 1
        assert used["max_readiness_inspections"] == 1
        after = readiness_meter.usage()
        assert after["max_result_validations"] - before["max_result_validations"] == 2


def test_upstream_readiness_limit_refuses_without_returning_features():
    with graph() as (audit, results, _):
        readiness = inspect_feature_input_readiness(operand_audit=audit)
        with ledgers(fr_limits={"max_result_validations": 1}), scope() as meter:
            with refuse_readiness("max_result_validations"):
                _construct(audit, results, readiness)

            used = meter.usage()
            assert used["max_readiness_replays"] == 1
            assert used["max_readiness_inspections"] == 1
