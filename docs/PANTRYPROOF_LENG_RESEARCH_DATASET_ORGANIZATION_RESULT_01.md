# PANTRYPROOF_LENG_RESEARCH_DATASET_ORGANIZATION_RESULT_01

**28 November 2026 MYT · `D:\Heng\FYP2\pantryproof` · `feature/self-correction`**

Organized the current research materials around a restricted 656-record locator index and updated the existing corpus workflow README and incoming-receipt instructions. The index is a view over existing ledgers and manifests; it does not change any receipt's eligibility, grouping, annotation, admission, or partition. No source image was copied, renamed, or moved. No test image, label, or OCR record was opened.

## Dataset locations and coverage

| Source/material | Actual location | Indexed or established status |
| --- | --- | --- |
| SROIE source archive | `data/receipt_dataset_inventory_v0.json` references `D:\Heng\FYP2\dataset_backup\archive.zip` and its accepted digest. This archive is outside the workspace; it was not accessed in this task. | Existing pinned source identity preserved. |
| SROIE extracted source | `data/SROIE2019/train/{img,box,entities}/`; original census image links resolve as `data/SROIE2019/train/img/<source-id>.jpg`. The train image folder contains 626 files. | Existing ledger covers 614 unprotected representatives: **79 preliminary candidates, 30 unresolved and 505 preliminary exclusions**. There are 268 positive purchased-row screen counts among the candidates. No independent admission. |
| SROIE review and drafts | `data/working/sroie_census_eligibility_ledger_v2.json`, `sroie_visual_census_independent_eligibility_packets_v1.json`, `sroie_visual_census_independent_annotation_packets_v1.json`, `sroie_census_draft_annotations_v2.json`, and `sroie_pilot_draft_annotations_v1.json`. Pilot blind form and instructions: `sroie_pilot_blinded_review_v1.json`, `sroie_pilot_independent_eligibility_form_v1.xlsx`, and `sroie_pilot_human_review_readme_v1.md`; adjudication form: `sroie_pilot_adjudication_form_v1.xlsx`. | 80 draft packets including the pilot; 79 census candidates have draft packets. No completed independent returns/adjudications were supplied; existing independent pilot/adjudication workbooks are blank forms. Zero finalized references. |
| Open Prices receipts | Originals: `data/working/supplementary/open_prices/originals/`. Source identities and SHA-256: `source_manifest_v1.json`; eligibility, published labels, image drafts and blind forms are adjacent in the same directory. | **13** candidates/images and draft receipts; **58** pantry-row drafts; zero admissions and finalized references. Source uploader grouping remains as recorded; related receipt pairs remain linked for review. |
| ReceiptBench | Annotations: `data/working/supplementary/receiptbench/ReceiptBench_json_v1.zip`; two retrieved images in `quarantine/`. Screen, overlap and archive member evidence are in adjacent JSON files. | **17** positive Malaysian grocery signals and **12** uncertain leads. The two local images remain quarantined. No admission or finalized reference. Full image ZIP remains unacquired. |
| Incoming receipts | `data/working/supplementary/incoming/originals/`. | Empty, ready for batch/contributor/transaction folders using the existing collection workflow. |
| Evaluation and held-out protection | Existing schema and validation code in `evaluation/manifest_schema.py`, `manifest_validation.py`, and `reference_intake_v1.py`. Source test resides under `data/SROIE2019/test/`. | No finalized corpus or partition manifest exists. Source test remains sealed and was not accessed. |

The restricted index is [dataset_index_v1.json](../data/working/dataset_index_v1.json). It has **656 rows**: 614 SROIE census representatives, 13 Open Prices proof images, and 29 ReceiptBench shortlisted annotation records. Each row carries source IDs, existing image path and hash where available, available retailer/date evidence, prior eligibility and annotation statuses, grouping/overlap/quarantine references, and a null partition. The index distinguishes source-published ReceiptBench labels from PantryProof human references and machine-assisted drafts. It is custodian-only because it links screening and draft locations; do not give it to blinded reviewers.

## Incoming structure

Use the existing [incoming instructions](../data/working/supplementary/incoming/README.md). For each delivery, add files under:

```text
data/working/supplementary/incoming/originals/<batch-id>/<opaque-contributor-id>/<transaction-id>/<original filename>
```

Keep source filenames unchanged. In the restricted intake manifest, assign one capture ID per file and record its relative path, SHA-256, capture type, source/consent reference, and known alternate or related transactions. Paper receipts use the original full photo or scan. Genuine retailer-issued digital receipts retain the original PDF/image and identify any screenshots or renders as derivatives. Keep contributor identity and actual consent evidence in their separate approved custody. The existing `.gitignore` rule excludes `data/working/`; no ignore change was needed.

## Review-to-reference progression

The existing process remains: independent blind image-only eligibility review → adjudication and grouping resolution → release admitted receipts to independent seven-field annotation → adjudicate and verify → freeze finalized references. Machine-assisted drafts and published source labels stay segregated from blind review and cannot become finalized references by themselves. The 30 unresolved SROIE cases stay separately identifiable through their existing `PENDING_ADJUDICATION` status. Whole transaction/contributor groups remain unpartitioned until the existing grouped 60/20/20 corpus-freeze process; no training, validation or test assignments were created here.

## Exact files changed

- `data/working/dataset_index_v1.json` — new restricted index; ignored by Git under the existing `data/working/` rule.
- `data/working/supplementary/incoming/README.md` — clarified batch/contributor/transaction folder structure, original filename handling, capture IDs and intake records.
- `docs/research_corpus_execution_v1.md` — added current dataset map, custodian/reviewer separation, and source intake guidance.
- `docs/PANTRYPROOF_LENG_RESEARCH_DATASET_ORGANIZATION_RESULT_01.md` — this result.

No other files were intentionally changed. The branch remains `feature/self-correction`; pre-existing working-tree changes were preserved.

## Practical blockers

- All 614 SROIE eligibility records still require independent review and adjudication; 30 are unresolved in the assisted census.
- The 13 Open Prices candidates require independent eligibility, contributor/transaction grouping and seven-field annotation/adjudication.
- ReceiptBench's two images remain quarantined pending per-image provenance, rights, source partition and overlap clearance; 15 other positive candidates are not locally acquired.
- No admitted/finalized cohort or partition manifest exists. The protected SROIE source-test material remains sealed.
