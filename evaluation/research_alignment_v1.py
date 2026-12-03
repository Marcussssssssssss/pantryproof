"""FYP1 receipt-description alignment and training-only threshold selection."""

from dataclasses import asdict, dataclass
from fractions import Fraction
from hashlib import sha256
import re
import unicodedata

from evaluation.manifest_schema import (
    AlignmentDevelopmentSubset, EvaluationManifest, FittingExclusionEvidenceState,
    serialize_evaluation_manifest,
)
from evaluation.prediction_schema import PredictionReceipt
from evaluation.receipt_join_validation import validate_downstream_manifest
from evaluation.reference_schema import ReferenceAvailability, TierAReferenceReceipt
from evaluation.reference_validation import validate_evaluation_ready_receipt
from evaluation.research_runner_v0 import canonical_bytes
from pipeline.contracts import ReceiptFieldName


MATCHER_VERSION = "fyp1-monotonic-exact-first-v1"
UNICODE_PROFILE = unicodedata.unidata_version
_WHITE_SPACE = re.compile(r"[\u0009-\u000d\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+")


def verify_matcher_runtime(observed, approved):
    """Bind the active normalization worker handshake to the approved study."""
    if not isinstance(approved, str) or not approved or observed != approved:
        raise ValueError("Matcher Unicode runtime identity mismatch.")


def normalize_description(value: str) -> str:
    if not isinstance(value, str) or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError("Description must be Unicode text without surrogate code points.")
    normalized = _WHITE_SPACE.sub(" ", unicodedata.normalize("NFKC", value).casefold()).strip(" ")
    if not normalized:
        raise ValueError("Available description normalizes to empty text.")
    return normalized


def _edit_distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for row, char_a in enumerate(a, 1):
        current = [row]
        for col, char_b in enumerate(b, 1):
            current.append(min(previous[col] + 1, current[-1] + 1,
                               previous[col - 1] + (char_a != char_b)))
        previous = current
    return previous[-1]


def _check_threshold(threshold: Fraction) -> None:
    if not isinstance(threshold, Fraction) or not 0 <= threshold <= 1:
        raise ValueError("Alignment threshold must be an exact fraction between zero and one.")


@dataclass(frozen=True)
class PredictionOrder:
    """Dense source order attested outside the matcher from a prediction-only artifact."""

    prediction_sha256: str
    bundle_id: str
    receipt_id: str
    recorder_version: str
    producer_artifact_reference: str
    producer_method_version: str
    row_ids: tuple[str, ...]
    declaration_reference: str
    verification_reference: str

    def check(self, prediction: PredictionReceipt, *, prediction_sha256: str, bundle_id: str) -> None:
        if (self.prediction_sha256, self.bundle_id, self.receipt_id, self.recorder_version) != (
            prediction_sha256, bundle_id, prediction.runtime_receipt_id, prediction.provenance.recorder_version,
        ):
            raise ValueError("Order evidence is bound to a different prediction artifact.")
        if (not self.producer_artifact_reference or not self.producer_method_version
                or not self.declaration_reference or not self.verification_reference
                or self.declaration_reference == self.verification_reference):
            raise ValueError("Order evidence needs distinct declaration and verification references.")
        expected = {row.runtime_row_id for row in prediction.rows}
        if type(self.row_ids) is not tuple or set(self.row_ids) != expected or len(self.row_ids) != len(expected):
            raise ValueError("Order evidence must cover every prediction row exactly once.")


@dataclass(frozen=True)
class RowMatches:
    pairs: tuple[tuple[str, str], ...]
    prediction_only: tuple[str, ...]
    reference_only: tuple[str, ...]


def align_rows(prediction: PredictionReceipt, reference: TierAReferenceReceipt,
               order: PredictionOrder, threshold: Fraction) -> RowMatches:
    """Match only source descriptions, in independently supplied prediction order."""
    _check_threshold(threshold)
    validate_evaluation_ready_receipt(reference)
    by_id = {row.runtime_row_id: row for row in prediction.rows}
    if (reference.receipt_id != prediction.runtime_receipt_id or order.receipt_id != prediction.runtime_receipt_id
            or set(order.row_ids) != by_id.keys()
            or len(order.row_ids) != len(by_id)):
        raise ValueError("Alignment requires a dense permutation of this receipt's prediction rows.")
    predicted = []
    for row_id in order.row_ids:
        value = next((field.value for field in by_id[row_id].fields
                      if field.field_name is ReceiptFieldName.ITEM_DESCRIPTION), None)
        predicted.append(normalize_description(value) if value is not None else None)
    references = []
    for row in reference.items:
        if row.description.availability is not ReferenceAvailability.AVAILABLE:
            raise ValueError("Unavailable reference description blocks line alignment.")
        references.append(normalize_description(row.description.value.adjudicated_value))

    # Lexicographic minimum implements the approved exact-first objective and ties.
    # Each DP cell is the optimum path through the corresponding two prefixes.
    empty = (0, 0, Fraction(0), 0, (), (), ())
    previous = [empty] * (len(references) + 1)
    for pred_index, pred_text in enumerate(predicted):
        current = [empty]
        for ref_index, ref_text in enumerate(references):
            best = min(previous[ref_index + 1], current[-1])
            if pred_text is not None:
                exact = pred_text == ref_text
                distance = Fraction(0) if exact else Fraction(
                    _edit_distance(pred_text, ref_text), max(len(pred_text), len(ref_text)),
                )
                if distance <= threshold:
                    exacts, count, cost, shift, ref_order, pred_order, pairs = previous[ref_index]
                    best = min(best, (exacts - exact, count - 1, cost + distance,
                                      shift + abs(pred_index - ref_index), (*ref_order, ref_index),
                                      (*pred_order, pred_index),
                                      (*pairs, (order.row_ids[pred_index], reference.items[ref_index].row_id))))
            current.append(best)
        previous = current

    pairs = previous[-1][-1]
    paired_pred = {p for p, _ in pairs}
    paired_ref = {r for _, r in pairs}
    return RowMatches(pairs, tuple(p for p in order.row_ids if p not in paired_pred),
                      tuple(row.row_id for row in reference.items if row.row_id not in paired_ref))


@dataclass(frozen=True)
class MaskedAlignmentLabels:
    receipt_id: str
    pairs: tuple[tuple[str, str], ...]
    prediction_only: tuple[str, ...]
    reference_only: tuple[str, ...]
    adjudication_reference: str
    masking_reference: str

    def check(self, predicted_ids: tuple[str, ...], reference_ids: tuple[str, ...]) -> None:
        pred = [p for p, _ in self.pairs] + list(self.prediction_only)
        ref = [r for _, r in self.pairs] + list(self.reference_only)
        if (sorted(pred) != sorted(predicted_ids) or sorted(ref) != sorted(reference_ids)
                or not self.adjudication_reference or not self.masking_reference):
            raise ValueError("Masked labels must cover both sides exactly once with audit references.")


@dataclass(frozen=True)
class AlignmentSelection:
    membership_sha256: str
    subset_id: str
    grid: tuple[Fraction, ...]
    scores: tuple[Fraction, ...]
    threshold: Fraction
    development_evidence_sha256: str
    grid_reference: str
    unicode_profile: str = UNICODE_PROFILE

    @property
    def sha256(self) -> str:
        return sha256(canonical_bytes({
            **asdict(self), "matcher": MATCHER_VERSION, "grid": [str(p) for p in self.grid],
            "scores": [str(s) for s in self.scores],
            "threshold": str(self.threshold),
        })).hexdigest()


def _validated_alignment_subset(manifest: EvaluationManifest) -> AlignmentDevelopmentSubset:
    validate_downstream_manifest(manifest)
    subset = manifest.alignment_subset
    exclusion = manifest.fitting_exclusion_evidence
    if subset is None or exclusion.state is not FittingExclusionEvidenceState.INDEPENDENTLY_VERIFIED:
        raise ValueError("Alignment selection requires the training subset and verified fitting exclusion.")
    return subset


def select_alignment_threshold(
    manifest: EvaluationManifest,
    cases: tuple[tuple[PredictionReceipt, TierAReferenceReceipt, PredictionOrder, MaskedAlignmentLabels], ...],
    grid: tuple[Fraction, ...], *, grid_reference: str,
) -> AlignmentSelection:
    """Pool labelled row-pair TP/FP/FN over the verified alignment-development subset."""
    subset = _validated_alignment_subset(manifest)
    if not grid or not grid_reference or any(a >= b for a, b in zip(grid, grid[1:])):
        raise ValueError("Use a predeclared strictly increasing nonempty threshold grid.")
    for value in grid:
        _check_threshold(value)
    if {reference.receipt_id for _, reference, _, _ in cases} != set(subset.receipt_ids):
        raise ValueError("Alignment cases must cover exactly the dedicated training subset.")
    identities = set()
    for prediction, reference, order, labels in cases:
        if labels.receipt_id != reference.receipt_id:
            raise ValueError("Masked labels belong to another receipt.")
        key = (order.prediction_sha256, order.bundle_id, reference.receipt_id)
        if key in identities:
            raise ValueError("Duplicate alignment-development case.")
        identities.add(key)
        labels.check(order.row_ids, tuple(row.row_id for row in reference.items))
        order.check(prediction, prediction_sha256=order.prediction_sha256, bundle_id=order.bundle_id)
    if not any(labels.pairs for _, _, _, labels in cases):
        raise ValueError("Alignment development requires at least one adjudicated positive pair.")

    scores = []
    for value in grid:
        true = selected = expected = 0
        for prediction, reference, order, labels in cases:
            pairs = set(align_rows(prediction, reference, order, value).pairs)
            true += len(pairs.intersection(labels.pairs))
            selected += len(pairs)
            expected += len(labels.pairs)
        scores.append(Fraction(2 * true, selected + expected))
    index = max(range(len(grid)), key=lambda i: scores[i])  # ascending grid breaks ties
    cases = sorted(cases, key=lambda case: (case[2].prediction_sha256, case[2].bundle_id, case[1].receipt_id))
    return AlignmentSelection(
        sha256(serialize_evaluation_manifest(manifest).encode()).hexdigest(), subset.subset_id,
        grid, tuple(scores), grid[index],
        sha256(canonical_bytes([[asdict(value) for value in case] for case in cases])).hexdigest(),
        grid_reference,
    )
