"""Bind the frozen research configuration in the dedicated Android verifier."""

from time import perf_counter_ns
from types import MappingProxyType

from pipeline.on_device_receipt import ReceiptReviewRuntime as ApplicationReceiptReviewRuntime


FROZEN_FLAGS = MappingProxyType({
    "recover_description_first": True,
    "recover_price_before_description": True,
    "recover_marked_details": True,
    "recover_fmh_details": True,
    "refine_settlement_boundaries": True,
    "recover_description_spans": True,
    "recover_header_candidates": True,
    "use_corrected_donor": False,
})


class _TimedFrozenExtraction:
    def __init__(self, runtime):
        if runtime is None or runtime.threshold != 0.80:
            raise ValueError("Verification requires the frozen fitted reconstruction profile.")
        self._runtime = runtime

    def extract(self, source, *, baseline):
        # The existing Android bridge supplies its frozen B2 reconstruction donor.
        started = perf_counter_ns()
        try:
            return self._runtime.extract(source, baseline=baseline, **FROZEN_FLAGS)
        finally:
            elapsed_ms = (perf_counter_ns() - started) / 1_000_000
            print(f"PantryProofFrozen V3-I05 extraction_ms={elapsed_ms:.3f}", flush=True)


class ReceiptReviewRuntime(ApplicationReceiptReviewRuntime):
    """Use the unchanged receipt transport and policy with explicit research flags."""

    def __init__(self, profile, resources, terminology=None):
        super().__init__(profile, resources, terminology)
        self._reconstruction = _TimedFrozenExtraction(self._reconstruction)
