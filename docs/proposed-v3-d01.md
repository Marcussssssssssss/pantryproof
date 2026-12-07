# V3-D01 corrected baseline donor

`RowRepairRuntime.extract(use_corrected_donor=True)` feeds configuration F
from `extract_b2_corrected` through the existing B3 transformation and the
same Proposed candidate pipeline. The default still uses the frozen donor.
The explicit B2 override is available through `baseline=`. The runtime
rejects selecting both. The embedded Python staging list includes the two
accepted baseline helpers.

## Paired development result

The frozen I01 + I02 donor reproduced all 29 saved validation records,
including field confidence, source references and dispositions. Configuration F
raised micro-F1 from 0.76231884 to 0.76564774 by reducing false positives
from 68 to 65. True positives and false negatives stayed at 263 and 96.
Both donors matched 63 purchased rows and missed 15. The corrected donor
emitted 15 unmatched rows compared with 16 for the frozen donor.

The reduction comes from C15. BC05 leaves the RM4.00 donor row without a
usable description, so Proposed omits it. The adjacent OCR supports a priced
packaging purchase and limits certainty about its exact description.
On C27, BC03 interacting with BC05 introduces a printed but incorrectly
assigned quantity of 1 on the unresolved fish-sauce detail row. The row
remains unmatched. These two effects account for all changed field counts.

BC01 and BC06 added alternate date evidence. Ten dates changed in confidence
or candidate count while their selected values, sources and review
eligibility stayed the same. BC02 prevents the empty-evidence exception on
C05 (R023 in the baseline ledger). The frozen runtime already handled that
specific exception, so both V3 arms stayed structured. BC04 changed
candidate evidence on some items without changing the selected values.
The earlier I01 owner exception for the genuine non-pantry purchase on
C20 remains in force. That receipt is identical across the donor arms.

Retain the frozen donor for V3 development. Configuration F remains
selectable for controlled comparisons. The paired gain is attributable to
dropping a source-supported unmatched row, with a separate numerical
regression. The private evidence is under
`artifacts/pipeline-improvement-experiments/v3-d01/`.

## I03 continuation

V3-I03A should address the six missed marked-detail purchases and the
partially parsed C03.01 row. Add an independently selectable generic
association pass for explicit quantities, weights, unit prices and tax
markers. Bound it to the item section, require unique paid-anchor ownership
and retain the exact operand references. Include competing rows,
package-versus-weight ambiguity, fiscal controls and promotions in focused
tests.

V3-I03B should address five missed FMH family purchases and the two
operand-only predictions on C27 and C29. Add an independently selectable
retailer and bilingual continuation pass with conservative role parsing for
decimal and unit variants. Prefer a source-backed adjacent product name,
preserve discounts and genuine packaging purchases, and leave ambiguous
ownership or numerical roles under review.

Compare each pass independently and then together against I01 + I02 using
the same frozen donor and development inputs. Inspect raw unmatched counts,
source and numerical correctness, confidence eligibility, and preservation
of genuine purchases before considering integration.
