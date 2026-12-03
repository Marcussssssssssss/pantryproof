# PantryProof Leng Task10 Common OCR Route Result 01

**Date** November 29, 2026 (Asia/Kuala_Lumpur)

**Readiness** PASS WITH LIMITATIONS

## 1. Executive result

The common OCR route passed synthetic verification from pinned capture and gate records through assembly, `read_ocr`, and the existing prediction runner. The new regressions exercised 17 assembly refusals, a tampered typed source, a stale runner input digest, and the same source object and digest across B1, B2, B3 and PROPOSED for two synthetic receipts. The final pinned run passed **393 tests and 1,159 subtests**, with zero failures or skips.

The tested cases required no production code changes. The checkout has a pre-existing source/runtime pin mismatch, and actual receipt capture requires independent authorization. The result covers synthetic software behavior.

## 2. Repository and working tree

| Item | Observed value |
| --- | --- |
| Repository | `D:\Heng\FYP2\pantryproof` |
| Branch at start and finish | `feature/self-correction` |
| HEAD at start and finish | `83d63f1f9a93e60d30f875138e173462edb2dedc` |
| Historical reference | `c5ef74be96f1f367cf3d3053f1f8810cf7f7aa40`, an ancestor 21 commits behind HEAD |
| Initial porcelain status | 13 unstaged modifications, 81 untracked files, 0 staged paths |
| Final porcelain status | 13 unstaged modifications, 83 untracked files, 0 staged paths |

The final porcelain delta consists of the new report and test file listed in section 10. File-by-file SHA-256 checks of the 94 pre-existing dirty paths matched the initial snapshot. These include the untracked OCR exporter, diagnostic script and export tests, and the modified runtime helper. The checks used `git status --porcelain=v1 --untracked-files=all` and exact working-tree bytes.

## 3. Runtime, model and configuration identities

The local files were read and hashed. Package versions were queried through `importlib.metadata`. The installed CPython version is **3.13.7, AMD64**. The package metadata reports pytest **9.0.3**, PaddleOCR **3.7.0**, PaddlePaddle **3.3.1**, PaddleX **3.7.2**, NumPy **2.3.5**, OpenCV Contrib **4.10.0.84**, PyYAML **6.0.2**, Pillow **12.3.0**, and Shapely **2.2.0**, matching the inspected pins.

| Identity | Exact local SHA-256 | Verification |
| --- | --- | --- |
| `.venv/Scripts/python.exe` | `200d001707ed494066ef00e31e38330e32490c2a74a450ca5d66d2179396fd0e` | Matches draft launcher |
| Base CPython `python.exe` | `d932e5e2f324d57f392e8fd063dcf6d0185be8a664c57c6d24e7762ed02c28ca` | Matches runtime pin |
| Base CPython `python313.dll` | `41ec4fc4e5bc8b207258590238f7f050b13fdfee84c4a7b1ecff6e945d031a10` | Matches runtime pin |
| `.venv/pyvenv.cfg` | `941d43c6f099d57321e1d9b04885b5ab2ac911d12763edb4d3575d6c113e8901` | Matches runtime pin |
| `scripts/native_local_image_worker_v0.py` | `5dc0c68a2914997a5f939093ea028e95c9d763f6de13e32878606942ec243c4b` | Matches draft worker |
| `PP-OCRv6_medium_det/inference.json` | `0f1a7ec35da36173529c7a60238b7f7919e3831929c3f700ad90ad4896adecd5` | Matches detector pin |
| `PP-OCRv6_medium_det/inference.pdiparams` | `85218d2e3d98f5a21c58b4220627be923a97aee5db3cc71f39536ab31ac53960` | Matches detector pin |
| `PP-OCRv6_medium_det/inference.yml` | `7298d5ead546584af2504d03355f881ac7a7bc0eb1e282d3e159277c1d0af871` | Matches detector pin |
| `PP-OCRv6_medium_rec/inference.json` | `0b2e25e990bd072f1bf77d59d67d508bce6c4bd44af6624e0fb27d6da2cd00e8` | Matches recognizer pin |
| `PP-OCRv6_medium_rec/inference.pdiparams` | `1b01c79a914587933f615569e75de54f2e638ebb5d3f3b3c1b38c24ede8c7319` | Matches recognizer pin |
| `PP-OCRv6_medium_rec/inference.yml` | `991b700facf5b50a7de193468207d5f4255b538dde0d312ae3b7c7a9b6873129` | Matches recognizer pin |
| PaddleX `configs/pipelines/OCR.yaml` | `32b833e0484237a62d1b400e717179eaa2e8c26b2148d10aadaa25450721f431` | Matches configuration pin |
| Prototype grocery gate policy | `7911c21a79b3efaeef139769d515c64b6f08c1e75efabfc3a2df3d887318a0c8` | Draft value matches `GROCERY_LIVE_GATE_V1.policy_sha256` |
| `config/prototype_manifest.draft.json` | `08f59524a1e853ebce7c36eb016aa102de1c0d2be0fc9c3ad2e7c8de8592901f` | Matches diagnostic `DRAFT_SHA`. Prototype controls pin is null |
| `config/research_study.template.json` | `c50fd9a82e7744e694a4c5b19abf79778cc8eaa4cdf59a540463491a642f3089` | Template bytes verified. Corpus, manifest, baseline and research approvals remain placeholders |

The draft contains **89 source pins** and **30 runtime pins**. Checks of length and SHA-256 matched 88 and 29, respectively, with the same single mismatch in both lists and zero unreadable entries. The pre-existing `scripts/synthetic_receipt_backend_smoke_v0.py` was **30,780 bytes** and hashed to `c4a5d0c4dfde6edad63d728d4e68599de5741621385aca4b73dac0e162c28a34`. The draft expects **30,684 bytes** and `5f89c930a40399561a76fed59b8ab4ae5df092ded90bfc23dd7178f68334e164`. This mismatch fails the existing preflight identity check. Model file matches establish local byte identity. A separately authorized research runtime and gate policy still require their own approval.

### Preprocessing and supervised execution

- `scripts/research_ocr.py` identifies a pinned roster PNG and checks its exact digest and the 4 MiB input limit before frame preparation. The roster is the custodian's original-to-PNG and crop association. `_prepare_frame` applies the service's PNG bounds, strips non-pixel metadata, composites transparency over white, and emits packed BGR8 in the encoded coordinate frame. The capture record carries the PNG digest, BGR8 digest and dimensions.
- The supervised worker path runs one CPU dispatch with two threads and pinned detector/recognizer directories and PaddleX YAML. Its source explicitly disables MKL-DNN, document orientation, unwarping, text-line orientation and word-box output. Those overrides take precedence over the YAML's enabled preprocessing defaults. The draft runtime budget is 2 GiB memory, 512 MiB scratch, a 65 s minimum work budget and a 20 s teardown reserve within a 100 s processing deadline.
- `scripts/diagnose_generated_startup.py` ties the fixed L05 diagnostic to its proposal, controls, session and exact source identities. The existing synthetic test produced the actual L05 frame and confirmed PNG SHA-256 `4bb6cdd2b0bbc7e0652d622ed0a5959c2fca05155444358af5ec8596f376578e` and 1100 × 700 BGR8 SHA-256 `4cdf6c56f44a79e5dadcda03ee5bc51238621f83c4236737aa1847e846f2d1d9`. The diagnostic dispatch regression used an injected Python callable.

## 4. Common OCR architecture

| Step | Existing interface and binding |
| --- | --- |
| Capture | `scripts/research_ocr.py` records roster and frame identities, profile and observed payload after the supervised completion, binding and cleanup checks. Task10 supplied synthetic capture records. |
| Gate | A separately pinned gate envelope identifies the exact capture SHA-256 and requested gate-policy reference. Its typed result identifies the receipt. |
| Assemble | `assemble` requires exact capture/gate entry coverage for the approved roster. `read_json` validates file bytes before decoding. `package` checks receipt, original and PNG identities and profile, delegates recognition decoding to the existing adapter, and attaches the recorded gate. |
| Publish and read | `ocr.json` stores each typed source with its canonical SHA-256. `ocr_hashes.json` holds that same receipt-to-source digest map. `read_ocr` verifies the whole-file SHA-256, exact roster coverage and typed source digests and returns `OcrInput` records. |
| Execute | `ResearchExecution.run` calls `run_predictions` with the loaded inputs. The runner verifies their identities before dispatch and freezes the common digest map and method outputs. The prediction entry point receives the manifest, scopes, OCR and configuration. Reference comparison uses a later interface. |

## 5. Synthetic capture-to-assembly verification

Three positive cases generated exact pinned records against a roster derived from in-memory synthetic JPEG and PNG bytes. Each gate's capture digest matched the SHA-256 of the on-disk capture bytes. Its gate-policy reference and receipt matched the request and roster. The round trip retained the captured image ID, PNG provenance, processing profile, typed gate, and any literal OCR texts, polygon coordinates and supplied scores. Missing scores remained null. Both input artifacts retained their original bytes. The original image SHA-256 is checked during assembly and retained in the pinned capture and roster. The typed source provenance carries the processing PNG SHA-256.

The original JPEG digest for the three cases was `92d24bd442f927c34e980589a98d844694340678750440c92f14d95280e73fae`. The processing PNG digest was `b3efb13174b39199a085b5511bc34ab51766486cc7995c43e26d40422f5a3a53`.

| Exact SHA-256 | Recognized | Completed empty | Failed |
| --- | --- | --- | --- |
| Capture file | `6eb3abb52415a1d57e15cf34c7afa6d8fef24636d72b7d921ad6197509e24b65` | `c92139e2c1857169546eb4284127c5d27cffc02c7cc31137cb76f821efffa4ea` | `6b66c8bdc28dc9512be39038fb6847eef3d62987162e37c2ec92556001b285d1` |
| Gate file | `75b63ab58344fc5821a50b53d3b369fa366c97ff22dedd3ab3c81d00d0b141f6` | `6a780e6342a89e84ddffba5111456492f12d6c527733b24c6576b5b0365e9476` | `f70b291c3223e8989f0dde900377222aeec056173ade6f003d2bfc4760e4a0c2` |
| `ocr.json` | `78067e85a58bdf4827eb9e63c750b8ee700adb39c74b0ef5eb644e7626c31a67` | `6a6ecec8636422cf471ddc5c34bfad308350cb83a176282f9371fa31eba82ab5` | `2d4049803da97f95eab4af1165717befec2984847683efbc91a47c92226e699e` |
| `ocr_hashes.json` | `2eb5accc2fe555951c73e70a7adac6ced0bf1f505054aa1cc64f7c631ee64986` | `06bc5ccd6756c07557f53d7680f2d9384e57b6d725a695429e33a8bf66474f3b` | `f9bc6a1c16e315b75bade1cb59c9c05320054ae81089a4de5366fec5532626f2` |
| Source digest stored in both output records | `04fb3390d3f462bc0f9138e4e67da53dcce0eab13e14dd794c4963baf75808e3` | `16ed25ce26289e542f41d543ea4c14f6c0bc1fb5a71f0daccc506bfa6d4bd8f0` | `54e734c0f911893457a49b86c008446db78c29b58e8a81b1f7606f76e7865586` |

`read_ocr` validated all three observed packages. The recognized and completed-empty cases retained `OCR_COMPLETED` with two and zero tokens, respectively. The failed case retained `OCR_FAILED` with zero tokens, a null capture payload and an insufficient gate.

## 6. Fail-closed cases

| Case | Verified refusal |
| --- | --- |
| Modified capture bytes or incorrect capture digest | Exact-byte input pin refused both. A newline triggered refusal for semantically identical JSON. |
| Modified gate bytes | Exact-byte gate pin refused. |
| Gate capture digest names a different valid capture | Gate association refused. |
| Incorrect gate policy | Gate association refused. |
| Wrong receipt ID in capture or gate result | Capture identity check or typed gate association refused. |
| Wrong original or processing PNG digest | Roster identity check refused each independently. |
| Wrong processing profile | Capture identity check refused. |
| Missing or extra receipt | Exact roster coverage refused each independently. |
| Invalid or unavailable processing status | Status allowlist refused each independently. |
| Failed capture with a payload or sufficient gate | Failure consistency check refused each independently. |
| Malformed OCR recognition arrays | Adapter rejected inconsistent text, score and geometry counts. |
| Changed token with a freshly pinned `ocr.json` | `read_ocr` rejected the stale inner source digest. |
| Stale digest on a loaded `OcrInput` | `run_predictions` rejected it before method dispatch. |

All 17 assembly refusals left the output directory empty, including cases where a preceding receipt was valid.

## 7. Four-method shared evidence

The new integration test assembled two synthetic validation receipts, loaded the typed `OcrInput` tuple, and called the real `ResearchExecution.run` and `run_predictions` interfaces. Spies delegated to the actual B1, B2, B3 and Proposed functions. The runner received the loaded tuple by identity and every dispatch used the exact source object and approved digest for its receipt.

| Synthetic receipt | Shared source SHA-256 used by B1, B2, B3 and PROPOSED |
| --- | --- |
| `synthetic-adapter-receipt` | `73e9878368f8e4185108332eaae0b76e28e65662bc231beaabb9e58a607d755b` |
| `task10-synthetic-other` | `963214db26b79070b7c7a5ee319e8c34b7269896042e7ef13c23c5316d5325ff` |

The two-receipt `ocr.json` SHA-256 was `c3daa8614adb3788ffd458cd2537e5d50f7b427db2fe723ab84ef3dfbe062296`. The `ocr_hashes.json` SHA-256 was `b5bfefdf44e1f021dbf5e4ea9572259ea45c66e09067e60ce46444ddaaa0e397`. Its digest map matched the frozen prediction packet and each method's receipt provenance.

- For each receipt, B1 consumed the shared OCR source once. B2 extraction ran over that same source for B2, B3 and PROPOSED. B3 and PROPOSED received their real B2 results, each of which retained the same source object. These are extraction calls over recorded OCR. Prediction-phase guards covered capture, OCR adaptation, frame preprocessing and reference intake, with zero calls.
- All four outputs preserved the source gate and cited only that receipt's source token IDs. Every emitted row and the receipt fields together used the seven roles `STORE_NAME`, `PURCHASE_DATE`, `RECEIPT_TOTAL`, `ITEM_DESCRIPTION`, `QUANTITY`, `UNIT_PRICE` and `LINE_TOTAL`.
- The shared integration input kept absent OCR scores null, and all baseline decision probabilities were null. The Proposed code executed with the repository's already-constructed synthetic scorer and calibration fixtures. No fitting, calibration estimation or reference labels entered prediction.

## 8. Test results

**Interpreter** `.venv\Scripts\python.exe -B`, Windows CPython 3.13.7 AMD64, pytest 9.0.3.

| Run | Collected | Passed | Failed | Skipped | Setup errors | Pytest elapsed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Requested export command with default temp path | 7 | 4 | 0 | 0 | 3 | 1.22 s |
| Requested export command with workspace temp path | 7 | 7 | 0 | 0 | 0 | 0.50 s |
| Initial export plus Task10 run | 29 | 7 | 1 | 0 | 21 | 3.16 s |
| Corrected export plus Task10 run | 29 | 29 | 0 | 0 | 0 | 2.05 s |
| Audited focused regressions, first run | 393 | 393 | 0 | 0 | 0 | 6.16 s |
| Audited focused regressions, final run | 393 | 393 | 0 | 0 | 0 | 5.86 s |

The first sandboxed launcher attempt was denied before collection. The default-temp run then encountered Windows permissions on pytest's temp directory. A fresh workspace `--basetemp` resolved that setup error. The initial new fixture supplied Pillow an RGB bytes object and was corrected to supply a tuple. Both audited runs also passed **1,159 subtests**.

The requested export command was `.\.venv\Scripts\python.exe -B -m pytest -q tests/test_research_ocr_export.py`. The two-file run selected the first two paths below. The audited runs selected all rows, with the listed node IDs for partially selected files.

| Test file | Selected tests | Passed | Subtests passed |
| --- | --- | ---: | ---: |
| `tests/test_research_ocr_export.py` | All | 7 | 0 |
| `tests/test_task10_common_ocr_route.py` | All | 22 | 0 |
| `tests/test_ocr_adapter.py` | All | 14 | 12 |
| `tests/test_research_workstream_v0.py` | `test_baselines_and_injected_method_freeze_deterministically`, `test_held_out_and_changed_evidence_are_refused_before_invocation`, `test_original_source_gate_can_bypass_proposed_and_methods_fail_independently` | 3 | 0 |
| `tests/test_research_execution_v1.py` | `test_session_one_callback_runs_offline_through_common_freeze_and_oracle`, `test_structural_completeness_routes_without_inventing_field_decisions` | 2 | 0 |
| `tests/test_receipt_research_v1.py` | `test_runner_applies_injected_policy_and_freezes_common_predictions` | 1 | 0 |
| `tests/test_layout_b2.py` | All | 30 | 0 |
| `tests/test_presentation_v1_conformance.py` | All | 27 | 1,147 |
| `tests/test_presentation_v1_b2_synthetic_projection_v0.py` | All | 287 | 0 |

The audited suite ran in the pinned Python interpreter with a Python audit hook rejecting child-process launch events and Paddle, PaddleOCR and PaddleX imports. It recorded zero events and zero loaded Paddle packages. No native OCR worker process was started. Pillow handled synthetic image generation and decoding in-process. The held-out rejection regression used a synthetic scope and terminated before method invocation.

## 9. Limitations and unresolved authorization

- The evidence begins at a synthetic capture record. It establishes artifact binding and common prediction input behavior. It supplies no genuine OCR, receipt accuracy, self-correction effectiveness or held-out performance measurement.
- Actual research capture is **BLOCKED** on the mismatched runtime source pin, an approved research session and matching host controls, independently authorized corpus/roster and original-to-PNG association, an approved processing profile, and the exact gate policy and gate/capture records. No approved package for these items was supplied for Task10. The prototype gate digest and model bytes above are verified draft identities.
- The study template still requires the finalized manifest, reference approvals and separately governed research settings for empirical evaluation. Held-out access requires the separately approved custodian freeze. No research receipt data, eligibility work, fitting, held-out or SROIE evaluation, service, Android execution, model downloads, dependency installation or inventory operations were used.

## 10. Changed files and source hashes

| Path | Before | After SHA-256 |
| --- | --- | --- |
| `tests/test_task10_common_ocr_route.py` | Absent | `1813ce0508abb22b327379c361959e748ab35bbbf7c1cdc18daaa920be8544f7` |
| `docs/PANTRYPROOF_LENG_TASK10_COMMON_OCR_ROUTE_RESULT_01.md` | Absent | The final response records the detached exact-byte SHA-256 of this report. |

The following exact working-tree source and input hashes matched in the before and after measurements.

| Path | SHA-256 before and after |
| --- | --- |
| `scripts/research_ocr.py` | `4f8ec91913c52b8cefa60c8cc1821743415efeb1c7d1fd14246270046b3b80ba` |
| `scripts/diagnose_generated_startup.py` | `20025094a589272f1703e96e5810b0ea576165dd17a79f451137ce50993427aa` |
| `scripts/dev_local_image_backend_v0.py` | `209df0a136340e466e966258f3ec7396a917d1959927ae5c22db1d4f41e4fce3` |
| `pipeline/native_local_image_provider_v0.py` | `da07429ccd455306d66f51ea1fb9974e878cb0c7e09638a0aa97c5d4258ba743` |
| `pipeline/native_local_image_executor_v0.py` | `17cab0767da6c9a36cb1e6706343598076eadc90c0eeb1735f528a6448a9626c` |
| `scripts/native_local_image_worker_v0.py` | `5dc0c68a2914997a5f939093ea028e95c9d763f6de13e32878606942ec243c4b` |
| `scripts/gate_c_native_worker_host_v0.py` | `0aeb30d2c4d80090b6313f8a96a8841c67737ed1add274dc742802f81864d81b` |
| `scripts/gate_c_ocr_b2_probe_v0.py` | `c5c84725d8ba0c5885e0266241df1fc7a3b5587ceee13195ac09c658b9c05001` |
| `scripts/synthetic_receipt_backend_smoke_v0.py` | `c4a5d0c4dfde6edad63d728d4e68599de5741621385aca4b73dac0e162c28a34` |
| `evaluation/research_files.py` | `67cb9ce9341fe1d9da18818be4d82680a91e74300313548cefb910186b027bb6` |
| `evaluation/research_runner_v0.py` | `ca8458e7a8cd794d0e7b0968806083c007422e41f1bb5e1e6a32b855048f93b1` |
| `evaluation/research_execution_v1.py` | `dde12623a6b116f95b8a163d85085cf0d476687761409e9b0deefb2fcdb46562` |
| `pipeline/ocr_adapter.py` | `596c9f7166a0ff4e86fe1f110914e2cd005d452293ff5c0c8c6dae36a1d65867` |
| `pipeline/contracts.py` | `efc2f5f3ae386dda91278aef3ad5998d2d4e285ecae3efebbc28df1f870265ca` |
| `docs/research_corpus_execution_v1.md` | `86e0b7012dca05aec2358fde00b79d260362913fa10ee4e9b4ddb5c3f5f7facd` |
| `config/research_study.template.json` | `c50fd9a82e7744e694a4c5b19abf79778cc8eaa4cdf59a540463491a642f3089` |
| `config/prototype_manifest.draft.json` | `08f59524a1e853ebce7c36eb016aa102de1c0d2be0fc9c3ad2e7c8de8592901f` |
| `docs/ocr-windows-packages.txt` | `772dae4272e7fe5b1584e40211ab22ef119489dc5bbd098a06be4a2abdee1897` |
| `requirements-app.txt` | `010fa8086587d7a680497684200fbec7f9ac3bf80931001af2432c1aea2091d1` |
| `requirements-app-test.txt` | `a37d2a57731b19affe81e4d975cb85067438197cb602b96f7fab16a7c533a8fc` |
| `tests/test_research_ocr_export.py` | `cca543307cb5ee027838308f1964f34c8c8782c5fd29c0bb10db337c462df017` |
| `tests/test_research_workstream_v0.py` | `8b39ae0bbc4e7b8d663341cb418ac7b69fa77ba8733141e8dd0f831a05218b06` |
| `tests/test_research_execution_v1.py` | `ccd48b9eaa359b4998225ad511726d2658dbcf8735a6af0af288b442f4f7f1b0` |
| `tests/test_receipt_research_v1.py` | `fb4d3649760aa71e23124eb6547e75fb0fdd50411945a316811743221d3eb103` |
| `tests/test_ocr_adapter.py` | `910da5860520f811aa09f7516f8e355a16e378d1744b5134a45098a36fcf880c` |
| `tests/test_layout_b2.py` | `31c8c4f7b72241d5805d071e5bd17ddf91cba9f63e16336a53622499995213a0` |
| `tests/test_presentation_v1_conformance.py` | `de4c465c207a169cb1943eb753f9c9ce4388e38dee14ee403088c5e4f0eb6743` |
| `tests/test_presentation_v1_b2_synthetic_projection_v0.py` | `fab8d5d13f34988a69e78e59896d5f05f77f5397f5dd733a2016f1c360f3f480` |
| `tests/test_presentation_v1_retained_b2_projection_v0.py` | `968304c21ab88e3c554a58cb22d20a9644a0fdcc2626c6f1e76190640a604058` |
| `data/working/ocr_smoke/synthetic_receipt.png` | `4bb6cdd2b0bbc7e0652d622ed0a5959c2fca05155444358af5ec8596f376578e` |

## 11. Final readiness classification

**PASS WITH LIMITATIONS.** The synthetic capture-to-assembly route and all four prediction methods passed exact evidence and fail-closed verification. Genuine capture remains blocked by the runtime pin mismatch and outstanding approvals.
