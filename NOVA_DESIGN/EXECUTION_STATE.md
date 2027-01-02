# NOVA — EXECUTION STATE (live dashboard)

> **Goal:** complete CORE NOVA per `NOVA_MASTER_PLAN_2026_07_10.md` — every language feature + a full
> standard library, competitive with C/C++/Java/Python/Go/Erlang/Elixir/Rust (parity or ~1× beat), to
> JDK-scale (~200k+ lines) — BEFORE any framework work. Update this file in EVERY commit. Resume from here.
>
> **The gate (every change):** edit → precheck → build → **reconverge gen5==gen6 (compiler changes)** →
> regression BOTH modes → ASAN on risk surface → commit. Kill-on-timeout always. No cracked foundations.

## ▶ ROADMAP (2026-12-13): eight phases, in this order, each ending at a measured CI gate

**Work order (owner, 2026-12-14):** finish Phase 0 completely (every item, including 0.8 fuzzing and the
0.3 suite's missing harnesses, and its gate) before starting any other phase; then go strictly phase by
phase in roadmap order, finishing each phase's gate before the next. One exception: a newly found bug
that gives wrong answers is fixed right away, whatever phase it belongs to.

The order of work is the roadmap Claude Doc "NOVA roadmap" (written 2026-12-13 from the study
[`NOVA_VS_LANGUAGES_STUDY_2026_12_12.md`](NOVA_VS_LANGUAGES_STUDY_2026_12_12.md); the owner told us on
2026-12-13 to work through it in order). It replaces the 2026-12-12 order below; the 7 standards are
still what "compiler complete" means, and each phase gate measures part of them. **Both accounts take
the next unblocked item from this list; claim it in COORDINATION.md first.** Target: within 1.2x of C
on every measured benchmark without losing anything NOVA has today.

Decisions taken (owner's go-ahead on the roadmap, 2026-12-13): **Phase 0 runs first**, beside the C-01
work already in progress (scripts and CI only, no compiler code); **GPU kernels go through LLVM's own
NVPTX/AMDGPU backends first, MLIR later** (C.2); **CPython 3.12 and newer** for in-process Python (B.3);
**module-variable write rule = option 1** (owner, 2026-12-13: inside a function `x = 5` writes the
top-level `x`, a local needs `let`; unblocks item 1.6). Overflow model (item 3.4): checks always on, the coordinator's decision of 2026-12-21; the owner can override.

**Safety contract, every commit, every phase** (miss one and the push is `WIP:` naming it): 1 fixpoint
gen5 == gen6; 2 gate-off IR byte-identical on every test program; 3 gate-on differential, 0 broken;
4 both memory modes, **FULLRC (default) and `NOVA_NO_FULLRC=1`** (the scripts' `NOVA_T8_FULLRC` is read
by nothing, so earlier "both modes" runs were one mode twice; item 0.4); 5 ASan/UBSan 0 reports;
6 no benchmark over 3% slower or 10% more peak memory (rerun once for noise) <!-- perf-target -->; 7 stdlib, Forge and
PRISM KATs; 8 a golden that fails on the old build and passes on the new; 9 independent review;
10 docs in the same commit.

- **Phase 0, measure honestly** (scripts and CI only)
  - [x] 0.0 Windows built from source in CI (owner, 2026-12-13): `.github/workflows/windows-source.yml`
    runs on every push to `claude/**` and, since 2026-12-14, `master`, where it replaces the two old
    Windows jobs in cross-platform.yml that ran the stale exe (owner left the choice to Claude). Linux builds from the seed and reconverges (gen5 == gen6), then
    cross-emits the compiler's Windows IR; Windows builds `nova.exe` from it with the branch's runtime,
    reconverges natively (w2 == w3), then runs the full regression with that compiler in both memory
    modes (FULLRC and `NOVA_NO_FULLRC=1`), failing on any test FAIL, a failed link, or a test that
    prints FAIL and exits 0. Until now every Windows CI job tested the committed `gen3_test.exe` of
    2026-09-07, and only on master. Checked here: the seed builds this branch to the same fixpoint
    (`fd3f22910c16e97c`) and the cross-emitted IR compiles to a valid Windows COFF object. Effect on
    speed, memory, safety: none on the compiler (CI only). **First run (4c30c4af, run 49115905745):**
    both reconverges pass and Linux-emitted Windows IR == Windows-emitted IR; regression default mode
    3,592 PASS / 0 FAIL; `NOVA_NO_FULLRC=1` 3,586 / 6 FAIL, all six FULLRC-only leak tests (they fail
    the same way on the old compiler; they now skip in that mode). Open: `_kat_perms` prints FAIL and
    exits 0 on Windows (master too); the job now reruns failing tests and prints their output.
    **Second run (61492ac7, run 49123493592):** both modes 3,592 PASS / 0 FAIL (the six leak tests
    now skip in the second mode); the rerun showed `_kat_perms` printing `FAIL readlink tgt=`:
    GitHub's Windows runners allow symlinks, and readlink was unsupported on Windows.
    **Fixed 2026-12-13:** readlink on Windows reads the symlink's reparse point (bounds-checked,
    heap buffer, UTF-16 to UTF-8); the Linux runtime object is byte-identical (checked at -O1), so
    Linux is unaffected. `_kat_perms` now calls `exit(1)` when it fails; negative control (a planted
    mismatch) exits 1. **Sharding (2026-12-13):** the Windows regression ran 33-38 min per mode on
    one runner (2 test workers); it now runs 8 shards per mode, and a new `linux-regression` runs
    the posix suite with the branch's own Linux compiler, 8 shards x 2 modes, failing on wrong
    output too (`NOVA_STRICT_OUTFAIL=1`). A `shard-totals` job fails the run if any shard is
    missing or the shard counts do not add up to the full list (tested with 4 negative controls).
    **Sharded run (bc185e08, run 49127225408): all 35 jobs green.** Windows 3,592 of 3,592 and Linux
    3,571 of 3,571 in both memory modes, shard counts verified; `_kat_perms` passes on Windows
    (readlink fix confirmed). Wall time push to result 15.4 min, and it now covers Linux too; the
    previous unsharded run took 46 min for Windows alone. Slowest shard 6.6 min (Linux).
  - [x] **main's exit code (owner decision 2026-12-13, done):** `fn main() -> int` used to discard its
    return value, so `return 1` from a failing test exited 0 and passed silently. Now an int main's
    return value (explicit or the implicit last expression) is the exit code, as in C, Rust and Zig;
    0..255 pass through, anything else exits 1 (fail closed: POSIX would keep only the low 8 bits).
    A main with no return type still exits 0, and its IR is byte-identical to before. Mechanism: the
    compiler calls `nova_rt_set_main_exit` after main returns and the C `main` returns
    `nova_rt_main_exit_code()` after every carrier is joined (so the write is ordered before the read).
    Cost: two calls once per run, only in programs with an int main; no effect on speed or memory.
    Repo scan (84 int mains): `wasm_stackguard_test` returned `deep(100000)` and now prints it and
    returns 0; 12 KATs return 1 on failure and now really fail (`_kat_azure`, `_kat_testing`,
    `_kat_perms`, `_kat_http_redirect_resolve`, `_kat_str_paren_arg`, `_kat_fresh_generic`,
    `_kat_l7_loop`, `_kat_l7_wrap`, `_kat_l7_var`, `_kat_sort_by_keys`, `_kat_query_import`,
    `_kat_http_cookie_jar`); the `_wasm_exec_cases` return their answer to the wasm host, which is
    unchanged (the native side of that gate compares printed output, not the exit code). No int main
    in forge, prism, std or examples. Spec: docs/LANGUAGE_SPEC.md section 6.
  - [ ] **Finding (2026-12-13):** the tracked `nova-compiler/lib/prism_ui_*.nova` copies (46 files)
    differ from `prism/` sources; any posix suite run overwrites them (it flattens prism into lib).
    The CI result is right (it always copies the newest), but the repo copies are stale.
  - [x] Test loop (owner, 2026-12-13): `tools/nova_sweep.py` runs safety-contract checks 2-4 with a
    quick tier (48 programs, after each change) and a full tier (once per push), all cores, a
    cgroup-aware memory guard, and a cache that skips only steps whose inputs are byte-identical
    (usage and limits in COORDINATION.md, "Test loop on Linux"). Proven: swapping base and candidate
    turns it red; each cache input change re-did exactly the dependent steps. **Finding:** every
    earlier Linux sweep (hand-run or tool) compiled without a forge/prism/std install, so about 1,150
    programs failed to compile on both builds and were never checked; the tool now builds the install
    the CI harnesses use. Times: hand sweep 32.7 min, tool 24.0 min (same coverage); with full
    coverage 39.5 min from an empty cache; rerun times next.
  - [ ] Gate-on problems found once forge tests compiled (4c30c4af vs pre-branch, tags on only; tags
    off is identical on all 4,478 programs): `_forge_readiness` BROKEN; `_exf_forge`,
    `forge_2sat_test`, `forge_omap_test` BOTHWRONG-WORSE. Must be fixed before the flip (1.8).
    2026-12-14 (C01 §8.74): all four print the same tags on and off at the flip.
  - [x] 0.1 bench gate fails on a wrong checksum or a 0 ms result (done 2026-12-13). Every bench
    prints `check=<exact answer>` and `bench/expected.txt` holds the answers, worked out in Python.
    `bench/bench_gate.py` (and `run_bench.ps1`, same rules) fails a compile/link/run failure, a
    missing or wrong check, a bench without an answer or an answer without a bench, and a fastest
    run of 0 ms; it reports attempted == total. CI: step "Bench gate" in `windows-source.yml`,
    both memory modes. `matmul_64` now multiplies two non-uniform 64x64 matrices 200 times (one
    product of all-ones matrices was 0 ms and could not see a wrong kernel); `fib_recursive` is
    fib(34) (fib(30) took 1-2 ms); `float_array_sum` checks the exact sum instead of `> 1.0`.
    Negative controls, each caught: wrong answer, 0 ms, no BENCH line, missing program, and a wrong
    expected value in the CI step. Times on this machine, fastest of 3, both modes: 11-65 ms.
    Older history.jsonl records of `fib_recursive` and `matmul_64` measured smaller work.
    Slowdown half (2026-12-13): `bench/instr_gate.py` runs each bench once under valgrind
    (cachegrind, no cache simulation) built by the commit before the push and by the push, and
    fails above 1.10x the base's instructions (spread run to run ~0.1%; wall time on shared
    runners varies more than 10%). The new answer must equal expected.txt; a base that answers
    wrong under valgrind is reported, not compared, and at least one bench must be compared. CI
    step "Slowdown gate", both memory modes; it warns and passes when the base cannot be built.
    Negative control: a planted loop in `nova_rt_int_to_str` (dict_set_100k 1.14x) fails it. The
    step was run locally against 74998c8e (passed, 5 compared); its first CI run is the check of
    the wiring. Building it found Fix 3 under 0.3 below (ints read as text at low addresses).
  - [x] 0.2 the 9 study benchmarks against C, Rust and Go as a CI job (first green run 2026-12-14,
    run 49150597652 on 358a15dc; its job summary is the number to cite: fib 1.18x, list<float> 1.62x,
    untyped float 342x and 11.5 GB, dict 1.38x, strcat 1418x, structs 57x, generic add wrong, chan
    5.1x, spawn 8.4x of the fastest of C, Rust and Go)
    Wired 2026-12-14: `NOVA_DESIGN/nova_vs_languages_bench/ci_bench.py` and CI job
    `cross-language-bench` (needs linux-seed's compiler). Builds C (clang -O2), Rust (rustc -O),
    Go and NOVA, runs each 3 times, records best wall time and that process's own peak RSS (pidfd
    wait, so the time is exact), and writes the table to the job summary and a JSON artifact kept
    30 days. Fails on any build/run error, C/Rust/Go disagreeing, NOVA printing another answer
    (unless known_wrong: the generic add() row, C-23), a known_wrong row turning right, or a program
    past 12 GB (killed, so a leak cannot take the runner down). Timing is recorded, not gated.
    C/Rust/Go strcat now take the count as an argument so every language does the same 50k.
    Local run with today's compiler (best of 3, NOVA / fastest): fib 1.04x; list<float> sum 1.58x;
    untyped float sum 352x and 11.4 GB; dict 0.91x (NOVA fastest); string append 50k 687x and
    1.77 GB; structs 46x and 919 MB; generic wrong answer; channel 4.5x; spawn 14x. Negative
    controls: a 500 MB cap kills the untyped row; unmarking generic fails the run. Tick after the
    first green CI run. Effect on the compiler, speed, memory: none (CI only).
  - [x] 0.3 correctness suite (2026-12-13): `nova-compiler/test_programs/correctness/`, 33 cases
    in `MANIFEST.txt` (name, kind, status, note), run by `run_correctness.py`. Kinds: `out` (stdout
    equals name.out), `err` (rejected, or stops with status 1..127; a signal or timeout is a crash;
    an optional name.errre must match the message, and a pass row must have one), `ir` (the LLVM
    IR must not match name.irbad). An xfail row that starts passing fails the suite, so a fix flips
    its row in the same commit. Today: 3 pass, 30 xfail, each failing for the reason in its note:
    the 5 probes, generic add (prints a heap address), all 9 closure HOFs segfault, dict_clear,
    flatten_all/once, format spec segfault, 3 regex group cases, the 256-byte TOML section,
    `??` and `?.` evaluate twice, @comptime unknown name, unknown field via an untyped param,
    defers run at break and again at exit, list_get declared readonly, math declared readnone.
    Already fixed: unknown field on a typed value (E1007) and a parse error in an imported module
    (E0001); pmap's small case is correct. Negative controls, each caught: a pass row that fails,
    an xfail row that passes, a missing case file, a pass err row without .errre, a wrong .errre,
    a wrong .out. CI: step "Correctness suite" in both memory modes. The 5 study bugs that needed a
    harness have rows since 2026-12-14 (Harnesses, below); tick [x] with the first green CI run.
    Fix 1 (2026-12-13): the closure builtins. 14 runtime functions cast the closure record to a
    function pointer and jumped into the heap: the study's 9 (partition, flat_map, reduce,
    zip_with, scan, min_by, max_by, sum_by, index_where) plus list_for_each, list_map_indexed,
    list_group_by, dict_filter and dict_map_values, found by searching for the same cast. All now
    call through `nova_clo1`/`nova_clo2` (slot 0 is the code, the record is the first argument),
    test predicates with `nova_cb_truth`, read int keys with `nova_uniform_to_int` and pass a made
    index as `nova_int_to_uniform`, so they are right with tags off and on. 15 rows pass (6 new,
    one passes a named fn). Suite now 39 cases: 18 pass, 21 xfail. Checks: ASan+UBSan clean on all
    15, tags-on run passes them too, nearest-programs sweep (145) SWEEP PASS, compiler rebuild
    byte-identical (2d9fdc5e6248e77a). Speed and memory: one extra load per callback, as map does.
    Fix 2 (2026-12-13), four runtime bugs: `dict_clear` now releases every key and value and
    resets the hash index (it kept the index, so old keys were still found); `list_flatten_all`
    and `list_flatten_once` share `nova_flatten_into`, which tests the memory tag (the old
    `(val & 7) == 3` never held for a list, so nothing flattened) and stops with an error past
    10,000 levels (a list that holds itself); `format()` and interpolation specs share one
    formatter, `nova_format_value` (format() had its own copy that read an int as a string and
    crashed on `{:>5}`, printed a float under `{}` as its box address and `{:.3}` as nothing;
    `{:s}` of a non-string now prints str() of it); the TOML parser's section and key buffers
    are sized from its line buffer (a 1000-char section overflowed 256 bytes of stack). Suite:
    23 pass, 16 xfail. ASan+UBSan clean, nearest-programs sweeps pass (82 and 152 programs),
    compiler rebuild byte-identical. Speed and memory: unchanged (dict_clear now frees memory it
    used to leak). Still open: the TOML parser reads lines of up to 1023 bytes, so a longer line
    is split in two; a missing format argument prints 0; neither is an error yet (Phase 3).
    Fix 3 (2026-12-13), found by the 0.1 instruction gate: with tags off, an `any` int whose value
    equals the address of a runtime string table was read AS that string. The small-int text cache
    (`str(0)`..`str(9999)`) was a static table in .bss; a non-PIE build loads the image at
    0x400000 and valgrind at 0x108000, so ordinary sums land on it (3000 dict values summed printed
    587 for 4873056; dict_set_100k's bench total was 723 under valgrind instead of 9999900000).
    The table now lives in the object area, which is reserved high on purpose, like every other
    heap string; its fill runs once even when two threads get there together. The string pool next
    to it was never allocated from (no caller of its allocator), so it is removed, with its
    membership test on the find_tag, rc_inc and rc_dec paths. New row `int_low_address` (linked
    `-no-pie` on Linux through the runner's new `name.link` file) fails on the old runtime and
    passes now. Suite: 24 pass, 16 xfail, in all three modes. Checks: compiler rebuild
    byte-identical (2d9fdc5e6248e77a), probes clean under ASan, 8 processes racing the first
    `str()` on 8 carriers 20 times all right. Speed: find_tag, rc_inc and rc_dec drop one range
    test each. Memory: the 400 KB of unused pool tables in .bss are gone; the 160 KB cache is
    allocated on first `str()` of a small int instead of sitting in .bss. Still open: an image
    literal handed back by NOVA_LIT when interning fails under OOM (documented there).
    Harnesses (2026-12-14): `run_correctness.py` takes sidecars for bugs that only show under a
    tool, Linux only (elsewhere SKIP, never a pass): `name.sanitize` (address or thread, plus a
    regex a report must match, so another bug's report cannot decide the row), `name.runtime`
    (extra C flags for that row's runtime build), `name.preload.c` (an LD_PRELOAD shim that makes
    an OS service fail) and `name.setup` (one command run in the work dir first; tls_verify makes a
    throwaway certificate with it, so no key is committed). A sidecar that cannot be built or run
    is a FAIL even on an xfail row, so a missing tool never passes as the known bug. In
    tags-off runs (NOVA_EMIT_TAGS=0; tags are on by default since roadmap 1.8) every runtime the
    script builds gets -DNOVA_TAGS_ACTIVE=0.
    Rows: `pmap_race` xfail (ThreadSanitizer, 9 reports in nova_pmap_worker on 3 of 3 runs;
    setting the multithreaded flag alone left 9, from the stats counters and find_tag, so 5.1 must
    cover those); `drop_resurrect` xfail (stops with "not a struct" after the drop stored self;
    4.6); `tls_verify` xfail (OpenSSL tls_connect connects to a self-signed NOVA server; the
    Windows build verifies; Phase 6 gate); `escape_alias_swap` pass under ASan (guards 4.4: with
    both uncounted inserts restored it prints `CCCCCC=6 D=1 D=1=0 =0`, so the row catches it);
    `secure_random_fallback` (with /dev/urandom and getrandom failing, random_bytes and uuid4
    filled bytes from rand() and exited 0). Fix 4, same day: `nova_secure_random_bytes` is now the
    one OS random read, fails closed with a panic like os_random always did (os_random now calls
    it, so the two copies are one), and checks CryptGenRandom's result on Windows; the row passes.
    Fix 5, same day, found by sweeping the random builtins' callers: `dir_walk` kept 256 x 4 KB
    pending paths in a stack array (1 MB), so every call overflowed a task's stack
    (test_crypto_stdlib stopped there, in both modes, since before this branch); it also dropped
    directories past the 256th pending one and cut paths at 4095 bytes, and stat() followed a
    link to a parent forever. Now a heap stack that grows, lstat (Windows: reparse points) so
    links are listed but not entered, and an allocation failure is an error, never a short list.
    Row `dir_walk_tree` (300 wide, 40 deep, a link to the root: 644 entries) stops with "stack
    overflow" on the old runtime and passes now; ASan clean. The wasm shim gained an `lstat` stub.
    Fix 6, same day, from the red CI run on 149c4722 (windows-subgates `_wasm_exec_gate`: wx_heap
    native 136, wasm 135): Fix 3 moved the small-int str cache into the object area, which wasm
    places below 64 KB, and `nova_is_readable_str` rejects everything below 64 KB before its exact
    cache test, so str(0..9999) was "" in every wasm program. The cache test now runs first (it
    is exact: inside the table and the magic in front). All 6 wasm cases match native locally.
    Native: unchanged (the cache is high there). Suite: 57 cases, 45 pass, 12 xfail (66, 54, 12 with the 0.8 fuzzer rows), in all three
    modes. Speed: unchanged (same reads). Memory: dir_walk no longer puts 1 MB on the stack.
    Safety: no token, key or UUID is ever built from rand().
  - [x] 0.4 two-mode regression really runs two modes (`NOVA_NO_FULLRC=1`): `nova_ci.ps1` stage 3,
    `_forge_ci.ps1`, and `cross-platform.yml`'s `windows-fullrc` and `posix-fullrc` now set
    `NOVA_NO_FULLRC=1` (2026-12-13). Before, they set `NOVA_T8_FULLRC`, which no compiler reads (the
    committed `gen3_test.exe` does not contain the string; it and the seed both read `NOVA_NO_FULLRC`),
    so every "both modes" run was the default mode twice. `windows-source.yml` already runs the real
    second mode on branches. Still open: (a) the compiler's own .ll cache (`nova_compiler.nova` around
    line 32438, C-18) is not bypassed by `NOVA_NO_FULLRC` or `NOVA_EMIT_TAGS`, so outside the
    regression (which sets `NOVA_NO_CACHE=1`) a cached .ll from the other mode can be served; a
    compiler change, so it goes through the full gates; (b) done 2026-12-14: the 12 one-off `_iterNN_gate.ps1`, `_s1_rtti_gate.ps1` and `_s2_gate.ps1`
    scripts start in `NOVA_NO_FULLRC=1` and clear it for their FULLRC pass; no script sets the dead
    variable now, and `NOVA_COMMANDS.md` describes the fix instead of an open defect.
    `master`'s CI has never run the second mode, so these jobs may turn red when this branch merges;
    the branch run of `windows-source.yml` shows the Windows answer first.
    (a) done 2026-12-14: `nova_compile_file` reuses a .ll only when its sidecar `<out>.key` matches
    `nova_cache_key`: the compiler binary's path and mtime, the target, and the values of the 23
    NOVA_* variables that can change the .ll (before, 4 of them bypassed the cache and the other 19,
    NOVA_NO_FULLRC and NOVA_EMIT_TAGS among them, were ignored; a compiler upgrade was ignored too).
    The key is cleared before the .ll is replaced and written after it. `tools/check_cache_key.py`
    fails when the compiler reads a NOVA_* variable that is neither keyed nor listed as naming only
    files or tools, and, given a compiler, checks that a tags-on or NOVA_NO_FULLRC rebuild after a
    default build equals a cache-off build and that a repeat is served from the cache. CI step
    "Build cache key". Negative controls: the previous compiler fails all 4 dynamic checks; a
    dropped key name fails the static check. Effect: one small `.key` file beside each cached .ll;
    no change to emitted IR, speed or memory.
  - [x] 0.5 `NOVA_TAGS_ACTIVE` becomes `#ifndef` so `-D` works (2026-12-13): `-DNOVA_TAGS_ACTIVE=1`
    now builds the gate-on runtime; the default stays 0. Proven: the runtime object is byte-identical
    to the old one at -O1 and -O2, and the `-D` build is byte-identical to the hand-edited gate-on
    copy used for every earlier sweep. Effect on speed, memory, safety: none (same machine code).
  - [x] 0.6 PRISM KATs and the main nova_ci sub-gates in GitHub CI on Linux (waits on 0.4)
    Prism half done 2026-12-14: `tools/run_kat_dir.py` discovers every `prism/kat/_kat_*.nova`
    (134), builds each against a scratch NOVA_HOME with forge/ and prism/ flattened into lib/ and
    std/ copied (as posix_full_suite.sh arranges), runs it with a 60 s timeout, and fails on a
    non-zero exit, a line starting with FAIL, an empty KAT set, or attempted != found. 81 of the
    134 have no copy in test_programs, so no Linux job ran them before. CI step "Prism KATs on
    Linux", both memory modes. Locally: 134 of 134 pass in both modes. Negative controls: a KAT
    printing FAIL, one exiting 3, and an empty directory each fail it.
    Sub-gate half wired 2026-12-14: the sub-gates are PowerShell written for Windows, so they run in
    a new Windows job `windows-subgates` (3 shards) with the from-source compiler, not on Linux.
    `_ci_subgates.ps1` reads the gate list from nova_ci.ps1 itself (40 gates; the fixpoint and the
    full suite are already their own jobs), runs one at a time as a child pwsh with a 20 min kill,
    and fails on a non-zero exit, a timeout, a SKIP line not listed in `_ci_subgates_skip.txt` with
    its reason, fewer than 30 gates found, or attempted != selected. Tick once its first run is green.
    First run: 37 of 40 passed. It caught 3 real breaks nobody had seen: (1) the wasm runtime no
    longer compiled (the 0.7 exit-code fix used WIFSIGNALED/WTERMSIG, which the wasm shim did not
    define; both added to nova_runtime_wasm.c with glibc's encoding), which failed both wasm gates;
    (2) `_neg_type_tests.ps1` read `_mtrue_repro.nova`, which was never committed (recreated; it
    gives exactly the one expected error). Passing gates now print their output, folded, in the log.
    Effect on the compiler, speed, memory: none (CI only).
  - [x] 0.7 a failed link exits non-zero; `nova run` finds the runtime on Linux (2026-12-13). Two
    bugs made `nova run` on Linux always exit 0: it launched the program as `".\x.exe"` (a Windows
    path, so the shell could not find it), and POSIX `system()` returned the raw wait status (exit 3
    came back as 768, which `exit()` truncated to 0). Fixed: one helper `nova_run_exe_cmd` builds the
    launch command for each OS (quoted, `./` added only for a bare name) and replaces four copies of
    the Windows-only code in `run`, coverage, `bench`, `debug` and `repl`, plus `nova test`; the
    runtime's `system()` now decodes the wait status (exit code, or 128 + signal), so it means the same
    on every OS. The runtime was already found on Linux (exe-relative). A failed link already exited 1
    in `run` and `build`; now proven. New CI step "Toolchain exit codes on Linux" in
    `windows-source.yml` (run returns 3 -> 3, failing test -> 1, failed link -> 1 for run and build);
    negative control: the previous build fails it. New `_kat_system_exit` (in the orphan manifest).
    Still Windows-only, left for 7.1: `watch`, and the `cmd /c set X=1` wrapper that `cov` and `debug`
    use to compile. Speed, memory, safety: no effect on compiled programs; `system()` results on
    Linux and macOS change from wait status to exit code (a test of `!= 0` is unaffected).
  - [~] 0.8 compiler fuzzing, nightly (2026-12-14): design committed first,
    [`FUZZ_0_8_DESIGN.md`](FUZZ_0_8_DESIGN.md). Csmith-style generated programs, but the generator is
    also the oracle (it evaluates its own AST with NOVA's int rules), so a bug all builds share is
    still caught; six builds (new/previous x tags off/on x -O0/-O2); AST-level shrinking; mutation of
    real tests under ASan; nightly job that never blocks. Landed: `tools/fuzz/nova_gen.py`,
    `nova_fuzz.py`, `known.txt`, `.github/workflows/fuzz-nightly.yml` (cron fires once on master;
    on this branch a push to the fuzz files runs an 8-minute smoke pass). Local: 15 programs/s on 4
    cores (two 150-minute shards a night is about 1.1M a week). Findings so far:
    (a) WRONG ANSWER, fixed: statements after `break`/`continue`/`return` in a block were kept in
    `ir_insts` and prepended to the next block (endif, loop exit), so they ran on the path that did
    NOT jump (`ir_finish_block`/`ir_start_block` now drop them; `correctness/dead_after_jump`, fails
    on the old build, passes on the new; a scratch build that logs every dropped instruction found 0 drops
    over the compiler and all 4,543 test programs; rerun in both tag modes, it flagged only the new
    golden `dead_after_jump`, so no other program's IR changes). (b) `extern` declared twice reaches LLVM twice: `correctness/dup_extern`
    (fixed 2026-12-14, see (i)). (c) tags-on `list_reduce` gave a wrong sum: not the closure but its seed, an odd int read as a tag; fixed 2026-12-14 in Phase 1, see C01 §8.23. The shrinker had kept a program that does not compile, because a failed compile left the previous `.ll` in place; `compile_ll` now deletes it first and treats any nonzero exit as a failure.
    (d) The first CI smoke run lost a shard: a mutated test ran away and the runner shut down. The
    fuzzer now gives every child a 256 MiB output cap (RLIMIT_FSIZE, output read back from files,
    1 MiB tail), a 3 GiB address cap, and under ASan hard_rss_limit_mb=2048 with
    allocator_may_return_null (running out of memory is the program's own error, not a finding).
    Capping showed (e) WRONG BEHAVIOUR, fixed: the runtime reserved a fixed 16 GiB of address
    space, so under any `ulimit -v` below that every program segfaulted and the compiler printed its
    usage and exited 0; `nova_oa_reserve` now halves down to 64 MiB (`correctness/memcap_start`,
    1 GiB cap, crashes old, passes new). (f) WRONG ANSWER, fixed: `range(n)` and `a..b` returned an
    empty list above n = 1e8 or on allocation failure, so `for i in range(400000000)` ran zero
    times and printed 0; `range_step` used `i += step`, which overflows (C UB, an endless loop in
    practice) near the int64 limits. All three now share `nova_range_count` (exact, unsigned) and
    `nova_range_list`, which panics when the list cannot be held (`range_edges`, Python-exact at the
    limits and 1e8+1 elements; `range_huge`, a clear error under a 2 GiB cap; both fail old, pass new
    in default, NO_FULLRC and gate-on; ASan/UBSan clean). Speed, memory: unchanged for ranges that
    fit; the list itself is roadmap 2.8 (counted loop, no allocation). Fixpoint unchanged
    (c9664d576091a456, the compiler's IR does not depend on the runtime). CI for a54a5548
    (49171388052) green on every job. (g) COMPILER RUNAWAY, fixed: the next smoke run (no runner
    lost this time) found a line swap in `_enum_float_payload_test` that made the compiler eat all
    memory: in a constructor pattern `Name(... "a" + n ...)` the field loop failed `expect(",")`,
    resynced to a statement start, parsed nothing there and looped forever, pushing an error each
    turn. The loop now stops when a turn makes no progress, and `syntax_error` stops reporting after
    100 errors and returns the EOF position, so no other parse loop can run away the same way
    (`correctness/ctor_pattern_runaway`: old segfaults under a 2 GiB cap, new rejects it with
    "expected ','"). The correctness runner now compiles under a 4 GiB address cap on Linux.
    Fixpoint 6b5317d5b22ae928. (h) TWO CRASHES IN `match`, fixed (found probing (g)): a statement on
    the line after `match s` at the same indent became the match's only arm (`print("after")` parses
    as a constructor pattern with a block body), so the program compiled and segfaulted; `receive`
    had the same flaw and hung forever. Arms must now be indented past the start of the line holding the
    keyword (one helper, `arms_end`, for both; a first try measured from the keyword itself rejected
    `_ => match n % 3`, which the sweep caught), so these report "match/receive has no arms". And a constructor pattern
    against an int, float, bool, string, range, list or dict is now a type error for ANY name: it was
    checked only for enum variants the checker had registered, so `Foo(x)` on an int compiled and
    segfaulted reading a tag from the int. Rows `match_no_arms`, `receive_no_arms`,
    `match_ctor_on_int` (old crash or hang, new rejects). Fixpoint caca0032f1430c5c. Speed and
    memory: no change (parse and type-check only). (i) `extern` declared twice in one file is now
    the NOVA error "duplicate extern declaration: 'x' was already declared on line N" (type checker,
    beside the duplicate-function check); `dup_extern` flips xfail to pass and its line leaves
    `tools/fuzz/known.txt`, so a regression shows as new. The fuzzer also counts ASan's own
    "failed to allocate" (shadow memory exhausted by a mutant spawning thousands of tasks) as a
    tool error, like its out-of-memory cases. CI for a3529a4e green (windows-source 49177664329); the fuzz
    run on it (49177664428) is the first clean one: 9,425 generated programs and 2,020 mutants, no
    finding beyond the known gate-on class. Phase 0 now waits only on a week of nightly runs, which
    start once the workflow is on master (the cron runs from the default branch).
    (j) Mutation finding, nightly run 49220300820 (2026-12-14): `safemathx.nova` with its `ok(result)`
    line deleted made `safe_add` fall off its end, which returns 0; `unwrap` then read `r->tag` through
    NULL (UBSan "member access within null pointer of type 'struct NovaResult'"). Runtime fixed now:
    the 7 Result/Option accessors that extract or transform (`unwrap/unwrap_err/result_tag/
    result_map/map_err/and_then/or_else`) go through `nova_result_need`, which turns handle 0 into
    a named panic ("unwrap called on a missing value"); one predictable branch, no lookup. The 4
    predicates (`is_ok/is_err/is_some/is_none`) answer false for a missing value instead, because
    the compiler declares them readonly (CI's IR-attribute check caught the first version, which
    made them panic: LLVM then infers readwrite, and a readonly call may be merged or dropped). Root
    cause is a language gap and is tracked as roadmap 3.10: a function that returns a value on
    some paths can end without one, and the caller silently gets 0 (`fn f(a: int) -> int` with
    only `if a > 0: return 1` prints 0 for f(-1)).
    CI for a027e93a (run 49162817034) green on all 30 jobs, so 0.3, 0.4 and 0.6 are ticked.
  - Gate: a planted wrong checksum and a planted 10% slowdown each turn CI red. 2026-12-14:
    `bench/gate_selftest.py` proves it on every push (CI step "Phase 0 gate self-test", linux-seed
    job): it plants a checksum one off (bench gate must FAIL, the right value must PASS) and a
    runtime whose constructor burns +15% of the bench's instructions (slowdown gate must FAIL at
    ratio 1.10-1.25, base vs base must PASS). Local run PASSED (ratio 1.150). The non-FULLRC mode
    is in every gate's log and the correctness suite runs on every push. [x] MET on CI run
    49167969206 (1ca3f8d5, every job green; self-test: plant caught at ratio 1.150, controls pass).
    Phase 0 now waits only on 0.8's week of nightly runs. 2026-12-14: the owner chose to merge; master
    is 246a4f3f (merge of this branch), so the nightly cron runs from tonight. Phase 1 started.
- **Phase 1, finish C-01: exact tags everywhere** (branch `claude/c01-gap2-untag-pass`, decision T)
  - [x] 1.1 true/false tagged values (C01 §8.21-8.22): pushed 2026-12-13; two independent reviews and a re-review; the missing `nova_ci.ps1` run is now CI's full regression in both memory modes plus the nova_ci sub-gates, green on a3529a4e (run 49177664329), 2026-12-14
  - [x] 1.2 land §8.15-8.21 with the null edge fixed: same evidence as 1.1
  - [x] 1.3 container egress: int list items, struct fields, dict values read back typed (2026-12-14: CI green on b25a89e1, both workflows; merged to master as 83118496)
    2026-12-14 (C01 §8.40-8.43, batch 3 of parallel helpers): list_remove's result typed int and a
    bool in ok/err/some tagged (§8.40); a first int return beside a later dynamic return, is_null
    of a shared 0, dynamic / and % edge answers (§8.41); ptr_read typed int and try_send's value
    tagged (§8.42); a boxed false is falsy (§8.43, found by CI: 11 Prism KATs broke after §8.35c
    boxed bools; the Prism KAT dir is now part of every helper's local check). The census list
    of real 1.3 programs is empty; what still differs tags on vs off is timing/random noise
    (_csprng, _f31_scalar, _green_rb2, _green_sl2, _kat_peer_addr, _stk_diag, _test_fn_ptr,
    forge_csrf_test, mt_supervisor_test, parallel_test, prof_test, sys_test, test_crypto_stdlib,
    _bench_dispatch's timing line). 1.3 closes when CI is green on this head.
    2026-12-14 (C01 §8.34-8.39, six parallel helpers in two batches, merged one at a time): the
    dyn-dispatch hash typed raw (§8.34); int dict-literal keys, imported extern return types,
    field reads with disagreeing owners (§8.35); assert_eq with a typed side, sized-int extern
    returns, yield of a typed int (§8.36); floats boxed at return/struct/tensor edges and S4.2 loop
    versioning no longer types a function float (§8.37); bytes b[i], slot types settling past three
    rounds, u8()..i64(), imported `-> any` (§8.38); closure and handle params, erased struct ints
    in show (§8.39). 13 new goldens; combined fixpoint a1a81489c39ecfeb.
    What is left of 1.3 (census on the combined build): 58 of the 81 now match; of the 23 still
    differing, 13 are timing/random noise; ~10 real: _kat_anomaly_scorer, _kat_aws_sqs,
    _kat_event_bus, forge_intmatrix_test, list_dict_ops_test, phase75_ffi_test (ptr_read family),
    triex, try_chan_test, validate, and _green_sl2 (to confirm as noise).
    2026-12-14 (C01 §8.33): an imported function's return kind came from its first return, so
    mixed returns (int then string, shared then int, int list then shared list) split one value
    into two forms with tags on (std defaultdict, siphash, ternarytree). Fixpoint 7b9fb4b17912687a.
    What is left of 1.3 (census, newest build): 81 programs differ tags on vs off, about 12 of
    them noise; the ~69 real ones fall in about 15 causes (Forge HTTP ~20, trait method dispatch 6,
    assert_eq int compare 5, generators 5, floats returned shared 5, bytes/hex 4, u8/u16 4, rtti 2,
    ~15 singles). List: /tmp/work/cen/diff6.txt (local only).
    2026-12-14 (C01 §8.30-8.32): `abs` of a typed int calls a new raw `nova_rt_abs_i` (the generic
    one decoded an odd raw int as a tag); `call_by_name` now carries a per-function ABI word, so
    each argument reaches the callee in the form it reads and the result comes back as a shared
    value (also fixes bool and float results with tags off); eight list and dict builtins decode
    tagged elements (`join` printed "3-5-7" for [1, 2, 3]). Three new goldens; fixpoint
    a4d36f147671a1e5.
    2026-12-14 (C01 §8.28, §8.29): a typed float beside a shared value in a dynamic compare is
    boxed, and a typed int argument of a dynamic min/max is tagged (49 more census programs match);
    `~x` now has a type rule (int) and decodes a shared operand, which fixes imported functions
    such as `inet_checksum` coming back halved and the Forge crypto tests (13 more match).
    Remaining census list: `/tmp/work/cen/still4.txt` minus `fixed5.txt` (local only).
    2026-12-14 (C01 §8.27): with tags on, a computed float whose low bit is 1 (about half of them)
    was read as a tagged int on its way into a float parameter, field or slot (3.0 printed as
    1.86e-154). Those places now use `nova_rt_unbox_float`, which never decodes a tag. 141 of the
    379 census programs that differed now match; fixpoint 5c8a3bb794f2e8aa.
    2026-12-14 (C01 §8.26): with tags on, a crashed process reported exit status 0 to its monitor
    (the runtime wrote the raw number into the channel at six places). Fixed with
    `nova_int_to_uniform`; 14 supervision and crash-isolation programs now pass with tags on.
    Open from it: `forge_recover_test` with tags on, a good request in the concurrent serve path
    gets 401 (it hung before, so this was hidden).
    2026-12-14 (C01 §8.25): with tags on, `f() else 43` gave 21 and `find_user(1)?.age ?? -1` gave 15
    for 31. `unwrap_or`'s default joins the tagged-argument list, and a field read through a receiver
    of unknown type is typed by its declaring types when they all agree (the 3.6 guard already
    proves the receiver is one of them). Golden 35 -> 40 checks; fixpoint 8b000285cf3ace40.
    2026-12-14 (C01 §8.24): with tags on, `to_json` printed a struct's int field 7 as 3. Four builtin
    positions with a bare type variable were missing from the tagged-argument list (`json_stringify`,
    `json_stringify_pretty`, `copy`, `get`'s default; found by calling all 28 with an odd int in both
    modes), and the runtime JSON writer read a raw int field through `any` as a uniform value. Both
    fixed; golden `c01_tvar_param_golden` 27 -> 35 checks.
    2026-12-14 (wrong answers fixed on the way, C01 §8.23): 21 builtin parameters registered as a
    bare type variable (fold seeds of `list_reduce`/`list_scan`/`reduce` and friends, fill values,
    dict value needles, `dict_get_or`'s default, set members, `hash`) now get a tagged int with
    tags on (`ir_builtin_tvar_param`); before, an odd seed read as a tag (`list_reduce([1, 2], 7,
    add)` gave 6). And ten value searches (`dict_has_value`, `list_index_of_val`, ...) compared stored
    bits, so in every build an equal string built separately was not found; they use `nova_rt_eq`
    now. Golden `c01_tvar_param_golden` (27 checks; old build fails 5 gate off, segfaults gate on).
    Fixpoint c1cde51774e4b5d0; gate-off IR identical; sweeps: 125 programs (compiler part) and 53
    (runtime part), 0 worse, 6 fixed with tags on; ASan/UBSan clean.
  - [ ] 1.4 runtime higher-order egress: map, filter, reduce hand closures decoded values
    2026-12-14 (C01 §8.44): done locally, waits on CI. Bool-declared callback params decoded at the
    trampoline; callback results tested with `if` truth; keys compared by kind (strings by content,
    floats by value); one stable key sort and one min/max-by body replace the copies. Golden
    c01_hof_egress_golden 18 checks (old build fails 10 in every mode).
  - [ ] 1.5 remaining consumer edges (builtins taking a raw int position)
    2026-12-14 (C01 §8.47-8.49): done locally, waits on CI. Consumer-edge inventory: extern C int
    params decoded and declared (§8.49, golden c01_consumer_edges 370 checks); float maths builtins
    take float args and floor/ceil saturate inline (§8.47, golden 27); signed float exponents lex as
    one number, 48 void builtins return int64_t 0, weak_alive is bool (§8.48, goldens 14/17/5).
    Batch 6 also: builtin result kinds come from the type registration (§8.51; 85 bool builtins
    print true/false instead of 1/0, tools/check_builtin_kinds.py in CI; int(float) saturates like
    Rust) and ints reach float params as floats, `**` by both operands' kinds (§8.52).
    Batch 7: bool-typed places and `bool(x)` (§8.53), float/any annotations convert and int-keyed
    dict literals type-check (§8.54), unknown methods and conflicting externs are compile errors
    E1016/E1017 and handle builtins check their handle (§8.55); parse_float_safe boxes its float
    (§8.56, found by CI).
    Batch 8: a const is evaluated once (§8.57); a bool in a uniform slot is its bool box in both
    modes, so it prints true/false everywhere and type_of says "bool" (§8.58); struct literals are
    type-checked, missing/duplicate fields are E1018, f32 and float module/param stores convert an
    int (§8.59). Six benchmarks measured identical old vs new.
    Batch 9: bool struct fields read as bools, `sorted` returns a new list (`sort` stays in place),
    float folds removed, trampoline int params decode a box with tags off (§8.60); serializers
    (msgpack, cbor, bson, ubjson, plist, yaml, edn, influx, otel, sqlite and more) write their
    format's own boolean and decode a bool (§8.61). CI on batch 8 found two tests encoding the old
    bool-is-int output (_s30_eval_check, _kat_testing_debug_web); updated.
    Batch 10: an @opaque handle is an int at the C boundary, fixing every forge_db/forge_orm
    program over SQLite that crashed with tags on (§8.62, unblocks 1.8); bare unit-variant and
    or-patterns test the tag, nan/inf print bare, is_* fold to bool (§8.63); call_by_name params
    right with tags off, weak registry walk under its lock, collection handles free their buffers
    (§8.64). CI's POSIX suites now rebuild the compiler from the branch source before testing
    (they tested the checked-in seed, so behaviour changes showed only after a seed refresh).
    Batch 11: JSON writes NaN/infinity as null and a negative NaN prints `nan`; a cookie flag that
    is false is left out (§8.65; `0 == null` waits on the owner: null and 0 share a representation
    with tags off); by-value C structs follow the C ABI when registers run out and on Win64,
    raw-address builtins decode shared arguments, a panicking forge_db transaction rolls back
    before its connection returns to the pool (§8.66); generic struct types carry their type
    arguments, so each use gets its own T and a wrong type through a generic field is rejected;
    deferred errors name the right function (§8.67).
    Batch 12: the whole POSIX suite passes with tags on in both memory modes (was 3573/3576):
    dict key builtins tag an int key, a param reached only from lambdas holds tagged values,
    hot_call decodes and tags (§8.68); collection and buffer handles are dropped, weak_upgrade
    takes a count (§8.69); Option<X> annotations mean an option, generic enums parse and type-check
    per use (§8.70). Merged with the second worker's regex and TLS runtime work.
    Batch 13: key-list dict builtins (remove_keys, has_all_keys, min/max_key, sorted_desc) use the
    dict's own key test; Option, Result and payload-less variants print as Some(3)/None/Ok(5);
    collection block sizes are checked; format buffers are released (§8.71). Roadmap 1.8: tags are
    on by default in compiler and runtime, seeds regenerated (§8.74). Fixpoint (tags on)
    485e752d7fbaac1b; whole POSIX suite 3576/3576 normal, leak-checking and tags off.
    Batch 14: bare unit variants are values, hygienic generated names (§8.72); imported generics per
    call, typed positional scalar payloads (§8.73); Result/Option boxes released after their last read,
    462 MB -> 11 MB on the try-loop rows (§8.75); C-ABI narrow ints with tags on (§8.74a).
    Batch 15: a local bound to a container element holds a count when a release can reach it (§8.76,
    a wrong answer under FULLRC; self-compile +8%, accepted for correctness, two faster rules listed);
    builtins are function values, generated code always reaches the builtin (§8.77); module-qualified
    constructors, E1012 for a function defined twice, generic let-lambdas (§8.78). Merged with master
    647c300a. Fixpoint (tags on) 2864a7ede17ad338; whole POSIX suite 3576/3576 normal, leak-checking
    and tags off.
    Batch 16 (on the branch, CI: Windows correctness failed only on range_huge, fixed in bb44133d):
    roadmap 1.9, the object test answers from the tag bit and header, dyn -45% instructions,
    self-compile 20.0 -> 15.7 s (§8.79); fuzz findings, run-time struct test on non-structs (§8.80);
    roadmap 2.8 counted range loops and 2.5 inline / % (§8.81); roadmap 2.1/2.2 checker types reach
    the IR, return kind joins every return (§8.82). Local: fixpoint de09a6fb26d6bf89, whole suite
    3576/3576 normal and tags off, Prism both modes, cdecl both modes.
    Batch 17 (on the branch, WIP, NOT verified combined: the combined fixpoint run was killed by the
    host's memory limit on 2026-12-21): null is its own value, stage 0 (§8.83); typed index reads,
    kv loops typed (§8.85); 3.2 exhaustive match + run-time stop, 3.10 missing return is E1021
    (§8.86). Each passed the whole suite alone. Monomorphization (§8.84, 2.3) is on
    `claude/b-wip-mono2` (28c3862f, rebased on batch 17, whole suite 3576/3576 alone).
    Batch 18 (each on its own WIP branch, each whole suite 3576/3576 alone): imported modules checked
    by default (§8.87, `claude/b-wip-imports` 0dd29afe); null stage 1 warnings W1005 (§8.88,
    `claude/b-wip-null1` faf1c0b4); 3.4 overflow (§8.89, `claude/b-wip-ovf34`) is SUPERSEDED by
    worker 4's `claude/w4-overflow`: do not merge it. Write-ups of §8.79-8.89 are in
    NOVA_DESIGN/c01_pending_writeups/ until folded into C01_GAP2_UNTAG_PASS.md.
    Decision (owner via coordinator, 2026-12-21): null is its own value, separate from 0 (§8.83).
  - [ ] 1.6 module variables phase B and C, real storage (write rule = option 1)
    2026-12-14 (C01 §8.45, MODULE_STORAGE §11): phase B (main file) done locally, waits on CI: one
    runtime cell per computed top-level variable a function names; read-before-let stops with a
    message; probe_module_global passes. Phase C (C01 §8.50, MODULE_STORAGE §11) done
    locally, waits on CI: imported modules' variables are set up at first use as the owner chose
    (once per variable, cycle error naming the chain, a failed initializer does not hang later
    users); E1015 removed. Heap values: cells retire replaced values (fixes a §8.45 reuse-after-free
    in one process); Phase 4 must free them with reference-taking reads. Typed getters: follow-up.
  - [ ] 1.7 new runtime symbols added to the wasm runtime
    2026-12-14 (C01 §8.46): done locally, waits on CI. The wasm runtime #includes the native one, so
    no Phase 1 symbol was missing; tools/check_wasm_symbols.py (in CI now) found 51 other problems
    per tag mode (a static weak_invalidate, tls_connect_insecure, void vs i64 sleep/write_raw, libm
    host imports, silent 0.0 lgamma/erf) and all are fixed or trap loudly.
  - [x] 1.8 flip `NOVA_EMIT_TAGS` and `NOVA_TAGS_ACTIVE` together
    2026-12-14 (C01 §8.74): done locally, waits on CI. Tags are on unless NOVA_EMIT_TAGS starts
    with "0"; the runtime defaults to NOVA_TAGS_ACTIVE 1 (-DNOVA_TAGS_ACTIVE=0 builds the off
    runtime) and nova link/run build the runtime in the program's mode (nova_runtime_tags0.o for
    off). Seeds regenerated; fixpoint 89c88643f8c91794 (off: 38cc82614fb99525). Fixed on the way: a
    field write through a receiver inferred `any` lost the field's declared type (a bool stored raw
    read back false with tags on; the tags-on compiler rejected _hetreturn_test), and the int
    list append did three address lookups (list_push_1m 1.60x instructions, now 0.91x). Tooling
    and CI say NOVA_EMIT_TAGS=0 for off; CI keeps a `tagsoff` Linux regression lane. POSIX suite
    3576/3576 both memory modes and explicit off.
  - [ ] 1.9 address sniffers (`nova_mem_find_tag`, `nova_is_readable_str`) off every typed path
  - Gate: gate-on output correct on all programs; every C-01 golden passes in both modes; 0 sniffer calls from typed code; no benchmark slower.
- **Phase 2, one type system and monomorphization (C-23)**: structured HM types in the IR,
  return type from every return, clone per call-site type set, specialised generic structs, inline
  typed `/` and `%`, warning W-ANY. Gate: all 9 benchmarks within 1.2x of C with and without
  annotations; generic `add()` prints 199999990000000.
- **Phase 3, fail closed**: bounds, unmatched match, division by zero, overflow, unknown
  `@comptime` name, unknown field, `??`/`?.` once, LLVM attributes, the crashing HOF builtins.
  - [x] 3.8 LLVM attributes on runtime declarations (2026-12-14, pulled forward). A wrong
    `readonly` is a miscompile: LLVM merged two `d.keys()` calls into one list, so pushing to one
    grew the other (`a.push("z")` then `len(b)` printed 4, not 3; new case `dict_keys_twice`).
    Found by compiling nova_runtime.c to IR at -O2 and comparing clang's inferred memory effects
    with every `readonly`/`readnone` the compiler declares. 18 functions marked `readonly` reach
    an allocator or the error flag (list_get, index_get, dict_get/has/keys/values/items, eq, neq,
    hash, contains, index_of, set_has, any/all_truthy, path_name/parent; abs was `readnone`): the
    attribute is gone. 41 marked `readnone` read a boxed float through nova_float_arg (sqrt, sin,
    ..., to_int, round): now `readonly`, the honest bound (libm may set errno, which NOVA code never
    reads). path_exists lost `readonly` (the file system changes under it). New check
    `tools/check_ir_attrs.py` (CI step "Runtime declaration attributes", both tag modes): 106
    declarations, 40 confirmed by clang, 66 that clang cannot confirm listed in
    `tools/ir_attrs_debt.txt` with a reason each; the list may only shrink. 47 of those are blocked
    only by nova_mem_find_tag's diagnostics counter and one volatile read; making find_tag provably
    read-only is the follow-up. Proof: fixpoint e8f3fc967a81236a; correctness suite 41 of 41 in
    all three modes (the 2 IR rows now pass, the old compiler fails all 3 new rows); negative
    controls (a restored `readonly` on list_get, a stale debt line) fail the check. Speed:
    instruction counts vs the previous compiler 0.976x to 1.003x on all six benches. Memory: none.
  - [x] 3.7 `??`/`?.` evaluate their left side once; `defer` runs once per registration (2026-12-14).
    `a ?? b` and `a?.f` were parser desugars that wrote `a` twice (`if is_some(a) ... unwrap(a)`),
    so a call there ran twice; both now lower to ONE `match a { Some(t) => ..., None => ... }`
    (`opt_match`). `defer` was a static list re-inlined at every exit, break/continue included:
    loop defers ran at break and again at exit, a defer in an untaken `if` ran anyway, a loop
    registered once, and a lambda lowered after a defer silently DROPPED it (lifting reset the
    list). Now `defer EXPR` makes a zero-parameter closure (captures by value at the statement,
    Go's rule) and pushes it on the task's defer stack; a function that registers defers takes a
    mark on entry and every return path runs its closures LIFO down to the mark
    (`nova_rt_defer_mark`/`run_to`). The panic drain runs the same closures, so normal and panic
    exits agree; `nova_rt_defer_pop` and the 2-argument-only push are gone. Found on the way, also
    silent wrong output: a match arm `some(x) =>` named the function and never matched, and
    `none =>` bound a variable that matched everything; both are now compile errors. Not done here:
    a general "no enum declares this variant" error needs imported enums registered in type
    inference first (bare variants of `import m as x` are unknown there today). Proof: fixpoint
    7888e929dc5d1d58; correctness 44 of 44 in default, NOVA_NO_FULLRC=1 and gate-on (5 rows
    flipped or added, the old compiler fails all 6 3.7 rows); ASan clean in both modes on the defer
    cases; `_kat_defer_panic` passes; sweep of 103 programs near the change: no change but one
    timing line. Speed: instruction gate 0.999x to 1.000x; a defer now costs about 16 ns more per
    run (1M defers: 36 ms vs 20 ms; closure allocation), the price of running it correctly; a
    per-task record pool is the follow-up if a hot path needs it. Memory: the closure is freed after
    it runs.
  - [x] 3.5 `@comptime` fails closed (2026-12-14). `@comptime` had its own toy evaluator
    (`_ct_eval_expr`) that turned anything it did not understand into 0: an unknown name, a
    runtime variable, a body ending in a bare expression (`16 * 4` folded to 0). The function was
    then deleted, so nothing at runtime could catch it. Now `@comptime` calls run on the 2.5
    engine that `const X = f()` uses (kinds tracked, a 2,000,000 step budget, fails closed), and
    a call it cannot fold stops the build with `error[E1323]` plus the engine's reason (unknown
    name, runtime-only builtin, no value on some path, budget). The toy is deleted, so there is
    one compile-time evaluator. Added to the engine: `upper`, `lower`, `slice`, `contains`
    (each calls NOVA's own function, so compile time equals runtime), and a body may end in an
    `if`/`else` whose branches all end in an expression (`ce_tail_ok`); an `if` with no `else`
    is still refused, because a path with no value would read a stale one. This also lets more
    `const X = f()` initializers fold. Proof (shared with 3.6): fixpoint 40a839e0d7e2bdbd;
    correctness 50 of 50 in default, NOVA_NO_FULLRC=1 and gate-on; the previous compiler fails 7
    of the 8 new rows (the 8th checks valid reads stay valid); the old evaluator also printed
    `1`/`0` for a bool. Instruction gate 1.000x on all six benches. Speed: compile time only; no runtime change.
    Memory: none.
  - [x] 3.6 Unknown field through an untyped receiver is an error (2026-12-14). With the
    receiver's type unknown (an untyped parameter), lowering read a flat name-to-slot map. Two
    silent bugs: `p.zz` where NO type declares `zz` read slot 0 (the type hash), and `p.z` where
    only ANOTHER type declares `z` read that type's slot on this object, past its end (a probe
    printed a heap address). Now: (1) a name no struct or variant declares is
    `error[E1007]: no type declares a field named 'zz' [line N]` at compile time, except inside a
    `{...}` string part whose root is not a local (literal braces in JSON or template strings
    keep compiling, the W1002 rule); (2) the read first compares the receiver's slot-0 type hash
    with each type that declares the name (one compare when one type does), and on no match
    `nova_rt_field_missing` panics naming the field and the receiver's type. A null receiver
    still reads 0 (C-13c). (3) A name two types declare at different slots was read by name
    (`nova_rt_field_get`) and a type lacking it gave a silent 0; that read is now
    `nova_rt_field_get_strict`, which panics the same way. Typed receivers are unchanged.
    Proof (fixpoint 40a839e0d7e2bdbd, ASan clean in both modes on the new rows): the compiler compiles itself with zero guards emitted (every read in it is typed);
    correctness 50 of 50 (4 rows added or flipped for 3.6, 4 for 3.5); a compile of all 9,611 repo programs
    found 3 programs that now fail with E1007, all outside CI and all already wrong: two legacy
    tests read dict literals with `c.name` (the old compiler printed heap addresses) and a
    syntax sketch reads `files.length`; the message now says a dict is read with `x["k"]`; probes cover generic structs, float fields, enum variant fields, a null
    receiver and a spawned task (the panic is contained). Speed: one load and compare per
    untyped field read, none for typed reads. Memory: none.
    Sweep against the 3.7 build (1,673 programs matching comptime, field, struct, reflect, prism or
    forge, gate off and on): 16 changed outputs, 15 of them timing, nonce or backtrace-address noise.
    The one real change is `_branch_merge_test`: the open if-expression struct merge defect (a struct
    chosen by `let r = if ... else ...` then passed through `ok(r?)` loses its fields) used to print a
    silent 0 and now panics loudly; fixed by the next entry.
  - [x] Wrong-answer fix (owner's exception to the phase order, 2026-12-14): `r?` on a Result held in a
    variable, field or list slot did nothing. `nova_rt_try_unwrap_value` trusted a per-task flag that
    only ok/err/some/none set, and the `?` lowering clears it before evaluating the operand, so for a
    stored Result the flag was 0 and the Result passed through: `let r = f(); ok(r?)` returned
    ok(<the Result>) (printed heap addresses) and an Err was swallowed. This was the real cause of the
    `_branch_merge_test` defect logged on 2026-09-04 as an if-expression payload problem. The runtime now
    decides by `nova_result_probe` on the value (the check `x else d` already uses); a non-Result stays
    its own answer, and a stale flag can no longer cast a non-Result to a Result. Proof: fixpoint
    unchanged (40a839e0d7e2bdbd, the compiler never hit the case); correctness 51 of 51 in default,
    NO_FULLRC and gate-on, new row `try_from_variable` fails on the old runtime; `_branch_merge_test`
    now passes; instruction gate 1.000x; a 5M-iteration `?` loop runs in the same time. Open finding
    for Phase 4: that loop holds 0.23 GB, so each `step(i)?` Result wrapper appears to be kept.
  - [~] 3.4 integer overflow (worker 4, 2026-12-21, branch `claude/w4-overflow`). **On by default
    everywhere: the coordinator's decision of 2026-12-21 (option 1, checks always on, no release-mode
    wrapping); the owner can still override it.** `NOVA_FAIL_OPEN=1` turns checks off (keyed in the .ll cache).
    - A typed `int` (i64) +, -, * or unary - compiles to LLVM's `s{add,sub,mul}.with.overflow`, a branch
      marked unlikely and `nova_rt_overflow_fail`, which stops with "integer overflow in grow, line 4: 10000 +
      9223372036854775000 does not fit in an int (use wrapping_add if it is meant to wrap)". Sized ints
      keep their own wrap rule; untyped (`any`) arithmetic goes through the runtime and waits on Phase 1's
      63-bit tags. The constant folder does not fold an overflowing constant expression (it runs and
      stops); its own arithmetic uses the exact `ir_*_overflows` tests.
    - `wrapping_add`, `wrapping_sub`, `wrapping_mul` builtins: the plain instruction, marked so the
      emitter leaves it unchecked. The compiler's own `type_name_hash` uses them, with fallback
      definitions while the seeds predate the builtins.
    - Range proof for `f(p - a) + f(p - b)` recursion (`_acc_rec_rewrite`): for that exact shape with a
      base case `if p < K: return p or a literal >= 0`, results for p <= T provably fit (T = 63 for fib),
      so f starts with `if p <= T: return __ar_f(p)`, an unchecked copy that LLVM turns back into its
      accumulator loop. Past T the checked body runs and stops at the same add and line as before.
    - Cost, instructions under valgrind against batch 3: all 6 benchmarks within 1.1% (fib_recursive
      1.000, was 1.51 before the range proof). The compiler (2,607 checks) self-compiles in 12.8 s with
      the same output; fixpoint fa37294a6ddea1c4.
    - Full sweep with checks on (4,557 programs): 45 programs overflowed. 44 were hashes, random-number
      generators and 64-bit shift helpers that mean to wrap; about 40 functions in 33 std files (and
      their nova-compiler/std copies) and 3 Forge files now use `wrapping_*`, with identical results.
      One was a real wrong answer: `std/math/egyptian.nova` greedy denominators passed 2^63 for 5/31
      (1127619917796295 * 1127619917796295), and `forge_egyptian_test` printed "all passed" on wrapped
      denominators that its own check summed with the same wrap. `eg_decompose` now returns [] when a
      denominator would not fit, and the test expects that for 5/31. `probe_overflow` now passes.
    - `int ** int` is checked too (`nova_rt_int_pow_checked`, same results when they fit; `wrapping_pow`
      wraps). Programs using `**` (119) compared before and after: one changed, `c01_num_types_golden`,
      whose check that `math_pow_int(3, 40) == 3 ** 40` relied on 3 ** 40 wrapping; it now compares
      with `wrapping_pow(3, 40)`.
    - Not yet: wider range analysis (LLVM already removes the `n - 1`, `n - 2` checks in fib), and
      shifts. Found on the way: a builtin passed as a function value (`apply(max, 1, 2)`)
      segfaults; not filed to a phase yet.
- **Phase 4, correct and lean memory**: refcount fixes, `field_set` release, string append reuse,
  escape analysis, cycle collection, arena fixes. Gate: 0 LSan/ASan reports; peak memory within 1.5x of Rust.
- **Phase 5, concurrency at Go's level**: work stealing, per-carrier locks, parking `select`,
  ownership-moving channels. Gate: 0 TSan reports; spawn 100k within 2x of Go.
- **Phase 6, fast compiles**: builtin hash lookup, dead backend removed, lexer quadratic fix,
  only used declarations, LTO with the runtime, per-module compilation. Gate: self-compile under 10 s and 1 GB.
  - Measured first (2026-12-13, callgrind, compiling `_kat_prism_ui_profile.nova`, 4.08 G
    instructions): `resolve_runtime_fn`, the target of 6.1, is under 1% of compile time, so 6.1 as
    written gains almost nothing. The real costs: `nova_mem_find_tag` 41% (the runtime's address
    sniffer, removed from typed paths by 1.9), and type inference re-run in fixed rounds 38%.
  - [x] 6.0 inference rounds stop once settled (pulled forward, 2026-12-13): `ir_collect_param_types`
    ran 4 inference rounds per function on every pass, and `ir_analyze_return_type` and
    `ir_returns_raw_double` ran 3, whether or not the types had settled. One helper,
    `ir_infer_rounds`, now stops after the first round that leaves the slot types unchanged. Exact:
    a round depends only on the slot types, the function-return table and the blocks, so a round
    that changes nothing would repeat forever (`ir_infer_types` already stopped this way; the check
    is now one shared `ir_st_same`). Proof: the previous compiler and this one produce byte-identical
    IR for the compiler itself, the fixpoint holds, and the quick sweep shows identical IR (SAME) in
    both memory modes. Self-compile, 3 runs each, same machine: 26.9 s to 21.0 s wall (-22%),
    peak memory 9.78 GB to 7.09 GB (-27%). Compiled programs are unchanged, so their speed, memory and
    safety are unchanged.
    Second step (same day): the closing parameter-type pass is skipped when it would repeat the last
    pass exactly (the loop converged and the map came back identical; `ir_fpt_same`). -4.7%
    instructions compiling `_kat_prism_ui_profile.nova` (2.896 G to 2.759 G; the two steps together:
    4.08 G to 2.76 G, -32%); no change on self-compile, whose pass loop stops at its 6-pass cap
    instead of converging (worth a look: it means some parameter types are still moving at pass 6).
    Output byte-identical for the compiler; quick sweep 138 programs IR SAME in both modes.
    Still the largest cost: `nova_mem_find_tag`, 43% of instructions, called about 19 M times from
    untyped runtime helpers; that goes with 1.9 (sniffers off typed paths), not a micro-tweak.
    Third step (runtime, same day): a generic `s[i]` on a string looked the string's tag up four
    times (`nova_rt_index_get`, `nova_is_readable_str`, `nova_str_safe`, the length helper); it now
    reuses the tag it already has (`nova_str_char_at_known`), and a direct `nova_rt_str_char_at` on
    a heap string looks it up once. -1.9% instructions on the same compile (2.759 G to 2.706 G).
    Exact: 1,310 programs (quick tier plus every program that indexes), gate off, both memory
    modes: identical output; gate on: no new failure. The only visible difference is the
    `g_findtag_diag_on` diagnostic counter, which counts fewer lookups.
    Fourth step (same day): the self-compile's type loop runs all 6 passes, 1.35 s each (8 of the
    21 s), and every pass re-inferred every function. Each function's parameter observations and
    return type are now cached with the exact inputs they came from (its parameter seeds and the
    `frt` entry of every function it names; `ir_fn_sig`), and replayed while those are unchanged.
    After pass 1 only the few functions next to a type that moved are inferred again; the merge
    still runs for every function in the same order, so the result is the same by construction.
    Self-compile, 3 runs each: 20.9 s to 15.9 s wall (-24%), peak memory 7.09 GB to 4.88 GB (-31%).
    Proof: byte-identical IR for the compiler (old vs new compiler), fixpoint 2d9fdc5e6248e77a,
    quick sweep plus every map/filter and float-returning program (237): IR SAME in both memory
    modes, gate on SAMEOUT; NOVA_EXPLAIN_BOXING and NOVA_S5_HOF output identical on six probes.
  - Open finding from the same measurement: the loop never converges on the compiler because ~36
    parameter types flip every pass (for example `ti_solve` param 0 alternates TiState and any).
    Cause: a call site whose argument is `any` is skipped rather than counted, so when a caller's
    own parameter widens to `any`, its contribution disappears and the callee narrows again next
    pass. Which state is kept depends on the parity of the 6-pass cap, so an unrelated edit can
    flip codegen for these functions. Fix needs a design choice (count an untyped argument as
    `any`, or keep `any` once reached): both change codegen, so they get their own differential.
  - Found while measuring (recorded for Phase 4, not fixed here): a string built with `+` is a plain
    NUL-terminated string with no length header, so `len(s)` and every `s[i]` run `strlen` over
    the whole string. A loop `while i < len(s): ... s[i]` over an 88 KB string spent 70% of its
    time in strlen (O(n^2); 740 ns per character). Fix: `nova_rt_str_concat` returns a
    length-headered (FAT) string. Not a one-line change: several runtime paths test only for the
    plain tag (`list` sum via atof at nova_runtime.c ~5375, json and term encoders ~8396, ~8556,
    ~8718), and FAT strings from `str(x)` may already take the wrong branch there; audit those first.
  - [~] 6.3, first batch (worker 4, 2026-12-21, branch `claude/w4-compile-speed`). Measured first:
    callgrind on the self-compile (master 9218081, 161 G instructions, 22.1 s, 5.39 GB): 17% was
    `strlen` inside `nova_rt_slice`, because the lexer slices short pieces out of the 1.7 MB source
    and every call scanned the whole source (103,307 calls); 5.8% was `getenv` behind `env()`, read
    2.8 million times by per-instruction helpers over a 30 KB environment. Runtime fixes: `slice`
    takes a FAT string's stored length (as `nova_str_char_at_known` does); `env()` looks each name up
    once, and `set_env` clears that cache under the same lock as its write. Self-compile 22.1 s to
    13.8 s wall (-38%), memory unchanged (5.39 GB), compiler output byte-identical. Proof: correctness
    suite 105 rows in both memory modes (new row `env_cache_set_env`); quick tier plus every program
    using `env`, `set_env` or slicing (466) identical in both memory modes, gate on no change; ASan
    and UBSan clean on a slice and an env probe. Still costly: `nova_mem_find_tag` 37% (goes with
    1.9), and a linear `list_contains` over the function-name list (10%), next.
  - [~] 6.3, second batch (worker 4, same day): "is this name a function" was a scan of the whole
    function list (`list_contains(b.ir_fnames, ...)`, 24 sites plus `filter_captures`), about 7% of the
    self-compile. `IrBuilder` now keeps `ir_fname_set` beside the list (`ir_add_fname` writes both,
    `ir_has_fname` asks). Self-compile 13.8 s to 13.2 s (two runs each, noisy machine). Proof:
    fixpoint 5c2abe9e4f059d31; old and new compiler give byte-identical IR on 575 programs (quick
    tier plus every program with closures, `spawn` or `extern`) in both memory modes; gate on same
    output (one program flagged noise, its gate-on IR checked byte-identical by hand).
  - [x] 6.4 and the last 6.3 piece (worker 4, same day). 6.4: `ir_drop_unused_rt_declares` keeps a
    one-line `declare` of a `@nova_rt_*` function only when another line of the module names it;
    every other line is kept in order, so the module is the old one minus declarations nothing uses
    (a name inside a string constant counts as a use, which can only keep one). The self-compile
    keeps all 1,444 because its own string constants hold the declaration table. 6.3: the string
    relocation table (`@.nova_strtab`, 8,023 entries for the self-compile) was built by appending
    to one growing string; now pieces are joined once. Self-compile 13.2 s to 12.4 s and peak
    memory 5.40 GB to 4.82 GB (the copies of the growing table were kept). Proof: fixpoint
    0d42ae2ae10231f8; on every top-level test program that compiles standalone (1,476; 3,081 fail
    standalone on both builds, mostly imports that need the library install), the new compiler's
    IR equals the old compiler's IR with unused runtime declarations removed, byte for byte
    (`declare` lines 2,131,742 to 58,345); the sweep with the library install runs the programs
    whose IR changed, in both memory modes (see the commit). 6.4 matters most for 6.6, where
    every module would otherwise carry the whole table. Two checks had passed only because every
    module declared every runtime function, and failed on the first CI run: `nova self-test`
    looked for the text `nova_rt_print_any`, which a typed `print` no longer calls (now it checks
    the `call` to `nova_rt_print_int` / `nova_rt_print_str`), and `_unbox_readonly_gate.ps1` read the
    `readonly` attribute from a program that no longer calls either unbox (now it reads the
    emitter's declare line). Fixpoint after that fix 0aa51ab0e62c6447.
  - 6.1 measured, not done (worker 4, same day): on the self-compile `resolve_runtime_fn` costs 70 M
    instructions and `ti_build_stdlib` 25 M, together 0.05% of 119 G. A hash table would save
    about 6 ms on a 2,666-line rewrite that every open branch touches; left as is unless a later
    profile shows it.
  - Where the self-compile stands after worker 4's batches (master 9218081 to this branch): 22.1 s
    to 12.4 s, 5.39 GB to 4.82 GB, on a 4-core Linux box. What is left is mostly
    `nova_mem_find_tag` (44% of instructions, from untyped `==`, `list_get`, `index_get` and string
    checks), which item 1.9 removes from typed paths; memory is objects never freed (38.6 M of 43.4
    M allocations still live at exit, `NOVA_HEAP_PROFILE=1`), Phase 4.
- **Phase 7, every platform and honest numbers**: portable launch, bootstraps, release pipeline,
  ARM layout, docs audit. Gate: CI green on Linux, macOS and Windows; no uncited performance claim.
  - [x] 7.1, 7.2, 7.4 (2026-12-21, worker 3, branch `claude/w3-platforms`): `watch`/`cov`/`debug`
    re-run the compiler portably (`nova_self_cmd`, `nova_self_run_with_env`; they used `cmd /c`,
    so all three failed on Linux and macOS with "cmd: not found"). `nova-compiler/bootstrap.sh`
    for Linux and macOS (the old `bootstrap_linux.sh` calls it; it had been failing because a stale
    `nova-compiler/nova/ir/LlvmCodegen.class` made `nova` a folder), `tools/regen_seeds.sh`, CI jobs
    `fresh-seeds` + `bootstrap-fresh-seed`. `target_datalayout` gives aarch64 its own layout (the
    linux-arm64 and macos-arm64 seeds carried x86-64's; both regenerated). `nova_lock_check_build`:
    `nova build`/`run` stop when an installed package is missing or does not match nova.lock.
    `tools/platform_smoke.sh` checks all of it; the master compiler fails 7 of its 11 checks.
    Local (rebased on master 647c300a): fixpoint ed7553d8fdc11db5, bootstrap.sh --check reconverged,
    quick sweep PASS vs master, correctness 95 pass / 10 xfail in both memory modes. Release dry run:
    the Linux bundle builds and runs hello with no NOVA_* set (it links with the system ld: the
    official lld needs libxml2.so.2, which ubuntu-latest lacks).
  - [~] Workstream B.1 C header import (2026-12-21, worker 3, branch `claude/w3-platforms`):
    `import c "zlib.h" link "z"` runs `clang -fsyntax-only -Xclang -ast-dump=json`, keeps the
    declarations of that header (and of headers it pulls in from its own subfolders, for glibc's
    bits/), resolves typedefs, and puts `extern fn` and `const` lines for the names the file uses
    ahead of its tokens (line numbers unchanged). Skipped and listed: variadic, struct by value,
    32-bit float, static or inline-only, NOVA builtin names (zlib's crc32). Found and fixed on the
    way: a non-variable argument to an `out<T>` extern parameter emitted an undefined
    %slot.__bad_out (now passed as the pointer value, so `0` is NULL); nova_sweep.py now links
    LINK_SOURCE/LINK_LIB/LINK_OBJECT like `nova build`. Checked: zlib adler32 = Python's,
    sqlite3 open/exec/close on :memory:, math.h cbrt/hypot, cimport_test in both memory modes.
  - [~] Workstream D.3 debugging (2026-12-21, worker 3): `nova run`, `nova build -O0` and
    `nova compile -O0` emit variable info by default (NOVA_DWARF_VARS=0 opts out);
    tools/debug/nova_values.py decodes lists (raw int/double and boxed), dicts, strings, boxes and
    literals from memory, with gdb (nova_gdb.py) and lldb (nova_lldb.py) front ends and `novap`;
    nova-vscode passes the lldb printer to lldb-dap (initCommands); package_release.sh ships
    debug/. Checked by platform_smoke.sh (gdb on Linux CI) and a full-tier sweep comparing every
    program built with and without variable info. Open: `nova debug`'s runtime hooks as a DAP.
  - [~] Workstream D.2 one tool (2026-12-21, worker 3): `nova new` then `nova build` failed on a
    source build (Forge not installed beside the compiler; the scaffold's `type Health` clashed
    with Forge's, giving a duplicate `Health__show` at link). bootstrap.sh installs forge/ and
    prism/ into nova-compiler/lib as CI does; the api and fullstack scaffolds use `ApiStatus`.
    platform_smoke.sh builds the api scaffold (self-check 200) and tests a --lib scaffold. The
    type clash itself is a compiler bug handed to Account B (COORDINATION). `nova add` (alias of
    `get`), `nova doc <file>` (Markdown: each public fn and type with its comment) and a plain
    `nova publish` message (no registry exists yet) added; all checked by platform_smoke.sh.
  - [~] Workstream E.1 signed packages (2027-01-02, Account C, branch `claude/c-e1-signing`; design
    [`E1_SIGNED_PACKAGES.md`](E1_SIGNED_PACKAGES.md)): `nova install` verifies each package's
    Sigstore bundle (`<pkg>.nova.sigstore.json` beside the source) offline before writing it and
    pins who signed it in nova.lock: identity, OIDC issuer, the repository that ran the workflow
    (immutable id, so a shared workflow called by another repository is refused) and tag vs branch.
    nova.toml `[signers]` names the signer up front. Refused: another signer, repository, issuer or
    ref kind, a dropped signature, a bundle for other content, content nova.lock does not pin (the
    lock hash is now checked on install, not only at build); `[trust] require_signatures = true`
    refuses unsigned packages; `nova build` also checks the bundle's hash and `[signers]`. The
    verifier is NOVA: std/crypto/ecdsa (P-256/P-384), sha512, sigstore, sigstore_root (public-good
    trusted root), run as a program `nova install` builds once per project. Checked:
    std_ecdsa_kat (430 Wycheproof vectors; all 1,460 pass), std_sha512_kat, std_sigstore_kat (38
    real and synthetic bundles; each of 20 checks disabled alone fails a case), platform_smoke.sh
    22 E.1 checks (CI green on Linux x86_64, arm64 and macOS for the first 15), both memory modes
    and tags off, bootstrap.sh --check reconverged, quick sweep vs master PASS; an independent
    adversarial review found no forgery and 8 policy findings, all fixed. Open: Rekor v2 bundles
    (RFC 3161 time) are refused, no native `nova sign`, CT SCTs not checked, trusted root pinned.
  - [x] 7.3 release pipeline (2026-12-21, worker 3): `nova-compiler/scripts/package_release.sh`,
    `site/install.sh`, `site/install.ps1`; release.yml dry run 50753088317 green on Linux, macOS and
    Windows (each bundle runs hello with no NOVA_* set). Master 52777d06 CI green: cross-platform
    50754932350, Windows from source 50754924495 (Windows platform smoke 11/11). Not done: a tagged
    release (owner's call); site/download.html still describes the hand-built NOVA_HOME setup.
  - [x] Windows target is GNU/mingw (2026-12-21, worker 3; decision windows_toolchain_abi.md of
    2026-08-08, never implemented until now): native and `--target windows` emit
    x86_64-pc-windows-gnu; `windows-msvc` stays MSVC by name, passed to clang as --target (same
    machine, so not a cross link). A system clang whose default is MSVC still links plain builds:
    the IR keys every Windows choice on "windows". Windows platform smoke is now blocking.
  - [x] 7.5 docs audit (2026-12-21, branch `w3-docs-audit`): `tools/check_perf_claims.py` flags any
    speed or safety comparison ("1.04x C", "150x slower", "faster than Go", "C-level", "same
    safety as Rust", "| NOVA vs. C |") in README, NOVA_COMMANDS, `docs/`, `site/`, nova-compiler/docs
    and `NOVA_DESIGN/*.md` that has no CI run in its paragraph; goals carry `<!-- perf-target -->`;
    dated reports are exempt and 35 superseded plans carry `<!-- perf-claims: historical -->` (only
    the three named claims checked there). Run in CI job `linux-selfhosted`. Claims now quote
    cross-language-bench CI run 49476000924 (master f7e9bed6, 2026-12-15: fib 1.50x, list<float>
    1.16x, dict 1.17x, untyped list 293x, strcat 1288x, structs 35.5x, chan 4.66x, spawn 8.21x of
    the fastest of C, Rust, Go) or were reworded without a number. Effect on the compiler: none.
- Workstreams beside the phases: A memory safety without lifetimes, B ecosystem (C headers,
  CPython 3.12+, Rust crates), C AI and performance (SIMD, GPU via LLVM backends, tensors, autodiff;
  waits on Phase 2), D developer experience, E supply-chain safety.

## ▶ ROADMAP (owner, 2026-12-12, replaced by the block above): the compiler is the focus, and "compiler complete" means the 7 standards

The definition of done for the compiler is the **7 standards** in
[`NOVA_VS_LANGUAGES_STUDY_2026_12_12.md`](NOVA_VS_LANGUAGES_STUDY_2026_12_12.md) (Account A's study of
master 91f1c3b, 2026-12-12), each with its CI gate. Order: finish C-01 gap 2 (this block) and gap 3,
then **standard 1** (no silent `any`: C-01 finished, then C-23 monomorphization), then **standard 2**
(fail closed), then **standard 3** (memory), then 4-7. Every unit keeps the Definition of Done.

## ▶ CURRENT FOCUS (2026-12-13 05:15 IST, branch `claude/c01-gap2-untag-pass`) — C-01 gap 2 milestone 2

- [x] item 1 design: container storage invariant K (`C01_GAP2_UNTAG_PASS.md` §7, `fbedb7eb`)
- [x] §7.6 conflict resolved: **decision T, typed int writes** (§8, `f6da85da`), chosen on measured
  numbers: tagging every element costs 1.5x-10x on compute-bound int loops; T keeps the raw path.
- [~] item 1 code, T first commit (`b7611b84`, §8.6): typed append/set, deopt-on-entry in 254
  runtime functions; fixes a gate-off float-list bug master still has.
- [~] item 1 code, T second commit (WIP, §8.7): edge E9 (int args to 21 list builtins), int
  aggregates, list equality across kinds, and a literal-mark leak between functions (gate on and
  off). Golden 29 checks: gate off 29/29, gate on 28/29. 66-set gate on 58/66. Adversary probes
  35 -> 11 differ. gen5 == gen6, ASan/UBSan clean. `nova_ci.ps1` not run.
- [~] item 1 code, T third commit (WIP, §8.8): builtin int results typed from their registrations
  (gate on only; gate-off IR identical on all 4,458). Socket handles added to the no-tag list.
  Gate on, all programs: 35 fixed, 0 broken. Golden 29/29 both modes. gen5 == gen6.
- [~] item 1 code, T fourth commit (WIP, §8.9): 17 list/dict builtins that return a stored int
  read both storage kinds; `list_median` no longer sorts the caller's list (gate off too). Golden
  32/32 both modes. U considered and T kept: §8.10.
- [~] gap 3, ints of 2^62 and up (WIP, §8.11): every compiler tag site boxes an out-of-range int,
  ported from Account A's `54a66141`; an inlined fast path keeps the cost at zero (closure loop
  0.40 s -> 0.32 s, same as before). New golden `c01_bigint_tag_golden` 11/11 both modes (old
  compiler fails 9). gen5 == gen6, gate-off IR identical on all programs, ASan/UBSan clean.
  Gate on, all programs: 2 fixed, 0 broken. It exposes the consumer gap: an `any` arriving in a
  param the compiler treats as int is not decoded (prints 2n+1, or a box address for big ints).
- [~] negative module constants (WIP, §8.12, gate off): `let A = -5` and friends read as 0 in
  every function; unary minus now folds. Golden `module_neg_const_golden` 10/10 both modes (old
  compiler fails 8). gen5 == gen6. Measured the wider class: a top-level scalar the folder cannot
  fold (`len(...)`, float math, strings) reads 0 in functions and in `main`, and a reassigned one
  is stale in functions. A compile error would reject ordinary code, so the fix is real module
  storage (design first).
- [x] module variables, design draft 1 (`MODULE_STORAGE_2026_12_13.md`): REJECTED by the
  adversarial review (3 blockers: imported top-level code never runs, a baked name beats a captured
  local, function writes are locals). Split into phases A/B/C.
- [~] module variables phase A (WIP, §9 of that doc): fail closed. A function that names a top-level
  variable it cannot see is E1015 instead of a silent 0; a reassigned top-level name is no longer
  pasted into functions with its first value. 0 programs changed or newly rejected across 4,458 test
  programs and 9,499 files; 6 rejection tests (old compiler accepts all 6); scope golden 7/7 both
  modes. gen5 == gen6.
- [x] module variables, capture rule (§10 of that doc, finding 2): a closure's own local now beats a
  same-named top-level list or dict. The old compiler fails all 8 checks of
  `closure_local_shadow_golden` (and wrote through to the module list); new 8/8 in NORMAL and
  FULLRC, gate off and on; ASan/UBSan 0 errors; 0 of 4,472 other programs' IR changed. gen5 == gen6.
- [ ] **next:** module variables phase B design (§10 questions: write rule, asked of the owner;
  representation, heap values, initialization), then phase C (imports)
- [x] gate-on: a top-level int variable compared against a list element is wrong (C01 §8.13):
  fixed by the DYNAMIC COMPARE edge (§8.17).
- [x] gate-on consumer gap, INDEX EDGE (C01 §8.14): a proven-uniform index is decoded on reads
  and writes (`"uidx"` / `"u:"` markers, runtime `nova_rt_index_key_u`). `[xs[i] for i in 0..3]`
  now `[10, 20, 30]` with tags on. Golden `c01_index_edge_golden` 10/10 every mode (old gate on
  fails 9). Gate on: 88 programs fixed, 0 made worse; gate-off IR identical on all 4,473.
  gen5 == gen6. Lesson: a read-only fix broke 2 programs whose wrong write matched the wrong read.
- [~] gate-on consumer gap, CALL EDGE to builtins (C01 §8.15, WIP): a uniform value reaching a
  builtin's raw-int parameter is decoded; a proven-int argument at a position the runtime reads
  uniform is tagged (§8.20); `kill` takes its handle raw (§8.18). Two more edges found on the way:
  DYNAMIC COMPARE and INFERRED PARAM (§8.17). Goldens `c01_builtin_int_arg_golden` (20) and
  `c01_compare_param_edge_golden` (10).
- [~] PRODUCER RULE (C01 §8.19, WIP): every runtime builder that stores an int in a uniform slot
  goes through `nova_int_to_uniform` (about 60 functions audited). Golden
  `c01_runtime_producer_golden` (16; old build fails 14).
- [~] DICT KEY EDGE (C01 §8.20, WIP): int dict keys are uniform whoever stores them (`d[k]`, the 4
  dict builders, the JSON printer); a typed array's int element read through `any` is tagged. Golden
  `c01_dict_key_edge_golden` (19; old build fails 19). `_kat_typedarray` gate on: 11 failures -> 3.
  A +30% slowdown in my first version was measured and removed; 10 benchmarks equal in speed and
  memory, both gate modes. gen5 == gen6, ASan/UBSan 52 runs clean. Gate-off machine code of every
  existing runtime function unchanged.
- [~] NULL EDGE (C01 §8.21, WIP): with tags on, `x == null` never matched a stored null (old build
  too: `_avltree_test` printed a wrong tree). A `null` constant now stays raw and `== null` compares
  raw bits. Also caught by the sweep and fixed: the §8.18 `none == 0` pairing made `true != false`
  false (`_fgroupby_test`); it was removed. Golden `c01_null_edge_golden` (13; old build fails 2).
- [~] TRUE/FALSE AS UNIFORM VALUES (C01 §8.22, WIP, pushed with §8.15–§8.21 as roadmap 1.1 + 1.2):
  with tags on a bool in a shared slot is the tagged int 0/1, every function value crosses one
  uniform boundary (its trampoline tags int/bool results and decodes declared int/bool arguments),
  and the runtime tests callback results with `nova_cb_truth` (32 sites). Two independent reviews
  plus a re-review found 7 more edges, all fixed. Goldens `c01_bool_callback_edge_golden` (30),
  `c01_struct_iter_edge_golden` (18), `c01_review_edge_golden` (27; old build fails 8).
  gen5 == gen6 `fd3f22910c16e97c`. Sweep: gate-off IR identical on all 3,200 compiling programs in both real memory modes; gate on 1,092 fixed, 0 broken. ASan 88 runs clean. Speed: gate off no change in work; gate on +3.6% instructions only on a bool-callback benchmark the old build got wrong.
- [ ] SPEED FINDINGS (from the §8.22 speed check, for Phase 0.1 / 1.8): (a) the old timing script polled in 50 ms steps (Python `subprocess` timeout), so differences under 50 ms were invisible; use `timeout -k` plus a blocking wait. (b) code placement alone moves some benchmarks 20-30% (`zzperf_bool` gate off 164 vs 214 ms with identical machine code); 64-byte function alignment removed it in the cases tried; measure it across all benchmarks before adopting. (c) gate on: inline `bool_to_uniform` in trampolines and add a tagged fast path to `nova_rt_eq_int`.
- [x] gate on: a bool stored in an `any` slot read back raw 0/1, so it could not be told from a
  tagged int or `none`: closed by §8.22 (it is now the tagged int 0/1, as gate off prints it)
- [x] gate on: a lambda's int return stayed raw, and int args / bool returns were wrong: closed by
  §8.22 T1/T2 (lambdas go through the trampoline like named functions; `_kat_typedarray` now
  prints the gate-off output)
- [x] gate on: a raw float with its low bit set was read as a tagged int (`_orf_test`,
  `_f31_scalar` seed 3, `_harmonic_test`): closed by C01 §8.27 (`nova_rt_unbox_float` at every
  float destination), 2026-12-14
- [ ] open, every build: a `-> bool` function returning a false bool BOX is truthy in `if` and
  `filter` (`nova_rt_truthy` treats every non-float box as true); roadmap Phase 3
- [ ] open, gate on: Option/Result payloads, float tarray / kind-2 raw bits, `tensor_flat_index`,
  `group_by_mod`, `group_by_value_len`, `map_indexed`, builtins registered `any` that return raw ints
  (§8.19 still-raw list)
- [ ] open, gate on: `_bench_dispatch` panics ("no implementation of method 'kick'"), old build too;
  `_sched_hrrn_test`, `_hof_bench` (about 14 GB each) and `_sched_rr_test` (about 12 GB) blow up in memory
- [ ] open, both modes: integer `sum` overflow is C UB in the runtime (§8.19)
- [ ] runtime HOFs that call a closure as a bare function pointer (`list_sum_by` segfaults; §8.9)
- [ ] item 1 rest: E9 stragglers, the 11 functions §8.6 names
- [ ] items 2-5: runtime HOF egress, `bool` into `any`, wasm symbols (incl. PRISM MD.4)
- [~] alternative design U parked by Account A (WIP, not applied): `NOVA_DESIGN/c01_gap2_m2a_uniform/`,
  code on `claude/c01-gap2-m2a-uniform`. Its gap 3 fix and builtin result-kind table can be ported under T.
- Gate (`NOVA_EMIT_TAGS`) stays OFF.

## ▶ FRAMEWORK TRACK (2026-12-12 evening, same branch, prism/ + forge/ only) — PRISM presentation channel

- [x] 52 PRISM `ui/` edits from `1932b886` ported from `nova-compiler/lib/` into `prism/ui/`; the
  never-committed `prism_node_style` written (`429d122d`). Linux PRISM KAT 131/131. Detail and gates:
  [`PRISM_STATUS.md`](PRISM_STATUS.md) MD.1-MD.3.
- [x] MD.3: renderers paint the channel (HTML + DOM classes; patch updates them). New runnable
  DOM gate `_prism_dom_style_gate.sh` (wasm mount + patch must equal `render_html`): PASS.
- [x] MD.5/MD.6: emit, patch, a11y and render_html now link into one program (duplicate host
  externs and a duplicate `_wrap` had made that impossible).
- [x] MD.7: `style/prism_stylesheet.nova` turns a theme into CSS for every presentation class
  (new `_kat_prism_stylesheet`).
- [x] MD.8: pages link the sheet (`prism_html_render_page_linked`, same-origin paths only) and
  Forge serves it (`prism_forge_stylesheet_handler`). A styled PRISM app now works end to end:
  `a.get("/prism.css", ...)` + `prism_forge_handler_styled(build, title, "/prism.css")`.
- [x] MD.9: `_prism_build_web.sh` builds a servable PRISM web app on Linux/macOS and ships the
  theme as a linked `prism.css`; `_prism_build_web_gate.sh` passes. The `.ps1` now has the same step
  (MD.15) but it has not been run (no PowerShell on the Linux host).
- [x] MD.10: `prism_dom_patch` can patch keyed lists (it could not: positional only, fragment rows
  patched against the wrong parent). Keyed rows keep their element. New `_prism_dom_patch_gate.sh`: PASS.
- [x] MD.11: text entries and checkboxes are patched in place, so an `<input>` keeps focus and caret
  when its value re-renders.
- [x] MD.12: label text and text-only button captions change in place (new host op
  `prism_dom_set_own_text`). Buttons with children still rebuild.
- [x] MD.13: sliders patch in place.
- [x] MD.14: dropdowns patch in place when the selection moves (options tracked at mount).
- [~] MD.16 (PAUSED 2026-12-12, owner moved work to the compiler): coding-standard pass on today's PRISM code. `prism_stylesheet.nova` done (same CSS
  output, byte for byte). `prism_dom_patch.nova` done, and it found two real bugs: dropdown options
  rendered EMPTY on both the DOM and the HTML path (MD.14's gate compared two wrong outputs), and a
  root that had to be rebuilt was never rebuilt. Both fixed and gated. The same bug class made a
  palette colour resolve to a wrong hex in `prism_look` (fixed, KAT added). `prism_node` style,
  `prism_render_html`, `prism_dom_emit` and `prism_forge` done (duplicated class and response code
  merged into one definition each). First six ui widgets done (steps, segment, error, result,
  chip, anchor: one builder each instead of copied loops). 46 copied node-list checks in 27
  widgets are one `prism_node_all_nodes`; five gap-between loops are one `prism_spaced`. Captions
  and optional text parts come from the ui kit. Left for later: transfer, confirm, sort, carousel,
  countdown, progress, skeleton; then the Forge test failures.
- [!] For the compiler owner: a field read on an untyped value (`o.pick_label` on a list element)
  is resolved by name through the global field table. When the defining type was not registered
  yet, the read silently took slot 0 (native: empty strings; wasm: a trap). It should be a compile
  error. PRISM works around it by importing the defining module (prism_interact).
- [x] Forge (FORGE_STATUS §0a): new `_forge_orm_kat_gate.sh`, 11/11 ORM KATs pass on Linux. The
  `_kat_orm_phase3` orm_ensure crash does not reproduce here (valgrind clean); `_kat_orm_stream`
  had never compiled (a constructor used above its type; compiler limitation, not fixed here).
- [!] MD.4 ⛔ **for the gap-2 owner:** under wasm32 every bool read back out of a dict or list is
  true (the box pointer escapes `unbox_elem`, because `nova_unbox_cannot_be_box`'s region is never
  reserved there). PRISM works around it in `prism_node_attr_bool`; the runtime fix is not made.
- No compiler or runtime file touched; gap 2 state above is unchanged.

## ▶ CHECKPOINT (2026-12-12) — TWO-ACCOUNT HANDOFF + TRACKER CATCH-UP (no code change)

**Read [`COORDINATION.md`](../COORDINATION.md) first.** Two accounts now take turns on this repo; that
file holds the claims board and the handoff log. Task status stays here.

**Where things stand right now**
- `master` = `91f1c3b3`. C-01 Stage 2: **gap 1 closed** (`1f77ebf1`, 2026-09-27), **gap 3 open**.
- **Gap 2 milestone 1 is DONE but NOT on master.** It lives on branch `claude/c01-gap2-untag-pass`
  (`9b94052c`, 2026-12-12): the consumer/untag pass, 8 gated coercion edges, new runtime
  `nova_rt_untag_int`/`div_i64`/`mod_i64`. That branch also carries its own update of the
  2026-09-27 entry below and the design doc `C01_GAP2_UNTAG_PASS.md`. Gate-off byte-identical per
  its commit message; **`nova_ci.ps1` was not run** on it.
- `NOVA_EMIT_TAGS` stays OFF until gap 2 milestone 2 (container egress, runtime HOF egress, `bool`
  into `any`, wasm symbols) and gap 3 both close.
- **Next:** owner decides on reviewing/merging the gap 2 branch, then gap 2 milestone 2 item 1
  (container egress contract) on that branch. Nothing is started until the owner says go.

**Backfill — 2026-09-10 to 2026-09-18 deep-audit campaign (was never ticked here).** Source: the
commit messages and the ledger in `FABLE5_DEEP_AUDIT_2026_09_12.md`. ⚠️ That ledger's tally
("24 of 52 closed") was last re-counted at `95d88a6f`; later commits closed more items than its OPEN
table shows. Re-count it before relying on it.

| commit | date | what landed (per its message) |
|---|---|---|
| `7768e75b` | 09-10 | site docs synced with 338 commits |
| `85c7fdab` | 09-13 | 25 audit fixes: 3 heap overflows, 2 null-deref segfaults, 1 gate that never ran |
| `95d88a6f` | 09-13 | per-finding audit ledger added |
| `23ffdf12` | 09-13 | 19 more: R-04 OOM paths, R-05, R-08, R-12, R-20, concurrency batch (R-09/14/15/16/19), C-06, C-12 |
| `80dfe285` | 09-13 | C-07 typed indexing, C-08 typed lambdas, C-19 package integrity, C-25 DWARF floats |
| `0e2eabc2` | 09-14 | R-21 netpoller on poll(), R-25 WebSocket/HTTP fixes, C-22 LSP on real types, C-21 parse cache, R-24, N-02, C-01 plan |
| `40342e14` | 09-14 | C-01 stages 0/1/3: golden oracle, runtime tag tolerance (gated) |
| `49f3bc24` | 09-17 | R-21 epoll backend, IPv6 connect (IPv6 listen reverted) |
| `44c65848` | 09-17 | R-22 per-carrier allocation magazines (second attempt, N>1 gate green) |
| `2fd7fa8a` | 09-17 | IPv6 listening fixed (Windows accept() buffer) |
| `06df0515` | 09-17 | C-23 M1: per-call-site types retained (bookkeeping only) |
| `5c96ab38`..`ab9ae778` | 09-18 | C-01 Stage 2: runtime tag-safety audit + fixes, 19 producer rows wired, full-corpus trial found the 3 structural gaps |

**Also on master since 2026-09-27 (no tracker impact):** `712d4897` (11-09) and `91f1c3b3` (12-12)
changed, then restored, the public author name; `de3918bb` (11-16) fixed site GitHub links;
`1932b886` (12-12) removed 425 stale Kotlin bootstrap files and updated 52 PRISM UI modules plus
`NOVA_LANGUAGE_FEATURES.md` and `REACTOR_MASTER_PLAN.md`.

**Stale docs:** `RESUME_HERE.md` (2026-09-07) is superseded by this file and `COORDINATION.md`.

---


## ▶ CURRENT FOCUS (2026-12-12) — C-01 STAGE 2, GAP 1 CLOSED, GAP 2 MILESTONE 1 LANDED (gate still OFF)

The 2026-09-18 full-corpus tagged-gate trial (`ab9ae778`, diagnostic-only, no source touched)
found Stage 2's "19 producer rows wired" was the wrong shape of done — three STRUCTURAL gaps,
not missing rows. Status:

1. **Row 1's rule was inverted — FIXED this commit.** It tagged every int argument to a
   `nova_rt_*` callee except a small address-hazard denylist, instead of tagging only genuine
   `any`-typed params (171 builtins were wrongly eligible; 101 have no `any` param at all —
   `str_repeat`'s `count`, `tls_connect`'s port, `nova_rt_const_get`'s slot index). New
   `ir_builtin_any_param` (`nova_compiler.nova:23576`), mechanically derived from all ~1400
   lines of `ti_build_stdlib()`/`ti_build_stdlib_ext()` (252 builtins, 309 (name,idx) `any`-param
   pairs, cross-referenced against live lowering via `resolve_runtime_fn` — confirmed live at
   `:12670`/`:14206`, not the dead CodeGen), now ANDs with the existing
   `ir_tag_addr_param_unsafe` denylist at row 1. Verified: reconverge gen5==gen6 byte-identical
   (gate off, zero behavior change); a `str_repeat("ab",3)` probe with `NOVA_EMIT_TAGS=1`
   reproduced the bug pre-fix (printed "ab" 7×, i.e. count 3 tagged to 7) and confirmed fixed
   post-fix (3×, correct).
2. **No consumer/untag catalogue — MILESTONE 1 LANDED 2026-12-12 (branch
   `claude/c01-gap2-untag-pass`); milestone 2 OPEN.** Full design + results:
   [`C01_GAP2_UNTAG_PASS.md`](C01_GAP2_UNTAG_PASS.md). Core rule: int decode is NOT idempotent (a raw
   odd int is bit-identical to a tagged one), so every fn param/return gets ONE ABI from the callee's
   own view and each edge coerces to it; an untag only ever touches a register whose `rt` is
   explicitly any/val. Eight gated edges: call args (declared kind beats the fpt union), returns,
   trampoline int returns, dyn_call results, closure captures (audit row 19), f-string int->str,
   typed-int `/` `%` (new raw `nova_rt_div_i64`/`mod_i64`), channel-send payload (row 2 was
   unreachable). New runtime `nova_rt_untag_int`. `show(5)` now prints 5. Gate ON: core CI 54/64
   match the gate-off reference (master gate-on 46), `value_model_ptr_golden` 127/145 (master 46;
   all 18 left are gap 3). Gate OFF: self-compile fixpoint byte-identical; master vs new IR
   byte-identical on the compiler source and on all 4,453 test programs (default RC mode, which is
   now FULLRC; the `NOVA_NO_FULLRC=1` mode checked on the 64 core tests); runtime additions
   ASAN+UBSAN clean. Adversarially reviewed (REJECT -> 3 findings fixed or attributed). **Milestone 2
   (blocks the flip):** container egress contract (int lists / struct fields / dict values stored raw
   but read as `any`), runtime HOF egress (raw elements into trampolines, which is why trampoline-arg
   untag was tried and reverted), `bool` into `any`, wasm runtime symbols. Not yet run: full
   `nova_ci.ps1` both modes (no PowerShell on the Linux host used).
3. **`ir_tag_int_reg` emits raw `shl`/`bitor` instead of calling the exported overflow-safe
   `nova_rt_tag_int` — OPEN.** Why `nova_rt_tag_int` (C-01-P1) is called from zero sites today:
   nothing on the compiler side calls out to it. Tracked, not fixed (`ir_tag_int_reg`'s own doc
   comment at `nova_compiler.nova:23638` explains why a branch-free lowering isn't achievable at
   that call site without CFG-splitting support `ir_infer_block` doesn't have).

`NOVA_EMIT_TAGS` stays unset (gate off) until all three close — see
`NOVA_DESIGN/C01_TAGGED_VALUES_MIGRATION_PLAN.md` / `C01_COMPILER_PRODUCER_AUDIT.md` /
`C01_FFI_NO_TAG_LIST.md` for full derivation detail. Next: gap 2 milestone 2 (container egress
contract), then gap 3.

⚠️ **This file was last updated 2026-08-30, a month before this entry** — the deep-audit campaign
(2026-09-11 to 2026-09-19, 50+ findings across `nova_compiler.nova`/`nova_runtime.c`, commits
`4897de37`..`ab9ae778`) ran without ticking this tracker. Not backfilled here — out of scope for
this commit — flagged so the gap is visible rather than silently continuing.

---

## ▶ CURRENT FOCUS (2026-08-30) — ✅ **CI IS 17/17 GREEN. CROSS-PLATFORM CAMPAIGN COMPLETE.**

**`ffc3e88f` — run `completed / success`, 17 of 17 jobs.** The compiler compiles ITSELF to a
byte-identical fixpoint AND passes its full test suite on four platform/arch combinations, gated in
CI on every push:

| target | object format / libc | reconverge | full suite |
|---|---|---|---|
| `x86_64-pc-windows-msvc` | PE / MSVCRT | ✅ (local arc) | ✅ 3592/0 **NORMAL + FULLRC** |
| `x86_64-unknown-linux-gnu` | ELF / glibc | ✅ CI (3-pass) + **UBSan gate** | ✅ 4 shards |
| `aarch64-apple-darwin` | Mach-O / libSystem | ✅ CI (3-pass) | ✅ 4 shards |
| `aarch64-unknown-linux-gnu` | ELF / glibc | ✅ CI (3-pass) | ✅ 4 shards |

That closes **5.1**, **5.2** and **5.7**. "Needs hardware" was wrong for all of them —
`macos-latest` is Apple Silicon and `ubuntu-24.04-arm` is free for public repos.

### ⛔ The finding that matters more than the green checkmarks

The campaign closed **three bugs that were live on EVERY platform**, each of which only ONE platform
could expose. Throughout, the same-platform gates — 3592 tests × 2 memory modes × a byte-identical
fixpoint — were **green**:

| bug | why it was invisible elsewhere |
|---|---|
| `+` on two ints could return a **string pointer** | the heap sits ~10^14 on Win/Linux, far from integer data; macOS loads its image at 4.3e9 |
| **signed-overflow UB** in `nova_rt_add/sub/mul` — argon2id hashed the same input differently | UB: Apple clang and Ubuntu clang were each *entitled* to a different answer. **ASAN and MSan cannot see this class; only UBSan can** — now a blocking gate |
| **borrowed `const char*`** in the coverage/profiler tables | Linux/Windows leave freed bytes intact; Darwin reuses them |

**Cross-platform CI is a CORRECTNESS ORACLE, not a packaging chore.** And: `timeout` was never
actually killing anything (the runtime catches SIGTERM), so Linux and aarch64 had *never once*
completed a full suite — a suite that never finishes reports no failures, which looks exactly like
passing.

### ✅ 2026-08-30 — WEAPON PARITY IS COMPLETE: the last three open items are closed

The plan's feature tables were already green; three items remained in its **prose**, invisible to a
table-level summary. All three are now closed and gated, arc green (reconverge byte-identical,
3592/0 both modes).

**1. `match true` parser defect — and it was not what the note claimed.** `match true` with
comparison arms is not valid NOVA at all: a comparison is not a pattern, and the guard form
`_ if n < 0 => ...` already works. The REAL defect was `parse_match_stmt` testing
`if tk == FAT_ARROW` with **no else** — a missing `=>` fell through silently and the remainder of
the file was parsed as that arm's body, so one bad arm cascaded across ~85% of a 700-line file.
Fixed with a NEWLINE carve-out: an omitted `=>` before an indented **block body** is legal and must
keep falling through. ⛔ My first version errored on that legal form and **silently truncated
functions** — clang rejected the IR (`use of undefined value '%while_body3281'`) while the compiler
exited 0, emitted no error (the parse error landed in an imported module's discarded error list),
**and reconverge stayed byte-identical**. The compiler still compiled ITSELF fine; it only
miscompiled other programs. `parse_receive_stmt` shared the bug; `parse_match_expr` was always
correct (it used `expect()`). Gated on the ERROR COUNT (exactly 1), not on rejection — the broken
compiler "rejected" too.

**2. wasm carve resynced — 40 build errors → 0.** All POSIX declarations the freestanding shim
never gated, plus a `nova_task_arena_cleanup` redefinition that appeared once the runtime began
defining it on the POSIX path. Live wasm execution is unblocked; the canvas gate self-upgrades.

**3. 3.1 polyfield — closed after FIVE attempts.** Three parts, all keyed off the address-taken set:
the escape analysis keeps a struct passed to an address-taken function on the **heap**; the return
type stops being seeded from `fpt`; and the field read resolves **by name**. The unlock: 
`nova_field_get_or` was ALWAYS correct (reads slot 0 as the type hash, boxes floats/bools) — its
guard is `nova_mem_find_tag == NOVA_MEM_STRUCT`, so a SROA'd **stack** struct was rejected. That
alone defeated the third attempt; part 1 is what makes it reachable. Trigger is deliberately narrow
(address-taken only, not "callee has `any` params" — in NOVA unannotated is the norm and that would
have stripped SROA almost everywhere). Gated on BOTH call paths: parts 1+2 alone made the closure
call right while the direct call printed `4609434218613702656`.

⛔ **The process failure worth keeping.** That fix was written, judged ineffective, and REVERTED —
on evidence from a build that never happened. `nova_compile_file` skips the compile when the output
`.ll` exists and is newer than the unchanged source, so every re-test relinked a stale artifact and
a debug `print` inserted into the compiler never fired. **Delete outputs and set `NOVA_NO_CACHE=1`
before testing a compiler change.** Third stale-artifact incident in this codebase.

**New gate — `_posix_typecheck.ps1` (arc stage 1b).** Compiles `nova_runtime.c` in a Linux
container in three configurations (POSIX+OpenSSL, POSIX no-OpenSSL, wasm32 carve). It exists
because large regions sit behind BOTH `#else of #ifdef _WIN32` AND `#ifdef NOVA_HAVE_OPENSSL` and
were therefore never compiled on this box — which let a call to `SSL_set1_ip_asc` (a function that
does not exist in OpenSSL) reach master and fail 20 of 25 CI jobs. Skips cleanly without Docker.

### ✅ 2026-08-30 — the last deferred limitation is CLOSED, and CI is now a real gate

**`https` no longer blocks its carrier.** All nine OpenSSL call sites now park on the netpoller
instead of pinning the carrier thread: the builtin `http_get`/`http_post` path *and* the forge
`tls_*` builtins (`tls_accept`, `tls_connect`, `tls_connect_alpn`, `tls_upgrade`, `tls_send`,
`tls_recv`, `tls_send_bytes`, `tls_recv_bytes`), handshake included — `SSL_connect` on a blocking
fd is several round trips with the carrier held.

⛔ **The park direction comes from `SSL_get_error`, never from which call was made.** The TLS record
layer renegotiates mid-stream, so `SSL_read` can return `WANT_WRITE` and `SSL_write` can return
`WANT_READ`. Parking on the operation's "natural" direction deadlocks until the peer gives up —
load-dependent and near-unreproducible. That is *the* classic non-blocking-OpenSSL mistake, and it
is why the retry classifier keys off the error code.

**Two pre-existing bugs found while in there:**
1. **`http_get` had NO hostname verification.** `SSL_VERIFY_PEER` validates the chain but not the
   name, so any attacker holding any CA-issued certificate could MITM it. Added `SSL_set1_host`,
   with `SSL_set1_ip_asc` for IPv4 literals — using `set1_host` on an IP compares it against the
   DNS names and rejects every certificate, i.e. swaps a too-weak check for a too-strong one.
2. **Short writes silently truncated requests.** Callers tested only `< 0`, so a partial `send()`
   lost data instead of erroring. Both write paths now loop to completion.

**Verified:** a 21-assertion probe drives the REAL helper code (sed-extracted from the runtime, so
there is no copy to drift) against a scripted fake OpenSSL — including the direction bug, retry
argument stability, `ZERO_RETURN`-is-EOF, and that a terminal error is not retried forever. Full arc
green: reconverge byte-identical, 3592/0 in BOTH modes. **Caveat stated plainly: this machine has no
OpenSSL toolchain (WSL has no compilers, sudo needs a password), so the `#ifdef NOVA_HAVE_OPENSSL`
code COMPILES only in CI.** Windows builds SChannel and never sees it.

**CI: 17 → 25 jobs, and 13 of the old 17 were not actually gating.**
- `posix-full-suite` (12 jobs) and `linux-arm64-selfhosted` carried `continue-on-error: true`. They
  passed honestly, but could not turn the board red. **Both are now blocking.** A board that cannot
  go red is a dashboard, not a gate.
- **Intel macOS added** (`macos-15-intel`, 4 shards, non-blocking until it passes once) with a new
  `nova_compiler_macos_x64.ll` seed. ⛔ `macos-13` — the label most docs and priors still name — was
  **RETIRED 2025-12-04**; `macos-15-intel` is itself available only until **August 2027**.
- **`posix-fullrc` added** (ubuntu-latest, 4 shards): FULLRC had Windows-only coverage, so a leak
  that manifests solely on POSIX went unseen. `NOVA_T8_FULLRC` is read by the COMPILER at compile
  time, which is what makes this cheap.

**Known flaky test inside a blocking gate:** `forge_tls_upgrade_test` makes three live internet
calls (example.com, self-signed.badssl.com). It guards against a connect failure but not a
mid-handshake stall; it failed one arc and passed the next on identical code. Loosening it means
weakening a MITM assertion, so it is recorded rather than silently relaxed.

**Linux-ARM64 passed on its FIRST run with zero porting work.** A proactive sweep had already
confirmed no x86 intrinsics, no `immintrin.h`, and correctly arch-guarded asm — the AAPCS64
fiber-switch was the only arch-specific code and was already correct. Contrast macOS, which took
four real bugs (`st_mtim`, `epoll`→kqueue, Mach-O asm, and the bitwise pointer bug).

**TIER 3 STARTED — `NOVA_T8_FULLRC` now runs in CI and is BLOCKING on Windows** (3592 PASS / 0
FAIL on its first run). It had zero CI coverage on any platform before 2026-08-28. Still Windows
only; POSIX runs NORMAL alone, and Windows CI still never reconverges.

**TIER 2 ✅ CLOSED — the full ~3,571-test suite on POSIX.** macOS: 205 → 59 → 45 → **0 fails**.
Early failures were all HARNESS, not NOVA (a glob scoring negative tests as failures, a 25s cap on
deliberately-slow crypto, ignored FFI link directives, server tests run concurrently that starved
their own green schedulers). **The residue was NOT the harness — it was two real soundness bugs,
both now fixed** (`da9e1752`, 2026-08-28):

1. **`e897e4e3` + `7077d90b` — an integer landing in the program image was read as a STRING.**
   `nova_is_readable_str` decided int-vs-string by ADDRESS RANGE. macOS loads the image at
   4.295e9, inside the range programs compute in, so ~1,076 dynamic ops per run of
   `int_ptr_soundness_repro` were string-concatenated instead of added. Windows (1.4e14) and Linux
   (9.4e13) load far above it, so the identical latent bug was simply **unreachable** — they passed
   *by luck of the loader*, not by soundness. Grepping the bug's SHAPE found **three** such range
   tests, not one (image 5.4 MB, `nova_strpool_contains` 256 KB, small-int cache 80 KB); all three
   now identify strings by an 8-byte magic prefix, i.e. by CONTENT. All three POSIX seeds
   regenerated — they carry the compiler's own emitter, so a stale seed would have made the fix
   look ineffective on macOS for a third time.
2. **`83572125` — SIGPIPE was KILLING every POSIX server test.** `send()` to a hung-up peer
   terminates the process by default; the client then waited for a reply that could never come, so
   it presented as a client TIMEOUT. Windows has no SIGPIPE, which is why the whole class was
   invisible locally. Proof it was a kill and not slowness: raising the cap 60s→150s changed nothing.

**TIER 2 CONTINUED (2026-08-29) — the residue was FOUR more real bugs, all now closed.** Once the
suite could actually report (see the harness note below), every remaining failure resolved to a
genuine defect, not flakiness:

3. **`74eefdb3` — an in-process HTTP server could not serve one request on POSIX.** Two bugs:
   Linux `accept()` returns a socket that does NOT inherit `O_NONBLOCK` (macOS/BSD does), so the
   green retry path was unreachable and `recv` blocked the carrier inside libc; and the builtin
   `http_get`/`http_post` used raw blocking syscalls, so a task parked in `tcp_accept` in the same
   process could never resume. Proof was the kernel socket table: `LISTEN Recv-Q 1`,
   `ESTAB Recv-Q 114`, every thread in `futex_do_wait`.
4. **`bfd9ab95` — stack-overflow containment was unsound on ALL THREE platforms.** Guard page +
   `siglongjmp` cannot work: the fault lands wherever the recursion was, frequently inside libc
   `malloc` holding its arena mutex. POSIX deadlocked; Windows threw an intermittent `0xC0000005`.
   Replaced by an SP-vs-floor check at function entry — what Go and HotSpot do — raising an
   ordinary panic at a point the runtime CHOSE. **Emitted only into `spawn`-reachable functions**
   (reusing `ir_green_reachable`), so the perf gate still reports 0 dynamic ops: 5 checks across
   10 functions in the test. `_stackovf_test` went from PASS-at-1-carrier/HANG-at-2-and-4 to PASS
   at 1, 2 and 4. Windows deliberately keeps `__except` — `CreateFiberEx` takes the PE reserve, so
   no reliable floor exists there and inventing one would be a guess.
5. `hot_load("x.so")` loaded on macOS and failed on Linux (`dlopen` won't search `.` for a
   slash-less name). Fixed in the runtime, not the test — it was a portability wart in NOVA's API.
6. `benchx` asserted on the host's clock speed (integer `ns_per_op` truncates to 0 on fast
   hardware); now driven with synthetic inputs.

**THE HARNESS WAS HIDING ALL OF IT.** `timeout N` sends SIGTERM, which the runtime CATCHES and
drains without exiting — so a hung test ignored its cap and consumed the whole 330-minute job.
Linux and aarch64 had therefore NEVER reported a full-suite result; their 879 passing tests were
always there, invisible behind one unkillable process. `timeout -k` fixed it (`5fa58317`), and the
platforms began reporting immediately. **Kill-on-timeout is a project rule that POSIX silently was
not honouring, because the mechanism had never been tested against a process that ignores SIGTERM.**

**A CHECK CAN BE WRONG WHEN THE CODE IS RIGHT.** `linux-selfhosted` reconverge was still 2-pass,
comparing the SEED's output against the seed-built compiler's — two different emitters — so it
diverged on ANY codegen change. `linux-arm64-selfhosted` and `macos-selfhosted` (both 3-pass)
passed the identical commit, which is what proved it. Fixed in `fee583c3`.

**Method note, learned expensively:** two prior theories died from reasoning instead of measuring
(one relocated the *arena* when the collision was with the *executable*). What worked was a 20-line
C probe that `#include`s `nova_runtime.c` and calls the suspect function directly — it reproduced
the macOS bug **on Windows** in three minutes. The platform decides only whether a bug is
REACHABLE, never whether it exists.

**RESOLVED.** Linux hit the 180m cap (now 330m); `linux-arm64-selfhosted` reconverged
byte-identical but its unsharded full suite stalled at 3525/3570 on the serial server tests — the
SIGPIPE cluster, and (2) was indeed the fix. Both confirmed green; POSIX is now sharded 4 ways so
no single job carries the whole suite.

**Two more real bugs surfaced after that and are also closed** (`ffc3e88f`):

7. **Signed-overflow UB in `nova_rt_add`/`_sub`/`_mul`** — argon2id returned a *different hash for
   identical input* on macOS. BLAKE2b is defined on unsigned wraparound and so overflows constantly
   by design; signed overflow is UB, so the two clangs computed different answers and both were
   correct C. Fixed with `(int64_t)((uint64_t)a + (uint64_t)b)`. **ASAN (Linux and macOS) and MSan
   were all clean while the failure reproduced** — three clean sanitizers plus a failing test means
   a class those tools do not cover. New BLOCKING `ubsan_gate.sh` on the Linux job (UB is a property
   of the SOURCE, so one instrumented run protects all three platforms).
8. **`NovaCovLine`/`NovaProf` stored borrowed `const char*`** into NOVA strings the runtime does not
   keep alive. Tables now own their strings. `nova_cov_table` deliberately left alone — it compares
   by pointer identity and is fed by compiler-emitted `@.str` literals.

---

## ▶ PREVIOUS FOCUS (2026-08-27, later) — CROSS-PLATFORM: Linux ✅ · macOS ✅ · Windows CI open

**NOVA now builds, SELF-HOSTS to a byte-identical fixpoint, and passes its core suite on Linux
x86_64 and macOS ARM64 — gated in GitHub Actions, not claimed.** This closes plan items **5.1**
and **5.2** and substantially closes **5.7**.

| job | runner | result (`ca1542a1`) |
|---|---|---|
| `linux-selfhosted` | ubuntu-latest | ✅ build · native triple · **reconverge gen5==gen6** · core suite |
| `macos-selfhosted` | macos-latest (**real Apple Silicon**) | ✅ **reconverge byte-identical (3-pass)** · **62 PASS / 0 FAIL / 0 SKIP** |
| `windows-full-regression` | windows-latest | ❌ full 3,590 suite fails at ~35 min (NOT a timeout) — diagnostics only just landed |

**"Needs hardware" was never true.** GitHub's `macos-latest` is arm64, so it supplies both the
macOS and the AArch64 evidence for free. `ubuntu-24.04-arm` (also free for public repos) would
close linux-aarch64 and finish 5.7.

**macOS had NEVER built before this date.** Four real bugs, each hidden behind the previous FATAL
clang error — which is why they could only be found one CI round-trip at a time:

1. `st_mtim` → `st_mtimespec` (Darwin predates POSIX.1-2008)
2. `<sys/epoll.h>` does not exist on Darwin → a **kqueue netpoller**. Not mechanical: kqueue
   reports one event per *(fd, FILTER)* where epoll reports one combined mask per fd, so results
   must be COALESCED or the netpoller double-wakes its task
3. Mach-O asm: ELF `.type`/`.size` are rejected outright, **and** Mach-O underscore-prefixes every
   C symbol — the second produces NO compile error and would have been a link failure one round later
4. **The bitwise type bug — the real one.** All five bitwise ops were absent from `ir_infer_one`,
   so results stayed untyped and downstream `+` fell into `nova_rt_add`, which decides
   int-vs-pointer by ADDRESS RANGE and *dereferences*. `+` on two ints could return a STRING
   POINTER. Latent on every platform; x86_64 only ever guessed right because its heap sits ~10^14,
   while macOS ARM64 maps the arena at ~4*10^10 — the same range as an ordinary bitmap.
   Fixed `7ffeaf6c`, full arc green (reconverge byte-identical, 3592/0 both modes). Also a PERF
   fix: every shift/mask-derived add was a function call instead of one instruction.

**Two bugs, one shape.** The bitwise bug hid on x86_64 because the heap happened to sit far from
integer data; the `timeout` bug hid on Linux because coreutils happened to be installed. Both were
latent everywhere and needed a *different platform* to expose them. A green suite on one platform
cannot catch this class — 3592 tests × 2 memory modes × a byte-identical fixpoint all passed while
the bitwise bug was live.

**Scope honesty:** Linux/macOS run the **60-test core suite**, not the full 3,590. So the defensible
claim is *"the NOVA compiler builds, self-hosts and runs correctly on Windows, Linux and
macOS-ARM64"* — NOT "the whole stack works everywhere". The full suite is Windows-only today; the
runner is nearly portable (only `$NovaLinkFlags = "-lws2_32 -ladvapi32"` is Windows-specific), so
full parity is a tractable follow-up, not a rewrite.

---

## ▶ PREVIOUS FOCUS (2026-08-27) — WEAPON PARITY: the last 8 items, THROUGH THE FULL ARC ✅

Owner directive: develop 1.6 → 5.6 without stopping, then ONE full arc for all of it. **DONE.** All eight
are implemented, gated, and have now cleared the arc: reconverge `gen5.ll == gen6.ll` byte-identical
(23,186,075 bytes; gen3_test.exe reinstalled from gen5), then `nova_ci.ps1` ALL GREEN — every sub-gate
plus the full regression in **BOTH** memory modes, **3592 PASS / 0 FAIL / 0 SKIP** each
(NORMAL + `NOVA_T8_FULLRC`), wall time 1468.9 s for the FULLRC leg.

| # | item | state |
|---|---|---|
| 1.6 | null ≠ 0 | **✅ DONE 2026-08-27** — the 4-day-old unexplained cause FOUND. Gate `_null_absence_gate` 5/5 (CI 2m) |
| 1.7 | RC cycle collector | **✅ DONE 2026-08-27** — exit reclamation + proof-gated `cycle_collect()`. Gate 7/7 (CI 2m2) |
| 2.5 | extended `@comptime` | **✅ DONE 2026-08-27** — lists/for/break/builtins/str+list folding. Gate 9/9 (CI 2m3) |
| 3.1 | scalar float parity | **✅ DONE 2026-08-27** — 3 experiment flags removed, now default. Gate 9/9 (CI 2k9) |
| 4.3 | preemptive scheduling | **✅ DONE 2026-08-27** — green-reachable loops only; spawn-free code stays UNinstrumented so GATE 4/5 is unaffected. Gate 5/5 (CI 2m4) |
| 4.7 | distributed channels | **✅ DONE 2026-08-27** — was already built; wire format converged onto the lossless term codec + version byte. Gate 7/7 (CI 2m5) |
| 5.5 | bundled toolchain | **✅ DONE 2026-08-27** — resolver (`nova_find_clang()`) already existed from `ba86be42`, no compiler change needed; this pass finished `tools/bundle_toolchain.{ps1,sh}` and `_toolchain_bundle_gate.ps1` (6/6 cases incl. PATH-scrubbed build), now wired into `nova_ci.ps1` as stage 2m6 and ALL GREEN there. Dev bundle 202.0 MB, shipping release bundle 81 MB (unchanged) |
| 5.6 | Prism → Canvas | **✅ DONE 2026-08-27** — renderer + native KAT + JS decoder + gate all green |

**Known non-failures in the CI tail** (unchanged from before this campaign, and NOT regressions):
`SUSPECT-OUTFAIL` lists `_kat_null_absence` because the regression runs it WITHOUT
`NOVA_FIRSTCLASS_NULL=1`, so printing `FAIL` there is the correct behaviour — the gate that *does* set
the flag passes 5/5. `_kat_http_redirect` / `_kat_http_cookie` and the two `SUSPECT` (no-stdout) entries
predate this work. Also excluded from the orphan manifest as pre-existing broken (never gated, tracked
for a separate fix): `distributed_serialize_test` (hangs — no network peer) and `distributed_spawn_test`
(assumes a spawn-dispatch protocol `node_recv` does not provide) — the same two `_remote_gate.ps1` skips.

### 1.6 — the "cause still unidentified" was ONE LINE, and it was not where anyone looked

Four days of investigation attributed 11 tree/list TIMEOUTs to the `dict_get` absent-value producer.
Three theories were built on that and all three were falsified; the producer change was reverted as
having made things *worse* (28 FAIL → 32 FAIL). The actual cause was in `nova_rt_truthy`:

```c
if (nova_is_box(v)) {
    if (bx->kind == NOVA_BOX_FLOAT) { ... }
    return 1;                      // <-- a NULL box is TRUTHY
}
```

A null box is a non-NULL heap pointer, so `while cur` over an absent `next` never terminated. The
producers were never the bug. **The lesson is the one this project keeps re-learning: the failing
assertion named the wrong place.** The 2026-08-25 float work reached the identical conclusion from the
opposite direction ("diff the whole module, not the function the error points at").

**What made the two "irreconcilable" requirements reconcilable.** The plan recorded these as a
contradiction in the representation:

    let z = 0;  z == null      must be FALSE
    node.next == null (unset)  must be TRUE

They only conflict if `==` is the sole operation considered. Absence keeps its own identity under `==`
while COERCING to zero everywhere a number is wanted — falsy, arithmetic-zero, orders-as-zero. That is
Python/Ruby/JS/Lua semantics for nil plus JS's arithmetic coercion, and it makes both hold at once.
Fixing truthiness and arithmetic FIRST is what makes the producer change safe; doing the producers
first is exactly what measured worse.

Also landed: `nova_rt_dict_get_abs` / `nova_rt_field_get_abs` / `nova_rt_index_get_abs`, each a thin
wrapper over a SHARED probe core (`nova_dict_get_or`, `nova_field_get_or`) so the legacy and
absent-as-null readers cannot drift about what "found" means. Selected at COMPILE time via the emitted
symbol, not by a runtime env read — a shipped binary has one definite behaviour.

### 1.7 — detection and collection need DIFFERENT predicates, and that is the whole design

The refcount test ("is every reference internal?") is useless for FINDING a cycle here: an escaping
local is never dropped, so a live A↔B pair measures rc=2/internal=1 and reads as clean. Detection
therefore uses Tarjan, as before.

But the same test is exactly right for AUTHORISING a free, because it errs in the safe direction — a
stale count pushes `sum_rc` ABOVE `internal`, so the SCC is KEPT. Under-collection is a leak we already
had; over-collection is a use-after-free. So:

* **exit-time reclamation** (`NOVA_CYCLE_COLLECT=1`) frees every detected cycle — sound because
  nothing is reachable once main returns, and requiring the proof there would reclaim almost nothing;
* **`cycle_collect()`** works mid-program and REQUIRES the per-SCC proof. It refuses (returns −1) when
  the detector is unarmed or when >1 carrier is running — the analysis reads every live object's
  fields while another carrier may be mutating them, and NOVA has no safepoint to stop the world at.

Freeing order is made irrelevant by severing every intra-SCC edge across the whole set BEFORE any
free; interleaving sever-and-free per object would reopen the use-after-free window. The traversal was
generalised to hand the visitor the SLOT ADDRESS so severing reuses it — a near-copy of a walk that
must stay structurally identical to `nova_rc_free` is precisely the duplicate that drifts and, once it
can WRITE, corrupts.

### 4.3 — why this is affordable, which is the only interesting part

The runtime's own comment said NOVA does not instrument every loop because it would tax the native hot
path. That is right, and it is why the compiler emits the check ONLY into functions reachable from a
`spawn`. Code that cannot run in a green task cannot starve one. Same reasoning that keeps
`nova_rt_stack_enter` out of native prologues, and the gate asserts the negative directly: a spawn-free
compute program must emit ZERO checks.

`spawn f(...)` never names `f` in the emitted call — it lifts the call into a nested function and
spawns that, so the root is recovered by walking `nova_rt_spawn` → `field_get __fn_ptr` →
`make_closure` backwards. Propagation follows DIRECT calls only; an indirect call is not followed,
which is a fairness gap, not a correctness one.

**Second capability, not a side effect:** `kill()` on a compute-bound task previously could not take
effect — the runtime documented that. The preempt check reaches `nova_rt_reschedule`, which carries the
kill safepoint, so it now does.

### 4.7 — it was already built, TWICE, and the second copy was better

The plan had this as TODO/XL. The runtime already had connect/listen/bind/accept/send/recv/close/spawn
plus **nine** test programs — **six of which were never in the regression manifest.** Implemented but
ungated, for the fifth time in this campaign.

The one real defect was the wire format. `remote_send` framed through JSON, which has ONE number type,
so an integral float came back an int, an integer past 2^53 came back rounded, `bytes` could not cross,
and `null` was indistinguishable from `0` — flattening on a remote channel exactly the distinction 1.6
exists to establish. A *second* transport (`node_send`) already used the lossless binary term codec.
Converged `remote_*` onto that codec rather than adding a third format, with a version byte so an
incompatible peer gets a clean protocol error instead of a term-decode of JSON text into plausible
garbage.

Two smaller finds: both transports leaked their encode buffer (one bytes object per message), and
`node_connect`/`node_listen` were each registered TWICE in the builtin table — the dead earlier pair
advertising a one-argument `node_connect` the runtime cannot serve.

---

## BATCH ATTEMPT 2026-08-03 (late) — three items probed, ALL REVERTED, findings kept

Attempted as one batch. Every one produced a real finding; none produced code I was willing to
ship. Recording precisely so the next attempt starts ahead of where I did.

### 1. Tuple patterns in `match` arms — REVERTED
Parser (`pat_tuple`) and `ti_infer_pattern` support were straightforward. The lowering is the
problem: `pat_ctor` is handled at **~10 separate match-lowering sites** with their own
label/branch plumbing, and duplicating tuple logic across all of them is error-prone.

I tried to avoid that by desugaring ONCE in `parse_match_stmt`: rewrite a tuple arm to a WILDCARD
arm + a guard comparing elements + let-bindings for binders, wrapped in a `block` that binds the
subject to a temp so it is evaluated **exactly once** (referencing the subject expression inside
each guard would re-evaluate it — a side-effect bug). Blocks are an established desugar target
(`while` does it).

**It failed with `unknown identifier '__mtupN'`** — the block's `let` was not visible to the
`match` beside it, even though `ti_infer_stmt_inner` handles `block` by pushing a scope and
inferring statements in order. My model of parse-time block scoping is wrong somewhere; that is
the thing to understand BEFORE writing any more of this.

Also learned: **match-as-EXPRESSION is parsed by a different path** (`Expr("arm", ...)` around
line 2027) than `parse_match_stmt`, so any fix must cover both.

### 2. Multi-line lambda body in call position — REVERTED as NOT A PYTHON-PARITY GAP
`run(x =>` + newline fails, and so does `let f = fn(x)` + newline. Only statement contexts
(`spawn fn()` + indented body) accept a multi-line lambda body.

**But Python does not support multi-line lambdas either** — `lambda` is single-expression only;
you use a named `def`. NOVA is in the SAME position, and named functions passed as values work
(verified: `run(helper)` returns 7). So GATE 1 programs 5/8 are asking for something Python
itself cannot express, and this should NOT be counted against the "simpler than Python" claim.
Inline multi-line lambdas remain a nice-to-have, not a parity gap.

### 3. Sized numerics (LOCK-4 inc3c-part2) — REVERTED, and the gap is bigger than the plan implies
`nt_float_w()` exists in the source but is **never called**, and `ti_ann_to_type` has no `f32`/`f64`
case, so `let x: f32 = 1.5` fails with "expected f32, found float". Adding the two annotation cases
makes it compile — **and that is exactly why I reverted it.**

Measured after the change: `let a: f32 = 16777217.0` prints **16777217**, but true f32 gives
**16777216** (2^24+1 is the classic f32 integer-precision cliff), and `f32 0.1` prints `0.1` rather
than f32's `0.100000001490116`. So the annotation was ACCEPTED while storage stayed f64 —
**silently giving f64 semantics to code that asked for f32**, which is worse than the compile error
it replaced. Anyone doing DSP/GPU/graphics work would get wrong results with no signal.

**inc3c-part2 is f32 STORAGE, not f32 annotations.** The annotation is a ~6-line prerequisite; the
work is the storage/ABI/elem_kind path behind it.

Separately measured, still open (this is inc3c-part2's other half): **wrapping does not fire for
let-bound sized vars.** `let a: u8 = 250; let b: u8 = 10; let c = a + b` gives **260**, not 4; and
`i32` max+1 gives 2147483648, not -2147483648. The width is not propagated into the arithmetic when
the destination is unannotated.

## LOCK-11 struct-by-value FFI — ATTEMPTED, REVERTED, and the plan's sizing was RIGHT (2026-08-03)

**The bug is real and now MEASURED on two ABIs.** A `@repr(C)` struct used as an extern param lowers
to `ptr`, so NOVA hands C a POINTER where C takes the struct BY VALUE and the callee reads the
pointer's bits as its first field. Reproduced with a C host (`_ffi_byval_host.c`) taking
`Vec2{double,double}` and `Pair{int64,int64}` by value:

| Target | `vec2_sum(1.5, 2.25)` (want 3.75) | `pair_diff(10, 3)` (want 7) |
|---|---|---|
| Windows (Win64) | returns 3.75's BITS but renders as an int — a *separate* bug, below | 7 — correct **by accident** |
| Linux (SysV) | `129504125136932` (a pointer value) | `<struct>` — garbage |

Windows accidentally works for these because Win64 passes >8-byte structs BY REFERENCE, which is what
`ptr` happens to mean. SysV and AAPCS64 pass a <=16-byte struct in REGISTERS, so it is simply wrong
there — and a <=8-byte struct would be wrong on Windows too.

**MY ATTEMPT FAILED, and the reason is worth recording so nobody repeats it.** I emitted a real LLVM
aggregate type (`declare double @vec2_sum({ double, double })`) and passed it by value, on the premise
that *LLVM's backend would apply the target ABI for us* — which would have reduced three ABIs to a
marshalling exercise. **That premise is FALSE.** LLVM IR is NOT ABI-aware for aggregates: **clang does
C ABI lowering in the FRONTEND** (coercing structs into register pairs, adding `byval`/`sret`) before
it ever emits IR. A bare `{i64,i64}` parameter in hand-written IR does not acquire C's struct-passing
convention. The generated IR looked perfect and **segfaulted on Windows** and returned garbage on Linux.
Reverted — a crash is strictly worse than the status quo, which at least works on Win64.

Two real sub-findings kept from the attempt:
1. `@repr(C)` structs carry **NO leading type-hash slot** (raw C layout — field j is at slot j, not
   j+1). `get_ir_field_index_for` already encodes this distinction; any marshaller must match it.
2. **A separate, simpler bug:** an extern declared `-> float` returns its raw double bits correctly,
   but the call site does not carry the float type, so `str()` renders it as an integer
   (`vec2_sum` printed `4615626668101337088`, which IS 3.75's bit pattern). That one is a
   type-propagation fix, independent of the ABI work, and is worth doing on its own.

**Correct sizing (the plan had it right all along): LOCK-11 requires implementing per-target struct
classification in the compiler** — Win64 (<=8 bytes in one integer register, larger by reference),
SysV (eightbyte INTEGER/SSE classification, <=16 bytes in up to two registers), AAPCS64 (<=16 bytes in
registers, HFAs in up to four SIMD registers) — and emitting the same lowered signature clang would.
It is genuinely target-specific codegen, not a marshalling shortcut.

## FORGE PRODUCTION GAPS — 4 items that are OURS (compiler/runtime), not Forge's

Canonical audit: [`FORGE_PRODUCTION_GAPS_2026_08_03.md`](FORGE_PRODUCTION_GAPS_2026_08_03.md). It supersedes
the completion percentages in FORGE_STATUS / FORGE_BUILD_PLAN / FORGE_DEV_TRACK / FORGE_FEATURE_AUDIT (3-6
weeks stale). **Read its FIX STATUS section first** — the tables below it are the original findings kept as
evidence and do not reflect current code state on their own.

~38 FIXED/MITIGATED · ~16 OPEN · 1 PARTIAL · 2 N/A. Of the 4 that needed compiler/runtime surface,
**ALL 4 ARE NOW CLOSED** (verified against FORGE_PRODUCTION_GAPS FIX STATUS, 2026-08-06):

| # | Item | Sev | Status |
|---|---|---|---|
| F-1 | **Real TCP peer address** | **BLOCKER / security** | ✅ **CLOSED** `10818a43` — `tcp_peer_addr`/`tcp_peer_port` shipped; `mw_rate_limit` keys on real peer; `mw_rate_limit_trusting` resolves X-Forwarded-For right-to-left against declared proxies. |
| F-2 | **POSIX stack-overflow containment** | HIGH | ✅ **CLOSED** — `sigaltstack`+SIGSEGV/SIGBUS handler siglongjmps to `sigsetjmp` in POSIX fiber trampoline. Verified on real Linux. KAT `_stackovf_test`. |
| F-3 | **Software depth-guard** | HIGH | ✅ **CLOSED** — zero call sites on native is CORRECT (hardware guard page catches it); `stack_enter` emitted only for WASM/freestanding targets where there is no hardware guard. |
| F-4 | **DB pool leak on crash** | MEDIUM | ✅ **FULLY CLOSED** — task-scoped cleanup registry (`on_exit_send`/`cancel_on_exit_val`) drained by fiber trampoline on both normal and crashed exit. KAT `_kat_pool_crash`. |

## LOCK-4 inc3d — PACKED TYPED ARRAYS (2026-08-04)

`u8[]`/`i16[]`/`i32[]`/`f32[]` stored at their true element width. A thousand-element u8 array
occupies **1000 bytes**, not the 8000 a boxed list needs; the KAT asserts the byte count, not
just the values, because a test that only checked values would pass equally against an
implementation that stored everything as i64 and called it packed.

### The architectural decision, and why it is not a flag on NovaList

The plan allowed either "a new elem_kind per width" or "a width tag" on NovaList. Both are
wrong, for one specific reason:

> **NovaList's unboxed fast path is sound because the SLOT SIZE never changes — only its
> interpretation.** A conflicting append flips `elem_kind` to 0 and every alias immediately
> agrees, because the buffer layout is byte-identical either way.

Add a width and that invariant breaks. A `u8[]` receiving a float would have to **reallocate**
from 1-byte to 8-byte slots while other references still point at the old buffer. That is a
representation change under aliases, not a flag flip, and it is exactly where silent corruption
lives. The deopt path — the thing that makes the existing design safe — becomes the thing that
makes a width-carrying design unsafe.

So a packed array is **homogeneous by contract**: its element kind is fixed at creation, a type
mismatch is a compile-time error now that sized widths exist, and no deopt path exists at all.
A NovaList stays heterogeneous-by-default with an optimization. Every mature system draws the
same line — NumPy's `ndarray` is not a Python list, Java's `int[]` is not an `ArrayList`.

Cost of that choice, stated plainly: a new object kind means touching every tag dispatcher.
There are 14 of them. The load-bearing ones are all handled — `len_any`, `index_get`,
`index_set`, `elem_to_str`, `deep_copy`, `for_iter_init`, `hash`, and `rc_free`. Tag 16 is
collision-free (struct tags are always ≡5 mod 8; BYTES already took 8) and is intercepted
before the `&0x7` mask exactly as BYTES is, with the same structural validation plus a range
check on `kind`.

### Two bugs found while building it, both of which a value-only test would have missed

**1. Floats crossing into a builtin are BOXED.** The emitted call passes `%wbox`, not raw double
bits, so interpreting the argument as a double stored a pointer. The f64 kind hid this
perfectly: it round-tripped the pointer byte-for-byte and `str()` unboxed it on the way out, so
the value printed correctly while nothing had actually been stored as a double. Only f32 —
which narrows through `float` — exposed it. `tarray_set` now unboxes first.

**2. One C symbol cannot be typed two ways.** The float accessors were initially just a second
NOVA type scheme over the same symbol. That does not work: the register type deciding whether
`str()` lowers to `int_to_str` or `float_to_str` is assigned per CALLEE NAME in `ir_infer_one`.
They are now distinct symbols (trivial forwarders whose entire content is the name).

### A GENERIC-SYNTAX finding worth recording

`fn name<T>(...)` does not parse — NOVA's generic syntax puts the type parameters **before** the
name: `fn <T> name(...)`, as `std/core/collect.nova` has been doing all along. In a MODULE the
wrong form failed silently and truncated that module's exports: every function defined after it
became invisible to importers, with no error pointing at the cause. That is almost certainly why
the memory note claimed generics were "0x used in 280k lines" — that note is stale, and the real
obstacle was a silent failure mode rather than a missing feature.

### The NOVA-level surface is deliberately high-level

`std/collections/typedarray.nova` is not a thin `any`-typed wrapper. It uses a generic
(`fn <T> ta_of_list`), returns `Result` from every fallible operation (`ta_new`, `ta_at`,
`ta_put`, `ta_map`, `ta_filter`, `ta_find_index`, the reductions), and takes CLOSURES for
`map`/`filter`/`fold`/`any`/`all`/`find_index` so callers compose instead of hand-rolling index
loops. The raw builtins keep list convention (out-of-range reads 0) so the language stays
coherent; anything that can fail says so in its type. `ta_sum` on a float kind returns `err()`
rather than a plausible wrong number.

## `stack_enter` for WASM — DONE and VERIFIED BY EXECUTION (2026-08-04)

I was wrong to claim the harness had no WASM runner. It has a complete one
(`_wasm_node_probe.ps1`, `wasm_run.js`, `nova_runtime_wasm.c`) and it works — NOVA -> wasm ->
Node returns 5050. I had not looked hard enough before declaring the item unverifiable.

WASM has neither signals nor SEH, so the software depth counter is the ONLY containment there;
an unbounded recursion otherwise dies in an opaque engine trap. Native targets still emit
**zero** guard calls — the hardware guard page catches the fault for free, and a
load/increment/compare/store in every prologue and epilogue would be a permanent throughput
cost that GATE 4/5 measures. The gate asserts both halves.

Measured under Node, not inspected:

| depth (limit 8000) | result |
|---|---|
| 5000 | `RETURNED 5000` — the guard is transparent below the limit |
| 20000 | `GUARD FIRED (contained stack overflow)` |

Two implementation findings, both from running it rather than reasoning about it:

* **`exit()` was the wrong mechanism and HUNG.** It routes through `__wasi_proc_exit`, so the
  guard would only work on a WASI host; worse, a JS host that throws from `proc_exit` does NOT
  unwind the wasm frames, so control returned into `exit()`'s `for(;;)` spin and the module hung
  — strictly worse than the trap it was meant to replace. `__builtin_trap()` lowers to the wasm
  `unreachable` instruction: immediate, host-agnostic, reported as a clean RuntimeError.
* **A trap alone is not diagnosable.** Engine stack exhaustion and our guard both surface as a
  RuntimeError, so the message cannot tell them apart. An exported `nova_rt_stack_overflowed`
  flag is what lets the host distinguish them, and it is what the gate actually asserts on.

Wired as CI stage **2l**.

## Typed arrays — ALL 14 tag dispatchers now covered

The initial landing wired the 8 load-bearing ones. The rest are done: `contains` (element
membership, not string containment), `for i, v in a` (index/element pairs at the true width),
`json_stringify`/`json_pretty` (a typed array HAS a canonical JSON form — an array of numbers —
unlike bytes, which only get a diagnostic placeholder), `term_encode` (as a list term, so values
survive the wire rather than a pointer-valued INT term), `slice` (a NEW same-kind packed array,
clamped — not a list and not a view), and `secret_span` (raw element bytes, so LOCK-7 `@redact`
can actually zero key material held in a typed array instead of silently skipping it).

KAT `_kat_typedarray` is now 18 cases.

**A process note worth keeping:** I syntax-checked the runtime with `gcc -fsyntax-only -w` and it
reported clean while I had called a function that does not exist — `-w` suppresses
implicit-declaration warnings, so the error would only have surfaced at link time. Never
syntax-check with `-w`.

## LOCK-11 COMPLETE + Forge blocker #3 ACTUALLY FIXED (2026-08-04)

### Struct-by-value RETURNS — LOCK-11 is now whole

Params landed earlier; returns close it. Ground truth again taken from clang per target, and it
contained a rule the ABI documents would not have handed me: **Win64 returns a ≤8-byte struct as
a bare `i64` — the raw bits in RAX — even when its only field is a `double`.** SysV returns that
same struct as `double`.

| struct | Win64 | SysV | AAPCS64 |
|---|---|---|---|
| `{double}` | `i64` | `double` | `{double}` |
| `{i64}` | `i64` | `i64` | `i64` |
| `{double,double}` | `void(ptr sret)` | `{double,double}` | `{double,double}` |
| `{i64,i64}` | `void(ptr sret)` | `{i64,i64}` | `[2 x i64]` |
| `{double×3}` | `void(ptr sret)` | `void(ptr sret)` | `{double,double,double}` (HFA) |
| `{i64×3}` | `void(ptr sret)` | `void(ptr sret)` | `void(ptr sret)` |

All six match clang exactly on all three targets. Win64 and SysV are EXECUTED and correct;
AAPCS64 is signature-equivalence only (Docker not running). The sret path costs no copy: a
@repr(C) struct carries no leading type-hash slot, so its data pointer IS the C struct layout and
the callee writes the result straight into its final home.

**A latent bug found on the way, wider than struct returns.** `ir_expr_struct_type` did not see
through an `unsafe` wrapper, and an extern call must be written `unsafe f(...)` — so the result of
ANY struct-returning extern resolved to no struct type and its fields were read with the HASHED
layout, one slot too high. That is silent field corruption, and it applied to the pre-existing
pointer-returning `@repr(C)` externs too, not just the new by-value ones. `unsafe` is a safety
marker and is now transparent to type resolution.

### Forge blocker #3 — the DB pool leak is FIXED, not mitigated

The earlier state was "mitigated": a 5000 ms acquire timeout turned a hang into a fast `err()`,
but the connection was still gone for good. After N crashes (N = pool size) every later request
failed. The underlying cause was recorded as needing "runtime panic-recovery", and that is
exactly what this adds.

**Why `defer` could never have fixed it.** `defer` is a COMPILE-TIME construct: the deferred
expressions are collected into `b.ir_defers` and inlined at the function's exit points. A panic
`longjmp`s to the task's fault boundary, skipping every one of those exit points. So
`defer send(pool, db)` was never going to run on the crash path, no matter where it was placed.

The fix is a **task-scoped cleanup registry drained on EVERY exit path**, normal and crashed
alike, right where the per-task arena cleanup already runs in both fiber trampolines:

* `on_exit_send(chan, value)` registers a release and returns a cancellation token.
* `cancel_on_exit(token)` / `cancel_on_exit_val(chan, value)` cancel it, so the normal path
  releases eagerly — a long-lived task must not hold a connection until it exits.
* Entries are an ENUM of primitive operations, deliberately not closures: running user code from
  the fault path, on a task that has already crashed, is how a cleanup mechanism turns one fault
  into two.
* The drain uses a NON-blocking send. A blocking one would park a dying task on the fault path
  with nobody guaranteed to drain it — converting a leak into a hang, which is worse.

`forge_db`'s `pool_acquire` / `pool_acquire_to` register, `pool_release` cancels.

KAT `_kat_pool_crash` includes a CONTROL: the same crash without registering. The control shows
the connection really is lost (`recv_timeout` → −1), so the test proves the registry is what
recovers it rather than some incidental effect. The first version of this KAT passed for the
wrong reason — `xs[99]` returned 0 instead of faulting, so nothing ever crashed; it now panics
via `unwrap` on an `Err` and the fault is visible in the output.

### `nova_rt_stack_enter` has zero call sites — that is CORRECT on native targets

Recorded as an open gap; the analysis says otherwise, so it is corrected here rather than
"fixed". Hardware stack-overflow containment now exists on BOTH native platforms (SEH on Windows,
`sigaltstack`+SIGSEGV on POSIX), and the root task itself runs on a fiber, so it is covered too —
verified: the contained overflow message observed on Linux is the signal handler's
(`level=ERROR event=fault detail="stack overflow"`), not the depth guard's
(`NOVA panic: stack overflow (depth > N)`).

Auto-emitting the software depth guard would add a load/increment/compare/store to **every
function prologue and epilogue**, which is a direct hit to the speed GATE 4/5 measures —
paying a permanent throughput cost for a hazard the hardware guard page already catches at zero
cost. So zero call sites on native is the right answer, not a defect.

**The genuine residual gap is targets with no signals and no SEH — WASM and freestanding.** There
the guard page cannot fire, and the software counter is the only mechanism available. The correct
scope is therefore "auto-emit `stack_enter`/`stack_exit` for wasm32/freestanding only", not
"emit it everywhere". Left open with that scope, deliberately not widened to native.

## THE LAST THREE LANGUAGE GAPS — ALL CLOSED (2026-08-04)

f32, multi-line lambdas and struct-by-value FFI were the three items standing between NOVA and
"as good as any other language" on its own terms. All three are done, each verified against
something external rather than against my own expectations.

### 1. f32 is a REAL width now, not a label

`16777217.0f32` evaluates to **16777216.0** (the nearest binary32 value), `0.1f32 + 0.2f32` gives
**0.300000011920929** where f64 gives 0.3, and `1.0f32/3.0f32` gives 0.333333343267441 where f64
gives 0.333333333333333. Rounding happens after **every** operation, which is what makes it real
IEEE binary32 arithmetic evaluated in a binary64 register rather than f64 wearing a label — the
exact failure mode that got an earlier attempt reverted as *worse* than an unsupported width.

Design choices that matter:

* **LLVM does the rounding** (`fptrunc double -> float` + `fpext` back), never a hand-rolled
  compile-time rounder. One implementation of IEEE rounding means no second one to disagree with
  it; for constants LLVM folds the pair away entirely, so an f32 literal costs nothing.
* **The f32 suffix rides in the float Expr's `num` field**, which was verified free (all three
  float-Expr consumers read only `value`). NOT in `fields` — the s4 loop pass walks fields
  generically as child Exprs, and putting a bare string there is what segfaulted the compiler
  during inc3b.
* **`f64` was made an EXPLICIT width.** Leaving it as the width-less default made
  `let b: f64 = <an f32>` legal, because "" is compatible with every width by design. inc3a's own
  rule names f32-vs-f64 a real type error, so both float widths are now explicit and the mismatch
  is caught. It costs nothing at codegen: only "f32" is ever reported as a width, so f64-annotated
  values compile exactly like ordinary floats.
* `f32(x)` / `f64(x)` conversions exist so the error message's suggested fix ("convert explicitly,
  e.g. f64(x)") names something real.

Two bugs the KAT caught that a shallower test would have missed: the float conversions initially
typed their result `int` like the integer conversions, so `f32(16777217.0)` printed
**4715268809856909312** — the raw double bits as an integer; and float widths did not flow through
a SLOT, so `let c: f32 = 0.1; let d: f32 = 0.2; c + d` narrowed both operands but added them in
f64, giving 0.300000004470348 instead of 0.300000011920929.

### 2. Multi-line lambdas — by LIFTING, not by a block-expression node

The earlier scoping of this was wrong and is corrected here. It said a block-EXPRESSION node was
required, which would have meant teaching inference, IR lowering, closure capture and the s4
renamer about an Expr carrying Stmts. **The trailing-`fn` form already solves the same problem by
lambda-lifting**, and the decisive question — does a lifted body capture its enclosing scope? —
was answered by experiment: it does, because the lifted function is emitted as a SIBLING statement
and is therefore a NESTED function that NOVA's existing closure conversion handles.

So a multi-line lambda argument lifts into a nested named function and is replaced by a reference
to it. Capture, nesting and two-parameter forms all work; single-expression lambdas are untouched.
The `lambda_blk` node exists only between parsing and the lifting pass, so no later stage sees it.

Also landed alongside, because programs 9 and 10 need them:

* **`EXPR else FALLBACK` as a bare expression statement** (`buffer_push(h, v) else Error("full")`),
  the natural spelling once a function's last expression is its return value. Disambiguated from
  `if c then x = a else y = b` exactly as the assignment form is.
* **An `unsafe` block now yields its last statement's type.** Inference returned unit
  unconditionally while IR lowering already propagated the value, so a function whose body ENDS in
  an `unsafe` block was rejected with "expected int, found unit" even though the emitted code
  returned the right value.

**GATE 1 status: 9 of 10 founding programs now parse with ZERO syntax errors.** p09's only
remaining item is `@low_level`, which is the spec's name for what the implementation calls
`unsafe`; `unsafe` won, and adding a second spelling for one construct would violate "one obvious
way". p09 and p10 still cannot COMPILE because they call subsystems that were never built
(`http.serve`, `supervise`, `alloc`) — library, not language.

### 3. LOCK-11 — struct-by-value FFI, per-target, verified against clang

A `@repr(C)` struct handed to an extern used to be passed as a POINTER. That is right only by
accident on Win64, where a >8-byte struct really is passed by reference, and silently wrong
everywhere else. Measured on real Linux with the same program against both compilers:

| | `vec2_sum(1.5, 2.25)` want 3.75 | `pair_diff(10, 3)` want 7 |
|---|---|---|
| before | **0.0** | **127173144871208** |
| after | 3.75 | 7 |

The compiler now emits the same LOWERED signature clang emits, taken as ground truth by compiling
the identical C on each target rather than by reading the ABI documents:

| struct | Win64 | SysV | AAPCS64 |
|---|---|---|---|
| `{double,double}` | `ptr` (copy) | `double, double` | `[2 x double]` |
| `{i64,i64}` | `ptr` (copy) | `i64, i64` | `[2 x i64]` |
| `{double}` | `double` | `double` | `[1 x double]` |
| `{i64}` | `i64` | `i64` | `i64` |
| `{i64,i64,i64}` | `ptr` (copy) | `ptr byval` | `ptr` (copy) |
| `{double,double,double}` | `ptr` (copy) | `ptr byval` | `[3 x double]` |

Comparing against clang caught two rules I had wrong from memory: on AAPCS64 a non-HFA aggregate
of ≤8 bytes is a bare `i64`, not `[1 x i64]`; and a SysV MEMORY-class struct needs
`ptr byval(%T)`, because a plain `ptr` passes the pointer itself — the very defect being fixed,
one size class up. For the by-reference classes that are NOT byval (Win64, AAPCS64 overflow) the
wrapper allocas a copy and memcpys into it, so a callee that writes through its parameter cannot
mutate NOVA's live heap object; the KAT asserts exactly that.

This has to live in the compiler because **LLVM IR is not ABI-aware for aggregates** — clang does
C ABI lowering in its FRONTEND. The previous attempt emitted real aggregate types and expected the
backend to classify them; the IR looked perfect and segfaulted.

**By-value is OPT-IN, spelled `byval<T>`.** The first attempt made it the default meaning of a
@repr(C) parameter, and the gate caught the regression: `ffi_repr_c_test` passes a @repr(C) struct
to `int c_test_fill_triple(Triple*)` precisely so C can WRITE through the pointer and NOVA can read
the values back. That is a different C signature from `double vec2_sum(Vec2 v)`, and NOVA has to be
able to express both — so `byval<T>` says by-value and a plain @repr(C) parameter keeps its existing
pointer contract, unchanged. The spelling reuses the established `out<T>` form and its `prefix:T`
internal encoding rather than inventing a second syntax.

**Two process failures on my side worth recording:**
* I surveyed for existing users by grepping `repr("C")` **with quotes**, and `ffi_repr_c_test.nova`
  writes `@repr(C)` without them. Grep by CONCEPT and by every spelling, not by the one in front of me.
* I read "ffi_byval_abi_test passed" from a **stale binary** whose source had failed to compile, and
  briefly believed a broken build worked. Delete the artefact before re-running, or read the compile
  step's own output first — the same lesson the stack-overflow test taught two commits earlier.

**Verification honestly stated:** Win64 and SysV were EXECUTED (all 8 cases pass on both, including
a mutation case proving a callee cannot write through to NOVA's live heap object).
AAPCS64 was verified by signature equivalence with clang, not by execution — Docker was not
running. Returning a struct BY VALUE is still unsupported and now says so in the IR rather than
silently returning the wrong bytes.

## ★ LINUX-ONLY: `str(n)` for n < 10000 silently returned "" when CONCATENATED (2026-08-04)

Found while building a Linux test for something else, which is the only reason it was found at all.

`"count = " + str(42)` printed **`count = `** on Linux. `str(2000000)` was fine. `print(str(42))`
was fine. Only *concatenating* (and every other `nova_str_safe` consumer) lost the value, and only
below 10000 — which is exactly `nova_int_str_cache`'s size.

**Cause.** `nova_rt_int_to_str` serves 0..9999 straight out of a static table instead of allocating
a heap string, so those pointers have no RC header and `nova_mem_find_tag` reports −1 for them by
design. `nova_is_readable_str` then falls through to its module-range test — and on Linux that test
accepts **only non-writable PT_LOAD segments** (the `dl_iterate_phdr` hardening from `44e32ae9`),
while the cache lives in **.bss**, which is writable. So every cached small-int string was judged
"not a string" and `nova_str_safe` substituted `""`.

A soundness fix on POSIX introduced a silent correctness bug on the same platform. **The CI runs on
Windows, which is why it survived.** The impact is not exotic: nearly every log line, error message
and interpolated string containing a small number was silently losing it on Linux.

Fixed by recognising the cache explicitly in `nova_is_readable_str` (it is our own static table,
always NUL-terminated, never freed) before the module-range fallback. Swept the other two static
char buffers in the runtime: `nova_strpool_data` is already claimed by `nova_strpool_contains`, and
`g_hot_watch_paths` is copied through `nova_rt_create_string`, so this was the only instance.
KAT `_kat_smallint_str` (6 cases incl. both sides of the 10000 boundary, len(), and non-concat
string ops); verified to FAIL against the pre-fix runtime on Linux and pass after.

## Forge blocker #8 CLOSED — POSIX hardware stack-overflow containment (2026-08-04)

Windows contained a fiber stack overflow via `__except(EXCEPTION_STACK_OVERFLOW)`. **POSIX had no
containment of any kind**, so unbounded recursion over attacker-controlled nested input killed the
whole server process — and it defeated `serve_safe_req`, Forge's flagship crash-isolated path, since
its `spawn` resolves to the same fiber machinery.

Measured on real Linux, before and after, with the same binary against two runtimes:

| runtime | result |
|---|---|
| pre-change | `Segmentation fault`, exit 139, **core dumped** — process gone |
| with containment | `level=ERROR event=fault detail="stack overflow"` → next task runs → **exit 0** |

Implementation: a `SIGSEGV`/`SIGBUS` handler with `SA_ONSTACK` plus a per-thread `sigaltstack`
(the handler cannot run on the stack that is exhausted), which `siglongjmp`s to a `sigsetjmp` in
the POSIX fiber trampoline — the mirror of the Windows `__except`. Three deliberate constraints:

1. The fault is claimed **only** when `si_addr` lands in *this* fiber's 64KB guard region. Anything
   else is a real memory bug and must keep crashing; swallowing it would turn a loud, debuggable
   segfault into silent corruption.
2. A non-matching fault **chains to the previous handler** rather than resetting to `SIG_DFL`.
3. **Under ASAN the guard stands down entirely.** ASAN produces a precise `stack-overflow` report
   with the full backtrace, which is more useful in a debug build than containment — and measured,
   installing our alt stack made ASAN abort inside `PlatformUnpoisonStacks` instead of reporting.
   Verified: ASAN builds now emit exactly the same report as the pre-change runtime.

**Method note.** The first version of the test "passed" against the *unpatched* runtime — LLVM had
rewritten the accumulator recursion into a loop, so it never overflowed. Always confirm a
regression test FAILS against the unfixed code before believing it passes against the fixed code.

## LOCK-4 inc3c-part2 — sized numerics are now REACHABLE (2026-08-04)

Sized integers existed but only through the one spelling almost nobody writes. Probed, not
assumed: `255u8 + 1` gave 0, but `let y: u8 = 255; y + 1` gave **256** and `u8(255) + 1` gave
**256**. So a developer had to suffix every literal; the annotation and the explicit conversion
— the two spellings anyone actually reaches for — both silently produced a plain i64.

Both closed. `let y: u8 = 255` wraps, `let a: u8 = 300` is genuinely **narrowed to 44** (const and
runtime initialisers alike), and `u8(x)` now returns a u8-TYPED value instead of performing a
one-shot mask whose result forgot its width. Default `255 + 1` is still 256 and the perf gate is
still fully native.

**A bridge already existed and was dead — survey by CONCEPT, not by type name.** `_lock4_ann_width`
plus a width-typed `copy` were already in the IR builder. Grepping `"u8"` did not surface it. It
failed for two independent reasons, both now fixed: **const_fold runs BEFORE ir_infer_types**, so
the width-typed copy was folded away for any constant initialiser; and it only width-TAGGED the
slot, never masked, so `let a: u8 = 300` would have claimed u8 while holding 300.

**The negative gate caught a soundness regression I introduced — this is why it exists.** My first
attempt put the bridge in the PARSER, lowering `let y: u8 = <e>` to `u8(<e>)`. That works, and it
also silently destroyed the inc3a width-mismatch rule: `let b: i32 = a` (with `a: u8`) must be
rejected as "numeric width mismatch: convert explicitly", and rewriting it into an explicit
conversion made it legal. Stage 2k reported it as a WEAK-FAIL — still rejected, but by an
unrelated unused-variable error rather than the width rule. Reverted; the bridge belongs at the IR
layer where widths are known and the type checker's view of the source is untouched.

**A second, subtler bug the KAT caught.** With the mask emitted in the backend but constants folded
in const_fold, the two disagreed: `let a: u8 = 300` stored 44, `str(a)` printed 44, and `a == 44`
was **false** — the comparison folded against the unmasked 300. `_l7_mask_const` is now the
compile-time twin of `ire_emit_width_wrap`, defined immediately beside it so they cannot drift.

**Still OPEN — f32.** `16777217.0f32` still evaluates as f64 (prints 16777217.0; a real f32 is
16777216.0). Deliberately NOT half-done: an earlier attempt made the annotation parse while still
storing f64 and was reverted as WORSE than an unsupported width, because a width that silently lies
is worse than one that errors. Doing it properly needs the parser to stop dropping the `f32` suffix
(encode it in the float Expr's **`num`** field — verified free; NOT `fields`, which the s4 pass
walks generically as Exprs and which caused the inc3b segfault), compile-time rounding of the
literal, width propagation through float arithmetic, and `fptrunc`/`fpext` in the backend. There is
no f32 rounding primitive yet. Its own RED arc.

## FIXED — `forge_h2c_test` hung forever; now passes in 0.47 s (2026-08-04)

Root-caused by instrumenting both sides rather than by theorising about the `sleep(300)` startup
window, which the earlier note guessed at and which turned out to be **irrelevant**.

**What was actually happening.** Every assertion the test makes had already succeeded before it hung.
Traced end to end: the server binds, accepts, reads the 24-byte connection preface, parses SETTINGS
then HEADERS, HPACK-decodes the header block, routes through `forge.dispatch_safe`, builds 63 bytes
of HEADERS+DATA, sends them, closes the connection and closes the listener. The client receives the
complete 72-byte response (9-byte SETTINGS + the 63-byte reply). It then issues **one more**
`tcp_recv_bytes` — and that call never returns.

**The fix is a protocol correction, not a workaround.** The client was reading until EOF. HTTP/2
connections are multiplexed and long-lived, so a real h2 client terminates on **END_STREAM**, never
on socket close; waiting for EOF is wrong even when it happens to work. `h2_decode_response` already
reports `status == 0` until a `:status` header has been decoded, so it doubles as the completeness
test. The loop now stops as soon as the response decodes, bounded by a 64-read budget.

**Honest residue — one thing is still unexplained.** Why that final read never observed the peer's
close is NOT root-caused. Two minimal probes were written and BOTH pass: a green-task client blocked
in `tcp_recv_bytes` does observe EOF when the server closes, including when the client sends first
and the server closes immediately after replying — the exact shape here. `defer` in a spawned task
was also probed and runs correctly. So this is not a blanket EOF or `defer` bug, and the test is now
deterministic, but a netpoller/close interaction specific to this path may still exist. Recorded here
rather than closed silently.

**Two method notes worth keeping:**
* My first bisect "proved" this was not mine by testing `2d108113` — which ALREADY CONTAINED the
  change I was trying to exonerate. Always bisect to a commit strictly BEFORE the suspect change.
* I read print ordering from piped output, which is block-buffered and can reorder what looks like a
  timeline. Re-run unpiped before drawing conclusions from the order of prints.

## GATE 1 RE-VALIDATION vs the AS-BUILT compiler (2026-08-03) — the honest answer to "is NOVA simpler than Python?"

GATE 1 **was** properly validated in Phase 0: 10 programs written side-by-side against Python,
adversarial review, 22 keywords (vs Python 35), and GATE 2 measured a **2.9% annotation rate**
(8/278 tokens). That work is real and it passed.

**But it was validated on PAPER, at design time.** Re-running those same 10 programs against the
compiler that exists today found **only 3 of 10 still compiled.** The implementation had drifted from
its own spec, and that — not any doubt about the design — was why the "simpler than Python" claim
could not be made about NOVA as built.

**Closing that drift is what the 2026-08-03/04 batch did.** Measured against the batch compiler:

| Feature the founding programs use | Designed | Status (measured 2026-08-04) |
|---|---|---|
| Named arguments | step 0.1.20 | ✅ **DONE** — checker fix (`2d108113`) + both spellings accepted (below) |
| Tuple patterns in `match` | Program 3 | ✅ **DONE** `828ecd6f` — single-site desugar to a guarded wildcard arm |
| Inline `if c a else b` as a **function body** | Program 3 | ✅ **DONE** — it worked after `=` and after `return`, but a statement STARTING with `if` was parsed as an if-STATEMENT, so the `a else b` tail failed |
| `EXPR else FALLBACK` — one-word error handling | Programs 4, 10 | ✅ **DONE** — value form and `else return X` escape form |
| `-> T or E` fallible return type | Program 9 | ✅ **DONE** — desugars to `Result<T,E>` |
| Multi-line lambda body in call position | Programs 5, 8, 10 | ❌ **OPEN** — see the plan below |
| `ai` / `http` / `log` modules, `supervise`, `@low_level` | Programs 7, 9, 10 | ❌ library, not language — out of scope while frameworks are paused |

**How to read the score.** Programs 9 and 10 are aspirational sketches that call whole subsystems
which do not exist (`http.serve`, `supervise`, `alloc`, `@low_level`); they can never "compile" and
counting them as language failures is misleading. The measurement that means something is *does the
spec's SYNTAX parse* — errors by class, not programs by pass/fail:

* **p01, p02, p03, p06** — compile end to end.
* **p04, p07** — **zero syntax errors**; only undefined helper functions remain (`process_csv`,
  the `ai` module). p04 also surfaces a real API question, recorded below.
* **p05, p08, p10** — blocked solely on the multi-line lambda.
* **p09** — blocked on `@low_level` + low-level primitives that were never built.

So the **language** surface the founding programs exercise is now supported everywhere except
multi-line lambda bodies. The residue is library and a deliberate scope pause.

**`EXPR else FALLBACK` — the headline feature that was never built.** CLAUDE.md has promised
"one-word error handling" since day one and the founding programs use it (`config = read_file(p)
else "{}"`, `user = parse_json(j) else return Error("Invalid JSON")`), but nothing in the compiler
implemented it — only the `unwrap_or` / `or_else` *functions* existed. Now both forms work:

* value form → `unwrap_or(subject, fallback)`
* escape form → a **transparent block** that binds the subject once, returns on `Err`, else unwraps

Three things this design got right that the obvious implementation gets wrong:

1. **The subject is evaluated exactly ONCE.** The existing `??` operator lowers to
   `is_some(x) ? unwrap(x) : d`, which mentions `x` twice — `read_file(p) else d` would have read
   the file twice. `else` never uses that shape.
2. **Inference had to be taught a transparent block.** The escape form must emit three statements as
   one `Stmt`, and `block` opens a SCOPE in `ti_infer_stmt` — so `x` would have been defined inside
   the block and every later use rejected as an unknown identifier. A `block` named `"transparent"`
   skips the push/pop. IR lowering was already transparent, so inference was the only disagreement.
3. **The grammar conflict is real and is resolved locally.** `else` after a complete assignment RHS
   is also what `if c then x = a else y = b` looks like. They are told apart by what follows the
   fallback expression: an `ASSIGN` there means the `else` opened another assignment and belongs to
   the `if`, so the fallback is abandoned and the tokens handed back. (Corpus check first: only 2
   uses of `then … else` exist in 280k lines, both assignments, both in that sugar's own KAT — which
   still passes.)

**Runtime soundness found on the way.** `nova_rt_unwrap_or` cast ANY i64 straight to `NovaResult*`
and read `r->tag` — a wild dereference for every non-Result value reaching it. That was survivable
only while callers were statically known to hold a Result, which stops being true the moment `else`
can be applied to an arbitrary expression. Replaced with `nova_result_probe`: a Result is an
UNHASHED 2-slot struct with slot 0 ∈ {0,1}, and every other shape (hashed user struct, list, dict,
string, bytes, box, plain integer, foreign pointer) is rejected by `find_tag` with no dereference.
A non-Result is now *its own answer* — `x else d` is total.

**Named arguments — both spellings now accepted.** The earlier note here proposed picking one
spelling on "one obvious way" grounds. That was the wrong call: the spec writes `f(a = 1)` and the
implementation only ever parsed `f(a: 1)`, so choosing either one breaks the other side, and inside
an argument list the two are equally unambiguous (NOVA has no assignment-EXPRESSION, so `IDENT =`
there can only be a named argument). Both are accepted; usage decides the canonical spelling.

**Still assumed-broken-but-fine:** multi-line dict/list literals work (the "no multi-line list/dict
literals" note in several stdlib headers is STALE).

**OPEN — multi-line lambda body in call position** (`http.serve(8080, routes =>` + indented block).
This is the one remaining *language* gap from the founding programs. It is NOT a small parser fix:
a lambda's body is a single `Expr` (`children[0]`) and NOVA has **no block-EXPRESSION node** — only
`Stmt("block")`. Doing it properly means adding an Expr that carries `Stmt` children, then teaching
`ti_infer_stmt`, `ir_lower_expr`, closure-capture analysis, and the `s4` alpha-renamer (which today
deliberately REJECTS Stmt-bearing Expr nodes so it cannot mis-walk a Stmt as an Expr) about it.
That is a full RED arc of its own, not a batch item. Competitive position meanwhile: NOVA ties
Python (which has no multi-line lambda either) and loses to Rust/Go/JS closures — but NOVA already
has trailing-`fn` blocks (`_parse_trail_fn`) covering the same need at statement level, which is why
this is a gap in *spec conformance* rather than in expressive power.

**Named arguments — half-implemented, now fixed.** The parser accepted `f(name: v)` and the IR
lowering reordered to the declared parameter order, but the TYPE CHECKER compared arguments
POSITIONALLY. So `f(b: 2, a: 1)` was rejected with a bogus type error whenever the swapped
parameters had different types — while same-typed parameters type-checked *and ran correctly*, which
is exactly why the gap looked like it did not exist. Fixed by giving the checker the declared
parameter names (`ti_fn_pnames`) and reordering before unification, mirroring the IR. The reordering
is only adopted when every argument is placed, so a misspelled name still reports a clear error
instead of silently dropping an argument. KAT `_kat_named_args` (4 cases incl. positional+named mix).

## ENVIRONMENT CAPABILITY MATRIX — what this machine can and cannot verify (PROBED 2026-08-02)

Every line below was **probed, not assumed**. Two long-standing assumptions turned out to be WRONG,
so re-probe before treating anything here as permanent.

| Capability | State | Evidence |
|---|---|---|
| Host | x86-64 Windows 10, i7-1165G7, **4 physical / 8 logical** | `Win32_Processor`. Divide by 4, not 8, when judging parallel efficiency. |
| clang | 22.1.0, target `x86_64-pc-windows-msvc` | `clang --version` |
| aarch64 **codegen** | ✅ works | `clang --target=aarch64-unknown-linux-gnu -c` compiles |
| aarch64 **execution** | ✅ **POSSIBLE — via Docker** | `docker run --platform linux/arm64 gcc:13` runs under QEMU emulation. **The runtime BUILDS AND RUNS on aarch64** — the object-space suite passes 8/8 there. No standalone `qemu-aarch64` binary is installed, which is what made this look impossible. |
| thumbv7em (MCU) codegen | ✅ works | `--target=thumbv7em-none-eabi -c` compiles |
| riscv32 codegen | ✅ works | `--target=riscv32-unknown-elf -c` compiles |
| wasm32 codegen | ✅ works | `--target=wasm32-unknown-unknown -c` compiles |
| **SPIR-V codegen** | 🚫 **not in this clang** | `--target=spirv64-unknown-unknown` fails |
| **PTX codegen** | 🚫 **not in this clang** | `--target=nvptx64-nvidia-cuda` fails |
| GPU hardware | Intel Iris Xe (integrated). **No NVIDIA** | `Win32_VideoController`. PTX is permanently N/A here; SPIR-V would need oneAPI/Level Zero, absent. |
| CUDA / OpenCL tooling | 🚫 absent | no `nvcc`, no `clinfo` |
| **Linux** | ✅ **AVAILABLE + EXERCISED** — WSL2 Ubuntu (gcc 13.3, ASAN) | Runtime compiles, runs and is ASAN-clean there. Also reachable via Docker `gcc:13`. |
| Docker | ✅ **WORKING** (start Docker Desktop first) | `ServerVersion=29.1.3`. Multi-arch works: `--platform linux/arm64` and `linux/amd64` both run. This is the ARM test path. |
| **Outbound network** | ✅ **UP** | `Invoke-WebRequest https://example.com` -> **200** |
| ALPN-h2 negotiation probe | ⚠️ unverified *by this probe* | Windows PowerShell 5.1 lacks `SslClientAuthenticationOptions`; this is a PROBE limitation, **not** a network one |

### THIRD correction (2026-08-02, after actually trying Docker): **ARM IS TESTABLE.**
`docker run --platform linux/arm64 gcc:13` executes aarch64 binaries under QEMU emulation, and the
NOVA runtime **builds and runs there** (object-space suite 8/8 on aarch64). ARM was previously
recorded as ENV-BLOCKED / ENV-PARTIAL purely because no standalone `qemu-aarch64` was installed —
the Docker path was never tried. **ARM fibers can now be developed AND verified on this machine.**
Measured on real (emulated) aarch64: `fiber_create` -> 0 with "fibers not supported on this
platform", `fiber_resume` -> 1 (= already done, so a task body NEVER runs), `gen_collect` -> empty.
The concurrency gap on ARM is therefore now a MEASURED fact rather than an inference.

### Two corrections this probe forced

1. **"Sandbox network is down" is STALE.** Outbound HTTPS returns 200. Items parked on that premise
   (the live h2/ALPN test) are **not** environment-blocked and should be re-attempted.
2. **Linux was never unavailable.** WSL2 Ubuntu is installed and runs. The Linux track (FD_SETSIZE,
   POSIX paths, `posix_memalign`/`mprotect` in the object space, multi-platform CI) is **testable here
   today** — it had been treated as out of reach.

### Legend used on the rows below
- 🚫 **ENV-BLOCKED** — cannot be done on this machine at all; needs other hardware or another toolchain.
- ⚠️ **ENV-PARTIAL** — the *code* can be written and COMPILE-verified here; only runtime proof needs elsewhere.
- ✅ **ENV-OK** — previously assumed blocked, actually available now.


## Two streams
- **Stream 1 — Opus (compiler/runtime foundation)** — `nova_compiler.nova` + `nova_runtime.c`. Sequential,
  reconverge-gated. Soundness FIRST, then language ceilings, runtime builtins, backend/FFI.
- **Stream 2 — Sonnet fleet (stdlib breadth)** — pure-NOVA modules in `std/`. Parallel, KAT-gated, one
  commit/module, NO reconverge. Independent libs start now; feature-dependent libs wait for Stream 1.

## ⏱ EXECUTION RHYTHM (OWNER RULE — do NOT violate)
- **UPDATED 2026-07-13: ~100 plan tasks IN ORDER, THEN one full arc** (owner raised 30→100 for the autonomous run;
  "just check syntax/compile and go ahead" per task; end-of-100 testing must be done very correctly). FULL AUTONOMY —
  do NOT stop or ask; decide independently. Sonnet-fleet builds / Opus verifies + commits.
- **Complete ~100 plan tasks IN ORDER, THEN one full arc.** NOT an arc every few commits (that was the mistake).
- Between tasks: FAST check only — gen4-probe / KAT / standalone-run. **Pure-NOVA stdlib (Stream 2) needs NO reconverge.**
- The full arc (per ~30 tasks) = reconverge gen5==gen6 IF the compiler/runtime was touched + full nova_ci BOTH modes.
- Tick ✅ in THIS file + the master plan as each task lands. `std/`=stdlib home; `forge/`=framework only. Production-grade always.
- Anti-dup: NEVER shadow a NATIVE builtin (deque/pq/lru/ringbuf/…); forge-overlap is OK (std/ is the canonical stdlib home).

## defer crash-safety — INVESTIGATED AND REJECTED (do not retry as stated)

`defer` genuinely does not run on a panic — it is a COMPILE-TIME construct inlined at exit points and
a panic longjmps past all of them. MEASURED (`_kat_defer_panic`): `defer`+panic leaks the resource,
`on_exit_send`+panic returns it.

But **"make `defer` crash-safe" is the wrong fix.** The cleanup registry is deliberately restricted to
"primitive, non-faulting operations only" — a cleanup that faults ON the fault path turns one crash
into two — and deferred expressions are arbitrary (two of the five real sites do allocation and I/O).
`on_exit_send` is also TASK-scoped while `defer` is FUNCTION-scoped, so they are not interchangeable;
a genuine fix needs LLVM landingpads or a per-frame cleanup shadow stack.

**Correct model: crash-safety belongs to the RESOURCE'S ACQUIRE**, as `pool_acquire` always did.
Implemented `NOVA_CLEANUP_CLOSE_FD` + `nova_rt_task_on_exit_close` and applied it to both h2 socket
paths (`ac7d8aea`, reconverge byte-identical + 2852/0 both modes). `_my_stmt_close` was deliberately
NOT changed — a panic there is unreachable (zero assert/raise sites, every unwrap guarded).

Also fixed the trap the registry itself creates: auto-return is right for an ordinary borrow and
WRONG for a transaction. Measured with a pool of one, the next borrower read the crashed
transaction's uncommitted INSERT. `with_tx`/`pg_with_tx`/`mysql_with_tx` now cancel the registration
(`640f18c3`, gated by `_kat_tx_panic`).

STILL OPEN (design, not a bug): **structured concurrency / scoped spawn** — the real "beyond Go" item.
Full detail: memory `reference_defer_not_crash_safe_use_acquire_registers`.

---

## Windows timer quantum — LANDED (8x on all network I/O)

`nova_rt_init` now raises the Windows timer resolution to 1 ms. The netpoller idles on `Sleep(1)`,
which rounds up to the 15.6 ms default tick, so every task parking on I/O waited a full tick: every
network round trip cost a FIXED ~15.4 ms regardless of the work (measured identically across INSERT,
SELECT and EXISTS), capping throughput at ~65 ops/sec/connection for the ORM and for Forge HTTP alike.

Measured: INSERT 4643 -> 586 ms, SELECT 626 -> 124 ms, EXISTS 3084 -> 386 ms.

winmm is loaded DYNAMICALLY (LoadLibrary/GetProcAddress) rather than linked, so **no link command in
the project needs `-lwinmm`** — nova.ps1, the CI scripts and every ad-hoc test link are untouched, and
it degrades silently to the old behaviour if winmm is unavailable.

GATE: reconverge **gen4 == gen5 == gen6, byte-identical** (all three IRs hash `b0e9dca0…`) — compared
on the `.ll` files, not exe sizes. Note `_bootstrap_check.ps1` looks for `nova_compiler.nova` in
`test_programs/` but it lives in `compiler/`; that script is stale.

ALSO LANDED alongside it: **connection replacement on death**. A dead connection was closed and
DROPPED, shrinking the pool permanently until a run of transient failures emptied it and every request
failed forever. Each connection now remembers its own DSN (in the `params` dict it already had, under
control-char-prefixed keys that cannot collide with a server ParameterStatus name), so `_pg_discard`
opens a replacement — no PgPool struct, no signature changes, zero blast radius on callers.

---

## (superseded, kept for history) LAND FIRST — Windows 15.6 ms timer quantum caps ALL network I/O (VERIFIED 8x, NOT committed)

Every NOVA network operation on Windows costs a FIXED ~15.4 ms regardless of what it does
(INSERT 4643ms/300 = 15.5, SELECT 617/40 = 15.4, EXISTS 3084/200 = 15.4 — three different
operations, identical per-op cost). That is ~65 queries/sec/connection.

**Cause**: Windows' default timer resolution is 15.6 ms; the netpoller idles on `Sleep(1)`
(`nova_runtime.c` ~10389) which rounds up to a full tick, and the runtime never calls
`timeBeginPeriod(1)`. A task parking on I/O waits for the poller's next tick.

**Patch** (in `nova_rt_init`, ~11184): `#ifdef _WIN32  timeBeginPeriod(1);  #endif` +
`#include <mmsystem.h>` + link `-lwinmm`.

**Measured**: INSERT 4643→**593 ms** (7.8x), SELECT 617→**171 ms** (3.6x), EXISTS 3084→**387 ms**
(8.0x). Per-query 15.4 ms → ~2 ms.

**NOT COMMITTED** — `nova_runtime.c` is RED-class and needs the full arc (reconverge gen5==gen6 +
both-mode CI + perf gate), which did not fit the session budget; the runtime was reverted to
pristine rather than committed ungated. Land this FIRST next session, then re-benchmark the Forge
HTTP server, which is throttled by the same quantum. Full detail in memory
`project_windows_timer_quantum_15ms_io`.

---

## Current focus — UPDATED 2026-09-03 (CROSS-PLATFORM SOUNDNESS + PRISM PHASE C)

**Where we are:** two tracks running in parallel. Full detail lives in
[`PRISM_STATUS.md`](PRISM_STATUS.md) (Prism) and the memory notes named below (macOS); this
section is the pointer, not a second tracker.

### Track 1 — cross-platform soundness. The macOS wrong-value cluster is CLOSED; one test remains.

| test | was | now |
|---|---|---|
| `forge_pg_scram_test` plain | **53%** (32/60) | **0/8** |
| `forge_pg_scram_test` ASAN | 10/10 | **0/10** |
| `forge_jwt_test` | — | **0/8 plain, 0/10 ASAN** |
| `_argon2id_test` | 13% | **~1/6 — STILL OPEN** |

**✅ The decisive probe is now BUILT AND WIRED (2026-09-05).** `_argon2id_mcost_sweep.nova` + an opt-in `macos-selfhosted` CI step (`argon_sweep` workflow_dispatch boolean). Varies `m_cost` over a **256× range** with all else fixed: rate RISING with m_cost ⇒ allocator/refcount path under churn; rate FLAT ⇒ allocation volume refuted too and the fault is argon2id's own arithmetic. Both readings stated in advance. Carries a NEGATIVE CONTROL that gates the whole report. **Nothing left to write — run the workflow with `argon_sweep = true`.**

Sanitizer findings run-wide: **zero**. Root causes fixed this campaign, each measured not argued:
Mach-O `filesize`/ELF `p_filesz` clamp · program literals relocated into the arena · `NOVA_LIT`
runtime literals interned (the other half — 102 magic-prefixed statics were the last collision
surface) · `@.strtab` renamed (a **reserved ELF section name**, Linux-only, and the error blamed
inline asm that did not exist) · **ten binary-truncation defects** including `hmac_sha256`
computing MACs under an EMPTY KEY 6/2000 and `file_write` writing short files while reporting
success · unguarded `pthread_create` + `pthread_join` on a garbage `pthread_t` (real UB; the
Windows branch had guarded the same case all along) · POSIX suite oversubscription (`JOBS x JOBS`
threads, not `JOBS`).

⛔ **THREE PREMISES REFUTED WITH EVIDENCE — do not rebuild on them.** (1) Carrier dependence:
`CARRIERS=1 1/6 vs CARRIERS=4 1/6`, equal — the earlier `0/6 vs 2/6` was a six-run artifact.
(2) Join-on-garbage as the cause: fixed, yet failures persist at `CARRIERS=1` where no carrier
thread is created at all. (3) That it is a HANG: the failing runs emit ZERO watchdog output and
the watchdog prints every 4 SECONDS, so a 60s stall would produce ~14 lines — absence is evidence
AGAINST a hang. `_argon2id_test` is therefore back in the WRONG-ANSWER class, and the open lead is
the asymmetry: scram and jwt are clean, argon2id alone is not.
See [[reference_macos_intermittent_crypto_flake_open]] and
[[reference_elf_reserved_symbol_names_break_linux_only]].

**Method note worth keeping:** four instruments in this campaign reported success while measuring
NOTHING (a `pwsh` stage that did not exist, a stale `.ll` from the incremental cache, a probe in a
job that could not resolve its imports, and GNU `timeout` — which does not exist on macOS —
faking results twice). Every diagnostic now carries a NEGATIVE CONTROL, and an empty result is
annotated as instrument failure rather than read as clean.

### Track 2 — Prism: the LIBRARY IS COMPLETE, and the M1.7 gate is CLEARED

**131 modules · 130 KATs · 56.4k lines.** Every library layer matches its README **by name**
(`core/ text/ obs/ dev/ intl/ render/ style/ widget/ layout/ a11y/ ui/ backend/ embed/`) and
`app/` (Tier 2) is 10/10: route, form, wire, guard, session, sync, wizard, shortcut, clipboard,
download. Three residual README entries are documented naming discrepancies
(`prism_tokens_dev` — lib-flattening collision; `prism_interact`; `prism_node` lives in `core/`),
not gaps. ⛔ **Audit by NAME, never by count** — a count matched while `text/` was 3/4 by content.

★ The finding that reordered the earlier work: **`core/prism_event.nova` did not exist, so 67 UI
components existed and NOT ONE could respond to anything.** Prism rendered; it was not
interactive. The KATs themselves found a **protocol-relative open redirect**
(`//evil.example` satisfies "starts with /" and navigates off-site) and `prism_key` emitting a name
(`"ShiftTab"`) it could not parse back — which would have lost Shift+Tab across any
serialise/restore boundary. Both fixed.

**✅ M1.7 — THE BET-1 FALSIFIER RAN (2026-09-04). Bet 1 is NOT dead; M3.4 is unblocked.**
Canonical: [`M1_7_FALSIFIER_RESULT.md`](M1_7_FALSIFIER_RESULT.md); reproduce with
`tools/m17_readset.py` then `tools/m17_slicing.py`. Two results that changed the plan:

* ⛔ **The milestone's OWN kill criterion was invalid.** It tested a *ratio* against 20–30%, but
  PRISM's state types average 5 reachable leaves — so a face reading **ONE field scores 20%** and
  trips the line. It measured type size, not inference quality. Building the pass first (the
  budgeted 3–4 weeks) would have reported 35.9%, compared it to 30%, and **killed Bet 1 on a
  denominator artifact.** Absolutely: median read-set **1 leaf**, mean **1.87**, slope flat
  (r²=0.15). Replacement criterion: median ≤3 / mean ≤6 leaves on a >100-leaf tree, no face >25%.
* **The one genuine risk was measured and RECOVERED.** A face inheriting a helper's whole read-set
  (`prism_ss_is_usable` = 11/11 leaves with direct=0 — it touches no field itself) is undone by
  constructor slicing: **11/11 → 4/11**, matching the answer derivable by hand. The inflating
  helpers are field-wise reconstructors (90 of them, 49% of fields identical pass-through), so the
  map is a direct field-to-field flow, not hard dataflow. M3.4's two techniques — leaf-granular
  tracking + reconstructor flow — are both tractable; neither is research.

Also caught: 4 corrections each of which flipped the answer, incl. **renderer plumbing is not app
state** (`PrismCanvasCtx` alone drove the slope 0.13→0.46, enough to fake a "Bet 1 dead" verdict).

**What remains open is SCALE, not mechanism.** The corpus is a library; its deepest app-state type
is `PrismAppState` at **16 FLAT leaves**, which structurally cannot answer the question. A real app
with a NESTED tree (>100 reachable leaves) is in progress as `prism/app/prism_app_console.nova`.

**✅ M1.7 CLOSED AT SCALE + M3.4 DESIGNED (2026-09-05).** `prism_app_console` (133 leaves, depth 6, 26 faces, 94/94 KAT) answered the scale question: **Bet 1 HOLDS** — marginal read-set median **2 leaves** at 6× the state size. The criterion took **four forms** before it was right (% of reachable → absolute size → fan-out over face definitions → **invalidated WORK**); all four and their failure reasons are recorded in [`M1_7_FALSIFIER_RESULT.md`](M1_7_FALSIFIER_RESULT.md) §CRITERION rather than quietly swapped. **Keyed sub-faces are REQUIRED on cost**, not read-set size: without them a one-row edit is O(rows), unbounded. §9 designs incremental aggregates but **deliberately does not decide to build them** — gated on measurement. Design doc: [`PRISM_M3_4_REACTIVITY_DESIGN.md`](PRISM_M3_4_REACTIVITY_DESIGN.md). Steps 1-6 need no compiler change and no GO; the pass itself does.

**M3.4 DESIGN COMPLETE — both gating measurements done (2026-09-05).** §9.6: aggregates are **82% group-class with ZERO holistic** ⇒ build Tier 1 only. §10.7: the behavioural key rule I called load-bearing **never fires alone** — the naming heuristic carries 90% and the two never disagree, so it demotes to a validator. ⛔ **§10.8 is the one that changes the plan:** key inference requires `list<T>`-typed collections, and **85% of PRISM's collection fields (63 of 74, across 43 state types) are bare `list`.** Only `prism_app_console` is typed — which is why it scored 90% keyable. **Typing those fields is a mechanical, non-RED prerequisite to ALL of §3/§4b/§9/§10, and needs a go-ahead since it edits library modules.** Ordering argument for M3.4-before-M0.3: [`M0_3_VS_M3_4_DECISION.md`](M0_3_VS_M3_4_DECISION.md).

**✅ M3.4 PREREQUISITE CLOSED (2026-09-05).** §10.8's blocker — key inference needs `list<T>`-typed collections — is **done**: 14 fields typed across 12 modules, visible collections 10→24, coverage **83.3%** with the remainder falling soundly to positional keying. Gated on all 20 transitively-affected KATs (**RAN=20 FAILURES=0**). The first run was a **false green** — a CRLF work-list made every loop iteration skip silently while printing `failures: 0`; standing countermeasure now is that **every batch asserts attempted == expected**. Next, out-of-tree and needing no GO: simulate invalidated WORK per user action (§8 step 3) before any compiler pass.

**✅ 2026-09-05 — M3.4 DESIGN COMPLETE (§1–§13), EVERY GATING QUESTION MEASURED.**
`PRISM_M3_4_REACTIVITY_DESIGN.md` is finished as a design; what remains needs a GO, not more
analysis. Today's results, each measured rather than argued:

* **§12 invalidated WORK per user action** (`tools/m34_invalidation_sim.py`, 133-leaf tree):
  editing one comment goes **11015 → 1 unit** with keying. But **keying reaches O(1) for only ONE
  of six actions** — three stay O(N) because *aggregates* fold regardless. That upgraded §9's
  Tier-1 aggregates from *justified* to **NECESSARY**.
* **§10.13 the key-inference discriminator**: Rule 1 now admits a candidate only when the far side
  of an `==` is a **variable**, never a literal. It rejected **three 0/1 flags**
  (`nn_auto`, `rt_route_is_sheet`, `rt_seg_lit`) that the naive detector had treated as identity
  keys — §10.4's "Rule 1 wins" would have **keyed a UI by a boolean**. Coverage 54.2% → 45.8%,
  and §10.7's original conclusion (Rule 3 carries it) is vindicated after §10.10 wrongly withdrew it.

**Library changes landed today, each KAT-gated:** 14 collection fields typed `list<T>` (the §10.8
prerequisite — 85% of the corpus was invisible to key inference without them) · `PrismNotice` given
an identity field · `prism_ansi_table` sized by **display width** not byte length ·
`std/text/wcwidth.nova`'s `ww_string_width` fixed (it counted bytes; a CJK char reported width 3,
not 2) · `_kat_prism_ui_kit` and `_kat_prism_ansi` added, so **every module now has KAT coverage**.

⚠ **Verification was unreliable for part of today**: the disk sat at 99% and compile failures
*moved between runs* while a build loop reported `failures=0` having produced 12 of 14 binaries.
Root cause was Docker's `docker_data.vhdx` at 96 GB; after pruning 73 GB of build cache and a clean
shutdown it compacted to 23.8 GB, taking C: from **8.5 GB free to 81 GB**. Results before that
point were re-verified.

**✅ 2026-09-06 — M3.4 STEP 1 LANDED: the general read-set pass is REAL COMPILER CODE, gated.**
`readset_of(fn, param, type) -> dict` is now in `nova_compiler.nova` (~406 lines) and CI-gated
(`_readset_gate.ps1`, `[CI 2h2/3]`). Owner gave explicit GO on both M0.3 and M3.4 and delegated the
ordering; decided **M3.4 first** (additive, provable without a browser, cheap failure if Bet 1
breaks — see `M0_3_VS_M3_4_DECISION.md`). §14 found the compiler had **zero notion of a face**;
the correct first piece is this general capability, not a PRISM-specific shortcut.

**Full RED-tier gate passed, verified independently** (not taken from the implementing agent's own
report — it died on session-limit repeatedly before finishing its own verification): reconverge
byte-identical (`gen5.ll == gen6.ll`), direct `self-test` observation of the 6-case KAT
(`readset_of: ALL 6 KAT CASES PASSED`), full regression **both memory modes**
(3592 PASS / 0 FAIL / 0 SKIP of 3590).

⛔ **One real limitation found, not yet fixed**: the KAT exercises only straight-line code
(assign/return/call) — no `if`/`while`/`match`. Real PRISM faces use `if`/`match` constantly, so this
must be broadened before the pass is trusted for actual face read-sets. Recorded in
`PRISM_M3_4_REACTIVITY_DESIGN.md` §16 alongside a second, honestly-disclosed limitation (recursion
handling is sound-for-termination but not precision-maximal, which matters for M3.4's actual
purpose though not for step 1's scope).

**Environmental lesson recorded**: two spurious `exit=-1 timedout=False` failures during
verification, both traced to a stray `nova_p1.exe` left running by the agent's own incomplete
session racing shared build files — not code regressions. Documented so the next `-1
timedout=False` on this host gets checked for a stray process before being read as a real failure.

⏸ **SESSION PAUSED 2026-09-06 — read [`RESUME_HERE.md`](RESUME_HERE.md) FIRST.** Everything committed is gated green; working tree clean. Next step (§3 read-set emission) was started and its partial, UNVERIFIED work is saved as `NOVA_DESIGN/WIP_readset_emission.patch` — deliberately NOT committed, since it never passed reconverge and its determinism (the hard part) is unproven.

**✅ 2026-09-07 — M0.3: THE RUNTIME SPLIT WAS ALREADY DONE. DOM BACKEND IS LIVE. THREE WASM BUGS FIXED.**

⭐ **The 6–10 week "runtime split" (T11/M0.3) did not need doing.**
`nova-compiler/compiler/nova_runtime_wasm.c` is a freestanding libc/POSIX shim that
**`#include`s the real 34,659-line `nova_runtime.c` at its line 469** — one runtime, no
duplication, compiles clean for `wasm32` in ~11s. The reason nobody knew: there were TWO files of
that name, and every wasm gate resolved the bare filename relative to `test_programs\`, where a
**stale 11KB compute-only copy** shadowed it. That is why the docs said "wasm is a compute-only
shim with no strings and no allocator", why all four `_wasm_exec_cases` were pure-scalar, and why
M0.1's exit criterion was recorded "unreachable until M0.3". **The docs accurately described the
WRONG FILE.** Stale copy deleted; every script repointed at `../compiler/`.
Measured against the canonical runtime: a program using strings, lists, dicts, nested structs and
recursion links with **ZERO unresolved imports** and returns the right answer (`wx_heap`, now a
permanent gate case).

**✅ DOM BACKEND LIVE** — `prism/backend/dom/` (was empty; commit `032d6c12`).
`prism_dom_emit.nova` renders all **22 primitives** to real DOM via six host ops;
`prism_dom_host.js` is the only JS in the project and **checks the module's imports** instead of
the old runtime's `Proxy` that answered any unmodelled import with `() => 0n` (the mechanism that
once made `i % 2` evaluate to 0). `_prism_dom_run.js` is a fake-DOM verifier, so the backend is
gateable with no browser.
**VERIFIED: for the same `PrismNode` tree, `prism_dom_emit` and `prism_render_html` produce
IDENTICAL markup** (byte-for-byte after normalising attribute order) — server-rendered and
client-rendered interfaces cannot disagree. Click events wire back into NOVA by export name;
`each` emits N siblings with no wrapper via a real `DocumentFragment`. The DOM path is also
**structurally immune to injection**: it never builds markup, so there is nothing to escape.

**Three bugs, none findable by compiling** — all three surfaced the moment the gates tested the
real runtime, and every one produces a wrong ANSWER rather than an error:
1. **`fmod` was an unresolved import.** clang lowers `sqrt`/`fabs`/`floor` to wasm instructions but
   there is none for `fmod`, so float `%` became an `--allow-undefined` host call answered with 0.
   Implemented as exact binary long division — NOT `x - trunc(x/y)*y`, which breaks once
   `|x|/|y| > 2^53`. Gated by `wx_fmod` (`1e18 % 7 == 1.0` exactly).
2. **Stack-overflow containment was silently dead.** `NOVA_DEFAULT_STACK_MAX` 100000 is sized for a
   native megabyte stack with hardware guard pages; the wasm engine's stack dies first, so the
   software guard — the ONLY containment wasm has — never fired. Now 8000 under `__wasm__` plus an
   exported `nova_rt_stack_overflowed` flag so a host can tell our containment from the engine
   simply running out.
3. ⭐ **⛔ WASM RAN NO PROGRAM INIT AT ALL.** The whole prologue lived in `@main`, and the wasm link
   (`--no-entry`, exporting only `nova_user_main`) never calls it — so string-literal relocation,
   struct-name RTTI registration, the `call_by_name` registry **and M3.4's own face-readset
   registration** all silently never ran. Visible symptom: `type_name()` degraded to the generic
   `"struct"` whenever the compiler could not fold it, which made `prism_node_new` reject every
   child and **took the entire PRISM library out in the browser**. Fixed: the prologue is now
   `@nova_prog_init()` and `nova_user_main` self-initialises — no host cooperation, so it works in
   any embedder.

⛔ **Two review findings worth keeping** (neither caught by any gate):
* The first cut of the init fix guarded at the CALL SITE, so native ran init **twice** — and
  `nova_rt_lit_reloc_all` is NOT idempotent (it heap-copies every literal and overwrites the slot),
  leaking one full set of literals *invisibly*, since each copy is marked immortal
  (`rc |= 0x3FFFFFFF`) and leak checking ignores it. **Every gate passed with the bug present**;
  only reading the emitted `@main` found it. The guard now lives INSIDE the callee.
* `_wasm_stackguard_probe.ps1` wrote both its test cases to ONE filename with different contents and
  never set `NOVA_NO_CACHE`, so the cache intermittently skipped the compile and the gate reported
  "FAIL wasm build (depth N)" for a DIFFERENT N each run. **A failure that MOVES between runs is a
  harness flake, not a defect** — it was briefly mistaken for a regression from the compiler change.

Also recorded: reconverge cannot gate a feature the compiler does not use itself
(`grep -c '^@face'` = 0) — such features need a DOUBLE-COMPILE gate, now enforced in
`_readset_gate.ps1`. And a wasm-only change guarded entirely by `#ifdef __wasm__` does **not** need
the 45-minute native regression: the native `#else` path is byte-identical, which is why that
reconverge returned the same hash. Right-size the gate to the blast radius.

▶ **NEXT:** click round-trip in a real browser (`prism_dom_host.js` end to end), then
`prism_dom_patch.nova` — the incremental update path that finally consumes M3.4's read-sets.

**✅ 2026-09-07 — M3.4 §3 READ-SET EMISSION LANDED (§18) + TWO ABI DEFECTS FOUND IN REVIEW AND FIXED (§19).**
Each `@face`'s read-set is now folded to a multi-word bitmask at compile time and emitted as
`nova_rt_register_face_readset_meta/_word` calls into a runtime registry — the data reactivity will
consume. **Review before commit found two defects, both measured, not hypothesised:**

* **§19.2 the metadata was not self-describing.** A mask's bit *j* only means something relative to a
  specific type's `leaf_paths_of` enumeration, and the emitted call recorded **no state type** — so
  §4b could not have interpreted its own input. Fixed by keying every group by
  **(face_id, state_type_hash)**.
* **§19.3 a second struct param's reads were invisible.** `_check_one_face` allows *at least one*
  struct param; `build_face_readsets` used only the **first** — so `fn render(state, theme)` dropped
  every `theme.*` read ⇒ a theme change never re-renders the face. Same failure class E1321 exists to
  prevent, re-entering through a parameter. **74 real functions** in `prism/` have that shape
  (`prism_con_prefs(theme, density)` first). Fixed by emitting **one group per struct parameter**.

⛔ **§19.1 — RECONVERGE IS BLIND TO THIS ENTIRE FEATURE, and that generalises.** `nova_compiler.nova`
contains **zero** `@face` annotations, and `build_face_readsets` early-returns `{}` for a face-less
program, so self-compilation never enters the emission path — the byte-identical fixpoint passes
**trivially**. I had explicitly (and wrongly) concluded it proved the leaf→bit ordering was
deterministic. **Any feature the compiler does not use itself needs a DOUBLE-COMPILE gate, not
reconverge** — now enforced in `_readset_gate.ps1` (compile a face-bearing probe twice, require
identical `.ll`, plus a vacuity guard so a `return {}` regression cannot pass on two identical
*empty* outputs). Recorded as memory `reference_reconverge_blind_to_unused_features`.

**Full RED-tier arc, every step verified directly (both implementing agents died on session-limit
before running a single gate, and neither had rebuilt — `gen3_test.exe` was 18 minutes older than
the source it supposedly validated):** gen4 rebuilt · self-test all KATs incl. the new
two-struct-param case · **negative control: the pre-fix binary emits 1 group, the new one emits 2**
(masks `2` and `10`, hand-verified) · double-compile byte-identical · reconverge byte-identical
(`FABF25ADE4A1D7A9…`) · full regression **BOTH modes 3592 PASS / 0 FAIL / 0 SKIP**.
A CI perf line flagged `float_array_sum +60%`; a controlled interleaved A/B on an idle host measured
**+1.8%** (within a ~20% host spread) — **measurement pollution from concurrent analysis, not a
regression.** Never accept "informational" on a perf number; A/B it.

**§20 INVALIDATION IS DESIGNED AND MEASURED** (`PRISM_M3_4_REACTIVITY_DESIGN.md` §20, now §1–§20):
compile-time write-sets **rejected on measurement** (only 13.4% of 97 real reducers qualify — and
they optimise changeset computation, ~13k compares/sec, the wrong target); the pointer-equality diff
short-circuit is **unsound in general** (NOVA permits `x.f = v` via `field_set`) though PRISM uses
mutation **0 times**, so it needs a compile-time guard rather than an assumption; and §20.7 is closed
— static read-sets are runtime-exact for **95.4%** of face/param pairs with over-invalidation at
**3.3%** (6.7% worst case), i.e. Solid-class precision at zero runtime bookkeeping.

▶ **NEXT: M0.3** (owner directive 2026-09-07 — M3.4 §4b deferred; full re-render is acceptable until
then, it is React-parity behaviour and §4b is the optimisation that beats it). Verified scope:
runtime is **34,659 lines / 1,522 `nova_rt_*`**, but `nova_runtime_wasm.c` defines **ZERO** of them
(488 lines, one `nova_rt_` mention, in a comment) and the wasm link uses **`--allow-undefined`** —
so a wasm build today compiles, links, and runs with the entire runtime missing, every call silently
returning 0. **Compile-success is zero evidence for wasm work.** Plan and landmines in
[`RESUME_HERE.md`](RESUME_HERE.md).

**✅ 2026-09-06 — M3.4 FOUNDATION COMPLETE: read-set analysis + `@face` both landed, RED-tier gated.**
Three compiler commits (`fcf47864`, `b2fb2d8c`, `f6765c12`), ~900 lines, each with reconverge
byte-identical + full regression BOTH memory modes (3592 PASS / 0 FAIL).

* **`readset_of`** — given a function and a struct param, the leaf fields it reads, transitively
  through callees and sliced through reconstructors. Runs on the typed AST (the IR erases some
  receiver types to `any`). KAT covers 12 cases incl. `if`/`while`/`for`/`match`.
* **`@face`** — marks a face and enforces three rules at compile time: E1320 (needs a struct
  param), **E1321 (must not read mutable module state — the one failure mode that costs
  CORRECTNESS: invisible to analysis ⇒ face never re-runs ⇒ stale UI)**, E1322 (must not return its
  own state type — that is a reducer).
* Both are **PRISM-agnostic**: the compiler knows nothing about `PrismNode`. §14's shortcut ("a face
  is any fn returning PrismNode") was deliberately refused — it would permanently couple a
  general-purpose compiler to one UI framework.

⛔ **NOTHING CONSUMES EITHER YET** — deliberate, and why all three commits were trivially
reconverge-safe. **Next: §3 changeset + §4b keyed invalidation**, the first change here that will
NOT be reconverge-trivial, since it alters what the runtime does at update time.

**Infrastructure fixed along the way** (three landmines, all the same shape — a gate reporting
something true about the WRONG artifact): a concurrency guard now refuses to start when another
NOVA run is active (`3974a2a1`; an orphaned CI silently corrupted four reconverge attempts via the
unconditional `lib/`+`std/` sync), `clang` added to the stray-process kill list, and a stale
committed `_gen4.exe` (1.49 MB, predating the `move` feature) refreshed — two gates silently prefer
it via `Test-Path`, so the move gate had been testing a compiler that rejects `move` outright.

**Blocking decision (unchanged):** owner GO/NO-GO on **T11 / M0.3, the runtime split** — now the
SINGLE blocker on the browser path, M1.7 having cleared. See
[`PRISM_VS_REACT.md`](PRISM_VS_REACT.md).

## Current focus — UPDATED 2026-08-20 (WEAPON PARITY Phase 1: cross-module soundness)

**Where we are:** New campaign — [`WEAPON_PARITY_PLAN.md`](WEAPON_PARITY_PLAN.md), closing every
capability gap vs C/C++/Rust/Go/Erlang/Python/JS in 7 phases (ecosystem scale explicitly out of
scope — decade-scale, not soloable). **That file is the tracker for this campaign; this section is
the pointer. Do not fork a competing tracker.** Phase 1 (soundness) gates everything after it: the
"zero annotations, it just works" claim is NOVA's sharpest weapon, and every cross-module hole is a
place where Rust-style friction sneaks back in through a *bug*, precisely where NOVA claims there
is none.

**LANDED — 1.1 cross-module exhaustiveness, 1.2 cross-module enum ctors, 1.3 cross-module default
params.** One root cause: `ti_infer_program_named`'s import scan processed **only** `mtag == "fn"`,
so everything an imported module declared that was not a function was invisible to the type
checker. Five separate registration gaps closed in `nova_compiler.nova` (TI import scan, TI
module-call path, IR `compile_module_ir`, IR module-call path). Per-fix detail + exact sites in
`WEAPON_PARITY_PLAN.md`.

**The lesson worth carrying forward.** The first cut of 1.3 fixed only the type checker. The
program then compiled, linked, ran and exited 0 — while printing `", World"` for `greet("World")`
and `1` for `add(1)` (correct: `"Hello, World"`, `111`), because IR still passed 0/null for every
omitted argument. **A loud E1003 had become a silent wrong answer** — strictly worse than the
original bug, and invisible to any exit-code-only gate. Both halves of a TI+IR feature must land
together, and the gate must assert VALUES.

**Gates:** reconverge gen5.ll == gen6.ll byte-identical · new CI stage 2k2
`_xm_soundness_gate.ps1` (7 exact value assertions) · `_xm_exhaustive_neg.nova` added to stage 2k
`_neg_type_tests.ps1` (29/0) · full regression both modes.

**ALSO LANDED — 1.2b imported struct ctors (`741c55a2`), 1.4 field-slot collision (`aa08ca45`),
1.5 `?`-in-lambda gated.** Phase 1 is now closed except for two items deferred by design (1.6
`null`≠`0`, 1.7 RC cycles) and two pre-existing holes found en route and recorded (1.8 a
non-defaulted param after a defaulted one is accepted; 1.9 variadic/named-args don't cross the
module boundary).

**1.4 is the one to re-read before touching field access.** `ir_fmap` is a flat `field_name → slot`
map; a static audit found **15 genuinely ambiguous field names** across `forge/`+`prism/`+`std/`
(166 struct blocks) — `body` alone resolves to 4 different slots (`Response`@3, `Request`@7,
`MpPart`@4, `PgMsg`@2). Ambiguous + un-inferrable receiver now resolves BY NAME against the object's
slot-0 type hash: `nova_rt_field_get` on reads, new `nova_rt_field_set_by_name` on writes via a slot
`-1` sentinel (the write must stay an *instruction* because `do_inc` is an emit-time decision;
guessing it leaks on every fresh temp or causes a UAF).

**⚠ The gate lesson worth carrying: reconverge is STRUCTURALLY BLIND to this bug class.** The
compiler has 8 ambiguous field names of its own yet is immune, because it destructures via
`match Stmt(tag, name, ...)` — positional, never consulting `ir_fmap`. Our deepest correctness gate
cannot see a defect that corrupts every dot-access in Forge/Prism. When a subsystem is exercised
differently by the compiler than by user code, reconverge proves nothing about it.

**Also: reproduce before fixing.** The 1.4 probe was run against the *unfixed* compiler first and
printed `untyped_a=300` instead of `1` — proving the probe detects the defect, that the corruption
was live, and that the other struct's access was already right *by luck* (which is what killed the
tempting "fall back to slot 0" shortcut: it would have broken the working half).

**Phase 1 CLOSED** (`3a8e64a1` finished 1.8 defaults-must-be-trailing and 1.9 variadic/named-args
across the module boundary, plus two hardening fixes to my own 1.4). Only 1.6 (`null`≠`0`) and 1.7
(RC cycles) remain, both deferred by design.

**Phase 2 CLOSED** (`fa4d77ef`) — and the headline is a process finding: **of 8 items, 5 were
already implemented, 2 partial, and exactly 1 needed building.** Only 2.1 nested constructor
patterns was real work (parser recursion + TI recursion in both pat_ctor branches + a shared
`ir_destructure_ctor` emitting a runtime tag test per nesting level, replacing three inline copies).
Pattern guards, operator overloading, the drop trait, generics-in-framework (74 uses in `std/`) and
did-you-mean suggestions all already existed. **Three of them had no test at all** — so the standing
rule is now: grep the live code before scheduling an item, and gate whatever you find.

**4.1 N>1 scaling — MEASURED, and the "regression" was a myth** (`b4d340f9`). The
0.76–0.82×-single-core figure had **no live measurement anywhere**: stage 2b proves correctness at
4/8 carriers and says nothing about speed, and all six `bench/programs` are single-threaded. Real
strong-scaling numbers on this 4-physical/8-logical host: **1.00x / 1.26x / 1.95x / 2.23x** at
NOVA_CARRIERS=1/2/4/8 (2.16x in-CI). That **exceeds the 1.8x bar** in the compiler-architecture
rules, and makes the un-copyable claim available: Rust's async is colored at the language level
forever, so a `spawn` that scales without coloring is something it cannot retrofit. Gated at stage
2b2 at a deliberately loose 1.30x — the gate catches a return to <1.0x, not a few percent of host
noise.

**⚠ Two lessons from that measurement, both worth more than the number:**
1. It exposed a real compiler bug: `let PER = TOTAL / WORKERS` at module level silently evaluated to
   **0** (even `let X = 24000000 / 8`), because a scalar *expression* fell through both
   module-scope mechanisms — literal propagation and const-store baking. Top-level code runs in
   `nova_main` while user `main` is `nova_user_main`, so the surviving `slot_load` read a foreign,
   zero-initialised frame. Fixed with a conservative compile-time folder that **declines to fold**
   rather than guess.
2. The benchmark's first run looked *great* — 60 ms — with a checksum of exactly `1+2+…+8`, because
   every worker's loop count was 0. **Every benchmark must assert a checksum proving the work
   happened.** A number measured against a silently-empty loop is worse than no number.

**NEXT:** 2.9 nested-pattern exhaustiveness (needs Rust's usefulness/witness algorithm over a
pattern matrix), 4.2 work-stealing between carriers (the ~49% parallel efficiency at 4 cores says
fan-in/scheduling overhead is real), then Phase 5 platform reach.

---

## Current focus — UPDATED 2026-08-15 (PRISM PHASE A: the presentation layer becomes real code)

**Where we are:** Prism — Framework #5, v0.1 shipped long ago as 140 lines of ANSI helpers — is now
being built to v1.0. The live tracker for this campaign is
[`PRISM_STATUS.md`](PRISM_STATUS.md); the execution path is [`PRISM_ROADMAP.md`](PRISM_ROADMAP.md)
and the normative contract is [`PRISM_SPEC.md`](PRISM_SPEC.md). **This section is the pointer;
do not fork a competing tracker.**

**The sequencing insight that unblocked everything.** Prism's hard blockers (M0.3 runtime
core/host split, M0.4 closures across the WASM boundary) are RED compiler work in
`nova-compiler/`, 10-18 weeks combined. The earlier reading was that Prism could not start until
they landed. That was wrong: **a `face` is initially just a NOVA function returning a node tree.**
The `face`/`->` syntax is sugar the compiler adds at M3.1. So the entire library layer —
**Phase A, milestones MA.1-MA.8, ~9-10 weeks, every one GREEN with zero compiler risk** — can be
built now, in `prism/`, touching no compiler or runtime file. Library first, syntax later; exactly
how `forge_html` was built. Phase A runs in parallel with the compiler work with no file contention.

**Landed (commit `c55c8153`):**
- **MA.1** — `prism/` exists: 14 subfolders, `nova.toml`, per-folder READMEs. The old
  `nova-compiler/test_programs/prism.nova` moved to `prism/backend/ansi/prism_ansi.nova` with all
  17 functions re-prefixed `prism_ansi_*`. Three demo tests referenced it (not one, as briefed);
  all three updated and re-verified passing identically. Module resolution came free by extending
  `_proc_util.ps1`'s existing forge→`lib/` sync with a recursive `prism/` block — `nova_ci.ps1`
  untouched.
- **MA.2** — `prism/core/prism_node.nova` (338 lines) + KAT (172 lines, **6/6 green**): the
  backend-agnostic node-tree value type every widget, backend and dev tool builds on.

**Two findings from MA.2 that outlive Prism:**
1. ★ **Enum variant constructors are FILE-LOCAL in NOVA.** From an importing file, bare `Variant()`
   gives `E1002 unknown identifier` and qualified `mod.Variant()` gives `E1000 no exported
   function`. Independently re-verified with a two-file probe. **This blocks ANY multi-module ADT
   design** — typed errors, message/event enums, state machines, protocol tags — not just Prism.
   The workaround is a zero-arg wrapper function per variant in the declaring file; `prism_node.nova`
   ships 22 of them. Plan that wrapper layer up front or keep the enum and its constructors in one file.
2. **Doc counts were wrong.** "26 primitives" is really **22** (the spec's own Part III tables sum to
   7+4+6+5) and "44 keywords" is really **39**. Corrected across the spec, roadmap, status and plan;
   the unspecified **Meta** group (`portal`/`focus_scope`/`clip`/`transform`/`animate`) is explicitly
   deferred rather than invented to make a number match.

**In flight:** **MA.3** — all 22 primitives as plain `prism_*`-prefixed functions returning
`Result<PrismNode>`, split into an arrangement+content half and an interaction+structure half, each
KAT-proven. Two spec obligations are enforced at the library layer rather than deferred to the
compiler: §10's mandatory identity selector on `each`/`grid` (duplicate keys are an error, not
last-write-wins) and §15.1's injection-unrepresentable guarantee (`prism_link` allowlists schemes;
`javascript:`/`data:`/`vbscript:` are rejected, never escaped).

**Also closed this session (`a2e7aaa1`):** a live CI bug — the `[CI 2k/3]` negative-type-error gate's
`$LASTEXITCODE` check had been displaced below the `2l` wasm stack-guard probe, which overwrote it.
**The Tier-1.5 type-soundness gate could never fail the build.** Check moved adjacent to its own
invocation; every other stage audited for the same displacement.

**Next after MA.3:** MA.4 typed `look`/`palette` → **MA.5 the server-side HTML renderer, which makes
Prism immediately useful to Forge** → MA.6 ANSI backend → MA.7 generated catalog → MA.8 gate wiring.
The RED compiler path (M0.3, M0.4) remains the true critical path to a browser and needs a separate
go-ahead.

---

## Current focus — UPDATED 2026-08-10 (CRASH-SAFE DEFER: shadow stack + fault-isolated drain)

**`defer` is now crash-safe.** Per-task shadow stack: the compiler registers each `defer` site
via `nova_rt_defer_push(fn_ptr, a1, a2, nargs)` and the fiber trampoline drains the stack on
panic. Each deferred call runs inside its own nested `setjmp` so a fault in one cleanup cannot
cascade. Values are captured at defer-declaration time (like Go). Normal-path semantics
UNCHANGED (inline expansion still runs at each exit point + pop).

This reverses the earlier REJECTION (documented below). The key insight was fault isolation:
the concern that blocked the earlier proposal — "a cleanup that faults on the fault path turns
one crash into two" — is solved by the nested setjmp boundary per entry.

**Gate**: reconverge gen5.ll == gen6.ll byte-identical (the compiler doesn't use defer itself,
so self-compilation output changes only in the preamble declares). 107 tests pass / 0
regressions. Both NORMAL and FULLRC modes clean. KAT: `_kat_defer_panic` proves both
`defer send(pool,c)` and `on_exit_send(pool,c)` return the resource after a panic.

**Files changed**: `nova_runtime.c` (NovaDeferEntry, push/pop/drain, wired into 4 fiber exit
paths), `nova_compiler.nova` (defer_push at sites, defer_pop at exits, 2 new LLVM declares),
`_kat_defer_panic.nova` (rewritten to assert both paths survive).

**Limitation**: only plain function calls with ≤2 args get crash-safe registration. Method
calls, closures, dynamic calls, and 3+-arg calls silently skip registration. All 5 production
defer sites are covered. `on_exit_send` remains preferred for pool resources (eager cancel,
task-scoped).

---

## Current focus — UPDATED 2026-08-08 (ORM HARDENING: 3 commits, 12/12 green incl. live PG)

**Committed** on `highlevel-upgrade`: `9c8e1f84` (data integrity + pool corruption),
`e0f0f5a1`-range (typed enum handle + MySQL pooling + transactions), `318cf3ee` (measured perf).

⚠️ **These commits also swept in the previously-UNCOMMITTED DB-driver rewrite** that the note below
attributes to a concurrent session — `forge_pg.nova` / `forge_mysql.nova` / `forge_orm.nova` were
already modified in the working tree, so staging them committed that work too (commit 1 reports a
60% rewrite of `forge_pg.nova`, larger than this session's own edits). Nothing was lost or reverted,
and the full ORM suite is green, but the authorship of those diffs is mixed.

**What was broken and is now fixed** (each verified by reading the source, then by test):
- `_pg_run_batch` / `pg_exec` treated **EOF mid-query as SUCCESS** → a dead connection returned
  `ok([])` from a SELECT and `ok(0)` from a write. A DB outage was indistinguishable from "0 rows";
  a write that never happened reported success; and `pg_ping` (being `is_ok(pg_exec ...)`) declared
  a DEAD connection healthy, so the pool kept handing it out. One missing `had_err = 1`.
- `pg_with_tx` / `mysql_with_tx` **discarded BEGIN, COMMIT and ROLLBACK results** and returned the
  BODY's Result → a failed COMMIT (deferred FK, serialization failure, deadlock, dropped conn)
  reported success for data the server had just rolled back. A failed BEGIN ran the body with no
  transaction at all.
- Every pooled path released with `defer send(pool, conn)`, which is **not crash-safe** (defer
  inlines at exit points; a panic longjmps past them) → pool drained to empty, then unbounded
  `recv` parked forever. Now `on_exit_send` + `cancel_on_exit_val` + bounded `select_timeout`.
- forge_orm's sqlite path paired `pool_acquire_to` (which REGISTERS a release) with a bare
  `defer send` (which never cancels it) → **connection returned TWICE**, duplicate handles in the
  pool, two tasks sharing one physical connection. KAT measured 14 connections in a pool of 3.
- **Bools were bound to PostgreSQL as `"true"`**, which PG rejects for an int column (22P02) →
  EVERY `orm_insert`/`orm_update` of a struct with a bool field failed on PG while silently
  succeeding on SQLite. Root cause: a bool reads as `int`/`"1"` inline but `bool`/`"true"` across a
  function-call boundary (measured — see memory).
- **MySQL had no pool at all** through the ORM (one shared socket; MySQL's per-command packet
  sequence number means concurrent queries corrupt each other). `forge_mysql` already had the whole
  pool API — `orm_open` simply never wired it.

**Now**: handle is an `enum OrmDrv` (exhaustiveness-checked, E1009) inside an `OrmDb` struct; every
dispatch is a `match`; `orm_rows` is the sound Result primitive; `orm_exec` returns `Result` so an
**ignored write error is a compile error**; `orm_with_tx` gives driver-agnostic transactions.
PostgreSQL read path went from 1383 ms to 626 ms (local A/B measurement, not CI).

**Next on this thread**: prepared-statement caching (every query still sends an UNNAMED Parse, so
the server re-parses and re-plans each time) — the largest remaining win. Then streaming cursors and
a batch/COPY path; both are absent today, so a large SELECT materialises entirely in memory.

---

## Current focus — UPDATED 2026-08-08 (DISTRIBUTION: bundled toolchains SHIPPED)

**⚠️ THE WORKING TREE HAS SUBSTANTIAL UNCOMMITTED WORK. Nothing below is committed yet.**
Branch `highlevel-upgrade`, on top of `98cce24f`. Another session is concurrently rewriting the
DB drivers (`forge_pg.nova` / `forge_mysql.nova` / `forge_orm.nova` / `forge_storage.nova`) —
those diffs are NOT from this work; leave them alone.

**SHIPPED — NOVA now distributes as ONE self-contained download per platform, LLVM included.**
Live at `https://novachan.org/download.html` (Vercel; the repo remote is Bitbucket).
- `nova-0.1.0-windows-x64.zip` (81MB) — TRULY zero-dependency (llvm-mingw bundles a full
  mingw-w64 UCRT sysroot). Proven: built + ran with `PATH` = `C:\Windows\system32` only.
- `nova-0.1.0-linux-x64.tar.xz` (86MB) — proven building with a **completely empty `PATH`**.
  Needs system `libc6-dev` only (official LLVM ships no libc). NOT "zero-dependency" — say so.
- macOS: NOT built. Blocked on CI, not engineering — see the release-pipeline note below.

**BUGS THIS FOUND AND FIXED (all in `nova_compiler.nova`, reconverged Windows AND Linux):**
- 🔴 **`nova build` could NEVER link on Linux.** `nova_link()` had a Windows lib branch and NO
  Unix branch — no `-lm`/`-lpthread`/`-ldl`, while `nova_runtime.c` always references libm.
  Invisible because Linux was only ever exercised via `bootstrap_linux.sh`, which passes those
  flags in its own hand-written clang command. `-lpthread -ldl` are gated on `linux` because
  macOS has no `libdl.dylib` (`-ldl` = hard link error there).
- `-fms-extensions` is needed at **THREE** sites, not two (`nova_warmup_runtime`, `nova_link`'s
  `rt_cc`, AND the main link `cmd` — the last covers every explicit `--target` build).
- Windows `cmd.exe` mis-parses a quoted space-containing first token → `_win_wrap_cmd()`.
- New: `nova_find_clang()`, `nova_find_version()`, `nova toolchain status|path|install`,
  exe-relative fallbacks in `resolve_module_file()`, and the default Windows triple moved
  msvc → gnu (decision recorded in `NOVA_DESIGN/decisions/windows_toolchain_abi.md`).

**FORGE/STD DUPLICATE-SYMBOL CLASS — CLOSED.** Full gate went **2831 PASS/21 FAIL → 2851/1**.
19 forge wrappers collided with the `std/` module they imported (NOVA does not mangle per
module). **Do NOT "fix" this class by adding mangling** — the link errors were MASKING
self-recursive stubs (`fn f(x) -> return f(x)`) and real hangs; mangling turns a loud link
failure into a silent stack overflow. Correct pattern = zero name overlap (see
`lib/forge_anagram.nova`). Remaining 1 FAIL = `forge_pg_test`, the other session's WIP.

**GATE STATUS (full arc, complete):** reconverge gen5==gen6 byte-identical on **Windows AND
Linux**; regression NORMAL 2851/1/33 and FULLRC 2851/1/33 — *identical*, which is the proof
that none of the above introduced a refcount/leak regression.

**OPEN / NEXT:**
- ⏸️ **Decision pending (owner):** bundle musl so Linux needs no system glibc and output
  binaries are fully static — would make Linux match Windows. Real work, not a flag.
- ⏸️ **GitHub mirror** — owner said yes, after the above. `.github/workflows/release.yml` is
  written and correct but CANNOT run: the remote is Bitbucket. This is the ONLY thing blocking
  macOS + automated releases. Until then `site/downloads/` holds hand-built archives and is
  gitignored so 86MB binaries never enter git history.
- 12 `_proof_*_test` files have **never run**: `_orphan_coverage_manifest.txt` lists them with a
  trailing `.nova` and the harness appends `.nova` again → double extension → silent SKIP.
- False-passes: `wasm_compute_test` (computes a value nothing checks — the WASM runner calls
  `nova_user_main()` and ignores the result), `discovery_test` (needs `nova test` discovery mode;
  the harness only builds+runs, so its 4 `assert`s never execute).
- ⚠️ A fleet agent's `rm -f _audit_*` destroyed ~22 untracked scratch files belonging to the
  concurrent session (unrecoverable). Fan-out prompts MUST mandate a run-unique scratch prefix.

## Current focus — UPDATED 2026-08-01 (rapid-dev: BUILTIN SOUNDNESS CAMPAIGN)

**⚠️ READ FIRST — the builtin mass-production era is OVER; it was shipping broken code.**

Adding ~1300 builtins by modelling each new function on its neighbour propagated defects
wholesale. A 3-lens audit fleet + measured before/after proof found them. Status: ✅ ALL FIXED.

- ✅ `08b03d37` **dense-dict iteration — 59 builtins read uninitialized heap.** `NovaDict` is DENSE
  (`keys/vals[0..size-1]`, compacted); 59 builtins iterated `i < d->cap` using `hashes[i] != 0` as an
  occupancy sentinel. Reads uninit memory + treats garbage as live entries; and the sentinel is
  invalid anyway (FNV-1a/`nova_rt_hash` can return 0 → drops a live entry). Now bound by `d->size`.
- ✅ `e25932b1` **duplicate LLVM `declare` — EVERY compiled program failed to link.** 10 duplicates
  across both backends; LLVM rejects a redeclared function and the declare block goes into every
  emitted program. `nova_rt_to_float` had CONFLICTING attributes (`nounwind` vs `nounwind readnone`).
  **Hidden for weeks by dev-mode's deferred reconverge.** Also hardened `_bootstrap_reconverge.ps1`,
  which checked only `Test-Path` after linking — a failed link left a STALE exe in place and let the
  next pass run the WRONG compiler, reporting a bogus "DIVERGED" instead of the real error.
- ✅ `e67ee810` **builtin soundness sweep — 8 of 10 probe classes SEGFAULTED before it.** Measured
  with an isolated probe per case against pre-fix vs post-fix runtime:
  `flatten_map([1,2,3])` CRASH139→ok (elements read as ptrs 0x1/0x2/0x3) · `truncate_ellipsis(s,-5)`
  CRASH127→ok (`buf[-5]=0` heap **underflow**) · `str_mul`/`repeat_each` CRASH139→ok (`len*n` wrapped
  size_t) · `dict_to_query_string` 9KB key CRASH139→ok · `pad_both(null,null)` CRASH139→ok ·
  `list_sum_int(42)`, `max_by_abs("str")` CRASH139→ok (wrong-type handle).
  Root cause: all 173 `nova_mem_find_tag` checks sit before line ~19765; the builtin region (24000+)
  had **ZERO** across 239 functions, using a NULL-only guard that stops a literal null but not a
  valid handle of the wrong type. Fixed via checked accessors (`nova_as_list`/`nova_as_dict`) +
  `nova_str_safe` over 511 casts, plus 14 arithmetic fixes (overflow-checked sizing, clamped negative
  lengths, `INT64_MIN` negation UB in gcd/lcm/max_by_abs/min_by_abs).
  **NEW STANDING GATE:** `_run_builtin_soundness.ps1` — links straight against the runtime, needs no
  compiler, so it runs even mid-reconverge. Run after touching any builtin.
- ✅ `92e91cd5`/`541ac463` builtin batches 27-28 (16 new, **1305 total**)

**RULE GOING FORWARD:** builtin count is NOT a goal. Every new builtin must verify the accessor +
size-arithmetic contract against the actual struct definition, never against the adjacent function.
See memory `[[builtin-needs-type-tag-check]]`, `[[novadict-dense-layout]]`,
`[[duplicate-declare-breaks-all-links]]`.

**MASTER-PLAN WORK LANDED (2026-08-01, after the soundness campaign):**
- ✅ `f88e622a` **RECONVERGE CERTIFIED gen5==gen6 byte-identical** — new bootstrap installed
  (1.77 MB → 2.34 MB, all 1305 builtins). This ALSO unblocked the "gen3 truncation" backlog:
  the old Jul-26 gen3 silently dropped newly-added compiler code, which is why several
  source-done features were dead.
- ✅ `4f524b26` **LOCK-4 / L7 #36 inc3c-part2 — sized numerics are now USABLE.** `let x: u8 = <expr>`
  wraps, including RUNTIME-valued vars (loop accumulators, fn results, reassignment) that
  const-fold cannot forward. 4 hooks: `_lock4_ann_width`, the annotation bridge at typed-let
  lowering, `copy` honouring a builder-seeded width, and SLOT WIDTH FLOW (slot_store records /
  slot_load restores). **Why it no longer hangs:** the slot width is a MONOTONIC lattice
  (absent → `<width>` → `""` conflicted/absorbing), so each slot changes state at most twice and
  `ir_infer_types`' fixpoint always terminates; the earlier attempt oscillated. KAT 11/11,
  default int verified byte-identical-behaviour.
- ✅ `7e9b4e11` **GAP-1 labeled break/continue CLOSED — it now actually works.** Codegen had been
  in tree since `9aee01e4` but the parser rejected every labeled loop as "empty body": the label
  branch went through `parse_stmt(pos+2)`, so the loop parsers took their body-indent reference
  from the KEYWORD's column, which sits right of the label. Gave the loop parsers an explicit
  `ref_col`, split out `parse_loop_stmt`, and dispatch labeled loops via `_ll_parse_loop`.
- ✅ `3e56c6e1` **CYCLE 3-G CLOSED — `sum()` over a comprehension returned a float.** A comprehension
  desugars to `map()`, typed plain "list"; the dispatch treated every non-`intlist` as float, i.e.
  read "unknown" as "float". Now only a KNOWN float type takes the float variant; unknown routes to
  `nova_rt_sum_any`, which decides from `elem_kind` at runtime and returns a self-describing value
  (raw int, or BOXED float). Float comprehensions still correctly yield floats.
- ✅ `2a720dd6` **CYCLE 3-G part 2 — `min()`/`max()` over a comprehension had the same bug** (1.0/5.0
  instead of 1/5). Same root, same fix: `nova_rt_list_min_any`/`nova_rt_list_max_any`.
- ✅ `2cbb8688` (certified `bd8dc1dd`) **comparisons yield BOOL — `print(x == y)` printed `1`, not `true`.**
  Found by dogfooding; a direct Python-parity failure given NOVA's "simpler than Python" bar. Only bool
  LITERALS rendered correctly. TWO independent paths both needed fixing: (1) `ir_infer_one` typed the
  RESULT register of eq/neq/lt/le/gt/ge and not/and/or as "int" — the instruction's own IrType is the
  OPERAND type (it picks the float/str/int compare variant) and is unchanged; only `rt[dest]` moved to
  "bool". (2) const-folded literal comparisons never reach inference, so 7 `ir_const_fold` sites now emit
  a bool-typed constant. Also fixed a latent LOCK-4 interaction: the int/int compare propagated the
  operand WIDTH (`@w@`) onto its result, so a `u8` operand would have made the backend mask a boolean.
  SCOPE GUARD: `neg`/`bitnot` stay INTS (an initial mis-patch made `neg` bool; the probe caught it and
  the KAT now pins it). KAT `_kat_bool_render` covers folded + runtime + the neg/bitnot guard.
- 🔄 **L8 call-overload — root cause identified, partially working.** `obj(args)` → `Struct__call`
  works when the callee's type is already resolved (`let d: Doubler = ...`, a param, a field).
  It does NOT work for `let d = Doubler(3)` because at constrain time the callee is still an
  unresolved type VARIABLE (measured: `kind=var`) — constraint solving is deferred, and the
  "expected Doubler" in the error is the type printed after later zonking. Also fixed the guard to
  consult `ti_type_methods` (`ti_has_name` never carries `Type__method` entries, so the redirect
  could never fire at all). Full fix needs the call constraint DEFERRED until fn_t resolves
  (the `ti_bound_checks` pattern) — inferrer-deep, tracked with an in-code limitation note.

**OBSERVATION (owner's call, NOT changed unilaterally):** `slice()` is typed string-only
(`(string,int,int) -> string`), so `slice(myList, 1, 3)` is a type error. List slicing works via
`xs[1:3]` and `list_slice(xs,1,3)`, so nothing is broken — but Python slices uniformly, and a
split surface is a wart against the "simpler than Python" bar. Making `slice` polymorphic would be
additive (no existing code breaks) but it is a public-API design decision, so it is left for the owner.

**DOGFOOD SWEEP (clean):** HOF (map/filter/lambda), dict keys/values/contains, join, string repeat,
INT64_MAX, shifts, negative int division, nested dicts, list slicing, negative indexing, sort over
keys, and all list ops over comprehension results — all verified correct.

**BATCH 2 — BACKLOG ITEMS LANDED (2026-08-01, certified `gen5==gen6` `721e5369`):**
- ✅ `3f851358` **FD_SETSIZE guard — POSIX `select()` had a STACK BUFFER OVERFLOW above 1024 FDs.**
  Windows `fd_set` is `{count, array[FD_SETSIZE]}` so the `#define FD_SETSIZE 4096` genuinely resizes
  it; POSIX `fd_set` is a FIXED BITMAP indexed BY DESCRIPTOR NUMBER that glibc pins at 1024 regardless.
  `FD_SET(fd,...)` with fd>=1024 wrote past a stack object — reachable from any server accepting >1024
  concurrent connections, i.e. ordinary load. Now: never FD_SET an out-of-range fd, cap the wait to 1ms,
  and wake those waiters so they retry (a spurious wake is harmless; skipping them would park forever).
  Mitigation, not the end state — POSIX >1024 wants poll()/epoll(), still open.
- ✅ `58a7a6a3` **ALPN server** — `tls_listen_alpn(s, "h2,http/1.1")` on BOTH SChannel (blob as a 3rd
  input buffer to AcceptSecurityContext + SECPKG_ATTR_APPLICATION_PROTOCOL query) and OpenSSL
  (`SSL_CTX_set_alpn_select_cb`, server preference wins). Fail-open by design.
- ✅ `4861b196` **CYCLE 2 PARTIAL** — float HOF callbacks box at the trampoline. FIXED: `map(named_fn)`
  and `map(fn(x) named_fn(x))`. STILL OPEN: `map(fn(x) x.price)` — measured at IR level, `frt` for the
  lambda is not "float" because `ir_analyze_return_type` doesn't resolve a bare struct-field read.
  Making it do so is what the in-code note at ~20408 records as "tried and REVERTED (perturbs the S4
  fixpoint)", so it was NOT bolted on.
- ✅ `808342ca` **LOCK-6 Phase 2 `@cdecl` — PROVEN FROM A REAL C HOST.** A C program with its own main
  called NOVA with NO prior init (`event(21)=42`) and used a NOVA fn as a genuine `qsort` comparator
  (`sorted: 1 2 3 5 7 9`). Root enabler: `nova_rt_init()` is NOT idempotent (critical sections + signal
  handlers), so added `nova_rt_ensure_init()` (InitOnceExecuteOnce / pthread_once) and routed
  `nova_rt_init_args` through it too. Composes with `@export`. **LOCK-6 no longer blocks Prism/Edge/Reactor.**
- ✅ `0496cd60` **LOCK-5 `kill()` — safepoint termination.** `kill(pid)` / `kill_pending()`. The target
  unwinds through its OWN fault_buf, i.e. the exact path a panic takes, so teardown is the proven one.
  Cooperative by design (BEAM's reduction-boundary trade): async teardown would free RC objects still in
  use and could abandon a held lock. **LOCK-5 no longer leaves Mesh supervision "fiction".**
  OPEN: a task parked forever on a channel is not force-unlinked (needs per-list locked removal);
  signal-based involuntary preemption remains post-v1.

- ✅ `c6ca9ad7` **Wave-B #6 (part 1) — fresh owned TEMPORARIES are now dropped. Targeted leak
  HALVED 2000 -> 1000, ASAN-clean in BOTH modes.** The pinned test's model was WRONG: the leak is
  not the insert-inc but a TEMP-ARG LIFETIME gap — in `"row-" + str(i)` the INTERMEDIATE `str(i)`
  allocation goes to `str_concat`, which reads it and allocates a NEW string, retaining nothing,
  and nobody dropped the +1.
  **Soundness (dropping a BORROW is CORE_GAP 0.10 = UAF):** a register is dropped only if ALL of
  (a) produced by a whitelisted FRESH-ALLOCATION call — a borrow can never qualify, (b) used
  EXACTLY ONCE in the whole function — which is what makes it sound with no liveness analysis,
  since one use cannot be live after its consumer, (c) that use is an arg to a whitelisted
  NON-RETAINING consumer. Whitelists verified by READING the runtime. Retaining consumers are
  excluded (that is MOVE-on-insert, separate + riskier). `nova_rc_dec` is pointer-validated as a
  backstop and `find_tag` rejects the `int_to_str` small-int CACHE range, so the one producer that
  can return a non-owned pointer degrades to a no-op.
  **Gotcha that cost two cycles:** string `+` is IR op `"add"` with a str-typed result, NOT a
  `"call"` — the EMITTER turns it into `nova_rt_str_concat`.
  KAT `_kat_w6_uaf_guard` pins what must NOT be dropped (two-use temp still readable, stored
  results readable, chains, container-retained values). `_kat_w6_temp_drop` measures the delta.
- ✅ `23af36ca` **Wave-B #6 part 2 — fresh strings are OWNED. Slot-rebind leak 1000 -> 1.**
  Wave-B #6 is CLOSED for the string-temp class: the original 2000-per-1000-iteration leak now
  measures **1** (the final live value). ASAN-clean, 14 KATs green under FULLRC.
    part 1 `c6ca9ad7`  temp-arg leak     2000 -> 1000
    part 2 `23af36ca`  slot-rebind leak  1000 -> 1
  Root: the FULLRC slot-drop pass's owned-set was CONTAINER-ONLY (make_list/dict/struct/closure
  + channel_create), so a slot holding a fresh STRING was never droppable. Added the same verified
  producer whitelist plus the `add`-with-str-result form (how string `+` is represented).
  Safe because widening the owned-set only adds CANDIDATES — the escape guard (a value passed at
  arg index > 0 of a call marks its slot escaped) and the all-stores-owned rule (a string LITERAL
  is neither a call nor an add, so such a slot stays non-droppable) both still apply. KAT
  `_kat_w6_slot_string` pins the escape guard: 5 pushed strings remain readable after the loop.
  **STILL OPEN:** `_move6_insert_leak_test` reports its 2001 baseline unchanged — ITS leak is the
  retained-INSERT case (MOVE-on-insert), which neither part touches.

- ✅ `f74454c1` (certified `a4c72825`) **Wave-B #6 part 3 — MOVE-on-insert. The gated test itself now
  prints `CONCAT/DICTSET INSERT LEAK CLOSED`.** concat 2001 -> 2, dictset 2001 -> 2. ASAN-clean.
  **Why it is safe NOW when the earlier attempt was not:** a container insert universally RETAINS —
  `list_append_no_rc`'s elision was DISABLED as unsound by CORE_GAP 0.10 (ASAN caught the UAF), so
  both variants take their own +1. The temp's ORIGINAL +1 was simply never released; dropping it
  makes the container sole owner, i.e. the RC invariant restored.
  POSITION IS ENFORCED: only the RETAINED VALUE slot is a candidate (append arg 1, dict_set arg 2,
  index_set arg 2) — dropping arg 0 would free a live container.
  Two discoveries, both from reading emitted IR: (1) a string concat RESULT is itself a fresh
  allocation and is the value most often inserted — it was a consumer but not a PRODUCER; (2)
  `d[k] = v` is IR op `index_set` which has **no dest**, and marking was keyed on the consuming
  instruction's dest, silently excluding every dict assignment. Marking is now keyed on the VALUE
  REGISTER, which also removed the multi-temp joining logic.

**WAVE-B #6 SCOREBOARD (per 1000 iterations):**
| part | class | before | after |
|---|---|---|---|
| 1 `c6ca9ad7` | temp-arg | 2000 | 1000 |
| 2 `23af36ca` | slot-rebind strings | 1000 | 1 |
| 3 `f74454c1` | MOVE-on-insert | concat 2001 / dictset 2001 | 2 / 2 |

**STILL OPEN:** the pinned test's `call` column stays 2001 — inserting the result of a USER
function call. Closing it needs the producer whitelist to cover user fns, which requires PROVING
a callee returns a fresh allocation rather than a borrow (a borrow would be CORE_GAP 0.10). Not
guessed at.

- ✅ `c9659065` (certified `046943b4`) **Wave-B #6 part 4 — fresh-return PROOF. The last column falls:
  `call` 2001 -> 2. ALL THREE columns now read `concat=2 call=2 dictset=2`.**
  To MOVE a user call's result the caller must know the callee returned a +1 it OWNS, not a BORROW
  (a fn returning `xs[0]`/`self.name` hands back a pointer its container still owns — dropping that
  is CORE_GAP 0.10 UAF). So it is PROVEN, whole-program and fail-closed, exactly like the existing
  `_s1` struct-return prover: a fn qualifies ONLY if EVERY return hands back a register whose
  defining instruction is itself a proven fresh allocation. Param / slot_load / index_get /
  field_get / unproven call / constant all disqualify. No fixpoint over call chains.
  **Why it silently didn't fire at first:** `all_fns` holds PRE-INFERENCE IR, where a string `+` is
  an untyped `add` — the str type that marks it fresh is assigned by `ir_infer_types`. So
  `return "item-" + str(i)` looked like a plain add and was rejected. The prover now types each fn
  first. The failure mode was SAFE (fail-closed -> no drops emitted, leak simply stayed), which is
  exactly why it was invisible without a diagnostic.
  **Safety pinned by `_kat_w6_fresh_proof`:** PROVEN = make_fresh; REJECTED = borrow_elem (`xs[0]`),
  borrow_field (`bx.b_name`), borrow_param, mixed (one fresh path + one borrow path). After
  inserting those borrowed values the originals are verified intact. ASAN-clean, 18 KATs green.

**WAVE-B #6 FINAL SCOREBOARD (per 1000 iterations) — CLOSED:**
| part | class | before | after |
|---|---|---|---|
| 1 `c6ca9ad7` | temp-arg | 2000 | 1000 |
| 2 `23af36ca` | slot-rebind strings | 1000 | 1 |
| 3 `f74454c1` | MOVE-on-insert | 2001 | 2 |
| 4 `c9659065` | insert of user call | 2001 | 2 |

**LOCK-4 inc3d (packed sized arrays) — MEASURED BLOCKER, deferred with evidence.** inc3d changes the
LAYOUT of `NovaList.data` (packed by width instead of 8 bytes per element). Measured in
`nova_runtime.c`: **575 raw `->data[` accesses vs only 34 `elem_kind` guards** — i.e. ~541 sites read
`l->data[i]` assuming 8-byte elements. Under a packed layout every one of those becomes a
WRONG-WIDTH read: silent memory corruption, not a clean failure. Landing this safely needs either a
width-guard audit of all 575 sites, or a proof that no unguarded entry point can ever observe a
packed list (the S4 deopt discipline generalised). That is a design + audit job, and a PARTIAL
implementation is strictly worse than none here. NOT attempted — this is the "widest runtime change"
the plan calls it, and the failure mode is exactly the uninitialized/wrong-width read class this
session spent its time eliminating.

- ✅ `6bd9416d` (certified `f0421911`) **explicit SIMD path** — 7 builtins: `simd_add/sub/mul`,
  `simd_scale`, `simd_dot/sum`, `simd_ready`. REAL vectorization, verified not assumed: clang reports
  *"vectorized loop (vectorization width: 4, interleaved count: 4)"* = 4-wide AVX doubles. A raw
  float list (elem_kind 2) is literally a contiguous `double[]`, so a plain loop over it vectorizes —
  better than intrinsics here because one portable source covers SSE/AVX/NEON and the width follows
  `-march`. SOUNDNESS: a boxed list holds POINTERS, so every kernel REFUSES unless both operands are
  genuine raw float lists (empty list / 0.0 on refusal, never a garbage buffer); length mismatch uses
  the SHORTER operand. `_kat_simd` pins that an int list AND a boxed float literal are both refused.
  Also typed `simd_dot`/`simd_sum` float-returning in both whitelists — without that they returned
  correct bits that `str()` printed as an integer (the CYCLE 3-G result-vs-operand-type class again).
  KNOWN LIMITATION: a float LITERAL builds boxed, so it is not SIMD-ready; raw mode comes from
  pushing floats. Making literals build raw is a separate list-literal-construction change.

**MONOTONIC TYPE-ID VTABLES — MEASURED AND SPECIFIED (was a hunch, now has numbers).**
Dynamic method dispatch currently emits a LINEAR chain of `eq` + `branch`, one arm per
implementation, over `nova_rt_type_hash(recv)`. Benchmarked with the SAME 2.4M total dispatches
at each width (`_bench_dispatch` / `_bench_control`):

| impls | time | per dispatch |
|---|---|---|
| 2 | 55.8 ms | 23 ns |
| 4 | 89.6 ms | 37 ns |
| 12 | 176.9 ms | 74 ns |
| 24 | 350.2 ms | 146 ns |

Monomorphic control (identical loop shape, one type -> static call): **0.098 ms**. The cost is
almost perfectly LINEAR in the number of implementations — doubling N doubles the time — so the
COMPARE CHAIN is the dominant term, not `find_tag`. (Removing `IsBadReadPtr` from `find_tag`
bought ~10%: `b6debe3e`. That was worth doing but is not the main cost.)
**This validates the backlog item with data.** The cheapest correct fix needs NO new runtime and
NO struct-layout change: sort the implementations by hash and emit a BALANCED COMPARISON TREE
instead of a linear chain, using only the existing `eq`/`lt`/`branch` ops -> O(log N). At N=24
that is ~5 compares instead of 24. A true jump-table vtable would need DENSE type ids, which means
changing what struct slot 0 holds — a much wider change for a smaller marginal gain over O(log N).

- ✅ `789a4246` + `b6debe3e` (certified) **"monotonic type-id vtables" CLOSED — as a MEASURED HYBRID,
  not the framing the item assumed.** Shipped result is faster at EVERY width with no regression:

  | impls | linear (was) | tree-only | **hybrid (shipped)** |
  |---|---|---|---|
  | 2 | 55.8 ms | 69.3 ms | **53.4 ms** |
  | 4 | 89.6 ms | 104.2 ms | **82.4 ms** |
  | 12 | 176.9 ms | 171.7 ms | **167.9 ms** |
  | 24 | 350.2 ms | 209.6 ms | **218.9 ms (-37%)** |

  **A blanket binary search would have REGRESSED the common case 16-24%** — it costs an extra `lt`
  + branch per level, and most methods have 2-4 impls. So the crossover sits where the data puts it
  (>= 8 impls). Uses ONLY existing eq/lt/branch ops: no new IR op, no runtime change, and NO dense
  type-id scheme (that would mean changing what struct slot 0 holds — far wider, smaller marginal
  gain over log N). Both paths converge on one `dyn_miss`, so the #8 S8.0 loud-panic fallback is
  unchanged. Correctness pinned by `_kat_dispatch` (7 types, each must reach ITS OWN impl + a sum
  check, since a mis-built tree would silently call the wrong method).
  Also `b6debe3e`: `find_tag` — the soundness backbone behind every checked accessor and RC op —
  was calling Windows `IsBadReadPtr` (deprecated, drives exception machinery) on every call. It is
  redundant when the heap extent is known, since the range check above already proves the bound
  without dereferencing. ~10% win; soundness gate PASS.

**NEXT (resume here):** LOCK-4 inc3d (BLOCKED, see above) ·
LOCK-1 full `@mod__fn` mangling · const generics · RC cycle collector · monotonic type-id vtables ·
explicit SIMD · ARM aarch64 fibers · GPU lowering — **ATTENDED ONLY** (XL RC-lifetime work; a mistake
introduces a UAF, and the leak itself is memory-SAFE, so it is not an overnight task) ·
LOCK-6 Phase 2 (`@cdecl`, XL ABI) · LOCK-5 (safepoint+kill, XL scheduler) · L8 deferred-constraint
fix · CYCLE 2 map/HOF float boxing (explicitly "needs a focused session").

---

## Previous focus — 2026-07-31 (rapid-dev session: language ceilings + gaps)
**Where we are:** Phase 0-A soundness ✅ DONE. Stdlib breadth ✅. Phase 3 **language ceilings** making rapid
progress — L6, L1a Phase-1, L2a Phase-1+2 all DONE. All 4 appendix gaps CLOSED (for-in-channel, labeled
break/continue [deferred gen3], numeric separators [already existed], unicode escapes).

**This session (rapid-dev branch, batch reconverge deferred):**
- `1a65d7c0` L6 `let mut` syntax + L1a `@entity`/`@service` annotations
- `55d3fb7e` L2a comptime-fn Phase 1 (compile-time evaluation)
- `fea32392` L1a `@middleware`/`@inject` annotations
- `216183e2` L1a `@deprecated` annotation with runtime warnings
- `de63bcae` L1a batch 2 (`@validate`/`@builder`/`@log`/`@retry`/`@timeout`/`@singleton`)
- `e099c1ac` L1a batch 3 (`@observable`/`@async`/`@cache`/`@event`) + `str_repeat` builtin
- `b7a5e1ca` L2a comptime Phase 2 + `\u{XXXX}` unicode escapes (GAP-4 closed)
- `9c81807c` for-in-channel iteration (GAP-2 closed: `for val in ch` drains until close)
- `9aee01e4` labeled break/continue parser+codegen (GAP-1 DEFERRED: gen3 truncation)
- `a6355d99` docs: tick plan files — L6/L1a/L2a DONE, all 4 appendix gaps CLOSED
- `c488cace` docs: comprehensive plan audit — tick 25+ items verified against live code
- `d50fcf1d` pack float support + model loaders (ONNX/GGUF/SafeTensors) + AWS SQS/SNS — 7 modules, all KAT-verified
- `b218a912` enhanced @test runner: per-test PASS/FAIL output, NOVA_TEST_FILTER env var, auto-call when no main(). Self-compile verified.
- `01aa11b5` safetensors_loader: 5 missing dtypes (U16/U32/U64/F8_E4M3/F8_E5M2)
- `7fcf7444` stdlib fleet: uritemplate RFC 6570 + cli + phonetics (tseries removed as duplicate `42e9c73f`)
- `42e9c73f` L8 call-overload: type inference + IR dispatch source-done (blocked by gen3 truncation)
- `4fca2ed3` plan file updates
- `43b49e88` docs: update EXECUTION_STATE — tick L1a/L2a/L6/L8 + add session commits
- `0ead6771` 6 stdlib fleet batches — 55 new modules + 6 KATs
- `ca390a5f` compiler from_json_safe + max/min float + 3 fleet batches (ops/ml/crypto)
- `2c3fd004` fix(compiler): call-arg ")" no longer breaks parsing
- `a44b8303` parser bracket-depth fix + 6 str builtins + std/core expansion + image/game/ui fleet (22 files)
- `92917ea4` 4 new string builtins — str_reverse, str_chars, str_count_char, str_replace_first
- `0ead6771` feat(std): 6 stdlib batches — sync(12)/os(12)/inetproto(12)/ordmap(9)/smtp(10)/subtitles-bugfix — 55 modules, 6 KATs, all Opus-verified
- `e6c37455` fleet 4: 6 stdlib modules (102 KAT) + runtime C bug fix
- `b20fbb62` fn_ptr("name") compiler intrinsic (LOCK-6 Phase 1) + fleet 5 (6 modules, 96 KAT) + 17 builtins (1099 total)

**Last done (overnight dogfood-driven 0-A soundness campaign — 5 fixes across 4 gated batches):**
`3f867230` interpolation float/bool/format-spec · `b5860bd6` Result/Option float payload + multi-arg generic
annotation comma-drop · `4009d0eb` inline `catch e =>` · batch 4 (gating) closure-float-capture (R2 #13) + `T?`
in struct-field/let (R2 #3). Two dogfooding fleets ran (round 1 = the float-boxing cluster; round 2 =
generics/traits/closures/text/recursion/ADTs — see `project_dogfood_round2_gaps` memory). Unifying root of the
float class = a raw float at an `any`-widen point that fails to box; the specific trap = `ir_collect_param_types`
gives any-storing runtime fns a concrete-`float` fpt entry → the boxing branch wrongly skips them.
**DEFERRED (delicate, fully diagnosed, NOT rushed — need focused sessions):** map/HOF lambda float corruption
(root: untyped HOF lambda param → field_get typ=any; `ir_list_elem_struct` is the missing piece) + sum + the
round-2 delicate cluster (enum/ADT unify, match-codegen soundness #7/#8, two runtime crashes #19/#20, trait-as-
param #11). **STRATEGIC (owner's call): LOCK-4 sized/unsigned + f32/f16** — still the #1 plan item, XL.

**DOGFOOD CAMPAIGN (active) — the same root recurs at several widen points; fixing in cycles:**
- ✅ CYCLE 1: interpolation `any_to_str`/`format_one` (DONE `3f867230`).
- ✅ CYCLE 3-F: `Result`/`Option` float payload — `ok()`/`err()`/`some()` stored the payload unboxed; the fpt-boxing
  branch skipped it under the "concrete-float ⇒ callee reads raw bits" mis-assumption (context-sensitive: a 2nd
  Result fn merged the fpt entry to `any` and "fixed" it). Fix (batch 2): exclude ok/err/some from that branch +
  the combined boxing branch boxes their raw-float payload. KAT `_kat_result_float`.
- ✅ CLUSTER B: `Result<int,string>`/`dict<K,V>` param/ret/alias annotations dropped the comma (tokenized `COMMA`
  but the 3 generic-capture loops checked `DELIM`; sites 2582/2638/2763). Fix (batch 2): 3× `DELIM`→`COMMA` (the
  downstream `ti_split_type_args` already split on the comma). KAT `_kat_generic_annot`.
- ⬜ CYCLE 2: map/HOF — ATTEMPTED + REVERTED (delicate; ROOT fully diagnosed, see memory
  `project_dogfood_float_widen_boxing`). box-at-trampoline (gated on `frt[target]=="float"`) FIXES the named-fn
  case D (`map(gp)`), but NOT the lambda case C (`map(fn(x) x.price)`): MEASURED `frt["__lambda_0"]=ABSENT` —
  the untyped lambda param makes `x.price` a typ="any" field_get at lowering (index resolves globally, type is
  lost), so the return analyzes "any". REAL FIX (scoped, invasive): type the HOF lambda param to the list element
  struct type. KAT `_kat_hof_float.nova` written+kept (unregistered). NOT rushed overnight — needs a focused session.
- ⬜ CYCLE 3-G: `sum([..for..])` over a comprehension returns a float / garbage-int (separate root, sum() typing).
- ✅ CLUSTER C **CLOSED** `793bf3c8` — the remaining "bare multi-line catch as a fn's final statement
  swallows the next fn" is fixed. Root (measured): the catch handler loop skips newlines while scanning
  for its next handler statement, so on exit the cursor sits DIRECTLY on the following token instead of
  on a NEWLINE like every other statement — and that adjacent `fn` was handed to NOVA's trailing-lambda
  parser (`process(xs) fn(x) ...`), which ate the next DECLARATION. fn-specific (a following `type`/`let`
  parsed fine). Fix: `_tf_is_trailing` — a trailing fn must be indented PAST the statement column.
  Trailing-fn verified unaffected (byte-identical IR). KAT `_kat_catch_bare_final`.
- (historical) CLUSTER C: catch parser. INLINE `EXPR catch e => handler` FIXED (batch 3) — the parser never consumed the
  `=>` ("unexpected FAT_ARROW"); now consumes the optional FAT_ARROW in the inline handler path. KAT `_kat_catch`
  (inline / multi-line / return+inline). REMAINS: bare multi-line catch as a function's implicit-return final
  statement swallows the next fn (subtle fn-body/indent-block interaction) — narrow, deferred (use let/return).

**Next — the honest decision (strategic vs tactical):**
- **STRATEGIC (the plan's real heart — LOCK-NOW, blocks frameworks):** **LOCK-4 sized/unsigned + f32/f16** (the
  "#1 risk", unblocks 6 frameworks — the widest ABI/type change, do before the frameworks need it) · LOCK-5
  safepoint preemption+kill · LOCK-7 constant-time crypto · LOCK-1 full `@mod__fn` mangling (detection done).
- **TACTICAL 0-C leftovers:** ALPN server (✅ **network is UP — the "sandbox down" premise is stale**) · FD_SETSIZE (✅ **Linux IS testable — WSL2 Ubuntu installed**) · ARM fibers (⚠️ **ENV-PARTIAL: compiles here, cannot run — no QEMU/ARM hw**) · TLS netpoller-for-concurrency. See the ENVIRONMENT CAPABILITY MATRIX at the top.
- **0-B RC completeness:** Wave-B #6/#7/#8 leaks — memory-SAFE, so lower urgency; UAF-adjacent = attended/supervised cycle.

**RECOMMENDATION:** the plan's foundation-first doctrine says do the **LOCK-NOW** decisions before more breadth —
**LOCK-4 sized numerics** is the highest-leverage next (most frameworks unblocked). Tactical 0-C items are useful
but not the strategic bottleneck.

*(historical) Stream 2 std/ breadth + Wave-B #6 were the prior focus.*

## Stream 1 — compiler/runtime (Opus) — status
| Item | Phase | Tier | Status | Commit |
|---|---|---|---|---|
| 0.8 struct-field-leak | 0-A | A | ✅ DONE | fb1167cf |
| 0.11 float-return-uninit | 0-A | A | ✅ DONE + RE-VERIFIED (stddev=1.4142; `bfc55fba`+`29e380c1`) | 29e380c1 |
| abs(float) mistypes return -> i64/pointer | 0-A | A | ✅ DONE (compiler types abs-of-any 'any' + runtime nova_rt_abs re-boxes) | 058cbea5 |
| is_dict/is_list/is_* return 0 on any-typed | 0-A | A | ✅ DONE (new nova_rt_type_pred; compiler emits runtime check for undecidable case) | 441819d6 |
| type_of() returned "int" for float/bool/null (can't discriminate scalars) | 0-A | C | ✅ DONE `38927788` (compile-time fold _eval_type_of for static types + runtime NOVA_MEM_BOX kind-check for any-boxed float/null; reconverged, both-mode 1531/0. RESIDUAL closed 2026-12-14 by C01 §8.58: a bool in a container is a bool box and type_of says "bool") | 38927788 |
| HOF float-ABI: typed-float arg to a fn-VALUE (dyn_call) transmitted RAW → misread as int (ap_f(dblf,3.5)=9.23e18) | 0-A | B | ✅ DONE `687f41d4` (box float args at dyn_call in ir_infer_block; reconverged gen5==gen6, both-mode 1530/0). This was the "int-from-list-elem→corrupt-float" (#1 braille) root; that + #9/#10 HOF reports resolved. Other ~8 fleet-reported "bugs" = FALSE ALARMS (repro-first triage, see [[project_codegen_bugs_from_stdlib_fleet]]) | 687f41d4 |
| **DOGFOOD C1: float/bool/format-spec string interpolation → raw int64 bits** | 0-A | A | ✅ DONE (reconverged gen5==gen6, both-mode, KAT `_kat_interp_float`) — `"{150.0}"`→4639481672377565184, `"{f:.2f}"`, `"{true}"`→1 all silently wrong. Interpolation is an `any`-widen point that didn't box the raw float/bool. Fix: specialize `any_to_str(float)`→`float_to_str` + `(bool)`→`bool_to_str` in `ir_infer_one` (zero-alloc, mirrors str()/print()); box the float for `format_one` in `ir_infer_block` + **exclude `format_one` from the fpt-boxing branch** (it had recorded `fpt["nova_rt_format_one"]["0"]="float"` and wrongly skipped boxing under the "concrete-float ⇒ reads-raw-bits" rule — the same trap that hits `ok`/`err`). | (dogfood c1) |
| **DOGFOOD C3-F: `ok`/`err`/`some` float payload stored unboxed → match reads raw int64 bits** | 0-A | A | ✅ DONE (batch 2; reconverge + both-mode + KAT `_kat_result_float`) — `ok(9.99)` payload read as 4621813488089437307; context-sensitive (a 2nd Result fn conflict-merged `fpt["nova_rt_ok"]` to `any` and hid it). Fix: exclude ok/err/some from the fpt-boxing branch + box their raw-float payload in the combined any-store branch (same trap as `format_one`). | (batch 2) |
| **DOGFOOD Cluster-B: multi-arg generic annotations drop the comma** | 0-A | C | ✅ DONE (batch 2; KAT `_kat_generic_annot`) — `Result<int,string>`→`Result<intstring>` ("expected intstring"), `dict<string,int>`→`dict<stringint>`. Comma tokenized `COMMA` but param(2582)/ret(2638)/alias(2763) generic-capture loops checked `DELIM` and dropped it; `Result<int>` (no comma) worked. Fix: 3× `DELIM`→`COMMA` (`ti_split_type_args` already split on the restored comma). | (batch 2) |
| **DOGFOOD Cluster-C: inline `EXPR catch e => handler` fails to parse** | 0-A | C | ✅ DONE (batch 3; KAT `_kat_catch`) — the Pratt-parser inline-handler path never consumed the `=>` → "unexpected FAT_ARROW '=>'". Fix: consume the optional FAT_ARROW before parsing the handler (additive; `catch e handler` without arrow still works). Reconverge-safe. REMAINS: bare multi-line catch as implicit-return (deferred, narrow). | (batch 3) |
| **DOGFOOD R2 #13: closure capturing a scalar FLOAT → raw int64 bits** | 0-A | A | ✅ DONE (batch 4; KAT `_kat_closure_float`) — `let rate=1.5; fn() rate` → 4609434218613702656. Captures are stored `any` + read back untyped inside the closure (same widen-point class). Fix: box a float capture at `make_closure` (~8688, guarded `ir_locals[cap]=="float"`; struct/int/string/list captures unchanged). Reconverge-safe. | (batch 4) |
| **DOGFOOD R2 #3: `T?` optional sugar rejected in struct-field / `let` annotation** | 0-A | C | ✅ DONE (batch 4; KAT `_kat_opt_sugar`) — only param/return positions handled `?`; `x: int?` / `let x: int? = some(5)` gave spurious 'missing closing )'. Fix: capture the `?` suffix in the field-type (2 branches) + let-type parsers (mirrors param ~2594; `ti_ann_to_type_g`→Option). The `T?` path works e2e (does NOT hit the separate explicit-`Option<int>` unify bug, R2 #4). | (batch 4) |
| module-level NON-scalar/non-literal/MUTABLE globals still per-fn copies | 0-A | B(XL) | ✅ DONE `ccb70ba6` (GAP 5) — self-contained top-level `let cache={}`/`[]`/`channel()` baked into the const-store (const_set prologue, const_get at every use — named fns/lambdas/nova_main); capture-exclusion fixed the green_scale_test N>1 race. Reconverged, both-mode 0-FAIL, N>1 clean. | ccb70ba6 |
| ~~floor()/ceil() boxed-float corrupts layout~~ | 0-A | — | ❌ NOT A BUG — nova_rt_floor returns clean `(int64_t)floor(x)`, typed int. Agent misdiagnosed; float_to_int helped an unrelated float-slot issue. | |
| multi-line list/dict literal in module body silently aborts module parse | 0-A | B | ✅ FIXED `a44b8303` (sync_to_stmt bracket-depth tracking prevents error recovery from skipping closing brackets) | a44b8303 |
| trait-conformance sig type-check (LOCK-3) | 0-A | A | ✅ DONE (gen4-verified; reconverge at arc) | (batch 1) |
| user-enum payload typing | 0-A | A | ✅ DONE (gen4-verified; reconverge at arc) | (batch 1) |
| **enum float-payload unbox** (codegen) | 0-A | A | ✅ FIXED + CERTIFIED (gen5==gen6, 1155/0 both modes) | (task 5) |
| `==` NFC/NFD helper | 0-A | C | ❌ DROPPED — not a gap (byte-equality is correct; matches Python/Rust/Go — NFC-by-default would be *wrong*) | |
| `1<<64` shift guard | 0-A | C | ✅ DONE (gen4-verified; reconverge at batch arc) | (batch 1) |
| lexer: numeric separators | 0-A | C | ✅ ALREADY DONE (decimal/hex/binary all strip `_`; audit stale) | |
| lexer: `\u{}` escapes / labeled break | 0-A | C | ⏸ DEFERRED (low-value: `from_codepoint` covers `\u`; labeled-break is involved, not a quick win) | |
| RC: push/closure/reassign leaks (MOVE-on-insert) | 0-B | A | ✅ **CLOSED 2026-08-01** — all 3 columns 2001->2 (`c6ca9ad7`+`23af36ca`+`f74454c1`+`c9659065`, certified `046943b4`); ASAN-clean; the gated test itself prints CONCAT/DICTSET INSERT LEAK CLOSED. (was: leak CONFIRMED 2001; gated `_move6_insert_leak_test` 83650843; design=MOVE owned-temps only, borrow-builtins stay rc-inc=the 0.10 UAF) | |
| RC cycle collector | 0-B | A(XL) | ⬜ **MEASURED + DESIGN CORRECTED 2026-08-01.** Cycles DO leak and it is reproducible: two mutually-referencing structs over 1000 iterations leak 2000 objects (`_kat_rc_cycle_leak`, delta = 2000). **The plan's premise is only half-right:** it says the collector can reuse "the existing per-type child enumeration" — that part IS there (`nova_struct_bitmap_for_hash` gives a managed-slot bitmap and `rc_free` already walks only pointer slots). But trial deletion ALSO needs to enumerate EVERY LIVE OBJECT to form the candidate set, and **no such registry exists** — the runtime has only counters (`nova_mem_live`) and range bounds (`heap_base`/`heap_top`, `g_box_lo`/`g_box_hi`); `nova_mem_find_tag` is a pointer VALIDATOR (range/align/magic/structural), not an iterable index. Adding object tracking touches the hottest path in the runtime (every alloc AND free), which directly conflicts with the speed promise. **Refined design:** make tracking OPT-IN (`NOVA_GC=1`) so the default path costs at most one predictable branch, and track only CYCLE-CAPABLE objects (structs with managed slots, lists, dicts — never strings/bytes/boxes, which cannot form cycles), which also shrinks the candidate set. Then: gc_refs = rc, subtract internal refs via the child enumeration, mark from the externally-reachable roots, free the unmarked set. **Do the DETECTION half first** (report the unreachable set, free nothing) — it is the bulk of the algorithm with ZERO risk of freeing a live object, which is the failure mode that matters here. Plan rates this XL + SUPERVISED; the free half should stay supervised. | |
| ARM aarch64 fibers | 0-C | B | ✅ **DONE `50cbf9f1` — concurrency now WORKS on ARM.** aarch64 `nova_asm_switch` added (AAPCS64: x19-x28, x29/x30, d8-d15 in a 16-byte-aligned 160-byte frame; FILE-SCOPE asm because GCC lacks `naked` on aarch64). Only the switch + initial frame are arch-specific — stack/guard-page, trampoline and resume/yield were already shared, so the guard just widened to `#elif defined(__x86_64__) || defined(__aarch64__)`. VERIFIED on real (emulated) aarch64 via `docker run --platform linux/arm64`: create → run-to-yield → suspended-not-done → RESUMED past the yield → callee-saved state intact (10 ints + 3 doubles held across the switch) → completed. x86_64 control identical. Windows CI ALL GREEN 2841/0 both modes, reconverged. *(was: NO LONGER BLOCKED — DEVELOP AND VERIFY HERE (2026-08-02).** `docker run --platform linux/arm64 gcc:13` runs aarch64 under QEMU, and the runtime already BUILDS AND RUNS there (object-space suite 8/8 on aarch64). The gap is now MEASURED on real ARM, not inferred: the arch chain is `#ifdef _WIN32 / #elif defined(__x86_64__) / #else`, and the `#else` STUBS fibers — `fiber_create` prints "fibers not supported on this platform" and returns 0, `fiber_resume` returns 1 ("already done"), so a spawned body never executes and generators yield nothing. *(Note: the master plan's wording "no aarch64 branch and no `#else`" is STALE — the `#else` exists; it just stubs.)* REMAINING WORK: write the aarch64 `nova_asm_switch` (save/restore x19-x28, d8-d15, fp/lr, swap sp) and verify it in the arm64 container. | |
| N>1 per-carrier I/O | 0-C | B | 🔄 **MEASURED 2026-08-02 — the "goal met" claim is CORRECT; the perf gate PASSES.** Correctness: an 8-worker spawn+channel workload gives an IDENTICAL total at N=1/2/4/8 and under FULLRC (deterministic, no races). Scaling (`_bench_mn_scaling`, best-of-5 — this is a 15W mobile i7-1165G7 with **4 PHYSICAL cores** / 8 logical, so single runs swing widely with turbo/thermal): N=1 52.12 ms → N=2 29.05 (1.79x) → **N=4 16.25 (3.21x)** → N=8 16.19 (3.22x). **3.21x on 4 physical cores is ~80% efficiency and clears the plan's >1.8x @ 4-worker gate comfortably.** N=8 adding nothing over N=4 is expected — hyperthreading does not help a purely CPU-bound loop. *(Correction: an earlier entry today reported ~37% efficiency and a gate miss. That was WRONG — it divided by LOGICAL cores and used single noisy runs on a throttling mobile part. Recorded here because the mistake is instructive: always check physical vs logical before judging parallel efficiency.)* **Stage B turned out to be DONE** — and the code comment that said otherwise was STALE and misled this very analysis. `nova_sched_enqueue_task()` routes a homed task to its carrier's deque and "REPLACES the bare nova_rq_push in every WAKE / yield_runnable site"; spawn does the same (S-c) for an already-pinned task. So the local deque IS the normal wake path and the global injector is reached only by a fresh, unclaimed spawn — exactly its purpose. Stale comment corrected in `nova_rq_pop`. **What genuinely REMAINS is WORK-STEALING** (Stage 2b, designed at the bottom of nova_runtime.c): an idle carrier cannot take from a busy carrier's deque, so an unlucky pinning distribution leaves a carrier idle while another has a backlog. **WORK-STEALING: FOUND ALREADY BUILT, AND FOUND BROKEN AT THE ENTRY POINT.** A complete Chase-Lev-style stealing pool already exists in `nova_runtime.c` (`NovaWSDeque`, `ws_deque_push/pop/steal`, `ws_worker_loop` with random-victim stealing) and was already exposed as `ws_spawn`/`ws_task_count`/`ws_shutdown`. But `ws_spawn` indexes with `g_ws_total_tasks % g_ws_worker_count`, so calling it WITHOUT a prior `ws_init` was **an integer DIVISION BY ZERO**. Verified: a one-line probe calling `ws_spawn` died before its next `print`. Nothing in the type system or docs forced the init call first, so the documented-looking usage crashed. FIXED: `nova_ws_ensure_started()` lazily starts a pool sized to `nova_rt_cpu_count()` on first spawn (idempotent; an explicit `ws_init(n)` before any spawn still wins); `ws_steal_count` added and wired in all 4 places (`924c705b`). *(Correction: I first recorded this as "`ws_init` had a name mapping but no type scheme, so the pool was unstartable". That was an unverified inference — `ws_init` DID already have a type scheme. The crash was real and the fix is right; the stated cause was not. Grep before asserting an absence.)* **THEN A SECOND, DEEPER BUG — and a correction to my own first verdict.** I initially recorded both KATs as PASS on SINGLE runs. Repeating them exposed the truth: the ws KAT passed only **3 of 8 runs**, silently exiting 0 with NO output the rest of the time. (Same mistake class as the N>1 efficiency error above: a single run is not evidence for anything concurrent. Re-run before believing a green.) Root cause: ws tasks live in the per-worker deques, which `nova_rq_pop()` cannot see, and outstanding ws work was not one of the carrier loop's 'work still pending' categories. So with the root task parked on `recv` and the run queue empty, the scheduler concluded USER DEADLOCK and bailed out — dropping every message the ws tasks were about to send. FIXED by adding `nova_ws_outstanding()` to the pending-work test on BOTH carrier paths (single-carrier bail-out and the N>1 `live<=0` exit), gated exactly like the existing sleep/offload/io waiters so Go-style root-exit semantics are untouched and non-ws programs see a constant 0. NOW PROVEN OVER REPEATED RUNS: `_kat_workstealing` **12/12** (was 3/8) and `_kat_ws_steal` **8/8** with 28-50 steals per run — the deque genuinely load-balances rather than round-robins. Remaining and deliberately NOT done: merging this pool into the main M:N carrier scheduler is scheduler-deep RED surgery with **nil measured benefit** — the gate already passes at 3.21x. | |
| **Windows TLS server** (of "ALPN + Windows TLS server") | 0-C | B | ✅ DONE `3c1f746d` — SChannel server: PFX cert load (dyn crypt32) + INBOUND cred + AcceptSecurityContext handshake + encrypted I/O; `tls_connect_insecure` (curl -k). Verified encrypted round-trip (gate [CI 2e3]). FOLLOW-ON: netpoller integration for concurrent HTTPS (blocking I/O today = sequential). | 3c1f746d |
| **ALPN server** (of "ALPN + Windows TLS server") | 0-C | B | ✅ **CLOSED 2026-08-01** `58a7a6a3` — `tls_listen_alpn` on BOTH SChannel and OpenSSL, fail-open by design. (was: pass SEC_APPLICATION_PROTOCOLS into AcceptSecurityContext + query negotiated proto (client ALPN already done `69c74b27`). Low-leverage until an h2 server consumes it. | |
| **S1 signal handling** (SIGINT/SIGTERM/SIGHUP) | 0-C | B | ✅ DONE `2ce90c6d` — shutdown already existed; added SIGHUP reload channel (`reload_requested`). | 2ce90c6d |
| **S5 file perms/symlinks** (chmod/umask/symlink/readlink) | 0-C | B | ✅ DONE `2ce90c6d` — runtime builtins, POSIX-primary. KAT `_kat_perms`. | 2ce90c6d |
| **S2 HTTP-client redirects+cookies** | 0-C(forge) | B | ✅ DONE `e11935a3`+ — http_get_follow (301/302/303/307/308 + relative-Location) + cookie jar (http_get_session). | e11935a3 |
| **T-Pkg lockfile** (reproducible installs) | toolchain | B | ✅ DONE `dcd8fae8` — nova install honors+writes nova.lock. | dcd8fae8 |
| **T-REPL** (broken by compiler relocation) | toolchain | B | ✅ FIXED+GATED `2543df3c` — stale runtime path repaired; `_test_repl.ps1` in CI. | 2543df3c |
| FD_SETSIZE Linux guard | 0-C | B | ✅ **CLOSED 2026-08-01** `3f851358` — POSIX `select()` was a STACK BUFFER OVERFLOW above 1024 FDs (fd_set is a fixed 1024-bit bitmap indexed by descriptor number). Now never FD_SETs an out-of-range fd and wakes those waiters to retry. (Linux-only; not runnable on this Windows box) | |
| safepoint preemption + kill (LOCK-5) | 0-C | A(XL) | ✅ **CLOSED 2026-08-01** `0496cd60` — safepoint `kill()` + `kill_pending()`; the target unwinds via its OWN fault_buf (the panic path), cooperative like BEAM's reduction boundary. OPEN: force-unlinking a channel-parked task; signal-based preemption stays post-v1 | |
| **use-after-free on a dict-stored string (`str()` of a borrowed string)** | 0 | A | ✅ **ROOT-CAUSED AND FIXED 2026-08-02.** Symptom: `real_http_api` rendered a stored name correctly in the CREATE and LIST responses, then returned it as a large integer that changed every run — a heap POINTER rendered as an int. Five plausible mechanisms were tested and refuted (dict-literal retain, push into a parameter list, `for`-in releasing borrowed elements, spawned-task ownership, passing a dict to a helper fn) — all sound. **ASAN then named it exactly:** allocated by `nova_rt_slice`, freed by `nova_rt_rc_drop_temp` inside `_item_json`, read immediately after by `nova_rt_any_to_str`. **Cause: `nova_rt_any_to_str` was on the Wave-B #6 `_wb6_is_fresh_alloc` whitelist, but it is NOT always a fresh allocation** — for a value that is already a string it returns its ARGUMENT unchanged (`case NOVA_MEM_RAW: return val;`). So `str(item["name"])` handed back the dict's OWN string and the temp-drop freed a live, still-owned value. Removed it from the whitelist. The rest of the list was re-audited and IS sound: `int_to_str` can return a CACHED string, but the cache is a static array that `nova_mem_find_tag` explicitly rejects, so the drop is a no-op; `bool_to_str`/`float_to_str` allocate on every path. **Rule recorded in the code: "returns a string" is NOT sufficient to join that whitelist — the callee must allocate on EVERY path, with no pass-through and no shared/interned singleton.** KAT `_kat_wb6_borrowed_str`; `real_http_api` now passes and is **ASAN-clean**. This was the LAST regression-suite failure. | |
| **`find_tag` OOB on foreign/FFI pointers — CLOSED by an exact-ownership object space** | 0 | A | ✅ **PERMANENT FIX 2026-08-02.** The old test range-checked a min/max ENVELOPE of NOVA's allocations and then READ the RC header at ptr-8; that envelope is not exclusive, so a foreign malloc (sqlite, OpenSSL, any FFI lib on the process allocator) landed inside it and the header read went out of bounds. **FIX: every RC-headered object is now carved from a single 16 GiB VirtualAlloc/mmap RESERVATION** (address space only — committed per 1 MiB arena on demand), which makes the object space ONE interval, so ownership is a subtract-and-compare that REPLACES the unsound envelope at no added cost. Second half of the invariant: `find_tag` rejects any address whose arena offset is below the prefix, so the ptr-8 read is provably in-bounds. All FOUR RC-header creation sites were converted in lockstep (heap_alloc, aligned structs, fat strings, arena chunks) plus every matching free — partial conversion would have been WORSE than the bug, since find_tag would reject valid objects. Blocks carry a 16-byte prefix (magic/class/span) so free sites that never knew their size (`free(ptr-8)` on a C string) convert mechanically. Raw DATA buffers stay on malloc on purpose — they have no RC header, so leaving them outside makes find_tag reject them outright, strictly more precise than before. Incidentally fixes a latent Windows UB: aligned structs were `_aligned_malloc`'d but freed with plain `free()` (there is no `_aligned_free` in the file). **PERF, measured interleaved min-of-5 because this box drifts thermally:** a hash table cost 11%, an 8-entry per-thread cache 11%, a 4-entry global hot array 4%, a 2-entry range cache 5% — the single reservation lands at **2%**, and one round ran FASTER than the pre-change baseline. **ASAN poisoning added** so carving from our own arenas does not cost per-object use-after-free detection (verified active under ASAN, compiled out otherwise). Reconverged gen5==gen6; CI ALL GREEN 2841/0 in BOTH modes; ASAN sweep clean incl. the 3 DB tests that exposed it. | |
| constant-time `@ct` + `Secret<T>` (LOCK-7) | 0-C | A | ✅ `secure_zero` + `ct_eq` DONE `bab9fa57`. **AUDITED + HARDENED 2026-08-02 — both primitives were UNSOUND and one CRASHED.** Both used `strlen()`, which stops at the first 0x00 — and key material and MAC tags are binary. Proven by a CONTROL run of `_kat_lock7_ct` against the pre-fix runtime: (a) two IDENTICAL binary secrets compared **UNEQUAL** (for a `bytes` handle the old code strlen'd the NovaBytes *struct*, i.e. a heap pointer, so the result varied with the allocation address — non-deterministic auth), and (b) `secure_zero` on a string literal **SEGFAULTED**, because it wrote through an unvalidated handle straight into read-only `.rdata` — a write-what-where primitive reachable from any `any`-typed value. FIXED via `nova_secret_span()`: resolves the real span by TAG (BYTES→data/size, FAT_STR→NOVA_FAT_LEN, heap RAW→strlen), refuses non-heap handles when the caller intends to WRITE, and still allows literals for read-only compare. `ct_eq` now sweeps max(la,lb) substituting 0 past each end — the old loop ran min(la,lb) and skipped every byte past the shorter operand; bounds depend only on lengths, never on secret content (the same length-leak trade Go's `subtle.ConstantTimeCompare` and Python's `hmac.compare_digest` accept). `secure_zero` now returns 1=wiped / 0=refused instead of a constant 0 (no NOVA caller read it). KAT `_kat_lock7_ct` 6/6 (`924c705b`), each case failing-or-crashing pre-fix where claimed. Live forge call sites were NOT exploitable — they compare hex digests — but the primitive is public API. **LOCK-7 IS NOW COMPLETE — `@redact` LANDED 2026-08-02.** `@redact` on a struct field masks that field's VALUE in `str()`/`print()` and `to_json()` while KEEPING the key, so a password or token cannot ride along in a debug log or a serialized payload and the payload shape stays valid for consumers. `field_get()` is deliberately NOT redacted — that is a named, deliberate read, not accidental bulk disclosure, and masking it would break legitimate reflection while adding no protection against the actual threat (a careless log line). Implementation spans BOTH render paths, which is the part that is easy to get half-right: a `redact_mask` on `NovaStructMeta` for the RUNTIME reflection fallback (used when the static type is lost to `any`), AND the COMPILE-TIME generated `<T>__show`/`<T>__to_json`, which is what a statically-typed struct actually calls — patching only the runtime side left every secret still visible. Parser records field indices as a FLAG (never a marker Param: the type checker reads `Stmt.params` for constructor arity, so a marker would add a phantom argument). KAT `_kat_redact` 5/5. `Secret<T>` remains Phase 3. | bab9fa57 |
| sized/unsigned numerics + f32/f16 (LOCK-4) | ceil | A(XL) | 🔄 inc3c-part2 ✅ DONE `4f524b26` (slot width flow + annotation bridge — sized numerics are USABLE); **inc3d BLOCKED with evidence: 575 raw `->data[` reads vs 34 elem_kind guards, so a packed layout = silent wrong-width corruption**. Prior: inc1+inc2+inc3a+inc3b+inc3c-part1a DONE (`bc5acb27`..`fe6177a6`); inc3c-part2 (slot-flow for runtime-valued sized vars) ATTEMPTED but gen3 hangs — DEFERRED for deep investigation | |
| module namespacing `@mod__fn` (LOCK-1) | ceil | A | 🔄 Phase-1 collision DETECTION done `724dad65` (two modules same-name → clear error); full mangling deferred (map in L11_NAMESPACING_MAP.md). | 724dad65 |
| annotations→codegen (LOCK-2) | ceil | A(XL) | ✅ Phase-1 DONE: 15 annotation types (`1a65d7c0`..`e099c1ac`). Phase-2 user-extensible = OPEN (L1b, XL) | 1a65d7c0 |
| macros/comptime | ceil | A(XL) | ✅ Phase-1+2 DONE `55d3fb7e`+`b7a5e1ca` (comptime eval + unicode escapes). Phase-3 quasi-quote = OPEN (L2b, XL) | b7a5e1ca |
| const generics · variance · assoc types | ceil | A | ✅ **CLOSED** — const generics `2ada8425` (LOCK-10/L5): a shape mismatch is now a COMPILE error naming both extents. ✅ **variance + assoc types DONE `91ef48b5`** — both were specified as INFERRED, not new syntax, and the inference already delivers them; now PINNED. Assoc types: a trait method's element type infers from the IMPLEMENTATION with no `type Item =` (IntBox.first()->int, StrBox.first()->string, each used at its own type). Variance: list<int> passes where list<any> is expected (co) and a fn taking `any` passes where one taking int is expected (contra) — invisible, as designed. Also fixed a real bug: `f: fn` PARSED but fell through to nt_struct("fn") — a struct named "fn" that can never be called — so every use failed with the self-contradictory "expected fn, found (int) -> ?T". **This row is now fully CLOSED.** | |
| custom index/iter/call operators (L8) | ceil | A | ✅ index+iter DONE `49f28f4f`; call-overload source-done `42e9c73f` (type inference + IR dispatch in nova_compiler.nova; blocked by gen3 truncation until reconverge) | 49f28f4f 42e9c73f |
| enforced immutability `let mut` | ceil | A | ✅ DONE `1a65d7c0` (parser accepts `let mut`; existing `let` = immutable) | 1a65d7c0 |
| `@cdecl` FFI callbacks (LOCK-6) + struct-by-value | ceil | A | ✅ **Phase 2 DONE `808342ca`** — NOVA fns callable FROM C, PROVEN from a real C host (qsort comparator + no-prior-init entry); `nova_rt_ensure_init` added because `nova_rt_init` is NOT idempotent. REMAINS: struct-by-value (LOCK-11) + an exact-prototype signature on the annotation. Phase 1 was `b20fbb62` (`fn_ptr("name")` intrinsic → ptrtoint ptr @name to i64). Phase 2 (@cdecl annotation + C calling convention + trampoline) = OPEN | b20fbb62 |
| monotonic type-id vtables | ceil | A | ✅ **CLOSED `789a4246`** — shipped as a MEASURED hybrid: dispatch was O(N) (23ns@2 impls -> 146ns@24); a blanket binary search would have REGRESSED the common 2-4 impl case 16-24%, so the crossover sits at >=8. Faster at every width, -37% at N=24. Plus `b6debe3e` (IsBadReadPtr off the find_tag hot path, ~10%) | |
| explicit SIMD path | ceil | A | ✅ **CLOSED `6bd9416d`** — 7 kernels over raw float lists; clang confirms 4-wide AVX ("vectorization width: 4"). Refusal-guarded: a boxed list holds POINTERS, so non-raw operands are rejected, never misread as doubles | |
| runtime builtins: math (D11) | rt | C | ✅ DONE (isnan/isinf/clamp/copysign/fma/nextafter/lgamma/erf; reconverge pending) | (batch 2) |
| runtime builtins: PRNG (D8) | rt | C | ✅ DONE (xoshiro256** seedable: rng_new/next/int/float; reconverge pending) | (batch 2) |
| runtime builtins: signals/sockets/glob/sync/pack | rt | B/C | ✅ MOSTLY DONE (signals=builtins; sync=std/sync/; pack=std/encoding/pack; glob=std/os/glob; sockets=TCP builtins) | |
| regex capture-group engine (D3) | rt | B | ✅ DONE (regex_captures + regex_named_captures + regex_find_all + regex_replace_all — all wired) | (pre-existing) |
| GPU lowering (SPIR-V/PTX) · MCU triples | backend | A(XL) | 🚫/⚠️ **SPLIT (probed 2026-08-02)** — **GPU = ENV-BLOCKED**: this clang has NEITHER `spirv64` nor `nvptx64` registered, and the only GPU is an integrated Intel Iris Xe, so PTX is permanently N/A on this machine and SPIR-V would need an absent oneAPI/Level Zero toolchain. Not an effort question — the target does not exist here. **MCU = ENV-PARTIAL**: `thumbv7em-none-eabi` (and `riscv32-unknown-elf`) codegen WORKS, so freestanding MCU triples are compile-verifiable here today; only on-device execution needs hardware. | |

## Stream 2 — std/ stdlib (Sonnet fleet) — status
| Module | Category | Needs (Stream 1) | Status | Commit |
|---|---|---|---|---|
| forge_xmlparse (D5 XML parser) | data | — | ✅ DONE (ACCEPT) | a051c26a |
| forge_signum (D4 signed bignum) | numeric | — | ✅ DONE (fixed INT_MIN) | d708af6f |
| forge_blake2b (RFC 7693 hash) | crypto | — | ✅ DONE (fixed validation) | d708af6f |
| forge_hamt (D7 persistent map) | collections | — | ✅ DONE (fixed real-trie) | d708af6f |
| **JDK-SCALE BREADTH — 199 modules (cyc1-5; cyc5 arc ALL GREEN both modes, 1344 tests)** | (all) | — | ✅ DONE (each KAT-gated + independently re-verified; ONE full-CI both-mode arc per cycle) | cyc1 b80b7e24·3dc1086d·b4641598·2f5fba65 · cyc2 85fa62b2·d29951ec·fd4d82bc·d0699a19 · cyc3 01d9214e·ac7f0287·febd7584·753a5256 · cyc4 bce96075·5c57e071·2537a25c·30b1f453 · **cyc5 [30] 7119ba60·d4fb830a·f64fa588·2ab40967 (arc green)** |
|   ↳ cyc5 adds (io/* gap + algos) | platform·httpheaders·httprequest·crc16·summary·idgen·wraphard·xmlbuild·primes·mimetype·multiset·trie·graph·soundex·cookie·polynomial·bytebuffer·linereader·textwriter·jsonpath·ngram·tokenize·fixedpoint·varint·checkdigit·radix·consistent·shuffle·csvdict·sample | (all) | — | ✅ | |
|   ↳ **PHASE-2 real-task LIBRARIES (2026-07-13, owner: task=library not module)** — compress(cdac0a6b)·finance(f8a20eb3)·color(bf7b7c05)·automata(9e0cfc5d)=**48 modules CERTIFIED both-mode 1579/0 incl FULLRC**; validation building. Prior: compiler bugs #8 (687f41d4 HOF float-ABI) + #2 (38927788 type_of) FIXED+reconverged. Wave B #6 deep-diagnosed+deferred ([[project_waveb6_rc_leak_real_diagnosis]]). | (all) | — | ✅ | |
|   ↳ cyc6 (100-task) DONE — **104 modules** (b21-b29), ~303 std/ total | b21 33ba6e97 hash+numth · b22 f6ac45c5 numth2 · b23 b33ab525 collections(12 data-structs) · b24 9840524d encoding+data · b25 d10eea58 text-NLP+data · b26 757e1b29 time+numeric+math · b27 ddc4575e os+config+io+random · b28 76cddc5e util+math+spatial+crc32 · b29 0951a00c util+math+data+text | (all) | — | ✅ **CERTIFIED: both-mode arc ALL GREEN (1430 PASS, 0 FAIL, 20 SKIP in NORMAL and FULLRC leak-check)**. First arc's lone FAIL was a transient https_client net timeout; re-run clean. 104 new modules leak-clean. | |
|   ↳ cyc4 adds | logging·httpdate·wcwidth·btreemap·useragent·roundmode·proplist·typename·stats_ext·env·flatten·frozendict·iprange·hexdump·shellquote·combinations·query·worddiff·whitespace·normaldist·schema·ipclass·morse·acronym·percent·pigify·reverse_words·pipe·gcd_list·netmask | (all) | — | ✅ | |
|   ↳ cyc3 adds | http_status·similarity·sequences·base64·indexmap·box·enumflags·graycode·color·ipv6·geo·ratelimiter·banner·cron·damerau·jsonmerge·url·orderedset·rot13·metaphone·latin1·deepcopy·highlight·titlecase·mime·humanize_number·uuencode·introot·frozenlist·portname | (all) | — | ✅ | |
|   ↳ collections | unionfind·ordereddict·bloomfilter·sortedlist·bimap·trie·graph·multimap·fenwick·rangeset·defaultdict·segmenttree | — | ✅ | |
|   ↳ text | distance·format·tablefmt·shlex·roman·ordinal·pluralize·soundex·ansi·diff·wordcount·lorem·truncate·naturalsort | — | ✅ | |
|   ↳ math | numtheory·geometry2d·combinatorics·bits·quaternion·easing·polynomial·regression·angle·primesieve | — | ✅ | |
|   ↳ encoding/data | inifmt·properties·jsonpointer·ascii85·quotedprintable·ndjson·tsv | — | ✅ | |
|   ↳ util/net/time/other | itertools·func·hash/noncrypto·cli/args·random/dist·querystring·mac·cookie·stopwatch·humanize·calendar·retry·nanoid·humansize·ulid·validate·dotenv | — | ✅ | |
| forge_decimal (D2 BigDecimal) | numeric | signum | ✅ DONE `4ae0d3cf` + std/numeric/decimal | |
| forge_argon2id (KDF) | crypto | blake2b | ✅ DONE (std/crypto/argon2id) | |
| forge_unicode (D6 casefold/graphemes) | text | — | ✅ DONE `ee5dafbf` (std/text/casefold + grapheme) | |
| S2 HTTP-client redirects/cookies | net | — | ✅ DONE `e11935a3` (redirects + cookie jar + relative-resolve `94d566e4`) | |

*(Wave-1 = 4/4 landed, each KAT-gated + adversarially verified; the verify pass forced fixes to hamt/signum/blake2b before accept.)*

## Batch log (what we did per task; full-arc runs after ~10 tasks)
### Batch 1 (Phase-0 foundation) — ✅ FULL-ARC CERTIFIED (2026-07-11)
**Arc result:** `nova_ci.ps1` ALL GREEN — reconverge **gen5 == gen6 byte-identical** (gen5 installed as
gen3_test.exe/nova.exe), all feature gates PASS, negative gate PASS (incl. the 3 new Wave-A negatives),
**regression 1154 PASS / 0 FAIL / 2 SKIP in BOTH NORMAL and FULLRC modes**. The 4 new positive guards
(_shift64_guard / _trait_sig_ok / _enum_payload_ok / _floatret_uninit) run green in both modes. The 3
compiler changes (1<<64, trait-conformance, enum-payload) preserve the self-hosting fixpoint. Wave A
soundness = DONE. Next: task 5 (float-payload codegen, empirical) then the breadth phase.
1. **0.11 float-return-uninit → GUARDED.** Investigated: does NOT reproduce on the current post-0.8 compiler
   (correct at -O0 and -O2). Root: the garbage-uninit path is closed — every local slot (incl. all float
   locals) gets `store i64 0` zero-init at fn entry, and complex float returns (`sqrt(variance(xs))`) lower
   to pure SSA (no uninit temp). Action: tightened `_floatret_uninit_test.nova` from CI-safe (always exit 0)
   to a HARD ASSERT on stddev≈√2 + pearson≈0.7746, so any future layout shift that re-triggers it fails LOUD
   with a live repro. Test-only change (no compiler edit → no reconverge). *Next arc validates.*
2. **`1<<64` shift-UB guard -> DONE.** LLVM `shl`/`ashr` by >= bit-width is POISON (the `1<<64 -> garbage`
   bug). Fixed the ire emitter (nova_compiler.nova ~16462): mask the amount `& 63` for a valid shift +
   `select` the defined big-shift result (NOVA wraps: `shl`>=64 = 0; `ashr`>=64 = sign-ext). LLVM -O2
   constant-folds the guard away for constant amounts (zero cost); variable amounts keep it. gen4 built
   (compiler self-compiles with the new codegen) + `_shift64_guard_test` PASS (13/13). Compiler-only. Reconverge at arc.
3. **lexer scan (no code change):** numeric separators ALREADY done; `==`NFC/NFD is NOT a gap (byte-eq
   matches Python/Rust/Go); `\u{}` + labeled-break deferred (low-value; `from_codepoint` covers `\u`).
4. **trait-conformance signature TYPE check (LOCK-3) -> DONE.** Prior state checked name + arity only; a
   same-name/same-arity impl with WRONG param/return types was silently accepted -> unsound under DYNAMIC
   dispatch (runtime returns/consumes the impl's value AS the trait's declared type = type confusion).
   Fix: record self-excluded param type annotations + return type for trait methods AND impls (4 new TiState
   dicts), then compare in ti_check_trait_conformance. Conservative `_sig_type_compatible`: fires ONLY on
   provably-distinct primitives (int/float/bool/string/bytes); unannotated/`any`/user-type/generic slots
   pass (no false positives — inference + call-site unification guard those). New E1006 message. gen4-verified:
   OK impl compiles+runs; bad-return + bad-param REJECTED with precise messages; dyn_trait/bounds compile
   (no false positive); conformance_test still errors correctly. (phase75_default is a PRE-EXISTING failure,
   identical under old gen3 — unrelated from_json_safe orphan.) Compiler-only. *Reconverge at arc; wire the 2
   negatives into the neg-test gate at arc.*
5. **user-enum payload TYPING -> DONE.** Matching a USER enum variant `Circle(r)` bound payload vars to a
   fresh type var (untyped) — unlike the built-in Ok/Err/Some/None path — so payload misuse went uncaught
   (a float payload used as a string unified to `string` -> the runtime treated float bits as a string
   pointer = type confusion). Fix: record ordered payload field type annotations per variant (new TiState
   `ti_variant_ptypes`, populated in the enum pre-pass), and at match bind each positional binder to the
   DECLARED type. Conservative — concrete types only (empty/generic/`var` -> fresh, no regression).
   gen4-verified: bad test (float payload -> needs_string) COMPILED on old gen3 (unsound) but is REJECTED on
   gen4 (hole closed); int-payload OK test runs (move sum=7, wait=10); existing enum tests byte-identical
   gen3/gen4 (no regression). Compiler-only. *Reconverge at arc.*
   **DISCOVERED (task 5, separate pre-existing CODEGEN bug):** a FLOAT enum payload extracts as its raw
   IEEE-754 i64 bit-pattern (garbage, e.g. `str(r)`=4617315517961601024 for 5.0) instead of unboxing to a
   float — happens for the single-field float variant (`Circle`) routed through an `any`-typed fn param; the
   2-field `Rect` and direct single-variant `F(x:float)` unbox fine. Identical on gen3 -> NOT my change;
   boxed-float-through-any-variant unbox class. High-value (enums with float data are common). Next task.

   **FULL DIAGNOSIS (for the fix, do empirically after the arc):** The match-arm payload binder codegen at
   nova_compiler.nova ~8531-8544 (`m_pt == "pat_ctor"` loop) emits `field_get m_fd ir_type_any() [subject]
   m_fpv m_fi` and then sets the binder's codegen type via `ir_match_ok_payload_stype` — which returns a
   type ONLY for built-in Ok/Some (7479). For a USER variant it returns "" -> `b.ir_locals[m_fpv] = 1`
   (the any/default code). So the binder's static type is lost. Consumer = `ir_expr_struct_type` (8738-41):
   for an ident it returns `b.ir_locals[ev]` when that is a struct name OR a builtin-type name
   (`_is_builtin_type_name` @8702 = int/float/string/list/dict/bool). So the ENCODING to set is the
   declared type STRING ("float"), not `1`. The variant's ordered field types are already available as
   `b.ir_sdefs[m_pv]` = list of `Param(name, type, _)` (populated @18082). FIX TEMPLATE (mirror the struct
   field-access path @8316-8333): for each payload position m_fi, read `b.ir_sdefs[m_pv][m_fi-1]` -> field
   ann; set the `field_get` result type (float/int/str) like @8324-8329 AND set `b.ir_locals[m_fpv]` to that
   ann string. CAVEAT/why empirically: `Circle`(1 field) corrupts but `Rect`(2 fields, same enum) works —
   so the raw-vs-boxed representation of variant scalar payloads may differ by arity; setting ir_locals=
   "float" on an already-correct (Rect) path could BREAK it. MUST build gen4 + test Circle AND Rect AND F
   AND existing enum_test/enum_full_test, iterate. Also 3 match codegen sites exist (~8503, ~9406, ~9676) —
   check which the repro hits. DEFERRED to a focused build-test loop right after the Wave-A arc.

### Batch 2 (breadth + runtime builtins) — reconverge in progress
- **task 5 float-enum-payload** → FIXED + CERTIFIED (`29e380c1`). See Stream-1 table + memory.
- **Breadth Wave-1 (Stream-2 fleet, 4/4 landed):** forge_xmlparse (`a051c26a`), forge_signum + forge_blake2b
  + forge_hamt (`d708af6f`). Each KAT-gated by an impl agent + ADVERSARIALLY VERIFIED by a second agent that
  independently recomputed the KATs — the verify pass caught + forced fixes to: hamt (was a flat 32-bucket
  table, not a trie → real leaf/internal split, maxdepth 3-4 at scale), signum (sn_from_int(INT_MIN) double-
  minus corruption → parse str(i)), blake2b (missing out_len/key validation). Pure-NOVA LEAF modules → no
  reconverge; canonical import tests in the manifest.
- **D11 extended math** (isnan/isinf/clamp/copysign/fma/nextafter/lgamma/erf) + **D8 seedable PRNG**
  (xoshiro256** over a 32-byte NOVA-managed bytes state: rng_new/rng_next/rng_int/rng_float). Runtime +
  compiler (name-map, type schemes, 2× LLVM declares, raw-double lists). gen4-tested: D11 14/14, D8 5/5
  (determinism/seed-independence/range/reproducibility). Reconverge (gen5==gen6) + full both-mode regression
  running now — validates D11 + D8 AND re-certifies the 4 breadth modules. Commit after green.

---

## Current focus — UPDATED 2026-08-12 (ORM: ALL FOUR PHASES COMPLETE)

Commits: `f664bad0` (NOVA_COMMANDS.md), `e5461975` (CI gate), `94073505` (ORM Phase 0+1),
`227ce529` (W2001), `4593ad21` (E1013), `12d0c54c` (row-drop), `1d867266` (W2002+W2003).
Canonical design: `NOVA_DESIGN/ORM_COMPILE_TIME_DESIGN.md`.

**ALL THREE DIALECTS ARE LIVE ON THIS HOST** — including MySQL on :3306.

### Phase 0+1 (library) — DONE `94073505`
Phase 0 fixed the flagship flow (worked on 1/3 drivers). Phase 1 added OrmSpec predicate builder,
paging, bulk writes, index DDL. Zero compiler change.

### Phase 2 (compiler pillars) — ALL FIVE DONE, reconverge byte-identical
- 2.1 dialect lint (W2001) — `227ce529`
- 2.2 SQL-vs-struct (E1013) — `4593ad21`
- 2.3 N+1 detection (W2002) — `1d867266`
- 2.4 tx escape analysis (W2003) — `1d867266`
- 2.5 dropped rows announced — `12d0c54c`

### Phase 3 (query coalescing & N+1 elimination) — DONE (library-level)
10 new functions: `orm_load_related` (1-call N+1 killer), `orm_load_related_spec`, `orm_prefetch`
(multi-relation eager load), `OrmLoader` type + 5 ops (DataLoader pattern), `orm_coalesce` (query
merging), `orm_find_or_create`, `orm_paginate_keyset` (O(1) cursor pagination), `orm_stream`
(chunked iteration), `orm_upsert_many`, `orm_tx_batch`. KAT: `_kat_orm_phase3.nova`. Zero compiler change.

**North star (future):** automatic query coalescing at the runtime/scheduler level — the ORM as a
process that batches concurrent queries from green tasks. Requires N>1 concurrency maturity.

**Process findings worth keeping:** (a) an error-only probe LIES — three dialect forms succeeded while
returning garbage, so KATs must assert VALUES; (b) `NOVA_NO_CACHE=1` is mandatory when testing a
`forge_*` edit or the module cache silently tests the OLD code (this produced a false green);
(c) the KATs found 5 bugs the adversary missed and the adversary found 6 the KATs missed — neither
alone was sufficient.

## Worker 2 log (second worker, branch `claude/w2-runtime-tooling`; Claims row in COORDINATION.md)

### 2026-12-29 — combined batch (four to seven) on master (f4dfddef; CI runs 52610406462, 52610418744, 52603085861)
- Runtime halves of 3.1, 3.3, 4.1, 4.2, 4.3, 4.5 and 5.5; 3.9; 5.2 stealing (Linux, macOS, Windows clang); 5.3; 5.4; 5.6 AFD (opt-in); fuzz overflow fixes; float repeat count stops; Phase 5 spawn work (stack slabs that start small, runnext); local measurements against Go are in bench/go_compare/README.md (not CI numbers); many-to-many channels are the gap left (next).
- No Python bridge (owner's decision): parked unmerged on `claude/w2-wip-python`.
- CI: Windows from source green on 3611bc03; cross-platform green on bc6fdb33 and on 3611bc03 except one macOS arm job GitHub never started. Rebased onto 4412371e (LSP change and seeds, no runtime overlap) and re-gated locally: FIXPOINT OK, correctness 230 rows (214 pass, 16 xfail) in both memory modes, wasm/IR/builtin checks pass.

### 2026-12-29 — resumed; batch five
- Saturating timer deadlines; repeat size overflow stops; `receive ... after` parks (idle CPU 160 -> a few ticks); 5.5 runtime half; 4.2 runtime half; json/regex/term/TOML fresh-value leaks moved, `*_owned` HOFs. Rows sleep_huge_deadline, repeat_*_size, recv_after_*, send_move_*, field_set_*_memory, fresh_builtins_memory, store_overwrite_*.
- Combined gate (batch four + five): FIXPOINT OK 51bd8bec768f098c; correctness 148 (135 pass, 13 xfail) plain and NO_FULLRC; with tags on only probe_div_zero and div_mod_zero_variants fail (div_i64 stays total until worker 4's compiler half); Prism 134/134 both modes; wasm, IR attrs and builtin kinds checks pass.

### 2026-12-21 evening — paused for the week
- Added on the branch: 5.3 (g_sched_lock split into injector/io/per-carrier timer/offload locks; contended acquisitions 635 -> 10), 5.4 (select parks; idle select CPU 150 -> 5 ticks; fixed a lost wake of a sender parked on a full bounded channel), stack overflow inside libc now exits with a message. Rows select_park_wake, select_idle_cpu, select_park_tsan, fiber_ovf_libc. Local: fixpoint OK, correctness 134 in three modes, Prism both modes, 2560 stress runs.
- CI red on 5451fc96 (see COORDINATION 2026-12-21 20:55): udiv/urem fixed in WIP; div_i64/mod_i64 readnone needs the compiler.
- Open: mailbox `receive ... after` still polls; >32k live tasks at N>1 hang (mmap limit) on master too; stealing off on macOS/Windows.

### 2026-12-21 — fourth batch (runtime side of Phases 3, 4, 5)
- 3.1 `[]` out of range stops; 3.3 integer `/` `%` by zero stops (runtime halves; worker 4 does the compiler's inline paths, same message prefix).
- 3.9 ticked: 78 closure builtins audited, all call closures properly; `format` and the TOML reader no longer cut long output.
- 4.1/4.3 runtime halves: fresh parts get one count (split/zip/enumerate churn 1016 MB -> 11 MB); owned append/dict_set and in-place string append entry points ready for the compiler.
- 5.2 work stealing (Linux), scheduler TSan races fixed (park_committed, deque count, waiter heads, offload start); row sched_mt_tsan.
- Stable `sort()` (merge sort; MSVCRT qsort is unstable) and `dict_sorted_by_value`; Windows weak-lock init via InitOnce; a fiber overflow in a module-variable initializer fails its cells instead of hanging readers.
- Decisions made: destructure/for-in on a shrunk list stop with the index error (same entry points as `[]`); `dict_sorted_by_value` orders strings/floats by content; stealing off on macOS/Windows until their TLS sequence is checked.
- Open: an overflow inside libc (malloc) in an initializer can still hang; `dict_values_sorted`/`list_sort_desc` compare raw words; a missing `format` argument still prints 0 (Phase 3 policy); `_scale35k` hangs tags-on on master too.
- Gates on the combined tree: FIXPOINT OK 62f8e4b988c954dd; correctness 130 (120 pass, 10 xfail) in three modes; Prism 134/134 both modes; each piece's quick sweep passed.

- 2026-12-15: roadmap 0.3 rows fixed (runtime only, compiler untouched):
  - **Regex** (`regex_group_star`, `regex_group_plus`, `regex_backtrack` -> pass; 5 new rows): the engine
    in nova_runtime.c is now a parser plus Pike VM. Quantifiers (`* + ? {n,m}`, lazy forms) apply to
    whole groups, `(?:...)` is non-capturing, bytes >= 0x80 match, empty-loop repeats end like Perl,
    and cost is O(text x program). Odd patterns (lookaround, a quantifier with nothing before it) are
    now "regex: invalid pattern". `regex_match` keeps its search semantics. Evidence:
    `tools/regex_stress.py` 100,000 random cases vs Python `re` (Perl breaks ties), 0 mismatches.
  - **TLS** (`tls_verify` -> pass; new rows `tls_insecure_optout`, `tls_verify_hostname`): with OpenSSL,
    `tls_connect` and `tls_connect_alpn` verify the chain (system store, `SSL_CERT_FILE`/`SSL_CERT_DIR`)
    and the host name or IP; `tls_connect_insecure` is the explicit opt-out. `tls_server_test` uses it.
- 1.7 (wasm runtime symbols) was also done by Account B (C-01 §8.46, `tools/check_wasm_symbols.py`),
  so Worker 2's duplicate was dropped. Worker 2's real libm port (musl 1.2.4, <=1 ulp for the 27
  functions that trap on wasm today) is offered to Account B, see COORDINATION.md.
- 2026-12-15, roadmap 4.6 (runtime only): a destructor now runs under the pin `NOVA_RC_DROP_PIN`
  (0x10000000), which cannot be read as the arena bit, so `push(keep, self)` inside `drop` counts. A
  destructor that stores `self` resurrects the object; it runs at most once (Python's PEP 442 rule),
  so a resurrected object is freed later without a second call. The destructor now runs before weak
  references are cleared (Python's order: a weak ref still reads live inside `drop`). `pmap` grows its
  result through `nova_back_grow` (arena-safe; was `realloc` on arena memory, which aborted inside
  `arena_enter`). `nova_arena_bump` rejects sizes above SIZE_MAX/4 (negative int64 sizes) and checks room
  as `sz > cap - used` (the sum could wrap); `arena_alloc` calls it instead of a second copy whose mask
  cut sizes to 32 bits. Rows: drop_resurrect -> pass, new drop_resurrect_once, pmap_arena,
  arena_alloc_bounds. Under NOVA_NO_FULLRC=1 no destructor ever runs (also true of `_kat_drop` on master),
  so the two drop rows only prove something in the default and tags-on modes. Open: a resurrecting
  destructor run by the cycle collector is untested; the at-most-once record is a linear list.
- 2026-12-15, roadmap 5.1 (runtime only): `nova_mt_engage()` sets `nova_is_multithreaded` (sticky, like
  spawn) before pmap/pfilter/pfor start threads and in `nova_pool_init` (async). The live/total/heap-profile
  counters are atomic when there is more than one carrier OR the flag is set (they tested the carrier
  count only). Count reads that race with atomic inc/dec (rc_inc/rc_dec arena test, find_tag's rc >= 1
  test) are relaxed atomic loads (same instruction on x86-64/AArch64/wasm32). Rows: pmap_race -> pass, new
  par_builtins_race (20 ThreadSanitizer reports in the pfilter/pfor/pool workers on master, 0 now).
  `run_correctness.py` runs TSan with exitcode=0 so a report the row's regex filters out cannot fail the
  row through exit status 66.
- 2026-12-15, scheduler start-up/shutdown races (runtime only): every program, even `print(1)`, had 3 to
  5 TSan reports: `nova_sched_running` written by each carrier, the root task's status read by idle
  carriers while its carrier writes it, `g_poller_stop` / `g_sched_shutdown` written by main_dispatch.
  These flags now go through `nova_flag_get/set` (acquire/release; one plain load/store on x86-64), and
  idle carriers test a new `g_sched_root_done` flag set when the root task finishes instead of the
  root's status field. Row `sched_startup_tsan` (print(1) under TSan, any report fails). **Still open
  (5.2/5.3 area):** under TSan, mt_fanout_test, mt_list_test, mt_pipeline_test and select_multi_test show
  `park_committed` read in nova_f1_wait_committed against a plain write in sched_run, and
  nova_carrier_enqueue against nova_deque_pop_local on `g_carriers`; and `nova_int_str_cache_inited` is
  read plainly in find_tag and the two string paths (Account B's C-01 cache) while another thread's
  first str() initialises it.
- 2026-12-15, fuzz triage (nightly run on master, seeds 208020/208021): 7 mutate findings, 0 from
  generated programs. Runtime fix: `nova_rt_print_str(NULL)` (an unmatched string `match` returns 0)
  printed through `puts(NULL)`; now prints an empty line like concat/len treat it (row `print_str_null`).
  Five compiler findings (4 root causes) handed to Account B in COORDINATION.md with xfail rows and
  `tools/fuzz/known.txt` lines; `free_raw` twice in `unsafe` is expected (known.txt).

