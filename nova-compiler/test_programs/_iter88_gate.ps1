Set-Location $PSScriptRoot
# Roadmap 0.4 (2026-12-14): FULLRC is the default; the old NORMAL mode is NOVA_NO_FULLRC=1, so this
# script starts in NORMAL and "flag on" now means clearing NOVA_NO_FULLRC (NOVA_T8_FULLRC is read by nothing).
$env:NOVA_NO_FULLRC = "1"
Write-Host "===== STEP 1: reconverge ====="
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_bootstrap_reconverge_slow.ps1"
Remove-Item Env:\NOVA_NO_CACHE -ErrorAction SilentlyContinue
if (!(Test-Path "$PSScriptRoot\gen3_test.exe")) { Write-Host "GATE ABORT"; exit 1 }
Write-Host ""
Write-Host "===== STEP 2: NORMAL regression (flag OFF) -- 432/0 ====="
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_run_final_regression.ps1" 2>&1 | Select-String -Pattern "RESULTS:|^FAIL |Failures:|SUSPECT"
Write-Host ""
Write-Host "===== STEP 3: FLAG-ON regression (FULLRC, the default) -- 432/0 over-mark check ====="
Remove-Item Env:\NOVA_NO_FULLRC -ErrorAction SilentlyContinue
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_run_final_regression.ps1" 2>&1 | Select-String -Pattern "RESULTS:|^FAIL |Failures:|SUSPECT"
$env:NOVA_NO_FULLRC = "1"
Write-Host ""
Write-Host "===== STEP 4: green_scale flag-off then flag-on ====="
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_green_scale_run.ps1" 2>&1 | Select-String -Pattern "GREEN SCALE|exit="
Remove-Item Env:\NOVA_NO_FULLRC -ErrorAction SilentlyContinue
Write-Host "  -- flag ON:"
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_green_scale_run.ps1" 2>&1 | Select-String -Pattern "GREEN SCALE|exit="
$env:NOVA_NO_FULLRC = "1"
Write-Host "===== GATE DONE ====="
