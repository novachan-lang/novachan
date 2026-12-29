# Phase 2 gate: the evidence (2026-12-29)

The roadmap's Phase 2 gate (`ROADMAP.md`, Phase 2) has four clauses: all 9 benchmarks within 1.2
times of C with and without parameter annotations; generic `add()` prints 199999990000000; the
W-ANY count never grows; binary size of the compiler and test programs within 1.3 times of today.
This page gives the measurement behind each one, how to repeat it, and what is open. The fix made
while measuring is C01 §8.100.

**Verdict: not met.** Clauses 2 and 3 pass. Clause 1 fails on six of nine rows, but only two of
those gaps belong to Phase 2's compiler work (float lists and structs, both now within 1.7 times;
the float lists' compiled code is 1.09x of C since §8.103, their wall time waits on the runtime's
shutdown);
the three large ones are string append (Phase 4 item 4.3), spawn and channels (Phase 5), and the
generic row is too short to time. Clause 4 passes for test programs (1.10x) and is at the line for
the compiler (file 1.29x, code 1.31x), from source growth, not cloning.

**Builds measured.** Base: rc_e109 (int22 90e06aa1, fixpoint 9bf7b523f664c2d5) with runtime rt79.
Final: branch `h22_gate2` (90e06aa1 plus §8.100), fixpoint `RECONVERGED on ca91c5160fb0b48e` (tags
on, gen5 == gen6). Master for clause 4: origin/master ee0dac13, its checked-in seed
`nova_compiler_linux.ll` linked with its runtime. Linux x86_64, 4 cores shared with two other jobs,
clang 18.1.3 (C, `-O2`), rustc and go from the CI image's versions; tags on (the default).

## Clause 1: the 9 benchmarks within 1.2 times of C, with and without annotations

The 9 are the rows of `NOVA_DESIGN/nova_vs_languages_bench/ci_bench.py` (roadmap 0.2), each run
against C, Rust and Go from the same directory. "Without annotations" had no programs; they are now
`nova_vs_languages_bench/nova_noann/`, the same 9 with every parameter and return annotation removed
(type declarations stay; `floatsum` and `floatsum2` then become the same program). `ci_bench.py
--nova-dir nova_noann` runs them, and the CI job `cross-language-bench` now runs both sets.

```
python3 NOVA_DESIGN/nova_vs_languages_bench/ci_bench.py --compiler NOVA --runtime-obj RT.o \
    --reps 5 --work /tmp/xb [--nova-dir nova_noann]
```

Best wall time of 5 runs, each killed past 300 s or 12 GB. C has no channel or spawn program, so
those rows are compared with the fastest of Rust and Go (the "C" column says which). Every row
printed the reference answer in every run (the script fails on a wrong one).

| Benchmark | C | annotated, base | annotated, final | no annotations, base | no annotations, final | gate (1.2x) |
| --- | --- | --- | --- | --- | --- | --- |
| fib(35) | 22 ms | 21 ms, 0.94x | 21 ms, 0.94x | 20 ms, 0.94x | 22 ms, 0.99x | pass |
| float sum, `list<float>` | 31 ms | 48 ms, 1.58x | 52 ms, 1.66x | 45 ms, 1.48x | 46 ms, 1.50x | **fail**; compiled code 1.09x after §8.103 (below) |
| float sum, `xs: list` | 31 ms | 102 ms, 3.25x | 104 ms, 3.42x | 52 ms, 1.68x | 53 ms, 1.71x | **fail**; compiled code 1.09x after §8.103 (below) |
| dict, 500k string keys | 201 ms | 204 ms, 1.00x | 204 ms, 1.01x | 202 ms, 1.01x | 204 ms, 1.02x | pass |
| string append, 50k | 1 ms | 694 ms, 1,771 MB | 663 ms, 1,771 MB | 698 ms, 1,771 MB | 714 ms, 1,771 MB | **fail (Phase 4)** |
| structs, 20M `add(P, P)` | 11 ms | 13 ms, 1.12x | 13 ms, 1.13x | **1,320 ms, 919 MB** | **17 ms, 11 MB, 1.48x** | **fail** |
| generic `add()` | 1 ms | 2 ms | 4 ms | 7 ms | 4 ms | below resolution |
| channel, 1M (Rust) | 31 ms | 43 ms, 1.39x | 57 ms, 1.52x | 54 ms, 1.75x | 45 ms, 1.46x | **fail (Phase 5)** |
| spawn 100k (Go) | 176 to 252 ms | 975 ms, 4.3x | 926 ms, 4.0x | 971 ms, 5.5x | 958 ms, 3.8x | **fail (Phase 5)** |

How to read the numbers. Base and final were run back to back; differences under about 10% (and the
channel and spawn rows, whose Rust and Go times move by 30% between runs on this shared machine) are
noise. The first base run of the morning measured the same rows within that noise except channel
(204 ms, 4.5x). The generic row's C loop folds to a constant and every language finishes in 1 to
8 ms, mostly process start, so its ratio says nothing; its answer is clause 2.

**Owner of each failing row.**
- *Structs without annotations* (the largest gap that is the compiler's own, 116x): fixed by §8.100.
  The failure path of the type guard on an untyped receiver (`nova_rt_field_missing`) made every
  guarded struct escape to the heap and made the borrowed parameter a counted, kept slot: one leaked
  struct per call. Now 17 ms and 11 MB. What is left (1.48x, annotated 1.13x) is the guard compares
  and the return-slot copy; removing the guards needs a proof that a plain parameter is the struct
  (§8.100, "feeds").
- *Float sums.* Fixed on the compiler side by C-01 §8.103 (see "Float sums after §8.103" below):
  the inline read's list header is hoisted out of the loop, float pushes are inline, and a declared
  `list` takes its callers' element kind. All three forms now run 1.09x of C in CPU time; what is
  left of the wall-time gap (about 7 ms) is the runtime's shutdown, which waits for its scheduler
  threads' 10 ms timeouts after the program's last statement (Phase 5).
- *String append*: Phase 4 item 4.3 (reuse the buffer when the count is 1, free intermediates), with
  its own gate ("within 2 times of C"). It is a runtime routine and the counting model, not inference.
- *Channel and spawn*: Phase 5 (work stealing, parking, moving sends), with its own gate (spawn
  within 2 times of Go, channels within 1.5 times).

### Float sums after §8.103 (2026-12-29)

Base: rc_e110 (batch 23 base, fixpoint 15820313ac9cc32f) with runtime rt80. Final: branch
`h23_num23` (§8.103), fixpoint `RECONVERGED on 595297f8d150c96e`, its runtime. Same machine, quiet
(load 0.1), tags on. Wall is `ci_bench.py --reps 5` (best of 5); CPU is user + system time of the
same binaries, best of 11.

| float sum 1M x 50 | C | base, wall | base, CPU | final, wall | final, CPU |
| --- | --- | --- | --- | --- | --- |
| `list<float>` (nova/floatsum2) | 32 ms | 53 ms, 1.70x | 47.6 ms, 1.49x | 42 ms, 1.32x | 34.8 ms, 1.09x |
| `xs: list` (nova/floatsum) | 32 ms | 103 ms, 3.20x | 101.1 ms, 3.17x | 42 ms, 1.35x | 34.6 ms, 1.08x |
| no annotations (nova_noann/floatsum) | 32 ms | 53 ms, 1.67x | 46.1 ms, 1.44x | 42 ms, 1.33x | 34.9 ms, 1.09x |

The compiled code is within the gate in all three forms. The wall time is not, by about 7 ms that
the process spends not running: after the program prints its answer, the runtime's scheduler
threads leave only on their 10 ms futex timeouts (strace: 6.7 ms from the last write to
`exit_group`). With rt80 the same wait shows in `fib` (32 ms wall, 24 ms CPU; with rt79 22 ms and
21 ms): it belongs to the runtime's shutdown (Phase 5), not to these loops. The rest (about 3 ms)
is the 1M-element build (startup, growth copies).

## Clause 2: generic `add()` prints 199999990000000

`nova/generic.nova` and `nova_noann/generic.nova` (`fn add(a, b)` called as `add(1.5, 2.5)` and as
`s = add(s, i)` for 20M `i`) print `4.0` and `199999990000000` with the final build and with the
base (the bench checks the answer against C, Rust and Go on every run of a set). Met since §8.84
(monomorphization).

## Clause 3: the W-ANY count never grows

CI's POSIX suite counts W1006 per program against `tools/any_census.py`'s baseline and fails when the
total grows (§8.99). The final build's suite run (3,678 of 3,678 pass) counted 12,379 against the
baseline's 12,364. The 15 are three goldens the baseline did not list: the new
`c01_guard_escape_golden` (4: its untyped parameters are its subject) and two batch 21 goldens,
`c01_null_edition_golden` (8) and `c01_param_struct_golden` (3), which give the same counts with the
base compiler, so the base already exceeded the baseline. Every program the baseline lists has its
count unchanged. The baseline is rewritten from this run (`tools/any_census.py --baseline`), adding
exactly those three rows. Met: no program's fallbacks grew.

## Clause 4: binary size within 1.3 times of master

| Binary | master (ee0dac13) | final | ratio |
| --- | --- | --- | --- |
| compiler, file size (clang -O1, as CI links it) | 3,980,752 B | 5,122,632 B | 1.29x |
| compiler, code (`size` text) | 2,916,990 B | 3,831,644 B | 1.31x |
| each of the 18 benchmark programs, code (clang -O2) | 685,841 to 687,985 B | 752,143 to 754,303 B | 1.10x |

The base rc_e109 compiler is 1.30x and 1.33x; §8.100 makes it slightly smaller. The compiler's growth
is its source: the branch's `nova_compiler.nova` has 1,086 functions against master's 794 (Phase 1,
2 and 3 work not yet on master), and the compiler contains one monomorphization clone. The test
programs' growth is the runtime they link (40,105 lines against 39,682); their own code differs by
under 1 KB. So cloning has not blown up code size; the compiler line sits at the limit because the
branch's compiler does more, and it is met again once master has the same source.

## Roadmap rows

- The Gate line stays open: clause 1 waits on Phase 4 (4.3) and Phase 5 for four rows, and on two
  compiler items for the float rows and the structs row.
- New tooling: `nova_noann/` and `ci_bench.py --nova-dir`, run by CI.

## How to repeat

```
# clause 1 and 2 (both sets; the JSON records every answer)
for d in nova nova_noann; do
  python3 NOVA_DESIGN/nova_vs_languages_bench/ci_bench.py --compiler NOVA --runtime-obj RT.o \
      --reps 5 --work /tmp/xb_$d --nova-dir $d --json /tmp/bench_$d.json
done
# clause 3: the POSIX suite's "any fallbacks (W1006)" line
NOVA_SHARD_TOTAL=1 NOVA_SHARD_INDEX=0 bash .github/scripts/posix_full_suite.sh
# clause 4
git show origin/master:nova-compiler/compiler/nova_compiler_linux.ll > seed.ll
git show origin/master:nova-compiler/compiler/nova_runtime.c > rt.c
clang -O1 -o nova_master seed.ll rt.c -lpthread -ldl -lm -Wno-everything
size nova_master NOVA
```
