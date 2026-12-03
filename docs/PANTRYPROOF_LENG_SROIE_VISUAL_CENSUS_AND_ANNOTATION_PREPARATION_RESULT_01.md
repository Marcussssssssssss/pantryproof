# PANTRYPROOF_LENG_SROIE_VISUAL_CENSUS_AND_ANNOTATION_PREPARATION_RESULT_01

**28 November 2026 · PantryProof · `feature/self-correction`**

Original-image screening is complete for the **614 unprotected SROIE source-training representatives**. The assisted screen supports **79 grocery candidate records**, with **505 preliminary exclusions** and **30 unresolved records**. **No transcript-only records remain.** Independent admissions and finalized references both stand at **zero**.

| Original-image screen | Records | Grocery candidates | Preliminary exclusions | Unresolved |
| --- | ---: | ---: | ---: | ---: |
| Previously completed pilot and priority screens | 148 | 75 | 48 | 25 |
| Remaining transcript-only records, now screened from originals | 466 | 4 | 457 | 5 |
| **Total** | **614** | **79** | **505** | **30** |

The 466 decisions are saved in 16 sequential checkpoints. The first 269 were the unresolved transcript cases. The next 197 were the earlier transcript exclusions. Four additional candidates emerged from the images, including a packaged snack, a chocolate bar in a mixed basket, a canned soft drink and a barcoded curry-puff pack. The last was previously marked as a transcript exclusion. The completed pilot and priority decisions were carried forward. Targeted reinspection supplied missing annotations and resolved specific count and duplicate questions. The protected source-test files stayed sealed, and 12 previously protected or exact-alias source-training records stayed outside the census. [Visual checkpoint](../data/working/sroie_visual_census_completion_checkpoint_v1.json) · [Combined eligibility ledger](../data/working/sroie_census_eligibility_ledger_v2.json)

## Retailer distribution and purchased rows

| Candidate records per retailer | Retailers |
| ---: | --- |
| 24 | 99 Speed Mart |
| 8 | AEON |
| 3 each | Guardian, King's Confectionery, Moonlight Cake House, Segi Cash & Carry |
| 2 each | De Luxe Circle Fresh Mart, Five Star Cash & Carry, Ghee Hiang, IKEA Cheras, Lavender, Nadeje, Pasaraya Borong Pintar, SLF Cash & Carry, Super Seven Cash & Carry |
| 1 each | Asia Mart, Ben's Independent Grocer, Berry's Cake House, Checkers Hypermarket, FamilyMart, Happy Snacks Enterprise, Hero Distribution, Makassar Fresh Market, Megah Retail, Pasar Mini Jin Seng, Pasar Mini Jin Song, Pasaraya Cinwa, Sang Kee Cheras Restaurant, The Roti Man Bakery, Triple Six Point Enterprise 666, Verbena Confectionery, Wellmart |

The 79 candidates have **268 positive purchased rows**. Across the census, **613 countable records contain 1,639 positive purchased rows**, including excluded merchandise, food service and wholesale goods. One unresolved restaurant slip prints opaque department charges, so its purchased-row count remains unknown. Each row count tracks separately printed positive item lines. Quantities, separate charges, refunds and unpriced modifiers follow the prior census treatment. Retailer groupings in the table are reporting aliases. Original seller, branch evidence, image legibility and item evidence are retained where observed in the restricted records.

## Annotation preparation

All **79** candidates have item-bearing drafts. The **22** previous retailer-only starters now have item rows. The census draft contains **76 packets with 224 rows**. The existing pilot contributes three candidate drafts with 16 rows and one unresolved mixed-basket draft with one row, for **80 packets, 241 draft item rows, and zero retailer-only starters**. The candidate drafts alone contain **240** item rows. The 268 candidate purchased rows include non-pantry or unresolved products, and some drafted rows carry pending scope notes. The final pantry-row denominator requires independent decisions.

| Role | Literal values | Pending value or price basis | Draft unavailable |
| --- | ---: | ---: | ---: |
| Store name | 80 | 0 | 0 |
| Purchase date | 80 | 0 | 0 |
| Receipt total | 77 | 3 | 0 |
| Item description | 241 | 0 | 0 |
| Quantity | 193 | 48 | 0 |
| Unit price | 95 | 134 | 12 |
| Line total | 212 | 29 | 0 |

Forty-two literal dates await normalization. The unresolved two-digit years retain their printed text. Twelve pilot unit-price roles carry draft unavailability markings. Promotional gross prices, printed discounts and rounded totals are retained as evidence. Fractional quantities and printed package sizes are recorded with their respective row evidence. Three receipt totals still require a field-basis or legibility decision. The additional drafts use the existing intake schema and leave unit-price derivation unset. [Census drafts](../data/working/sroie_census_draft_annotations_v2.json) · [Pilot drafts](../data/working/sroie_pilot_draft_annotations_v1.json)

## Independent review and return files

The eligibility packets contain 584 neutral census IDs in **25 batches of up to 24**. The **30 pilot records** keep their existing forms. All 614 eligibility records await independent review and adjudication because no completed independent records were supplied. The two reviewer slots provide capacity for **1,228 independent eligibility entries** and **614 adjudication entries**, including the pilot. The **30 unresolved cases** require explicit scope or identity resolution. The annotation staging file has **79 blank seven-field forms in seven batches of up to 12**. Any newly admitted receipt from the unresolved group takes the same blank form. [Eligibility packets and exact source-image references](../data/working/sroie_visual_census_independent_eligibility_packets_v1.json) · [Existing pilot forms](../data/working/sroie_pilot_blinded_review_v1.json) · [Blank annotation packets](../data/working/sroie_visual_census_independent_annotation_packets_v1.json)

1. The custodian gives each eligibility reviewer a separate copy of one batch's `image_references` and `eligibility_forms`. Use the respective neutral `batch_id` and `review_id` values. Distribute the frozen pilot forms through the same workflow using batch ID `pilot`. Apply the existing image-only country, grocery transaction and qualifying pantry-line rubric, retain evidence pointers and record access failures and ambiguities. The assisted ledger, released transcripts, draft annotations and other reviewers' judgments stay with the custodian.
2. Save each completed eligibility copy under `data/working/sroie_eligibility_<batch-id>_<reviewer-slot>_completed_v1.json`. Use slot `reviewer-1` or `reviewer-2` and enter the actual reviewer reference and review date in each record. For example, use `sroie_eligibility_eligibility-01_reviewer-1_completed_v1.json` or `sroie_eligibility_pilot_reviewer-1_completed_v1.json`. The adjudicator receives both independent returns and saves the linked forms under `data/working/sroie_eligibility_<batch-id>_adjudicated_v1.json`.
3. Release only independently cleared records from the annotation staging file. The custodian draws the retailer- and capture-quality-stratified double-annotation subset before independent annotation and preserves at least `ceil(0.15 × N)` double-annotated receipts for the eventual admitted cohort of size `N`. If all 79 current candidates enter the cohort, at least 12 need double annotation. Copy the blank item template for each verified pantry row in printed order. Record literal and normalized values, unit and adjustment evidence, unavailability and adjudication using the existing form.
4. Save each annotation return under `data/working/sroie_reference_<batch-id>_<annotator-slot>_completed_v1.json`, using slots `annotator-1` and, for the double-annotation subset, `annotator-2`. For example, use `sroie_reference_annotation-01_annotator-1_completed_v1.json`. Save adjudication and verification records under `data/working/sroie_reference_<batch-id>_adjudicated_v1.json`. Keep each batch and its source pointers in restricted custody. To resume intake, provide the completed filenames from `data/working` and identify the batch IDs. The original blank forms and drafts remain available for reference. [Existing annotation and adjudication instructions](research_corpus_execution_v1.md)

## Grouping and corpus shortfall

Original images corroborate **two same-transaction capture pairs**, one MR. D.I.Y. pair spanning the pilot and census and one B & Best Restaurant pair. Both are under duplicate holds pending independent recording. The ledger flags eight grocery candidates across the Pasaraya Cinwa reprint and three possible related groups. Resolve the reprint's original linkage and the relatedness of the 99 Speed Mart and Moonlight records. Unknown contributor grouping remains an admission hold where the methodology requires it. The observed repeated receipt markers supply linkage clues. Unknown source-test near-overlap and exposure require the existing custodian decision before any independence-sensitive use. [Restricted grouping evidence](../data/working/sroie_census_eligibility_ledger_v2.json)

| Planning scenario | Gap to 400 | Gap to 600 |
| --- | ---: | ---: |
| Zero currently admitted | 400 | 600 |
| All 79 candidates qualify as distinct admissible transactions | 321 | 521 |
| All 79 candidates and 30 unresolved records qualify as distinct admissible transactions and all current exclusions stand | 291 | 491 |

Once the admissible SROIE count `N` is established, use the existing supplementary procedure with a count gap of `max(0, target - N)`. Record retailer, branch, basket length and capture gaps alongside the count. Follow the existing consented collection route for the uncovered strata, using opaque contributor and transaction identifiers, same-purchase capture grouping, and the same seven-field annotation and adjudication. The final recruitment count remains open pending actual admissions and grouping. [Supplementary collection procedure](sroie_corpus_preparation_v1.md#supplementary-consented-collection)

## Files added

- [PANTRYPROOF_LENG_SROIE_VISUAL_CENSUS_AND_ANNOTATION_PREPARATION_RESULT_01.md](PANTRYPROOF_LENG_SROIE_VISUAL_CENSUS_AND_ANNOTATION_PREPARATION_RESULT_01.md)
- [sroie_visual_census_completion_checkpoint_v1.json](../data/working/sroie_visual_census_completion_checkpoint_v1.json)
- [sroie_visual_census_annotation_additions_v1.json](../data/working/sroie_visual_census_annotation_additions_v1.json)
- [sroie_census_eligibility_ledger_v2.json](../data/working/sroie_census_eligibility_ledger_v2.json)
- [sroie_census_draft_annotations_v2.json](../data/working/sroie_census_draft_annotations_v2.json)
- [sroie_visual_census_independent_eligibility_packets_v1.json](../data/working/sroie_visual_census_independent_eligibility_packets_v1.json)
- [sroie_visual_census_independent_annotation_packets_v1.json](../data/working/sroie_visual_census_independent_annotation_packets_v1.json)
