# PANTRYPROOF_LENG_SUPPLEMENTARY_CORPUS_TARGETED_ACQUISITION_RESULT_01

28 November 2026 MYT · `feature/self-correction`

Acquired **15 receipt images**. The 13 Open Prices images have preliminary image screens, blind review forms and seven-field drafts. The two ReceiptBench images are in quarantine pending provenance and overlap review. The current independently admitted count and finalized reference count both remain **zero**.

## ReceiptBench annotation and image investigation

The pinned release `2e20fb6c4a482f1b61d68cf250be297c49f196b5` supplies **10,630 parseable annotation records** and **10,630 matching image members**. These are the actual release counts. The paper reports 10,656. The 9,991,932-byte annotation archive matches the publisher’s SHA-256 `5461ca86983ffbbafdd8480eea4cf773c734fa9ee84f3c5929eb88260790f6dd`. macOS sidecars were omitted from the counts. [Pinned release](https://huggingface.co/datasets/T0rl/ReceiptBench/tree/2e20fb6c4a482f1b61d68cf250be297c49f196b5) · [Paper](https://aclanthology.org/2026.acl-long.2135/) · [Local annotation archive](../data/working/supplementary/receiptbench/ReceiptBench_json_v1.zip)

All annotations used the same 19 fields, including `seller_name`, `seller_address`, `place`, raw and normalized currency, printed and standardized date, and totals. The **57,468 `detail` rows** contain only `content`, `amount` and `ifTax`. Quantity and unit price sometimes appear inside the description and have no dedicated fields. Some taxed product rows are marked `ifTax`, so item descriptions were checked even when that flag was set. Filename categories are broad and sometimes misleading. Fifteen of the 17 positive records are named `2_DiningTicket_*`. [Screen inputs and rules](../data/working/supplementary/receiptbench/annotation_screen_signals_v1.json)

| Screening outcome | Receipt records |
| --- | ---: |
| Standardized currency `MYR` | 265 |
| Raw `MYR`, `RM` or ringgit evidence | 221 |
| Combined Malaysia-related signals before grocery screening | 433 |
| Positive Malaysian grocery evidence | **17** |
| Additional leads with uncertain location, product or transaction scope | **12** |
| Positive candidates retrieved and checked against their images | **2** |
| Independently admitted | **0** |

Currency counts overlap. The screen checked currency variants, country and city prefixes, seller and street evidence, five-digit postal tokens, retail names, filename categories and item descriptions. The relevant `seller_address` entries generally contain normalized country and city values. No five-digit postal token was present in the 433 shortlisted geographic records. A broader retailer and product pass surfaced three additional matches that documented Ireland or the United Kingdom. The 17 positives had a local seller or outlet signal and identifiable pantry purchases. The 12 uncertain leads include a conflicting USD label, truncated product names, a missing selling locality and a fuel-outlet basket with unresolved transaction scope. [Record IDs and dispositions](../data/working/supplementary/receiptbench/candidate_dispositions_v1.json)

**SROIE overlap is confirmed.** The local crosswalk found 67 ReceiptBench records with normalized seller, date and total matching the 614 allowed SROIE source-training representatives. All 67 are in the `2_DiningTicket_*` filename group, including seven of the 17 positives. Two range-retrieved examples matched the source-training images at the same dimensions with only slight pixel differences consistent with re-encoding. Their file hashes differ. Eight further positive members share that filename group and remain on hold. Matching records elsewhere in the release also contain repeated seller, date, amount and item evidence under different IDs. The released schema provides no per-image original URL, contributor, web-versus-crowd flag or original partition mapping. The exact SROIE source-test overlap cannot be established from the release. Existing protected SROIE source-test images, OCR and labels stayed sealed. Keep ReceiptBench evidence out of any held-out, training or evaluation workflow until the relevant source identities are resolved. [Train overlap crosswalk](../data/working/supplementary/receiptbench/sroie_train_overlap_v1.json) · [Image comparison evidence](../data/working/supplementary/receiptbench/verified_overlap_exemplars_v1.json)

The host supports bounded byte ranges. The ZIP64 directory matched every annotation stem to an image stem. Only two Tesco candidate files were persisted. `1_PurchaseTicket_506` shows Tesco Extra Mutiara and cooking oils, with the transaction date outside the frame. `1_PurchaseTicket_518` shows Tesco Tanjung Pinang, packaged Nestlé products and a printed date of 23 September 2011. Neither file has an exact hash match in the staged SROIE train digest roster. Per-image provenance, rights lineage and non-exact overlap remain unresolved despite the repository’s MIT label. The two files remain in [quarantine](../data/working/supplementary/receiptbench/quarantine/source_manifest_v1.json). The full 5,179,804,161-byte image archive was not downloaded. [Image archive index](../data/working/supplementary/receiptbench/image_archive_index_v1.json) · [Tanjung Pinang retailer location](https://corp.lotuss.com.my/stores/store-locator/lotuss-tanjung-pinang)

## Open Prices originals and annotation preparation

The publisher licenses proof images under **CC BY-SA 4.0** and the data under **ODbL**. The 13 selected originals were downloaded unmodified into `data/working/supplementary/open_prices/originals`. Each decodes as an image, matches the provider’s MD5 and has a distinct SHA-256. The manifest retains proof and location IDs, image URLs, uploader attribution, dates, published amounts and both hashes. All 13 are paper receipt captures from one uploader account. The underlying shopper or household identity is unresolved. [Published terms](https://huggingface.co/datasets/openfoodfacts/open-prices/blob/main/README.md) · [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) · [Local source manifest](../data/working/supplementary/open_prices/source_manifest_v1.json)

| Selling outlet | Images | Positive purchased rows | Draft pantry rows |
| --- | ---: | ---: | ---: |
| Giant Hypermarket Southern City, Johor Bahru | 8 | 51 | 41 |
| Village Grocer Southkey, Johor Bahru | 3 | 12 | 11 |
| Fidani Galleria, Johor Premium Outlets | 1 | 6 | 5 |
| FamilyMart SouthKey, Johor Bahru | 1 | 1 | 1 |
| **Total** | **13** | **70** | **58** |

The two leads show a completed packaged-chocolate sale and a bottled-water convenience purchase. All 13 remain preliminary under the existing scope. Branch names on the Village Grocer and FamilyMart receipts identify the selling outlet. The separate printed issuer addresses are in Selangor. [Giant outlet](https://www.giant.com.my/store-locations) · [Village Grocer Southkey](https://villagegrocer.com.my/contact/) · [FamilyMart Southkey](https://familymart.com.my/our-stores.html)

There are 13 draft values each for store, purchase date and receipt total. The 58 draft item rows carry descriptions and line amounts, with separately printed quantity and unit price on 51 rows each. Five printed final totals differ from the API amounts, and one Fidani printed date differs from its source date. Promotion, tender rounding and unknown unit bases remain visible in the draft notes. The 65 published price rows and 70 provider prediction rows are stored separately. [Eligibility screen](../data/working/supplementary/open_prices/eligibility_screen_v1.json) · [Image-derived drafts](../data/working/supplementary/open_prices/image_draft_annotations_v1.json) · [Blind review forms](../data/working/supplementary/open_prices/blinded_review_packet_v1.json) · [Published annotations](../data/working/supplementary/open_prices/published_annotations_v1.json)

There are no exact image hash matches to the staged SROIE train digest roster. Two same-date Giant pairs have distinct printed transaction numbers. The 10 October pair has consecutive invoice numbers about two minutes apart and remains linked for grouping. The 2 May pair remains linked for relatedness review. Keep all 13 together at the known uploader-group level until the custodian resolves contributor scope. The originals can show invoice QR codes or payment references and stay in restricted custody. [Grouping and source evidence](../data/working/supplementary/open_prices/eligibility_screen_v1.json)

## Other sources and collection intake

The 371-image AI-OCR project identifies Google Drive as its storage and lists Malaysian retailers. Its public repository provides no original-image download manifest. UKM AlphaOCR reports locally collected receipts alongside SROIE, with no standalone image release located. Universiti Malaya reports 100 Malaysian reimbursement receipts across six categories, including groceries, in a restricted thesis. None contributes an additional available image or a verified new transaction here. [AI-OCR project](https://github.com/Shubham30000/ai-ocr-receipt-pipeline) · [UKM report](https://ftsm.ukm.edu.my/v5/file/research/technicalreport/PTA-FTSM-2023-A179376.pdf) · [Universiti Malaya record](https://knova.um.edu.my/student_works_2020s/1044/)

Leng can put approved originals in `D:\Heng\FYP2\pantryproof\data\working\supplementary\incoming\originals`. The intake accepts photos or scans of paper and original retailer-issued digital files, with capture type, evidence, consent and transaction grouping recorded under the existing process. Multiple captures and paper/digital versions of the same purchase share a transaction ID. [Intake instructions](../data/working/supplementary/incoming/README.md) · [Existing collection procedure](sroie_corpus_preparation_v1.md#supplementary-consented-collection)

## Conditional size and remaining work

| Scenario | Distinct receipts if all stated conditions hold | Gap to 400 | Gap to 600 |
| --- | ---: | ---: | ---: |
| Independently admitted today | 0 | 400 | 600 |
| 79 SROIE and 13 Open Prices candidates all qualify and clear grouping | 92 | 308 | 508 |
| The two acquired Tesco receipts also clear provenance, scope and overlap | 94 | 306 | 506 |

Independent eligibility, transaction and contributor adjudication, and the seven-field reference process are still required. Keep the 15-source count as acquired images and the 58-row count as draft line items. No source received a PantryProof split assignment, and no empirical fit ran. [Accepted SROIE census](PANTRYPROOF_LENG_SROIE_VISUAL_CENSUS_AND_ANNOTATION_PREPARATION_RESULT_01.md) · [Existing reference intake and freeze procedure](research_corpus_execution_v1.md)
