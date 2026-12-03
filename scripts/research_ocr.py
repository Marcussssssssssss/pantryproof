"""Capture one approved PNG offline or assemble one partition's common OCR packages."""
import argparse
import json
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
import re
from threading import Event
from time import monotonic

from evaluation.manifest_schema import PartitionRole
from evaluation.research_files import checked_path, decode, pin_bytes, read_json, read_manifest, read_ocr, write_artifact
from evaluation.research_runner_v0 import source_digest
from pipeline.contracts import SourceEvidenceDecision, SourceEvidenceGateResult, SourceProcessingStatus, SourceProvenance
from pipeline.ocr_adapter import AdaptedOcrSource, adapt_paddleocr_result, attach_gate_result


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest_ok(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)


def cohort(request):
    manifest = read_manifest(request["manifest"])
    role = PartitionRole(request["role"])
    if role is PartitionRole.HELD_OUT_TEST:
        require(request.get("held_out_custody_reference"), "Separate sealed custodian access required")
    pid, = (p.partition_id for p in manifest.partitions if p.role is role)
    group, = (c for c in manifest.cohorts if c.cohort_id == request["cohort_id"])
    ids = set(group.receipt_ids) & {r.receipt_id for r in manifest.receipts if r.partition_id == pid}
    roster = read_json(request["image_roster"])
    require(ids and set(roster) == ids, "Partition/cohort image roster mismatch")
    require(request["reserved_images"]["sha256"] == "a137078f3f8ba0e420e0f7e387e9cec58cc9d052733b99a2780313242ea797ae",
            "Frozen integration exclusion inventory required")
    reserved = read_json(request["reserved_images"])
    for key, entry in roster.items():
        require(key not in reserved and entry["capture_id"] not in reserved and
                digest_ok(entry["original_sha256"]) and entry["original_sha256"] not in reserved.values() and
                ((request.get("conventional_batch") is True and entry["png_sha256"] is None) or
                 (digest_ok(entry["png_sha256"]) and entry["png_sha256"] not in reserved.values())),
                "Unapproved or reserved image")
    return roster


def capture(request, roster, out):
    from scripts.diagnose_generated_startup import PRIVATE, backend, checked_session

    key = request["receipt_id"]
    image = roster[key]
    session_pin = request["offline_session"]
    require(digest_ok(session_pin["sha256"]) and
            not (PRIVATE / f"task08_{session_pin['sha256']}.proposal.json").exists(),
            "A separate research session is required")
    profile, session, controls = checked_session(checked_path(session_pin["path"]), session_pin["sha256"])
    context = backend.t10.LocalImageProcessingContextV0(monotonic() + backend.http.Deadlines().processing, Event())
    # The custodian binds the original-to-PNG conversion and exact approved crop in the roster.
    with checked_path(image["png_path"]).open("rb") as stream:
        png = stream.read(backend.http.MAX_IMAGE_BYTES + 1)
    require(0 < len(png) <= backend.http.MAX_IMAGE_BYTES and sha256(png).hexdigest() == image["png_sha256"],
            "Approved research PNG mismatch")
    suffix = sha256(key.encode()).hexdigest()[:32]
    presentation = backend.LocalImagePresentationContextV0("req-"+suffix, "img-"+suffix, key, suffix)
    receipt = backend.t10.LocalImageOcrRequestV0(presentation, backend.http.CONTENT_TYPE, png,
                                                 image["png_sha256"], "gat-"+suffix)
    frame, _, _ = backend._prepare_frame(receipt, context)
    native = backend.t13
    executor = native.SupervisedNativeLocalImageExecutorV0(profile, controls, prototype=True)
    # This exclusive marker occupies the approved per-receipt output directory even on interruption.
    write_artifact(out, "capture_started.json", {"receipt_id": key, "approval": request["authorization_reference"]})
    try:
        native._PROTOTYPE_RUNTIME = (profile, controls)
        result = executor(frame, context)
    finally:
        session.revoke()
        native._PROTOTYPE_RUNTIME = None
    require(result.native_stopped and result.cleanup_confirmed and result.binding == frame.binding and
            native._QUARANTINED is None and not controls.violation_seen(profile) and backend._scratch_absent(profile),
            "Containment or image association unconfirmed")
    completed = result.status.value == "COMPLETED"
    require(completed == isinstance(result.payload, dict), "Inconsistent worker observation")
    return write_artifact(out, "capture.json", {
        "receipt_id": key, "image_id": presentation.image_id, "status": result.status.value,
        "original_sha256": image["original_sha256"], "png_sha256": image["png_sha256"],
        "bgr8_sha256": frame.binding.bgr8_sha256, "width": frame.binding.width, "height": frame.binding.height,
        "processing_profile_reference": request["processing_profile_reference"], "session_sha256": session_pin["sha256"],
        "payload": result.payload,
    })


def package(key, image, observed, gate, profile_reference, *, batch_evidence=False):
    unavailable = batch_evidence and observed["status"] in {"UNAVAILABLE", "NOT_RUN"}
    require(digest_ok(image["original_sha256"]) and (digest_ok(image["png_sha256"]) or
            (unavailable and image["png_sha256"] is None)) and
            observed["receipt_id"] == key and observed["original_sha256"] == image["original_sha256"] and
            observed["png_sha256"] == image["png_sha256"] and observed["processing_profile_reference"] == profile_reference,
            "Capture identity mismatch")
    status = observed["status"]
    require(status in {"COMPLETED", "FAILED"} or unavailable, "Unavailable runtime requires custodian disposition")
    result = decode(SourceEvidenceGateResult, gate)
    if status == "COMPLETED":
        adapted = adapt_paddleocr_result(observed["payload"], receipt_id=key, image_id=observed["image_id"],
                                         source_system=profile_reference, source_reference=image["png_sha256"],
                                         processing_status=SourceProcessingStatus.OCR_COMPLETED)
        adapted = replace(adapted, provenance=replace(adapted.provenance, content_sha256=image["png_sha256"]))
    else:
        require(observed["payload"] is None and result.decision is SourceEvidenceDecision.INSUFFICIENT,
                "Failed capture requires recorded insufficiency")
        identity = image["png_sha256"] or image["original_sha256"]
        provenance = SourceProvenance(profile_reference, identity, identity)
        adapted = AdaptedOcrSource(key, observed["image_id"], provenance,
                                   SourceProcessingStatus.RECEIVED if unavailable else SourceProcessingStatus.OCR_FAILED, ())
    source = attach_gate_result(adapted, result)
    return {"source": asdict(source), "approved_sha256": source_digest(source)}


def assemble(request, roster, out):
    entries = read_json(request["captures_and_gates"])
    require(set(entries) == set(roster) and request["gate_policy_reference"], "Gate/receipt roster mismatch")
    records = {}
    for key, image in roster.items():
        item = entries[key]
        observed = read_json(item["capture"])
        gate = read_json(item["gate"])
        require(gate["capture_sha256"] == item["capture"]["sha256"] and
                gate["gate_policy_reference"] == request["gate_policy_reference"], "Gate did not bind this observation")
        batch_evidence = request.get("conventional_batch") is True
        if batch_evidence:
            require(observed["acquisition"] == request["acquisition"] and digest_ok(observed["recognition_row_sha256"]),
                    "Unbound conventional capture.")
        records[key] = package(key, image, observed, gate["result"], request["processing_profile_reference"],
                               batch_evidence=batch_evidence)
    pin = write_artifact(out, "ocr.json", records)
    read_ocr(pin, roster)
    write_artifact(out, "ocr_hashes.json", {key: value["approved_sha256"] for key, value in records.items()})
    return pin




def batch_to_captures(request, roster, out):
    """Bind one ordered, authorized conventional batch to the existing assembler."""
    profile = request["processing_profile_reference"]
    preflight = read_json(request["preflight"])
    summary = read_json(request["summary"])
    attempt = read_json(request["attempt"])
    raw = pin_bytes(request["recognition"])
    pins = request["acquisition"]
    require(profile == preflight["processing_profile_reference"]
            and preflight["scope"] == summary["scope"] == "research"
            and preflight["schema"] == "pantryproof-offline-ocr-batch-preflight-v1"
            and summary["schema"] == "pantryproof-offline-ocr-batch-summary-v1"
            and preflight["acquisition"] == pins
            and pins["authorization_id"] == attempt["authorization_id"]
            and pins["authorization_sha256"] == attempt["authorization_sha256"]
            and pins["consumed_sha256"] == request["attempt"]["sha256"]
            and len(set(attempt["approval_signatures"].values())) == 2
            and summary["preflight_sha256"] == request["preflight"]["sha256"]
            and summary["recognition_sha256"] == request["recognition"]["sha256"], "Unbound acquisition evidence")
    ordered = request["ordered_receipt_ids"]
    require(type(ordered) is list and len(ordered) == len(roster) and set(ordered) == roster.keys()
            and pins["receipt_ids"] == ordered and [row["image_id"] for row in preflight["images"]] == ordered,
            "Acquisition must match the exact admitted order.")
    lines = raw.splitlines(keepends=True)
    require(len(lines) == summary["total"] == len(ordered), "Unaccounted terminal recognition evidence")
    gates = read_json(request["gate_evidence"])
    require(gates.keys() == roster.keys() and bool(request["gate_policy_reference"]), "Approved gate evidence required")
    captured = []
    completed = 0
    for key, line, binding in zip(ordered, lines, preflight["images"], strict=True):
        row = json.loads(line)
        # The conventional publisher always writes sorted compact JSON and one LF.
        from scripts.offline_ocr_batch_v1 import json_bytes
        require(json_bytes(row) == line and all(row[k] == binding[k] for k in binding)
                and row["environment"] == preflight["environment"]
                and row["source_manifest"] == preflight["source_manifest"], "Terminal record mismatch")
        image = roster[key]
        png = binding["processed_png"]
        raster = binding["bgr8"]
        require(binding["capture_id"] == image["capture_id"]
                and binding["original"]["sha256"] == image["original_sha256"]
                and ((png is None and raster is None and image["png_sha256"] is None)
                     or (png is not None and raster is not None and png["sha256"] == image["png_sha256"]
                         and digest_ok(raster["sha256"]) and all(
                            type(png[k]) is int and 0 < png[k] == raster[k] <= 1600 for k in ("width", "height")))),
                "Capture or derivative crosswalk differs.")
        status = row["status"]
        require(status in {"COMPLETED", "FAILED", "UNAVAILABLE", "NOT_RUN"}, "Invalid terminal status")
        payload = row["recognition"]
        if status == "COMPLETED":
            from pipeline.subprocess_ocr_provider import recognition_payload
            require(png is not None and row["error"] is None, "Unbound completed OCR.")
            recognition_payload(payload, raster["width"], raster["height"])
            completed += 1
        else:
            require(payload is None and bool(row["error"]), "Invalid terminal disposition.")
        evidence = gates[key]
        line_sha = sha256(line).hexdigest()
        require(evidence["recognition_row_sha256"] == line_sha and
                evidence["gate_policy_reference"] == request["gate_policy_reference"], "Unbound gate evidence")
        reasons = evidence["result"]["reasons"]
        if status in {"UNAVAILABLE", "NOT_RUN"}:
            require(("ACQUISITION_" + status) in reasons, "Missing approved terminal-distinction reason.")
        if status != "COMPLETED" or not payload["rec_texts"]:
            require(evidence["result"]["decision"] == "INSUFFICIENT", "Unavailable source requires insufficiency.")
        observed = {
            "receipt_id": key, "image_id": "img-" + sha256(key.encode()).hexdigest()[:32], "status": status,
            "original_sha256": image["original_sha256"], "png_sha256": image["png_sha256"],
            "bgr8_sha256": None if raster is None else raster["sha256"],
            "width": None if raster is None else raster["width"], "height": None if raster is None else raster["height"],
            "processing_profile_reference": profile, "session_sha256": pins["authorization_sha256"],
            "recognition_row_sha256": line_sha, "acquisition": pins, "payload": payload,
        }
        package(key, image, observed, evidence["result"], profile, batch_evidence=True)
        captured.append((key, observed, evidence["result"]))
    require(completed == summary["completed"] and
            summary["status"] == ("COMPLETED" if completed == len(roster) and not summary["halt_reason"] else "INCOMPLETE"),
            "Batch completion summary differs.")
    entries = {}
    for ordinal, (key, observed, gate) in enumerate(captured, 1):
        pin = write_artifact(out, f"capture-{ordinal:06}.json", observed)
        gate_pin = write_artifact(out, f"gate-{ordinal:06}.json", {
            "capture_sha256": pin["sha256"], "gate_policy_reference": request["gate_policy_reference"], "result": gate,
        })
        entries[key] = {"capture": pin, "gate": gate_pin}
    return write_artifact(out, "captures-and-gates.json", entries)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("capture", "assemble", "batch-to-captures"))
    cli.add_argument("--request", required=True)
    cli.add_argument("--sha256", required=True)
    args = cli.parse_args()
    try:
        request = read_json({"path": args.request, "sha256": args.sha256})
        require(request["schema"] == "pantryproof-research-ocr-v1" and request["action"] == args.action and
                all(request[k] for k in ("authorization_reference", "finalized_corpus_approval_reference",
                                         "processing_profile_reference")), "Approved research request required")
        roster = cohort(request)
        out = checked_path(request["output_directory"])
        require(out.is_dir() and not any(out.iterdir()), "Existing empty private output directory required")
        if args.action == "batch-to-captures":
            require(request.get("conventional_batch") is True, "Explicit conventional batch mode required.")
        produce = {"capture": capture, "assemble": assemble, "batch-to-captures": batch_to_captures}[args.action]
        pin = produce(request, roster, out)
        print("RESEARCH_OCR_ARTIFACT", pin["sha256"])
    except Exception as exc:
        # Never send OCR text, private paths, images or malformed evidence to the console.
        print("RESEARCH_OCR_REFUSED", args.action, type(exc).__name__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
