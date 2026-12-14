# NOVA vs other languages: where we stand and the standards to meet

> Study written 2026-12-12 against `master` 91f1c3b (read-only: no code changed). It predates the C-01 gap 2 milestone 1 and 2 work on `claude/c01-gap2-untag-pass`, so C-01 statements describe master. Benchmark sources and how to rerun them: [`nova_vs_languages_bench/`](nova_vs_languages_bench/README.md). Line numbers refer to `nova-compiler/compiler/nova_compiler.nova` and `nova_runtime.c` at 91f1c3b.

NOVA already matches C on typed integer and float code and beats Rust, Go, Java, JS and Python on string-key dictionaries. It loses badly, and sometimes prints wrong answers, the moment a value's type is not known at compile time. That gap comes from two unfinished design choices, not from a law of trade-offs, so it can be closed.

## How the compiler and runtime work

NOVA is self-hosted: nova\_compiler.nova (38,003 lines) turns NOVA source into textual LLVM IR, and clang links that IR with nova\_runtime.c (37,603 lines). Every value at the machine level is one untyped 64-bit word.

1. **Front end** (compiler lines 1 to 4,750): a char-by-char lexer, a parser that builds a string-typed AST, and desugaring done during parsing.
2. **AST passes** (4,751 to 9,500): about 25 rewrite passes, `@comptime` evaluation, decorators, and `resolve_runtime_fn`, which maps about 1,313 builtin names to runtime functions by linear string compare.
3. **Type inference** (14,251 to 21,000): Hindley-Milner style inference that is gradual, so `any` unifies with int, float and bool. Its result is flattened to strings by `ti_to_ir_kind` (line 20,225) and re-derived by a second, flow-insensitive pass `ir_infer_one` (22,535).
4. **IR lowering and optimisation** (9,501 to 28,500): lowering emits `any` first and refines later; passes include escape analysis, tail calls, loop versioning (S4), raw-float re-proving and C-01 int tagging (gated off by `NOVA_EMIT_TAGS`).
5. **Emission and build** (28,501 to 33,250): every module gets about 1,434 runtime declarations; clang -O2 compiles the IR, with no LTO between NOVA code and the runtime.
6. **Tooling** (33,251 to 38,003): CLI, LSP, package lockfile, linter and three small interpreters.

The runtime has to work out what a word is at run time. It does that by guessing: `nova_mem_find_tag` (runtime line 1,756) checks whether the address falls inside the 16 GiB arena placed at 0x400000000000, and `nova_is_readable_str` (2,992) checks for NOVSTR magic bytes. The runtime's own comment calls the arena placement "a MITIGATION, not a proof". Exact tags (C-01) exist in code but are off on both sides (`NOVA_TAGS_ACTIVE 0`, runtime line 2,095).

Memory is reference counting that counts container membership only, plus arenas; there is no automatic cycle collector. Concurrency is M:N green threads on up to 16 carrier threads, with channels that deep-copy every message.

## Scoreboard

NOVA ties C when types are known and falls 100 to 570 times behind C when they are not. Times are milliseconds of wall time, best of several runs, on Linux with 4 cores and clang 18 -O2, measured on 12 December 2026 from master 91f1c3b. Java times include about 50 ms of JVM start-up. Blank cells were not run.

| Program | NOVA | C | Rust | Go | Java | JS | Python |
| --- | --- | --- | --- | --- | --- | --- | --- |
| fib(35), typed ints | 30 | 27 | 28 | 49 | 86 | 167 | 1,141 |
| Float sum, 1M floats x 50, param `list<float>` | 56 | 46 | 45 | 45 | 141 | 130 | 4,361 |
| Same float sum, param `list` | 26,212 | 46 | 45 | 45 | 141 | 130 | 4,361 |
| Dict, 500k string inserts + lookups | 271 | 254 | 391 | 410 | 284 | 581 | 445 |
| String append, 50k | 1,836 (1.77 GB) | 2 | 2 | 3 | 60 | 52 | 888 |
| Structs, 20M add(P, P) | 764 (918 MB) | 14 | 14 | 15 | 250 | 139 | 4,385 |
| Generic add() called with ints and floats | wrong answer | 2 | 2 | 8 | 53 | 55 | 2,264 |
| Channel, 1M messages | 411 (10 MB) |  | 77 | 73 | 378 |  |  |
| Spawn 100k tasks | 3,849 (17 MB) |  |  | 290 (257 MB) |  |  |  |

- **One missing annotation costs 468 times.** With `list` the hot loop calls `nova_rt_list_get`, `nova_rt_mul` twice, `nova_rt_add` and `nova_rt_box_float` twice per element; with `list<float>` it calls only `list_get_f`. NOVA ends up 6 times slower than Python.
- **String append at 200k was killed for running out of memory**, because every intermediate string is leaked and `str_concat` copies the whole string each time.
- **The generic program prints 70370664211400 instead of 199999990000000.** The call `add(1.5, 2.5)` made `add`'s parameter a float, so integer calls box a raw int as a float pointer, and `run` stores that pointer in an int slot. Even `run(1000)` prints 0x400000000000 + 100440, a heap address.

Correctness probes, all of which compiled and exited with status 0:

| Probe | NOVA result | Expected |
| --- | --- | --- |
| `xs[10]` on a 3-item list | 0 | error |
| Int match with no matching arm | "" | compile error |
| Module `G = seed()` read inside a function | 0 | 42 |
| `10 / 0` | 0 | error |
| `2^62 * 2` | wraps to INT64\_MIN | error or big int |

Tooling: compiling nova\_compiler.nova itself takes 45.4 s and 9.6 GB of memory, plus about 31 s of clang. `nova run fib.nova` fails to link on Linux (it looks for nova\_runtime.c in the wrong place) yet exits with status 0, and `bootstrap_linux.sh` fails because `../nova` is a directory.

## Language by language

Each of the other languages gave something up to win where it wins. NOVA's goal is to give up nothing, so it has to match each one on that language's own strongest ground.

| Language | What it gave up | NOVA wins | NOVA ties | NOVA trails, and why |
| --- | --- | --- | --- | --- |
| C | Safety | Nothing measured yet | Typed ints and typed float lists (1.1 to 1.2x) | Everything untyped: runtime calls, boxing and leaks; silent wrong answers where C would at least be fast |
| C++ | Simplicity | Simpler syntax | Same as C on typed code | No templates-style specialisation: a generic function collapses to `any` (C-23) instead of being compiled per type |
| Rust | Ease of learning | String dict 1.4x faster (Rust uses SipHash); smaller green tasks | Typed math | No ownership checking at compile time: leaks, races and use-after-free are possible; out-of-bounds and bad matches return 0 instead of being rejected |
| Go | Generics depth, zero-cost abstraction | Spawned tasks use 17 MB vs 257 MB | None | Spawn is 13x slower, channels 5.6x slower: one global scheduler lock, no work stealing, `select` is a polling loop, every send deep-copies |
| Java | Start-up time, memory | No JVM start-up; dict and channels about equal | Dict, channels | Structs 3x slower and leak 918 MB: no escape analysis worth the name, every struct heap-allocated |
| JavaScript | Types, predictability | Typed code 5x faster | None | Untyped float code 200x slower: V8 specialises at run time, NOVA neither specialises at compile time nor at run time |
| Python | Speed | Typed code 38 to 78x faster; dict 1.6x | None | Untyped float list is 6x slower than Python, and string append is 2x slower, because NOVA boxes floats and leaks strings where Python reuses them |

The pattern is the same in every row. Where the compiler knows the type, NOVA is in the top two. Where it does not, NOVA is at or near the bottom, and it is the only one of the eight that can print a wrong number without an error.

## Root causes

Two choices explain almost every loss above. Neither is forced by physics; both are unfinished decisions, and other languages show the fix.

### 1. When the compiler is unsure of a type, it falls back to an untyped word and guesses at run time

- **Types are lost between the two type systems.** HM inference knows more than the IR receives: `ti_to_ir_kind` flattens types to strings and `ir_infer_one` re-derives them flow-insensitively, with a fixpoint capped at 3 passes and a function's return type taken from its first `return` (compiler line 24,353).
- **No monomorphization (C-23).** A parameter becomes `any` the moment two call sites disagree (24,662 to 24,702). Call-site history `cs_hist` is recorded and never used. That is what turned `add()` into a wrong answer.
- **No exact runtime tags (C-01 off).** Once a value is `any`, the runtime has to guess its type from its address and magic bytes. A guess can be wrong, which is why an int can be read as a pointer.
- **Cost:** every `any` operation is a runtime call, floats are boxed in 48-byte heap boxes, and every `rc_inc` runs the type guesser.

Rust, Swift, OCaml (MLton) and Zig all show that inference plus compile-time specialisation gives C speed with short syntax. The fix is to make `any` a rare, explicit type rather than the fallback.

### 2. Errors and memory fail open instead of failing closed

- **Errors become 0.** Out-of-bounds reads, unmatched matches, division by zero and unresolved `@comptime` names all yield 0 or "" and keep running. Module globals that are not literals read as 0 inside functions. Errors are a global flag that code has to poll.
- **Ownership is partial.** Reference counting counts container membership only. Append and `dict_set` add a count to fresh objects that already have one, `field_set` never releases the old value, and there is no automatic cycle collector. Leaks are systemic, which is why string append and structs use gigabytes.
- **Concurrency safety depends on flags.** `async()`, `pmap`, `pfilter` and `pfor` start threads without setting `nova_is_multithreaded`, so reference counts race.

Rust shows that a compiler can prove bounds, initialisation, exhaustiveness and data-race freedom up front. NOVA already has the parts (move checking, escape analysis, exhaustiveness) but they are lints that are one level deep, name-based or unsound, not guarantees.

### Secondary causes

- About 5,000 lines of dead backend code, 1,313 builtins found by linear search, and quadratic string building in the lexer and string table.
- No LTO, so clang cannot inline the runtime into NOVA code, and some runtime calls are wrongly marked `readnone` or `readonly`.
- Tooling written for Windows first (`.\foo.exe`, `cmd /c`, `del`), which is why `nova run` breaks on Linux.

## Done and remaining

The hard foundations are built: a self-hosting compiler, LLVM output, a working runtime with green threads, and fast paths that already reach C speed. What remains is making those fast, safe paths the default instead of the lucky case.

| Area | Built | Still open |
| --- | --- | --- |
| Self-hosting | Compiler compiles itself through LLVM IR | Self-compile takes 45 s and 9.6 GB; rebuilt output differs from the checked-in seed (not yet investigated) |
| Typed code speed | Typed ints and `list<float>` within 1.2x of C | Same speed without annotations; integer `/` and `%` still call the runtime |
| Type system | HM inference, generics syntax, exhaustiveness lint | One type system end to end; monomorphization (C-23); `Option<T>` annotation bug (compiler 18,213); generic structs are erased |
| Value representation | C-01 tagging written on both sides | C-01 Stage 2 gaps 2 and 3 (gap 2 is in progress on its own branch), Stages 3 and 4 not started; a September trial passed 81 of 135 tests with wrong output; 2026-12-13: with tags on, true/false and null are uniform values too (§8.22 in `C01_GAP2_UNTAG_PASS.md`): 1,092 of the test programs that were wrong with tags on now match gate off, 0 broken; gate off unchanged |
| Memory | Reference counting, arenas, FULLRC and W5b on by default | Correct counts on append, `dict_set` and `field_set`; automatic cycle collection; arenas with bounds checks; no leaks under LeakSanitizer |
| Errors | Result type, `?`, error flag | Panics or compile errors instead of 0 for bounds, match, division and overflow; module globals initialised properly |
| Concurrency | M:N scheduler, channels, `pmap`, `async` | Work stealing, a real `select` that parks, no global scheduler lock, the multithreaded flag set everywhere, R-21 netpoller decided |
| Build and tooling | CLI, LSP, lockfile, cache, cross-target flags | LTO; `nova run` and bootstrap on Linux and macOS; incremental LSP; lockfile checked on build; cache key that includes env flags; ARM data layout |
| Benchmarks | bench.csv and history.jsonl exist | Gates that fail on wrong output or 0 ms (matmul\_64 shows 0 ms in all 144 runs but still passes); conflicting scaling numbers (3.21x vs 1.95x at 4 threads) |

The design docs claim "0.98x C", "same safety as Rust, we already win" and Python "50 to 100x faster". The first holds only for typed code, the second does not hold today, and the third holds for typed code but reverses for untyped float code.

## Standards NOVA must meet

Each standard is a gate that CI can check, ordered by how much of the scoreboard it fixes. The first three remove the two root causes; the rest close the remaining gaps with Go and Rust.

1. **No silent `any`.** Every value is either statically typed or carries an exact runtime tag, and generic functions are compiled once per type used.
   - Gate: the 9 benchmarks above run within 1.2x of C whether or not parameters are annotated.
   - Gate: zero calls to `nova_mem_find_tag` or `nova_is_readable_str` in code whose types are known; any fallback to `any` is a compiler warning that names the line.
2. **Fail closed by default.** Out-of-bounds, unmatched match, division by zero and integer overflow either fail to compile or stop with an error; matches on ints, strings and nested enums are checked for exhaustiveness; module globals hold their real values.
   - Gate: a correctness suite (starting with the 5 probes above and the generic `add()` program) where any wrong output fails the build.
3. **Memory that is correct and lean.** Reference counts are right on every container and field write, and cycles are collected automatically.
   - Gate: zero leaks under LeakSanitizer and zero errors under AddressSanitizer on the full test suite.
   - Gate: peak memory within 1.5x of Rust on every benchmark.
4. **Race-free concurrency at Go's level.** Every thread-starting builtin marks the program multithreaded; the scheduler steals work and has no global lock; `select` parks instead of polling; channels move ownership instead of deep-copying.
   - Gate: zero reports under ThreadSanitizer on the concurrency tests.
   - Gate: spawning 100k tasks within 2x of Go's time and at or below Go's memory; channel throughput within 1.5x of Go.
5. **Fast compiles.** One type system end to end, builtins found by hash, dead backend removed, LTO with the runtime.
   - Gate: self-compile under 10 s and 1 GB; the LSP answers a one-line edit in under 100 ms.
6. **Works the same on Linux, macOS and Windows.**
   - Gate: bootstrap, `nova build` and `nova run` pass in CI on all three, and a failed link exits with a non-zero status.
7. **Honest benchmarks.** A benchmark that measures 0 ms or prints a wrong checksum fails, every result is compared against C, Rust and Go run on the same machine, and the docs quote only numbers CI has measured.

## Bugs found while reading

These came up during the line-by-line read. Line numbers are from master 91f1c3b; none has been fixed or tested beyond what the scoreboard shows.

| File and line | What goes wrong |
| --- | --- |
| Runtime 4,709 to 5,747 | 9 higher-order builtins (partition, flat\_map, reduce, zip\_with, scan, min\_by, max\_by, sum\_by, index\_where) call a closure as a bare function pointer, which crashes |
| Runtime 4,893 | `dict_clear` resets the size but keeps the index, so old keys are still found |
| Runtime 35,064 and 35,634 | `list_flatten_all` and `flatten_once` test the wrong tag, so they never flatten and drop ints |
| Runtime, `format` | `format("{:>5}", [42])` calls strlen on the number 42 and crashes |
| Runtime, `pmap` | Calls `realloc` on an arena pointer, and starts threads without the multithreaded flag |
| Runtime, destructors | The pin value equals the arena bit, so a resurrected object can be used after free |
| Runtime, regex | Quantifiers apply to one instruction, so `(ab)*` is wrong; vulnerable to catastrophic backtracking |
| Runtime, TLS client | OpenSSL does not verify certificates by default |
| Runtime, `secure_random_bytes` | Falls back to `rand()` |
| Runtime, `build_toml_parse` | Fixed 256-byte section buffer can overflow the stack |
| Compiler 1,219 to 1,227 | `??` and `?.` evaluate their left side twice |
| Compiler 5,339 | In `@comptime`, an unknown name becomes 0 and the function is deleted, a silent miscompile |
| Compiler 13,538 | An unknown struct field maps to slot 0 instead of being an error |
| Compiler 14,684 | Defers can run twice at `break` |
| Compiler 21,576 | Escape analysis counts only send and spawn as escapes, which is unsound |
| Compiler 28,267 and 28,305 | `list_get` is declared `readonly` though it writes the error flag and allocates, so LLVM may reorder or drop it |
| Compiler, math declares | `sqrt`, `sin` and others are declared `readnone` though they read boxed floats |
| Compiler 3,753 | Parse errors in imported modules are swallowed |
