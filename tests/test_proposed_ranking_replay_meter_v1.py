"""Synthetic differential checks and independent R01 reservation oracles."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from copy import copy
from dataclasses import replace
from decimal import Decimal
from functools import cmp_to_key
from hashlib import sha256
from itertools import permutations
from unittest.mock import patch

import pytest

from pipeline.proposed import candidate_ranking as ranking
from pipeline.proposed import provenance_replay_meter_v1 as provenance
from pipeline.proposed import ranking_replay_meter_v1 as replay
from pipeline.proposed.contracts import CandidateSourceKind
import test_proposed_candidate_ranking as fixtures
import test_proposed_identity_replay_meter_v1 as identity
import test_proposed_owned_numeric_producer_v1 as numeric
from test_proposed_provenance_replay_meter_v1 import profile as provenance_profile


GENERIC = CandidateSourceKind.GENERIC_NORMALIZATION
SOURCE = CandidateSourceKind.SOURCE_TOKEN_OR_NEIGHBOUR
Code = replay.RankingReplayCodeV1


def profile(**overrides):
    limits = dict(
        max_depth=32, max_tuple_arity=128, max_text_codepoints=4096,
        max_distance_codepoints=64, max_int_bits=64, max_product_bits=128,
        max_decimal_digits=64, max_decimal_exponent=340, max_dp_live_slots=130,
        max_preimage_bytes=16384, max_occurrences=1_000_000, max_candidates=1024,
        max_tokens=1024, max_spans=1024, max_slice_codepoints=100_000,
        max_dp_cells=1_000_000, max_dp_row_slots=2_000_000, max_displacement_pairs=10_000,
        max_ratio_comparisons=100_000, max_sort_comparisons=100_000, max_divisions=256,
        max_canonical_bytes=1_000_000, max_hash_calls=4096, max_comparison_work=20_000_000,
        max_records=4096, max_temporary_slots=20_000_000, max_work_units=100_000_000,
    )
    return replay.RankingReplayProfileV1(**(limits | overrides))


@contextmanager
def selected(**overrides):
    owner = numeric.Scope(profile=numeric.profile(), ocr_sources=(), extractor_sources=())
    with owner, identity.Scope(profile=identity.profile()) as ids:
        with provenance.ProvenanceReplayScopeV1(profile=provenance_profile()) as pv:
            with replay.RankingReplayScopeV1(profile=profile(**overrides)) as meter:
                yield owner, ids, pv, meter


def expect(code, limit=None):
    return pytest.raises(replay.RankingReplayErrorV1,
                         check=lambda exc: exc.code is code and exc.limit == limit)


def fixture():
    case = fixtures.ProposedCandidateRankingTests()
    case.setUp()
    return case


def build(case, kind):
    if kind == "empty":
        return case.provenance()
    if kind == "one":
        return case.provenance((("a", GENERIC, "pantry shop"),))
    if kind in ("different", "tie"):
        second = "pantry mark" if kind == "tie" else "opposite"
        return case.provenance((("a", GENERIC, "pantry mars"), ("b", GENERIC, second)))

    def seeds(_adapter, method):
        first = case.fixture.seed(
            method, suffix="first", source_kind=SOURCE, proposed_value="pantry shop",
            spans=(),
        )
        second = case.fixture.seed(
            method, suffix="second", source_kind=GENERIC, proposed_value="pantry market",
        )
        return first, second

    if kind == "blocked":
        return case.provenance_from_builder(seeds)
    return case.provenance((("a", SOURCE, "pantry shop"),))


@pytest.mark.parametrize("kind,count,ties", [
    ("empty", 0, 0), ("one", 1, 0), ("different", 2, 0), ("tie", 2, 2),
    ("blocked", 2, 0), ("source", 1, 0),
])
def test_binary_compatible_projection_and_repeated_replay(kind, count, ties):
    case = fixture()
    parent = build(case, kind)
    legacy = case.rank(parent)
    with selected() as (owner, ids, pv, meter):
        result = case.rank(parent)
        first = meter.usage()
        assert owner.division_calls == first["max_divisions"] == 8 * count
        assert first["max_hash_calls"] == 4 * ties
        assert first["max_sort_comparisons"] == count * (count - 1)
        assert ids.usage()["max_hash_calls"] > 0
        assert pv.usage()["max_groups"] == 2 * count
        before = ids.usage(), pv.usage()
        result.__post_init__()
        later = meter.usage()
        assert later["max_dp_cells"] * 2 == 3 * first["max_dp_cells"]
        assert later["max_divisions"] == 12 * count
        assert ids.usage()["max_hash_calls"] > before[0]["max_hash_calls"]
        assert pv.usage()["max_groups"] == before[1]["max_groups"] + count
    assert result == legacy
    assert result.original_candidate is parent.original_candidate
    assert result.equivalent_to_c0 is parent.equivalent_to_c0
    for item, baseline in zip(
        result.ranked_candidates + result.ranking_blocks,
        legacy.ranked_candidates + legacy.ranking_blocks,
        strict=True,
    ):
        assert item.source_record is baseline.source_record
        assert item.similarity.decimal_value.as_tuple() == baseline.similarity.decimal_value.as_tuple()
    if ties:
        a, b = result.ranked_candidates
        assert a.identity.candidate_id != b.identity.candidate_id
        assert a.tie_identity_payload_json == b.tie_identity_payload_json
        assert a.preliminary_rank.tie_group_id == b.preliminary_rank.tie_group_id
    if kind == "blocked":
        assert not result.ranked_candidates
        assert {item.reason_code for item in result.ranking_blocks} == set(ranking.CandidateRankingBlockReasonV0)


@pytest.mark.parametrize("left,right,distance", [
    ("", "", 0), ("", "x", 1), ("x", "", 1), ("x", "x", 0), ("x", "y", 1),
    ("abcde", "abcdx", 1), ("é😀", "😀é", 2), ("a" * 63 + "x", "a" * 63 + "y", 1),
])
def test_distance_values_and_shortcuts(left, right, distance):
    with selected() as (_, _, _, meter):
        with patch.object(ranking, "_levenshtein_rows", wraps=ranking._levenshtein_rows) as rows:
            assert ranking._levenshtein_distance(left, right) == distance
        assert rows.call_count == int(bool(left and right) and left != right)
        assert meter.usage()["max_dp_cells"] == len(left) * len(right)


@pytest.mark.parametrize("limit,amount", [
    ("max_distance_codepoints", 2), ("max_dp_live_slots", 6), ("max_dp_cells", 4),
    ("max_dp_row_slots", 9), ("max_temporary_slots", 47), ("max_work_units", 127),
    ("max_comparison_work", 54),
])
@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_dp_independent_oracle_refuses_before_row_construction(limit, amount, delta):
    # 2 x 2 cells, three rows of length three, two live rows. Per-cell
    # comparison weight is 12, arithmetic/row-write weight is 16.
    # Scratch contributes 8 fixed slots, 7 per cell and 2 outer iterations.
    with selected(**{limit: amount + delta}) as (_, _, _, meter):
        target = ranking._levenshtein_rows
        with patch.object(ranking, "_levenshtein_rows", wraps=target) as rows:
            if delta < 0:
                with expect(Code.RESOURCE_LIMIT, limit):
                    ranking._levenshtein_distance("ab", "ac")
                rows.assert_not_called()
                assert meter.usage()["max_dp_cells"] == 0
                with expect(Code.SCOPE_CLOSED):
                    ranking._levenshtein_distance("x", "x")
            else:
                assert ranking._levenshtein_distance("ab", "ac") == 1
                rows.assert_called_once()
                use = meter.usage()
                assert (use["max_dp_cells"], use["max_dp_row_slots"], use["max_work_units"]) == (4, 9, 127)


@pytest.mark.parametrize("left,right,expected", [
    ("ab", "ab", (0, 2, 1, 1)), ("ab", "xy", (2, 2, 0, 1)),
    ("abab", "axax", (2, 4, 1, 2)), ("abc", "ax", (2, 3, 1, 3)),
])
def test_exact_reduction(left, right, expected):
    with selected():
        assert ranking._reduced_similarity(left, right) == expected


def test_complete_reconstruction_consumes_the_same_cumulative_dp_budget():
    case = fixture()
    parent = build(case, "one")
    similarity = case.rank(parent).ranked_candidates[0].similarity
    initial_cells = 8 * len(similarity.c0_text) * len(similarity.candidate_text)
    with selected(max_dp_cells=initial_cells) as (_, _, _, meter):
        result = case.rank(parent)
        assert meter.usage()["max_dp_cells"] == initial_cells
        with patch.object(ranking, "_levenshtein_rows") as rows:
            with expect(Code.RESOURCE_LIMIT, "max_dp_cells"):
                result.__post_init__()
            rows.assert_not_called()
        assert meter.state == "FAILED"


def test_ratio_dispatch_cp01_oracle_and_refusal():
    with selected(max_divisions=1) as (owner, _, _, meter):
        before = owner.inspect_capacity_v1()
        result = ranking._decimal_from_fraction(1, 12)
        after = owner.inspect_capacity_v1()
        expected = Decimal("0.08333333333333333333333333333333333")
        assert result.as_tuple() == expected.as_tuple()
        assert after.divisions.used - before.divisions.used == 1
        assert after.owner_registry.used - before.owner_registry.used == 3
        assert after.recipe_constructions.used - before.recipe_constructions.used == 2
        assert after.recipe_work.used - before.recipe_work.used == 5
        assert after.owner_work.used - before.owner_work.used == 78**2 + 5
        with patch.object(type(owner), "divide_ratio") as divide:
            with expect(Code.RESOURCE_LIMIT, "max_divisions"):
                ranking._decimal_from_fraction(1, 12)
            divide.assert_not_called()
        assert meter.usage()["max_divisions"] == 1


@pytest.mark.parametrize("bound", [3, 4, 5])
def test_cross_product_bound_precedes_multiplication(bound):
    with selected(max_product_bits=bound) as (_, _, _, meter):
        with patch.object(ranking, "_compare_ratio_products", wraps=ranking._compare_ratio_products) as prods:
            if bound < 4:
                with expect(Code.RESOURCE_LIMIT, "max_product_bits"):
                    ranking._compare_exact_ratios(1, 2, 2, 3)
                prods.assert_not_called()
            else:
                assert ranking._compare_exact_ratios(1, 2, 2, 3) == -1
                prods.assert_called_once()
                assert meter.usage()["max_comparison_work"] == 18


def test_same_rounded_decimal_does_not_change_exact_order():
    scale = 10**18
    left, right = (scale - 1, scale), (scale - 2, scale - 1)
    assert ranking._decimal_from_fraction(*left) == ranking._decimal_from_fraction(*right)
    with selected():
        assert ranking._compare_rank_components(
            (2, *left, 0, "same", "z"), (2, *right, 0, "same", "a")
        ) == -1


@pytest.mark.parametrize("count,limit", [(0, 1), (1, 1), (5, 9), (5, 10), (5, 11)])
def test_selected_sort_bound_and_stability(count, limit):
    # Equal-key objects are distinct. Descending runs reach worst-case moves.
    values = [(3, "a"), (2, "b"), (2, "c"), (1, "d"), (0, "e")][:count]

    def compare(a, b):
        return (a[0] > b[0]) - (a[0] < b[0])

    with selected(max_sort_comparisons=limit) as (_, _, _, meter):
        with patch.object(replay, "_insertion_sort", wraps=replay._insertion_sort) as sort:
            reserved = count * (count - 1) // 2
            if limit < reserved:
                with expect(Code.RESOURCE_LIMIT, "max_sort_comparisons"):
                    replay.sort_selected(values, compare)
                sort.assert_not_called()
            else:
                assert replay.sort_selected(values, compare) == sorted(values, key=cmp_to_key(compare))
                assert meter.usage()["max_sort_comparisons"] == reserved


def test_all_permutations_of_real_comparator_priorities_and_tiebreakers():
    keys = (
        (1, 0, 1, 0, "a", "r"),
        (2, 4, 5, 1, "b", "q"),
        (2, 4, 5, 1, "b", "p"),
        (2, 4, 5, 0, "c", "s"),
        (2, 3, 4, 0, "a", "t"),
    )
    compare = ranking._compare_rank_components
    expected = [keys[i] for i in (0, 3, 2, 1, 4)]
    with selected():
        for order in permutations(keys):
            assert replay.sort_selected(order, compare) == expected


TIE_PAYLOAD = ("é", "x\n", "😀", '"', "\\", "\x01", "end", 1, 2, 3, 10)
TIE_BYTES = '["é","x\\n","😀","\\"","\\\\","\\u0001","end",1,2,3,10]'.encode("utf-8")


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_canonical_tie_oracle_and_preencode_refusal(delta):
    with selected(max_preimage_bytes=len(TIE_BYTES) + delta) as (_, _, _, meter):
        with patch.object(ranking.json, "dumps", wraps=ranking.json.dumps) as encode:
            with patch.object(ranking, "_sha256_hex", wraps=ranking._sha256_hex) as hash_call:
                if delta < 0:
                    with expect(Code.RESOURCE_LIMIT, "max_preimage_bytes"):
                        ranking._tie_identifier(TIE_PAYLOAD)
                    encode.assert_not_called()
                    hash_call.assert_not_called()
                else:
                    key, raw = ranking._tie_identifier(TIE_PAYLOAD)
                    assert raw.encode() == TIE_BYTES
                    assert key == ranking.TIE_GROUP_ID_PREFIX + sha256(TIE_BYTES).hexdigest()
                    assert meter.usage()["max_canonical_bytes"] == len(TIE_BYTES)
                    hash_call.assert_called_once_with(TIE_BYTES)


def test_hash_limit_precedes_second_digest():
    with selected(max_hash_calls=1) as (_, _, _, meter):
        ranking._tie_identifier(TIE_PAYLOAD)
        with patch.object(ranking, "_sha256_hex") as hash_call:
            with expect(Code.RESOURCE_LIMIT, "max_hash_calls"):
                ranking._tie_identifier(TIE_PAYLOAD)
        hash_call.assert_not_called()
        assert meter.usage()["max_hash_calls"] == 1


@pytest.mark.parametrize("limit", [3, 4, 5])
def test_minimum_displacement_oracle(limit):
    with selected(max_displacement_pairs=limit) as (_, _, _, meter):
        if limit < 4:
            with expect(Code.RESOURCE_LIMIT, "max_displacement_pairs"):
                replay.minimum_displacement((0, 10), (3, 8))
        else:
            assert replay.minimum_displacement((0, 10), (3, 8)) == 2
            assert meter.usage()["max_displacement_pairs"] == 4


@pytest.mark.parametrize("limit", [2, 3, 4])
def test_actual_span_slice_bound(limit):
    parent = build(fixture(), "source")
    record = parent.materialized_candidates[0]
    with selected(max_slice_codepoints=limit) as (_, _, _, meter):
        tokens, positions = ranking._receipt_context(parent)
        with patch.object(replay, "_slice_text", wraps=replay._slice_text) as sliced:
            if limit < 3:
                with expect(Code.RESOURCE_LIMIT, "max_slice_codepoints"):
                    ranking._derive_displacement(record, 1, tokens, positions)
                sliced.assert_not_called()
            else:
                derived = ranking._derive_displacement(record, 1, tokens, positions)
                assert derived.supporting_token_ids == derived.c0_token_ids == ("store",)
                assert derived.displacement == 0
                sliced.assert_called_once()
                assert meter.usage()["max_slice_codepoints"] == 3
                assert meter.usage()["max_displacement_pairs"] == 2


@pytest.mark.parametrize("defect", ["offset", "oversized", "missing", "wrong-receipt"])
def test_bad_spans_reject_before_slicing_and_keep_identifiers_private(defect):
    parent = build(fixture(), "source")
    record = copy(parent.materialized_candidates[0])
    audit = copy(record.source_audit)
    original = copy(audit.contributions[0])
    span = copy(original.source_spans[0])
    if defect == "offset":
        object.__setattr__(span, "start", span.end)
    elif defect == "oversized":
        object.__setattr__(span, "end", 1 << 64)
    elif defect == "missing":
        object.__setattr__(span, "token_id", "private-synthetic-key")
    object.__setattr__(original, "source_spans", (span,))
    object.__setattr__(audit, "contributions", (original,))
    object.__setattr__(record, "source_audit", audit)
    with selected() as (_, _, _, meter):
        tokens, positions = ranking._receipt_context(parent)
        if defect == "wrong-receipt":
            token = copy(tokens["store"])
            object.__setattr__(token, "receipt_id", "private-synthetic-key")
            tokens["store"] = token
        with patch.object(replay, "_slice_text") as sliced:
            error = (expect(Code.RESOURCE_LIMIT, "max_int_bits") if defect == "oversized"
                     else pytest.raises(ranking.CandidateRankingIntegrityError))
            with error as exc:
                ranking._derive_displacement(record, 1, tokens, positions)
            assert "private-synthetic-key" not in str(exc.value)
            sliced.assert_not_called()
            assert meter.state == "FAILED"


def test_repeated_token_reference_counts_both_spans_but_one_support_id():
    case = fixture()

    def seeds(adapter, method):
        first = case.source_span(adapter, "store", 0, 2)
        second = case.source_span(adapter, "store", 2, 4)
        return (case.fixture.seed(method, suffix="spans", source_kind=SOURCE,
                                 proposed_value="pantry shop", spans=(first, second)),)

    parent = case.provenance_from_builder(seeds)
    with selected() as (_, _, _, meter):
        result = case.rank(parent)
        assert result.ranked_candidates[0].displacement.supporting_token_ids == ("store",)
        assert meter.usage()["max_spans"] == 4
        assert meter.usage()["max_slice_codepoints"] == 8


def test_aliased_and_value_equal_distinct_records_do_not_skip_work():
    parent = build(fixture(), "source")
    audit = parent.materialized_candidates[0].source_audit
    detached = copy(audit)
    assert detached is not audit and detached == audit
    with selected() as (_, _, _, meter):
        assert not replay.not_equal(audit, detached)
        first = meter.usage()
        assert not replay.not_equal((audit, audit), (detached, detached))
        assert meter.usage()["max_comparison_work"] == 3 * first["max_comparison_work"] + 2
        assert meter.usage()["max_occurrences"] == 3 * first["max_occurrences"] + 2


@pytest.mark.parametrize("late", [False, True])
def test_actual_detached_parent_dispatch_and_late_mismatch(late):
    case = fixture()
    parent = build(case, "tie")
    detached = copy(parent)
    result = copy(case.rank(parent))
    object.__setattr__(result, "provenance_result", detached)
    original = type(parent).__post_init__
    seen = []

    def observe(record):
        seen.append(record)
        return original(record)

    with selected() as (owner, ids, pv, meter):
        # Create stored ranking Decimals in the same genuine owner.
        ranked = case.rank(parent).ranked_candidates
        object.__setattr__(result, "ranked_candidates", ranked)
        if late:
            last = copy(ranked[-1])
            object.__setattr__(last, "record_version", "unexpected")
            object.__setattr__(result, "ranked_candidates", (*ranked[:-1], last))
        before = ids.usage(), pv.usage(), meter.usage()
        with patch.object(type(parent), "__post_init__", observe):
            if late:
                with pytest.raises(ranking.CandidateRankingIntegrityError, match="deterministic derivation"):
                    result.__post_init__()
                assert meter.state == "FAILED"
            else:
                result.__post_init__()
        assert len(seen) == 1 and seen[0] is detached
        assert ids.usage()["max_hash_calls"] > before[0]["max_hash_calls"]
        assert pv.usage()["max_groups"] == before[1]["max_groups"] + 2
        assert meter.usage()["max_divisions"] == before[2]["max_divisions"] + 8


def test_foreign_thread_and_task_cannot_use_or_close_active_scope():
    async def exercise():
        with selected() as (_, _, _, meter):
            def use():
                with expect(Code.FOREIGN_SCOPE):
                    ranking._levenshtein_distance("x", "y")
                with expect(Code.FOREIGN_SCOPE):
                    meter.usage()

            async def use_from_task():
                use()

            await asyncio.create_task(use_from_task())
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(copy_context().run, use).result()
            assert not any(meter.usage().values())
            assert ranking._levenshtein_distance("x", "y") == 1

    asyncio.run(exercise())


def test_scope_requires_dependencies_and_is_single_use():
    with expect(Code.DEPENDENCY_SCOPE_REQUIRED):
        with replay.RankingReplayScopeV1(profile=profile()):
            pytest.fail("scope entered without dependencies")
    with selected() as (_, _, _, meter):
        with expect(Code.INVALID_SCOPE):
            with replay.RankingReplayScopeV1(profile=profile()):
                pytest.fail("nested scope entered")
        snapshot = meter.usage()
        snapshot["max_dp_cells"] = -1
        assert meter.usage()["max_dp_cells"] == 0
    with expect(Code.INVALID_SCOPE):
        with meter:
            pytest.fail("scope reentered")


def test_diagnostics_are_from_closed_vocabularies():
    with pytest.raises(TypeError, match="Invalid ranking replay error code"):
        replay.RankingReplayErrorV1("private-synthetic-key")
    with pytest.raises(TypeError, match="Invalid ranking replay limit name"):
        replay.RankingReplayErrorV1(Code.RESOURCE_LIMIT, "private-synthetic-key")


def test_exact_shapes_refuse_hostile_strings_and_cycles():
    class Hostile(str):
        def __eq__(self, other):
            pytest.fail("untrusted equality was invoked")

    with selected():
        with expect(Code.INVALID_SHAPE):
            ranking._levenshtein_distance(Hostile("x"), "x")
    parent = build(fixture(), "source")
    audit = copy(parent.materialized_candidates[0].source_audit)
    object.__setattr__(audit, "contributions", (audit,))
    with selected():
        with expect(Code.ACTIVE_PATH_CYCLE):
            replay.not_equal(audit, audit)


def test_replay_rejects_a_decimal_from_outside_the_numeric_owner():
    case = fixture()
    result = case.rank(build(case, "one"))
    with selected() as (owner, ids, pv, meter):
        before = owner.division_calls
        with expect(Code.NUMERIC_OWNERSHIP):
            result.__post_init__()
        assert owner.division_calls == before
        assert not any(ids.usage().values()) and not any(pv.usage().values())
        assert meter.state == "FAILED"


def test_real_downstream_validator_dispatches_all_three_meters():
    original = numeric.census

    def observe(root, owner):
        with identity.Scope(profile=identity.profile()) as ids:
            with provenance.ProvenanceReplayScopeV1(profile=provenance_profile()) as pv:
                with replay.RankingReplayScopeV1(profile=profile()) as meter:
                    root.__post_init__()
                    assert owner.division_calls > 0
                    assert ids.usage()["max_hash_calls"] > 0
                    assert pv.usage()["max_groups"] > 0
                    assert meter.usage()["max_divisions"] > 0
                    assert meter.usage()["max_dp_cells"] > 0
        return original(root, owner)

    with patch.object(numeric, "census", observe):
        numeric.build_graph(selected=True)
