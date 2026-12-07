# V3-I04 and V3-I05 focused recovery

The frozen donor and the I01–I03 switches keep their existing defaults.
The three additional switches also default to disabled.

| Switch | Scope |
|---|---|
| `refine_settlement_boundaries` | Exclude groups wholly in a transaction suffix after a corroborated payable, tender and closing message. A new receipt or item section ends the exclusion. |
| `recover_description_spans` | Clip supported identifier spans or join a source-backed wrapped name with exclusive row ownership. Keep literal OCR when its spelling cannot be corroborated. |
| `recover_header_candidates` | Offer corroborated retailer names, invoice dates and printed payable amounts. Keep the existing fitted ranker and confidence thresholds. |

## Development findings

Configuration F combined the three passes with accepted control H on the
29 released VALIDATION receipts. Micro-F1 rose from 0.83149171 to
0.86388889. F scored 311 TP, 50 FP and 48 FN, with 73 matched Gold
purchases, five missed purchases and 12 raw unmatched predictions. All
previously correct fields and matched purchases were preserved.

I04 removed the two C28 footer predictions after a printed payable,
matching wallet tender, authorization, zero change and the closing
message. I05A corrected three scored descriptions and shortened one
unmatched name to its literal product span. I05B corrected three store
names, two dates and two paid totals. The C28 loyalty date and the C20
damaged merchant name lack sufficient corroboration. The existing C20
non-pantry purchase remains preserved.

Recommend adopting the three passes for development with explicit switches
and the frozen donor. The extracted predictions still require review on
all 28 receipts with completed OCR. The Android staging wildcard includes
the three Python modules. Host staging and runtime checks have been
performed; on-device verification remains open.

## Remaining work

For I06, retain F's candidate lists, donor, reconstruction, model and
review policy. Compare ordinary ranking with the same lists scored after
masking only the price plausibility and price availability inputs. Keep
Gold outside candidate generation. The current trace found 15 numerical
misses on unmatched Gold purchases and five on matched rows with no
correct candidate. No remaining price-field miss had a usable price
feature. Inspect gross-to-paid differences with promotion evidence before
treating them as errors.

For I07, begin with one conditional recovery attempt for C12 after
identifying the acquisition failure and obtaining the approved source
image. Retain the original failed OCR record and the other 28 cached input
records as the paired control. C25's paid amount and the damaged C03/C28
operands need source confirmation. C05 and C15 retain their literal OCR
name damage pending independent evidence.

The comparison tables, source audit and remaining candidate trace are
under `artifacts/pipeline-improvement-experiments/v3-i04-i05/`.
