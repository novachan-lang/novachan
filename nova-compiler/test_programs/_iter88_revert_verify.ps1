Set-Location $PSScriptRoot
# Roadmap 0.4 (2026-12-14): FULLRC is the default; the old NORMAL mode is NOVA_NO_FULLRC=1, so this
# script starts in NORMAL and "flag on" now means clearing NOVA_NO_FULLRC (NOVA_T8_FULLRC is read by nothing).
$env:NOVA_NO_FULLRC = "1"
Write-Host "===== REVERT VERIFY: reconverge from iter-87 source ====="
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_bootstrap_reconverge_slow.ps1"
if (!(Test-Path "$PSScriptRoot\gen3_test.exe")) { Write-Host "ABORT: no gen3_test.exe"; exit 1 }
Write-Host ""
Write-Host "===== flag-OFF regression (expect 432/0) ====="
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_run_final_regression.ps1" 2>&1 | Select-String -Pattern "RESULTS:|^FAIL "
Write-Host ""
Write-Host "===== flag-ON regression (FULLRC, the default, expect 432/0 -- proves revert restored soundness) ====="
Remove-Item Env:\NOVA_NO_FULLRC -ErrorAction SilentlyContinue
& powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_run_final_regression.ps1" 2>&1 | Select-String -Pattern "RESULTS:|^FAIL "
$env:NOVA_NO_FULLRC = "1"
Write-Host "===== REVERT VERIFY DONE ====="
