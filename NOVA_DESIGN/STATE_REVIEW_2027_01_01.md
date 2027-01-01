# NOVA state review, 2027-01-01 (a reference review, not a tracker)

**What this is.** A one-time check of every roadmap item against the code and the branches on
GitHub, written so any account can see where NOVA really stands before it picks up work.
**It is not a tracker.** `NOVA_DESIGN/EXECUTION_STATE.md` stays THE tracker, and `COORDINATION.md`
stays the claims and handoff log. Where this file says a mark is wrong, fix the mark in
`ROADMAP.md` / `EXECUTION_STATE.md` in the commit that next touches that item. This file will go
stale; trust the code and the trackers over it after today.

**How it was checked.** Full (unshallowed) fetch of all 48 remote branches at 2027-01-01 10:30 UTC.
For each item: grep of the function or message the roadmap names in `nova_compiler.nova` /
`nova_runtime.c` on `master`, `claude/b-int` and `claude/w3-p44`; `git log` / `git cherry` to find
which commit holds it and whether it is on master; the correctness suite's `MANIFEST.txt` (which
rows still xfail); the GitHub Actions results. **No code was built or run for this review** and no
code, branch or other file was changed. Numbers quoted are from the docs named, not re-measured.

Written by: the Duet thread "Write up where NOVA stands for the other accounts" (account label not
known to this session; the testing thread in the same channel is adding its label to COORDINATION.md).

---

## 1. Mission and gate, in three lines

- **Mission:** one language you write once: simple like Python, safe like Rust, fast like C.
- **Gate (ROADMAP.md):** a fixed set of NOVA programs with no annotations shows 0 memory errors and
  0 null errors under sanitizers and fuzzers, and runs within **1.2x of the equivalent C**.
- **Plan:** Phases 0 to 7 in order (owner, 2026-12-14), plus workstreams A to E; every commit passes
  the ten-check safety contract in ROADMAP.md.

## 2. The short version

1. **Master (`d7f94dfd`, 2026-12-30) has far more than the roadmap marks say.** Nine items marked
   open or "not yet on master" are on master in code: **1.8, 1.9, 2.1 (first slice), 2.2, 2.5, 2.8,
   3.2, 3.10**, and **3.3** (both halves). They landed with `claude/w4-combined-b` (`42c2496c`,
   2026-12-29), which carried Account B's batches 13-17.
2. **`claude/b-int` (`01cc228f`) is the biggest piece of finished, unmerged work: 40 commits,
   Account B's batches 18-24, and both CI workflows passed on it** (Windows from source run
   52670253550, Cross-Platform run 52670251645, 2026-12-30 03:21 UTC). It holds 2.3
   monomorphization (the generic `add()` wrong answer is fixed there), 2.4, 2.6, most of 4.4, A.1,
   C.1, C.3, null safety stages 1-3, and the Phase 1 and Phase 2 gate write-ups. **Blocker:** master
   gained 6 commits since b-int last merged it (spawn-leak compiler half `305179e6`, channel ring
   `a7b7a252`, spawn leaks `9d52ca26`, and notes), so b-int must merge master once more, reconverge
   and rerun CI. Merging to master is the owner's call.
3. **The roadmap marks for 2.4, 2.6, 4.4, A.1, C.1, C.3 say "not started"** but each has a working
   slice on b-int.
4. **The Integration workflow has failed on every run since 2026-12-29, for two reasons, neither a real
   bug in new work:** (a) two stale branches, `claude/w2-runtime-tooling` (already on master) and
   `claude/w3-strappend` (replaced by `claude/w3-p44`), conflict with master; (b) `claude/w3-p44`
   re-adds `nova_str_append_room` and `nova_rt_str_append_owned` to `nova_runtime.c`, which master
   already has from worker 2, so the combined head fails to compile ("redefinition", run 53123943398).
5. **Compiler halves of Phase 4 and 5 are the real open gap.** Worker 2 finished the runtime halves
   of 4.1, 4.2, 4.3, 4.5 and 5.5 on master, but the compiler never emits the owned entry points on
   any pushed branch except 4.3 (on w3-p44) and 4.2 (on b-int). Five of b-int's seven xfail
   correctness rows are these missing compiler halves.
6. **One piece of work exists only on a local machine:** Account B's `claude/b-next` (A.3 first
   slice, C.1 second slice, §8.109-8.111) was never pushed (COORDINATION.md, 2026-12-29 20:30 IST).
7. **Fuzz gate (0.8) is still red:** the 2027-01-01 night found 3 generated programs that crash only
   with tags off (seed 208190002172) and one new ASan double-free from a mutation of
   `c01_ffi_ptr_golden.nova` (line 94 duplicated), not yet in `tools/fuzz/known.txt`.

## 3. Where the code is

| Ref | Head | What it is | State |
| --- | --- | --- | --- |
| `master` | `d7f94dfd` (2026-12-30) | everything landed | last code CI green on its branches; nightly Integration red (see 2.4) |
| `claude/b-int` | `01cc228f` (2026-12-30) | Account B batches 18-24 on master `9c196d76` | **both workflows green; 40 commits not on master; 6 master commits behind** |
| `claude/w3-p44` | `0b0bed91` (2026-12-29) | worker 3's Phase 4 work (4.3, loop leaks, 4.4 leftovers, builder leak) on an older b-int `58a71bc6` | 43 commits not on master; lands after b-int; must drop its duplicate runtime functions when rebased; no CI run on the branch |
| `claude/w2-p5ci` | `51cb145c` | a hand-run Phase 5 workflow, NOVA vs Go on spawn and channels | 1 commit, CI green, not on master |
| `claude/integration` | `17cf7b5f` (2027-01-01) | automatic merge: master + b-int + w2-p5ci + w3-p44 + w4-wake | build fails (w3-p44 duplicate runtime functions) |

**Branches whose work is already on master (safe to retire, owner's call; do not delete without
asking):** `w2-runtime-tooling` (0 patches missing; it is what breaks Integration), `w4-wake` (its fix
is master `f4dfddef`), `w3-spawn`, `w2-ring`, `w2-after4`, `w4-bench`, `w4-lsp`, `w3-diag`,
`w4-cdecl`, `w4-fuzz`, `w4-join`, `w3-next`, `w3-platforms`, `w4-split`, `w4-combined-b`,
`w4-overflow-b`, `w4-speed-b`, `w4-6.2-b`, `w4-overflow`, `w4-bounds`, `c01-gap2-untag-pass` (the
old unprefixed one), `highlevel-upgrade`, `rapid-dev`.

**Branches replaced by later work (their content landed another way or was superseded):**
`w3-strappend` (by w3-p44; also breaks Integration), `c01-gap2-untag-pass` under `claude/` (3 WIP
commits, all carried into b-int), `b-wip-mono2`, `b-wip-imports`, `b-wip-null1` (all in b-int),
`b-wip-ovf34` (superseded by worker 4's 3.4, "do not merge"), `w4-pledge`, `w4-caps`, `w4-explain`,
`w4-attrs`, `w4-compile-speed`, `w4-6.2-dead-codegen` (landed through w4-join / combined-b),
`c01-gap2-m2a-uniform` (design U, closed), `w2-wasm-libm` (1.7 landed differently; check before
retiring), `prism-ui-sync-and-m03` (a claim commit only).

**Branches for dropped work (owner, 2026-12-29: no Python inside NOVA), never merge:**
`w2-wip-python` / `w2-batch6` (16 commits of B.3/B.4 runtime), `w3-py`, `w3-pymod`, and the
pymodule half of `w3-batch` (its D.1 half is on master another way).

## 4. Item by item

Columns: the roadmap's mark (ROADMAP.md on master, identical on b-int), what the code shows, where
it lives, whether it is on master, and the evidence. **Bold** = the mark is wrong.

### Phase 0, measure honestly

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| 0.1 bench gate | [x] | done | master | yes | `bench/bench_gate.py`, `bench/instr_gate.py`, CI step "Slowdown gate" |
| 0.2 benchmarks vs C/Rust/Go | [x] | done | master | yes | `ci_bench.py`, job `cross-language-bench`; newest numbers `nova_vs_languages_bench/RESULTS_2026_12_29.md` |
| 0.3 correctness suite | [x] | done | master | yes | 233 rows, 20 xfail on master; 251 rows, 11 xfail on b-int |
| 0.4 two real memory modes | [x] | done | master | yes | scripts use `NOVA_NO_FULLRC=1`; cache key checked by `tools/check_cache_key.py` |
| 0.5 `NOVA_TAGS_ACTIVE` as `#ifndef` | [x] | done | master | yes | runtime `#define NOVA_TAGS_ACTIVE 1` under `#ifndef` |
| 0.6 PRISM KATs + sub-gates in CI | [x] | done | master | yes | `tools/run_kat_dir.py`, job `windows-subgates` |
| 0.7 failed link exits non-zero | [x] | done | master | yes | CI step in `windows-source.yml` |
| 0.8 nightly fuzzing | [~] | partly: volume met, zero-findings not met | master | yes | 1,073,200 programs 12-22..12-28; nightly 53069467885 (2027-01-01) red: 3 tags-off crashes, 1 new ASan double-free |

Gate: met on CI run 49167969206 except 0.8.

### Phase 1, exact tags (C-01)

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| 1.1-1.7 | [x] | done | master | yes | C01 §8.21-8.50 commits on master |
| 1.8 flip both tag gates | **[~] "not yet on master"** | **done** | master | **yes** | `378eef2b` (§8.74); runtime defaults to tags on, `nova_emit_tags_active()` defaults on. EXECUTION_STATE already says [x] |
| 1.9 sniffers off typed paths | **[~] "not yet on master"** | **the §8.79 part is on master** | master; gate counter on b-int | **yes** | `c4ead3aa`: `nova_rc_is_managed` answers from the tag bit and header when tags are on. about 210 runtime lines still mention `nova_mem_find_tag`; the "0 calls from typed code" counter is §8.96, b-int only |

Gate evidence: `NOVA_DESIGN/PHASE1_GATE_2026_12_28.md`, **b-int only**: suite 3,670 of 3,670 with
tags on, 752 of 752 golden runs.

**Tracker drift:** EXECUTION_STATE.md still shows 1.4, 1.5, 1.6, 1.7, 1.9 as `[ ]` "waits on CI";
ROADMAP.md shows 1.4-1.7 `[x]` and 1.8-1.9 `[~]`. Both are behind the code.

### Phase 2, one type system and monomorphization

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| 2.1 HM types into the IR | [~] | first slice on master; numeric kinds (2.1b) on b-int | master + b-int | partly | `a509f961` (§8.82) on master; §8.103 on b-int |
| 2.2 return type from every return | **[~] "not yet on master"** | **done** | master | **yes** | `a509f961` (§8.82) |
| 2.3 monomorphization | [~] | done on b-int | b-int | no | `8d0ad603` (§8.84); row `generic_add` passes on b-int, xfails on master |
| 2.4 generic structs specialised | **[ ]** | **done on b-int** | b-int | no | `55a163fe` (§8.90) |
| 2.5 inline typed `/` `%` | **[~] "not yet on master"** | **done** | master | **yes** | `d220162a` (§8.81), `ire_emit_int_divmod` |
| 2.6 W-ANY warning counted in CI | **[ ]** | **done on b-int** | b-int | no | `4a587864` (§8.99): code W1006, baseline `tools/any_warn_baseline.tsv` |
| 2.7 retire the second inference pass | [ ] | not started | - | - | `ir_infer_one` still the live path |
| 2.8 counted range loops | **[~] "not yet on master"** | **done** | master | **yes** | `d220162a` (§8.81) |

Gate: `PHASE2_GATE_2026_12_29.md` (b-int only) says **not met**. Worker 4's later run (b-int plus the
exit-wake fix, RESULTS_2026_12_29.md): within 1.2x of C on fib 1.09x, float sums 1.04x/1.12x, dict
0.78x, structs 1.06x; misses: string append 349x (Phase 4), spawn 16.6x vs Go and channel 2.26x
(Phase 5), generic `add()` 7.1x (cost of checked overflow, by design), `list_push_1m` 3.1x,
`matmul_64` 1.47x.

### Phase 3, fail closed

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| 3.1 out-of-bounds stops | [~] | runtime half done; compiler half open | master | partly | message "index I out of range for length N" in runtime; row `oob_string_index` xfails on master and b-int (typed `s[i]` must call `nova_rt_str_index`) |
| 3.2 unmatched match fatal, exhaustiveness | **[ ]** | **done** | master | **yes** | `1b1913fd` (§8.86); row `probe_match_miss` passes (E1009) |
| 3.3 division by zero stops | [~] | both halves on master | master | yes | compiler `nova_rt_div_zero_fail`; runtime any-ABI `/` `%` stop. Only `div_i64`/`mod_i64` stay total, kept for old seeds |
| 3.4 overflow checked by default | [~] | on by default; shifts open | master | yes | `wrapping_*` builtins, `nova_rt_overflow_fail`; `NOVA_FAIL_OPEN=1` restores wrapping |
| 3.5-3.9 | [x] | done | master | yes | as the roadmap says |
| 3.10 missing return is an error | **[~] "not yet on master"** | **done** | master | **yes** | `1b1913fd` (§8.86), code E1021 |

### Phase 4, correct and lean memory

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| 4.1 append/dict_set hand over counts | [~] | runtime done; **compiler half not on any pushed branch** | master (runtime) | partly | no `nova_rt_list_append_owned` / `dict_set_owned` in the compiler on master, b-int or w3-p44; row `push_fresh_list_memory` xfails everywhere. Claimed by worker 3 (12-29 19:00) |
| 4.2 field_set releases the old value | [~] | runtime on master; compiler side on b-int | master + b-int | partly | §8.95 `b30a0999` on b-int; row `field_set_loop_memory` xfails on master, passes on b-int |
| 4.3 string append in place | [~] | runtime on master; compiler half on w3-p44 | master + w3-p44 | partly | `2b2902d7` on w3-p44 emits `nova_rt_str_append_owned`; row `str_append_loop_memory` still xfails on b-int |
| 4.4 sound escape analysis, stack structs | **[ ]** | **most of it on b-int, leftovers on w3-p44** | b-int + w3-p44 | no | §8.95 (sound escape, SROA, return slots); w3-p44 `c2cb00f9`, `37b68e7e` |
| 4.5 cycle collection | [~] | runtime collector on master; compiler half free | master | partly | row `cycle_pairs_memory` xfails (no scope-exit drop for escaping locals) |
| 4.6 destructor pin, pmap, arena bounds | [x] | done | master | yes | rows drop_resurrect, pmap_arena, arena_alloc_bounds |

Gate: not met. Self-compile peak memory (worker 4, 12-29): master 4.65 GB, b-int 5.73 GB, w3-p44
5.97 GB then 5.40 GB after `0b0bed91`; the Phase 6 memory gate is 1 GB. Note that b-int and w3-p44
use **more** memory than master on the self-compile; worker 3 and worker 4 both conclude the 1 GB
gate needs A.1 "modes for results" plus the Phase 4 compiler halves.

### Phase 5, concurrency at Go's level

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| 5.1 parallel builtins mark multithreaded | [x] | done | master | yes | rows pmap_race, par_builtins_race |
| 5.2 work stealing | [~] | done on Linux x86-64/AArch64, macOS arm64 confirmed; macOS Intel and Windows not confirmed by the CI check | master | yes | `park_committed`, `NOVA_TLS` |
| 5.3 per-carrier locks | [x] | done | master | yes | `g_sched_lock` split |
| 5.4 select parks | [x] | done | master | yes | |
| 5.5 channel send moves ownership | [~] | runtime done; compiler half open | master | partly | row `send_move_borrowed` xfails on master and b-int |
| 5.6 Windows netpoller | [~] | AFD poll, opt-in | master | yes | `NOVA_WIN_AFD=1`; default after two green Windows runs |
| (extra) lock-free bounded channel ring, spawn leaks | not in roadmap | done | master | yes | `a7b7a252` (`NOVA_CH_RING=0` turns it off), `9d52ca26`, `305179e6` |
| (extra) Phase 5 CI workflow vs Go | not in roadmap | done | `w2-p5ci` | no | `51cb145c`, CI green |

### Phase 6, fast compiles

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| 6.0 inference rounds stop when settled | [x] | done | master | yes | |
| 6.1 builtin lookup by hash | [ ] | not done on purpose | - | - | measured 0.05% of self-compile |
| 6.2 remove dead CodeGen backend | [x] | done | master | yes | no CodeGen class left in the compiler |
| 6.3, 6.4 | [x] | done | master | yes | |
| 6.5 LTO with the runtime | [x] | done (Linux, native) | master | yes | `nova build --release`, full LTO with ld.lld |
| 6.6 per-module compile + incremental LSP | [~] | back-end parts and LSP done; front-end per-module caching open | master | yes | `NOVA_LSP_FULL`, content-hashed parts |

Gate (self-compile under 10 s and 1 GB): **not met**. Master 12.2 s and 4.65 GB (worker 4, 12-29).

### Phase 7, every platform and honest numbers

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| 7.1-7.5 | [x] | done | master | yes | `bootstrap.sh`, `tools/regen_seeds.sh`, `scripts/package_release.sh`, `site/install.sh`, `site/install.ps1`, `tools/check_perf_claims.py` all present |

Open: macOS suite shards often get no GitHub runner (several handoffs), so macOS coverage is patchy.

### Workstream A, memory safety without lifetimes

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| A.1 ownership inference | **[ ]** | **two slices on b-int** | b-int | no | §8.101 `0f7d0a27`, §8.105 `6e12dd27`, `own_infer` |
| A.2 Perceus RC | [ ] | not started | - | - | |
| A.3 borrow errors for real aliasing only | [ ] | first slice claimed by Account B on `claude/b-next`, **not pushed** | local only | no | COORDINATION 2026-12-29 20:30 IST |
| A.4 generational references | [ ] | not started | - | - | |
| A.5 raw pointers only in `unsafe` | [x] | done | master | yes | `nova lint` lists `unsafe` uses |
| A.6 race freedom at compile time | [ ] | not started | - | - | waits on Phase 5 |

### Workstream B, ecosystem

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| B.1 C header import | [~] | functions, enums, integer macros | master | yes | `cimport_generate` |
| B.2 zero-glue C calls | [~] | structs with 8-byte fields by value; 1/2/4-byte fields, float32, callbacks, varargs open | master | yes | claimed by worker 3 |
| B.3, B.4 CPython, zero-copy arrays | dropped | dropped by the owner 2026-12-29 | unmerged branches | no | see section 3; do not merge |
| B.5 Rust crates | [~] | first slice (crate with a C API) | master | yes | `link "crate/Cargo.toml"`, `@link_cargo` |
| B.6 NOVA from C | [~] | `nova header` done; Python half dropped | master | yes | `nova_header_file` |

### Workstream C, AI and performance

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| C.1 SIMD `vec<T, N>` | **[ ]** | **first slice on b-int**; second slice on unpushed `b-next` | b-int | no | §8.102 `46ac3fc8` |
| C.2 GPU kernels | [ ] | not started | - | - | no `@gpu` / NVPTX in the compiler |
| C.3 tensor shapes in types | **[ ]** | **done on b-int** | b-int | no | §8.104 `d708d05f`, E1035 |
| C.4 autodiff (Enzyme) | [ ] | not started | - | - | |
| C.5 kernel library | [ ] | not started | - | - | **its "waits on" names B.4, which the owner dropped**; the row needs a new dependency |

### Workstream D, developer experience

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| D.1 errors that teach | [~] | `nova explain`, carets, explain line on master; new codes on b-int | master + b-int | partly | b-int §8.106 adds E1036, E1037, W1007 and flips 7 of 8 `mistake_*` rows to pass |
| D.2 one tool | [ ] | **mostly there**: `new`, `test`, `fmt`, `lint`, `bench`, `doc`, `add` exist in `compiler_main`; `publish` prints "not available yet" (no registry) | master | yes | the mark should be [~]; same-on-every-platform not proven |
| D.3 debugging | [~] | DWARF vars at -O0, gdb/lldb printers | master | yes | `NOVA_DWARF_VARS`, `tools/debug/` |
| D.4 query-based incremental builds | [ ] | not started | - | - | |

### Workstream E, supply-chain safety

| Item | Mark | Verified | Where | Master | Evidence |
| --- | --- | --- | --- | --- | --- |
| E.1 signed packages | [ ] | lockfile hash check done (7.4); no Sigstore signing | master | partly | |
| E.2 declared capabilities | [~] | first slice | master | yes | `nova caps`, `[capabilities]` in nova.toml |
| E.3 drop capabilities at start | [~] | Linux kernel layer (seccomp, Landlock) | master | yes | `pledge`, `nova_cap_kernel` |
| E.4 reproducible builds, SLSA | [~] | Linux check + release attestation | master | yes | platform smoke, `release.yml` |

## 5. Every place the docs disagree with the code

1. ROADMAP.md marks 1.8, 1.9, 2.2, 2.5, 2.8, 3.10 "done on `claude/c01-gap2-untag-pass`, not yet on
   master"; they are on master. 3.2 is marked `[ ]` and is on master.
2. ROADMAP.md marks 2.4, 2.6, 4.4, A.1, C.1, C.3 `[ ]`; each has a slice on b-int.
3. ROADMAP.md marks D.2 `[ ]`; most commands exist.
4. EXECUTION_STATE.md's per-item list stops being kept after Phase 1: 1.4-1.7 and 1.9 still `[ ]`
   "waits on CI", and most Phase 2-7 and A-E items have no line there at all. Its "CURRENT FOCUS"
   heading is dated 2026-12-13. Since then the real status has lived in ROADMAP.md notes and
   COORDINATION.md handoffs, against the operating protocol.
5. The Claims table in COORDINATION.md still shows claims from 2026-12-12 to 2026-12-14 as "in
   progress" (C-01 milestone 2, Phase 0 items, 0.8) that finished long ago.
6. ROADMAP.md's "Work already in progress" section still describes 2026-12-12 (branch head
   `8fcc13e`).
7. C.5 depends on B.4, which is dropped.
8. ROADMAP.md says 4,473 test programs; PHASE1_GATE counts 4,613 `.nova` files.
9. b-int carries the same ROADMAP.md and EXECUTION_STATE.md as master, so its own batches 18-24 are
   recorded only in its commits, the C01 write-ups and COORDINATION.md.

## 6. Finished but not on master, and what blocks each

| Work | Branch | Blocker |
| --- | --- | --- |
| Account B batches 18-24: 2.3, 2.4, 2.6, 2.1b, 4.2 compiler side, most of 4.4, A.1 (2 slices), C.1, C.3, null stages 1-3, D.1 codes, Phase 1 and 2 gate records | `claude/b-int` `01cc228f` | CI green on that head, but 6 master commits behind (spawn `305179e6`, ring `a7b7a252`, `9d52ca26`); needs one more master merge, fixpoint, seeds, CI; then the owner's merge |
| Worker 3 Phase 4: 4.3 compiler half, loop leaks, 4.4 leftovers, builder leak, locals freed at return | `claude/w3-p44` `0b0bed91` | stacked on an older b-int; lands after b-int; must drop its copies of `nova_str_append_room` / `nova_rt_str_append_owned` (master has them); no CI run on the branch yet |
| Phase 5 CI workflow, NOVA vs Go | `claude/w2-p5ci` `51cb145c` | nothing technical (CI green); waiting on a merge |
| A.3 first slice, C.1 second slice, §8.109-8.111 | `claude/b-next` | **never pushed**; exists only where Account B ran it |

## 7. Open risks

- **Lost work:** `claude/b-next` is not on GitHub. If that machine's state is gone, the work is gone.
- **Integration red for the wrong reasons:** while stale branches sit under `claude/`, the nightly
  Integration check cannot tell a real clash from a leftover, so a real clash can hide.
- **b-int drift:** every day master moves, b-int's merge gets harder; it touches inference, IR and
  escape code that every other compiler change also touches.
- **Memory gates going the wrong way:** b-int and w3-p44 raise self-compile peak memory above master
  (5.4-5.7 GB vs 4.65 GB). Not a bug by itself (more is kept for correctness), but the 1 GB gate now
  depends on A.1 "modes for results" and the Phase 4 compiler halves.
- **Tags-off mode:** every fuzz finding since 12-22 is in the tags-off builds. If tags-off stays
  supported, those are real wrong answers; if not, the owner should say so and the fuzzer should stop
  building it.
- **New ASan double-free** (fuzz 2027-01-01, `c01_ffi_ptr_golden.nova` line 94 duplicated): may be
  expected for raw pointer code inside `unsafe`, or a runtime bug. Needs triage, then either a fix or
  a `known.txt` entry with the reason.
- **Tracker drift** (section 5) means a new session reading only EXECUTION_STATE.md would redo
  finished work.

## 8. Suggested next work for the other account (unclaimed items first)

Check the Claims table before starting; claim first, as COORDINATION.md says.

1. **Tracker catch-up, docs only (no claim conflict):** fix the ROADMAP.md marks in section 5 items
   1-3 and 7, and bring EXECUTION_STATE.md's Phase 1-7 list up to the code. Small, safe, and it stops
   other sessions from redoing work.
2. **Fuzz triage (0.8):** the 2027-01-01 ASan double-free and the tags-off crash seed 208190002172.
   Runtime triage was worker 2's area; check it is still unclaimed.
3. **3.1 compiler half:** emit `nova_rt_str_index` for typed `s[i]` so `oob_string_index` passes.
   Assigned to worker 4 on 2026-12-21 but no branch holds it. Small and self-contained.
4. **4.5 compiler half** (scope-exit drop for escaping locals, row `cycle_pairs_memory`) and
   **5.5 compiler half** (emit `send_move` only for fresh unescaped locals, row
   `send_move_borrowed`): both listed as free by worker 2. Both touch escape code that b-int
   rewrites, so start them **after b-int lands**.
5. **C.5 row:** ask the owner what replaces the B.4 dependency.
6. **Not yet, and why:** 2.7, A.2, A.4, A.6, C.2, C.4, D.4 all wait on Phase 2, 4 or 5 landing;
   E.1 Sigstore signing waits on the owner's call about a package registry.

**For the owner (only the owner can do these):** merge b-int once it has merged master again and CI
is green; decide whether the stale and dropped branches in section 3 can be deleted, which turns the
Integration check green again; ask Account B to push `claude/b-next`.
