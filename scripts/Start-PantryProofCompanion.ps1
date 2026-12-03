#Requires -Version 7.0
[CmdletBinding()]
param([string]$PhoneSerial)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$projectRoot = Split-Path -Parent $PSScriptRoot
$adb = Join-Path $env:LOCALAPPDATA 'Android\Sdk\platform-tools\adb.exe'
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'

if (!(Test-Path -LiteralPath $adb -PathType Leaf)) {
    throw 'Android platform-tools adb.exe is missing from the local Android SDK.'
}
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'The PantryProof Windows Python environment is missing.'
}
if (Test-Path Env:PANTRYPROOF_RECEIPT_TOKEN) {
    throw 'Start the companion in a fresh PowerShell window without an existing receipt credential.'
}

$usbDevices = @(& $adb -d get-serialno)
if ($LASTEXITCODE -ne 0 -or $usbDevices.Count -ne 1 -or $usbDevices[0] -cnotmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]*$' -or
    $usbDevices[0] -in @('unknown', 'offline') -or $usbDevices[0] -like 'emulator-*') {
    throw 'Connect one physical phone by USB, unlock it and accept the USB debugging prompt.'
}
if ($PhoneSerial -and $PhoneSerial -cne $usbDevices[0]) {
    throw 'The connected USB phone does not match the requested serial.'
}
$PhoneSerial = $usbDevices[0]

Push-Location -LiteralPath $projectRoot
$mappingCreated = $false
try {
    & $adb -s $PhoneSerial reverse --no-rebind tcp:8765 tcp:8765
    if ($LASTEXITCODE -ne 0) {
        throw 'Could not create the USB connection on port 8765. Close any previous companion and check adb reverse --list.'
    }
    $mappingCreated = $true
    $random = [Security.Cryptography.RandomNumberGenerator]::GetBytes(32)
    $env:PANTRYPROOF_RECEIPT_TOKEN = [Convert]::ToHexString($random).ToLowerInvariant()
    [Array]::Clear($random)
    Write-Host 'Loading the pinned OCR and Proposed V2 profiles. Wait for PANTRYPROOF_COMPANION_READY.'
    Write-Host 'Phone companion address  http://127.0.0.1:8765  (USB only)'
    Write-Host "Enter this credential in PantryProof  $env:PANTRYPROOF_RECEIPT_TOKEN"
    Write-Host 'Leave this window open. Press Ctrl+C to stop the companion.'
    & $python -B -m scripts.serve_receipt_app_v2
    if ($LASTEXITCODE -notin @(0, 130, -1073741510)) {
        throw "The PantryProof companion exited with code $LASTEXITCODE. See the startup message above."
    }
} finally {
    Remove-Item Env:PANTRYPROOF_RECEIPT_TOKEN -ErrorAction SilentlyContinue
    try {
        if ($mappingCreated) {
            & $adb -s $PhoneSerial reverse --remove tcp:8765
            if ($LASTEXITCODE -ne 0) {
                Write-Warning 'USB mapping removal was not confirmed. Reconnect the phone and check adb reverse --list.'
            }
        }
    } finally {
        Pop-Location
    }
}
