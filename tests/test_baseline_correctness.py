"""Regression coverage for the separately enabled baseline corrections."""

import pytest

from pipeline import layout_b2
from pipeline.baseline_b1 import extract_b1, extract_b1_corrected
from pipeline.baseline_b3 import apply_b3
from pipeline.contracts import FieldStatus
from tests import test_layout_b2


@pytest.fixture
def fixture():
    return test_layout_b2.LayoutB2Tests()


def _with_header(fixture, *tokens):
    base = tuple(t for t in fixture.simple_tokens() if t.token_id not in {"date-label", "date-value"})
    return fixture.evidence((*base, *tokens))


@pytest.mark.parametrize("extract", [extract_b1_corrected, layout_b2.extract_b2_corrected])
@pytest.mark.parametrize("suffix", ["04:37:46 PM", "Shift : 001 POS : 004", "TIME 16:25 | REGISTER #7"])
def test_anchored_date_keeps_only_date_token(fixture, extract, suffix):
    source = _with_header(
        fixture,
        fixture.token("date-label", "Date :", 10, 20),
        fixture.token("date-value", "2026-01-20", 60, 20, width=90),
        fixture.token("metadata", suffix, 175, 20, width=230),
    )
    field = extract(source).receipt_output.purchase_date
    assert field.status is FieldStatus.EXTRACTED
    assert field.value == "2026-01-20"
    assert field.source_token_ids == ("date-value",)


@pytest.mark.parametrize("extract", [extract_b1_corrected, layout_b2.extract_b2_corrected])
@pytest.mark.parametrize(("lines", "status", "value"), [
    (("2026-01-20",), FieldStatus.EXTRACTED, "2026-01-20"),
    (("Date: 2026-01-20", "Date: 2026-01-20 SHIFT: 01"), FieldStatus.EXTRACTED, "2026-01-20"),
    (("Date: 2026-01-20", "Purchase Date: 2026-01-21"), FieldStatus.UNRESOLVED, None),
    (("Date: 2026-01-20", "2026-01-21"), FieldStatus.UNRESOLVED, None),
    (("Date: 31/02/2026 16:25",), FieldStatus.UNRESOLVED, None),
    (("Date: 11/12/2026 16:25",), FieldStatus.UNRESOLVED, None),
    (("Expiry Date: 2026-01-20",), FieldStatus.MISSING, None),
    (("Receipt #888 2026-01-20", "REF 3918281 04:37:46"), FieldStatus.MISSING, None),
    (("Date: 20/01/26 16:25",), FieldStatus.UNRESOLVED, None),
    (("20/01/26",), FieldStatus.UNRESOLVED, None),
    (("Date: 2026-01-20 2026-01-21",), FieldStatus.UNRESOLVED, None),
])
def test_purchase_date_evidence_boundaries(fixture, extract, lines, status, value):
    source = _with_header(fixture, *(
        fixture.token(f"date-{i}", text, 10, 14 + 16 * i, width=240)
        for i, text in enumerate(lines)
    ))
    field = extract(source).receipt_output.purchase_date
    assert (field.status, field.value) == (status, value)
    if status is FieldStatus.EXTRACTED:
        assert field.source_token_ids == ("date-0",)
    if len(lines) == 2 and status is FieldStatus.UNRESOLVED:
        assert set(field.source_token_ids) == {"date-0", "date-1"}


def test_date_correction_preserves_four_digit_grammar_and_b3_normalization(fixture):
    source = _with_header(fixture, fixture.token("date", "Date: 20/01/2026 16:25", 10, 20, width=215))
    assert extract_b1(source).receipt_output.purchase_date.status is FieldStatus.UNRESOLVED
    assert layout_b2.extract_b2(source).receipt_output.purchase_date.status is FieldStatus.UNRESOLVED
    b2 = layout_b2.extract_b2_corrected(source, recover_empty_rows=False)
    assert b2.receipt_output.purchase_date.value == "20/01/2026"
    field = apply_b3(b2).receipt_output.purchase_date
    assert field.value == "2026-01-20"
    assert field.source_token_ids == ("date",)


@pytest.fixture
def ambiguous_receipt(fixture):
    specs = [
        ("store", "TEST GROCERY MART", 20, 0),
        ("date", "Date: 2026-01-20", 10, 18),
        ("first", "MILK 2 x 3.50 7.00", 10, 43),
        ("before", "AMBIGUOUS LEFT TEXT", 10, 67),
        ("unresolved", "BOTTLE 2.000 2.35 4.70", 10, 79),
        ("after", "AMBIGUOUS RIGHT TEXT", 10, 91),
        ("last", "RICE 1 x 6.00 6.00", 10, 119),
        ("total", "TOTAL 13.00", 10, 150),
    ]
    return fixture.evidence(tuple(fixture.token(key, text, x, y, width=230) for key, text, x, y in specs))


def test_empty_row_recovery_preserves_siblings_headers_and_source(ambiguous_receipt):
    with pytest.raises(ValueError, match="requires extracted OCR-backed field evidence"):
        layout_b2.extract_b2_corrected(ambiguous_receipt, recover_empty_rows=False)

    observed = layout_b2.extract_b2_corrected(ambiguous_receipt, recover_date_spans=False)
    assert observed == layout_b2.extract_b2_corrected(ambiguous_receipt, recover_date_spans=False)
    output = observed.receipt_output
    assert output.source_evidence is ambiguous_receipt
    assert (output.store_name.value, output.purchase_date.value, output.receipt_total.value) == (
        "TEST GROCERY MART", "2026-01-20", "13.00",
    )
    assert [row.description.value for row in output.items] == ["MILK", "RICE"]
    assert [row.description.source_token_ids for row in output.items] == [("first",), ("last",)]
    for row, key in zip(output.items, ("first", "last"), strict=True):
        assert all(field.source_token_ids == (key,) for field in row.fields)
    diagnostic, = observed.row_diagnostics
    assert set(diagnostic.source_token_ids) == {"before", "unresolved", "after"}
    assert "no extracted OCR-backed field" in diagnostic.reason
    b3 = apply_b3(observed)
    assert b3.original_b2_result.row_diagnostics == observed.row_diagnostics
    assert [row.description.value for row in b3.receipt_output.items] == ["milk", "rice"]
    assert b3.receipt_output.receipt_total.source_token_ids == ("total",)


def test_empty_row_recovery_leaves_unrelated_exception_visible(monkeypatch, ambiguous_receipt):
    def fail(*args, **kwargs):
        raise ValueError("Unrelated row-contract failure")

    monkeypatch.setattr(layout_b2, "ReceiptItemRow", fail)
    with pytest.raises(ValueError, match="Unrelated row-contract failure"):
        layout_b2.extract_b2_corrected(ambiguous_receipt)
