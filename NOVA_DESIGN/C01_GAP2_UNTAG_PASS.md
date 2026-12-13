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

## 8. Int list storage: typed int writes vs tag everything (decision, Account B, 2026-12-12)

The owner asked for this to be thought through against the competition before more code. This
section is written and pushed **before** the code that implements it.

### 8.1 The three options

- **T — typed int writes (chosen).** Keep the raw-int storage mode (kind 1), but make the runtime,
  not the compiler's slot type, own it, exactly as S4.2 does for floats (kind 2): an int written
  through a typed entry point (`nova_rt_list_append_itag`, new `nova_rt_list_set_i`) lands raw in a
  kind-1 list and tagged in a uniform (kind 0) list; an empty kind-0 list is promoted to kind 1 by
  its first typed int write. Typed reads (`nova_rt_list_get_i`) and generic reads (tag on egress)
  are kind-aware. Any other write deopts kind 1 -> 0 (tag in place).
- **U — tag everything.** Lists hold only uniform values; every int in a list is tagged; typed reads
  untag (`>> 1`), typed writes tag (`<< 1 | 1`, with an overflow check because tagged ints are 63-bit).
- **S — static representation (later, needs C-23).** The compiler decides storage statically from
  monomorphized types plus escape analysis: a `list<int>` that never escapes to `any` is plain raw
  storage with no runtime kind at all; anything else is uniform. Best possible, but it needs
  monomorphization and escape analysis, neither of which exists yet.

### 8.2 Measured cost of each representation (C, clang 18, this host; best of runs, noisy)

Sum and fill loops over an int64 array, the shapes T and U would compile to once the read is inlined
(`/tmp`-style microbench, source in the commit message of the code commit):

| Loop | 1M elements (memory-bound) | 4K elements (in L1, compute-bound) |
|---|---|---|
| raw read (T, kind known or hoisted check) | 1.0x | 1.0x |
| tagged read `>> 1` (U, no boxed ints possible) | 1.0-1.2x | 1.5x (AVX-512), 3.1x (baseline x86-64: no 64-bit vector shift) |
| tagged read with box check (U while gap 3 boxes ints past 2^62) | 1.4-1.6x | 10x (check stops vectorization) |
| hoisted kind check + raw read (T, loop versioned like the float view) | 1.0x | 1.2x |
| raw write | 1.0x | 1.0x |
| tagged write with overflow check (U) | 0.9-1.1x | 2.7-8x |

Standard 1 asks for int-list loops within **1.2x of C**. U cannot meet that on compute-bound loops
unless ints are capped at 63 bits with no boxing (then reads are 1.5-3x and writes still need an
overflow check). T meets it once the read is inlined, by the same loop-versioning the float path
already uses (`nova_rt_list_is_kind2` + view).

Today's NOVA numbers (1M-element list, summed 300 times; C = 0.09 s): typed `list<int>` parameter
7.5 s gate off, 2.9 s gate on (with T); untyped parameter the same; `for x in xs` 1.57 s both.
**All are 17x to 83x off C before and after this change**, because the loop body calls the runtime
(`nova_rt_add`, `nova_rt_list_get`) even when the parameter says `list<int>`. That gap is the
existing C-23 / typed-code-speed work, not this decision. What this decision fixes is which
representation the fast path can use once that work lands: T keeps a raw path; U removes it forever.

### 8.3 Correctness: where T can go silently wrong, and how it is closed

T's real risk is Standard 2: two representations, so any runtime reader or writer that ignores kind
1 can produce wrong output silently. Today's `[3, 5, 7, 4]` was exactly that. Closing it:

1. **One choke point for reads.** Generic reads (`list_get`, `list_iter_get`) tag kind-1 elements;
   the long tail calls `nova_list_deopt` first (S4.2 already put it at the entry of sort, json,
   contains, concat, slice, map, filter, insert, pop, remove, set_*). Writes go through typed entry
   points or deopt.
2. **Every place that copies or frees a list must know kind 1.** Found while checking this design:
   - `nova_deep_copy_rec` (used by channel send and `deep_copy`) copies elements one by one into a
     new kind-0 list, so a kind-1 list sent over a channel would arrive as raw ints in uniform
     storage: silent wrong output on the receiving side. Fix: copy kind 1 raw and mark the copy kind 1.
   - The free path rc-decrements every element of a non-kind-2 list. On a kind-1 list those are raw
     ints, and a raw even int that happens to equal a live heap address would decrement someone
     else's refcount. Fix: skip the decrement loop for kind 1, as it does for kind 2.
3. **The remaining audit (§7.4)** is the 587 `->data[` sites in the runtime. Each must either be
   behind a deopt, check the kind, or be proven unreachable for lists. This is the bulk of the
   remaining milestone 2 item 1 work, and it is mechanical.
4. **A fail-loud check for tests.** A test-only runtime check can verify the invariant "a uniform
   list holds no raw int" for the even half of raw ints (an even value that is not a live heap
   object is a raw int). This turns the class of bug found today into a crash in CI instead of
   wrong output. Proposed for the gate, not yet built.

### 8.4 The other cases the owner's standards ask about

- **Mixed or unknown lists:** stay uniform (kind 0, tagged). An int pushed onto an empty list
  promotes it to kind 1; a later string push deopts once (O(n), tags in place), same as floats.
- **Lists passed through `any` or generic functions:** the callee's generic reads tag on egress, so
  values are right. A generic append of an `any` int into a kind-1 list deopts the whole list to
  kind 0: correct, but a performance cliff for that list. Improvement for later: a generic append of
  a tagged int into kind 1 can untag and stay kind 1.
- **Channels:** correct only with the deep-copy fix in 8.3; without it, wrong. Fixed in the code commit.
- **Wasm:** the wasm runtime has no kind 1 and no tags yet (milestone 2 item 5). The PRISM session's
  bug (every bool read from a list or map under wasm comes back true) is a wasm runtime bug in the
  same area; it belongs to items 3 and 5 and is recorded there, not fixed here.
- **Monomorphization (C-23):** T fits it. A monomorphized `list<int>` function versions its loop on
  `kind == 1` once (hoisted), then runs a raw loop; the uniform fallback stays correct. Under U the
  monomorphized loop would pay the untag forever. T is also the natural step towards S: S removes
  the runtime kind only where the compiler can prove it, and T keeps working everywhere else.
- **Concurrency:** deopt mutates the buffer in place. That is safe because process isolation means
  a list is never read by two threads at once (channels copy). It would not be safe for a future
  shared-memory list; the same is already true of kind 2.

### 8.5 Decision

**T (typed int writes)**, on the evidence above: U fails the 1.2x-of-C standard on compute-bound
int loops by 1.5x to 10x and gives up the raw path permanently; T keeps it and is the stepping stone
to S. T's cost is the audit in 8.3, which is finite (587 sites) and can be enforced by a CI check.
If that audit turns out larger than it looks, S (after C-23) is the fallback, not U.

### 8.6 First T code commit: what it does, what it proved, what is still open (2026-12-12 21:00 IST)

**Code (WIP commit after `f6da85da`):**
- Compiler: under the gate, an int append to an `intlist` slot calls `nova_rt_list_append_itag`,
  and an int index-set on an int-safe list calls the new `nova_rt_list_set_i`. One helper
  (`ire_index_set_callee`) picks the callee for both list paths instead of two copies of the call.
- Runtime: `append_itag` promotes an empty kind-0 list to kind 1; `list_set_i` writes raw on kind 1
  (bounds-checked, negative index normalised, out-of-range goes to the normal error path) and tags
  otherwise. `list_to_str` and `intlist_to_str` read kind 1 raw. `nova_deep_copy_rec` (channels,
  `copy()`) copies kind 1 as kind 1. The free path skips rc-decrement on kind 1 (8.3 point 2).
- **Deopt on entry, 254 functions.** A scan found 254 runtime functions that read `->data[` of a
  list handle with neither a deopt nor a kind check. Each now starts with `nova_list_deopt(h)`, so it
  sees uniform storage. Correct for kind 1 and kind 2; the cost is a one-time O(n) conversion of a
  typed list that reaches a generic builtin, the same price S4.2 floats already pay. 11 functions
  whose list parameter has an unusual name were not changed and still need a manual look:
  `list_unique_scan_fallback`, `tensor_to_list`, `iter_array_next`, `lockfile_write`,
  `pkg_resolve`, `log_emit`, `build_toml_format`, `build_get_sources`, `doc_to_markdown`,
  `doc_to_html`, `str_reverse_words`.

**A bug on master's code path, found and fixed here (gate off).** Floats pushed onto a list make it
kind 2 (raw doubles). `list_copy`, `list_first`, `list_last`, `list_take` and `list_reverse_copy`
read `->data[]` with no deopt, so they returned the raw IEEE bits as ints:
`[1.5, 2.5, 4.0]` came back as `[4609434218613702656, ...]`. Silent wrong output (Standard 2).
The deopt-on-entry fixes it. It is fixed on this branch only; master still has it.

**New test `c01_list_kind_golden.nova`:** 24 self-checking cases (int literal push/set, set through a
`list<int>` param, mixed push, insert, pop, `in`, sum, equality, copy, first/last, range, dict value,
nested, alias, map/filter, `copy()` independence, pushed floats through the five builtins above).
`attempted == expected` guard; exits 1 on any failure.

**Verified:**
- Gate off: golden 24/24. Negative control: the same program linked with the old runtime fails the
  4 pushed-float checks, so the test can see the bug.
- Gate off, old runtime vs new runtime, same compiled program, all 4,458 test programs: 3,111 same,
  1,295 skip (do not compile or link standalone), 52 differ. All 52 were read: timings, ports,
  pointer values, uuids, backtrace addresses, thread order, binary name. The 4 that were not
  obviously noise (`_arena_green_probe`, `parallel_test`, `_iopoll_minimal`, `_iopoll_diag`) were
  rerun serially three times each with both runtimes: identical apart from timing.
- Gate off, 66-program set: identical to the baseline compiler.
- Reconverge: gen5 == gen6, `468f834e92f1a315`.
- ASan + UBSan (gcc) on the golden, both gate modes: 0 reports.
- **Not run:** `nova_ci.ps1` (no PowerShell on this host).

**Gate on, still wrong (the gate stays OFF):**
- Golden 19/24. 66-program set 57/66 (baseline 52). An adversary pass over 90 probe programs
  found 9 classes; 4 are fixed (`list_to_str` kind 1, deep copy, copy builtins, first/last), 35
  probes still differ. The open classes:
  1. Raw int arguments to list builtins (`insert`, `remove`, `index_of`, `contains` needle, `pop`
     result compared to a tagged value). The compiler must tag an int passed into an `any`
     parameter of a list builtin. Compiler work.
  2. Aggregates (`sum`, `min`, `max`, `avg`) decode elements as raw. They must untag on kind 0.
  3. Runtime builders that append raw ints into kind-0 lists: `cumsum`, `find_all_indices`, int dict
     keys, split-to-int, the index in `for i, x in`. Each should build kind 1 or tag.
  4. List equality between kind 1 and kind 0.
  5. HOF egress (map/filter return values), item 2.
  6. Wasm bool read-back (PRISM MD.4), items 3 and 5.
  Classes 1-3 are the same under tag-everything (U); they are gate-on holes, not a cost of T.

### 8.7 Second T commit: int arguments, aggregates, equality, and a literal-mark leak (2026-12-12 21:26 IST)

**E9, a new edge for §3's catalogue.** 21 list builtins take the list's element type `T` as a
parameter (an insert value, a search needle, a default): `insert`, `remove`, `index_of`,
`contains`/`in`, `list_count_val`, `list_replace_at`, and so on. Their runtime bodies deopt to uniform
storage on entry and then store or compare the argument as a uniform value, so that parameter's ABI
is uniform, the same as a literal `nt_any()` parameter. `ir_builtin_any_param` leaves `T`
positions out on purpose (most `T` builtins are specialized per call site), so a proven-int
argument reached them raw: `xs.insert(0, 5)` stored 2. New `ir_builtin_elem_param` lists them
(derived from the registrations whose params include `nt_list(T)` and a bare `T`, mapped through
`resolve_runtime_fn`), and producer row 1 tags a proven-int argument when either table says the
position is uniform. On the runtime side, `nova_rt_contains` decodes an int needle once and keeps
its kind-1 raw scan (no deopt), and its typed-array branch decodes it too.

**Aggregates.** `sum`, `min`, `max` (typed and `_any`), `list_avg` and `list_mean` now read each
element through `nova_list_int_at`: raw on kind 1, decoded on kind 0 under the gate, unchanged with
the gate off. The `_any` variants return through `nova_int_to_uniform` (their result is typed
`any`, so it must be uniform), and their "is there a float box" pre-scan no longer mistakes an
int box (an int past the tag range) for a float.

**List equality across kinds.** `nova_rt_eq` on two lists now handles kind 1: two ints compare
exactly, an int against a float box numerically, anything else unequal; kind 1 against kind 2
compares as doubles. No allocation on any path.

**A compiler bug, gate on and gate off: literal marks leaked between functions.** The emitter keys
`ire_const_float` and `ire_const_int` by register name (`%rN`), which restarts in every function,
and never reset them, the same class as the `ire_proven_float` leak fixed on 2026-07-21. With the
gate on, a list register in a later function was tagged as an int literal before `nova_rt_eq`, so
`a == b` on two equal lists was false (the golden's "equal after pop" and "map and filter"
failures were both this). With the gate off, the stale float mark boxed a non-float operand of
`==`/`!=` as a float. Both maps are now reset per function. Gate-off effect, measured: 158 of the
4,458 test programs emit different IR (only removed `nova_rt_box_float` calls on `==`/`!=`
operands); all 156 that link standalone print the same output with the same exit code as before.

**Verified:**
- Golden (`c01_list_kind_golden.nova`, now 29 checks): gate off 29/29; gate on 28/29. Negative
  control: the last pushed compiler and runtime (`b7611b84`) with the gate on fail 9 of them.
- Gate on, 66-program set: 58/66 match gate off (was 57). Gate off: identical to the baseline.
- Gate on, the adversary's 90 probes: 67 match, 11 differ (was 35), 12 do not compile.
- Reconverge: gen5 == gen6, `cbec1970e8a7fc05`.
- ASan + UBSan (gcc) on the golden, both modes: 0 reports.
- Gate-off runtime differential on all 4,458 programs: see the commit message.
- **Not run:** `nova_ci.ps1` (no PowerShell). No fresh adversary pass on this commit; the earlier
  pass's 90 probes were replayed instead.

**Still open with the gate on (gate stays OFF):**
1. **Builtin int results typed `any` (new, the largest).** The IR gives a call's result a kind from
   hand-kept `value == "nova_rt_..."` tables. 399 builtins are registered as returning `nt_int()`;
   326 of their runtime symbols appear in none of those tables, so their raw int result is typed
   `any` and a consumer decodes it (`str(list_count_val(xs, 3))` prints 0 for 1, the golden's one
   gate-on failure). The fix is structural: derive a builtin call's result kind from its
   registration instead of the tables. **Done in §8.8.**
2. Runtime builders that append raw ints into kind-0 lists (`list_cumsum`, `list_find_all_indices`,
   `list_enumerate`, int split, the index of `for i, x in`): build kind 1 or tag.
3. `list_find_all_indices` and other element-taking builtins the E9 derivation did not catch
   (registered through `nt_any()` or a non-list first parameter); extend E9 as each is found.
4. HOF egress (item 2), `bool` into `any` (item 3), wasm (items 3/5, PRISM MD.4), gap 3.

### 8.8 Third T commit: builtin int results take their type from the registration (2026-12-12 21:55 IST)

**What it does.** New `ir_seed_builtin_int_returns` reads `ti_build_stdlib()` once per compile,
with the gate on only, and marks a runtime symbol `int` when every surface name that lowers to it
(through `resolve_runtime_fn`) is registered as returning plain `nt_int()`. `ir_infer_one` consults
that mark (`frt["@bret@" + symbol]`) before falling back to `any`. So a builtin's result kind now
comes from the one place its type is declared, and a new builtin needs no table edit. With the gate
off nothing is seeded, and the compiled code is byte-identical on all 4,458 programs.

**The hazard it exposed, and the fix.** The no-tag list (`C01_FFI_NO_TAG_LIST.md` Tier B) warned
that any handle-returning builtin retyped to `nt_int()` "joins Tier A.2 the same day". This change
is that retyping for every such builtin at once. `node_connect`, `node_listen`, `node_accept` and
`remote_spawn` are registered `nt_int()` and return a raw OS socket; `remote_send/recv/close/accept/
spawn` take it through an `any` parameter and cast it straight to a socket. With the gate on, the
socket became statically int, was tagged at the call, and the server read from the wrong fd
(`distributed_channel_test`: "server received: 0"). Those five parameters are now Tier A.3 on
`ir_tag_addr_param_unsafe`. The other int-typed handle producers (`tcp_*`, `udp_bind`,
`http_listen`, `file_open`, `proc_open`, `io_poll_create`, `tls_*`) were checked by registration:
their consumers take `nt_int()` parameters, or are already on the list (`tls_*`). Handles stored in
containers stay the pre-existing Stage 3 hazard the no-tag list names.

**Verified:**
- Gate on, all 4,458 test programs, previous compiler (`c2ea4363`) vs this one, same runtime:
  3,035 identical IR, 64 same output, 1,268 skipped (do not compile standalone), 91 changed. Of the
  91, against the gate-off output: **35 fixed, 0 broken**, 55 wrong before and after, 1 server that
  times out either way (`http_mt_demo`, same output, different kill code).
- Gate off, the same 4,458: compiled IR identical (3,190 same, 1,268 fail the same way).
- Golden (29 checks): 29/29 in both modes, `attempted=29 expected=29`. Its one gate-on failure in
  §8.7 (`list_count_val`) is fixed.
- The adversary's 90 probes: unchanged (67 match, 11 differ, 12 do not compile), because none of
  the 11 goes through a builtin's int result; they are open items 2-4 below.
- Reconverge: gen5 == gen6, `a9d60e9c9993cd70`. No runtime file changed in this commit.
- **Not run:** `nova_ci.ps1` (no PowerShell here), and no fresh adversary pass.

**Still open with the gate on (gate stays OFF):** §8.7 items 2-4, unchanged. Of the 11 probe
differences, `j01_count` fails to link in both modes; the other 10 are item 2 (raw-int builders:
cumsum, find_all_indices, enumerate, int split, zip, `for i, x`) or item 4 (annotated returns,
int dict keys).

### 8.9 Fourth T commit: builtins that return a stored int read both storage kinds (2026-12-12 22:26 IST)

**Why it was needed.** §8.8 typed every `nt_int()`-registered builtin result as a raw int. That is
right for a computed int (a count, an index) and wrong for one that returns a STORED element, or
arithmetic over stored elements, while that element is uniform. With the gate on, `list_max_val`
deopted its list to kind 0 (tagged) and returned the tagged maximum, which §8.8 then printed raw:
`list_max_val([4, -9, 2, 7, -1])` printed 15. (Before §8.8 the same call was right on kind 0 and
wrong on kind 1; neither typing was correct alone.) Design U's table (`ir_builtin_ret_raw`) left these
out for the same reason; under T the fix belongs in the runtime instead, so the builtin's declared
type stays the truth.

**What changed (runtime only; gate off is unchanged by construction except the median fix):**
- `nova_rt_list_sum_int`, `list_min_val`, `list_max_val`, `list_second_max`, `list_second_min`,
  `list_product`, `list_product_int`, `list_dot_product`, `list_max_by_abs`, `list_min_by_abs`
  read each element through `nova_list_int_at` (raw on kind 1, decoded on kind 0 under the gate) and
  no longer deopt: they are read-only, so a kind-1 list stays kind 1. `list_sum_where` sums decoded
  elements. Sums and products use unsigned (wrapping) arithmetic: NOVA ints wrap, and signed
  overflow in C is undefined behaviour.
- `dict_values_sum`, `dict_values_max`, `dict_values_min`, `dict_values_avg` decode each value through
  the new `nova_uniform_to_int` (the reverse of `nova_int_to_uniform`; `nova_list_int_at` now uses it).
- **`list_median` sorted the caller's list in place** (gate on AND off: `median(xs)` silently
  reordered `xs`). It now sorts a copy, frees it, and adds the middle pair with wrapping arithmetic.

**Verified:**
- Golden: 3 new checks (stored-int results on both kinds, median keeps its input, dict aggregates);
  32/32 in both modes. Negative control, the previous runtime: gate on fails all 3, gate off fails
  the median check.
- Runtime differential, all 4,458 programs, previous runtime vs this one, same compiler (`7310ca35`):
  gate off 3,116 same, 46 differ, 1,295 skipped; after masking digits and binary names 14 still
  differed, each inspected: backtrace addresses, random values, thread order, a killed run. Gate on
  2,943 same, 219 differ, 1,296 skipped; every difference was timing or a run killed under memory
  pressure, except **4 fixed** (`_kat_batch15`, `_kat_batch25_26`, `_kat_batch27_28`: 13 failing
  checks fewer; `kvstorex` now passes). The four that looked worse were rerun one at a time and are
  identical (`remote_test`, `_argon2id_kat`, `_xxh64_test`, `_dsu_weighted_test`). **0 broken.**
- ASan + UBSan (gcc) on the golden, both modes: 0 reports.
- Reconverge unchanged (`a9d60e9c9993cd70`; the compiler did not change).

**Found, not fixed (pre-existing, gate off, master too):** `list_sum_by`, `list_min_by`, `list_max_by`,
`list_group_by`, `list_partition`, `list_flat_map`, `list_index_where` and `dict_map_values` call their
closure argument as a bare function pointer, while `list_sum_where` (and the compiler) use a closure
record (`rec[0](rec, x)`). `list_sum_by(xs, fn(x) x * 2)` segfaults. Separate fix: one closure-call
helper for every runtime HOF.

### 8.10 U considered, T kept (decision record, 2026-12-12)

Account A built design U (§7.6 point 2: every list element tagged, typed reads decode) on
`claude/c01-gap2-m2a-uniform` (`54a66141`, parked as a patch in `c01_gap2_m2a_uniform/`). The owner left
the choice to this account with one test: the better long-term solution. **T stays.** Reasons:

1. **Measured speed (§8.2).** On compute-bound int-list loops, tagged reads cost 1.5x (AVX-512) to
   3.1x (baseline x86-64), and 10x once ints past 2^62 are boxed (the check stops vectorization);
   tagged writes cost 2.7-8x. Standard 1 asks for 1.2x of C. T's raw read with a hoisted kind check
   measured 1.0-1.2x. U can never meet the bar on those loops; T can once C-23 lands.
2. **Where computing is going.** Packed raw element storage is what SIMD vectorization, GPU transfer
   and zero-copy FFI (C, numpy-style buffers, WASM linear memory) all need: a `list<int>` that is a
   plain `int64_t[]` can be handed to any of them without a conversion pass. V8's element kinds
   (PACKED_SMI / PACKED_DOUBLE / PACKED_ELEMENTS, with one-way transitions) and every fast systems
   language store arrays this way.
3. **It lines up with C-23.** Monomorphization makes typed lists the static default, so the common
   case compiles straight to the raw path with no kind check at all; U would put a decode on it.

What T costs, honestly: the runtime owns a storage kind and every list entry point must respect it
(§8.3's edges, §8.6's deopt-on-entry, §8.9's readers). The golden test and the gate-on differential
are how that is kept honest. **Parts of U worth porting under T** (its README): gap 3's overflow-safe
tagging (next unit), the pfor/each_index callback indexes, and the comparison tagging.


### 8.11 Gap 3: every tag site is overflow-safe (fifth T commit, 2026-12-12 23:35 IST)

**Credit.** The fix is Account A's, from design U's commit `54a66141` on `claude/c01-gap2-m2a-uniform`
(patch kept in `c01_gap2_m2a_uniform/`). That branch is untouched. Only the compiler half is ported:
the runtime hunks of that patch (range, create_filled, intlist_to_str tagging every element) are
U-specific, because under T an int list keeps raw storage.

**The bug.** With tags on, an int that crosses into an `any` slot is encoded as `(n<<1)|1`. That only
round-trips for n in [-2^62, 2^62-1]; outside it the runtime must box the int (NOVA_BOX_INT). The
runtime entry point `nova_rt_tag_int` already did this, but most compiler sites emitted the inline
`shl`/`or` form, which silently drops the top bit: `ident(2^62)` printed -2^62, `ident(2^63-1)`
printed -1, a closure capturing 2^62+7 computed with -2^62+7.

**The change.**
- The IR-level producer rows (`any` params, channel/mailbox payloads, `some`/`ok`/`err`/format
  payloads, method and `dyn_call` args, arithmetic on `any`, struct `any` fields at construction
  and `obj.x = v`) now call `ir_tag_int_call`; the old inline helper `ir_tag_int_reg` is gone.
- `ire_emit_tag_int` (the text-level rows: mixed list literals, `index_set` into `any` storage,
  int literals compared against `any`) emits the call, and the closure-capture and lambda-return
  rows now reuse it instead of their own inline copies.
- **Kept fast.** A bare call to the runtime cost about 20% on a closure-call loop (gate on, 20M
  calls through `apply(f, i)`: 0.32 s inline vs 0.40 s call). So every site, and the dyn-call
  trampoline, calls a module-local `alwaysinline` helper `@nova_tag_int_inl`: it tests
  `n + 2^62 >= 0` (wrapping add, no `nsw`, which is exactly "fits"), tags inline when it fits and
  calls `nova_rt_tag_int` only to box. Measured back to 0.32 s. The helper is emitted next to the
  gated declares, so gate-off output does not change.

**New golden `c01_bigint_tag_golden.nova`** (11 checks, attempted == expected): pushes 2^62,
-2^62-1, 2^63-1 and -2^63 through each producer site and reads them back.

**Verified:**
- gen5 == gen6 (`8a0c7592bfbbe8c5`).
- Gate off: the compiler's output is byte-identical to the previous compiler's on all 4,458
  programs (3,190 same, 1,268 fail to compile with both). Removing the old helper: identical
  output on a 150-program sample in both modes plus the three goldens.
- New golden 11/11 both modes; the previous compiler fails 9 of 11 with tags on (negative
  control). `c01_list_kind_golden` 32/32 and `value_model_ptr_golden` 145/145, both modes.
  ASan + UBSan on all three, both modes: 0 reports; leak reports identical with tags on and off.
- Gate on, all 4,458 programs, previous compiler vs this one (same runtime): 2,941 same output,
  1,295 skipped (fail to compile with the previous compiler), 222 changed. After masking
  addresses and timings, 40 really changed: 2 now match the gate-off reference
  (`value_model_ptr_golden`, `_lorem_test`), several get individual checks right (`_kat_asn1der`'s
  i64max round trip, `_vm_probe`'s big-int line, `messagepack_adv_kat` gets further), **0 broken**,
  and the rest were wrong before and are wrong differently. Programs killed by the host's memory limit were rerun one at a time; the
  ones still killed are killed with both compilers.

**What the gate-on run shows next (pre-existing, not caused by this change).** When an `any` value
arrives in a parameter the compiler treats as a plain int, nothing decodes it. Before this change
that printed 2n+1 (`rlp_encode(1000)` encodes 2001, and still does); now a value of 2^62 or more
arrives as a box, so the same bug prints the box's address (`siphash_hex(want)`, `rlp_encode(2^63-1)`)
or fails loudly (`_bt_combination_sum_test` overflows the stack, `_argon2id_kat` reports `+` on
bytes). This is the consumer side of gap 2 (the 55 "both wrong" programs) and is the next blocker
before the gate can turn on. Also next: an inlined fast path for `nova_rt_untag_int`, the same
trick as the tag helper.

**Found, not fixed (pre-existing, gate off):** a top-level `let A = -5` reads as 0 inside a
function. `_fold_module_scalar` folds `+ - * / %` of int literals but not unary minus, and a module
scalar it cannot fold reads back as 0 (the storage-model limitation recorded at the `tag == "const"`
note). This breaks Standard 2 (no silent wrong output). Next unit: fold unary minus, then make an
unfoldable module scalar read in a function a compile error rather than a silent 0.
(Unary minus: fixed in §8.12. The compile-error idea is replaced by real storage, §8.12.)

### 8.12 Negative module constants fold; module scalars measured (2026-12-12, gate off, Standard 2)

**Fixed.** `_fold_module_scalar` now folds unary minus over an int (wrapping, so `-MIN` is `MIN`,
the same as the runtime's `0 - MIN`). The parser folds the sign only into a FLOAT literal, so before
this every negative int constant (`let NEG = -5`, `let MIN = -9223372036854775807 - 1`,
`let G = -(2 * 3)`) declined to fold and read back as 0 inside every function, with no error.

**Golden** `module_neg_const_golden.nova`, 10 checks (negative literal, negation of a constant, unary
minus under a binary op, negated group, double negation, smallest int, wrapping negation against the
runtime's own, negative float as a regression guard, locals and params still shadow, read inside a
closure). The previous compiler fails 8 of 10 (negative control); this one passes 10/10 with tags
off and on.

**Verification.** Reconverge gen5 == gen6 (263b464997eb9ca4). Gate-off IR, all 4,458 programs,
previous compiler vs this one: 3,188 same, 1,268 fail to compile with both (same message), 2
changed (`_skiplist_test`, `_kat_ordmap_ext`). Both changes are the intended one: the skip list
sentinel `let SK_SENTINEL = -2147483648` in `std/collections/skiplist.nova` (and `SM_SENTINEL` in
`skipmap.nova`) was 0 inside the library's functions and is now the literal. Their output is the
same either way (the sentinel only marks the head node). The other three goldens (bigint 11/11,
list kind 32/32, value model 145/145) pass in both modes; ASan + UBSan on the new golden, both
modes: 0 reports.

**Measured while doing it: the same bug class is wider than negative literals.** Two probes with
this compiler, gate off:

- `let X = len("abcd")` (or `2.0 * 3.0`, `"a" + "b"`, `not true`) at top level reads 0 (or "") inside
  every function, and in a program with `fn main()` that includes main itself. Only a script's own
  top-level code sees the value. The folder declines anything that is not int arithmetic, and the
  value lives in a local of `@nova_main` that no function can reach.
- `let B = 3` then a top-level `B = B + 10`: top-level code prints 13, a function prints 3. The
  folder propagates the FIRST initializer into function bodies, so a reassigned module scalar is
  silently stale.

A compile error would close both, but it would make an ordinary `let CONFIG = env("X")` fail to
compile, which no Python or Go user expects. The right fix is the one the `tag == "const"` note
already names: real module storage written in program order. The const-store machinery that module
non-scalars use (`nova_rt_const_set` / `nova_rt_const_get`, with reassignment already routed to it)
is most of it. What scalars need on top: a slot table with no reference counting for raw
int/float/bool values (an int that happens to equal a live heap address must never be counted),
reads typed with the variable's inferred type, the store emitted where the `let` runs instead of in
a prologue, and no constant propagation for a name that is ever reassigned. That is a storage-model
change (RED), so its design is written before its code, as the next unit.

Also seen: `NOVA_MAX_CONSTS` is 4096 and `nova_rt_const_set` silently ignores an id past it, so the
4,097th module value would read 0. To fail loudly in the same unit.

### 8.13 Found: a top-level int variable compared against a list element (gate on, pre-existing)

Found while writing `module_var_scope_golden` (2026-12-13). With tags on, in TOP-LEVEL code:

```
let g_total = [0]
let EXPECTED = 2
fn inc()
    g_total[0] = g_total[0] + 1
inc()
inc()
print(g_total[0] != EXPECTED)   // gate off: false; gate on: true
```

`EXPECTED` lives in an untyped top-level slot holding a raw 2, the list element arrives as a tagged
`any`, and `nova_rt_neq` compares the two encodings. A literal on the right (`g_total[0] != 2`) is
tagged first and compares correctly, and the same code inside a function is correct. Same result
with the compilers before gap 3 and before §8.12, so it is not caused by either. It belongs to the
gate-on consumer list (§8.11): a raw int in an untyped top-level slot reaching an `any` comparison.

### 8.14 Found: a range index inside a comprehension arrives tagged (gate on, pre-existing)

Found while writing `closure_local_shadow_golden` (2026-12-13). With tags on, in any scope:

```
let xs = [1, 2, 3]
print([xs[i] * 10 for i in 0..3])   // gate off: [10, 20, 30]; gate on: [20, 0, 0]
print([x * 10 for x in xs])         // correct in both modes
```

The comprehension body is a lambda, and the range variable reaches it as a tagged `any` (0 becomes 1,
1 becomes 3, 2 becomes 5). The lambda uses it as a raw index, so the first element reads `xs[1]` and
the rest read past the end as 0, with no error. Same output with the compiler before the capture fix,
so it is not caused by it. This is the gate-on consumer gap (§8.11): a tagged value reaching a
parameter the compiler treats as int is not decoded. It is the next gate-on item to fix.

**Fixed (2026-12-13), the INDEX EDGE.** The typed pass (`ir_infer_types`, `index_get`) marks a read
`"uidx"` when the index register is proven uniform (`rt` type `any` or `val`, the same proof the call
edge uses; never the unknown default, because decode is not idempotent). The emitter then decodes
the index before the read: with `nova_rt_untag_int` when the container is known to be a list (or the
read is a typed int read), and otherwise with the new runtime `nova_rt_index_key_u(obj, idx)`, which
returns the index unchanged for a dict (keys compare in stored form) and decoded for everything else
(list, bytes, typed array, string; a non-int index is returned unchanged, so a bad index still fails
as before). A marked read on a float list skips the raw float fast path and takes the generic read.
Gated on `NOVA_EMIT_TAGS`: gate-off IR identical on all 4,473 test programs.

**The write side is the same edge.** A first version decoded reads only. Its gate-on corpus run
fixed 71 programs but broke `_bresenham_test` and `kvstorex`: `idx = y * w + x` with `w` read from
a dict is uniform, and `px[idx] = v` stored at the tagged position 2n+1, which the old (equally
wrong) read then found. Decoding one side alone turns two matching wrong answers into one wrong
answer. So `index_set` carries the same proof as a `"u:"` prefix on its marker (the marker already
names the value's boxing: fbox, bbox, itag, iset), and the emitter decodes the index the same way.

Golden `c01_index_edge_golden` (10 checks: range, list of ints, negative, string, nested, string
dict keys, closure, boxed int, a write through a shared index, sum): old compiler gate on fails 9
of 10; new 10/10 in NORMAL and FULLRC, gate off and on; ASan/UBSan 0 reports. gen5 == gen6. Gate
off: IR identical on all 4,473 test programs. Gate on, against the gate-off answers: 88 programs
fixed, 0 made worse (two flagged ones are a clock-seeded benchmark and a server stopped by signal,
both different run to run), 314 still wrong as before. Top-level shapes (`xs[k]` with `k` read
from a dict, `ys[k] = v`) now match gate off; the old compiler got 4 of 7 wrong. Still open on this edge: builtins that take a raw int position (`slice`, `insert`, ...)
called with a uniform value; they belong to the general call-edge consumer list. Dict keys are
string-only in NOVA (`{1: "a"}` is a loud E1000), so a uniform int dict key does not arise today.

### 8.21–8.22 DESIGN (committed before code): one uniform boundary for callbacks, bools and null (2026-12-13)

**Why a design step.** Four independent reviews of a gate-on null fix (`x == null`, §8.21 in the
working tree, not yet pushed) each found a new class of wrong answers, and every class came back
to the same two holes. Patching each case moved the bug somewhere else, so this section fixes the
holes themselves. Gate off nothing changes: every rule below is behind `NOVA_EMIT_TAGS=1` or
`NOVA_TAGS_ACTIVE`, and the gate-off runtime must keep byte-identical machine code apart from new
functions (checked by disassembly diff, as for §8.19).

**Hole 1: true/false are raw 0/1 in uniform slots.** Under the gate a raw `true` (1) has the bits
of a tagged 0, and a raw `false` (0) is `none`. Gate off, a bool that lands in a uniform slot *is
the int 0/1* (measured: `str(xs[0])` with `xs = [true]` prints `1`, `type_of` says `int`, `id(true)`
prints `1`); only a whole-container print says `true`, and that comes from the bool BOX the
container stores. So the gate-on rule is: **a bool entering a uniform slot is the tagged int 0/1**,
the same value gate off shows.
- B1. Call edge (user fns): a `bool` register passed to a uniform parameter is tagged (done in the
  §8.21 working tree). Builtins, externs and declared params keep their raw ABI.
- B2. Return edge: a `bool` register returned where the function's kind is uniform is tagged, like
  an `int` register (`ir_infer_block`'s RETURN EDGE).
- B3. Container egress: `nova_rt_unbox_elem` turns a bool box into raw 0/1 gate off; under the gate
  it returns `nova_int_to_uniform(payload)`. (Today a read of `[true][0]` hands a raw 1, i.e. a
  tagged 0, to an `any` register: `xs[0] == len("a")` is false gate on.)
- B4. Declared `bool` parameters are recorded as `@pdecl@` like `int`, so no edge tags into them.

**Hole 2: function values have no uniform result/argument ABI.** A lambda's int or bool result is
left raw (§8.16) because about 35 runtime HOFs (`filter`, `any`, `all`, `find`, `count_if`,
`take_while`, `drop_while`, `partition`, dict filters, iterator `filter`, `pfilter`, ...) test the
callback's result as a raw C truth value. Meanwhile a NAMED fn's trampoline already tags an int
result, and a named fn with a declared `int` parameter reads its trampoline argument raw while
every HOF passes uniform elements: `map([1, 2, 3], dbl)` with `fn dbl(x: int) -> int` prints
`[13, 21, 29]` gate on (old build too). Rule: **the trampoline is the one uniform boundary of
every function value.**
- T1. Arguments: for each parameter the target declares `int` or `bool` (`@pdecl@`), the
  trampoline decodes the uniform argument (`nova_rt_untag_int`) before the call. Undeclared
  parameters of an address-taken fn are already read as `any` (`ir_analyze_return_type`,
  `ir_infer_types`), so they take the uniform value as is.
- T2. Results: the trampoline tags an `int` or `bool` result for EVERY target, lambdas included
  (today: named `int` only), and keeps boxing a `float` result. A lambda whose kind is uniform
  tags its own int/bool registers at its return edge (the lambda exclusion goes, B2 covers bools).
- T3. Runtime consumers read the uniform result: every site that tests a callback's result for
  truth uses `nova_cb_truth(x)` = `NOVA_TAGS_ACTIVE && (x & 1) ? (x >> 1) != 0 : x != 0`. Gate
  off it is the same `x != 0` test the code makes today, and gate on it differs only for a tagged
  int, whose truth is its decoded value. Results that are stored, returned, compared with each
  other (`sort_by` keys, `min_by`/`max_by` scores: the tag is monotonic for |n| < 2^62) or fed
  back (`reduce`) need no change. Env-less legacy sites (`fn(l->data[i])` without a closure
  record) are not trampolines and stay as they are.
- T4. `map` over a named int fn stops routing to `nova_rt_list_map_itag` under the gate (the
  trampoline now tags, so the variant would tag twice).

**Hole 3 (found by the same reviews): ops that read a uniform operand raw.** Bitwise `& | ^ << >>`
with a uniform operand compute on the tagged bits (`[1, 0, 1, 1]` each `& 1` gives `[0, 0, 0, 0]`
gate on, old build too); the operand is decoded first. A `for i in 0..n` bound read from a dict is
passed to the range builtin tagged (a 2x2 loop ran 9 times); it goes through the builtin call
edge decode (§8.15).

**Null (§8.21, kept):** `null` stays a typed-int 0 (tagged when stored, as the old build did) with
an `@null@` mark; `x == null` on a uniform or pointer-kind `x` calls `nova_rt_eq_null`; `u == n`
with a raw int `n` calls `nova_rt_eq_int` (a raw 0 `u` is none/missing/false, which gate off is
0). A function whose FIRST return is `null` and a later return is a pointer kind or uniform is
typed `any` (not the pointer kind: `str(f())` on a null then crashes), int/float/bool keep `int`.

**Effect.** Speed: gate off none (same machine code); gate on, one inlined test per callback
result in the HOFs and one decode per declared-int trampoline argument, against calls that
already cost a function-pointer call. Memory: none (bool boxes are the existing shared
singletons; tags allocate nothing). Safety: removes a class of silent wrong answers (truth of a
tagged 0, raw true read as tagged 0, tagged args read raw); the gate stays off by default.

**Gates for the code.** Fixpoint gen5 == gen6; gate-off output identical on the full corpus and
gate-off runtime machine code unchanged except new functions; gate on, no program and no check
inside a program worse than the old gate-on build (rc_e21 + rt10); ASan clean; perf31b-style
timing not slower; an independent adversarial review defaulting to REJECT.
