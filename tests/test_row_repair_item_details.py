"""Focused tests for both independent marked-detail reconstruction passes."""

from dataclasses import replace

import pytest

from pipeline.proposed import row_repair_fmh as fmh
from pipeline.proposed import row_repair_marked_detail as marked
from pipeline.proposed import row_repair_pipeline as pipeline
from tests.test_row_repair_description_first import _normal, _read
from tests.test_row_repair_price_first import _normal_price_first


def _row(key, text, y, *, x=20, width=315):
    return key, text, x, y, width


def _generic(specs):
    lines, tokens = _read(specs)
    return list(marked.iter_rows(lines, tokens, at_section_end=lambda line: pipeline._item_section_end(line, len(lines))))


def _family_header():
    return [_row("retailer", "FMH FROZEN FOODS SDN BHD", 0),
            _row("desc", "DESC PRICE Disc AMOUNT", 20),
            _row("column", "QTY UOM RATE RM RM", 40)]


def _bilingual(key, y, text, operands):
    return [_row(f"{key}-name", text, y), _row(f"{key}-han", "魚露瓶裝", y + 20, width=100),
            _row(f"{key}-detail", operands, y + 40, x=32)]


def _stage(specs, *, marked_on=False, fmh_on=False, i01=False, i02=False, donor_rows=(), family=""):
    lines, tokens = _read(specs)
    by_token = {token: line for line in lines for token in line.token_ids}
    return pipeline._stage_groups(
        family, lines, by_token, tokens, {"frozen_b3": {"rows": donor_rows}}, reconstruct=True,
        recover_description_first=i01, recover_price_before_description=i02,
        recover_marked_details=marked_on, recover_fmh_details=fmh_on,
    )


@pytest.mark.parametrize(("literal", "qty", "price", "paid"), [
    ("0% (Q1)@0.670 37.50 25.13 P", "0.670", "37.50", "25.13"),
    ("0.475 Kg 37.00 0.00 17.58", "0.475", "37.00", "17.58"),
    ("0.475 Kg 37.00 0.25 17.33", "0.475", "37.00", "17.33"),
    ("2 x RM 3.00 RM 6.00", "2", "3.00", "6.00"),
    ("WEIGHT: 0.5 KG UNIT PRICE: 20.00 PAID 10.00", "0.5", "20.00", "10.00"),
])
def test_marked_values_are_printed_and_tax_is_separate(literal, qty, price, paid):
    item, = _generic([_row("columns", "DESC QTY Price Disc Amount", 0),
                      _row("name", "BONELESS RIBS 500G", 20),
                      _row("marked", literal, 40)])
    assert {role: field.value for role, field in item.fields.items()} == {
        "description": "BONELESS RIBS 500G", "quantity": qty, "unit_price": price, "line_total": paid,
    }
    assert item.fields["quantity"].token_ids == ("marked",)
    assert item.fields["description"].token_ids == ("name",)


def test_missing_operand_remains_missing_and_unmarked_package_is_excluded():
    item, = _generic([_row("name", "FAMILY RICE 5KG", 20), _row("paid", "QTY 2 PAID 9.00", 40)])
    assert "unit_price" not in item.fields
    assert _generic([_row("name", "FAMILY RICE", 20), _row("ambiguous", "5KG 9.00", 40)]) == []
    assert _generic([_row("name", "FAMILY RICE", 20), _row("ambiguous", "QTY 22 3.00 6.00", 40)]) == []
    assert _generic([_row("name", "FAMILY RICE", 20),
                     _row("damaged", "QTY 1 99999999999999999999999999999999.00 6.00", 40)]) == []


def test_split_amount_and_fraction_require_same_block_and_arithmetic():
    specs = [("column-a", "Description QTY", 20, 20, 140), ("column-b", "Price", 210, 20, 55),
             ("column-c", "Amount", 310, 20, 65), _row("name", "BONELESS RIBS", 40, width=120),
             ("marked", "0% @1 9.00", 20, 60, 240), ("paid", "9.00", 315, 64, 60)]
    item, = _generic(specs)
    assert item.fields["line_total"].token_ids == ("paid",)
    assert _generic([*specs[:-1], ("paid", "6.00", 315, 64, 60)]) == []
    fraction = [_row("name", "FRESH RIBS", 20), ("qty", "0% @0.47", 20, 40, 125),
                ("unit", "44.00", 210, 40, 52), ("paid", "20.94 P", 310, 40, 60),
                ("digit", "6", 131, 60, 14)]
    item, = _generic(fraction)
    assert item.fields["quantity"].value == "0.476"
    assert set(item.fields["quantity"].token_ids) == {"qty", "digit"}
    assert _generic([*fraction[:-1], ("stray-digit", "6", 230, 60, 14)]) == []


def test_inline_unit_price_can_be_kept_with_unresolved_quantity():
    row, = _generic([_row("name", "LONG GRAIN RICE RM 24.40", 20),
                     _row("detail", "22 X RM 12.20", 40)])
    assert row.fill_only and "quantity" not in row.fields
    assert row.fields["unit_price"].value == "12.20"


def test_fmh_requires_printed_family_and_column_structure():
    specs = [*_family_header(), *_bilingual("a", 60, "FISH SAUCE 880G", "4,000 BTL. 1 2.35 9.40")]
    row, = _stage(specs, fmh_on=True)
    assert row["values"]["description"][0].token_ids == ("a-name",)
    assert row["values"]["quantity"][0].value == "4.000"
    assert _stage(specs, fmh_on=False) != [row]
    assert _stage(specs[1:], fmh_on=True) == _stage(specs[1:])
    assert _stage(specs[:1] + specs[3:], fmh_on=True) == _stage(specs[:1] + specs[3:])


def test_fmh_replaces_operand_only_row_and_does_not_merge_repeated_items():
    specs = [*_family_header(),
             *_bilingual("a", 60, "FISH SAUCE", "2.000 1KG 1 水 13.50 27.00"),
             *_bilingual("b", 120, "FISH SAUCE", "1.000 BT1. 1 * 2.35 2.35"),
             _row("end", "Sub Total 29.35", 180),
             *_bilingual("footer", 200, "FISH SAUCE", "4,000 BTL 1 2.35 9.40")]
    out = _stage(specs, fmh_on=True)
    assert [row["anchor"] for row in out] == [{"a-detail"}, {"b-detail"}]
    assert [row["values"]["description"][0].token_ids for row in out] == [("a-name",), ("b-name",)]
    assert _stage(reversed(specs), fmh_on=True) == out


def test_fmh_respects_discount_and_bilingual_adjacency():
    header = _family_header()
    receipts = [*header, *_bilingual("a", 60, "FISH SAUCE", "2,000 BTL 1 3.00 (1.00) 5.00")]
    row, = _stage(receipts, fmh_on=True)
    assert row["values"]["line_total"][0].value == "5.00"
    separated = [*header, _row("other", "WHOLE WHEAT FLOUR", 60), _row("a-name", "FISH SAUCE", 80),
                 _row("a-han", "魚露瓶裝", 100), _row("a-detail", "4,000 BTL 1 2.35 9.40", 120, x=32)]
    row, = _stage(separated, fmh_on=True)
    assert row["values"]["description"][0].value == "FISH SAUCE"


def test_existing_independent_owner_and_foreign_token_block_replacement():
    specs = [_row("name", "FRESH RIBS", 20), _row("marked", "0% @1 9.00 9.00", 40),
             _row("separate", "SEPARATE BUY", 65)]
    donor = {"fields": [
        {"field_name": "ITEM_DESCRIPTION", "status": "EXTRACTED", "value": "SEPARATE BUY", "source_token_ids": ("separate",)},
        {"field_name": "LINE_TOTAL", "status": "EXTRACTED", "value": "9.00", "source_token_ids": ("marked",)},
    ]}
    assert _stage(specs, marked_on=True, donor_rows=[donor]) == _stage(specs, donor_rows=[donor])
    lines, tokens = _read(specs)
    slot, = _generic(specs)
    slot = replace(slot, fields=slot.fields | {"line_total": replace(slot.fields["line_total"], token_ids=("unknown",))})
    groups = []
    pipeline._apply_bound_details(groups, [slot], {tid: l for l in lines for tid in l.token_ids}, tokens, len(lines))
    assert not groups


def test_marked_promotion_and_footer_boundary_and_switch_independence():
    specs = [_row("name", "POTATOES", 20), _row("detail", "0% @2 2.50 5.00", 40),
             _row("discount", "Discount (1.00)", 60), _row("total", "Total 4.00", 80),
             _row("later", "POTATOES", 100), _row("later-detail", "0% @2 2.50 5.00", 120)]
    assert [r["anchor"] for r in _stage(specs, marked_on=True)] == [{"detail"}]
    assert _stage(specs, fmh_on=True) == _stage(specs)
    for original, i01, i02 in ((_normal(), True, False), (_normal_price_first(), False, True)):
        assert _stage(original, i01=i01, i02=i02, marked_on=True, fmh_on=True) == _stage(original, i01=i01, i02=i02)
