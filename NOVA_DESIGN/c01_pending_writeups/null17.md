### 8.83 null is its own value (null safety stage 0) (Phase 1, 2026-12-21)

**Found by** the owner's decision on the §8.65 question (null safety stage 0, ROADMAP "Null safety in
three stages"): `null` becomes its own value, separate from 0, with its own type, and `Option<T>` is the
same optional as `T?` with one word, `null`. Repro on the base build (rc_e102 + rt73), both tag modes:
`0 == null`, `null == 0`, `isn(0)` (an untyped `x == null`) and `{"z": 0}["z"] == null` were true;
`str(null)` was `0`, `str([0, null])` was `[0, 0]`, `type_of([0, null][1])` was `int`;
`ed_write(0)` was `nil` and `mp_encode(0)` began `c0`; `ed_parse("[1 nil 2]")` printed `[1, 0, 2]`;
`let c: int? = null` matched `Some(0)` (tags off) or crashed (tags on); `none == null` and
`is_none(null)` were false; `unwrap_or(null, 7)` was 0. The new golden fails 21 of 34 checks in each
mode on that build.

**Cause.** `null` lowered to `const_int 0` (`ir_lower_expr`, the `"null"` arm) and was typed `any`. With
tags off that is the int 0's own word, so no consumer could tell them apart; with tags on the compiler
re-tagged it as the int 0 at every edge on purpose (§8.21) to match tags off. The runtime already had a
distinct null (the pinned `NOVA_BOX_NULL` singleton, `nova_rt_null`, falsy and 0 in arithmetic, equal only
to itself), reachable only from JSON decode or the `NOVA_FIRSTCLASS_NULL=1` experiment, and two runtime
egress points turned it back into 0 (`nova_rt_unbox_elem_slow`: a container element; nothing mapped it
for a typed int parameter except by its address).

**Representation chosen: the `NOVA_BOX_NULL` singleton, in both tag modes** (not the raw 0 word). The raw
0 works only with tags on (tags off it is the int 0), and with tags on it is also what an unset field, a
function that ends without a value and a C NULL already are; the singleton gives the same answers in
both modes and is already what JSON null, printing (`null`), `str`, `type_of`, `json_encode` and
hashing use. Pointer-kind slots keep raw 0 as their unset value; `== null` accepts both there.

**Fix.**
- Compiler: the `null` literal (and the parser's no-value placeholder, same Expr) lowers to
  `nova_rt_null()`; the experiment switch is gone, `NOVA_FIRSTCLASS_NULL` is no longer read or keyed.
  Reads that can miss always use the `_abs` twins (`ir_absent_sym`): a missing dict key, a field read
  by name, a key read off a non-container are null, as the experiment had it.
- Compare edge (both modes, `ir_infer` rewrite): `x == null` / `!=` decided by x's kind: a typed int,
  bool or float folds to the constant false/true; a pointer kind calls `nova_rt_eq_null_ptr` (raw 0 or
  null or an Option none); anything else calls `nova_rt_eq_null` (null or none, and with tags on the raw
  0 a uniform slot holds only for absence). The §8.21 int-0 handling is removed. `return null` is a
  dynamic return (beside an int the function is uniform, so the null reaches the caller; it was typed
  int and returned 0).
- One optional: a match with a `Some`/`None` arm reads its tag through `nova_rt_option_tag` (null and
  the missing raw 0 are None) via one helper, `ir_emit_match_tag`, used by the three match lowerings;
  `is_none(null)`, `unwrap(null)` (panics "on None"), `unwrap_or(null, d)` and `none == null` follow.
  `none` itself is still its Option cell (prints `None`); folding it into the singleton is left for the
  niche-layout work so no printed output changes here.
- Type: `nt_null()` is the literal's type, kind `any` with name `null`, so stage 0 adds no type error;
  `ti_type_str` shows `null` (hover, messages) and `ti_type_str_k(.., false)` keeps
  `ti_export_ir_types` blind to it, so no IR type changes from the new type.
- Runtime: `nova_rt_unbox_elem_slow` keeps the null box; `nova_rt_untag_int` (tags on) and
  `nova_rt_bool_raw` (tags off) give 0 for null at a raw-int place (an int parameter got the cell's
  address, 70368744178409); `nova_rt_type_name(null)` is `null` (was `bool`); `nova_rt_eq` treats null
  and an Option none as equal; `nova_index_get_at` takes the non-indexable answer from its caller (0
  legacy, null for `_abs`). `nova_is_null_value` (one pointer compare; the singleton is never copied)
  keeps `is_some`/`is_none`/`option_tag` readonly.
- Decisions recorded: `is_null(x)` stays the POINTER/handle test (address 0 or null), so `is_null(0)`
  is still true while `0 == null` is false (reverting it broke FFI handle goldens). `std/core/validate`
  `v_required` is a presence test: 0 and false now pass (its doc said they failed only because null
  shared their bits). `std/debug/inspect` `di_is_truthy` gets its own int-0 case (it relied on
  `0 == null`). An out-of-range list index stays 0 (1.6 decision kept).
- Where tags off cannot match tags on: a raw 0 in a uniform slot is the int 0 with tags off and
  absence with tags on, so a value that reaches a uniform slot as raw 0 for "no value" (a function that
  ends without returning one) is `== null` only with tags on. Every null the language makes (literal,
  missing key/field, JSON, decoders) is the singleton and answers the same in both modes.

**Changed outputs in the repo's tests (all: null vs 0 was the bug).** First sweep, before the test
updates and the is_null revert: 491 programs (quick tier + every program using
null/none/is_null/Option/json/edn/msgpack/ORM), tags off 35 changed, tags on 0 regressed. Each was
reviewed:
- Test expectations that pinned `null == 0` / `null == false`, updated with a §8.83 comment:
  `c01_null_edge_golden` (20 wants flipped, e.g. `stored null == 0` now false, `match 0` on null is
  `other`, `index_of([5, 0], null)` is -1, `null_or_bool(0)` prints `null`), `c01_eq_repr_golden` (a
  missing key is no longer `assert_eq` 0 or false; a key off a non-container is null),
  `c01_review_edge_golden` (null and a missing key are not `false`), `_tdiff_test` (0 != null),
  `_kat_validate` (v_required(0)/(false) pass), `rtti_any_test` (non-struct `field_get` is null, was
  compared to 0), `index_soundness_test` (non-container key read and missing int key are null),
  `kat_ubjson_test` (bare null encodes `Z`, was `i8 0`), `messagepack_adv_kat` (bare null is nil `c0`,
  was `00`).
- Library code that relied on `0 == null`, fixed (in the canonical `std/` and the installed
  `nova-compiler/std/` copy): `std/debug/inspect` `di_is_truthy(0)` (`_kat_testing_debug_web`),
  `std/combinatorics/derangement` `der_partial` tested a missing key with `== 0`
  (`_derangement_test`, found by the whole suite); now `not in`. `_coap_msg_test` pinned
  "missing key = 0" and now expects null. A heuristic scan of std, lib, forge and prism for
  `d[k] == 0` / `!= 0` on a dict variable found 35 sites; all but derangement read keys that are
  always initialised, so they are unaffected.
- Probes/KATs whose printed value is now the right one: `_nullcmp`, `_nullprobe`, `anyread_probe`
  (null prints `null`, type `null`, `0 == null` false), `_kat_null_absence` (3 FAIL -> 0),
  `_kat_ubjson_fix` (`Ok(null/0)=null`), `_exf_forge_orm` (an aggregate over no rows is SQL NULL:
  `[null]`, was `[0]`), `c01_null17_golden`.
- Unchanged in substance: `_bdiag`, `_copybench`, `_mydiag`, `_myzero`, `_nulldrop`, `_orm_probe2`
  (pre-existing crash, only stack addresses differ), `_f31_scalar_det`, `_kat_ini_parse_audit`,
  `_kat_orm_batch`, `_kat_properties_audit`, `_kat_yaml_parse_audit` (timings),
  `adv_ubjson_sentinel_v2`, `plistmagicguardprobe`, `phase75_ffi_test`, `validate`,
  `c01_bool_uniform_golden`, `c01_byval_golden`, `c01_coll_is_null_golden` (changed only by the
  intermediate is_null change, which was reverted; same output as base now).

Final sweep on the final build, widened to 698 programs (adds every program comparing an index read
with 0), attempted=698 expected=698: tags on 643 SAMEOUT, 15 FIXED, 14 BOTHWRONG (already split on the
base: crash traces, timings), 26 SKIP, 0 new wrong output; tags off 644 OFF-SAMEOUT, 25 FAILSAME, 29
OFF-CHANGED = the 15 FIXED above (updated expectations and corrected probes, now equal in both modes)
plus 14 whose diff is only a clock, a timing or stack addresses (`_stk_diag`, `_stk_nosleep` and
`messagepack_perfscale_kat` join the list above in that class).

**Evidence.** Golden `c01_null17_golden.nova` (34 checks): base build 21 FAIL tags off, 21 FAIL tags
on; this build 0 FAIL, attempted=34 expected=34, tags off and on x -O0/-O2 x FULLRC and
NOVA_NO_FULLRC=1 (8 configurations). The 35 changed programs re-run on the final build: tags on equals
tags off for every one (no new mode split). Prism KATs (tags off): 134/134 passed, both memory modes.
check_ir_attrs 0 problems, check_wasm_symbols PASS, check_cache_key PASS, check_builtin_kinds PASS.
Whole POSIX suite (tags on, normal memory mode, final compiler, fresh worktree of the final commit):
3576 PASS, 0 FAIL of 3576 (the first run, before the derangement / coap / canonical-std commit, was
3573 PASS with exactly those three failing).
Fixpoint RECONVERGED on a927e980a67d084f (final sources). Self-compile peak memory 5.9 GB (base 6.2 GB).

**Effect on speed, memory and safety.** A null literal is one call (`nova_rt_null`, lazily made once);
`x == null` on a typed scalar is now a constant, on a uniform value one call as before. A Some/None
match reads its tag through a call instead of an inline load. Safety: null can no longer be read as a
pointer by an int consumer, and 0/false are no longer silently "absent" to serializers and validators.

**Feeds and limits later phases.** Stage 1 (warnings, narrowing) can find every null by `nt_is_null`.
Not done here: `none` as the singleton itself (niche layout, changes `print(none)`), `dict.get`
returning `T?`, the absent raw 0 that a function ending without a value returns (tags off reads it as
0), and any runtime builtin that still answers a raw 0 for "missing" into a uniform slot (null only
with tags on, by the rule above).
