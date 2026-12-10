# Conventional offline OCR batch V1

`scripts.offline_ocr_batch_v1` uses the existing `SubprocessOcrProvider`, its bounded PNG-to-BGR8 preparation and its conventional PaddleOCR subprocess. The recognition output preserves provider order, text, scores and processed-image polygon coordinates. Preflight does image decoding and hashing without importing PaddleOCR or starting a worker. The batch writes no image copies.

The existing `measure` mode measures a generated image binding. `serve` and `serve-prototype` are HTTP entry points. The offline `scripts.research_ocr capture` command authorizes and supervises the native executor. Its approval neither authorizes the conventional provider nor admits a smoke or research batch into this runner.

## XINN preflight

Use Tai's independently verified Windows AMD64 CPython 3.13.7 virtual environment, the existing verified PaddleX `OCR.yaml`, and the actual installed detector and recognizer directories. `config/offline_ocr_batch_runtime_v1.json` gives the expected package versions, CPU settings, configuration size and hash, and all six model file sizes and hashes. Use an operator-selected staging directory for acquisition. Take installed directory paths from the verified XINN environment. Keep the output parent ACL-restricted and outside Git. Use a new absolute output directory for each command.

Copy the example input manifest into private storage. Supply stable image IDs, canonical absolute local paths and expected original SHA-256 values. An input PNG can also be the processing PNG by omitting the separate `png_path` and `png_sha256` pair. A JPEG requires a separately prepared PNG. Bind the exact preparation and image association in the scope approval. The runner deliberately leaves this transformation to the existing custody procedure. It checks the provider's current PNG size and dimension bounds. Inputs with duplicate IDs, paths or filesystem aliases are refused.

Set the variables below to the independently verified local paths and digests. `$sourceSha` is the delivered digest of `config/offline_ocr_batch_sources_v1.json`. `$inputSha` is the frozen manifest's byte digest. Use the source bytes exactly, including line endings. The report identifies the actual Python, package versions, model locations and hashes, and all image and BGR8 bindings. Review it in private custody.

```powershell
Set-Location -LiteralPath $checkout
$pins = @(
  '--input', $inputPath, '--input-sha256', $inputSha,
  '--source-sha256', $sourceSha, '--configuration', $ocrYaml,
  '--detector', $installedDetectorDirectory, '--recognizer', $installedRecognizerDirectory
)
& $xinnPython -B -m scripts.offline_ocr_batch_v1 preflight @pins --out $newPrivatePreflightDirectory
```

## Smoke and research execution

Copy `config/offline_ocr_batch_input.example.json` to private storage. Replace the example source and processing-PNG paths with actual, absolute local paths and supply the approved SHA-256 values for the corresponding bytes. The loader verifies canonical local paths and file identities.

The live `run` action currently returns `OFFLINE_BATCH_AUTHORIZATION_UNAVAILABLE` after preflight. The missing dependency is a reviewed conventional batch admission verifier that authenticates the scope-specific decision(s), binds the exact input manifest, source and runtime pins, output custody and execution window, and supplies one-shot admission with live host isolation, cancellation, and teardown checks. A command-line digest, a successful preflight, and a prior Android, HTTP, or native-worker approval do not grant this admission. The batch adapter and failure handling can be exercised with mocked grants and provider calls in the focused tests.

For a smoke batch, use `scope: smoke`, a small explicitly approved image list and a scope-specific offline decision. For research, use `scope: research` and separately bind the authorized corpus release, finalized partition/cohort roster, exact processing images, permission and custody evidence, and the existing integration-reserve exclusions. Preserve the required held-out approval and custody rules. Receipt A is an integration reserve and excluded from formal research.

Once a compatible admission verifier has been approved and wired, the same input and environment arguments select the guarded batch action. Use a credential-free Python process. The admission verifier must approve the exact run and verify actual offline conditions before provider construction.

```powershell
# Use only after the conventional batch admission verifier is available and the exact batch is approved.
& $xinnPython -B -m scripts.offline_ocr_batch_v1 run @pins --out $newPrivateRunDirectory
```

The result is UTF-8 `recognition.jsonl` in manifest order, with sorted object keys and one JSON record per image. Each successful record contains `rec_texts`, `rec_scores`, and `rec_polys` under `recognition`. Failed or unattempted inputs carry fixed categories. Durations and UTC timestamps reflect the actual attempt. `summary.json` records the SHA-256 of `recognition.jsonl` and `preflight.json`, the completion count, and scratch status. A teardown failure halts further dispatch and leaves any residue in private custody for investigation.

The output contract is `config/offline_ocr_batch_output.schema.json`. The focused tests use generated files and mocked admission and provider calls.

```powershell
$fixtureDir = Join-Path $PWD ('data/working/offline-ocr-batch-test-' + [Guid]::NewGuid().ToString('N'))
& .\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --basetemp $fixtureDir tests/test_offline_ocr_batch_v1.py
```
