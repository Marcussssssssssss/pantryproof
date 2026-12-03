"""Synthetic software checks only. No native process, model or receipt data."""
import pytest

from evaluation.research_files import read_ocr, write_artifact
from scripts import research_ocr as export


def observation():
    image = {"original_sha256": "a" * 64, "png_sha256": "b" * 64}
    capture = dict(image, receipt_id="r1", image_id="img-1", status="COMPLETED",
                   processing_profile_reference="fixture", payload={"rec_texts": ["X"],
                   "rec_boxes": [[0, 0, 3, 4]]})
    gate = {"receipt_id": "r1", "gate_result_id": "g1", "decision": "SUFFICIENT", "reasons": []}
    return image, capture, gate


@pytest.mark.parametrize("failed", [True, False])
def test_one_shared_file_round_trips(tmp_path, failed):
    image, capture, gate = observation()
    if failed:
        capture.update(status="FAILED", payload=None)
        gate.update(decision="INSUFFICIENT", reasons=["recorded failure"])
    cap = write_artifact(tmp_path, "capture.json", capture)
    g = write_artifact(tmp_path, "gate.json", dict(result=gate, capture_sha256=cap["sha256"], gate_policy_reference="g"))
    entries = write_artifact(tmp_path, "entries.json", {"r1": dict(capture=cap, gate=g)})
    pin = export.assemble(dict(captures_and_gates=entries, gate_policy_reference="g",
                               processing_profile_reference="fixture"), {"r1": image}, tmp_path)
    source, = read_ocr(pin, {"r1"})
    assert source.source.processing_status.value == ("OCR_FAILED" if failed else "OCR_COMPLETED")
    assert len(source.source.tokens) == (0 if failed else 1)


def test_cross_receipt_and_unavailable_refused():
    image, capture, gate = observation()
    with pytest.raises(ValueError):
        export.package("other", image, capture, gate, "fixture")
    capture.update(status="UNAVAILABLE", payload=None)
    with pytest.raises(ValueError):
        export.package("r1", image, capture, gate, "fixture")


def test_held_out_gate_precedes_image_roster_access(monkeypatch):
    monkeypatch.setattr(export, "read_manifest", lambda _: object())
    monkeypatch.setattr(export, "read_json", lambda _: pytest.fail("Read a sealed roster"))
    with pytest.raises(ValueError, match="custodian"):
        export.cohort({"manifest": {}, "role": "HELD_OUT_TEST"})


def test_partition_or_reserved_image_refused(monkeypatch):
    from types import SimpleNamespace as NS
    manifest = NS(partitions=[NS(role=export.PartitionRole.TRAINING, partition_id="train")],
                  cohorts=[NS(cohort_id="primary", receipt_ids=["r1"])],
                  receipts=[NS(partition_id="train", receipt_id="r1")])
    monkeypatch.setattr(export, "read_manifest", lambda _: manifest)
    reserved_pin = {"sha256": "a137078f3f8ba0e420e0f7e387e9cec58cc9d052733b99a2780313242ea797ae"}
    request = dict(role="TRAINING", cohort_id="primary", manifest={}, image_roster="roster", reserved_images=reserved_pin)
    roster = {"unexpected": {}}
    monkeypatch.setattr(export, "read_json", lambda pin: roster if pin == "roster" else {"reserved":"c" * 64})
    with pytest.raises(ValueError, match="roster mismatch"):
        export.cohort(request)
    roster.clear()
    roster["r1"] = dict(capture_id="alias", original_sha256="c" * 64, png_sha256="f" * 64)
    with pytest.raises(ValueError, match="reserved"):
        export.cohort(request)


def test_fixed_png_and_real_frame_preparation_only():
    from scripts import diagnose_generated_startup as diag
    context = diag.backend.t10.LocalImageProcessingContextV0(diag.monotonic() + 20, diag.Event())
    frame = diag.generated_frame(context)
    assert frame.binding.encoded_sha256 == diag.IMAGE_SHA
    assert frame.binding.bgr8_sha256 == diag.RASTER_SHA
    assert len(frame.packed_bgr8) == 1100 * 700 * 3


def test_generated_dispatch_is_single_use_and_reports_cleanup(monkeypatch, tmp_path, capsys):
    from types import SimpleNamespace
    from scripts import diagnose_generated_startup as diag

    calls = []
    session = SimpleNamespace(revoke=lambda: calls.append("revoke"))
    controls = SimpleNamespace(violation_seen=lambda profile: False)
    profile = object()
    monkeypatch.setattr(diag, "PRIVATE", tmp_path)
    monkeypatch.setattr(diag, "verify_package", lambda path, session_sha, proposal_sha: None)
    monkeypatch.setattr(diag, "checked_session", lambda path, digest: (profile, session, controls))
    monkeypatch.setattr(diag.backend, "_scratch_absent", lambda profile: True)

    def fake(frame, context):
        assert diag.backend.t13._PROTOTYPE_RUNTIME == (profile, controls)
        calls.append(frame.binding.encoded_sha256)
        return SimpleNamespace(binding=frame.binding, native_stopped=True, cleanup_confirmed=True,
                               status=SimpleNamespace(value="COMPLETED"))

    monkeypatch.setattr(diag.backend.t13, "SupervisedNativeLocalImageExecutorV0", lambda *a, **kw: fake)
    assert diag.run(tmp_path / "example", "d" * 64, "e" * 64) == 0
    assert "TEARDOWN_CONFIRMED" in capsys.readouterr().out
    with pytest.raises(FileExistsError):
        diag.run(tmp_path / "example", "d" * 64, "e" * 64)
    assert calls == [diag.IMAGE_SHA, "revoke"]
    assert diag.backend.t13._PROTOTYPE_RUNTIME is None
