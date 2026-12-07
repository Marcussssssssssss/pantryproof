"""Synthetic checks for the three independently enabled V3 recovery passes."""

from dataclasses import replace

from pipeline.baseline_b1 import _reading_order_lines
from pipeline.proposed import row_repair_description_recovery as descriptions
from pipeline.proposed import row_repair_header_recovery as headers
from pipeline.proposed import row_repair_pipeline as pipeline
from pipeline.proposed import row_repair_runtime as runtime
from pipeline.proposed import row_repair_settlement as settlement
from pipeline.proposed.row_repair_candidates import Candidate
from tests import test_layout_b2
from tests.test_row_repair_description_first import _read
from tests.test_row_repair_item_details import _row


def _map(lines):
    return {tid: line for line in lines for tid in line.token_ids}


def _group(line, name, amount, name_token, paid_token=None):
    paid = paid_token or name_token
    return {"anchor": {paid}, "position": line.index, "values": {
        "description": [Candidate(name, (name_token,), "test")],
        "line_total": [Candidate(amount, (paid,), "test")],
    }}


def _source(texts):
    fixture = test_layout_b2.LayoutB2Tests()
    source = fixture.evidence(tuple(fixture.token(f"ocr-{i}", text, 15, 20 * (i + 1), width=260)
                                    for i, text in enumerate(texts)))
    return source, _reading_order_lines(source.tokens), {tok.token_id: tok for tok in source.tokens}


def test_footer_requires_independent_settlement_and_preserves_nearby_purchase():
    specs = [
        _row("first", "FRESH EGGS 9.95", 20), _row("promo", "Discount (1.00)", 40),
        _row("total", "TUTAL 9.95", 60), _row("tender", "TNGWALLET 9.95", 80),
        _row("auth", "Auth Code", 100), _row("near", "TENDER SNACK 2.00", 120),
        _row("close", "THANK YOU FOR SHOPPING", 140), _row("stray", "FRESH EGGS 99.00", 160),
        _row("restart", "RECEIPT NO: 0085", 180), _row("second", "FRESH EGGS 5.00", 200),
    ]
    lines, tokens = _read(specs)
    by_token = _map(lines)
    groups = [_group(by_token[name], name, amount, name)
              for name, amount in (("first", "9.95"), ("near", "2.00"), ("stray", "99.00"), ("second", "5.00"))]
    selected = settlement.exclude_closed_footer_groups(groups, lines, by_token)
    assert selected == [groups[0], groups[1], groups[3]]
    assert "promo" in tokens
    recovered = headers.recover_total(lines, tokens)
    assert recovered.value == "9.95" and recovered.token_ids == ("total",)
    changed = [replace(line, text="TNGWALLET 7.00") if line.token_ids == ("tender",) else line for line in lines]
    assert settlement.exclude_closed_footer_groups(groups, changed, by_token) == groups


def test_total_uses_printed_payable_and_excludes_tender_change_and_conflict():
    source, lines, tokens = _source(["POTATOES 9.50", "Sub Total 9.50", "Total Saving 0.00 Total 9.45",
                                    "Cash 10.00", "Change 0.55"])
    result = headers.recover_total(lines, tokens)
    assert result.value == "9.45" and result.token_ids == ("ocr-2",)
    _, lines, tokens = _source(["Sub Total 9.45", "Cash 10.00", "Change 0.55"])
    assert headers.recover_total(lines, tokens) is None
    _, lines, tokens = _source(["Total 9.45", "Cash 10.00", "Change 0.55",
                                "Total 11.00", "Cash 12.00", "Change 1.00"])
    assert headers.recover_total(lines, tokens) is None


def test_registered_store_name_requires_corroboration_and_unique_resource_alias():
    name = "ACME FRESH (M) SDN BHD"
    key = "acmefreshmsdnbhd"
    resources = {"store_names": {key: name}, "store_aliases": {key + "123456t": name}}
    _, lines, tokens = _source(["ACME FRESH (M) Sán Bhd (123456-T)"])
    result = headers.recover_store(lines, tokens, resources, ())
    assert result.value == name and result.token_ids == ("ocr-0",)
    assert headers.recover_store(lines, tokens, {**resources, "store_aliases": {}}, ()) is None
    assert headers.recover_store(lines, tokens, resources, [Candidate(name, ("ocr-0",), "test")]) is None


def test_damaged_invoice_date_requires_matching_identifier_and_cashier_clock():
    for value, expected in (("22/01/26", "2026-01-22"), ("24/01/26", None), ("32/01/26", None)):
        source, lines, tokens = _source([f"nvolce No: AB02202601220142 {value}", "ashier : SALES ASSISTANT 16:00:44"])
        result = headers.recover_date(source, "", lines, tokens)
        assert (result.value if result else None) == expected
        if result:
            assert result.token_ids == ("ocr-0",)
    source, lines, tokens = _source(["nvolce No: AB02202601220142 22/01/26", "ashier : SALES ASSISTANT 16:00:44",
                                     "Date: 23/01/2026", "POINTS EXPIRE 22/02/2026"])
    assert headers.recover_date(source, "", lines, tokens) is None
    source, lines, tokens = _source(["POINTS EXPIRE 22/02/2026"])
    assert headers.recover_date(source, "", lines, tokens) is None


def test_encoded_register_date_requires_matching_footer_components():
    for footer in ("St:1038 No:005 Ch:000001 10:0068", "St:1038 No:006 Ch:000001 10:0068"):
        source, lines, tokens = _source(["AEON BIG SDN BHD", "InvNo:20261220/1038/005/0068", footer])
        choice = headers.recover_date(source, "", lines, tokens)
        assert (choice.value if choice else None) == ("2026-12-20" if "No:005" in footer else None)


def test_codes_follow_source_bound_spans_and_keep_purchases_and_numeric_names():
    specs = [_row("bad", "09555064505001CP10 BAKER 25.90", 20),
             _row("proof", "09555064505004 CP10 BAKER 25.90", 40),
             _row("number", "100 PLUS ISOTONIC 3.00", 60),
             _row("label", "ITEM CODE: B12 3 IN 1 COFFEE 20.20", 80)]
    lines, tokens = _read(specs)
    by_token = _map(lines)
    names = [("bad", "09555064505001CP10 BAKER", "25.90"), ("proof", "09555064505004 CP10 BAKER", "25.90"),
             ("number", "100 PLUS ISOTONIC", "3.00"), ("label", "ITEM CODE: B12 3 IN 1 COFFEE", "20.20")]
    groups = [_group(by_token[key], value, price, key) for key, value, price in names]
    descriptions.recover(groups, "", lines, tokens, by_token, ())
    assert [g["values"]["description"][0].value for g in groups] == [
        "CP10 BAKER", "CP10 BAKER", "100 PLUS ISOTONIC", "3 IN 1 COFFEE",
    ]
    assert [g["anchor"] for g in groups] == [{key} for key, _, _ in names]
    assert groups[0]["values"]["description"][0].token_ids == ("bad",)


def test_bilingual_continuation_requires_explicit_wrap_and_own_paid_detail():
    specs = [_row("name", "RICE CAKES (", 20, width=160), _row("suffix", "糯米糕)", 40, width=80),
             _row("paid", "5.00", 60)]
    lines, tokens = _read(specs)
    by_token = _map(lines)
    group = _group(by_token["name"], "RICE CAKES (", "5.00", "name", "paid")
    descriptions.recover([group], "", lines, tokens, by_token, ())
    assert group["values"]["description"][0].value == "RICE CAKES ( 糯米糕)"
    assert group["values"]["description"][0].token_ids == ("name", "suffix")
    group = _group(by_token["name"], "RICE CAKES (", "5.00", "name", "paid")
    other = _group(by_token["suffix"], "糯米糕)", "7.00", "suffix")
    descriptions.recover([group, other], "", lines, tokens, by_token, ())
    assert group["values"]["description"][0].value == "RICE CAKES ("


def test_new_switches_route_independently_with_frozen_donor(monkeypatch):
    fixture = test_layout_b2.LayoutB2Tests()
    source = fixture.evidence(fixture.simple_tokens())
    active = runtime.RowRepairRuntime((), {}, {}, 0.8)
    captured = []

    def inspect(evidence, donor, resources, **options):
        assert evidence is source
        captured.append((donor, options))
        return dict.fromkeys(runtime.candidates.HEADERS, ()), (), ""

    monkeypatch.setattr(pipeline, "one_receipt", inspect)
    flags = {"recover_price_before_description": True, "recover_marked_details": True, "recover_fmh_details": True}
    active.extract(source, **flags)
    for flag in ("refine_settlement_boundaries", "recover_description_spans", "recover_header_candidates"):
        active.extract(source, **flags, **{flag: True})
        assert captured[-1] == (captured[0][0], captured[0][1] | {flag: True})
