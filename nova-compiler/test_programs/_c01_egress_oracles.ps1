# ─────────────────────────────────────────────────────────────────────────────
# C-01-EGRESS oracle runner.
#
# The change under test is RUNTIME-ONLY (nova_rt_unbox_elem), so the compiler is
# held fixed (gen3_test.exe, the current seed) and only ../compiler/nova_runtime.c
# varies. Compiles both C-01 oracles to .ll, links each against the working-tree
# runtime, RUNS them with mandatory kill-on-timeout, and asserts the exact
# documented output (attempted=145 expected=145 / checksum 16787058750000).
#
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File _c01_egress_oracles.ps1
# ─────────────────────────────────────────────────────────────────────────────
Set-Location $PSScriptRoot
. "$PSScriptRoot\_proc_util.ps1"
Assert-NoConcurrentNovaRun "the C-01 egress oracle run"
Stop-StrayCompilers

$env:NOVA_NO_CACHE = "1"
# Tags OFF on both sides. Since roadmap 1.8 both default on, so the compiler gets NOVA_EMIT_TAGS=0
# and the runtime -DNOVA_TAGS_ACTIVE=0 (a mixed pair misreads every int in a uniform slot).
$env:NOVA_EMIT_TAGS = "0"

$seed = (Resolve-Path ".\gen3_test.exe").Path
$rt   = (Resolve-Path "..\compiler\nova_runtime.c").Path
$fail = 0

foreach ($oracle in @("value_model_ptr_golden", "int_ptr_soundness_repro")) {
    $ll  = "egr_$oracle.ll"
    $exe = "egr_$oracle.exe"
    Remove-Item $ll, $exe -Force -ErrorAction SilentlyContinue

    $rc = Invoke-Timed -FilePath $seed -Arguments "$oracle.nova $ll" -TimeoutMs 120000
    if ($rc.TimedOut -or $rc.ExitCode -ne 0 -or !(Test-Path $ll)) {
        Write-Host "FAIL compile $oracle (timedout=$($rc.TimedOut) exit=$($rc.ExitCode))"
        Write-Host $rc.StdOut; Write-Host $rc.StdErr; $fail++; continue
    }

    $lk = Invoke-Timed -FilePath $ClangPath `
        -Arguments "-O2 -DNOVA_TAGS_ACTIVE=0 -o $exe $ll `"$rt`" -lws2_32 -ladvapi32 -D_CRT_SECURE_NO_WARNINGS -w" `
        -TimeoutMs 300000
    if ($lk.TimedOut -or $lk.ExitCode -ne 0 -or !(Test-Path $exe)) {
        Write-Host "FAIL link $oracle (timedout=$($lk.TimedOut) exit=$($lk.ExitCode))"
        Write-Host $lk.StdOut; Write-Host $lk.StdErr; $fail++; continue
    }

    $r = Invoke-Timed -FilePath (Resolve-Path ".\$exe").Path -Arguments "" -TimeoutMs 120000
    Write-Host "----- $oracle (timedout=$($r.TimedOut) exit=$($r.ExitCode)) -----"
    Write-Host $r.StdOut
    if ($r.StdErr) { Write-Host "[stderr] $($r.StdErr)" }

    if ($r.TimedOut -or $r.ExitCode -ne 0) { Write-Host "  >> FAIL ($oracle nonzero/timeout)"; $fail++; continue }

    if ($oracle -eq "value_model_ptr_golden") {
        if ($r.StdOut -notmatch "attempted=145 expected=145") { Write-Host "  >> FAIL: attempted/expected not 145/145"; $fail++ }
        elseif ($r.StdOut -notmatch "value_model_ptr_golden PASS") { Write-Host "  >> FAIL: no PASS line"; $fail++ }
        else { Write-Host "  >> OK: attempted=145 expected=145, 0 FAIL" }
    } else {
        if ($r.StdOut -notmatch "int_ptr_soundness_repro passed") { Write-Host "  >> FAIL: checksum assert did not pass"; $fail++ }
        else { Write-Host "  >> OK: checksum 16787058750000 asserted" }
    }
}

Write-Host ""
if ($fail -gt 0) { Write-Host "=== C-01-EGRESS ORACLES: $fail FAIL ==="; exit 1 }
Write-Host "=== C-01-EGRESS ORACLES: 2/2 GREEN ==="
exit 0
