# _prism_build_web.ps1 -- turn a PRISM app into a servable directory.
#
# Usage: .\_prism_build_web.ps1 <app.nova> [comma-separated @export handler names] [palette]
#   e.g. .\_prism_build_web.ps1 _prism_spa.nova spa_on_click ocean
# Output: web_<app>/ containing <app>.wasm, prism_dom_host.js, boot.js, prism.css, index.html
#
# The theme ships as prism.css (PRISM_STATUS MD.15, the Windows twin of _prism_build_web.sh's MD.9
# step): style/prism_stylesheet generates it for <palette> (default "classic"; light rules plus dark
# under prefers-color-scheme) and index.html <link>s it. A <link>, not an inline <style>: the
# page's own CSP has no style-src, so default-src 'self' blocks inline styles but allows a
# same-origin sheet. WRITTEN 2026-12-12 ON A HOST WITHOUT POWERSHELL: mirrors the .sh, which
# _prism_build_web_gate.sh verifies, but this file itself has not been run yet.
#
# ── HOW THIS DIFFERS FROM _wasm_build_web.ps1, AND WHY A SEPARATE SCRIPT ─────────────────────
# That script builds the older VALUE-MODEL demos: it links the program object ALONE (no NOVA
# runtime) and pairs it with _wasm_runtime_browser.mjs. Three things make it unusable for a PRISM
# app, and each is a correctness issue rather than a preference:
#
#  1. IT DOES NOT LINK THE RUNTIME. Without ../compiler/nova_runtime_wasm.c there are no strings,
#     lists, dicts or structs -- and because the wasm link uses --allow-undefined, every missing
#     nova_rt_* becomes an import a host stub answers with 0. The program builds and computes
#     wrong answers. A PRISM app is nothing BUT strings, lists and structs.
#  2. IT USES THE TOLERANT HOST. _wasm_runtime_browser.mjs wraps its import table in a Proxy that
#     answers any unmodelled import with () => 0n -- the same silent-zero mechanism. prism_dom_host.js
#     checks imports and throws instead.
#  3. ⛔ IT INLINES ITS BOOTSTRAP as <script type="module">...</script>. An inline script requires
#     'unsafe-inline' in script-src, which defeats the CSP. PRISM's claim is that it needs NO inline
#     script, and a generated page that quietly breaks that claim makes the claim worthless. So the
#     bootstrap goes in an external boot.js and the page carries its own strict CSP in a <meta> --
#     which means the page ENFORCES the property on itself: if a future edit inlines anything, the
#     page breaks in the browser rather than silently weakening its policy.
#
# The CSP below mirrors forge_csp's csp_strict_wasm(), including 'wasm-unsafe-eval' -- without that
# source expression a browser REFUSES to instantiate wasm at all, because compiling wasm counts as
# dynamic code generation. That is the one relaxation, and it is far narrower than 'unsafe-eval'.
param([Parameter(Mandatory)][string]$Source, [string]$Handlers = "", [string]$Palette = "classic")
# The palette name is spliced into a generated NOVA source below, so it is restricted to a bare
# preset name; prism_stylesheet then rejects an unknown preset (the build fails, no CSS shipped).
if ($Palette -cnotmatch '^[a-z]+$') { Write-Host "FAIL palette must be a lower-case preset name"; exit 2 }
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
. "$PSScriptRoot\_proc_util.ps1"
$LLVM = "C:\Program Files\LLVM\bin"
$base = [System.IO.Path]::GetFileNameWithoutExtension($Source)
$out  = "web_$base"
$domDir = Join-Path $PSScriptRoot "..\..\prism\backend\dom"
$env:NOVA_NO_CACHE = "1"

# 1. NOVA -> wasm IR
Remove-Item "$base.w.ll","$base.w2.ll","$base.wasm" -Force -ErrorAction SilentlyContinue
$c = Invoke-Timed -FilePath (Resolve-Path ".\gen3_test.exe").Path `
     -Arguments "compile --target wasm -o $base.w.ll $base.nova" -TimeoutMs 300000 -WorkingDirectory $PSScriptRoot
if (-not (Test-Path "$base.w.ll")) { Write-Host "FAIL nova compile (exit=$($c.ExitCode))"; Write-Host $c.StdOut; exit 1 }
# wasm has no thread-local storage -> demote (the same step every wasm path here takes)
(Get-Content "$base.w.ll") -replace 'thread_local global', 'global' | Set-Content "$base.w2.ll"

# 2. the runtime, built once and cached between invocations
$vm = "_wasm_vm.o"
if (-not (Test-Path $vm)) {
    $rt = Invoke-Timed -FilePath "$LLVM\clang.exe" `
          -Arguments "--target=wasm32-wasip1 -ffreestanding -nostdlib -fno-builtin -O2 -c ..\compiler\nova_runtime_wasm.c -o $vm" `
          -TimeoutMs 600000 -WorkingDirectory $PSScriptRoot
    if (-not (Test-Path $vm)) { Write-Host "FAIL runtime compile"; Write-Host $rt.StdErr; exit 1 }
}

# 3. link. Every @export handler the app names must be exported here, or prism_dom_on's dispatch
#    finds nothing -- an ordinary NOVA fn is `internal` so LLVM can inline it, and an internal
#    symbol cannot be exported at all.
$exp = "-Wl,--export=nova_user_main -Wl,--export=memory"
foreach ($h in ($Handlers -split ',' | Where-Object { $_.Trim() -ne '' })) { $exp += " -Wl,--export=$($h.Trim())" }
$l = Invoke-Timed -FilePath "$LLVM\clang.exe" `
     -Arguments "--target=wasm32-wasip1 -O2 -nostdlib -Wl,--no-entry -Wl,--allow-undefined $exp -o $base.wasm $base.w2.ll $vm" `
     -TimeoutMs 600000 -WorkingDirectory $PSScriptRoot
if (-not (Test-Path "$base.wasm")) { Write-Host "FAIL wasm link"; Write-Host $l.StdOut; Write-Host $l.StdErr; exit 1 }

# 4. the stylesheet, generated by the same module a Forge route uses (prism_forge_stylesheet).
#    _proc_util.ps1 (dot-sourced above) has synced prism/ into $NOVA_HOME/lib, so it resolves.
$sheetSrc = @"
import prism_stylesheet
fn main()
    let r = prism_stylesheet.prism_stylesheet_css_auto("$Palette")
    if is_err(r)
        print("ERR " + unwrap_err(r))
        exit(1)
    print(unwrap(r))
"@
Set-Content -Path "_prism_sheet.nova" -Value $sheetSrc -Encoding ASCII
Remove-Item "_prism_sheet.ll","_prism_sheet.exe" -Force -ErrorAction SilentlyContinue
$sc = Invoke-Timed -FilePath (Resolve-Path ".\gen3_test.exe").Path -Arguments "_prism_sheet.nova" -TimeoutMs 300000 -WorkingDirectory $PSScriptRoot
if (-not (Test-Path "_prism_sheet.ll")) { Write-Host "FAIL stylesheet compile"; Write-Host $sc.StdOut; exit 1 }
$nrt = "_prism_rt_native.o"
if (-not (Test-Path $nrt)) {
    $nr = Invoke-Timed -FilePath "$LLVM\clang.exe" -Arguments "-O2 -w -c ..\compiler\nova_runtime.c -o $nrt" `
          -TimeoutMs 600000 -WorkingDirectory $PSScriptRoot
    if (-not (Test-Path $nrt)) { Write-Host "FAIL native runtime compile"; Write-Host $nr.StdErr; exit 1 }
}
$sl = Invoke-Timed -FilePath "$LLVM\clang.exe" -Arguments "-O2 -w -o _prism_sheet.exe _prism_sheet.ll $nrt -lws2_32 -ladvapi32" `
      -TimeoutMs 600000 -WorkingDirectory $PSScriptRoot
if (-not (Test-Path "_prism_sheet.exe")) { Write-Host "FAIL stylesheet link"; Write-Host $sl.StdErr; exit 1 }
$sr = Invoke-Timed -FilePath (Resolve-Path ".\_prism_sheet.exe").Path -TimeoutMs 60000 -WorkingDirectory $PSScriptRoot
if ($sr.ExitCode -ne 0 -or $sr.StdOut -notmatch '\.prism-') {
    Write-Host "FAIL stylesheet for palette '$Palette' (exit=$($sr.ExitCode))"; Write-Host $sr.StdOut; exit 1
}

# 5. assemble the servable directory
New-Item -ItemType Directory -Force -Path $out | Out-Null
Copy-Item "$base.wasm" "$out\$base.wasm" -Force
# UTF-8 WITHOUT a BOM, written directly: Set-Content -Encoding UTF8 on Windows PowerShell 5 adds one.
[System.IO.File]::WriteAllText((Join-Path (Resolve-Path $out).Path "prism.css"), $sr.StdOut, (New-Object System.Text.UTF8Encoding $false))
Copy-Item (Join-Path $domDir "prism_dom_host.js") "$out\prism_dom_host.js" -Force

$boot = @"
// External, not inline: an inline script would need 'unsafe-inline' in the CSP this page declares.
import { mountPrism } from "./prism_dom_host.js";
mountPrism("./$base.wasm").catch((e) => {
  // Surface a failure IN THE PAGE. A host that throws into the console only is how a blocked wasm
  // module or a missing export looks like "nothing happened".
  const app = document.getElementById("app");
  const pre = document.createElement("pre");
  pre.className = "prism-boot-error";
  pre.textContent = String(e && e.message ? e.message : e);
  if (app) app.replaceChildren(pre); else document.body.appendChild(pre);
});
"@
Set-Content -Path "$out\boot.js" -Value $boot -Encoding UTF8

$csp = "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
$html = @"
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="$csp">
<title>$base -- PRISM</title>
<link rel="stylesheet" href="./prism.css">
</head>
<body>
<div id="app"></div>
<script type="module" src="./boot.js"></script>
</body>
</html>
"@
Set-Content -Path "$out\index.html" -Value $html -Encoding UTF8

Remove-Item "$base.w.ll","$base.w2.ll","_prism_sheet.nova","_prism_sheet.ll","_prism_sheet.exe" -Force -ErrorAction SilentlyContinue
Write-Host "built $out/ ->"
Get-ChildItem $out | ForEach-Object { Write-Host ("  " + $_.Name + " (" + $_.Length + " bytes)") }
Write-Host ""
Write-Host "  serve it:  cd $out; python -m http.server 8080   then open http://localhost:8080/"
Write-Host "  the page carries its own strict CSP, so an inline script would break it -- by design."
