"""Check Task 08 package identity with local fixture bytes and no native execution."""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from scripts import diagnose_generated_startup as diag


def write_json(path, value):
    raw = json.dumps(value).encode("utf-8")
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


@pytest.fixture
def package(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    monkeypatch.setattr(diag, "PRIVATE", tmp_path)
    controls_path = tmp_path / "prototype_controls_123.json"
    controls_sha = write_json(controls_path, {"test": "fixture only"})
    controls = {"path": str(controls_path), "sha256": controls_sha, "length": controls_path.stat().st_size}
    path = tmp_path / "prototype_session_123.json"
    session_sha = write_json(path, {"scope": diag.PROTOTYPE_SCOPE, "profile": {"controls_manifest": controls}})
    driver = Path(diag.__file__)
    proposal = {
        "scope": "TASK08_ONE_L05_GENERATED_ONLY", "manifest": str(path), "sha256": session_sha,
        "controls": controls, "imageSha256": diag.IMAGE_SHA,
        "wrapper": sha256(driver.with_suffix(".ps1").read_bytes()).hexdigest().upper(),
        "driver": sha256(driver.read_bytes()).hexdigest().upper(),
        "faultMetadataAllowedForConsideration": "Existing Event 1000 only, separate opt-in",
    }
    return path, session_sha, tmp_path / f"task08_{session_sha}.proposal.json", proposal


def test_independent_three_file_hashes_verify(package):
    path, session_sha, proposal_path, proposal = package
    proposal_sha = write_json(proposal_path, proposal)
    diag.verify_package(path, session_sha, proposal_sha)
    with pytest.raises(ValueError, match="proposal digest"):
        diag.verify_package(path, session_sha, proposal["controls"]["sha256"])
    with pytest.raises(RuntimeError, match="manifest identity"):
        diag.verify_package(path, proposal_sha, proposal_sha)


@pytest.mark.parametrize("field", ["scope", "manifest", "sha256", "imageSha256", "wrapper", "driver",
                                   "faultMetadataAllowedForConsideration", "controls.path", "controls.sha256",
                                   "controls.length"])
def test_rehashed_proposal_cannot_change_cross_references(package, field):
    path, session_sha, proposal_path, proposal = package
    if field.startswith("controls."):
        proposal["controls"][field.split(".")[1]] = "mismatch"
    else:
        proposal[field] = "mismatch"
    with pytest.raises(ValueError, match="cross-reference"):
        diag.verify_package(path, session_sha, write_json(proposal_path, proposal))


@pytest.mark.parametrize("replacement", [b"short", b'{"test": "fixture ONLY"}'])
def test_controls_bytes_verified_before_runtime_or_consumption(package, monkeypatch, replacement):
    path, session_sha, proposal_path, proposal = package
    proposal_sha = write_json(proposal_path, proposal)
    Path(proposal["controls"]["path"]).write_bytes(replacement)
    monkeypatch.setattr(diag, "checked_session", lambda *args: pytest.fail("Runtime reached with invalid controls"))
    with pytest.raises(diag.backend.t13.HostError, match="controls pin changed"):
        diag.run(path, session_sha, proposal_sha)
    assert not path.with_name(f"task08_{session_sha}.consumed").exists()


def test_matching_pins_cannot_point_at_another_sessions_controls(package):
    path, _, _, proposal = package
    controls_path = Path(proposal["controls"]["path"])
    other_path = controls_path.with_name("prototype_controls_456.json")
    other_path.write_bytes(controls_path.read_bytes())
    proposal["controls"]["path"] = str(other_path)
    session_sha = write_json(path, {"scope": diag.PROTOTYPE_SCOPE,
                                    "profile": {"controls_manifest": proposal["controls"]}})
    proposal["sha256"] = session_sha
    proposal_sha = write_json(path.with_name(f"task08_{session_sha}.proposal.json"), proposal)
    with pytest.raises(ValueError, match="controls path"):
        diag.verify_package(path, session_sha, proposal_sha)
