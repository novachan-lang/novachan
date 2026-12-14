# C-01 gap 2 milestone 2, design U (uniform list storage): parked, not applied

Pushed by Account A on 2026-12-12 at the owner's request, so the work is visible on this branch.
**Nothing here is applied to the compiler or runtime on this branch.** This branch follows
Account B's decision T (`C01_GAP2_UNTAG_PASS.md` §8). Design U is §7.6 point 2: every list element
is tagged under the gate and typed int reads decode. Account B measured that design at 1.5x-10x
slower on int-list loops, and that is why it picked T. The choice is still with the owner.

| File | What it is |
|---|---|
| `m2a_uniform.patch` | `git format-patch` of commit `54a66141`. It applies on `9b94052c` (milestone 1), not on this branch's head: it conflicts with T in `nova_rt_range`/`nova_rt_range_from_to` and in `C01_GAP2_UNTAG_PASS.md` §6-7. |
| `HANDOFF_m2a_uniform.md` | The full handoff for the U work: every change by file and function, test results, build recipe, dead ends, and the deep-study summary. |

The same code is on branch `claude/c01-gap2-m2a-uniform`, ready to build.

## Parts that are useful under T too (each can be ported on its own, gated)

1. **Gap 3, overflow-safe tagging.** This branch still tags with inline `shl`/`or`
   (`ire_emit_tag_int`), which drops the top bit for |n| >= 2^62. The patch routes `ire_emit_tag_int`,
   `ir_tag_int_reg` and the closure-capture and lambda-return tags through `nova_rt_tag_int`,
   which boxes. With it, `value_model_ptr_golden` went to 145/145 with the gate on.
2. **`ir_builtin_ret_raw(name)`**, a table of 457 runtime functions whose registered result is a
   raw Int or Bool, generated from `ti_build_stdlib` through `resolve_runtime_fn`. Element-returning
   ones are left out (`sum_any`, `list_avg`, `max_val`, `median`, ...). `ir_infer_one` uses it to type
   an otherwise-`any` builtin result as `int`. This is close to §8.7 open item 1 ("326 int-returning
   builtins typed any"); compare the two lists before reusing it.
3. **Indexes handed to callbacks.** `nova_pfor_worker`, the single-thread path of `nova_rt_pfor`
   and `nova_rt_list_each_index` pass `NOVA_TAGS_ACTIVE ? nova_tag_or_box(i) : i`, so a lambda that
   decodes its int param gets the right index.
4. **Comparisons.** In `ir_infer_block`, a proven raw int compared (eq/neq/lt/le/gt/ge) with an
   explicit any/val operand is tagged first.
5. `_is_mut` in the call emitter counts `nova_rt_list_append_itag` as a mutator (without it,
   scope-exit RC freed a list still in use).

`ire_const_int`'s per-function reset is in both designs already (§8.7).
