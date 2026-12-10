# Standalone PantryProof on Android

The default Android Studio debug build and the release build run PP-OCRv6 Medium and the Price-Verified Self-Correction Pipeline on an ARM64 phone running Android 8.0 or later. The APK includes both OCR models, the recognition dictionary, and the provisioned fitted receipt profile. Receipt processing uses the app’s private local storage and has no Internet permission.

## Build and install

On the build host, use JDK 17 or newer, Android SDK platform 36, and a Python environment with PyYAML. Run provisioning from the repository root. OCR provisioning downloads the publisher’s pinned artifacts and verifies their sizes and hashes. The fitted receipt profile is derived from the two authorised private release files with the hashes listed in the [integration record](../../docs/final-unified-integration.md).

```powershell
.\.venv\Scripts\python.exe -B -m scripts.prepare_on_device_ocr
.\.venv\Scripts\python.exe -B -m scripts.provision_row_repair_runtime '<authorized private release folder>'
Set-Location .\mobile\android
.\gradlew.bat :app:assembleRelease
```

The default fitted profile directory is `artifacts/row-repair-runtime/`. The default OCR model and dictionary directory is `artifacts/on-device/ocr/`, with OCR provenance files under `artifacts/on-device/ocr-provenance/`. Both provisioners accept `--output` for another destination under `artifacts/`. When building with alternate paths, use `-PpantryProofRuntimeAssets=<profile directory>` for the fitted profile and `-PpantryProofModelAssets=<parent of ocr>` for the OCR assets. An explicit OCR output used by Gradle should end in `ocr/`.

Sign `app/build/outputs/apk/release/app-release-unsigned.apk` with the authorised app signing configuration before installation. It uses the normal package `com.pantryproof.prototype`. For an isolated stand-alone test package, `:app:assembleOnDevice` generates `app-onDevice.apk` with the local debug signing key and its own Inventory and Receipt History.

In Android Studio, open `mobile/android` in this checkout and sync Gradle. The **debug** build of `:app` uses the normal package ID and your debug signing key. Android can update an existing installation in place when the signing certificates match. Use the **onDevice** variant when testing alongside an existing signed release.

Open **PantryProof**, choose **Add receipt**, capture or import a receipt, and tap **Process receipt** in the preview. Review the extracted fields, add or remove rows as needed, and choose which purchased items to include in Inventory. Confirm to save the receipt and selected inventory stock. The **Keep original receipt** option controls photo retention.

## Runtime and model identities

| Part | Implementation |
| --- | --- |
| OCR | PaddlePaddle’s official PP-OCRv6 Medium detection and recognition ONNX exports, ONNX Runtime Android 1.21.1, and OpenCV Android 4.12.0 |
| Python | Chaquopy 17.2.0, CPython 3.13, with the repository’s existing processing and review code |
| Receipt profile | Hash-verified reconstruction weights, calibration and retailer resources from the 56-receipt fitting release |
| Review terminology | [Kuala Lumpur PriceCatcher snapshot](../../resources/receipt_pricecatcher_kl_v1.json) for the existing terminology mappings in the review UI |

The [OCR asset manifest](../../config/on_device_ocr_models_v1.json) identifies each publisher revision, byte size, and SHA-256. The detector and recognizer take about 132 MiB together. Gradle rechecks the OCR assets before packaging, and the Python runtime verifies both receipt assets. The publisher repositories provide the same model family as the Windows profile, with ONNX exports used here. The reconstruction model retains the fitted confidence mapping and 0.80 field threshold. Inventory writes still require the user's confirmation.

The receipt transport binds OCR polygons and scores to the exact image used for processing. Android and the Windows companion use the same reconstruction runtime after the app evidence gate. Android uses ONNX Runtime and OpenCV for OCR. The thesis used cached OCR from Windows Paddle. The Android app reuses the existing review, correction audit, inventory confirmation, retention choice, and durable storage.

The optional `t09Live` companion remains available from the [Android guide](README.md). To build it without provisioning embedded OCR, use `:app:assembleT09Live -Pt09UsbLoopback=true -PpantryProofOnDevice=false`. The same opt-out enables the debug fixtures and a manual-entry-only release. The companion uses the same receipt asset provisioning command as the standalone app.

## Verification

The [host parity check](../../scripts/verify_on_device_ocr_parity.py) compares the pinned Windows Paddle models and publisher ONNX exports on a generated receipt. Use a separate Windows AMD64 CPython 3.13.7 development environment with the pinned application packages and Python `onnxruntime==1.21.0`. The Android ONNX Runtime artifact has its own version, and the approved Windows companion environment retains its pinned dependency set. Provision the pinned ONNX assets before running the check. [Windows environment setup](../../docs/prototype_backend_setup.md#install-and-acquire-assets) · [OCR asset pins](../../config/on_device_ocr_models_v1.json)

```powershell
$parityPython = '<path to the parity environment python.exe>'
& $parityPython -B -m pip install -r requirements-app.txt onnxruntime==1.21.0
& $parityPython -B -m scripts.verify_on_device_ocr_parity
```

Run the commands from the repository root. Use `--assets` or `--paddle-model-root` for alternate directories containing the same pinned files.

On the generated test receipt, both engines produced the same 10 detector polygons and decoded text regions. Maximum absolute tensor differences were 0.002490 for detection and 0.000000238 for recognition. This check measures deployment compatibility for the generated input.

The [Android smoke test](app/src/androidTestOnDevice/java/com/pantryproof/prototype/OnDeviceReceiptSmokeInstrumentedTest.kt) runs the bundled OCR and fitted pipeline on a generated receipt and verifies confirmation and durable storage. Build the companion test APK with `:app:assembleOnDeviceAndroidTest -PpantryProofOnDevice=true -PpantryProofOnDeviceInstrumentation=true`. The smoke test emits the confirmation ID needed by the separate cold-restart check.

The ARM64 ONNX Runtime and OpenCV builds use 16 KiB ELF load alignment. When changing native dependencies, check the load segments of every shared library in the final APK and use `zipalign -c -P 16 -v 4 app-release.apk` to check APK packaging. Exercise the receipt smoke test on a device running with 16 KiB memory pages to verify runtime compatibility.
