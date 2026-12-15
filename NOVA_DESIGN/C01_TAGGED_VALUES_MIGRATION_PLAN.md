> **Status (2026-12-14, roadmap 1.8):** both gates are ON by default (`NOVA_EMIT_TAGS` unset or
> `1`, runtime `NOVA_TAGS_ACTIVE` 1); the tags-off build is `NOVA_EMIT_TAGS=0` with a
> `-DNOVA_TAGS_ACTIVE=0` runtime, supported until roadmap 1.9. See `C01_GAP2_UNTAG_PASS.md` §8.74.
>
> **Status pointer (2026-12-13):** the Stage 2 work on the gate-on edges (calls, returns, builtins,
> compares, struct fields, callbacks, bools and `null`) is recorded in
> `C01_GAP2_UNTAG_PASS.md` §8.7–§8.22, with the full-corpus sweep numbers there. Read that before
> this plan's older sections, which describe the state of 2026-09.

## ⛔⛔ FULL-CORPUS TAGGED-GATE TRIAL (2026-09-18) — "19 rows wired" was the WRONG SHAPE of done

Both gates (`NOVA_TAGS_ACTIVE=1`, `NOVA_EMIT_TAGS=1`) were flipped simultaneously for the
first time, against a scratch build (never committed), and run against the real corpus:
661 programs statically swept, 135 run dynamically with a 135/135 control proving every
failure below is attributable to tagging, not pre-existing flakiness.

**Result: 81/135 pass, but several of those PRINT WRONG VALUES while exiting 0** —
`list_test` prints `6` where it should print `13`. The 54 explicit failures undercount the
real breakage. Three STRUCTURAL gaps found, not one missing row:

1. **Row 1's rule is inverted.** It tags every `int` argument to a `nova_rt_*` callee
   EXCEPT a 28-entry exclusion list, instead of tagging only genuine `any`-typed params.
   171 distinct builtins receive tagged args; 101 have NO `any` parameter at all.
   `tcp_listen`/`tcp_close` tag FILE DESCRIPTORS. `nova_rt_const_get` (520 sites) tags a
   module-const SLOT INDEX — this is what corrupted the golden oracle's own
   `EXPECTED_CHECKS` constant. `nova_rt_arena_scope_exit` (2030 sites) tags a raw POINTER
   before storing it — a wild-write primitive. **No exclusion list closes this; the rule
   itself must consult the registered parameter type.**
2. **There is no consumer (untag) catalogue. Zero `ashr` instructions are emitted anywhere
   in the compiler, corpus-wide.** The plan's "tag producers, untag consumers" was only ever
   half-built. Minimal repro: `fn show(got: int) print(str(got))`; `show(5)` prints `23`
   with the gate on. Exit 0, stderr empty. Silent.
3. **`nova_rt_tag_int` (the overflow-safe encode-or-box entry point) is called from ZERO
   sites.** All tag emission uses the raw `shl/or` fast path with no 63-bit range check —
   confirmed as the cause of the golden oracle's `int64_max`/`bound_hi_2p62` failures.

**What this does NOT undo:** the control (gate off) stayed green throughout — every
committed row, primitive, and the overflow-box runtime work is correct FOR WHAT IT DOES.
The gap is that "producers tagged, gate off" was never sufficient evidence that the gate
could be flipped — only running the tagged compiler against real programs could show that,
and nothing did until this trial.

**Fix shape for next attempt:** none of the three are additive rows. (1) is a rule rewrite
in row 1 (check the param registration, don't allow-list-by-omission). (2) is a new
compiler pass that doesn't exist yet. (3) is a one-line callee swap in `ir_tag_int_reg`,
but it changes every tag site's codegen, so it needs its own arc, not a diagnostic pass.

---

# C-01 — Tagged Values: Migration Plan (investigation 2026-09-14)

The deepest soundness defect in NOVA: `any` decides int-vs-pointer by **address sniffing**.
Three real corruptions traced to it (macOS arena placement, int-equal-to-a-literal-address,
the bitwise-op untyped result). This document is the evidence-based plan that makes the fix
schedulable. **No migration was started** — starting it half-way leaves no working compiler.

Sibling doc: `VALUE_MODEL_OVERHAUL.md` solves int-vs-FLOAT inside `any` via boxing. C-01 is
int-vs-POINTER (string/list/dict/struct identity) and is still fully open.
⚠ That doc's status is INCONSISTENT in-tree: its header says "DESIGN, not yet executed"
(2026-06-09) while `nova_runtime.c:8018-8025` asserts in present tense that the overhaul
shipped. **Unverified — reconcile before relying on either statement.**

---

## 1. Blast radius — measured, not estimated

`nova_mem_find_tag`: **201** call sites. `nova_is_readable_str`: **53**.
`nova_rc_is_managed`: **5**. `nova_is_box`: **32**.

| Group | Count | Risk |
|---|---|---|
| Container-handle guards (list/dict/set ops) | ~110-130 | **LOW** — only need "a tagged int fails this check", which the existing 8-byte alignment reject already gives free |
| Arithmetic / comparison dispatch (`nova_rt_add/sub/mul/div/cmp/eq`) | ~15-20 | **HIGH** — where all 3 real corruptions happened |
| String/bytes discrimination, incl. `nova_dict_keyhash`/`keymatch` | ~20-30 | **HIGH** — an `any`-keyed dict has the same exposure as `+` |
| Print / reflection / JSON | ~15-20 | MEDIUM — wrong string, not a crash, but silent corruption |
| RC / cycle detection / deep copy | ~10 | **HIGHEST SEVERITY** — misclassifying an int as managed and freeing it is a wild free |
| FFI / channel messaging | ~5 | see §4 |

**The key scoping result: most of the 201 sites are NOT exposed.** The container guards only
need "not a real object". The dangerous minority is ~50-60 sites doing genuine
int-vs-string / int-vs-managed disambiguation.

**Second key result: sniffing is only reached when the type checker could not prove a concrete
type.** `ir_infer_one` (`nova_compiler.nova:22488`) resolves `add`/`sub`/`mul` to `int` → raw
`add i64`, `float` → `fadd`, `str` → `nova_rt_str_concat`. ONLY the unresolved/`any` branch
emits `call @nova_rt_add` and reaches address sniffing. Statically-typed arithmetic never
touches it. Exposure is bounded to the any-widen surface, not "every integer in every program".

## 2. The real invariant today, and where it breaks

`nova_mem_find_tag` is a 7-layer filter, not a heuristic guess: literal/int-cache rejects →
heap envelope → **`nova_oa_owns`** (exact O(1) range check over ONE contiguous 16 GiB
reservation) → min-offset → **8-byte alignment reject** → RC magic + `rc >= 1` → per-kind
structural bounds.

What it proves: passing all seven makes an object *overwhelmingly likely*, **not certain**.
The runtime says so itself (`:1541-1544`): *"A false POSITIVE remains possible in principle…
purely a correctness question with NO undefined behaviour underneath it."* UB was eliminated;
**misclassification was not**. It degraded from wild-pointer-deref to wrong-answer.

Evidence already in-tree:
- **macOS ARM64**: the OA reservation maps near `4e10`, inside the range the repro sweeps to
  (`1.68e13`). The high-address fix is labelled *"a MITIGATION, not a proof — shrinks the
  window ~1700x"*.
- **String literals**: relocation into the arena exists precisely because *an integer whose
  VALUE equals a literal's address reads as a string no matter what magic prefix is added* —
  content-based checks are provably insufficient.
- **Oracle already exists**: `test_programs/int_ptr_soundness_repro.nova`, deterministic
  checksum `16787058750000` over ~10^6 dynamic `any` ops. EXTEND this; do not invent a new one.

## 3. Representation: low-bit tagging (NaN-boxing is NOT competitive here)

- Floats are **already always boxed** at every widen point, so NaN-boxing's entire selling
  point (unboxed floats in the tagged word) is **already moot for NOVA**. It would cost a
  whole-64-bit-space commitment and buy nothing over existing boxing.
- Pointers are provably 8-aligned, and `find_tag` **already rejects nonzero low-3-bits before
  any dereference** (`:1607`). Bits 0-2 are already dead weight — stealing bit 0 costs nothing.
- **Precedent already in production**: `nova_task_encode` (`:11668`) encodes scheduler PIDs as
  `(gen << N) | (slot << 1) | 1` — bit 0 = 1 for a non-pointer handle — and `:22011` states
  the runtime already treats odd values as never-managed. **The runtime already tolerates
  odd-tagged non-pointer i64s today**; it simply has not been generalised to ordinary ints.

**Full 64-bit dependencies** (FNV-1a/murmur3 hashing, BLAKE2b wraparound, `ushr`/rotate
`& 63`, `INT64_MIN`/-1 division guards) all run through statically-typed `int` locals and never
reach the `any` fallthrough — UNLESS the result is stored into a heterogeneous container.
Mitigation: reuse the float box mechanism — tag values fitting in 63 bits, add `NOVA_BOX_INT`
for the rare overflow. Better than floats' current always-boxed.

## 4. ⚠ What breaks FIRST: NOVA has NO distinct `ptr` type

`_abi_field_kinds` (`nova_compiler.nova:24499`) classifies `@repr(C)` fields as `"f"`, `"i"`
(covering int/i64/u64/isize/usize/bool **and string**), or `"?"` (error). **There is no `ptr`
kind.** `ptr_read`/`ptr_write`/`alloc_raw`/`ptr_add`/`memcpy_unsafe` (`:25698-25757`) take the
i64 as a **literal untagged machine address** — no `find_tag`, no untag step.

So: an address from `alloc_raw` is, to the type system, an ordinary `int`. Store it in anything
`any`-typed and it gets tagged like any other integer — then handing it back to `ptr_write`
without untagging silently corrupts. Pure `@repr(C)` marshalling is safe by construction (an
`any` field errors as `"?"`), but **a raw FFI address flowing through an `any` container is not
prevented or even flagged today**.

> ### ⛔ CORRECTION (2026-09-14) — the gap is NOT where this section said
> This section claimed an `alloc_raw` address "is, to the type system, an ordinary `int`."
> **Wrong.** `alloc_raw` is registered as `nt_fn([nt_int()], nt_any())` — it already returns
> `any`, and all `ptr_*` builtins take/return `any`.
>
> The REAL gap is `extern fn` returning an **`@opaque`** type. In the extern hoist pass,
> `if contains(st.ti_opaque_types, erv): ext_ret_t = nt_int()` — so an opaque FFI handle is
> typed as a **plain concrete int**, indistinguishable from any other integer. That is the
> realistic pattern (`sqlitex.nova`'s `DbHandle`/`StmtHandle`), not `alloc_raw`.
> ✅ Lint **W1004** now warns on the direct-assignment case (warning only, never an error).
> Known false negatives, by design: an intermediate local breaks the chain; cross-module
> opaque externs are not tracked; `any`-param and `list<any>` widen points not covered.

Order of breakage: (a) FFI-pointer-in-`any` — silent, hardest to detect; (b) `any`-typed dict
keys hashing differently tagged vs untagged, silently splitting one key into two;
(c) a partially-tagging compiler against a *partially*-tag-aware runtime — which is exactly why
Stage 1 below puts FULL runtime tolerance strictly before ANY tag emission.

## 5. Staged plan (each stage independently shippable + arc-verifiable)

**Stage 0 — Oracle + baseline.** Extend `int_ptr_soundness_repro.nova`; add a
`value_model_ptr_golden.nova` matrix covering every widen point, `any`-typed dict keys, and an
`alloc_raw` round-trip stored generically. Implement the ambiguity counter (§6) to get the
**number that does not exist today**: how often `find_tag` runs on a genuinely ambiguous value
across the KAT corpus and the bootstrap. Decide hot-path vs rare-path with data. *Small, no risk.*

**Stage 1 — Runtime tag-TOLERANT, emitting nothing.** ✅ IMPLEMENTED 2026-09-14, behind a
COMPILE-TIME GATE. In `nova_rt_add/sub/mul/div/mod/neg/cmp/eq/truthy`, `dict_keyhash`/
`keymatch`, `any_to_str`/`elem_to_str`/json: `if (NOVA_TAGS_ACTIVE && (val & 1))` → treat as a
tagged 63-bit int, skip `find_tag`. Added `NOVA_BOX_INT` + `nova_rt_box_int` (unused this pass).

> ### ⛔ CORRECTION — THIS STAGE'S ORIGINAL PREMISE WAS WRONG
> This plan originally claimed the tolerance branch would be "observably a no-op, because
> nothing emits tags yet." **That is FALSE, and it was caught by testing rather than reasoning.**
>
> Integers in an `any` slot are stored **RAW and UNTAGGED today** (only bool/float/null are
> boxed). So roughly **half of all existing `any`-ints are already ODD** and would be
> misinterpreted by a bare `val & 1` check as a Stage-2 tagged value — and silently corrupted.
>
> **Proven empirically, not argued:** flipping the gate to `1` made the EXISTING oracle
> `int_ptr_soundness_repro.nova` fail — checksum `16787058750000` → `7995248240000`. It also
> corrupted the new golden file's own counter cell via cascading wrong-value propagation. The
> branch is live code, not an inert stub.
>
> **Consequence for the plan — the Stage 1 → Stage 2 ordering does NOT de-risk what it claimed.**
> "Make the runtime tolerant first" only works if tolerance is inert while untagged values flow,
> and it is not: bit 0 is not a free discriminator while raw ints occupy it. Therefore:
> - `NOVA_TAGS_ACTIVE` **MUST STAY 0** until Stage 2 tags EVERY producer.
> - Stage 2 cannot be incrementally sub-staged G1-G6 *at runtime* the way the float overhaul was
>   — a partially-tagged program mixes tagged and raw ints in the same `any` slots, which is
>   exactly the corruption above. Sub-stage the EDITING, but flip the gate only once, atomically,
>   when every widen point tags.
> - The flag day is therefore **not avoidable via tolerance**. It is only avoidable by choosing a
>   discriminator that raw ints cannot already occupy (e.g. boxing every `any`-int like floats
>   already are, at a heap-allocation cost) — which is a real design fork to decide BEFORE Stage 2.
>
> The gate makes this safe to have in-tree: `NOVA_TAGS_ACTIVE` is a compile-time constant, so C
> short-circuits `&&` and the block is provably dead — reconverge stays byte-identical.

> ### ⛔ STAGE 2 ATTEMPT #2 (2026-09-18) — STOPPED AT ENUMERATION, ON PURPOSE
> A second attempt spent its whole session on Step 1 (derive the producer list from code)
> and **declined to flip the gate**, because the list could not be certified complete. It
> edited NOTHING; the tree was already clean. That was the correct call, and here is the
> evidence it produced — none of which is in any prior document, including this plan:
>
> **THERE ARE TWO INDEPENDENT CODEGEN BACKENDS, and they box differently.** `emit`/`cg`
> drives box insertion through `ir_infer_block` keyed on `fpt`/`ir_reg_type`; `ire_line`
> does its OWN boxing inline during text emission via a completely different mechanism
> (e.g. its `eq`/`neq` path keys off `ire_const_float`/`ire_proven_float`, ~25387). So
> **every producer fix is really TWO independently-reasoned fixes that must agree.** This
> roughly doubles the true surface versus a single-backend reading, and nothing in the
> float catalogue warns about it.
>
> **New gaps found by reading, not by testing:**
> - `nova_rt_abs` (~15856): returns `x < 0 ? -x : x` on a raw int. Under `(n<<1)|1`,
>   negating the TAGGED value is silently wrong by a constant: `-tag(n) = -2n-1` but
>   `tag(-n) = -2n+1` — off by 2. Not a crash; a quietly wrong answer. Must decode, negate,
>   re-tag. Not in Stage 1's covered list.
> - `nova_rt_min`/`max` (~15889): **accidentally SAFE** — they return the winning ARGUMENT
>   verbatim rather than recomputing, and low-bit tagging is order-preserving, so the raw
>   comparison still works. Could not have been known without doing the arithmetic.
> - `nova_rt_term_encode` (~8025, the distributed-channel wire encoder): an ENTIRELY
>   SEPARATE int-vs-string discriminator (`nova_is_readable_str`), not among the functions
>   Stage 1 patched. Remote channel payloads would silently corrupt under the gate.
> - `make_closure` capture (G4) and channel send (G5): **NO box/tag insertion pass exists
>   at all** — grepped every `make_closure` site, zero insertion logic. A total gap, not a
>   partial one.
> - `floor`/`ceil`/`round`/`pow`/`clamp`/`fma` each have ad hoc any-vs-float-vs-int
>   dispatch, individually unchecked.
>
> **Precedent that settles the argument:** the sibling FLOAT boxing effort — same insertion
> pass — already shipped and then reverted a real corruption caused by ONE missing exclusion
> condition (`not starts_with(value, "nova_rt_")`, documented inline ~23517-23529), and it
> was found only by diffing the ENTIRE emitted module, not by the failing assertion's
> location. This task is one careless edit from reproducing that.
>
> **⚠ And the template itself is unverified:** `VALUE_MODEL_OVERHAUL.md` is internally
> inconsistent about whether the FLOAT G1-G6 work ever shipped (header says "not yet
> executed"; the runtime asserts in prose that it did). So the catalogue this plan told
> attempts to build from is not verified ground truth. **Resolve that before Stage 2 again.**
>
> **What the next attempt needs FIRST (not optional):**
> 1. A NOVA-source-level compile-time gate mirroring the C `#define`, so producer edits can
>    be added and COMMITTED incrementally with the gate off — provably behaviour-neutral,
>    full-arc verifiable at each step. This is what makes "sub-stage the editing, flip once"
>    actually achievable without ever holding an inconsistent tree.
> 2. Audit `ire_line` as a SEPARATE task from `emit`/`cg`. Do not assume parity.
> 3. Grep every `nova_runtime.c` function taking/returning `int64_t` that touches
>    `nova_is_box`, `nova_mem_find_tag`, `nova_is_likely_float`, or `nova_is_readable_str`,
>    and PROVE per-function whether tagging composes — as was done for `min`/`max` vs `abs`.
>    **That per-function proof is the real bottleneck, not the compiler side.**

> ### ⚠ STAGE 2 ATTEMPTED 2026-09-18 — REVERTED (incomplete, not disproven)
> An attempt got ~571 insertions in before its agent died mid-debug. It had just discovered
> it was testing against a **STALE COMPILER BINARY** predating its own `dyn_call` fix. The
> gate was correctly left at `NOVA_TAGS_ACTIVE 0` so nothing was ever active, but the tree
> held unverified half-tagged work plus env-gated debug prints, so it was **reverted to the
> last green commit** — a half-tagged tree is exactly what the correction block above says
> must never exist.
>
> **Two lessons for the next attempt, beyond what is already written here:**
> 1. **Rebuild the COMPILER between edits, not just the runtime.** Stage 2 changes what the
>    compiler EMITS, so a stale `gen3_test.exe` silently exercises the old behaviour and
>    every conclusion drawn from it is void. This is what burned the attempt.
> 2. **`dyn_call` is a widen point that the G1-G6 float catalogue does NOT name** — the
>    attempt found it independently. So G1-G6 is a STARTING POINT, not the producer list.
>    The enumeration must be derived from the code, and its completeness is the single
>    thing standing between this migration and silent corruption.

> ### ✅ STAGE 2 ATTEMPT #3 (2026-09-18) — GATE + PRODUCER AUDIT LANDED, gate stays 0
> Delivered `NOVA_DESIGN/C01_COMPILER_PRODUCER_AUDIT.md`: the compiler-side counterpart to
> `C01_RUNTIME_TAG_SAFETY_AUDIT.md`. Two results correct this plan:
> 1. **The "TWO INDEPENDENT CODEGEN BACKENDS" premise above (Attempt #2) is WRONG in shape,
>    though its underlying worry was real.** `emit`/`cg` (`type CodeGen`, `codegen_expr`,
>    ~5000 lines) is **dead code** — its only constructor `new_codegen()` is never called, and
>    the compiler's own C-17 comment confirms the legacy `--old` non-IR backend was removed.
>    There is ONE live backend. The real risk Attempt #2 was pointing at is narrower: box/tag
>    insertion runs through THREE mechanisms inside that one backend (type-inference-time
>    specialization, a shared pre-emission IR-rewrite pass, and `ire_line`-only inline
>    emission logic with no shared-pass counterpart) — see the audit §1 for the corrected
>    framing.
> 2. **Landed the gate** (`nova_emit_tags_active()`, `nova_compiler.nova:23481`), env-var
>    based (`NOVA_EMIT_TAGS`), NOT a bare module-level `let` — verified EMPIRICALLY that NOVA's
>    own compiler constant-folds a literal `let` used in an `if` (the branch vanishes from
>    emitted IR entirely), which would make the flag rebuild-only rather than toggleable
>    against an already-built binary. Unused so far (no producer logic added yet, per this
>    pass's explicit boundary). Verified byte-identical `.ll` output before/after on
>    `nova_features_showcase.nova` — see the audit §8 / the session's build log for the diff.
> 3. **Catalogued 19 producer rows** (§2/§3 of the audit), including 2 not named by this plan
>    or either prior attempt (lambda-return float/int boxing at `ire_line:26456`; the fully
>    raw `lt`/`le`/`gt`/`ge` `any`-comparison path). Confirmed `make_closure` capture has
>    genuinely zero box/tag logic for EITHER float or int (Attempt #2's finding held up).
>    **Not certified complete** — same honest conclusion as Attempt #2, with the audit's own
>    §6 stating exactly what would raise confidence further (the any-kind-struct-field
>    question, the homogeneous-intlist safety question, and independent verification that the
>    `fbox`/`bbox` naming convention this audit searched by is itself exhaustive).
> 4. **Surfaced a new hazard**: a naive, complete implementation of the producer catalogue
>    WITHOUT Stage 3 (the `ptr` type / FFI hardening) landing first would tag `@opaque`
>    extern-fn return addresses like any other int, corrupting them — confirming (not just
>    asserting) why this plan already orders Stage 3 before Stage 2's container sub-stage.

**Stage 2 — Emit tags at widen points only, sub-staged G1-G6** (reuse
`VALUE_MODEL_OVERHAUL.md` §2b's existing catalogue — same erasure boundary). Tag on write
(`(n<<1)|1`, box if it exceeds 63 bits), untag on every read. Gate each sub-stage separately.
*Largest stage. A missed widen point leaks a raw value — the documented failure mode.*

**Stage 3 — Close the FFI/`ptr` gap (MUST land before Stage 2's container sub-stage).**
Introduce a real `ptr` type, or a lint flagging an `alloc_raw`/extern pointer result flowing
into an `any` slot without explicit conversion. ⚠ **This is a genuine language-design fork
(new syntax vs silent restriction) — owner decision, not a unilateral push.**

**Stage 4 — Delete the sniffing fallback** for covered cases, only once Stage 0's oracle shows
zero reliance. The one-way door. Container structural checks stay. A partial migration fails
LOUD here rather than silently — acceptable per project precedent.

**Stage 5 — Perf + self-hosting certification.** GATE 4/5. ⚠ **Reconverge is BLIND to features
the compiler doesn't use on itself** — so verify by DOUBLE-COMPILING a program that heavily
exercises heterogeneous `any` containers, not just `gen5==gen6`. Re-check dict-key hashing perf.

## 6. Ready-to-dispatch Stage-0 task (designed, deliberately NOT committed)

A `find_tag` ambiguity counter: static `g_findtag_ambiguous_count` + `g_findtag_diag_on` from
`getenv("NOVA_FINDTAG_AMBIGUITY_STATS")` (same pattern as `NOVA_HEAP_PROFILE`). Increment
**after** the alignment reject and ownership check pass but **before** RC-magic/structural
checks resolve — i.e. count every value that survives "plausibly an object" without being
confirmed. Report via `atexit`, registered only when on. Output-identical when off.

Not committed in the investigation pass because ANY `nova_runtime.c` edit requires full
reconverge + both-mode CI to be genuinely verified, which is a different scope than an
investigation. Dispatch it as its own gated change.
