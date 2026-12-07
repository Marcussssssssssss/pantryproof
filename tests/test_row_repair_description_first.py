"""Synthetic V3-I01 checks for source-bound description-first row recovery."""

from dataclasses import replace

from pipeline.baseline_b1 import _reading_order_lines
from pipeline.contracts import OcrSourceToken, Point
from pipeline.proposed import row_repair_description_first as recovery
from pipeline.proposed import row_repair_pipeline as pipeline


def _barcode(serial):
    body = f"501234567{serial:03d}"
    weight = sum(int(digit) * (3 if i % 2 == 0 else 1)
                 for i, digit in enumerate(reversed(body)))
    return body + str(-weight % 10)


def _read(specs):
    tokens = []
    for token_id, text, x, y, width in specs:
        tokens.append(OcrSourceToken("synthetic", token_id, text,
                                     (Point(x, y), Point(x + width, y), Point(x + width, y + 18),
                                      Point(x, y + 18)), 0.92))
    return _reading_order_lines(tokens), {token.token_id: token for token in tokens}


def _name(key, value, y, x=36):
    return (f"{key}-name", value, x, y, 140)


def _detail(key, y, code=1, operands="4.20*2", paid="8.40"):
    rows = [(f"{key}-operands", operands, 187, y, 83)]
    if code is not None:
        rows.append((f"{key}-code", _barcode(code), 43, y, 113))
    if paid is not None:
        rows.append((f"{key}-paid", paid, 297, y, 60))
    return rows


def _normal():
    return [_name("a", "NATURAL YOGURT", 20), *_detail("a", 40),
            _name("b", "BAKED OAT CRACKERS", 60), *_detail("b", 80, code=2)]


def _rows(specs):
    lines, tokens = _read(specs)
    return [fields for _, fields in recovery.iter_rows(lines, tokens,
                                                       at_section_end=lambda line: line.text.startswith("TOTAL"))]


def _groups(specs, *, enabled=True, donors=None):
    lines, tokens = _read(specs)
    by_token = {token: line for line in lines for token in line.token_ids}
    return pipeline._stage_groups("", lines, by_token, tokens, donors or {"frozen_b3": {"rows": []}},
                                  reconstruct=True, recover_description_first=enabled)


def test_description_then_barcode_paid_amount_keeps_each_field_source():
    first, second = _rows(_normal())
    assert [first[key].value for key in ("description", "quantity", "unit_price", "line_total")] == [
        "NATURAL YOGURT", "2", "4.20", "8.40",
    ]
    assert first["description"].token_ids == ("a-name",)
    assert first["unit_price"].token_ids == first["quantity"].token_ids == ("a-operands",)
    assert first["line_total"].token_ids == ("a-paid",)
    assert second["line_total"].token_ids == ("b-paid",)


def test_consecutive_same_barcode_rows_keep_one_description_and_distinct_amounts():
    specs = [_name("a", "LOOSE SNOW PEAS", 20), *_detail("a", 40),
             *_detail("b", 60, operands="3.15*2", paid="6.30"), *_detail("c", 80)]
    rows = _rows(specs)
    assert [r["line_total"].token_ids for r in rows] == [("a-paid",), ("b-paid",), ("c-paid",)]
    assert [r["description"].token_ids for r in rows] == [("a-name",)] * 3
    assert rows[1]["unit_price"].value == "3.15"


def test_wrapped_description_has_both_literal_source_spans():
    specs = [_name("a", "NATURAL YOGURT (", 20), _name("wrap", "FAMILY PACK)", 40, x=54),
             *_detail("a", 60), _name("b", "BAKED OAT CRACKERS", 80), *_detail("b", 100, code=2)]
    first, _ = _rows(specs)
    assert first["description"].value == "NATURAL YOGURT ( FAMILY PACK)"
    assert first["description"].token_ids == ("a-name", "wrap-name")


def test_promotion_corroborates_paid_amount_without_creating_a_discount_row():
    specs = [_name("a", "NATURAL YOGURT", 20), *_detail("a", 40, paid="6.00"),
             ("promotion", "Memb 3.00 -1.20*2", 39, 60, 150),
             _name("b", "BAKED OAT CRACKERS", 80), *_detail("b", 100, code=2)]
    first, second = _rows(specs)
    assert first["quantity"].value == "2"
    assert first["unit_price"].value == "4.20"
    assert first["line_total"].value == "6.00"
    assert first["line_total"].token_ids == ("a-paid",)
    assert second["description"].value == "BAKED OAT CRACKERS"


def test_conflicting_promotion_is_not_used_to_justify_a_paid_value():
    specs = [*_normal(), _name("c", "CHILLED YOGURT", 100), *_detail("c", 120, paid="6.00"),
             ("promotion", "Memb 3.00 -0.50*2", 39, 140, 150)]
    assert len(_rows(specs)) == 2


def test_incomplete_details_without_barcode_or_paid_amount_fall_back():
    specs = [*_normal(), _name("c", "CHILLED YOGURT", 100), *_detail("c", 120, code=None),
             _name("d", "SAVOURY BISCUITS", 140), *_detail("d", 160, paid=None)]
    assert len(_rows(specs)) == 2


def test_paid_amount_alone_is_not_used_to_invent_missing_operands():
    specs = [*_normal(), _name("c", "CHILLED YOGURT", 100), *_detail("c", 120, operands="4.202")]
    third = _rows(specs)[2]
    assert set(third) == {"description", "line_total"}


def test_ambiguous_adjacent_description_and_large_vertical_gap_fall_back():
    specs = [*_normal(), _name("c", "CHILLED YOGURT", 100), _name("d", "SAVOURY BISCUITS", 120),
             *_detail("d", 140), _name("e", "RICE CRACKERS", 160), *_detail("e", 230)]
    assert len(_rows(specs)) == 2


def test_ambiguous_split_numeric_band_uses_only_the_separate_paid_box():
    specs = [*_normal(), _name("c", "CHILLED YOGURT", 100),
             ("c-code", _barcode(3), 43, 120, 113), ("c-operands", "420-2", 187, 120, 83),
             ("c-paid", "6.00", 297, 130, 60), ("promotion", "Memb 3.00 -1.20*2", 39, 150, 150)]
    lines, tokens = _read(specs)
    # Match the retained OCR case: complementary boxes overlap by 8 px and
    # use distinct reading lines. Increase the leading line's box height
    # without widening the intervening fragment or changing token ownership.
    leading, amount = lines[5:7]
    assert leading.token_ids == ("c-code", "c-operands") and amount.token_ids == ("c-paid",)
    lines = (*lines[:5], replace(leading, bottom=144, ambiguous_cluster=True),
             replace(amount, ambiguous_cluster=True), *lines[7:])
    rows = list(recovery.iter_rows(lines, tokens, at_section_end=lambda line: False))
    assert len(rows) == 3
    assert set(rows[2][1]) == {"description", "line_total"}
    assert rows[2][1]["line_total"].token_ids == ("c-paid",)


def test_existing_donor_owns_paid_amount_and_optional_switch_preserves_control():
    donors = {"frozen_b3": {"rows": [{"fields": [
        {"field_name": "ITEM_DESCRIPTION", "status": "EXTRACTED", "value": "NATURAL YOGURT",
         "source_token_ids": ("a-name",)},
        {"field_name": "LINE_TOTAL", "status": "EXTRACTED", "value": "8.40",
         "source_token_ids": ("a-paid",)},
    ]}]}}
    control = _groups(_normal(), enabled=False, donors=donors)
    candidate = _groups(_normal(), donors=donors)
    assert len(control) == 1
    assert candidate[0] == control[0]
    assert [group["anchor"] for group in candidate] == [{"a-paid"}, {"b-paid"}]


def test_footer_and_payment_end_recovery_before_additional_barcode_rows():
    for boundary in ("SUB TOTAL 16.80", "CARD PAYMENT 16.80", "CASH 20.00"):
        specs = [*_normal(), ("footer", boundary, 36, 100, 150),
                 _name("c", "FOOTER TEXT LOOKS PRICED", 120), *_detail("c", 140, code=3),
                 _name("d", "ANOTHER FOOTER LINE", 160), *_detail("d", 180, code=4)]
        assert [group["anchor"] for group in _groups(specs)] == [{"a-paid"}, {"b-paid"}]


def test_existing_single_line_layout_is_unchanged_and_output_is_deterministic():
    inline = [("a-inline", "YOGURT 2 x 4.20 8.40", 36, 20, 200),
              ("b-inline", "CRACKERS 2 x 4.20 8.40", 36, 40, 200)]
    assert _groups(inline) == _groups(inline, enabled=False)
    assert _rows(_normal()) == _rows(reversed(_normal()))
