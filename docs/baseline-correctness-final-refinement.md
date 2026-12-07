# Baseline final refinement

## BC06 interpretation policy v1

BC06 is an opt-in baseline grammar enhancement. The owner approved a fixed receipt-year interval of **2000–2099 inclusive** for expanding two-digit years. A suffix `YY` maps to `2000 + YY`. This is an explicit scope for modern receipt records, agreed before evaluating the enhancement. It uses no reference dates, filename dates, machine clock, or retailer convention. Fully printed four-digit years retain the existing calendar policy.

Short-year slash and hyphen forms require the same separator throughout and a date owner on the receipt. A purchase, transaction, or generic date label can own a header date. A receipt or invoice identifier has to be separate from the date and needs a valid timestamp on the same line or a neighboring named time or cashier header as corroboration. A date label may follow a complete salesperson, cashier, terminal, shift, POS, or register field. Unlabelled short dates and expiry, manufacture, membership, or voucher dates are outside this grammar.

For a fused date and clock, use the split immediately after the printed four-digit year and require a valid clock. A date is selected only when the calendar yields one interpretation and the eligible candidates agree. Invalid dates, mixed separators, conflicting dates, and distinct valid day/month interpretations remain unresolved. The date field keeps its original OCR token references. Where the year is expanded or date and clock are separated, the date value is recorded in ISO form for the existing B3 and evaluator interfaces.

## BC05 refinement

On a row already admitted by the baseline parser, the literal `unit price × quantity paid total` form assigns each operand from its own span. This adds no B2 purchase seed and no cross-line numeric association. An ambiguous pair of monetary-shaped operands does not select an interpretation. B1 also excludes a code-only detail that previously consumed a GTIN as an unmarked quantity. When B2 sees only a quantity label with no product name or independently supported amount, its evidence remains in the unresolved candidate diagnostics.

## Recommended freeze candidate

Select F, which combines the accepted BC01–BC04 behavior, the refined BC05 operand rules, and BC06 policy v1. On TRAINING, the explicit same-line syntax recovered one quantity and one unit price per baseline. VALIDATION still has zero true positives in both fields. Reference-supported numerical values on unmatched split purchases remain outside the permitted baseline reconstruction rules. BC06 recovered 11 additional correctly scored TRAINING dates and six additional VALIDATION dates per method, with no date false positives.

The final experimental tables, source trace, and scoped amendment are stored under `artifacts/baseline-correction-experiments/final-refinement/`. TRAINING header-only scores cover 86 receipts. Seven-field and item-row TRAINING scores for F cover 83 until the nine exact associations have a verified independent attestation for the selected packet.

## Proposed V3 continuation

The frozen V2 and V3 donor calls retain the earlier behavior. A later experiment can route the accepted corrected B2 output through the existing B3 transform and compare it with the frozen donor using the same development OCR, fitted resources, and scorer. Measure the donor change separately from any subsequent V3 work.

Before integrating, inspect the common B1, B2, date-span and item-boundary modules and the Android Python staging list. Verify that V3's receipt-row parser imports and default donor selection still resolve and that frozen artifact hashes retain their original meaning. The published V3 checkpoint retains its result. A V3 build that selects the corrected donor needs a new paired evaluation because its row candidates, numeric evidence, and dates can change.
