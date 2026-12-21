### 8.80 Fuzz findings and two soundness holes: value `match` with no arms or no matching arm, from_json without a type, struct tests on non-structs, `-` on strings, the forge forwarders (Phase 1, 2026-12-21)

**Found by** worker 2's fuzz triage of 2026-12-15 (correctness rows `fromjson_unknown_type`,
`match_let_no_arms`, `match_return_no_arms`, lines in `tools/fuzz/known.txt`), the nightly fuzz run
of 2026-12-20 on master f7e9bed6 (run 50696525225, both shards: 8 distinct mutate findings), and
two items §8.78 left open (field reads on untyped parameters; the forge wrappers now E1012).
Reproduced with rc_e101 + rt72, tags on (and off where noted):

1. `let a = match t` / `return match t` followed by an ordinary line: no error, invalid IR
   (`use of undefined value '%endif2'`, `'%slot.__mexpr_1'`).
2. `let p: Nope = from_json("1")` and `let p = from_json("1")` in a file with ONE struct `Pt`:
   compiled, and called `Pt__from_json` on the input (printed `Pt { x: 0 }`). With no struct it
   was already E1019 (§8.77); the one-struct case went through the sole-method rule first.
3. `fn g(v)  v.x` then `g(5)`: segfault (the 3.6 owner guard loaded the type hash from address
   11, the tagged 5); a value match on constructors with an int subject (`describe(5)` where
   `describe(v)` matches `Circ(r)`, `Rect(w, h)`, `_`): the same segfault. `fn setx(v)  v.x = 9`
   was not checked at all: `setx(7)` segfaulted, `setx("abc...")` wrote into the string. A field
   two types declare at different slots, read from `true`, gave a silent 0.
4. Fuzz `destructure_test.nova` line 15 `+` -> `-`: `"area=" - str(r * r)` type-checked as a
   string and subtracted two addresses; printing the result crashed in `puts` (ASan SEGV). The
   same for `/`, `%`, `**` and unary `-` on a string, list, dict or tuple.
5. Fuzz `match_guard_test.nova` (line 18 deleted; lines 6 and 20 swapped): `fizzbuzz(7)` where
   `fizzbuzz(n)` is `return match n` with guarded string arms and no catch-all: print read
   address 1 (ASan SEGV in puts, still with this branch's null-safe `nova_rt_print_str`).
6. `_kat_lfu_cache`, `_kat_query_builder`, `_kat_state_machine`: E1012 (`fn lfu_new(c) return
   lfu_new(c)` in the forge module redefines the std function it imports).

**Cause.**

1. `parse_match_expr` stopped at the first token that cannot start a pattern and never checked
   that it had read an arm, and it had no column rule: the statement form (`parse_match_stmt`)
   ends its arms at the indentation of the line holding `match` (`arms_end`) and reports "match
   has no arms"; the value form lowered an empty match.
2. The typed-let rewrite turns `let x: T = from_json(s)` into `T__from_json(json_decode(s))` only
   when T is a declared struct. Otherwise the call stayed `from_json(...)`, and the call lowering
   tried the sole-method rule before the E1019 stop: the derived `Pt__from_json` made
   `from_json` a method name of exactly one type, so the call went to it.
3. Every struct test on a value of unresolved type reads slot 0 (`field_get __type_hash`): the
   owner guard of a field read, and the constructor test of a match. The inline read checked
   only for null, so a tagged int (odd) was dereferenced. Field WRITES had no owner guard at all
   (the read side got one in 3.6), so the flat-map slot was stored into whatever the receiver
   was. The by-name read (`nova_rt_field_get_strict`) stopped only for a struct lacking the field
   and returned the legacy 0 for every other receiver.
4. `ti_infer_expr` typed `+ - / % **` by unifying the operands and returning the left type, with
   no check that the operator applies to it (`+` concatenates strings and lists; the others are
   numeric only, or a struct's operator method). Unary `-` returned its operand unchecked.
5. The value match's no-arm default stored `const_int 0` (C-04 kept the historical 0); the
   untag pass types every int constant int (§8.21 keeps even `null` an int there), so the store
   into the uniform `__mexpr_` slot tagged it to 1, which a string consumer took as an address.
   The statement form returns a literal raw 0 and was right (`print_str_null` row).
6. Blocker-13 (0b989dcf, 2026-08-08) turned these three forge modules into "thin wrappers" over
   std modules that define the SAME function names with a different contract (forge's `lfu_get`
   returns `Result` and counts hits; std's returns 0 on a miss; forge's `fsm_send` returns
   `Result<dict>`, std's a string; forge's `qb_select(q, field)` vs std's
   `qb_select(table, columns)`). In NOVA's one function namespace the forwarders called
   themselves; the link failed and since §8.78 the compile does.

**Fix.** (`nova_compiler.nova`, `nova_runtime.c`, comments tagged C-01 §8.80.)

- `parse_match_expr`: arms end where `arms_end` says (column of the arm against the line that
  holds `match`), and an empty value match is the statement form's E0001 "match has no arms;
  provide at least one pattern arm", pointing at the `match`.
- Call lowering: `from_json`, `from_json_safe` and `form_as` still present after the typed-let
  rewrite stop with E1019 before the sole-method rule (`ir_stop_unlowered_builtin`, which names
  the line and function); the reason now says the annotation "must name a declared type".
- `ire_emit_inst` `field_get`: the `__type_hash` read takes the slow (0) path for a value that is
  null OR odd (`and v, 1`; a struct is at least 2-byte aligned, every int in a uniform slot is
  odd with tags on). Hash 0 matches no owner and no constructor: a field read stops in
  `nova_rt_field_missing`, a match goes to its catch-all. Only `__type_hash` reads change; typed
  field reads keep the one null test.
- `ir_lower_assign_target` (`member`): a write through a receiver whose type neither the local's
  record nor `ir_expr_struct_type` resolves goes through `ir_guard_field_owner` first, as the
  read does (not for by-name writes, slot -1, which the runtime resolves and no-ops on a
  non-struct, and not for names a `@repr(C)` struct declares, which have no hash slot).
- Runtime: `nova_rt_field_missing` names a tagged int ("field 'x' used on an int, which has no
  fields") without looking it up as an address; `nova_rt_field_get_strict` also stops for a
  tagged int and for a heap value the allocator knows is not a struct (string, list, dict, box).
  A value the heap does not know (a stack struct) keeps the lookup's answer.
- Checker: new `ti_check_arith_operand`: `-` (binary and unary), `/`, `%`, `**` on a string,
  list, dict or tuple is E1000 "operator '-' is not defined for string; it takes numbers". `*`
  with a string or list on one side constrains the other side to int (the repeat count).
- Value match fall-through: the slot gets the result of the `nova_rt_match_fail` call (a raw 0)
  typed `any`, the absent value the statement form returns, so a string consumer reads "" and an
  int consumer 0, in both modes.
- forge: the three modules keep their own implementations again (the pre-0b989dcf code for
  query_builder and state_machine; lfu_cache rewritten, because its old eviction overwrote the
  value with "" and left the key resident, so an evicted key read back as `ok("")`). Each says
  why it does not import std. `_kat_lfu_cache` gains an eviction check.
- `correctness/MANIFEST.txt`: the three xfail rows pass (with `.errre` sidecars naming line and
  message); six new pass rows (`fromjson_one_struct`, `field_read_int`, `field_write_int`,
  `field_read_owners_bool`, `string_sub`, `print_str_null_value`). `tools/fuzz/known.txt`: the from_json and value-match
  lines removed.

Decisions taken (owner preference: ordinary decisions made here and reported):
- **Field on an unconstrained parameter: a run-time check, not a "has field x" constraint.** A
  constraint would need qualified type schemes: a predicate carried on the quantified variable
  through generalization and instantiation and discharged when the variable meets a concrete
  type, including `any` (which must pass) and two struct types that both declare the field
  (which must both pass: `fn gx(v) v.x` over `A` and `B` is a valid NOVA program today). That is
  row polymorphism in the HM core, a RED change for one diagnostic. The run-time check already
  existed for every struct receiver (3.6 owner guard); only non-pointers escaped it. With the
  odd-value test it is complete with tags on (every value reaching the read is checked; cost two
  instructions on the slow-path test that already existed) and never rejects a valid program.
  Tags off (legacy, removed at roadmap 1.9) catches odd ints only: an even raw int is still
  dereferenced there.
- **Indexing an unconstrained parameter stays a 0, not a stop.** `nova_index_get_at` returns 0
  for a non-indexable value by documented design (a malformed `json_decode` result indexed as
  `msg["type"]`), memory-safely; changing it is the out-of-range-index policy that the
  `probe_oob` row (roadmap 3.4) settles for lists, so it is left to that row.
- **`from_json` in `return from_json(s)` of a function declared `-> Pt` is now E1019** (it worked
  only through the one-struct accident, and only with exactly one struct). No program in the
  repository used it: every `from_json`/`from_json_safe`/`form_as` call is a typed let.
- **`-` on strings is a type error**, like Python's `TypeError: unsupported operand` and Rust's
  missing `Sub` impl; structs keep their operator methods (`T__sub`), `any` operands are not
  checked.
- **forge keeps its own Result API** instead of adopting std's contract: the KATs and any user of
  these modules depend on `Result`, hit counts and `fsm_current`, which std does not have.

**Evidence.**
- Golden `test_programs/c01_fuzzfix_golden.nova` (23 checks): constructor matches through an
  untyped parameter with int, negative int, bool, float, string and list subjects; field reads
  through untyped parameters of a field two types declare at different slots and of one declared
  at one slot by two types; writes through an untyped parameter; `let a = match` and
  `return match` with a nested value match; a value match no arm matches; typed from_json; string and list repeat; arithmetic.
  Old build (rc_e101 + rt72): segfault, tags on and off. New build: `attempted=23 expected=23`,
  exit 0, tags on and off at -O0, -O1 and -O2, and NOVA_NO_FULLRC=1 both modes.
- Correctness suite (run_correctness.py, this compiler + runtime source): `attempted 120 of 120:
  PASS 115, FAIL 0, XFAIL 5, XPASS 0, MISSING 0, SKIP 0`, default memory mode and
  NOVA_NO_FULLRC=1. The 5 xfail rows are the open probes (oob, match miss, div zero, overflow,
  generic_add), unchanged. Old build (rc_e101 + rt72 source) on the 9 rows this section flips
  or adds: all 9 FAIL (negative control; `fromjson_unknown_type` was already E1019 there since
  §8.77, with the older reason text, so only its message differs).
- The 8 nightly findings (7 distinct programs), rebuilt as the nightly builds them (clang
  -fsanitize=address,undefined program, gcc-sanitized runtime) with this compiler:
  destructure_test is a compile error; match_guard_test x2 give no report (old: SEGV at
  address 1, also with this branch's runtime); match_test and bootstrap_14_multireturn give no
  report (master f7e9bed6 lacked this branch's null-safe `nova_rt_print_str`, 728fd78a; these
  print a null string, ""); the two runtime ones reproduce (below).
- forge KATs (`_kat_lfu_cache`, `_kat_query_builder`, `_kat_state_machine`), home with forge in
  lib: PASS tags off and on, and NOVA_NO_FULLRC=1 (they were E1012).
- All 84 `c01_*` goldens, tags off and on (168 runs): 166 pass; the two misses are
  `c01_hot_call_golden` both modes, which needs the `_hot_*` plugin objects the harness builds
  (as in §8.78).
- Fixpoint: RECONVERGED on fe75716d1c5469d2 (`reconverge_mode.sh ... on`, seeded by rc_e101).
  The compiler's own IR: 918 type-hash reads gain the odd test; it has no untyped field read or
  write, so no new guard.
- Sweep `--grep '(?m)=\s*match\b|return match\b|from_json|form_as|forge_lfu_cache|forge_query_builder|forge_state_machine|fuzzfix'`
  (148 programs, attempted=expected=148): tags on SAMEOUT 141, FIXED 1 (the golden), BOTHWRONG 1
  (`_f31_scalar_det` prints its elapsed time), SKIP 5 (sqlite programs, covered by the next
  sweep); gate off OFF-SAMEOUT 146 both memory modes, OFF-CHANGED 2: the golden (old build
  segfaults) and `_f31_scalar_det` (timing). ORM/SQLite sweep `--grep '(?m)forge_db|forge_orm|sqlite'`,
  sqlite3 linked (181 programs, attempted=expected=181): tags on SAMEOUT 170, BOTHWRONG 8 (the
  same on/off differences in base and candidate), FIXED 1, SKIP 2; gate off OFF-SAMEOUT 170,
  FAILSAME 2, OFF-CHANGED 9, each rerun by hand old against new: panic stack-trace addresses
  (`_myzero`, `_mydiag`, `_nulldrop`, `_bdiag`, `_orm_probe2`, `_copybench`), timings
  (`_kat_orm_batch`, `_f31_scalar_det`) and the golden. Both sweeps ran with the final compiler.
- Prism KATs (run_kat_dir): 134 of 134 passed, and 134 of 134 with NOVA_NO_FULLRC=1.
- `check_ir_attrs`: 0 problems; `check_wasm_symbols`: PASS (1466 runtime functions, both modes).
- Whole POSIX suite (tags on, normal memory mode, this compiler, fresh worktree of the commit):
  `=== POSIX FULL SUITE: 3576 PASS, 0 FAIL (of 3576) ===`.

**Effect on speed, memory and safety.** A typed field read and a typed write are unchanged. A
match on constructors and an untyped field read pay one `and` and one compare more on the
type-hash test (918 sites in the compiler itself); an untyped field write now pays the owner
guard the read already paid (a hash load and one compare per declaring type, no call on the
success path). No allocation changes. Safety: no value of unresolved type is dereferenced as a
struct by a field read, a field write or a constructor match with tags on; a field of a
non-struct stops with a message naming the field; `string - x` no longer reaches the backend.

**Feeds and limits later phases.**
- Runtime-only fuzz findings (worker 2's area, not changed here): `sleep(9223372036854775807)`
  overflows `now + ms` in `nova_sched_park_sleep` (UBSan, `_green_dte` mutant); `"ha" *
  9223372036854775807` overflows the size in `nova_rt_repeat` and memcpy writes through a wild
  pointer (ASan use-after-poison, `_strmul_probe` mutant).
- The print_str findings come from two language rules this section does not change: a match no
  arm matches yields the absent value with a warning (row `probe_match_miss`, xfail, roadmap)
  and a function that falls off its end on one path returns 0 where its other paths return a
  string. Both print an empty line now (master needs this branch's runtime for the second).
- A value `match` whose arm patterns are `true`/`false` does not parse (keywords are not accepted
  as value-match patterns; the statement form takes them). Pre-existing: the old build gives an
  indentation error, this one also says "match has no arms".
- Tags off: an even raw int that reaches a struct test is still dereferenced (no tag bit to test).
- Constructor patterns do not constrain an untyped match subject, so `describe(5)` type-checks;
  it is now safe at run time (catch-all arm), not a compile error.
