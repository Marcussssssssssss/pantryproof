"""Independent synthetic cost oracles and genuine provenance regressions."""

import asyncio
from contextlib import contextmanager
from contextvars import copy_context
from copy import copy
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch

import pytest

from pipeline.proposed import candidate_provenance as provenance
from pipeline.proposed import feature_construction as features
from pipeline.proposed import provenance_replay_meter_v1 as pv
from pipeline.proposed.contracts import CandidateSourceKind, SourceCharacterSpanV1
import test_proposed_candidate_provenance as fixtures
import test_proposed_identity_replay_meter_v1 as id02
import test_proposed_owned_numeric_producer_v1 as owned


GENERIC = CandidateSourceKind.GENERIC_NORMALIZATION
SOURCE = CandidateSourceKind.SOURCE_TOKEN_OR_NEIGHBOUR
Code = pv.ProvenanceReplayCodeV1


def profile(**changes):
    return pv.ProvenanceReplayProfileV1(**(dict(
        max_depth=32, max_tuple_arity=128, max_text_codepoints=4096, max_int_bits=64,
        max_decimal_digits=64, max_decimal_exponent=340, max_occurrences=500000,
        max_tokens=1024, max_groups=256, max_contributions=1024, max_spans=1024,
        max_slice_codepoints=1000000, max_preimage_bytes=16384, max_canonical_bytes=1048576,
        max_hash_calls=4096, max_comparison_work=8000000, max_sort_comparisons=100000,
        max_records=4096, max_temporary_slots=8000000, max_work_units=50000000,
    ) | changes))


@contextmanager
def selected(**changes):
    with id02.Scope(profile=id02.profile()) as identity_scope:
        with pv.ProvenanceReplayScopeV1(profile=profile(**changes)) as provenance_scope:
            yield identity_scope, provenance_scope


def expect(code, limit=None):
    return pytest.raises(pv.ProvenanceReplayErrorV1,
                         check=lambda exc: exc.code is code and exc.limit == limit)


def fixture():
    case = fixtures.ProposedCandidateProvenanceTests()
    case.setUp()
    return case


@pytest.mark.parametrize("case,groups,projections,blocks,members,sorts", [
    ("empty", 0, 0, 0, 0, 0),
    ("single", 1, 1, 0, 1, 0),
    ("mixed", 1, 1, 1, 0, 0),
    ("blocked", 1, 0, 1, 0, 0),
    ("repeat", 1, 1, 0, 1, 0),
    ("two-members", 1, 2, 0, 2, 2),
    ("union", 1, 2, 0, 2, 2),
])
def test_combined_differential_and_separate_counters(case, groups, projections, blocks, members, sorts):
    f = fixture()

    def builder(_adapter, method):
        token = method.source_tokens[0]
        if case == "repeat":
            return (f.seed(
                method, suffix="repeat", source_kind=GENERIC, proposed_value="pantry shop",
                spans=(SourceCharacterSpanV1(token.token_id, 0, 2, token.original_text[:2]),
                       SourceCharacterSpanV1(token.token_id, 2, 4, token.original_text[2:4])),
            ),)
        second = f.seed(
            method, suffix="missing" if case == "mixed" else "second",
            source_kind=SOURCE if case == "mixed" else GENERIC, proposed_value="PANTRY SHOP",
        )
        return f.seed(method, suffix="first", source_kind=GENERIC, proposed_value="pantry shop"), second

    if case in ("mixed", "repeat", "two-members"):
        prepared = f.preparation_from_seeds(builder)
    elif case == "union":
        prepared = f.preparation((
            ("generic", GENERIC, "pantry shop"), ("source", SOURCE, "ＰＡＮＴＲＹ SHOP"),
        ))
    else:
        specs = () if case == "empty" else (("one", GENERIC, "pantry shop"),)
        prepared = f.preparation(specs, multi_provenance=(case == "blocked"))
    legacy = provenance.materialize_altered_provenance(identity_preparation=prepared)
    with selected() as (identity_scope, meter):
        actual = provenance.materialize_altered_provenance(identity_preparation=prepared)
        used = meter.usage()
        assert identity_scope.usage()["max_hash_calls"] == 2 * (1 + 2 * groups)
    assert actual == legacy
    assert actual.original_candidate is prepared.original_candidate
    assert actual.equivalent_to_c0 is prepared.equivalent_to_c0
    assert used["max_groups"] == 2 * groups
    assert used["max_contributions"] == 2 * (projections + blocks)
    assert used["max_hash_calls"] == 2 * (projections + members)
    assert used["max_records"] == 1 + 2 * (groups + 2 * projections + blocks + members)
    assert used["max_sort_comparisons"] == 2 * sorts
    if case == "repeat":
        shared = actual.materialized_candidates[0].members[0].provenance
        assert shared.source_token_ids == ("store",)
        assert len(shared.source_spans) == 2
        assert used["max_spans"] == 4 and used["max_slice_codepoints"] == 8
    if case == "mixed":
        assert not actual.materialized_candidates
        assert len(actual.blocked_candidates[0].source_audit.contributions) == 2


@pytest.mark.parametrize("limit", [2, 3, 4])
def test_actual_span_slicing_boundary(limit):
    prepared = fixture().preparation((("source", SOURCE, "pantry shop"),))
    contribution = prepared.altered_candidates[0].contributions[0]
    assert contribution.source_spans[0].text == "ＰＡＮ"
    with selected(max_slice_codepoints=limit) as (_, meter):
        index = provenance._receipt_tokens(prepared)
        with patch.object(pv, "_slice_span", wraps=pv._slice_span) as slice_call:
            if limit < 3:
                with expect(Code.RESOURCE_LIMIT, "max_slice_codepoints"):
                    provenance._validate_spans(contribution, index)
                assert slice_call.call_count == 0
                with expect(Code.SCOPE_CLOSED):
                    provenance._validate_spans(contribution, index)
            else:
                assert provenance._validate_spans(contribution, index) == ("store",)
                assert slice_call.call_count == 1
                assert meter.usage()["max_slice_codepoints"] == 3


@pytest.mark.parametrize("start,end,expected", [
    (True, 3, Code.INVALID_SHAPE),
    (0, 1 << 64, Code.RESOURCE_LIMIT),
    (3, 2, None),
    (0, 300, None),
])
def test_invalid_span_never_reaches_slice(start, end, expected):
    prepared = fixture().preparation((("source", SOURCE, "pantry shop"),))
    original = prepared.altered_candidates[0].contributions[0]
    span = copy(original.source_spans[0])
    object.__setattr__(span, "start", start)
    object.__setattr__(span, "end", end)
    contribution = copy(original)
    object.__setattr__(contribution, "source_spans", (span,))
    with selected():
        index = provenance._receipt_tokens(prepared)
        with patch.object(pv, "_slice_span") as slice_call:
            if expected is not None:
                limit = "max_int_bits" if expected is Code.RESOURCE_LIMIT else None
                error = expect(expected, limit)
            else:
                error = pytest.raises(provenance.CandidateProvenanceIntegrityError,
                                      match="invalid literal OCR offsets")
            with error:
                provenance._validate_spans(contribution, index)
            assert slice_call.call_count == 0


def test_unknown_token_refuses_without_disclosing_its_identifier():
    prepared = fixture().preparation((("source", SOURCE, "pantry shop"),))
    original = prepared.altered_candidates[0].contributions[0]
    span = replace(original.source_spans[0], token_id="PRIVATE-TOKEN-KEY")
    contribution = copy(original)
    object.__setattr__(contribution, "source_spans", (span,))
    with selected() as (_, meter):
        index = provenance._receipt_tokens(prepared)
        with patch.object(pv, "_slice_span") as slice_call:
            with pytest.raises(provenance.CandidateProvenanceIntegrityError) as err:
                provenance._validate_spans(contribution, index)
            assert err.value.args == ("Unknown original OCR token ID.",)
            assert slice_call.call_count == 0 and meter.state == "FAILED"


def payload_and_bytes():
    # An independent expected literal, including UTF-8, escaping and integer digits.
    payload = (
        "pantryproof-altered-provenance-member-id-v1", "1", "r", "f", "c",
        "SOURCE_TOKEN_OR_NEIGHBOUR", 'é"\n', ("t",), (("t", 10, 13, 'é"\n'),),
        None, None, None, None,
    )
    encoded = (
        r'["pantryproof-altered-provenance-member-id-v1","1","r","f","c",'
        r'"SOURCE_TOKEN_OR_NEIGHBOUR","é\"\n",["t"],[["t",10,13,"é\"\n"]],null,null,null,null]'
    ).encode("utf-8")
    return payload, encoded


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_canonical_preimage_boundary(delta):
    payload, expected = payload_and_bytes()
    with selected(max_preimage_bytes=len(expected) + delta) as (_, meter):
        with patch.object(provenance.json, "dumps", wraps=provenance.json.dumps) as encode, \
             patch.object(provenance, "_sha256_hex", wraps=provenance._sha256_hex) as digest:
            if delta < 0:
                with expect(Code.RESOURCE_LIMIT, "max_preimage_bytes"):
                    provenance._provenance_identifier(payload)
                assert encode.call_count == digest.call_count == 0
            else:
                value, serialized = provenance._provenance_identifier(payload)
                assert serialized.encode("utf-8") == expected
                assert value == provenance.ALTERED_PROVENANCE_ID_PREFIX + sha256(expected).hexdigest()
                assert encode.call_count == digest.call_count == 1
                assert meter.usage()["max_canonical_bytes"] == len(expected)


def test_cumulative_byte_and_hash_refusals():
    payload, expected = payload_and_bytes()
    with selected(max_canonical_bytes=2 * len(expected) - 1):
        provenance._provenance_identifier(payload)
        with patch.object(provenance.json, "dumps") as encode:
            with expect(Code.RESOURCE_LIMIT, "max_canonical_bytes"):
                provenance._provenance_identifier(payload)
            assert encode.call_count == 0
    with selected(max_hash_calls=1):
        provenance._provenance_identifier(payload)
        with patch.object(provenance, "_sha256_hex") as digest:
            with expect(Code.RESOURCE_LIMIT, "max_hash_calls"):
                provenance._provenance_identifier(payload)
            assert digest.call_count == 0


@pytest.mark.parametrize("value,code", [("bad\ud800", Code.INVALID_TEXT), (True, Code.INVALID_SHAPE)])
def test_canonical_invalid_leaves_never_enter_json(value, code):
    payload, _ = payload_and_bytes()
    forged = (*payload[:6], value, *payload[7:])
    with selected():
        with patch.object(provenance.json, "dumps") as encode:
            with expect(code):
                provenance._canonical_provenance_json(forged)
            assert encode.call_count == 0


@pytest.mark.parametrize("limit", [2, 3, 4])
def test_sort_reserves_worst_case_before_dispatch_and_preserves_stability(limit):
    items = ((2, "prefix-z", "a"), (1, "prefix-x", "b"), (1, "prefix-x", "c"))

    def key(item):
        return item[:2]

    # Three items permit at most 1 + 2 comparisons.
    with selected(max_sort_comparisons=limit) as (_, meter):
        with patch.object(pv, "_stable_key_sort", wraps=pv._stable_key_sort) as sort:
            if limit == 2:
                with expect(Code.RESOURCE_LIMIT, "max_sort_comparisons"):
                    pv.sort_members(items, key)
                assert sort.call_count == 0
            else:
                assert pv.sort_members(items, key) == tuple(sorted(items, key=key))
                assert sort.call_count == 1
                assert meter.usage()["max_sort_comparisons"] == 3


def test_partition_equality_refuses_before_generated_dataclass_equality():
    prepared = fixture().preparation((("generic", GENERIC, "pantry shop"),))
    legacy = provenance.materialize_altered_provenance(identity_preparation=prepared)
    left = legacy.materialized_candidates
    right = (copy(left[0]),)
    kind = provenance.AlteredCandidateProvenanceMaterializationV0
    with selected(max_comparison_work=1):
        with patch.object(kind, "__eq__", autospec=True) as compare:
            with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                pv.not_equal(left, right)
            assert compare.call_count == 0


@pytest.mark.parametrize("limit", [5, 6, 7])
def test_selected_lookup_compares_bounded_exact_keys(limit):
    with selected(max_comparison_work=limit) as (_, meter):
        table = pv.LinearKeys()
        original = "ab"
        table[original] = "sentinel"
        equal_but_distinct = original.encode().decode()
        assert equal_but_distinct is not original
        if limit == 5:
            with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                table.get(equal_but_distinct)
            assert meter.usage()["max_comparison_work"] == 0
        else:
            assert table.get(equal_but_distinct) == "sentinel"
            assert meter.usage()["max_comparison_work"] == 6


def test_projection_record_refusal_precedes_shared_constructor():
    prepared = fixture().preparation((("source", SOURCE, "pantry shop"),))
    source = prepared.altered_candidates[0].contributions[0]
    shared_kind = provenance.CandidateProvenanceV1
    with selected(max_records=1) as (_, meter):
        index = provenance._receipt_tokens(prepared)
        with patch.object(shared_kind, "__post_init__") as construct:
            with expect(Code.RESOURCE_LIMIT, "max_records"):
                provenance._project_contribution(source, index)
            assert construct.call_count == 0
            assert meter.usage()["max_records"] == 0


def test_nested_selection_and_reentry_fail_closed():
    with id02.Scope(profile=id02.profile()):
        with pv.ProvenanceReplayScopeV1(profile=profile()) as meter:
            with expect(Code.INVALID_SCOPE):
                with pv.ProvenanceReplayScopeV1(profile=profile()):
                    pytest.fail("entered nested PV01")
            assert meter.state == "OPEN"
        with expect(Code.INVALID_SCOPE):
            with meter:
                pytest.fail("reentered PV01")


@pytest.mark.parametrize("limit", [17, 18, 19])
def test_aliases_and_distinct_operand_comparison_weight(limit):
    alias = ("ab",)
    with selected(max_comparison_work=limit) as (_, meter):
        if limit < 18:
            with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                pv.not_equal((alias, alias), (alias, alias))
        else:
            assert not pv.not_equal((alias, alias), (alias, alias))
            assert meter.usage()["max_occurrences"] == 10
            assert meter.usage()["max_comparison_work"] == 18


@pytest.mark.parametrize("late", [False, True])
def test_actual_partition_revalidates_distinct_equal_audit_and_late_mismatch(late):
    prepared = fixture().preparation((("generic", GENERIC, "pantry shop"),))
    legacy = provenance.materialize_altered_provenance(identity_preparation=prepared)
    old_group = legacy.materialized_candidates[0]
    group = copy(old_group)
    object.__setattr__(group, "source_audit", copy(old_group.source_audit))
    assert group.source_audit is not old_group.source_audit and group.source_audit == old_group.source_audit
    changed = copy(legacy)
    object.__setattr__(changed, "materialized_candidates", (group,))
    if late:
        member = copy(group.members[0])
        object.__setattr__(member, "record_version", "changed")
        object.__setattr__(group, "members", (member,))
    with selected() as (identity_scope, meter):
        if late:
            with pytest.raises(provenance.CandidateProvenanceIntegrityError,
                               match="complete deterministic derivation"):
                changed.__post_init__()
            assert meter.state == "FAILED"
        else:
            changed.__post_init__()
        assert identity_scope.usage()["max_hash_calls"] == 3
        assert meter.usage()["max_hash_calls"] == 2


def test_scope_policy_foreign_task_thread_and_closed_diagnostics():
    with expect(Code.IDENTITY_SCOPE_REQUIRED):
        with pv.ProvenanceReplayScopeV1(profile=profile()):
            pytest.fail("entered without ID02")

    async def check():
        with selected(max_text_codepoints=4) as (_, meter):
            async def child():
                with expect(Code.FOREIGN_SCOPE):
                    pv.not_equal("a", "a")
            await asyncio.create_task(child())
            copied = copy_context()

            def worker():
                with expect(Code.FOREIGN_SCOPE):
                    copied.run(pv.not_equal, "a", "a")

            await asyncio.to_thread(worker)
            assert meter.usage()["max_comparison_work"] == 0
            with expect(Code.RESOURCE_LIMIT, "max_text_codepoints") as err:
                pv.not_equal("PRIVATE-TEXT", "ok")
            assert err.value.args == ("RESOURCE_LIMIT: max_text_codepoints",)
            assert err.value.__cause__ is None and err.value.__context__ is None
    asyncio.run(check())


def test_cycle_refuses_before_recursive_comparison():
    prepared = fixture().preparation((("generic", GENERIC, "pantry shop"),))
    audit = copy(prepared.altered_candidates[0])
    object.__setattr__(audit, "contributions", (audit,))
    with selected():
        with expect(Code.ACTIVE_PATH_CYCLE):
            pv.not_equal(audit, audit)


@pytest.mark.parametrize("case", ["detached", "overflow", "all-ineligible"])
def test_selected_downstream_replay(case):
    census = owned.census

    def observe(root, owner):
        original = root.candidate_features
        if case == "detached":
            detached = replace(original[-1], operand_audit=copy(root.operand_audit))
            object.__setattr__(root, "candidate_features", (*original[:-1], detached))
        try:
            with selected() as (identity_scope, meter):
                if case == "detached":
                    with pytest.raises(features.FeatureConstructionIntegrityError,
                                       match="changed exact source references"):
                        root.__post_init__()
                    assert identity_scope.usage()["max_hash_calls"] == 54
                    assert meter.usage()["max_hash_calls"] == 36
                else:
                    root.__post_init__()
                    assert meter.usage()["max_hash_calls"] > 0
        finally:
            object.__setattr__(root, "candidate_features", original)
        if case == "overflow":
            assert len(root.operand_audit.overflow_audit_records) == 2
        if case == "all-ineligible":
            assert not root.candidate_features
        return census(root, owner)

    configuration = owned.CandidateLimitingConfigurationV0

    def limit(**kwargs):
        return configuration(**(kwargs | {"candidate_limit": 1}))

    with patch.object(owned, "census", observe):
        if case == "detached":
            owned.build_graph(selected=True)
        elif case == "overflow":
            with patch.object(owned, "CandidateLimitingConfigurationV0", limit):
                owned.build_graph(selected=True, values=("2026-10-15", "2026-10-16"))
        else:
            owned.build_graph(selected=True, all_ineligible=True, values=("30/02/2026", "10/11/2026"))
