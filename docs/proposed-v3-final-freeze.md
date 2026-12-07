# PantryProof final research configuration

The [reproducibility manifest](proposed-v3-final-freeze.json) freezes Configuration F for B1, B2 and B3 and V3-I05 for Proposed V3. The primary comparison gives all four methods the same accepted OCR per receipt and includes all eligible failures. The frozen partition sizes are 86 TRAINING, 29 VALIDATION and 28 HELD-OUT.

## Reproduction

Load the exact fitted model and retailer resources with `RowRepairRuntime.from_files`. Pass every entry in `proposed_v3.extract_flags` to `RowRepairRuntime.extract`, leaving the explicit baseline argument unset. Use the normal fitted price features, the model's 0.80 field acceptance threshold, and its existing completeness and source-evidence checks. Verify the runtime source and asset digests before extraction. The frozen V3 donor remains selected.

Use the corrected B1 and B2 extractors with `baseline.options`. Apply the existing B3 transformation to the corrected B2 result. Configuration F includes refined BC05 and the bounded BC06 date grammar. BE01 is excluded. The owner-authorized F TRAINING binding covers nine existing baseline associations and carries no independent attestation for the corrected packet. Its scope does not extend to V3 predictions.

Freeze predictions and their order before reading the released reference values. Score using the pinned evaluator modules, Official Matcher at 3/5 and frozen normalization with CPython 3.14.4 and Unicode 16.0.0. Retain separate common-OCR acquisition times and extraction times. The optional secondary price analysis fixes the candidate slate and masks the two declared features at inference time.

## OCR and review scope

The blank-region adapter in this release is a separate research experiment. The pinned PaddleX CTC decoder can emit empty text with zero confidence. The adapter checks aligned text, score and polygon arrays and excludes only those blank, zero-score triples. The existing text validator still checks the canonical evidence. The C12 corrective experiment passed text validation and was refused by the offline execution guard. The strict adapter remains the primary OCR route and C12 retains its historical failure in the common cache.

I08 calibration is excluded from the frozen configuration. Automatic resolution requires the existing completeness, confidence and source-safety checks. The saved common-OCR VALIDATION comparison has zero auto-resolved receipts.

## Android

The same model, retailer assets and reconstruction modules can be staged with the existing Gradle tasks. The standalone app's Python bridge currently uses the runtime defaults. An Android verification build must supply the exact manifest switches explicitly before its outputs can be compared with the frozen host configuration. Android uses native ONNX OCR, which needs a separate capture-to-review comparison on a physical device.
