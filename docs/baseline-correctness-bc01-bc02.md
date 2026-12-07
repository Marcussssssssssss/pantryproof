# Baseline correctness maintenance

The owner accepted BC01 for baseline development. The BC02 crash guard remains an experimental component pending refinement of the financial candidates exposed by recovery. The combined outputs are pending replacement-baseline approval.

The published B1, B2 and B3 results remain tied to the original extractors and prediction packets. The corrected development configurations use separate entry points. Existing calls to `extract_b1` and `extract_b2` still select the frozen behavior, including the B2 donor path used in Proposed V2 and V3.

| Configuration | B1 | B2 and B3 input |
| --- | --- | --- |
| A | Saved frozen B1 | Saved frozen B2 and B3 |
| B | `extract_b1_corrected` | `extract_b2_corrected(..., recover_empty_rows=False)` |
| C | Saved frozen B1 | `extract_b2_corrected(..., recover_date_spans=False)` |
| D | `extract_b1_corrected` | `extract_b2_corrected` |

Run B3 with `apply_b3` on the corresponding B2 result. Its existing transformation retains the B2 date's source references and the B2 result, including any rejected-row diagnostics.

## BC01 purchase-date spans

An existing purchase-date anchor can now identify a complete supported date followed by a time or explicitly labeled shift, POS, terminal, register, or cashier metadata. The existing four-digit date grammar and calendar validation govern that span. B1 emits its existing ISO representation. B2 emits the printed date span, and B3 applies its existing normalization. The selected field retains the OCR token IDs covering the date alone. When the OCR put the date and metadata in one token, the original token ID remains the source.

Duplicate candidates that identify the same calendar date are compatible. Conflicts, invalid dates and ambiguous numeric interpretations remain unresolved. Standalone supported dates still work, and unrelated labels such as expiry cannot act as a purchase-date anchor. Two-digit years remain unsupported for extraction. A separate proposal would need to declare any century rule, locale convention and ambiguity policy before a grammar expansion.

## BC02 empty-evidence candidates

After B2 continuation handling, a candidate with no extracted field is retained as a diagnostic with its line index and OCR token IDs. It does not reach `ReceiptItemRow` construction. Valid candidate siblings retain their original order, row identities and evidence. Receipt headers remain available and unrelated exceptions still propagate.

Both previously failing receipts returned structured output. The unchanged parser emitted three footer or settlement candidates on the affected TRAINING receipt and two on the affected VALIDATION receipt. They remain unmatched under the frozen scorer. Removing those candidates requires a separately scoped correction to financial-row eligibility.

## Development comparison

Predictions were generated for 86 TRAINING and 29 VALIDATION receipts with cached common OCR. All 29 VALIDATION receipts were scored. The TRAINING per-field and pooled comparison covers the same 83 receipts across configurations. The three remaining TRAINING receipts have approved exceptional row associations attached to the frozen prediction packet. The corrected packets require fresh binding approval for those row comparisons. All 86 TRAINING headers were scored separately because header scoring is independent of item-row association.

The ignored `artifacts/baseline-correction-experiments/bc01-bc02/` directory contains the experimental versions of Tables 5.4 and 5.5, prediction packets, test results, and source and binding audits. The frozen scorer, Gold References and held-out seal were preserved.
