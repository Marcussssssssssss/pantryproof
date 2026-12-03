# Generated-only tests. Both the ADB and Windows observations are replaced below.
#Requires -Version 7.4
param([switch]$AvdConsoleReplyOnly)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../data/working/m4_listener/stage1/Stage1-OfflineChecks.ps1')

function Test-Stage1AvdConsoleReplies {
    # Stub only the process boundary so the production ADB decoder and selector both run.
    function Invoke-Stage1BoundedCommand([string]$Executable, [string[]]$Arguments, [int]$TimeoutMs, [byte[]]$InputBytes) {
        if ($Executable -cne 'generated-adb' -or ($Arguments[0..3] -join ' ') -cne '-H 127.0.0.1 -P 5037') {
            throw 'Unexpected generated ADB executable or server'
        }
        $command = $Arguments[4..($Arguments.Count - 1)] -join ' '
        $stdout = switch -CaseSensitive ($command) {
            'devices -l' { "List of devices attached`n$($profile.serial) device transport_id:7`n" }
            '-s emulator-5556 emu avd name' { $fixture.reply }
            default { throw "Unexpected generated ADB arguments: $Arguments" }
        }
        @{
            Stdout=[string]$stdout; ExitCode=0; HostTerminationConfirmed=$true
            Stderr=if ($command -ceq '-s emulator-5556 emu avd name') { [string]$fixture.stderr } else { '' }
        }
    }

    $profile = @{ adb=@{path='generated-adb'}; serial='emulator-5556'; avd='PantryProof_M4_Clean_API36_1' }
    $name = $profile.avd
    $fixtures = @(
        @{ name='exact CRLF'; reply="$name`r`nOK`r`n"; expected='7' }
        @{ name='exact CR CR LF'; reply="$name`r`r`nOK`r`r`n"; expected='7' }
        @{ name='exact LF'; reply="$name`nOK`n"; expected='7' }
        @{ name='wrong AVD name'; reply="Other`r`nOK`r`n" }
        @{ name='case-different AVD name'; reply="$($name.ToUpperInvariant())`nOK`n" }
        @{ name='empty reply'; reply='' }
        @{ name='conflicting AVD name'; reply="$name`r`r`nOther`r`r`nOK`r`r`n" }
        @{ name='missing acknowledgement'; reply="$name`r`r`n" }
        @{ name='wrong acknowledgement'; reply="$name`nok`n" }
        @{ name='acknowledgement on stderr'; reply="$name`n"; stderr='OK' }
        @{ name='trailing space in identity'; reply="$name `r`r`nOK`r`r`n" }
        @{ name='embedded carriage return'; reply="PantryProof_`rM4_Clean_API36_1`r`r`nOK`r`r`n" }
        @{ name='unsupported three carriage returns'; reply="$name`r`r`r`nOK`r`r`n" }
        @{ name='extra blank line'; reply="$name`nOK`n`n" }
    )
    foreach ($fixture in $fixtures) {
        $expected = if ($fixture.expected) { $fixture.expected } else { 'STAGE_1_AVD_ID_REFUSED' }
        $actual = try { Get-Stage1SelectedTransport $profile } catch { $_.Exception.Message }
        if ($actual -cne $expected) { throw "$($fixture.name) expected [$expected], got [$actual]" }
        $disposition = if ($fixture.expected) { 'ACCEPT' } else { 'REFUSE' }
        "PASS $($fixture.name) ($disposition)"
    }
    "Collected $($fixtures.Count) | Passed $($fixtures.Count) | Failed 0"
}

Test-Stage1AvdConsoleReplies
if ($AvdConsoleReplyOnly) { return }

$dummy4 = 'default dev dummy0 table 1002 proto static scope link'
$dummy6 = 'default dev dummy0 table 1002 proto static metric 1024 pref medium'
$local4 = 'local 10.0.2.15 dev eth0 table local proto kernel scope host src 10.0.2.15'
$local6 = 'local ::1 dev lo table local proto kernel metric 0 pref medium'
$policy = @('11000: from all iif lo oif dummy0 uidrange 0-0 lookup 1002',
    '17000: from all iif lo oif dummy0 lookup 1002','32000: from all unreachable')
$unreachable = 'RTNETLINK answers: Network is unreachable'

function Result([int]$Code, [string[]]$Lines) { @{ exit_code = $Code; lines = $Lines } }

function Reset-Fixture {
    $script:commands = @{
        'shell ip -4 route show table all' = Result 0 @(($dummy4 + ' '), $local4,
            'local 127.0.0.0/8 dev lo table local proto kernel scope host src 127.0.0.1',
            'local 127.0.0.1 dev lo table local proto kernel scope host src 127.0.0.1',
            'broadcast 127.255.255.255 dev lo table local proto kernel scope link src 127.0.0.1')
        'shell ip -6 route show table all' = Result 0 @($dummy6, $local6,
            'fe80::/64 dev dummy0 table 1002 proto kernel metric 256 pref medium',
            'local fe80::1cb5:bff:feba:39d9 dev dummy0 table local proto kernel metric 0 pref medium',
            'multicast ff00::/8 dev dummy0 table local proto kernel metric 256 pref medium')
        'shell ip -4 rule show' = Result 0 $policy
        'shell ip -6 rule show' = Result 0 $policy
        'shell readlink -f /sys/class/net/dummy0' = Result 0 @('/sys/devices/virtual/net/dummy0')
        'shell settings get global airplane_mode_on' = Result 0 @('1')
        'shell settings get global wifi_on' = Result 0 @('0')
        'shell settings get global mobile_data' = Result 0 @('0')
        'shell dumpsys -t 5 connectivity' = Result 0 @('Active default network: none','','Current Networks:','','Status for known UIDs:')
        'shell ip -4 route get 192.0.2.1' = Result 2 @($unreachable)
        'shell ip -6 route get 2001:db8::1' = Result 2 @($unreachable)
    }
    $script:guestCalls = 0
    $script:hostCodes = [System.Collections.Generic.Queue[int]]::new()
    $script:hostCodes.Enqueue(0)
    $script:hostCodes.Enqueue(0)
    $script:listener = 0
}

function Read-Stage1Guest([string]$Adb, [string]$Serial, [string[]]$Arguments) {
    $script:guestCalls++
    if ($Adb -cne 'generated' -or $Serial -cne 'emulator-5554') { throw 'Unexpected fixture invocation' }
    $key = $Arguments -join ' '
    if (-not $script:commands.ContainsKey($key)) { throw "Unknown fixture: $key" }
    $script:commands[$key]
}
function Get-Stage1WindowsOfflineExitCode { $script:hostCodes.Dequeue() }
function Get-NetTCPConnection { [pscustomobject]@{ LocalPort = $script:listener } }

function Equal($Actual, $Expected) {
    if ($Actual -cne $Expected) { throw "Expected [$Expected], got [$Actual]" }
}
function Case([string]$Name, [scriptblock]$Verify) {
    Reset-Fixture
    & $Verify
    $script:passed++
    "PASS $Name"
}
function Observe { Get-Stage1GuestOfflineObservation 'generated' 'emulator-5554' }
function Gate-Failure([string]$Expected, $Record) {
    try { Assert-Stage1Offline 'generated' 'emulator-5554' $Record }
    catch { Equal $_.Exception.Message $Expected; return }
    throw 'Expected gate refusal'
}

$script:passed = 0
Case 'exact IPv4 gatewayless dummy route' { Equal (Get-Stage1RouteClassification ipv4 (Result 0 @($dummy4))).classification ACCEPT }
Case 'exact IPv6 gatewayless dummy route' { Equal (Get-Stage1RouteClassification ipv6 (Result 0 @($dummy6))).classification ACCEPT }
Case 'both dummy routes with observed non-forwarding local entries' { Equal (Observe).classification ACCEPT }
Case 'deny gateway on dummy0 and retain classified evidence' {
    $route = 'default via 10.0.2.1 dev dummy0 table 1002 proto static'
    $script:commands['shell ip -4 route show table all'] = Result 0 @($route)
    $record = @{ guest_offline_checks = @() }
    Gate-Failure 'GUEST_ROUTE_GATEWAY_PRESENT (ipv4)' $record
    $evidence = ($record.guest_offline_checks | ConvertTo-Json -Depth 12 | ConvertFrom-Json)
    Equal $evidence.classification REFUSE
    Equal $evidence.ipv4.raw_lines[0] $route
    Equal $evidence.ipv6.raw_lines[0] $dummy6
    Equal $evidence.ipv4.routes[0].interfaces[0] dummy0
    Equal $evidence.ipv4.routes[0].tables[0] '1002'
    Equal $evidence.ipv4.routes[0].gateways[0] '10.0.2.1'
}
foreach ($sample in @(
    @{ name = 'unexpected table'; route = 'default dev dummy0 table 9999 proto static scope link'; reason = 'GUEST_ROUTE_UNEXPECTED_TABLE' },
    @{ name = 'alternate default'; route = 'default dev eth0 table 1003 proto static'; reason = 'GUEST_ROUTE_UNEXPECTED_TABLE' },
    @{ name = 'split default'; route = '128.0.0.0/1 dev dummy0 table 1002'; reason = 'GUEST_ROUTE_SPLIT_DEFAULT' },
    @{ name = 'Ethernet route'; route = '10.0.2.0/24 dev eth0 table 1002 scope link'; reason = 'GUEST_ROUTE_UNEXPECTED_INTERFACE_OR_CONFIGURATION' },
    @{ name = 'Wi-Fi route'; route = '192.168.0.0/24 dev wlan0 table 1002'; reason = 'GUEST_ROUTE_UNEXPECTED_INTERFACE_OR_CONFIGURATION' },
    @{ name = 'cellular route'; route = '100.64.0.0/10 dev rmnet0 table 1002'; reason = 'GUEST_ROUTE_UNEXPECTED_INTERFACE_OR_CONFIGURATION' },
    @{ name = 'VPN route'; route = '192.0.2.0/24 dev tun0 table 1002'; reason = 'GUEST_ROUTE_UNEXPECTED_INTERFACE_OR_CONFIGURATION' },
    @{ name = 'unknown interface'; route = 'default dev mystery0 table 1002 proto static scope link'; reason = 'GUEST_ROUTE_UNEXPECTED_INTERFACE_OR_CONFIGURATION' },
    @{ name = 'malformed route output'; route = 'default dummy0 table 1002 proto static scope link'; reason = 'GUEST_ROUTE_DIAGNOSTIC_MALFORMED' }
)) {
    Case $sample.name {
        $script:commands['shell ip -4 route show table all'] = Result 0 @($sample.route)
        Equal (Observe).refusal_reason "$($sample.reason) (ipv4)"
    }
}
Case 'IPv6 split default' {
    $script:commands['shell ip -6 route show table all'] = Result 0 @('8000::/1 dev dummy0 table 1002')
    Equal (Observe).refusal_reason 'GUEST_ROUTE_SPLIT_DEFAULT (ipv6)'
}
Case 'dummy table selected by unexpected policy rule' {
    $script:commands['shell ip -4 rule show'] = Result 0 ($policy + '18000: from all lookup 1002')
    Equal (Observe).refusal_reason 'GUEST_DUMMY_POLICY_UNVERIFIED (-4)'
}
Case 'dummy interface name alone cannot establish identity' {
    $script:commands['shell readlink -f /sys/class/net/dummy0'] = Result 0 @('/sys/devices/pci0000:00/virtio7/net/dummy0')
    Equal (Observe).refusal_reason GUEST_DUMMY_INTERFACE_UNVERIFIED
}
Case 'missing diagnostic' {
    $script:commands['shell ip -4 route show table all'] = Result 0 @()
    Equal (Observe).refusal_reason 'GUEST_ROUTE_DIAGNOSTIC_MISSING (ipv4)'
}
Case 'permission denied and both route outputs retained' {
    $script:commands['shell ip -4 route show table all'] = Result 2 @('RTNETLINK answers: Permission denied')
    $result = Observe
    Equal $result.refusal_reason 'GUEST_ROUTE_DIAGNOSTIC_PERMISSION_DENIED (ipv4)'
    Equal $result.ipv4.raw_lines[0] 'RTNETLINK answers: Permission denied'
    Equal $result.ipv6.raw_lines[0] $dummy6
    Equal $script:guestCalls 2
}
Case 'missing ADB exit code' {
    $script:commands['shell ip -6 route show table all'] = @{ exit_code = $null; lines = @('ADB unavailable') }
    Equal (Observe).refusal_reason 'GUEST_ROUTE_COMMAND_FAILED (ipv6)'
}
Case 'active default Android network' {
    $script:commands['shell dumpsys -t 5 connectivity'].lines[0] = 'Active default network: 101'
    Equal (Observe).refusal_reason GUEST_ACTIVE_ANDROID_NETWORK_PRESENT
}
Case 'active Android network agent without a default' {
    $script:commands['shell dumpsys -t 5 connectivity'] = Result 0 @('Active default network: none','Current Networks:','  NetworkAgentInfo{network{101}}','Network Requests:')
    Equal (Observe).refusal_reason GUEST_ACTIVE_ANDROID_NETWORK_PRESENT
}
foreach ($radio in @('wifi_on','mobile_data','airplane_mode_on')) {
    Case "$radio unexpected state" {
        $value = if ($radio -ceq 'airplane_mode_on') { '0' } else { '1' }
        $script:commands["shell settings get global $radio"] = Result 0 @($value)
        Equal (Observe).refusal_reason "GUEST_RADIOS_NOT_OFFLINE ($radio)"
    }
}
Case 'IPv4 lookup must be unreachable' {
    $script:commands['shell ip -4 route get 192.0.2.1'] = Result 0 @('192.0.2.1 dev eth0')
    Equal (Observe).refusal_reason 'GUEST_EXTERNAL_ROUTE_UNREACHABILITY_UNVERIFIED (-4)'
}
Case 'failed IPv6 lookup is not proof of unreachability' {
    $script:commands['shell ip -6 route get 2001:db8::1'] = Result 2 @('RTNETLINK answers: Permission denied')
    Equal (Observe).refusal_reason 'GUEST_EXTERNAL_ROUTE_UNREACHABILITY_UNVERIFIED (-6)'
}
Case 'host connectivity blocks before guest checks' {
    $script:hostCodes.Clear(); $script:hostCodes.Enqueue(2)
    Gate-Failure STAGE_1_HOST_OFFLINE_REFUSED @{ guest_offline_checks = @() }
    Equal $script:guestCalls 0
}
Case 'listener blocks before guest checks' {
    $script:listener = 8765
    Gate-Failure STAGE_1_LISTENER_PRESENT @{ guest_offline_checks = @() }
    Equal $script:guestCalls 0
}
Case 'guest success cannot override a later host failure' {
    $script:hostCodes.Clear(); $script:hostCodes.Enqueue(0); $script:hostCodes.Enqueue(2)
    $record = @{ guest_offline_checks = @() }
    Gate-Failure STAGE_1_HOST_OFFLINE_REFUSED $record
    Equal $record.guest_offline_checks[0].classification ACCEPT
}
Case 'host and guest pass together' {
    $record = @{ guest_offline_checks = @() }
    Assert-Stage1Offline 'generated' 'emulator-5554' $record
    Equal $record.guest_offline_checks[0].classification ACCEPT
    Equal $script:hostCodes.Count 0
}
"$script:passed generated-only checks passed."

$regressions = $script:passed
$stageDirectory = (Get-Item (Join-Path $PSScriptRoot '../data/working/m4_listener/stage1')).FullName
$runnerPath = Join-Path $stageDirectory 'Invoke-AuthorizedStage1.ps1'
$checkerPath = Join-Path $stageDirectory 'Stage1-OfflineChecks.ps1'
$diagnosticPath = Join-Path $stageDirectory 'Test-Stage1GuestOffline.ps1'
$operatorFile = Join-Path (Split-Path $stageDirectory) 'OPERATOR.md'
$parseErrors = $null
# Import only definitions so the production entry point cannot select live inputs.
foreach ($file in @($runnerPath, $diagnosticPath)) {
    $syntax = [Management.Automation.Language.Parser]::ParseFile($file, [ref]$null, [ref]$parseErrors)
    Equal $parseErrors.Count 0
    foreach ($definition in $syntax.EndBlock.Statements) {
        if ($definition -is [Management.Automation.Language.FunctionDefinitionAst]) {
            . ([scriptblock]::Create($definition.Extent.Text))
        }
    }
}
$realProfile = (Get-Command Get-Stage1Profile).ScriptBlock
$realInitializeDirectory = (Get-Command New-Stage1ExclusiveDirectory).ScriptBlock
$realConsume = (Get-Command New-Stage1Attempt).ScriptBlock
$realWriteJson = (Get-Command Write-Stage1DurableJson).ScriptBlock
$timer = [Diagnostics.Stopwatch]::StartNew()
$script:securityPassed = $script:securityFailures = $script:securityCases = 0
$root = [IO.Directory]::CreateTempSubdirectory('pantryproof-stage1-fixture-').FullName
$utf8 = [Text.UTF8Encoding]::new($false)
$app = 'com.pantryproof.prototype.t09live'

function Refused([string]$Reason, [scriptblock]$Action) {
    try { $null = & $Action }
    catch {
        if (-not $_.Exception.Message.StartsWith($Reason, [StringComparison]::Ordinal)) { throw }
        return
    }
    throw "Expected refusal $Reason"
}
function Save-Fixture([string]$Path, [string]$Text) {
    [IO.File]::WriteAllText($Path, $Text, $utf8)
    Get-Stage1FilePin $Path
}
function Get-Stage1Profile { $script:securityProfile }
function Get-Stage1Runtime($Profile) { $script:runtime }
function Get-Stage1AdbServer($Profile, $Listeners) { @{ OwningProcess = 18 } }
function Assert-Stage1Custody([string]$Path, [switch]$Root, [switch]$Directory) {
    if (-not $Path.StartsWith($script:fixtureRoot + '\', [StringComparison]::OrdinalIgnoreCase) -and
        $Path -ine $script:fixtureRoot) { throw 'Custody access outside the generated fixture' }
    if ($script:initBoundary -ceq 'staged-custody' -and $Directory -and $Path -clike '*.initialize.*') {
        throw 'FIXTURE_STAGED_CUSTODY_FAILURE'
    }
    if ($Path -ceq $script:attempt -and $script:initBoundary -cin @('consumed-custody','fallback-unavailable')) {
        throw 'FIXTURE_CONSUMED_CUSTODY_FAILURE'
    }
    if ($script:initBoundary -ceq 'execution-custody' -and $Path -ceq (Join-Path $script:attempt 'execution.json')) {
        throw 'FIXTURE_EXECUTION_CUSTODY_FAILURE'
    }
    $null = Get-Stage1PathItem $Path -Directory:$Directory
}
function New-Stage1ExclusiveDirectory([string]$Path) {
    if ($script:initBoundary -ceq 'stage-directory') { throw 'FIXTURE_STAGE_DIRECTORY_FAILURE' }
    & $realInitializeDirectory $Path
}
function New-Stage1Attempt([string]$Path, [string]$StagedPath) {
    if ($script:initBoundary -ceq 'atomic-move') { throw 'FIXTURE_ATOMIC_MOVE_FAILURE' }
    & $realConsume $Path $StagedPath
    if ($script:initBoundary -ceq 'relocated-pin') {
        [IO.File]::AppendAllText((Join-Path $Path 'initialization.json'), ' ')
    }
}
function Write-Stage1DurableJson([string]$Path, [System.Collections.IDictionary]$Document) {
    $leaf = Split-Path -Leaf $Path
    if (($script:initBoundary -ceq 'initial-write' -and $leaf -ceq 'initialization.json') -or
        ($script:initBoundary -ceq 'execution-write' -and $leaf -ceq 'execution.json') -or
        ($script:initBoundary -ceq 'fallback-unavailable' -and $leaf -clike '*.initialization-failure.json')) {
        throw 'FIXTURE_DURABLE_WRITE_FAILURE'
    }
    $pin = & $realWriteJson $Path $Document
    if ($script:expireAtBinding -and $leaf -ceq 'binding.pending.json') { $script:mockNow = Get-Stage1Utc $script:auth.validity.expires_at_utc }
    $pin
}
function Get-Stage1Now { $script:mockNow }
function Get-Stage1WindowsOfflineExitCode { 0 }
function Throw-FixtureTimeout([string]$Operation, [bool]$Confirmed) {
    $exception = [IO.IOException]::new('STAGE_1_ADB_TIMEOUT')
    $exception.Data['Stage1CommandFailure'] = [ordered]@{
        operation = $Operation; timeout_ms = 1000; timed_out = $true; termination_attempted = $true
        host_termination_confirmed = $Confirmed; job_empty_confirmed = $Confirmed
    }
    throw $exception
}
function Read-Stage1AdbDevices([string]$Adb) {
    $script:adbCalls++
    Result 0 (@('List of devices attached', "$($script:mockSerial) device product:fixture transport_id:7") + $script:extraDevices)
}
function Read-Stage1Guest([string]$Adb, [string]$Serial, [string[]]$Arguments, [string]$Transport = '',
    [string]$Operation = 'guest-read', [int]$TimeoutMs = 10000) {
    $script:adbCalls++
    Equal $Adb $script:securityProfile.adb.path
    Equal $Serial $script:securityProfile.serial
    $key = $Arguments -join ' '
    if ($key -ceq 'shell getprop ro.build.fingerprint') {
        $script:fingerprintReads++
        $value = if ($script:fingerprintReads -eq $script:failOnFingerprint) { 'wrong/fingerprint' } else { $script:guest.fingerprint }
        return (Result 0 @($value))
    }
    if ($key -ceq 'emu avd name') { return (Result 0 @($script:mockAvd, 'OK')) }
    if ($script:commands.ContainsKey($key)) { return $script:commands[$key] }
    Equal $Transport '7'
    if ($key -ceq 'shell pm list packages --user 0') {
        if ($script:guestScenario -ceq 'adb-timeout') { Throw-FixtureTimeout $Operation $true }
        return (Result 0 @())
    }
    if ($Arguments[0] -ceq 'install') {
        Equal $TimeoutMs 60000
        $script:operations.Add('install')
        return (Result 0 @('Success'))
    }
    if ($key -clike 'shell pm path --user 0 *') { return (Result 0 @("package:/data/app/$($Arguments[-1])/base.apk")) }
    if ($key -clike 'shell sha256sum *') {
        $apk = if ($key -clike '*/com.pantryproof.prototype.t09live.test/*') { $script:testApk } else { $script:appApk }
        return (Result 0 @("$($apk.sha256)  $($Arguments[-1])"))
    }
    if ($key -ceq "shell pm list instrumentation $app") {
        return (Result 0 @("instrumentation:$app.test/androidx.test.runner.AndroidJUnitRunner (target=$app)"))
    }
    if ($key -ceq "shell run-as $app mkdir -p cache") { return (Result 0 @()) }
    if ($key -clike "shell run-as $app sh -c 'test ! -e *") {
        if ($script:inputPresent) { throw 'Mock staging file unexpectedly present' }
        return (Result 0 @())
    }
    if ($key -clike "shell run-as $app rm -f *") {
        $script:operations.Add('cleanup')
        if ($script:guestScenario -ceq 'input-cleanup-failure') { Throw-FixtureTimeout $Operation $true }
        $script:inputPresent = $false
        return (Result 0 @())
    }
    if ($key -clike 'shell am force-stop --user 0 *') {
        Equal $TimeoutMs 8000
        $script:operations.Add("force-stop:$($Arguments[-1])")
        if ($script:guestScenario -ceq 'force-stop-timeout') { Throw-FixtureTimeout $Operation $false }
        return (Result 0 @())
    }
    if ($key -ceq 'shell dumpsys -t 5 activity processes') {
        $script:operations.Add('observe-activity')
        $lines = @('ACTIVITY MANAGER RUNNING PROCESSES (dumpsys activity processes)')
        if ($script:guestScenario -ceq 'guest-unconfirmed') { $lines += ' Active instrumentation:', '  Instrumentation #0: mock' }
        $lines += ' mForceBackgroundCheck=false'
        return (Result 0 $lines)
    }
    if ($key -ceq 'shell ps -A -w -o NAME,ARGS') {
        $script:operations.Add('observe-processes')
        $lines = @('NAME           ARGS','init           /system/bin/init')
        if ($script:guestScenario -ceq 'guest-unconfirmed') { $lines += ('{0}:worker {0}:worker' -f $app) }
        if ($script:guestScenario -ceq 'guest-runner-unconfirmed') {
            $lines += "app_process app_process /system/bin com.android.commands.am.Am instrument $app.test/androidx.test.runner.AndroidJUnitRunner"
        }
        return (Result 0 $lines)
    }
    if ($key -clike 'shell am instrument *') {
        $script:operations.Add('instrument')
        Equal ($Arguments[3..4] -join ' ') '--user 0'
        if ($TimeoutMs -le 0 -or $TimeoutMs -gt 120000) { throw 'Instrumentation was given an invalid deadline' }
        if ($script:guestScenario -cin @('instrumentation-timeout','guest-unconfirmed','guest-runner-unconfirmed','force-stop-timeout','host-unconfirmed','changed-transport')) {
            if ($script:guestScenario -ceq 'changed-transport') { $script:extraDevices = @('emulator-5554 offline transport_id:8') }
            Throw-FixtureTimeout $Operation ($script:guestScenario -cne 'host-unconfirmed')
        }
        if ($script:guestScenario -ceq 'instrumentation-expiry') { $script:mockNow = Get-Stage1Utc $script:auth.validity.expires_at_utc }
        if ($script:failInstrumentation) { return (Result 1 @('generated failure')) }
        return (Result 0 @('INSTRUMENTATION_STATUS: mode=T09_LIVE_FULL_FRAME_PNG',
            "INSTRUMENTATION_STATUS: source_sha256=$($script:original.sha256)",
            "INSTRUMENTATION_STATUS: png_sha256=$('a' * 64)", 'INSTRUMENTATION_STATUS: width=8',
            'INSTRUMENTATION_STATUS: height=8', "INSTRUMENTATION_STATUS: apk_sha256=$($script:appApk.sha256)",
            "INSTRUMENTATION_STATUS: device_fingerprint=$($script:guest.fingerprint)",
            'INSTRUMENTATION_STATUS_CODE: 2', 'INSTRUMENTATION_CODE: -1'))
    }
    throw "Unexpected generated-only ADB operation [$key]"
}
function Write-Stage1GuestInput([string]$Adb, [string]$Transport, [string]$Command, [byte[]]$Bytes) {
    Equal $Transport '7'
    Equal ($utf8.GetString($Bytes)) 'generated receipt placeholder'
    $script:inputPresent = $true
    $script:operations.Add('stage')
}

function New-SecurityFixture {
    Reset-Fixture
    $script:fixtureRoot = [IO.Directory]::CreateDirectory((Join-Path $root "case-$script:securityCases")).FullName
    $script:securityProfile = & $realProfile
    $p = $script:securityProfile
    $p.sdk = [IO.Directory]::CreateDirectory((Join-Path $script:fixtureRoot 'Sdk')).FullName
    $p.avd_root = [IO.Directory]::CreateDirectory((Join-Path $script:fixtureRoot 'avd')).FullName
    $p.avd_dir = [IO.Directory]::CreateDirectory((Join-Path $p.avd_root "$($p.avd).avd")).FullName
    $p.image_dir = [IO.Directory]::CreateDirectory((Join-Path $p.sdk $p.image)).FullName
    $p.adb = Save-Fixture (Join-Path $script:fixtureRoot 'fixture-adb.txt') 'generated adb pin'
    $p.avd_ini = Save-Fixture (Join-Path $p.avd_root "$($p.avd).ini") (
        @("path=$($p.avd_dir)", "path.rel=avd\$($p.avd).avd", 'target=android-36.1') -join [Environment]::NewLine)
    $p.config_ini = Save-Fixture (Join-Path $p.avd_dir 'config.ini') (@(
        "image.sysdir.1=$($p.image)\", "AvdId=$($p.avd)", 'target=android-36.1',
        'abi.type=x86_64', 'hw.cpu.arch=x86_64', 'tag.id=google_apis_playstore', 'PlayStore.enabled=true') -join [Environment]::NewLine)
    $p.package_xml = Save-Fixture (Join-Path $p.image_dir 'package.xml') (
        '<repo><localPackage path="' + $p.package + '"><type-details><api-level>36.1</api-level>' +
        '<extension-level>20</extension-level><abi>x86_64</abi><tag><id>google_apis_playstore</id></tag>' +
        '</type-details><revision><major>4</major></revision></localPackage></repo>')
    $p.source_properties = Save-Fixture (Join-Path $p.image_dir 'source.properties') (@(
        'Pkg.Revision=4', 'AndroidVersion.ApiLevel=36.1', 'AndroidVersion.ExtensionLevel=20',
        'SystemImage.TagId=google_apis_playstore', 'SystemImage.Abi=x86_64') -join [Environment]::NewLine)
    $script:runtime = [ordered]@{ console_port = $p.port; console_owner_pid = 42; worker_pid = 42 }
    $script:guest = [ordered]@{ fingerprint = $p.fingerprint; release = '16'; api = '36'; full_api = '36.1'
        extension_level = '20'; abi = $p.abi; boot_completed = '1' }
    $script:mockAvd = $p.avd
    $script:mockSerial = $p.serial
    $script:extraDevices = @()
    foreach ($item in @{ 'ro.build.version.release' = '16'; 'ro.build.version.sdk' = '36'
        'ro.build.version.sdk_full' = '36.1'; 'build.version.extensions.b' = '20'
        'ro.product.cpu.abi' = 'x86_64'; 'sys.boot_completed' = '1' }.GetEnumerator()) {
        $script:commands["shell getprop $($item.Key)"] = Result 0 @($item.Value)
    }
    $script:adbCalls = $script:fingerprintReads = $script:failOnFingerprint = 0
    $script:failInstrumentation = $script:inputPresent = $false
    $script:initBoundary = $script:guestScenario = ''
    $script:expireAtBinding = $false
    $script:operations = [Collections.Generic.List[string]]::new()
    $script:created = [DateTimeOffset]::UtcNow.AddMinutes(-2)
    $script:mockNow = $script:created.AddMinutes(2)
    $script:runtime.launcher_created_utc_ticks = $script:created.AddMinutes(-3).UtcTicks
    $script:runtime.worker_created_utc_ticks = $script:created.AddMinutes(-2).UtcTicks
    $script:selection = [ordered]@{
        schema = 'pantryproof-m4-stage1-avd-selection-evidence-v1'; classification = 'ACCEPT'; refusal_reason = $null
        host = $p.host; host_offline_and_listener_absent = $true
        started_at_utc = $script:created.AddMinutes(-1).ToString('o'); finished_at_utc = $script:created.AddSeconds(-1).ToString('o')
        checker_sha256 = Get-Stage1Sha256 $checkerPath; diagnostic_sha256 = Get-Stage1Sha256 $diagnosticPath
        guest_offline_checks = @(@{ classification = 'ACCEPT'; sampled_at_utc = $script:created.AddSeconds(-30).ToString('o') })
        system_image = Get-Stage1SystemImage $p
        device = [ordered]@{ avd = $p.avd; adb_serial = $p.serial; console_port = $p.port
            transport_id = '7'; guest = $script:guest; runtime = $script:runtime }
    }
    $script:evidencePath = Join-Path $script:fixtureRoot ('m4-stage1-offline-diagnostic-' + ('f' * 32) + '.json')
    $evidencePin = Save-Fixture $script:evidencePath ($script:selection | ConvertTo-Json -Depth 16)
    $script:appApk = Save-Fixture (Join-Path $script:fixtureRoot 'app.fixture') 'generated app pin'
    $script:testApk = Save-Fixture (Join-Path $script:fixtureRoot 'test.fixture') 'generated test pin'
    $script:appApk.package_id = $app
    $script:testApk.package_id = "$app.test"
    $script:testApk.target_package = $app
    $script:original = Save-Fixture (Join-Path $script:fixtureRoot 'receipt.fixture') 'generated receipt placeholder'
    $script:id = 'm4-stage1-' + ('a' * 32)
    $script:attempt = Join-Path $script:fixtureRoot $script:id
    $reviewDirectory = [IO.Directory]::CreateDirectory((Join-Path $script:fixtureRoot "review\$script:id")).FullName
    $script:draft = Join-Path $reviewDirectory "$script:id.authorization.json"
    $script:final = Join-Path $script:fixtureRoot "$script:id.authorization.json"
    $script:auth = [ordered]@{
        schema = 'pantryproof-m4-stage1-digest-authorization-v1'; authorization_id = 'M4-STAGE1-' + ('a' * 32)
        scope = 'RECEIPT_A_STAGE_1_OFFLINE_ANDROID_UPLOAD_BINDING_ONLY'; required_owners = @('Leng Wei Heng','Tai Yong Xin')
        validity = @{ prepared_at_utc = $script:created.ToString('o'); expires_at_utc = $script:created.AddHours(1).ToString('o') }
        operator_instructions = Get-Stage1FilePin $operatorFile
        stage1_procedure = Get-Stage1FilePin $runnerPath
        guest_offline_checker = Get-Stage1FilePin $checkerPath
        android = @{ application_apk = $script:appApk; instrumentation_apk = $script:testApk
            instrumentation_runner = "$app.test/androidx.test.runner.AndroidJUnitRunner"; instrumentation_source = $script:testApk
            build_identity = @{ archived_build_pair_record = $script:appApk
                archived_output_metadata_pins = @($script:testApk); current_relevant_source_pins = @($script:testApk) } }
        device = @{ windows_host = $p.host; avd_id = $p.avd; adb_serial = $p.serial; emulator_console_port = $p.port
            abi = $p.abi; android_system_image = $p.image; device_fingerprint = $p.fingerprint
            adb_executable = $p.adb; avd_identity_observation = @{ avd_ini = $p.avd_ini; config_ini = $p.config_ini }
            retained_avd_selection_evidence = $evidencePin }
        receipt = @{ original_path = $script:original.path; original_sha256 = $script:original.sha256 }
        execution = @{ private_evidence_directory = $script:attempt; maximum_attempts = 1; consume_before_device_modification = $true
            staging_package_id = $app; private_staging_relative_path = 'cache/m4-receipt-a-input'; temporary_input_mode = '0600'
            control_policy = @{ host_observation = 'WINDOWS_LINK_AND_ROUTE_V0'; physical_host_offline_required = $true
                guest_offline_required = $true; listener_permitted = $false } }
    }
    $script:draftPin = Save-Fixture $script:draft ($script:auth | ConvertTo-Json -Depth 16)
}
function Complete-Fixture {
    [IO.File]::Copy($script:draft, $script:final)
    foreach ($owner in @('Leng Wei Heng', 'Tai Yong Xin')) {
        $name = $owner.Split(' ')[0].ToLowerInvariant()
        $decision = @{ owner = $owner; decision = 'APPROVED'; authorization_id = $script:auth.authorization_id
            authorization_sha256 = $script:draftPin.sha256; decided_at_utc = $script:created.AddSeconds(10).ToString('yyyy-MM-ddTHH:mm:ssZ')
            evidence_reference = 'GENERATED TEST FIXTURE. NO OPERATIONAL APPROVAL.' }
        $null = Save-Fixture (Join-Path $script:fixtureRoot "$script:id.$name-decision.json") ($decision | ConvertTo-Json)
    }
}
function Run-Fixture([string]$Path, [switch]$Review, [switch]$ApprovalsOnly) {
    $inputs = @{ Path = $Path; Sha = $script:draftPin.sha256; PrivateRoot = $script:fixtureRoot
        OperatorPath = $operatorFile; ProcedurePath = $runnerPath; CheckerPath = $checkerPath
        Review = $Review; ApprovalsOnly = $ApprovalsOnly }
    Invoke-Stage1Procedure @inputs
}
function Check-Evidence {
    Read-Stage1SelectionEvidence $script:auth.device $script:securityProfile $script:fixtureRoot $script:created
}
function Consumed-Record {
    $path = Join-Path $script:attempt 'execution.json'
    Equal (Get-Content -Raw -LiteralPath (Join-Path $script:attempt 'execution.sha256')).Trim() (Get-Stage1Sha256 $path)
    Get-Content -Raw -LiteralPath $path | ConvertFrom-Json
}
function Security-Case([string]$Name, [scriptblock]$Verify) {
    $script:securityCases++
    try {
        New-SecurityFixture
        & $Verify
        $script:securityPassed++
        "PASS security $script:securityCases - $Name"
    } catch {
        $script:securityFailures++
        "FAIL security $script:securityCases - $Name :: $($_.Exception.Message) :: $($_.ScriptStackTrace)"
    }
}
function Alter-Fixture($Pin, [string]$Before, [string]$After) {
    Save-Fixture $Pin.path ((Get-Content -Raw -LiteralPath $Pin.path).Replace($Before, $After))
}

function Emitted-Diagnostic {
    $report = [ordered]@{ classification = 'ACCEPT'; refusal_reason = $null; sample = "fixture-$([char]0x00E9)" }
    Complete-Stage1Diagnostic $report $script:fixtureRoot -Retain | ConvertFrom-Json
}

function Assert-NoBinding {
    Equal (Test-Path -LiteralPath (Join-Path $script:attempt 'binding.json')) $false
    Equal (Test-Path -LiteralPath (Join-Path $script:attempt 'binding.pending.json')) $false
}

try {
    Security-Case 'correct fingerprint' {
        Equal (Get-Stage1LiveDevice $script:securityProfile $script:guest.fingerprint).guest.fingerprint $script:guest.fingerprint
    }
    Security-Case 'incorrect fingerprint' { Refused STAGE_1_FINGERPRINT_REFUSED { Assert-Stage1Fingerprint 'bad' $script:guest.fingerprint } }
    Security-Case 'case-only fingerprint difference' {
        Refused STAGE_1_FINGERPRINT_REFUSED { Assert-Stage1Fingerprint $script:guest.fingerprint.ToUpperInvariant() $script:guest.fingerprint }
    }
    Security-Case 'missing fingerprint' {
        Refused STAGE_1_FINGERPRINT_REFUSED { Assert-Stage1Fingerprint '' $script:guest.fingerprint }
        Refused STAGE_1_FINGERPRINT_REFUSED { Assert-Stage1Fingerprint $script:guest.fingerprint ' ' }
    }
    foreach ($scenario in @(
        @{ name = 'installation'; check = 2; expected = '' }, @{ name = 'staging'; check = 5; expected = 'install,install' },
        @{ name = 'instrumentation'; check = 6; expected = 'install,install,stage,cleanup' }
    )) {
        Security-Case "wrong fingerprint before $($scenario.name)" {
            Complete-Fixture
            $script:failOnFingerprint = $scenario.check
            Refused FAILED_AFTER_CONSUMPTION { Run-Fixture $script:final }
            Equal ($script:operations -join ',') $scenario.expected
            $result = Consumed-Record
            Equal $result.failure STAGE_1_FINGERPRINT_REFUSED
            if ($scenario.name -ceq 'instrumentation') { Equal $result.input_absent_after_cleanup $true }
        }
    }
    Security-Case 'wrong AVD identity' {
        $script:mockAvd = 'Other'
        Refused STAGE_1_AVD_ID_REFUSED { Get-Stage1LiveDevice $script:securityProfile $script:guest.fingerprint }
    }
    Security-Case 'wrong serial or ambiguous selection' {
        $script:mockSerial = 'emulator-5554'
        Refused STAGE_1_ADB_SELECTION_REFUSED { Get-Stage1SelectedTransport $script:securityProfile }
        $script:mockSerial = $script:securityProfile.serial
        $script:extraDevices = @('emulator-5554 offline transport_id:8')
        Refused STAGE_1_ADB_SELECTION_REFUSED { Get-Stage1SelectedTransport $script:securityProfile }
    }
    Security-Case 'wrong console ownership' {
        $ports = @([pscustomobject]@{ LocalAddress = '127.0.0.1'; OwningProcess = 41 })
        Refused STAGE_1_CONSOLE_OWNERSHIP_REFUSED { Assert-Stage1ConsoleOwner $ports 42 }
        $ports[0].OwningProcess = 42
        Assert-Stage1ConsoleOwner $ports 42
    }
    Security-Case 'wrong SDK package' {
        $p = $script:securityProfile
        $p.package_xml = Alter-Fixture $p.package_xml $p.package 'system-images;wrong'
        Refused STAGE_1_SDK_PACKAGE_REFUSED { Get-Stage1SystemImage $p }
    }
    Security-Case 'wrong SDK revision' {
        $p = $script:securityProfile
        $p.package_xml = Alter-Fixture $p.package_xml '<major>4' '<major>5'
        Refused 'STAGE_1_SDK_METADATA_REFUSED (Pkg.Revision)' { Get-Stage1SystemImage $p }
    }
    Security-Case 'wrong host or guest extension level' {
        $script:commands['shell getprop build.version.extensions.b'] = Result 0 @('19')
        Refused STAGE_1_GUEST_PROPERTIES_REFUSED { Get-Stage1LiveDevice $script:securityProfile $script:guest.fingerprint }
        $p = $script:securityProfile
        $p.source_properties = Alter-Fixture $p.source_properties 'Level=20' 'Level=19'
        Refused 'STAGE_1_SDK_METADATA_REFUSED (AndroidVersion.ExtensionLevel)' { Get-Stage1SystemImage $p }
    }
    foreach ($sample in @(
        @{ name = 'modified AVD identity hash'; key = 'avd_ini'; old = '36.1'; new = '36.2' },
        @{ name = 'modified AVD configuration hash'; key = 'config_ini'; old = '36.1'; new = '36.2' },
        @{ name = 'modified package metadata'; key = 'package_xml'; old = '<major>4'; new = '<major>5' }
    )) {
        Security-Case $sample.name {
            $null = Alter-Fixture $script:securityProfile[$sample.key] $sample.old $sample.new
            Refused STAGE_1_EVIDENCE_HASH_REFUSED { Check-Evidence }
        }
    }
    Security-Case 'modified diagnostic evidence' {
        $text = Get-Content -Raw -LiteralPath $script:evidencePath
        $null = Save-Fixture $script:evidencePath ($text.Replace('"ACCEPT"', '"REFUSE"'))
        Refused STAGE_1_EVIDENCE_HASH_REFUSED { Check-Evidence }
        $null = Save-Fixture $script:evidencePath ($text + ' ')
        Refused STAGE_1_EVIDENCE_LENGTH_REFUSED { Check-Evidence }
    }
    Security-Case 'contradictory guest properties or stale runtime' {
        $script:commands['shell getprop ro.build.version.sdk_full'] = Result 0 @('36.0')
        Refused STAGE_1_GUEST_PROPERTIES_REFUSED { Get-Stage1LiveDevice $script:securityProfile $script:guest.fingerprint }
        $script:runtime = [ordered]@{ console_port = 5556; console_owner_pid = 71; worker_pid = 71 }
        Refused STAGE_1_RUNTIME_EVIDENCE_REFUSED { Check-Evidence }
    }
    Security-Case 'review-only validation creates no execution marker or ADB activity' {
        Equal (Run-Fixture $script:draft -Review) "STAGE_1_REVIEW_DRAFT_VALID $($script:draftPin.sha256)"
        Equal (Test-Path -LiteralPath $script:attempt) $false
        Equal $script:adbCalls 0
    }
    Security-Case 'live execution rejects review-only paths' {
        Refused STAGE_1_AUTHORIZATION_LOCATION_REFUSED { Run-Fixture $script:draft }
        Equal (Test-Path -LiteralPath $script:attempt) $false
        Equal $script:adbCalls 0
    }
    Security-Case 'existing consumed directory or conflicting file' {
        Complete-Fixture
        $null = [IO.Directory]::CreateDirectory($script:attempt)
        Refused STAGE_1_AUTHORIZATION_ALREADY_CONSUMED { Run-Fixture $script:final }
        Refused STAGE_1_AUTHORIZATION_ALREADY_CONSUMED { New-Stage1ExclusiveDirectory $script:attempt }
        [IO.Directory]::Delete($script:attempt)
        $null = Save-Fixture $script:attempt 'conflict'
        Refused STAGE_1_AUTHORIZATION_ALREADY_CONSUMED { New-Stage1Attempt $script:attempt }
        Equal $script:adbCalls 0
    }
    Security-Case 'invalid custody ACL' {
        $approved = @('S-1-5-21-1-2-3-1001', 'S-1-5-32-544', 'S-1-5-18')
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $dacl = "(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;$($approved[0]))"
        $acl.SetSecurityDescriptorSddlForm("O:$($approved[0])D:P$dacl")
        Assert-Stage1Acl $acl $approved $approved[0] -Root -Directory
        $acl.SetSecurityDescriptorSddlForm("O:$($approved[0])D:P$dacl(A;OICI;FR;;;WD)")
        Refused STAGE_1_CUSTODY_ACL_REFUSED { Assert-Stage1Acl $acl $approved $approved[0] -Root -Directory }
        $acl.SetSecurityDescriptorSddlForm("O:$($approved[0])D:$dacl")
        Refused STAGE_1_CUSTODY_ACL_REFUSED { Assert-Stage1Acl $acl $approved $approved[0] -Root -Directory }
    }
    Security-Case 'complete valid authorization fixture' {
        Complete-Fixture
        Equal (Get-Stage1Sha256 $script:final) $script:draftPin.sha256
        Equal (Run-Fixture $script:final -ApprovalsOnly) STAGE_1_APPROVALS_VALID
        Equal $script:adbCalls 0
        Equal (Test-Path -LiteralPath $script:attempt) $false
        try { $outcome = Run-Fixture $script:final }
        catch {
            if (Test-Path -LiteralPath (Join-Path $script:attempt 'execution.sha256')) {
                throw "Generated execution refused ($((Consumed-Record).failure))"
            }
            throw
        }
        Equal $outcome "STAGE_1_BINDING_VALIDATED $(Join-Path $script:attempt 'execution.json')"
        Equal ($script:operations -join ',') 'install,install,stage,instrument,cleanup'
        Equal (Consumed-Record).input_absent_after_cleanup $true
        Equal (Test-Path -LiteralPath (Join-Path $script:attempt 'binding.json')) $true
    }
    Security-Case 'failure after consumption preserves cleanup evidence' {
        Complete-Fixture
        $script:failInstrumentation = $true
        Refused FAILED_AFTER_CONSUMPTION { Run-Fixture $script:final }
        Equal ($script:operations -join ',') 'install,install,stage,instrument,cleanup'
        $result = Consumed-Record
        Equal $result.outcome FAILED_AFTER_CONSUMPTION
        Equal $result.failure ANDROID_BINDING_FAILED
        Equal $result.input_absent_after_cleanup $true
        Equal (Test-Path -LiteralPath (Join-Path $script:attempt 'binding.json')) $false
        Refused STAGE_1_AUTHORIZATION_ALREADY_CONSUMED { Run-Fixture $script:final }
    }
    Security-Case 'ADB adapter reports a bounded timeout and retains only termination metadata' {
        function Invoke-Stage1BoundedCommand($Executable, $Arguments, $TimeoutMs, $InputBytes) {
            Equal $Executable 'generated-adb'
            Equal ($Arguments -join ' ') '-H 127.0.0.1 -P 5037 devices -l'
            Equal $TimeoutMs 10000
            @{ TimedOut = $true; HostTerminationConfirmed = $true; Pid = 42; WaitMs = 10000; TerminationMs = 5000
                DurationMs = 10300; ExitCode = 1; TerminationAttempted = $true; TerminationRequested = $true
                ProcessExited = $true; JobEmpty = $true; PipesClosed = $true; Stdout = 'unretained generated output' }
        }
        try { Invoke-Stage1Adb 'generated-adb' @('devices','-l') 'devices'; throw 'Expected timeout' }
        catch {
            Equal $_.Exception.Message 'STAGE_1_ADB_TIMEOUT'
            $failure = Get-Stage1CommandFailure $_
            Equal $failure.operation 'devices'
            Equal $failure.termination_requested $true
            Equal $failure.host_termination_confirmed $true
            Equal $failure.Contains('Stdout') $false
        }
    }
    Security-Case 'native timeout terminates a descendant after the original process has exited' {
        $exe = (Get-Process -Id $PID).Path
        $parentCode = @'
$childStart = [Diagnostics.ProcessStartInfo]::new((Get-Process -Id $PID).Path)
$childStart.UseShellExecute = $false
$childStart.CreateNoWindow = $true
foreach ($arg in @('-NoProfile','-NonInteractive','-Command','Start-Sleep -Seconds 30')) { $childStart.ArgumentList.Add($arg) }
$child = [Diagnostics.Process]::Start($childStart)
[Console]::WriteLine($child.Id)
'@
        $result = Invoke-Stage1BoundedCommand $exe @('-NoProfile','-NonInteractive','-Command',$parentCode) 4000
        Equal $result.TimedOut $true
        Equal $result.TerminationAttempted $true
        Equal $result.TerminationRequested $true
        Equal $result.HostTerminationConfirmed $true
        Equal $result.JobEmpty $true
        Equal $result.ExitCode 0
        $childPid = [int]$result.Stdout.Trim()
        if ($childPid -le 0 -or (Get-Process -Id $childPid -ErrorAction SilentlyContinue)) { throw 'Generated child still active or not identified' }
        if ($result.DurationMs -ge 10000) { throw 'The native wait exceeded the execution and termination budgets' }
    }
    Security-Case 'bounded native stdin preserves generated binary bytes and reads both pipes' {
        $exe = (Get-Process -Id $PID).Path
        $childCode = '$m = [IO.MemoryStream]::new(); [Console]::OpenStandardInput().CopyTo($m); [Console]::WriteLine([Convert]::ToHexString($m.ToArray())); [Console]::Error.WriteLine("fixture stderr")'
        $result = Invoke-Stage1BoundedCommand $exe @('-NoProfile','-NonInteractive','-Command',$childCode) 10000 ([byte[]](0, 13, 10, 128, 255))
        Equal $result.TimedOut $false
        Equal $result.ExitCode 0
        Equal $result.Stdout.Trim() '000D0A80FF'
        Equal $result.Stderr.Trim() 'fixture stderr'
    }
    Security-Case 'ordinary ADB timeout stops the attempt and retains host confirmation' {
        Complete-Fixture
        $script:guestScenario = 'adb-timeout'
        Refused FAILED_AFTER_CONSUMPTION { Run-Fixture $script:final }
        Equal $script:operations.Count 0
        $result = Consumed-Record
        Equal $result.failure 'STAGE_1_ADB_TIMEOUT'
        Equal $result.adb_command_failures[0].host_termination_confirmed $true
        Assert-NoBinding
    }
    Security-Case 'instrumentation timeout and confirmed guest termination allow only exact input cleanup' {
        Complete-Fixture
        $script:guestScenario = 'instrumentation-timeout'
        Refused FAILED_AFTER_CONSUMPTION { Run-Fixture $script:final }
        Equal ($script:operations -join ',') "install,install,stage,instrument,force-stop:$app.test,force-stop:$app,observe-processes,observe-activity,cleanup"
        $result = Consumed-Record
        Equal $result.adb_command_failures[0].operation 'instrumentation'
        Equal $result.adb_command_failures[0].host_termination_confirmed $true
        Equal $result.instrumentation_termination.confirmed $true
        Equal ($result.instrumentation_termination.force_stopped_packages -join ',') "$app.test,$app"
        Equal $result.input_absent_after_cleanup $true
        Assert-NoBinding
    }
    foreach ($scenario in @(
        @{ name = 'guest-unconfirmed'; failure = 'STAGE_1_GUEST_INSTRUMENTATION_TERMINATION_UNCONFIRMED'; extraFailures = 0 },
        @{ name = 'guest-runner-unconfirmed'; failure = 'STAGE_1_GUEST_INSTRUMENTATION_TERMINATION_UNCONFIRMED'; extraFailures = 0 },
        @{ name = 'force-stop-timeout'; failure = 'STAGE_1_ADB_TIMEOUT'; extraFailures = 1 },
        @{ name = 'host-unconfirmed'; failure = 'STAGE_1_HOST_COMMAND_TERMINATION_UNCONFIRMED'; extraFailures = 0 },
        @{ name = 'changed-transport'; failure = 'STAGE_1_ADB_SELECTION_REFUSED'; extraFailures = 0 }
    )) {
        Security-Case "termination remains unconfirmed for $($scenario.name)" {
            Complete-Fixture
            $script:guestScenario = $scenario.name
            Refused INSTRUMENTATION_TERMINATION_UNCONFIRMED { Run-Fixture $script:final }
            $result = Consumed-Record
            Equal $result.instrumentation_termination.confirmed $false
            Equal $result.instrumentation_termination.failure $scenario.failure
            Equal @($result.adb_command_failures).Count (1 + $scenario.extraFailures)
            Equal ($script:operations -contains 'cleanup') $false
            if ($scenario.name -ceq 'guest-runner-unconfirmed') {
                Equal $result.instrumentation_termination.package_processes_absent $true
                Equal $result.instrumentation_termination.activity_manager_idle $true
                Equal $result.instrumentation_termination.runner_command_absent $false
            }
            if ($scenario.name -cin @('host-unconfirmed','changed-transport')) {
                Equal ($script:operations -join ',') 'install,install,stage,instrument'
            }
            Assert-NoBinding
            Refused STAGE_1_AUTHORIZATION_ALREADY_CONSUMED { Run-Fixture $script:final }
        }
    }
    Security-Case 'input cleanup timeout stops verification and withholds a valid instrument result' {
        Complete-Fixture
        $script:guestScenario = 'input-cleanup-failure'
        Refused PRIVATE_INPUT_CLEANUP_UNCONFIRMED { Run-Fixture $script:final }
        $result = Consumed-Record
        Equal $result.cleanup_failure 'STAGE_1_ADB_TIMEOUT'
        Equal $result.adb_command_failures[0].operation 'receipt-cleanup'
        Equal $result.input_absent_after_cleanup $false
        Assert-NoBinding
    }
    foreach ($boundary in @(
        @{ name = 'stage-directory'; reason = 'FIXTURE_STAGE_DIRECTORY_FAILURE' },
        @{ name = 'staged-custody'; reason = 'FIXTURE_STAGED_CUSTODY_FAILURE' },
        @{ name = 'initial-write'; reason = 'FIXTURE_DURABLE_WRITE_FAILURE' },
        @{ name = 'atomic-move'; reason = 'FIXTURE_ATOMIC_MOVE_FAILURE' }
    )) {
        Security-Case "initialization stops before consumption on $($boundary.name)" {
            Complete-Fixture
            $script:initBoundary = $boundary.name
            Refused $boundary.reason { Run-Fixture $script:final }
            Equal $script:adbCalls 0
            Equal $script:operations.Count 0
            Equal (Test-Path -LiteralPath $script:attempt) $false
        }
    }
    foreach ($boundary in @('consumed-custody','relocated-pin','execution-write','execution-custody','fallback-unavailable')) {
        Security-Case "initialization failure at $boundary preserves consumption and permits no ADB" {
            Complete-Fixture
            $script:initBoundary = $boundary
            Refused EVIDENCE_INITIALIZATION_FAILED_AFTER_CONSUMPTION { Run-Fixture $script:final }
            Equal $script:adbCalls 0
            Equal $script:operations.Count 0
            $capsule = Get-Content -Raw -LiteralPath (Join-Path $script:attempt 'initialization.json') | ConvertFrom-Json
            Equal $capsule.authorization_sha256 $script:draftPin.sha256
            Equal $capsule.outcome 'INITIALIZATION_INCOMPLETE_IF_CONSUMED'
            $fallback = Join-Path $script:fixtureRoot "$script:id.initialization-failure.json"
            if ($boundary -ceq 'fallback-unavailable') {
                Equal (Test-Path -LiteralPath $fallback) $false
            } else {
                Equal (Get-Content -Raw -LiteralPath $fallback | ConvertFrom-Json).outcome 'EVIDENCE_INITIALIZATION_FAILED_AFTER_CONSUMPTION'
            }
            Assert-NoBinding
            Refused STAGE_1_AUTHORIZATION_ALREADY_CONSUMED { Run-Fixture $script:final }
        }
    }
    Security-Case 'expiration during instrumentation prevents binding and still cleans staged input' {
        Complete-Fixture
        $script:guestScenario = 'instrumentation-expiry'
        Refused FAILED_AFTER_CONSUMPTION { Run-Fixture $script:final }
        $result = Consumed-Record
        Equal $result.failure 'STAGE_1_AUTHORIZATION_TIME_REFUSED'
        Equal $result.instrument_exit 0
        Equal $result.input_absent_after_cleanup $true
        Assert-NoBinding
    }
    Security-Case 'expiration after pending binding flush prevents final publication' {
        Complete-Fixture
        $script:expireAtBinding = $true
        Refused FAILED_AFTER_CONSUMPTION { Run-Fixture $script:final }
        $result = Consumed-Record
        Equal $result.failure 'STAGE_1_AUTHORIZATION_TIME_REFUSED'
        Equal $result.runner_code -1
        Equal $result.input_absent_after_cleanup $true
        Assert-NoBinding
    }
    Security-Case 'diagnostic stdout emits the exact finalized private evidence path' {
        $emitted = Emitted-Diagnostic
        Equal $emitted.classification 'ACCEPT'
        $file = Get-Item -LiteralPath $emitted.retained_evidence.path
        Equal $file.FullName $emitted.retained_evidence.path
        Equal $file.DirectoryName $script:fixtureRoot
        Equal ($file.Name -cmatch '^m4-stage1-offline-diagnostic-[0-9a-f]{32}\.json$') $true
    }
    Security-Case 'diagnostic byte length matches the finalized file including UTF-8 and newline' {
        $pin = (Emitted-Diagnostic).retained_evidence
        Equal $pin.length ([IO.File]::ReadAllBytes($pin.path).Length)
        if ($pin.length -le [IO.File]::ReadAllText($pin.path).Length) { throw 'Generated non-ASCII data was lost' }
    }
    Security-Case 'diagnostic SHA-256 matches exactly the finalized file with no self-reference' {
        $pin = (Emitted-Diagnostic).retained_evidence
        $bytes = [IO.File]::ReadAllBytes($pin.path)
        Equal $pin.sha256 ([Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant())
        Equal (Get-Content -Raw -LiteralPath $pin.path | ConvertFrom-Json).retained_evidence $null
    }
} finally {
    $temp = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
    $resolved = Get-Item -LiteralPath $root -Force
    if ($resolved.Parent.FullName.TrimEnd('\') -ine $temp -or $resolved.Name -cnotlike 'pantryproof-stage1-fixture-*' -or
        ($resolved.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unsafe generated fixture cleanup path' }
    Remove-Item -LiteralPath $resolved.FullName -Recurse -Force
}
$timer.Stop()
"Collected $($regressions + $script:securityCases) | Passed $($regressions + $script:securityPassed) | Failed $script:securityFailures | Errors 0 | Security duration $($timer.Elapsed.TotalSeconds.ToString('0.000')) s"
if ($script:securityFailures -or $script:securityCases -ne 49) { throw 'Stage 1 security verification failed' }
