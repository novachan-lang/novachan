# RESUME HERE — C-01 gap 2 handoff (2026-12-12)

Start here if you are a new Claude session picking up the C-01 tagged-values work. Read this file,
then `NOVA_DESIGN/EXECUTION_STATE.md` (the live tracker), then `NOVA_DESIGN/C01_GAP2_UNTAG_PASS.md`
(full design, edit tables and results). Everything below is checked against the code as of the
commit that added this file.

## 1. Where things stand

- **Branch:** `claude/c01-gap2-m2a-uniform`. It forks from `claude/c01-gap2-untag-pass` at `9b94052c`
  (milestone 1), which was made from master `91f1c3b3`. Never push to master; no PR has been opened.
  The older branch `c01-gap2-untag-pass` is unrelated and stays untouched.
- **Read this first: there are two competing milestone 2 designs.** While this work was in progress,
  another session ("Account B", see `COORDINATION.md` on `claude/c01-gap2-untag-pass`) pushed its own
  milestone 2 to `claude/c01-gap2-untag-pass` (commits `fbedb7eb`..`f6da85da`): **design K**, where an
  all-int list keeps raw int64 storage marked `elem_kind = 1` and the runtime tags on egress
  (`nova_rt_list_mark_int`, `nova_rt_list_get_i`, kind-1 paths in `list_get`/`iter_get`/`contains`/
  `range`). This branch holds **Option U**: every list element is uniform (tagged) under the gate.
  They conflict directly (for example `nova_rt_range` marks kind 1 there and tags elements here), so
  this branch was NOT rebased onto it. Choosing one design is the owner's decision; do not merge the
  two branches until it is made. Points for the choice: U keeps one element representation and needs
  no kind checks on reads, but makes every typed int read and write pay a tag or decode; K keeps
  int-list loops raw and fast, but every runtime function reading `data[i]` must handle kind 1, and a
  missed one silently mistags.
- **Commits on this branch:**
  - `9b94052c` — gap 2 milestone 1: the consumer/untag pass (edges E1-E8, `nova_rt_untag_int`,
    `nova_rt_div_i64`, `nova_rt_mod_i64`).
  - the commit that adds this file (on `claude/c01-gap2-m2a-uniform`) — gap 2 milestone 2a, **WIP**: uniform list storage, the review
    fixes, and gap 3 (overflow-safe tagging) closed.
- **Tagging is OFF by default** on both sides: compiler gate `nova_emit_tags_active()` reads env
  `NOVA_EMIT_TAGS=1`; runtime gate is `#define NOVA_TAGS_ACTIVE 0` in `nova_runtime.c`. With the gates
  off, output is identical to master (checked, see section 4). Both gates must flip together, and only
  after every item in section 3 closes.

## 2. What milestone 2a changed (all gated)

The rule now: with the gate on, **every list element is uniform** (tagged int, box or pointer),
including homogeneous int lists. The compiler decodes where it reads a proven-int element and tags
where it writes one. The runtime must decode where it does int arithmetic on elements and tag where it
appends an int it computed (that runtime sweep is only partly done; section 3).

`nova-compiler/compiler/nova_compiler.nova`:
| Function / site | Change | State |
|---|---|---|
| `ir_infer_one`, make_list | all-int literals tagged too (`ml_tag_ints`) | done, tested |
| `ir_infer_one`, `nova_rt_list_append` intlist path | calls `nova_rt_list_append_itag` | done, tested |
| `ir_infer_one`, index_set | removed the raw-store exception; int stores tagged | done, tested |
| `ir_infer_one`, `nova_rt_list_create_filled` | int fill calls `nova_rt_list_create_filled_itag` | done, tested |
| `ir_infer_one`, unknown runtime result | `ir_builtin_ret_raw` (new, 457 builtins) types raw Int/Bool results `"int"` instead of `"val"` | done, tested |
| `ir_infer_block`, index_get | proven-int read = uniform read + `nova_rt_untag_int` | done, tested |
| `ir_infer_block`, contains | int needle calls `nova_rt_contains_ik` | done, tested |
| `ir_infer_block`, new eq/neq/lt/le/gt/ge branch | raw int facing explicit any/val is tagged | done, tested |
| `ir_builtin_elem_param` (new) | element/dict-value/callback params tag an int arg (E1) | done, tested |
| `ir_tag_int_reg`, `ire_emit_tag_int`, closure-capture and lambda-return tags | all call `nova_rt_tag_int` (boxes \|n\| >= 2^62). Closes gap 3 | done, tested; perf cost not measured |
| trampoline emitter | decodes a uniform arg for a target param whose view is int | done, tested |
| HOF lambda mono | under the gate an intlist lambda param stays any | done, tested |
| `ire_emit_function` | per-function reset of `ire_const_int` | done, tested |
| call emitter `_is_mut` | `nova_rt_list_append_itag` counts as a mutator (memory fix) | done, tested |

`nova-compiler/compiler/nova_runtime.c`:
| Function | Change | State |
|---|---|---|
| `nova_rt_list_create_filled_itag`, `nova_rt_contains_ik` | new, ungated (only called from gated output) | done, ASAN-clean |
| `nova_rt_range`, `nova_rt_range_from_to` | tag elements under `NOVA_TAGS_ACTIVE` | done |
| `nova_rt_intlist_to_str`, `nova_rt_sum`, `nova_rt_sum_any`, `nova_rt_list_min`, `nova_rt_list_max` | decode elements under the gate | done |
| `nova_rt_pfor` (both paths), `nova_rt_list_each_index` | pass a tagged index under the gate | done, not yet in an ASAN probe (see 5) |

Docs updated in the same commit: `NOVA_DESIGN/C01_GAP2_UNTAG_PASS.md` (section 6 and 7) and
`NOVA_DESIGN/EXECUTION_STATE.md`.

## 3. What to do next, in order

1. **Milestone 2b: runtime producer/consumer sweep in `nova_runtime.c`.** About 50 sites append an
   int they computed into a list (`enumerate`, `list_enumerate`, `for_kv_init` pairs, `range_step`,
   `code_points`, `tensor_shape`, `semver_parse`, `list_running_sum`, `cumsum`, `min_max`, `sliding_*`,
   `find_all_indices`, `span_indices`, `range_inclusive`, `zip_index`, `await_any`, `select`, ...), and
   about 120 functions do arithmetic or `==` on raw `l->data[i]` (`list_max_val`, `list_median`,
   `list_sum_int`, `dict_values_max`, `list_count_eq`, ...). Suggested shape: a helper
   `nova_list_push_int(list, n)` = `nova_rt_list_append(list, NOVA_TAGS_ACTIVE ? nova_tag_or_box(n) : n)`
   and a decode macro for reads. Each element-returning Int builtin then returns a uniform value, so
   check it is NOT in `ir_builtin_ret_raw`'s table (that table already excludes the ones listed in its
   comment). Find candidates with `grep -n 'nova_rt_list_append(' nova_runtime.c` (519 sites; most pass
   `l->data[i]` through and are already fine). This fixes `stdlib_test`, `normx_xcheck` and review
   finding 5 (\|n\| >= 2^62 equality inside the runtime).
2. **Bools into `any`.** A raw bool 0/1 crossing a user-fn or lambda edge is not made uniform; a
   `filter` predicate returning raw 1 is decoded as tag 0. Fixes `map_filter_test`, `generics_test`.
3. **Struct fields.** `nova_rt_field_get` should tag an int field on egress under the gate; typed field
   reads need their typing fixed (`struct_methods_test`, `struct_advanced_test`, `match_advanced_test`).
4. **Dict keys.** Int keys are raw everywhere and compared by representation; making them uniform
   touches hashing and every key-producing function (`keys`, `items`, dict HOF callbacks that pass
   `d->keys[i]` to a trampoline that now decodes int params).
5. Then: `abs(0 - 3) == three` is wrong with the gate on (also in milestone 1, not investigated);
   `ire_const_float` has the same cross-function leak `ire_const_int` had (fixing it changes gate-off
   IR, so it needs its own careful change); `nova_runtime_wasm.c` lacks all the new runtime symbols;
   measure the perf of the `nova_rt_tag_int` call before the flip.
6. Run `nova_ci.ps1` in both memory modes on a machine with PowerShell (never run on this branch).

## 4. How to build and test (Linux, used for this work)

Kill-on-timeout on every binary run (`timeout -k 2 N`). Paths relative to the repo root.

```
export NOVA_HOME=$PWD/nova-compiler NOVA_NO_CACHE=1
SRC=nova-compiler/compiler
# runtime objects: gate off (rt0) and gate on (rt1)
clang -O1 -c -o rt0.o $SRC/nova_runtime.c -Wno-everything
sed 's/^#define NOVA_TAGS_ACTIVE 0$/#define NOVA_TAGS_ACTIVE 1/' $SRC/nova_runtime.c > rt_tags.c
clang -O1 -c -o rt1.o rt_tags.c -I$SRC -Wno-everything
# seed compiler from the checked-in Linux IR, then build from source
clang -O1 -o nova_seed $SRC/nova_compiler_linux.ll rt0.o -lpthread -ldl -lm -Wno-everything
timeout 300 ./nova_seed compile -o g4.ll $SRC/nova_compiler.nova && clang -O1 -o nova_g4 g4.ll rt0.o -lpthread -ldl -lm -Wno-everything
```

- **Self-compile fixpoint (must hold):** with the gate off, A compiles the source to `a.ll`, link it,
  that binary compiles the source to `b.ll`, link, compile again to `c.ll`; `md5sum` of all three must
  match. Last result: `22164abb9fe64dbf2c644bd1da62a59e` three times (each build about 50 s).
- **Gate-off identity:** build a master compiler (checkout `91f1c3b3`, same recipe) and compare the
  `.ll` each compiler emits for every `nova-compiler/test_programs/*.nova` with `NOVA_EMIT_TAGS` unset
  (compile in place, from `test_programs/`). Every program must give byte-identical IR or fail
  identically (same exit code and stderr). Last full run: 3,190 identical, 1,263 identical failures,
  0 differ (before the review fixes); after them, a partial run of 1,587 had 0 differ. Repeat with
  `NOVA_NO_FULLRC=1` on the 64 core tests (64/64 identical).
- **Gate-on checks** (compare each against the gate-off reference = no `NOVA_EMIT_TAGS` + `rt0.o`;
  the gate-on build is `NOVA_EMIT_TAGS=1` + `rt1.o`):
  - core suite: the 64 CI core tests; last 58/64 match. Remaining 6: `generics_test`,
    `match_advanced_test`, `map_filter_test`, `stdlib_test`, `struct_advanced_test`,
    `struct_methods_test`.
  - golden: `test_programs/value_model_ptr_golden.nova` must print `attempted=145 expected=145` and
    PASS (now does with the gate on; milestone 1 was 127). `value_model_golden.nova` has 2 float-return
    failures that are the same on master.
  - 401-program differential sample: last 186 of 326 buildable programs correct with the gate on
    (milestone 1: 101).
- **ASAN:** build the runtime with `gcc -O1 -g -fsanitize=address,undefined -fno-sanitize-recover=undefined`
  for both gate values and link a probe; run with `ASAN_OPTIONS=detect_leaks=0`.

Note: the helper scripts used for these runs lived in a temporary container and are gone; the
recipes above are what they did.

## 5. Known problems and dead ends

- **Int decode is not idempotent.** A raw odd int is bit-identical to a tagged one. Only untag a
  register whose `rt` entry is explicitly `"any"`/`"val"`, and only where that is true proof (the review
  found `"val"` was assigned to raw runtime results; `ir_builtin_ret_raw` now covers that).
- **Trampoline argument decode** broke `[1,2,3].map(dbl)` in milestone 1 (runtime passed raw
  elements) and was reverted then. It is back now and correct only because list elements are uniform
  and `pfor`/`each_index` were fixed. Any runtime HOF that passes a computed raw int or a raw dict key
  to a callback will break it again (dict HOFs still do; item 4 above).
- Inline `shl`/`or` tagging silently dropped the top bit for \|n\| >= 2^62; never reintroduce it.
- The last ASAN probe of `pfor`/`each_index` did not run: the probe used `zs.each_index(...)`, which
  lowers to an undefined `@nova_rt_each_index` on master too (a pre-existing naming bug; use
  `list_each_index(zs, f)`).

## 6. The deep study (other thread), for context

Report: https://claude.ai/artifact/5QGHPb6Cb7RS2Ee7F9o8pF ("NOVA vs other languages: where we stand
and the standards to meet").

Two root causes:
1. **When the compiler is unsure of a type it falls back to an untyped word and guesses at run time.**
   HM types are flattened to strings for the IR and re-derived flow-insensitively; no
   monomorphization (C-23), so a param becomes `any` when two call sites disagree; C-01 tags are off,
   so the runtime guesses a value's type from its address.
2. **Errors and memory fail open instead of failing closed.** Out-of-bounds, unmatched match, divide
   by zero become 0 or ""; ownership is partial (RC counts container membership only, no cycle
   collector); thread-starting builtins do not set the multithreaded flag.

Seven standards, each a CI gate: (1) no silent `any`; (2) fail closed by default; (3) correct and
lean memory (zero LSan/ASan reports, peak within 1.5x of Rust); (4) race-free concurrency at Go's
level (zero TSan reports); (5) fast compiles (self-compile under 10 s and 1 GB); (6) works the same
on Linux, macOS and Windows; (7) honest benchmarks.

**Open decision for the owner:** what "fail closed" means for runtime errors such as out-of-bounds or
divide by zero: a Go-style runtime stop (panic) or a Rust-style compile error where it can be proven.
Not decided; do not pick one without asking.
