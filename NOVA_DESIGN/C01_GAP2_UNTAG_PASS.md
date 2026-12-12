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

## 7. Milestone 2 item 1 — the container storage invariant (design, Account B, 2026-12-12)

### 7.1 What is actually wrong (measured, not inferred)

`list_test` gate-on prints `6` for `print(primes[5])` (expected 13). The gate-on and gate-off IR for
that line are **byte-identical** apart from `declare`s:
`%r42 = call @nova_rt_list_get(...)` then `call @nova_rt_print_any(%r42)`. The difference is purely
the runtime gate: `primes = [2,3,5,7,11,13]` is an all-int literal, so its elements are stored **raw**
(row 15 deliberately never tags a proven all-int literal), the read is typed `"val"` (uniform), and
`print_any` under `NOVA_TAGS_ACTIVE` decodes the raw odd 13 as a tagged int -> 6.

So the defect is not in any one edge. **A kind-0 list can hold raw ints or tagged ints, and nothing
at runtime can tell which** (a raw odd int is bit-identical to a tagged one, §2). The generic read
therefore has no correct answer. Every fix must make the representation of list storage *knowable*.

### 7.2 Two candidate invariants

| | **U — store uniform** | **K — kind-marked raw (chosen)** |
|---|---|---|
| Rule | every generic list element is a uniform value; ints are always tagged in storage | `elem_kind` says what storage holds: 0 = uniform values only, 1 = raw int64 only, 2 = raw doubles only |
| Proven-int fast paths (`sum`, sort, C-array kernels, typed reads) | every one must untag per element, and gate-on/gate-off diverge in each | unchanged: they keep reading raw ints from kind 1 |
| Generic egress (`list_get`, `index_get`, HOF element hand-off) | nothing to do | tag on egress from kind 1 |
| A conflicting write into a kind-1 list | n/a | deopt 1 -> 0: tag every element in place, then store |
| Precedent | none | **S4.2 floats do exactly this** (kind 2 raw doubles, box-on-egress in `nova_rt_list_get`, kind-aware typed read `nova_rt_list_get_f`, `nova_list_deopt` before the long tail). `NovaList.elem_kind` already reserves 1 = int64-raw (S4 design §109); nothing sets it today |

K is chosen because it keeps the intlist fast path's raw-int performance (the reason intlists exist),
it reuses a representation scheme already proven sound for floats, and it confines tagging cost to the
generic egress, which is already the slow path. U would touch every proven-int kernel and put a shift
in each hot loop.

**What would prove K wrong:** any place that reads `data[i]` of a kind-1 list and hands it to a
uniform consumer without going through a kind-aware egress. The gate-on differential (§5's 401
programs) is the detector: a tag/untag mismatch shows up as a halved or doubled odd int.

### 7.3 The K contract, edge by edge (everything gated; gate-off is unchanged by construction)

Runtime (`NOVA_TAGS_ACTIVE`), compiler (`nova_emit_tags_active()`):

1. **Marking.** Kind 1 is set only where every element is provably a raw int: the compiler marks an
   all-int literal (`nova_rt_list_mark_int`, emitted after the literal's appends, gated). Runtime
   builders of raw-int lists (`range`, and others the audit in 7.4 finds) mark at creation.
2. **Generic egress tags.** `nova_rt_list_get` (and every other generic element read) returns
   `nova_rt_tag_int(data[i])` for kind 1, mirroring the kind-2 box-on-egress already there.
3. **Typed int read is kind-aware.** The compiler's typed int read (an `index_get` whose IR type is
   `int`) calls a new `nova_rt_list_get_i`: kind 1 -> `data[i]` raw; kind 0 -> `nova_rt_untag_int` of
   the uniform element. Sound only because of the invariant: kind 0 never holds a raw int.
4. **Writes.** `nova_rt_list_append_itag` on kind 1 stores the raw int (stays kind 1). Any other write
   into a kind-1 list (generic `append`, `list_set`, insert, extend) deopts 1 -> 0 first.
5. **Long tail.** `nova_list_deopt` (already called at the entry of sort/json/contains/concat/slice/
   map/filter/insert/pop/remove/set_*) also deopts kind 1 under the gate, so the long tail only ever
   sees kind-0 uniform storage. Typed reads stay correct after a deopt because of point 3.
6. **Aliasing.** Deopt mutates the shared buffer in place, so every alias observes it, the same
   argument S4.2 relies on (`NovaList` comment).

### 7.4 What is still to enumerate (the mechanical part)

The runtime has 519 `nova_rt_list_append(` call sites. Under K, each runtime builder that appends a
raw int into a fresh list must mark it kind 1 (or tag). Each runtime function that reads `data[i]` and
returns it as a uniform value must go through the kind-aware egress. That audit is the next step after
the core primitives land; results go in a table here.

### 7.5 First slice landed (Account B, 2026-12-12, WIP)

What is in the code now, all behind the gate:

| Piece | Where | What it does |
|---|---|---|
| Marking (compiler) | make_list inference + emitter | an all-int literal gets kind tag `I`; after its appends the emitter calls `nova_rt_list_mark_int` |
| Marking (runtime) | `nova_rt_range`, `nova_rt_range_from_to`, `nova_rt_range_step` | built lists hold raw ints, so they are set to kind 1 |
| `nova_rt_list_mark_int` | runtime | kind 0 -> kind 1 on a list handle |
| Generic egress | `nova_rt_list_get`, `nova_rt_list_iter_get` | kind 1 -> `nova_rt_tag_int(data[i])` |
| Typed read | emitter `index_get` with IR type `int` -> `nova_rt_list_get_i` | kind 1 -> raw `data[i]`; else `untag_int(list_get)`. Declared without `readonly` (it can set the error flag) |
| Writes | `nova_rt_list_append` deopts kind 1 first; `nova_rt_list_append_itag` keeps kind 1 and stores raw | contract point 4 |
| Deopt | `nova_list_deopt` kind 1 -> tag every element in place, kind 0 | contract point 5 |
| `contains` | `nova_rt_contains` on kind 1 compares the raw needle without deopting | the needle of an int list is raw (`contains` is not an any-param builtin) |

Measured (Linux, clang 18, seed built from `nova_compiler_linux.ll`):

- Gate off: the 66-program set (62 CI core tests + 4 list/value-model tests) gives byte-identical
  output to the milestone 1 baseline. Gate-off is unchanged by construction; this checks it.
- Gate on vs gate off: **57 of 66 match** (milestone 1 baseline on the same set: 52). Newly matching:
  `list_test`, `tuple_test`, `float_list_ops_test`, `nested_generics_test`, `_hexdump_test`.
  No program that matched before now differs.
- Still differing: `_logic_truthtable_test`, `generics_test`, `list_methods_test`, `map_filter_test`,
  `match_advanced_test`, `stdlib_test`, `struct_advanced_test`, `struct_methods_test`,
  `value_model_ptr_golden`. Not yet diagnosed one by one; HOF egress (§6 item 2) and gap 3 are the
  likely owners of most of them.
- Self-compile fixpoint with these edits: **gen5.ll == gen6.ll** (`2a1a1ff2d05528e5`).
- ASan + UBSan (gcc 13 runtime build, gate on): 9 programs touching the new paths, 0 reports,
  output identical. Negative control: a planted heap overflow is reported.
- Not run: `nova_ci.ps1` (no PowerShell on this host), the full 4,453-program gate-off IR diff.

Known holes found while doing this (to fix in the 7.4 audit, not yet fixed):

- `nova_rt_list_insert_at` calls `nova_rt_list_append` (which now deopts kind 1 to tagged kind 0) and
  then stores `val` raw; on a kind-1 list that writes a raw int into kind 0.
- `contains` with a kind-1 list and a **tagged** needle (an int that went through `any`) compares raw
  vs tagged and misses. Needs the needle's static type at the call site, or the gap 3 decision.
- Every other runtime builder in the 519 `nova_rt_list_append(` sites is still unaudited.

### 7.6 Design K's invariant is false in the current compiler (found after 4dc140b3; gate-on only)

Probe (gate on, compiler + runtime from `4dc140b3`):

```
let b = [1, 2, 3]      // kind 1 (marked)
b.push(4)              // compiler: plain nova_rt_list_append with RAW 4 (b is an intlist)
print(b)               // gate off [1, 2, 3, 4]   gate on [3, 5, 7, 4]
let xs = [1, 2, 3]
xs[0] = 7              // index_set RAW 7 (producer row 13: intlist store is untagged by design)
print(xs)              // gate off [7, 2, 3]      gate on [7, 5, 7]
let zs = range(4)
zs[2] = 11             // gate off [0, 1, 11, 3]  gate on [1, 3, 11, 7]
```

Cause: §7.3 assumed "kind 0 never holds a raw int". The compiler already relies on the opposite.
An `intlist` slot (Stage 2 producer row 13, `C01_COMPILER_PRODUCER_AUDIT.md` §2) is RAW storage
by design, and its appends and stores pass raw ints through the plain `nova_rt_list_append` /
`nova_rt_index_set`. The runtime cannot tell those raw writes from uniform ones. So when a write
deopts a kind-1 list and tags its elements in place, the old elements become tagged and the new one
stays raw, inside the same list. Printing a kind-0 list does not decode tags either (it prints the
encoded value), which is why `[3, 5, 7, 4]` shows the encodings.

None of the 66 set programs push onto or index-set an int literal, which is why 57/66 did not show it.

What this means for the design (to settle before more code):

1. The "raw vs uniform" fact lives in the compiler's slot type (`intlist`), not in the runtime
   list. K only works if that fact reaches the runtime: every list the compiler treats as an
   `intlist` must be kind 1 at runtime, including lists that start empty (`let a = []`) and become
   intlists later, and any list returned from or passed into a function that treats it as one.
   That needs the producer audit's intlist set and a mark at every point a slot becomes `intlist`.
2. The alternative is design U (§7.2): uniform storage everywhere, ints tagged on every write into
   a list, typed reads untag. It drops the intlist raw fast path (and the producer row 13
   exemption), at a measurable cost on int-list loops.
3. Either way, `print`/`to_string` of a kind-0 list must decode tags under the gate.

Until this is settled, **the `4dc140b3` changes must not be built on**, and the gate stays off.
Gate-off behaviour is unchanged (checked), so master and gate-off users are unaffected.
