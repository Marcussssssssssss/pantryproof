"""Synthetic checks for V3-I02 price-before-description source ownership."""

from pipeline.proposed import row_repair_pipeline as pipeline
from pipeline.proposed.row_repair_price_first import iter_runs
from tests.test_row_repair_description_first import _barcode, _name, _normal, _read


def _numeric(key, y, *, code=1, quantity="1", total="5.50", unit_price=None, marker="", right=297):
    if unit_price is None:
        amounts = [(f"{key}-paid", total + marker, right, y, 60)]
    else:
        amounts = [(f"{key}-unit", unit_price, 200, y, 58), (f"{key}-paid", total + marker, right, y, 60)]
    return [(f"{key}-code", f"{quantity}× {_barcode(code)}", 36, y, 148), *amounts]


def _normal_price_first():
    return [*_numeric("a", 20, total="5.50"), _name("a", "NATURAL YOGURT", 40, x=52),
            *_numeric("b", 60, code=2, total="2.25"), _name("b", "OAT CRACKERS", 80, x=52),
            *_numeric("c", 100, code=3, total="8.90"), _name("c", "SWEET CORN", 120, x=52)]


def _runs(specs):
    lines, tokens = _read(specs)
    return list(iter_runs(lines, tokens, at_section_end=lambda line: pipeline._item_section_end(line, len(lines))))


def _staged(specs, *, price_first=True, description_first=False, donors=None):
    lines, tokens = _read(specs)
    by_token = {token: line for line in lines for token in line.token_ids}
    return pipeline._stage_groups(
        "", lines, by_token, tokens, donors or {"frozen_b3": {"rows": []}}, reconstruct=True,
        recover_description_first=description_first, recover_price_before_description=price_first,
    )


def _values(groups, role):
    return [group["values"][role][0].value for group in groups]


def test_preceding_paid_anchors_fix_shift_and_first_and_last_rows():
    specs = _normal_price_first()
    control = _staged(specs, price_first=False)
    assert _values(control, "line_total") == ["2.25", "8.90"]
    corrected = _staged(specs)
    assert _values(corrected, "description") == ["NATURAL YOGURT", "OAT CRACKERS", "SWEET CORN"]
    assert _values(corrected, "line_total") == ["5.50", "2.25", "8.90"]
    assert [group["anchor"] for group in corrected] == [{"a-paid"}, {"b-paid"}, {"c-paid"}]


def test_explicit_quantity_and_unit_price_keep_their_numeric_tokens():
    specs = [*_numeric("a", 20, quantity="2", unit_price="3.00", total="6.00"),
             _name("a", "NATURAL YOGURT", 40, x=52), *_normal_price_first()[3:]]
    run, = _runs(specs)
    a, b, _ = run
    assert a.fields["quantity"].value == "2"
    assert a.fields["quantity"].token_ids == ("a-code",)
    assert a.fields["unit_price"].token_ids == ("a-unit",)
    assert a.fields["line_total"].token_ids == ("a-paid",)
    assert a.fields["description"].token_ids == ("a-name",)
    assert "unit_price" not in b.fields


def test_equal_prices_and_repeated_product_names_keep_distinct_anchors():
    run, = _runs([*_numeric("a", 20), _name("a", "FAMILY RICE", 40, x=52),
                  *_numeric("b", 60), _name("b", "FAMILY RICE", 80, x=52),
                  *_numeric("c", 100, marker="M"), _name("c", "FAMILY RICE", 120, x=52)])
    assert [row.fields["description"].value for row in run] == ["FAMILY RICE"] * 3
    assert [row.fields["line_total"].value for row in run] == ["5.50"] * 3
    assert [row.anchor for row in run] == [("a-paid",), ("b-paid",), ("c-paid",)]


def test_discount_stays_with_its_row_and_does_not_change_printed_total():
    specs = [*_numeric("a", 20, quantity="2", unit_price="3.00", total="5.00"),
             _name("a", "NATURAL YOGURT", 40, x=52), ("discount-label", "Discount", 52, 60, 95),
             ("discount", "-1.00", 297, 60, 60),
             *_numeric("b", 80, code=2, quantity="2", unit_price="3.00", total="5.00"),
             _name("b", "OAT CRACKERS", 100, x=52), *_numeric("c", 120, code=3),
             _name("c", "SWEET CORN", 140, x=52)]
    run, = _runs(specs)
    assert run[0].fields["unit_price"].value == "3.00"
    assert run[0].fields["line_total"].value == "5.00"
    assert "unit_price" not in run[1].fields
    assert len(run) == 3


def test_missing_paid_anchor_or_inconsistent_columns_leave_layout_to_control():
    specs = _normal_price_first()
    assert _runs([spec for spec in specs if spec[0] != "b-paid"]) == []
    shifted = [spec if spec[0] != "b-paid" else (*spec[:2], 415, *spec[3:]) for spec in specs]
    assert _runs(shifted) == []
    assert _runs([*specs, *_numeric("unowned", 140, code=5)]) == []
    assert _runs([spec for spec in specs if spec[0] != "b-name"]) == []


def test_ambiguous_orientation_preserves_description_first_layout():
    specs = [_name("a", "NATURAL YOGURT", 20, x=52), *_numeric("a", 40),
             _name("b", "OAT CRACKERS", 60, x=52), *_numeric("b", 80, code=2),
             _name("c", "SWEET CORN", 100, x=52), *_numeric("c", 120, code=3),
             _name("d", "CHILLED JUICE", 140, x=52), *_numeric("d", 160, code=4)]
    assert _runs(specs) == []
    assert _staged(specs) == _staged(specs, price_first=False)
    assert _staged(_normal(), description_first=True) == _staged(_normal(), price_first=False, description_first=True)


def test_payment_and_footer_bound_the_run():
    for label in ("SUB TOTAL 16.65", "CARD PAYMENT 16.65", "CASH 20.00"):
        before = _normal_price_first()
        after = [(f"later-{key}", text, x, y+155, width) for key, text, x, y, width in before]
        specs = [*before, ("footer", label, 40, 150, 190), *after]
        run, = _runs(specs)
        assert [row.anchor for row in run] == [("a-paid",), ("b-paid",), ("c-paid",)]


def test_price_first_and_v3_i01_coexist_within_mixed_receipt():
    before = [(f"normal-{key}", text, x, y, width) for key, text, x, y, width in _normal()]
    after = [(key, text, x, y+80, width) for key, text, x, y, width in _normal_price_first()]
    specs = [*before, *after]
    assert [group["anchor"] for group in _staged(specs, description_first=True)] == [
        {"normal-a-paid"}, {"normal-b-paid"}, {"a-paid"}, {"b-paid"}, {"c-paid"},
    ]


def test_existing_other_row_ownership_blocks_whole_replacement():
    specs = [("outside-name", "SEPARATE INLINE ITEM", 36, 160, 180), *_normal_price_first()]
    donors = {"frozen_b3": {"rows": [{"fields": [
        {"field_name": "ITEM_DESCRIPTION", "status": "EXTRACTED", "value": "SEPARATE INLINE ITEM",
         "source_token_ids": ("outside-name",)},
        {"field_name": "LINE_TOTAL", "status": "EXTRACTED", "value": "5.50", "source_token_ids": ("a-paid",)},
    ]}]}}
    assert _staged(specs, donors=donors) == _staged(specs, price_first=False, donors=donors)


def test_runtime_order_and_source_binding_are_deterministic():
    specs = _normal_price_first()
    assert _staged(specs) == _staged(reversed(specs))
