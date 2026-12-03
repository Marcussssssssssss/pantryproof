"""FYP1 metric accounting over frozen, adjudicated receipt comparisons."""

from collections import Counter
from dataclasses import asdict, dataclass, field
import json
from enum import Enum
from fractions import Fraction
from math import ceil, floor, fsum, isfinite
from random import Random
from statistics import median

from evaluation.prediction_schema import EvaluationRunScope
from evaluation.research_runner_v0 import FieldDecision, FrozenPredictions, RealisedOutcome, comparison_decision
from pipeline.contracts import PolicyState, ReceiptFieldName


class Match(str, Enum):
    CORRECT = "CORRECT"
    INCORRECT = "INCORRECT"
    UNMATCHED_PREDICTION = "UNMATCHED_PREDICTION"
    MISSED_REFERENCE = "MISSED_REFERENCE"
    REFERENCE_UNAVAILABLE = "REFERENCE_UNAVAILABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class CriticalEvent(str, Enum):
    WRONG_IMPLEMENTED_PANTRY_IDENTITY = "WRONG_IMPLEMENTED_PANTRY_IDENTITY"
    OMITTED_PANTRY_ITEM = "OMITTED_PANTRY_ITEM"
    DUPLICATED_PANTRY_ITEM = "DUPLICATED_PANTRY_ITEM"
    STOCK_CHANGING_QUANTITY = "STOCK_CHANGING_QUANTITY"
    WRONG_COMMITTED_ITEM_OR_QUANTITY_ASSOCIATION = "WRONG_COMMITTED_ITEM_OR_QUANTITY_ASSOCIATION"
    PREDEFINED_CONSEQUENTIAL_MONETARY_ERROR = "PREDEFINED_CONSEQUENTIAL_MONETARY_ERROR"


class PriceAvailability(str, Enum):
    AVAILABLE = "AVAILABLE"
    MISSING = "MISSING"
    NOT_APPLICABLE = "NOT_APPLICABLE"


@dataclass(frozen=True)
class AlignedField:
    """One unit from the frozen matcher/ledger, including unmatched rows."""

    unit_id: str
    field_name: ReceiptFieldName
    match: Match
    decision: FieldDecision | None = None
    original_correct: bool | None = None
    price: PriceAvailability = PriceAvailability.NOT_APPLICABLE
    scoring_reach: str = "UNKNOWN"
    original_provenance_available: bool = True
    prediction_changed: bool | None = field(init=False)

    def __post_init__(self):
        if not self.unit_id or not isinstance(self.field_name, ReceiptFieldName) or not isinstance(self.match, Match):
            raise ValueError("A comparison needs its stable unit identity, schema and ledger outcome.")
        d = self.decision
        object.__setattr__(self, "prediction_changed",
                           None if d is None or d.original_value is None or d.prediction is None
                           else d.original_value != d.prediction)
        if self.scoring_reach not in ("TRUE", "FALSE", "UNKNOWN"):
            raise ValueError("Unknown field scoring-stage evidence state.")
        if not isinstance(self.price, PriceAvailability):
            raise ValueError("Invalid external-price evidence state.")
        if self.original_correct is not None and (
            type(self.original_correct) is not bool or self.decision is None
            or self.decision.original_value is None or self.match not in (Match.CORRECT, Match.INCORRECT, Match.MISSED_REFERENCE)
        ):
            raise ValueError("Original correctness requires a runtime original and an adjudicable reference.")
        if self.decision is not None and self.decision.prediction is not None and self.match is Match.MISSED_REFERENCE:
            raise ValueError("A present prediction requires a matched or unmatched-prediction classification.")


@dataclass(frozen=True)
class ReceiptComparison:
    receipt_id: str
    disposition: PolicyState
    fields: tuple[AlignedField, ...]
    critical: tuple[CriticalEvent, ...] | None
    oracle_complete: bool | None = None
    residual_critical: tuple[CriticalEvent, ...] | None = None
    contributor_id: str | None = None

    def __post_init__(self):
        if not self.receipt_id or self.disposition not in (
            PolicyState.AUTO_RESOLVED, PolicyState.REVIEW_REQUIRED,
            PolicyState.FALLBACK_NO_UPDATE, PolicyState.FAILED,
        ):
            raise ValueError("Use only the frozen pre-resolution disposition.")
        decisions = [f.decision.field_id for f in self.fields if f.decision is not None]
        if len({f.unit_id for f in self.fields}) != len(self.fields) or len(set(decisions)) != len(decisions):
            raise ValueError("An aligned unit and a runtime field decision may each be counted only once.")
        if self.disposition in (PolicyState.FAILED, PolicyState.FALLBACK_NO_UPDATE) and (
            decisions or self.oracle_complete is True
        ):
            raise ValueError("Failure/fallback does not create decisions or oracle completion.")
        if self.oracle_complete is not True and self.residual_critical is not None:
            raise ValueError("Residual CIER belongs to the oracle-complete population.")
        for events in (self.critical, self.residual_critical):
            if events is not None and any(not isinstance(e, CriticalEvent) for e in events):
                raise ValueError("Critical events must come from the frozen inventory rubric.")


@dataclass(frozen=True)
class Rate:
    numerator: int
    denominator: int

    @property
    def value(self) -> Fraction | None:
        return Fraction(self.numerator, self.denominator) if self.denominator else None


@dataclass(frozen=True)
class UnavailableRate:
    """A historical artifact cannot establish either count."""
    numerator: None = None
    denominator: None = None
    value: None = None
    state: str = "UNAVAILABLE"


@dataclass(frozen=True)
class FieldCounts:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    @property
    def f1(self) -> Rate:
        return Rate(2 * self.tp, 2 * self.tp + self.fp + self.fn)


def _field_counts(fields):
    counts = Counter(f.match for f in fields)
    return FieldCounts(
        counts[Match.CORRECT],
        counts[Match.INCORRECT] + counts[Match.UNMATCHED_PREDICTION],
        counts[Match.INCORRECT] + counts[Match.MISSED_REFERENCE],
    )


def _pool(counts):
    return FieldCounts(sum(c.tp for c in counts), sum(c.fp for c in counts), sum(c.fn for c in counts))


def _risk(events):
    if any(event is None for event in events):
        return None
    return Rate(sum(bool(event) for event in events), len(events))


def _stage_population(events, *, applicable=True):
    positive = sum(bool(e) for e in events)
    negative = sum(e is not None and not e for e in events)
    unresolved = sum(e is None for e in events)
    return {"eligible": len(events), "known_positive": positive, "confirmed_negative": negative,
            "unresolved": unresolved,
            "state": ("NOT_APPLICABLE" if not applicable else "UNASSESSABLE" if unresolved else
                      "AVAILABLE" if events else "NOT_ESTIMABLE")}


def _exact_match(fields):
    states = {f.match for f in fields}
    return (Match.CORRECT in states and not states.intersection(
        (Match.INCORRECT, Match.MISSED_REFERENCE, Match.UNMATCHED_PREDICTION)
    ))


def _paired_rows(receipts):
    rows = tuple(sorted(receipts, key=lambda r: r.receipt_id))
    if len({r.receipt_id for r in rows}) != len(rows):
        raise ValueError("Each receipt must occur exactly once per frozen system run.")
    return rows


def summarize(receipts: tuple[ReceiptComparison, ...], *, macro_average_available: bool | None,
              report_price_opportunities: bool) -> dict:
    """Account receipts under a single named, frozen method configuration.

    Macro handling of empty field types and external price denominators are
    prospective project choices. The caller supplies them explicitly.
    """
    receipts = _paired_rows(receipts)
    fields = tuple(f for r in receipts for f in r.fields)
    by_field = {k: _field_counts(tuple(f for f in fields if f.field_name is k)) for k in ReceiptFieldName}
    macro_values = [v.f1.value for v in by_field.values()]
    estimable = [v for v in macro_values if v is not None]
    macro = None
    if estimable and (len(estimable) == len(macro_values) or macro_average_available is True):
        macro = sum(estimable, Fraction(0)) / len(estimable)

    auto = tuple(r for r in receipts if r.disposition is PolicyState.AUTO_RESOLVED)
    review = tuple(r for r in receipts if r.disposition is PolicyState.REVIEW_REQUIRED)
    fallback = tuple(r for r in receipts if r.disposition is PolicyState.FALLBACK_NO_UPDATE)
    failed = tuple(r for r in receipts if r.disposition is PolicyState.FAILED)
    complete = tuple(r for r in receipts if r.oracle_complete is True)
    oracle_evaluated = all(r.oracle_complete is not None for r in receipts)
    pantry = [f.decision for f in fields if f.decision is not None and f.decision.pantry_relevant]
    calibration_opportunities = []
    attempts = successful = introduced = adjudicable_auto_attempts = incorrect_originals = 0
    missing_prediction = unadjudicable = never_scored = 0
    originals_available = all(f.original_provenance_available for f in fields)
    for f in fields:
        d = f.decision
        if d is None:
            continue
        incorrect_originals += f.original_correct is False
        if d.pantry_relevant:
            missing_prediction += d.prediction is None
            unadjudicable += f.match in (Match.REFERENCE_UNAVAILABLE, Match.UNMATCHED_PREDICTION, Match.NOT_APPLICABLE)
            never_scored += f.scoring_reach == "FALSE"
        if d.pantry_relevant and d.prediction is not None and f.match in (Match.CORRECT, Match.INCORRECT):
            calibration_opportunities.append((d.correctness_probability, f.match is Match.CORRECT))
        if f.prediction_changed:
            attempts += 1
            if (d.automatic_commit_status == "PERMITTED" and f.original_correct is not None
                    and f.match in (Match.CORRECT, Match.INCORRECT)):
                adjudicable_auto_attempts += 1
                successful += not f.original_correct and f.match is Match.CORRECT
                introduced += f.original_correct and f.match is Match.INCORRECT
    pairs = [(p, y) for p, y in calibration_opportunities if p is not None]
    bins = [[] for _ in range(10)]
    for p, y in pairs:
        bins[min(int(p * 10), 9)].append((p, y))
    ece = fsum(abs(fsum(p - y for p, y in bucket)) for bucket in bins) / len(pairs) if pairs else None
    brier = fsum((p - y) ** 2 for p, y in pairs) / len(pairs) if pairs else None
    price_counts = Counter(f.price for f in fields)
    return {
        "field_counts": by_field,
        "micro_f1": _pool(tuple(by_field.values())).f1,
        "macro_f1": macro,
        "receipt_exact_match": Rate(sum(_exact_match(r.fields) for r in receipts), len(receipts)),
        "reference_unavailable": sum(f.match is Match.REFERENCE_UNAVAILABLE for f in fields),
        "automatic_cier": _risk(tuple(r.critical for r in auto)),
        "automatic_cier_population": _stage_population(tuple(r.critical for r in auto)),
        "oracle_residual_cier_population": _stage_population(tuple(r.residual_critical for r in complete),
                                                            applicable=oracle_evaluated),
        "automatic_coverage": Rate(len(auto), len(receipts)),
        "receipt_review": Rate(sum(any(f.decision is not None and f.decision.pantry_relevant
                                       and f.decision.state is PolicyState.REVIEW_REQUIRED
                                       for f in r.fields) for r in review), len(receipts)),
        "fallback": Rate(len(fallback), len(receipts)),
        "pre_resolution_failure": Rate(len(failed), len(receipts)),
        "unresolved_review": Rate(sum(r.oracle_complete is not True for r in review), len(receipts)),
        "unresolved_or_no_update": Rate(len(fallback) + sum(r.oracle_complete is not True for r in review), len(receipts)),
        "confirmation": Rate(sum(d.state is PolicyState.REVIEW_REQUIRED for d in pantry), len(pantry)),
        "oracle_policy_completion": Rate(len(complete), len(receipts)) if oracle_evaluated else None,
        "oracle_residual_cier": _risk(tuple(r.residual_critical for r in complete)) if oracle_evaluated else None,
        "correction_attempts": attempts if originals_available else None,
        "successful_automatic_corrections": successful if originals_available else None,
        "adjudicable_incorrect_original_candidates": incorrect_originals if originals_available else None,
        "correction_recall": Rate(successful, incorrect_originals) if originals_available else UnavailableRate(),
        "correction_recall_state": ("UNAVAILABLE" if not originals_available else
                                    "AVAILABLE" if incorrect_originals else "NOT_ESTIMABLE"),
        "correction_original_provenance": "AVAILABLE" if originals_available else "UNAVAILABLE",
        "correction_precision": Rate(successful, adjudicable_auto_attempts) if originals_available else UnavailableRate(),
        "introduced_error_rate": Rate(introduced, adjudicable_auto_attempts) if originals_available else UnavailableRate(),
        "net_correction_benefit": successful - introduced if originals_available else None,
        "ece": ece,
        "brier": brier,
        "calibration_bins": tuple(len(bucket) for bucket in bins),
        "probability_availability": Rate(len(pairs), len(calibration_opportunities)),
        "probability_availability_state": "AVAILABLE" if calibration_opportunities else "NOT_ESTIMABLE",
        "fields_without_frozen_prediction": missing_prediction,
        "fields_with_unadjudicable_reference": unadjudicable,
        "fields_never_reached_scoring": never_scored,
        "price_counts": price_counts,
        "price_coverage": Rate(price_counts[PriceAvailability.AVAILABLE],
                               price_counts[PriceAvailability.AVAILABLE] + price_counts[PriceAvailability.MISSING])
                          if report_price_opportunities else None,
    }


@dataclass(frozen=True)
class Interval:
    low: Fraction | float | None
    high: Fraction | float | None
    estimable_resamples: int
    attempted_resamples: int = 2000


def _percentile(ordered, quantile):
    index = (len(ordered) - 1) * quantile
    lower, upper = floor(index), ceil(index)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower)


def _interval(replicates):
    values = sorted(v for v in replicates if v is not None)
    # Do not silently replace undefined samples with zero or report a
    # conditional interval after silently dropping them.
    if len(values) != 2000:
        return Interval(None, None, len(values))
    return Interval(_percentile(values, Fraction(1, 40)), _percentile(values, Fraction(39, 40)), len(values))


def _draws(receipts, seed, cluster_by_contributor):
    groups = {}
    for i, r in enumerate(receipts):
        if cluster_by_contributor and not r.contributor_id:
            raise ValueError("Cluster sensitivity requires all contributor identities.")
        key = r.contributor_id if cluster_by_contributor else r.receipt_id
        groups.setdefault(key, []).append(i)
    units = tuple(groups.values())
    rng = Random(seed)
    for _ in range(2000):
        yield tuple(i for group in rng.choices(units, k=len(units)) for i in group)


@dataclass(frozen=True)
class PairedComparison:
    micro_f1_difference: Fraction | None
    automatic_cier_difference: Fraction | None
    relative_cier_reduction: Fraction | None
    micro_f1_ci: Interval
    automatic_cier_ci: Interval
    proposed_automatic_cier: Rate | None
    b3_automatic_cier: Rate | None


def _difference(a, b):
    return None if a is None or b is None else a - b


def _pooled_for_indices(counts, indices):
    return _pool(tuple(counts[i] for i in indices)).f1.value


def _rate_from_events(events):
    risk = _risk(tuple(events))
    return risk.value if risk is not None else None


def compare_with_b3(proposed, b3, *, seed, cluster_by_contributor=False) -> PairedComparison:
    """Resample identical receipt IDs and pool TP/FP/FN inside each replicate."""
    left, right = _paired_rows(proposed), _paired_rows(b3)
    if not left or tuple(r.receipt_id for r in left) != tuple(r.receipt_id for r in right):
        raise ValueError("Primary comparison requires the same nonempty receipt population.")
    if cluster_by_contributor and tuple(r.contributor_id for r in left) != tuple(r.contributor_id for r in right):
        raise ValueError("Paired contributor identities disagree.")
    counts_l = tuple(_field_counts(r.fields) for r in left)
    counts_r = tuple(_field_counts(r.fields) for r in right)

    def events(rows, indices):
        return [rows[i].critical for i in indices if rows[i].disposition is PolicyState.AUTO_RESOLVED]

    f1_samples, risk_samples = [], []
    for indices in _draws(left, seed, cluster_by_contributor):
        f1_samples.append(_difference(_pooled_for_indices(counts_l, indices), _pooled_for_indices(counts_r, indices)))
        risk_samples.append(_difference(_rate_from_events(events(left, indices)), _rate_from_events(events(right, indices))))
    full = range(len(left))
    a, b = _risk(tuple(events(left, full))), _risk(tuple(events(right, full)))
    av, bv = (a.value if a is not None else None), (b.value if b is not None else None)
    relative = None if av is None or bv in (None, 0) else (bv - av) / bv
    return PairedComparison(
        _difference(_pooled_for_indices(counts_l, full), _pooled_for_indices(counts_r, full)),
        _difference(av, bv), relative, _interval(f1_samples), _interval(risk_samples), a, b,
    )


def oracle_residual_interval(receipts, *, seed):
    """Compute the PT2 validation bound from receipt, not field, resampling."""
    rows = _paired_rows(receipts)
    if not rows or any(r.oracle_complete is None or (r.oracle_complete and r.residual_critical is None) for r in rows):
        return Interval(None, None, 0)
    samples = [
        _rate_from_events(rows[i].residual_critical for i in indices if rows[i].oracle_complete)
        for indices in _draws(rows, seed, False)
    ]
    return _interval(samples)


def summarize_system_latency(durations_seconds, *, tail_quantile=None):
    """Summarize durations captured under the separate frozen latency protocol."""
    durations = tuple(durations_seconds)
    if any(type(v) not in (float, int) or not isfinite(v) or v < 0 for v in durations):
        raise ValueError("Expected finite elapsed system-only times, without human review.")
    if tail_quantile is not None and not 0 < tail_quantile < 1:
        raise ValueError("The prospective tail quantile must be in (0, 1).")
    return {
        "count": len(durations),
        "median_seconds": median(durations) if durations else None,
        "tail_seconds": _percentile(sorted(durations), tail_quantile)
                        if durations and tail_quantile is not None else None,
    }


def validate_comparison_binding(
    frozen: FrozenPredictions,
    approved_sha256: str,
    scope: EvaluationRunScope,
    receipts: tuple[ReceiptComparison, ...],
) -> None:
    """Require exact receipts, dispositions and runtime decisions from the freeze.

    The independent evaluator supplies aligned reference units and adjudicated
    outcomes; this check prevents those classifications altering system output.
    """
    if frozen.sha256 != approved_sha256:
        raise ValueError("Evaluator comparison must bind the approved prediction digest.")
    packet = json.loads(frozen.payload)
    if packet.get("schema") != "research-predictions-v0":
        raise ValueError("Unknown prediction freeze schema.")
    methods = [m for m in packet["methods"] if m["scope"] == asdict(scope)]
    if len(methods) != 1:
        raise ValueError("The selected prediction scope must be frozen exactly once.")
    outputs = methods[0]["outputs"]
    by_receipt = {o["prediction"]["runtime_receipt_id"]: o for o in outputs}
    compared = _paired_rows(receipts)
    if by_receipt.keys() != {r.receipt_id for r in compared} or len(by_receipt) != len(outputs):
        raise ValueError("Comparison must include every frozen receipt exactly once.")
    for receipt in compared:
        output = by_receipt[receipt.receipt_id]
        if output["disposition"]["state"] != receipt.disposition:
            raise ValueError("Evaluator output changed the frozen receipt disposition.")
        fields = {f["runtime_field_id"]: f["field_name"] for f in output["prediction"]["receipt_fields"]}
        fields.update((f["runtime_field_id"], f["field_name"])
                      for row in output["prediction"]["rows"] for f in row["fields"])
        decisions = {d["field_id"]: d for d in output["decisions"]}
        traces = output.get("b3_provenance_by_field", output.get("evidence_by_field", {}))
        compared_decisions = {f.decision.field_id: f for f in receipt.fields if f.decision is not None}
        if decisions.keys() != compared_decisions.keys() or any(
            compared_decisions[key].decision != comparison_decision(decision, scope.system_id, traces.get(key))
            or compared_decisions[key].field_name != fields[key]
            for key, decision in decisions.items()
        ):
            raise ValueError("Evaluator output altered or dropped frozen field decisions.")


def classify_pt1(comparison: PairedComparison, *, common_coverage_valid: bool) -> dict[str, str]:
    """Assess the two frozen RO2 components without inventing relative risk at zero."""
    f1, f1_ci = comparison.micro_f1_difference, comparison.micro_f1_ci
    risk_ci = comparison.automatic_cier_ci
    relative = comparison.relative_cier_reduction
    field = ("NOT_ASSESSABLE" if f1 is None or f1_ci.low is None else
             "ACHIEVED" if f1 > 0 and f1_ci.low > 0 else "NOT_ACHIEVED")
    risk = ("NOT_ASSESSABLE" if not common_coverage_valid or relative is None or risk_ci.high is None else
            "ACHIEVED" if relative >= Fraction(1, 5) and risk_ci.high < 0 else "NOT_ACHIEVED")
    if "NOT_ASSESSABLE" in (field, risk):
        objective = "NOT_ASSESSABLE"
    elif field == risk:
        objective = field
    else:
        objective = "PARTIALLY_ACHIEVED"
    return {"common_schema_micro_f1": field, "automatic_cier_reduction": risk, "ro2": objective}


def summarize_realised(outcomes: tuple[RealisedOutcome, ...]) -> dict:
    """Use later observed user/persistence events, independently of Tier A."""
    if len({o.receipt_id for o in outcomes}) != len(outcomes):
        raise ValueError("Use one realised outcome per observed task receipt.")
    actions = Counter(o.user_action for o in outcomes)
    writes = Counter(o.write_outcome for o in outcomes if o.write_outcome is not None)
    return {
        "user_actions": actions,
        "committed": writes["COMMITTED"],
        "inventory_persistence_failure": Rate(writes["FAILED/INVENTORY_PERSISTENCE"], sum(writes.values())),
    }
