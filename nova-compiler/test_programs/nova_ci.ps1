# NOVA one-command CI gate (#3). This repo's authoritative pre-commit gate.
# (PROBED 2026-08-02: WSL2 Ubuntu IS installed and runs (`wsl -d Ubuntu -e uname -m` -> x86_64), so the
#  LINUX track is testable on this machine TODAY -- it had been treated as out of reach. Outbound network
#  is also UP (https GET -> 200), so anything parked on "sandbox network down" should be re-attempted.
#  The repo lives on Bitbucket and the bootstrap trust-root is a Windows binary, so there is still no cloud
#  runner today; cloud + multi-platform CI is item #23 on the Linux track. Until then THIS is "CI": run it
#  before every commit that touches the compiler or runtime.)
#
# Stages (fails fast, non-zero exit on any failure):
#   1. Bootstrap reconverge  -> gen5.ll == gen6.ll (compiler self-consistency) + installs gen5
#   2. Perf-regression gate  -> scalar/float/struct stay C-level native (no re-boxing)
#   3. Full regression       -> FULLRC (default) + NOVA_NO_FULLRC=1 (all tests, both RC paths)
#      (roadmap 0.4, 2026-12-13: the second pass used to set NOVA_T8_FULLRC, which nothing reads,
#      so "both modes" ran the default twice; NOVA_NO_FULLRC=1 is the variable the compiler reads)
#
# Usage:  powershell -ExecutionPolicy Bypass -File ./nova_ci.ps1   [-SkipReconverge]  [-Quick]  [-SkipPerfTrack]
param([switch]$SkipReconverge, [switch]$Quick, [switch]$SkipPerfTrack)
Set-Location $PSScriptRoot
$ErrorActionPreference = "Continue"

# Clean slate: kill any orphaned build process from a prior/aborted run before the gate
# starts — an orphan racing the bootstrap's nova_compiler.ll build would stall it at 0 bytes.
. "$PSScriptRoot\_proc_util.ps1"
Assert-NoConcurrentNovaRun "the CI"   # refuse to start if another run is active (see _proc_util.ps1)
Stop-StrayCompilers

if (-not $SkipReconverge) {
    Write-Host "`n[CI 1/3] Bootstrap reconverge (gen5.ll == gen6.ll)..."
    & .\_bootstrap_reconverge_slow.ps1
    if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 1 (reconverge/divergence) ==="; exit 1 }
} else {
    # CORE_GAP 7.4 — do NOT let the self-hosting check be skipped SILENTLY. Reconverge (gen5.ll==gen6.ll)
    # is the ONLY proof the compiler still compiles itself byte-identically; skipping it on a commit that
    # touches the compiler/runtime can merge a compiler that no longer converges. -SkipReconverge is for
    # fast inner-loop iteration on test/doc-only changes ONLY. Make the bypass loud + auditable.
    Write-Host ""
    Write-Host "  ############################################################################"
    Write-Host "  ##  WARNING: BOOTSTRAP RECONVERGE SKIPPED (-SkipReconverge)                ##"
    Write-Host "  ##  The self-hosting byte-identical fixpoint was NOT checked.              ##"
    Write-Host "  ##  This is SAFE ONLY for test/doc-only changes. NEVER use -SkipReconverge ##"
    Write-Host "  ##  to gate a commit that touches nova_compiler.nova or the runtime.       ##"
    Write-Host "  ############################################################################"
    Write-Host ""
}

# Runs EARLY and cheaply (seconds, once its image is cached) because it guards the one region of
# nova_runtime.c this Windows box can never compile: the code behind BOTH `#else` of `#ifdef _WIN32`
# AND `#ifdef NOVA_HAVE_OPENSSL`. That blind spot let a call to a nonexistent OpenSSL function reach
# master and fail 20 of 25 CI jobs. Skips cleanly when Docker is not running, so it never blocks.
Write-Host "`n[CI 1b/3] POSIX + OpenSSL + wasm32 type-check (the branches Windows never compiles)..."
# MUST be a child process (the script ends in `exit`, which with `&` would tear down THIS script),
# but `pwsh` is NOT present on every machine -- this dev box has only Windows PowerShell, so the
# first version of this line threw CommandNotFoundException, left $LASTEXITCODE at its previous 0,
# and the stage was SILENTLY SKIPPED. A gate that cannot run is a decoration; resolve the
# interpreter instead of assuming one, and make a missing interpreter fail loudly.
$psExe = if (Get-Command pwsh -ErrorAction SilentlyContinue) { "pwsh" } else { "powershell" }
$global:LASTEXITCODE = 0
& $psExe -NoProfile -ExecutionPolicy Bypass -File .\_posix_typecheck.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 1b (POSIX/OpenSSL/wasm type-check) ==="; exit 1 }

Write-Host "`n[CI 2/3] Perf-regression gate..."
& .\_perf_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2 (perf regression) ==="; exit 1 }

# CORE_GAP 2.5: continuous perf TRACKING. Run the timed bench harness and append one record per
# (bench,mode) to bench/history.jsonl, then compare vs the previous commit. NON-FATAL: absolute times
# on this host are tiny (0-42 ms) and memory-pressure-noisy, so a timing wobble must NOT red the CI.
# The FATAL codegen-regression guard is _perf_gate.ps1 above (native-op check). This stage makes every
# perf change *measured* over time (the 2.5 gap) without introducing flaky failures. -SkipPerfTrack to skip.
if (-not $SkipPerfTrack) {
    Write-Host "`n[CI 2/3b] Perf TRACKING (bench history append, non-fatal)..."
    & (Join-Path $PSScriptRoot "..\..\bench\run_bench.ps1") 2>&1 | Write-Host
    & (Join-Path $PSScriptRoot "..\..\bench\regression_check.ps1") -Threshold 40 2>&1 | Write-Host
    Write-Host "  (perf tracking is informational; see bench/history.jsonl)"
}

Write-Host "`n[CI 2c/3] #25 C-ABI @export gate (NOVA lib called from a pure-C host)..."
& .\_s25_export_check.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2c (@export C-ABI) ==="; exit 1 }

Write-Host "`n[CI 2c2/3] #2 package-manager gate (offline install + import + transitive + cycle)..."
& .\_pkg_install_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2c2 (package manager) ==="; exit 1 }

Write-Host "`n[CI 2d/3] #27 no_std freestanding-allocator gate (static buffer, no libc malloc)..."
& .\_s27_freestanding_check.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2d (freestanding allocator) ==="; exit 1 }

Write-Host "`n[CI 2e/3] #30 interpreter gate (nova eval tree-walks expressions, no compile)..."
& .\_s30_eval_check.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2e (nova eval interpreter) ==="; exit 1 }

Write-Host "`n[CI 2e2/3] #30 REPL gate (interactive shell compiles+links+runs a line end-to-end)..."
& .\_test_repl.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2e2 (REPL end-to-end) ==="; exit 1 }

Write-Host "`n[CI 2e3/3] #9 Windows TLS server gate (SChannel server: PFX cert + inbound handshake + encrypted round-trip via a .NET TLS client)..."
& .\_test_tls_server.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2e3 (TLS server round-trip) ==="; exit 1 }

Write-Host "`n[CI 2f/3] #31 heap-profiler gate (NOVA_HEAP_PROFILE per-tag breakdown)..."
& .\_s31_heap_check.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2f (heap profiler) ==="; exit 1 }

Write-Host "`n[CI 2g/3] #32 semantic-LSP gate (hover returns the real function signature)..."
& .\_s32_hover_check.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2g (LSP hover signature) ==="; exit 1 }

Write-Host "`n[CI 2g2/3] #32b semantic-LSP diagnostics gate (CORE_GAP 6.4: real errors flagged, modern features clean)..."
& .\_s32b_lsp_diag_check.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2g2 (LSP diagnostics / false positives) ==="; exit 1 }

Write-Host "`n[CI 2h/3] #35 const-fn-eval gate (compile-time fold of const fn calls; fold==runtime)..."
& .\_s35_constfn_check.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2h (const-fn-eval) ==="; exit 1 }

Write-Host "`n[CI 2h2/3] PRISM M3.4 step 1 read-set analysis gate (readset_of 6-case KAT)..."
& .\_readset_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2h2 (read-set analysis) ==="; exit 1 }

Write-Host "`n[CI 2i/3] #34 AST-reprint formatter gate (canonical+faithful+idempotent+comments; safe fallback)..."
& .\_s34_fmt_check.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2i (AST-reprint formatter) ==="; exit 1 }

Write-Host "`n[CI 2j/3] #33 DWARF-variable gate (NOVA_DWARF_VARS emits DILocalVariable; flag-off byte-identical)..."
& .\_s33_dwarf_check.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2j (DWARF variable emission) ==="; exit 1 }

Write-Host "`n[CI 2b/3] N>1 multi-core gate (concurrency flagships at NOVA_CARRIERS=4/8)..."
& .\_n_carriers_ci.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2b (N>1 concurrency regression) ==="; exit 1 }

Write-Host "`n[CI 2b1/3] Windows AFD netpoller gate (roadmap 5.6: green socket tests on NOVA_WIN_AFD at N=1/4)..."
& .\_afd_netpoll_ci.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2b1 (AFD netpoller) ==="; exit 1 }

Write-Host "`n[CI 2k/3] Negative type-error gate (Tier 1.5 - wrong programs MUST be rejected)..."
& .\_neg_type_tests.ps1
# FIXED 2026-08-15: this check was DISPLACED below the 2l wasm probe, so `& .\_wasm_stackguard_probe.ps1`
# overwrote $LASTEXITCODE before it was read. The Tier-1.5 negative type-error gate therefore could
# NEVER fail the CI — a soundness gate whose exit code was silently discarded. Each stage's exit-code
# check must immediately follow its own invocation; nothing may run in between.
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2k (negative type-error soundness) ==="; exit 1 }

# Phase 1.1-1.3 cross-module soundness. The negative half (E1009 across the module boundary) lives
# in stage 2k above; this is the POSITIVE half and it asserts every output VALUE, not just the exit
# code -- the first cut of the default-param fix compiled and ran clean while printing ", World" and
# 1 instead of "Hello, World" and 111. Check sits immediately below its own invocation (stage-2k note).
Write-Host "`n[CI 2k2/3] Cross-module soundness gate (imported enum ctor + default params, value-asserted)..."
& .\_xm_soundness_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2k2 (cross-module soundness) ==="; exit 1 }

# Phase 1.4 field-slot collision. Reconverge is structurally BLIND to this class of bug (the compiler
# destructures via `match Stmt(...)`, positionally, so it never consults ir_fmap), which is exactly
# why an explicit value-asserting probe is required. Check sits immediately below its own invocation.
Write-Host "`n[CI 2k3/3] Field-slot collision gate (ambiguous field name + untyped receiver, read+write)..."
& .\_xm_slot_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2k3 (field-slot collision) ==="; exit 1 }

# Phase 2.1/2.2 pattern matching. Nested ctor patterns need a runtime tag test PER nesting level,
# so a depth-3 case and a built-in-sum case (a different ti_infer_pattern branch) are both asserted.
# Guards were already implemented but untested -- gated now. Check follows its own invocation.
# 4.1 PARALLEL SCALING. The N>1 gate above (2b) proves CORRECTNESS at 4/8 carriers but says nothing
# about speed, and all six bench/programs are single-threaded -- so the long-standing "N>1 runs at
# 0.76-0.82x single-core" claim had NO live measurement anywhere. This measures strong scaling
# (constant total work) at 1/2/4/8 carriers and fails only on a real regression; the actual speedup
# is printed every run. Check follows its own invocation.
Write-Host "`n[CI 2b2/3] Parallel scaling (strong scaling at NOVA_CARRIERS=1/2/4/8)..."
& .\_par_scale_bench.ps1 -Repeat 3 -AsGate
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2b2 (parallel scaling regression) ==="; exit 1 }

# 4.2b pmap threshold. Forcing parallelism on a short list switches pmap from list_map to threaded
# chunking, so the two paths must agree EXACTLY (order included -- pmap writes an indexed output
# array, and a chunking bug would silently reorder or drop results). Correctness only; the measured
# 2.6-2.7x speedup is recorded in the plan, since a timing gate would flake on this host.
Write-Host "`n[CI 2b3/3] pmap threshold gate (serial path == threaded path, order-exact)..."
& .\_pmap_threshold_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2b3 (pmap threshold) ==="; exit 1 }

# Incremental-build staleness: the cache used to compare only the ENTRY file's mtime, so editing an
# IMPORTED module silently served a stale build. Asserts BOTH directions -- an import edit must
# invalidate, AND an unchanged rerun must still hit the cache (a "fix" that just disabled caching
# would pass the first and destroy the 170ms build). Check follows its own invocation.
Write-Host "`n[CI 2c3/3] Incremental-build staleness gate (import edits invalidate the cache)..."
& .\_incr_import_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2c3 (incremental staleness) ==="; exit 1 }

# 3.1 float path: nova_rt_unbox/_elem are pure reads, so their declares carry `readonly`, letting
# LLVM CSE/DCE the redundant unboxes float-typed code emits (measured 8 -> 2 survivors at -O2 on
# the gate file). A VALUE test cannot see the attribute -- correctness is identical either way,
# only speed changes -- so a silent revert would go unnoticed without this. Check follows its own
# invocation.
Write-Host "`n[CI 2b4/3] Unbox readonly gate (float-path optimisation intact)..."
& .\_unbox_readonly_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2b4 (unbox readonly) ==="; exit 1 }

Write-Host "`n[CI 2k4/3] Pattern gate (nested constructor patterns + guards, value-asserted)..."
& .\_p2_pattern_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2k4 (pattern matching) ==="; exit 1 }

Write-Host "`n[CI 2k5/3] @cdecl ABI gate (real C host: sized ints, doubles, f32)..."
& .\_cdecl_abi_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2k5 (@cdecl ABI) ==="; exit 1 }

Write-Host "`n[CI 2k6/3] Cycle detector gate (SCC: pair/self-loop/ring + no false positives)..."
& .\_cycle_detect_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2k6 (cycle detector) ==="; exit 1 }

Write-Host "`n[CI 2k7/3] Param representation (no hidden box; builtin ABI; int-to-float; struct forwarding; declared-any)..."
& .\_f31_param_repr_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2k7 (param representation) ==="; exit 1 }

Write-Host "`n[CI 2k8/3] Zero-copy read-only buffer views (aliasing + slice-still-copies + read-only guard)..."
& .\_bytes_view_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2k8 (buffer views) ==="; exit 1 }

Write-Host "`n[CI 2l/3] WASM stack-guard gate (wasm has no signals/SEH; native must stay guard-free)..."
& .\_wasm_stackguard_probe.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2l (wasm stack guard) ==="; exit 1 }

# Prism (framework #5) KAT gate -- PRISM_ROADMAP.md milestone MA.8. The sub-script DISCOVERS every
# prism/kat/_kat_*.nova rather than taking a hard-coded list, so adding a KAT is sufficient to have
# it gated; a hard-coded list would fail silently-green the day someone forgets to extend it.
# Verified to actually fail (deliberate-sabotage self-test): a broken KAT gives exit 1 and is named.
# The $LASTEXITCODE check sits IMMEDIATELY below its own invocation -- see the stage-2k comment
# above for what happens when that check drifts away from the command it is supposed to be reading.
Write-Host "`n[CI 2m/3] Prism KAT gate (node tree, 22 widgets, style, HTML + ANSI backends, catalog)..."
& .\_prism_kat_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2m (Prism KATs) ==="; exit 1 }

# WASM EXECUTION gate -- Prism roadmap M0.1. Stage 2l above is a stack-guard probe: it asserts a
# failure MODE, not arithmetic, so nothing here had ever RUN a wasm module and compared its answer
# to native. The first such comparison found the wasm target silently computing wrong answers
# (`i % 2` == 0, because nova_rt_mod was an unresolved import that a host stub filled with zero).
# The gate checks the module's IMPORT LIST as well as its value: a value comparison only catches
# functions a test happens to exercise, an import assertion catches every missing one.
# Both failure paths verified by deliberate sabotage. Check sits immediately below its invocation.
Write-Host "`n[CI 2n/3] WASM execution gate (native vs wasm32 agree; no unresolved runtime imports)..."
& .\_wasm_exec_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2n (wasm execution) ==="; exit 1 }

Write-Host "`n[CI 2q/3] Move semantics gate (move() zero-cost + use-after-move + send opt-in)..."
& .\_move_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2q (move semantics) ==="; exit 1 }

Write-Host "`n[CI 2r/3] Float-array gate (inlined element read: bounds+kind checked, no defensive unbox)..."
& .\_farray_perf_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2r (float array) ==="; exit 1 }

Write-Host "`n[CI 2p/3] Cross-compilation gate (6 targets: triple + datalayout + object; cross-link refusal)..."
& .\_xcompile_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2p (cross-compilation) ==="; exit 1 }

Write-Host "`n[CI 2k9/3] 3.1 scalar float (callee-entry unbox eliminated + internal linkage)..."
& .\_f31_unbox_elim_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2k9 (3.1 scalar float) ==="; exit 1 }

Write-Host "`n[CI 2m/3] 1.6 null is absence (zero-vs-absent, falsy, arithmetic-zero, equality)..."
& .\_null_absence_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2m (null absence) ==="; exit 1 }

Write-Host "`n[CI 2m2/3] 1.7 cycle collector (reclaims unreachable cycles; NEVER frees a reachable one)..."
& .\_cyc_collect_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2m2 (cycle collector) ==="; exit 1 }

Write-Host "`n[CI 2m3/3] 2.5 compile-time evaluation (folds pure code; impure + float stay at runtime)..."
& .\_comptime_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2m3 (comptime) ==="; exit 1 }

Write-Host "`n[CI 2m4/3] 4.3 preemption (fairness + kill reaches compute-bound; spawn-free code UNinstrumented)..."
& .\_preempt_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2m4 (preemption) ==="; exit 1 }

Write-Host "`n[CI 2m5/3] 4.7 distributed channels (wire type fidelity + version byte + 6 formerly-ungated programs)..."
& .\_remote_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2m5 (distributed channels) ==="; exit 1 }

Write-Host "`n[CI 2m6/3] 5.5 bundled toolchain (PATH-scrubbed build must still succeed; negative control)..."
& .\_toolchain_bundle_gate.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 2m6 (bundled toolchain) ==="; exit 1 }

Write-Host "`n[CI 3/3] Full regression (FULLRC, the default)..."
Remove-Item Env:NOVA_NO_FULLRC -ErrorAction SilentlyContinue
& .\_run_final_regression.ps1
if ($LASTEXITCODE -ne 0) { Write-Host "`n=== CI FAILED at stage 3 (regression NORMAL) ==="; exit 1 }

if (-not $Quick) {
    Write-Host "`n[CI 3/3] Full regression (NOVA_NO_FULLRC=1)..."
    $env:NOVA_NO_FULLRC = "1"
    & .\_run_final_regression.ps1
    $rc = $LASTEXITCODE
    Remove-Item Env:NOVA_NO_FULLRC -ErrorAction SilentlyContinue
    if ($rc -ne 0) { Write-Host "`n=== CI FAILED at stage 3 (regression NOVA_NO_FULLRC) ==="; exit 1 }
} else {
    Write-Host "`n[CI 3/3] NOVA_NO_FULLRC mode SKIPPED (-Quick)"
}

Write-Host "`n=== NOVA CI: ALL GREEN (reconverged + perf-native + regression both modes) ==="
exit 0
