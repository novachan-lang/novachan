### 8.84 Monomorphization: one clone per call-site type set (Phase 2 item 2.3, 2026-12-21; rebased on §8.85)

**Found by** roadmap Phase 2 item 2.3 and its gate: the study's generic `add(a, b)` called as
`add(1.5, 2.5)` and as `s = add(s, i)` printed 70370664211400 instead of 199999990000000 (and took
2.5 s for 20M calls). `ir_pt_merge` collapsed each parameter whose call sites disagreed to `any` for
every caller, and skipped arguments the IR could not type, so a parameter typed by ONE caller (here
`a`, float from `add(1.5, 2.5)`) was decoded that way for the others: run() unboxed its int `s` as a
float. `cs_hist` (C-23-M1) recorded the instantiations but nothing used it.

**Design.** Each call site of a function with an untyped or type-variable parameter is sent to a
clone keyed by the kinds it passes, and each clone is typed by the existing machinery as if all its
callers agreed.
- *Candidates and keys.* `IrBuilder.ir_mono_params` (set in `_ir_lower_function_body`) names every
  parameter written without a type or with one of the function's own type variables (`fn <T>
  f(x: T)`); only those are keyed, so a declared kind is never second-guessed. Not cloned: externs,
  the entry functions, lambdas, and functions that build closures or take a function's address (their
  lambdas would see two capture kinds). A function used as a value keeps its uniform original for
  those uses; only direct `call` sites move. Imported functions are cloned like local ones (§8.73's
  `gi_id` gets `gi_id$m$int` and `gi_id$m$str`).
- *Sites.* `ir_pt_harvest` reports, for every call to a candidate or clone ("@monoc@"), a "site"
  event: the call's position (block:instruction) and every argument's kind, "any~K" for one the IR
  cannot type with a guess K (`ir_mono_guess`: the one kind a loaded slot's typed stores and, for a
  parameter, its entry kind agree on: `s = 0` then `s = add(s, i)`, or a tail call's `acc`).
  `ir_collect_param_types` hands them out (`chg["sites"]`).
- *Rounds* (driver, `ir_mono_step`). A site whose kinds narrow a parameter the original leaves wider
  goes to the clone of its kinds (an unknown kind still unfilled takes the kind of the checker's type
  variable it shares with a known argument, `ir_mono_fill` on `ti_fn_sig_ir`); the clone's keyed
  parameters are pinned ("@mpin@": fpt holds the key whatever its sites pass, like a declared
  float). The fixpoint (`ir_type_fixpoint`, the driver loop moved out unchanged) is re-run from the
  seeded frt on the original functions with their calls retargeted (`ir_mono_rebuild`; a function
  with no moved call is reused as is) plus the live clones, each inserted after its original with
  the original's facts copied (`ir_mono_seed`: checker return kind, declared parameter kinds,
  declared returns, hetero).
- *The check that makes guessing safe.* Every site of a clone must pass exactly the pinned kinds;
  one that does not goes back to the uniform original and is never sent to that clone again
  (`banned`). The rounds stop when a round changes nothing, so every emitted call to a clone passes
  its key: the guarantee a function whose callers all agree already had. Proposals stop after 4
  rounds (each lets one more level of a generic call chain specialise), checks continue; past 12
  rounds every site goes back to its original with a warning (never hit in the suite).
- *Naming, order, limit.* `<fn>$m$<kind or _ per parameter>` (`add$m$int$int`); `$` is not a NOVA
  identifier character, so no user name collides. Creation order follows function and instruction
  order, so the output is deterministic (the fixpoint holds). At most 8 clones per function
  (`ir_mono_limit`); further type sets stay on the uniform original and the compiler says so on
  stderr once per function.
- *Compile time and the inference cache (one design with §8.85).* Each round restarts the fixpoint
  from the seeded frt. §8.85 had made the fixpoint keep each function's last register types with
  their input signature (`ir_infer_rounds_cached`, shared by the parameter harvest and the return
  analysis); §8.84 had made the consumers' results several deep. The rebase keeps both, as layers
  of one cache (`ir_infer_cache_new`): the harvest observations (psig/pev) and the return verdicts
  (rsig/rres) keep up to 16 (signature, result) entries per function (`ir_cache_find` /
  `ir_cache_put`), so a function whose inputs repeat an earlier round's sequence replays every
  pass without re-inference; the register types (isig/irt) stay ONE entry per function (they are
  the large part: a type per register) and serve a miss in either consumer, so the harvest and the
  return analysis of the same inputs still infer once. The whole cache survives between rounds
  except for functions whose calls moved (`ir_mono_icache`, now including isig/irt); irt is dropped
  after the last round instead of after the one fixpoint. The harvest now takes its seed copy
  (`_pseed`, for `ir_mono_guess`) before `ir_infer_rounds_cached`, which a hit leaves unchanged.
- *The fixpoint.* `ir_type_fixpoint` is the driver loop moved out unchanged; the base's loop (with
  §8.85's cached inference) and the function body were compared line by line after the rebase and
  differ only in the names of their arguments.

**Pre-existing bugs fixed on the way** (each reachable before; clones reach them more often):
1. A type-hash read (`match` on constructors, or a field read on an untyped receiver) of a receiver
   typed raw int, float or bool dereferenced the value: `fn describe(v)` matching constructors,
   called only with 4, loaded from address 4 (base crashes); with clones `describe$m$float`
   crashed c01_fuzzfix_golden. `ir_infer_block` now folds it to 0 (no constructor matches, a field
   read stops with `nova_rt_field_missing`, as for a tagged int).
2. A dynamic return beside a pointer-kind return typed the function by the pointer kind: `fn
   pick(x, d) -> int` returning `x` behind `type_of(x) == "int"` and `d["k"]` otherwise was typed
   list from its only caller's list, and `pick(...) + 1` faulted "'+' with a list" (an imported
   module). With clones, std/gametheory/minimax's `_mm_eval$m$list$_` was typed list and
   `_minimax_test` read a tagged 3 as 7. §8.85 found the same bug from the other side (`return
   d[k]` beside `return ""` typed str) and answers "@uniform@" there; §8.84 had answered "any".
   **Decision: §8.85's rule for both** (`ir_return_type_of`: a dynamic return beside any kind but
   float makes the function uniform). "any" means "no information" to the driver, which then leaves
   frt as it is: a kind an earlier pass concluded while the dynamic return was still typed (a
   parameter typed by its first harvested caller, widened later) would survive, the §8.21 problem
   "@uniform@" exists for, and clones restart the fixpoint more often. "@uniform@" forces frt to
   `any`, so the caller reads the result uniformly whatever the checker or an earlier pass said;
   the checker agrees (an `any` return dominates in ti_ret_join_bind). Cost: a function the checker
   types str/list/dict that also returns a dynamic value gives its callers a uniform result (they
   keep the checker's kind when they bind it to a local). The `pick` check in c01_mono_golden
   passes under this rule, and the compiler's own IR has the same runtime-call count as the base
   (52,483), where §8.84's "any" rule had added 0.8%.
3. The emitter wrote the `nova_rt_list_append_fraw` operand register into the instruction's own
   `args` list; clones share instruction lists with their original, so the next clone emitted read
   an undefined `%_fraw.bN` (8 suite programs failed to link: math3d, nn, _combinations_test, ...).
   It now builds a new list.

**Evidence** (after the rebase onto e4090daf: §8.83 null, §8.85 typed index reads, §8.86).
- Golden `c01_mono_golden` (33 checks, fixture `_c01_mono_mod.nova`): int/float/string `add`,
  run() accumulation, a generic chain (`twice` -> `add`), recursion with a generic accumulator
  (tail call), mutual recursion, a reassigned parameter, `type_of` per clone, a function value and a
  HOF (uniform original), a closure, the clone limit (10 type sets), imported generics, a uniform
  site, the three bugs above. Base (e4090daf built from its source, rt74): 2 FAIL (sum_to float,
  list elements), tags on and off; the `pick` check now passes on the base too (§8.85's rule).
  This build: 33/33, attempted=33 expected=33, tags on, off and NOVA_NO_FULLRC=1, at -O0 and -O2.
- `c01_typed_index_golden`: 20/20 in the same six configurations. Its "dict index missing" check
  expected 0 and failed on the base as well: §8.85 wrote it before §8.83 (a missing key reads as
  null) and the two met only in the base; it now expects null, with a comment.
- All 88 c01 goldens, tags on / off / on + NOVA_NO_FULLRC=1 (-O0): 261 of 264 pass with
  attempted == expected; the other 3 are c01_hot_call_golden (needs the suite's plugins, as before).
- Fixpoint `RECONVERGED on 7edb6df502c70372` (tags on, bootstrap rc_e102: the batch-18 base build
  rc_e103 was killed by the memory limit, see below).
- POSIX full suite (tags on, normal memory mode, this compiler, fresh worktree of the commit):
  `=== POSIX FULL SUITE: 3576 PASS, 0 FAIL (of 3576) ===` (on a host loaded by two other helpers).
- Prism KATs (tools/run_kat_dir.py, tags off): attempted 134 of 134, 134 passed, in both memory
  modes (normal and NOVA_NO_FULLRC=1).
- Sweep (quick tier + `--grep` for kv/tuple loops, `type_of(`, forge_db/forge_orm/sqlite, sqlite
  linked; base = e4090daf built from its source; attempted=269 expected=269, --gate-off-run): tags
  on SAMEOUT 242, FIXED 1 (c01_mono_golden), BOTHWRONG 8 (MySQL/Postgres programs that cannot
  connect here, same output on both builds), BOTHWRONG-NOISE 2 (_kat_ini_parse_audit,
  _kat_properties_audit: timing lines), SKIP 16. Gate off (both memory modes): SAME 132, OFF-SAMEOUT
  110, FAILSAME 16, OFF-CHANGED 11: c01_mono_golden (intended: the base is wrong off too);
  stack-trace addresses only (_bdiag, _copybench, _mydiag, _myzero, _orm_probe2, _nulldrop: equal
  with addresses masked); timing lines only (_kat_orm_batch, _kat_ini_parse_audit,
  _kat_properties_audit, _kat_yaml_parse_audit: equal with the millisecond figures masked). No new
  wrong output.
- Benchmark: ci_bench.py `--only generic --reps 5` (tags on): NOVA 2 ms with the right answer, C
  1 ms, Rust 1 ms, Go 6 ms, problems 0 (the base prints 70370664211400 for the same program).
- The compiler's own IR: one clone (`_is_builtin_type_name$m$str`); runtime calls 52,483 on both
  this build and the base (the shared return-join rule); binary 4.69 -> 4.73 MB (+0.8%).
- Self-compile (each compiler compiling this commit's nova_compiler.nova, user time, 3 interleaved
  runs, load 1.6-3.4): pre-§8.85 (rc_e102, the batch-17 base) 15.64 / 15.33 / 15.16 s; base
  (e4090daf, with §8.85) 14.50 / 14.17 / 14.17 s; this build 15.75 / 15.98 / 15.44 s. So §8.84 costs
  +11% over the base (§8.85 had taken -7.5%), and the two together are +3% over the pre-§8.85
  build. Peak RSS 6.92 / 6.46-6.78 / 7.09 GB. Where it goes (time_ms marks in a scratch build): the
  first fixpoint 3.8 s, then two monomorphization rounds of 1.0 s and 0.6 s, with only 94 extra
  inferences (2,793 vs 2,699): the rounds' cost is the replay itself (every function's signature
  and cached merge on every pass), not re-inference.

**Feeds and limits later phases.**
- 2.4 (generic structs specialised) did not fall out: a struct's field kinds come from
  `@sfkinds@`/`@sf@` keyed by the struct NAME, so specialising `Box<T>` needs a field-kind table per
  instantiation (name the instance `Box$m$int`, seed its `@sf@` entries from the arguments, and make
  `make_struct` / field reads key by instance). The checker's §8.67 per-use field types are the
  input.
- Functions that build closures are not cloned (their lambdas' captures would see two kinds); cloning
  the lambda with its creator is the next step.
- Numeric guesses from the checker are trusted only as guesses (2.1b still stands): the check, not the
  checker, decides.
- Compile time: the remaining cost is the extra rounds (each level of a generic chain is a round,
  and one more round confirms). In the self-compile they re-infer almost nothing; they pay for
  replaying every function on every pass. Two cuts, not taken here: start round k's fixpoint from
  round k-1's frt with only the moved functions' callers reset (needs an argument that the result
  equals a restart from the seed, the reason rounds restart); and find what the self-compile's
  second round moves (its check after round 1 still reports a change; the 0.6 s round 2 then
  settles with the same single clone).
- An unannotated struct parameter (structs_u: `fn add(a, b)` on `P`) is typed P by its one caller,
  but its field reads keep the owner guard and an rc_inc (1.5x slower than the annotated version,
  identical IR before and after this change): the guard could be dropped when fpt names the struct.
