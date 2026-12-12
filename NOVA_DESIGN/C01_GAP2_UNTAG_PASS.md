# C-01 Gap 2 — the consumer / untag pass (milestone 1)

Status: **milestone 1 landed, gate still OFF** (`NOVA_EMIT_TAGS` unset, `NOVA_TAGS_ACTIVE 0`).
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

## 5. Results (gate ON, emit=1 + runtime tags=1, vs the gate-off reference)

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

## 6. Milestone 2 — what still blocks flipping the gate

1. **Container egress contract (R4).** Homogeneous int lists, struct `Int` fields and dict values
   store ints raw, but their reads (`list_get`, `index_get`, `field_get`, ...) are typed `any`. Until
   the store tags or the read is typed raw, "explicit any/val = uniform" (§2) does not hold for those
   registers, and E1/E2 can decode a raw value. This is the cause of 9 of the 10 remaining core-test
   mismatches and the 3 newly-wrong programs above.
2. **Runtime HOF egress.** `map`/`filter`/`reduce` hand raw elements to trampolines (§4).
3. **Booleans into `any`.** A raw `bool` 0/1 crossing a user-fn edge is not tagged
   (`identity(true)` prints 0). Needs the same edges to treat `"bool"` as a raw scalar.
4. **Gap 3.** `ir_tag_int_reg` overflow at |n| >= 2^62.
5. `nova_runtime_wasm.c` lacks `nova_rt_untag_int`/`div_i64`/`mod_i64` (as it already lacks the
   `itag` helpers); needed before a gate-on wasm build.

The flag-day rule from the migration plan stands: the compiler and runtime gates flip together, and
only after every item above closes.
