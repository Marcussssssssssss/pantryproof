# PantryProof Android

Open `mobile/android` from the main PantryProof checkout in Android Studio. This project contains the Android UI. The embedded Python backend is packaged from the root `pipeline/` directory. See the [standalone build instructions](ON_DEVICE.md) to prepare the local OCR and pipeline assets.

After Gradle sync, run the `:app` module with **debug** on an ARM64 phone. Debug and release run OCR and the Price-Verified Self-Correction Pipeline on the device. Use **onDevice** for a separate offline test app with independent Inventory and Receipt History.

The optional **t09Live** presentation variant uses the Windows companion. The following sections cover that setup. Confirmed Inventory and Receipt History are saved in the app’s private local storage. Android 8.0 (API 26) or newer is required.

## Prepare the Windows host

Use PowerShell 7 and a repository-local Windows AMD64 CPython 3.13.7 environment at `.venv`. The companion checks the application dependencies, PaddleX OCR configuration, model files, and local price reference at startup. Provision `PP-OCRv6_medium_det` and `PP-OCRv6_medium_rec` under `%USERPROFILE%\.paddlex\official_models` using the application pins. Receipt processing also needs the authorized fitted runtime profile. [Windows environment and OCR setup](../../docs/prototype_backend_setup.md#install-and-acquire-assets) · [Application pins](../../config/application_development_v1.json) · [Fitted profile setup](ON_DEVICE.md#build-and-install)

The [Windows launcher](../../scripts/Start-PantryProofCompanion.ps1) uses the companion runtime and pinned application profile in this checkout.

## Install the APK

Install Android SDK Platform-Tools in Android Studio. The example uses `adb` on PATH first, then `ANDROID_HOME`, `ANDROID_SDK_ROOT`, or the default Windows SDK directory. From the repository root, connect and unlock the phone, enable USB debugging, and accept Android’s prompt. Replace the serial with the one listed by `adb devices -l` and use the APK built from this checkout.

```powershell
$adb = (Get-Command adb -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (!$adb) {
    $sdk = $env:ANDROID_HOME ?? $env:ANDROID_SDK_ROOT ?? (Join-Path $env:LOCALAPPDATA 'Android\Sdk')
    $adb = Join-Path $sdk 'platform-tools\adb.exe'
}
if (!(Test-Path -LiteralPath $adb -PathType Leaf)) {
    throw 'Install Android SDK Platform-Tools and set ANDROID_HOME or add adb to PATH.'
}
& $adb devices -l
& $adb -s '<phone serial>' install -r '.\mobile\android\app\build\outputs\apk\t09Live\app-t09Live.apk'
```

The APK uses the local Android debug signing key and package `com.pantryproof.prototype.t09live`. Installing with `-r` preserves compatible app data when the package and signing key match. If Android reports a signing mismatch, keep the existing installation until its records have been handled.

## Connect by USB

From the repository root, start the companion and leave the PowerShell window open.

```powershell
pwsh -File .\scripts\Start-PantryProofCompanion.ps1
```

The launcher sets up USB forwarding and displays `PANTRYPROOF_COMPANION_READY` after the backend starts listening. In PantryProof, open **Companion connection**, enter the code from the `USB pairing` line without its label, and tap **Pair companion**. The phone retains the pairing across app and companion restarts. After a cable disconnect, start the launcher again if needed to restore USB forwarding.

Stop the companion with Ctrl+C. For USB, leave the phone connected until the launcher finishes closing its forwarding rule.

## Connect over local Wi-Fi

On a trusted private network, connect the phone and Windows host to the same network. Find the Windows Wi-Fi adapter’s private IPv4 address with `ipconfig` and use it in this command.

```powershell
pwsh -File .\scripts\Start-PantryProofCompanion.ps1 -WifiAddress '<host private IPv4 address>'
```

Enter the full value from the `Wi-Fi pairing` line without its label in **Companion connection** and tap **Pair companion**. Wi-Fi uses HTTPS with the companion identity pinned during setup and authenticates receipt requests with the saved pairing. The phone must be able to reach TCP port 8765 on that address. If the network isolates devices or the host firewall blocks access, use USB. Append `-Usb` to the Wi-Fi launch command to make both connections available with the phone on USB.

The launcher shows pairing information on first setup. To display it again, stop the companion and append `-ShowPairing` when you restart it. Use the current Wi-Fi pairing information if the host’s address changes. Keep the pairing information private. To revoke the current pairing, restart with `-ResetPairing` and pair the phone with the newly displayed information.

## Review and save a receipt

1. Choose **Add receipt**, capture or import a photo, check the crop, and tap **Process receipt**. If the companion is unavailable, restore the connection and tap **Retry processing** on the error screen. The selected image and crop are still available.
2. Review the store, purchase date, receipt total, and purchased items against the image. Edit any extracted fields that need correction. Use **Remove from receipt** for an incorrectly extracted line such as `NET TOTAL`. You can undo a removal with **Restore removed items** before confirming. Use **Add purchased item** for a purchased line that extraction missed, then fill its description, quantity, line total, and unit price when available.
3. Turn off **Include in inventory** for a genuine purchased item you do not stock. It stays in the purchase when you save to Receipt History. Choose a stock unit for each item you include in Inventory.
4. Choose the appropriate save option and review the confirmation summary. **Inventory and receipt** saves selected stock and the corrected receipt. **Receipt only** saves the corrected receipt when no rows are included in stock. **Inventory only** updates stock alone. Tap **Confirm** to save.

Receipt History displays the confirmed fields and purchased items. The original extraction evidence and the user's field and row corrections are retained separately from those confirmed values. The option to save the original photo is independent of the extraction evidence.

## Build the presentation variant

Open `mobile/android` with JDK 17 or newer and Android SDK platform 36 installed. Use Android Studio’s SDK location or set `ANDROID_HOME` to the SDK root. Run this command from `mobile/android`.

```powershell
.\gradlew.bat :app:assembleT09Live -Pt09UsbLoopback=true
```

The installable build is `app/build/outputs/apk/t09Live/app-t09Live.apk`. The APK is for the prepared presentation setup and uses Android debug signing.

## Other build variants

`assembleRelease` builds the offline release. `assembleUsbFixture` builds the isolated USB fixture used for development checks. Earlier APKs, physical-phone verification, and application freeze evidence are stored locally under the ignored `reports/` directory. The [historical prototype record](verification/prototype/README.md) preserves the earlier build, test, and accessibility evidence.
