# Windows AFD netpoller gate (roadmap 5.6, NOVA_DESIGN/WINDOWS_NETPOLLER_DECISION.md). The runtime's
# opt-in AFD backend (NOVA_WIN_AFD=1) cannot be run on the Linux dev machines, so this gate is where it
# is proven. It runs the green socket tests with NOVA_WIN_AFD=2 (AFD on, plus one stderr line naming the
# backend actually chosen) at NOVA_CARRIERS=1 and 4, with kill-on-timeout, and fails when:
#   - a run hangs, aborts, or lacks its pass line (lost wakeup, double wake, crash), or
#   - stderr says "NOVA_NETPOLL select (afd init failed: <step>)": AFD failed to initialise and the run
#     silently used select(), so a green run there would prove nothing about AFD, or
#   - green_netpoll_test (which always parks: its server accepts before the clients connect) does not
#     print "NOVA_NETPOLL afd". The line is printed at the first socket park, so a run that never parks
#     prints none; that alone is not a failure for the other tests.
# Script-only. Exit 0 = all clean, 1 = any problem.
# Usage: pwsh -File ./_afd_netpoll_ci.ps1 [-Iters 2] [-TimeoutSec 60]
param([int]$Iters = 2, [int]$TimeoutSec = 60)
Set-Location $PSScriptRoot
. "$PSScriptRoot\_proc_util.ps1"   # sets NOVA_HOME (+ syncs std/ & forge/) so tests importing std/ modules resolve
$compiler = (Resolve-Path ".\gen3_test.exe").Path
$runtimeSrc = "$PSScriptRoot\..\compiler\nova_runtime.c"
$clang = "clang"
$lflags = "-lws2_32 -ladvapi32 -lkernel32 -D_CRT_SECURE_NO_WARNINGS -w"

# test -> the substring that proves a CORRECT, COMPLETE run. Together they cover: accept (incl. N
# acceptors on one listener, the S-b wake-one path), recv/send parks, connect, timed parks
# (tcp_wait_readable, Forge read deadlines), keep-alive and WebSocket traffic, remote channels.
$tests = @(
    @{ name = "green_netpoll_test";           ok = "green_netpoll_test: all passed" },
    @{ name = "_kat_tcp_loopback_realsocket"; ok = "_kat_tcp_loopback_realsocket PASS" },
    @{ name = "_timed_park_test";             ok = "_timed_park_test passed" },
    @{ name = "dist_recv_timeout_test";       ok = "PASS dist_recv_timeout" },
    @{ name = "remote_multi_test";            ok = "remote_multi_test passed" },
    @{ name = "forge_read_timeout_test";      ok = "PASS forge_read_timeout" },
    @{ name = "forge_keepalive_test";         ok = "forge_keepalive_test passed" },
    @{ name = "forge_ws_echo_test";           ok = "forge_ws_echo_test passed" }
)

$fail = 0
$afdRuns = 0
$env:NOVA_WIN_AFD = "2"
foreach ($t in $tests) {
    $nova = "$($t.name).nova"
    if (-not (Test-Path $nova)) { Write-Host "  FAIL $($t.name): no source"; $fail++; continue }
    $ll = "$($t.name).ll"; $exe = "$($t.name).afd.exe"
    Remove-Item $ll, $exe -ErrorAction SilentlyContinue
    & $compiler $nova *> $null
    if (-not (Test-Path $ll)) { Write-Host "  FAIL $($t.name): did not compile"; $fail++; continue }
    & $clang -O2 -o $exe $ll $runtimeSrc $lflags.Split(' ') *> $null
    Remove-Item $ll -ErrorAction SilentlyContinue
    if (-not (Test-Path $exe)) { Write-Host "  FAIL $($t.name): did not link"; $fail++; continue }
    foreach ($ncar in 1, 4) {
        $env:NOVA_CARRIERS = "$ncar"
        for ($i = 1; $i -le $Iters; $i++) {
            & "$PSScriptRoot\_safe_scale_run.ps1" -Exe ".\$exe" -TimeoutSec $TimeoutSec *> $null
            $out = Get-Content "$exe.scaleout.txt" -Raw -ErrorAction SilentlyContinue
            $err = Get-Content "$exe.scaleerr.txt" -Raw -ErrorAction SilentlyContinue
            if ($err -match 'NOVA_NETPOLL afd') { $afdRuns++ }
            if ($err -match 'NOVA_NETPOLL select') {
                $line = @(($err -split "`n") | Where-Object { $_ -match 'NOVA_NETPOLL' } | Select-Object -First 1) -join ''
                Write-Host "  FAIL $($t.name) @ N=$ncar iter $i : AFD not active -- $line"
                $fail++
            } elseif (($t.name -eq "green_netpoll_test") -and -not ($err -match 'NOVA_NETPOLL afd')) {
                Write-Host "  FAIL $($t.name) @ N=$ncar iter $i : no 'NOVA_NETPOLL afd' line (the AFD backend never ran)"
                $fail++
            } elseif (-not ($out -match [regex]::Escape($t.ok))) {
                Write-Host "  FAIL $($t.name) @ N=$ncar iter $i (hang / abort / wrong output)"
                Get-Content "$exe.scaleout.txt" -TotalCount 20 -ErrorAction SilentlyContinue
                $fail++
            }
        }
        Write-Host "  $($t.name) @ N=$ncar : $Iters run(s) checked"
    }
    Remove-Item Env:NOVA_CARRIERS -ErrorAction SilentlyContinue
    Remove-Item $exe, "$exe.scaleout.txt", "$exe.scaleerr.txt" -ErrorAction SilentlyContinue
}
Remove-Item Env:NOVA_WIN_AFD -ErrorAction SilentlyContinue
Write-Host "  runs that reported NOVA_NETPOLL afd: $afdRuns"
if ($fail -gt 0) { Write-Host "=== AFD NETPOLL GATE FAILED: $fail problem(s) ==="; exit 1 }
Write-Host "=== AFD NETPOLL GATE PASSED: green socket tests clean on the AFD backend at NOVA_CARRIERS=1 and 4 ==="
exit 0
