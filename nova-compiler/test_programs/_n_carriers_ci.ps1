# N>1 multi-core scheduler regression gate (#12a). The audit flagged that the M:N scheduler -- fixed via
# no-migration task pinning (71a651d) -- has ZERO regression coverage (the 552-test suite runs N=1 only).
# This gate runs the concurrency flagships under NOVA_CARRIERS=4 AND 8 with kill-on-timeout, so a future
# change that re-introduces the migration deadlock / a lost-wakeup / a double-resume is caught, not shipped.
# Script-only (no compiler/runtime change). Exit 0 = all clean, 1 = any hang/abort/wrong-output.
# Usage: powershell -ExecutionPolicy Bypass -File ./_n_carriers_ci.ps1  [-Iters 3] [-TimeoutSec 20]
param([int]$Iters = 3, [int]$TimeoutSec = 20)
Set-Location $PSScriptRoot
. "$PSScriptRoot\_proc_util.ps1"   # sets NOVA_HOME (+ syncs std/ & forge/) so tests importing std/ modules resolve
$compiler = (Resolve-Path ".\gen3_test.exe").Path
$runtimeSrc = "$PSScriptRoot\..\compiler\nova_runtime.c"
$clang = "clang"
$lflags = "-lws2_32 -ladvapi32 -lkernel32 -D_CRT_SECURE_NO_WARNINGS -w"

# test -> the substring that proves a CORRECT, COMPLETE run (not just a clean exit)
$tests = @(
    @{ name = "green_scale_test"; ok = "GREEN SCALE PASS" },
    @{ name = "_mn_stress_test";  ok = "MN_STRESS_OK" },
    @{ name = "_mn_churn";        ok = "MN CHURN OK" },  # sequential slot-reuse + reclaim-bounds-the-pool proof (default reclaim ON at N>1)
    @{ name = "showcase_concurrency_test"; ok = "showcase_concurrency_test passed" },  # std/sync semaphore + channel-serialized counter: no lost updates + ceiling never exceeded under N>1
    @{ name = "steal_spread_test"; ok = "steal_spread_test: total=50176128"; needSteals = $true }  # 5.2: 64 tasks homed on one carrier; the others must steal them
)
# 5.2 work stealing (on by default on Windows x86-64 since NOVA_TLS covers it): every test also runs at
# NOVA_CARRIERS=4 with NOVA_STEAL=2 (steal without a backlog: as much migration as possible), and
# NOVA_CARRIER_STATS=1 prints the steal count on stderr. A test marked needSteals must show steals > 0
# in every NOVA_STEAL=2 run and in at least one default run, or stealing is not actually happening.
$runs = @(@{ ncar = 4; steal = "" }, @{ ncar = 8; steal = "" }, @{ ncar = 4; steal = "2" })
$env:NOVA_CARRIER_STATS = "1"

$fail = 0
foreach ($t in $tests) {
    $nova = "$($t.name).nova"
    if (-not (Test-Path $nova)) { Write-Host "  SKIP $($t.name) (no source)"; continue }
    $ll = "$($t.name).ll"; $exe = "$($t.name).ncc.exe"
    Remove-Item $ll, $exe -ErrorAction SilentlyContinue
    & $compiler $nova *> $null
    if (-not (Test-Path $ll)) { Write-Host "  FAIL $($t.name): did not compile"; $fail++; continue }
    & $clang -O2 -o $exe $ll $runtimeSrc $lflags.Split(' ') *> $null
    Remove-Item $ll -ErrorAction SilentlyContinue
    if (-not (Test-Path $exe)) { Write-Host "  FAIL $($t.name): did not link"; $fail++; continue }
    $defaultSteals = 0
    foreach ($r in $runs) {
        $ncar = $r.ncar
        $env:NOVA_CARRIERS = "$ncar"
        if ($r.steal) { $env:NOVA_STEAL = $r.steal } else { Remove-Item Env:NOVA_STEAL -ErrorAction SilentlyContinue }
        $label = "N=$ncar" + $(if ($r.steal) { " NOVA_STEAL=$($r.steal)" } else { "" })
        $stealList = @()
        for ($i = 1; $i -le $Iters; $i++) {
            & "$PSScriptRoot\_safe_scale_run.ps1" -Exe ".\$exe" -TimeoutSec $TimeoutSec *> $null
            $out = Get-Content "$exe.scaleout.txt" -Raw -ErrorAction SilentlyContinue
            $err = Get-Content "$exe.scaleerr.txt" -Raw -ErrorAction SilentlyContinue
            $steals = 0
            if ($err -match 'steals=(\d+)') { $steals = [int64]$Matches[1] }
            $stealList += $steals
            if (-not $r.steal) { $defaultSteals += $steals }
            if ($out -match [regex]::Escape($t.ok)) {
                if ($t.needSteals -and $r.steal -and $steals -le 0) {
                    Write-Host "  FAIL $($t.name) @ $label iter $i (steals=0: work stealing did not happen)"
                    $fail++
                }
            } else {
                Write-Host "  FAIL $($t.name) @ $label iter $i (hang / abort / wrong output)"
                $fail++
            }
        }
        Write-Host "  $($t.name) @ $label : $Iters run(s) checked, steals per run: $($stealList -join ',')"
    }
    if ($t.needSteals -and $defaultSteals -le 0) {
        Write-Host "  FAIL $($t.name): no steals in any default (NOVA_STEAL unset) run -- stealing is off on this platform"
        $fail++
    }
    Remove-Item Env:NOVA_CARRIERS, Env:NOVA_STEAL -ErrorAction SilentlyContinue
    Remove-Item $exe, "$exe.scaleout.txt", "$exe.scaleerr.txt" -ErrorAction SilentlyContinue
}
Remove-Item Env:NOVA_CARRIER_STATS -ErrorAction SilentlyContinue
if ($fail -gt 0) { Write-Host "=== N>1 GATE FAILED: $fail problem(s) ==="; exit 1 }
Write-Host "=== N>1 GATE PASSED: concurrency flagships clean at NOVA_CARRIERS=4 and 8, and at 4 with NOVA_STEAL=2 (steals > 0) ==="
exit 0
