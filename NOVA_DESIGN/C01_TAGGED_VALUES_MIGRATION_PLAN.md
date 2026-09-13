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

**Stage 1 — Runtime tag-TOLERANT, emitting nothing.** In `nova_rt_add/sub/mul/div/mod/neg/cmp/
eq/truthy`, `dict_keyhash`/`keymatch`, print/json: `if (val & 1)` → treat as tagged 63-bit int,
skip `find_tag`. **Nothing emits tags yet, so the branch is never taken** — observably a no-op,
verify byte-identical. Add unused `NOVA_BOX_INT`. *This is the stage that converts a flag-day
into two independently gated halves.* Medium; hot functions, so re-verify GATE 4/5 for branch cost.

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
