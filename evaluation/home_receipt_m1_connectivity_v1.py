"""Partition connectivity for the frozen HomeReceipt M1-143 study."""

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from evaluation.manifest_schema import (
    CohortKind, EvaluationManifest, FittingExclusionEvidenceState, HOME_RECEIPT_M1_CONNECTIVITY_POLICY_ID,
    PartitionRole, RelatedGroupKind,
)
from evaluation.manifest_validation import (
    ManifestValidationError, _require_unique, _validate_alignment, _validate_cohorts,
    _validate_partitions, _validate_receipts, related_receipt_components,
)


SPECIFICATION_SHA256 = "ec5903fbc2ab33a293df85d2e490d7f5165b83ca61efda782c74d38461d0fd31"
SPECIFICATION_PATH = Path(__file__).resolve().parents[1] / "config/home_receipt_m1_partition_connectivity_v1.json"
RATIFIED_DISPOSITIONS_EVIDENCE_ID = "m1-ratified-relationship-dispositions"


def _read_specification():
    raw = SPECIFICATION_PATH.read_bytes()
    if sha256(raw).hexdigest() != SPECIFICATION_SHA256:
        raise ManifestValidationError("HomeReceipt M1-143 connectivity specification identity mismatch.")
    return json.loads(raw)


_SPEC = _read_specification()
_PARTITION_ATOMIC_KINDS = frozenset(RelatedGroupKind(kind) for kind in _SPEC["partition_atomic_relationship_kinds"])
_PROVENANCE_IDS = {RelatedGroupKind(kind): group_id for kind, group_id in _SPEC["provenance_only_groups"].items()}


def _compact_digest(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return sha256(raw).hexdigest()


def membership_sha256(receipt_ids) -> str:
    return _compact_digest(sorted(receipt_ids))


def partition_atomic_components(
    manifest: EvaluationManifest, receipt_partitions: dict[str, str],
) -> tuple[tuple[str, ...], ...]:
    """Validate complete group coverage and evaluate only genuine receipt links."""
    _require_unique(tuple(group.group_id for group in manifest.related_groups), "related-record group ID")
    known = set(receipt_partitions)
    atomic_groups, transaction_members, provenance_groups = [], [], set()
    for group in manifest.related_groups:
        members = set(group.receipt_ids)
        if members - known:
            raise ManifestValidationError(f"Group {group.group_id!r} references unknown receipts.")
        if group.kind in _PROVENANCE_IDS:
            if group.group_id != _PROVENANCE_IDS[group.kind] or members != known:
                raise ManifestValidationError("P001 and H001 provenance must each cover the complete frozen membership.")
            provenance_groups.add(group.kind)
        elif group.kind in _PARTITION_ATOMIC_KINDS:
            atomic_groups.append(group)
            if group.kind is RelatedGroupKind.TRANSACTION:
                transaction_members.extend(group.receipt_ids)
        else:
            raise ManifestValidationError(f"Unclassified HomeReceipt relationship kind: {group.kind!r}.")

    _require_unique(tuple(transaction_members), "HomeReceipt transaction group membership")
    if set(transaction_members) != known:
        raise ManifestValidationError("Every HomeReceipt receipt requires an original transaction group.")
    if provenance_groups != _PROVENANCE_IDS.keys():
        raise ManifestValidationError("HomeReceipt requires both P001 and H001 provenance groups.")

    atomic_graph = SimpleNamespace(receipts=manifest.receipts, related_groups=atomic_groups)
    components = related_receipt_components(atomic_graph)
    for component in components:
        if len({receipt_partitions[receipt_id] for receipt_id in component}) > 1:
            raise ManifestValidationError(f"A connected partition-atomic component spans partitions: {list(component)}.")
    return components


def _verify_membership(receipt_ids, expected, name):
    if len(receipt_ids) != expected["count"] or membership_sha256(receipt_ids) != expected["sha256"]:
        raise ManifestValidationError(f"HomeReceipt frozen {name} membership mismatch.")


def validate_home_receipt_m1_manifest(manifest: EvaluationManifest) -> None:
    """Require the exact frozen scope and apply the approved connectivity policy."""
    if (
        manifest.grouping_policy_reference != HOME_RECEIPT_M1_CONNECTIVITY_POLICY_ID
        or manifest.dataset_id != _SPEC["dataset_id"]
        or manifest.dataset_version != _SPEC["dataset_version"]
        or manifest.dataset_tier.value != _SPEC["dataset_tier"]
        or manifest.annotation_version != _SPEC["annotation_version"]
    ):
        raise ManifestValidationError("The connectivity policy is scoped to the frozen HomeReceipt M1-143 study.")

    partitions = _validate_partitions(manifest)
    receipt_partitions = _validate_receipts(manifest, partitions)
    partition_atomic_components(manifest, receipt_partitions)
    _validate_cohorts(manifest, receipt_partitions)
    _validate_alignment(manifest, partitions, receipt_partitions)
    _require_unique(tuple(item.evidence_id for item in manifest.digest_evidence), "digest evidence ID")

    primary = next(cohort for cohort in manifest.cohorts if cohort.kind is CohortKind.PRIMARY_TIER_A)
    if primary.cohort_id != _SPEC["primary_cohort_id"]:
        raise ManifestValidationError("The connectivity policy requires the frozen HomeReceipt M1-143 primary cohort.")
    by_partition = defaultdict(set)
    for receipt_id, partition_id in receipt_partitions.items():
        by_partition[partitions[partition_id]].add(receipt_id)
    for role in PartitionRole:
        _verify_membership(by_partition[role], _SPEC["partition_membership"][role.value], role.value)

    subset, exclusions = manifest.alignment_subset, manifest.fitting_exclusion_evidence
    if subset is None or exclusions is None or exclusions.state is not FittingExclusionEvidenceState.INDEPENDENTLY_VERIFIED:
        raise ManifestValidationError("HomeReceipt requires independently verified fitting exclusions.")
    _verify_membership(subset.receipt_ids, _SPEC["alignment_subset"], "alignment subset")
    _verify_membership(exclusions.excluded_receipt_ids, _SPEC["fitting_exclusions"], "fitting exclusions")
    _verify_membership(by_partition[PartitionRole.TRAINING] - set(exclusions.excluded_receipt_ids),
                       _SPEC["fitting_complement"], "fitting complement")

    transactions = [
        {"group_id": group.group_id, "receipt_ids": sorted(group.receipt_ids)}
        for group in sorted(manifest.related_groups, key=lambda group: group.group_id)
        if group.kind is RelatedGroupKind.TRANSACTION
    ]
    if _compact_digest(transactions) != _SPEC["frozen_transaction_assignments_sha256"]:
        raise ManifestValidationError("HomeReceipt frozen transaction assignments mismatch.")
    if not any(
        item.evidence_id == RATIFIED_DISPOSITIONS_EVIDENCE_ID and item.algorithm == "sha256"
        and item.digest_value == _SPEC["ratified_relationship_dispositions_sha256"]
        for item in manifest.digest_evidence
    ):
        raise ManifestValidationError("HomeReceipt ratified relationship dispositions must retain their exact evidence identity.")
