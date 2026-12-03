"""Task 08 host-side diagnostic. Fixed L05 bytes, one supervised call, no service."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from threading import Event
from time import monotonic, monotonic_ns

from pipeline.native_local_image_dev_controls_v0 import PROTOTYPE_SCOPE, _offline_sample, _prototype_control_bytes
from scripts import dev_local_image_backend_v0 as backend


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = Path(r"C:\Users\Marcus\AppData\Local\PantryProofPrototypeSession")
DRAFT_SHA = "08f59524a1e853ebce7c36eb016aa102de1c0d2be0fc9c3ad2e7c8de8592901f"
IMAGE_SHA = "4bb6cdd2b0bbc7e0652d622ed0a5959c2fca05155444358af5ec8596f376578e"
RASTER_SHA = "4cdf6c56f44a79e5dadcda03ee5bc51238621f83c4236737aa1847e846f2d1d9"


def verify_package(path, session_sha, proposal_sha):
    """Verify exact approval bytes and all three artifact identities without starting a session."""
    epoch = re.fullmatch(r"prototype_session_([0-9]+)\.json", path.name)
    if not epoch or path.parent != PRIVATE or path.resolve() != path:
        raise ValueError("Diagnostic manifest path")
    manifest = backend._read_manifest(str(path), session_sha, scope=PROTOTYPE_SCOPE)
    proposal_path = PRIVATE / f"task08_{session_sha}.proposal.json"
    if proposal_path.resolve() != proposal_path:
        raise ValueError("Diagnostic proposal path")
    with proposal_path.open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096 or sha256(raw).hexdigest() != proposal_sha:
        raise ValueError("Diagnostic proposal digest")
    proposal = json.loads(raw.decode("utf-8"), object_pairs_hook=backend.t13._unique_pairs)
    driver = Path(__file__).resolve()
    expected = {
        "scope": "TASK08_ONE_L05_GENERATED_ONLY",
        "manifest": str(path),
        "sha256": session_sha,
        "controls": manifest["profile"]["controls_manifest"],
        "imageSha256": IMAGE_SHA,
        "wrapper": sha256(driver.with_suffix(".ps1").read_bytes()).hexdigest().upper(),
        "driver": sha256(driver.read_bytes()).hexdigest().upper(),
        "faultMetadataAllowedForConsideration": "Existing Event 1000 only, separate opt-in",
    }
    if proposal != expected:
        raise ValueError("Diagnostic proposal cross-reference")
    controls = backend._parse_pin(expected["controls"])
    controls_path = PRIVATE / f"prototype_controls_{epoch[1]}.json"
    if Path(controls.path) != controls_path or controls_path.resolve() != controls_path:
        raise ValueError("Diagnostic controls path")
    _prototype_control_bytes(controls)


def generated_frame(context):
    path = ROOT / "data/working/ocr_smoke/synthetic_receipt.png"
    with path.open("rb") as stream:
        png = stream.read(27970)
    if len(png) != 27969 or sha256(png).hexdigest() != IMAGE_SHA:
        raise ValueError("L05 identity")
    presentation = backend.LocalImagePresentationContextV0("req-l05", "img-l05", "rct-l05", "l05")
    request = backend.t10.LocalImageOcrRequestV0(presentation, backend.http.CONTENT_TYPE, png, IMAGE_SHA, "gat-l05")
    frame, _, _ = backend._prepare_frame(request, context)
    if (frame.binding.width, frame.binding.height, frame.binding.bgr8_sha256) != (1100, 700, RASTER_SHA):
        raise ValueError("L05 raster")
    return frame


def checked_session(path, approved):
    if (path.resolve().parent != PRIVATE or path.is_symlink() or not path.name.startswith("prototype_session_")
            or os.environ.get(backend.http.TOKEN_ENV) or os.environ.get("COMPUTERNAME", "").upper() != "FACHOLE"):
        raise ValueError("Session scope")
    final = backend._read_manifest(str(path), approved, scope=PROTOTYPE_SCOPE)
    draft = backend._read_manifest(str(ROOT / "config/prototype_manifest.draft.json"), DRAFT_SHA, scope=PROTOTYPE_SCOPE)
    static = deepcopy(final)
    control = static["profile"].pop("controls_manifest")
    static["profile"]["controls_manifest"] = None
    if static != draft or Path(control["path"]).resolve().parent != PRIVATE:
        raise ValueError("Frozen candidate")
    launch = backend._prepare_prototype_launch(final)
    deadline = backend._preflight_deadline()
    for pin in launch.source_pins:
        backend._verify_file(pin, deadline)
    backend._check_runtime(launch.profile, None, deadline)
    session = backend.PrototypeSessionV1(launch.profile)
    controls = backend.PrototypeLocalImageHostControlsV1(session)
    native = backend.t13
    session.observe_runtime(lambda: native._QUARANTINED is not None, lambda: controls.violation_seen(launch.profile))
    if (any(x is not None for x in (native._PROTOTYPE_RUNTIME, native._AUTHORIZED_RUNTIME,
                                    native._DEVELOPMENT_RUNTIME, native._QUARANTINED))
            or not session.permits(monotonic() + backend.http.Deadlines().overall)
            or not controls.approve(launch.profile, deadline)
            or not _offline_sample(monotonic_ns() + 2_000_000_000)):
        raise ValueError("Host controls")
    return launch.profile, session, controls


def run(path, approved, proposal_sha):
    verify_package(path, approved, proposal_sha)
    profile, session, controls = checked_session(path, approved)
    native = backend.t13
    context = backend.t10.LocalImageProcessingContextV0(monotonic() + backend.http.Deadlines().processing, Event())
    frame = generated_frame(context)
    executor = native.SupervisedNativeLocalImageExecutorV0(profile, controls, prototype=True)
    # Observe the existing host finish method. Do not alter worker code, launch flags or exit handling.
    observations = {}
    finish = native._WindowsAttempt.finish.__code__

    def observe(call, event, result):
        if event == "return" and call.f_code is finish:
            attempt = call.f_locals["self"]
            observations.update(pid=attempt.process.pid, code=attempt.exit_code, forced=attempt.forced)

    if sys.getprofile() is not None:
        raise ValueError("Unexpected host profiler")
    marker = PRIVATE / f"task08_{approved}.consumed"
    with marker.open("x", encoding="ascii") as stream:
        stream.write("Single L05 diagnostic consumed before dispatch.\n")
    try:
        native._PROTOTYPE_RUNTIME = (profile, controls)
        sys.setprofile(observe)
        try:
            completion = executor(frame, context)
        finally:
            sys.setprofile(None)
        if observations.get("pid"):
            print(f"WORKER_PID {observations['pid']}")
        code = observations.get("code")
        if type(code) is int:
            print(f"WORKER_EXIT 0x{code & 0xffffffff:08X} FORCED {int(observations['forced'])}")
        complete = completion.status.value == "COMPLETED" and completion.binding == frame.binding
        clean = (completion.native_stopped and completion.cleanup_confirmed and native._QUARANTINED is None
                 and not controls.violation_seen(profile) and backend._scratch_absent(profile))
        print("OCR_COMPLETED" if complete else "OCR_COMPLETION_UNCONFIRMED")
        print("TEARDOWN_CONFIRMED" if clean else "TEARDOWN_UNCONFIRMED_QUARANTINE")
        return 0 if complete and clean else 2
    finally:
        session.revoke()
        native._PROTOTYPE_RUNTIME = None


if __name__ == "__main__":
    try:
        if len(sys.argv) != 5:
            raise ValueError("Session and proposal digests required")
        action, manifest_path, session_sha, proposal_sha = sys.argv[1:]
        if action == "--verify-package":
            verify_package(Path(manifest_path), session_sha, proposal_sha)
            print("DIAGNOSTIC_PACKAGE_IDENTITIES_OK")
            exit_code = 0
        elif action == "--approved-generated-only":
            exit_code = run(Path(manifest_path), session_sha, proposal_sha)
        else:
            raise ValueError("Explicit generated-only approval required")
    except Exception:
        print("DIAGNOSTIC_REFUSED_OR_INTERRUPTED", file=sys.stderr)
        exit_code = 2
    raise SystemExit(exit_code)
