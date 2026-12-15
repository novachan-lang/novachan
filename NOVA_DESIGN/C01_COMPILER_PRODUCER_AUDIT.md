# C-01 Compiler Producer Audit (2026-09-18)

**Status: AUDIT + GATE INFRASTRUCTURE ONLY. No producer/tag-emission logic added. No gate
flipped. `NOVA_EMIT_TAGS` stays unset (=off) everywhere.**

> **Update 2026-12-14 (roadmap 1.8, C01_GAP2_UNTAG_PASS.md §8.74):** both gates are now ON by
> default. Unset `NOVA_EMIT_TAGS` means tags on; `NOVA_EMIT_TAGS=0` with a `-DNOVA_TAGS_ACTIVE=0`
> runtime is the tags-off build, supported until roadmap 1.9. The text below is the 2026-09 state.

This is the COMPILER-side counterpart to `C01_RUNTIME_TAG_SAFETY_AUDIT.md` (the runtime side,
closed 2026-09-18). That document proved the runtime is tag-*correct* once every `any`-bound int
arrives tagged. This document answers the question the runtime audit could not: **where, in
`nova_compiler.nova`, does a raw (untagged) int currently cross into an `any`-typed slot, list
element, dict value, struct field, channel payload, or call argument — every site that Stage 2
must make tag on write.**

Two prior attempts (2026-09-18, documented in `C01_TAGGED_VALUES_MIGRATION_PLAN.md`) stopped at
this exact step because the list could not be certified complete, and because they believed the
compiler runs the box-insertion logic through **two independent codegen backends** that must be
fixed in lockstep. Both attempts declined to flip the gate, correctly. **The "two backends"
premise is corrected below (§1) — it is real in effect but wrong in shape**, which changes how
the next attempt should scope its own edits, so it is reported first and in full, not folded
quietly into the producer table.

---

## 0. Methodology

Every producer claim below was verified by **reading the code that runs it**, not by grepping for
a name and assuming. For each candidate site: (a) confirm which function contains it and whether
that function is reachable from `compiler_main()`; (b) read the existing FLOAT-boxing logic there
in full (NOVA already ships a working float-boxing catalogue — VALUE_MODEL_OVERHAUL.md's G1-G6 —
so every site that boxes a float is mechanically checked for whether an analogous INT branch
exists); (c) where no float precedent exists, trace the op from its emission site
(`ir_emit_inst`/`ir_emit_side` in the IR builder) through to how it is consumed, to confirm no
other pass already handles it.

The C-side audit's methodology (mechanical grep → manual supplement → dependency-following) does
not transfer directly here, because the compiler's box/tag insertion is not implemented as calls
into a small fixed set of discriminator primitives (`nova_mem_find_tag` et al.) — it is
implemented as **per-op special cases scattered through three different functions**, so the
search had to be driven by op name (`add`/`call`/`dyn_call`/`slot_store`/`make_struct`/
`field_set`/`make_list`/`make_closure`/`index_set`/`eq`/`neq`/`lt..ge`/`return`) against the float
catalogue's own coverage, cross-checked against where each op is actually emitted by the IR
builder (`ir_emit_inst`/`ir_emit_side` call sites) to make sure no site was missed because it
never reaches the inference/emission code at all.

---

## 1. CORRECTION: there is ONE live codegen backend, not two

The migration plan's Stage-2-Attempt-#2 block states: *"THERE ARE TWO INDEPENDENT CODEGEN
BACKENDS, and they box differently. `emit`/`cg` drives box insertion through `ir_infer_block`
keyed on `fpt`/`ir_reg_type`; `ire_line` does its OWN boxing inline during text emission via a
completely different mechanism."* This document verified that claim by finding what `emit`/`cg`
actually is, and it is **not a second backend**:

- `type CodeGen` (`nova_compiler.nova:6143`) and its ~5000 lines of AST-walking codegen
  (`codegen_expr`, `codegen_binop`, `codegen_stmt`, `emit_function`, `emit_nova_main`,
  `emit_main_entry`, `emit_module_header`, …, spanning lines ~6143–11130) are **entirely
  unreachable**. Its sole constructor, `new_codegen()` (`:6160`), is never called anywhere in the
  file — confirmed by grepping every `CodeGen(` construction site (exactly one: inside
  `new_codegen` itself) and every caller of `new_codegen()` (zero).
- The compiler's own source explains why, in a comment at `nova_compiler.nova:36356-36358`:
  *"C-17: the `--old` flag (legacy non-IR backend: no type checking, discarded parse errors,
  global last-wins field map) is REMOVED. `--ir` is kept as an accepted no-op prefix for
  compatibility (IR is the only pipeline)."* Every call site of `nova_compile_file(...)` — `run`,
  `build`, `compile`, `emit`, `wasm`, `bench`, `repl`, `self-test`, and the legacy no-flag
  path — hardcodes `let use_ir = 1`; the `use_ir` parameter threading through
  `nova_compile_file` is vestigial. `nova_compile_file`'s own comment confirms it directly:
  *"use_ir is retained in the signature for call-site compatibility, but the IR pipeline is the
  ONLY backend — the legacy compile() path was removed."*
- `compiler_main()` prints `"NOVA v... (self-hosted, IR pipeline)"` for `nova version` — the
  compiler describes itself as single-pipeline.

So `emit`/`cg` is dead code left in the file after a flag removal, not a second live target for
Stage 2 edits. **Nothing in `type CodeGen`/`codegen_expr`/`codegen_binop`/etc. needs a tagging
edit, ever** — it cannot run.

### What the prior attempt actually found (real, just mis-attributed)

The underlying technical observation — *box/tag insertion is NOT implemented once* — is correct
and important; it is just implemented as **three mechanisms inside the one live pipeline**,
not two backends:

| Mechanism | What it is | Where |
|---|---|---|
| **(A) `ir_infer_one`** | Per-instruction TYPE INFERENCE that also REWRITES an instruction's `op`/`value` to pick a specialized runtime entry point (e.g. `nova_rt_list_append` → `nova_rt_list_append_fbox`) based on the STATIC type of an argument. Runs once per instruction, called from inside `ir_infer_block`'s loop. | `nova_compiler.nova:22529-23426` |
| **(B) `ir_infer_block`** | A shared, PRE-EMISSION IR-rewriting pass that INSERTS NEW INSTRUCTIONS (`call @nova_rt_box_float`) into the instruction stream ahead of the instruction that needs a boxed operand. Runs 1-3x per function to a fixpoint (float-slot inference needs the extra passes), called from `ir_infer_types`, which is the ONLY entry point BOTH the emission driver (`ire_emit_function`'s caller) and the analysis-only `ir_analyze_return_type` use. | `nova_compiler.nova:23459-23802` |
| **(C) `ire_line`-only inline emission-time logic** | Box/tag decisions made DURING TEXT EMISSION itself, with NO corresponding IR instruction ever inserted by (A) or (B) — i.e. genuinely independent of the shared pass, using the emitter's OWN LOCAL tracking dicts (`ire_reg_types`, `ire_const_float`, `ire_proven_float`, `ire_load_origin`) rather than the shared `rt`/`st`/`frt`/`fpt` dicts (A)/(B) use. | `IrEmitter`/`ire_emit_function`, `nova_compiler.nova:24815` onward — specific sites in §3 |

(A) and (B) run identically regardless of what the program is being compiled FOR (native or
wasm; `IrEmitter.target` only changes a few unrelated things like stack-guard calls) — so there is
no wasm-vs-native split to worry about either; `nova_runtime_wasm.c` `#include`s the same runtime,
and the SAME `ire_line` emitter handles both targets.

**Why this correction matters for Stage 2 scoping:** the prior attempt's plan implied *every*
producer fix is "really two independently-reasoned fixes that must agree" (backend parity). That
is not the shape of the real risk. The real risk is narrower and different: **mechanism (C) sites
have NO shared-pass counterpart to keep in sync with — they are not a second, parallel
implementation of the same box/tag insertion; they are the ONLY implementation for whatever they
cover, and if a (C) site is missed, there is nothing else that catches it.** That reframes "audit
completeness" from "check two backends agree" to "enumerate mechanism (C) sites exhaustively,
because they are singly-guarded, not doubly-guarded."

---

## 2. Producer catalogue — mechanism (A)/(B), the shared pass

Every row already has a FLOAT precedent that works today; the entry marks whether an analogous INT
branch exists.

| # | Op / call | Mechanism | Line(s) | Float handling today | Int handling today | Gap for C-01 |
|---|---|---|---|---|---|---|
| 1 | `call` to any fn with an `fpt`-recorded param, param kind `any`/`val`/unknown | (B) | 23490-23545 (originally ~23490-23545, confirmed at current line numbers) | Boxes a statically-`float` arg (`nova_rt_box_float`) unless the callee's declared param is a concrete `float` (math-intrinsic raw-double ABI) | **None.** A statically-`int` arg to an `any`/`val`/unresolved param is pushed through unchanged (`push(new_args, a)`, the plain `else` branch) | Add: `int` arg + unresolved/`any`/`val` param ⇒ tag. Mirrors the `do_box` branch exactly; needs its own `do_tag` flag alongside `do_box`/`do_itof`/`do_norm`. |
| 2 | `call nova_rt_channel_send` / `_send_move` / `nova_rt_pid_send` | (B) | 23575-23586 | Boxes a `float` payload (`args[1]`) | **None.** | Add an `else if ir_reg_type(rt,args[1])=="int": tag` branch. Confirms/corrects the plan's "channel send has NO insertion pass at all" — false for the LOCAL send path (float IS handled); the gap is specifically the missing INT branch, not total absence. See §4 for the DISTINCT remote/distributed path, which is a separate, and genuinely fully-open, question. |
| 3 | `call nova_rt_format_one` / `nova_rt_ok` / `nova_rt_err` / `nova_rt_some` (arg0) | (B) | 23587-23614 | Boxes a `float` arg0 | **None.** | Same shape as #2. An `ok(5)`/`err(5)`/`some(5)` with a statically-int `5` needs arg0 tagged before the call. |
| 4 | `dyn_call` args (index ≥ 1) | (B) | 23615-23637 | Boxes a `float` arg | **None.** | Confirms the plan's "`dyn_call` is a widen point the float catalogue doesn't name" finding — it DOES name it for floats (this exact branch), the gap is the missing int case. HOF float-ABI fix from 2026 did not extend to int. |
| 5 | `add`/`sub`/`mul`/`div`/`mod`, result type `any` (dynamic arithmetic) | (B) | 23638-23664 | Boxes a `float` operand | **None.** | A statically-`int` operand flowing into `nova_rt_add` etc. when the RESULT is `any` (the only case that reaches this branch — see `arith_dyn` gate) needs tagging. Directly composes with the runtime audit's finding #2-7 (`nova_rt_add/sub/mul/div/mod/neg` have decode-in but no re-tag on output) — this compiler-side gap is upstream of that one: if the operand itself isn't tagged going IN, the runtime's Stage-1 decode-in logic (`if NOVA_TAGS_ACTIVE && (a&1))`) cannot even fire correctly, since an ordinary raw int can coincidentally be odd. |
| 6 | `slot_store` into a slot typed `any`/`val` | (B) | 23665-23681 | Boxes a `float` value | **None.** | Same shape. Every `let x: any = 5` / loop-carried accumulator widened to `any` needs this. |
| 7 | `make_struct`, float-kind (`"f"`) fields | (B) | 23682-23724 | Unboxes an `any`/`val` arg into raw bits when the FIELD is declared `float` | N/A — this branch is scoped to float-kind fields specifically; it says nothing about an `any`-KIND field receiving a raw int (see #12 below, open question) | Not directly a gap by itself (this branch's job is narrower: raw-float-field write, not any-field write) — see open question in §5. |
| 8 | `field_set`, float-kind field | (B) | 23725-23742 | Same shape as #7, single-field version | Same as #7 | Same open question as #7. |
| 9 | `not`/`and`/`or` operand coercion | (B) | 23743-23776 | Coerces an `any`/`val` operand to 0/1 via `nova_rt_truthy` (a READ, not a write) | `nova_rt_truthy` is already Stage-1 tag-decode-correct per the runtime audit | **Not a producer.** Consumer of an already-tagged value; no edit needed here — flagged only so it is not mistakenly re-audited as a gap. |
| 10 | `branch` condition coercion | (B) | 23779-23802 | Same shape as #9 (condition truthy-coercion) | Same | **Not a producer**, same reasoning as #9. |
| 11 | `nova_rt_list_append` (incl. `_fbox`/`_bbox` specialization) | (A) | 22999-23047 | `ir_infer_one` rewrites the call to `nova_rt_list_append_fbox`/`_bbox` when the VALUE argument is statically `float`/`bool` | **None** — a statically-`int` value falls through to the plain `nova_rt_list_append`, unboxed/untagged, whenever the list has gone heterogeneous (`st["@het@"+lslot]="1"` path) | Needs a `nova_rt_list_append_itag` (name TBD) variant + the matching `ir_infer_one` branch, mirroring `_fbox`/`_bbox` exactly. |
| 12 | `nova_rt_dict_set` (dict-literal entries; incl. `_fbox`/`_bbox`) | (A) | 23048-23056 | Same shape as #11 | Same gap as #11 | Same fix shape as #11. |
| 13 | `index_set` (`x[i] = v`) | (A) | 23297-23314 | Sets `is_marker = "fbox"`/`"bbox"` for a statically-`float`/`bool` value, read by the emitter to box before the store | **None.** A statically-`int` value leaves `is_marker` as the plain call value — no tag. | Add an `is_marker = "itag"` (or similar) case + a matching emitter branch (mirrors #14 below, which is the emitter side of this exact marker). |
| 14 | `nova_rt_list_map` → `nova_rt_list_map_fbox` | (A) | 12675-12683 (IR builder, not `ir_infer_one` — this one is decided at BUILD time from the named callee's declared return type, `b.ir_fn_returns[m_ev]=="float"`) | Boxes results when mapping over a NAMED function that returns `float` (a lambda already boxes its own float return — see #16) | **None.** Mapping over a named `int`-returning function never tags. | Needs a `nova_rt_list_map_itag` variant + the matching `b.ir_fn_returns[..]=="int"` check at the same site. |
| 15 | `make_list` (literal container construction) | (A) computes the per-element kind string, **(C)** the emitter (`ire_line`, not (B)) reads it and inserts the box call | Inference: 23227-23266 (encodes `"f"`/`"b"`/`"."` per element into `ml_kinds`) · Emission: 26023-26044 | Encodes `"f"`→box-float, `"b"`→box-bool per element; homogeneous-int lists get a SEPARATE fast representation (`"intlist"`, raw storage, no ambiguity — see §5 note) | A plain `"int"` element inside a MIXED (heterogeneous) list is coded `"."` (raw) — same as string/struct/etc. — and the emitter appends it unboxed. | Needs a THIRD per-element code (e.g. `"i"`) in `ml_kinds`, plus a matching `else if kc=="i": tag` branch in the emitter loop at 26023-26044. **This is a (A)+(C) pair, not a pure (A)/(B) site — flagging so the next attempt edits BOTH halves, which is exactly the kind of split the "two backends" framing was gesturing at, just occurring WITHIN the one pipeline between inference and emission rather than between two backends.** |

---

## 3. Producer catalogue — mechanism (C), `ire_line`-only, NO shared-pass counterpart

These are the sites that matter most for completeness, per §1's reframing: nothing else guards
them.

| # | Site | Line(s) | What it does for FLOAT today | What it does for INT today | Gap |
|---|---|---|---|---|---|
| 16 | `eq`/`neq`, dynamic (`any`) comparison, LITERAL float operand | 25334-25457 | If `args[0]`/`args[1]` is in `e.ire_const_float` (set ONLY for a float LITERAL — deliberately narrower than `ire_proven_float`, see the inline comment's own reasoning re: a `_s4_adv_test` regression from being too broad), box it before calling `nova_rt_eq`/`nova_rt_neq` | **None**, and there is no `ire_const_int` tracking dict at all (confirmed by grep — zero hits). A literal int compared against an `any` value (`x == 5`) passes the raw literal straight into `nova_rt_eq`. | Needs a new `ire_const_int` tracking dict (set at the same literal-producing site `ire_const_float` is set, ~25125) plus the mirrored box-before-call logic in the `eq`/`neq` `else` branches. **This is new infrastructure, not a mirror of existing int-tracking** — confirmed no existing `ire_const_int`/`ire_proven_int` exists to reuse. |
| 17 | `lt`/`le`/`gt`/`ge`, dynamic (`any`) comparison | 25485-25589 (four near-identical blocks) | **No boxing at all**, for EITHER type — `tk=="any"` branch calls `nova_rt_lt/le/gt/ge(args[0], args[1])` with both operands passed completely raw, no literal-float box the way eq/neq has | Same — completely raw | Wider gap than eq/neq: today even a float literal isn't boxed here (pre-existing float bug, not C-01's to fix, but it means `x < 5.0` against an `any` x is ALREADY unsound before C-01 touches anything). For C-01: an int literal (or any statically-int operand) here needs tagging before the call, same as eq/neq once that's added — but there is no existing float precedent to mirror at this exact site, only the eq/neq precedent from a sibling op. |
| 18 | `return`, lambda body, float result | 26449-26466, specifically 26456-26459 | If `e.ire_cur_fn_lambda==1` and the returned register is `ire_reg_types`-tracked as `"float"`, box it (`nova_rt_box_float`) before `ret i64` — because a lambda's return type is uniformly erased to `any`/i64 at the HOF boundary | **None.** A lambda returning a statically-int value returns it raw. | Needs an `else if ...=="int": tag` branch at the same site. **Newly found in this audit — not named by the migration plan, not named by either prior Stage-2 attempt, and has NO shared-pass counterpart** (`ir_infer_block` has no "return" case at all — confirmed by reading the full function, §2 above). Same erasure-boundary shape as `dyn_call` (#4): a HOF-adjacent site the float catalogue reached but not by the same mechanism as its "main" G1-G6 sites. |
| 19 | `make_closure` capture | 26345-26368 | **Confirmed: NO boxing logic of any kind**, float or int — every capture is stored as `store i64 args[ci], ptr <slot>` verbatim. Independently re-verified (not taken on the prior attempt's word): read both the ONLY analysis-pass reference to `make_closure` (line 24246, unrelated — a different check) and the ONLY emission site (26345). Neither boxes. | Same — none | Confirms the plan's finding exactly (this one item where the prior attempt's claim held up on independent re-check). A closure capturing a statically-`float` OR statically-`int` local needs it boxed/tagged before the `store`. **This is the most surprising gap in the whole audit given how central closures are to NOVA's HOF story** — worth flagging as the single highest-value fix if Stage 2 ever needs to prioritize, since it is a total gap for BOTH value kinds today, not a C-01-specific hole. |

---

## 4. Related but DISTINCT: the remote/distributed channel path

The runtime audit's finding #19/#20 (`term_encode_value`/`term_decode_value`, the wire encoder
behind `nova_rt_term_encode`/`nova_rt_term_decode`/`remote_spawn`) is a SEPARATE serialization path
from the local `nova_rt_channel_send` family covered in §2 row 2. On the compiler side:
`term_encode`/`term_decode` are ordinary user-callable builtins (`reg["term_encode"]`,
`nova_compiler.nova:8654/8667`) — calls to them go through the SAME mechanism (A)/(B) call-arg path
as any other builtin call, so row 1 of §2 already covers tagging their scalar argument once that
row is fixed. `remote_spawn(fn, node, args)` is registered `nt_fn([nt_any(), nt_string(),
nt_list(nt_any())], nt_int())` — its THIRD parameter is `list<any>`, and the call-arg boxing pass
(row 1) only examines TOP-LEVEL scalar call arguments, never elements nested inside a list
argument. This is not a gap unique to `remote_spawn`: it is the general container-element question
(§2 rows 11-15) — an int destined for a `list<any>` passed to `remote_spawn` is tagged (or not)
at the point that list is BUILT (`make_list`/`list_append`), not at the `remote_spawn` call site
itself. No new producer site is needed here beyond what §2 already lists; this section exists only
to record that the check was made and the plan's "term_encode is untouched by Stage 1" runtime
finding does not imply a matching untouched COMPILER site — it doesn't, because term_encode isn't
special-cased on the compiler side at all.

---

## 5. Open questions for the next pass (not resolved here)

1. **`make_struct`/`field_set` on an `any`-KIND (not float-kind) field.** §2 rows 7-8 confirmed
   the EXISTING logic only concerns itself with float-kind fields (unboxing an incoming boxed
   float to raw bits). It says nothing about what happens when the FIELD's declared type is
   itself `any` and the argument is a statically-known `int`. Tracing this requires reading how
   struct field TYPES get resolved into the `frt["@sf@"+...]` map for an `any`-declared field,
   which this pass did not have budget to complete. Flagging rather than guessing.
2. **Homogeneous `"intlist"` / `"floatlist"` representations may be SAFE-BY-CONSTRUCTION**,
   mirroring the runtime audit's container-guard bucket. `make_list`'s own comment (23233,
   23257-23263) states an all-int literal list gets a distinct `"intlist"` kind with RAW
   (unboxed) storage — "no boxing → C-array fast path" — read via kind-aware accessors
   (`nova_rt_list_get_f`-style dedicated paths), not the generic `any`-ambiguous path. If that
   holds all the way through (append/index-set/iteration all stay kind-aware for a PROVEN
   homogeneous list), such lists may need NO tagging at all, narrowing the real blast radius
   below the raw count of "list contains an int" sites. **Not verified end-to-end in this pass**
   — flagging as the single highest-leverage thing to confirm next, since if true it removes a
   large fraction of the container-element work.
3. **The FFI `@opaque` interaction is a correctness HAZARD for Stage 2, not just Stage 3's
   problem.** `C01_TAGGED_VALUES_MIGRATION_PLAN.md §4`'s correction block: an `extern fn`
   returning `@opaque` is typed as a plain concrete `int` (`ext_ret_t = nt_int()`), with only a
   warning-only lint (W1004, `nova_compiler.nova:20814` area) catching the direct-assignment case.
   Under this audit's producer catalogue, THAT value is indistinguishable from any other `int` —
   it would flow through the SAME slot_store/call-arg/list-element tagging this document
   describes, meaning **a correct, complete implementation of every row in §2/§3 would tag a raw
   FFI address exactly like any other int, corrupting it** (a tagged pointer is not a valid
   pointer; nothing currently untags it before a `ptr_write`/`ptr_read` round-trip). This is
   exactly why the migration plan orders Stage 3 (the `ptr` type / hardening) **before** Stage
   2's container sub-stage — this audit's independent read of the producer sites confirms that
   ordering is load-bearing, not conservative-by-default: implementing §2/§3 naively without
   Stage 3 first would introduce a NEW corruption class that does not exist today.
4. **Match/pattern-binding, varargs**: traced and found to lower to ordinary `slot_store`
   (pattern binds) or ordinary `list<T>` construction (varargs collect into a list via the same
   `make_list`/`append` machinery already in §2). No DISTINCT producer mechanism found for either
   — they compose from rows already listed, not new rows. Reflection/`type_name` and FFI
   `@repr(C)` marshalling are consumers (read a value's kind) or reject `any` outright
   (`_abi_field_kinds` has no `"any"` kind — see the migration plan §4), not producers.

---

## 6. Completeness confidence

**Not certified complete, stated honestly, matching both prior attempts' conclusion.**

What raises confidence above the prior attempts' baseline:
- The "two backends" premise is now resolved with hard evidence (dead-code proof via
  `new_codegen()` call-site grep + the compiler's own C-17 comment), removing one whole axis of
  uncertainty (no second implementation to keep in sync).
- Every site in §2 was checked against its OWN existing float-boxing precedent line-by-line, not
  inferred from a name — the float catalogue's coverage IS the map of where box/tag insertion
  logic lives in this compiler, because floats and C-01 ints have the identical erasure-boundary
  shape (VALUE_MODEL_OVERHAUL.md §2b, explicitly the reuse target both attempts and the plan
  point to).
- §3's mechanism-(C) sites were found by deliberately searching for the SHAPE of the risk (sites
  with no shared-pass counterpart), not just by re-reading the plan's named starting points — two
  of the three §3 rows (`lt/le/gt/ge`, lambda `return`) are NEW findings not in the migration plan,
  either prior attempt, or the task's own starting-point list.

What still keeps this short of "certified complete":
- §5.1 (any-kind struct fields) is an open question, not a closed row — the next pass could find
  it is either a non-issue (already covered by inference resolving the field to a concrete type
  before it reaches this code) or a real, unenumerated gap.
- The container-element category (list/dict, §2 rows 11-15) was enumerated by finding every
  `_fbox`/`_bbox` occurrence (5 confirmed: `list_append`, `dict_set`, `index_set`, `list_map`,
  `make_list`) via grep across the WHOLE file and reading each. That grep is mechanical and
  complete for the `fbox`/`bbox` NAMING convention specifically, but a site that boxes a float by
  a DIFFERENTLY-named mechanism (not containing the substring `fbox`/`bbox`) would not have been
  found this way — the audit's confidence in "5 sites, all found" rests on that naming convention
  being exhaustive, which was not independently proven beyond its consistency across all 5 hits.
- §2/§3 together total 19 rows. That is a similar order of magnitude to the runtime audit's 41
  NEEDS-DECODE functions, which is a mild cross-check (comparable surface area on both sides of
  the boundary) but not a proof of completeness on either side.
- No attempt was made in this pass to compile-and-diff-test the CLAIM that each §2/§9-10 "not a
  producer" row is truly inert — that was reasoned from reading `nova_rt_truthy`'s Stage-1 gating
  (per the runtime audit) plus the fact these sites only ever READ a register that some upstream
  producer must have already produced correctly, never construct a new `any` value themselves.

**Recommendation for the next pass:** resolve §5.1 and §5.2 first (they change the row count,
not just the row count's confidence), then implement §2/§3 row-by-row behind the
`nova_emit_tags_active()` gate (see §7), each as its own committed, gate-off, behaviour-neutral,
arc-verified change — exactly the incremental workflow this gate exists to enable.

---

## 7. Deliverable 1 — the compiler-side gate

Added `fn nova_emit_tags_active() -> bool` immediately before `ir_infer_block`
(`nova_compiler.nova:23481`), mirroring `nova_runtime.c`'s `#define NOVA_TAGS_ACTIVE 0`:

```
fn nova_emit_tags_active() -> bool
    let _net_v = env("NOVA_EMIT_TAGS")
    len(_net_v) > 0 and _net_v[0] == "1"
```

### Why not a bare `let NOVA_EMIT_TAGS = 0` (empirically verified, not assumed)

Compiled a probe program (module-level `let NOVA_EMIT_TAGS = 0`; a function with
`if NOVA_EMIT_TAGS == 1: <side-effecting code with a distinctive literal>`) with the current seed
compiler (`gen3_test.exe`) and inspected the emitted `.ll`. Result: **the `then` branch is
eliminated completely** — no `icmp`, no `br i1`, none of the branch's own literals anywhere in the
output; the function compiles straight through to the `else` path unconditionally
(`br label %else1` with no condition at all). NOVA's own compiler constant-folds a module-level
int `let` used in an `if` all the way through dead-branch elimination.

That fold is actually SAFE for this pass's own requirement (byte-identical output when the gate
is off is exactly what "off" must mean) — but it has a real cost: a literal constant can only ever
be toggled by editing the source and rebuilding `nova_compiler.nova`. It could never be exercised
against an ALREADY-BUILT compiler via an environment variable, unlike every other build-affecting
switch already in this file (`NOVA_TI_STRICT`, `NOVA_EXPLAIN_ANY`, `NOVA_CHECK_IMPORTS`,
`NOVA_NO_SROA`, `NOVA_NO_TRACK8`, `NOVA_EXP_NOMARK`, …). Using `env()` instead — a call whose
result NOVA's own compiler cannot know at ITS compile time, so it can never be folded — matches
the file's established idiom for exactly this kind of flag, and additionally lets Stage 2
development flip the flag against one already-built compiler binary per test run without a
rebuild, the same rollout shape `NOVA_TI_STRICT` used (opt-in env var while proving it out; the
default flips in source only once every producer is done — see `ti_new_named`'s `_ti_strict`
computation for the precedent this follows).

`nova_emit_tags_active()` is defined but **not called from anywhere yet** — there is no producer
logic in this pass, per the task boundary. It exists so future producer edits (§2/§3, added one
row at a time in later commits) call it identically and can be committed independently with the
gate off, each one provably behaviour-neutral.

---

## 8. Verification: emitted IR unchanged (RESULT: CONFIRMED byte-identical)

Two compilers were built FROM SOURCE with `gen3_test.exe` as the seed (never a stale cached
binary — `NOVA_NO_CACHE=1` used throughout): `gen4_before.exe` from `nova_compiler.nova` at
HEAD (`git show HEAD:...`), and `gen4_after.exe` from the working tree with this pass's 26-line
addition (the gate function, unused). Both linked successfully against the SAME `nova_runtime.c`
(untouched).

First attempt used `test_programs/nova_features_showcase.nova` as the sample program, but it
failed to compile standalone (14 pre-existing errors — missing helper identifiers like
`fm_map`/`itc_chunk`/`opt_map`, unrelated to this change; it evidently depends on sibling modules
not present when copied alone into an isolated build directory). Switched to two files that ARE
the project's own C-01 oracles and compile standalone: `int_ptr_soundness_repro.nova` and
`value_model_ptr_golden.nova` (the Stage-0 oracle this plan's §6 says to extend — deliberately
chosen because it already exercises "every widen point, `any`-typed dict keys, and an `alloc_raw`
round-trip", i.e. precisely the surface this audit's producer catalogue concerns).

Both compiled cleanly with both compiler variants. SHA-256 of the four resulting `.ll` files:

```
cb15bce76ddcc7d630b65a159d5278155631273c30c888fbb8d359a965ecbeb7  s1_before.ll
cb15bce76ddcc7d630b65a159d5278155631273c30c888fbb8d359a965ecbeb7  s1_after.ll
c841891fc43f2febb5b22f7cf67aa0fab4cb1051cd9ee51e51a436bc73997861  s2_before.ll
c841891fc43f2febb5b22f7cf67aa0fab4cb1051cd9ee51e51a436bc73997861  s2_after.ll
```

`diff` exit status 0 on both pairs — **byte-identical**, confirming the gate addition changes
nothing about what the compiler emits for a third-party program while `NOVA_EMIT_TAGS` is unset.

**Reconverge** (gen5.ll == gen6.ll) was also run on the modified source, continuing from
`gen4_after.exe` as pass 1: pass 2 (`gen4_after.exe` compiles the modified `nova_compiler.nova`
→ gen5) and pass 3 (gen5 compiles it again → gen6), both built with `NOVA_NO_CACHE=1` and
kill-on-timeout (`timeout 700`/`timeout 300` per compile/link, matching
`_bootstrap_reconverge_slow.ps1`'s own budget for this host).

**RESULT: RECONVERGED.**

```
6d44aa420d555cefd4ff0bd096c4ea939968f1b047caaa72001e84bd6a11b157  recon_p2.ll   (gen5)
6d44aa420d555cefd4ff0bd096c4ea939968f1b047caaa72001e84bd6a11b157  recon_p3.ll   (gen6)
```

`diff` exit status 0 — byte-identical. The compiler with this pass's gate added still self-hosts
to a byte-identical fixpoint. Combined with §8's sample-program diffs, this closes the pass's own
verification requirement: nothing the compiler emits — for itself or for any other program —
changed while `NOVA_EMIT_TAGS` is unset.

---

## ⛔ TWO PREREQUISITES DISCOVERED DURING WIRING (2026-09-18)

Wiring rows 5 and 6 surfaced two blockers that this audit did not name. Both must be
resolved before Stage 2 can be *completed*, independent of enumeration completeness.

### P1 — "tag, or box when it exceeds 63 bits" is NOT IMPLEMENTABLE from the compiler today

Every plan and brief has said: emit `(n << 1) | 1`, falling back to `NOVA_BOX_INT` for
integers outside 63 bits. **The compiler cannot currently express that fallback.**

- `nova_tag_or_box` (the runtime's encode-or-box decision) is `static` — there is **no
  ABI-callable exported wrapper** for emitted code to `call`.
- `ir_infer_block` rewrites one `IrBlock` into one `IrBlock`; it **cannot introduce control
  flow**, so a branch on "does it fit in 63 bits" is not expressible there.
- An LLVM `select` between the tag and `nova_rt_box_int` is branchless but **not lazy** — it
  would heap-allocate a box on EVERY tagged int once the gate flips. That is a severe perf
  regression, not a correctness fallback.

So rows 5 and 6 as wired emit the **tag fast path only** (`shl 1; or 1` — no call, no
allocation) and deliberately do NOT implement overflow boxing. Documented inline at
`ir_tag_int_reg`.

**Resolution required (pick one) before the gate can ever flip:**
(a) export a one-line `nova_rt_tag_int` wrapper from the runtime, or
(b) add CFG-splitting support to `ir_infer_block`.
Until then, any integer ≥ 2^62 crossing an `any` boundary would be silently truncated by
the tag shift. THIS IS A CORRECTNESS GAP, not a performance one.

### P2 — Row 1's FFI hazard is concrete, not abstract

The audit described this via the "@opaque extern fn" case. The real exposure is wider and
verified by reading the type registrations at `nova_compiler.nova:17818-17844`:

`nova_rt_ptr_write`, `nova_rt_ptr_read` (and every width variant), `nova_rt_ptr_add`,
`nova_rt_ptr_diff`, `nova_rt_memcpy_unsafe`, `nova_rt_free_raw` are all registered with
**`nt_any()`-typed address/value parameters**.

A naive mirror of row 1's float-boxing structure would therefore tag a **raw memory address
or byte value** before the call — corrupting unsafe-memory operations directly, not merely
through the `@opaque` handle path.

Row 1 needs an explicit exclusion list for the `nova_rt_ptr_*` / `memcpy_unsafe` /
`memset_unsafe` / `free_raw` family, mirroring the shape of the existing
`ir_builtin_raw_float_safe`. Worked out but NOT coded or verified.

### Rows 11-15 (containers) blocked on a missing runtime symbol

Beyond the plan's "Stage 3 before containers" policy, rows 11/12/14 rewrite the callee to a
specialized variant (`nova_rt_list_append_fbox`/`_bbox`). **The int-tagging equivalent
(`..._itag`) does not exist in `nova_runtime.c`.** Creating it is runtime work, so the
container sub-stage cannot be completed from the compiler side alone.

### Status after this pass
- **Verified byte-identical, gate off:** row 6 (`slot_store` into `any`), row 5 (dynamic
  arithmetic with `any` result).
- **Not attempted:** rows 1, 3, 4 (mechanism A), 11-15 (containers, blocked), 16-19
  (`ire_line`; 18/19 look reachable next, 16/17 need a new `ire_const_int` field threaded
  through `IrEmitter`).
