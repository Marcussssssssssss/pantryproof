"""Exercise the donor switch without fitted assets or research evidence."""

import pytest

from pipeline.proposed import row_repair_runtime
from tests import test_layout_b2


def test_configuration_f_is_explicit_and_keeps_the_b3_source_map(monkeypatch):
    fixture = test_layout_b2.LayoutB2Tests()
    tokens = [token for token in fixture.simple_tokens() if token.token_id not in {"date-label", "date-value"}]
    tokens.append(fixture.token("date", "Date: 20/01/26 16:25", 10, 20, width=240))
    source = fixture.evidence(tuple(tokens))
    runtime = row_repair_runtime.RowRepairRuntime((), {}, {}, 0.8)
    calls = []

    def capture_pipeline(evidence, donor, resources, **options):
        assert evidence is source
        calls.append((donor, options))
        return dict.fromkeys(row_repair_runtime.candidates.HEADERS, ()), (), ""

    monkeypatch.setattr(row_repair_runtime.row_repair, "one_receipt", capture_pipeline)
    runtime.extract(source, recover_price_before_description=True)
    runtime.extract(source, recover_price_before_description=True, use_corrected_donor=True)
    assert len(calls) == 2
    assert calls[0][1] == calls[1][1] == {
        "recover_description_first": True, "recover_price_before_description": True,
        "recover_marked_details": False, "recover_fmh_details": False,
        "refine_settlement_boundaries": False, "recover_description_spans": False, "recover_header_candidates": False,
    }
    old_date, new_date = (
        next(field for field in donor["frozen_b3"]["receipt_fields"] if field["field_name"] == "PURCHASE_DATE")
        for donor, _ in calls
    )
    assert old_date["value"] is None
    assert new_date["value"] == "2026-01-20"
    assert new_date["source_token_ids"] == ("date",)

    explicit = row_repair_runtime.extract_reconstruction_baseline(source)
    runtime.extract(source, baseline=explicit, recover_price_before_description=True)
    assert calls[2] == calls[0]
    with pytest.raises(ValueError, match="either an explicit B2 baseline or the corrected donor"):
        runtime.extract(source, baseline=explicit, use_corrected_donor=True)

    for marked, fmh in ((True, False), (False, True), (True, True)):
        for corrected in (False, True):
            runtime.extract(
                source, recover_price_before_description=True, use_corrected_donor=corrected,
                recover_marked_details=marked, recover_fmh_details=fmh,
            )
            donor, options = calls[-1]
            assert donor == calls[int(corrected)][0]
            assert options == calls[0][1] | {"recover_marked_details": marked, "recover_fmh_details": fmh}
