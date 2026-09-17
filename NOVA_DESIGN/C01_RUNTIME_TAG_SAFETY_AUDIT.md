# C-01 Runtime Tag-Safety Audit (2026-09-18)

**Status: AUDIT ONLY. No behaviour changed. `NOVA_TAGS_ACTIVE` stays `0`.**

This is the prerequisite Stage-2-attempt #3 asked for: *"Grep every `nova_runtime.c`
function taking/returning `int64_t` that touches `nova_is_box`, `nova_mem_find_tag`,
`nova_is_likely_float`, or `nova_is_readable_str`, and PROVE per-function whether tagging
composes."* (`C01_TAGGED_VALUES_MIGRATION_PLAN.md`, Stage-2-attempt-#2 block). That document
called this "the real bottleneck, not the compiler side." This file is the bottleneck cleared —
a classification of every candidate, with the arithmetic shown, not asserted.

`nova_runtime.c` is the single source for both native and wasm32: `nova_runtime_wasm.c:512`
`#include "nova_runtime.c"` verbatim, so every finding below applies identically to both
targets. (The plan's "two independently-reasoned backends" warning is about the COMPILER's
`emit`/`cg` vs `ire_line` codegen, a separate audit from this one — this file covers the
runtime side only.)

## Methodology

**Step 1 (mechanical):** stripped all comments (a hand-written line-preserving `/* */`/`//`
stripper, so a call name appearing only in prose is never miscounted as a use), then grepped
the stripped file for `nova_is_box|nova_mem_find_tag|nova_is_likely_float|nova_is_readable_str`
→ **266 real code matches**. Removed the 7 lines that are the four functions' own
declarations/definitions → **259 call sites**. Mapped every call site to its enclosing function
by nearest-preceding top-level function-definition line (built from 1744 candidate definition
lines in the file) → **177 distinct functions** that directly call at least one of the four.

**Step 1 supplement (manual):** the mechanical pass only catches direct callers. It misses
functions that dispatch on a value that could be an `any`-typed integer WITHOUT calling one of
the four directly — e.g. `nova_dict_keyhash` (hashes the raw bits, calls neither find_tag nor
is_box), `term_decode_value` (constructs a value from a wire tag byte, no discriminator call at
all), the public `nova_rt_unbox`/`nova_rt_unbox_elem` wrappers (their own bodies call a private
range pre-check, not the four — only their `_slow` siblings do), and the `nova_rt_to_u8..i64`/
`nova_rt_to_f32` family (thin wrappers around `nova_rt_to_int`/`nova_rt_unbox`). Reading the
core arithmetic/hash/serialization functions end-to-end surfaced **13 more** candidates this
way: `nova_dict_keyhash`, `term_decode_value`, `nova_rt_unbox`, `nova_rt_unbox_elem`,
`nova_rt_to_u8/u16/u32/u64/i8/i16/i32/i64`, `nova_rt_to_f32`.

**Step 1 second supplement (dependency-following):** tracing what `nova_rt_sum_any`/
`nova_rt_list_min_any`/`nova_rt_list_max_any` delegate to on a mixed (boxed) list surfaced
`nova_rt_sum_f`, `nova_rt_list_min_f`, `nova_rt_list_max_f`, and their shared helper
`nova_list_dbl` — none call the four discriminators directly (they call `nova_elem_to_double`,
itself already counted), but they perform arithmetic/comparison on values that could be
`any`-typed and are a distinct, separately-named finding, so they are counted as **4 more**.
Tracing `nova_rt_pow`'s int-branch surfaced `nova_rt_int_pow` similarly (**+1**), and
`nova_rt_to_f32`'s obvious sibling `nova_rt_to_f64` (**+1**, folded into the manual-additions
list above rather than counted twice).

**Total formally-derived candidates: 196** (177 mechanical + 14 manual + 5 dependency-following).
Every one of these 196 is classified below. Three of them — `nova_rt_to_float`,
`nova_elem_is_str`, `nova_rt_dict_get_or` — were present in the mechanical 177 from the start
but did not surface in the deep-read narrative below because they were not on the arithmetic
family's dependency chain; they are classified in the tables (NEEDS-DECODE, SAFE, SAFE
respectively) with the same rigor as everything else, just called out here since they would
otherwise look like a silent drop.

**Step 1 third supplement (sibling functions, found opportunistically while reading their
neighbours, not from the mechanical/dependency sweep):** `nova_mem_find_tag` itself (the
discriminator being audited against, not a caller of it — included for completeness since the
whole audit rests on its own alignment-reject property, proven not assumed), and five direct
siblings of `nova_rc_is_managed`/`nova_rt_try_unwrap_value` that share their exact proof
(`nova_rc_inc`, `nova_rc_dec`, `nova_rc_dec_internal`, `nova_rt_rc_drop_reassign`,
`nova_rt_rc_drop_temp`, `nova_rt_str_concat`, `nova_rt_unwrap_or`, `nova_rt_wrap_error_context`
— 8 functions). These 9 are classified (all SAFE-BY-CONSTRUCTION) alongside the 196 below but
are not part of the formal 196 count, since dependency-following is unbounded in principle and
this audit stopped once no new *distinct arithmetic behaviour* was being found, not at a fixed
count — see UNCLEAR #3 for where a wider sweep would spend the next pass's budget.

**Grand total classified in this audit: 205.**

Every one is classified below into exactly one of the four required buckets. Where a function's
*safety depends on its own type registration* (e.g. is this parameter ever actually `any`, or is
it statically `float`/`int` so tagging can never reach it?), that was checked against
`nova_compiler.nova`'s `reg[...]` type-scheme table directly — not assumed.

## Bucket counts

| Bucket | Count | Verification |
|---|---|---|
| SAFE-BY-CONSTRUCTION (individually proven) | 36 | Each row has its own specific proof; 9 of the 36 are the "third supplement" siblings above, added for completeness beyond the formal 196 |
| SAFE-BY-CONSTRUCTION (container-guard pattern) | 126 | 5 spot-verified end-to-end; 121 by the general alignment-reject argument (proven, not assumed — see that bucket's opening paragraph), individually named so any later pass can re-verify a specific one |
| NEEDS DECODE / RE-TAG | 41 | Every row shows the specific arithmetic that breaks |
| NEEDS A DISCRIMINATOR FIX | 2 (`nova_rt_pow`, `nova_rt_int_pow`) | Contingent on UNCLEAR #1 |
| OUT OF SCOPE (statically float/int-typed per `reg[...]`; `any` never reaches them — a voluntary boundary-clarification beyond the 196, not formal candidates) | 32 | Confirmed against `nova_compiler.nova`'s `reg[...]` table directly, not inferred from naming |
| UNCLEAR | 3 | Open questions, listed at the end — not a function count |
| **Total classified** | **36 + 126 + 41 + 2 = 205** (of which 196 are the formally-derived candidate set and 9 are opportunistic siblings) | 205 + 32 OOS = 237 functions read and reasoned about in total |

**The load-bearing finding: this is NOT 41 independent fixes.** Five root-cause primitives
carry almost the entire NEEDS-DECODE bucket by dependency. Fix those five and ~30 of the 41
dependants become correct automatically:

| Root cause | Propagates the defect into |
|---|---|
| `nova_elem_to_double` (+ `nova_list_dbl`) — final fallback `return (double)elem;` never decodes | `nova_rt_max`/`min` (mixed-box branch), `nova_rt_sum_f`, `nova_rt_list_min_f`/`max_f`, `nova_rt_list_sum_float`, `nova_rt_list_average`, `nova_rt_sum_any`/`list_min_any`/`list_max_any` (their own mixed-list delegation) |
| `nova_rt_unbox` / `nova_rt_unbox_elem` (+ `_slow` siblings) — no tag branch at all, pass a tagged value through unchanged instead of decoding | `nova_rt_to_int`, `nova_rt_to_f32`, `nova_rt_to_f64`, `nova_rt_format_one`'s `x`/`o`/`b` specs, `nova_rt_hash`'s unbox-first line (safe there by luck — see its row) |
| `nova_rt_to_int`'s untagged fallthrough | `nova_rt_to_u8/u16/u32/u64/i8/i16/i32/i64` (8 functions, all thin wrappers) |
| `nova_rt_add/sub/mul/div/mod/neg`'s pure-int **return** path (decode-in exists, tag-out does not) | nothing downstream — each is its own fix, but they're one shape (add a final `nova_tag_encode`/box-if-overflow) |
| `term_encode_value` / `term_decode_value` — encode drops the tag on the wire, decode never re-tags on the way back | independent of each other, same shape |

---

## Bucket: NEEDS DECODE / RE-TAG (41) — the arithmetic shown

| # | Function | Line(s) | What it computes today | Why tagging breaks it |
|---|---|---|---|---|
| 1 | `nova_rt_abs` | 15856 | Falls to `x < 0 ? -x : x` once box-float and raw-float-bits are ruled out | `-tag(n) = -(2n+1) = -2n-1`, but `tag(-n) = -2n+1`. **Off by exactly 2** for every negative-input case that reaches this line. Matches the plan's original finding; independently re-derived from the live code, including the two upstream checks (box, float-bit-pattern) that precede it — neither of which catches a tagged int, since a tagged int is odd and both those checks require even/aligned or IEEE-exponent bit patterns tagging does not produce at small magnitudes. |
| 2 | `nova_rt_add` | 8421 | Already has gated decode-in (`a_tag`/`b_tag`, `nova_tag_decode`) for both operands — Stage 1 work. Pure-int tail: `return (int64_t)((uint64_t)a + (uint64_t)b);` | Returns the **raw, untagged** sum. The compiler only emits a call to `nova_rt_add` when it could not statically resolve the result type — i.e. the result is stored into an `any` slot. An untagged (even, or coincidentally-odd-but-wrong) sum flowing into an all-tagged `any` world is exactly the "even value slips past the tag check and re-enters find_tag" failure mode C-01 exists to close. Needs one line added: `return NOVA_TAGS_ACTIVE ? nova_tag_encode(sum) /* or box if it overflows 63 bits */ : sum;` |
| 3 | `nova_rt_sub` | 8453 | Same shape as add: decodes tagged operands, returns raw `a - b` | Same gap: no re-tag on the pure-int return. |
| 4 | `nova_rt_mul` | 8466 | Same shape: decodes, returns raw `a * b` | Same gap. Also note: decode happens *before* the `a_is_str`/`ta==LIST` repeat-operator checks, which is correct — `"x"*3` and `[1]*3` must see the real count 3, not `7`. |
| 5 | `nova_rt_div` | 8500 | Decodes both operands, returns raw `a / b` (with the `/0` and `INT64_MIN/-1` guards intact) | Same gap. |
| 6 | `nova_rt_mod` | 8517 | Decodes both, returns raw `a % b` | Same gap. |
| 7 | `nova_rt_neg` | 8534 | Decodes `a`, returns raw `(int64_t)(0ULL - (uint64_t)a)` | Same gap: `neg(tag(n))` after decode computes the correct `-n` but returns it untagged. |
| 8 | `nova_rt_unbox` / `nova_rt_unbox_slow` | 2065, 2070 | `nova_is_box(handle)` correctly says "not a box" for a tagged (odd) handle (alignment reject) → falls to `return handle;` | Returns the value **unchanged, i.e. still tagged**, when the contract of "unbox" is "give me the real number." 16 call sites treat the return value as a usable number without re-checking: `nova_rt_list_get_f` (:3501, "boxed float → raw double bits"), `nova_rt_to_f64` (:15965, `return nova_rt_unbox(val);`), `nova_rt_hash` (:20432 — safe there only by the coincidence proven in row "nova_rt_hash" below), `nova_rt_format_one`'s `x`/`o`/`b` format specs (:22448/:22450/:22452). Needs: `if (NOVA_TAGS_ACTIVE && (handle & 1)) return nova_tag_decode(handle);` ahead of the box check. |
| 9 | `nova_rt_unbox_elem` / `nova_rt_unbox_elem_slow` | 2171, 2180 | Same shape as unbox: not-a-box → `return handle;` unchanged | Same gap. Feeds `nova_rt_list_get` family (:3537), `nova_rt_list_index_where`-adjacent reads (:3580), a list-search comparison (:3620), and dict value reads (:6113). |
| 10 | `nova_elem_to_double` | 2204 | Box → real double or bool→0/1; `nova_elem_is_float(elem)` (box-only, correctly 0 for a tagged int) → false; final line `return (double)elem;` | Bitcasts the **integer value** `elem` to `double` via C's implicit `int64_t→double` conversion — for `elem = tag(n) = 2n+1`, returns `(double)(2n+1)`, not `(double)n`. This is the single widest-blast-radius finding in this audit (see the root-cause table above). |
| 11 | `nova_rt_max` | 15889 | `nova_is_box(a)\|\|nova_is_box(b)` branch: `da = nova_elem_to_double(a), db = nova_elem_to_double(b); return da>=db?a:b;`. Else: `return a>b?a:b;` | **The plan's "accidentally safe" claim is only half true.** The non-box fast path (`a>b?a:b`) IS safe — verbatim return + order-preserving comparison, exactly as the plan argued. But the **mixed** branch (one operand boxed-float, the other a tagged int) calls the broken `nova_elem_to_double` on the tagged operand, which can pick the **wrong winner**: e.g. `max(tag(1_000_000_000), boxed 1.5e9)` computes `da = (double)(2_000_000_001)` ≈ 2.0e9 > `db = 1.5e9`, so it wrongly returns the tagged-int argument even though 1.5e9 > 1e9. Fixed automatically once `nova_elem_to_double` decodes. |
| 12 | `nova_rt_min` | 15896 | Mirror of max | Same correction: safe fast path, broken mixed path via the same dependency. |
| 13 | `nova_rt_sum_any` | 19805 | If every element is a plain (non-box) value: `acc = 0; for(...) acc += l->data[i]; return acc;` | Sums the **tagged bit patterns** directly: `Σ tag(x_i) = Σ(2x_i+1) = 2·Σx_i + count ≠ tag(Σx_i)`. Wrong by construction, not by a fixed offset. Also returns the result **untagged** (needs a final encode too, same as add). If any element IS boxed, delegates to `nova_rt_sum_f` → `nova_list_dbl` → `nova_elem_to_double`, inheriting finding #10 for the *other* (tagged-int) elements in that same mixed list. |
| 14 | `nova_rt_list_product` | 4874 | `prod = (int64_t)((uint64_t)prod * (uint64_t)l->data[i]);` — no `is_box`/`find_tag` guard of any kind | Multiplies tagged bits directly: for two tagged factors, `tag(a)·tag(b) = (2a+1)(2b+1) = 4ab+2a+2b+1`, nowhere near `tag(a·b)`. This is the least-guarded function in the whole arithmetic family — it does not even have today's pre-existing box-float guard that sum/average/max have, so it is also already wrong for boxed floats, independent of C-01. |
| 15 | `nova_rt_list_sum_float` | 4746 | Non-RAW-string elements go through `nova_elem_to_double(v)` | Inherits finding #10 for any tagged-int element in a `list<any>`. Confirmed reachable: `list_sum_float`'s NOVA registration is `nt_fn([nt_list(T)], nt_float())` — **generic over T**, so the identical runtime function serves both a concretely-`list<int>` call (never tagged, safe) and a `list<any>` call (can contain tagged ints, unsafe). Genericity, not the call site, decides reachability. |
| 16 | `nova_rt_list_average` | 4768 | `total += nova_elem_to_double(l->data[i]);` for every element | Same dependency and same generic-T reachability argument as #15. |
| 17 | `nova_rt_sum_f` / `nova_rt_list_min_f` / `nova_rt_list_max_f` / `nova_list_dbl` | 19915, 19921, 19933, 19911 | All three public functions route every element through the shared helper `nova_list_dbl` → `nova_elem_to_double` for the non-`elem_kind==2` case | Same dependency. These are the delegation targets `sum_any`/`list_min_any`/`list_max_any` call the moment any list element is boxed — so a **mixed** list (some tagged ints, one float) corrupts the int side even though `list_min_any`'s own pure-int-only fast path (finding below) is fine. |
| 18 | `nova_rt_list_min_any` / `nova_rt_list_max_any` | 19822, 19834 | Pure-int fast path (`m = l->data[0]; if (l->data[i] < m) m = ...`, verbatim return): safe, identical reasoning to `nova_rt_min`/`max`'s fast path (order-preserving compare, verbatim relay). Mixed-list path: delegates to `list_min_f`/`max_f` | The FAST PATH is genuinely safe (same proof as max/min). The function as a whole is bucketed NEEDS-DECODE because its OTHER branch (any element boxed → delegate to `list_min_f`/`max_f`) inherits finding #17/#10 for the tagged-int elements that ride along in that same list. |
| 19 | `term_encode_value` | 7966 | `find_tag` correctly routes LIST/DICT/STRUCT/BOX/BYTES/RAW cases (all pointers, all safe under tagging — see the SAFE bucket). Default fallthrough: `if (val>0x10000 && nova_is_readable_str(ptr)) {...text...} ntb_byte(b,NOVA_TT_INT); ntb_svarint(b, val);` | **Correction to the plan's framing:** the plan called this "an entirely separate discriminator, not among the functions Stage 1 patched" and implied the discriminator itself was the risk. Direct reading shows `nova_is_readable_str` is *already* tag-safe (it internally routes through `find_tag`'s alignment reject, proven in the SAFE bucket below) — it correctly says "not a string" for a tagged int and does not misfire. **The real gap is one line earlier than the plan located it**: the final `ntb_svarint(b, val)` serializes the raw tagged bit pattern `2n+1` onto the wire as if it were the integer `n`. A remote receiver decoding this term gets the wrong number. Needs a decode (`NOVA_TAGS_ACTIVE && (val&1) → ntb_svarint(b, nova_tag_decode(val))`) inserted before this line, not a discriminator change. |
| 20 | `term_decode_value` (feeds `nova_rt_term_decode`) | 8062 | `NOVA_TT_INT` case: `return ntr_svarint(r);` | The mirror-image bug on the receive side, not previously documented anywhere in the plan. The decoded wire integer is returned **raw/untagged** directly into a context that stores it into an `any` list/dict (`nova_rt_list_append`, `nova_rt_dict_set`) or returns it to the caller as an `any` value. Needs: `return NOVA_TAGS_ACTIVE ? nova_tag_encode(v) /* or box */ : v;` on the way out. |
| 21 | `nova_rt_to_int` | 15912 | Box → unboxed value (safe, box check correctly rejects a tagged int). Not-box, not-string fallthrough: legacy magnitude heuristic (`if (val < -(1<<52) \|\| val > (1<<52)) { check IEEE exponent bits ... }`), then `return val;` | Two independent problems on the same line group: (a) the legacy magnitude heuristic — the same "unsound, already flagged and replaced elsewhere" heuristic `nova_is_likely_float` retired — can misinterpret a *large-magnitude tagged int* (`2n+1` for `n` near `2^51`) as raw float bits and wrongly bitcast it; (b) even when that heuristic doesn't fire, the final `return val;` hands back the value **still tagged**, so `int(some_any_value)` on a genuine int returns `2n+1` instead of `n`. Documented in the function's own comment as symmetric with `nova_rt_to_float` (i.e. genuinely `any`-facing, used for `int(json_decode(...))`-style dynamic casts) — not a concrete-int-only path. |
| 22 | `nova_rt_to_u8/u16/u32/u64` | 15938-15941 | Each is `return nova_rt_to_int(val) & 0xFF.../0xFFFF.../0xFFFFFFFF.../(no mask);` | Pure wrappers — inherit finding #21 verbatim. Masking a wrong (tagged) value just produces a differently-wrong narrowed value. |
| 23 | `nova_rt_to_i8/i16/i32/i64` | 15942-15945 | Sign-extending narrowing wrappers around `nova_rt_to_int` | Same inheritance as #22. |
| 24 | `nova_rt_to_f32` | 15954 | `int64_t raw = nova_rt_unbox(val); memcpy(&d, &raw, ...);` | Inherits finding #8 (`nova_rt_unbox` doesn't decode) — bitcasts the still-tagged bit pattern to a double instead of decoding first. |
| 25 | `nova_rt_to_f64` | 15965 | `return nova_rt_unbox(val);` | Directly is finding #8; listed separately because it is itself a distinct, named, `any`-facing builtin (`f64()`) callers will look up by name. |
| 25b | `nova_rt_to_float` | 15967 | Box → correctly unboxed (comment: "An Any-typed float/bool arrives BOXED... unbox it"). RAW/FAT_STR-string and readable-literal cases → `nova_rt_parse_float`. Final fallback: `return f2i((double)val);` | Exactly `nova_elem_to_double`'s bug (#10), independently present here: for a tagged int, `(double)val` casts `2n+1`, not `n`. `float(json_decode(...))`-style dynamic casts are this function's documented use case, so it is genuinely `any`-facing, not concretely-int-typed. Missed by the initial dependency sweep because it isn't on the `elem_to_double`/`unbox` call chain — found by completing the mechanical-list classification rather than by following a dependency, which is why it is listed separately from finding #10 instead of folded into it. |
| 26 | `nova_rt_format_one` | 22412 | `'d'` spec, non-float case: `ival = val;` (no unbox/decode at all) — `snprintf("%lld", ival)`. `'x'`/`'o'`/`'b'` specs: `nova_rt_unbox(val)` (inherits #8). `'f'`-spec / default-with-precision, non-float case: `d = (double)val;` (same bitcast-without-decode class as #10, on the raw `val` rather than through `nova_elem_to_double`) | Every explicit format spec (`{x:d}`, `{x:x}`, `{x:.2f}`, etc.) on an `any`-typed value prints the wrong number once tagging is live. The single exception: the no-spec, no-precision default path calls `nova_rt_any_to_str(val)`, which **is** already Stage-1-correct (see SAFE bucket) — so plain `{x}` interpolation is fine today and will stay fine; only an explicit type/precision spec is broken. High traffic: this is the runtime backing every `format()`/f-string-style call with a spec. |
| 27 | `nova_rt_format` | 22275 | Inline spec-parsing logic structurally identical to `format_one`'s (own copy of the fill/align/width/precision/type-char parse, then the same per-`type_ch` render switch) | Same defect class and same per-spec breakdown as #26; listed separately because it is a distinct, separately-compiled function (multi-arg `format("{0} {1}", args)`), not a call-through to `format_one`. |

## Bucket: NEEDS A DISCRIMINATOR FIX (2)

| Function | Line | Its own heuristic | Why it's separate from what Stage 1 patched |
|---|---|---|---|
| `nova_rt_pow` | 14883 | `int x_box = nova_is_box(x), y_box = nova_is_box(y); if (!x_box && !y_box) { ux/uy exponent-field magnitude test → nova_rt_int_pow(x,y) if "looks like an int" }` else `pow(nova_float_arg(x), nova_float_arg(y))` | This is the exact "old unsound magnitude heuristic" that `nova_is_likely_float`'s own comment says was retired everywhere else in the codebase for being wrong on large ints — it is still live here, and it is a *second, independent* int-vs-float discriminator from the one Stage 1 patched (`nova_is_box`/`nova_is_likely_float`). It does not test bit 0 for a tag at all. If a genuinely `any`-typed tagged int reaches this function (see UNCLEAR #1 below), a large tagged value can be misclassified as float bits and fed through `nova_float_arg`'s raw-bitcast fallback, or a small tagged value can pass the heuristic and be int-pow'd on the *tagged* magnitude (`nova_rt_int_pow(tag(n), tag(m))` computing `(2n+1)^(2m+1)`, nowhere near `n^m`). |
| `nova_rt_int_pow` | (called from :14890) | The exact-integer-power loop `nova_rt_pow` calls when its heuristic decides both operands "look like" ints | Carries no discriminator of its own — it inherits whatever `nova_rt_pow` hands it. Bucketed here rather than separately because its risk is entirely contingent on the SAME open question (UNCLEAR #1): if `nova_rt_pow` never receives a genuine tagged int, neither does this function; if it does, this is where `(2n+1)^(2m+1)` actually gets computed. |

## Bucket: SAFE-BY-CONSTRUCTION — individually proven (36)

Each of these was read in full and the proof is specific to it, not asserted by pattern.

| Function | Line | Proof |
|---|---|---|
| `nova_is_box` | 2018 | `if (a & 7) return 0;` — a tagged handle is odd, so this alignment check alone rejects it *before* `nova_mem_find_tag` is ever called. Zero cost, zero risk. |
| `nova_mem_find_tag` | 1756 | Is itself the authority; its documented 7-layer filter includes the alignment reject (`:1607` in the source) that every other function's safety depends on. Not itself a "candidate" so much as the load-bearing primitive every proof above cites. |
| `nova_is_readable_str` | 2664 | Multi-layer, all independently tag-safe: (1) `a < 0x10000` early-rejects every small tagged int with no memory touch; (2) `nova_mem_find_tag` (via `nova_is_box`'s alignment path) rejects any odd value before the int-str-cache/module-range checks run; (3) the module-range branch is gated by `g_lit_relocated` (confirmed set once every literal is moved into the RC arena — see the file's own relocation invariant), so a coincidental address match is rejected outright; (4) the final fallback re-checks `a & 7` before touching memory at all. Four independent layers, each individually sufficient. |
| `nova_is_likely_float` | 8367 | Box-kind-only test (`nova_is_box(v)` then `bx->kind==NOVA_BOX_FLOAT`) — the old magnitude heuristic was already deleted here by the value-model overhaul, so there is nothing left in this function that inspects the bits of a non-box value. A tagged int is rejected at the `nova_is_box` gate. |
| `nova_rc_is_managed` / `nova_rc_inc` / `nova_rc_dec` / `nova_rc_dec_internal` / `nova_rt_rc_drop_reassign` / `nova_rt_rc_drop_temp` | 16224, 16247, 16272, 16299, 16317, ~16339 | All route exclusively through `nova_mem_find_tag`, plus an early `val < 0x10000` reject in inc/dec that is correct either way (a value that small was never going to be a heap object, tagged or not). The comment at `:22991` states the invariant explicitly for this exact function: "a heap pointer is always EVEN, `nova_mem_find_tag`/`nova_rc_is_managed` already reject any odd value." |
| `nova_deep_copy_rec` | 6375 | `if ((uint64_t)v < 0x10000ULL) return v;` and, for anything larger that `find_tag` doesn't recognise as LIST/DICT/STRUCT/TARRAY (i.e. every tagged int, via the alignment reject), the function's true default is to return `v` bit-identical. This is correct *because* copying a scalar is semantically a no-op — whatever representation the scalar uses (raw or tagged), returning it unchanged is the right answer, not an approximation of one. |
| `nova_rt_channel_send_move` | 9147 | For `value >= 0x10000`, the arena-escape special case is gated by `nova_mem_find_tag(_ms_p) != -1` — false for a tagged int (alignment reject), so a tagged int always takes the plain zero-copy enqueue path, which transfers the bit pattern verbatim. Move semantics require verbatim transfer; that is exactly what happens regardless of tag state. |
| `nova_dict_keyhash` | 6000 | Already Stage-1-gated (`if (NOVA_TAGS_ACTIVE && (key&1)) return nova_int_hash_mix((uint64_t)key);`). Sound *without* decoding first: hashing is required only to agree with `nova_rt_hash`'s own tail (see next row) and with equality — tagging is an injective map, so two keys equal after decoding are equal before it too, and both this function and `nova_rt_hash` hash the *same* (tagged) representation with the *identical* finalizer (`nova_int_hash_mix`), by explicit design (comment: "the SAME finalizer nova_rt_hash's plain-int tail uses"). |
| `nova_dict_keymatch` | 6014 | Already Stage-1-gated. A confirmed-tagged probe is definitionally not a string (skips the alignment-dance safely) and falls to `nova_rt_eq(stored, probe)`, which is itself proven sound below. |
| `nova_rt_hash` | 20428 | `val = nova_rt_unbox(val);` does **not** decode a tag (see NEEDS-DECODE finding #8) — but this is harmless *here specifically*: the plain-int tail (`return nova_int_hash_mix((uint64_t)val);`) hashes whatever bit pattern survives, and that is the *identical* bit pattern + *identical* finalizer `nova_dict_keyhash`'s fast path uses for the same logical key. Hash/equality consistency requires only that equal logical values produce equal hashes under a fixed, shared convention — which holds because every consumer of a tagged int, at Stage-2 steady state, always sees the tagged representation, never a mix. This is a genuine "two wrongs make a right" case, and it is exactly why this function needed to be read rather than pattern-matched: `nova_rt_unbox`'s general defect (#8) does *not* propagate here. |
| `nova_rt_type_of` / `nova_rt_type_hash` / `nova_rt_type_name` | 8852, 8829, 24724 | All three classify by *shape* (box kind / mem tag / final string-or-int fallback), never by *value*. The default case for anything that isn't a box, container, or readable string returns the constant "int" (or its djb2 hash / platform string) — which is the semantically correct answer for a tagged int regardless of what `n` is. No decode is needed because the classification never depends on the decoded value. |
| `nova_elem_is_float` | 2196 | `if (nova_is_box(elem)) return kind==FLOAT; return 0;` — a tagged int is rejected at the box check and correctly reported as "not a float." This is a pure classification, unlike its sibling `nova_elem_to_double` (NEEDS-DECODE #10) which computes a value. |
| `nova_elem_is_str` | 5758 | `if ((uint64_t)v <= 0x10000) return 0;` then `find_tag`/`nova_is_readable_str` — identical structure and identical proof to `nova_is_readable_str` itself: every layer that would need to fire for a false positive already rejects an odd (tagged) value. Pure classification, no value computed. |
| `nova_rt_max` (non-box fast path) / `nova_rt_min` (non-box fast path) | 15889, 15896 | `return a>b?a:b` / `a<b?a:b` when neither operand is a box: tagging is `n ↦ 2n+1`, a strictly increasing affine map, so it preserves order — `tag(a)>tag(b) ⟺ a>b`. And the function returns the **winning argument's representation verbatim**, not a recomputed value, so whichever tagged/untagged form was passed in flows back out unchanged. (Bucketed under NEEDS-DECODE overall because of the mixed-box branch — see finding #11/#12 — this row documents specifically why the *other* branch needs no change.) |
| `nova_rt_list_min_any` / `nova_rt_list_max_any` (pure-int fast path) | 19822, 19834 | Identical proof to the row above, same order-preservation + verbatim-return argument. (Also bucketed under NEEDS-DECODE overall for the mixed-list delegation branch — finding #18.) |
| `nova_result_probe` / `nova_rt_unwrap_or` / `nova_rt_try_unwrap_value` / `nova_rt_wrap_error_context` | 22140, 22157, 22169, 22192 | All relay `r->value` (the `Result`/`Option` payload) verbatim — none of them decode, re-encode, or arithmetically inspect it. Whatever representation convention the payload uses (tagged or not, a question this audit did not need to resolve — see UNCLEAR #2), pass-through is representation-preserving by construction, the same "verbatim argument" argument as min/max. |
| `nova_rt_truthy` | 8550 | Already Stage-1-gated: `if (NOVA_TAGS_ACTIVE && (v&1)) return nova_tag_decode(v)!=0?1:0;` — explicit decode before the zero test, needed because `tag(0)=1` which is truthy under a naive bit test. Fully correct as written; the gate is the only thing standing between this and being live. |
| `nova_cmp_f` / `nova_rt_cmp` / `nova_rt_eq` | 8584, 8597, 8642 | All three already carry the full Stage-1 gated-decode logic (shown in the migration plan's own excerpt and independently re-verified line-by-line here): both-tagged fast path decodes and compares numerically; mixed tagged-vs-box path routes through `nova_cmp_f`, which itself decodes a tagged operand before the float check; the final fallback decodes exactly one tagged side before the unbox+compare tail. Their return values (-1/0/1, or 0/1) are consumed internally (by `lt`/`le`/`gt`/`ge`/`==`) as booleans/tri-state ints, never re-stored into an `any` slot, so no re-tag is needed on the output side. |
| `nova_to_double` | 8382 | Already Stage-1-gated: `if (NOVA_TAGS_ACTIVE && (v&1)) return (double)nova_tag_decode(v);` precedes every other check. Returns a `double`, never an `any`-facing `int64_t`, so no output-side concern either. |
| `json_stringify_value` / `json_pretty_value` | 7591, ~7770 | Both already Stage-1-gated identically: a confirmed tagged value renders its **decoded** decimal form directly (`snprintf("%lld", nova_tag_decode(val))`), skipping `find_tag` entirely. Correct as written. |
| `nova_rt_any_to_str` / `nova_rt_elem_to_str` | 8134, 8184 | Both already Stage-1-gated: `if (NOVA_TAGS_ACTIVE && (val&1)) return nova_rt_int_to_str(nova_tag_decode(val));` before anything else runs. The un-gated default tail (`nova_rt_int_to_str(val)`) is exactly what fires today for an ordinary odd int and is provably correct once real tagged ints replace them, because the *only* thing that changes is which values are odd — the decode branch now intercepts them first. |
| `nova_rt_str_concat_safe` / `nova_rt_str_concat` / `nova_str_safe` | 8351, 3811, 2727 | These treat "`find_tag` returns -1" identically whether the underlying scalar is a raw int or a tagged int — the branch structure does not distinguish the two cases at all, so tagging changes nothing about this function's behaviour, correct or not. (There is a separate, *pre-existing* question — orthogonal to C-01 — about whether a bare scalar operand of `+` ever reaches this function with neither side stringified; if it does, `nova_str_safe` renders it as `""` rather than its decimal form regardless of tag state. That is a same-before-and-after-tagging question, not a composability question, so it is out of this audit's scope and not asserted as a finding here — flagging only that it is orthogonal, not resolved.) |

## Bucket: SAFE-BY-CONSTRUCTION — container-guard pattern (126)

Every list/dict/set CRUD, slice, search, and structural-transform function in the file opens
with a guard of the shape:

```c
if (nova_mem_find_tag((void*)(uintptr_t)handle) != NOVA_MEM_LIST) return <safe default>;
```

This guard is safe under tagging for a reason independent of any per-function logic: it is
asking **"is `handle` a real container?"**, not **"what number does this hold?"** —
`nova_mem_find_tag`'s alignment reject (proven above) already answers "no" for any odd
value, tagged or not, so a bare tagged int accidentally passed where a list/dict handle was
expected gets the exact same (correct) "not a container" rejection it gets today as a plain
odd int. This is a type-confusion guard, not a value interpretation, so tagging is inert to it
by construction.

**Spot-verified individually** (read end-to-end, not just pattern-matched): `nova_rt_dict_set`,
`nova_rt_list_append`, `nova_rt_list_to_dict`, `nova_rt_list_without` (via `nova_rt_eq`, proven
sound above), `nova_rt_list_each_cons`. These confirm the guard pattern holds and that the
*payload*-level operations in these five (append/set copy a handle verbatim; `eq` is
tag-correct) are also safe.

**Classified by the general argument above, not individually re-read end-to-end** (the honest
coverage gap in this audit — flagged rather than glossed over): `nova_as_dict`, `nova_as_list`,
`nova_rt_dict_get_or`, `nova_field_get_or`, `nova_intern_h`, `nova_is_null_box`, `nova_list_deopt`,
`nova_rt_box_float`, `nova_rt_box_int`, `nova_rt_bytes_get`, `nova_rt_bytes_set`,
`nova_rt_contains`, `nova_rt_dict_clear`, `nova_rt_dict_count`, `nova_rt_dict_del`,
`nova_rt_dict_delete`, `nova_rt_dict_filter`, `nova_rt_dict_from_list`,
`nova_rt_dict_from_pairs`, `nova_rt_dict_get_concat2`, `nova_rt_dict_has`,
`nova_rt_dict_invert`, `nova_rt_dict_keys`, `nova_rt_dict_len`, `nova_rt_dict_map_keys`,
`nova_rt_dict_map_values`, `nova_rt_dict_reject_keys`, `nova_rt_dict_select_keys`,
`nova_rt_dict_set_concat2`, `nova_rt_dict_size`, `nova_rt_dict_to_list`, `nova_rt_dict_update`,
`nova_rt_dict_values`, `nova_rt_dict_zip`, `nova_rt_flatten`, `nova_rt_float_to_str`,
`nova_rt_for_destr_init`, `nova_rt_for_iter_init`, `nova_rt_for_kv_init`, `nova_rt_index_get`,
`nova_rt_index_get_abs`, `nova_rt_index_of`, `nova_rt_index_set`, `nova_rt_is_struct_value`,
`nova_rt_iter_get`, `nova_rt_iter_has_next`, `nova_rt_join`, `nova_rt_len`, `nova_rt_len_any`,
`nova_rt_list_chunk`, `nova_rt_list_clear`, `nova_rt_list_compact`, `nova_rt_list_concat`,
`nova_rt_list_contains`, `nova_rt_list_count_val`, `nova_rt_list_dedup`, `nova_rt_list_drop`,
`nova_rt_list_drop_while`, `nova_rt_list_enumerate`, `nova_rt_list_extend`,
`nova_rt_list_first`, `nova_rt_list_flat_map`, `nova_rt_list_flatten`,
`nova_rt_list_flatten_deep`, `nova_rt_list_for_each`, `nova_rt_list_frequency`,
`nova_rt_list_get`, `nova_rt_list_group_by`, `nova_rt_list_index_where`,
`nova_rt_list_insert`, `nova_rt_list_insert_at`, `nova_rt_list_interpose`,
`nova_rt_list_is_kind2`, `nova_rt_list_last`, `nova_rt_list_len`, `nova_rt_list_map_indexed`,
`nova_rt_list_max_by`, `nova_rt_list_min_by`, `nova_rt_list_nth`, `nova_rt_list_partition`,
`nova_rt_list_pop`, `nova_rt_list_reduce`, `nova_rt_list_reject`, `nova_rt_list_remove`,
`nova_rt_list_replace_at`, `nova_rt_list_reverse`, `nova_rt_list_rotate`, `nova_rt_list_scan`,
`nova_rt_list_set`, `nova_rt_list_shuffle`, `nova_rt_list_slice_from`, `nova_rt_list_sort`,
`nova_rt_list_sorted_by`, `nova_rt_list_sum_by`, `nova_rt_list_swap`, `nova_rt_list_take`,
`nova_rt_list_take_while`, `nova_rt_list_to_str`, `nova_rt_list_transpose`,
`nova_rt_list_unique`, `nova_rt_list_windows`, `nova_rt_list_zip`, `nova_rt_list_zip_longest`,
`nova_rt_list_zip_with`, `nova_rt_set_add`, `nova_rt_set_has`, `nova_rt_set_len`,
`nova_rt_set_remove`, `nova_rt_set_to_list`, `nova_rt_slice_any`, `nova_rt_str_guard_bytes`,
`nova_rt_str_len`, `nova_rt_take_error_msg`, `nova_rt_tarray_of_list`, `nova_rt_ws_send`,
`nova_secret_span`, `nova_str_len_fast`, `nova_struct_to_str`, `nova_ta_of`, `nova_float_arg`
(this last one is float-only per its own doc comment and the OUT-OF-SCOPE argument below — kept
in this bucket rather than "out of scope" only because it *does* call `nova_is_box` directly,
unlike the pure-registration-excluded functions in that bucket).

Where these closure-taking functions (`sort`, `sorted_by`, `min_by`, `max_by`, `reduce`,
`group_by`, `partition`, `scan`, `zip_with`, `for_each`, `map_indexed`) compare or combine
elements, they do so via a caller-supplied NOVA closure (opaque to this runtime) or via
`nova_rt_eq`/`nova_rt_cmp` (both proven sound above) — never via raw arithmetic on the element
bits themselves, which is what would make them NEEDS-DECODE candidates instead.

## Bucket: OUT OF SCOPE — statically typed, `any` never reaches them (32)

These take/return `int64_t` and several call `nova_is_box`/`nova_float_arg`, but their NOVA-level
type registration in `nova_compiler.nova`'s `reg[...]` table is a **concrete, non-generic**
signature — confirmed by reading the registration, not assumed from the name:

- `reg["pow"]` (float branch only — its int-detection heuristic is the separate NEEDS-A-FIX
  finding above), `reg["clamp"]`, `reg["fma"]` — all exactly `(float,float[,float]) → float`.
- `reg["round"]`, `reg["floor"]` — `(float) → int`, and the reverse: `reg["to_hex"]` is
  `(int) → string`, `reg["from_hex"]` is `(string) → int` — none generic.

Functions in this bucket: `nova_rt_clamp`, `nova_rt_fma`, `nova_rt_floor`, `nova_rt_ceil`,
`nova_rt_round`, `nova_rt_sin`, `nova_rt_cos`, `nova_rt_tan`, `nova_rt_asin`, `nova_rt_acos`,
`nova_rt_atan`, `nova_rt_atan2`, `nova_rt_log`, `nova_rt_log2`, `nova_rt_log10`, `nova_rt_exp`,
`nova_rt_fabs`, `nova_rt_fmod`, `nova_rt_sqrt`, `nova_rt_sinh`, `nova_rt_cosh`, `nova_rt_tanh`,
`nova_rt_cbrt`, `nova_rt_hypot`, `nova_rt_isnan`, `nova_rt_isinf`, `nova_rt_copysign`,
`nova_rt_nextafter`, `nova_rt_lgamma`, `nova_rt_erf`, `nova_rt_to_hex`, `nova_rt_from_hex`.
(32 unique names; `nova_rt_pow`'s float branch is the same shape as this bucket but the function
as a whole is bucketed under NEEDS-A-DISCRIMINATOR-FIX because of its int-branch heuristic, so
it is not repeated here.)

The general principle, confirmed against real registration data rather than inferred from the
"statically-typed arithmetic never reaches sniffing" claim in the migration plan: a builtin is
only exposed to C-01 tagging if its parameter type is `any` **or** generic over a type variable
`T` that can legally instantiate to `any` (e.g. `list<T>`, since `list<any>` is a real NOVA
type — this is exactly why `list_sum_float`/`list_average`, both registered as `list<T>→float`,
ARE exposed, per finding #15/#16, while `pow`/`clamp`/`fma`, registered with no type variable at
all, are not).

## UNCLEAR (3)

1. **Is `nova_rt_pow`'s int-detection heuristic actually reachable with a genuine tagged
   `any`-int, or does every call site coerce to float first?** `reg["pow"]` is
   `(float,float)→float` with no generic parameter, which by the OUT-OF-SCOPE bucket's own
   argument should mean an int argument is coerced to float representation before the call —
   in which case the `x_is_int`/`nova_rt_int_pow` branch inside `nova_rt_pow` would be dead code
   for the `any`-widen path specifically (it could still fire for a literal like `pow(2,10)`
   resolved at a different, purely-int call site, which is a separate, non-`any` question this
   audit did not chase). Resolving this requires reading the compiler's call-site coercion
   codegen for a `T`-free builtin call with a provably-int argument, which is outside this
   runtime-only audit's scope. **This determines whether finding "NEEDS A DISCRIMINATOR FIX" is
   load-bearing or purely defensive** — recommend the next attempt resolve it before spending a
   Stage-2 edit on `nova_rt_pow`.
2. **What representation does a `Result<T,E>`/`Option<T>` payload slot (`NovaResult.value`)
   use when the concrete `T` is `int` but reached through an erased/generic path?** This does
   not change the classification of `nova_result_probe`/`nova_rt_unwrap_or`/
   `nova_rt_try_unwrap_value`/`nova_rt_wrap_error_context` (verbatim relay is safe regardless of
   the payload's representation convention), but Stage 2's producer enumeration should confirm
   whether `Ok(some_any_int)` construction is itself a widen point that needs tagging — this
   audit covers the *consumer* side only.
3. **The 126-function container-guard bucket's individual bodies were not all read end-to-end**
   (5 were; the rest were classified by the proven general argument about
   `nova_mem_find_tag`'s alignment reject). The general argument is sound and load-bearing, but
   a future pass with more budget should spot-check a wider sample, especially the sort/group/
   dedup family's hashing (`nova_rt_list_unique`, `nova_rt_list_frequency`, `nova_rt_list_dedup`
   likely route through `nova_rt_hash`, proven sound above, but this was inferred from naming
   and general architecture, not confirmed by reading each body).

## What Stage 2 must therefore change

Given the root-cause table above, Stage 2's real edit list is much shorter than 41 independent
functions:

1. **`nova_elem_to_double`**: add a `if (NOVA_TAGS_ACTIVE && (elem&1)) return (double)nova_tag_decode(elem);` guard before the box check. Fixes 9 dependants in one edit.
2. **`nova_rt_unbox` / `nova_rt_unbox_elem`**: add the same one-line decode guard to each. Fixes their `_slow` siblings and ~5 more dependants (`to_int`'s box-path — already fine — plus `to_f32`/`to_f64`/`format_one`'s hex/octal/binary specs).
3. **`nova_rt_add/sub/mul/div/mod/neg`**: each needs one line added to its *existing* Stage-1 decode scaffolding — encode (or box-if-overflow) the pure-int result before returning. Six near-identical, mechanically-similar edits.
4. **`nova_rt_abs`**: decode before negating, re-tag after (or route through the already-decoded value the box/float checks leave behind).
5. **`nova_rt_sum_any` / `nova_rt_list_product`**: decode each element before accumulating, re-tag/box the final result.
6. **`term_encode_value` / `term_decode_value`**: one decode line before `ntb_svarint`; one encode line after `ntr_svarint`.
7. **`nova_rt_to_int` and `nova_rt_to_float`**: decode (or route through the already-correct box path) before the legacy magnitude-heuristic block in `to_int` and the bare `(double)val` cast in `to_float`; `to_int`'s heuristic should also be re-examined since it is the same class of bug `nova_is_likely_float` already fixed elsewhere — arguably delete it in favour of a tag check, folding two fixes into one.
8. **`nova_rt_format_one` / `nova_rt_format`**: fix at the call site by using the now-fixed `nova_rt_unbox` (item 2) and adding the missing decode to the `'d'` spec's `ival = val` line and the `'f'`/default `d = (double)val` line.
9. **`nova_rt_pow`**: resolve UNCLEAR #1 first; if reachable, replace the legacy magnitude heuristic with an explicit tag-bit check consistent with `nova_is_likely_float`'s already-fixed approach.

Everything in the two SAFE-BY-CONSTRUCTION buckets (36 + 126 = 162 functions) needs **zero**
changes — that is the good news this audit produces: the blast radius the plan estimated at
"~50-60 genuinely exposed sites" turns out to be 41 functions (plus one contingent
discriminator fix) that concentrate into roughly 9 mechanical edits once the dependency
structure is accounted for (the root-cause table at the top of this document), not 41
independent ones.
