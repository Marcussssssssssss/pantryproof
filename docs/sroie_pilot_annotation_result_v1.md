# SROIE source-train pilot and annotation results

27 November 2026 MYT · `feature/self-correction`

Leng confirmed that the dataset provider granted permission to use SROIE. The pilot plan (restricted evidence, `sroie_pilot_plan_v1.json`) records that confirmation and retains the pinned release and attribution lineage. The frozen plan's retention reference refers to [the existing ethics, privacy and export section](proposed_evaluation_protocol_v0.md#74-ethics-privacy-and-research-export-boundary). Review and annotation evidence stayed within the frozen source-train draw. The original source-test partition stayed sealed.

## Actual screen

| Result | Count |
| --- | ---: |
| Images selected and visually screened | 30 |
| Preliminary exclusions | 25 |
| Cases pending eligibility adjudication | 5 |
| Grocery-sale candidates among the pending cases | 3 |
| Verified eligible transactions and Tier A admissions | 0 |
| Distinct merchant labels in the draw | 25 |
| Positive purchased rows across the draw | 87 |
| Positive purchased rows on the three grocery-sale candidates | 17 |
| Draft receipt packets and candidate rows | 4 receipts, 17 rows |
| Finalized independent receipt references | 0 |

The 25 preliminary exclusions include 13 food-service receipts, 10 other-retail purchases, one supplier adjustment and one fuel prepayment chit. The pending cases include grocery purchases from AEON, Segi Cash & Carry and Pasar Mini Jin Song, one mixed convenience basket with an unresolved item, and one generic `Others` purchase. Under the adopted location rule, the grocery candidates still need independent verification of the selling outlet. The AEON image presents a company address and a different footer branch. The other two have specific printed locality evidence that needs the adopted dated corroboration. Retailer distribution across the whole draw includes four Bar Wang Rice, two Restoran Wan Sheng, two MR. D.I.Y., and 22 merchant labels appearing once. Restricted screening ledger (restricted evidence, `sroie_pilot_eligibility_screen_v1.json`)

The row count covers positive item-bearing printed lines across the sample, including food-service and household items in excluded documents. It omits discounts, returns, standalone charges and unpriced modifiers. The draft set takes 16 potentially pantry-relevant rows from the three grocery-sale candidates and one ambiguous pantry row from the mixed convenience basket. Fourteen of those 17 draft rows support a pantry role in the preliminary screen. The other three retain their literal text and need a scope decision.

The 30 drawn image digests are distinct and outside the known protected components. Similar shop templates were distinguishable by printed transaction evidence. One excluded restaurant print identifies itself as a duplicate receipt. Its original remains unlinked. Near-duplicate and contributor independence beyond the pilot is unresolved. Frozen draw (restricted evidence, `sroie_pilot_draw_v1.json`)

## Actual seven-field drafts

| Role | Visible draft | Pending or unavailable |
| --- | ---: | --- |
| Store name | 4/4 | AEON selling branch still needs review |
| Purchase date | 4/4 literal | One two-digit year remains unnormalized |
| Item description | 17/17 literal | Three pantry-role decisions pending |
| Quantity | 17/17 | Printed item counts are stored separately from package size |
| Unit price | 2/17 | Three promotional bases pending, 12 lack a separately printed value |
| Line total | 14/17 | Three promotional gross/net choices pending |
| Receipt total | 4/4 | Printed final amounts retained |

The packets use the existing intake template and link every draft field to source image and printed row evidence. Promotion amounts remain visible as source evidence. Apparent unit prices from single-unit totals were left unavailable unless printed separately. Pantry semantic records are separate and pending independent identity review. The assisted pass used original images only. Released labels can be compared later in the applicable annotation workflow, after independent image review. Restricted draft annotations (restricted evidence, `sroie_pilot_draft_annotations_v1.json`)

## Independent review and admission

1. The custodian gives two named independent human reviewers separate copies of the blank reviewer forms (restricted evidence, `sroie_pilot_blinded_review_v1.json`) and access to the same selected source images via neutral review IDs. Keep the preliminary ledger, drafts, released labels and predictions out of their eligibility review. A third person reconciles dispositions, country and pantry scope, retailer evidence and duplicate concerns.
2. After eligibility adjudication, draw the stratified independent annotation subset by retailer and capture quality. The restricted draft file flags one candidate per occupied grocery stratum for preparation. The final draw must cover at least 15% of the actual admitted corpus and preserve two independent annotation records, disagreements and adjudication. Human annotators must verify store, date and receipt total, confirm the four row roles, and resolve the two-digit date and promotional bases. No machine draft counts as independent annotation.
3. Use the adjudicated pilot to proceed to the applicable census. The current planning gap is 400 to the lower target and 600 to the upper target at zero admissions. The actual supplementary requirement depends on confirmed distinct eligible SROIE transactions and coverage, so the pilot does not justify a recruitment count.
4. Resolve transaction, near-duplicate, alternate-capture and related-record links before admission. SROIE supplies no verified contributor linkage for these pilot images. The owners and supervisor must decide whether affected records stay out or whether to explicitly amend the contributor grouping and independence claim. Keep the public-source stratum distinct, preserve unseen-retailer isolation, then assign approved whole groups to 60/20/20 and reserve the training-only alignment subset.

No corpus or partition manifest can be finalized yet. No genuine training-derived aliases, terminology mappings or historical prices were produced. Release only eligible training-derived resources to the backend integration owner after partition freeze. The November 2025 PriceCatcher observations have no date overlap with the visible dates of the draft receipts and remain unavailable for them. After independent references and grouping, freeze shared OCR under the applicable execution authorization, then use the existing alignment, training-only fitting, validation calibration and PT1/PT2 selectors. No native OCR, fit, calibration or held-out execution ran. [Corpus preparation and verification workflow](sroie_corpus_preparation_v1.md)
