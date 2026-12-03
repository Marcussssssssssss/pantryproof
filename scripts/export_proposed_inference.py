"""Export Session 1's receipt_method from an authorized full-arm freeze."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path

from evaluation.research_files import pin_bytes, read_json, read_manifest, write_artifact
from evaluation.research_runtime import unicode_matcher
from evaluation.research_workflow import _held_out
from pipeline.operational_receipt_method_v1 import METHOD_ID
from scripts.dev_local_image_backend_v0 import _load_proposed_method


def build_method(study, execution, configuration_id):
    selected = next((p for p in execution.proposed_policies if p.configuration_id == configuration_id), None)
    if selected is None:
        raise ValueError("No exportable frozen policy for this operating point.")
    resource = study["resources"]
    snapshot = resource["snapshot"]
    raw = pin_bytes(snapshot)
    rule = resource["price_rule"]
    packet = {
        "method_id": METHOD_ID, "region": resource["region"],
        "resource_snapshot": {"path": str(Path(snapshot["path"]).resolve()), "length": len(raw),
                              "sha256": snapshot["sha256"]},
        "price_rule": None if rule is None else {k: rule[k] for k in ("rule_id", "relative_tolerance")},
        "correction_config": study["correction"],
        "verification": {
            "scorer": asdict(execution.scorer), "scorer_sha256": execution.scorer.sha256,
            "calibration": asdict(execution.calibration), "calibration_sha256": execution.calibration.sha256,
            "field_settings": {field.name.value: {
                "pantry_relevant": field.name in execution.completeness.pantry_relevant_fields,
                "policy": asdict(field.policy), "replacement_margin": field.replacement_margin,
                "unresolved_conflict": False,
            } for field in selected.fields},
        },
    }
    # Round-trip through the same JSON boundary and loader Session 1 uses.
    packet = json.loads(json.dumps(packet, allow_nan=False))
    loaded = _load_proposed_method(packet)
    if (loaded.verification.scorer != execution.scorer or loaded.verification.calibration != execution.calibration
            or loaded.correction_config != execution.candidate_context.correction
            or loaded.resources != execution.candidate_context.resources):
        raise ValueError("Serving inputs differ from the frozen research configuration.")
    return packet, loaded.configuration_sha256


def export(request_pin, point, folder, worker):
    request = read_json(request_pin)
    if (request.get("schema") != "pantryproof-research-request-v1" or request.get("stage") != "predict-held-out"
            or not request.get("authorization_reference")):
        raise ValueError("Supply the pinned, authorized prediction request.")
    study = read_json(request["study"])
    arm = study["arms"][request["arm"]]
    if study["source_mode"] != "EMPIRICAL" or arm["mode"] != "full" or read_json(request["model"])["mode"] != "full":
        raise ValueError("Session 1 export requires the empirical full arm.")
    manifest = read_manifest(study["manifest"])
    with unicode_matcher(worker) as profile:
        execution, selection, freeze, scopes, _, _, _ = _held_out(manifest, study, arm, request, profile)
    config = {"PT1": selection.pt1.pt1, "PT2": selection.pt2.pt2, "RQ1": arm["rq1_configuration_id"]}[point]
    if config is None or config not in {s.configuration_id for s in scopes if s.system_id == "PROPOSED"}:
        raise ValueError(f"{point} has no frozen configuration to export.")
    method, identity = build_method(study, execution, config)
    folder.mkdir(exist_ok=False)
    method_pin = write_artifact(folder, "receipt_method.json", method)
    write_artifact(folder, "inference-binding.json", {
        "point": point, "configuration_id": config, "receipt_method": method_pin, "serve_method_sha256": identity,
        "request_sha256": request_pin["sha256"], "model_sha256": request["model"]["sha256"],
        "execution_sha256": execution.sha256, "selection_sha256": selection.sha256, "freeze_sha256": freeze.sha256})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--point", choices=("RQ1", "PT1", "PT2"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--unicode-python", type=Path, default=Path(__file__).resolve().parents[1]
                        / ".cache/research-python-3.14.4/python.exe")
    args = parser.parse_args()
    export({"path": args.request, "sha256": args.sha256}, args.point, args.out.resolve(), args.unicode_python)
