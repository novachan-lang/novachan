### 8.86 Fail closed in the checker: exhaustive matches, const patterns, a value on every path (Phase 3 items 3.2 and 3.10, 2026-12-21)

**Found by** roadmap Phase 3 items 3.2 and 3.10, and the correctness probe `probe_match_miss`
(`fn color(n: int) -> string` with arms 1 and 2 printed `[]` for 7). Four ways a program went on
with a silent 0: (a) an unmatched `match` warned on stderr and returned 0; (b) the exhaustiveness
check covered only enum variants and one nesting level of single-payload variants, skipped ints,
strings, tuples, or-patterns and multi-field payloads, and counted a guarded arm (even `_ if c`) as
covering; (c) a bare `const` name in a pattern bound a new variable that matched everything; (d) a
function returning a value on one path fell off its end on another and returned the lowering's
synthesized 0. Making (a) a stop exposed four more silent fall-throughs, all fixed here: (e) a
literal in a constructor payload (`Some(10)`, `Rect(w, 1)`) was lowered as a binder named after the
literal, so it matched every value; (f) the UFCS path of the checker (`b.f()` resolved to `f(b)`)
unified `ti_fn_types[f]`, an IR kind string such as "int", as a type, and `ti_walk`'s match let the
string through; (g) the unused-variable walk met the Stmts a `catch` block keeps inside an Expr
and its match had no arm for them; (h) the compiler's own `const`-pattern pass (new here) met
strings in annotation lists.

**Design.**
- *Exhaustiveness is one pattern-matrix check* (`ti_check_exhaustive_g`, Maranget's usefulness
  algorithm with a witness, as rustc and OCaml run it), replacing `ti_check_exhaustive` and
  `ti_check_nested_exhaustive`. Arms are rows; a guarded arm is left out (its guard may be false).
  Column 0's constructors decide: a finite family named in full -- an enum's variants, Ok/Err,
  Some/None, one tuple arity, or the struct types the column names -- is split per constructor
  with the payload as new columns; an int or string column (an open domain), an enum named in part
  or a mix of families keeps only the rows whose head is a binder or `_`. Rows running out of
  columns with none left is a value no arm matches, and the constructors chosen name it:
  `non-exhaustive match: Some(Rect(_, 0)) matches no arm`, `"x" matches no arm`, `1 matches no arm`
  (the smallest int >= 0 no literal or range covers), or "every arm has a guard". Nesting depth and
  payload width are unlimited (search depth capped at 64 columns). Code E1009 as before.
- *Decision: a type switch over an untyped subject is complete* (`match animal` with `Dog(..)` and
  `Cat(..)`). The checker cannot name the uncovered value (the subject's type is whatever callers
  pass), and demanding a catch-all forces a made-up default, the silent value this item removes. A
  value of another type stops at run time instead. Forge's gen_server handlers use this form.
- *An unmatched match stops the program* (`nova_rt_match_fail(where, shown)`, now two arguments):
  `nova: panic: prog.nova:8: unmatched match: no arm matched the value not a box` (the subject
  rendered by any_to_str, cut to 200 bytes), contained in a spawned process like any panic. One
  helper, `ir_emit_match_fail`, serves the three match lowerings. With the checker above it is
  reached only through an `any` holding a value of a type the subject's static type did not
  predict. `NOVA_MATCH_STRICT` is gone (stopping is the default).
- *Const patterns* (`resolve_const_patterns`, at parse time before `lower_impure_consts`): a bare
  name that is a `const` in scope becomes the literal of its value (pat_lit/pat_str, evaluated by
  the comptime engine `ce_eval_expr`), so every lowering, the exhaustiveness check and both
  backends see a written-out literal. Scope follows expressions: a top-level const everywhere, a
  local one after its declaration, and a parameter or `let` of the same name in a function shadows
  it (the pattern binds there, as an expression reading the name reads the local). A const whose
  value is not an int or string known at compile time is E1022.
- *One shadowing rule for Some/None/Ok/Err*: a user enum variant or struct of that name wins in a
  pattern as it does at construction (`ir_is_builtin_sum_ctor`, the checker's sum-match mark and
  `ti_ex_family` agree).
- *Payload literals compare* (`ir_emit_lit_test`, used by `ir_destructure_ctor`): int, string and
  range literals in a payload position read the field with its declared type and branch to the next
  arm on a mismatch.
- *A value on every path* (`ti_check_fn_end`, E1021, run after a function body is inferred): a
  function "returns a value" when its own body (not a nested fn or lambda) has `return <value>` or
  its return annotation is not unit. It must not reach its end without one: the walk mirrors
  `ir_lower_last_stmt` (a tail expression is the value of its path unless it calls a function
  whose inferred return type is unit, such as `print`; an `if` needs both branches; a `match` each
  arm; a `while true`/`while 1` with no `break` that leaves it never ends; anything else falls
  off). The error names the function and points at the statement after which it falls off.
  Decision: `main` is exempt (falling off is exit status 0, as in C).
- *Opt-out:* `NOVA_FAIL_OPEN=1`, the roadmap's one-phase migration flag, at compile time skips
  E1021, keeps `const` names binding, counts guarded arms and accepts an open domain or a mix of
  families without a catch-all; at run time it turns the stop back into a warning returning 0 (the
  rendered value is not freed on that path: any_to_str may return the subject's own string).

**Programs that change** (census: every .nova in the repo compiled with the new and the old
compiler; 7,956 files, the rows whose status differs):
- Compiler source: six procedures used `return 0` as an early exit (`move_expr_uses`,
  `nova_check_version_compat`, `nova_pkg_init`, `nova_fmt_file_ast`, `nova_pkg_test`,
  `nova_pkg_install`); now bare `return`. Fixes (f) and (g) above.
- forge: `forge_limits` (two actor loops switched on an op string with no catch-all: an unknown op
  was dropped and its caller waited forever; now a panic naming the op), `forge_http_client`
  (`jar_absorb` early `return 0`). prism: `_kat_prism_caps` no longer prints the kind name of a
  forged capability (that match now stops, which is the fix of the gap the KAT documents).
- `generics_edge_test` now prints `42` and `none` (fix (h)); it passed before only because the
  suite checks the exit status and the fall-through warned.
- Test programs: `_t1probe`, `clusterx`, `test_pkg_get`, `test_pkg_get3`, `test_return_context`
  (early `return 0` in procedures, now `return`); `c01_fuzzfix_golden` (guarded arms gain `_ =>
  ""`; the null fall-through it checked exists only under NOVA_FAIL_OPEN=1); `_neg_type_tests.ps1`
  expects "non-exhaustive match" for the two nested rows (they were E1000 "non-exhaustive nested
  match", now E1009). No repo program used a const name or a payload literal as a pattern.
- Already failing before (E1000 unused variable) and still failing: the `nova_compiler_*.nova`
  snapshot copies in test_programs; they gain E1021 rows too and are left as they are.
- Correctness rows: `probe_match_miss` flips to pass; `print_str_null` and
  `print_str_null_value` become err rows (their fall-through can no longer be written); new err
  rows `fail32_string_open`, `fail32_guard_hole`, `fail32_nested_payload`,
  `fail32_missing_return`, `fail32_loop_end`, `fail32_const_float`, `fail32_runtime_miss`.

**Evidence.** Golden `c01_fail32_golden` (12 checks: const int, negative, string, or-pattern,
payload and local const patterns, a shadowed const, a nested exhaustive enum, a `while true` that
returns, and an unmatched match stopping a spawned process with file:line and the value): the old
build (rc_e102 + rt73, tags on) fails 8 of 12; the new one passes 12 of 12 tags on and off, at -O0
and -O2, in both memory modes. All 85 c01 goldens tags off and on: 84 pass, `c01_hot_call_golden`
fails the same way on the old build (its plugin .so is built only by the suite). Census: every
.nova in the repo (7,956 files) compiled by the new and the old compiler; every status difference
is listed above. Correctness suite: 127 of 127 attempted, 122 pass, 4 xfail (oob, div by zero,
overflow, generic_add: later items), 1 fail (`range_huge`, fails the same on the old build: its
memory limit). Prism KATs tags off: 134 of 134 in both memory modes. Sweep (quick tier plus every
program with a literal or guarded arm, a `catch` or a `const`; 183 attempted): tags on 162 SAMEOUT,
1 FIXED (the golden), 1 BOTHWRONG and 1 BOTHWRONG-WORSE-NOISE (`_kat_properties_audit`, timing
lines), 18 SKIP; tags off 163 OFF-SAMEOUT, 3 OFF-CHANGED (the golden; `_f31_scalar_det` and
`_kat_properties_audit` print elapsed times), 14 FAILDIFF (the 13 `nova_compiler_*` snapshots that
already fail with E1000 and now also list E1021, and `_negty_modctor_nested_missing`, E1000 before
and E1009 now), 3 FAILSAME. Whole POSIX suite, tags on, normal memory mode: 3576 PASS, 0 FAIL (the
first run found `generics_edge_test`, fixed as (h)). check_ir_attrs 0 problems; check_wasm_symbols
PASS. Fixpoint `RECONVERGED on 225f31cf3ef22fdd`.

**Effect on speed, memory and safety.** The check is compile time (a few small list operations
per match arm). Each match's no-arm exit gains an any_to_str call and a two-argument call on a cold
path. Safety: every silent fall-through listed above is now a compile error or a stop naming the
place and the value.

**Feeds and limits later phases.**
- A tuple or or-pattern inside a constructor payload is still lowered as a binder by
  `ir_destructure_ctor` (the checker treats it structurally); the next match-lowering change should
  route payload patterns through one recursive tester (literal, ctor, tuple, or).
- Bool patterns (`true =>`) do not parse; a bool match is written with `if`.
- A const defined from another const (`const B = A + 1`) is not evaluated as a pattern (E1022);
  `ce_eval_expr` would need the constants as its environment.
- A bare `return` in a value-returning function is still allowed (explicit, but a silent 0); a
  later pass can flag it with the same walk.
- E1021/E1022 are new codes here; check them against other batches when folding.
