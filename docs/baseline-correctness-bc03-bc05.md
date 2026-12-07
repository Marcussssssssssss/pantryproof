# Baseline item-boundary maintenance

The owner adopted BC03, adopted the BC02 guard with BC03, and accepted BC04 for development. BC05 remains experimental and pending refinement.

BC03, BC04 and BC05 are opt-in corrections on the corrected B1 and B2 entry points. B3 still consumes the B2 result. The frozen entry points used by Proposed V2 and V3 and the saved BC01+BC02 control keep their previous selection.

| Configuration | Additional switches on BC01 and BC02 |
| --- | --- |
| C | `recover_financial_boundaries` |
| D | `recover_description_boundaries` |
| E | `recover_operand_boundaries` |
| F | All three switches |

BC03 recognizes complete financial label-and-amount lines before item parsing. Short fragments such as `DISC` and wallet tender require a nearby total or settlement line. The filter targets individual controls, so later purchases remain eligible. Raw OCR evidence remains available to the B3 adjustment rules.

BC04 removes explicitly labeled identifiers and checksum-valid leading barcodes from supported description spans. It excludes promotion-only evidence from B2 continuation candidates. Code-only lines lack product-description evidence, and an ambiguous description remains unresolved. It keeps same-line parsing in B1, the existing B2 continuation geometry, literal product text, and separate repeated purchase rows.

BC05 prevents a price-shaped unmarked value from serving as a quantity in B1. It separates explicit quantity-and-unit labels from product names and only uses a discount column when the receipt identifies it. B2 leaves the role of an isolated amount in an apparent unit-price column unresolved without corroboration. Explicit multipliers, fractional quantities and the B3 arithmetic and rounding rules retain their existing treatment.

## Development evidence

All configurations used the released cached OCR for 86 TRAINING and 29 VALIDATION receipts. The frozen comparison and BC01+BC02 predictions were reused. The comparative TRAINING panel covers 83 receipts until the three existing exception cases are bound to the new packet. Their nine approved row associations retain the original row IDs, values, order and source evidence in F. The suggested digest rebinding is pending owner approval.

BC03 isolated all five financial or settlement candidates on the two receipts recovered by BC02. Both kept their recovered headers and structured state. BC04 improved description accuracy while removing two prior B2/B3 matches that used a promotion-seeded or code-only candidate. The underlying split purchases still require representation through a supported baseline row. BC05 corrects the demonstrated operand roles, but the isolated ablation can expose a quantity-only unmatched row. Quantity and unit price retain zero true positives under the frozen matcher.

The experimental Chapter 5 tables, source audit, binding draft and optional date-grammar proposal are in the ignored `artifacts/baseline-correction-experiments/bc03-bc05/` directory.
