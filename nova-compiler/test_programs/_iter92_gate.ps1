Set-Location $PSScriptRoot
# Roadmap 0.4 (2026-12-14): FULLRC is the default; the old NORMAL mode is NOVA_NO_FULLRC=1, so this
# script starts in NORMAL and "flag on" now means clearing NOVA_NO_FULLRC (NOVA_T8_FULLRC is read by nothing).
$env:NOVA_NO_FULLRC = "1"
Write-Host "===== iter-92 GATE: DICT backing-array interception (runtime-only, inert for existing tests) ====="
Write-Host "===== STEP 1: reconverge (runtime-only -> expect 12152E9D) ====="
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_bootstrap_reconverge_slow.ps1"
if (!(Test-Path "$PSScriptRoot\gen3_test.exe")) { Write-Host "GATE ABORT"; exit 1 }
Write-Host ""
Write-Host "===== STEP 2: NORMAL regression (flag OFF) -- 432/0 ====="
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_run_final_regression.ps1" 2>&1 | Select-String -Pattern "RESULTS:|^FAIL "
Write-Host ""
Write-Host "===== STEP 3: FLAG-ON regression (FULLRC, the default) -- 432/0 ====="
Remove-Item Env:\NOVA_NO_FULLRC -ErrorAction SilentlyContinue
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_run_final_regression.ps1" 2>&1 | Select-String -Pattern "RESULTS:|^FAIL "
$env:NOVA_NO_FULLRC = "1"
Write-Host ""
Write-Host "===== STEP 4: arena harness (struct cycles + 5000 grown lists + list-cycle, non-ASAN + ASAN) ====="
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_arena_harness_run.ps1" 2>&1 | Select-String -Pattern "ARENA"
Write-Host ""
Write-Host "===== STEP 5: green_scale (M:N flagship) flag-off + on ====="
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_green_scale_run.ps1" 2>&1 | Select-String -Pattern "GREEN SCALE|exit="
Remove-Item Env:\NOVA_NO_FULLRC -ErrorAction SilentlyContinue
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_green_scale_run.ps1" 2>&1 | Select-String -Pattern "GREEN SCALE|exit="
$env:NOVA_NO_FULLRC = "1"
Write-Host "===== iter-92 GATE DONE ====="
