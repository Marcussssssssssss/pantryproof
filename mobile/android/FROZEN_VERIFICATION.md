# Frozen V3-I05 Android verification build

The `frozenVerification` build installs as `com.pantryproof.prototype.frozenverification` on Android 8 or later with an ARM64 ABI. It selects the frozen V3-I05 flags at the Java-to-Python bridge. The existing debug, release and standalone variants retain their normal configuration.

The verification build uses the frozen donor, all reconstruction changes through I05, the fitted profile, normal price features and the existing review policy. It uses the Android ONNX/OpenCV OCR path. The experimental Windows OCR adapter and I08 calibration are excluded.

## Build and install

From `mobile/android`, after provisioning the pinned assets as described in [the on-device guide](ON_DEVICE.md), run:

```powershell
.\gradlew.bat :app:assembleFrozenVerification :app:assembleFrozenVerificationAndroidTest -PpantryProofFrozenVerificationInstrumentation=true
```

Android Studio Run uses the verified assets in `artifacts/on-device/ocr/` by default. Keep the three pinned files there after provisioning. Use `-PpantryProofModelAssets=<parent-of-ocr>` if the verified native OCR assets are staged at an alternate path. Both APKs use the local debug signing certificate. The verification build shares the standalone manifest, which starts the local OCR application and removes the Internet permission.

```powershell
adb devices -l
adb shell getprop ro.product.cpu.abilist
adb install -r app/build/outputs/apk/frozenVerification/app-frozenVerification.apk
adb install -r -t app/build/outputs/apk/androidTest/frozenVerification/app-frozenVerification-androidTest.apk
```

## Run on a physical device

Enable airplane mode before launching the app. The bundled instrumentation creates its own receipt fixture and checks native OCR, fitted review, editing, stock selection, persistent history, and idempotent inventory replay.

```powershell
$runner = 'com.pantryproof.prototype.frozenverification.test/androidx.test.runner.AndroidJUnitRunner'
$smoke = 'com.pantryproof.prototype.OnDeviceReceiptSmokeInstrumentedTest'
adb shell am instrument -w -r -e class "${smoke}#generatedReceiptProducesLocalOcrAndFittedReview" $runner
```

Copy the `pantryproof_confirmation_id` from the first test output. Force-stop the verification package and run the dedicated cold-restart check with that ID.

```powershell
$receiptId = '<confirmation ID emitted by the first test>'
adb shell am force-stop com.pantryproof.prototype.frozenverification
adb shell am instrument -w -r -e class "${smoke}#generatedPurchaseSurvivesColdRestart" -e receiptConfirmationId $receiptId $runner
adb logcat -d -v threadtime -s 'PantryProofLocal:I' 'python.stdout:I'
```

On authorized development receipts, test both camera capture and image import. Check preview orientation, the OCR text and polygons, the structured review, manual edits and units, and explicitly select the items to add. Confirm once, retry the same confirmation, and check that stock and history contain one outcome. Restart and verify the resulting quantity and unit. Try an unreadable or non-receipt image and check that the failure leaves stock unchanged.

Record device model, Android version, cold and warm runs, `ocr_ms`, `PantryProofFrozen ... extraction_ms` and the preview-to-review latency emitted by the instrumentation. `review_ms` includes Python bridging, extraction and review projection. `total_ms` begins after input preparation. Use the measured preview-to-review time for the broader end-to-end comparison. Native-device OCR comparisons require actual device observations.
