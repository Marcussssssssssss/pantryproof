"""Synthetic ownership integration; no production limits or D3 certificate."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
from contextvars import Context, copy_context
from dataclasses import fields, is_dataclass, replace
import decimal
from decimal import Decimal
from enum import Enum
import gc
import struct
import subprocess
import sys
import threading
import traceback
from unittest.mock import patch

import pytest

from pipeline.contracts import (
    OcrSourceToken, Point, ReceiptFieldName,
)
from pipeline.baseline_b3 import apply_b3
from pipeline.layout_b2 import extract_b2
from pipeline.proposed.adapter import adapt_b2_to_proposed
from pipeline.proposed.backend_observational_path import _execute_purchase_date_observational_graph_v0
from pipeline.proposed.candidate_limiting import CandidateLimitingConfigurationV0
from pipeline.proposed.candidate_ranking import CandidateRankingConfigurationV0, EditSimilarityAuditV0
from pipeline.proposed.contracts import CandidateSourceKind, to_deterministic_json
from pipeline.proposed.feature_construction import construct_purchase_date_features_v0
from pipeline.proposed.hard_constraint_contracts_v2 import constraint_result_v2_to_json
from pipeline.proposed.native_confidence_recipe_v1 import NativeConfidenceProfileV1
import pipeline.proposed.bounded_numeric_ingress_v1 as ingress
import pipeline.proposed.owned_numeric_producer_v1 as owned_module
from pipeline.proposed.owned_numeric_producer_v1 import (
    OwnedNumericProfileV1 as Profile, OwnedNumericScopeV1 as Scope,
    OwnedNumericErrorV1 as Error, OwnedNumericErrorCodeV1 as Code,
    configure_owned_numeric_registry_capacity_v1 as configure_registry,
    current_owned_numeric_scope_v1,
)
from pipeline.proposed.purchase_date_calendar_validity import PURCHASE_DATE_GRAMMAR_REFERENCE
from pipeline.proposed.suspicion import ConfidenceRuleV0, detect_suspicion
from test_proposed_hard_constraint_operands import _LayoutCandidateFixture
import test_proposed_backend_integration as backend_integration_fixtures
import test_proposed_backend_observational_path as backend_observational_fixtures


def profile(**changes):
    # Explicit experimental inputs only, not operational defaults.
    native = NativeConfidenceProfileV1(
        max_native_int_bits=64, max_native_text_chars=65,
        max_coefficient_digits=64, max_quantum_exponent_magnitude=340,
        max_attempts=256, max_work_units=1000000, max_live_text_chars=100000,
        max_live_digit_cells=100000, max_live_int_format_limb_cells=1024,
        max_live_binary_bytes=4096, max_registry_entries=128,
        max_source_anchors=128, max_retained_int_bits=8192,
    )
    values = dict(
        max_coefficient_digits=64, max_exponent_magnitude=340,
        max_recipe_constructions=4096, max_recipe_work_units=1000000,
        max_registry_entries=4096, max_owner_work_units=10000000,
        max_divisions=1024, max_ratio_int_bits=64, max_source_id_codepoints=256,
        native_confidence_profile=native,
    )
    values.update(changes)
    return Profile(**values)


def _rg02_recipe(owner):
    return owner.construct_decimal(sign=1, coefficient="0", quantum_exponent=-3)


def _rg02_owner(entries, *, work=10000, ocr_sources=(), extractor_sources=()):
    return Scope(profile=profile(max_registry_entries=entries, max_owner_work_units=work),
                 ocr_sources=ocr_sources, extractor_sources=extractor_sources)


def _rg02_legacy():
    owner = _rg02_owner(2)
    with owner:
        assert owner.require_owned(owner.one) is owner.one
        assert owner.inspect_capacity_v1().bounded_registry is None
    with expect_code(Code.SCOPE_INVALID):
        configure_registry(5)


def _rg02_configuration():
    class IntSubclass(int):
        pass

    for value in (0, -1, True, IntSubclass(5), 1.0, None, sys.maxsize + 1):
        with expect_code(Code.PROFILE_INVALID):
            configure_registry(value)
    # Construction alone does not select legacy.
    owner = _rg02_owner(2)
    configure_registry(2)
    with expect_code(Code.SCOPE_INVALID):
        configure_registry(2)
    with expect_code(Code.SCOPE_INVALID):
        configure_registry(6)
    with owner:
        assert owner.inspect_capacity_v1().bounded_registry.process_capacity == 2
    with expect_code(Code.SCOPE_INVALID):
        configure_registry(2)


def _rg02_configuration_failure():
    for failure in (RuntimeError("private text"), MemoryError()):
        with patch.object(owned_module, "_RegistrySlot", side_effect=failure):
            if type(failure) is MemoryError:
                with pytest.raises(MemoryError):
                    configure_registry(3)
            else:
                with expect_code(Code.CONTROLLED_OPERATION_FAILED) as caught:
                    configure_registry(3)
                assert caught.value.__context__ is None
    configure_registry(5)
    with _rg02_owner(2) as owner:
        assert owner.inspect_capacity_v1().bounded_registry.process_capacity == 5


def _rg02_configuration_race():
    started, finish = threading.Event(), threading.Event()
    build = owned_module._BoundedRegistry

    def pause(capacity):
        started.set()
        assert finish.wait(10)
        return build(capacity)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with patch.object(owned_module, "_BoundedRegistry", side_effect=pause):
            configured = pool.submit(configure_registry, 5)
            try:
                assert started.wait(10)
                contender = _rg02_owner(2)
                with expect_code(Code.SCOPE_INVALID):
                    with contender:
                        pytest.fail("partially configured owner")
                with expect_code(Code.SCOPE_INVALID):
                    configure_registry(9)
            finally:
                finish.set()
            configured.result(timeout=10)
    assert contender.state == "ABORTED"
    with expect_code(Code.SCOPE_INVALID):
        contender.__enter__()
    with _rg02_owner(2) as owner:
        assert owner.inspect_capacity_v1().bounded_registry.process_capacity == 5


def _rg02_legacy_wins_race():
    started, finish = threading.Event(), threading.Event()
    context = owned_module._arithmetic_context

    def pause():
        started.set()
        assert finish.wait(10)
        return context()

    def enter():
        with _rg02_owner(2) as owner:
            assert owner.inspect_capacity_v1().bounded_registry is None

    with ThreadPoolExecutor(max_workers=1) as pool:
        with patch.object(owned_module, "_arithmetic_context", side_effect=pause):
            result = pool.submit(enter)
            try:
                assert started.wait(10)
                with expect_code(Code.SCOPE_INVALID):
                    configure_registry(5)
            finally:
                finish.set()
            result.result(timeout=10)


def _rg02_local_vs_global_limits():
    configure_registry(5)
    with patch.object(owned_module._BoundedRegistry, "reserve") as reserve:
        with expect_code(Code.REGISTRY_CAPACITY_EXCEEDED):
            _rg02_owner(6, work=1).__enter__()
        reserve.assert_not_called()
    too_small = _rg02_owner(1)
    with expect_code(Code.REPRESENTATION_LIMIT):
        too_small.__enter__()
    assert too_small.constructions == 1 and too_small.registry_size == 0
    with _rg02_owner(5) as owner:
        assert owner.registry_size == 2


def _rg02_threads():
    configure_registry(5)
    release_a, release_c = threading.Event(), threading.Event()
    a_ready, c_ready = threading.Event(), threading.Event()
    values = {}

    def hold(label, count, ready, release):
        with _rg02_owner(count) as owner:
            values[label] = owner.one
            assert owner.require_owned(values[label]) is values[label]
            ready.set()
            assert release.wait(10)
            assert owner.require_owned(values[label]) is values[label]

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(hold, "a", 3, a_ready, release_a)
        try:
            assert a_ready.wait(10)
            refused = _rg02_owner(3)
            with patch.object(owned_module, "_arithmetic_context", side_effect=AssertionError) as initialize:
                with expect_code(Code.REGISTRY_CAPACITY_EXCEEDED):
                    refused.__enter__()
                initialize.assert_not_called()
            assert refused.state == "ABORTED" and refused.constructions == 0
            c = pool.submit(hold, "c", 2, c_ready, release_c)
            assert c_ready.wait(10)
            assert values["a"] == values["c"] and values["a"] is not values["c"]
            release_a.set()
            a.result(timeout=10)
            with expect_code(Code.SCOPE_INVALID):
                refused.__enter__()
            with _rg02_owner(3) as later:
                with expect_code(Code.UNREGISTERED_DECIMAL):
                    later.require_owned(values["a"])
            with _rg02_owner(3) as later:
                with expect_code(Code.FOREIGN_SCOPE):
                    later.require_owned(values["c"])
            release_c.set()
            c.result(timeout=10)
        finally:
            release_a.set()
            release_c.set()


def _rg02_atomic_contenders():
    configure_registry(5)
    start, reported = threading.Barrier(2), threading.Barrier(2)

    def compete():
        owner = _rg02_owner(3)
        start.wait(timeout=10)
        try:
            with owner:
                reported.wait(timeout=10)
                return "admitted"
        except Error as error:
            assert error.code is Code.REGISTRY_CAPACITY_EXCEEDED
            assert owner.state == "ABORTED" and owner.constructions == 0
            reported.wait(timeout=10)
            return "refused"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(compete) for _ in range(2)]
        assert sorted(job.result(timeout=15) for job in results) == ["admitted", "refused"]


def _rg02_tasks():
    configure_registry(5)

    async def exercise():
        first, second = asyncio.Event(), asyncio.Event()
        values = []

        async def a():
            with _rg02_owner(3) as owner:
                values.append(owner.one)
                first.set()
                await second.wait()
                assert owner.require_owned(values[0]) is values[0]

                async def inherited():
                    with expect_code(Code.FOREIGN_SCOPE):
                        owner.require_owned(values[0])
                    with expect_code(Code.SCOPE_INVALID):
                        _rg02_owner(2).__enter__()

                await asyncio.create_task(inherited())

        async def b():
            await first.wait()
            try:
                with _rg02_owner(2) as owner:
                    assert owner.require_owned(owner.one) is owner.one
                    with expect_code(Code.FOREIGN_SCOPE):
                        owner.require_owned(values[0])
            finally:
                second.set()

        await asyncio.wait_for(asyncio.gather(a(), b()), timeout=10)

    asyncio.run(exercise())


def _rg02_numeric_identity():
    configure_registry(8)
    a, _, f = cr01_sources()
    ocr, extraction = a.raw_confidence, f.confidence

    class NoLegacyAccess:
        def __getattribute__(self, name):
            raise AssertionError(name)

        def __setitem__(self, key, value):
            pytest.fail("legacy publication")

    with patch.object(owned_module, "_OWNERS", NoLegacyAccess()):
        with _rg02_owner(8, ocr_sources=(a,), extractor_sources=(f,)) as owner:
            values = (_rg02_recipe(owner),
                      owner.confidence(value=ocr, source_id=a.token_id),
                      owner.confidence(value=extraction, source_id=f.field_id),
                      owner.divide_ratio(numerator=1, denominator=2))
            assert tuple(value.as_tuple() for value in values) == (
                (1, (0,), -3), (0, (4,), -1), (0, (8,), -1), (0, (5,), -1))
            assert a.raw_confidence is ocr and f.confidence is extraction
            assert all(owner.require_owned(value) is value for value in values)
            assert owner.registry_size == 8 and owner.inspect_capacity_v1().owner_constructions == 8
            assert values[3] == Decimal("0.5") and values[3] is not Decimal("0.5")
            with expect_code(Code.UNREGISTERED_DECIMAL):
                owner.require_owned(Decimal("0.5"))
        with _rg02_owner(2, ocr_sources=(a,)) as owner:
            with expect_code(Code.SOURCE_BINDING_ERROR):
                owner.confidence(value=0.41, source_id=a.token_id)


def _rg02_reservation_fault():
    configure_registry(5)
    bind = owned_module._RegistrySlot.reserve
    touched = []

    def fail_after_two(slot, reservation):
        bind(slot, reservation)
        touched.append(slot)
        if len(touched) == 2:
            raise RuntimeError("private text")

    owner = _rg02_owner(3)
    with patch.object(owned_module._RegistrySlot, "reserve", fail_after_two):
        with patch.object(owned_module, "_arithmetic_context", side_effect=AssertionError) as initialize:
            with expect_code(Code.CONTROLLED_OPERATION_FAILED) as caught:
                owner.__enter__()
            initialize.assert_not_called()
    assert caught.value.__context__ is None and owner.state == "ABORTED"
    assert len(touched) == 2 and all(slot.reservation is None for slot in touched)
    with _rg02_owner(5) as later:
        assert later.require_owned(later.one) is later.one


def _rg02_publication_fault():
    configure_registry(5)
    publish = owned_module._BoundedRegistry.publish
    with _rg02_owner(3) as owner:
        val = owner.one

        def after_write(registry, reservation, key):
            publish(registry, reservation, key)
            raise RuntimeError("private text")

        with patch.object(owned_module._BoundedRegistry, "publish", after_write):
            with expect_code(Code.CONTROLLED_OPERATION_FAILED) as caught:
                _rg02_recipe(owner)
        assert owner.constructions == 2 and owner.registry_size == 0
        assert caught.value.__context__ is None
    with _rg02_owner(3) as later:
        with expect_code(Code.UNREGISTERED_DECIMAL):
            later.require_owned(val)


def _rg02_constructor_fault():
    configure_registry(5)
    with _rg02_owner(3) as owner:
        with patch.object(ingress.IngressContextV1, "construct_decimal", side_effect=RuntimeError):
            with patch.object(owned_module._BoundedRegistry, "publish") as publish:
                with expect_code(Code.CONTROLLED_OPERATION_FAILED):
                    _rg02_recipe(owner)
                publish.assert_not_called()
    assert owner.state == "ABORTED" and owner.registry_size == 0
    with _rg02_owner(5) as later:
        assert later.registry_size == 2


def _rg02_cancelled_native_conversion():
    configure_registry(5)
    source = token(0.91)
    owner = _rg02_owner(5, ocr_sources=(source,))
    with owner:
        earlier = owner.one
        with patch.object(owned_module.NativeConfidenceScopeV1, "convert_ocr_confidence",
                          side_effect=asyncio.CancelledError):
            with patch.object(owned_module._BoundedRegistry, "publish") as publish:
                with pytest.raises(asyncio.CancelledError):
                    owner.confidence(value=source.raw_confidence, source_id=source.token_id)
                publish.assert_not_called()
    assert owner.state == "ABORTED" and current_owned_numeric_scope_v1() is None
    with _rg02_owner(5) as later:
        with expect_code(Code.UNREGISTERED_DECIMAL):
            later.require_owned(earlier)


def _rg02_ratio_prefix():
    configure_registry(5)
    # m=K=5: 40 entry, 16 constant work, 78**2 ratio work, then
    # eight per operand. Leave five of the six final publication units.
    expected_work = 40 + 16 + 6084 + 16
    owner = _rg02_owner(5, work=expected_work + 5)
    with owner:
        class ContextWithoutDivision:
            def divide(self, *args):
                pytest.fail("underfunded ratio reached division")

        with patch.object(owned_module, "_arithmetic_context", return_value=ContextWithoutDivision()):
            with expect_code(Code.WORK_BUDGET_EXHAUSTED):
                owner.divide_ratio(numerator=1, denominator=2)
        assert owner.division_calls == 1 and owner.constructions == 4
        assert owner.work_units == expected_work
        assert owner.registry_size == 0
    with _rg02_owner(5) as replacement:
        assert replacement.registry_size == 2


def _rg02_long_prefix():
    configure_registry(32)
    # 256 setup/cleanup, 31 * 35 for published one-digit recipes,
    # then only 34 of the 35 total units needed for the last publication.
    with _rg02_owner(32, work=1375) as owner:
        values = [_rg02_recipe(owner) for _ in range(29)]
        assert len({id(value) for value in values}) == 29
        cap = owner.inspect_capacity_v1()
        assert cap.owner_registry.used == 31 and cap.owner_work.remaining == 34
        assert cap.bounded_registry.work_reserved == 256 + 31 * 33
        with patch.object(ingress.IngressContextV1, "construct_decimal") as make:
            with expect_code(Code.WORK_BUDGET_EXHAUSTED):
                _rg02_recipe(owner)
            make.assert_not_called()
        assert owner.constructions == 31 and owner.state == "ABORTED"
    with _rg02_owner(32) as next_owner:
        with expect_code(Code.UNREGISTERED_DECIMAL):
            next_owner.require_owned(values[-1])


def _rg02_quarantine():
    configure_registry(5)
    clear = owned_module._RegistrySlot.clear
    cleared = []

    def interrupted_clear(slot):
        clear(slot)
        cleared.append(slot)
        raise RuntimeError("interrupted")

    retired = _rg02_owner(3)
    with expect_code(Code.CONTROLLED_OPERATION_FAILED):
        with retired:
            old = retired.one
            with patch.object(owned_module._RegistrySlot, "clear", interrupted_clear):
                retired.close()
    assert len(cleared) == 1
    assert current_owned_numeric_scope_v1() is None and retired.registry_size == 0
    registry = owned_module._REGISTRY_MODE
    assert registry.find_owner(id(old)) is None
    assert sum(slot.reservation is not None for slot in registry.slots) == 2
    failed = _rg02_owner(3)
    with patch.object(owned_module._RegistrySlot, "clear", interrupted_clear):
        with expect_code(Code.CONTROLLED_OPERATION_FAILED):
            failed.__enter__()
    assert failed.state == "ABORTED" and retired.state == "ABORTED"
    with _rg02_owner(5) as later:
        assert later.registry_size == 2


def _rg02_abandoned():
    configure_registry(3)

    def start_without_exit():
        abandoned = _rg02_owner(3)
        abandoned.__enter__()
        return abandoned.one

    # The disposable Context and its token form a cycle. Collection proves
    # only that this owner has expired, then the scan itself reclaims its slots.
    old = Context().run(start_without_exit)
    gc.collect()
    registry = owned_module._REGISTRY_MODE
    assert all(slot.reservation.owner() is None for slot in registry.slots)
    assert registry.find_owner(id(old)) is None
    assert sum(slot.reservation is not None for slot in registry.slots) == 3
    with _rg02_owner(3) as later:
        with expect_code(Code.UNREGISTERED_DECIMAL):
            later.require_owned(old)


def _rg02_reentry():
    configure_registry(5)
    with _rg02_owner(3) as owner:
        publish = owned_module._BoundedRegistry.publish

        def try_reentry(registry, reservation, key):
            with expect_code(Code.SCOPE_INVALID):
                owner.close()
            with expect_code(Code.SCOPE_INVALID):
                _rg02_recipe(owner)
            with expect_code(Code.SCOPE_INVALID):
                owner.inspect_capacity_v1()
            publish(registry, reservation, key)

        with patch.object(owned_module._BoundedRegistry, "publish", try_reentry):
            assert _rg02_recipe(owner).is_signed()
        assert owner.constructions == 3


def _rg02_costs(boundary):
    configure_registry(5)
    # Independent oracle: K=5, m=3 -> 30 for global scans and retirement,
    # 6 local setup/clear, 12 for two constant publications, 4 for recipes.
    entry = 52
    extra_recipe, local_lookup, foreign_lookup = 8, 4, 9
    phase, delta = boundary.rsplit("_", 1)
    delta = int(delta)
    if phase == "admission":
        owner = _rg02_owner(3, work=36 + delta)
        with patch.object(owned_module._BoundedRegistry, "reserve",
                          autospec=True, side_effect=owned_module._BoundedRegistry.reserve) as reserve:
            with expect_code(Code.WORK_BUDGET_EXHAUSTED):
                owner.__enter__()
            assert reserve.call_count == int(delta >= 0)
        assert owner.constructions == 0
        return
    increment = {"publish": extra_recipe, "local": local_lookup, "foreign": foreign_lookup}[phase]
    with _rg02_owner(3, work=entry + increment + delta) as owner:
        initial = owner.inspect_capacity_v1()
        assert initial.owner_work.used == 52 and initial.bounded_registry.work_reserved == 48
        if phase == "publish":
            with patch.object(ingress.IngressContextV1, "construct_decimal",
                              autospec=True, side_effect=ingress.IngressContextV1.construct_decimal) as make:
                if delta < 0:
                    with expect_code(Code.WORK_BUDGET_EXHAUSTED):
                        _rg02_recipe(owner)
                    make.assert_not_called()
                else:
                    assert _rg02_recipe(owner).as_tuple() == (1, (0,), -3)
                    make.assert_called_once()
                    assert owner.inspect_capacity_v1().bounded_registry.work_reserved == 54
        elif phase == "local":
            if delta < 0:
                with expect_code(Code.WORK_BUDGET_EXHAUSTED):
                    owner.require_owned(owner.one)
            else:
                assert owner.require_owned(owner.one) is owner.one
                assert owner.inspect_capacity_v1().bounded_registry.work_reserved == 51
        else:
            with patch.object(owned_module._BoundedRegistry, "find_owner",
                              autospec=True, side_effect=owned_module._BoundedRegistry.find_owner) as lookup:
                code = Code.WORK_BUDGET_EXHAUSTED if delta < 0 else Code.UNREGISTERED_DECIMAL
                with expect_code(code):
                    owner.require_owned(Decimal("1"))
                assert lookup.call_count == int(delta >= 0)
        assert owner.work_units <= entry + increment + delta


@pytest.mark.parametrize("name", [
    "legacy", "configuration", "configuration_failure", "configuration_race", "legacy_wins_race",
    "local_vs_global_limits", "threads",
    "atomic_contenders", "tasks", "numeric_identity", "reservation_fault", "publication_fault",
    "constructor_fault", "cancelled_native_conversion", "ratio_prefix", "long_prefix", "quarantine",
    "abandoned", "reentry",
    *(f"costs:{phase}_{delta}" for phase in ("admission", "publish", "local", "foreign")
      for delta in (-1, 0, 1)),
])
def test_rg02_in_fresh_process(name):
    _run_owner_case_in_fresh_process("rg02", name)


def _run_owner_case_in_fresh_process(group, name):
    script = (
        "import pathlib, runpy, sys\n"
        "file, group, case = sys.argv[1:]\n"
        "sys.path.insert(0, str(pathlib.Path(file).resolve().parent))\n"
        "name, sep, arg = case.partition(':')\n"
        "runpy.run_path(file)['_' + group + '_' + name](*([arg] if sep else []))\n"
    )
    run = subprocess.run([sys.executable, "-B", "-c", script, __file__, group, name],
                         capture_output=True, text=True, timeout=40)
    assert run.returncode == 0, run.stdout + run.stderr


def token(value=0.91, name="t"):
    return OcrSourceToken("r", name, "synthetic", (Point(0, 0), Point(1, 0), Point(0, 1)), value)


def scope(value=0.91, **changes):
    source = token(value)
    return Scope(profile=profile(**changes), ocr_sources=(source,), extractor_sources=()), source


def expect_code(code):
    return pytest.raises(Error, match="^" + code.value + "$", check=lambda error: error.code is code)


def atom(value):
    if type(value) is Decimal:
        t = value.as_tuple()
        return ("Decimal", t.sign, t.digits, t.exponent)
    if type(value) is float:
        return ("binary64", struct.pack(">d", value).hex())
    if isinstance(value, Enum):
        return value.value
    if type(value) is tuple:
        return tuple(atom(x) for x in value)
    return value


def census(result, owner):
    seen, active, decimals = set(), set(), {}
    visits = 0
    def walk(value, depth=0):
        nonlocal visits
        visits += 1
        assert visits < 20000 and depth < 64
        if type(value) is Decimal:
            assert owner.require_owned(value) is value
            # Only examine representations after genuine ownership admission.
            t = value.as_tuple()
            assert len(t.digits) <= 64 and abs(t.exponent) <= 340
            decimals[id(value)] = value
        elif is_dataclass(value) or type(value) is tuple:
            key = id(value)
            assert key not in active
            if key in seen:
                return
            seen.add(key)
            active.add(key)
            if type(value) is tuple:
                for child in value:
                    walk(child, depth + 1)
            else:
                for item in fields(value):
                    walk(getattr(value, item.name), depth + 1)
            active.remove(key)
    walk(result)
    return len(decimals)


class TinyFixture(_LayoutCandidateFixture):
    def __init__(self, confidence=0.91):
        super().__init__("backend-integration-receipt", (
            ("store", "PANTRYPROOF TEST MART", 20, 0, 180),
            ("date", "DATE: 14/10/2026", 10, 20, 165),
            ("item", "MILK 2 5.50 11.00", 10, 45, 260),
            ("total", "TOTAL 11.00", 170, 80, 155),
        ))
        self.confidence = confidence

    def token(self, token_id, *args, **kwargs):
        original = super().token(token_id, *args, **kwargs)
        return replace(original, raw_confidence=self.confidence) if token_id == "date" else original


def build_graph(*, selected, confidence=0.91, values=("2026-10-15",), all_ineligible=False):
    fixture = TinyFixture(confidence)
    if all_ineligible:
        # Graph-level synthetic EXTRACTED original, not native B2 discovery of
        # an invalid date. Real constructors preserve the audit distinction.
        source = fixture.evidence()
        b2 = extract_b2(source)
        original = replace(b2.receipt_output.purchase_date, value="31/02/2026")
        b2 = replace(b2, receipt_output=replace(b2.receipt_output, purchase_date=original))
        adapter = adapt_b2_to_proposed(b2, apply_b3(b2))
        method = next(x for x in adapter.method_ready_fields if x.field_name is ReceiptFieldName.PURCHASE_DATE)
    else:
        adapter, method = fixture.adapter_and_method(ReceiptFieldName.PURCHASE_DATE)
    seeds = tuple(fixture.seed(method, suffix=f"owned-{i}",
                              source_kind=CandidateSourceKind.GENERIC_NORMALIZATION,
                              proposed_value=value) for i, value in enumerate(values))
    adapter, method = fixture.with_seeds(adapter, method, seeds)
    output = adapter.original_b2_result.receipt_output
    source = output.source_evidence
    source_fields = (output.store_name, output.purchase_date,
                     *(f for row in output.items for f in row.fields), output.receipt_total)
    # Reuse the existing synthetic context specification. This independent
    # legacy setup is not claimed as an owned invocation or stage-count proof.
    template = backend_integration_fixtures.ProposedBackendIntegrationTests.suspicion(method)
    owner = Scope(profile=profile(), ocr_sources=source.tokens, extractor_sources=source_fields) if selected else None
    with owner if selected else nullcontext():
        if selected:
            def rule(old):
                return ConfidenceRuleV0(
                    rule_id=old.rule_id, score_source=old.score_source, aggregation=old.aggregation,
                    threshold=owner.construct_decimal(sign=0, coefficient="50", quantum_exponent=-2),
                    domain_minimum=owner.construct_decimal(sign=0, coefficient="0", quantum_exponent=-2),
                    domain_maximum=owner.construct_decimal(sign=0, coefficient="100", quantum_exponent=-2),
                )
            config = replace(template.configuration,
                             ocr_confidence_rule=rule(template.configuration.ocr_confidence_rule),
                             extractor_confidence_rule=rule(template.configuration.extractor_confidence_rule))
            suspicion = detect_suspicion(method, template.context, config)
        else:
            suspicion = template
        theta = suspicion.theta_a_ref
        audit, results = _execute_purchase_date_observational_graph_v0(
            adapter_result=adapter, suspicion_result=suspicion,
            ranking_configuration=CandidateRankingConfigurationV0(theta_a_ref=theta),
            limiting_configuration=CandidateLimitingConfigurationV0(
                theta_a_ref=theta, candidate_limit=3, fixture_reference="synthetic:owned-numeric-s01"),
            rule_profile_reference=backend_observational_fixtures.ProposedBackendObservationalPathTests.profile(theta),
            grammar_reference=PURCHASE_DATE_GRAMMAR_REFERENCE,
        )
        result = construct_purchase_date_features_v0(operand_audit=audit, constraint_results=results)
        result.__post_init__()
        c0 = audit.candidate_audits[0].candidate
        assert c0.value == method.original_value
        assert audit.hard_constraint_input.adapter_result is adapter
        for candidate_audit, constraint in zip(audit.candidate_audits, results, strict=True):
            assert constraint.candidate is candidate_audit.candidate and constraint.c0_candidate is c0
            assert all(x.candidate is constraint.candidate and x.c0_candidate is c0 for x in constraint.rule_outcomes)
        for vector in result.candidate_features:
            assert vector.operand_audit is audit and vector.candidate is vector.candidate_audit.candidate
            assert vector.constraint_result.candidate is vector.candidate
        ranking = audit.hard_constraint_input.finalization_result.limit_result.ranking_result
        snapshot = (
            tuple(to_deterministic_json(x.candidate) for x in audit.candidate_audits),
            tuple(constraint_result_v2_to_json(x) for x in results),
            atom(result.input_readiness._primitive_observation),
            tuple(x.value for x in suspicion.reasons),
            tuple(atom(x) for r in (suspicion.configuration.ocr_confidence_rule,
                                   suspicion.configuration.extractor_confidence_rule)
                  for x in (r.threshold, r.domain_minimum, r.domain_maximum)),
            tuple(atom(x.value) for observation in (suspicion.ocr_confidence, suspicion.extractor_confidence) for x in observation.evidence),
            tuple((x.identity.candidate_id, atom(x.similarity.decimal_value)) for x in ranking.ranked_candidates),
            tuple((v.candidate.candidate_id, tuple((s.slot.value, atom(s.value), s.availability.value,
                                                   atom(s.reason), s.provenance_references) for s in v.slot_values))
                  for v in result.candidate_features),
        )
        owned_count = census(result, owner) if selected else None
        stats = (owner.constructions, owner.division_calls, owner.work_units) if selected else None
    if selected:
        assert owner.registry_size == 0 and owner.state == "CLOSED"
    return snapshot, owned_count, stats, len(result.candidate_features)


@pytest.mark.parametrize("confidence", [0.91, None, 0.0, -0.0, 1e-7])
def test_complete_graph_differential_and_ownership(confidence):
    legacy = build_graph(selected=False, confidence=confidence)
    actual = build_graph(selected=True, confidence=confidence)
    assert actual[0] == legacy[0]
    assert actual[1] == (8 if confidence is None else 11)
    assert actual[2][0] > 0 and actual[3] == 2


@pytest.mark.parametrize("all_ineligible,values,eligible", [
    (False, ("31/02/2026", "10/11/2026"), 1),
    (True, ("30/02/2026", "10/11/2026"), 0),
])
def test_mixed_and_all_ineligible_graphs(all_ineligible, values, eligible):
    legacy = build_graph(selected=False, values=values, all_ineligible=all_ineligible)
    actual = build_graph(selected=True, values=values, all_ineligible=all_ineligible)
    assert actual[0] == legacy[0] and actual[1] > 0 and actual[3] == eligible


def test_ambient_context_preserves_exact_graph_representation():
    expected = build_graph(selected=False)[0]
    with decimal.localcontext() as context:
        context.prec = 2
        context.rounding = decimal.ROUND_DOWN
        assert build_graph(selected=True)[0] == expected


@pytest.mark.parametrize("value,expected", [
    (0, (0, (0,), 0)), (0.0, (0, (0,), -1)), (-0.0, (1, (0,), -1)),
    (0.91, (0, (9, 1), -2)), (1e-7, (0, (1,), -7)),
    (5e-324, (0, (5,), -324)), (None, None),
])
def test_independent_native_representation_oracles(value, expected):
    owner, source = scope(value)
    with owner:
        actual = owner.confidence(value=source.raw_confidence, source_id=source.token_id)
        assert (None if actual is None else actual.as_tuple()) == expected
        if actual is not None:
            assert owner.require_owned(actual) is actual


def test_recipe_and_derived_independent_oracles():
    owner, _ = scope()
    with owner:
        assert owner.construct_decimal(sign=1, coefficient="0", quantum_exponent=-3).as_tuple() == (1, (0,), -3)
        assert owner.construct_decimal(sign=0, coefficient="100", quantum_exponent=-2).as_tuple() == (0, (1, 0, 0), -2)
        third = owner.divide_ratio(numerator=1, denominator=3)
        assert third.as_tuple() == (0, (3,) * 34, -34)
        assert owner.require_owned(third) is third


@pytest.mark.parametrize("name", [f.name for f in fields(Profile) if f.name != "native_confidence_profile"])
@pytest.mark.parametrize("bad", [True, 0, -1, 2**31, "1"])
def test_profile_limits_are_exact_positive_integers(name, bad):
    with expect_code(Code.PROFILE_INVALID):
        profile(**{name: bad})


@pytest.mark.parametrize("digits", [63, 64])
def test_coefficient_below_equal(digits):
    owner, _ = scope()
    with owner:
        assert len(owner.construct_decimal(sign=0, coefficient="1" * digits, quantum_exponent=0).as_tuple().digits) == digits


def test_coefficient_over_rejects_before_construction_and_aborts():
    owner, _ = scope()
    with owner:
        with patch.object(ingress, "Decimal", side_effect=AssertionError("forbidden")) as make:
            with expect_code(Code.REPRESENTATION_LIMIT):
                owner.construct_decimal(sign=0, coefficient="1" * 65, quantum_exponent=0)
            assert make.call_count == 0
        assert owner.state == "ABORTED" and owner.registry_size == 0
        with expect_code(Code.SCOPE_CLOSED):
            current_owned_numeric_scope_v1()


@pytest.mark.parametrize("quantum", [-340, -339, 339, 340])
def test_quantum_below_equal(quantum):
    owner, _ = scope()
    with owner:
        assert owner.construct_decimal(sign=0, coefficient="1", quantum_exponent=quantum).as_tuple().exponent == quantum


@pytest.mark.parametrize("quantum", [-341, 341])
def test_quantum_over_rejects_before_construction(quantum):
    owner, _ = scope()
    with owner:
        with patch.object(ingress, "Decimal", side_effect=AssertionError("forbidden")) as make:
            with expect_code(Code.INVALID_NUMERIC_VALUE):
                owner.construct_decimal(sign=0, coefficient="1", quantum_exponent=quantum)
            assert make.call_count == 0


@pytest.mark.parametrize("numerator,denominator,code", [
    (True, 3, Code.UNSUPPORTED_NUMERIC_TYPE), (1, 1 << 64, Code.REPRESENTATION_LIMIT),
    (-1, 3, Code.INVALID_NUMERIC_VALUE), (1, 0, Code.INVALID_NUMERIC_VALUE),
    (4, 3, Code.INVALID_NUMERIC_VALUE),
])
def test_ratio_inputs_fail_before_arithmetic(numerator, denominator, code):
    owner, _ = scope()
    with owner:
        with patch.object(owner, "construct_decimal", side_effect=AssertionError("forbidden")) as make:
            with expect_code(code):
                owner.divide_ratio(numerator=numerator, denominator=denominator)
            assert make.call_count == 0


def test_opaque_decimal_and_hostile_subclass_are_not_inspected():
    class HostileDecimal(Decimal):
        def as_tuple(self):
            raise AssertionError("inspection")
        def __str__(self):
            raise AssertionError("formatting")
        def __repr__(self):
            raise AssertionError("repr")
    for value, code in ((Decimal("1"), Code.UNREGISTERED_DECIMAL),
                        (HostileDecimal("1"), Code.UNSUPPORTED_NUMERIC_TYPE)):
        owner, _ = scope()
        with owner:
            with expect_code(code):
                owner.require_owned(value)


def test_configuration_rejects_opaque_before_comparison():
    owner, _ = scope()
    with owner:
        from pipeline.proposed.suspicion import ConfidenceAggregationV0
        with expect_code(Code.UNREGISTERED_DECIMAL):
            ConfidenceRuleV0(rule_id="r", score_source="synthetic",
                             aggregation=ConfidenceAggregationV0.DIRECT,
                             threshold=Decimal("0.5"), domain_minimum=owner.zero, domain_maximum=owner.one)


def test_rank_rejects_opaque_before_distance():
    owner, _ = scope()
    with owner:
        with patch("pipeline.proposed.candidate_ranking._reduced_similarity", side_effect=AssertionError("forbidden")) as distance:
            with expect_code(Code.UNREGISTERED_DECIMAL):
                EditSimilarityAuditV0("a", "b", 1, 1, 0, 1, Decimal("0"))
            assert distance.call_count == 0


def test_work_budget_before_division_and_no_legacy_fallback():
    owner, _ = scope(max_owner_work_units=100)
    with owner:
        with patch.object(owner, "construct_decimal", side_effect=AssertionError("forbidden")) as make:
            with expect_code(Code.WORK_BUDGET_EXHAUSTED):
                owner.divide_ratio(numerator=1, denominator=3)
            assert make.call_count == 0
        with expect_code(Code.SCOPE_CLOSED):
            current_owned_numeric_scope_v1()


def test_closed_scope_and_reentry():
    owner, _ = scope()
    with owner:
        value = owner.one
    assert owner.registry_size == 0 and current_owned_numeric_scope_v1() is None
    with expect_code(Code.SCOPE_CLOSED):
        owner.require_owned(value)
    with expect_code(Code.SCOPE_INVALID):
        owner.__enter__()


def test_foreign_live_owner_and_thread_isolation():
    ready, release = threading.Event(), threading.Event()
    shared = {}
    def producer():
        owner, _ = scope()
        with owner:
            shared["value"] = owner.one
            ready.set()
            assert release.wait(5)
            assert owner.require_owned(owner.one) is owner.one
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(producer)
        assert ready.wait(5)
        try:
            owner, _ = scope()
            with owner:
                with expect_code(Code.FOREIGN_SCOPE):
                    owner.require_owned(shared["value"])
        finally:
            release.set()
        future.result(timeout=5)


def test_copied_context_cannot_use_another_threads_scope():
    owner, _ = scope()
    with owner:
        context = copy_context()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(context.run, current_owned_numeric_scope_v1)
            with expect_code(Code.FOREIGN_SCOPE):
                future.result(timeout=5)
            with expect_code(Code.FOREIGN_SCOPE):
                pool.submit(context.run, owner.__exit__, None, None, None).result(timeout=5)
        assert owner.require_owned(owner.one) is owner.one


def test_changed_defaults_reject_scope_and_mid_scope_ratio():
    original = decimal.DefaultContext.copy()
    try:
        decimal.DefaultContext.traps[decimal.Inexact] = True
        owner, _ = scope()
        with expect_code(Code.CONTEXT_MISMATCH):
            with owner:
                pass
        assert current_owned_numeric_scope_v1() is None
    finally:
        decimal.DefaultContext.traps[decimal.Inexact] = original.traps[decimal.Inexact]
    owner, _ = scope()
    with owner:
        try:
            decimal.DefaultContext.clamp = 1
            with expect_code(Code.CONTEXT_MISMATCH):
                owner.divide_ratio(numerator=1, denominator=3)
        finally:
            decimal.DefaultContext.clamp = original.clamp


def test_unexpected_dependency_failure_has_safe_exception_chain():
    owner, _ = scope()
    with owner:
        original = ValueError("PRIVATE SYNTHETIC VALUE")
        original.add_note("PRIVATE SYNTHETIC NOTE")
        with patch.object(ingress, "Decimal", side_effect=original):
            with expect_code(Code.CONTROLLED_OPERATION_FAILED) as caught:
                owner.construct_decimal(sign=0, coefficient="1", quantum_exponent=0)
        error = caught.value
        assert error.__cause__ is None and error.__context__ is None
        assert "PRIVATE SYNTHETIC" not in "".join(traceback.format_exception(error))


def test_scope_cleanup_after_upstream_exception_and_repeated_independence():
    for _ in range(3):
        owner, _ = scope()
        with pytest.raises(LookupError):
            with owner:
                raise LookupError("synthetic")
        assert owner.state == "ABORTED" and owner.registry_size == 0
        assert current_owned_numeric_scope_v1() is None


def test_same_reference_alias_does_not_construct_again():
    owner, _ = scope()
    with owner:
        value = owner.one
        before = owner.constructions
        assert owner.require_owned(value) is value
        assert owner.require_owned(value) is value
        assert owner.constructions == before


@pytest.mark.parametrize("remaining", [1, 2])
def test_owner_work_exact_boundary(remaining):
    # Source name t: anchor charge 2; fixed zero and one charge 2 each.
    owner, _ = scope(max_owner_work_units=6 + remaining)
    with owner:
        if remaining == 1:
            with expect_code(Code.WORK_BUDGET_EXHAUSTED):
                owner.construct_decimal(sign=0, coefficient="2", quantum_exponent=0)
        else:
            owner.construct_decimal(sign=0, coefficient="2", quantum_exponent=0)
            assert owner.work_units == 8
            with expect_code(Code.WORK_BUDGET_EXHAUSTED):
                owner.require_owned(owner.one)


@pytest.mark.parametrize("cap", [2, 3])
def test_recipe_construction_boundary(cap):
    owner, _ = scope(max_recipe_constructions=cap)
    with owner:
        if cap == 3:
            owner.construct_decimal(sign=0, coefficient="2", quantum_exponent=0)
            assert owner.constructions == 3
        with expect_code(Code.REPRESENTATION_LIMIT):
            owner.construct_decimal(sign=0, coefficient="2", quantum_exponent=0)


@pytest.mark.parametrize("cap", [4, 5])
def test_recipe_work_boundary(cap):
    owner, _ = scope(max_recipe_work_units=cap)
    with owner:
        # Two fixed recipes consume four units in the unchanged helper.
        with expect_code(Code.WORK_BUDGET_EXHAUSTED):
            owner.construct_decimal(sign=0, coefficient="2", quantum_exponent=0)


def test_registry_capacity_precedes_creation():
    owner, _ = scope(max_registry_entries=2)
    with owner:
        assert owner.registry_size == 2
        with patch.object(ingress, "Decimal", side_effect=AssertionError("forbidden")) as make:
            with expect_code(Code.REPRESENTATION_LIMIT):
                owner.construct_decimal(sign=0, coefficient="2", quantum_exponent=0)
            assert make.call_count == 0


def test_division_capacity_and_representation_precede_operands():
    owner, _ = scope(max_divisions=1)
    with owner:
        owner.divide_ratio(numerator=1, denominator=3)
        with patch.object(owner, "construct_decimal", side_effect=AssertionError("forbidden")) as make:
            with expect_code(Code.WORK_BUDGET_EXHAUSTED):
                owner.divide_ratio(numerator=1, denominator=3)
            assert make.call_count == 0
    native = replace(profile().native_confidence_profile, max_coefficient_digits=33)
    owner, _ = scope(max_coefficient_digits=33, native_confidence_profile=native)
    with owner:
        with patch.object(owner, "construct_decimal", side_effect=AssertionError("forbidden")) as make:
            with expect_code(Code.REPRESENTATION_LIMIT):
                owner.divide_ratio(numerator=1, denominator=3)
            assert make.call_count == 0


@pytest.mark.parametrize("bad", [True, "0.5", Decimal("0.5"), float("inf"), float("nan")])
def test_native_anchor_rejects_unsupported_types_and_nonfinite_values(bad):
    # Genuine shared source records permit some wider values. Owned native
    # admission remains narrower and must run without rewriting those records.
    source = token()
    object.__setattr__(source, "raw_confidence", bad)
    owner = Scope(profile=profile(), ocr_sources=(source,), extractor_sources=())
    with pytest.raises(Error):
        with owner:
            pytest.fail("unsupported native anchor admitted")
    assert current_owned_numeric_scope_v1() is None and owner.registry_size == 0


def test_native_source_mutation_aborts_without_new_output():
    owner, source = scope()
    with owner:
        object.__setattr__(source, "raw_confidence", 0.5)
        with expect_code(Code.SOURCE_BINDING_ERROR):
            owner.confidence(value=source.raw_confidence, source_id=source.token_id)
        assert owner.registry_size == 0


def test_source_id_limit_and_duplicate_source_identifiers():
    for sources, expected in (((token(name="too-long"),), Code.REPRESENTATION_LIMIT),
                              ((token(), token()), Code.SOURCE_BINDING_ERROR)):
        owner = Scope(profile=profile(max_source_id_codepoints=1),
                      ocr_sources=sources, extractor_sources=())
        with expect_code(expected):
            with owner:
                pass
        assert current_owned_numeric_scope_v1() is None


def test_profile_snapshot_and_no_activation_at_construction():
    p = profile()
    owner = Scope(profile=p, ocr_sources=(), extractor_sources=())
    assert current_owned_numeric_scope_v1() is None and owner.registry_size == 0
    object.__setattr__(p, "max_owner_work_units", 1)
    object.__setattr__(p.native_confidence_profile, "max_attempts", 0)
    with owner:
        assert owner.divide_ratio(numerator=1, denominator=2).as_tuple() == (0, (5,), -1)


def test_nested_scope_rejection_does_not_close_original_scope():
    first, _ = scope()
    second, _ = scope()
    with first:
        with expect_code(Code.SCOPE_INVALID):
            second.__enter__()
        assert first.require_owned(first.one) is first.one
    second.close()


def test_async_task_cannot_inherit_active_scope_authority():
    async def run():
        owner, _ = scope()
        with owner:
            async def child():
                with expect_code(Code.FOREIGN_SCOPE):
                    current_owned_numeric_scope_v1()
            await asyncio.create_task(child())
            assert owner.require_owned(owner.one) is owner.one
    asyncio.run(run())


def test_error_constructor_has_closed_diagnostics():
    with pytest.raises(TypeError, match="^Invalid owned numeric error code.$"):
        Error("PRIVATE SOURCE")
    for code in Code:
        error = Error(code)
        assert str(error) == code.value and not isinstance(error, ValueError)


@pytest.mark.parametrize("numerator,denominator,expected", [
    (0, 3, (0, (0,), 0)), (1, 1, (0, (1,), 0)),
    (1, 2, (0, (5,), -1)), (7, 8, (0, (8, 7, 5), -3)),
])
def test_exact_ratio_representation_oracles(numerator, denominator, expected):
    owner, _ = scope()
    with owner:
        assert owner.divide_ratio(numerator=numerator, denominator=denominator).as_tuple() == expected


@pytest.mark.parametrize("bits", [63, 64])
def test_ratio_integer_width_below_equal(bits):
    owner, _ = scope()
    with owner:
        value = (1 << bits) - 1
        assert owner.divide_ratio(numerator=value, denominator=value).as_tuple() == (0, (1,), 0)


def test_owned_domain_failure_has_no_private_source_id():
    from pipeline.proposed.feature_construction import _decimal_confidence
    source = token(1.1, name="PRIVATE-SOURCE-ID")
    owner = Scope(profile=profile(), ocr_sources=(source,), extractor_sources=())
    with owner:
        with expect_code(Code.INVALID_NUMERIC_VALUE) as caught:
            _decimal_confidence(source.raw_confidence, source.token_id)
        assert owner.state == "ABORTED"
        assert "PRIVATE-SOURCE-ID" not in "".join(traceback.format_exception(caught.value))


def test_real_extractor_record_native_confidence_and_status_capture():
    from pipeline.contracts import StructuredField, FieldStatus
    field = StructuredField(field_id="f", receipt_id="r", field_name=ReceiptFieldName.STORE_NAME,
                            status=FieldStatus.EXTRACTED, value="synthetic", confidence=0.8,
                            source_token_ids=("t",))
    owner = Scope(profile=profile(), ocr_sources=(), extractor_sources=(field,))
    with owner:
        actual = owner.confidence(value=field.confidence, source_id=field.field_id)
        assert actual.as_tuple() == (0, (8,), -1)
        assert owner.require_owned(actual) is actual
        object.__setattr__(field, "status", FieldStatus.UNRESOLVED)
        with expect_code(Code.SOURCE_BINDING_ERROR):
            owner.confidence(value=field.confidence, source_id=field.field_id)


def test_no_scope_keeps_legacy_opaque_decimal_behavior():
    from pipeline.proposed.suspicion import _decimal_from_number
    from pipeline.proposed.feature_construction import _decimal_confidence
    value = Decimal("0.5000")
    assert current_owned_numeric_scope_v1() is None
    assert _decimal_from_number(value, "legacy") is value
    assert _decimal_confidence(value, "legacy") is value


@pytest.mark.parametrize("source_id,code", [
    ("NOT_REGISTERED", Code.SOURCE_BINDING_ERROR),
    ("t", Code.UNSUPPORTED_NUMERIC_TYPE),
])
def test_cr01_owned_constant_cannot_impersonate_confidence(source_id, code):
    owner, _ = scope()
    with owner:
        with expect_code(code):
            owner.confidence(value=owner.one, source_id=source_id)


def cr01_sources():
    from pipeline.contracts import StructuredField, FieldStatus
    a, b = token(0.4, "a"), token(0.7, "b")
    field = StructuredField(field_id="f", receipt_id="r", field_name=ReceiptFieldName.STORE_NAME,
                            status=FieldStatus.EXTRACTED, value="synthetic", confidence=0.8,
                            source_token_ids=("a",))
    return a, b, field


@pytest.mark.parametrize("purpose,target", [
    ("constant", "a"), ("ranking", "a"), ("converted_a", "a"),
    ("converted_a", "b"), ("converted_a", "f"), ("converted_field", "a"),
    ("legacy", "a"),
])
def test_cr01_no_decimal_purpose_can_be_recast_as_native_confidence(purpose, target):
    a, b, field = cr01_sources()
    owner = Scope(profile=profile(), ocr_sources=(a, b), extractor_sources=(field,))
    with owner:
        if purpose == "constant":
            value = owner.one
        elif purpose == "ranking":
            value = owner.divide_ratio(numerator=1, denominator=2)
        elif purpose == "converted_a":
            value = owner.confidence(value=a.raw_confidence, source_id=a.token_id)
        elif purpose == "converted_field":
            value = owner.confidence(value=field.confidence, source_id=field.field_id)
        else:
            value = Decimal("0.4")
        with patch.object(owner._native, "convert_ocr_confidence", side_effect=AssertionError("forbidden")) as ocr, \
             patch.object(owner._native, "convert_extractor_confidence", side_effect=AssertionError("forbidden")) as extractor:
            with expect_code(Code.UNSUPPORTED_NUMERIC_TYPE):
                owner.confidence(value=value, source_id=target)
            assert ocr.call_count == extractor.call_count == 0
        assert owner.state == "ABORTED" and owner.registry_size == 0
        with expect_code(Code.SCOPE_CLOSED):
            current_owned_numeric_scope_v1()


@pytest.mark.parametrize("kind,code", [
    ("wrong_type", Code.SOURCE_BINDING_ERROR),
    ("subclass", Code.SOURCE_BINDING_ERROR),
    ("unknown", Code.SOURCE_BINDING_ERROR),
    ("overlong", Code.REPRESENTATION_LIMIT),
])
def test_cr01_source_id_admission_precedes_decimal_rejection(kind, code):
    class HostileId(str):
        def __str__(self):
            raise AssertionError("coerced ID")
        def __hash__(self):
            raise AssertionError("hashed ID subclass")
    source_id = {"wrong_type": None, "subclass": HostileId("t"),
                 "unknown": "PRIVATE-NOT-REGISTERED", "overlong": "X" * 257}[kind]
    owner, _ = scope()
    with owner:
        with expect_code(code) as caught:
            owner.confidence(value=owner.one, source_id=source_id)
        assert "PRIVATE" not in "".join(traceback.format_exception(caught.value))
        assert caught.value.__cause__ is None and caught.value.__context__ is None


@pytest.mark.parametrize("value,expected", [
    (None, None), (0.0, (0, (0,), -1)), (-0.0, (1, (0,), -1)),
    (0.91, (0, (9, 1), -2)),
])
def test_cr01_repeated_original_native_conversion_preserves_source(value, expected):
    owner, source = scope(value)
    before = (source.token_id, source.original_text, source.polygon, source.raw_confidence)
    with owner:
        for _ in range(3):
            result = owner.confidence(value=source.raw_confidence, source_id=source.token_id)
            assert (None if result is None else result.as_tuple()) == expected
            if result is not None:
                assert owner.require_owned(result) is result
        assert owner.state == "OPEN"
    assert before == (source.token_id, source.original_text, source.polygon, source.raw_confidence)


@pytest.mark.parametrize("role", ["OCR", "EXTRACTOR"])
@pytest.mark.parametrize("mutation", ["owned_decimal", "equal_native_copy", "identifier"])
def test_cr01_capture_substitution_rejected_before_native_conversion(role, mutation):
    a, b, field = cr01_sources()
    owner = Scope(profile=profile(), ocr_sources=(a, b), extractor_sources=(field,))
    source = a if role == "OCR" else field
    id_name, value_name = ("token_id", "raw_confidence") if role == "OCR" else ("field_id", "confidence")
    identifier = getattr(source, id_name)
    with owner:
        if mutation == "identifier":
            object.__setattr__(source, id_name, "PRIVATE-REPLACED-ID")
        else:
            replacement = owner.one if mutation == "owned_decimal" else float(str(getattr(source, value_name)))
            assert replacement is not getattr(source, value_name)
            object.__setattr__(source, value_name, replacement)
        with patch.object(owner._native, "convert_ocr_confidence", side_effect=AssertionError("forbidden")) as ocr, \
             patch.object(owner._native, "convert_extractor_confidence", side_effect=AssertionError("forbidden")) as extractor:
            with expect_code(Code.SOURCE_BINDING_ERROR) as caught:
                owner.confidence(value=getattr(source, value_name), source_id=identifier)
            assert ocr.call_count == extractor.call_count == 0
        assert "PRIVATE" not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("role", ["OCR", "EXTRACTOR"])
def test_cr01_declared_source_role_cannot_be_swapped(role):
    a, _, field = cr01_sources()
    owner = Scope(profile=profile(), ocr_sources=(field,) if role == "OCR" else (),
                  extractor_sources=(a,) if role == "EXTRACTOR" else ())
    with expect_code(Code.SOURCE_BINDING_ERROR):
        with owner:
            pytest.fail("wrong source role admitted")
    assert current_owned_numeric_scope_v1() is None


def test_cr01_foreign_decimal_cannot_be_source_confidence():
    ready, release = threading.Event(), threading.Event()
    shared = {}
    def producer():
        owner, _ = scope()
        with owner:
            shared["value"] = owner.one
            ready.set()
            assert release.wait(5)
            assert owner.require_owned(shared["value"]) is shared["value"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(producer)
        assert ready.wait(5)
        try:
            owner, source = scope()
            with owner:
                with expect_code(Code.UNSUPPORTED_NUMERIC_TYPE):
                    owner.confidence(value=shared["value"], source_id=source.token_id)
        finally:
            release.set()
        future.result(timeout=5)


@pytest.mark.parametrize("state", ["CLOSED", "ABORTED"])
def test_cr01_confidence_rejects_closed_and_aborted_scopes(state):
    owner, source = scope()
    with owner:
        if state == "CLOSED":
            owner.close()
        else:
            with expect_code(Code.UNREGISTERED_DECIMAL):
                owner.require_owned(Decimal("0.91"))
        with expect_code(Code.SCOPE_CLOSED):
            owner.confidence(value=source.raw_confidence, source_id=source.token_id)


def test_capacity_snapshot_reports_exact_counters_without_numeric_work():
    owner, source = scope()
    with owner:
        before = owner.inspect_capacity_v1()
        with patch.object(ingress, "Decimal", side_effect=AssertionError("constructed")) as make:
            assert owner.inspect_capacity_v1() == before
            assert make.call_count == 0
        assert before.owner_work.used == 6  # ID charge 2 plus two one-digit recipes.
        assert before.owner_registry.used == before.owner_constructions == 2
        assert before.divisions.used == 0
        assert (before.recipe_constructions.used, before.recipe_work.used) == (2, 4)
        assert (before.native_source_anchors.used, before.native_live_binary.used) == (1, 8)
        assert (before.native_work.used, before.native_attempts.used) == (37, 0)
        assert before.native_retained_int_bits.used == 0
        ratio = owner.divide_ratio(numerator=1, denominator=3)
        first = owner.confidence(value=source.raw_confidence, source_id=source.token_id)
        second = owner.confidence(value=source.raw_confidence, source_id=source.token_id)
        result = owner.inspect_capacity_v1()
        assert first is not second and first.as_tuple() == second.as_tuple()
        assert ratio.as_tuple().exponent == -34
        assert result.profile is not before.profile
        assert result.profile.native_confidence_profile is not before.profile.native_confidence_profile
        assert result.owner_work.used == 6098  # 6 + 6084 + 4 + 2 + 2.
        assert result.owner_registry.used == result.owner_constructions == 7
        assert (result.recipe_constructions.used, result.recipe_work.used) == (4, 8)
        assert (result.divisions.used, result.native_attempts.used) == (1, 2)
        assert result.native_work.used == 361  # 37 + 160 + 164.
        assert result.native_registry.used == result.native_recipe_constructions.used == 2
        assert result.native_recipe_work.used == 6  # Two coefficients of two digits.
        assert result.native_live_text.used == result.native_live_digits.used == 4
        assert result.native_live_limbs.used == 0
        assert result.native_work.remaining == 1000000 - 361
        assert result.owner_registry.remaining == 4096 - 7
        assert before.owner_registry.used == 2
        assert source.raw_confidence == 0.91 and source.token_id == "t"


@pytest.mark.parametrize("field,cap,scalar,demand,code,constructions", [
    ("max_recipe_constructions", 4, "recipe_constructions", 2, None, 2),
    ("max_recipe_constructions", 3, "recipe_constructions", 2, Code.REPRESENTATION_LIMIT, 1),
    ("max_recipe_work_units", 8, "recipe_work", 4, None, 2),
    ("max_recipe_work_units", 7, "recipe_work", 4, Code.WORK_BUDGET_EXHAUSTED, 1),
    ("max_registry_entries", 5, "owner_registry", 3, None, 2),
    ("max_registry_entries", 4, "owner_registry", 3, Code.REPRESENTATION_LIMIT, 0),
])
def test_capacity_ratio_boundaries_describe_existing_operations(
        field, cap, scalar, demand, code, constructions):
    owner = Scope(profile=profile(**{field: cap}), ocr_sources=(), extractor_sources=())
    with owner:
        initial = owner.inspect_capacity_v1()
        assert initial.owner_work.remaining > 6088
        assert getattr(initial, scalar).remaining == demand - (code is not None)
        assert owner.inspect_capacity_v1() == initial
        with patch.object(ingress, "Decimal", wraps=Decimal) as make:
            if code is None:
                assert owner.divide_ratio(numerator=1, denominator=3).as_tuple() == (0, (3,) * 34, -34)
                assert getattr(owner.inspect_capacity_v1(), scalar).remaining == 0
            else:
                with expect_code(code) as caught:
                    owner.divide_ratio(numerator=1, denominator=3)
                assert owner.state == "ABORTED" and owner.registry_size == 0
                assert caught.value.__cause__ is None and caught.value.__context__ is None
            assert make.call_count == constructions


def test_capacity_old_snapshot_cannot_authorize_another_division():
    owner, _ = scope(max_divisions=1)
    with owner:
        initial = owner.inspect_capacity_v1()
        assert initial.divisions.remaining == 1
        owner.divide_ratio(numerator=1, denominator=3)
        assert owner.inspect_capacity_v1().divisions.remaining == 0
        assert initial.divisions.remaining == 1
        with patch.object(ingress, "Decimal", side_effect=AssertionError("constructed")) as make:
            with expect_code(Code.WORK_BUDGET_EXHAUSTED):
                owner.divide_ratio(numerator=1, denominator=3)
            assert make.call_count == 0


@pytest.mark.parametrize("value,base_work,extra,retained,digits,binary,bits", [
    (None, 28, 5, 0, 0, 0, 0),
    (0.91, 37, 160, 1, 2, 8, 0),
    (1, 30, 32, 1, 1, 0, 1),
])
def test_capacity_native_inputs_count_independent_envelopes(
        value, base_work, extra, retained, digits, binary, bits):
    owner, source = scope(value)
    with owner:
        assert owner.inspect_capacity_v1().native_work.used == base_work
        with patch.object(ingress.IngressContextV1, "construct_decimal", autospec=True,
                          side_effect=ingress.IngressContextV1.construct_decimal) as make:
            result = owner.confidence(value=source.raw_confidence, source_id=source.token_id)
        assert make.call_count == retained
        assert (result is None) is (value is None)
        after = owner.inspect_capacity_v1()
        assert after.native_attempts.used == 1
        assert after.native_work.used == base_work + extra
        assert after.owner_work.used == 8
        assert after.native_registry.used == after.native_recipe_constructions.used == retained
        assert after.owner_registry.used == 2 + retained
        assert after.native_recipe_work.used == retained + digits
        assert after.native_live_text.used == after.native_live_digits.used == digits
        assert after.native_live_binary.used == binary
        assert after.native_retained_int_bits.used == bits
        assert source.raw_confidence is value
        if retained:
            invoked_child = make.call_args.args[0]
            assert invoked_child.constructions == invoked_child.registry_size == 1
            assert invoked_child.work_units == 1 + digits


@pytest.mark.parametrize("limit,cap,counter,needed,code", [
    ("max_work_units", 197, "native_work", 160, None),
    ("max_work_units", 196, "native_work", 160, Code.WORK_BUDGET_EXHAUSTED),
    ("max_live_text_chars", 120, "native_live_text", 120, None),
    ("max_live_text_chars", 119, "native_live_text", 120, Code.REPRESENTATION_LIMIT),
    ("max_live_digit_cells", 48, "native_live_digits", 48, None),
    ("max_live_digit_cells", 47, "native_live_digits", 48, Code.REPRESENTATION_LIMIT),
])
def test_capacity_native_budget_boundaries(limit, cap, counter, needed, code):
    policy = replace(profile().native_confidence_profile, **{limit: cap})
    owner, source = scope(native_confidence_profile=policy)
    with owner:
        snapshot = owner.inspect_capacity_v1()
        assert getattr(snapshot, counter).remaining == needed - (code is not None)
        with patch.object(ingress, "Decimal", wraps=Decimal) as make:
            if code is None:
                assert owner.confidence(value=source.raw_confidence, source_id=source.token_id).as_tuple() == (0, (9, 1), -2)
                assert make.call_count == 1
            else:
                with expect_code(code):
                    owner.confidence(value=source.raw_confidence, source_id=source.token_id)
                assert make.call_count == 0
                assert owner.state == "ABORTED"


def test_capacity_native_attempts_include_missing_and_exhaust_independently():
    native = replace(profile().native_confidence_profile, max_attempts=1)
    owner, source = scope(None, native_confidence_profile=native)
    with owner:
        assert owner.inspect_capacity_v1().native_attempts.remaining == 1
        assert owner.confidence(value=None, source_id=source.token_id) is None
        counters = owner.inspect_capacity_v1()
        assert counters.native_attempts.remaining == 0 and counters.native_registry.used == 0
        assert counters.native_work.remaining > 5
        with expect_code(Code.REPRESENTATION_LIMIT):
            owner.confidence(value=None, source_id=source.token_id)


def test_capacity_refuses_foreign_task_and_thread_without_aborting_owner():
    async def run():
        owner, _ = scope()
        with owner:
            before = owner.inspect_capacity_v1()

            async def child():
                with expect_code(Code.FOREIGN_SCOPE):
                    owner.inspect_capacity_v1()

            def worker():
                with expect_code(Code.FOREIGN_SCOPE):
                    owner.inspect_capacity_v1()

            await asyncio.create_task(child())
            await asyncio.to_thread(worker)
            assert owner.state == "OPEN" and owner.inspect_capacity_v1() == before

    asyncio.run(run())


@pytest.mark.parametrize("state", ["NEW", "CLOSED", "ABORTED"])
def test_capacity_refuses_nonlive_owner_without_state_change(state):
    owner, _ = scope()
    if state == "CLOSED":
        with owner:
            pass
    elif state == "ABORTED":
        with owner:
            with expect_code(Code.UNREGISTERED_DECIMAL):
                owner.require_owned(Decimal("1"))
    with expect_code(Code.SCOPE_CLOSED) as caught:
        owner.inspect_capacity_v1()
    assert owner.state == state and owner.registry_size == 0
    assert caught.value.args == ("SCOPE_CLOSED",)


def _av01_inspect(owner, ocr_sources=(), extractor_sources=(), **changes):
    limits = dict(max_anchor_count=8, max_source_id_codepoints=64,
                  max_total_source_id_codepoints=128, max_work_units=160)
    limits.update(changes)
    return owner.inspect_source_anchor_binding_v1(
        ocr_sources=ocr_sources, extractor_sources=extractor_sources, **limits,
    )


def _av01_assert_passive(owner, ocr_sources, extractor_sources, code=None, **limits):
    before = owner.inspect_capacity_v1()
    active = current_owned_numeric_scope_v1()
    stored = tuple((key, id(anchor)) for key, anchor in owner._sources.items())
    native = owner._native
    reservation = owner._reservation
    registry_slots = tuple((slot.reservation, slot.key) for slot in owner._registry.slots)
    with ExitStack() as stack:
        calls = [
            stack.enter_context(patch.object(target, method, side_effect=AssertionError("dispatched")))
            for target, method in (
                (Scope, "construct_decimal"), (Scope, "confidence"),
                (Scope, "divide_ratio"), (Scope, "require_owned"),
                (type(native), "convert_ocr_confidence"),
                (type(native), "convert_extractor_confidence"),
                (ingress.IngressContextV1, "construct_decimal"),
                (owned_module._BoundedRegistry, "publish"),
                (owned_module._BoundedRegistry, "find_owner"),
                (owned_module._BoundedRegistry, "retire"),
                (OcrSourceToken, "__post_init__"),
                (owned_module.StructuredField, "__post_init__"),
            )
        ]
        if code is None:
            assert _av01_inspect(owner, ocr_sources, extractor_sources, **limits) is None
        else:
            with expect_code(code) as exc:
                _av01_inspect(owner, ocr_sources, extractor_sources, **limits)
            assert exc.value.__cause__ is None and exc.value.__context__ is None
        for call in calls:
            call.assert_not_called()
    assert owner.inspect_capacity_v1() == before
    assert owner.state == "OPEN" and current_owned_numeric_scope_v1() is active is owner
    assert tuple((key, id(anchor)) for key, anchor in owner._sources.items()) == stored
    assert owner._native is native and owner._reservation is reservation
    assert tuple((slot.reservation, slot.key) for slot in owner._registry.slots) == registry_slots


def _av01_valid(case):
    configure_registry(16)
    _, _, field = cr01_sources()
    sources = (token(None, "missing"), token(float("0.0"), "zero"),
               token(float("-0.0"), "signed"), token(int("257"), "integer"))
    ocr, extractor = {
        "empty": ((), ()),
        "ocr": (sources[:1], ()),
        "extractor": ((), (field,)),
        "mixed": (sources, (field,)),
        "missing_extractor": ((), (replace(
            field, status=owned_module.FieldStatus.MISSING, confidence=None,
            source_token_ids=(), value=None, unresolved_reason="synthetic absence",
        ),)),
    }[case]
    with _rg02_owner(10, ocr_sources=ocr, extractor_sources=extractor) as owner:
        native_extractors = owner._native._anchors[len(ocr):]
        assert len(native_extractors) == len(extractor)
        for anchor, source in zip(native_extractors, extractor, strict=True):
            assert anchor.source is source and anchor.status is source.status
        for _ in range(2):
            _av01_assert_passive(owner, ocr, extractor)
        if case == "mixed":
            for source in ocr[1:]:
                assert owner.confidence(value=source.raw_confidence, source_id=source.token_id).as_tuple() == (
                    Decimal(str(source.raw_confidence)).as_tuple()
                )


def _av01_substitution(case):
    configure_registry(16)
    a, b, field = cr01_sources()
    integer_token = token(int("257"), "i")
    a = replace(a, raw_confidence=float("-0.0"))
    ocr, extractor = (a, b, integer_token), (field,)
    old = None
    changed = None
    with _rg02_owner(10, ocr_sources=ocr, extractor_sources=extractor) as owner:
        def source_mutation(source, member, replacement):
            nonlocal changed, old
            changed = source, member
            old = getattr(source, member)
            assert old is not replacement
            object.__setattr__(source, member, replacement)

        supplied_ocr, supplied_extractor = ocr, extractor
        if case == "detached_ocr":
            supplied_ocr = (replace(a), b, integer_token)
        elif case == "detached_extractor":
            supplied_extractor = (replace(field),)
        elif case == "reordered":
            supplied_ocr = (b, a, integer_token)
        elif case == "roles":
            supplied_ocr, supplied_extractor = (field, b, integer_token), (a,)
        elif case == "missing":
            supplied_ocr = ocr[:-1]
        elif case == "extra":
            supplied_ocr = ocr + (token(None, "extra"),)
        elif case == "duplicate":
            supplied_ocr = (a, a, integer_token)
        elif case == "record_subclass":
            class TokenSubclass(OcrSourceToken):
                pass
            supplied_ocr = (TokenSubclass(a.receipt_id, a.token_id, a.original_text, a.polygon),
                            b, integer_token)
        elif case == "float":
            source_mutation(a, "raw_confidence", float("-0.0"))
        elif case == "int":
            source_mutation(integer_token, "raw_confidence", int("257"))
        elif case == "extractor_value":
            source_mutation(field, "confidence", float("0.8"))
        elif case == "identifier":
            source_mutation(a, "token_id", "private changed ID")
        elif case == "extractor_status":
            source_mutation(field, "status", owned_module.FieldStatus.UNRESOLVED)
        else:
            raise AssertionError("unknown scenario")
        try:
            _av01_assert_passive(owner, supplied_ocr, supplied_extractor, Code.SOURCE_BINDING_ERROR)
        finally:
            if changed is not None:
                object.__setattr__(*changed, old)
        assert owner.confidence(value=field.confidence, source_id=field.field_id) == Decimal("0.8")


def _av01_owner_mismatch():
    configure_registry(16)
    a, b, field = cr01_sources()
    with _rg02_owner(8, ocr_sources=(a, b), extractor_sources=(field,)) as original:
        original_capacity = original.inspect_capacity_v1()
    with _rg02_owner(8, ocr_sources=(replace(a), replace(b)),
                     extractor_sources=(replace(field),)) as other:
        assert other.inspect_capacity_v1() == original_capacity
        _av01_assert_passive(other, (a, b), (field,), Code.SOURCE_BINDING_ERROR)


def _av01_extractor_order():
    configure_registry(16)
    _, _, first = cr01_sources()
    second = replace(first, field_id="second")
    with _rg02_owner(5, extractor_sources=(first, second)) as owner:
        _av01_assert_passive(owner, (), (first, second))
        _av01_assert_passive(owner, (), (second, first), Code.SOURCE_BINDING_ERROR)
        _av01_assert_passive(owner, (), (first, second))


def _av01_limits(case):
    configure_registry(16)
    originals = (token(0.5, "é🙂"), token(None, "abc"))
    # Independent oracle: setup 1, two positional checks, two operands
    # of width two and two of width three. Exact work is 13.
    limits = dict(max_anchor_count=2, max_source_id_codepoints=3,
                  max_total_source_id_codepoints=10, max_work_units=13)
    class IntegerSubclass(int):
        pass
    class TupleSubclass(tuple):
        pass
    code, overrides = {
        "exact": (None, {}),
        "one_over": (None, {"max_work_units": 14}),
        "work_short": (Code.WORK_BUDGET_EXHAUSTED, {"max_work_units": 12}),
        "scan_short": (Code.WORK_BUDGET_EXHAUSTED, {"max_total_source_id_codepoints": 9}),
        "width_short": (Code.REPRESENTATION_LIMIT, {"max_source_id_codepoints": 2}),
        "count_short": (Code.REPRESENTATION_LIMIT, {"max_anchor_count": 1}),
        "bool": (Code.PROFILE_INVALID, {"max_anchor_count": True}),
        "subclass": (Code.PROFILE_INVALID, {"max_source_id_codepoints": IntegerSubclass(3)}),
        "zero": (Code.PROFILE_INVALID, {"max_total_source_id_codepoints": 0}),
        "string": (Code.PROFILE_INVALID, {"max_work_units": "13"}),
        "tuple_subclass": (Code.SOURCE_BINDING_ERROR, {}),
    }[case]
    with _rg02_owner(5, ocr_sources=originals) as owner:
        supplied = TupleSubclass(originals) if case == "tuple_subclass" else originals
        _av01_assert_passive(owner, supplied, (), code, **(limits | overrides))


def _av01_scope_state(case):
    if case != "legacy":
        configure_registry(16)
    owner = _rg02_owner(5)
    if case == "new":
        with expect_code(Code.SCOPE_CLOSED):
            _av01_inspect(owner)
        assert owner.state == "NEW"
        return
    with owner:
        before = owner.inspect_capacity_v1()
        if case == "closed":
            owner.close()
        elif case == "aborted":
            with expect_code(Code.UNREGISTERED_DECIMAL):
                owner.require_owned(Decimal("8"))
        else:
            assert case == "legacy"
        state = owner.state
        with expect_code(Code.SCOPE_INVALID if case == "legacy" else Code.SCOPE_CLOSED):
            _av01_inspect(owner)
        assert owner.state == state
        if case == "legacy":
            assert owner.inspect_capacity_v1() == before
            assert _rg02_recipe(owner).is_signed()


def _av01_execution_owner():
    configure_registry(16)

    async def run():
        with _rg02_owner(5) as owner:
            before = owner.inspect_capacity_v1()

            def wrong_owner():
                with expect_code(Code.FOREIGN_SCOPE):
                    _av01_inspect(owner)

            async def child():
                wrong_owner()

            await asyncio.create_task(child())
            await asyncio.to_thread(wrong_owner)
            assert owner.inspect_capacity_v1() == before
            _av01_assert_passive(owner, (), ())

    asyncio.run(run())


def _av01_reentry_and_errors():
    configure_registry(16)
    with _rg02_owner(6) as owner:
        verify = Scope._verify_source_anchor_inventory
        publish = owned_module._BoundedRegistry.publish
        before = owner.inspect_capacity_v1()

        def nested(scope, *args):
            with expect_code(Code.SCOPE_INVALID):
                _av01_inspect(scope)
            with expect_code(Code.SCOPE_INVALID):
                scope.close()
            with expect_code(Code.SCOPE_INVALID):
                _rg02_recipe(scope)
            verify(scope, *args)

        with patch.object(Scope, "_verify_source_anchor_inventory", nested):
            assert _av01_inspect(owner) is None
        assert owner.inspect_capacity_v1() == before

        def while_publication(registry, lease, key):
            with expect_code(Code.SCOPE_INVALID):
                _av01_inspect(owner)
            publish(registry, lease, key)

        with patch.object(owned_module._BoundedRegistry, "publish", while_publication):
            assert _rg02_recipe(owner).is_signed()
        before = owner.inspect_capacity_v1()

        try:
            raise ValueError("private ambient value")
        except ValueError:
            with patch.object(Scope, "_verify_source_anchor_inventory",
                              side_effect=RuntimeError("private dependency error")):
                with expect_code(Code.CONTROLLED_OPERATION_FAILED) as exc:
                    _av01_inspect(owner)
            error = exc.value
        assert error.__cause__ is None and error.__context__ is None
        assert "private " not in "".join(traceback.format_exception(error))
        assert owner.inspect_capacity_v1() == before
        assert _av01_inspect(owner) is None


def _av01_native_inconsistency(case):
    configure_registry(16)
    source = token(None)
    with _rg02_owner(6, ocr_sources=(source,)) as owner:
        native = owner._native
        before = owner.inspect_capacity_v1()
        if case == "child_replaced":
            other = owned_module.NativeConfidenceScopeV1(
                profile=before.profile.native_confidence_profile,
                ocr_sources=(source,), extractor_sources=(),
            )
            with patch.object(owner, "_native", other):
                with expect_code(Code.SCOPE_INVALID):
                    _av01_inspect(owner, (source,))
            other.close()
        else:
            target, inconsistent = {
                "child_closed": ("_state", owned_module.NativeConfidenceScopeStateV1.CLOSED),
                "child_count": ("_anchors", []),
            }[case]
            with patch.object(native, target, inconsistent):
                with expect_code(Code.SCOPE_INVALID):
                    _av01_inspect(owner, (source,))
        assert owner.state == "OPEN" and owner.inspect_capacity_v1() == before
        assert _av01_inspect(owner, (source,)) is None


@pytest.mark.parametrize("name", [
    *(f"valid:{case}" for case in ("empty", "ocr", "extractor", "mixed", "missing_extractor")),
    *(f"substitution:{case}" for case in (
        "detached_ocr", "detached_extractor", "reordered", "roles", "missing", "extra",
        "duplicate", "record_subclass", "float", "int", "extractor_value", "identifier",
        "extractor_status",
    )),
    "owner_mismatch", "extractor_order",
    *(f"limits:{case}" for case in (
        "exact", "one_over", "work_short", "scan_short", "width_short", "count_short",
        "bool", "subclass", "zero", "string", "tuple_subclass",
    )),
    *(f"scope_state:{case}" for case in ("new", "closed", "aborted", "legacy")),
    "execution_owner", "reentry_and_errors",
    *(f"native_inconsistency:{case}" for case in ("child_replaced", "child_closed", "child_count")),
])
def test_av01_in_fresh_process(name):
    _run_owner_case_in_fresh_process("av01", name)
