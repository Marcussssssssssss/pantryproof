# SROIE source-train eligibility census

**2026-11-27 · Full-population transcript triage, priority image screening and draft annotation.**

| Evidence | Representatives screened | Grocery candidates | Preliminary exclusions | Other unresolved |
| --- | ---: | ---: | ---: | ---: |
| Frozen pilot image screen | 30 | 3 | 25 | 2 |
| New source-train image screens | 118 | 72 | 23 | 23 |
| Released transcript triage only | 466 | 0 | 197 | 269 |
| **Total** | **614** | **75** | **245** | **294** |

All 584 remaining representatives passed through the transcript checkpoint. The 118 new original-image screens prioritize identifiable retail, pantry cues and mixed or ambiguous sales. The count of 75 is a count of candidate receipt records. One is a printed reprint and several have potential related-transaction links. Selling-outlet, transaction, pantry scope and intake adjudication are pending. The source-test files stayed sealed. The frozen draw held seven known cross-split source-train records and five within-train exact aliases outside the census. The independent pilot review and adjudication records have yet to be supplied. [Frozen pilot result](sroie_pilot_annotation_result_v1.md) · Restricted combined ledger (custodian-held evidence, `sroie_census_eligibility_ledger_v1.json`)

## Retailers and purchased rows

The 148 image-screened documents contained **461 positive purchased rows**, including non-pantry merchandise and food service. The 75 candidate receipts contained **261** of those rows. Purchased-row counts are unset on all 466 transcript-only records. The count follows the pilot convention of counting printed item-bearing sale rows and omitting separate discounts, returns, charges and unpriced modifiers.

The candidate retailer distribution is **99 Speed Mart 24**, **AEON 8**, and **three each** for King's Confectionery, Moonlight Cake House and Segi Cash & Carry. De Luxe Circle Fresh Mart, Five Star Cash & Carry, Ghee Hiang, Guardian, Lavender, Nadeje, Pasaraya Borong Pintar, SLF Cash & Carry and Super Seven Cash & Carry each have two. Sixteen retailer labels each have one. These are reporting aliases with raw labels retained in the restricted ledger.

## Seven-field preparation

The new census file contains **50 item-bearing draft packets with 109 item rows** and **22 retailer-only starters**. The frozen pilot adds **four item-bearing packets with 17 rows**, including one packet for an unresolved mixed basket. Combined coverage is **54 item-bearing drafts, 126 draft rows and 22 retailer-only starters**. Fifty-three of the 75 image-supported candidates have at least one drafted item row.

| Role | New packets or rows with a literal draft value | New packets or rows awaiting a value or ruling |
| --- | ---: | ---: |
| Store name | 72 | 0 |
| Purchase date | 50 | 22 |
| Receipt total | 47 | 25 |
| Item description | 109 | 0 |
| Quantity | 84 | 25 |
| Unit price | 55 | 54 |
| Line total | 105 | 4 |

Twenty-eight literal dates await two-digit year normalization. Promotional pricing, rounding, uncertain print and unit basis are documented as pending where applicable. These counts cover prepared fields only. The underlying pantry-row denominator awaits independent verification. Both draft files use the existing intake schema and remain at `DRAFT`. **Final admitted receipts and finalized reference annotations both stand at zero.** New draft packets (custodian-held evidence, `sroie_census_draft_annotations_v1.json`) · Frozen pilot drafts (custodian-held evidence, `sroie_pilot_draft_annotations_v1.json`)

## Identity and supplementary count

The ledger flags two likely alternate-capture pairs with identical ordered released text. One pair also shares a printed bill identity. A same-seller, same-date and same-total pair with different invoice numbers remains two document records pending relatedness review. Candidate holds include the printed reprint, the two close 99 Speed Mart purchases and the three Moonlight Cake House records with a recurring loyalty marker. Contributor identities and transaction-group confirmation remain pending. The known overlap protections still apply, with unknown source-test near-duplicates and exposure pending separate custodian clearance before any independence-sensitive use.

| Receipt count scenario | Gap to 400 | Gap to 600 |
| --- | ---: | ---: |
| Current admissions, zero | 400 | 600 |
| All 75 current candidates qualify as distinct transactions | 325 | 525 |
| All 75 candidates and 294 unresolved records qualify as distinct transactions, and all preliminary exclusions stand | 31 | 231 |

The last row is a conditional best case under the preliminary classifications. The actual supplementary collection requirement remains open pending independently confirmed distinct transactions and retailer and capture coverage.

## Independent review and resumption

1. Incorporate the two independent pilot reviews and third adjudication using the original neutral IDs when supplied. Continue image-only eligibility review using the same rubric and forms. The 466 transcript-only records still need original-image review, with the 269 unresolved cases prioritized. Keep released labels, assisted findings, other reviewers' decisions and predictions outside the independent packets.
2. Confirm selling outlet, grocery transaction and at least one annotatable pantry row for proposed admissions. Adjudicate the duplicate, related, reprint and contributor holds using the existing methodology. Retain the restricted evidence trail and each decision.
3. Complete the starter and partial packets after scope decisions. Draw the existing retailer- and capture-quality-stratified double-annotation subset of at least 15% of the admitted corpus. Preserve blind annotations, disagreements and adjudication before finalizing the seven-field references. [Corpus preparation workflow](sroie_corpus_preparation_v1.md#human-annotation-and-grouping)

The transcript checkpoint is already at 584 of 584 in 12 batches. Resumption requires the original authorized, custodian-held checkpoint inputs and their byte identities. Running `python -B scripts/sroie_census_v1.py --batch-size 50` checks the frozen binding and resumes after the last saved record if needed. The two visual checkpoint pairs preserve completed image review IDs and each queue's digest. The combined ledger lists the effective evidence and neutral review IDs for all 614 representatives. Use the restricted ledgers as progress records and the existing blank forms for independent judgments. Transcript checkpoint (custodian-held evidence, `sroie_census_screen_v1.json`) · Priority image checkpoint (custodian-held evidence, `sroie_census_visual_screen_v1.json`) · Follow-up image checkpoint (custodian-held evidence, `sroie_census_visual_followup_screen_v1.json`)
