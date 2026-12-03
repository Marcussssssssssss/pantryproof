#Requires -Version 7.0
[CmdletBinding()]
param(
    [string] $PhoneSerial,
    [string] $WifiAddress,
    [switch] $Usb,
    [switch] $ShowPairing,
    [switch] $ResetPairing
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
$stateDirectory = Join-Path $env:LOCALAPPDATA 'PantryProof\Companion'
$credentialPath = Join-Path $stateDirectory 'pairing.dpapi'
$identityPath = Join-Path $stateDirectory 'wifi-identity.pem'
$useUsb = !$WifiAddress -or $Usb -or $PhoneSerial

if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'The PantryProof Windows Python environment is missing from .venv.'
}
if (Test-Path Env:PANTRYPROOF_RECEIPT_TOKEN) {
    throw 'Start the companion in a fresh PowerShell window without an existing receipt credential.'
}

if ($WifiAddress) {
    if ($WifiAddress -cnotmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)' -or
        !(Get-NetIPAddress -AddressFamily IPv4 -IPAddress $WifiAddress -ErrorAction SilentlyContinue)) {
        throw 'Use the private Wi-Fi IPv4 address of this computer. Run ipconfig to find it.'
    }
}

if ($useUsb) {
    $adb = (Get-Command adb -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    if (!$adb) {
        $sdk = $env:ANDROID_HOME ?? $env:ANDROID_SDK_ROOT ?? (Join-Path $env:LOCALAPPDATA 'Android\Sdk')
        $adb = Join-Path $sdk 'platform-tools\adb.exe'
    }
    if (!(Test-Path -LiteralPath $adb -PathType Leaf)) {
        throw 'Android platform-tools adb.exe is required for USB. Set ANDROID_HOME or add adb to PATH.'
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
}

$ownerSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$companionLock = [Threading.Mutex]::new($false, "Local\PantryProof.Companion.$ownerSid")
$lockHeld = $false
$locationPushed = $false
$mappingCreated = $false
$previousTemp = $env:TEMP
$previousTmp = $env:TMP
$tempConfigured = $false
try {
    try { $lockHeld = $companionLock.WaitOne(0) }
    catch [Threading.AbandonedMutexException] { $lockHeld = $true }
    if (!$lockHeld) { throw 'A PantryProof companion is already running in this Windows session.' }

    if ($useUsb) {
        $mappings = @(& $adb -s $PhoneSerial reverse --list)
        if ($LASTEXITCODE -ne 0) { throw 'Could not read the USB connection mappings.' }
        if (!($mappings -match '^\S+\s+tcp:8765\s+tcp:8765\s*$')) {
            & $adb -s $PhoneSerial reverse --no-rebind tcp:8765 tcp:8765
            if ($LASTEXITCODE -ne 0) {
                throw 'Could not create the USB connection on port 8765. Close any previous companion and check adb reverse --list.'
            }
            $mappingCreated = $true
        }
    }

    $null = New-Item -ItemType Directory -Path $stateDirectory -Force
    if ($ResetPairing) {
        Remove-Item -LiteralPath $credentialPath,$identityPath -ErrorAction SilentlyContinue
        if ((Test-Path -LiteralPath $credentialPath) -or (Test-Path -LiteralPath $identityPath)) {
            throw 'The saved companion pairing could not be reset.'
        }
    }
    $newPairing = !(Test-Path -LiteralPath $credentialPath -PathType Leaf)
    if ($newPairing) {
        $random = [Security.Cryptography.RandomNumberGenerator]::GetBytes(32)
        try {
            $pairing = [Convert]::ToHexString($random).ToLowerInvariant() | ConvertTo-SecureString -AsPlainText
            $protected = ConvertFrom-SecureString -SecureString $pairing
            [IO.File]::WriteAllText($credentialPath, $protected)
        } finally {
            [Array]::Clear($random)
        }
    } else {
        $pairing = Get-Content -LiteralPath $credentialPath -Raw | ConvertTo-SecureString
    }
    try {
        $env:PANTRYPROOF_RECEIPT_TOKEN = ConvertFrom-SecureString -SecureString $pairing -AsPlainText
    } finally {
        $pairing.Dispose()
    }
    if ($env:PANTRYPROOF_RECEIPT_TOKEN -cnotmatch '^[0-9a-f]{64}$') {
        throw 'The saved companion credential is invalid. Use -ResetPairing to create a new pairing.'
    }

    $backendArgs = @()
    if ($WifiAddress) {
        $backendArgs += @('--wifi-address', $WifiAddress, '--wifi-identity', $identityPath)
        if ($ShowPairing -or $newPairing) { $backendArgs += '--show-wifi-pairing' }
    }
    if ($useUsb) {
        Write-Host 'USB companion address  http://127.0.0.1:8765'
        if ($ShowPairing -or $newPairing) {
            Write-Host "USB pairing  $env:PANTRYPROOF_RECEIPT_TOKEN"
        }
    }
    Write-Host 'Loading OCR and the Price-Verified Self-Correction Pipeline. Wait for PANTRYPROOF_COMPANION_READY.'
    Write-Host 'Leave this window open. Press Ctrl+C to stop the companion.'
    Push-Location -LiteralPath $projectRoot
    $locationPushed = $true
    $scratch = Join-Path $projectRoot 'local_workspace\tmp\companion'
    $null = New-Item -ItemType Directory -Path $scratch -Force
    $env:TEMP = $scratch
    $env:TMP = $scratch
    $tempConfigured = $true
    & $python -B -m scripts.serve_receipt_app_v2 @backendArgs
    if ($LASTEXITCODE -notin @(0, 130, -1073741510)) {
        throw "The PantryProof companion exited with code $LASTEXITCODE. See the startup message above."
    }
} finally {
    Remove-Item Env:PANTRYPROOF_RECEIPT_TOKEN -ErrorAction SilentlyContinue
    if ($tempConfigured) {
        $env:TEMP = $previousTemp
        $env:TMP = $previousTmp
    }
    if ($locationPushed) { Pop-Location }
    try {
        if ($mappingCreated) {
            & $adb -s $PhoneSerial reverse --remove tcp:8765
            if ($LASTEXITCODE -ne 0) {
                Write-Warning 'USB mapping removal was not confirmed. Reconnect the phone and check adb reverse --list.'
            }
        }
    } finally {
        if ($lockHeld) { $companionLock.ReleaseMutex() }
        $companionLock.Dispose()
    }
}
