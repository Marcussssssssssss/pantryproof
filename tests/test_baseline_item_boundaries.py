"""Focused regression coverage for BC03, BC04, and BC05."""

import pytest

from pipeline.baseline_b1 import extract_b1_corrected
from pipeline.baseline_b3 import apply_b3
from pipeline.baseline_item_boundaries import financial_row_indices, product_description_start
from pipeline.contracts import FieldStatus
from pipeline.layout_b2 import extract_b2_corrected
from tests import test_layout_b2


@pytest.fixture
def fixture():
    return test_layout_b2.LayoutB2Tests()


def _receipt(fixture, *lines):
    return fixture.evidence(tuple(
        fixture.token(key, text, 10, index * 19, width=240)
        for index, (key, text) in enumerate((("store", "TEST MARKET"), ("date", "Date: 2026-01-20 16:25"), *lines))
    ))


@pytest.mark.parametrize("extract", [extract_b1_corrected, extract_b2_corrected])
def test_financial_boundaries_keep_purchases_and_original_evidence(fixture, extract):
    source = _receipt(
        fixture, ("first", "NET TOTAL CEREAL 3.20"), ("subtotal", "SUB-TOTAL 3.20"),
        ("discount", "DISC 0.00"), ("rounding", "Rounding Adjustment : 0.00"),
        ("rounded", "Rounded Total (RM): 3.20"), ("settlement", "{3.20} TNG 3.20"),
        ("after", "PAYMENT PLAN BREAD 4.80"), ("total", "TOTAL 8.00"), ("change", "Cash Change 2.00"),
    )
    result = extract(source, recover_financial_boundaries=True)
    output = result.receipt_output
    assert output.source_evidence is source
    assert [row.description.value for row in output.items] == ["NET TOTAL CEREAL", "PAYMENT PLAN BREAD"]
    assert [row.description.source_token_ids for row in output.items] == [("first",), ("after",)]
    assert output.receipt_total.value == "8.00"
    assert output.purchase_date.value == "2026-01-20"
    assert any(token.token_id == "discount" for token in output.source_evidence.tokens)


def test_context_required_for_short_financial_fragments():
    assert financial_row_indices(("DISC 1.00", "RICE 4.00", "{4.00} TNG 4.00")) == frozenset()
    assert financial_row_indices(("SUB-TOTAL 4.00", "DISC 1.00", "TOTAL 3.00", "{3.00} TNG 3.00")) == {0, 1, 2, 3}


@pytest.mark.parametrize("extract", [extract_b1_corrected, extract_b2_corrected])
def test_description_preserves_numeric_names_and_repeated_purchases(fixture, extract):
    source = _receipt(
        fixture, ("one", "09555149224813 CHINA MAND 7.68"),
        ("two", "09555149224813 CHINA MAND 7.68"), ("numeric", "7 UP 2.00"),
        ("label", "SKU: S42 3 IN 1 COFFEE 4.00"), ("total", "TOTAL 21.36"),
    )
    result = extract(source, recover_description_boundaries=True)
    output = result.receipt_output
    assert [row.description.value for row in output.items] == ["CHINA MAND", "CHINA MAND", "7 UP", "3 IN 1 COFFEE"]
    assert [row.description.source_token_ids for row in output.items] == [("one",), ("two",), ("numeric",), ("label",)]
    assert len({row.row_id for row in output.items}) == 4
    assert result == extract(source, recover_description_boundaries=True)


def test_invalid_checksum_does_not_erase_numeric_prefix():
    assert product_description_start("09555149224811 NUMERIC NAME") == 0
    assert product_description_start("PLUM50 PREMIUM JAM") == 0


def test_promotion_cannot_seed_or_attach_but_remains_b3_source_evidence(fixture):
    source = fixture.evidence((
        fixture.token("store", "TEST MARKET", 10, 0, width=140),
        fixture.token("date", "Date: 2026-01-20 16:25", 10, 20, width=190),
        fixture.token("p", "Discount@23.88 (1.25)", 10, 44, width=140),
        fixture.token("item", "BELLY 2 x 3.00 6.00", 10, 55, width=195),
        fixture.token("discount", "DISCOUNT -1.25", 10, 70, width=140),
        fixture.token("t", "TOTAL 4.75", 10, 92, width=110),
    ))
    result = extract_b2_corrected(source, recover_description_boundaries=True)
    output = result.receipt_output
    row, = output.items
    assert row.description.value == "BELLY"
    assert row.description.source_token_ids == ("item",)
    b3 = apply_b3(result)
    assert b3.receipt_output.items[0].description.value == "belly"
    assert any(adjustment.source_slice.token_id == "discount" for adjustment in b3.adjustments)


def test_b1_weight_and_discount_column_never_consume_the_unit_price_as_quantity(fixture):
    source = _receipt(
        fixture, ("header", "DESC U.PRICE Disc AMOUNT"), ("weight", "0.475 Kg 37.00 0.00 17.58"),
        ("package", "CEREAL 500G 3.00"), ("ambiguous", "OATS 1.20 2.40"), ("total", "TOTAL 22.98"),
    )
    weight, package, ambiguous = extract_b1_corrected(source, recover_operand_boundaries=True).receipt_output.items
    assert (weight.quantity.value, weight.unit_price.value, weight.line_total.value) == ("0.475", "37.00", "17.58")
    assert weight.quantity.source_token_ids == ("weight",)
    assert weight.description.status is FieldStatus.UNRESOLVED
    assert package.description.value == "CEREAL 500G" and package.quantity.value is None
    assert ambiguous.quantity.status is FieldStatus.UNRESOLVED
    assert ambiguous.unit_price.status is FieldStatus.UNRESOLVED
    assert ambiguous.line_total.value == "2.40"


@pytest.mark.parametrize("extract", [extract_b1_corrected, extract_b2_corrected])
def test_explicit_fraction_and_unambiguous_two_amounts_are_preserved(fixture, extract):
    source = _receipt(fixture, ("item", "BELLY 0.475 x 37.00 17.58"), ("total", "TOTAL 17.58"))
    row, = extract(source, recover_operand_boundaries=True).receipt_output.items
    assert (row.quantity.value, row.unit_price.value, row.line_total.value) == ("0.475", "37.00", "17.58")


def test_b2_lone_left_column_amount_has_no_unit_price_credit(fixture):
    tokens = [fixture.token("store", "TEST MARKET", 10, 0, width=150)]
    for i, (name, unit, paid) in enumerate((("RICE", "4.00", "8.00"), ("MILK", "3.00", "6.00"), ("SOUP", "5.00", None))):
        y = 40 + 14 * i
        tokens.append(fixture.token(f"description-{i}", name, 10, y, width=55))
        tokens.append(fixture.token(f"unit-{i}", unit, 97, y, width=32))
        if paid is not None:
            tokens.append(fixture.token(f"paid-{i}", paid, 172, y, width=32))
    tokens.append(fixture.token("total", "TOTAL 19.00", 90, 102, width=114))
    source = fixture.evidence(tuple(tokens))
    legacy = extract_b2_corrected(source).receipt_output.items[-1]
    corrected = extract_b2_corrected(source, recover_operand_boundaries=True).receipt_output.items[-1]
    assert legacy.unit_price.value == "5.00"
    assert corrected.unit_price.status is FieldStatus.UNRESOLVED
    assert corrected.unit_price.source_token_ids == ("unit-2",)
    assert corrected.line_total.value is None
