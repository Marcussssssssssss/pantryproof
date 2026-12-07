# V3-I03 item detail reconstruction

I03A and I03B are independently available through
`RowRepairRuntime.extract(recover_marked_details=True)` and
`RowRepairRuntime.extract(recover_fmh_details=True)`. Both default to
disabled. I01, I02 and the opt-in configuration F donor keep their
separate controls. The six I03 experiment arms used the frozen donor.

## I03A marked details

I03A binds printed quantity or weight, unit price and paid amounts to a
nearby description. It requires explicit item-detail syntax and checks
printed amount columns, monetary rounding or a separately identified
discount when the operands are present. A split paid amount requires
complementary geometry and a printed column header. A wrapped fractional
digit must align with the quantity and satisfy the rounded paid amount.
For an already admitted row, an explicit unit price can be attached
without filling a contradictory quantity.

## I03B FMH bilingual details

I03B requires the FMH-family header and its printed description and
numerical columns. It uses the adjacent literal product name where the
bilingual continuation, numerical columns and paid arithmetic support one
purchase. Decimal-comma quantities, supported unit variants and a bounded
separator in the rate column remain subject to arithmetic and ownership
checks. An operand-only prediction can be replaced only when all its
evidence belongs to the matched detail line. Both passes use exclusive
paid-anchor ownership and preserve unrelated groups, including I01 and
I02 purchases.

## Development result

On the 29 released VALIDATION receipts, I03A and I03B each recovered five
matched Gold rows on top of I01 and I02. Together they improved micro-F1
from 0.76231884 to 0.83149171, with 301 TP, 64 FP and 58 FN. Matched
purchases rose from 63 to 73 and raw unmatched predictions fell from 16
to 14. The existing C20 exception and receipt review dispositions were
preserved.

I03A recovered a printed unit price on C03 while the damaged quantity
remained unresolved. C28 still lacks corroborated marked-detail
ownership. I03B corrected the two operand-only predictions, while C05 and
C15 retained literal OCR spelling errors in the recovered descriptions.
The C14 paid amount is OCR-backed and its Gold line total is unavailable.
The complete eight-arm comparison, target evidence and verification logs
are stored under the ignored `artifacts/pipeline-improvement-experiments/v3-i03/`.

Recommend both passes for the combined development candidate, with the
frozen donor and explicit feature switches. The existing Gradle wildcard
stages the new module. On-device behavior and unseen layouts require
separate verification.

## Remaining priorities

- I04 should address the two remaining post-payment predictions on C28.
- I05 should review OCR spelling damage on C05 and C15, the leading item
  code on C03 and the remaining store, date and total errors.
- I06 should distinguish missing source candidates from existing
  candidates that ranking or price verification could improve. C28's
  damaged quantity evidence remains a source limitation.
- I07 should isolate the cached OCR failure on C12, which accounts for
  three of the five missed purchases in the combined configuration.
- I08 should keep review thresholds fixed until extraction is frozen.
  All 28 completed receipts still require review, so critical inventory
  error among auto-resolved receipts is currently unestimable.
