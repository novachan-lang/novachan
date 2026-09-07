# General read-set analysis gate (PRISM M3.4 step 1). readset_of() is a PRISM-agnostic
# compiler capability -- for a function F and a struct-typed parameter p, the set of leaf
# field-paths of p that F reads, transitively through callees, sliced through positional
# reconstructors. See NOVA_DESIGN/PRISM_M3_4_REACTIVITY_DESIGN.md §15 for the spec and
# nova_compiler.nova's "Read-set analysis (PRISM M3.4 step 1)" section for the implementation.
#
# The 12-case KAT (direct read, nested chain, alias, call-graph traversal, reconstructor
# slice, negative, if-both-branches, if-one-branch, while-loop, for-loop, match-arms,
# negative-over-control-flow) lives inside run_self_test() and is exercised by `nova self-test` --
# there is no separate CLI entry point for this (§15.4: "exercised by a KAT rather than by
# end-user syntax; there is no `face` keyword yet"). This gate just runs self-test and
# checks for the KAT's own success marker, so a future regression in readset_of specifically
# (not just the pre-existing lexer/parser/codegen self-test checks) fails CI by name.
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
. ".\_proc_util.ps1"

$compilerName = if ($env:NOVA_REGRESSION_COMPILER) { $env:NOVA_REGRESSION_COMPILER } else { "gen3_test.exe" }
if (-not (Test-Path ".\$compilerName")) { Write-Host "FAIL readset gate: $compilerName not found"; exit 1 }
$compiler = (Resolve-Path ".\$compilerName").Path

$r = Invoke-Timed -FilePath $compiler -Arguments "self-test" -TimeoutMs 60000
if ($r.TimedOut) { Write-Host "FAIL readset gate: '$compilerName self-test' hung (killed after 60s)"; exit 1 }
if ($r.ExitCode -ne 0) {
    Write-Host "FAIL readset gate: '$compilerName self-test' exit=$($r.ExitCode)"
    Write-Host $r.StdOut
    Write-Host $r.StdErr
    exit 1
}
if ($r.StdOut -notmatch "readset_of: ALL 12 KAT CASES PASSED") {
    Write-Host "FAIL readset gate: KAT success marker not found in self-test output"
    Write-Host $r.StdOut
    exit 1
}
if ($r.StdOut -notmatch "two-struct-param face, both groups present and correctly keyed") {
    Write-Host "FAIL readset gate: §19.4 two-struct-param KAT success marker not found in self-test output"
    Write-Host $r.StdOut
    exit 1
}
if ($r.StdOut -notmatch "NOVA Self-Hosting Compiler: ALL TESTS PASSED") {
    Write-Host "FAIL readset gate: self-test suite did not report overall PASSED (readset KAT may have passed but a LATER assertion in run_self_test aborted first, hiding it)"
    Write-Host $r.StdOut
    exit 1
}
Write-Host "PASS readset gate: readset_of 12-case KAT + §19.4 two-struct-param-group KAT (direct read / nested chain / alias / call-graph / reconstructor slice / negative / if-both-branches / if-one-branch / while / for / match-arms / negative-control-flow / two-struct-param face)"

# ─────────────────────────────────────────────────────────────────────────────────────────────
# §19.1 GATE: face-emission determinism, proven by DOUBLE-COMPILE, not by reconverge.
#
# WHY RECONVERGE CANNOT COVER THIS: nova_compiler.nova itself has ZERO `@face` functions
# (`grep -c '^@face' nova_compiler.nova` == 0), and build_face_readsets returns `{}` immediately
# for a program with no `@face` usage. So self-compiling the compiler NEVER executes the
# emission path this section is guarding -- gen5.ll == gen6.ll would pass byte-identical
# TRIVIALLY with respect to this code, proving nothing about it (PRISM_M3_4_REACTIVITY_DESIGN.md
# §19.1). The only way to gate emission determinism is to compile a face-BEARING program twice
# and diff the two outputs directly, which is what this section does.
#
# The probe below is EpWrap (5 leaves: ep_inner.ep_a=0, ep_inner.ep_b=1, ep_inner.ep_c=2,
# ep_inner.ep_d=3, ep_tag=4) with two single-struct-param faces (ep_render_tag, ep_render_inner,
# hand-verified against §18's original commit) PLUS ep_render_both(w: EpWrap, t: EpTheme) --
# §19.3's two-struct-param shape (EpTheme: 2 leaves, ep_th_a=0, ep_th_b=1) -- so this gate also
# covers the exact bug §19 fixed: a face's SECOND struct parameter's group must not be silently
# absent from the emitted IR.
# ─────────────────────────────────────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "=== readset gate (§19.1): face-emission double-compile determinism ==="

$probeSrc = @'
type EpBig
    ep_a: int
    ep_b: string
    ep_c: int
    ep_d: int

type EpWrap
    ep_inner: EpBig
    ep_tag: int

type EpTheme
    ep_th_a: int
    ep_th_b: int

@face
fn ep_render_tag(w: EpWrap) -> string
    return "tag=" + str(w.ep_tag)

@face
fn ep_render_inner(w: EpWrap) -> string
    return w.ep_inner.ep_b + str(w.ep_inner.ep_a)

@face
fn ep_render_both(w: EpWrap, t: EpTheme) -> string
    return str(w.ep_tag) + str(t.ep_th_b)

fn main()
    let b = EpBig(1, "x", 2, 3)
    let w = EpWrap(b, 42)
    let t = EpTheme(10, 20)
    print(ep_render_tag(w))
    print(ep_render_inner(w))
    print(ep_render_both(w, t))
'@
Set-Content -Path (Join-Path $PSScriptRoot "_readset_probe.nova") -Value $probeSrc -NoNewline -Encoding utf8

$env:NOVA_NO_CACHE = "1"   # a cache hit would let a stale .ll impersonate this run's result

# ── Compile #1 ──
Remove-Item -Force _readset_probe.ll -ErrorAction SilentlyContinue
$c1 = Invoke-Timed -FilePath $compiler -Arguments "_readset_probe.nova _readset_probe.ll" -TimeoutMs 120000
if ($c1.TimedOut) { Write-Host "FAIL readset gate (§19.1): compile #1 of face-bearing probe hung (killed after 120s)"; exit 1 }
if ($c1.ExitCode -ne 0 -or -not (Test-Path _readset_probe.ll)) {
    Write-Host "FAIL readset gate (§19.1): compile #1 of face-bearing probe failed (exit=$($c1.ExitCode))"
    Write-Host $c1.StdOut
    Write-Host $c1.StdErr
    exit 1
}
$hash1 = (Get-FileHash _readset_probe.ll -Algorithm SHA256).Hash
Copy-Item _readset_probe.ll _readset_probe_run1.ll -Force

# Delete the .ll BETWEEN runs -- a stale artifact from run #1 must never be able to impersonate
# run #2's own output (the exact incremental-cache trap this project has hit before: a stale .ll
# surviving between two supposedly-independent compiles).
Remove-Item -Force _readset_probe.ll -ErrorAction SilentlyContinue

# ── Compile #2 ──
$c2 = Invoke-Timed -FilePath $compiler -Arguments "_readset_probe.nova _readset_probe.ll" -TimeoutMs 120000
if ($c2.TimedOut) { Write-Host "FAIL readset gate (§19.1): compile #2 of face-bearing probe hung (killed after 120s)"; exit 1 }
if ($c2.ExitCode -ne 0 -or -not (Test-Path _readset_probe.ll)) {
    Write-Host "FAIL readset gate (§19.1): compile #2 of face-bearing probe failed (exit=$($c2.ExitCode))"
    Write-Host $c2.StdOut
    Write-Host $c2.StdErr
    exit 1
}
$hash2 = (Get-FileHash _readset_probe.ll -Algorithm SHA256).Hash

Write-Host "  compile #1 SHA256: $hash1"
Write-Host "  compile #2 SHA256: $hash2"

if ($hash1 -ne $hash2) {
    Write-Host "FAIL readset gate (§19.1): face-emission is NOT deterministic -- two independent compiles of the SAME source produced DIFFERENT .ll output"
    exit 1
}
Write-Host "  ok   face-readset emission is byte-identical across two independent compiles"

# The emitted IR must actually CONTAIN the registration call -- otherwise this whole gate would
# "pass" on a build where emission silently did nothing (e.g. a regression that made
# build_face_readsets return {} unconditionally would still produce two IDENTICAL empty outputs
# and the hash check above would be worthless on its own).
$emitted = Get-Content _readset_probe_run1.ll -Raw
if ($emitted -notmatch "nova_rt_register_face_readset_meta") {
    Write-Host "FAIL readset gate (§19.1): emitted .ll never calls nova_rt_register_face_readset_meta -- face-readset emission produced NOTHING"
    exit 1
}
Write-Host "  ok   emitted .ll calls nova_rt_register_face_readset_meta"

# Exactly 4 groups: ep_render_tag#EpWrap, ep_render_inner#EpWrap, ep_render_both#EpWrap,
# ep_render_both#EpTheme. This is the §19.3 regression check: before the fix, `build_face_readsets`
# selected only the FIRST struct param, so ep_render_both would have registered ONE group
# (#EpWrap), not two -- silently dropping every read of `theme`. A count of 3 here (not 4) would
# be exactly that bug, still passing the "byte-identical" and "contains a call" checks above.
$metaCallLines = @(Select-String -Path _readset_probe_run1.ll -Pattern "call void @nova_rt_register_face_readset_meta\(")
$metaCalls = $metaCallLines.Count
if ($metaCalls -ne 4) {
    Write-Host "FAIL readset gate (§19.1/§19.3): expected exactly 4 face-readset-meta registrations (ep_render_tag#EpWrap, ep_render_inner#EpWrap, ep_render_both#EpWrap, ep_render_both#EpTheme), got $metaCalls"
    Write-Host ($metaCallLines | ForEach-Object { $_.Line })
    exit 1
}
Write-Host "  ok   exactly 4 groups emitted (the two-struct-param face's SECOND parameter is not silently dropped)"

# Cleanup: these are scratch artifacts regenerated on every run, not fixtures to keep around.
Remove-Item -Force _readset_probe.nova, _readset_probe.ll, _readset_probe_run1.ll -ErrorAction SilentlyContinue

Write-Host "PASS readset gate (§19.1): face-bearing probe compiles deterministically; both struct-param groups of a two-struct-param face are present in the emitted IR"
exit 0
