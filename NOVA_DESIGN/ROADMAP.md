<!-- ROADMAP.md: the owner's roadmap, exported from the Claude Doc "NOVA roadmap" on 2026-12-13
     (rev 39) so every session, including Claude Code sessions without Docs access, can read it.
     The Doc is the source for the plan's wording. Status marks in front of each item:
       [x] done (landed and gated)   [~] in progress or pushed as WIP   [ ] not started
     They are updated in the same commit as the work. The live per-item tracker, with dates,
     commits, numbers and open findings, is NOVA_DESIGN/EXECUTION_STATE.md; if the two ever
     disagree, EXECUTION_STATE.md wins and this file is corrected.
     Not in the Doc but added by the owner on 2026-12-13: item 0.0, Windows built from source in
     CI ([x], see EXECUTION_STATE.md), and the faster test loop (tools/nova_sweep.py, [x]). -->

# NOVA roadmap: competing with C, Rust, Go, Java, JS and Python

Dec 13, 2026 · the project owner

## NOVA's mission

One language you write once and never rewrite: simple like Python, safe like Rust, fast like C, and secure and trustworthy by default. Today teams write in Python because it is easy, hit a wall on speed or memory, and rewrite the slow parts in Rust or C++. That is two languages, two skill sets and two sets of bugs. NOVA's job is to remove that rewrite step.

**How the mission is measured.** Once Phases 1 to 4 land, a CI gate runs a fixed set of NOVA programs written with no annotations. The mission is met only when those same programs show 0 memory errors and 0 null errors under the sanitizers and the fuzzers, and run within 1.2 times of the equivalent C.

**Being honest about it:** Mojo is pursuing a similar goal, and no language has yet proven the full combination of ease, safety and C speed at scale. <!-- perf-target --> So the gate decides whether NOVA has done it, not the claim.

## The plan in brief

The plan is eight phases that aim to bring NOVA within 1.2 times of C on every benchmark we measure, without giving up anything it has today. Each phase ends at a CI gate with a number, so nothing is called done until a machine has measured it.

NOVA already ties C on typed integer and float code and beats every other language on string-key dictionaries. It loses, sometimes by 100 to 570 times, and sometimes prints a wrong answer, when a value's type is not known at compile time. Two unfinished choices cause almost all of it: the compiler falls back to an untyped word and guesses at run time, and errors and memory fail open. The phases close those two causes first, then catch up with Go on concurrency and with everyone on build speed and tooling.

1. **Phase 0, measure honestly:** benchmarks, a correctness suite and nightly compiler fuzzing that fail CI on a wrong answer, and memory-mode tests that really run both modes.
2. **Phase 1, finish C-01:** exact runtime tags for every untyped value, so the runtime never guesses a type again.
3. **Phase 2, one type system and monomorphization (C-23):** generic code compiled once per type, so a missing annotation no longer costs 468 times.
4. **Phase 3, fail closed:** bad index, unmatched match, division by zero and overflow stop with an error instead of printing 0, and null safety arrives in three stages.
5. **Phase 4, correct and lean memory:** no leaks, cycles collected, strings and structs near C speed, followed by an industry-level standard library. <!-- perf-target -->
6. **Phase 5, concurrency at Go's level:** work stealing, parking select, ownership-moving channels, race-free.
7. **Phase 6, fast compiles:** self-compile under 10 seconds and 1 GB, with LTO into the runtime.
8. **Phase 7, every platform and honest numbers:** Linux, macOS and Windows equal in CI, and docs that quote only measured results.

Beside the phases, five workstreams remove the drawbacks that make people choose one language over another, instead of accepting them:

- **A, memory safety without lifetimes:** Rust's guarantees with inferred ownership, Perceus reference counting and generational references, so simple code stays simple.
- **B, ecosystem from day one:** C headers imported directly, Python's AI libraries called in-process with zero-copy arrays, Rust crates through generated bindings.
- **C, AI and performance:** SIMD types, GPU kernels, shape-checked tensors and compiler autodiff.
- **D, developer experience:** errors that teach, one tool, real debugging, sub-second rebuilds.
- **E, supply-chain safety:** signed packages that must declare file, network and process access.

The safety contract below applies to every commit in every phase, so existing frameworks and the 4,473 test programs keep working throughout. The owner agreed on 13 December to build the measuring harness first (Phase 0), because every later gate depends on it. It touches no compiler code, so it can run beside the C-01 work already in progress.

The scoreboard numbers come from the measured study of 12 December 2026 (master 91f1c3b). The outlook after each phase is a target to be proven, not a result.

## NOVA syntax stays simple

Every phase and workstream in this plan has to keep NOVA as easy to write as it is today. Safety and speed come from the compiler working harder, not from the programmer writing more. A design that can't meet the five rules below is reworked before it is built.

1. **No lifetime annotations, ever.** Memory safety comes from inference, value semantics and automatic cycle collection (the memory model in Phase 4), never from lifetime markers or borrow annotations.
2. **Inference before annotations.** The compiler works out types, nullability and ownership. An annotation is needed only where inference has nothing to go on, such as a function exported to C.
3. **One way to say one thing.** One word for a missing value (`null`), one optional type (`T?`, with `Option<T>` meaning the same), one form per job. A new spelling comes in only by retiring the old one through an edition.
4. **Every new rule ships with a plain error that shows the fix.** The message points at the line, says what is wrong in everyday words and shows the corrected code. Workstream D's gate of 200 common mistakes grows with every new rule.
5. **Every design note shows the before and after code.** A design note for any language change includes the NOVA code a user writes today and the code they would write after it. If the common case gets longer, the design goes back for rework.

**Gate:** every language change adds its before and after pair to the docs and to the tests, and the independent review (check 9) rejects a design whose common case needs more code than before.

**Before and after, for the two decisions already made.** The after code is the target; today the compiler accepts the before code and the mistake shows up only at run time.

```nova
// Today: this compiles, and fails at run time when the id is missing
let user = users.get(id)
print(user.name)

// After Phase 3: the same lines, and the compiler explains the fix
let user = users.get(id)        // inferred: User?
print(user.name)                // error: user can be null here
                                // fix: check it, or write user?.name ?? "unknown"
if user != null
    print(user.name)            // fine: user is a User inside the check
```

```nova
// Before and after Phase 4: the same code, with no lifetimes, Rc or weak
type Node
    value: int
    next: Node?

let a = Node(1, null)
let b = Node(2, a)
a.next = b                      // a cycle: freed automatically once unused
```

## Why this matters in the AI era

AI tools now write a large and growing share of new code, and people often review it faster than they could write it. The hard part moves from writing code to trusting it. A language helps most when its compiler catches the mistakes that AI tools and people commonly make before the code ever runs. NOVA is positioned for that, once these phases land:

- **Exact types (Phases 1 and 2):** a wrong kind of value is a compile error, not a quiet wrong answer.
- **Null safety (Phase 3):** a missing value is caught at the line where it would have crashed.
- **Fail-closed errors (Phase 3):** `10 / 0` and overflow stop with a clear error instead of giving 0 or wrapping.
- **No leaks or data races (Phases 4 and 5):** memory and threads are safe without anyone, person or AI, writing lifetime rules.
- **Errors that show the fix (Workstream D):** a message with the corrected code lets a person or an AI tool fix it in one step.
- **Simple syntax:** less to get wrong, and easier for an AI model to write correctly from few examples.

This is a target, not a claim: today NOVA fails the five correctness checks in the scoreboard below, and these phases are what fix them. One fair way to measure it later is to give the same set of tasks to an AI tool in NOVA, Python, JavaScript and Rust, and count the programs that compile but give a wrong answer.

## Where NOVA stands today

NOVA is in the top two wherever the compiler knows the type, and near the bottom wherever it does not. Times are milliseconds, best of several runs, Linux, 4 cores, clang 18 -O2, measured 12 December 2026 on master 91f1c3b.

| Program | NOVA | C | Rust | Go | Java | JS | Python |
| --- | --- | --- | --- | --- | --- | --- | --- |
| fib(35), typed ints | 30 | 27 | 28 | 49 | 86 | 167 | 1,141 |
| Float sum, `list<float>` | 56 | 46 | 45 | 45 | 141 | 130 | 4,361 |
| Same float sum, plain `list` | 26,212 | 46 | 45 | 45 | 141 | 130 | 4,361 |
| Dict, 500k string inserts and lookups | 271 | 254 | 391 | 410 | 284 | 581 | 445 |
| String append, 50k | 1,836 (1.77 GB) | 2 | 2 | 3 | 60 | 52 | 888 |
| Structs, 20M add(P, P) | 764 (918 MB) | 14 | 14 | 15 | 250 | 139 | 4,385 |
| Generic add() with ints and floats | wrong answer | 2 | 2 | 8 | 53 | 55 | 2,264 |
| Channel, 1M messages | 411 (10 MB) |  | 77 | 73 | 378 |  |  |
| Spawn 100k tasks | 3,849 (17 MB) |  |  | 290 (257 MB) |  |  |  |

Five correctness probes all compiled and exited 0 with the wrong result: an out-of-bounds read gave 0, an unmatched int match gave "", a module global read 0 instead of 42, `10 / 0` gave 0, and `2^62 * 2` wrapped. Self-compile takes 45.4 s and 9.6 GB plus about 31 s of clang, and `nova run` fails to link on Linux yet exits 0.

### The two root causes

1. **Unknown types fall back to an untyped word, and the runtime guesses.** Type inference knows more than the IR receives (`ti_to_ir_kind`, compiler line 20,225, flattens types to strings, and `ir_infer_one`, 22,535, re-derives them). A parameter becomes `any` the moment two call sites disagree (`ir_collect_param_types`, 24,487). The runtime then guesses a word's type from its address (`nova_mem_find_tag`, runtime 1,756) because exact tags (C-01) are still switched off.
2. **Errors and memory fail open.** Bad index, unmatched match and division by zero give 0 and keep running. Reference counts are wrong on append, `dict_set` and `field_set`, there is no automatic cycle collection, and four thread-starting builtins do not mark the program multithreaded.

### Work already in progress

C-01 gap 2 milestone 2 is being built on branch `claude/c01-gap2-untag-pass` (head 8fcc13e, 12 December 21:29 UTC) under decision T, typed int writes. Gap 3 (ints of 2^62 and up) and module-variable phase A (a compile error instead of a silent 0) are pushed as WIP. Later work, sections 8.15 to 8.21, is saved as an unpushed patch because a fourth independent review rejected its null edge. A separate thread is now making true and false tagged values (sections 8.21 and 8.22). Phase 1 below starts from that state.

## The safety contract: nothing breaks, nothing gets slower, no work is disturbed

Every commit in every phase passes all ten checks below before it can merge, so no feature is bought by losing another. A commit that misses one is pushed as `WIP:` with the missing check named, never as done.

| # | Check | How it is proven | Pass mark |
| --- | --- | --- | --- |
| 1 | Self-compile fixpoint | gen5 == gen6 (Linux: g2 == g3), byte-identical | sha256 equal |
| 2 | Gate-off identical | New behaviour sits behind a flag; with the flag off, IR is compared on every test program | Byte-identical on all 4,473 programs |
| 3 | Gate-on differential | Every program run with the flag on and off; each changed output is labelled fixed or broken | 0 broken; every fixed one listed |
| 4 | Both memory modes | Regression run with FULLRC on and with `NOVA_NO_FULLRC=1` (the real switch, see Phase 0) | All pass in both |
| 5 | Sanitizers | ASan and UBSan on touched paths and the goldens; LSan added in Phase 4, TSan in Phase 5 | 0 reports |
| 6 | Speed and memory | Bench gate, best of 5 runs, against the last merged baseline | No benchmark over 3% slower or 10% more peak memory <!-- perf-target --> |
| 7 | Frameworks | 794 stdlib KATs, Forge KATs and the 131 PRISM KATs | All pass; PRISM KATs move into CI in Phase 0 |
| 8 | Proof of the change | A golden test that fails on the old compiler and passes on the new one | Old fails, new passes |
| 9 | Independent review | An adversarial reviewer for every compiler, runtime or type-system change | Review passed and recorded |
| 10 | Docs in the same commit | `EXECUTION_STATE.md`, the `COORDINATION.md` handoff entry, the design-doc section, and any high-level doc whose numbers or description changed (README, `CODEBASE_MAP.md`, the study's scoreboard) | Reviewer checks the docs match the code |

A trade-off is allowed only when a check would fail for a reason the owner accepts in writing, and the commit names the benchmark and the cost. Check 6 has noise of a few percent between runs, so a failure is rerun once before it counts.

### How every change can be rolled back

1. **One flag per feature, on both sides.** A compiler environment flag plus a runtime `#define` written with `#ifndef`, so a build can pass `-D` to change it. (`NOVA_TAGS_ACTIVE` today is a hard `#define 0` that `-D` cannot change; Phase 0 fixes that.)
2. **Flip in one commit.** A flag goes from off to on in a single commit after its gates pass, so reverting that commit restores the old behaviour exactly.
3. **Delete the old path late.** The old path is removed only after the flag has stayed on through the next phase's gates with no regressions.
4. **Keep a known-good seed.** The last trusted compiler seed for each platform is tagged before a flag flips, so bootstrap can always restart from it.
5. **Branch per unit, owner merges.** Code lives on `claude/<task>` branches; merging to master stays the owner's call.

### How we work without disturbing other work

Several sessions change the compiler at the same time (today a separate thread is changing it on `claude/c01-gap2-untag-pass`). These rules keep one change from breaking another, and say exactly what happens when something breaks anyway.

- **Every gate runs everything.** The Forge KATs, the 131 PRISM KATs, the 794 stdlib KATs and all 4,473 test programs run in every gate, not only the tests near the change.
- **Flags start off.** New behaviour ships behind a flag that is off by default, and turns on only in the one commit after all ten checks pass.
- **Language changes come through editions with a fixer.** Old code keeps compiling in its edition, and `nova fix` rewrites it for the new one. The fixer runs over the whole stdlib and every test program before an edition ships.
- **Claim before you touch.** Each session claims its files in `COORDINATION.md` before editing, one owner per file at a time. A session that needs a file someone else owns writes its change as a separate patch and hands it to the owner.
- **Rebase and rerun.** Before merge, a branch is rebased on the latest master and the full gates run again, so two changes that each passed alone are proven to pass together.

#### When something breaks: the disturbance protocol

1. **Stop.** The session that sees the break stops merging and records it in `COORDINATION.md`, naming the commit, the failing program and the gate.
2. **Reproduce it as a permanent test.** The smallest program that shows the break (shrunk with C-Reduce where it helps) becomes a golden test, so the same break can never come back unseen.
3. **Fix the root cause.** The fix goes where the bug is. A special case that only hides the symptom is rejected in review.
4. **Rerun the full gates.** All ten checks, both memory modes, every framework and every test program.
5. **Record it.** The break, its cause, the fix and the new test go in `COORDINATION.md` and in the commit message.
6. **Roll back if the fix isn't ready.** Turn the feature's flag off, revert its one flip commit, or restart from the tagged known-good seed, so master is never left broken while the fix is worked on.

## The phases

Each phase lists its work items with the file and function to change, what each item waits on, the gate that proves the phase done, and how its risks are contained. Line numbers are for `nova_compiler.nova` and `nova_runtime.c` at master; they drift on the branch, so each item names the function too.

&#91;embedded content: phase order · 8 phases and what each waits on\]

Phase 1 is the hinge: monomorphization, fail-closed errors, exact reference counts and LTO all need exact tags first. Phase 2 also feeds per-module compilation in Phase 6, and Phase 0's gates guard every phase after it.

### Phase 0: measure honestly

**Work order (owner, 2026-12-14):** finish Phase 0 completely (every item, including 0.8 fuzzing and the
0.3 suite's missing harnesses, and its gate) before starting any other phase; then go strictly phase by
phase in roadmap order, finishing each phase's gate before the next. One exception: a newly found bug
that gives wrong answers is fixed right away, whatever phase it belongs to.

Phase 0 makes CI able to fail on a wrong answer or a slowdown, which every later gate relies on. It changes scripts and CI only, so it can run beside the C-01 work.

| Item | Where | Waits on |
| --- | --- | --- |
| [x] 0.1 Bench gate fails on a wrong checksum or a 0 ms result (matmul\_64 shows 0 ms in all 144 runs and passes) (done 2026-12-13: `bench/bench_gate.py`, `bench/expected.txt`, CI step in `windows-source.yml`; slowdown half: `bench/instr_gate.py` fails above 1.10x the previous commit's valgrind instruction count, CI step "Slowdown gate") | `bench/` harness, `history.jsonl` | Nothing |
| [x] 0.2 The 9 study benchmarks, run against C, Rust and Go on the same CI machine (2026-12-14: `ci_bench.py` + job `cross-language-bench`; first green run 49150597652, its job summary is the citable table; 2026-12-29, worker 4: every benchmark in the repo against C on master and on Account B's branch, in `NOVA_DESIGN/nova_vs_languages_bench/RESULTS_2026_12_29.md`) | `NOVA_DESIGN/nova_vs_languages_bench/` as a CI job | 0.1 |
| [x] 0.3 Correctness suite: the 5 probes, the generic `add()` program, and one KAT per bug in the study's bug table, each marked expected-fail until fixed (2026-12-14: 66 cases (9 added by the 0.8 fuzzer and its follow-ups) in `test_programs/correctness/`, CI step in both modes; the 5 study bugs that need a tool now have rows, with ThreadSanitizer, ASan, a failing-OS-random shim and a local TLS server; first green CI run 49162817034, 2026-12-14) | `test_programs/`, KAT manifest | Nothing |
| [x] 0.4 Two-mode regression really runs two modes: scripts set `NOVA_T8_FULLRC`, which nothing reads; switch them to `NOVA_NO_FULLRC=1` (2026-12-14: the compiler's .ll cache is now keyed on every flag that changes the .ll, checked by `tools/check_cache_key.py` in CI; the last 12 old gate scripts that still set the dead variable now use `NOVA_NO_FULLRC=1`, and `NOVA_COMMANDS.md` no longer lists it as an open defect; tick with 0.6 on the first green run) | `_run_final_regression.ps1`, `nova_ci.ps1`, CI workflow | Nothing |
| [x] 0.5 `NOVA_TAGS_ACTIVE` becomes `#ifndef` so `-D` works | runtime line 2,095 | Nothing |
| [x] 0.6 PRISM KATs and the main `nova_ci` sub-gates run in GitHub CI on Linux (2026-12-14: all 134 Prism KATs run on Linux in both modes, `tools/run_kat_dir.py`; the 40 sub-gates are wired into a Windows job `windows-subgates`, read from nova_ci.ps1 by `_ci_subgates.ps1`; tick after its first green run) | `.github/workflows/cross-platform.yml` | 0.4 |
| [x] 0.7 Failed link exits non-zero; `nova run` finds the runtime on Linux (done 2026-12-13; CI step in `windows-source.yml`) | `nova_link` (31,862), `compiler_main` (36,326) | Nothing |

**Gate:** a planted wrong checksum and a planted 10% slowdown each turn CI red; the non-FULLRC mode shows up in the regression log; the correctness suite runs on every push with its expected-fail list. (2026-12-14: checked on every push by `bench/gate_selftest.py`, CI step "Phase 0 gate self-test". **Met** on CI run 49167969206 (1ca3f8d5, all jobs green): the planted wrong checksum failed the bench gate, the planted +15% runtime failed the slowdown gate at ratio 1.150, both controls passed; both memory modes in every gate's log; the correctness suite ran with its expected-fail rows. Phase 0 now waits only on 0.8's week of nightly runs, which run from master since the owner's merge on 2026-12-14 (246a4f3f).)

**Risks:** the real non-FULLRC run may expose failures hidden today. Contain them by recording each as expected-fail with an issue, not by blocking Phase 1. CI time grows; shard the bench job and run the full cross-language comparison nightly, the NOVA-only bench on every push.

#### Item 0.8: compiler fuzzing, every night

Status (2026-12-14): [~] design committed ([`FUZZ_0_8_DESIGN.md`](FUZZ_0_8_DESIGN.md)); `tools/fuzz/`
(generator that is also the oracle, six-build runner, AST shrinker, ASan mutation mode) and
`.github/workflows/fuzz-nightly.yml` landed. First local runs: 2,575 generated programs with every
tags-off build right (tags-on differs, as Phase 1 expects; shrunk to `list_reduce`, whose odd seed read as a tag: fixed 2026-12-14, C01 §8.23); mutation
found a wrong-answer bug (code after `break`/`continue`/`return` ran on the other path), fixed the same
day, and a duplicate-extern crash, filed. Capping the fuzzer's children (a runaway mutant shut a CI
runner down) found two more, both fixed the same day: every program crashed under an address-space
cap (fixed 16 GiB reservation; now it halves until accepted), and `range(n)` above 100 million came
back empty, so such loops silently ran zero times (now a clear error when it cannot fit; `range_step`
is exact at the int64 limits). The next smoke run found a parser loop that ran until memory ran out
on a malformed constructor pattern; fixed, and syntax errors are now capped at 100. Tick after a week
of nightly runs meets the gate.

Fuzzing finds the miscompiles that hand-written tests miss, which is why it goes first: it protects every later phase. It runs as a nightly CI job and never blocks a commit by itself; what it finds becomes a permanent test that does.

1. **Random program generator:** writes valid NOVA programs that print a checksum of every value they compute, the method Csmith uses on C compilers (Yang et al., PLDI 2011).
2. **Differential runs:** each program is built with tags off and on, by the previous and the new compiler, and at -O0 and -O2; any two checksums that differ point to a bug.
3. **Mutation of real tests:** small random edits to the existing test programs (4,477 at last count), run under AddressSanitizer to catch crashes and memory errors.
4. **Shrink and keep:** each failure is reduced automatically to the smallest program that still fails (the C-Reduce approach, Regehr et al., PLDI 2012) and added as a regression test with its expected checksum.
5. **Nightly in CI,** with the night's new failures listed in the handoff log.

**Gate:** 1 million generated programs a week run with 0 unexplained checksum differences between the six builds; mutation runs report 0 crashes that are not already filed; every reduced failure is under 50 lines and in the suite within one working session of being found.

### Phase 1: finish C-01, exact tags everywhere

Phase 1 ends type guessing: every value in an `any` slot carries an exact tag, both gates flip on together, and the address sniffers leave the hot paths. It continues on `claude/c01-gap2-untag-pass` under decision T.

| Item | Where | Waits on |
| --- | --- | --- |
| [x] 1.1 Land the true/false work now in progress (C01 sections 8.21 and 8.22) (2026-12-14: reviewed twice plus a re-review; CI full regression both modes and nova_ci sub-gates green on a3529a4e, run 49177664329) | other thread, same branch | Done |
| [x] 1.2 Re-review and land the saved sections 8.15 to 8.21; fix the null edge the fourth review rejected (2026-12-14: landed with 1.1, same evidence) | `wip_c01_8_21/wip36.patch` | 1.1 |
| [x] 1.3 Container egress: int list items, struct fields and dict values read back typed, not as `any` (2026-12-14: on the way, builtins whose parameter is a bare type variable now get tagged ints, and ten value searches compare like `==`, C01 §8.23; struct int fields print right in JSON, and four more type-variable positions are tagged, §8.24; the `x else d` default and fields read through `?.` are right, §8.25; a crash reports 1 to its monitor, §8.26; a computed float with its low bit set stays a float, §8.27; a plain number beside a shared value in a compare or min/max stays exact, §8.28; `~x` is typed int and decodes a shared operand, §8.29; `abs` of a typed int is a plain int op, §8.30; `call_by_name` passes and returns values in the form each side reads, §8.31; eight list and dict builtins decode tagged elements, §8.32; an imported function whose returns differ in kind returns one form, §8.33; dyn dispatch, dict-literal keys, imported externs, field reads, asserts, floats, bytes, sized conversions, generators and rtti show, §8.34-8.39; list_remove, Result bools, int-first dynamic returns, is_null, div/mod edges, ptr_read, try_send, §8.40-8.42; a boxed false is falsy, §8.43) | `ir_infer_one` (22,535), list and dict readers | 1.2 |
| [x] 1.4 (2026-12-21: on master since 8ac253b3) Runtime higher-order egress: `map`, `filter`, `reduce` and friends hand closures decoded values (2026-12-14: done, C01 §8.44, waits on CI) | `nova_rt_list_map` (6,165) and siblings | 1.3 |
| [x] 1.5 (2026-12-21: on master since 8ac253b3) Remaining consumer edges, starting with builtins that take a raw int position (2026-12-14: done, C01 §8.47-8.49, waits on CI) | gap 2 edge list | 1.3 |
| [x] 1.6 (2026-12-21: on master since 8ac253b3) Module variables phase B and C (real storage), using write rule option 1 as the owner decided (2026-12-14: phase B done, C01 §8.45; phase C done with first-use setup, C01 §8.50; waits on CI) | `MODULE_STORAGE_2026_12_13.md` | 1.2 |
| [x] 1.7 (2026-12-21: on master since 8ac253b3) New runtime symbols added to the wasm runtime (wasm links with `--allow-undefined`, so a missing one silently returns 0) (2026-12-14: done, C01 §8.46, checked in CI by tools/check_wasm_symbols.py; waits on CI) | `nova_runtime_wasm.c` | 1.4 |
| [~] 1.8 (2026-12-21: done on `claude/c01-gap2-untag-pass` (C01 §8.74), not yet on master) Flip `NOVA_EMIT_TAGS` and `NOVA_TAGS_ACTIVE` together | `nova_emit_tags_active` (23,634), runtime 2,095 | 1.1 to 1.7 |
| [~] 1.9 (2026-12-21: done on `claude/c01-gap2-untag-pass` (C01 §8.79), not yet on master) Remove `nova_mem_find_tag` and `nova_is_readable_str` from every typed path; keep them only for foreign pointers | `nova_rc_inc` (16,887), `nova_rc_is_managed` (16,864) | 1.8 plus one phase |

**Gate:** gate-on output equals the correct output on all 4,473 programs (the September trial passed 81 of 135); every C-01 golden passes in both modes; a runtime counter shows 0 calls to `nova_mem_find_tag` from code whose types are known; no benchmark slower than today.

**Risks:** int decode is not idempotent (a raw odd int looks like a tagged one), so a double decode corrupts values. Contain it with the gap 2 rule, untag only a register proven `any`, and an assertion build that checks tags on every decode. Reads and writes of one edge must change together (fixing reads alone broke `_bresenham_test` and `kvstorex`). Two sessions share the branch, so every unit claims its row in `COORDINATION.md` first.

### Phase 2: one type system and monomorphization (C-23)

Phase 2 makes `any` rare and explicit: inference results reach the IR intact, and a generic function is compiled once per type it is called with. This is the phase that closes the 468-times gap and the wrong-answer `add()`.

| Item | Where | Waits on |
| --- | --- | --- |
| [~] 2.1 (2026-12-21: first slice done on `claude/c01-gap2-untag-pass` (§8.82, §8.85); numeric kinds (2.1b) open) Carry HM types into the IR as structured types, not strings | `ti_to_ir_kind` (20,225), `IrType` | Phase 1 |
| [~] 2.2 (2026-12-21: done on `claude/c01-gap2-untag-pass` (§8.82), not yet on master) Return type from every `return`, not the first; fixpoint runs to convergence with a bound and a warning instead of a 3-pass cap | `ir_analyze_return_type` (24,302), line 24,353 | 2.1 |
| [~] 2.3 (2026-12-21: done on `claude/b-wip-mono2` (§8.84), waits on the branch merge) Monomorphize: clone a function per call-site type set instead of collapsing to `any`; use the recorded `cs_hist` | `ir_collect_param_types` (24,487), lines 24,662 to 24,702 | 2.1 |
| [ ] 2.4 Generic structs specialised, not erased; fix the `Option<T>` annotation bug | `ti_ann_to_type_g` (18,162), line 18,213 | 2.3 |
| [~] 2.5 (2026-12-21: done on `claude/c01-gap2-untag-pass` (§8.81), not yet on master) Typed integer `/` and `%` inline, not runtime calls | `ire_emit_inst` (25,463) | 2.1 |
| [ ] 2.6 Any remaining fallback to `any` is warning W-ANY naming the line; CI tracks the count | `ti_warn_full` (16,134) | 2.3 |
| [ ] 2.7 Retire the second inference pass where 2.1 makes it redundant | `ir_infer_one` (22,535) | 2.1 to 2.3 |
| [~] 2.8 (2026-12-21: done on `claude/c01-gap2-untag-pass` (§8.81), not yet on master) `for` over `range(n)`, `a..b` or `range_step` lowers to a counted loop with no list (today it allocates 8 bytes per element first, so a loop of 1 billion needs 8 GB, and one too big for memory stops with an error; found by 0.8, 2026-12-14) | `ir_lower_stmt` for-loop path (14,334), `nova_rt_range` | 2.1 |

**Gate:** all 9 benchmarks within 1.2 times of C with and without parameter annotations; generic `add()` prints 199999990000000; the W-ANY count never grows; binary size of the compiler and test programs within 1.3 times of today.

**Risks:** cloning can blow up code size and compile time. Contain it with a clone limit per function (beyond it, fall back to tagged `any` with a warning) and the size gate. Type errors may surface in code that compiled before; run the gate-on differential and treat each new error as a finding to review, not a silent change. Monomorphization feeds C-21 per-module compilation later, so clones are keyed by module and type set from the start.

### Phase 3: fail closed

Phase 3 turns every silent 0 into a compile error or a clear runtime error, so NOVA is never the one language that prints a wrong number. Most items are independent of Phase 2 and can start as soon as Phase 1's tags are on.

| Item | Where | Waits on |
| --- | --- | --- |
| [~] 3.1 Out-of-bounds read or write stops with an error and the index (2026-12-21, Worker 2: runtime half done: every `[]` miss on list, string, bytes and typed array stops with "<kind> index I out of range for length N"; getters keep 0/""; rows probe_oob and oob_*; destructure and for-in over a shrunk list stop too. Compiler half: typed string `s[i]` must call `nova_rt_str_index` (row oob_string_index xfail); typed float-list reads already fall back; worker 4) | `nova_rt_list_get` (3,896), `nova_rt_list_set` (3,917), typed list paths | Phase 1 |
| [ ] 3.2 Unmatched match is fatal by default; exhaustiveness covers ints, strings and nested enums; a bare `const` pattern compares instead of binding | `nova_rt_match_fail` (407), `ti_check_exhaustive` (20,160), `parse_pattern` (2,107) | Nothing |
| [~] 3.3 Division and modulo by zero stop with an error (2026-12-21, worker 4, compiler side: a typed int `/` or `%` with a zero divisor stops with "division by zero in f, line N: a / 0"; full sweep, one program changed, `c01_p28_golden`, whose two checks asserted the old x/0 == 0; the runtime half, worker 2, 2026-12-29: the any-ABI `/` and `%` (nova_rt_div/mod) and udiv/urem stop on a zero int divisor as well; div_i64/mod_i64 stay total for old seeds) | `nova_rt_div` (9,021), `nova_rt_div_i64` and `mod_i64` | Nothing |
| [~] 3.4 Integer overflow checked by default with explicit `wrapping_*` operations as the opt-out; range analysis removes checks it can prove safe (2026-12-21, worker 4: on by default for typed `int` +, -, *, ** and unary -, with a message naming the function, line and operands; `wrapping_add/sub/mul/pow`; the standard library and Forge moved to them; a range proof keeps `f(n-a) + f(n-b)` recursion at full speed, all 6 benchmarks within 1.1%; default is the coordinator's decision, the owner can override; shifts still open) | `nova_rt_checked_*` (26,839), `ire_emit_inst`, a new range pass in `ir_optimize` (22,432) | Phase 1 (63-bit tagged ints) |
| [x] 3.5 `@comptime` unknown name is an error, not 0 and a deleted function (2026-12-14: `@comptime` runs on the fail-closed `const` engine; an unevaluable call is E1323 with the reason; tail expressions and if/else values fold) | `_ct_eval_expr` (5,332), line 5,339 | Nothing |
| [x] 3.6 Unknown struct field is an error, not slot 0 (2026-12-14: through an untyped receiver, a field name no type declares is E1007; a name only other types declare is a run-time type check that panics; typed receivers already were) | line 13,538 | Nothing |
| [x] 3.7 `??` and `?.` evaluate their left side once; defers run once at `break`; parse errors in imports are reported (2026-12-14: `??`/`?.` lower to one match; defer is a by-value closure on the task defer stack, run once per registration at function exit and on panic; `some(x) =>` / `none =>` patterns are errors; import parse errors were already reported) | lines 1,219 to 1,227, 14,684, 3,753 | Nothing |
| [x] 3.8 Correct LLVM attributes: `list_get` is not `readonly`, math functions are not `readnone` (2026-12-14: 18 writers lost `readonly`, 41 box readers went `readnone` to `readonly`, `tools/check_ir_attrs.py` gates every one against clang's inference; 66 unproved ones listed with reasons in `tools/ir_attrs_debt.txt`) | runtime `declare` table, lines 28,267 and 28,305 | Nothing |
| [x] 3.9 The 9 crashing higher-order builtins call closures properly; `dict_clear`, `flatten`, `format` fixed (2026-12-13: 14 builtins fixed through `nova_clo1`/`nova_clo2`, plus `dict_clear`, `flatten_all/once`, `format`, and the TOML section buffer; correctness rows flipped to pass) (done 2026-12-21, Worker 2: all 78 runtime builtins with a closure parameter audited, none casts the record or skips `nova_cb_truth`/`nova_cb_key`/deopt; new rows `hof_all_builtins` (72 builtins, capturing closures), `hof_typed_elems`, `flatten_kinds`, `format_long`, `format_specs_more`, `toml_long_line`; fixed `format`/interpolation specs cutting values at 255 bytes, output at 8,191 and specs at 511, a read past the buffer for long float precision, and TOML lines over 1,023 bytes read as two; FIXPOINT OK, suite 111 rows PASS 101 XFAIL 10 in plain, `NOVA_NO_FULLRC=1` and `NOVA_EMIT_TAGS=1`, nearest-programs sweep of 1,379 programs clean (two transient compile kills re-ran SAME; `_scale35k` tags-on hangs on master too), Prism KATs 134/134 in both memory modes; still open: a missing `format` argument prints 0, not an error) | runtime 4,709 to 5,747, 4,893, 35,064, 35,634 | Phase 1 |
| [~] 3.10 (2026-12-21: done on `claude/c01-gap2-untag-pass` (§8.86), not yet on master) A function that returns a value on some paths but can reach its end without one is a compile error, not a silent 0 (found 2026-12-14 by the 0.8 mutation fuzzer; the runtime half, a named panic instead of a NULL read in the 7 extracting Result accessors and a false answer from the 4 read-only predicates, landed the same day) | type checker: no all-paths-return check exists (only `_fn_all_paths_return_struct` for one optimisation) | Nothing |

**Gate:** the correctness suite from Phase 0 is 100% green with no expected-fail entries left; every program whose output changes is listed and shown to have been wrong before; checks cost at most 3% on the bench (the contract), with range analysis carrying the hot loops.

**Risks:** strict errors will reject or stop programs that ran before. Contain it with a one-phase migration flag (`NOVA_FAIL_OPEN=1` restores old behaviour), a list of every affected test program with its fix, and the PRISM and Forge KATs as the frameworks' safety net. Overflow checks can cost more than 3% in tight loops; if range analysis cannot bring them under, the owner decides between Rust's model (checked in debug, wrapping in release) and keeping checks on.

#### Null safety in three stages (decided 13 December)

The owner settled this design on 13 December. It follows the route Dart and C# used to add null safety to large existing codebases without breaking them.

**How NOVA handles null today** (compiler on branch `claude/c01-gap2-untag-pass`): the `null` literal is typed as `any` in `ti_infer_expr_inner`, and gradual typing lets `any` unify with every type, so a null can reach an int, string or struct slot with no warning. The `T?` sugar is already a real optional (`nt_sum(T, unit)` in `ti_ann_to_type_g`), so `some`, `none` and `match` check against it. But `Option<T>` written with a type argument resolves to plain `T` in the same function (the bug the study lists at line 18,213), so its `none` case is not tracked. The runtime has one null singleton beside true and false.

**The rules:**

1. **Non-null by default:** `int`, `str`, lists, dicts and structs can never hold null; only `T?` can, and a struct's fields are all set when it is built.
2. **One concept:** `Option<T>` is exactly `T?`, so there is one way to say "maybe missing".
3. **Smart checks, as in Kotlin:** after `if x != null` (or a `match` on it) the compiler knows `x` is present, with no extra syntax.
4. **Short operators:** `x?.name` gives null when `x` is null, `x ?? fallback` supplies a value, and `x!` means "I am sure".
5. **Outside data is `T?`:** anything from C, Python or JSON counts as possibly null until checked, so foreign code cannot slip a null in.
6. **`dict.get` returns `T?`,** so a missing key has to be handled.

**Decision on `x!`: kept, never silent.** A wrong `x!` stops with a clear error naming the source line; a lint lists every use; and a per-project strict setting turns every `x!` into a compile error for safety-critical code. Banning it would push people to write `x ?? 0`, which brings back exactly the silent wrong values NOVA is removing. Rust (`unwrap`), Swift (`!`) and Kotlin (`!!`) all keep an equivalent.

**Gate for the rules:** a wrong `x!` in the null-safety suite stops with its file and line; the lint's count is reported in CI; with the strict setting on, every `x!` in the suite is a compile error.

| Stage | What happens | Gate |
| --- | --- | --- |
| 0. Prepare | `null` gets its own type instead of `any`; `Option<T>` becomes the same optional as `T?` | Gate-off identical IR on every test program |
| 1. Warnings only | Flow analysis tracks where a value can be null, narrows after `if x != null`, `?.`, `??` and `match`, and warns; every program still compiles and runs exactly as today | 0 programs change output or stop compiling; warning counts recorded for the test programs, std, Forge and PRISM |
| 2. Automatic fixer | `nova fix --null` rewrites code to mark what can be null (`T?`), so nobody edits thousands of lines by hand | Output identical on every rewritten program; 0 null warnings left in rewritten code |
| 3. New edition | Projects that declare the new edition get null errors at compile time; code on the old edition compiles unchanged | A null-safety suite of at least 40 programs rejected in the new edition; old-edition IR byte-identical |

**Cost:** an optional pointer can use the null value itself as its "none" (the niche layout Rust and Swift use), so `T?` of a heap type costs no extra memory or time; this is a target to measure.

**Decision on the word (13 December): `null`.** `null` is the one word for a missing value in every edition, and `none` is not added as a second spelling: one concept, one word. The fixer marks a value `T?` wherever it can be `null`, and values from C and Python arrive as `T?` until checked.

**Sources:** Dart's sound null safety and its migration tool (Dart 2.12, 2021), C# 8 nullable reference types (warnings first, 2019), and the optional types of Kotlin and Swift.

### Phase 4: correct and lean memory

Phase 4 makes reference counts exact, collects cycles automatically and stops the leaks that make strings and structs use gigabytes. It relies on Phase 1, because `nova_rc_inc` today runs the type guesser on every call.

| Item | Where | Waits on |
| --- | --- | --- |
| [~] 4.1 Append and `dict_set` stop adding a count to fresh objects that already have one (2026-12-21, Worker 2: runtime half done: 164 fresh-value stores in 98 builtins hand over their count; new `nova_rt_list_append_owned`, `nova_rt_dict_set_owned(_kv)`; row fresh_parts_memory. Waits on the compiler emitting the owned entry points: row push_fresh_list_memory xfail; spec in COORDINATION 2026-12-21 Worker 2 entry) | `nova_rt_list_append` (3,688), `nova_rt_dict_set` (6,443) | Phase 1 |
| [~] 4.2 `field_set` releases the old value (2026-12-29, Worker 2: runtime half in the combined batch: `nova_rt_field_set_owned`/`_by_name_owned` release the old value once; compiler emission is worker 3's; row field_set_loop_memory xfail) | `field_set` emission in `ire_emit_inst` | Phase 1 |
| [~] 4.3 String append reuses the buffer when the count is 1 (amortised growth, as Python, Rust and Go do); intermediates are freed (2026-12-21, Worker 2: runtime half done: `nova_rt_str_append_owned` grows in place at count 1, geometric otherwise (1M appends 44 ms, 11 MB). Waits on the compiler emitting it for `s = s + e`: row str_append_loop_memory xfail) | `nova_rt_str_concat` (4,188), `nova_fat_str_concat` (3,248) | 4.1 |
| [ ] 4.4 Sound escape analysis (today only send and spawn count as escapes), then stack allocation and scalar replacement for structs that do not escape | `ir_escape_analysis` (21,564), `ir_stackable_structs` (21,820) | Phase 2 types |
| [~] 4.5 Automatic, incremental cycle collection only for types that can form cycles, safe with more than one carrier; optional \`weak\` references for experts (2026-12-29, Worker 2: runtime in the combined batch: automatic incremental trial deletion with a bounded stop-the-world, destructors once, weak refs read gone, FULL_TOTAL_RC_DESIGN.md §3.8.1; compiler half (release escaped locals, row cycle_pairs_memory xfail) is free) | `nova_cyc_analyze` (17,362), `nova_rt_cycle_collect` (17,628) | 4.1, 4.2 |
| [x] 4.6 Destructor pin value no longer equals the arena bit; `pmap` stops calling `realloc` on arena memory; arenas get bounds checks (done 2026-12-15, Worker 2: rows drop_resurrect, drop_resurrect_once, pmap_arena, arena_alloc_bounds) | runtime destructors, `pmap` (15,173), `nova_arena_bump` (26,740) | Nothing |

**Gate:** 0 leaks under LeakSanitizer and 0 errors under AddressSanitizer on the full suite; peak memory within 1.5 times of Rust on every benchmark; string append 50k within 2 times of C and the 200k run completes; structs within 2 times of C.

**Risks:** fixing counts can expose use-after-free that the leaks were hiding. Contain it with ASan on the full suite before each flip and a debug build that poisons freed blocks. A wrong escape proof would free live memory; contain it by making escape analysis conservative (anything unproven escapes) and fuzzing it with the adversary probes. Collector pauses could hurt latency, so the bench adds a pause-time measure with a budget set before the work starts.

#### The memory model (decided 13 December)

NOVA manages memory in five layers, each cheaper than the one after it, so every value gets the cheapest safe treatment and nobody writes lifetimes or frees anything by hand. The owner settled this design on 13 December; null safety (Phase 3) builds on it.

| Layer | What it does | Where it is built | Gate |
| --- | --- | --- | --- |
| 1. Correct counts | Every write to a list, dict or struct field adds and drops a reference exactly once (today some writes count twice and `field_set` never drops the old value) | Items 4.1, 4.2 | LeakSanitizer 0 leaks on the full suite; structs 20M within 2x of C <!-- perf-target --> (918 MB today) |
| 2. Compiler-placed counting (Perceus) | A value is freed at its last use, and a value with one owner is changed in place instead of copied | Items 4.3, A.2 | String append 50k within 2x of C <!-- perf-target --> (1.77 GB today); half the count operations of layer 1 removed on the Perceus benchmarks |
| 3. Stack and arena allocation | A struct that never leaves its function lives on the stack with no counting | Item 4.4 | 0 heap allocations for non-escaping structs in the struct benchmark (counted by the runtime) |
| 4. Automatic cycle collection | Only for types that can form cycles, run in small incremental steps | Item 4.5 | Cycle suite leaks 0 bytes with no `weak` written; acyclic benchmarks run 0 collector steps; each step at most 1 ms (target) |
| 5. Ownership inferred, not written | Values move between tasks instead of being copied; a cheap run-time check catches use-after-free wherever the compiler cannot prove safety | Items A.1, A.4, A.6, 5.5 | Workstream A's memory-safety suite: 0 silent failures |

**Decision on cycles: collected automatically by default.** The compiler decides from each type's structure whether it can ever reach itself through its fields; types that cannot (strings, int lists, most structs) skip the collector entirely. For types that can, the collector runs incrementally so there are no long pauses. A `weak` reference stays available as an optional tool for experts who want zero collector work on a known back-pointer, but nobody is required to use it. The reason: NOVA never leaks a cycle, which Rust (`Rc` cycles) and Swift (strong reference cycles) cannot promise, while hot code can still opt out of the cost.

**Sources:** Perceus (PLDI 2021) for layer 2; Bacon and Rajan's synchronous cycle collection for reference counting (ECOOP 2001) and CPython's generational collector for layer 4; Swift's `weak` and Rust's `Weak` for the optional opt-out.

#### Standard library to industry level (after Phase 4)

The standard library is broad but not yet hardened: `std/` holds 106 categories, 1,806 modules and about 269,000 lines, with 794 known-answer tests in the suite. Most categories hold exactly 12 modules, a sign of batch generation; five modules are duplicated inside std; and Forge's `forge_*` utilities overlap std's crypto and algorithm modules. This work starts after Phase 4 because a library built on leaking memory would have to be redone.

**Tier 1, reviewed first:** files and paths, strings and text, collections, time and dates, JSON, HTTP client and server, crypto, testing, logging, and concurrency (channels, tasks, locks). Web services and AI both depend on these.

**Rules for every module:**

1. **API review:** a short written design note, reviewed before the module is marked stable, following the style of Rust's API guidelines and Go's standard library.
2. **Docs with runnable examples:** every public function has an example that CI runs as a test.
3. **Tests in CI:** unit tests plus known-answer tests, run in both memory modes.
4. **Stable or experimental label:** stable modules keep their API until a new edition; everything not yet reviewed is labelled experimental.
5. **Fuzzed input:** every parser (JSON, HTTP, URL, dates, TOML, regex) is fuzzed nightly with the Phase 0 fuzzer, because parsers are where security bugs live.
6. **No home-made cryptography in stable:** primitives come from audited implementations through Workstream B until NOVA's own versions pass an outside review.

**Gate:** every Tier 1 module is labelled stable with its review note, a runnable example for each public function, and CI tests; each parser runs 1 hour of fuzzing a night with 0 open crashes; 0 duplicated modules between std and Forge; TLS verifies certificates by default (the study found it does not).

### Phase 5: concurrency at Go's level

Phase 5 removes the global scheduler lock, adds work stealing, makes `select` park instead of poll, and moves ownership through channels instead of deep-copying. It relies on Phase 4, because moving values safely needs correct counts.

| Item | Where | Waits on |
| --- | --- | --- |
| [x] 5.1 `async`, `pmap`, `pfilter` and `pfor` set `nova_is_multithreaded` (done 2026-12-15, Worker 2: rows pmap_race, par_builtins_race; the scheduler's own start-up flags still race in every program, see EXECUTION_STATE) | `nova_rt_async` (23,810), `pmap/pfilter/pfor` (15,173 to 15,338) | Nothing, do first |
| [~] 5.2 Work stealing between carriers; tasks may migrate only through the `park_committed` handshake (pinning was the fix for an earlier N>1 deadlock) (2026-12-21, Worker 2: done on Linux x86-64 and AArch64: idle carriers steal from a backlog; only channel/select/mailbox/yield parks with park_committed migrate; thread-locals read through `NOVA_TLS` so a moved task never writes the old carrier's (the cause of the old N>1 deadlock); 64 tasks on one carrier 6.8 s -> 2.2-3.1 s at N=4; 4000 stress runs, TSan clean. macOS x86-64/arm64 and Windows x86-64 (clang) since 2026-12-29 through per-target NOVA_TLS; the CI work-stealing check showed steals on Linux x86-64 and macOS arm64; macOS Intel and Windows not yet confirmed by that check) | green scheduler (11,475 to 13,410), run queues 11,763 to 11,990 | 5.1 |
| [x] 5.3 Replace the global `g_sched_lock` with per-carrier locks (2026-12-29, Worker 2: g_sched_lock split into injector, io, per-carrier timer and offload locks with a documented order; contended acquisitions 635 -> 10 on a spawn/channel benchmark) | scheduler, carrier loop 13,409 | 5.2 |
| [x] 5.4 `select` parks the task and is woken by the channel (2026-12-29, Worker 2: select, select_timeout, recv_timeout and `receive ... after` park and are claimed by one CAS; an idle select uses ~5 CPU ticks instead of ~150) | `nova_rt_channel_select` (10,033) | 5.3 |
| [~] 5.5 Channel send moves ownership when the move checker proves the sender gives the value up; deep copy only otherwise (2026-12-29, Worker 2: runtime half: move-send hands over only uniquely owned values, deep copy O(N); compiler must emit send_move only for fresh unescaped locals, row send_move_borrowed xfail) | `nova_rt_channel_send_move` (9,707), `nova_deep_copy_rec` (6,797), `move_check_program` (20,514) | Phase 4 |
| [~] 5.6 Decide the R-21 netpoller for Windows (IOCP) (2026-12-29, Worker 2: decided AFD poll, NOVA_DESIGN/WINDOWS_NETPOLLER_DECISION.md; opt-in `NOVA_WIN_AFD=1` with a Windows CI stage; becomes the default after two green Windows runs) | netpoller 12,405 | 5.3 |

**Gate:** 0 ThreadSanitizer reports on the concurrency tests; spawn 100k tasks within 2 times of Go's time and at or below Go's memory; channel throughput within 1.5 times of Go.

**Risks:** scheduler changes cause deadlocks that tests miss. Contain them with a stress suite run thousands of times under TSan, kill-on-timeout on every run, and keeping single-carrier mode byte-identical to today, as the runtime already does for N=1.

### Phase 6: fast compiles

Phase 6 cuts self-compile from 45.4 s and 9.6 GB to under 10 s and 1 GB, which also speeds up every later reconverge. Items 6.1 and 6.2 carry little risk and can be pulled earlier if compile time slows the other phases.

| Item | Where | Waits on |
| --- | --- | --- |
| [x] 6.0 Inference rounds stop once types settle, and each type pass re-infers only functions whose inputs changed (pulled forward 2026-12-13: self-compile 26.9 s to 21.0 s to 15.9 s, 9.78 GB to 7.09 GB to 4.88 GB, output byte-identical) | `ir_infer_rounds` | Nothing |
| [ ] 6.1 Builtin lookup by hash table instead of 1,313 string compares (measured 2026-12-13: under 1% of compile time, so low value; measured again 2026-12-21 on the self-compile: 0.05%, about 6 ms, so not done unless a later profile shows it) | `resolve_runtime_fn` (6,789 to 9,446), `ti_build_stdlib` (16,563) | Nothing |
| [x] 6.2 Remove the dead CodeGen backend (about 5,000 lines), keeping the two live tables (2026-12-29, worker 4: on master with 42c2496c; compiler output byte-identical on 46 sampled programs) | lines 6,141 to 11,129 | Nothing |
| [x] 6.3 Fix quadratic string building in the lexer and string table (2026-12-21, worker 4: `slice` no longer scans the whole source and `env()` caches each name; self-compile 22.1 s to 13.8 s, output identical; function-name membership by set, 13.2 s; the string relocation table is joined once, 12.4 s and 4.82 GB) | `tokenize_file` (294) | Nothing |
| [x] 6.4 Emit only the runtime declarations a module uses, not all 1,435 (2026-12-21, worker 4: unused `@nova_rt_*` declarations are dropped; on 1,476 test programs the IR is the old IR minus those lines, 97% fewer declarations) | declare table 28,221 to 29,863 | Nothing |
| [x] 6.5 LTO between NOVA code and the runtime, so clang can inline runtime calls (measured 2026-12-21, worker 4, ThinLTO with lld, instructions: dict_set_100k -1.4%, list_push_1m -2.6%, string_concat_10k -0.2%, fib 0%, matmul_64 +2.5%; 2026-12-29, worker 4: `nova build --release` links the runtime as bitcode with full LTO and ld.lld, list_push_1m -16%, dict_set_100k -3%, the rest within 1%; Linux, native builds) | `nova_link` (31,862) | Phase 1 (attribute contracts) |
| [~] 6.6 Per-module compilation (C-21) and an incremental LSP (2026-12-29, worker 4, back end: a module of 4 MB of IR or more builds in parallel parts kept by content hash, so the compiler builds in 33 s instead of 43 s and a code edit recompiles one part; string literals are named by content so an edit leaves the other parts unchanged. 2026-12-29, worker 4, LSP: imported modules' parses are kept between edits, only changed top-level chunks are parsed again and unchanged functions are not re-inferred; a one-line edit in the 5,235-line forge.nova answers in 85 to 95 ms, was 255, and every std, Forge and PRISM file is under 100 ms. Open: front-end per-module caching for builds) | `compile_module_ir` (31,192), `lsp_server_main` (35,301) | Phase 2 |

**Gate:** self-compile under 10 s and 1 GB; the LSP answers a one-line edit in under 100 ms; the fixpoint holds.

**Risks:** removing code the self-compile does not exercise can break user programs; the 4,473-program differential covers this. LTO can expose undefined behaviour in the runtime; UBSan runs on the LTO build before it becomes the default.

### Phase 7: every platform and honest numbers

Phase 7 makes Linux, macOS and Windows equal in CI and makes every number in the docs come from CI. Parts of it start in Phase 0 and run throughout.

| Item | Where | Waits on |
| --- | --- | --- |
| [x] 7.1 Portable process launch for `run`, `test`, `repl`, `watch`, `bench`, `debug`, `cov` (2026-12-21: `watch`, `cov` and `debug` re-run the compiler through `nova_self_cmd`/`nova_self_run_with_env`, no `cmd /c`; `tools/platform_smoke.sh` checks them in CI on Linux and macOS, and on Windows through Git Bash, non-blocking until it passes once) | `compiler_main` (36,326) | Phase 0 item 0.7 |
| [x] 7.2 Bootstrap scripts work on Linux and macOS; fresh seeds generated by CI (2026-12-21: `nova-compiler/bootstrap.sh` picks the seed for Linux x86_64/aarch64 and macOS arm64/x86_64 and proves gen5 == gen6; `tools/regen_seeds.sh`; CI jobs `fresh-seeds` and `bootstrap-fresh-seed` build the seeds from source and bootstrap from them on every POSIX runner. The stale `nova-compiler/nova/` folder that broke `bootstrap_linux.sh` is gone) | `bootstrap_linux.sh`, seeds in `compiler/` | Nothing |
| [x] 7.3 Release pipeline: add the missing `package_release.sh`, `site/install.sh` and `site/install.ps1` (2026-12-21: scripts added; release.yml's manual run builds all three bundles and each runs a program with no NOVA_* set, run 50753088317; publishing happens only on a `v*` tag, the owner's call) | `.github/workflows/release.yml` | 7.2 |
| [x] 7.4 ARM data layout, cache key that includes env flags, lockfile checked on build (2026-12-21: aarch64 triples get clang's AArch64 layouts and the two ARM seeds are regenerated; the cache key was done in 0.4; `nova build` and `nova run` refuse a package missing from disk or not matching its nova.lock hash, `nova_lock_check_build`) | `target_datalayout` (24,929), `nova_compile_file` (31,557) | Nothing |
| [x] 7.5 Docs audit: every performance claim either cites a CI run or is removed ("0.98x C", "same safety as Rust", "50 to 100x faster than Python") <!-- perf-quote --> (done 2026-12-21: `tools/check_perf_claims.py`, a step of CI job `linux-selfhosted`, finds every speed or safety comparison with another language in README, `docs/`, `site/` and `NOVA_DESIGN/` and fails one without a CI run in its paragraph; the numbers now quote CI run 49476000924) | README, `NOVA_DESIGN/` | Phase 0 item 0.2 |

**Gate:** bootstrap, `nova build` and `nova run` pass in CI on all three systems; a failed link exits non-zero; a script finds no performance claim in the docs without a CI source.

## Removing the other languages' drawbacks: five workstreams

The phases make NOVA fast and correct; these five workstreams make it the first choice by removing the drawbacks that push people to pick one language over another. Each builds on code NOVA already has, names the published work it comes from, and ends at a CI gate. Their numbers are targets from that research until NOVA's CI measures them.

| Workstream | Removes | Can start | Main dependency |
| --- | --- | --- | --- |
| A. Memory safety without lifetimes | Rust's learning curve, C's unsafety, the garbage collector pauses of Go and Java | A.1 after Phase 2 | Phases 2, 4, 5 |
| B. Ecosystem from day one | A new language's missing libraries | B.1 and B.2 now | Phase 2 for zero-copy |
| C. AI and performance | Python's speed for numeric code, the split between Python and CUDA | C.1 after Phase 2 | Phase 2, Workstream B |
| D. Developer experience | Cryptic errors, many separate tools, slow rebuilds | D.1 and D.3 now | Phase 6 for incremental builds |
| E. Supply-chain safety | Packages that can read files or use the network without saying so | E.2 now | Package manager |

### Workstream A: memory safety without lifetimes

Workstream A aims for Rust's guarantees (no use-after-free, no double free, no data race) while code reads like Python: no lifetime annotations, ownership inferred, and a checked runtime fallback wherever inference cannot prove safety. Safety comes in four layers, cheapest first, so each value gets the cheapest layer that is provably safe.

Workstream A is layer 5 of the memory model the owner settled on 13 December (see Phase 4): cycles are collected automatically, so safe NOVA code neither leaks nor needs `weak` annotations.

1. **Inferred ownership and borrowing (zero cost):** the compiler works out whether each value is owned, borrowed or shared, as in Hylo's mutable value semantics and Swift's `borrowing` and `consuming` parameters.
2. **Precise reference counting with reuse (Perceus):** shared values are counted exactly, released at their last use, and updated in place when the count is 1, as in Koka and Lean 4.
3. **Generational references (Vale):** a reference the compiler cannot prove stays valid carries a generation number, checked on use; a stale use stops with an error instead of reading freed memory.
4. **Isolation and moves for concurrency:** tasks share nothing mutable unless it is moved through a channel or held in a lock type, as in Pony's reference capabilities, Erlang's processes and Swift 6's `Sendable` checking.

| Item | Where | Waits on |
| --- | --- | --- |
| [ ] A.1 Ownership inference: a mode (owned, borrowed, shared) per value per function, from how it is used | extends `move_check_program` (20,514) and `ir_escape_summaries` (21,783) | Phase 2 |
| [ ] A.2 Perceus reference counting: increments and decrements at last use, drop specialisation, and reuse of a freed block for the next allocation of the same size | generalises FULLRC's `rc_drop_reassign` (16,957) and `rc_drop_temp` (16,979) | Phase 4, A.1 |
| [ ] A.3 Borrow errors only for real aliasing bugs, in plain words with both lines shown and a fix; code that reference counting can run safely is never rejected | `ti_error_full` (16,104) | A.1 |
| [ ] A.4 Generational references: a generation field in every heap block, checked on each use of an unproven reference; weak references become generational | allocator prefix (runtime 440 to 1,190), weak refs (26,906) | Phase 1 |
| [x] A.5 Raw pointers stay possible but only inside an explicit `unsafe` block, with a lint that lists every one (2026-12-21: the type checker already refused raw-memory builtins and extern calls outside `unsafe`; `nova lint` now lists every `unsafe` use with its line and counts them) | FFI pointer ops (27,335) | Nothing |
| [ ] A.6 Data-race freedom at compile time: sending a mutable value to another task without a move or a lock is a compile error | `move_check_program`, channel send | Phase 5 |

**Gate:** a memory-safety suite of at least 50 programs covering use-after-free, double free, dangling references, iterator invalidation, data races and out-of-bounds, where every bug is rejected at compile time or stopped with a clear error, and none runs silently. Zero lifetime annotations in std, Forge and PRISM, and at most 1 ownership annotation per 1,000 lines. On the Perceus paper's benchmarks (rbtree, deriv, nqueens, cfold), at least half the reference-count operations of Phase 4 removed and time within 1.5x of Rust. Generational checks cost at most 5% on the nine benchmarks; Vale's authors report low single-digit costs, which NOVA has not measured.

**Risks:** Perceus was proven on a functional language with immutable data; NOVA has mutation and `any`, so reuse applies only where uniqueness is proven, and `any` must be rare first (Phases 1 and 2). Ownership inference cannot prove everything: that is why the fallback is a checked runtime layer, not a compile error or an unchecked pointer. Generational references add 8 bytes to every heap block; the Phase 4 memory gate (1.5x of Rust) still applies. <!-- perf-target --> Perceus does not collect cycles, so the Phase 4 cycle collector stays.

**Sources:** Perceus (Reinking, Xie, de Moura and Leijen, PLDI 2021), Lean 4's "Counting Immutable Beans" (Ullrich and de Moura, IFL 2019), Hylo's mutable value semantics (Racordon et al., 2022), Vale's generational references (Ovadia), Pony's reference capabilities (Clebsch et al., 2015), Swift 6 strict concurrency, and Erlang's process isolation.

The honest result: no silent memory bug in safe NOVA code, zero cost where the compiler proves safety, and a small checked cost where it cannot. Rust gets the zero cost everywhere by making the programmer prove it; NOVA trades a few percent in unproven spots for not asking.

### Workstream B: ecosystem from day one

Workstream B lets NOVA use C libraries, Python's AI libraries and Rust crates directly, so it does not have to wait decades to build its own. NOVA already has the start of this: `extern` declarations, a by-value struct ABI and `@export`/`@cdecl` wrappers for calling NOVA from C.

| Item | Where | Waits on |
| --- | --- | --- |
| [~] B.1 C header import: `import c "sqlite3.h"` reads the header through clang's JSON AST dump (no libclang linked into the compiler) and generates the declarations, as Zig's `@cImport` and Swift's Clang importer do (2026-12-21: `import c "x.h" link "lib"` (or `link "x.c"`) declares the functions, enum members and integer #defines a file uses; `tokenize_nova_file`, `cimport_generate`; test `cimport_test`; CI smoke imports math.h everywhere and zlib.h where installed; sqlite3.h checked locally. Open: struct layouts and callbacks are B.2; float (32-bit) and variadic functions are skipped) | `parse_extern_decl` (2,773), `ffi_llvm_type` (2,718), `cdecl_c_type` (2,745) | Nothing |
| [~] B.2 Zero-glue calls: C structs, enums, callbacks and varargs mapped directly, typed arguments with no boxing (2026-12-28, worker 3: `import c` turns a C struct whose fields are all 8 bytes into a `@repr("C")` type, passed by value through the existing per-target ABI lowering (`byval<T>`), by pointer, and returned by value; a function-pointer parameter takes a `@cdecl` NOVA function through `fn_ptr`; `cimport_test` covers each. Structs with 1, 2 or 4-byte or float fields, and float (32-bit) parameters and results, go through a C shim that `import c` generates in `.nova-cache/` beside the source: NOVA holds the struct with 8-byte slots and the shim converts at each call; a pointer to such a struct stays a handle, since its address can matter to C. Open: varargs, arrays and nested structs as fields) | LOCK-11 by-value ABI (24,966 to 25,078) | B.1, Phase 2 |
| [dropped] B.3 Embedded CPython (dropped by the owner 2026-12-29: NOVA competes with Python and does not call it): `import py "numpy"` loads libpython at run time (like the existing OpenCL loader), converts values at the boundary, supports CPython 3.12 and newer, holds the GIL only during a call, and supports free-threaded CPython (PEP 703) where installed | runtime, beside `nova_gpu_init` (30,863) | Phase 2 |
| [dropped] B.4 Zero-copy arrays (dropped by the owner 2026-12-29: NOVA competes with Python and does not call it): typed lists, typed arrays and tensors expose the buffer protocol (PEP 3118) and DLPack, so NumPy and PyTorch read NOVA memory without copying, and the reverse | `NovaList` raw doubles (3,328), `NovaTypedArray` (3,432), tensors (21,169) | B.3 |
| [~] B.5 Rust crates: `nova add rust:<crate>` builds a C-ABI shim with cargo (cbindgen or Diplomat style) and imports it through B.1 (2026-12-29, worker 3, first slice: a crate that exports a C API is used with `import c "x.h" link "crate/Cargo.toml"` (or `@link_cargo`); `nova build` runs cargo and links the static library with Rust's system libraries, on Linux and macOS; the platform smoke checks it. Open: Windows, generating the C wrapper for a crate with only a Rust API (the regex gate), and `nova add rust:<crate>`) | package manager (32,028) | B.1 |
| [~] B.6 NOVA from Python, Rust and C: a C header (the Python extension module was dropped by the owner 2026-12-29: no Python) from `@export` functions (2026-12-29, worker 3: `nova header <file.nova>` writes the C header for `@export` functions (int64_t / C string word ABI, plus `nova_rt_init`) and `@cdecl` ones (exact C types, as `name__cdecl`); the platform smoke links a C program through it. Open: the Python module, which waits on B.3) | `@export` wrappers in `compile_ir_core_named` | B.3 |

**Gate:** CI imports `sqlite3.h`, `zlib.h` and libc headers with no hand-written declarations and passes their test programs. `numpy.dot` runs over a 10-million-float NOVA list with no copy (CI checks the data pointer is unchanged), and a PyTorch tensor makes a DLPack round trip. A trivial NOVA-to-Python call costs at most 2x a pybind11 call (target). A Rust crate (regex) is called from NOVA in CI on Linux, macOS and Windows.

**Risks:** libpython differs by version and platform, so a supported range is pinned and tested as a matrix. Python calls block, so they run on the runtime's existing offload pool and never stall a green-thread carrier. Values handed to Python are pinned with a reference count until Python lets go. Some C header constructs (complex macros, bitfields) will not import; each is reported, and a hand-written `extern` still works. Workstream E marks every package that uses B as high-trust, because capability checks stop at the FFI boundary.

### Workstream C: AI and performance

Workstream C lets one NOVA program hold both the model code and the fast kernels, which today takes Python plus CUDA or C++. NOVA starts with CPU tensors (multithreaded matmul), auto-vectorised float kernels and one OpenCL vector add.

| Item | Where | Waits on |
| --- | --- | --- |
| [ ] C.1 SIMD vector types such as `vec<f32, 8>` that lower to LLVM vector types, with a portable fallback, as in Rust's `std::simd`, Zig's `@Vector` and Mojo's `SIMD` | `ire_emit_inst` (25,463), `nova_rt_simd_dot` (17,068) | Phase 2 |
| [ ] C.2 GPU kernels: `@gpu fn` compiled through LLVM's existing NVPTX and AMDGPU backends first, Metal and SPIR-V after; MLIR later, as the owner decided | new emitter target beside `resolve_target` (24,910) | C.1, Phase 2 |
| [ ] C.3 Tensor shapes in the type system, so a shape mismatch is a compile error; const generics already exist | `ti_const_eval` (18,304), tensors (21,169) | Phase 2 |
| [ ] C.4 Automatic differentiation: `grad(f)` through Enzyme, which differentiates LLVM IR, the form NOVA already emits | `nova_link` (31,862) as an extra pass | Phase 2 |
| [ ] C.5 Kernel library: matmul, convolution and attention, calling cuBLAS and cuDNN (the PyTorch route was dropped by the owner 2026-12-29) until native kernels match them | std | C.2, B.4 |

**Gate:** a SIMD dot product within 1.1x of C with intrinsics. A 4096 by 4096 float32 GPU matmul within 2x of cuBLAS at first and 1.2x later (targets). Gradients of 30 test functions match finite differences to a relative error of 1e-6, with reverse mode costing at most 4x the function itself. A small MLP trains on MNIST to a set accuracy in CPU CI.

**Sources:** MLIR (Lattner et al., CGO 2021), Triton (Tillet et al., MAPL 2019), Enzyme (Moses and Churavy, NeurIPS 2020), Swift's differentiable programming design, and Mojo's SIMD and GPU model.

**Risks:** GPU CI runners cost money, so the GPU gate runs nightly on one runner. MLIR is a C++ library and NOVA's compiler is self-hosted, so it comes after the LLVM backends, as the owner decided, and only once those work. Enzyme is tied to an LLVM version, so NOVA pins one, as it already pins clang 18. GPU code needs typed values, not floats passed as 64-bit integers, so Phase 2 comes first.

### Workstream D: developer experience

Workstream D makes NOVA as pleasant as Elm's errors, Cargo's single tool and Go's fast builds. NOVA already has "did you mean" suggestions, error codes such as E1015, a `nova` command with most subcommands, DWARF variable output behind a flag, and debugger hooks in the runtime.

| Item | Where | Waits on |
| --- | --- | --- |
| [~] D.1 Errors that teach: what happened, the source line with a marker, why, and a suggested fix; `nova explain E1015` prints the long form (2026-12-28, worker 3: `nova explain` lists every code and prints a long form with a wrong/right example for each of the 35 codes the compiler prints; the platform smoke fails if a code in the source has no entry. Open: errors printed without a code, a column marker under the line, and a pointer to `nova explain` in each error, which touches `ti_error_full` and the error golden files; worker 4: carets under the name an error quotes, below the source line) | `ti_error_full` (16,104), `ti_suggest_name` (18,016) | Nothing |
| [ ] D.2 One tool: `nova new`, `build`, `run`, `test`, `fmt`, `lint`, `add`, `publish`, `doc` and `bench` behave the same on every platform | `compiler_main` (36,326) | Phase 7 item 7.1 |
| [~] D.3 Debugging: line and variable info by default at -O0, gdb and lldb pretty printers for lists, dicts and strings, and the runtime's debugger hooks wired to VS Code (2026-12-21: -O0 builds carry variable info, NOVA_DWARF_VARS=0 turns it off; `tools/debug/nova_gdb.py` and `nova_lldb.py` show lists, dicts, strings, bools, null and floats, `novap <expr>`; the VS Code extension loads the lldb printer into lldb-dap; release bundles ship `debug/`; CI checks gdb on Linux, and since 2026-12-28 lldb wherever it is installed (Linux and the macOS runners), each printing NOVA locals at a breakpoint. Open: the runtime's own `nova debug` hooks are not a DAP adapter yet; VS Code debugs through lldb-dap with the printer instead) | `NOVA_DWARF_VARS`, runtime tooling (27,437) | Nothing |
| [ ] D.4 Incremental builds: query-based compilation, as Salsa does for rust-analyzer, shared by the compiler and the LSP | per-module compilation from Phase 6 | Phase 6 |

**Gate:** 200 common-mistake programs each give the expected error code and a fix hint; every error code has an `explain` page; gdb and lldb step through a program and print locals in CI on Linux and macOS; a one-function edit in Forge rebuilds in under 1 second.

**Risks:** error quality is partly taste, so the owner reviews a sample each phase. Default debug info makes -O0 binaries larger; release builds keep it off.

### Workstream E: supply-chain safety

Workstream E makes a NOVA package unable to quietly read files, open sockets or run programs it did not declare. NOVA is well placed for this, because every builtin a program reaches goes through one lookup by name (`resolve_runtime_fn`), so the compiler can list exactly what each package touches.

| Item | Where | Waits on |
| --- | --- | --- |
| [~] E.1 Signed packages with Sigstore keyless signing; the lockfile stores hashes, checked on install and on every build (2027-01-02, Account C, `claude/c-e1-signing`, [E1_SIGNED_PACKAGES.md](E1_SIGNED_PACKAGES.md): `nova install` verifies a package's Sigstore bundle offline in NOVA (std/crypto/sigstore), pins the signer in nova.lock (identity, OIDC issuer, the repository that ran the workflow, tag or branch) or takes it from nova.toml `[signers]`, refuses another signer, a dropped signature or content nova.lock does not pin; build checks the package and bundle hashes. Open: Rekor v2 bundles (need RFC 3161 timestamps) are refused; no native `nova sign` yet, publishers sign with a standard Sigstore client; CT SCTs unchecked; trusted root pinned, no TUF refresh) | `nova_pkg_install` (33,666), lockfile | Nothing |
| [~] E.2 Declared capabilities: the manifest lists `net`, `fs`, `process`, `env` and `ffi`; the compiler computes each package's real use from the builtins it reaches and fails the build if one is undeclared (2026-12-28, worker 3: `nova caps <file>` lists each module's capabilities with the line of first use; `nova build`/`run` refuse a package under nova_packages/ that reaches a capability the project's nova.toml `[capabilities]` table does not grant it, imports included, and print the line to add; the platform smoke checks a package opening a socket. Open: the analysis reads direct builtin calls and imports, so a builtin reached only through a function value is not seen; packages vendored outside nova_packages/ are not checked; worker 4, joined: when `[capabilities]` has an entry for the program's own `[package]` name, the program's own modules may reach only that list) | `resolve_runtime_fn` (6,789) | Nothing |
| [~] E.3 A program can drop capabilities at start, as OpenBSD's `pledge` does (2026-12-28, worker 3: `drop_capabilities("net,process,fs")`, enforced by the Linux kernel so FFI code is held to it too: seccomp refuses non-local sockets (net) and exec (process), Landlock refuses file opens (fs); irreversible; returns 0 and drops nothing on an unknown name, another platform or a kernel without Landlock; the platform smoke checks exec and file opens on Linux. Open: macOS and Windows, env and ffi) | runtime `nova_rt_init` (14,510; worker 4: `pledge(["fs"])` keeps only the listed kinds and `drop_capability("net")` gives up one, checked in-process at the 65 runtime entry points on every platform, env and ffi included) | E.2 |
| [~] E.4 Reproducible builds with provenance (SLSA) (2026-12-28, worker 3: the compiler binary and user programs built in two folders are byte-identical on Linux, at -O2 and -O0, checked by the platform smoke; the release workflow attests SLSA build provenance for each archive, so `gh attestation verify <archive>` checks where it was built. Open: macOS debug maps and Windows PE timestamps) | `nova_link`, release workflow | Phase 7 |

**Gate:** a test package that opens a socket without declaring `net` fails to build; an unsigned or altered package is refused; two builds of the compiler from the same source give identical hashes.

**Sources:** Sigstore (Newman et al., CCS 2022), SLSA, Deno's permission model, and Google's Capslock for Go.

**Risks:** C, Rust and Python code reached through Workstream B is outside the analysis, so any package using it must declare `ffi` and is shown as high-trust. Signing keys rely on an outside service; packages can still be installed from a local path with a warning.

## Strengths to match and drawbacks to avoid, language by language

For every language, NOVA must match the strength people choose it for without inheriting the drawback people complain about. The last column says which phase or workstream does it. Language features are from my knowledge as of mid-2026; web search is off for this account, so the newest releases were not checked.

| Language | Strength to match | Drawback to avoid | How NOVA gets one without the other | Where |
| --- | --- | --- | --- | --- |
| C | Raw speed, tiny binaries, runs everywhere | No memory safety, undefined behaviour | Typed code measured at 1.16x to 1.50x of the fastest of C, Rust and Go (fib, `list<float>` sum, dict; CI run 49476000924, 2026-12-15); fail-closed checks removed where range analysis proves them safe; raw pointers only in `unsafe` | Phases 2, 3; A.5 |
| C++ | Zero-cost generics (templates), huge library base | Complexity, slow builds, unsafety | Monomorphization with simple syntax; C header import for its C-compatible libraries; query-based incremental builds | Phase 2; B.1; D.4 |
| Rust | Memory and race safety with no garbage collector | Lifetimes and the borrow checker are hard to learn | Ownership inferred; Perceus counting and generational references where it cannot be proven; never asks for lifetimes | Workstream A |
| Go | Simple language, fast builds, cheap goroutines, one tool | Weak abstractions, garbage-collector pauses, data races possible | Generics and monomorphization; no tracing collector (reference counting plus cycle collection); races rejected at compile time | Phases 2, 4, 5; A.6; D.2 |
| Java | Mature runtime, profiling JIT, giant ecosystem | Start-up time, memory use, garbage-collector tuning | Native binaries with no VM start-up; lean memory gate (1.5x of Rust) <!-- perf-target -->; profile-guided optimisation through clang as a later option | Phase 4; open item |
| JavaScript | Runs everywhere, fast iteration | No real types, unpredictable speed | Inferred static types; same speed every run, no warm-up; wasm target already exists | Phases 2, 7 |
| Python | Easiest to write, unmatched AI and data libraries | Slow, GIL, packaging pain | Python-like syntax at C speed <!-- perf-target -->; its own numeric, tensor and AI libraries instead of calling Python's (owner, 2026-12-29); one tool with signed packages | Phase 2; Workstream C; D.2, E.1 |
| Mojo | Python-style syntax with SIMD and GPU speed | Young, ecosystem tied to one company | Same ideas (SIMD types, GPU kernels, Python interop) in an open compiler | Workstreams B, C |
| Zig | `comptime`, direct C interop, explicit control | Manual memory management | NOVA has `@comptime`; C header import like `@cImport`; automatic memory safety on top | B.1; Workstream A |
| Swift | Automatic reference counting, value types, data-race checks | Reference-count overhead, Apple-centred | Perceus removes most counting work; equal support on Linux, macOS and Windows | A.2; Phase 7 |

Two strengths no compiler can copy: Python's and JavaScript's decades of community, and Java's long-running JIT tuning. NOVA answers the first by calling those libraries directly (Workstream B) and the second only partly (profile-guided optimisation is not yet planned).

## Honest outlook after each phase

If every gate passes, NOVA ties C, Rust and Go on speed across all nine benchmarks by the end of Phase 5, and stays ahead of Java, JavaScript and Python on all of them. Only the first row below is measured; every later row is what the phase's gate requires, and it becomes a claim only once CI has measured it.

| After | C | Rust | Go | Java | JS | Python |
| --- | --- | --- | --- | --- | --- | --- |
| Today (measured) | Ties typed code; 100 to 570x behind untyped | Wins dict 1.4x; behind untyped; no safety guarantees | Wins task memory 15x; spawn 13x and channels 5.6x behind | Ties dict and channels; structs 3x behind | Typed 5x ahead; untyped float 200x behind | Typed 38 to 78x ahead; untyped float 6x and string append 2x behind |
| Phase 1 | No more wrong answers from type guessing; untyped speed mostly unchanged | Same | Same | Same | Same | Same |
| Phase 2 | Within 1.2x on all compute rows, annotated or not | Ties compute | Ties compute | Ahead on compute | Ahead everywhere it was behind on compute | Ahead on every compute row |
| Phase 3 | Checks may cost up to 3% where C checks nothing | Ties: Rust makes the same checks | Ties on correctness | Ties on correctness | Ahead on correctness (no silent coercion) | Ahead on correctness |
| Phase 4 | Strings and structs within 2x | Memory within 1.5x; reference counting still costs some time where Rust's ownership costs none | Ahead on memory | Ahead on structs and memory | Ahead | Ahead on strings |
| Phase 5 | Not compared | Not compared | Spawn within 2x, channels within 1.5x, memory at or below | Ahead on tasks | Not compared | Ahead |
| Phase 6 | Self-compile under 10 s; not yet compared with other compilers | Not measured | Go compiles very fast; not measured | Not measured | Not measured | Not measured |

After Workstreams A to C (targets) <!-- perf-target -->: Rust-level safety in safe code without lifetime annotations, Go's data races rejected at compile time, Python's NumPy and PyTorch called with zero copies, and numeric kernels on the GPU from the same source.

### What still costs something, and how it is kept small

- **Rust, on the cost of proof, not on safety.** Once Workstream A lands, safe NOVA code has no silent memory bug or data race. Where NOVA cannot prove ownership it pays a generational check (target at most 5%); Rust pays nothing there because the programmer did the proving.
- **C, on code tuned for one CPU.** SIMD types (C.1), `unsafe` blocks and the existing inline assembly support close most of it; the target is within 1.1x.
- **Java and JavaScript, on run-time profiling.** Their JITs re-optimise long-running programs from live profiles. Profile-guided optimisation through clang could narrow this; it is not planned yet.
- **Python and JavaScript, on community size.** NOVA calls Python's libraries directly (Workstream B), but people, tutorials and habits are not compiler work.
- **Go, on spawn time.** The gate allows up to 2x of Go <!-- perf-target -->; matching Go exactly is not required.
- **An open research risk.** Perceus, inferred borrows and generational references have each worked in their own language, but no language has combined all three with mutation at NOVA's scale. Workstream A gates each layer separately, so a weak layer can be replaced without losing safety, because the checked fallback always remains.

The goal of reaching 99% of each language's strength is a direction, not a gate. The gates above are what can be measured and held.

## Outside the compiler: what popularity also needs

A fast, safe compiler is necessary but not enough; languages win their fields through libraries, tools and people. The tracks below stay outside this roadmap and need their own plans; the parts a compiler can do have moved into the workstreams above.

- **AI and numeric work.** GPU kernels, autodiff and Python interop are now Workstreams B and C. Datasets, pretrained model hubs and notebook integration stay outside the compiler.
- **Packages and registry.** The registry is file-based with 5 demo packages; signing and capabilities are now Workstream E, while hosting a public registry and reviewing packages are still needed.
- **Frameworks.** Forge (web) and PRISM (UI) are paused while the compiler is the focus; their KATs stay in CI so compiler work cannot break them.
- **Tools.** Debugger support and fast rebuilds are now Workstream D; a profiler interface and richer VS Code features stay outside.
- **Repository and launch.** The repo is about 1.15 GB, mostly build output (1,457 tracked `.exe` files); there is no CONTRIBUTING or code of conduct; the release workflow is broken.
- **Docs and community.** Tutorials, a language spec that matches the compiler, and a place for users to ask questions.

## How progress is tracked

`NOVA_DESIGN/EXECUTION_STATE.md` stays the only tracker: each phase becomes a block in its ROADMAP section, with one checkbox per work item ticked in the same commit as the work. `COORDINATION.md` keeps claims and handoffs so the two accounts never collide.

1. **Per commit:** the safety contract, plus updates to every high-level doc the change affects, so anyone reading the README, `CODEBASE_MAP.md` or the study sees what changed and why.
2. **Per phase:** an exit review that reruns the phase gate, updates the scoreboard in the study from CI output only, and records which rows moved from trailing to tying or winning.
3. **Per flag flip:** a handoff entry naming the flag, the commit that flips it and the seed tagged before it, so anyone can roll it back.
4. **Open decisions for the owner:** none open. Overflow (item 3.4): checks always on, the coordinator's decision of 2026-12-21, which the owner can override. Decided on 13 December: the memory model (Phase 4) with automatic cycle collection and optional \`weak\` references; the null-safety rules (Phase 3) with \`x!\` kept, a lint and a strict setting; module variables use write rule option 1 (item 1.6), Phase 0 goes first, GPU code uses LLVM's backends first and MLIR later (C.2), and CPython 3.12 and newer is supported (B.3).

This roadmap reads the study of 12 December 2026, the codebase map, and branch `claude/c01-gap2-untag-pass` at 8fcc13e (`EXECUTION_STATE.md` and `COORDINATION.md` as of 13 December 02:58 IST). No benchmark was rerun for it.
