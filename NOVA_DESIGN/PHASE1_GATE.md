# Phase 1 gate: the evidence (2026-12-28)

The roadmap's Phase 1 gate (`ROADMAP.md`, Phase 1) has four clauses. This page gives the measurement
behind each one, how to repeat it, and what is still open. The write-up of the work is C01 §8.96.

**Build measured.** Branch `h20_gate1` (int20 061d3573 plus §8.96), fixpoint `RECONVERGED on
07f851d7fbc12e67` (gen5 == gen6, tags on). Linux x86_64, clang, the POSIX suite script
`.github/scripts/posix_full_suite.sh`. The tags-off suite run and the 944-program sweep below were
made one step earlier, before the remote-handle fix (§8.96c, eight builtin registrations); the
programs that fix reaches were re-checked on the final build by a sweep of their own.

## Clause 1: gate-on output equals the correct output on every program

The tags-off build is the reference ("correct output" = what the program prints with tags off).

| Programs | How measured | Result |
| --- | --- | --- |
| The suite list, 3,669 programs (the Windows harness's lists, the orphan manifest and now the 93 C-01 goldens) | `posix_full_suite.sh` run twice on this commit, tags on and tags off (`NOVA_EMIT_TAGS=0` and a `-DNOVA_TAGS_ACTIVE=0` runtime), `NOVA_STRICT_OUTFAIL=1`, `NOVA_SUITE_KEEP_OUT=1`; then every program's stdout compared | Tags on: **3,670 of 3,670 pass**. Tags off: 3,669 of 3,669 pass (the new golden passes tags off in clause 2). Stdout identical for 3,654 of the 3,669 programs both runs have; the 15 that differ are listed below, none caused by tags |
| The other 944 programs in `test_programs` (probes, negative tests, benchmarks, modules, scratch) | `tools/nova_sweep.py --tier quick` with these names, base = candidate = this build, so each program's gate-on output is compared with its own gate-off output (`on_vs_off`) | 943 run (`_hof_bench` is in `tools/sweep_heavy.txt`). Gate-off IR identical for 784, 159 compile in neither build (negative tests, modules). With tags on 761 ran: 720 print exactly the tags-off output, 41 differ, none caused by tags (below). 182 skipped: no tags-off reference (they do not compile or link) |

`test_programs` holds 4,613 `.nova` files today (the roadmap's 4,473 was the 12 December count).

**Every program whose output differs, and why.**
- Suite, 15: timing figures (`_kat_csv_parse_audit`, `_kat_ini_parse_audit`, `_kat_properties_audit`,
  `_kat_uri_parse_audit`, `_kat_yaml_parse_audit`, `messagepack_perfscale_kat`, `parallel_test`,
  `phase9_devx_test`, `dist_recv_timeout_test`: 2002 against 2001 ms), random or clock values
  (`_kat_peer_addr` port, `forge_csrf_test` nonce, `sys_test` random, `track7_log_test` timestamps), and
  `_kat_workstealing` / `_kat_ws_steal`, which sometimes print nothing in either mode (a Phase 5
  scheduler fault, below).
- Rest, 41, each recompiled and run twice per mode: 25 change between runs of the same binary
  (timings, random values, ports, clocks); 15 differ only in addresses (backtraces of deliberate
  crashes, a printed function pointer) and match once addresses and the binary's name are removed;
  1, `forge_splaytree_test`, is wrong in both modes (its first check, `size 5 after 5 inserts`, fails
  in each; the two runs part later in its randomized half). The tags-off reference is wrong there, so
  it is listed, not counted against tags.
- Found by this comparison and fixed (§8.96c): `dist_recv_timeout_test` printed "timed out in 0ms"
  with tags on and 2001ms with tags off. Remote channel handles were registered `any` while the
  runtime returns a raw socket, so with tags on `tcp_wait_readable` decoded the handle as a tag and
  waited on another descriptor; the cluster's recv timeout (`clusterx.nova`) did the same. The eight
  remote builtins now take and return `int`. Sweep of every program that uses them (149 with the
  goldens and the quick list, base rc_e106 + rt76): tags on 137 same output, 2 FIXED
  (`dist_recv_timeout_test`, the new golden), 1 BOTHWRONG (`_f31_scalar_det`: a benchmark's elapsed
  time), 9 skipped (no reference); gate off: 3 OFF-CHANGED, all elapsed-time lines.

**Found, not fixed (not a tags difference).** `_kat_workstealing` and `_kat_ws_steal` exit 0 having
printed nothing in 11 to 14 of 40 runs at `NOVA_CARRIERS=1`, tags on and off, on the base runtime
(rt76) too. The suite passes them because nothing checks for missing output (Windows lists such a
run as SUSPECT). This is a Phase 5 scheduler fault for the concurrency owner.

## Clause 2: every C-01 golden passes in both modes

All 94 `c01_*_golden.nova` programs (93 before this commit, plus `c01_remote_handle_golden`), each
compiled four ways (tags on and off, times FULLRC and `NOVA_NO_FULLRC=1`) and linked twice (`-O0` and
`-O2`): **752 of 752 runs pass** on the final build, each exiting 0 and ending with
`attempted=N expected=N`, N equal. The 93 older ones also pass all 744 runs on the base compiler
rc_e106; the new one fails there with tags on (4 of 4 configurations) and passes with tags off.

From this commit on CI runs them: both harnesses take every `c01_*_golden.nova` by name (a new golden
is gated the day it lands), so they run in every lane the suite runs in. That is tags on in both
memory modes on Linux (linux-regression `fullrc`, `nofullrc`), Windows (windows-regression, both
modes) and macOS and Linux arm64 (cross-platform posix-full-suite), and tags off on Linux
(linux-regression `tagsoff`). A golden passes only when it exits 0 and its last count line has equal
numbers. Shown locally with two planted goldens (a shard that holds both: 4 of 47, and 4 of 19 on the final commit): one with a failing
check (RUN(1)) and one that exits 0 having run 1 of its 2 listed checks (COUNT, caught only by the
new rule); the suite exited 1 with exactly those two failures, in tags on and tags off. The plants
were then removed.

## Clause 3: no probe from code whose types are known

Counter: `NOVA_FINDTAG_AMBIGUITY_STATS=1` (read once at start; unset costs nothing on the tags-on
paths) prints at exit the calls of `nova_mem_probe_tag`, the full header probe that guesses whether an
arbitrary word is an object, and the `nova_is_readable_str` calls that walk the module ranges, beside
the existing ambiguity count.

| Run | Process dumps | Probe calls | Module walks | Ambiguous |
| --- | --- | --- | --- | --- |
| Whole suite, tags on (final build) | 7,343 (each program's compile by the self-hosted compiler, and its run) | **0** | **0** | 0 |
| Whole suite, tags off (negative control) | 7,341 | 2,921,409,771 (in 3,472 of the 3,669 programs) | 0 | 1,824,178,864 |

With tags on no program, typed or untyped, reaches the probe: since §8.79 `nova_mem_find_tag` is an
exact classifier (alignment, object space, arena offset, header magic and a live count) and the probe
is left for a tags-off runtime and the wasm build. The classifier itself still runs where the runtime
must tell an object from a non-object (rc_inc and rc_dec on a handle, the typed list and dict
accessors checking the handle's kind); that is a header read on a known object, not a guess, and it
is not counted.

## Clause 4: no benchmark slower than the reference

`bench/instr_gate.py` (valgrind instruction counts, deterministic to about 0.1%), run with the
contract's limit, `--max-ratio 1.03`:

| Bench | vs tags off, same build | vs 12 December (91f1c3b) |
| --- | --- | --- |
| dict_set_100k | 0.833 | not compared (the old build prints a wrong check under valgrind); 0.678 |
| fib_recursive | 1.000 | 1.001 |
| float_array_sum | 1.000 | 1.000 |
| list_push_1m | 0.486 | 0.437 |
| matmul_64 | 0.992 | 1.001 |
| string_concat_10k | 0.993 | 0.995 |

Both runs: INSTR GATE PASSED. The 12 December build is 91f1c3b's own source compiled by its
checked-in seed and linked with its runtime. Note that the seed alone is not that build: the
`nova_compiler_linux.ll` checked in at 91f1c3b predates the C-13 null check (2026-09-13) that its
source has, so a compiler made straight from the seed skips the null test on a float list read and
looks 15.6% faster on float_array_sum. That difference is the stale seed, not Phase 1.

## Roadmap rows

- 1.8 and 1.9 are done on the branch (`[~]`, "not yet on master"); they become `[x]` when the branch
  is on master.
- The Gate line can be marked met with this page once CI is green on the pushed commit. The golden
  lanes have not run on GitHub yet: macOS and Windows have never run the goldens (helpers ran them on
  Linux only), and the Windows worker change is untested locally (no pwsh here).

## How to repeat

```
# clause 1 and 3 (a worktree of the commit, its compiler at nova-compiler/compiler/nova)
NOVA_FINDTAG_AMBIGUITY_STATS=1 NOVA_SUITE_KEEP_OUT=1 NOVA_STRICT_OUTFAIL=1 bash .github/scripts/posix_full_suite.sh
cp -r nova-compiler/test_programs/_posix_res /tmp/res_on
NOVA_EMIT_TAGS=0 NOVA_FINDTAG_AMBIGUITY_STATS=1 NOVA_SUITE_KEEP_OUT=1 NOVA_STRICT_OUTFAIL=1 bash .github/scripts/posix_full_suite.sh
# compare /tmp/res_on/<name>.out with _posix_res/<name>.out; sum the counters from the .log files
# clause 4
python3 bench/instr_gate.py --base-compiler <tags-off wrapper> --base-runtime <rt -DNOVA_TAGS_ACTIVE=0> \
    --compiler <compiler> --runtime <rt> --max-ratio 1.03
```
