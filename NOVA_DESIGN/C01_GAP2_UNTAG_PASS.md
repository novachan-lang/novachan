# C-01 Gap 2 — the consumer / untag pass (milestones 1 and 2a)

Status: **milestones 1 and 2a landed, gate still OFF** (`NOVA_EMIT_TAGS` unset, `NOVA_TAGS_ACTIVE 0`).
Branch `claude/c01-gap2-untag-pass`, 2026-12-12. Parent plan: `C01_TAGGED_VALUES_MIGRATION_PLAN.md`
(gap 2 of the three structural gaps found by the 2026-09-18 tagged-gate trial). Producer catalogue:
`C01_COMPILER_PRODUCER_AUDIT.md`.

## 1. Problem

Stage 2 built only the producer half of C-01: a raw `int` is tagged (`(n<<1)|1`) where it widens into
`any`. Nothing ever decoded a uniform value back to a raw int where a consumer reads it raw, so
`fn show(got: int) print(str(got)); show(5)` printed 23 with the gate on. Gap 2 is that missing half.

## 2. The rule that shapes everything: int decode is NOT idempotent

The float twin (`nova_rt_unbox`) is safe to apply to anything: a raw double is never mistaken for a
box. An int decode is not. A raw odd int is **bit-identical** to a tagged int, so decoding a value
that is already raw silently halves it (`7 -> 3`). Therefore:

* An untag may be placed **only** where the source register is *proven* uniform: its `rt` entry is
  explicitly `"any"` or `"val"`. `ir_reg_type`'s default of `"any"` for an unknown register is **not**
  proof, so every untag edge tests `contains(rt, a)` first.
* The design is not "decode wherever an int is needed". It is: **every function parameter and every
  return has exactly one ABI, taken from the callee's own view, and every edge coerces to it.**

The callee's view of a parameter is `ir_infer_types`' `ek` rule: a declared concrete kind
(int/str/list/dict) wins; otherwise the call-site union in `fpt`; otherwise `"any"`. A call result's
kind comes from `frt[fn]` (`"int"` = raw, `"any"`/`"val"` = uniform).

## 3. Edge catalogue (all gated on `nova_emit_tags_active()`)

| # | Edge | Where (`nova_compiler.nova`) | Rule |
|---|---|---|---|
| E1 | user-fn call argument | `ir_infer_block`, user-call branch (~23800-23835) | Declared kind (`@pdecl@fn#i`) beats the fpt union: a declared-`int` param is never tagged (fixes `eqi(label, got:int, ...)`), and a proven-uniform arg reaching a declared-`int` param is untagged. |
| E2 | function return | `ir_infer_block`, terminator (~24283) | `frt[fn]=="int"` and the returned register is any/val -> untag. `frt` any/val and the register is int -> tag (`nova_rt_tag_int`). Skipped for `__lambda_` (row 18 tags its int returns) and `@export`/`@cdecl` (a C host reads raw). |
| E3 | trampoline return | trampoline emitter (~30855) | A `__fnref_`/`__ntramp_` target whose `frt` is `"int"` returns raw (E2 narrows it), so the trampoline tags the result. This is what lets E2 cover address-taken functions too. Lambdas excluded (already tagged). |
| E4 | dyn_call result | `ir_infer_block`, dyn_call branch (~24032) | Recorded as `rt[dest]="any"`: with E3 + row 18 every trampoline result is uniform. Before this the result had no `rt` entry, so E1/E2 skipped it (`outer` returned `add_ten(double(x))` tagged: printed 41 for 20). |
| E5 | closure capture | `ir_infer_block`, make_closure branch (~23968) | Audit row 19. Captures are forwarded verbatim by the trampoline as the lifted fn's leading params (`@tramptgt@` map). A proven-int capture is tagged when the lifted fn's view of that param is not `"int"` (`makeAdder(n)` gave `add5(3)==5`). |
| E6 | f-string / str coercion | `ir_infer_one` (~22896) | `nova_rt_any_to_str` of a proven-int register is rewritten to raw-ABI `nova_rt_int_to_str`, mirroring the existing `print_any -> print_int` dispatch (`f"{a / b}"` printed 2 for 5). |
| E7 | typed-int `/` and `%` | emitter `div`/`mod` (~25830, ~25860) | With both operands typed int they are raw; the any-ABI `nova_rt_div`/`nova_rt_mod` decoded raw odd operands (`17 % 5 -> 1`). They now call raw `nova_rt_div_i64`/`nova_rt_mod_i64`. |
| E8 | channel send payload | `ir_builtin_any_param` p1 (~23610) | Producer, not consumer: row 2's int branch was unreachable because the generic fpt branch catches `nova_rt_channel_send` first. Listing arg 1 as a genuine `any` param tags it there, so `recv` (a uniform result) can be untagged by E1/E2 correctly. |

Driver seeding (`compile_ir_core_named`, ~30405, gated): `@pdecl@fn#i` for declared concrete params,
`@cabi@fn` for `@export`/`@cdecl`, `@tramptgt@tramp -> lifted fn` for capture trampolines.
`rt["@cur_fn@"]` is set only in `ir_infer_types` (never in `ir_analyze_return_type`, which also
drives `ir_infer_block`, so the coercion can never feed back into the return-type solve).

Runtime (`nova_runtime.c`, ~2336-2370): `nova_rt_untag_int` (tagged -> `ashr 1`, `NOVA_BOX_INT` ->
payload, anything else unchanged), `nova_rt_div_i64`, `nova_rt_mod_i64` (`x/0 = 0` like the existing
div, `INT64_MIN / -1` wraps through unsigned, `x % -1 = 0`). Deliberately ungated, like
`nova_rt_tag_int`: they are only ever called from gated compiler output.

## 4. Tried and rejected: untag at the trampoline argument

Symmetric to E3, the trampoline could decode an argument whose target view is `"int"`
(`apply(twice, 5)` still gives 44 for 20 with the gate on). Built and measured: it breaks every
built-in HOF over an int list (`[1,2,3].map(dbl)` -> `[0, 4, 2]`), because the runtime HOFs pass
**raw** list elements to the trampoline. Untagging there violates §2. Reverted. It becomes correct
only once the runtime container/HOF egress contract (milestone 2 below) hands elements over uniform.
**Landed in milestone 2a (section 6)**, once list elements became uniform.

## 5. Milestone 1 results (gate ON, emit=1 + runtime tags=1, vs the gate-off reference)

* `show(5)` repro: prints 5 in all four emit/runtime combinations.
* 64 core CI tests: **54 match** (was 46 on master with the gate on).
* `value_model_ptr_golden`: **127 / 145** (attempted=145 expected=145). Master with the gate on
  passes 46 / 145. All 18 remaining failures are |n| >= 2^62
  (gap 3: `ir_tag_int_reg` has no overflow boxing).
* 401-program differential, master gate-on vs this branch gate-on, each against the gate-off
  reference: 17 fixed, 3 newly wrong, 201 wrong in both, 106 right in both, 74 skipped (do not build
  standalone). The 3 newly wrong (`nested_generics_test`, `_logic_truthtable_test`,
  `_hexdump_test`) are all the milestone-2 container contract: a correctly-tagged value now meets a
  list that stores ints raw (or a raw list element is typed `any` and decoded). On master these were
  right by accident (raw in, raw out).

Gate OFF (the shipped mode):
* Self-compile fixpoint: three successive builds byte-identical.
* Master logic and new logic produce byte-identical IR for `nova_compiler.nova` itself and for every
  one of the 4,453 test programs that compiles (the rest fail identically, same exit and same error
  text, under both). That run is the default RC mode, which is FULLRC now (`NOVA_T8_FULLRC` no longer
  changes codegen; the opt-out is `NOVA_NO_FULLRC`). The `NOVA_NO_FULLRC=1` mode was checked on the
  64 core CI tests: 64/64 identical, and a control confirmed the flag changes codegen on 37 of them.
* Not run: `nova_ci.ps1` itself (the Linux host used has no PowerShell).
* New runtime functions: 19/19 known-answer round trips and division edges under gcc ASAN+UBSAN.

## 6. Milestone 2a — uniform list storage (2026-12-12)

### 6.1 The container rule (decided)

With the gate on, **every list element is uniform** (a tagged int, a box, or a pointer), including
the elements of a homogeneous `intlist`. The old exception (a proven all-int list stored raw) is gone.
Why this and not an element-kind marker on the list ("option K"): a marker has to survive aliasing
(`let b = a`, a list passed to a fn that pushes a string) and every deopt path, and each runtime
function would branch on it. Uniform storage needs no marker: the compiler decodes where it reads a
proven-int element and tags where it writes one; the runtime decodes where it does int arithmetic on
elements and tags where it appends an int it computed.

### 6.2 Compiler edits (`nova_compiler.nova`, all gated)

| Edit | Where | Rule |
|---|---|---|
| make_list | `ir_infer_one`, make_list | `ml_tag_ints` no longer excludes all-int literals: each int element is tagged (`"i"` kind). |
| append | `ir_infer_one`, `nova_rt_list_append` intlist fast path | Under the gate the call goes to `nova_rt_list_append_itag` (tags in the runtime); the list keeps its `intlist` typing. |
| index_set | `ir_infer_one`, index_set | The `is_int_safe_intlist` raw-store exception is removed; an int value stored into any list is tagged (itag marker). |
| fill | `ir_infer_one`, `nova_rt_list_create_filled` | An int fill value calls new `nova_rt_list_create_filled_itag`. |
| typed read | `ir_infer_block`, first handled branch | An `index_get` whose result is proven `int` becomes a uniform read (`rt` = `"val"`) plus `nova_rt_untag_int`. |
| contains | `ir_infer_block` | `nova_rt_contains` with a proven-int item calls new `nova_rt_contains_ik` (tags the needle only when the container really is a list, so dict/str `in` are unchanged). |
| builtin element params | new `ir_builtin_elem_param`, used by E1 | 25 (builtin, arg) pairs whose argument is compared with, or stored as, a list/set/dict element (`index_of`, `list_remove`, `set_add`, `dict_get_or` default, ...) tag an int argument. |
| trampoline args | trampoline emitter | The section 4 edit, now valid: a target param whose view is `int` gets `nova_rt_untag_int` on the uniform argument the runtime HOF hands over. |
| HOF lambda mono | `__lambda_` param narrowing | Under the gate a lambda over an `intlist` keeps an `any` param (its argument is a uniform element). |
| dynamic comparison | `ir_infer_block`, new eq/neq/lt/le/gt/ge branch | Operand type `any` with one side a proven raw int and the other EXPLICITLY any/val: the int side is tagged (`binary_search`: `xs[mid] == key` never matched). |
| emitter literal state | `ire_emit_function` | `ire_const_int` is reset per function. It leaked across functions, so a register named like an int literal in another function was tagged twice (the `filter` lambda returned wrong results). `ire_const_float` has the same leak but is also read with the gate off, so changing it would change gate-off IR; left as is and tracked here. |
| overflow-safe tag (closes gap 3) | `ir_tag_int_reg`, `ire_emit_tag_int`, closure-capture and lambda-return tags | Every compiler tag site now calls `nova_rt_tag_int` (boxes \|n\| >= 2^62 as `NOVA_BOX_INT`). The inline `shl`/`or` dropped the top bit, which uniform list literals made reachable: `[1, 2^62, -3]` stored -2^62 and `sum`/`min`/`max`/`in` were wrong. Cost: one runtime call per tag, gate-on only; an inline fast path with an out-of-line slow call needs CFG splitting in the emitter and is left for the perf pass before the flip. |

### 6.2b Fixes from the adversarial review (REJECT, 6 findings)

| Finding | Fix |
|---|---|
| 1. Trampoline arg decode assumed every runtime caller passes uniform args; `pfor` and `list_each_index` passed a raw index | Runtime: both pass `nova_tag_or_box(i)` under `NOVA_TAGS_ACTIVE`. `reduce` init is fixed by finding 4. Other callers that pass raw dict keys are part of the dict-key item (section 7). |
| 2. `"val"` was taken as proof of uniform, but `ir_infer_one` types EVERY unknown runtime result `"val"`, including builtins that return a raw count/index/flag | New `ir_builtin_ret_raw` (457 runtime functions, derived mechanically from `ti_build_stdlib` Int/Bool returns via `resolve_runtime_fn`, minus those whose result is a stored element): under the gate their result is typed `"int"`. |
| 3. `nova_rt_list_append_itag` was not counted as a mutator in the emitter's RC/escape pass, so push-built local int lists were never freed (1.47 GB vs 660 MB) | Added to `_is_mut` in the call emitter. |
| 4. Element params incomplete (`list_replace_at`, `list_insert_at`, `list_nth_or`, `list_intersperse`, `list_replace_all`, `reduce` init, ...) | `ir_builtin_elem_param` extended with every T/U param that is also a list element, dict value or callback param in the same `ti_build_stdlib` signature. |
| 5. Runtime functions comparing elements with raw `==` fail for \|n\| >= 2^62 (a fresh box never equals the stored box) | Open, milestone 2b (runtime consumer sweep). |
| 6. E1 untag of a raw runtime result | Fixed by finding 2's typing. |

The reviewer's repro programs now match the gate-off reference except finding 5 and `abs(0 - 3) == three`
(also wrong in milestone 1; not investigated).

### 6.3 Runtime edits (`nova_runtime.c`)

Ungated new functions (called only from gated compiler output): `nova_rt_list_create_filled_itag`,
`nova_rt_contains_ik`. Gated by `NOVA_TAGS_ACTIVE` (identical code when 0): `nova_rt_range` and
`nova_rt_range_from_to` produce tagged elements; `nova_rt_intlist_to_str`, `nova_rt_sum`, the int path
of `nova_rt_sum_any` (result re-tagged: it is typed `any`), `nova_rt_list_min` and `nova_rt_list_max`
decode elements. Unchanged on purpose: `min_any`/`max_any` return an element (already uniform), and
the int sort comparator is monotone on tagged ints.

### 6.4 Results

Gate ON (emit=1 + runtime tags=1, against the gate-off reference):
* 64 core CI tests: **58 match** (milestone 1: 54). Same after the review fixes.
* `value_model_ptr_golden`: **145 / 145** (attempted=145 expected=145; milestone 1: 127). The 18
  |n| >= 2^62 failures were gap 3.
* 401-program differential, milestone 1 vs 2a, both gate-on (after the review fixes): 87 fixed,
  2 newly wrong, 138 wrong in both, 99 right in both, 74 skipped. `_hof_bench` is not a correctness
  change: it times out at 15 s in every mode (it runs about 45 s gate-off too). The newly wrong one, `normx_xcheck`, is the runtime producer
  sweep (6.5): `code_points` appends raw ints that a typed read now decodes.
* Probe of range/sum/min/max/fill/contains/append with an element of 2^62, built against a runtime
  compiled with gcc ASAN+UBSAN: clean, and gate-on output identical to gate-off.

Gate OFF (the shipped mode):
* Self-compile fixpoint: three successive builds byte-identical.
* Master and new compiler produce byte-identical IR for every one of the 4,453 test programs that
  compiles (the rest fail identically under both), measured before the review fixes. After them the
  run was cut short by a session restart at 1,587 programs: 1,044 identical, 543 fail identically,
  0 differ. Every review fix is behind `nova_emit_tags_active()` or `NOVA_TAGS_ACTIVE`.
  `NOVA_NO_FULLRC=1` on the 64 core tests: 64/64 identical (after the fixes).
* Not run: `nova_ci.ps1` itself (no PowerShell on the Linux host used).

### 6.5 Known limitation: `@opaque` addresses in containers

An FFI address stored in a list is now tagged. A typed-int read decodes it losslessly, but a generic
read handed straight to a `ptr_*` builtin would see the tagged word. Keep `@opaque` handles out of
generic containers until the FFI audit (`C01_FFI_NO_TAG_LIST.md` §5.3) closes this.

## 7. What still blocks flipping the gate

1. **Runtime producer and consumer sweep (milestone 2b).** About 50 runtime sites append an int they
   computed into a list (`enumerate`, `code_points`, `range_step`, `cumsum`, `semver_parse`,
   `tensor_shape`, `find_all_indices`, `zip_index`, ...), and about 120 functions do arithmetic or
   comparisons on raw `l->data[i]`. Each must tag on append and decode on read under
   `NOVA_TAGS_ACTIVE`. This is the cause of `stdlib_test` and `normx_xcheck`.
2. **Booleans into `any`.** A raw `bool` 0/1 crossing a user-fn or lambda edge is not made uniform
   (`identity(true)` prints 0; a `filter` predicate returning raw 1 is read as tag 0). Causes
   `map_filter_test` and `generics_test`.
3. **Struct fields.** Typed `Int` fields stay raw; `nova_rt_field_get` must tag an int field on egress
   under the gate, and typed field reads need their typing fixed (`struct_methods_test`,
   `struct_advanced_test`, `match_advanced_test`).
4. **Dict keys.** Int keys are passed raw everywhere and compared by representation; making them
   uniform touches hashing and every key-producing runtime function (`keys`, `items`).
5. `nova_runtime_wasm.c` lacks `nova_rt_untag_int`/`div_i64`/`mod_i64`, the `itag` helpers and the
   two new functions; needed before a gate-on wasm build.
6. Perf of the overflow-safe tag call (6.2), before GATE 4/5 can be re-measured with the gate on.

The flag-day rule from the migration plan stands: the compiler and runtime gates flip together, and
only after every item above closes.
