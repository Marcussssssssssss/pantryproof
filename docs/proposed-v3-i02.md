# V3-I02 price-before-description rows

V3-I02 looks for three or more consecutive OCR pairs with a checksum-valid barcode, printed quantity, paid amount and following description. The numerical and description columns must be consistent, row geometry must be unambiguous, and the ends of the run must support the price-first orientation. The pass stops at summary and payment boundaries. It keeps existing groups when evidence overlaps another supported layout.

Each accepted pair owns one paid amount and retains the OCR references for its selected fields. Repeated names or amounts can belong to independent purchases when each has its own source anchor. An explicit unit price must agree with quantity and paid total, with allowance for an adjacent aligned printed discount. Otherwise the unit price remains empty. Ranking weights, fitted resources, confidence thresholds and review eligibility rules are shared with the existing runtime.

## Runtime controls

The development runtime keeps V3-I01 enabled by default. V3-I02 requires an explicit opt-in through `RowRepairRuntime.extract`.

| Configuration | `recover_description_first` | `recover_price_before_description` |
| --- | --- | --- |
| A · Proposed V2 | False | False |
| B · V3-I01 | True | False |
| C · V3-I02 | False | True |
| D · V3-I01 + V3-I02 | True | True |

The frozen V2 parity checker explicitly disables both passes. The existing Android staging rule packages the added Python module. The host bridge and Gradle staging were verified. On-device execution and mixed-basket regression coverage are pending final integration.

## Development validation

The 29-receipt experiment reused the saved scores for A and B. C and D used the same cached OCR, frozen fitted resources, Gold References, matcher and evaluator. I02 corrected ten displaced line totals and recovered five purchased rows with all 15 scorable fields. Both comparisons gained 25 true positives and reduced false positives by 10 and false negatives by 25. All measured changes came from one receipt.

| Metric | A | B | C | D |
| --- | ---: | ---: | ---: | ---: |
| Seven-field micro-F1 | 0.64025357 | 0.70518519 | 0.70278638 | 0.76231884 |
| Micro-precision | 0.74264706 | 0.75316456 | 0.79094077 | 0.79456193 |
| Matched purchased rows | 47 | 58 | 52 | 63 |
| Raw unmatched predicted rows | 15 | 16 | 15 | 16 |

I02 passed the original raw unmatched criterion and prospective engineering guardrails against each corresponding control. I01's original raw unmatched criterion remains **FAIL**. The combined configuration carries that one-row increase against V2, under the existing owner exception for I01. I02 corrected the paid amount of a previously unmatched OCR-supported purchase. The frozen matcher still leaves it unmatched, and its pantry scope remains unresolved. Header values, sources, review eligibility and receipt dispositions were identical across the corresponding comparisons. The two pre-existing archived V2 header confidence differences also appear in the I02-only comparison, with their existing eligibility outcomes.

The complete ablations, targeted ledger, source audits, timing and verification logs are under the ignored `artifacts/pipeline-improvement-experiments/v3-i02/` directory. The result supports adopting I02 as an opt-in development component. Performance on other price-first layouts and on-device behavior remain unverified.
