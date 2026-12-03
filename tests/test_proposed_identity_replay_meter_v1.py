"""Synthetic boundary and pipeline tests for the opt-in identity cost meter."""

import asyncio
from contextvars import copy_context
from copy import copy
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch

import pytest

from pipeline.contracts import Point
from pipeline.proposed import candidate_identity as identity
from pipeline.proposed import candidate_provenance as provenance
from pipeline.proposed import feature_construction as features
from pipeline.proposed.candidate_deduplication import deduplicate_candidate_drafts
from pipeline.proposed.contracts import CandidateSourceKind, to_deterministic_json
from pipeline.proposed.identity_replay_meter_v1 import (
    IdentityReplayMeterCodeV1 as Code,
    IdentityReplayMeterErrorV1 as MeterError,
    IdentityReplayMeterProfileV1 as Profile,
    IdentityReplayMeterScopeV1 as Scope,
    identity_missing_member,
    identity_not_equal,
    identity_scalar_equal,
    identity_scalar_not_equal,
)
import test_proposed_candidate_deduplication as dedup_fixtures
import test_proposed_owned_numeric_producer_v1 as owned_fixtures


def profile(**changes):
    values = dict(
        max_depth=32, max_tuple_arity=128, max_text_codepoints=1024, max_int_bits=64,
        max_decimal_digits=64, max_decimal_exponent=340, max_groups=256,
        max_contributions=1024, max_occurrences=500000, max_comparison_work=8000000,
        max_temporary_slots=8000000, max_records=4096, max_preimage_bytes=16384,
        max_canonical_bytes=1048576, max_hash_calls=4096, max_work_units=50000000,
    )
    return Profile(**(values | changes))


def expect(code, limit=None):
    return pytest.raises(MeterError, check=lambda exc: exc.code is code and exc.limit == limit)


def dedup(values):
    draft = dedup_fixtures._SyntheticCandidateFixture().drafts(seed_specs=tuple(
        (str(i), CandidateSourceKind.GENERIC_NORMALIZATION, value)
        for i, value in enumerate(values)
    ))
    return deduplicate_candidate_drafts(candidate_drafts=draft)


@pytest.mark.parametrize("values,groups,proposals", [
    ((), 0, 0),
    (("pantry shop",), 1, 1),
    (("pantry shop", "pantry shop", "pantry outlet"), 2, 3),
    (("pantry shop", "pantry mart"), 1, 1),
])
def test_identity_differential_and_hand_counted_records(values, groups, proposals):
    source = dedup(values)
    legacy = identity.prepare_candidate_identities(deduplication_result=source)
    with Scope(profile=profile()) as meter:
        result = identity.prepare_candidate_identities(deduplication_result=source)
        used = meter.usage()
    assert result == legacy
    assert result.deduplication_result is source
    assert result.equivalent_to_c0 is source.equivalent_to_c0
    assert result.original_candidate.candidate_id == source.candidate_drafts.original.c0_candidate_id
    assert result.original_candidate.c0_candidate_id == legacy.original_candidate.c0_candidate_id
    assert to_deterministic_json(result.original_candidate) == to_deterministic_json(legacy.original_candidate)
    assert [a.identity.identity_payload_json for a in result.altered_candidates] == [
        a.identity.identity_payload_json for a in legacy.altered_candidates
    ]
    for audit, group in zip(result.altered_candidates, source.altered_groups, strict=True):
        assert audit.identity.deduplicated_group is group
        assert len(audit.contributions) == len(group.contributing_proposals)
        assert all(c.parent_identity is audit.identity and c.proposal is p
                   for c, p in zip(audit.contributions, group.contributing_proposals, strict=True))
    # Public preparation derives twice, including the result's constructor.
    assert used["max_records"] == 1 + 2 * (2 + 2 * groups + proposals)
    assert used["max_hash_calls"] == 2 * (1 + 2 * groups)
    assert used["max_groups"] == 2 * groups
    assert used["max_contributions"] == 2 * proposals


def test_default_path_does_not_build_meter_schema():
    source = dedup(("pantry shop",))
    with patch(
        "pipeline.proposed.identity_replay_meter_v1._shapes",
        side_effect=AssertionError("meter entered"),
    ) as schema:
        assert len(identity.prepare_candidate_identities(deduplication_result=source).altered_candidates) == 1
        assert schema.call_count == 0


@pytest.mark.parametrize("left,right,limit,expected", [
    (Point(1, 2), Point(1, 2), 13, False),
    (Point(1, 2), Point(1, 2), 12, False),
    (Point(1, 2), Point(1, 3), 12, True),
    (Point(1, 2), Point(1, 2), 11, None),
])
def test_actual_comparison_and_last_field(left, right, limit, expected):
    # Each point weighs 1 + (1 + 1) + (1 + 2) = 6.
    assert left is not right
    original = Point.__eq__
    with Scope(profile=profile(max_comparison_work=limit)) as meter:
        with patch.object(Point, "__eq__", autospec=True, side_effect=original) as eq:
            if expected is None:
                with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                    identity_not_equal(left, right)
                assert eq.call_count == 0
                assert meter.state == "FAILED"
                with expect(Code.SCOPE_CLOSED):
                    identity_not_equal(left, right)
            else:
                assert identity_not_equal(left, right) is expected
                assert eq.call_count == 1
                assert meter.usage()["max_comparison_work"] == 12


@pytest.mark.parametrize("temporary_slots", [47, 46, 45])
def test_temporary_slot_boundary_before_equality(temporary_slots):
    # Per point: 7 initial slots + 6 ancestor/exit slots + 2 * 5 child slots.
    left, right = Point(1, 2), Point(1, 2)
    original = Point.__eq__
    with Scope(profile=profile(max_temporary_slots=temporary_slots)) as meter:
        with patch.object(Point, "__eq__", autospec=True, side_effect=original) as eq:
            if temporary_slots == 45:
                with expect(Code.RESOURCE_LIMIT, "max_temporary_slots"):
                    identity_not_equal(left, right)
                assert eq.call_count == 0
            else:
                assert not identity_not_equal(left, right)
                assert meter.usage()["max_temporary_slots"] == 46
                assert eq.call_count == 1


def test_aliases_count_every_occurrence_and_membership_charges_full_search():
    alias = ("ab",)
    with Scope(profile=profile()) as meter:
        assert not identity_not_equal((alias, alias), (alias, alias))
        counts = meter.usage()
        assert counts["max_occurrences"] == 10
        assert counts["max_comparison_work"] == 18
        assert not identity_missing_member("ab", ("ab", "ab"))
        # Membership tuple weighs 7, and the needle weighs 3 for each of two trials.
        assert meter.usage()["max_comparison_work"] - counts["max_comparison_work"] == 13


@pytest.mark.parametrize("limit", [11, 10, 9])
def test_canonical_byte_limit_before_json_or_hash(limit):
    # UTF-8: opening/closing brackets 2, quoted é 4, comma 1, quoted x 3.
    payload = ("é", "x")
    with Scope(profile=profile(max_preimage_bytes=limit)):
        with patch.object(identity.json, "dumps", wraps=identity.json.dumps) as encode, \
             patch.object(identity, "_sha256_hex", wraps=identity._sha256_hex) as digest:
            if limit == 9:
                with expect(Code.RESOURCE_LIMIT, "max_preimage_bytes"):
                    identity._identifier("test:", payload)
                assert encode.call_count == digest.call_count == 0
            else:
                _, serialized = identity._identifier("test:", payload)
                assert serialized == '["é","x"]'
                assert encode.call_count == digest.call_count == 1


@pytest.mark.parametrize("limit", [3, 2, 1])
def test_text_limit_before_encoder(limit):
    with Scope(profile=profile(max_text_codepoints=limit)):
        with patch.object(identity.json, "dumps", wraps=identity.json.dumps) as encode:
            if limit == 1:
                with expect(Code.RESOURCE_LIMIT, "max_text_codepoints"):
                    identity._canonical_identity_json(("ab",))
                assert encode.call_count == 0
            else:
                assert identity._canonical_identity_json(("ab",))[1] == b'["ab"]'
                assert encode.call_count == 1


def test_cumulative_canonical_and_hash_reservations():
    with Scope(profile=profile(max_canonical_bytes=9)):
        identity._identifier("test:", ("x",))  # five bytes
        with patch.object(identity.json, "dumps", side_effect=AssertionError("encoded")) as encode:
            with expect(Code.RESOURCE_LIMIT, "max_canonical_bytes"):
                identity._identifier("test:", ("x",))
            assert encode.call_count == 0
    with Scope(profile=profile(max_hash_calls=1)):
        identity._identifier("test:", ("x",))
        with patch.object(identity, "_sha256_hex", side_effect=AssertionError("hashed")) as digest:
            with expect(Code.RESOURCE_LIMIT, "max_hash_calls"):
                identity._identifier("test:", ("x",))
            assert digest.call_count == 0


@pytest.mark.parametrize("shape,code", [
    ("cycle", Code.ACTIVE_PATH_CYCLE),
    ("list", Code.INVALID_SHAPE),
    ("unsupported", Code.INVALID_SHAPE),
])
def test_malformed_group_refuses_before_identity_dispatch(shape, code):
    source = dedup(("pantry shop",))
    group = source.altered_groups[0]
    original = group.contributing_proposals
    value = {"cycle": (group,), "list": list(original), "unsupported": (object(),)}[shape]
    object.__setattr__(group, "contributing_proposals", value)
    try:
        with Scope(profile=profile()) as meter:
            with patch.object(identity, "_materialize_original_candidate") as build, \
                 patch.object(identity, "_canonical_identity_json") as encode:
                with expect(code) as caught:
                    identity.prepare_candidate_identities(deduplication_result=source)
                assert (build.call_count, encode.call_count) == (0, 0)
                assert caught.value.args == (code.value,)
                assert meter.state == "FAILED"
    finally:
        object.__setattr__(group, "contributing_proposals", original)


def test_group_contribution_and_record_limits_before_constructors():
    source = dedup(("pantry shop", "pantry shop", "pantry outlet"))
    for setting in ({"max_groups": 1}, {"max_contributions": 2}):
        with Scope(profile=profile(**setting)):
            with patch.object(identity, "_materialize_original_candidate") as build:
                with expect(Code.RESOURCE_LIMIT, next(iter(setting))):
                    identity.prepare_candidate_identities(deduplication_result=source)
                assert build.call_count == 0
    with Scope(profile=profile(max_records=1)):
        with patch.object(identity, "CandidateProvenanceV1") as build:
            with expect(Code.RESOURCE_LIMIT, "max_records"):
                identity.prepare_candidate_identities(deduplication_result=source)
            assert build.call_count == 0


@pytest.mark.parametrize("field,exact", [
    ("max_groups", 1),
    ("max_contributions", 1),
    ("max_records", 5),
])
def test_single_replay_exact_construction_budget(field, exact):
    source = identity.prepare_candidate_identities(deduplication_result=dedup(("pantry shop",)))
    for limit in (exact + 1, exact):
        with Scope(profile=profile(**{field: limit})) as meter:
            assert source.__post_init__() is None
            assert meter.usage()[field] == exact
    if exact > 1:
        with Scope(profile=profile(**{field: exact - 1})) as meter:
            with expect(Code.RESOURCE_LIMIT, field):
                source.__post_init__()
            assert meter.state == "FAILED"


def test_untrusted_text_diagnostic_stays_closed():
    with Scope(profile=profile(max_text_codepoints=3)):
        with expect(Code.RESOURCE_LIMIT, "max_text_codepoints") as caught:
            identity_not_equal("PRIVATE-LITERAL", "ok")
        assert caught.value.args == ("RESOURCE_LIMIT: max_text_codepoints",)
        assert caught.value.__cause__ is None and caught.value.__context__ is None


def test_decimal_requires_live_s01_ownership():
    opaque = Decimal("0.5")
    with Scope(profile=profile()):
        with expect(Code.NUMERIC_OWNERSHIP):
            identity_not_equal(opaque, opaque)
    owner, _ = owned_fixtures.scope()
    with owner, Scope(profile=profile()):
        value = owner.construct_decimal(sign=0, coefficient="5", quantum_exponent=-1)
        assert not identity_not_equal(value, value)


def test_foreign_context_and_scope_lifetime():
    async def exercise():
        meter = Scope(profile=profile())
        with meter:
            async def child():
                with expect(Code.FOREIGN_SCOPE):
                    identity_not_equal("x", "x")
            await asyncio.create_task(child())
            captured = copy_context()

            def worker():
                with expect(Code.FOREIGN_SCOPE):
                    captured.run(identity_not_equal, "x", "x")

            await asyncio.to_thread(worker)
            assert meter.usage()["max_comparison_work"] == 0
        assert meter.state == "CLOSED"
        with expect(Code.INVALID_SCOPE):
            with meter:
                pytest.fail("reentered")
        with Scope(profile=profile()) as independent:
            assert independent.usage()["max_work_units"] == 0
    asyncio.run(exercise())


def test_provenance_reaches_meter_and_preserves_existing_bytes():
    source = identity.prepare_candidate_identities(deduplication_result=dedup(("pantry shop",)))
    legacy = provenance.materialize_altered_provenance(identity_preparation=source)
    with Scope(profile=profile()) as meter:
        metered = provenance.materialize_altered_provenance(identity_preparation=source)
        assert meter.usage()["max_hash_calls"] == 6  # two identity replays, three hashes each
        assert meter.usage()["max_comparison_work"] > 0
    assert metered == legacy and metered.original_candidate is source.original_candidate
    assert metered.materialized_candidates[0].members[0].identity_payload_json == (
        legacy.materialized_candidates[0].members[0].identity_payload_json
    )


def test_detached_audit_and_late_partition_refusal_reach_selected_identity():
    census = owned_fixtures.census

    def observe(root, owner):
        final = root.operand_audit.hard_constraint_input.finalization_result
        partition = final.limit_result.ranking_result.provenance_result
        observed = root.candidate_features
        detached = replace(observed[-1], operand_audit=copy(root.operand_audit))
        object.__setattr__(root, "candidate_features", (*observed[:-1], detached))
        try:
            with Scope(profile=profile()) as meter:
                with pytest.raises(features.FeatureConstructionIntegrityError,
                                   match="changed exact source references"):
                    root.__post_init__()
                assert meter.usage()["max_hash_calls"] == 54
        finally:
            object.__setattr__(root, "candidate_features", observed)
        group = partition.materialized_candidates[0]
        member = replace(group.members[0])
        object.__setattr__(member, "record_version", "changed")
        forged_group = copy(group)
        object.__setattr__(forged_group, "members", (member,))
        forged = copy(partition)
        object.__setattr__(forged, "materialized_candidates", (forged_group,))
        with Scope(profile=profile()) as meter:
            with pytest.raises(provenance.CandidateProvenanceIntegrityError,
                               match="complete deterministic derivation"):
                forged.__post_init__()
            assert meter.usage()["max_hash_calls"] == 3
        return census(root, owner)

    with patch.object(owned_fixtures, "census", observe):
        owned_fixtures.build_graph(selected=True)


def reserve_small_c0(meter, token_ids=("s",)):
    meter.reserve_c0_constructors(
        provenance_id="p", receipt_id="r", field_id="f", candidate_id="c",
        value="v", normalized_key="k", source_token_ids=token_ids, record_version="1",
    )


@pytest.mark.parametrize("tokens,work,comparison,slots", [
    (("s",), 174, 24, 71),
    (("aa", "ab"), 733, 528, 71),
    (("a", "b", "c", "d", "e"), 22767, 18024, 151),
])
def test_c0_set_reservation_independent_oracles(tokens, work, comparison, slots):
    # One key: one empty-slot probe and 16 table-entry visits. Two keys:
    # 42 probes in the 8-entry table, allowing two 6-unit comparisons
    # per probe. Five keys: growth to 32 at insertion 5. The 32-entry
    # envelope gives 450 probes per attempt and 2,250 clean probes
    # during growth. Each table entry and resize scratch entry has two slots.
    with Scope(profile=profile()) as meter:
        reserve_small_c0(meter, tokens)
        used = meter.usage()
    assert used["max_records"] == 2
    assert used["max_work_units"] == work
    assert used["max_comparison_work"] == comparison
    assert used["max_temporary_slots"] == slots
    assert used["max_hash_calls"] == 0  # This counter is only SHA-256.


@pytest.mark.parametrize("field,exact", [
    ("max_work_units", 174),
    ("max_comparison_work", 24),
    ("max_temporary_slots", 71),
])
@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_c0_reservation_budget_composes_atomically(field, exact, delta):
    with Scope(profile=profile(**{field: exact + delta})) as meter:
        if delta < 0:
            with expect(Code.RESOURCE_LIMIT, field):
                reserve_small_c0(meter)
            assert meter.state == "FAILED"
            assert meter.usage()["max_records"] == 0
        else:
            reserve_small_c0(meter)
            assert meter.usage()[field] == exact


def test_actual_c0_budget_refuses_before_either_shared_constructor():
    source = dedup(())
    with Scope(profile=profile(max_comparison_work=1)):
        with patch.object(identity.CandidateProvenanceV1, "__post_init__") as member, \
             patch.object(identity.CandidateRecordV1, "__post_init__") as candidate:
            with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                identity.prepare_candidate_identities(deduplication_result=source)
        assert member.call_count == candidate.call_count == 0


@pytest.mark.parametrize("alias", [True, False])
def test_actual_c0_duplicate_token_validation_is_preserved(alias):
    source = dedup(())
    method = source.candidate_drafts.original.method_ready_field
    previous = method.source_token_ids
    token = "shared-prefix-" * 32
    duplicate = token if alias else token.encode("ascii").decode("ascii")
    assert (token is duplicate) is alias
    object.__setattr__(method, "source_token_ids", (token, duplicate))
    try:
        with Scope(profile=profile()) as meter:
            with pytest.raises(ValueError, match="source_token_ids must not contain duplicates"):
                identity.prepare_candidate_identities(deduplication_result=source)
            assert meter.state == "FAILED"
        # The same constructor rejects on the legacy path.
        with pytest.raises(ValueError, match="source_token_ids must not contain duplicates"):
            identity.prepare_candidate_identities(deduplication_result=source)
    finally:
        object.__setattr__(method, "source_token_ids", previous)


@pytest.mark.parametrize("bad_field", ["candidate", "provenance"])
def test_malformed_identifier_preserves_shared_constructor_diagnostic(bad_field):
    source = dedup(())
    method = source.candidate_drafts.original.method_ready_field
    previous = method.c0_candidate_id
    if bad_field == "candidate":
        object.__setattr__(method, "c0_candidate_id", "")
    try:
        with patch.object(identity, "_identifier", return_value=(
            "" if bad_field == "provenance" else "p", "[]",
        )):
            expected = "candidate_id" if bad_field == "candidate" else "provenance_id"
            with Scope(profile=profile()) as meter:
                with pytest.raises(ValueError, match=expected + " must be non-empty"):
                    identity.prepare_candidate_identities(deduplication_result=source)
                assert meter.state == "FAILED"
    finally:
        object.__setattr__(method, "c0_candidate_id", previous)


@pytest.mark.parametrize("limit", [123, 124, 125])
def test_scalar_comparison_reserves_long_shared_prefix(limit):
    left, right = "x" * 60 + "a", "x" * 60 + "b"
    with Scope(profile=profile(max_comparison_work=limit)) as meter:
        if limit < 124:
            with expect(Code.RESOURCE_LIMIT, "max_comparison_work"):
                identity_scalar_not_equal(left, right)
            assert meter.usage()["max_comparison_work"] == 0
        else:
            assert identity_scalar_not_equal(left, right)
            assert meter.usage()["max_comparison_work"] == 124
    with Scope(profile=profile(max_comparison_work=124)):
        assert identity_scalar_equal(left, left.encode("ascii").decode("ascii"))


def test_c0_key_type_rejected_before_hash_equality_or_construction():
    class HostileKey(str):
        def __hash__(self):
            pytest.fail("hashed an unsupported key")

        def __eq__(self, other):
            pytest.fail("compared an unsupported key")

        def __len__(self):
            pytest.fail("measured an unsupported key")

    source = dedup(())
    method = source.candidate_drafts.original.method_ready_field
    previous = method.source_token_ids
    object.__setattr__(method, "source_token_ids", (HostileKey("unsupported"),))
    try:
        with Scope(profile=profile()):
            with patch.object(identity.CandidateProvenanceV1, "__post_init__") as member, \
                 patch.object(identity.CandidateRecordV1, "__post_init__") as candidate:
                with expect(Code.INVALID_SHAPE):
                    identity.prepare_candidate_identities(deduplication_result=source)
            assert member.call_count == candidate.call_count == 0
    finally:
        object.__setattr__(method, "source_token_ids", previous)


def test_replay_last_member_mismatch_keeps_existing_identity_failure():
    prepared = identity.prepare_candidate_identities(
        deduplication_result=dedup(("pantry shop", "pantry outlet")),
    )
    prior = prepared.altered_candidates[-1]
    last = copy(prior.contributions[-1])
    object.__setattr__(last, "record_version", "changed")
    altered = copy(prior)
    object.__setattr__(altered, "contributions", (*prior.contributions[:-1], last))
    forged = copy(prepared)
    object.__setattr__(forged, "altered_candidates", (*prepared.altered_candidates[:-1], altered))
    error = "Identity preparation must equal its canonical upstream derivation."
    with pytest.raises(identity.CandidateIdentityIntegrityError, match=error):
        forged.__post_init__()
    with Scope(profile=profile()) as meter:
        with pytest.raises(identity.CandidateIdentityIntegrityError, match=error):
            forged.__post_init__()
        assert meter.state == "FAILED"
        assert meter.usage()["max_hash_calls"] == 5
