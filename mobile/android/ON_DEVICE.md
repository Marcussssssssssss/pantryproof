# Standalone PantryProof on Android

The standalone build runs PP-OCRv6 Medium and the Price-Verified Self-Correction Pipeline on an ARM64 phone running Android 8.0 or later. The APK includes both OCR models, the recognition dictionary, and the fitted receipt profile. Receipt processing uses the app’s private local storage and has no Internet permission.

## Build and install

On the build host, use JDK 17 or newer, Android SDK platform 36, and a Python environment with PyYAML. Run the model provisioning command from the repository root. It downloads the publisher’s pinned artifacts and verifies their sizes and hashes. Existing verified assets are reused.

```powershell
.\.venv\Scripts\python.exe -B -m scripts.prepare_on_device_ocr
Set-Location .\mobile\android
.\gradlew.bat :app:assembleOnDevice -PpantryProofOnDevice=true
```

Transfer `app/build/outputs/apk/onDevice/app-onDevice.apk` to the phone and open it to install. Development APKs use the build host’s Android debug signing key. The standalone package `com.pantryproof.prototype.ondevice` has its own Inventory and Receipt History.

Open **PantryProof**, choose **Add receipt**, capture or import a receipt, and tap **Process receipt** in the preview. Review the extracted fields, add or remove rows as needed, and choose which purchased items to include in Inventory. Confirm to save the receipt and selected inventory stock. The **Keep original receipt** option controls photo retention.

## Runtime and model identities

| Part | Implementation |
| --- | --- |
| OCR | PaddlePaddle’s official PP-OCRv6 Medium detection and recognition ONNX exports, ONNX Runtime Android 1.21.0, and OpenCV Android 4.10.0 |
| Python | Chaquopy 17.2.0, CPython 3.13, with the repository’s existing processing and review code |
| Receipt profile | [Accepted fitted profile](../../config/application_proposed_full_pt1_v1.json) and [Kuala Lumpur PriceCatcher snapshot](../../resources/receipt_pricecatcher_kl_v1.json) |

The [OCR asset manifest](../../config/on_device_ocr_models_v1.json) identifies each publisher revision, byte size, and SHA-256. The detector and recognizer take about 132 MiB together. Gradle rechecks the pinned assets before packaging. The publisher repositories provide the same Paddle graph and settings bytes as the Windows profile, alongside the ONNX exports used here. The fitted policy and score thresholds are supplied from the original profile.

The receipt transport binds OCR polygons and scores to the exact image used for processing. The on-device Python bridge runs the same evidence gate, arithmetic checks, extraction, candidate verification, and review generation used by the companion. The Android app reuses its existing review, correction audit, inventory confirmation, retention choice, and durable storage.

Building the standalone variant is opt-in. The `t09Live` companion fallback and `release` offline manual variant remain available from the [Android guide](README.md).

## Verification

The [host parity check](../../scripts/verify_on_device_ocr_parity.py) uses only generated receipt images and compares the accepted Paddle graphs with the pinned ONNX exports. Run `python -B -m scripts.verify_on_device_ocr_parity` with the original pinned Paddle models, the prepared Windows Python environment, and ONNX Runtime 1.21.0 available. On the generated test receipt, both engines produced the same 10 detector polygons and decoded text regions. Maximum absolute tensor differences were 0.002490 for detection and 0.000000238 for recognition. This check measures deployment compatibility for the generated input.

The [Android smoke test](app/src/androidTestOnDevice/java/com/pantryproof/prototype/OnDeviceReceiptSmokeInstrumentedTest.kt) runs the bundled OCR and fitted pipeline on a generated receipt and verifies confirmation and durable storage. Build the companion test APK with `:app:assembleOnDeviceAndroidTest -PpantryProofOnDevice=true -PpantryProofOnDeviceInstrumentation=true`. The smoke test emits the confirmation ID needed by the separate cold-restart check.

The baseline physical test phone used 4 KiB memory pages. OpenCV 4.10.0 in this APK has 4 KiB ELF load alignment. Compatibility with devices that require 16 KiB alignment is unverified.
