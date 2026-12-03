"""Synthetic differential checks and independent LM01 budget oracles."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from copy import copy
from unittest.mock import patch

import pytest

from pipeline.proposed import candidate_limiting as limiting
from pipeline.proposed import candidate_ranking as ranking
from pipeline.proposed import limiting_replay_meter_v1 as meter
from pipeline.proposed import ranking_replay_meter_v1 as r01
from pipeline.proposed.contracts import CandidateSourceKind
import test_proposed_candidate_limiting as fixtures
import test_proposed_ranking_replay_meter_v1 as rank_tests


Code = meter.LimitingReplayCodeV1
GENERIC = CandidateSourceKind.GENERIC_NORMALIZATION
WITHIN = limiting.CandidateLimitDecisionStatusV0.WITHIN_CAPACITY
OVERFLOW = limiting.CandidateLimitDecisionStatusV0.LIMIT_OVERFLOW
SPLIT = limiting.BoundaryTieStatusV0.TIE_GROUP_SPLIT
READY = limiting.CandidateRetainedSetReadinessV0.STRUCTURALLY_READY
BLOCKED = limiting.CandidateRetainedSetReadinessV0.BLOCKED_BY_SELECTED_PROVENANCE
UNAVAILABLE = limiting.CandidateRetainedSetReadinessV0.RANKING_UNAVAILABLE


def profile(**overrides):
    limits = dict(
        max_candidate_limit_bits=32, max_int_bits=64, max_text_codepoints=4096,
        max_depth=32, max_tuple_arity=128, max_population=128,
        max_candidate_occurrences=2048, max_upstream_replays=64,
        max_scan_items=100_000, max_position_slots=10_000, max_tie_id_slots=5_000,
        max_uniqueness_pairs=10_000, max_occurrences=1_000_000,
        max_comparison_work=20_000_000, max_records=4096, max_temporary_slots=20_000_000,
        max_work_units=100_000_000,
    )
    return meter.LimitingReplayProfileV1(**(limits | overrides))


def scope(**overrides):
    return meter.LimitingReplayScopeV1(profile=profile(**overrides))


def expect(code, limit=None):
    return pytest.raises(meter.LimitingReplayErrorV1,
                         check=lambda exc: exc.code is code and exc.limit == limit)


def fixture():
    case = fixtures.ProposedCandidateLimitingTests()
    case.setUp()
    return case


def parent(case, kind):
    if kind == "blocked":
        return case.ranking_blocked()
    if kind == "selected-blocked":
        return case.mixed_materialized_and_blocked(blocked_first=True)
    values = {
        "empty": (), "one": ("pantry shop",), "two": ("pantry mars", "shop"),
        "three": ("pantry mars", "pantry shop", "shop"),
        "tie": ("pantry mars", "pantry mark"),
    }
    return case.ranking(tuple((f"synthetic-{i}", GENERIC, value)
                              for i, value in enumerate(values[kind])))


@contextmanager
def selected(kind="two", limit=2, **overrides):
    case = fixture()
    upstream = parent(case, kind)
    with rank_tests.selected() as ledgers:
        ranked = rank_in_owner(upstream)
        configuration = case.configuration(ranked, limit)
        with scope(**overrides) as lm:
            yield ranked, configuration, lm, ledgers


def rank_in_owner(upstream):
    return ranking.compute_preliminary_candidate_ranking(
        provenance_result=upstream.provenance_result,
        configuration=upstream.configuration,
    )


def apply(ranked, configuration):
    return limiting.apply_candidate_limit(ranking_result=ranked, configuration=configuration)


@pytest.mark.parametrize("kind,limit,statuses,readiness,split", [
    ("empty", 1, (), READY, False),
    ("one", 1, (OVERFLOW,), READY, False),
    ("one", 2, (WITHIN,), READY, False),
    ("two", 3, (WITHIN, WITHIN), READY, False),
    ("two", 2, (WITHIN, OVERFLOW), READY, False),
    ("three", 2, (WITHIN, OVERFLOW, OVERFLOW), READY, False),
    ("one", 1000, (WITHIN,), READY, False),
    ("tie", 1, (OVERFLOW, OVERFLOW), READY, False),
    ("tie", 3, (WITHIN, WITHIN), READY, False),
    ("tie", 2, (WITHIN, OVERFLOW), READY, True),
    ("blocked", 2, (), UNAVAILABLE, False),
    ("selected-blocked", 2, (WITHIN, OVERFLOW), BLOCKED, False),
])
def test_legacy_differential_and_independent_replay_ledgers(kind, limit, statuses, readiness, split):
    case = fixture()
    legacy = case.limit(parent(case, kind), limit)
    with selected(kind, limit) as (ranked, config, lm, (owner, ids, pv, rm)):
        n = len(ranked.ranked_candidates) + len(ranked.ranking_blocks)
        before = owner.division_calls, ids.usage(), pv.usage(), rm.usage()
        actual = apply(ranked, config)
        used = lm.usage()
        assert used["max_upstream_replays"] == 2
        assert used["max_candidate_occurrences"] == 3 * n
        assert used["max_position_slots"] == 4 * len(statuses)
        assert used["max_records"] == 3 + 2 * len(statuses)
        assert used["max_tie_id_slots"] == (16 if split else 0)
        assert owner.division_calls == before[0] + 8 * n
        assert rm.usage()["max_divisions"] == before[3]["max_divisions"] + 8 * n
        assert pv.usage()["max_groups"] == before[2]["max_groups"] + 2 * n
        assert ids.usage()["max_hash_calls"] > before[1]["max_hash_calls"]
        assert actual == legacy
        assert actual.ranking_result is ranked
        assert actual.original_candidate is ranked.original_candidate
        assert actual.equivalent_to_c0 is ranked.equivalent_to_c0
        assert tuple(decision.status for decision in actual.decisions) == statuses
        assert all(decision.ranked_candidate is source for decision, source in
                   zip(actual.decisions, ranked.ranked_candidates, strict=True))
        assert actual.retained_set_readiness is readiness
        assert actual.altered_capacity == limit - 1
        if readiness is UNAVAILABLE:
            assert actual.ranking_blocks is ranked.ranking_blocks
            assert actual.boundary_tie_audit.status is limiting.BoundaryTieStatusV0.RANKING_UNAVAILABLE
            assert actual.bounded_total_count is None
        else:
            assert actual.bounded_total_count == 1 + statuses.count(WITHIN)
        if split:
            first, second = ranked.ranked_candidates
            assert first.identity.candidate_id != second.identity.candidate_id
            assert first.preliminary_rank.tie_group_id == second.preliminary_rank.tie_group_id
            tie = actual.boundary_tie_audit
            assert tie.status is SPLIT
            assert tie.member_candidate_ids == (first.identity.candidate_id, second.identity.candidate_id)
            assert tie.within_capacity_candidate_ids == tie.member_candidate_ids[:1]
            assert tie.overflow_candidate_ids == tie.member_candidate_ids[1:]
        actual.__post_init__()
        assert lm.usage()["max_upstream_replays"] == 3
        assert owner.division_calls == before[0] + 12 * n


@pytest.mark.parametrize("limit", [3, 4, 5])
def test_two_rank_position_tuples_reserve_before_construction(limit):
    with selected(max_position_slots=limit) as (ranked, config, lm, _):
        with patch.object(limiting, "_position_tuples", wraps=limiting._position_tuples) as build:
            if limit < 4:
                with expect(Code.RESOURCE_LIMIT, "max_position_slots"):
                    limiting._derive_limit(ranked, config)
                build.assert_not_called()
                assert lm.usage()["max_position_slots"] == 0
            else:
                limiting._derive_limit(ranked, config)
                build.assert_called_once_with(ranked.ranked_candidates)
                assert lm.usage()["max_position_slots"] == 4


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_decision_records_reserved_before_construction(limit):
    with selected(max_records=limit) as (ranked, config, lm, _):
        with patch.object(limiting, "_build_decisions", wraps=limiting._build_decisions) as build:
            if limit == 1:
                with expect(Code.RESOURCE_LIMIT, "max_records"):
                    limiting._derive_limit(ranked, config)
                build.assert_not_called()
                assert lm.usage()["max_records"] == 0
            elif limit == 2:
                with expect(Code.RESOURCE_LIMIT, "max_records"):
                    limiting._derive_limit(ranked, config)
                build.assert_called_once()
                assert lm.usage()["max_records"] == 2
            else:
                limiting._derive_limit(ranked, config)
                assert lm.usage()["max_records"] == 3


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_per_parent_population_bound_precedes_ranking_dispatch(limit):
    with selected(max_population=limit) as (ranked, config, lm, _):
        calls = []
        validate = type(ranked).__post_init__

        def observe(actual):
            calls.append(actual)
            return validate(actual)

        with patch.object(type(ranked), "__post_init__", observe):
            if limit == 1:
                with expect(Code.RESOURCE_LIMIT, "max_population"):
                    limiting._derive_limit(ranked, config)
                assert not calls and lm.usage()["max_upstream_replays"] == 0
            else:
                limiting._derive_limit(ranked, config)
                assert len(calls) == 1 and calls[0] is ranked


@pytest.mark.parametrize("budget", [1, 2, 3])
def test_actual_dispatch_count_is_checked_before_each_rank_replay(budget):
    with selected("empty", max_upstream_replays=budget) as (ranked, config, lm, _):
        calls = []
        validate = type(ranked).__post_init__

        def observe(actual):
            calls.append(actual)
            return validate(actual)

        with patch.object(type(ranked), "__post_init__", observe):
            if budget == 1:
                with expect(Code.RESOURCE_LIMIT, "max_upstream_replays"):
                    apply(ranked, config)
            else:
                apply(ranked, config)
        assert len(calls) == lm.usage()["max_upstream_replays"] == min(budget, 2)
        assert all(call is ranked for call in calls)


@pytest.mark.parametrize("budget", [5, 6, 7])
def test_candidate_occurrences_include_the_stored_and_replayed_populations(budget):
    with selected(max_candidate_occurrences=budget) as (ranked, config, lm, _):
        if budget < 6:
            with expect(Code.RESOURCE_LIMIT, "max_candidate_occurrences"):
                apply(ranked, config)
            assert lm.usage()["max_upstream_replays"] == 1
            assert lm.usage()["max_candidate_occurrences"] == 4
        else:
            apply(ranked, config)
            assert lm.usage()["max_upstream_replays"] == 2
            assert lm.usage()["max_candidate_occurrences"] == 6


@pytest.mark.parametrize("budget", [1, 2, 3, 4])
def test_root_and_boundary_records_have_separate_reservations(budget):
    with selected("empty", max_records=budget) as (ranked, config, lm, _):
        kind = limiting.CandidateLimitResultV0
        post_init = kind.__post_init__
        built = []

        def observe(record):
            built.append(record)
            post_init(record)

        with patch.object(kind, "__post_init__", observe):
            if budget < 3:
                with expect(Code.RESOURCE_LIMIT, "max_records"):
                    apply(ranked, config)
            else:
                assert apply(ranked, config).bounded_total_count == 1
        assert len(built) == int(budget >= 2)
        assert lm.usage()["max_records"] == min(budget, 3)


@pytest.mark.parametrize("budget", [3, 4, 5, 9, 10, 11])
def test_split_tie_edge_and_population_preflight(budget):
    # Two edge reads, two ranked inputs and three passes over two tie members.
    with selected("tie", max_scan_items=budget) as (ranked, config, lm, _):
        with patch.object(limiting, "_split_tie_group", wraps=limiting._split_tie_group) as scan:
            with patch.object(limiting, "_partition_tie_group", wraps=limiting._partition_tie_group) as split:
                if budget < 10:
                    with expect(Code.RESOURCE_LIMIT, "max_scan_items"):
                        limiting._boundary_tie_audit(ranked.ranked_candidates, config)
                else:
                    tie = limiting._boundary_tie_audit(ranked.ranked_candidates, config)
                    assert tie.status is SPLIT
                    assert lm.usage()["max_scan_items"] == 10
        assert scan.call_count == int(budget >= 4)
        assert split.call_count == int(budget >= 10)


@pytest.mark.parametrize("budget", [5, 6, 7, 8, 9])
def test_split_tie_id_slots_precede_partition_and_join(budget):
    # Six slots before extracting members and partitions. Two before rejoining.
    with selected("tie", max_tie_id_slots=budget) as (ranked, config, lm, _):
        with patch.object(limiting, "_partition_tie_group", wraps=limiting._partition_tie_group) as split:
            with patch.object(limiting, "_joined_tie_partitions", wraps=limiting._joined_tie_partitions) as join:
                if budget < 8:
                    with expect(Code.RESOURCE_LIMIT, "max_tie_id_slots"):
                        limiting._boundary_tie_audit(ranked.ranked_candidates, config)
                else:
                    limiting._boundary_tie_audit(ranked.ranked_candidates, config)
                    assert lm.usage()["max_tie_id_slots"] == 8
        assert split.call_count == int(budget >= 6)
        assert join.call_count == int(budget >= 8)


@pytest.mark.parametrize("budget", [2, 3, 4])
def test_tie_and_candidate_uniqueness_pair_bound(budget):
    with selected("empty", max_uniqueness_pairs=budget) as (_, _, lm, _):
        with patch.object(meter, "_has_duplicate_ids_linear", wraps=meter._has_duplicate_ids_linear) as find:
            if budget == 2:
                with expect(Code.RESOURCE_LIMIT, "max_uniqueness_pairs"):
                    meter.has_duplicate_ids(("a", "b", "c"))
                find.assert_not_called()
            else:
                assert meter.has_duplicate_ids(("a", "b", "a"))
                assert lm.usage()["max_uniqueness_pairs"] == 3
                find.assert_called_once()


@pytest.mark.parametrize("key,exact", [
    ("max_comparison_work", 14), ("max_work_units", 28),
    ("max_temporary_slots", 6), ("max_occurrences", 6),
])
@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_both_operand_oracle(key, exact, delta):
    # Per operand: a tuple, a 3-codepoint string and a one-bit integer.
    # Comparison weights are 1 + 4 + 2. Admission costs 3 + 2 + 2 work.
    left = ("abc", 1)
    right = tuple(["abc", 1])
    assert right is not left
    with selected("empty", **{key: exact + delta}) as (_, _, lm, _):
        if delta < 0:
            with expect(Code.RESOURCE_LIMIT, key):
                meter.not_equal(left, right)
            assert lm.usage()["max_comparison_work"] == 0
        else:
            assert not meter.not_equal(left, right)
            assert lm.usage()[key] == exact


@pytest.mark.parametrize("key,exact,value", [
    ("max_text_codepoints", 3, "abc"),
    ("max_int_bits", 2, 2),
    ("max_depth", 2, ((1,),)),
    ("max_tuple_arity", 2, (1, 2)),
])
@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_structural_caps_refuse_before_comparison(key, exact, value, delta):
    with selected("empty", max_candidate_limit_bits=1, **{key: exact + delta}) as (_, _, lm, _):
        if delta < 0:
            with expect(Code.RESOURCE_LIMIT, key):
                meter.equal(value, value)
            assert lm.usage()["max_comparison_work"] == 0
        else:
            assert meter.equal(value, value)
            assert lm.usage()["max_comparison_work"] > 0


def test_active_path_cycle_in_real_audit_is_refused():
    audit = limiting.BoundaryTieAuditV0(limiting.BoundaryTieStatusV0.NO_SPLIT, 1, 0)
    object.__setattr__(audit, "member_candidate_ids", (audit,))
    with selected("empty"):
        with expect(Code.ACTIVE_PATH_CYCLE):
            meter.equal(audit, copy(audit))


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_distinct_boundary_audit_pair_refuses_before_genuine_equality(delta):
    # Boundary audit shape: record, 9 fields, empty tuples, enum widths,
    # 1-bit limit, 0-bit capacity, and the two fixed version labels.
    left = limiting.BoundaryTieAuditV0(limiting.BoundaryTieStatusV0.NO_SPLIT, 1, 0)
    right = copy(left)
    weight = 1 + 9 + 8 + 1 + len("strict-ranked-boundary-v0") + len("candidate-limiting-record-v0")
    with selected("empty", max_comparison_work=2 * weight + delta) as (_, _, _, _):
        original = type(left).__eq__
        calls = []

        def compare(first, second):
            calls.append((first, second))
            return original(first, second)

        with patch.object(type(left), "__eq__", compare):
            if delta < 0:
                with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                    meter.equal(left, right)
                assert not calls
            else:
                assert meter.equal(left, right)
                assert len(calls) == 1 and calls[0][0] is left and calls[0][1] is right


@pytest.mark.parametrize("bad", [True, 1.0, "1", 0, -1, 1 << 64])
def test_invalid_limits_do_not_dispatch_theta_or_ranking(bad):
    with selected("empty") as (ranked, config, lm, _):
        object.__setattr__(config, "candidate_limit", bad)
        with patch.object(type(config.theta_a_ref), "__post_init__") as theta_validate:
            with patch.object(type(ranked), "__post_init__") as rank_validate:
                error = (expect(Code.INVALID_SHAPE) if type(bad) is not int else
                         expect(Code.RESOURCE_LIMIT, "max_candidate_limit_bits") if bad > 0 else
                         pytest.raises(limiting.CandidateLimitingIntegrityError))
                with error:
                    apply(ranked, config)
        rank_validate.assert_not_called()
        theta_validate.assert_not_called()
        assert lm.state == "FAILED"


@pytest.mark.parametrize("bits", [2, 3, 4])
def test_limit_width_before_shared_theta_validator(bits):
    with selected("empty", limit=4, max_candidate_limit_bits=bits) as (ranked, config, lm, _):
        calls = []
        theta = config.theta_a_ref
        validate = type(theta).__post_init__

        def observe(ref):
            calls.append(ref)
            return validate(ref)

        with patch.object(type(theta), "__post_init__", observe):
            if bits < 3:
                with expect(Code.RESOURCE_LIMIT, "max_candidate_limit_bits"):
                    limiting._derive_limit(ranked, config)
                assert not calls and lm.usage()["max_upstream_replays"] == 0
            else:
                limiting._derive_limit(ranked, config)
                assert calls == [theta]


@pytest.mark.parametrize("defect", ["rank-position", "missing-ranked", "stale-theta", "theta-unready"])
def test_bad_ranking_or_theta_does_not_allocate_position_tuples(defect):
    with selected() as (ranked, config, lm, _):
        if defect == "rank-position":
            original = ranked.ranked_candidates[0]
            replacement = copy(original.preliminary_rank)
            object.__setattr__(replacement, "rank_position", 3)
            object.__setattr__(original, "preliminary_rank", replacement)
        elif defect == "missing-ranked":
            object.__setattr__(ranked, "ranked_candidates", ranked.ranked_candidates[:1])
        else:
            ref = copy(config.theta_a_ref)
            field = "configuration_id" if defect == "stale-theta" else "content_hash"
            object.__setattr__(ref, field, "other-synthetic" if defect == "stale-theta" else None)
            object.__setattr__(config, "theta_a_ref", ref)
        with patch.object(limiting, "_position_tuples") as build:
            with pytest.raises(limiting.CandidateLimitingIntegrityError):
                apply(ranked, config)
        build.assert_not_called()
        assert lm.usage()["max_upstream_replays"] == (0 if defect == "theta-unready" else 1)


@pytest.mark.parametrize("defect", ["duplicate", "status", "overflow", "tie", "c0", "equivalence", "missing"])
def test_stored_result_corruption_is_not_accepted(defect):
    with selected("tie") as (ranked, config, lm, _):
        result = apply(ranked, config)
        before = lm.usage()["max_upstream_replays"]
        first, last = result.decisions
        if defect == "duplicate":
            object.__setattr__(result, "decisions", (first, first))
        elif defect in ("status", "overflow"):
            changed = copy(last)
            field = "status" if defect == "status" else "overflow_reason"
            object.__setattr__(changed, field, WITHIN if defect == "status" else "LATE_SYNTHETIC_MISMATCH")
            object.__setattr__(result, "decisions", (first, changed))
        elif defect == "tie":
            changed = copy(result.boundary_tie_audit)
            object.__setattr__(changed, "member_candidate_ids", tuple(reversed(changed.member_candidate_ids)))
            object.__setattr__(result, "boundary_tie_audit", changed)
        elif defect == "c0":
            object.__setattr__(result, "original_candidate", copy(ranked.original_candidate))
        elif defect == "equivalence":
            object.__setattr__(result, "equivalent_to_c0", object())
        else:
            object.__setattr__(result, "decisions", (first,))
        with pytest.raises(limiting.CandidateLimitingIntegrityError):
            result.__post_init__()
        assert lm.usage()["max_upstream_replays"] == before + int(defect not in ("c0", "equivalence"))
        assert lm.state == "FAILED"


def test_capacity_count_invariant_retains_existing_failure():
    with selected() as (ranked, config, _, _):
        build = limiting._build_decisions

        def wrong_count(items, capacity):
            return build(items, len(items))

        with patch.object(limiting, "_build_decisions", wrong_count):
            with pytest.raises(limiting.CandidateLimitingIntegrityError, match="count invariants"):
                apply(ranked, config)


def test_exact_source_references_required_after_value_equality():
    with selected() as (ranked, config, lm, _):
        result = apply(ranked, config)
        detached = copy(result.decisions[0].ranked_candidate)
        forged = copy(result.decisions[0])
        object.__setattr__(forged, "ranked_candidate", detached)
        object.__setattr__(result, "decisions", (forged, result.decisions[1]))
        with pytest.raises(limiting.CandidateLimitingIntegrityError, match="exact upstream ranked record"):
            result.__post_init__()
        assert lm.usage()["max_upstream_replays"] == 3


def test_value_equal_detached_parent_and_stored_decisions_replayed():
    with selected("tie") as (ranked, config, lm, (_, ids, pv, rm)):
        result = apply(ranked, config)
        detached = copy(ranked)
        object.__setattr__(result, "ranking_result", detached)
        object.__setattr__(result, "decisions", tuple(copy(item) for item in result.decisions))
        object.__setattr__(result, "boundary_tie_audit", copy(result.boundary_tie_audit))
        before = ids.usage(), pv.usage(), rm.usage()
        seen = []
        validate = type(ranked).__post_init__

        def observe(actual):
            seen.append(actual)
            return validate(actual)

        with patch.object(type(ranked), "__post_init__", observe):
            result.__post_init__()
        assert len(seen) == 1 and seen[0] is detached
        assert ids.usage()["max_hash_calls"] > before[0]["max_hash_calls"]
        assert pv.usage()["max_groups"] == before[1]["max_groups"] + 2
        assert rm.usage()["max_divisions"] == before[2]["max_divisions"] + 8
        assert lm.usage()["max_upstream_replays"] == 3


def test_upstream_meter_refusal_fails_closed_without_limiting_output():
    case = fixture()
    upstream = parent(case, "one")
    with rank_tests.selected(max_divisions=8) as (_, _, _, rm):
        ranked = rank_in_owner(upstream)
        assert rm.usage()["max_divisions"] == 8
        cfg = case.configuration(ranked)
        with scope() as lm:
            with patch.object(limiting, "_position_tuples") as positions:
                with pytest.raises(r01.RankingReplayErrorV1,
                                   check=lambda exc: exc.limit == "max_divisions"):
                    apply(ranked, cfg)
                positions.assert_not_called()
            assert lm.state == "FAILED"
            assert rm.state == "FAILED"
            with expect(Code.SCOPE_CLOSED):
                apply(ranked, cfg)


def test_scope_dependency_thread_task_and_reentry():
    orphan = scope()
    with expect(Code.RANKING_SCOPE_REQUIRED):
        with orphan:
            pytest.fail("missing R01 scope")
    with expect(Code.INVALID_SCOPE):
        with orphan:
            pytest.fail("failed scope reentered")

    async def exercise():
        with selected("empty") as (ranked, config, lm, _):
            def foreign():
                with expect(Code.FOREIGN_SCOPE):
                    apply(ranked, config)
                with expect(Code.FOREIGN_SCOPE):
                    lm.usage()

            async def child_task():
                foreign()

            await asyncio.create_task(child_task())
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(copy_context().run, foreign).result()
            with expect(Code.INVALID_SCOPE):
                with scope():
                    pytest.fail("nested LM01 scope")
            snapshot = lm.usage()
            snapshot["max_upstream_replays"] = -1
            assert lm.usage()["max_upstream_replays"] == 0
            apply(ranked, config)
        with expect(Code.INVALID_SCOPE):
            with lm:
                pytest.fail("completed scope reentered")

    asyncio.run(exercise())


@pytest.mark.parametrize("field,value", [
    ("max_records", True), ("max_population", 0), ("max_depth", 33),
    ("max_candidate_limit_bits", 65), ("max_work_units", 2**31),
])
def test_profile_rejects_nonexact_or_out_of_range_limits(field, value):
    with expect(Code.INVALID_PROFILE):
        scope(**{field: value})


def test_real_downstream_feature_replay_uses_all_five_live_ledgers():
    from pipeline.proposed.provenance_replay_meter_v1 import ProvenanceReplayScopeV1

    numeric = rank_tests.numeric
    original = numeric.census

    def observe(root, owner):
        with rank_tests.identity.Scope(profile=rank_tests.identity.profile()) as ids:
            with ProvenanceReplayScopeV1(profile=rank_tests.provenance_profile()) as pv:
                with r01.RankingReplayScopeV1(profile=rank_tests.profile()) as rm, scope() as lm:
                    divisions = owner.division_calls
                    root.__post_init__()
                    assert owner.division_calls > divisions
                    assert ids.usage()["max_hash_calls"] > 0
                    assert pv.usage()["max_groups"] > 0
                    assert rm.usage()["max_divisions"] > 0
                    assert lm.usage()["max_upstream_replays"] > 0
                    assert lm.usage()["max_comparison_work"] > 0
        return original(root, owner)

    with patch.object(numeric, "census", observe):
        numeric.build_graph(selected=True)
