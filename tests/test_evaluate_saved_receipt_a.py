"""Evaluation-only wiring with generated evidence and independent fixture truth."""
from dataclasses import asdict, replace
import json

import pytest

from evaluation.research_files import digest
from evaluation.research_runner_v0 import canonical_bytes, source_digest
from pipeline.baseline_b1 import extract_b1
from pipeline.baseline_b3 import apply_b3
from pipeline.contracts import FieldStatus, ReceiptExtractionStatus
from scripts import evaluate_saved_receipt_a as run
from test_research_execution_v1 import RULES, reference
from tests import test_baseline_b3 as baseline_fixtures


def save(path, record):
    data = canonical_bytes(record)
    path.write_bytes(data)
    return digest(data)


@pytest.fixture
def archive(monkeypatch, tmp_path):
    session = tmp_path / "fixture-session"
    session.mkdir()
    monkeypatch.setattr(run, "SESSION", session)
    fixture = baseline_fixtures.BaselineB3Tests()
    b2 = fixture.b2_result(fixture.simple_tokens())
    source = b2.receipt_output.source_evidence
    out = b2.receipt_output
    b2 = replace(b2, receipt_output=replace(
        out, extraction_status=ReceiptExtractionStatus.PARTIAL,
        purchase_date=replace(out.purchase_date, status=FieldStatus.UNRESOLVED, value=None, confidence=None,
                              unresolved_reason="fixture ambiguity"),
        receipt_total=replace(out.receipt_total, status=FieldStatus.MISSING, value=None, confidence=None,
                              source_token_ids=(), unresolved_reason="fixture absence"),
    ))
    baselines = {"B1": extract_b1(source), "B2": b2, "B3": apply_b3(b2)}
    records = {
        "session.json": dict(scope="RECEIPT_A_CONVENTIONAL_DEVELOPMENT_ONLY", formal_research=False,
                             receipt_id=run.RECEIPT_ID, original_sha256=run.ORIGINAL_SHA),
        "ocr.json": dict(source=asdict(source), source_binding=True, source_sha256=source_digest(source),
                         original_sha256=run.ORIGINAL_SHA),
        "methods.json": dict(source_sha256=source_digest(source), methods={
            **{name: {"receipt_output": asdict(result.receipt_output)} for name, result in baselines.items()},
            "PROPOSED": {"state": "NOT_READY"},
        }),
        "evaluation.json": {"status": "BLOCKED"},
        "receipt-review-v1.json": {"fixture": True},
    }
    pins = {name: save(session / name, record) for name, record in records.items()}
    pins["outcome.json"] = save(session / "outcome.json", dict(
        receipt_id=run.RECEIPT_ID, original_sha256=run.ORIGINAL_SHA, session_sha256=pins["session.json"],
        review_sha256=pins["receipt-review-v1.json"], status="OCR_COMPLETED"))
    monkeypatch.setattr(run, "ARCHIVE_SHA", pins)
    return session


def finalize_fixture(archive):
    return save(archive.parent / "receipt-a-reference.json", dict(
        capture_id=run.RECEIPT_ID, original_sha256=run.ORIGINAL_SHA, source="INDEPENDENT_IMAGE",
        reference=asdict(reference(run.RECEIPT_ID, ("MILK", "RICE"))),
        comparison_rules=asdict(RULES), matcher_threshold="0",
    ))


def test_missing_reference_checks_archive_without_comparison(archive, monkeypatch, capsys):
    def refused_matcher(*_):
        pytest.fail("Preflight started the matcher")

    monkeypatch.setattr(run, "unicode_matcher", refused_matcher)
    assert run.main(["--check"]) == 0
    assert "INDEPENDENT_REFERENCE_ABSENT" in capsys.readouterr().out
    assert run.main(["--reference-sha256", "0" * 64]) == 2
    assert not (archive / run.OUTPUT_NAME).exists()


def test_saved_comparison_retains_missing_rows_status_and_original_artifacts(archive):
    ref_sha = finalize_fixture(archive)
    flags = ["--reference-sha256", ref_sha]
    assert run.main(["--check", *flags]) == 0
    assert not (archive / run.OUTPUT_NAME).exists()
    assert run.main(flags) == 0
    path = archive / run.OUTPUT_NAME
    data = path.read_bytes()
    packet = json.loads(data)
    assert packet["scope"] == "DEVELOPMENT ONLY" and packet["reference_packet_sha256"] == ref_sha
    assert packet["matcher_threshold"] == "0" and packet["rules_sha256"] == RULES.sha256
    assert set(packet["methods"]) == {"B1", "B2", "B3", "PROPOSED"}
    assert packet["methods"]["PROPOSED"] == {"status": "NOT_READY", "scored": False}
    b2 = packet["methods"]["B2"]
    unmatched, = b2["rows"]["reference_only"]
    assert sum(f["match"] == "MISSED_REFERENCE" for f in b2["fields"] if f["reference_row_id"] == unmatched) == 4
    assert any(f["prediction_status"] == "UNRESOLVED" and f["role"] == "PURCHASE_DATE" for f in b2["fields"])
    assert any(f["prediction_status"] == "MISSING" and f["role"] == "RECEIPT_TOTAL" for f in b2["fields"])
    assert run.main(flags) == 2
    assert path.read_bytes() == data
    assert all(digest((archive / name).read_bytes()) == sha for name, sha in run.ARCHIVE_SHA.items())


@pytest.mark.parametrize("tamper", ("methods.json", "receipt-a-reference.json"))
def test_tampered_inputs_refuse_before_comparison(archive, tamper, monkeypatch):
    ref_sha = finalize_fixture(archive)
    path = (archive.parent if tamper.startswith("receipt-a-") else archive) / tamper
    path.write_bytes(path.read_bytes() + b"\n")

    def refused_matcher(*_):
        pytest.fail("Tampered input reached the matcher")

    monkeypatch.setattr(run, "unicode_matcher", refused_matcher)
    assert run.main(["--reference-sha256", ref_sha]) == 2
    assert not (archive / run.OUTPUT_NAME).exists()
