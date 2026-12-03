# PANTRYPROOF_LENG_FINAL_PUBLIC_CORPUS_ACQUISITION_RESULT_01

28 November 2026 MYT · `feature/self-correction`

The targeted pass contributed **zero additional Malaysian grocery receipt originals or preliminary candidates**. Six MMU archive images were retrieved and inspected as screening samples. Four showed foreign outlets and the other two were illegible for this rubric. WildReceipt yielded two probable matches to Tesco images already in ReceiptBench quarantine. No new images were retained.

## MMU Receipt Detection Dataset for YOLO v3

Xinli Teo of Multimedia University published version 3 on 16 June 2026 under CC BY 4.0. The publisher describes a normalized mix of public sources and does not list their identities. The manifest gives one downloadable file, `Receipt_Detection_Dataset_for_YOLO.zip`, at **3,267,976,007 bytes**, with published SHA-256 `63a26250863a25ea4d3a771d85027367e6d64235efd639100ba25aeb02655f26`. The full ZIP was left remote. Verified HTTP 206 ranges returned the ZIP directory, YAML, and six JPEG members. Each retrieved member matched its ZIP length and CRC. The published SHA-256 identifies the release but was not independently computed over the full archive. [Publication](https://data.mendeley.com/datasets/3bgwtdmdjs/3) · [Publisher file manifest](https://data.mendeley.com/public-api/datasets/3bgwtdmdjs/files?folder_id=root&version=3)

| Archive family | JPEGs | Marked `_aug` | Unmarked | Two unmarked images inspected per family |
| --- | ---: | ---: | ---: | --- |
| ds1 | 3,996 | 1,998 | 1,998 | Austrian Eurospar and Unimarkt. Both whole receipts, with softer text in the second. |
| ds2 | 2,862 | 1,431 | 1,431 | Vietnamese Circle K and AEON Hà Đông. One skewed and overlapping, the other legible enough to establish outlet and country. |
| ds3 | 18,020 | 9,010 | 9,010 | Heavy blur or overexposure and speckling on both. Outlet and pantry lines could not be read reliably. |
| **Total** | **24,878** | **12,439** | **12,439** | **Six inspected, zero verified Malaysian outlets or grocery candidates.** |

The archive has 17,414 train, 3,731 validation and 3,733 test JPEGs, with an equal number of YOLO text labels in each split. The YAML defines a single receipt class. The ZIP directory contains no upstream crosswalk or transaction text. The 12,439 unmarked members are a filename count. The number of original captures, distinct transactions and Malaysian grocery receipts in the archive is unknown. The first four photographs show evidence of printed foreign transactions. The genuine or synthetic status of the degraded family is unestablished, and even an unmarked file can be transformed. The six screening JPEGs totaled **594,832 bytes** before removal. Their exact member paths, hashes and observations are in restricted evidence. [Directory inventory](../data/working/supplementary/mmu_yolo/archive_directory_v3.json) · [YAML](../data/working/supplementary/mmu_yolo/publisher_dataset_v3.yaml) · [Sample evidence](../data/working/supplementary/mmu_yolo/screening_evidence_v3.json)

The archive had zero byte-count plus CRC32 matches to the 614 permitted SROIE training representative images. The six sample SHA-256 values had zero matches to indexed image digests. These comparisons do not rule out resized or re-encoded overlap. The absence of a source crosswalk, the foreign sample, and the visible degradation provided insufficient evidence for a bulk acquisition. No Malaysian candidate image reached perceptual or receipt-level comparison.

## Named supplementary sources

| Source | Evidence and disposition |
| --- | --- |
| [dnth receipt search](https://huggingface.co/datasets/dnth/receipt-search-dataset) | The 973 records split 594 train, 32 validation and 347 test. The first two counts sum to 626, matching the pinned SROIE source-train inventory. Three distinct transaction text anchors in the public train preview match permitted SROIE train transcripts, including a 99 Speed Mart invoice number and its basket. This establishes SROIE derivation for the matched records and gives strong evidence for the package lineage. Four Parquet shards total **890,940,083 bytes**. Zero shards downloaded. |
| [mychen76 OCR v1](https://huggingface.co/datasets/mychen76/invoices-and-receipts_ocr_v1) and [OCR v2](https://huggingface.co/datasets/mychen76/invoices-and-receipts_ocr_v2) | The viewers list 2,238 rows and about 282 MB for v1, 3,238 rows and about 430 MB for v2. Available structured and OCR previews show invoice-form records with US-style address fields in v1 and Rp-denominated entries in v2. Public repository metadata gives no license for either and the cards do not map rows to image sources. Zero Parquet shards downloaded. |
| [mychen76 receipts v2 train](https://huggingface.co/datasets/mychen76/ds_receipts_v2_train) | 1,137 rows and about 103 MB. Structured previews include US and UK sellers. The repository gives no applicable image license or origin map. Zero Parquet shards downloaded. |
| [UniqueData grocery sample](https://huggingface.co/datasets/UniqueData/ocr-receipts-text-detection) | Inspected the **65,723-byte XML** and CSV covering 20 images. Transcribed sellers were predominantly North American chains, with SPAR and Momi Toy’s also present. The text screen produced no Malaysia-related hits, and those ambiguous names supplied no Malaysian selling-outlet evidence. The public sample lists CC BY-NC-ND 4.0. The larger offering is marketed separately. The **14,266,799-byte** original image archive and **40,224,670-byte** boxes archive were left remote. |
| [WildReceipt](https://huggingface.co/datasets/Theivaprakasham/wildreceipt) | The loader points to the upstream **185,323,520-byte TAR**. Bounded reads exposed both annotation files. Screened **1,739** published records, 1,267 train and 472 test, with a locality, retailer and currency keyword pass. Most shortlisted Malaysian entries were restaurants or unrelated retail. Two Tesco image IDs are probable existing overlaps, detailed below. The upstream dataset card lists license type and link as N/A. No JPEG members were retrieved or retained. [Upstream dataset metadata](https://github.com/open-mmlab/mmocr/blob/main/dataset_zoo/wildreceipt/metafile.yml) |
| [Standardized mix](https://huggingface.co/datasets/mankind1023/receipt-dataset-standardized) | Read the 258,341-byte manifest and attribution notice. The manifest has **2,780** entries, including 971 SROIE, 798 CORD, 813 Zenodo and 198 Express. The notice points to the upstream datasets for terms. Express documents a restaurant collection. This manifest supplies paths and source prefixes but no independent Malaysian grocery evidence for the other upstream records. The **972,119,060-byte** TGZ was left remote. [Manifest](https://huggingface.co/datasets/mankind1023/receipt-dataset-standardized/blob/main/MANIFEST.csv) · [Upstream attribution](https://huggingface.co/datasets/mankind1023/receipt-dataset-standardized/blob/main/NOTICE.md) · [Express collection](https://expressexpense.com/blog/free-receipt-images-ocr-machine-learning-dataset/) |
| [Roboflow receipt browse](https://universe.roboflow.com/browse/documents/receipts) | Checked the RM-labeled [text_bill_extractor](https://universe.roboflow.com/vc-p6rk4/text_bill_extractor) listing and [Autocount receipt](https://universe.roboflow.com/autocount/receipt-cyp6x). The former lists 613 images, but its individual project and image listing were unavailable during this pass. Autocount lists 300 images and CC BY 4.0 without a source description. Its browse page and requested thumbnails did not resolve in the web tool. Neither supplied verifiable Malaysian grocery image lineage. Explicit SROIE ports were excluded from acquisition. |
| [Open Prices](https://prices.openfoodfacts.org/api/v1/proofs?type=RECEIPT&location__osm_address_country_code=MY&size=100) | One Malaysia location query returned **25 proofs**, including all 13 held candidates. The other 12 again fell in the previously screened food service, fuel, mall or other specialty location group. The earlier memo retained aggregate counts for these 12, so there is no historical ID roster for a byte-for-byte comparison of that subset. The current query exposed no additional credible grocery proof. Zero originals downloaded. |

### WildReceipt and ReceiptBench overlap

- WildReceipt `Image_20/12/a804b8a6065507261bedf92c267dc12d8e2e0f9e.jpeg` shares a distinctive issuer transcription and ordered barcode and item evidence, with reverse reading order, with ReceiptBench `1_PurchaseTicket_506`. The basket includes Buruh and Alif cooking oils, Basso grapeseed oil and repeated baby wipes. This is a strong transaction-level overlap signal.
- WildReceipt `Image_22/13/22f8715c2abe8e87ef052f5408ca1bf5d1e724c7.jpeg` shares the unusual four-line pattern of two Nestlé Bliss rows and two Sensor rows with ReceiptBench `1_PurchaseTicket_518`. WildReceipt transcribes 23 August 2011 and the earlier ReceiptBench image review recorded 23 September 2011. The discrepancy and lack of a WildReceipt image comparison keep this match unresolved.

The two previously quarantined ReceiptBench images stay on hold. The existing confirmed re-encoded overlap examples between ReceiptBench and permitted SROIE train still apply. This pass opened no protected SROIE source-test images, labels or OCR. [Prior overlap and quarantine findings](PANTRYPROOF_LENG_SUPPLEMENTARY_CORPUS_TARGETED_ACQUISITION_RESULT_01.md)

## Corpus and physical receipt requirement

The index contains **656 records and 629 local original-image paths**. There are **79 SROIE and 13 Open Prices preliminary candidates**, plus **30 unresolved SROIE cases**. ReceiptBench still has 29 shortlisted annotation records, including the two local quarantined images. This pass yielded zero new candidates, so there were no new independent review packets or seven-field drafts to prepare. Independent admissions, finalized references and assigned PantryProof partitions are all zero.

| Planning basis | Distinct receipts if conditions are met | Additional receipts to 400 | Additional receipts to 600 |
| --- | ---: | ---: | ---: |
| Independently admitted today | 0 | 400 | 600 |
| All current SROIE and Open Prices candidates clear eligibility, independence and grouping | Up to 92 | At least 308 | At least 508 |
| Both previously quarantined Tesco images also clear all holds and represent separate admissible purchases | Up to 94 | At least 306 | At least 506 |

The current preliminary candidates still require independent eligibility, grouping and seven-field verification. The quarantined images still require provenance and overlap resolution. Missing image terms for WildReceipt and mychen76, missing per-image source attribution from MMU, and unavailable provenance listings for the selected Roboflow projects block those sources from adding usable images on the evidence obtained here. [Existing physical receipt intake](../data/working/supplementary/incoming/README.md)

## Exact files changed

- `docs/PANTRYPROOF_LENG_FINAL_PUBLIC_CORPUS_ACQUISITION_RESULT_01.md`
- `data/working/dataset_index_v1.json` — added the investigation summary and evidence reference. All previous entries and metadata were preserved.
- `data/working/supplementary/mmu_yolo/archive_directory_v3.json`
- `data/working/supplementary/mmu_yolo/publisher_dataset_v3.yaml`
- `data/working/supplementary/mmu_yolo/screening_evidence_v3.json`
