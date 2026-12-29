# Roadmap 0.8: compiler fuzzing — design (2026-12-14)

Status: design committed before code, as the roadmap requires. Owner: Account B.

## Why this shape

Hand-written tests only check what someone thought of. Csmith (Yang et al., PLDI 2011) found 325 bugs in
GCC and LLVM with one idea: generate programs whose every computed value feeds a printed checksum, so a
miscompile anywhere shows up as a different number. NOVA gets that, plus one thing Csmith lacks.

**The generator is also the oracle.** Csmith only compares compilers with each other, so a bug every build
shares (a wrong shift rule, a wrong `%` sign) passes. Our generator builds each program as a small AST and
evaluates it in Python with NOVA's defined semantics while it writes the source. Every build is compared
with that expected value, not only with the other builds. This is affordable because the generator chooses
a subset whose semantics are exact and documented (below); Csmith cannot do it for all of C.

## The generated subset (v1)

Semantics were probed on the current compiler (rc_e61) and read from the lowering in `nova_compiler.nova`:

| Construct | NOVA rule the oracle applies |
| --- | --- |
| `+ - *` | int64; since roadmap 3.4 a plain operator panics on overflow, so an operation that overflows while the kept units run is written `wrapping_add/sub/mul` (two's complement) and the rest stay plain |
| `/` `%` | C truncation (`-7/2 = -3`, `-7%3 = -1`); `min / -1` panics (3.4), so the generator never emits it; `min % -1 = 0`; divisor never 0 (generated as `nz(b)`) |
| `& \| ^` | bitwise on int64 |
| `<< >>` | count read as unsigned; count >= 64 (or negative) gives 0 for `<<`, the sign (0 or -1) for `>>` |
| comparisons, `and or not` | short-circuit, result 0/1 when folded |
| `if / else`, `for i in range(K)` | K <= 8, nesting <= 3, so every program ends |
| int lists | literal, `push`, `len`, index `xs[((e % n) + n) % n]`, `map`, `filter`, `list_reduce` with lambdas |
| strings | `str(e)`, `+`, `len`, `==` |
| dicts | string keys `"k" + str(e % 8)`; a read only of a key the oracle knows is present |
| struct `P(a, b)` | construct, field write, field read |
| helper fns | 2 to 4 pure `fn hN(a: int, b: int) -> int` per file, called from units |

Each **unit** is one `fn uN() -> int`. All its locals are declared on its first lines and never deleted,
so removing any later statement keeps the program valid. Every assignment folds the new value into
`ck = wrapping_add(wrapping_mul(ck, 1000003), v)` (it wraps, so the fold needs no modulo), and the unit returns `ck`. A file
holds K units (default 25) and `main` prints `uN=` and the value for each, so a wrong number names its unit.
**A unit is the counted "program"** for the 1M/week gate: it is independent, it has its own checksum, and
the reducer can cut a file to one unit. Batching amortises the compile and link cost (measured: compile
0.03 s, clang -O2 link 0.13 s per small file).

## Builds compared (the six the roadmap names)

| # | Compiler | Tags | clang |
| --- | --- | --- | --- |
| 1 | new | off (`NOVA_EMIT_TAGS=0` + runtime `-DNOVA_TAGS_ACTIVE=0`) | -O0 |
| 2 | new | off | -O2 |
| 3 | new | on (`NOVA_EMIT_TAGS=1` + the runtime's default, tags on since roadmap 1.8) | -O0 |
| 4 | new | on | -O2 |
| 5 | previous | off | -O2 |
| 6 | previous | on | -O2 |

Fuzzing runs the default memory mode only; both modes are the regression suite's job. Outcome per (file, build): `ok`, `mismatch` (unit numbers differ from the oracle),
`compile-error`, `compile-crash` (the compiler died on a signal), `run-crash`, `timeout`. Anything but `ok`
is a finding. Kill-on-timeout on every binary (`timeout -k`). Every child is also capped (added 2026-12-14, after a
runaway mutant shut a CI runner down): output goes to files limited to 256 MiB (RLIMIT_FSIZE) and only
the last 1 MiB is read back; address space is limited to 3 GiB (RLIMIT_AS), or under ASan resident
memory to 2 GiB (`hard_rss_limit_mb`), with `allocator_may_return_null` so the runtime's own
out-of-memory paths are exercised. Running out of memory is the program's own error, not a finding;
a crash after a NULL from the allocator still is.

Every difference is a finding in either tag mode, so the "0 unexplained differences" gate means:
every difference is either fixed or filed with a reduced repro. (Until roadmap 1.8 made tags on the
default build, 2026-12-14, a difference only tags-on builds showed was classed **known gate-on** and
counted apart; the mutate mode now builds the default, tags on, too.)

## Shrinking (C-Reduce idea, done on the AST)

C-Reduce (Regehr et al., PLDI 2012) deletes text and keeps whatever still fails. Deleting text would break
the oracle, which needs an AST. So the reducer works on the AST: keep only the failing unit, drop helper
functions it does not call, then delta-debug its statement list (whole blocks first, then single
statements, then replace subexpressions with a literal), re-running the oracle on each candidate. A
candidate the oracle rejects (missing dict key, divide by zero) is skipped; it is kept only if the same
build still disagrees with the oracle. Target: under 50 lines, which the unit size makes routine. Each
reduced failure is written to `test_programs/correctness/fuzz_<id>.nova` with its oracle `.out` and a
MANIFEST row (`xfail` until fixed), so it gates every push from then on.

## Mutation mode (crashes and memory errors)

Takes real programs from `nova-compiler/test_programs/`, applies one small random edit (delete, duplicate
or swap a line; swap an operator; replace an int literal with 0, -1, 2^63-1, -2^63, 64), compiles with the
new compiler and runs under AddressSanitizer + UBSan with a time limit. Findings: the compiler crashing on a
signal (it must give an error, never die), or a sanitizer report from the program. A compile error is the
normal answer to a bad edit and is not a finding. Findings are grouped by their top sanitizer frame so one
bug is filed once.

## Nightly CI

`.github/workflows/fuzz-nightly.yml`: cron once a night plus manual dispatch, ubuntu, 4 shards, about
5 hours each, never on push and never required for merge. Each shard builds the new compiler from source
the way `linux-seed` does, builds the previous commit's compiler from `HEAD~1`'s source, then runs
generation (seeded by date and shard, so a night can be replayed) and mutation. The job summary lists the
night's findings with seed, build and reduced program; that summary is the handoff log entry, copied into
`COORDINATION.md` by the next session. Throughput is printed per shard so the 1M/week gate is measured,
not assumed.

## Effect on speed, memory and safety

No change to the compiler or runtime. It costs CI minutes at night only. Its value is safety: it turns
"no silent wrong output" from a hope into a nightly measurement.

## Known limits of v1

Floats, closures that capture mutable state, processes and channels, and generics are not generated yet:
float rules need an exact oracle (rounding, NaN printing) and concurrency needs a deterministic schedule.
They are the planned v2 additions, in that order, once v1 runs clean.
