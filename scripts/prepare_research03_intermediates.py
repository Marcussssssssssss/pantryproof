"""Materialize the development-only Option B inputs for reuse by all fit arms."""

import argparse
from collections import Counter
from dataclasses import asdict, replace
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from evaluation.manifest_schema import PartitionRole
from evaluation.research_baseline_reuse import import_partition, prepare_intermediates
from evaluation.research_files import digest, pin_bytes, read_json, read_manifest, write_artifact
from evaluation.research_workflow import _execution, _scopes, verify_study_identity


def prepare(release, producer_zip, folder):
    study_pin = {"path": release / "study-matcher-pending.json",
                 "sha256": "5d2fa99ac867b11b86f94d77558a9eec7eee4e8303177d06cd585e668f5ac20d"}
    binding = read_json({"path": release / "retrospective-baseline-binding.final.json",
                         "sha256": "80fee194cb876b2a8bfed10d4aaf2dd627ee43a411306b190b7afc62546df206"})
    producer_sha = "a147d6e1ada8f430f380c8919770525341fce38f8006be62a403bf052c878e9d"
    archive = pin_bytes({"path": producer_zip, "sha256": producer_sha})
    declaration_sha = "88206c14c492922cc79ef4a6fa21aee7e7deab0a6a3e4294830da4eb617202ad"
    with ZipFile(BytesIO(archive)) as source:
        if digest(source.read("B2_INTERMEDIATE_AVAILABILITY_REPORT.md")) != declaration_sha:
            raise ValueError("Producer availability declaration mismatch.")
    study = read_json(study_pin)
    verify_study_identity(study, {"study": study_pin})
    manifest = read_manifest(study["manifest"])
    configuration = _execution(study).sha256
    if binding["manifest_sha256"] != study["manifest"]["sha256"] or binding["configuration_sha256"] != configuration:
        raise ValueError("The release and retrospective binding disagree.")
    excluded = set(manifest.fitting_exclusion_evidence.excluded_receipt_ids)
    if len(excluded) != 17 or excluded != set(manifest.alignment_subset.receipt_ids):
        raise ValueError("The verified alignment and exclusion sets differ.")

    # An exclusive run directory preserves partial evidence if an attempt fails.
    folder.mkdir(exist_ok=False)
    batches = {}
    for role, count in ((PartitionRole.TRAINING, 86), (PartitionRole.VALIDATION, 29)):
        native = binding["partitions"][role.value]
        scopes, eligible = _scopes(manifest, study, role, native["producer_run_id"])
        if len(eligible) != count or (role is PartitionRole.TRAINING and len(eligible - excluded) != 69):
            raise ValueError("Unexpected development partition or fitting population.")
        target = folder / role.value
        target.mkdir()
        availability = write_artifact(target, "producer-availability.json", dict.fromkeys(sorted(eligible)))
        original = native["development_inputs"]["ocr"]
        data = {**binding["verified_evaluator_partitions"][role.value]["pins"],
                "ocr": {"path": original["staged_path"], "sha256": original["sha256"]},
                "b2_intermediates": availability}
        batches[role] = import_partition(manifest, role, scopes, eligible, data, configuration)

    index = {"manifest_sha256": study["manifest"]["sha256"], "configuration_sha256": configuration,
             "producer_archive_sha256": producer_sha, "availability_declaration_sha256": declaration_sha,
             "partitions": {}}
    for role, batch in batches.items():
        target = folder / role.value
        inventory = batch.intermediate_pins.copy()
        omissions = excluded if role is PartitionRole.TRAINING else set()
        for row in batch.methods["B2"]["outputs"]:
            key = row["prediction"]["runtime_receipt_id"]
            # Use the existing parity check on this row before publishing its reusable pin.
            single = replace(batch, methods={"B2": {"outputs": [row]}})
            prepare_intermediates(single, omissions, target)
            if key in batch.intermediates:
                name = digest(key.encode("utf-8")) + ".json"
                pin = write_artifact(target, name, asdict(batch.intermediates.pop(key)))
                if pin["sha256"] != batch.audit[key]["intermediate_sha256"]:
                    raise ValueError("Stored intermediate differs from its parity audit.")
                inventory[key] = pin
        pin = write_artifact(target, "b2_intermediates.json", inventory)
        # Read through the installed fit path, checking serialization and source binding.
        replay = replace(batch, intermediate_pins=read_json(pin), intermediates={}, audit={})
        if any(inventory[key] is None for key, audit in batch.audit.items() if audit["status"] == "PARITY_VERIFIED"):
            raise ValueError("Missing reusable intermediate.")
        prepare_intermediates(replay, omissions, target)
        if any(a.get("operation") == "RECONSTRUCT" for a in replay.audit.values()):
            raise ValueError("Readback unexpectedly required a reconstruction.")
        index["partitions"][role.value] = {
            "b2_intermediates": pin, "parity_counts": dict(Counter(a["status"] for a in batch.audit.values())),
            "audit": write_artifact(target, "parity-audit.json", batch.audit),
            "readback_audit": write_artifact(target, "readback-audit.json", replay.audit)}
    write_artifact(folder, "index.json", index)
    for role, value in index["partitions"].items():
        print(role, value["parity_counts"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("release", "producer_zip", "private_output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    prepare(args.release.resolve(), args.producer_zip.resolve(), args.private_output.resolve())
