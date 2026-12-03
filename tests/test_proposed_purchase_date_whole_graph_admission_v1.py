"""Independent WG03 MVP oracles using genuine synthetic receipt records."""

from asyncio import CancelledError as AsyncCancelledError
from concurrent.futures import CancelledError as FutureCancelledError
from contextlib import ExitStack, contextmanager
from dataclasses import FrozenInstanceError, fields, replace
import subprocess
import sys
from unittest.mock import patch

import pytest

from pipeline import baseline_b3, contracts as base, layout_b2
from pipeline.proposed import (
    adapter, backend_observational_path, candidate_deduplication, candidate_finalization,
    candidate_generation, candidate_identity, candidate_limiting, candidate_provenance,
    candidate_ranking, feature_construction, feature_readiness, hard_constraint_context,
    hard_constraint_contracts_v2, hard_constraint_operands, purchase_date_calendar_validity,
    purchase_date_constraint_stage, suspicion,
)
from pipeline.proposed.contracts import CandidateSourceKind, SourceCharacterSpanV1
from pipeline.proposed.native_confidence_recipe_v1 import NativeConfidenceScopeV1
from pipeline.proposed.owned_numeric_producer_v1 import (
    OwnedNumericErrorCodeV1, OwnedNumericErrorV1, OwnedNumericScopeV1,
    configure_owned_numeric_registry_capacity_v1,
)
from pipeline.proposed import purchase_date_whole_graph_admission_v1 as preflight_module
from pipeline.proposed.purchase_date_whole_graph_admission_v1 import (
    PreflightCoverageV1 as Coverage, PreflightRefusalV1 as Refusal,
    PreflightStatusV1 as Status, PurchaseDatePreflightLimitsV1, PurchaseDatePreflightResultV1,
    preflight_purchase_date_whole_graph_v1,
)
import test_proposed_backend_integration as integration_fixture
import test_proposed_backend_observational_path as observational_fixture
from test_proposed_owned_numeric_producer_v1 import TinyFixture, profile


LIMITS = PurchaseDatePreflightLimitsV1(
    max_depth=24, max_occurrences=30000, max_tuple_arity=64, max_string_width=512,
    max_total_text=200000, max_integer_bits=64, max_tokens=128, max_polygon_points=1024,
    max_rows=32, max_fields=128, max_seeds=64, max_spans=256, max_total_span_length=8192,
    max_references=4096, max_profile_members=4, max_census_work=2000000,
    max_arithmetic=(1 << 63) - 1, max_anchor_count=64, max_source_id_codepoints=128,
    max_total_source_id_codepoints=4096, max_anchor_work=8192,
)


def _fixture(altered, *, confidence=0.91, value="2026-10-16"):
    fixture = TinyFixture(confidence)
    value_adapter, method = fixture.adapter_and_method(base.ReceiptFieldName.PURCHASE_DATE)
    seeds = tuple(
        fixture.seed(method, suffix=f"wg03-{index}",
                     source_kind=CandidateSourceKind.GENERIC_NORMALIZATION, proposed_value=literal)
        for index, literal in enumerate((value,) if altered is True else altered or ())
    )
    value_adapter, method = fixture.with_seeds(value_adapter, method, seeds)
    output = value_adapter.original_b2_result.receipt_output
    tokens = output.source_evidence.tokens
    fields = (output.store_name, output.purchase_date,
              *(f for row in output.items for f in row.fields), output.receipt_total)
    return value_adapter, method, tokens, fields


@contextmanager
def _owner_case(altered=False, *, confidence=0.91, value="2026-10-16", owner_options=None,
                anchor_case=None, legacy=False):
    value_adapter, method, tokens, fields = _fixture(altered, confidence=confidence, value=value)
    template = integration_fixture.ProposedBackendIntegrationTests.suspicion(method)
    if not legacy:
        configure_owned_numeric_registry_capacity_v1(5000)
    captured_tokens = tokens
    if anchor_case == "detached":
        captured_tokens = tuple(replace(token) for token in tokens)
    elif anchor_case == "reordered":
        captured_tokens = tuple(reversed(tokens))
    owner = OwnedNumericScopeV1(
        profile=profile(**({"max_owner_work_units": 50000000} | (owner_options or {}))),
        ocr_sources=captured_tokens, extractor_sources=fields,
    )
    with owner:
        # Build the stored suspicion inputs before the monitored preflight.
        # The legacy template itself already consists of genuine domain records.
        value_suspicion = template
        if anchor_case not in ("detached", "reordered"):
            def rule(old):
                return replace(
                    old, threshold=owner.construct_decimal(sign=0, coefficient="50", quantum_exponent=-2),
                    domain_minimum=owner.zero, domain_maximum=owner.one,
                )
            configuration = replace(
                template.configuration,
                ocr_confidence_rule=rule(template.configuration.ocr_confidence_rule),
                extractor_confidence_rule=rule(template.configuration.extractor_confidence_rule),
            )
            value_suspicion = suspicion.detect_suspicion(method, template.context, configuration)
        theta = value_suspicion.theta_a_ref
        values = dict(
            adapter_result=value_adapter, suspicion_result=value_suspicion,
            ranking_configuration=candidate_ranking.CandidateRankingConfigurationV0(theta_a_ref=theta),
            limiting_configuration=candidate_limiting.CandidateLimitingConfigurationV0(
                theta_a_ref=theta, candidate_limit=3, fixture_reference="synthetic:wg03-mvp",
            ),
            rule_profile_reference=observational_fixture.ProposedBackendObservationalPathTests.profile(theta),
            grammar_reference=purchase_date_calendar_validity.PURCHASE_DATE_GRAMMAR_REFERENCE,
            owner=owner, limits=LIMITS,
        )
        yield owner, values, tokens, fields


_PRODUCERS = (
    (baseline_b3, "parse_generic_date"), (baseline_b3, "normalize_receipt_text"),
    (layout_b2, "extract_b2"), (adapter, "adapt_b2_to_proposed"), (suspicion, "detect_suspicion"),
    (backend_observational_path, "_execute_purchase_date_observational_graph_v0"),
    *((backend_observational_path, name) for name in (
        "_generate_candidate_drafts", "_deduplicate_candidate_drafts", "_prepare_candidate_identities",
        "_materialize_altered_provenance", "_compute_preliminary_candidate_ranking",
        "_apply_candidate_limit", "_materialize_ranked_candidate_records",
        "_prepare_hard_constraint_inputs", "_audit_hard_constraint_operands",
        "_evaluate_purchase_date_constraint_stage_v0",
    )),
    (candidate_generation, "generate_candidate_drafts"),
    (candidate_deduplication, "deduplicate_candidate_drafts"),
    (candidate_deduplication, "normalize_candidate_value"),
    (candidate_deduplication, "parse_generic_date"), (candidate_identity, "prepare_candidate_identities"),
    (candidate_provenance, "materialize_altered_provenance"),
    (candidate_ranking, "compute_preliminary_candidate_ranking"),
    (candidate_limiting, "apply_candidate_limit"),
    (candidate_finalization, "materialize_ranked_candidate_records"),
    (hard_constraint_context, "prepare_hard_constraint_inputs"),
    (hard_constraint_operands, "audit_hard_constraint_operands"),
    (purchase_date_constraint_stage, "evaluate_purchase_date_constraint_stage_v0"),
    (purchase_date_calendar_validity, "evaluate_purchase_date_calendar_validity_v0"),
    (purchase_date_calendar_validity, "recognizes_purchase_date_grammar_v0"),
    (hard_constraint_contracts_v2, "build_source_bound_constraint_result_v2"),
    (feature_readiness, "inspect_feature_input_readiness"),
    (feature_construction, "construct_purchase_date_features_v0"),
    (adapter.ProposedAdapterResultV1, "__post_init__"),
    (suspicion.SuspicionResultV0, "__post_init__"),
    (hard_constraint_contracts_v2.HardConstraintProfileRefV2, "__post_init__"),
    (OwnedNumericScopeV1, "construct_decimal"), (OwnedNumericScopeV1, "divide_ratio"),
    (OwnedNumericScopeV1, "confidence"), (OwnedNumericScopeV1, "require_owned"),
    (NativeConfidenceScopeV1, "convert_ocr_confidence"),
    (NativeConfidenceScopeV1, "convert_extractor_confidence"),
)


def _inspection(owner, values, timeline=("anchors", "capacity"), *, capacity_failure=None):
    before = owner.inspect_capacity_v1()
    expected_anchors = OwnedNumericScopeV1.inspect_source_anchor_binding_v1
    expected_capacity = OwnedNumericScopeV1.inspect_capacity_v1
    calls = []

    def anchors(scope, **kwargs):
        assert scope is owner
        calls.append("anchors")
        expected_anchors(scope, **kwargs)

    def capacity(scope):
        assert scope is owner
        calls.append("capacity")
        if capacity_failure is not None:
            raise capacity_failure
        return expected_capacity(scope)

    try:
        with ExitStack() as stack:
            forbidden = [stack.enter_context(patch.object(obj, name, side_effect=AssertionError("dispatch")))
                         for obj, name in _PRODUCERS]
            stack.enter_context(patch.object(OwnedNumericScopeV1, "inspect_source_anchor_binding_v1", anchors))
            stack.enter_context(patch.object(OwnedNumericScopeV1, "inspect_capacity_v1", capacity))
            try:
                result = preflight_purchase_date_whole_graph_v1(**values)
            finally:
                for spy in forbidden:
                    spy.assert_not_called()
    finally:
        assert tuple(calls) == timeline
        assert owner.state == "OPEN" and owner.inspect_capacity_v1() == before
    return result, before


def _passed(case):
    altered = case in ("altered", "overflow", "collapse")
    literals = ("2026-10-16", "16 October 2026") if case == "collapse" else altered
    confidence = {"missing": None, "signed_zero": float("-0.0")}.get(case, 0.91)
    with _owner_case(literals, confidence=confidence) as (owner, values, tokens, fields):
        if case == "overflow":
            values["limiting_configuration"] = replace(values["limiting_configuration"], candidate_limit=1)
        result, capacity = _inspection(owner, values)
        assert result.status is Status.SUPPORTED_CHECKS_PASSED and result.refusal is None
        assert result.source_anchors_verified
        assert result.census.original_tokens == len(tokens)
        assert result.census.original_fields == len(fields)
        assert result.census.occurrences > len(tokens) + len(fields)
        assert result.anchor_inspection_work == 1 + len(tokens) + len(fields) + min(
            4096, 256 * (len(tokens) + len(fields)),
        )
        expected = {
            "altered": (1, 2, 44, 176, 24), "overflow": (1, 1, 31, 124, 22),
            "collapse": (2, 3, 57, 456, 42),
        }.get(case, (0, 1, 31, 0, 6))
        p, n, ranks, divisions, passes = expected
        ready = result.ready_path
        assert ready.possible_proposals == ready.possible_unique_groups == p
        assert ready.possible_retained == ready.possible_eligible == n
        assert (ready.ranking_derivations, ready.divisions, ready.regex_passes) == (ranks, divisions, passes)
        assert ready.generation_records == 11 + 2 * p and ready.g2a_derived_ids == 2 * n
        assert ready.feature_slot_groups == 5 * n
        assert ready.feature_operand_replays == 7 + 11 * n
        assert ready.feature_v2_validations == 5 * n
        width = 18 * (15 if case == "collapse" else max(
            len(values["suspicion_result"].method_ready_field.c0_value), 10 if altered else 0,
        ))
        assert ready.matcher_width == width
        independent_matcher = (880 + 1384 + (424 + 10432 * width + 11040 * width**2)
                               + (5208 + 22816 * width + 22080 * width**2))
        assert ready.matcher_work == passes * independent_matcher
        assert ready.matcher_copy_bytes == passes * (1152 * width + 288)
        assert ready.matcher_cumulative_scratch_bytes == passes * (1142 + 1158 + 1190 + 1190)
        assert ready.matcher_peak_scratch_bytes == 1190
        checks = {check.dimension: check for check in result.capacity_checks}
        method = values["suspicion_result"].method_ready_field
        native_per_group = sum(t.raw_confidence is not None for t in method.source_tokens)
        native_per_group += int(method.original_b2_field.confidence is not None)
        native = 5 * n * native_per_group
        assert checks["native_attempts"].demand == native
        assert checks["native_attempts"].remaining == capacity.native_attempts.remaining
        assert checks["divisions"].demand == divisions
        assert checks["recipe_constructions"].demand == 2 * divisions
        assert checks["owner_registry"].demand == 3 * divisions + native
        assert result.registry_publication_work == 5001 * (3 * divisions + native)
        assert result.covered_local_lookups == divisions + 24 * n
        assert result.registry_lookup_work == 4096 * (divisions + 24 * n)
        assert capacity.bounded_registry.work_reserved > 30000
        assert dict(result.scope_limitations)["downstream_ledger_totals"] is Coverage.NOT_ESTABLISHED
        assert dict(result.scope_limitations)["outer_decimal_division_workspace"] is Coverage.NATIVE_WORKSPACE_NOT_BYTE_ATTESTED
        with pytest.raises(FrozenInstanceError):
            result.source_anchors_verified = False


def _early_refusal(case):
    altered = case in ("unicode", "bad_span")
    with _owner_case(altered) as (owner, values, tokens, fields):
        adapter_result = values["adapter_result"]
        field = values["suspicion_result"].method_ready_field
        rule_profile = values["rule_profile_reference"]
        if case == "wrong_target":
            other = next(m for m in adapter_result.method_ready_fields
                         if m.field_name is base.ReceiptFieldName.STORE_NAME)
            object.__setattr__(values["suspicion_result"], "method_ready_field", other)
            code = Refusal.WRONG_TARGET
        elif case in ("grammar", "profile", "resource", "rule_population"):
            if case == "grammar":
                values["grammar_reference"] = "synthetic-invalid"
            elif case == "profile":
                values["rule_profile_reference"] = replace(rule_profile, profile_version="wrong")
            elif case == "rule_population":
                object.__setattr__(rule_profile, "ordered_rule_specs", ())
            else:
                rule = rule_profile.ordered_rule_specs[0]
                resource = hard_constraint_contracts_v2.HardConstraintResourceRefV2(
                    resource_reference_id="synthetic", resource_kind="TEST", resource_id="test",
                    resource_version="v0", declared_content_reference="synthetic:test",
                )
                values["rule_profile_reference"] = replace(
                    rule_profile, resource_references=(resource,),
                    ordered_rule_specs=(replace(rule, resource_reference_ids=("synthetic",)),),
                )
            code = Refusal.CONFIGURATION
        elif case == "detached_source":
            object.__setattr__(field, "source_tokens", tuple(replace(token) for token in field.source_tokens))
            code = Refusal.SOURCE_BINDING
        elif case == "detached_target":
            object.__setattr__(field, "original_b2_field", replace(field.original_b2_field))
            code = Refusal.SOURCE_BINDING
        elif case in ("unicode", "unicode_id"):
            if case == "unicode":
                object.__setattr__(adapter_result.b3_seeds[-1], "proposed_value", "\ud800")
            else:
                object.__setattr__(tokens[0], "token_id", "\udfff")
            code = Refusal.INVALID_UNICODE
        elif case == "bad_span":
            span = SourceCharacterSpanV1(tokens[0].token_id, 0, 1, "§")
            object.__setattr__(adapter_result.b3_seeds[-1], "source_spans", (span,))
            code = Refusal.SOURCE_BINDING
        elif case == "profile_type":
            values["limits"] = replace(LIMITS, max_depth=True)
            code = Refusal.INVALID_LIMITS
        else:
            limits = {
                "occurrences": {"max_occurrences": 2},
                "arity": {"max_tuple_arity": 1},
                "depth": {"max_depth": 2},
                "text": {"max_string_width": 2},
                "polygon": {"max_polygon_points": 1},
                "arithmetic": {"max_arithmetic": 5000},
                "census_work": {"max_census_work": 20},
            }
            values["limits"] = replace(LIMITS, **limits[case])
            code = Refusal.ARITHMETIC_LIMIT if case == "arithmetic" else Refusal.INPUT_LIMIT
        result, _ = _inspection(owner, values, ())
        assert result.status is Status.REFUSED and result.refusal is code
        assert result.ready_path is None and not result.source_anchors_verified


def _owner_refusal(case):
    anchor_case = case if case in ("detached", "reordered") else None
    with _owner_case(anchor_case=anchor_case, legacy=case == "legacy") as (owner, values, tokens, fields):
        if case == "anchor_work":
            values["limits"] = replace(LIMITS, max_anchor_work=1)
        elif case == "scalar_changed":
            token = values["suspicion_result"].method_ready_field.source_tokens[0]
            object.__setattr__(token, "raw_confidence", float(str(token.raw_confidence)))
        elif case == "status_changed":
            other_field = next(field for field in fields if field.field_name is base.ReceiptFieldName.STORE_NAME)
            status = base.FieldStatus.MISSING if other_field.status is not base.FieldStatus.MISSING else base.FieldStatus.UNRESOLVED
            object.__setattr__(other_field, "status", status)
            result, _ = _inspection(owner, values, ())
            assert result.status is Status.REFUSED and result.refusal is Refusal.SOURCE_BINDING
            return
        result, _ = _inspection(owner, values, ("anchors",))
        assert result.status is Status.REFUSED and result.refusal is (
            Refusal.OWNER_REFUSED if case == "legacy" else Refusal.ANCHOR_REFUSED
        )
        assert owner.one.as_tuple().digits == (1,)


def _capacity(case):
    expected = 176
    cap = expected + {"short": -1, "exact": 0, "over": 1}[case]
    with _owner_case(True, owner_options={"max_divisions": cap}) as (owner, values, _, _):
        result, capacity = _inspection(owner, values)
        division = next(check for check in result.capacity_checks if check.dimension == "divisions")
        assert division.demand == expected and division.remaining == capacity.divisions.remaining == cap
        assert result.status is (Status.REFUSED if case == "short" else Status.SUPPORTED_CHECKS_PASSED)
        assert result.refusal is (Refusal.NUMERIC_CAPACITY if case == "short" else None)
        assert owner.one.as_tuple().digits == (1,)


def _arithmetic_overflow(_case):
    width = 300_000
    assert 24 * 33120 * (18 * width) ** 2 > (1 << 63) - 1
    with _owner_case(True, value="x" * width) as (owner, values, _, _):
        values["limits"] = replace(LIMITS, max_string_width=width, max_total_text=width + 100_000)
        result, _ = _inspection(owner, values, ())
        assert result.status is Status.REFUSED and result.refusal is Refusal.ARITHMETIC_LIMIT


def _unexpected_exception(case):
    with _owner_case() as (owner, values, tokens, _):
        private_id = f"synthetic-private-{tokens[0].token_id}-s01"

        def failure(*_args, **_kwargs):
            try:
                raise ValueError(private_id)
            except ValueError as cause:
                kind = OverflowError if case == "arithmetic" else RuntimeError
                raise kind(f"unexpected failure at {private_id}") from cause

        helper, timeline = {
            "passive_source": ("_original_inputs", ()),
            "arithmetic": ("_numeric_checks", ("anchors", "capacity")),
        }[case]
        with patch.object(preflight_module, helper, side_effect=failure):
            result, _ = _inspection(owner, values, timeline)
        assert result == PurchaseDatePreflightResultV1(Status.REFUSED, Refusal.INTERNAL_ERROR)
        assert private_id not in repr(result)
        assert "unexpected failure" not in str(result)


def _closed_refusal(case):
    with _owner_case() as (owner, values, _, _):
        if case == "missing_original_slot":
            values["adapter_result"] = object.__new__(adapter.ProposedAdapterResultV1)
            result, _ = _inspection(owner, values, ())
            expected = Refusal.INPUT_SHAPE
        else:
            # Inject the existing closed CP01 refusal after the genuine AV01.
            result, _ = _inspection(
                owner, values,
                capacity_failure=OwnedNumericErrorV1(OwnedNumericErrorCodeV1.SCOPE_INVALID),
            )
            expected = Refusal.OWNER_REFUSED
        assert result == PurchaseDatePreflightResultV1(Status.REFUSED, expected)
        assert owner.one.as_tuple().digits == (1,)


def _control_exception(case):
    exception = {
        "keyboard": KeyboardInterrupt, "exit": SystemExit, "async_cancel": AsyncCancelledError,
        "future_cancel": FutureCancelledError, "memory": MemoryError,
    }[case]()
    with _owner_case() as (owner, values, _, _):
        with patch.object(preflight_module, "_numeric_checks", side_effect=exception):
            with pytest.raises(type(exception)) as caught:
                _inspection(owner, values)
        assert caught.value is exception
        assert owner.one.as_tuple().digits == (1,)


def _diagnostic_only(_case):
    with _owner_case() as (owner, values, _, _):
        result, _ = _inspection(owner, values)
        assert result.status is Status.SUPPORTED_CHECKS_PASSED
        assert {field.name for field in fields(result)} == {
            "status", "refusal", "census", "ready_path", "capacity_checks",
            "registry_publication_work", "covered_local_lookups", "registry_lookup_work",
            "anchor_inspection_work", "source_anchors_verified", "replay_ledger_totals",
            "scope_limitations", "record_version",
        }
        record_types = (
            PurchaseDatePreflightResultV1, preflight_module.SourceCensusV1,
            preflight_module.ReadyPathDemandV1, preflight_module.LogicalCapacityCheckV1,
        )

        def check_members(value):
            if type(value) in record_types:
                for field in fields(value):
                    check_members(getattr(value, field.name))
            elif type(value) is tuple:
                for element in value:
                    check_members(element)
            else:
                assert type(value) in (int, bool, str, type(None), Status, Refusal, Coverage)

        check_members(result)
        with pytest.raises(FrozenInstanceError):
            result.capacity_checks[0].remaining = 0


@pytest.mark.parametrize(("group", "case"), [
    *(("passed", case) for case in ("c0", "altered", "overflow", "collapse", "missing", "signed_zero")),
    *(("early_refusal", case) for case in (
        "wrong_target", "grammar", "profile", "resource", "rule_population", "detached_source", "detached_target",
        "unicode", "unicode_id", "bad_span", "profile_type", "occurrences", "arity", "depth",
        "text", "polygon", "arithmetic", "census_work",
    )),
    *(("owner_refusal", case) for case in (
        "anchor_work", "detached", "reordered", "scalar_changed", "status_changed", "legacy",
    )),
    *(("capacity", case) for case in ("short", "exact", "over")),
    ("arithmetic_overflow", "signed_64_bit"),
    *(("unexpected_exception", case) for case in ("passive_source", "arithmetic")),
    *(("closed_refusal", case) for case in ("missing_original_slot", "cp01")),
    *(("control_exception", case) for case in (
        "keyboard", "exit", "async_cancel", "future_cancel", "memory",
    )),
    ("diagnostic_only", "supported"),
])
def test_wg03_mvp_in_fresh_process(group, case):
    script = (
        "import pathlib, runpy, sys\n"
        "path, group, case = sys.argv[1:]\n"
        "sys.path.insert(0, str(pathlib.Path(path).resolve().parent))\n"
        "runpy.run_path(path)['_' + group](case)\n"
    )
    run = subprocess.run(
        [sys.executable, "-B", "-c", script, __file__, group, case],
        capture_output=True, text=True, timeout=40,
    )
    assert run.returncode == 0, run.stdout + run.stderr
