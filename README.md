# PantryProof

PantryProof is an Android household inventory and receipt history app. The [standalone Android build](mobile/android/ON_DEVICE.md) reads receipts on the phone using PP-OCRv6 Medium and the Price-Verified Self-Correction Pipeline. Review the extracted details and confirm what goes to Inventory and Receipt History.

## Windows companion fallback

1. Build and install the companion-enabled Android variant using the [Android guide](mobile/android/README.md#build-the-presentation-variant).
2. Connect your phone to the prepared Windows host by USB. Enable USB debugging and accept the phone’s authorization prompt for this computer.
3. From the repository root in PowerShell 7, run the launcher and wait for `PANTRYPROOF_COMPANION_READY`.

   ```powershell
   pwsh -File .\scripts\Start-PantryProofCompanion.ps1
   ```

4. On first use, open **Companion connection** in PantryProof, enter the pairing information shown by the launcher, and tap **Pair companion**. If the host already has a saved pairing, start it with `-ShowPairing` to display the code. Keep the companion running while you scan receipts. PantryProof remembers the connection for the next launch.
5. Choose **Add receipt**, capture or import an image, check its preview, and tap **Process receipt**. Review the details, choose a save option, and confirm.

See the [Android guide](mobile/android/README.md) for host prerequisites, APK installation, local Wi-Fi, receipt corrections, and retrying after a connection error.

The standard Android release supports offline inventory and manual receipt entry. The companion-enabled variant processes receipts through authenticated USB or local Wi-Fi.

The [historical Android prototype record](mobile/android/verification/prototype/README.md) preserves earlier verification. Local APKs and handset test reports are kept in the ignored `reports/` directory.

The Price-Verified Self-Correction Pipeline uses a local Kuala Lumpur subset of PriceCatcher data from Malaysia’s Ministry of Domestic Trade and Department of Statistics Malaysia. PantryProof selected and joined the price and lookup records and added outlet aliases and pantry mappings. [Snapshot and provenance](resources/receipt_pricecatcher_kl_v1.json) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
