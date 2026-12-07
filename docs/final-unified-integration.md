# Unified PantryProof integration

The integration starts at GitHub main `89e492725d1ffd0d112f2e4f5a0d5871687443fb`, which includes Leng’s self-correction branch `4368589` and standalone deployment `9a8087a`. Tai’s local app started at `0ae8166`. Main already incorporated the shared app, correction, review, persistence, and companion work. The integration ports Tai’s separately evaluated extraction and confidence rules into those entry points.

## Application and pipeline

- Normal Android release processes on the phone. An optional Windows companion supports the existing USB and authenticated Wi-Fi routes. Both use the portable reconstruction runtime.
- The runtime starts from the source-bound OCR evidence, uses the existing B2 and B3 parsers for candidates and applies the fitted retailer-aware row reconstruction, monetary and footer filtering and candidate ranking. My Hero, FMH and Tip Top recovery rules travel with the runtime.
- The review retains the selected value, original extraction where linked and OCR token evidence. The existing interface supports editing, adding, removing and restoring items. It keeps receipt history and inventory inclusion separate. Confirmation, local persistence, original image retention, retry and transport pairing use the existing app paths.
- The former research profile remains in the repository for reproducing its evidence. The standard production launchers require the provisioned reconstruction profile.

## Provision locally

The build requires the OCR assets listed in `config/on_device_ocr_models_v1.json` and these two files from the authorised private reconstruction release. The private release folder can be on either contributor’s computer.

| Input | SHA-256 |
|---|---|
| `frozen_model_configuration.json` | `a219547a0b4a3bb22e04384abcc4132b7c9626e34bb61956167440b4f1fd9dbd` |
| `retailer_resources.json` | `3d623725f98e0f18eea06e17f9077d3206d3b84a862799b6bfd9e5976e8d7f49` |

```powershell
python -m scripts.provision_row_repair_runtime '<authorized private release folder>'
python -m scripts.prepare_on_device_ocr
```

The provisioning command validates the source artifacts and derives the runtime model at `artifacts/row-repair-runtime/row_repair_model.json` with SHA-256 `276101ad166c61078b2002a755f827379821cf89cea659885dd14fccee645daf`. It keeps the original retailer-resource bytes. The portable model retains the exact feature order, coefficients, calibration and 0.80 threshold. The resulting APK includes provisioned resource bytes. Share it within the scope of those assets.

The Windows companion and validation parity checker both default to `artifacts/row-repair-runtime/`. Both accept `--runtime-assets <directory>`. To provision an alternate directory under `artifacts/`, pass `--output <directory>` to the provisioner. Android's fitted profile and OCR asset directories are documented in the standalone build instructions.

Use the [standalone build instructions](../mobile/android/ON_DEVICE.md) for normal release and the separately packaged test build. The optional companion continues to need its installed, pinned Windows OCR environment.

## Validation boundary

The retained checkpoint replay is stored under `artifacts/checkpoint-validation-replay-20261207/`. Its relocation manifest records each original path and SHA-256 while preserving the historical scoring provenance. Store subsequent item-row diagnostics under `artifacts/pipeline-improvement-diagnosis/`.

The latest thesis-stage extraction comparison used 56 fitting receipts, 14 separate calibration receipts, the same 29 validation receipts and cached Windows OCR. Micro-F1 was 0.6403, CER was 0.5970 and WER was 0.6138. Both releases retain the same extraction choices and field eligibility on those cached inputs. The portable replay matched all field values, row order and source evidence on the 29 receipts. On the receipt with B2 header recovery, two probabilities differ from the saved research replay because there is one more donor candidate per header. Neither crosses the policy threshold.

The application has a different OCR runtime and an additional receipt admission gate. A host check passed already cached OCR geometry through the production review envelope without rerunning OCR. The app gate admitted 19 of 28 completed OCR records. All 19 matched the thesis extraction values and rows, and the other nine returned insufficient evidence. The cached OCR failure remained outside the successful group. This check measures application compatibility on retained inputs. The 29-receipt extraction metrics remain associated with the original common OCR and scoring configuration.

The bundled runtime also processed the existing generated test receipt on a physical ARM64 Android phone. The app produced 21 OCR regions, three purchased rows and 15 scored review fields. The instrumented scenario exercised row editing and confirmation, then opened the persisted inventory and receipt history after a cold restart. This was an application workflow check on a generated image.

## Branch synchronization

Fetch the integration branch into a clean or separate clone and use that branch for review. Keep any existing local edits or data in the original checkout.

```powershell
git fetch origin
git switch --track origin/feature/final-unified-integration
```

After the pull request is merged, fetch and fast-forward a clean `main` checkout. The private release inputs remain local and must be provisioned on each build host.

The original prototype, dataset intake annotator and intermediate B1/B2 research experiments remain in the approved local recovery archive and research workspace. The annotator refers to private custody paths. The production application and packaged runtime do not depend on those files.
