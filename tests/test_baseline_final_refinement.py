"""BC05 refinement and BC06 grammar regressions on synthetic receipts."""

import pytest

from pipeline.baseline_b1 import extract_b1_corrected
from pipeline.baseline_b3 import apply_b3
from pipeline.baseline_date_span import BC06_POLICY_VERSION, BC06_RECEIPT_YEAR_INTERVAL
from pipeline.contracts import FieldStatus
from pipeline.layout_b2 import extract_b2_corrected
from tests import test_layout_b2


@pytest.fixture
def fixture():
    return test_layout_b2.LayoutB2Tests()


def _receipt(fixture, *middle):
    header_and_items = (("store", "TEST MARKET"), *middle, ("total", "TOTAL 20.00"))
    return fixture.evidence(tuple(
        fixture.token(name, text, 10, i * 20, width=265)
        for i, (name, text) in enumerate(header_and_items)
    ))


@pytest.mark.parametrize("extract", (extract_b1_corrected, extract_b2_corrected))
@pytest.mark.parametrize(("literal", "quantity", "unit", "total"), (
    ("MILK 3.50*1 3.50", "1", "3.50", "3.50"),
    ("CHICKEN 37.00 × 0.475 17.58", "0.475", "37.00", "17.58"),
))
def test_admitted_row_recovers_price_times_quantity(fixture, extract, literal, quantity, unit, total):
    source = _receipt(fixture, ("item", literal))
    row, = extract(source, recover_operand_boundaries=True, refine_operands=True).receipt_output.items
    assert (row.quantity.value, row.unit_price.value, row.line_total.value) == (quantity, unit, total)
    for field in (row.quantity, row.unit_price, row.line_total):
        assert field.source_token_ids == ("item",)


def test_split_regions_use_the_exact_operand_tokens_and_b3_inherits(fixture):
    source = fixture.evidence((
        fixture.token("store", "TEST MARKET", 10, 0, width=130),
        fixture.token("description", "MILK 500G", 10, 60, width=78),
        fixture.token("unit", "3.50", 107, 60, width=40),
        fixture.token("marker", "*", 153, 60, width=9),
        fixture.token("quantity", "1", 171, 60, width=12),
        fixture.token("paid", "3.50", 205, 60, width=40),
        fixture.token("total", "TOTAL 3.50", 128, 120, width=115),
    ))
    b2 = extract_b2_corrected(source, recover_operand_boundaries=True, refine_operands=True)
    output = apply_b3(b2).receipt_output
    item, = output.items
    assert (item.quantity.value, item.unit_price.value, item.line_total.value) == ("1", "3.50", "3.50")
    assert (item.quantity.source_token_ids, item.unit_price.source_token_ids, item.line_total.source_token_ids) == (
        ("quantity",), ("unit",), ("paid",),
    )
    assert b2 == extract_b2_corrected(source, recover_operand_boundaries=True, refine_operands=True)


@pytest.mark.parametrize("extract", (extract_b1_corrected, extract_b2_corrected))
def test_missing_or_ambiguous_operands_are_not_invented(fixture, extract):
    source = _receipt(fixture, ("a", "MILK 500G 3.50"), ("b", "JUICE 2.00*3.00 6.00"))
    base = extract(source, recover_operand_boundaries=True).receipt_output
    refined = extract(source, recover_operand_boundaries=True, refine_operands=True).receipt_output
    assert refined.items == base.items
    assert refined.items[0].quantity.value is None
    assert refined.items[0].unit_price.value is None


def test_barcode_is_never_an_unmarked_b1_quantity(fixture):
    source = _receipt(fixture, ("detail", "1x 9555658700075 5.50"), ("name", "BABY TOMATO"))
    assert extract_b1_corrected(source, recover_operand_boundaries=True, refine_operands=True).receipt_output.items == ()


def test_operand_only_candidate_produces_a_b2_diagnostic(fixture):
    source = _receipt(fixture, ("detail", "2.000 BTL. 1 2.35 4.70"), ("name", "PRESERVED HEADER"))
    output = extract_b2_corrected(source, recover_operand_boundaries=True, refine_operands=True)
    assert all(row.quantity.value is None for row in output.receipt_output.items)
    assert any("detail" in d.source_token_ids for d in output.row_diagnostics)


@pytest.mark.parametrize("extract", (extract_b1_corrected, extract_b2_corrected))
@pytest.mark.parametrize(("literal", "date"), (
    ("DATE: 20/01/26", "2026-01-20"),
    ("Transaction Date: 20-01-26 15:25", "2026-01-20"),
    ("Date: 13/06/202614:57", "2026-06-13"),
    ("Receipt: A0012346 13/06/202614:57", "2026-06-13"),
    ("SALESPERSON LEW DATE 19/03/2026", "2026-03-19"),
    ("DATE: 31/12/99", "2099-12-31"),
    ("DATE: 29/02/00", "2000-02-29"),
    ("DATE: 11/12/26", None),
    ("DATE: 31/02/26", None),
    ("DATE: 29/02/01", None),
    ("DATE: 13/06/202625:07", None),
    ("DATE: 20-01/26", None),
    ("EXPIRY DATE: 13/06/26", None),
    ("13/06/26", None),
    ("INVOICE NO: A001234 13/06/26", None),
))
def test_bc06_calendar_and_ownership(fixture, extract, literal, date):
    source = _receipt(fixture, ("date", literal), ("item", "MILK 3.00"), ("item2", "RICE 5.00"))
    result = extract(source, enhance_date_grammar=True).receipt_output.purchase_date
    assert result.value == date
    if date is not None:
        assert result.source_token_ids == ("date",)
        assert extract(source).receipt_output.purchase_date.value is None


@pytest.mark.parametrize("extract", (extract_b1_corrected, extract_b2_corrected))
def test_bc06_expiry_not_competing_and_true_conflicts_unresolved(fixture, extract):
    ok = _receipt(fixture, ("purchase", "DATE 13/06/26"), ("expiry", "EXPIRY DATE 14/06/26"),
                  ("item", "MILK 3.00"), ("second", "RICE 5.00"))
    assert extract(ok, enhance_date_grammar=True).receipt_output.purchase_date.source_token_ids == ("purchase",)
    conflict = _receipt(fixture, ("first", "DATE 13/06/26"), ("second", "DATE 14/06/2026"),
                        ("item", "MILK 3.00"), ("item2", "RICE 5.00"))
    observed = extract(conflict, enhance_date_grammar=True).receipt_output.purchase_date
    assert observed.status is FieldStatus.UNRESOLVED
    assert set(observed.source_token_ids) == {"first", "second"}


def test_bc06_named_clock_corroborates_receipt_id_and_b3_inherits(fixture):
    assert BC06_POLICY_VERSION == "bc06-receipt-date-v1"
    assert BC06_RECEIPT_YEAR_INTERVAL == (2000, 2099)
    source = _receipt(fixture, ("ref", "INVOICE NO: A001234 13/06/26"), ("clock", "Cashier: ANA 15:45"),
                      ("item", "MILK 3.00"), ("other", "RICE 5.00"))
    b2 = extract_b2_corrected(source, enhance_date_grammar=True)
    selected = apply_b3(b2).receipt_output.purchase_date
    assert (selected.value, selected.source_token_ids) == ("2026-06-13", ("ref",))
