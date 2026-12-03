"""Generated tests for the approved study-specific connectivity rules."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from evaluation.home_receipt_m1_connectivity_v1 import partition_atomic_components
from evaluation.manifest_schema import (
    CohortKind, HOME_RECEIPT_M1_CONNECTIVITY_POLICY_ID, ReceiptManifestEntry,
    RelatedGroupKind, RelatedRecordGroup, serialize_evaluation_manifest,
)
from evaluation.manifest_validation import ManifestValidationError
from evaluation.research_files import digest, read_manifest
from evaluation.research_runner_v0 import canonical_bytes
from test_evaluation_manifest import synthetic_manifest


def group(group_id, kind, members):
    return RelatedRecordGroup(group_id, kind, tuple(members), "generated-provenance")


@pytest.fixture
def graph():
    assignments = {"training-a": "TRAINING", "training-b": "TRAINING",
                   "validation-a": "VALIDATION", "held-out-a": "HELD_OUT_TEST"}
    rows = tuple(ReceiptManifestEntry(receipt_id, role, "generated-membership")
                 for receipt_id, role in assignments.items())
    groups = tuple(group(f"transaction-{receipt_id}", RelatedGroupKind.TRANSACTION, (receipt_id,))
                   for receipt_id in assignments)
    groups += (group("P001", RelatedGroupKind.CONTRIBUTOR, assignments),
               group("H001", RelatedGroupKind.HOUSEHOLD, assignments))
    return SimpleNamespace(receipts=rows, related_groups=groups), assignments


def test_provenance_spans_partitions_without_merging_receipts(graph):
    manifest, assignments = graph
    original_groups = manifest.related_groups
    assert partition_atomic_components(manifest, assignments) == tuple((key,) for key in sorted(assignments))
    assert manifest.related_groups == original_groups
    assert [entry.group_id for entry in manifest.related_groups[-2:]] == ["P001", "H001"]
    assert all(set(entry.receipt_ids) == assignments.keys() for entry in manifest.related_groups[-2:])


def test_confirmed_relationship_inside_partition_still_connects(graph):
    manifest, assignments = graph
    manifest.related_groups += (group("related-training", RelatedGroupKind.RELATED_RECORD, ("training-a", "training-b")),)
    assert partition_atomic_components(manifest, assignments) == (("held-out-a",), ("training-a", "training-b"), ("validation-a",))


@pytest.mark.parametrize("relationship_kind", [
    RelatedGroupKind.TRANSACTION,
    RelatedGroupKind.EXACT_DUPLICATE,
    RelatedGroupKind.NEAR_DUPLICATE,
    RelatedGroupKind.ALTERNATE_CAPTURE,
    RelatedGroupKind.RELATED_RECORD,
])
def test_genuine_cross_partition_relationship_is_rejected(graph, relationship_kind):
    manifest, assignments = graph
    members = ("training-a", "validation-a")
    if relationship_kind is RelatedGroupKind.TRANSACTION:
        manifest.related_groups = tuple(entry for entry in manifest.related_groups
                                        if entry.group_id not in {f"transaction-{key}" for key in members})
    manifest.related_groups += (group("cross-partition-link", relationship_kind, members),)
    with pytest.raises(ManifestValidationError, match="A connected partition-atomic component spans partitions"):
        partition_atomic_components(manifest, assignments)


def test_unclassified_relationship_is_rejected_by_pinned_reader(tmp_path):
    import json

    payload = json.loads(serialize_evaluation_manifest(synthetic_manifest()))
    payload["grouping_policy_reference"] = HOME_RECEIPT_M1_CONNECTIVITY_POLICY_ID
    payload["related_groups"][0]["kind"] = "UNCLASSIFIED"
    raw = canonical_bytes(payload)
    path = tmp_path / "unclassified.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="UNCLASSIFIED.*RelatedGroupKind"):
        read_manifest({"path": str(path), "sha256": digest(raw)})


@pytest.mark.parametrize("provenance_id", ["P001", "H001"])
def test_incomplete_provenance_coverage_is_rejected(graph, provenance_id):
    manifest, assignments = graph
    manifest.related_groups = tuple(replace(entry, receipt_ids=("training-a",)) if entry.group_id == provenance_id else entry
                                    for entry in manifest.related_groups)
    with pytest.raises(ManifestValidationError, match="P001 and H001 provenance must each cover"):
        partition_atomic_components(manifest, assignments)


def test_original_validation_still_rejects_cross_partition_contributor():
    manifest = synthetic_manifest()
    ids = tuple(row.receipt_id for row in manifest.receipts)
    transactions = tuple(entry for entry in manifest.related_groups if entry.kind is RelatedGroupKind.TRANSACTION)
    provenance = group("P001", RelatedGroupKind.CONTRIBUTOR, ids)
    with pytest.raises(ManifestValidationError, match="A connected related-record component spans partitions"):
        replace(manifest, related_groups=transactions + (provenance,))
    household = group("H001", RelatedGroupKind.HOUSEHOLD, ids)
    with pytest.raises(ManifestValidationError, match="Household provenance requires the HomeReceipt"):
        replace(manifest, related_groups=transactions + (provenance, household))


def test_policy_rejects_other_datasets():
    with pytest.raises(ManifestValidationError, match="scoped to the frozen HomeReceipt"):
        replace(synthetic_manifest(), grouping_policy_reference=HOME_RECEIPT_M1_CONNECTIVITY_POLICY_ID)


def test_policy_requires_exact_frozen_membership():
    manifest = synthetic_manifest()
    ids = tuple(row.receipt_id for row in manifest.receipts)
    transactions = tuple(entry for entry in manifest.related_groups if entry.kind is RelatedGroupKind.TRANSACTION)
    provenance = (group("P001", RelatedGroupKind.CONTRIBUTOR, ids), group("H001", RelatedGroupKind.HOUSEHOLD, ids))
    cohorts = tuple(replace(cohort, dataset_id="HomeReceipt", cohort_id=(
        "M1-143-cohort" if cohort.kind is CohortKind.PRIMARY_TIER_A else cohort.cohort_id)) for cohort in manifest.cohorts)
    with pytest.raises(ManifestValidationError, match="HomeReceipt frozen TRAINING membership mismatch"):
        replace(manifest, dataset_id="HomeReceipt", dataset_tier=manifest.dataset_tier,
                dataset_version="sha256:eda1cc71c075d5a8a4e526b9ddb522517c155467127af5eb66167f248464bda0",
                annotation_version="MC-M1-GOLD-FINALIZATION-20261201-01", related_groups=transactions + provenance,
                cohorts=cohorts, grouping_policy_reference=HOME_RECEIPT_M1_CONNECTIVITY_POLICY_ID)
