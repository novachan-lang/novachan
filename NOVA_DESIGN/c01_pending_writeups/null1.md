### 8.88 Null safety stage 1: null flow warnings (W1005) (Phase 1, 2026-12-21)

**Found by** the owner's null safety plan (ROADMAP "Null safety in three stages", decided 13
December), stage 1 after stage 0 (§8.83): the compiler should know where a value can be null, narrow
after the usual checks, and warn where a null reaches a use that needs a value, while every program
compiles and runs exactly as before. Before this change the compiler said nothing: `let root = null`
passed to `fn insert(root: Node, ...)` (showcase_bst_test), `strdup`'s result passed to `strchr`
unchecked (c01_ffi_ptr_golden), and `msg["prev_idx"] + 1` on a dict record (forge_raft) all compiled
silently.

**Cause.** No pass tracked null. The checker types `null` as its own type since §8.83 (`nt_null`, still
kind `any`), but gradual typing lets it unify with everything, and nothing followed a null value
through assignments and branches.

**Fix.** A post-inference walk, `nf_check_program`, called at the end of `ti_infer_program_named`
(after `ti_check_bounds`, so it sees final types; it runs for compile, `nova check` and the LSP alike).
It only pushes to `ti_warnings`; nothing reaches the IR or the exit code.
- *State.* A dict per program point from a key to an origin: the key is a local's name or a path
  (`p.next`, `d[k]`, `d["x"]`, `d[a[0]]`, built by `nf_key`); the origin is "" or a kind letter
  (N null literal/`none`, K missing key, O optional, P C pointer) plus the text the warning prints. An
  absent local is not null; an absent path takes its default (a dict read can miss). Branches walk
  copies and join (null on either side is null); assigning a local forgets every path through it.
- *Sources.* The `null` literal and `none`; `d[k]` when `d` is a dict local (from the checker's
  recorded local types, `ti_local_nt`); a call whose inferred type returns an optional (`-> T?`,
  `Option<T>`, an unannotated function returning `some`/`none`; read from the global scope without
  instantiating, cached); a parameter declared `T?`; a call to an `extern fn` returning an @opaque
  handle or a struct pointer (`ti_ptr_extern_fns`, `ti_structs`), and `null_ptr()`.
- *Uses (W1005).* Field read, field write's receiver, index and index write's container, method call
  (except unwrap/unwrap_or/expect/is_some/is_none/is_null/map/and_then/or_else/filter/ok_or/str),
  arithmetic and bitwise operators (binary, unary `-`/`~`, compound `+=` etc.), an argument to a
  parameter declared non-null (a user function's concrete annotation that is not `T?`, `Option`,
  `any`, a generic or a variadic; an extern's @opaque or struct parameter), and the first argument of
  `ptr_read*` / `ptr_write*` / `cstr_to_string`. Printing, comparing and storing a null are not uses.
- *Narrowing.* `x != null` / `x == null` (also against `none`, and against 0 for a C pointer),
  `is_some` / `is_none` / `is_null`, truthiness, `not`, `and` / `or` (also inside one expression, so
  `r != null and r.x > 0` is clean), an early `return` / `break` / `continue` / `panic` / `exit`,
  `assert(c)`, a match arm `Some(v)` (so `??` and `?.`, which lower to that match, are clean), `?`,
  `unwrap`, `unwrap_or`, and for dict reads `k in d`, `contains(d, k)`, `d[k] = v`, `for k in d` and
  `for k in keys(d)`. A lambda's parameters shadow outer names.
- *Loops.* The body is walked once quietly from the entry state and the result joined into the entry
  before the reporting walk, so a null assigned late in a body is seen at its top (nested loops stay
  linear: the quiet walk does not repeat itself).
- *Message.* `warning[W1005]: 'h' may be null at a raw pointer access (ptr_read); it comes from the C
  pointer returned by 'malloc' on line 52 (in function 'main')` with file:line, the source line and a
  help line. One warning per name and origin in a function (one fix covers every use after it).
- *Record.* `tools/null_census.py` runs `nova check` over test_programs, std, forge and prism (kill on
  timeout, `attempted == expected`) and writes `tools/null_warn_counts.tsv` (totals per root as `#`
  lines, then one row per file that warns). `posix_full_suite.sh` counts each compiled program's
  W1005 lines into `_posix_res/_null_warnings.tsv` and prints the total as a CI notice.
- Decisions: W1005 is the code (W1000-W1004 and W2001-W2003 were taken). Dict reads are a source
  even on dicts used as records (`state["term"]`), because roadmap rule 6 makes `dict.get` `T?`; that
  is where most of the count comes from and what stage 2's fixer rewrites. A `T?` parameter counts as
  a source (same declared-optional rule as a `-> T?` return). Warnings print by default, as C# 8 and
  Dart did for their first stage; they never change the exit code.
- **`x!` does not exist** in the language yet (`let y = x!` is a parse error, E0001), so there is no
  lint for it; the lint and the strict setting belong with the operator when it is added.

**Evidence.** Golden `c01_null_flow_golden.nova` (24 checks): 12 run-time values of null flows (the same
as without the analysis) and, by running the compiler's `check` on its own source, every line marked
`// W1005` warns (11) and no other line does (1; the narrowing cases are no-warn lines). The compiler
is `NOVA_REGRESSION_COMPILER` (Windows regression) or `$NOVA_HOME/compiler/nova` (POSIX suite). Base
build: 11 FAIL (tags on and off; the 12 run-time checks pass, unchanged); this build: 0 FAIL,
attempted=24 expected=24, tags on and off x -O0/-O2 x FULLRC and NOVA_NO_FULLRC=1 (8 configurations).
No program changes: IR byte-identical to the base compiler on every program in test_programs
(attempted=4605: 4377 SAME, 228 fail to compile in both, 0 differ, 0 new failures), and on the
compiler's own source; `nova check` status identical to the base on all 7896 files of test_programs,
std, forge and prism. Census: 4839 W1005 warnings in 801 of 7896 files (test_programs 992 in 180, std
530 in 125, forge 3312 in 494, prism 5 in 2); in test_programs the sources are dict reads (973),
null literals (6), C pointers (6), optional returns (2) and a `T?` parameter (1), and the uses are
arguments to non-null parameters (571), indexes (270), arithmetic (124), method calls (16), field
reads (4) and raw pointer accesses (3). The compiler's own source gets 44. Fixpoint RECONVERGED on
1313805ea7de456d (bootstrap rc_e102, since rc_e103 was killed while building). Whole POSIX suite (tags
on, normal memory mode, final compiler, fresh worktree of the commit): 3576 PASS, 0 FAIL of 3576; its new notice: 863 W1005 warnings in 124 of the 3576 programs (`_null_warnings.tsv`). The golden is not in `_run_final_regression.ps1` / `_orphan_coverage_manifest.txt` (no c01 golden is), so the suite does not run it; it was run directly as above.

**Effect on speed, memory and safety.** One linear walk after inference; self-compile 20.3 s against
20.8 s for the base (noise). No run-time effect: the IR is unchanged. Safety: the first compile-time
signal of null reaching a value use, with the origin named.

**Feeds and limits later phases.** Stage 2 (the fixer) can use the same state and origins: each
warning names the source to mark `T?` or the use to guard. Not covered in stage 1: struct fields as
sources (a field declared `T?`), a possibly-null value returned from a function declared non-null,
imported module bodies (warned when compiled on their own), dict reads in top-level code (the checker
records local types per function only), method calls' parameters, and a null that needs more than one
loop round to reach a use. Narrowing a `T?` with `r != null` is only a compile-time fact today: a
`T?` value is an Option cell at run time, so `r.x` after the check still needs `match`/`unwrap` until
stage 3 (or the niche layout) makes the checked value the payload. `free(NULL)` is valid C but warns
(the extern's parameter is a handle).
