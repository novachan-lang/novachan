# Runs nova_ci.ps1's sub-gates (the stages between the perf gate and the final regression) in CI.
#
# Roadmap 0.6. nova_ci.ps1 is the full local gate, but CI only ran its reconverge (windows-build) and
# its final regression (windows-regression). The ~35 sub-gates in between (cross-module soundness,
# negative type tests, N>1 carriers, move, null absence, comptime, ...) ran only when someone ran the
# whole script by hand on Windows. This runner reads the gate list FROM nova_ci.ps1, so a gate added
# there is picked up here with no second list to keep in step.
#
# Rules, all checked:
#   - each gate runs as a child pwsh (a gate's own `exit` must not end this script), one at a time:
#     every gate calls Stop-StrayCompilers, which would kill a neighbour's compiler if they overlapped;
#   - each gate has a wall-clock limit and its whole process tree is killed when it runs over;
#   - a gate that exits 0 but prints a line starting with SKIP is a SKIP, not a pass. A SKIP fails the
#     run unless the gate is listed in _ci_subgates_skip.txt with its reason, because a gate that
#     cannot run is not a gate;
#   - the list must hold at least $MinGates entries and attempted must equal selected, so a parsing
#     change in nova_ci.ps1 cannot turn this into a run of nothing that reports green.
#
# Usage: pwsh -File _ci_subgates.ps1 [-Shard i -Shards n] [-List] [-Only regex] [-TimeoutMin 20]
param(
    [int]$Shard = 0,
    [int]$Shards = 1,
    [switch]$List,
    [string]$Only = "",
    [int]$TimeoutMin = 20,
    [int]$MinGates = 30
)
Set-Location $PSScriptRoot

# Covered elsewhere in CI, so not run again here: the fixpoint (windows-build), the full suite
# (windows-regression) and the POSIX type check (the Linux job compiles the runtime natively).
$covered = @('_bootstrap_reconverge_slow.ps1', '_run_final_regression.ps1')

$gates = New-Object System.Collections.Generic.List[string]
foreach ($line in Get-Content nova_ci.ps1) {
    if ($line -match '^\s*&\s+\.\\(_[A-Za-z0-9_]+\.ps1)(.*)$') {
        $name = $Matches[1]
        if ($covered -contains $name) { continue }
        $inv = ($name + $Matches[2]).Trim()
        if (-not $gates.Contains($inv)) { $gates.Add($inv) }
    }
}
if ($gates.Count -lt $MinGates) {
    Write-Host "::error::only $($gates.Count) gates found in nova_ci.ps1 (want at least $MinGates); the parser no longer matches it"
    exit 1
}

$allowSkip = @{}
if (Test-Path _ci_subgates_skip.txt) {
    foreach ($l in Get-Content _ci_subgates_skip.txt) {
        if ($l -match '^\s*(_[A-Za-z0-9_]+\.ps1)\s+(.+)$') { $allowSkip[$Matches[1]] = $Matches[2] }
    }
}

$selected = @()
for ($i = 0; $i -lt $gates.Count; $i++) {
    if (($i % $Shards) -ne $Shard) { continue }
    if ($Only -and ($gates[$i] -notmatch $Only)) { continue }
    $selected += $gates[$i]
}
if ($List) { $selected | ForEach-Object { Write-Host $_ }; exit 0 }
if ($selected.Count -eq 0) { Write-Host "::error::no gates selected (shard $Shard of $Shards, only '$Only')"; exit 1 }

$logDir = Join-Path $PSScriptRoot "_subgate_logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$pwshExe = (Get-Process -Id $PID).Path

$rows = @()
foreach ($inv in $selected) {
    $name = ($inv -split '\s+')[0]
    $extra = @(($inv -split '\s+') | Select-Object -Skip 1)
    $log = Join-Path $logDir ($name + ".log")
    $err = Join-Path $logDir ($name + ".err")
    $argList = @('-NoProfile', '-File', ".\$name") + $extra
    $t0 = Get-Date
    $p = Start-Process -FilePath $pwshExe -ArgumentList $argList -NoNewWindow -PassThru `
        -RedirectStandardOutput $log -RedirectStandardError $err
    $null = $p.Handle   # without a handle taken now, ExitCode reads empty once the process ends
    $status = ""
    if (-not $p.WaitForExit($TimeoutMin * 60 * 1000)) {
        & taskkill /T /F /PID $p.Id 2>&1 | Out-Null
        $status = "TIMEOUT"
    }
    $secs = [int]((Get-Date) - $t0).TotalSeconds
    $out = @(Get-Content $log -ErrorAction SilentlyContinue) + @(Get-Content $err -ErrorAction SilentlyContinue)
    if (-not $status) {
        $p.WaitForExit()
        if ($p.ExitCode -ne 0) { $status = "FAIL($($p.ExitCode))" }
        elseif (@($out | Where-Object { $_ -match '^\s*SKIP\b' }).Count -gt 0) {
            $status = if ($allowSkip.ContainsKey($name)) { "SKIP-OK" } else { "SKIP" }
        }
        else { $status = "PASS" }
    }
    Write-Host ("{0,-10} {1,5}s  {2}" -f $status, $secs, $inv)
    if ($status -notmatch '^(PASS|SKIP-OK)$') {
        Write-Host "---- last 25 lines of $name ----"
        $out | Select-Object -Last 25 | ForEach-Object { Write-Host "    $_" }
    } else {
        # The whole output of a passing gate too, folded, so a pass can be read back from the job log.
        Write-Host "::group::output of $name"
        $out | ForEach-Object { Write-Host "    $_" }
        Write-Host "::endgroup::"
    }
    $rows += [pscustomobject]@{ Gate = $inv; Status = $status; Secs = $secs }
}

$bad = @($rows | Where-Object { $_.Status -notmatch '^(PASS|SKIP-OK)$' })
Write-Host ""
Write-Host ("SUBGATES: attempted {0} of {1} selected (shard {2} of {3}); pass {4}, allowed skip {5}, bad {6}" -f `
    $rows.Count, $selected.Count, $Shard, $Shards,
    @($rows | Where-Object Status -eq 'PASS').Count, @($rows | Where-Object Status -eq 'SKIP-OK').Count, $bad.Count)
if ($rows.Count -ne $selected.Count) { Write-Host "::error::attempted $($rows.Count) of $($selected.Count)"; exit 1 }
if ($bad.Count -gt 0) {
    Write-Host "::error title=sub-gates::$((@($bad | ForEach-Object { "$($_.Status) $($_.Gate)" })) -join ' | ')"
    exit 1
}
exit 0
