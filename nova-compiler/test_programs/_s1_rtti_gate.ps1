# S1 (hash-keyed struct RTTI) gate: full 432 regression in BOTH flag modes.
# Uses the freshly-installed gen3_test.exe (gen5). Stops on first mode failure.
Set-Location $PSScriptRoot
# Roadmap 0.4 (2026-12-14): FULLRC is the default; the old NORMAL mode is NOVA_NO_FULLRC=1, so this
# script starts in NORMAL and "flag on" now means clearing NOVA_NO_FULLRC (NOVA_T8_FULLRC is read by nothing).
$env:NOVA_NO_FULLRC = "1"
Write-Host "=== S1 RTTI GATE: regression x2 ==="

Write-Host ""
Write-Host "--- MODE 1: NORMAL (NOVA_NO_FULLRC=1) ---"
$env:NOVA_NO_FULLRC = "1"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_run_final_regression.ps1"
$norm = $LASTEXITCODE
Write-Host "NORMAL_EXIT=$norm"
if ($norm -ne 0) { Write-Host "*** S1 GATE FAIL: normal regression ***"; exit 1 }

Write-Host ""
Write-Host "--- MODE 2: FULLRC, the default ---"
Remove-Item Env:\NOVA_NO_FULLRC -ErrorAction SilentlyContinue
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\_run_final_regression.ps1"
$frc = $LASTEXITCODE
$env:NOVA_NO_FULLRC = "1"
Write-Host "FULLRC_EXIT=$frc"
if ($frc -ne 0) { Write-Host "*** S1 GATE FAIL: fullrc regression ***"; exit 1 }

Write-Host ""
Write-Host "=== S1 GATE: BOTH MODES PASS ==="
