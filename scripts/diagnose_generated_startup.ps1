[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Prepare','Run')][string]$Action,
    [string]$SessionManifest, [string]$ApprovedSha256, [string]$ApprovedProposalSha256,
    [switch]$OwnersApproved, [switch]$FaultMetadataApproved
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$root = Split-Path -Parent $PSScriptRoot
$private = 'C:\Users\Marcus\AppData\Local\PantryProofPrototypeSession'
$python = Join-Path $root '.venv\Scripts\python.exe'
if ($PSVersionTable.PSVersion.Major -lt 7 -or $env:COMPUTERNAME -ne 'FACHOLE' -or
    $root -ne 'D:\Heng\FYP2\pantryproof') { throw 'FIXED_HOST_AND_CHECKOUT_REQUIRED' }
Push-Location -LiteralPath $root
try {
    if ($Action -eq 'Prepare') {
        $draft = Join-Path $root 'config\prototype_manifest.draft.json'
        if ((Get-FileHash -LiteralPath $draft).Hash -ne '08f59524a1e853ebce7c36eb016aa102de1c0d2be0fc9c3ad2e7c8de8592901f') {
            throw 'DIAGNOSTIC_DRAFT_MISMATCH'
        }
        if ((Read-Host 'After physically disconnecting FACHOLE, enter DISCONNECTED') -cne 'DISCONNECTED') {
            throw 'PHYSICAL_CONFIRMATION_REQUIRED'
        }
        $confirmed = [datetime]::UtcNow
        & "$PSScriptRoot\prototype_integration.ps1" -Action Finalize -PhysicalDisconnectionConfirmed `
            -ConfirmedAtUtc $confirmed.ToString('yyyy-MM-ddTHH:mm:ssZ') `
            -ExpiresAtUtc $confirmed.AddMinutes(30).ToString('yyyy-MM-ddTHH:mm:ssZ')
        $epoch = ([datetimeoffset]$confirmed).ToUnixTimeSeconds()
        $final = Join-Path $private "prototype_session_${epoch}.json"
        $finalSha = (Get-FileHash -LiteralPath $final).Hash.ToLowerInvariant()
        $policy = [ordered]@{
            scope='TASK08_ONE_L05_GENERATED_ONLY'; manifest=$final; sha256=$finalSha
            controls=(Get-Content -Raw -LiteralPath $final | ConvertFrom-Json).profile.controls_manifest
            imageSha256='4bb6cdd2b0bbc7e0652d622ed0a5959c2fca05155444358af5ec8596f376578e'
            wrapper=(Get-FileHash -LiteralPath $PSCommandPath).Hash
            driver=(Get-FileHash -LiteralPath "$PSScriptRoot\diagnose_generated_startup.py").Hash
            faultMetadataAllowedForConsideration='Existing Event 1000 only, separate opt-in'
        }
        $proposal = Join-Path $private "task08_${finalSha}.proposal.json"
        $stream = [IO.StreamWriter]::new([IO.File]::Open($proposal,'CreateNew','Write','Read'))
        try { $stream.WriteLine(($policy | ConvertTo-Json -Depth 5)) } finally { $stream.Dispose() }
        $proposalSha = (Get-FileHash -LiteralPath $proposal).Hash.ToLowerInvariant()
        & $python -B -m scripts.diagnose_generated_startup --verify-package $final $finalSha $proposalSha
        if ($LASTEXITCODE) { throw 'DIAGNOSTIC_PACKAGE_IDENTITY_CHECK_FAILED' }
        Write-Output "TASK08_CONTROLS_MANIFEST_SHA256 $($policy.controls.sha256) $($policy.controls.path)"
        Write-Output "TASK08_SESSION_MANIFEST_SHA256 $finalSha $final"
        Write-Output "TASK08_PROPOSAL_SHA256 $proposalSha $proposal"
        return
    }
    if (!$OwnersApproved -or $ApprovedSha256 -cnotmatch '^[0-9a-f]{64}$' -or
        $ApprovedProposalSha256 -cnotmatch '^[0-9a-f]{64}$') {
        throw 'EXACT_SESSION_AND_PROPOSAL_APPROVAL_REQUIRED'
    }
    & $python -B -m scripts.diagnose_generated_startup --verify-package $SessionManifest $ApprovedSha256 $ApprovedProposalSha256
    if ($LASTEXITCODE) { throw 'DIAGNOSTIC_PACKAGE_IDENTITY_CHECK_FAILED' }
    $manifest = Get-Content -Raw -LiteralPath $SessionManifest | ConvertFrom-Json
    $scratch = $manifest.profile.launch.working_directory
    if ((Test-Path -LiteralPath $scratch) -or $env:PANTRYPROOF_RECEIPT_TOKEN) { throw 'UNCLEAN_START' }
    $memory = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
    if ($memory.AvailableMBytes -lt 3072 -or ($memory.CommitLimit - $memory.CommittedBytes) -le 2GB) {
        throw 'HOST_HEADROOM_REQUIRED'
    }
    $record = Join-Path $private "task08_${ApprovedSha256}.log"
    $log = [IO.StreamWriter]::new([IO.File]::Open($record, 'CreateNew', 'Write', 'Read'))
    try {
        $log.AutoFlush = $true
        $start = Get-Date
        $log.WriteLine("START_UTC " + $start.ToUniversalTime().ToString('o'))
        $log.WriteLine("SESSION_SHA256 $ApprovedSha256")
        $log.WriteLine("PROPOSAL_SHA256 $ApprovedProposalSha256")
        $log.WriteLine("FAULT_METADATA_OPT_IN " + [bool]$FaultMetadataApproved)
        $observedPid = 0
        & $python -B -m scripts.diagnose_generated_startup --approved-generated-only $SessionManifest $ApprovedSha256 $ApprovedProposalSha256 2>&1 |
            ForEach-Object {
                $line = $_.ToString()
                if ($line -cmatch '^(WORKER_PID (\d+)|WORKER_EXIT 0x[0-9A-F]{8} FORCED [01]|PROTOTYPE_OCR_DIAGNOSTIC [A-Z_]+( peak_job_bytes=\d+)?|OCR_COMPLETED|OCR_COMPLETION_UNCONFIRMED|TEARDOWN_CONFIRMED|TEARDOWN_UNCONFIRMED_QUARANTINE|DIAGNOSTIC_REFUSED_OR_INTERRUPTED)$') {
                    if ($line -match '^WORKER_PID (\d+)$') { $observedPid = [int]$Matches[1] }
                    $log.WriteLine($line)
                    Write-Output $line
                }
            }
        $rc = $LASTEXITCODE
        $end = Get-Date
        if ($FaultMetadataApproved -and $observedPid) {
            # Read existing Application Error events only. Keep no messages, XML, paths or dumps.
            $found = $false
            Start-Sleep -Seconds 3
            try {
                $events = Get-WinEvent -FilterHashtable @{LogName='Application'; ProviderName='Application Error';
                    Id=1000; StartTime=$start; EndTime=(Get-Date)} -MaxEvents 16 -ErrorAction Stop
                foreach ($event in $events) {
                    $values = @{}
                    foreach ($item in ([xml]$event.ToXml()).Event.EventData.Data) { $values[$item.Name] = $item.'#text' }
                    if ($values.AppPath -ne $manifest.profile.launch.executable -or
                        $values.ProcessId -notmatch '^(0x[0-9a-f]+|[0-9]+)$' -or [long]$values.ProcessId -ne $observedPid) { continue }
                    $module = [IO.Path]::GetFileName($values.ModuleName)
                    if ($module -match '^[a-z0-9_.-]{1,96}$' -and $values.ExceptionCode -match '^(0x)?[0-9a-f]{8}$') {
                        $log.WriteLine("WINDOWS_EVENT_1000 module=$module exception=" + $values.ExceptionCode)
                        $found = $true
                    }
                }
            } catch { $log.WriteLine('FAULT_METADATA_QUERY_EMPTY_OR_UNAVAILABLE') }
            if (!$found) { $log.WriteLine('NO_ATTRIBUTABLE_FAULT_MODULE') }
        }
        $log.WriteLine("END_UTC " + $end.ToUniversalTime().ToString('o'))
        if ((Test-Path -LiteralPath $scratch) -or
            ($observedPid -and (Get-Process -Id $observedPid -ErrorAction SilentlyContinue))) {
            $log.WriteLine('CLEANUP_UNCONFIRMED')
            throw 'KEEP_OFFLINE_QUARANTINE'
        }
        if ($rc -ne 0) { throw 'STOP_RETAIN_RECORD_NO_RETRY' }
    } finally { $log.Dispose() }
} finally { Pop-Location }
