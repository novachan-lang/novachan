# C-01 Gap 2 — the consumer / untag pass (milestone 1)

Status: **milestone 1 landed; tags ON by default since roadmap 1.8 (§8.74)** (`NOVA_EMIT_TAGS=0` and a
`-DNOVA_TAGS_ACTIVE=0` runtime give the old tags-off build).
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

Standard 1 asks for int-list loops within **1.2x of C** <!-- perf-target -->. U cannot meet that on compute-bound loops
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
   tagged writes cost 2.7-8x. Standard 1 asks for 1.2x of C <!-- perf-target -->. T's raw read with a hoisted kind check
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

**Fixed by §8.17's compare edge (2026-12-13).** Same program, gate on: `false`, then `true` for
`==`, matching gate off.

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

### 8.15 The BUILTIN CALL EDGE: a uniform value reaching a builtin's int parameter (gate on)

**Found (2026-12-13).** With tags on, a value the compiler holds uniform (read from a dict or list,
a comprehension variable, the sum of one) passed to a builtin parameter registered `nt_int()` reaches
the runtime tagged, and the runtime reads it raw. Measured with `d = {"a": 1, "b": 3, "n": 2}`:

| call | gate off | gate on (before) |
|---|---|---|
| `list_slice(xs, d["a"], d["b"])` | `[20, 30]` | `[40, 50]` |
| `xs[d["a"]:d["b"]]` | `[20, 30]` | `[40, 50]` |
| `insert(ys, d["n"], 99)` | `[1, 2, 99, 3]` | `[1, 2, 3, 99]` |
| `repeat("ab", d["n"])` | `abab` | `ababababab` |
| `list_take(xs, d["n"])` | `[10, 20]` | all five |
| `range(d["b"])` | `[0, 1, 2]` | `[0 .. 6]` |
| `chr(d["n"] + 64)` | `B` | a garbage byte |
| `list_chunk(xs, d["n"])` | three chunks | one |

No error in any of them: Standard 2. The user-function call edge (§8.6) already decodes into a
DECLARED int parameter; builtins were left out because the compiler had no per-parameter fact for
them.

**Design.** The fact already exists in one place: the builtin's registration in
`ti_build_stdlib()`, the same source §8.8 uses for builtin int RESULTS. So the one registry walk
that seeds `@bret@<sym>` now also seeds `@bpint@<sym>#<i>` = the registered parameter count, for
every parameter `i` registered as plain `nt_int()` (sized ints left out, as for results). The call
site in `ir_infer_block` decodes argument `i` of a `nova_rt_` call when (a) the argument register is
proven uniform (`rt` type `any` or `val`, never the unknown default: decode is not idempotent),
(b) `@bpint@<callee>#<i>` exists, and (c) the call has exactly that many arguments.

Why each guard:
- A runtime symbol is marked only when EVERY surface name that lowers to it agrees: same parameter
  count, and `nt_int()` at that position. Two names sharing a symbol with different signatures mark
  nothing.
- The arity check (c) is what makes the position trustworthy at the call: a call built with a
  different argument layout than the registration (a default filled, an argument prepended) is
  left alone, which is the old behaviour, never a new wrong one.
- Calls the IR builder emits directly were audited (2026-12-13): `int_pow` (`a ** b`),
  `list_create_filled`, and the `repeat` / `list_repeat` rewrites of `str * n` all pass arguments in
  registration order. `x[a:b]` lowers to `nova_rt_slice_any(obj, start, end)`, which has no
  registration; it is seeded by hand next to the walk (positions 1 and 2, three arguments), because
  its runtime reads both bounds raw.
- No position marked here is on the hand-kept `any`-parameter lists (`ir_builtin_any_param`,
  `ir_builtin_elem_param`, `ir_tag_addr_param_unsafe`), checked position by position, so the
  producer row that TAGS a raw int into an `any` builtin slot and this consumer never disagree about
  one slot.
- Some runtime functions DO read an `nt_int()` parameter as a uniform value: they decode it
  themselves (`tarray_set` / `tarray_fill` / `tarray_push` go through `nova_rt_unbox`), or compare
  it with list elements, or store it (`list_split_when`, `list_skip_while`, `list_count_where_gt`,
  `list_zip_with_default` and others). Decoding at the call would decode twice: the first review
  measured `tarray_set(a, 1, d["v"])` with v = 7 reading back 3. These positions are excluded by
  `ir_builtin_int_param_read_uniform`, a list built by tracing every one of the 444 marked positions
  through its C body, transitively and through argument expressions (405 read raw, 39 flagged, each
  flagged one checked by hand: 15 really read the value as uniform and are on the list; the rest are
  byte, offset, index or arithmetic reads, which are raw). A position missing from that list costs a
  wrong answer, so the list is checked by the golden for every family it names. A statically-int
  argument at those positions is TAGGED at the call since §8.20 (the list was first read as "pass
  as is", which left a literal raw); `kill`'s pid, which travels raw in an `any` register, is on a
  separate pass-raw list (§8.18).
- A uniform value that is not an int (a float box, a string) passes through `nova_rt_untag_int`
  unchanged, which is exactly what the gate-off build passes today.

Gated on `NOVA_EMIT_TAGS`, like every seed in that block: with the gate off not one key is added.

**Side finding, fixed in §8.18.** `list_remove_at` was registered as returning the element (`T`),
but `nova_rt_list_remove_at` returns 1 or 0 (success) and releases the element, so
`print(list_remove_at([5, 6, 7], 1))` prints `1`. It is now registered `nt_int()`.

### 8.16 Open: a lambda's int return stays raw (gate on)

A comprehension or `map` callback whose body yields a plain int (`[len(xs) for k in ks]`,
`[find_from(t, "x", k) for k in ks]`) returns that int RAW, and the list stores it as if it were
uniform: an odd result reads back halved (`9` prints as `4`). Tagging a lambda's int return in the
typed pass fixed that and was reverted after review: `filter`, `count_if`, `any`, `all`, `find`,
`take_while`, `reject` and `dict_count` test the callback's result as a raw C truth value, and a
tagged 0 is 1, so `filter(["a", "bb", "ccc"], fn(k) len(k) - 1)` kept every item. The two kinds of
caller need different answers from the same lambda. The fix needs the caller's kind at the
trampoline (a value HOF tags, a predicate HOF tests truth on the decoded value), which is a design
change of its own. Until then the emitter keeps lambda int returns raw, and the goldens route such
values through `str()`. Open in EXECUTION_STATE; it is a Standard 2 item.

### 8.17 Two more gate-on edges found through `_gpx_build_test` (2026-12-13)

The §8.15 change made `_gpx_build_test` parse 0 of 3 points with tags on. It passed before only
because two wrong encodings cancelled. Tracing it found two real edges:

**The DYNAMIC COMPARE edge.** A compare with one uniform operand calls `nova_rt_eq` / `lt` / ...,
which decode a tagged int. The emitter's row-17 arm tagged the other operand only when it was an
int LITERAL; a plain int REGISTER (a `len()` result, a counter) went raw, and an odd raw int reads as
a tag: `while p < len(s)` with `p` uniform stopped half way along `s`. The typed pass now tags any
proven-int operand of a dynamic compare, but only when the other operand is `any` or `val` (an int
against a raw bool, list or dict keeps its old path). This also fixes §8.13.

**The INFERRED PARAM edge.** A parameter with no written type takes the kind its typed callers pass
(`fpt`). Arguments the collector cannot type are skipped, so one caller passing a literal int made
`_gpxp_find`'s `from` a raw int, while `_gpxp_next_point_tag` passed its own uniform `p`, still
tagged. The call edge decoded only into DECLARED int params; it now uses the callee's real kind,
the same rule `ir_infer_types` uses: declared kind first, else `fpt`.

Both are gated: with the gate off not one instruction changes. Golden:
`c01_compare_param_edge_golden` (10 checks; the old gate-on build failed 7).

### 8.18 First review of §8.15–§8.17 and what it changed (2026-12-13)

An independent review of the call, compare and inferred-param edges (default REJECT) returned
REJECT with four findings. Fixed:

- **D1 `ecs_set`'s component value** and **`kill`'s pid** were decoded at the call although their
  runtime reads them as stored. `ecs_set#3` joined the read-uniform list; `kill#0` takes the pid that
  `spawn` returns raw in an `any` register, so it is neither decoded nor tagged
  (`ir_builtin_int_param_pass_raw`).
- **D2 / D3a `dbg_*` and `counter_*`** built lists and dicts of raw C ints; they now store
  `nova_int_to_uniform(n)` (the rule §8.19 makes general).
- **A bool against a bool** (`a == b`, both proven bool) went through the new compare-edge tag; it is
  now kept a raw compare, which is what it was before.
- **`nova_rt_eq`'s tagged fast path** answered "unequal" in two pairings the gate-off build answers
  "equal": a tagged int against a bool box (`flags[0] == ecs_has(...)`), and a tagged 0 against a raw
  0, which is `none` in a uniform slot (`[none, 1][0] == len("")`). Both now give the gate-off answer;
  every other pairing is still unequal. (The `none == 0` pairing was withdrawn in §8.21: it made
  `true != false` false.)
- **`list_remove_at`** is registered `nt_int()` (see the side finding in §8.15).

Not fixed here (D3b, D4), open: a bool stored in a list or dict comes back from `list_get` as a raw
0/1, so `bl[0] == one` cannot tell `true` from a tagged 0; and §8.16 (lambda int returns). Both
belong to the next milestone, "bools and lambda results in `any`".

### 8.19 The PRODUCER RULE: every runtime builder stores ints uniform (2026-12-13)

**Why.** The decode edges of §8.15 and §8.17 trust the register label `any`/`val` to mean "uniform".
A second review (REJECT) showed that label was false for ints a RUNTIME BUILDER made itself:
`enumerate`'s index, the `i` of `for i, x in xs`, `bytes_to_list`'s bytes, `str_to_char_codes`,
`list_range_inclusive`, `list_cumsum`, `semver_parse`, `list_tally`'s counts and about fifty more
stored the raw C int into a kind-0 list or a dict value. Under the gate a raw odd int is
bit-identical to a tag, so the new decode edges read it halved (`repeat("v", i)` printed one `v` for
i = 3). The old build got some of these right only because it passed them on raw and never decoded.

**Rule** (comment block next to `nova_uniform_to_int` in `nova_runtime.c`): a builtin that stores an
int it made into a uniform slot stores `nova_int_to_uniform(n)`; a value that is already uniform is
copied as is; a copy out of a list it did not deopt goes through `nova_list_uniform_at` (a kind-1
element is raw); a typed-array element goes through `nova_ta_uniform_at`. A consumer that reads such
a slot as a C int uses `nova_uniform_to_int` / `nova_list_int_at`.

**Audit.** About 140 lines in 60 functions were changed (indices, counts, bytes, char codes, ranges,
running sums, parsed numbers, channel and select flags, ECS queries, tensor shapes, `bench_run`,
`semver_parse`, the dict-from-pairs family), and the four C consumers that read such slots raw were
switched to the decode helpers. With the gate off every helper is the identity: the object code of
every pre-existing runtime function is byte-identical to the previous build (checked with
`objdump`, addresses normalised).

**Still raw, recorded as open** (found by the audit, not fixed here): Option/Result payloads
(`iter_range_next`, `parse_int_safe`, `iter_array_next`, read by `iter_collect`/`iter_zip`/
`iter_sum`); float typed arrays and kind-2 copies store raw double bits in kind-0 lists (true with
the gate off too); `tensor_flat_index`, `group_by_mod` and `group_by_value_len` read uniform elements
raw; `map_indexed` passes a raw index; signed overflow in several sum loops; builtins registered
`any`/`T` that return raw ints (`remote_*`, `sched_spawn*`, `ptr_*`, `alloc_raw`, `call_by_name`,
`hot_call*`, and `sum`/`list_min`/`list_max` through `T`).

Golden: `c01_runtime_producer_golden` (16 checks, each produced int used as a count, in a compare
and as text; the old build fails 14, the build before the audit fails 15).

### 8.20 Third review: int dict keys and raw int arguments (2026-12-13)

A third independent review of §8.18–§8.19 found three defects. None is a regression (the old build
has all three), but each is a silent wrong answer, so they were fixed in the same change:

- **Dict keys copied raw.** `dict_from_pairs`, `dict_from_list`, `list_to_dict` and
  `list_pairs_to_dict` copied the value through `nova_list_uniform_at` but the key as `p->data[0]`;
  an all-int pair is kind 1, so the key went in raw and a lookup with the tagged key missed
  (`keys(dict_from_pairs([[3, 30], [5, 50]]))` printed `[1, 2]`). The key now goes through the same
  helper.
- **Raw int arguments at read-uniform positions.** §8.15's list kept a uniform argument as it is,
  which also left a statically-int argument raw while the runtime reads a tagged one:
  `tarray_set(a, 0, 255)` stored 127, `list_count_where_gt(xs, 4)` compared against tagged elements.
  The call edge now TAGS a proven-int argument at those positions (the same producer row that tags
  into an `any` builtin parameter).
- **Int dict keys through `d[k]`.** A dict stores keys as values, so an int key is uniform whoever
  stored it. `d[k]` with `k` a proven raw int passed it raw: `list_tally([5, 5, 5, 2])[5]` read the
  count stored under key 2, because raw 5 is the tagged form of 2. This is the DICT KEY EDGE: an index
  proven a raw int into a container not known to be a list or a string is marked (`ridx`, and `r:`
  on a write); the emitter tags it when the container is known to be a dict, and otherwise calls
  `nova_rt_index_get_r` / `nova_rt_index_set_r`, which tag the key only for a dict. The dict printer
  decodes int keys (`{"5":3}`, not `{"11":3}`).

Also found while checking these: **`nova_rt_index_get` returned a typed array's integer element raw**
into an `any` result (`g[3] = 99; g[3]` printed 49). It now goes through `nova_ta_uniform_at`.

**A slowdown caught and removed.** The first version of the dict key edge converted the key in a
separate runtime call, which looked the container's tag up a second time: callgrind showed +30%
instructions on a generic list-index loop (`fn get_at(c, i) c[i]`, 3M reads, 63 ms to 114 ms). The
read and write now share one body that takes the tag (`nova_index_get_at`, `nova_index_set_at`,
always inlined), so the `_r` entry points do one lookup: 63 ms, the same as the old build. With the
gate off, `nova_rt_index_get` / `nova_rt_index_set` compile to the same machine code as before; the
three new entry points are never called.

Goldens: `c01_dict_key_edge_golden` (19 checks; the old build fails all 19, the build before this
section fails 15). `_kat_typedarray` with tags on: 11 failures in the old build, 3 now; the three
left (`ta_filter`/`ta_all`/`ta_any`/`ta_eq` with a lambda predicate) are the §8.16 lambda class,
reproduced in the old build too: `(x => x % 2 == 0)(4)` is false with tags on.

### 8.21 Full sweep of §8.15–§8.20: a regression it caught, and the NULL EDGE under it (2026-12-13)

Every test program (4,473) was run against the pushed build (`8fcc13e3`): gate-off IR compared,
and gate-on output of the old build compared with the new one, each changed program then checked
against the gate-off answer.

**Caught: `true != false` read as equal.** §8.18 made `nova_rt_eq` answer "equal" for a tagged 0
against a raw 0, so that `none == 0` kept its gate-off answer. Under the gate a raw 0 is also a raw
bool `false`, and a tagged 0 has the same bits as a raw bool `true` (§8.18's open item D3b), so
`pred(a) != pred(b)` with a bool-returning function value came out "equal": `_fgroupby_test`'s
`fg_partition_by` grouped `[2, 4, 1, 3, 6]` into one run. The old build answered "unequal" here,
so this was a regression, and the pairing was removed: `none == 0` with tags on is back to the old
build's answer (unequal) until bools have their own encoding under the gate, the next milestone.
The bool-box pairing stays (a bool box is distinct, so it cannot be confused). Gate-off machine
code: unchanged. `c01_compare_param_edge_golden` gained 2 checks for it (12): the build before
this fix fails 1, the fixed build passes 12 in every mode.

**Underneath it: the NULL EDGE.** The `none == 0` pairing had been hiding a compiler bug that the
old build has too. `null` lowers to a constant 0 typed `any`; the typed pass typed every constant
`int`, so with tags on `null` was tagged at each compare (`nd == null` became
`nova_rt_eq(nd, tag(0))`), while a null stored in a dict or list, or produced by the runtime, is a
raw 0. A tree walk never found its leaves: `_avltree_test` printed a wrong inorder in the old
build and, once the pairing above was removed, recursed until killed. Fixed in the compiler, gated:
a `null` constant stays `any` and raw (never tagged, never marked an int literal), and `x == null` /
`x != null` compares the bits raw, so a raw int keeps its gate-off answer (`null == 0`) and a
tagged int is never null. Gate off: every IR byte unchanged. Golden `c01_null_edge_golden` (13
checks, including the library AVL tree): the old build fails 2 with tags on, the build with only the
runtime fix runs until killed, the fixed build passes 13 in every mode. `_avltree_test` now passes
with tags on (the old build fails it).

This section was not pushed on its own: the null fix, the pairing removal and the bool work of
§8.22 share edges, so they were swept, reviewed and pushed together. The numbers are in §8.22.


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

### 8.22 RESULTS: bools tagged in uniform slots, one uniform boundary for function values (2026-12-13)

Built to the design above, in the same working tree as the §8.21 null edge, and pushed together
with it. Everything below is behind `NOVA_EMIT_TAGS=1` / `NOVA_TAGS_ACTIVE`; with the gate off the
compiler emits the same IR bytes and the runtime the same machine code (new functions aside).

**Done as designed.** B1 (user call edge tags a `bool`), B2 (return edge tags a `bool`, the lambda
exclusion removed), B3 (`nova_rt_unbox_elem` hands a bool box back as `nova_int_to_uniform`),
T1/T2 (the trampoline decodes declared `int`/`bool` arguments and tags every `int`/`bool` result,
lambdas included), T3 (`nova_cb_truth` at all 32 callback truth sites), T4 (`map` no longer routes
to `nova_rt_list_map_itag`, which is deleted), hole 3 (bitwise operands decoded; `a..b` bounds go
through the builtin call edge).

**One deviation: B4.** Declared `bool` parameters were not added to `@pdecl@` (that table feeds the
C ABI and pointer paths, and widening it changed gate-off IR). The call edge and the trampoline
read the function's declared parameter types (`fpt`) instead, which says "bool" for exactly the
same parameters, so no edge tags into them and T1 decodes them.

**Found on the way and fixed (each a silent wrong answer with tags on; most also in the old build):**
- A parameter read raw on entry was never tagged where it entered a uniform slot: params are now
  tagged at entry when the function stores them uniform (end of `ir_infer_types`).
- Float arithmetic on a uniform operand decoded a tagged int as raw bits:
  `nova_to_double_dec` in the float paths of add/sub/mul/div/mod/neg.
- `b == 1` with `b` a bool and `1` an int compared tagged against raw: a bool/int compare is now
  made raw on both sides.
- Struct fields: an `int` field (`"i"` in the field-kind table, new) read a tagged json or dict
  int raw (`from_json` gave 15 for 7): stores into it are untagged. A field of a bool or unknown
  type (`Int`, a container) is uniform (`"."`/`"a"`): int and bool stores into it are tagged.
- Bools passed to a builtin's uniform parameter (`assert_true(b)`, `str(b)` inside lists) are
  tagged like ints; `int(b)` and `float(b)` are a copy of the 0/1.
- `iter_range` yielded raw ints into `Some(...)`: they are tagged, and `iter_sum` decodes.
- `parse_int_safe` put a raw int in `Ok(...)`: it is tagged (`dbl("5")` gave 4, a `from_dict`
  int field gave 2 for 5).
- `assert_true` / `assert_false` test with `nova_cb_truth`, so a tagged `false` is false.
- A builtin registered as returning plain `nt_bool()` now has its result typed as its raw int 0/1
  (derived from the registry like the §8.7 int results, gate on only), so it enters a uniform slot
  as the tagged int 0/1 and `assert_eq(is_null(p), true)` compares like with like. About 75 such
  builtins (`is_null`, `str_is_digit`, `list_is_empty`, ...) were missing from the hand table. A
  first version typed them `bool`; the sweep showed `_kat_kill` then printing `false` where gate off
  prints `0`, so they print `0`/`1` exactly as gate off does.

**Independent review (adversarial, REJECT) found four more edges; all fixed at the root:**
- A raw `bool` register compared with a uniform value (`xs[0] == t`, `t = len(s) > 1`) compared raw
  against tagged: the compare edge now treats a raw bool as the int 0/1 it is in a uniform slot.
- The runtime's own bool-field readers (`str()` of a struct, `to_json`, `json_pretty`,
  `field_get_or`) tested a tagged `false` (bit pattern 1) as true: they use `nova_cb_truth`
  (`field_get_or` keeps its gate-off machine code: `NOVA_TAGS_ACTIVE ? nova_cb_truth(v) : v`).
- `iter(list)` handed a raw element of an int list to `Some(...)`: `nova_iter_array_next` encodes it
  with `nova_list_uniform_at`, so `iter_sum`, `iter_map`, `iter_reduce`, `iter_collect` see uniform.
- `pfor` and `list_each_index` passed a raw index to a trampoline that decodes a declared-int
  parameter: both pass `nova_int_to_uniform(i)`.
- And a `-> bool` function that returns a bool box (`fn d(t: T) -> bool  return t.done` reads the
  field dynamically) was tagged as if the box were an int: the trampoline now calls
  `nova_rt_bool_to_uniform`, which tags a raw 0/1 and passes a box through.

**My own re-review of those fixes found one more (§8.22 R):** a `-> bool` function that reads its
bool from a generic field or a dict value gets a TAGGED 0/1 back, and a tagged `false` is the bit
pattern 1, which the caller and the trampoline read as a raw `true` (`filter([a, b], cv)` kept
both cells; `map` printed `[1, 1]` for `[false, true]`). The return edge of a function typed `bool`
now decodes a tagged 0/1 from a dynamic register (`nova_rt_uniform_to_bool`); a bool box passes
through unchanged, as gate off returns it. A first version also turned the box into 0/1, which
fixes `if d(t)` on a false box but changed `str(map(xs, d))` from `[false, true]` to `[0, 1]`; that
trade was refused, and the box case stays an open item for all builds (below).

**A second, focused independent review of those fixes (REJECT, one finding), fixed at the root:** a
`bool` register can hold that bool box (`fn fb(t) -> bool  return field_get(t, "done")`), and the
compare edge tagged it as an int, so `bs[1] == fb(a)` was false for a false box (old build: true).
A `bool` operand of `==`/`!=` against a uniform value now goes to `nova_rt_eq_int` /
`nova_rt_neq_int` through `nova_rt_bool_raw`, which gives a box's payload and leaves 0/1 alone; any
other dynamic compare makes it uniform with `nova_rt_bool_to_uniform` (the 0/1 tagged, a box kept).
A first attempt sent every bool through `nova_rt_bool_to_uniform`; that lost the §8.21 rule that a
raw `false` equals `none` (`json_parse("[null]")[0] == f` became false), and it was replaced. The
golden `c01_review_edge_golden` (now 27 checks) has a check that each of these attempts fails.

**Measured.**
- Fixpoint: gen5 == gen6, `fd3f22910c16e97c`.
- Gate-off runtime: per-function disassembly identical to the pushed build's; only added
  (`eq_int`, `neq_int`, `eq_null`, `neq_null`, `index_get_r`, `index_get_r_abs`, `index_set_r`,
  `bool_to_uniform`, `uniform_to_bool`, `bool_raw`) and removed (`list_map_itag`) functions differ.
- Full sweep of the 4,477 test programs. Gate off: compiled IR byte-identical to the pushed build on all
  3,200 that compile here, in BOTH real memory modes (default FULLRC and `NOVA_NO_FULLRC=1`); the other
  1,277 fail identically in both builds (mostly imports that do not resolve from `test_programs`).
  Gate on: 1,238 outputs changed against the old gate-on build; 1,092 now match gate off (fixed), 143
  were wrong in both and are no worse, and 3 flagged ones are noise: two differ only in `elapsed_ms`
  lines and `_green_sl2` prints a different output on each run of the same gate-off binary (3 runs, 3
  outputs; green-thread sleep order). 0 broken.
- ASan + UBSan: 22 programs (the 11 goldens plus the heaviest edge programs) x gate off/on x both
  real memory modes = 88 runs, 0 reports, output identical across the two memory modes; all 11 goldens
  pass in all four configurations.
- Speed and memory (8 benchmarks plus two producer/bool callback programs, best of 7, precise timer,
  runtime built both at -O1 and at the toolchain's own -O2): peak memory within 0.3% everywhere.
  Gate off: no change in work (same IR, same machine code; callgrind instruction counts equal to
  within 0.001%). Three gate-off/layout-only timing moves were traced: `zzperf_bool` 164 -> 214 ms at
  -O1 and `_bench_dispatch` +3% at -O1 vanish at -O2 and with 64-byte function alignment, and
  `_fa_bench` on 74 -> 85 ms has identical instruction counts; all three are code placement, not
  work. Gate on: every benchmark equal except the bool callback one (`map(xs, is_even)` plus a
  lambda `filter`, 4M callbacks each): +3.6% instructions, +7% time (136 -> 146 ms), the cost of
  the bool tag, the callback-truth decode and the int compare edge. The old build printed the WRONG
  total there (1333340, should be 3333340), so this is a fix, not a trade; the extra calls are
  listed for the gate flip (1.8): inline `bool_to_uniform` in the trampoline and a tagged fast
  path in `nova_rt_eq_int`.
- Reviews: one full adversarial review (REJECT, 4 edges plus the box return, all fixed), my own
  re-review (1 edge, fixed), and a second focused review of the fixes (REJECT, 1 edge, fixed). Every
  probe of all three, about 50 programs, now prints the gate-off output or is no worse than the old
  gate-on build; the only lines still different were already wrong in the old build, except one
  program where gate OFF prints a pointer number and gate on now prints the right string.

**Goldens (11, all pass in both gate modes and both memory modes):** new
`c01_bool_callback_edge_golden` (30 checks), `c01_struct_iter_edge_golden` (18 checks; the old
build fails 10 of them with tags on) and `c01_review_edge_golden` (27 checks; the old build fails 8,
and each rejected attempt above fails the check written for it), with the §8.15–§8.21 goldens.

**Effect on speed, memory and safety.** Speed: gate off none (same IR, same machine code). Gate
on, one inlined bit test per callback result and per declared-int trampoline argument, and one
tag per bool entering a uniform slot; measured +3.6% instructions on a bool-callback benchmark that the old build got wrong, no change elsewhere. Memory: none (tags allocate nothing; bool
boxes are the existing shared singletons). Safety: removes the classes of silent wrong answers
listed above; the gate stays off by default.

**Still open with tags on (all in the old build too, none made worse):**
- `str()` of a value returned by a function whose first return is a bool and a later one an int
  prints `true` for the int (the return is typed by its first arm).
- A raw `float` read through an `any` register or a `nova_rt_unbox` is decoded as a tagged int
  when its low bit is 1 (`orf_gc` in `_orf_test`: `gc2 - 0.6666` read `gc2` as 0). The same class
  makes `_f31_scalar` print 0.5 when its clock seed is 3: `a = 1.0000004` has its low bit set and
  the float parameter's unbox reads it as a tagged int. Deterministic repro: the same loop over
  seeds 1, 2, 3 prints 0.5 for 3 with tags on, old build too. This blocks the gate flip (item 1.8).
- `ptr_read` and friends are registered `any` but return a raw int (`phase75_ffi_test`).
- `ok(true)` / `some(true)` store the raw 0/1; `reduce` with `and` over bools.
- Nested or indexed field stores whose value comes from a dict.
- A declared-`int` struct field printed by a runtime reader (`str()`, `to_json`) shows a raw int
  read as tagged (id 7 prints 3), old build too.
- A `-> bool` function that returns a bool BOX (a dynamic field read) is truthy when the box holds
  `false`, on a direct call (`if d(t)`) and inside `filter`: `nova_rt_truthy` and `nova_cb_truth`
  treat every non-float, non-null box as true. Every build, gate off too; fixing it changes gate-off
  behaviour, so it is its own unit (roadmap Phase 3).
- With the gate OFF, a function that returns `null` on one path and a string on another prints a
  pointer number for the string (`EE1 ... 70368744183224`); with tags on it now prints the string.
  Recorded as a gate-off bug to fix, not a gate-on regression.
- `counter_add` / `list_tally` sum ints with signed overflow, which is C UB (old build too).

### 8.23 Builtins with a bare type-variable parameter (Phase 1, 2026-12-14)

**Found by** the 0.8 fuzzer: with tags on, a generated program's checksum differed, and the
shrunk program was `list_reduce([1, 2], 9223372036854775807, fn(acc, x) acc + x)` printing
4611686018427387906 instead of -9223372036854775806. The same happens to any odd seed:
`list_reduce([1, 2], 7, add)` printed 6.

**Root cause.** Producer row 1 tags a proven-int argument only where the builtin's parameter is a
literal `nt_any()` (`ir_builtin_any_param`) or a list's element type (`ir_builtin_elem_param`). A
parameter registered as a bare type variable (`U` in `list_reduce(nt_list(T), U, ...)`) was on
neither list, so the int reached the runtime raw. The runtime keeps it as a uniform value (the fold
seed is handed to the closure and returned, a fill value is stored, a needle is compared with
stored dict values), so with tags on a raw odd int was read as a tag: 7 as 3, 2^63-1 as 2^62-1.

**Fix.** `ir_builtin_tvar_param`, consulted beside the other two lists at the same call edge. It
was derived by listing every registration with a bare type-variable parameter (90 positions) and
reading the runtime body of each one not already covered: 21 positions in 21 builtins keep the
value uniform (`list_reduce`, `list_reduce_right`, `list_scan`, `list_scan_left`, `reduce`,
`list_repeat_val`, `list_filled`, `list_create_filled`, `dict_count_values`, `dict_key_of_value`,
`dict_has_value`, `dict_filter_values`, `dict_keys_with_value`, `dict_get_or`'s default,
`set_add`, `set_has`, `set_remove`, `on_exit_send`, `cancel_on_exit_val`, `remote_send`'s
payload, `hash`). The rest are specialized per call site (`print`, `len`, `str`, `abs`, `max`,
`min`, the conversions) or already listed.

**Tried and rejected:** making `nova_rt_hash` decode a tagged int itself. `nova_rt_unbox`, which
`nova_rt_hash` calls first, already decodes a tag, so the extra decode ran twice and hashed 7 as 3
(§2: decode is not idempotent). Measured in a direct C test before it was reverted.

**Evidence.** Fixpoint c1cde51774e4b5d0. Gate-off IR byte-identical (the change is inside the
gated row). Sweep of the 125 quick-tier programs that use these builtins: tags off SAME 112 and
FAILSAME 13 in both memory modes; tags on SAMEOUT 105, SKIP 15, FIXED 5 (`set_comp_test`,
`stdlib_test`, `cluster`, `_kat_remote_fidelity`, `_test_builtins_1092`), none worse. New golden
`c01_tvar_param_golden.nova` (20 checks, every value odd): the old build fails 10 checks and then
segfaults with tags on; the new build passes in both modes at -O0 and -O2, and clean under ASan and
UBSan with tags on.

**Effect on speed, memory and safety.** Gate off: none (same IR). Gate on: one inlined tag per int
argument at these 21 positions, the same cost as every other tagged argument. Memory: none.
Safety: removes a class of silent wrong answers from folds, fills, value searches, sets and hashes.

**Second wrong answer found while reading those bodies, fixed in the same unit.** Ten value
searches compared with C `==` on the stored bits instead of NOVA equality: `dict_count_values`,
`dict_key_of_value`, `dict_has_value`, `dict_filter_values`, `dict_keys_with_value`,
`list_index_of_val`, `list_last_index_of`, `list_count_eq`, `list_span_indices`,
`list_find_all_indices`. So in EVERY build an equal string built separately was not found
(`dict_has_value({"a": "x" + "y"}, n + "y")` gave 0), and with tags on an int of 2^62 or more
(boxed, gap 3) was not found either; `dict_key_of_value` then returned 0 as a key and the program
segfaulted. They now call `nova_rt_eq`, the function `==`, `contains` and `index_of` already use, so
the searches agree with `==` (an int also matches an equal float, as `==` does). The list ones
already deopt to uniform storage on entry, so `nova_rt_eq` sees uniform values on both sides.

**Evidence for the runtime part.** Sweep of the 53 quick-tier programs that use the ten searches,
old vs new runtime, programs run with tags off too: tags off 51 same output, 2 changed (the new
golden, now passing, and `_f31_scalar_det`, which prints different output from run to run on
either runtime: four runs alternated between two outputs); tags on SAMEOUT 52, FIXED 1. The golden
grew to 27 checks: the old runtime fails 5 with tags off and segfaults with tags on; the new one
passes in both memory modes at -O0 and -O2 and is clean under ASan and UBSan with tags on.

**Effect on speed, memory and safety (runtime part).** These are linear searches; each comparison
now costs a call to `nova_rt_eq` (a few compares for ints, a string compare for strings) instead of
one instruction. Memory: none. Safety: equal values are found in every build.

### 8.24 Struct int fields read through JSON, and four missed type-variable positions (Phase 1, 2026-12-14)

**Found by** the 1.3 census probe: with tags on, `to_json(Item(7, 2.5))` printed `{"id":3,...}`.
`str(p)`, `p.id`, `field_get` and a dict or list read of the same 7 were all right.

**Two causes, both fixed.**

1. *Call edge.* The derived `<Type>__to_json` renders an int field as `json_stringify(self.id)`.
   `json_stringify` is registered with a bare type variable (`T`), and §8.23's reading of the 90
   bare type-variable positions had wrongly counted it as specialized per call site. So the raw
   field value reached a runtime function that serializes uniform values, and 7 read as 3. Rather
   than read bodies again, every bare type-variable builtin was then called with a proven odd int
   (and a 2^62+1 big int) in both tag modes: 28 positions, four wrong. `json_stringify`,
   `json_stringify_pretty`, `copy` (`nova_rt_deep_copy` gave its operand back decoded: `copy(7) + 1`
   was 4) and the default of `get(dict, key, default)` (`nova_rt_dict_get_default`). All four join
   `ir_builtin_tvar_param`. The results come back through the existing generic egress, so
   `copy(7) + 1` is 8.
2. *Runtime struct reader.* A struct that reaches the JSON writer through `any` is rendered from
   its registered field metadata. Bool and float fields were already read by their declared type;
   an int field went through the uniform path, so the pretty writer printed 3 for a raw 7 (the
   compact writer reaches the derived method first). Both writers now share
   `json_write_raw_field`, which writes a declared `int`, `float` or `bool` slot by its type and
   leaves a slot that holds a box to the uniform path. It replaces two copies of the bool and float
   code.

**Evidence.** The golden `c01_tvar_param_golden.nova` grew from 27 to 35 checks. Old compiler and
old runtime with tags on: 7 of the 8 new checks fail. New compiler, old runtime: only the pretty
writer through `any` fails. New compiler and runtime: all 35 pass in both modes at -O0 and -O2, and
the tags-on build is clean under ASan and UBSan. With tags off the IR of the derived methods and
every call site is unchanged (the new list is consulted only inside the gated row). Sweep of the 592
nearby programs (quick tier plus every program using JSON, `copy`, `get` with a default or a Result
accessor), old build vs new, programs run with tags off too: tags off same output everywhere except
four that print something different on every run (a random CSRF nonce, a clock seed, and the stack
addresses of two orphan KATs that fail in both builds, `_kat_ip_filter` and `_kat_ring_buffer`,
bugs in their Forge modules); tags on SAMEOUT 560, FIXED 9 (`auto_json_test`, `auto_reflect_test`,
`rtti_json_test`, `structser_test`, `json_list_test`, `_kat_redact`, `forge_coerce_test`,
`forge_typed_dispatch_test` and the golden), none worse. Fixpoint d1b1817d0d45a1c7.

**Effect on speed, memory and safety.** Gate off: same IR; the JSON writer does one string compare
more per int field when a struct is serialized through `any` (it already compared for bool and
float). Gate on: one inlined tag per int argument at the four new positions. Memory: none. Safety:
removes silent wrong numbers from JSON output, which is what web and API code hands to other
systems.

**Feeds and limits later phases.** Phase 2 (monomorphization) can delete most of these lists: once
`json_stringify` and `copy` are specialized per type, an int argument never meets a uniform reader.
Until then the empirical probe (every bare type-variable position, odd int, both modes) is the check
to rerun whenever a builtin with a type-variable parameter is added. Phase 3.4 (overflow) and
Phase 4 (exact RC) are not affected: no arithmetic or ownership changes here.

### 8.25 The `else` default, and fields read through an optional chain (Phase 1, 2026-12-14)

**Found by** the 1.3 census: with tags on, `_kat_else_fallback` and `_opt_chain_test` printed wrong
numbers. `bump(ctr) else 43` gave 21, `unwrap_or(r, 45)` gave 22, and `find_user(1)?.age ?? -1`
gave 15 for an age of 31. Tags off was right in every case.

**Two causes, both fixed.**

1. *`else` / `unwrap_or` default.* `x else d` lowers to `unwrap_or(x, d)`, registered as
   `(Result<RT, RE>, RT) -> RT`. The default sits in a bare type-variable slot that the runtime
   returns as a uniform value, but it was missing from `ir_builtin_tvar_param`, so a proven int
   went in raw. The §8.24 probe did not catch it because the default is read only on the error
   path. `nova_rt_unwrap_or` joins the index-1 list.
2. *Field read through an untyped receiver.* When the receiver's struct type is not known at
   compile time (the `?.` desugar binds the unwrapped value to a fresh name with no struct type),
   the 3.6 guard already checks at run time that the receiver is one of the types declaring the
   field. But the read was still typed `any`, so a raw int field went on to `some(...)` untagged.
   Past the guard the receiver is one of those owners, so when every owner declares the field with
   the same scalar type (`int`, `float`, `string`) the read now has that type, exactly as the typed
   path does. When the owners disagree it stays `any`. The scalar mapping is now one function,
   `ir_type_of_field_decl`, shared with the typed path instead of written twice.

**Evidence.** The golden grew from 35 to 40 checks (`else` default, `unwrap_or` default, an
optional-chain int field, the missing case, and arithmetic on the chained field). Old compiler,
tags on: 4 of the 5 fail (21, 22, 15, 16). New compiler: 40/40 in both modes at -O0 and -O2,
in the second memory mode, and clean under ASan and UBSan with tags on. Sweep of the 79 nearby
programs (quick tier plus every program using `?.`, `??`, `unwrap_or` or `else`), old vs new,
programs run with tags off too: tags off same output everywhere; tags on SAMEOUT 73, FIXED 4
(`_kat_else_fallback`, `_opt_chain_test`, `typed_result_test`, the golden), none worse.
Fixpoint 8b000285cf3ace40.

**Effect on speed, memory and safety.** Gate off: the `unwrap_or` row is consulted only inside the
gated tagging row, so its IR is unchanged. A field read through an untyped receiver whose owners
agree now carries `int`, `float` or `string`, so later arithmetic and printing use the direct path
instead of the uniform one: the same or faster, never slower. A float field read this way no longer
reaches `str()` or arithmetic as raw bits. Gate on: one inlined tag per default. Memory: none.
Safety: removes silent wrong numbers from the two most common "value or fallback" idioms.

**Feeds and limits later phases.** Phase 2 (monomorphization) makes `unwrap_or` per type, so its
row in the list goes away. The field typing is the same fact Phase 2 needs anyway (the receiver's
possible types); Phase 3 exhaustive ADTs can then type the `?.` binding directly and skip the
guard. Phase 3.4 (overflow) and Phase 4 (exact RC) are unaffected: a `string` field read is still
a borrowed read, as on the typed path.

### 8.26 A crashed process reported "clean exit" to its monitor (Phase 1, 2026-12-14)

**Found by** the 1.3 census: `deep_copy_depth_test` passed with tags off and failed with tags on
("50000-deep deep_copy must be a contained crash, got 0"). The deep copy did panic as designed;
the wrong part was the report. `receive(monitor(p))` gave 0 for a process that crashed.

**Cause.** A channel carries uniform values: NOVA code tags an int it sends, and `receive` reads
the slot as uniform. The runtime itself writes the exit status (0 clean, 1 crash) into monitor
channels at six places: the green-task notify loop, both OS-thread notify loops, the "already
finished or stale" answer in `monitor()` for a green task, and the same answer for an OS process
on both platforms. All six sent the raw number, so with tags on a crash's 1 decoded as 0. That is
the worst kind of wrong for supervision code: a crash looks like success and nothing restarts it.
All six now go through `nova_int_to_uniform`, the same helper every other runtime producer of a
uniform int uses (identity with tags off).

**Evidence.** `c01_runtime_producer_golden` grew from 16 to 18 checks (a crash reports 1, a clean
exit reports 0). Old runtime, tags on: the crash check fails with 0. New runtime: 18/18 in both
modes and in the second memory mode. Sweep of the 353 programs using `spawn`, `monitor` or channels,
old runtime vs new: tags off same output everywhere; tags on FIXED 14 (`crash_isolation_test`,
`deep_copy_depth_test`, `exit_reason_test`, `green_monitor_test`, `green_supervisor_test`,
`supcrash_test`, `overflow_recovery_test`, `linkx2`, `spawn_assign_body_test`,
`_n1_stale_pid_test`, `forge_nursery_test`, `forge_otp_sweep_test`, `forge_sup_one_for_one_test`,
`forge_task_test`), none worse. Four flagged as noisy were checked by hand: three print the same
on both runtimes; `forge_recover_test` used to hang with tags on (its crash read as a clean exit,
so it waited for a reply that never came) and now runs to a separate tags-on fault in Forge's
concurrent serve path (a good request gets 401), tracked under 1.3.
`check_ir_attrs.py`: 0 problems.

**Effect on speed, memory and safety.** Gate off: no change (the helper is the identity). Gate on:
one shift and or per monitor notification, which happens once per process exit. Memory: none.
Safety: supervisors (Erlang-style restart on crash) now see crashes; before, with tags on, every
crash read as a normal exit.

**Feeds and limits later phases.** Phase 5 (concurrency at N>1) builds supervision trees on
`monitor`; this is a precondition for any restart policy to be right. A general rule follows for
the runtime audit: every runtime write into a channel, list, dict or `any` return must be uniform.
A grep for `channel_send(` and `channel_enqueue(` in the runtime now shows only user values (already
uniform) and these six.

### 8.27 A computed float with its low bit set read as a tagged int (Phase 1, 2026-12-14)

**Found by** the 1.3 census (all 4,481 programs, tags off vs tags on): the largest group of the 379
programs whose output differs. `_harmonic_test` printed a geometric mean of 3.0 as 1.86e-154, and
the same shape showed up in distance, physics, finance and matrix tests as tiny numbers, inf or nan.
This is the open item "a raw float with its low bit set is read as a tagged int" listed under
§8.22, which blocks the gate flip (roadmap 1.8).

**Cause.** A `-> float` function's result can sit in a uniform (`any`) register in the caller.
When that value is then passed to a `float` parameter, stored into a `float` field or reloaded from
a float slot, the compiler inserts `nova_rt_unbox`, which accepts either a raw double or a box. With
tags on, `nova_rt_unbox` first decodes any odd value as a tagged int (`handle >> 1`). A raw IEEE
double has its low bit set about half the time once it is computed (3.0000000000000004 is
0x4008000000000001), so half of all computed floats were halved in their bits and became garbage.

**Fix.** A new runtime entry `nova_rt_unbox_float` is `nova_rt_unbox` without the tag decode: it
still unwraps a float box and passes a raw double through. The compiler uses it at every place
whose destination is a float: the argument normaliser before a float parameter, a float field in
a struct literal, a float field store, the float slot load (`ire_float_load`), an FFI `double`
argument, and an FFI callback's `double`/`float` return. A float destination never legitimately
receives a tagged int (an int headed for a float goes through `nova_rt_int_to_float` first), so
dropping the decode there is exact. `nova_rt_unbox` keeps the decode for the readers that can see
either kind (`to_f64`, `list_get_f`, `format`). The new entry is declared `readonly` like
`nova_rt_unbox` and listed in `tools/ir_attrs_debt.txt` for the same reason.

**Evidence.** New `c01_float_slot_golden` (7 checks, every value built to be odd). Old compiler,
tags on: 3 fail (float result to float parameter, the same result in arithmetic, a float slot
reloaded in a loop), e.g. 1.86e-154 for 3.0. New compiler and runtime: 7/7 tags off and on, at
-O0 and -O2, and in the second memory mode; under ASan+UBSan only the 264 bytes of process-lifetime
runtime allocations that every program shows. Census rerun of the 379 differing programs, old build
vs new: 141 now print the same with tags on as off (`_harmonic_test`, `_orf_test`, the `_dist_*`,
physics, finance and matrix groups among them); 3 looked worse but each varies from run to run with
tags off too (`_n1_stale_pid_test`, `fiber_test`, `mt_select_test`); 187 still differ, 45 of those
vary run to run with tags off (timing and benchmark output). None of the remaining first
differences is a float value. `check_ir_attrs.py`: 0 problems. Fixpoint 5c8a3bb794f2e8aa.

**Effect on speed, memory and safety.** Gate off: identical behaviour (the decode branch is dead
there), and one fewer compare per float unbox once tags are on. Memory: none. Safety: float results
are exact again with tags on; before, about half of computed floats were silently wrong.

**Feeds and limits later phases.** This clears the float blocker for 1.8 (flip the gate). Phase 2
(float arrays and non-scalar speed) wants floats raw end to end; this keeps the box-tolerant path
correct meanwhile, and every site that can prove its source is a raw double still skips the call
entirely (`ir_reg_is_raw_double`). Remaining tags-on differences after this are ints read back from
containers (1.3), method dispatch (`no implementation of method`) and a Forge 401, tracked under 1.3.

### 8.28 A plain number beside a shared value in a compare or min/max (Phase 1, 2026-12-14)

**Found by** the 1.3 census rerun after §8.27: the next largest group of tags-on differences was
in numeric tests that compare a computed value against a bound (`_circle_test`, the `_poly*`,
`_mat*` and `_stat_*` tests, Forge's Kalman filter and the tensor tests), and in std chunk and
partition helpers whose second and later chunks came back empty (`_it_chunk_test`, `_kat_collect`).

**Cause.** Two edges where a typed number meets a shared (`any`) value were not covered.
1. A dynamic compare (`got >= lo`, `got` shared, `lo` a typed float) goes to `nova_rt_cmp`, which
   with tags on reads an odd raw operand as a tagged int. A computed float bound has its low bit
   set about half the time, so the compare used a wrong number. The int side was already tagged
   (§8.22); the float side was passed raw.
2. `min`/`max` of a shared value and a typed int (`min(i * n + n, len(xs))` in std chunk) return
   whichever argument wins, so the result is uniform. The raw int argument was not tagged, so the
   runtime compared a tagged 13 against a raw 7 and the "smaller" value was wrong.

**Fix.** In the compare, a float register beside a shared operand is boxed with
`nova_rt_box_float` (new helper `ir_box_float_call`), the same rule a float argument follows when
it widens into an `any` parameter. In the call edge, an int argument to `nova_rt_min`/`nova_rt_max`
whose result register is `any` is tagged. Both-int min/max stays typed int and raw, and a float box
passed to `nova_rt_box_float` comes back unchanged, so neither change touches code that was already
right. Both edges are gated on `nova_emit_tags_active()`.

**Evidence.** New `c01_uniform_compare_golden` (9 checks). Old compiler, tags on: 5 fail. New: 9/9
tags off and on, at -O0 and -O2, in the second memory mode, and under ASan+UBSan (only the 264 bytes
of process-lifetime runtime allocations). Census rerun: the compare box makes 35 more programs print
the same with tags on as off, the min/max tag 14 more, none worse. Regression sweep (quick tier plus
every program using min/max or a float literal, 1,359 programs) against the §8.27 build: tags off
identical in both memory modes, tags on 33 fixed and none worse. Fixpoint a678a1340147d71c for this
fix alone, de22cd3ef5687ffa together with §8.29 (one commit).

**Effect on speed, memory and safety.** Gate off: unchanged. Tags on: one box per dynamic compare
that mixes a typed float with a shared value, and one tag per int argument of a dynamic min/max;
typed compares and typed min/max are untouched. Memory: a short-lived float box per such compare.
Safety: these compares and min/max results are exact again with tags on.

**Feeds and limits later phases.** Clears two more blockers for 1.8. Phase 2 (typed float arrays)
removes most shared floats at the source, which makes the box here rarer; until then it is the
correct path. The remaining census groups are listed under 1.3 in EXECUTION_STATE.

### 8.29 `~x` had no type rule, so an imported checksum came back halved (Phase 1, 2026-12-14)

**Found by** the census rerun after §8.28: `_inetchecksum_test`, `_ipv4hdr_test` and
`_pseudohdr_test` printed half the right checksum with tags on (32767 for 65535), and
`_unaryfold_test` printed a wrong `~` of a list element.

**Cause.** The `bitnot` instruction had no rule in the IR type inference, so `(~acc) & 0xFFFF`
stayed untyped, and the `&` after it as well. Inside one file this was hidden: the type checker's
return type for the function (int) seeds the IR. An IMPORTED function's return type comes from the
IR alone, so `inet_checksum`'s came out untyped. The caller then read the call as a shared value and
decoded it as a tagged int (`>> 1`), while the callee returned it raw. Separately, `~` on a shared
value (a list element) ran `xor -1` on the tagged bits, which clears the tag: `~5` came out -12.

**Fix.** `~int` is int (a sized operand is excluded, as for the other bitwise ops), so the result
and everything after it are typed again in both modes. With tags on, `~` joins the bitwise ops that
decode a shared operand before the raw `xor -1`.

**Evidence.** New `c01_bitnot_golden` (6 checks: two imported std checksum calls, `~` of a shared
element and a shared parameter, a masked `~` of a typed int, and that result stored in a dict). Old
compiler, tags on: 3 fail. New: 6/6 tags off and on, at -O0, -O1 and -O2, in the second memory mode,
and under ASan+UBSan (baseline only). Census rerun of the 138 programs still differing after §8.28:
13 now match (the three checksum tests, `_unaryfold_test`, `_kat_crypto_ext`, `_kat_inetproto`,
Forge's sha512, ed25519, x509, chain and TLS tests, `kat_png_encode`, `demo_edge_test`), none worse;
every gate-off difference in that rerun is a timing, address or random value. Fixpoint
de22cd3ef5687ffa.

**Effect on speed, memory and safety.** Gate off: `~` results are now typed int, so code after them
uses plain integer ops instead of the generic runtime helpers (faster, and it removes an
address-range guess on an int). Tags on: one decode per `~` of a shared value. Memory: none. Safety:
checksums, hashes and crypto that use `~` are exact with tags on.

**Feeds and limits later phases.** One more 1.8 blocker cleared. A sized `~` (u8, u16) still uses a
full-width `xor -1`; whether it wraps at the width is checked with the u8/u16 conversion group
(`_kat_l7_annwidth`, `_l7_conv_test`) under 1.3.

### 8.30 `abs` of a proven int decoded it as a tag (Phase 1, 2026-12-14)

**Found by** `_absfloat_test` in the census: with tags on, `abs(0 - 5)` printed 7.

**Cause.** `nova_rt_abs` is the generic `T -> T` builtin: it reads its argument as a shared value.
With tags on it decodes an odd word as a tagged int, so a raw int from a typed register was halved
or shifted (-5 is odd: read as tag, decoded, then the raw result came back).

**Fix.** When the IR proves the argument is a plain int (typed `int`, no width), the call is
rewritten to a new `nova_rt_abs_i(int64)`, declared `readnone`, typed int. It negates through
`uint64_t`, so `abs(INT64_MIN)` wraps to itself instead of being undefined, which matches the
wrap-on-overflow rule for all NOVA ints. Every other argument (a float, a shared value) keeps the
generic builtin, which reads it correctly.

**Evidence.** New `c01_abs_golden` (6 checks: a negative literal, a positive one, a loop sum of a
typed `dist`, a shared list element, a float, and a typed result stored in a dict). Old compiler,
tags on: 3 fail (7 for 5, 14 for 10, 9 for 7). New: 6/6 tags off and on, at -O0 and -O2, in the
second memory mode and under ASan+UBSan (baseline only). `_absfloat_test` passes.

**Effect on speed, memory and safety.** Faster in both modes: a typed `abs` is now one inlined
branch-free helper with no shared-value checks, and LLVM can fold it (`readnone`). Memory: none.
Safety: `abs` of the most negative int is defined.

**Feeds and limits later phases.** The same pattern (a typed fast form beside the generic one) is
how the other `T -> T` numeric builtins should be handled if the census finds them; none other has
shown up so far. 2.x number work can lean on `abs` being a plain int op.

### 8.31 `call_by_name` passed and returned values in the wrong form (Phase 1, 2026-12-14)

**Found by** `call_by_name_test` in the census: `call_by_name("add", [3, 4])` gave 5 with tags on.

**Cause.** The runtime unboxed every list element and called the function, then handed back what
it returned. With tags on, an int element is tagged in a shared list, and the callee may read its
parameter raw (a declared `int`) or shared (an untyped one); unboxing gave neither for a tagged
value. The result was returned raw, but the caller of `call_by_name` reads it as a shared value, so
an odd int was decoded. With tags off, a `-> bool` function's 0/1 printed as 1/0 numbers and a
`-> float` result printed as its bits, because the caller had no way to know what it got back.

**Fix.** Each registered function now carries a small ABI word, computed by the compiler from the
same facts the direct call edge uses (`ir_byname_abi`): two bits per parameter (with tags on: 1 =
read raw, so decode; 2 = read shared, so pass as is; 0 = unbox) and two bits for the return kind
(int, bool, float). `nova_rt_register_fn` takes the word as a fourth argument. The runtime reads each
argument with `nova_list_uniform_at` and converts it by its code (`nova_byname_arg`), and converts
the result to a shared value (`nova_byname_result`: tag an int with tags on, box a raw bool, box a
float). Tags off, arguments are unboxed as before. A function with more than 16 parameters keeps the
old unbox for the rest (call_by_name allows 8).

**Evidence.** New `c01_byname_golden` (8 checks: int params declared and untyped, a typed callee
mixed with a direct call, a no-argument call, bool and float results, a string-and-int callee, and
a result used in arithmetic). Old compiler: tags on 5 fail, tags off 2 fail (the bool and the
float). New: 8/8 both modes, -O0 and -O2, second memory mode, ASan+UBSan baseline only.
`call_by_name_test` passes in both modes.

**Effect on speed, memory and safety.** One shift and switch per argument and one for the result on
a by-name call, which already does a name lookup; direct calls are unchanged. Memory: 8 bytes per
registered function; a bool or float result is now a box. Safety: by-name calls (RPC handlers,
`remote_spawn`, plugin tables) get the value the function returned, in both modes.

**Feeds and limits later phases.** `remote_spawn` and Phase 4 distribution dispatch by name, so they
inherit the right argument and result forms. The ABI word is the start of a per-function calling
signature in the binary; Phase 5's dynamic loading can reuse it.

### 8.32 List and dict builtins read tagged elements as raw ints (Phase 1, 2026-12-14)

**Found by** `_kat_batch25_26` (`dict_to_query_string` gave `a=3&b=5`) and `_kat_batch27_28`
(`list_group_by_mod`) in the census, and `list_to_string_join` printing "3-5-7" for [1, 2, 3].

**Cause.** These builtins make the list's storage uniform on entry (§8.6) and then read
`l->data[i]` as an int, which with tags on is `2n + 1`. `join` printed it, `group_by_mod` and
`partition_even_odd` took its remainder (every element looked odd), `chunk_by_sum` added it, and
`dict_to_query_string` printed a dict value the same way. The threshold builtins (`count_where_gt`,
`count_where_lt`, `indices_where_gt`, `chunk_by_sum`) get their bound tagged by the compiler
(`ir_builtin_int_param_read_uniform`), which kept a plain compare right but not a sum.

**Fix.** Each of the eight readers now reads an element with `nova_list_int_at` (raw for a kind-1
int list, decoded otherwise), and the four bounds and the query-string value are decoded with
`nova_uniform_to_int`, which is the identity with tags off. Builtins that only compare two elements
of the same list (min, max, sort, is_sorted, argmax) are left alone: tagging keeps the order.

**Evidence.** New `c01_list_int_builtin_golden` (8 checks, one per builtin). Old runtime, tags on:
5 fail. New: 8/8 both modes, -O0 and -O2, second memory mode, ASan+UBSan baseline only.
`_kat_batch25_26` and `_kat_batch27_28` pass both modes. Sweeps against §8.29 (quick tier plus
programs that use these builtins, `abs`, `min`, `max` or `call_by_name`; 548 + 58 programs): tags on
35 fixed, none worse; tags off identical except timings, crash addresses, and `c01_byname_golden`'s
now-right bool and float. The four bootstrap seeds are regenerated for the four-argument
`nova_rt_register_fn`; the Linux seed rebuilds to the same fixpoint.

**Effect on speed, memory and safety.** One branch per element read (the kind check in
`nova_list_int_at`), cheaper than the box read it replaces for a deopted list. Memory: none.
Safety: these builtins return the right numbers with tags on.

**Feeds and limits later phases.** The remaining runtime readers of `l->data[i]` as an int should go
through the same helper; the census will show any that matter. Phase 2's typed int lists (2.x) skip
the deopt for kind-1 lists, and `nova_list_int_at` already reads those raw.

### 8.33 Imported functions whose returns differ in kind (Phase 1, 2026-12-14)

**Found by** the census: `_defaultdict_test` ("" != "" with tags on), `_siphash_test` (wrong
hash) and `_ternarytree_test` (a prefix search lost a key). Each passed with the module pasted
into the test file and failed when imported.

**Cause.** In one file the type checker's return type seeds the IR. An imported function's return
kind comes from the IR fixpoint alone (`ir_return_type_of`), which takes the FIRST return's kind
(a full join was tried long ago and reverted, see the note there). With tags on that splits one
value into two forms:
- `return 0` first, then `return ""`, `[]` or `{}` (defaultdict's `_dd_default`): typed int, so
  `dd_get` tagged the string pointer it got back.
- `return x` first, with x a shared value, then a typed int (siphash's `_sip_rotl64`): the verdict
  "any" was not stored (frt had no entry and the update skipped an "any" over a default "any"),
  so the return edge left the int raw while every caller read the call as a shared value.
- `return [0, 0]` first, an int list, then `return [nd["eq"], nd["end"]]`, a shared list
  (ternarytree's `_tst_prefix_node`): typed intlist, so the caller read the dict in slot 0 with
  the raw int reader and tagged it.

**Fix** (tags on only; tags off gives the same answers as before). A first int return beside a
later pointer return (string, list, dict, struct) is uniform; a first shared return beside a later
int return is uniform; a first typed list beside a later different list kind is a plain `list`.
"Uniform" now also sets frt to "any" when frt had no entry, so the return edge tags the int. A
first int beside a later dynamic or float return keeps its old answer, so the float fixpoint the
old note warns about is not touched.

**Evidence.** New `c01_mixed_return_golden` (6 checks through the three std modules). Old compiler,
tags on: 3 fail. New: 6/6 tags off and on, -O0 and -O2. The three census programs pass. Sweep of the
1,787 quick-tier programs that import a module: tags off the emitted IR is identical for every one;
tags on 2 fixed, none worse. Fixpoint 7b9fb4b17912687a.

**Effect on speed, memory and safety.** Only functions with returns of two kinds change, and they
now return one form: a tag on the int path, or a generic list read in place of the raw int read.
Memory: none. Safety: no tagged pointers or raw ints read as tags across an import.

**Feeds and limits later phases.** This is the import-side half of the "absent frt" gap noted in
§8.29. A typed return join at the TI level for imported functions (so the IR starts from the
declared or inferred type, as in one file) would retire the first-return rule; that belongs with
the 3.x module work.

### 8.34 The dynamic dispatch key compared as a shared value (Phase 1, 2026-12-14)

**Found by** the census: `protocol_poly_test`, `_bench_dispatch`, `_kat_dispatch`,
`phase75_dyn_trait_test`, `protocol_builtin_dyn_test` and `trait_bounds_test` all panicked with tags
on ("no implementation of method '<name>' for this value's runtime type") and passed with tags off.

**Cause.** A method call whose receiver type is known only at run time lowers to
`nova_rt_type_hash(receiver)` followed by an `eq` against each implementing type's djb2 hash (a raw
`const_int`), or, at 8 or more implementations, a binary search that also uses `lt`. The runtime
function returns the RAW hash (struct slot 0 holds it raw too), but `ir_infer_one` had no return
kind for `nova_rt_type_hash`, so its register was typed "val". With tags on the compare of a "val"
against a raw int goes to `nova_rt_eq_int(u, n)`, which reads `u` as a uniform value: an odd raw hash
is decoded as a tag (halved), an even one is taken as a pointer. No implementation ever matched, so
the miss block's panic ran for every dynamic call, whatever the receiver (struct, builtin int, generic
bound, untyped parameter). The receiver itself was never the problem: `nova_rt_type_hash` already
answers "int" for a tagged int, and the dispatched call hands the argument over like any other call.

**Fix.** `nova_rt_type_hash` joins the list of runtime calls whose result is a raw "int" in
`ir_infer_one`. The compare is now a plain raw `icmp eq` (and the tree's `icmp slt`, which also
matches the signed order `_disp_sort_by_hash` sorted the hashes in). Not gated: the hash is raw in
both modes, so tags off gets the same raw compare in place of `nova_rt_eq` / `nova_rt_lt` calls on
two raw ints; the answers are the same.

**Evidence.** New `c01_dyn_dispatch_golden` (10 checks: 2-impl linear chain, 9-impl tree, untyped
parameter loop, float-returning method, generic trait bound, builtin int receivers (negative and
positive) beside a struct). Old compiler (rc_e81 + rt55), tags on: panics at the first check, exit 1.
New: 10/10 tags off and on, -O0, -O1 and -O2, and with NOVA_NO_FULLRC=1. All six census programs now
give the tags-off output with tags on (`_bench_dispatch` differs only in its timing line). Sweep of
208 quick-tier programs (goldens, the quick list, and every program with a trait, protocol, a
`Type__m` / `Type.m` method or "dispatch"): tags off 193 SAME, 8 OFF-SAMEOUT (the IR of the dispatch
compare changed, output identical), 6 FAILSAME (negative trait tests), 1 OFF-CHANGED
(`_bench_dispatch`, its `dispatch ns=` timing line only); tags on 6 FIXED, 189 SAMEOUT, 12 SKIP, 1
BOTHWRONG (`_bench_dispatch` again: base panicked, the new output differs from tags off only in the
timing line), none worse. Fixpoint 4b20e32065f825a2.

**Effect on speed, memory and safety.** Each dynamic dispatch step is now one inline compare instead
of a runtime call: `_bench_dispatch` (12 impls, 2.4M dispatches) tags off went from about 350-400 ms
to about 81 ms; tags on from a panic to about 30 ms. Memory: none. Safety: dynamic method calls reach
their implementation again with tags on instead of trapping.

**Feeds and limits later phases.** The runtime-call return-kind lists in `ir_infer_one` are a
hand-kept table; any raw-int runtime function missing from it is typed "val" and, with tags on, every
compare against a raw int goes through the uniform path. A declared return kind per runtime function
(one table shared with the declare emitters) would retire that class of bug.

### 8.35 Forge and HTTP: three ways an int reached a shared slot raw (Phase 1, 2026-12-14)

**Found by** the 1.3 census group "Forge web framework / HTTP": 20 programs (`forge_binary_file`,
`forge_compose`, `forge_conditional`, `forge_etag`, `forge_idempotency`, `forge_keepalive`,
`forge_pctdecode`, `forge_range`, `forge_read_timeout`, `forge_recover`, `forge_recv_security`,
`forge_redirect_query`, `forge_routing_correctness`, `forge_spawn`, `forge_static_symlink`,
`forge_static`, `forge_typed_core`, `forge_ws_routing` (all `_test`), `_exf_forge`,
`_kat_http_redirect`) printed different output with tags on. Diffing the smallest
(`forge_redirect_query_test`: "303 reason phrase" failed) and reducing each failure by hand gave
three causes, none in the Forge code itself.

**Cause 1 (§8.35): an int key in a dict literal was stored raw.** A dict stores keys as shared
values; `d[k] = v` tags a proven-int key (§8.20's dict key edge) and `k in d` / `d[k]` tag the key
they look up. A literal entry `{303: "x"}` lowers to `nova_rt_dict_set(d, key, val)` and only the
VALUE had a tagging rule (row 12), so the key went in raw: `303 in d` missed, and `keys(d)` read raw
303 as the tag of 151. Forge's `_status_table()` is such a literal, so every status line said "303"
instead of "303 See Other" and the routing and redirect checks failed.
**Fix.** `ir_tag_dict_literal_key` tags a proven-int key of a literal insert, at the call edge in
`ir_infer_block`, before `ir_infer_one` renames the call for the value's kind (`_itag`, `_fbox`,
`_bbox`), so every form gets it. A first version put the key into the builtin-parameter lists; it
missed the renamed calls (they are not in the call-site table), and the golden caught it (int, float
and bool values still failed). Gated on `nova_emit_tags_active()`.

**Cause 2 (§8.35b): an imported module's extern lost its declared return type.** The main module
records an `extern fn`'s return type in `ir_fn_returns`, which types the call's result (and seeds
`frt`, the raw-ABI record). The import path (`compile_module_ir`) had its own copy of the extern
registration without that record, so a module's `extern fn f(..) -> int` came back untyped. With
tags on the raw result was read as a shared value: Forge's `path_within` is
`unsafe nova_rt_path_within(root, path) == 1`, which compared a raw 1 (a tagged 0) and returned
false, so every static file was refused with 404 (etag, static, range, binary, symlink,
pctdecode). With tags off an imported `-> float` extern gave its raw bits as an int
(`atof("2.5") + 1.0` printed 4.6e18).
**Fix.** The two copies (about 70 lines each, identical except the missing record) are now one
function, `ir_register_extern`, called from both paths.

**Cause 3 (§8.35c): field reads whose receiver type is unknown returned a raw int.** Two paths read
a struct field when the compiler cannot type the receiver, and both hand the value on as a shared
value:
1. *By name* (`nova_rt_field_get`, `_strict`, `_abs`): a field name two types declare at different
   slots, `field_get` on an untyped value, and the address-taken-function read. The runtime boxed
   float and bool slots but returned an int slot raw, against the producer rule (§8.19).
2. *Guarded slot read* (3.6 guard, §8.25): when the declaring types disagree on the field's type,
   the read stays `any`, but the slot is raw for an int, float or bool declaration. Forge declares
   `status: int` in `Response` and `HttpResponse` and `status: string` in another type, so
   `next(req).status` in the idempotency middleware read 201 as 100 and the replay answered 100;
   `_kat_http_redirect` got `status == 200` false for a 200.
**Fix.** One runtime helper, `nova_field_slot_uniform(ft, fv)`, turns a slot into a shared value by
its declared type (float and bool boxed as before; an int tagged under the gate; a box or pointer
passed through). The by-name lookup uses it, and a new entry `nova_rt_field_read_uniform(obj, fi)`
reads slot `fi` through it. The compiler emits that entry for the guarded read when the owners
disagree and one declares a raw scalar (`ir_field_owner_has_raw_scalar`); the guard has already
proved the receiver is one of the owners, so slot 0 is its type hash and `fi` is in range, and a
stack struct works (the heap tag is not consulted). The address-taken read (3.1 POLYFIELD), which
calls `nova_rt_field_get` for a register typed by a compile-time guess, decodes the result again
when that register is typed `int`.
With tags off the int path is unchanged; the guarded read now boxes a float or bool slot, so a bool
read through disagreeing owners prints `true` instead of `1` in both modes (the old gate-off output
was wrong).

**Evidence.** Three goldens:
`c01_forge_dict_key_golden` (8 checks: status-table lookups, keys summed, int keys with int, float
and bool values, an index write meeting a literal key), `c01_forge_extern_ret_golden` (6 checks,
with helper module `_c01_extern_ret_mod`: `strlen`/`labs`/`atof` declared in the module; a compare
inside the module, odd int, arithmetic, through a dict, float, a float with its low bit set), and
`c01_forge_field_uniform_golden` (12 checks: guarded int, compare, arithmetic, string, bool and
float reads; by-name int read and compare; `field_get`; a read through a function value; a typed
read inside a function value (the POLYFIELD decode); a list element receiver).
Old build (rc_e81 + rt55), tags on: 8, 5 and 8 checks fail; tags off: 0, 1 (float) and 1 (bool)
fail. New build: all pass tags off and on, at -O0, -O1 and -O2, in NOVA_NO_FULLRC=1, and clean
under ASan+UBSan with tags on.
All 20 census programs now print the same with tags on as off, every one exiting 0.
`forge_recover_test`'s `reason=` line is a race (it reads `exit_reason` of a process that may not
have recorded it yet): it came out empty once with tags off and once with tags on across runs, so it
is noise in both modes. Sweep (quick tier plus every program importing forge or forge_http, declaring an extern, writing
an int dict key literally or using field_get: 251 programs), old build vs new: tags off SAMEOUT
226 / FAILSAME 20 with full RC and 227 / 20 without; the OFF-CHANGED ones are the two goldens (the
float extern and the bool read, wrong before), `forge_csrf_test` (a random CSRF nonce in its output),
`forge_recover_test` (the race above) and `_f31_scalar_det` and `_mn_churn` (vary from run to run on
the old build too: `_mn_churn` printed 2 and then 3 task slots). Tags on: SAMEOUT 170, FIXED 27 (the
20 census programs, the three goldens, `rtti_any_test`, `_f31_polyfield_known_gap`,
`_forge_wasm_demo`, `_residual_leak_probe`, `demo_frameworks_v2_test`), BOTHWRONG 2 (`forge_csrf_test`
and `forge_recover_test`, the nonce and the race), SKIP 52, none worse. The tool printed SWEEP FAIL
only for those explained gate-off changes. `check_ir_attrs.py`: 0 problems.
Fixpoint d226f52fe3b1f036.

**Effect on speed, memory and safety.** Gate off: the dict key change is gated (same IR); the
extern change types an imported extern's result as its declaration says (direct integer ops instead
of the generic ones: faster); the guarded read through disagreeing owners with a scalar owner is now
a call (one metadata lookup) instead of an inline load, only for that rare read; the by-name read
does one more string compare per int field. Tags on: one inlined tag per int literal key, one tag
per by-name or guarded int read. Memory: a box per float or bool read through disagreeing owners
(as the by-name path already did). Safety: status codes, byte counts and file checks in web code
are exact with tags on; an imported float extern is exact in both modes.

**Feeds and limits later phases.** Phase 2 (monomorphization) removes most unknown receivers, and
with them both runtime reads. Phase 3 exhaustive ADTs can type `Ok(resp)` bindings directly, so
`resp.status` takes the typed path. Phase 4 (exact RC) is unaffected: a field read is still
borrowed. Found and not fixed: (a) two modules that both declare the same `extern fn` produce two
definitions of `nova_ffi_<name>` and the link fails (both modes); (b) the type checker gives a dict
literal with int keys the key type `string`, so `let c = {1: "u"}; c[1] = "t"` is rejected with
E1000 (both modes; the goldens go through `-> dict` returns to avoid it).

### 8.36 "expected 0 but got 0": a raw 0 beside a known int in assert_eq, an extern's sized int return, and a yielded int (Phase 1, 2026-12-14)

**Found by** the census: `index_soundness_test`, `router`, `phase14_stabilize_test` and
`ffi_dedupe_test` failed an `assert_eq` with tags on that printed two equal values ("expected 0 but
got 0"), and `_lazy_gen_probe` printed halved Fibonacci numbers (55 as 27). Tags off all five pass.

**Cause.** Three edges, each a value that reached a compare in a form the compare did not expect.
1. `assert_eq(u, n)` / `assert_ne(u, n)`, with `n` a typed int or bool (a literal, a `null`, a
   `false` register) and `u` a raw 0: none, a missing key (`d["nope"]`), an index into a
   non-container (`json_decode("5")["type"]`), a function's `null` read back from a dict, a unit
   result. Gate off a raw 0 is the int 0, so these are equal. `assert_eq` is a generic
   `(any, any)` builtin, so the call edge tagged `n`, and `nova_rt_eq` was asked raw 0 against
   tagged 0. It answers unequal on purpose (§8.21: beside a tagged 0, a raw 0 may be a raw `false`
   and the tagged 0 a raw `true`). The `==` operator never meets this: its edge sees that `n` is
   a typed int and calls `nova_rt_eq_int` (§8.21), which reads a raw 0 as the int 0. `assert_eq`
   lost that knowledge at the call edge. The message printed equal because printing reads both forms.
   (`index_soundness_test`, `router`'s `assert_eq(m, null)`, `phase14_stabilize_test`'s unit result.)
2. An extern declared `-> i32` (or any sized int) returns the raw i64 its wrapper sign-extends, but
   the extern return seeding in frt mapped only `int`/`bool`/`float`/`string`. The call stayed
   untyped, so with tags on the caller read the raw int as a shared value: `strcmp("x", "x")`'s 0
   met a tagged 0, and `strcmp("banana", "apple")`'s 1 was decoded to 0 (`ffi_dedupe_test`).
3. `yield v` lowers to `nova_rt_gen_yield(v)`, which stores `v` in the fiber's slot, and
   `nova_rt_gen_value` hands it to the `for` variable (or `gen_collect`'s list) as a shared value.
   `gen_yield` was not in the builtin `any`-parameter list, so a typed int was stored raw and then
   decoded: 0, 1, 1, 2, 3, 5 read as 0, 0, 0, 2, 1, 2 (`_lazy_gen_probe`). A yielded float was
   already boxed (the float row does not need the list).

**Fix.** Each at the edge that loses the form, not in the generic equality.
1. In the call edge, when `nova_rt_assert_eq`/`nova_rt_assert_ne` gets one of its two arguments
   from a typed int or bool register (the edge tags it), the call becomes
   `nova_rt_assert_eq_k`/`nova_rt_assert_ne_k(actual, expected, k)`, k saying which side was the
   known int. The runtime applies `nova_rt_eq_int`'s rule: a raw 0 on the other side equals the
   known int exactly when it is 0; every other pairing is `nova_rt_eq`. Making `nova_rt_eq` itself
   accept raw 0 as tagged 0 was rejected: that is the pairing §8.21 removed, and it is still wrong
   where raw bools remain in shared slots (`some(true)`, `ok(true)`, §8.22 open list). The
   pass/fail reporting moved into two static helpers shared by the plain and `_k` entry points.
   Emitted only with `NOVA_EMIT_TAGS=1`; the declares are in the gated block.
2. An extern whose declared return is a sized int name (`_is_sized_int_name`, plus `int32`) is
   seeded `int` in frt under both spellings, like `-> int`. This applies in both modes (the typing
   is the extern ABI, not a tag rule), as `-> int` externs already are.
3. `nova_rt_gen_yield` joins the gen family in `ir_builtin_any_param` at position 0, so the call
   edge tags a typed int or bool yield (gated, as every row of that list is).

**Evidence.** New `c01_eq_repr_golden` (14 checks: missing key against 0 both ways and against
`null`, an index into a non-container, a stored 0, two negative controls (a raw 0 against 5, and
`assert_ne` of equal values), a `false` register against a missing key, an extern `-> i32` equal
and sign, three yielded-int checks (list, compare and break, loop sum) and a yielded float). Old
compiler and runtime (rc_e81 + rt55), tags on: 11 fail; tags off 14/14. New: 14/14 tags off and on,
at -O0 and -O2, and with `NOVA_NO_FULLRC=1`. The five census programs now print the same with tags
on as off; their tags-off output is unchanged. `check_ir_attrs`: 0 problems. Sweep against the §8.33 build (quick tier plus every program using
`assert_eq`, `assert_ne`, `yield` or `extern fn`; 409 of 409 attempted): tags off same output on
406 (default memory mode) and 405 (second mode), 2 failing the same in both builds, and the
OFF-CHANGED ones are timings (`phase9_devx_test`'s profiler nanoseconds, `fiber_test`'s ns/switch;
its IR is identical); tags on 8 fixed (the five census programs, `lazy_gen_test`, `yield_test` and
the golden), none worse; `_f31_scalar_det` varies run to run in both builds (§8.22 open list);
`phase75_ffi_test` is wrong in both but one assert better (the other two are the `ptr_read` raw
return on the §8.22 open list).
Fixpoint f5565b2ba4df6fd7.

**Effect on speed, memory and safety.** Gate off: an extern returning a sized int is now typed int,
so code after it uses plain integer ops instead of the generic helpers (one fewer address-range
guess); nothing else changes. Tags on: one constant argument per `assert_eq`/`assert_ne` that has a
typed side, one tag per yielded int. Memory: none. Safety: test assertions and generator values
answer as they do gate off; FFI sized-int results are no longer decoded as tags.

**Feeds and limits later phases.** Other builtins that compare a tagged needle against stored
shared values (`contains`, `index_of`, `assert_contains`) can in principle meet a raw 0 element
against a tagged 0 the same way; none showed up in the census, so they are left as they are. The `-> unit` builtins are
called as `i64` and their "result" is whatever the C function left in the return register
(`deprecated_warn` in `phase14_stabilize_test` happens to leave 0); that is separate from tags and
not fixed here. Phase 2's sized ints should carry the extern's width (`-> u8` is read as a full i64
by `ffi_llvm_type`, which leaves the upper bits unspecified); this section only types it.

### 8.37 Floats that reach a shared slot without a box (Phase 1, 2026-12-14)

**Found by** the census: `_vm_probe` (`ret_any_float` printed 4614253070214989087 tags off and
2307126535107494543 tags on, for 3.14), `struct_advanced_test` (a `Float` field, same numbers),
`track7_collections_lib_test` ("expected 3 but got 3.45845952088873e-323", an int's bit pattern
read as a double), `ai_infer_test` and `ai_model_test` (every `tensor_get` gave 0 with tags on).
All but the tensor case were wrong with tags off as well; tags off only hid them better (an even
float pattern prints the same wrong integer in both modes, and an int read as a double compares
equal bit for bit).

**Cause.** A float in a uniform slot is a box (decision T). Five edges let a raw float, or an int
read as one, cross into or out of a uniform slot without the box:
1. **Return edge.** A function whose callers read its result as uniform (declared `-> any`, mixed
   returns, or no `frt` entry) returned a raw float register. The return-edge coercion only
   covered ints and bools, and only with tags on.
2. **Struct field write.** A float stored into a field that `field_get` reads uniform (declared
   `any`, or a type parameter such as `v: T`) went in raw, in a struct literal and in `obj.x = v`.
3. **Capitalised field types.** A field declared `x: Float` (or `Int`, `String`, `Bool`) is a
   float to the type checker and to the variant-payload binder (`Circle(r) => ...` read the slot
   raw), but the IR's field-kind map, `ir_type_of_field_decl` and the runtime struct metadata
   only knew the lower-case names, so `c.radius`, `str(c)` and `to_json(c)` read the raw double as
   a shared value (`struct_advanced_test`, `enum_test`).
4. **Float-list loop versioning (S4.2).** The pass clones a loop over an escaped list `xs` as
   `if list_is_kind2(xs): <clone with xs a typed float list> else: <original>`. A `return xs[i]`
   inside the clone is a raw float, and the return-type analysis takes the first return it
   meets, the clone's. `counter_count(c, item) -> int` (c a dict, `return c[item]` in the loop)
   got return kind float, and every caller read the int as a double.
5. **Tensor builtins.** `nova_tensor_flat_index` read the index list's slots raw; the list is
   deopted to uniform storage on entry, so with tags on every index was doubled, out of range,
   and the read returned 0. Separately, `tensor_get`, `tensor_sum`, `list_sum_float`,
   `list_average`, `list_product_float`, `math_round_to` and `ptr_read_f64/f32` return raw double
   bits but were not in the compiler's raw-double builtin list, so their results were untyped and
   `str()` printed the bits as an int (and, tags on, decoded an odd pattern as a tagged int).

**Fix.**
1. The return edge boxes a float register (`nova_rt_box_float`, which leaves a box unchanged)
   when `frt` is `any`/`val` or absent. This one row runs in both modes; `@cur_fn@` is now set in
   both modes and the int/bool rows test `nova_emit_tags_active()` themselves. `@export`/`@cdecl`
   functions are still skipped.
2. `make_struct` and `field_set` box a float register bound for an `a` or `.` field, in both
   modes (the existing rows already unbox into `f` fields and tag ints into `a`/`.` fields).
3. New `ir_field_decl_norm` maps `Float`/`Int`/`String`/`Bool` to the lower-case name where the
   field kinds are recorded: `ir_field_types` (main file and imports), the `@sfkinds@` map and the
   type string registered with the runtime. `ir_sdefs` keeps the source spelling, which
   `ire_field_is_managed` and the FFI layout already read in both cases. A `Float` field is now
   raw everywhere, as `float` is.
4. `s4_versioning` does not version a loop that returns a value computed from `xs`
   (`s4_returns_from`: xs plus every variable assigned from it, to a fixpoint; values reach a
   return only through assignments). Loops whose returns do not use xs (`return i`) still version.
4. Runtime: the flat index reads `nova_list_int_at`. Compiler: the two copies of the raw-double
   builtin list (typing in `ir_infer_one`, proof in `ir_reg_is_raw_double`) are one helper,
   `ir_builtin_returns_raw_double`, with the builtins above added; each was checked to end in a
   memcpy/`f2i` of a C double.

**Evidence.** New `c01_float_shared_golden` (15 checks, every float odd). Old build (rc_e82 +
rt56): 13 fail tags off and 13 tags on. New: 15/15 tags off and on, at -O0 and -O2, in
`NOVA_NO_FULLRC=1` both modes, and under gcc ASan+UBSan (tags on) only the 264 bytes of
process-lifetime runtime allocations. The five census programs now print the same with tags on
as off, and the right answer (`struct_advanced_test` matches its expected output file).
`check_ir_attrs.py`: 0 problems. Fixpoint aedded09fdc583db. Sweep (quick tier plus every
program with a float literal, `-> any`, a type parameter, a capitalised field type, a tensor or
float-list builtin, or an indexed return: 1,431 programs, attempted == expected): tags on SAMEOUT
1,330, FIXED 9 (the golden, `_vm_probe`, `struct_advanced_test`, `ai_infer_test`,
`ai_model_test`, `tensor_demo`, `value_model_golden`, `_da_het`, `_cle_debug_test`), none worse
(two NOISE entries, `_f31_scalar` and `_kat_uri_parse_audit`, differ only in printed timings).
Tags off, both memory modes: SAME 1,292, SAMEOUT 98, FAILSAME 31, OFF-CHANGED 10. Seven of the
ten are tags-off fixes (the golden and the six FIXED programs above other than the two ai tests,
e.g. `value_model_golden` "ret float" went from 4614253070214989087 to 3.14 and now passes, and
`_cle_debug_test`'s `len` went from 0 to 1, the S4 clone case); three print timings or stack
addresses (`messagepack_perfscale_kat`, `_stk_diag`, `_stk_nosleep`). The tool says SWEEP FAIL
because it counts every OFF-CHANGED; each is explained here. `track7_collections_lib_test` is
outside the sweep's grep and was checked by hand: same output in both modes and both memory
modes.

**Effect on speed, memory and safety.** One box per float returned through a uniform return or
stored into a uniform field (the same box every other float-to-`any` edge already pays); the
raw-double builtins drop a dynamic print/arithmetic path for a typed one. A versioned loop that
returns an element of xs now runs the original (boxed-read) loop; it was only correct before when
xs really was a float list. Safety: these values are exact in both modes; before, a float could
print as its bit pattern and an int could be read as a denormal double.

**Feeds and limits later phases.** Not fixed, same output in both modes: `math_lerp(1.0, 3.0,
0.5)` and `lerp_float(1.0, 3.0, 0.25)` give 1.0, `math_round_to(2.345, 1)` gives 0.0 and
`list_product_float([1.5, 2.0])` gives 0.0 (the last reads deopted boxes as raw doubles; the
others look like a float parameter edge). A typed return join at the IR level (Phase
2 float work) would let the S4 clone keep a return without changing the function's kind.

### 8.38 Bytes read and written through `b[i]` (Phase 1, 2026-12-14)

**Found by** the census: `_bytes_anyops_test` ("any-index [0] == 65" failed), `showcase_hex_test`
and `showcase_codec_roundtrip_test` (hex and base-N round trips gave other bytes).

**Cause.** `bytes()` returns `any`, so `b[i]` and `b[i] = v` lower to the runtime's dynamic index
read and write. Their BYTES arms called `nova_rt_bytes_get` / `nova_rt_bytes_set` as they are: the
read handed back the raw byte where every caller holds the result as a shared value (65 read as the
tag of 32), and the write stored the shared value it was given as a raw byte (`b[2] = 88` stored
the low byte of 177). The typed builtins `bytes_get`/`bytes_set` were right; the TARRAY arm beside
them already followed the §8.19 producer rule.

**Fix** (runtime only). The BYTES arm of `nova_index_get_at` returns
`nova_int_to_uniform(nova_rt_bytes_get(...))`; the BYTES arm of `nova_index_set_at` stores
`nova_uniform_to_int(value)`. Both are the identity with tags off.

**Evidence.** New `c01_bytes_anyindex_golden` (7 checks: reads, compares, writes, a copy, `for`,
hex). Old build, tags on: 6 fail. New: 7/7. The three census programs pass.

### 8.38b Slot types that settle after more than three rounds

**Found by** the census: `_punycode_test` (`pc_decode("bcher-kva")` gave "bżcher": ü is U+00FC,
ż is U+017C, 128 more).

**Cause.** `ir_infer_types` re-types a function until its slot types (`st`) stop changing, and the
code is emitted from the last round, but it stopped after three rounds. In punycode's decoder,
imported, `bias` is a uniform result, `t = k - bias` turns uniform one round later, `w = w * (base -
t)` one round after that, and `i += digit * w` a fourth round later. At the cap the slot of `i` was
still raw int at its first stores and its loads, while the round's own `i += ...` stored the uniform
sum into it: i went 10, 756 (the tag of 10 plus 735), 1513. In one file the type checker typed these
slots up front, so it needed fewer rounds; any function with a chain of four slots each widening
after the one it reads shows it (the golden's `chain`, which is one file).

**Fix.** The cap is `ir_slot_rounds_cap(st) = 3 * (entries in st + 1)`, recomputed each round. Every
round that does not settle moves at least one `st` entry up a short lattice (absent, a kind, list,
any; a width, then ""; a flag set), so this bounds the rounds; a function that settles still stops
the round it does (most settle in one or two). Gate off and on alike: it is the typing, not the
tagging, that was cut short.

**Evidence.** New `c01_bytes_slotrounds_golden` (4 checks: the four-slot chain, its compare,
punycode decode and round trip). Old build, tags on: 4 fail. New: 4/4. Tags off, 59 sampled
programs emit identical IR; `_kat_prism_ui_profile` compiles in the same time (1.7 s both).

### 8.38c u8() .. i64() on a typed int

**Found by** the census: `_kat_l7_annwidth` ("FAIL conversions: 128 64 32768") and `_l7_conv_test`
(u8(255) != 255).

**Cause.** The sized conversions are `nova_rt_to_int(val)` then a mask or sign extension, and
`nova_rt_to_int` is int()'s any-ABI path: a string parses, a box unboxes, an odd value decodes as a
tag. `int(x)` of a typed int is rewritten to a copy, so it never meets this, but u8(x) of a typed
int passed the raw int, and every odd value was halved (u8(255) = 127, i8(127) = 63). Even values
were right (u8(300) = 44), which is how it hid.

**Fix** (compiler, tags on). The eight conversions join `ir_builtin_any_param` at index 0, the list
`nova_rt_to_float`/`to_f32`/`to_f64` are already on, so a typed int (or bool) argument is tagged on
the way in, as for every other genuinely uniform builtin parameter. The runtime is unchanged.

**Evidence.** New `c01_bytes_sizedconv_golden` (8 checks: literals, wrap, runtime odd values from a
call, a string argument). Old build, tags on: 7 fail. New: 8/8. Both census programs pass.

### 8.38d Imported functions declared `-> any` that return a typed int

**Found by** the census: `_pack_float_kat` ("fmt_Id_int: got 42 expected 42") and `_pack_test`
("fmt roundtrip").

**Cause.** std pack's `_unpack_one(c, b, off, big) -> any` returns `unpack_u8(b, off)` (typed int)
on one path and a float on another. Callers read the call as a shared value. The return edge tags an
int return only when frt names the function "any", and a declared `-> any` only blocked narrowing
(`_decl_bool`): for an imported function frt had no entry at all (ti_fn_types covers only the
module being inferred), so the int left raw and `unpack_fmt` pushed a raw 42 that printed as 42 and
compared unequal to 42. In one file TI had already put "any" there.

**Fix** (compiler, tags on). The declared-`-> any` loop also seeds `frt[f] = "any"` when nothing
else typed it, so the return edge tags its int returns, as in one file.

**Evidence.** New `c01_bytes_declany_golden` (5 checks through `unpack_fmt`/`pack_fmt`: unsigned,
signed, arithmetic, `contains`). Old build, tags on: 5 fail. New: 5/5.

**Evidence for all four.** The eight census programs (`_bytes_anyops_test`, `showcase_hex_test`,
`showcase_codec_roundtrip_test`, `_punycode_test`, `_kat_l7_annwidth`, `_l7_conv_test`,
`_pack_float_kat`, `_pack_test`) print the same tags off and on, also with NOVA_NO_FULLRC=1. The four
goldens pass tags off and on, at -O0 and -O2, and with NOVA_NO_FULLRC=1. Sweep (quick tier plus every program naming bytes, a sized conversion, `-> any`, punycode or pack; 537/537 attempted): gate off SAME 523, OFF-SAMEOUT 4 (the slot-rounds golden and the three RADIUS KATs, whose IR the settled rounds change, output equal), FAILSAME 10; tags on FIXED 12, SAMEOUT 499, BOTHWRONG 9 and 1 noise (timings, random bytes, addresses only), none worse; SWEEP PASS.
Fixpoint eef9846371d3aa3a. check_ir_attrs: 0 problems.

**Effect on speed, memory and safety.** §8.38: one tag or untag per dynamic bytes index, the cost
the list and typed-array arms already pay. §8.38b: compile time only, and only for functions that
had not settled; emitted code is now typed by settled slots. §8.38c: one inline tag per sized
conversion of a typed int, decoded by the existing fast first test in `nova_rt_to_int`. §8.38d: one
tag on an int return of an imported `-> any` function. Memory: none. Safety: no raw int is read as a
tag (or the reverse) on these paths any more.

**Feeds and limits later phases.** The return-type analysis (`ir_return_type_of` via
`ir_infer_rounds(..., 3)`) and the param-type harvest (4 rounds) still stop at a fixed count; a
function whose slots need more rounds can get a stale return kind there. The return edge then
converts to that kind, so it is a precision loss unless the kind is int and a non-int value flows
out. Using `ir_slot_rounds_cap` there too changes frt, so it belongs with the import-side TI work
§8.33 points to. A sized conversion of a typed int could skip the runtime call (a mask, or a sign
extension, inline); that is a speed change for a later phase.

### 8.39 A function value invisible to the param collector, a handle held in an `int` slot, and an erased struct's int fields (Phase 1, 2026-12-14)

**Found by** the census: `_kat_cache_stream_queue`, `_coro_test` and `coro_lib_test` crashed with
tags on, `_kat_math_graph_misc` crashed half way, and `rtti_show_test` printed `id: 3` for `id: 7`.
Tags off all five pass. (`lazy_gen_test` and `yield_test` were fixed by §8.36; these five were not.)
Three causes.

**Cause 1 (§8.39), the param collector.** A parameter with no written type takes the kind its
callers pass (`ir_collect_param_types`, `fpt`), and an argument it cannot type is skipped. Two kinds
of argument were skipped although they are known not to be ints:
- a function value: rt has no kind for a `make_closure` result, nor for a local holding one;
- a parameter that is `any` because its own callers disagree: it was seeded "any" for the harvest,
  the same label as an unknown register, so forwarding it was skipped too.

std/stream/pipeline's `_sp_with_op(stream, kind, fnval, nval)` is called with `0` by `sp_take` and
with a closure by `sp_map`/`sp_filter` (forwarded through their own untyped parameter), so `fnval`
became a raw int. With tags on the closure crossed the call edge decoded (no change for a pointer)
and was tagged by `{"fn": fnval}` as (p<<1)|1; calling it crashed. std/pipeline/transform's
`_pt_push_step` is the same shape (`_kat_math_graph_misc`). The forwarded-`any` half is wrong in both
modes for a float: `keep(v)` called with 7 and 2.5 forwarding to `wrap(v)` = `[v]`, whose other
caller passes an int, built an int list holding the float box's address (tags off printed
70368744178200 for 2.5).

**Fix 1.** In the harvest, a function value (`ir_pt_fn_values`: `make_closure` results and loads of
a local slot a closure is stored into) is observed as a generic value "val", and a parameter whose
previous-round kind is `any` is seeded "val" instead of "any". `ir_pt_merge` already collapses int
beside "val" to `any`, so the parameter becomes a shared slot: int callers tag, the body reads it
uniform. Only the harvest's local seeding changes; codegen still seeds parameters from `fpt`.
Absent kinds are still seeded "any" and skipped, so the optimistic chaining (a recursive `f(n - 1)`
stays int) is unchanged. Not gated: the forwarded-float half is a tags-off bug. Measured gate-off
effect: the compiler's own IR is byte-identical; 11 of a 347-program sample change IR (a parameter
that was list or int becomes `any`, e.g. `list_get` -> `index_get`), all with unchanged output.

**Cause 2 (§8.39b), a handle in an `int` slot.** std/util/coro keeps its fiber in `Gen.fib: int`,
where the handle is held raw. `fiber_resume`/`fiber_is_done`/`gen_next`/... are registered with an
`any` parameter, so the call edge tagged the typed int and `fiber_resume` cast (p<<1)|1 to a
`NovaFiber*`: crash (`_coro_test`, `coro_lib_test`).

**Fix 2.** Row A.4 in `ir_tag_addr_param_unsafe`, beside the socket row A.3 (§8.8): param 0 of the
single-handle opaque accessors (tarray, rng, fiber_resume/is_done, gen_next/value/collect,
weak_upgrade/alive, arena) is an address and is never tagged. `gen_yield` (a yielded value, §8.36),
`fiber_create`, `weak_create` and `weak_invalidate` (a closure, a referent object) are not on it.
Tags on only, like every row of that list.

**Cause 3 (§8.39c), show of an erased struct.** `nova_struct_to_str` renders a struct reached
through a shared value field by field and sent int fields to `nova_rt_elem_to_str`, which reads a
stored shared value, where an odd int is a tag: `id: 7` printed `id: 3`, `tag: 1` printed `tag: 0`.

**Fix 3.** The int and pointer fields go through `nova_field_slot_uniform(ft, fv)` first, the rule
the by-name field read already uses (§8.35c): an int slot is tagged under the gate (boxed past the
tag range), everything else passes through, identity gate off.

**Evidence.** Three goldens:
`c01_gen_closure_param_golden` (7 checks: int beside a closure, a forwarded lambda, a forwarded
named function, a direct lambda, a lambda through a local, int and float forwarded through an `any`
parameter); `c01_gen_handle_param_golden` (7: coro resume, value, take, done; a tarray, an rng and
an arena handle in an `int` field); `c01_gen_rtti_show_golden` (5: static show as a guard, an erased
struct with odd, even and negative ints, nested, inside a list). Old compiler and runtime (rc_e82 +
rt56), tags on: the closure and handle goldens crash, the show golden fails 3; tags off the closure
golden fails 1 (the forwarded float), the others pass. New: all 19 checks pass tags off and on, at
-O0 and -O2, and with `NOVA_NO_FULLRC=1`. The five census programs print the same with tags on as
off, in both memory modes. `check_ir_attrs`: 0 problems.
Sweep against the §8.36 build (rc_e82 + rt56; quick tier plus every program using fibers, generators,
handles, std/stream, std/pipeline, std/util/coro, std/event, `erase(` or a lambda argument, plus the 11
programs whose gate-off IR changed in the sample; 155 of 155 attempted): tags off same output on 151
(default memory mode) and 150 (second mode); the OFF-CHANGED ones are the closure golden (the intended
forwarded-float fix) and four with byte-identical IR whose output varies run to run (`fiber_test`'s
ns/switch, `forge_csrf_test`'s random nonce, `parallel_test`'s thread order, `_f31_scalar_det`, §8.22
open list); tags on 8 fixed (the five census programs and the three goldens), none worse, 3 both
wrong (the same three run-to-run programs), 5 skipped.
Fixpoint 1b12f6d6964939ee.

**Effect on speed, memory and safety.** A parameter that receives a function value or a forwarded
`any` beside an int is now a shared slot: its int callers tag (tags on) and its body uses the
generic helpers. That is the price of the value really being dynamic; before, it was a raw int that
could hold a pointer. Handle accessors lose one tag per call with an int-typed handle. Show of an
erased struct tags each int field (no allocation in the tag range). Memory: none. Safety: no closure
or handle is stored as (p<<1)|1, and a float no longer lands in an int list as an address.

**Feeds and limits later phases.** The collector still skips registers it cannot type at all and
parameters with no observed kind; the lattice has no bottom, so "unknown" and "shared" share the
"any" label everywhere except this harvest. A proper bottom in `ir_infer_rounds` would let it
observe every shared value without locking recursive parameters to `any`; that is the Phase 2
design question for param inference. Function values carried through a container and back
(`op["fn"]` is already "val"), through a struct field, or through a parameter written `x: any`
(guarded from narrowing, so never seeded) are not followed by `ir_pt_fn_values`. Row A.4 covers the
single-handle family only; the collection handles (pq, deque, smap, lru, counter, ringbuf), mmap,
offheap, atomic, set, bytes and tensor handles have the same shape if one is held in an `int` slot,
and none showed up in the census. `nova_field_slot_uniform` knows `int` only: a sized int field
(`i32`, `u8`) in an erased struct still renders through the stored-value reader.

### 8.40 Two names for one runtime remove, and a bool in a Result payload (Phase 1, 2026-12-14)

**Found by** the census: `_kat_event_bus` ("Assertion failed: unsubscribe ok"),
`_kat_anomaly_scorer` ("Assertion failed: anomaly above threshold") and `_kat_aws_sqs` (stopped at
"FAIL G.delete.success: expected true", before the delete, list-queues and guard checks). Tags off
all three pass. Two causes.

**Cause 1 (§8.40), `remove` / `list_remove`.** Both surface names lower to `nova_rt_list_remove`,
which returns the raw int 1 (removed) or 0 (absent). `remove` is registered `-> int`;
`list_remove`, wired to the same runtime function in July, was registered `-> list` (`nt_list(T)`).
The builtin int-result seeding (§8.8) marks a symbol `int` only when every name that lowers to it
agrees, so the disagreement left the result of both untyped ("val"). With tags on the raw 1 was then
read as a shared value, the tag of 0: `removed == 0` was true after a successful remove, so
forge_event_bus's `eb_unsubscribe` answered "not subscribed", and `str(remove(xs, v))` printed 0.
`list_remove`'s registration was also simply wrong in both modes: `list_remove(xs, v) + 1` was a
type error and its result could be passed where a list was expected. A scan of every
`resolve_runtime_fn` target against the registry found no other symbol whose names disagree on an
int or bool result.

**Fix 1.** `list_remove` is registered `-> int`, like `remove` and like `list_remove_at` (§8.18).
The seeding then types both results raw `int`, and the compare and print use the int paths. No
program in the repository used `list_remove`'s result as a list.

**Cause 2 (§8.40b), a bool payload.** `ok`/`err`/`some` (and `format_one`, interpolation with a
spec) store their argument as a shared value. Producer row 3 tagged a typed int argument and boxed a
float, but a typed `bool` (`ok(true)`, `ok(score(v)? >= t)`) went in as the raw 0/1 that gate off
stores, so unwrap read raw 1 as the tag of 0. forge_anomaly_scorer's `as_is_anomaly` gave
`unwrap(a) == 1` false, std/net/aws_sqs's `sqs_parse_delete_response` returns `ok(true)` and the KAT's
`if not v` took it as false, and `"{b:>5}"` printed 0. This was on the §8.22 open list.

**Fix 2.** Row 3 also takes a `bool` argument, through `ir_bool_uniform_call` (§8.22): the raw 0/1 is
tagged, and a bool box (a `-> bool` function reading a field dynamically) passes through unchanged.
Gated on `nova_emit_tags_active()` like the int arm.

**Evidence.** Two goldens. `c01_kat_list_remove_golden` (8 checks: remove found and absent, the list
after, `== 0` after a remove, `list_remove` found and absent, the event-bus unsubscribe shape twice).
`c01_kat_result_bool_golden` (10 checks: `unwrap(ok(true))`, `ok(compare)` against 1 and 0, the
payload through an `any` return with `not` for true and false, `some(compare) == true`,
`err(false) == false`, a bool in a formatted interpolation, and two negative controls with a bool
box, false and true, that must pass through untouched). Old build (rc_e83 + rt57), tags on: 4 and 5
fail; tags off 0. New: all pass tags off and on, at -O0, -O1 and -O2, and with NOVA_NO_FULLRC=1.
The three census programs print the same with tags on as off, in both memory modes. All 34 c01
goldens pass tags off and on. Runtime unchanged. Fixpoint 2c46dd509f0161c5.
Sweep against rc_e83 + rt57 (quick tier plus every program that uses `remove(`/`list_remove(`,
`ok`/`err`/`some` of a bool literal or a compare, or imports one of the 68 std, forge or prism
modules that do; 143 of 143 attempted): tags off SAME 141 and FAILSAME 2 in both memory modes
(emitted IR identical); tags on FIXED 6 (the three census programs, the two goldens,
`list_dict_ops_test`), SAMEOUT 129, SKIP 8 (need a database or do not build standalone), none worse.
SWEEP PASS.

**Effect on speed, memory and safety.** One inline tag (or one `nova_rt_bool_to_uniform` call) per
bool put into a Result, Option or formatted interpolation, tags on only. `remove`/`list_remove`
results are now plain int compares instead of `nova_rt_eq_int` calls, tags on only (the seeding is
gated). Memory: none. Safety: removal results and boolean Result payloads read the same in both
modes.

**Feeds and limits later phases.** The seeding's agreement rule turns any wrong registration of a
name that shares a runtime symbol into a silent untyped result; a check at registry build time that
names sharing a symbol agree on their signature would catch the next one. User-defined `Ok(...)`
style constructors and other uniform-storing builtins with a bool argument go through the
generic-parameter edges, which already tag bools (§8.22); only this producer row had the int-only
test.

### 8.41 remove() typed by a stale registration, a first int beside a later dynamic return, is_null of a shared 0, and dynamic `/` and `%` edge answers (Phase 1, 2026-12-14)

**Found by** the census: `list_dict_ops_test` ("FAIL remove present"), `triex` (a prefix search
lost "car" and "card"), `validate` (`v_required(0)` and `v_required(null)` gave "" for
"required") and `forge_intmatrix_test` (Bareiss determinant disagreed with cofactor expansion in
5 of 40 random trials). Each passed with tags off. Four separate causes.

**8.41 Cause and fix.** The same cause as §8.40 (`list_remove` registered `-> list(T)` beside
`remove -> int`, both lowering to `nova_rt_list_remove`); found independently by a parallel helper
on `list_dict_ops_test`, and fixed by §8.40's one registration change. A scan of all 1,316
registrations for other symbols whose names disagree on an int or bool result found none.

**8.41b Cause.** `ir_return_type_of`: a function whose FIRST return is a plain int (`return 0`)
and a later return a DYNAMIC value (a uniform parameter, a dict value, a list element) kept the
int verdict (§8.33 widened only for a later pointer kind). With tags on its return edge decoded the
dict the trie walk returns (`_trie_node`: `return 0` on a miss, `node` otherwise; even, so the
decode left it alone) and every caller that passed the result on to a uniform parameter tagged
the pointer, so `_trie_collect` read a garbage node. **Fix** (tags on only). A later `any`/`val`
return that is not a `null` makes the function uniform, as it already did after a first `null`;
a later float keeps the old int answer, so the S4 float fixpoint is not touched.

**8.41c Cause.** `is_null(x)` lowers to `nova_rt_is_null`, a raw-address test (`x == 0` or the
null box). With tags on, the int 0 or a `null` passed to an untyped parameter is the tag pattern 1
there, so `is_null` reported "not null" where gate off says null (null is the int 0). `x == null`
already handles this (`nova_rt_eq_null`, §8.21); `is_null` did not. Tagging `is_null`'s argument
is not an option: it is on the FFI no-tag list, and a raw typed int 1 must stay not null.
**Fix** (tags on only). A call to `is_null` whose argument is typed `any`/`val` becomes
`nova_rt_is_null_u`, which also matches the tag of 0; typed int, bool and pointer arguments keep
the raw test. Its result is seeded `@bret@` int like `is_null`'s bool.

**8.41d Cause.** `nova_rt_div` returned `x / 0` and `x / -1` early and raw, and `nova_rt_mod`
`x % 0` and `x % -1`, while every other integer result goes through `nova_tag_or_box`. With tags
on a uniform slot read the raw `-x` as the tag of another int: the Bareiss step
`(rowi[j] * pivot - rowi[k] * rowk[j]) / prev` with a pivot of -1 turned -5 / -1 into 2. The raw 0
answers were read as none (harmless in arithmetic through `nova_null0`, but not the int 0).
**Fix.** Both functions compute the integer answer, edge cases included, in one expression and
re-tag it on the single exit. Gate off: same values (the tag call is dead code).

**Evidence.** Three goldens, all with `attempted=N expected=N`:
(the remove case is covered by §8.40's `c01_kat_list_remove_golden`) `c01_coll_dyn_return_golden`
(6; old fails 1), `c01_coll_is_null_golden` (9; old fails 4), `c01_coll_divmod_golden` (8; old
fails 2). New build: all pass tags off and on, -O0 and -O2, and with NOVA_NO_FULLRC=1. All
`c01_` goldens match tags off with tags on. The four census programs now print the same tags off
and on. Tags-on IR changed in 44 of 231 programs that use `is_null`, `remove` or an untyped
function with a literal int return (the new declare line aside). Sweep (quick tier plus those 44,
`forge_intmatrix_test` and programs using pivots or `/ -1`, `% -1`; 136 programs, attempted ==
expected): tags on 125 SAMEOUT, 8 FIXED, 0 worse, 3 SKIP (two need sqlite3, absent here;
`showcase` fails to build in both); gate off 134 OFF-SAMEOUT, 1 FAILSAME, 1 OFF-CHANGED
(`_f31_scalar_det`, a timing line). `check_ir_attrs`: 0 problems. Fixpoint de733bb81014c6c9.

**Effect on speed, memory and safety.** A function with an int first return and a dynamic later
return now returns a uniform value: one tag on the int path and a decode at callers that need the
int, in place of a wrong answer. `is_null` of a uniform value costs one extra compare. Div and mod
are unchanged on the common path. Memory: none. Safety: no pointer is tagged through such a
return, and none, 0 and false keep their gate-off meaning in `is_null`.

**Feeds and limits later phases.** The first-return rule in `ir_return_type_of` is now a join in
all but the float case; a TI-level typed return join (noted in §8.33) would retire it. The
remaining runtime functions that return an early raw int under the gate should be checked the
same way (div/mod were the only arithmetic entries found; `abs`, `neg`, `add`, `sub`, `mul`
re-tag on every exit).

### 8.42 ptr_read registered as returning a shared value, and try_send's value queued raw (Phase 1, 2026-12-14)

**Found by** the census: `phase75_ffi_test` printed "FAIL assert_eq: expected 12345 but got 6172"
and "expected 67890 but got 67890" with tags on, and `try_chan_test` printed "FAIL try_recv after
send got=1 val=42". Tags off both pass. A third program on the list, `_green_sl2`, prints the
wall-clock length of twenty `sleep(10)` calls; its lines (10..12) differ between runs of the same
binary in each mode (three runs per mode), so it is timing noise, not a tag cause, and is left as
it is.

**Cause.** Two edges, each a value whose form the compiler did not know.
1. (§8.42) `nova_rt_ptr_read` returns the 8 raw bytes at an address as a C int64, exactly like its
   sized siblings `ptr_read_u8` .. `ptr_read_u64`, which are registered `nt_int()`. `ptr_read`
   alone was registered `nt_any()`, so `ir_seed_builtin_int_abi` (§8.7) gave its symbol no raw-int
   verdict and its result was typed uniform. With tags on an odd result was decoded as a tag
   (12345 read as 6172, -7 as -4) and an even one compared unequal to the same typed int (the
   `nova_rt_eq` raw/tagged split of §8.21). The write side was already right: `ptr_write`'s value
   position is on `ir_tag_addr_param_unsafe`'s list, so a typed int is written raw.
2. (§8.42b) Every channel carries uniform values (§8.26): `send` tags a typed int at the call edge
   (`nova_rt_channel_send` position 1 in `ir_builtin_any_param`), and `recv`/`try_recv` hand the
   queued value back as a shared value. `try_send(ch, v)` is registered with `v: T`, a bare type
   variable, so it belongs on `ir_builtin_tvar_param`'s list (§8.23: "a value queued on a channel at
   task exit" is there as `on_exit_send`), but it had been missed. A typed int went into the queue
   raw: `try_recv`'s `[1, 42]` compared its 42 unequal to 42, an odd 7 came back as 3, and a plain
   `recv` after `try_send` decoded the same way. `try_recv`'s own flag was already tagged in the
   runtime (`nova_int_to_uniform`).

**Fix.** At the registration and the edge list, not at each call.
1. `reg["ptr_read"]` returns `nt_int()`, like its siblings. The §8.7 walk then marks
   `nova_rt_ptr_read` as a raw-int result with tags on, and the value is tagged where it enters a
   shared slot. An address read back through `ptr_read` stays raw in its `int` register and goes
   back into `ptr_read`/`ptr_write`/`ptr_add` raw (position 0 of all of them is on the no-tag list).
2. `nova_rt_try_send` joins `ir_builtin_tvar_param`'s position-1 row, so the call edge tags a typed
   int or bool value exactly as it does for `send`.
Both are gated as before (the §8.7 seed and the tvar list only act with `NOVA_EMIT_TAGS=1`); the
gate-off IR of all 89 swept programs is byte-identical.

**Evidence.** Two goldens. `c01_ffi_ptr_read_golden` (9 checks: an odd read compared, printed and
stored in a list, an even read through an untyped compare, a negative read, a negative control,
an address written to memory and read back then dereferenced, a read stored in a dict, a zeroed
read). `c01_ffi_try_send_golden` (9 checks: try_send's result, try_recv of an even and an odd
value, recv after try_send, try_recv after send, a negative control, a full bounded channel, the
bounded value, a drain loop sum). Old build (rc_e83 + rt57), tags on: 5 of 9 fail in each; tags
off 9/9. New: 9/9 each with tags off and on, at -O0, -O1 and -O2, and with `NOVA_NO_FULLRC=1`.
`phase75_ffi_test` and `try_chan_test` now print the same with tags on as off (full output
compared); `ptr_width_test` unchanged and passing. Sweep (quick tier plus every program using
`try_send`, `try_recv`, `ptr_read`, `ptr_write`, `alloc_raw`, `on_exit_send` or forge's SSE
hub, 89 of 89 attempted): gate off SAME 89/89 in both memory modes; tags on SAMEOUT 84, FIXED 4
(the two goldens, `phase75_ffi_test`, `try_chan_test`), 1 SKIP (`_kat_orm_pool_balance`, the
sweep's own skip), none broken or worse. No runtime change (check_ir_attrs not needed).
Fixpoint 3c1fd75dc2692239.

**Effect on speed, memory and safety.** Gate off: none (IR identical). Tags on: `ptr_read`'s result
is now a typed int, so arithmetic on it uses plain integer ops instead of the generic helpers; one
tag per typed int passed to `try_send`. Memory: none. Safety: raw memory reads and non-blocking
channel values now answer as they do gate off.

**Feeds and limits later phases.** An address read back with `ptr_read` and then stored in an
`any` slot is now tagged, which `ptr_read` (position 0 not decoded) cannot undo; that is the
W1004 case already warned about for `alloc_raw`/`ptr_add` results and waits for a distinct pointer
type. `ptr_write`'s value stays `any`: a value that is already uniform (read from a dict) is
written in its tagged form, which the sized `ptr_write_u64` (registered `int`, decoded at the edge)
does not do; moving `ptr_write` to `int` would reject the float writes its `raw_float_safe` row
allows, so it is left for Phase 2's sized ints. `remote_send`'s value is on the tvar list already;
`select` was not audited here.

### 8.43 A boxed `false` was truthy (Phase 1, 2026-12-14)

**Found by** CI after the §8.34-8.39 merge: 11 Prism KATs failed in both memory modes with the tag
gate off (`_kat_prism_ui_nav` "exactly one entry must be active, got 3", `_kat_prism_ui_grid` let a
non-editable column be edited, `_kat_prism_ui_tree` "is_dir false", and eight more built on them).
The parallel helpers' sweeps run `test_programs`; the Prism KATs live in `prism/kat`, so no local
check saw them. Bisected to §8.35c.

**Cause.** `nova_rt_truthy` (the truthiness of an `any` condition) answered a float box by its
value and a null box as false, but every other box, a bool box included, as true. Bools mostly
reached `any` slots raw (0/1), so the gap stayed hidden; it was on the open list as "false bool box
truthy". §8.35c made a bool read through a field whose declaring types disagree come back boxed in
both modes (right for printing: `true`, not `1`), and from then on `if item.active` was true for
every item.

**Fix.** `nova_rt_truthy` answers a bool box by its payload. That is the only change: the box
stays (printing and equality need it), and conditions on statically typed bools keep the raw
`icmp`. Ungated, because the box means the same in both modes.

**Evidence.** New `c01_bool_box_truthy_golden` (8 checks: boxed false and true in `if`, `not`, a
count over a list, a string owner of the same field, and raw-bool, float and null controls). Old
runtime: 3 fail with tags off and 3 with tags on. New: 8/8 both. The 11 Prism KATs pass; the whole
Prism KAT directory passes in both memory modes (below). check_ir_attrs: 0 problems.

**Effect on speed, memory and safety.** One more compare on the box path of a dynamic condition;
raw ints and typed conditions are untouched. Memory: none. Safety: a dynamic condition now agrees
with the value it prints.

**Feeds and limits later phases.** The helper brief now requires the Prism KAT directory
(`tools/run_kat_dir.py`) for any change to field reads, boxes or the runtime, since `test_programs`
does not cover it. Phase 2's typed field reads (monomorphisation) remove most disagreeing-owner
reads, and with them most of these boxes.

### 8.44 Higher-order builtins hand the closure its value and read back its result (Phase 1, 2026-12-14)

**Found by** roadmap item 1.4 (runtime higher-order egress). A new golden,
`c01_hof_egress_golden.nova`, sends int, bool, float, string and struct elements from typed and
generic lists, plus dicts, iterators, results, the parallel forms and big ints at +-2^62, through
map, filter, reduce, any/all, find, count, sort by key, min/max by, group_by, partition,
take/drop_while, flat_map, zip_with, each and the dict variants. On the base build (rc_e85 + rt60)
tags off and tags on gave the same answers almost everywhere, so the tagged-int boundary (§8.22 T1/T2)
already held. Many answers were wrong in BOTH modes, though, and one was wrong with tags on only.

**Cause.** Three things went wrong at the closure boundary.
1. *Bool boxes going in.* An element of a bool literal list is a bool BOX. A typed callback
   `fn not_b(b: bool)` read its parameter as a raw 0/1, and the IR lowers a declared `bool` param
   to an int (source_type_to_ir), so the trampoline could not tell it apart from an int.
   `filter(bs, not_b)` negated the box's address and kept nothing.
2. *Bool boxes coming out.* nova_cb_truth tested a callback result as `x != 0`. A callback that
   returns a bool field read dynamically (`p.ok`) or an element as it is (`fn(b) b`) hands back a
   box, so a boxed false was always true. That affected filter, any/all, count, partition and
   iter_any. Used as a key, a box grouped (group_by, dict_map_keys) under its address instead of
   under 0/1.
3. *Keys compared as raw words.* The builtins compared callback scores without decoding them.
   - list_sorted_by had its own qsort on raw keys.
   - list_sort_by was an O(n^2) bubble sort on raw keys, and it returned [] for a one-element list.
   - list_min_by/max_by decoded the score as an int.
   - list_min_by_key/max_by_key and dict_min_by/max_by compared raw words.
   As a result, string and float keys were ordered by address in both modes. With tags on, the
   NOVA_BOX_INT of an int at or past 2^62 sorted among the small ints by its address
   (`sorted_by([2^62, -2^62-1, 3], fn(v) v)` put 3 first).

**Fix.** One decode on the way in, and one truth and one key form on the way out, shared by every
builtin.
- *Compiler:* the AST lowering records the params the source declared `bool`
  (`IrBuilder.ir_bool_params`, keyed `<emit_name>#<index>`). The trampoline passes such a param
  through `nova_rt_truthy`: a tagged 0/1 decodes and a box gives its payload. This applies in both
  modes, because the box arrives in both.
- *Runtime:*
  - nova_cb_truth is the truth of the same value in an `if` (nova_rt_truthy). Its two fast paths are
    inline: a tagged int, and a word that cannot be a box.
  - The new nova_cb_key (nova_rt_unbox_elem) turns a bool box into 0/1 and leaves every other value
    unchanged. group_by, dict_group_by, dict_map_keys and every sort or min/max score use it.
  - The new nova_cb_key_cmp compares two strings by content, a float on either side by value, and
    anything else as decoded ints. nova_sortby_key_cmp kind 0 now decodes too, with a raw fast path
    when both keys are tagged.
  - nova_rt_sort_by is now the one stable key sort, and list_sorted_by and list_sort_by call it.
    For a one-element list it returns a fresh copy, where it used to return the argument itself.
  - The new nova_list_extreme_by and nova_dict_extreme_by are the one body each for the six
    min/max-by builtins.
- *Net change:* +103/-155 lines.

**Evidence.**
- *Golden:* c01_hof_egress_golden, 18 checks. The old build fails 10 of 18 in all four modes (tags
  off, tags on, NOVA_NO_FULLRC tags on, NOVA_NO_FULLRC tags off): bool typed list, float typed and
  generic, string typed and generic, struct typed and generic, dict builtins, iter bool list, shared
  and edge ints. The new build passes 18/18 (`attempted=18 expected=18`) at -O0, -O1 and -O2 in all
  four modes.
- *Other goldens:* all 41 c01_ goldens pass tags off and on (82 runs). c01_eq_repr's two indented
  "FAIL assert" lines are part of its expected output and are the same on the old build.
- *Sweep:* narrow regex over the HOF builtins and over programs with bool-param callbacks, final
  compiler and runtime, 112 attempted = 112 expected.
  - Gate off with FULLRC: OFF-SAMEOUT 109, FAILSAME 1, OFF-CHANGED 2.
  - Gate off with NO_FULLRC: OFF-SAMEOUT 108, FAILSAME 1, OFF-CHANGED 3.
  - The changes are all explained. parallel_test differs only in its "Serial/Parallel time (ms)"
    numbers; I checked this by hand, and the output is identical with digits masked.
    _f31_scalar_det differs only in elapsed_ms, in one mode only, on this run. The rest is the new
    golden.
  - Tags on: SAMEOUT 109, FIXED 1 (the golden), BOTHWRONG 1 (parallel_test, timing), SKIP 1. No new
    wrong output.
  - The tool prints "SWEEP FAIL" only because of these explained OFF-CHANGED lines.
- *KATs:* Prism KATs 134/134 in both memory modes.
- *check_ir_attrs:* 0 problems.
- *Fixpoint:* RECONVERGED 3eec8c7b25ba51bb.
- ASan could not run here (the clang_rt asan libraries are missing).

**Effect on speed, memory and safety.**
- *Speed:* callgrind on a 200k-element HOF microbenchmark (filter, count, sort_by, map) measured
  +2.0% instructions with the gate off and +5.5% with it on.
  - Gate off, the cost is the box test in nova_cb_truth on every predicate result (filter and count).
  - Gate on, it is also the nova_rt_truthy call per declared-bool parameter in the trampoline and
    the decode of mixed or boxed sort keys.
  - Sorting by a string key no longer compares addresses, so its order is now right.
  - list_sort_by went from O(n^2) to O(n log n).
- *Memory:* no new allocation. Removing the NovaSortByEntry qsort drops one n-sized buffer from
  list_sorted_by.
- *Safety:* no new UB. Every sort keeps its checked allocations and its OOM qsort fallback.
  sort_by checks the list tag before deopt.

**Feeds and limits later phases.**
- *Open, found but not fixed:*
  - list_sum_by with a float-returning callback sums the box words in both modes. It needs a
    numeric accumulator, which is a separate fix.
  - list_chunk_by compares keys with nova_rt_eq without nova_cb_key.
  - A closure that declares `int` and receives a bool box is not covered.
  - call_by_name passes bool params raw.
  - Comprehensions and `map` keep bool boxes while element reads and for-loops yield 0/1. I left
    this as it is: converting args at runtime would change what `map(bs, fn(b) b)` prints, the
    trade §8.22 refused.
- *Remaining per-call cost:* with the gate on, the per-bool-param truthy call goes away once typed
  bool lists store raw 0/1 instead of boxes.

### 8.45 Module variables get real storage: a function reads and writes the top-level variable (Phase 1, 2026-12-14)

**Found by** roadmap item 1.6 and the study probe `probe_module_global` (CI XFAIL: `G = seed()`
read in a function printed `0`, not `42`). Design: `MODULE_STORAGE_2026_12_13.md` phases B and C,
write rule option 1 as the owner decided (EXECUTION_STATE line 27: inside a function `x = 5` writes
the top-level `x`; a local needs `let`).

**Cause.** A top-level variable whose value is computed at run time (`let n = len(s)`, `G = seed()`)
was a local of the top-level frame (`@nova_main`). No function can see that frame, so a function
that named it read 0, "" or a null closure. Phase A (§9 of the design) turned the read into a
compile error, E1015, but there was still no storage, and a bare `x = e` in a function still made
a hidden function-local copy, so the write was lost.

**Fix.** Every computed top-level variable of the main file that some function names (reads, writes
or calls) is a *module variable* with one runtime cell, shared by top-level code, every function,
every closure and every spawned process.
- Which names. `module_var_table`: a top-level `let`, or the first top-level bare `x = e` of a name
  that no `let` declared, that is neither a propagated constant nor a baked literal list, dict or
  channel, and that a top-level function or trait default method names. A name bound only inside a
  top-level block is block-scoped and is not one. A computed top-level variable that no function
  names stays a top-level local, so script loops keep their speed.
- Write rule option 1, bound progressively. In a function, `x = e` and `x += e` write the cell
  unless a parameter, `let`, `for` or match binding, or capture has bound `x` *before* that point
  (the same order the IR builder's `ir_locals` and inference use). So `x = 1` followed by
  `let x = 2` writes the module variable and then makes a local. The table builder
  (`_fn_module_names`) binds `let`s in the same order, so whether a write reaches the cell never
  depends on what other functions do.
- Storage. Runtime table in `nova_runtime.c`: `nova_rt_mvar_declare(id, name, line)` (called from
  `nova_const_init`, so both entry paths name every cell before any code runs), `nova_rt_mvar_get(id)`
  and `nova_rt_mvar_set(id, v)` with `_fbox`/`_bbox`/`_itag` forms. The cell holds the value in
  uniform form, exactly as a dict value (a tagged int with tags on, a boxed float, a boxed bool);
  `ir_infer_one` picks the setter form from the value's type as it does for `dict_set`, and a read
  is typed `any`. The cell owns one reference: a write takes its own reference, swaps with an
  acquire-release exchange, then drops the old value, so `x = x` keeps the count. Every bound is
  checked; a table growth failure exits with a message.
- Read before the `let` ran. A function called by top-level code before the variable's `let` gets
  "module variable 'X' was read before its 'let' ran (declared on line N)" through `nova_panic`:
  fatal on the main thread, contained in a spawned process. Never a silent 0.
- Closures and `spawn` do not capture a module variable (`filter_captures`); they use the cell, so
  they see later writes. A local of the same name still wins (it is in `ir_locals`).
- Inference. `ti_infer_program_named` defines every module variable as a monomorphic name before
  the functions are inferred, so a function may name a variable declared later in the file.
- Imports (phase C, the safe half). An imported module's top-level code never runs, so its
  functions still have no storage: E1015 now covers writes as well as reads, and top-level bare
  declarations as well as `let`s (`parse_module_program` runs the check; the main file's
  `parse_program` does not). Imported functions never resolve a name to the main file's cells
  (the table is set after imports are lowered). The open design question is below.
- Declarations of the runtime functions are emitted only when the program has a module variable,
  so every other program's IR is unchanged.

**Evidence.** Commit `92efa577`.
- Golden `c01_modvar_storage_golden.nova`, 23 checks: the study probe, int/float/bool/string/list/
  struct/closure values read and written in both directions, `+=`, a closure that must see a later
  write, a spawned process reading the cell, a write before a later `let`, and four negative
  controls (a parameter, `let`, `for` variable and lambda parameter of the same name must leave the
  module variable alone). Old build (rc_e85 + rt60): rejected at compile time with 10 E1015 errors,
  tags off and on, so 0 of 23 run. New: 23/23 tags off and on, at link -O0, -O1 and -O2, default
  memory mode and `NOVA_NO_FULLRC=1` (tags off and on). ASan + UBSan (runtime and program) clean
  in all three modes on the golden without its spawn check (any spawn hangs under this ASan
  build, the old compiler's too, so that one check was left out of the ASan run only); a
  borrowed-read probe (replace the module string/list while a parameter or local still holds the
  old one) is clean too.
- Correctness suite: `probe_module_global` flips from xfail to pass (prints 42). New rows:
  `modvar_before_let` (err, the message must name the variable and its line) and
  `modvar_import_write` (err, E1015 for a write in an imported module; the old build accepted it
  and lost the write).
- `_neg_type_tests.ps1`: the five main-file E1015 negatives (`_modvar_read/main/reassign/compound/
  closure_neg`) now compile and give the right values (4, ab, 13, HI!; the compound one prints nothing and exits 0), so they were removed;
  each case is a positive check in the golden. `_modvar_import_neg` stays (E1015 for an import).
- Census of what option 1 changes, over the whole repository (9724 `.nova` files, pre-filtered to
  the 137 where an indented line assigns a top-level name, each compiled with old and new): 8
  programs now have module variables that the old build compiled. `_modglobal_test` changes
  output, `counter=0` to `counter=3` (the bug the design exists to fix). `_kat_fleet6`,
  `_kat_fleet7` and `bootstrap_16_booleans` keep their output. The other three are benchmarks
  whose functions used bare `x = e` for locals that share names with top-level script variables
  (`xs`, `i`, `c`): under option 1 those functions now write the module variables, so the
  benchmarks measured something else (`bench_g5_matmul` 0.35 s to 1.34 s; `floatsum2` boxed every
  element and ran out of memory at full size). Per option 1 a local needs `let`, so their
  function locals now use `let`: `nova-compiler/bench/bench_g5_matmul.nova` and
  `NOVA_DESIGN/nova_vs_languages_bench/nova/floatsum.nova`, `floatsum2.nova` (same output, same
  speed as before: 0.40 s, 12.1 s, 0.09 s). No std module (3613 files) is newly rejected by the
  import check: none bare-assigns or bare-declares a computed top-level name that its functions use.
- Every `c01_*` golden and `module_var_scope_golden`: 42 programs x tags off/on = 84/84 pass with
  the final compiler.
- Sweep (quick tier plus `--grep '(?m)^[A-Za-z_]\w* = '`, the scripts with top-level bare
  assignments, `--gate-off-run`): 165 attempted of 165. Tags off, both memory modes: 163 OFF-SAMEOUT (the runtime changed, so the sweep links and runs both builds whatever the IR; every output is the same), 1 FAILSAME, and 1 EXIT, which is the new golden itself (the old build rejects it with E1015, by design). Tags on: 162 SAMEOUT, 1 FIXED (`_f31_scalar_det`, a timing line, noise), 2 SKIP (the new golden and the program both builds refuse). The tool prints SWEEP FAIL only because of that one expected EXIT. The correctness suite passes in both memory modes: 68 of 68, 57 pass, 11 xfail, 0 xpass.
- Prism KAT directory, tags off: 134 of 134 passed in the default memory mode and 134 of 134 with `NOVA_NO_FULLRC=1`.
- `check_ir_attrs.py`: 0 problems. Fixpoint: `RECONVERGED 92827d4fc15e3c6a`.

**Effect on speed, memory and safety.** Programs without module variables: IR unchanged. With
them, every read and write of a module variable is a runtime call on a uniform value: 10M read-plus-write iterations of an int module variable take 143 ms with tags on and 289 ms with tags off at -O2 (14 to 29 ns each; the tags-off setter also does a reference-count check on the int). The same loop on a `let` local is folded away by LLVM. This is far from the design's 1.2x-of-C goal, and is the main cost of the uniform representation.
A typed function that receives a module variable as an argument loses its call-site
specialisation (the argument is `any`), which is what slowed the unmodified benchmarks above.
Memory: one 32-byte cell per module variable. Safety: a silent 0 or lost write becomes the real
value, and a read before initialisation stops with the variable's name.

**Feeds and limits later phases.**
- Representation (deviation from design §10, flagged). The design asks the cell to hold the
  register's own representation with its IR type recorded. This unit stores the uniform form and
  reads `any`: always correct for every kind, but dynamic. Follow-up: record each module
  variable's inferred type (`ti_to_ir_stype`, list element kinds included) and add typed getters
  (`_get_int` untags, `_get_float` unboxes to bits, `_get_bool`), so reads type like a local and
  callers keep their specialisation.
- Cross-process heap values (design §10 "Heap values", open). Scalars are safe across processes
  (atomic cells). A heap value read in one process while another replaces it is a borrowed read:
  the replace can drop the last reference while the reader still uses it, and two processes may
  mutate one list. This is the same as baked top-level lists today (`nova_rt_const_get/set`), and
  single-process borrowed reads were probed clean under ASan. Whether module variables should be
  shared between processes at all (process isolation is NOVA's memory-safety story) is a language
  decision, reported below, not guessed.
- Imports (phase C, open): see the question below. Until it is settled, E1015 keeps imported
  modules fail-closed.
- wasm: the top-level code of a wasm build does not run its `let`s before exports are called, so a
  module variable read there stops with the read-before-let message instead of 0.
- A top-level lambda's free names are not in the function table (only `fn`s and trait methods
  are), so a computed name used only by a top-level lambda stays a captured top-level local; a
  `match` or `spawn` binding still shadows function-wide (as before), not from its position.

**Open language-design questions (not implemented; for the owner).**
1. *Imported modules' top-level variables* (phase C). The design gives two options and calls the
   first only "leading": (a) lazy initialization on first use, with a cycle check, or (b) an
   imported module's top-level `let` must be a constant. Recommendation: (a), per variable, the
   Java class-init / Rust `LazyLock` model: the first read of an imported module variable runs
   that variable's initializer only (never the module's other top-level statements, so std test
   sections never run), under a once-lock so two processes initialize it once; a cycle (the
   initializer reads itself, directly or through other module variables) is a run-time error
   naming the chain, and a compile-time error where the call graph proves it. (b) is simpler but
   rejects ordinary library state (a computed table, a counter), which the "simpler than Python"
   bar does not allow.
2. *Heap module variables across processes.* Options: (a) keep them shared and make reads take
   their own reference under a per-cell lock or epoch scheme (closes the replace race, not the
   concurrent-mutation race); (b) heap module variables are write-once after initialization (Go
   and Rust practice; but it would reject `msg = m + "!"` in a function, which option 1's wording
   seems to allow); (c) a spawned process gets its own copy of every heap module variable it
   names, as `spawn` already deep-copies captures (process isolation holds; a write in one process
   is not seen by another, scalars included, if made uniform). Recommendation: (a) now for
   soundness of the cell itself, and decide (c) versus shared semantics with the N>1 concurrency
   work (roadmap Tier 4), since it is the same question as for baked lists.

---

<!-- For NOVA_DESIGN/MODULE_STORAGE_2026_12_13.md: a new section after §10. -->

### 8.46 Runtime symbols that the wasm runtime lacked or defined with another signature (Phase 1, 2026-12-14)

**Found by** roadmap 1.7 ("new runtime symbols added to the wasm runtime; wasm links with
`--allow-undefined`, so a missing one silently returns 0"), with a new mechanical check,
`tools/check_wasm_symbols.py`. The expected gap (Phase 1 entry points such as `nova_rt_abs_i`,
`nova_rt_tag_int`, `nova_rt_field_read_uniform`, `nova_rt_register_fn` with 4 args) did not exist:
`nova_runtime_wasm.c` is a libc shim that `#include`s `nova_runtime.c`, so every new runtime
function reaches wasm automatically. The check found five other things instead.

**Cause.**
1. `nova_rt_weak_invalidate` (the `weak_invalidate` builtin): the runtime's forward declaration
   said `static`, so the later definition had internal linkage too (C11 6.2.2p4-5). The compiler's
   `declare void @nova_rt_weak_invalidate(i64)` named nothing: a native program calling
   `weak_invalidate` failed to link ("undefined reference"); on wasm it became a host import.
2. `nova_rt_tls_connect_insecure` was missing from the "no OpenSSL" list of TLS stand-ins, so a
   build without `-DNOVA_HAVE_OPENSSL`, and every wasm build, had no definition for it.
3. `nova_rt_sleep_ms` (`sleep`) and `nova_rt_write_raw` (`write_raw`) were defined `void` while the
   compiler declares and calls them as returning `i64`. Natively the caller read a stale register
   as the unit result; wasm-ld replaced every call with a signature-mismatch trap, so any wasm
   program that called `sleep` or `write_raw` trapped.
4. The wasm runtime itself imported 27 libm functions. It is built with `-fno-builtin`, so a plain
   `sqrt(x)` in the runtime is a call, not the `f64.sqrt` instruction (the old comment above `fmod`
   said otherwise), and the shim only declared them. `sqrt`, `fabs`, `floor`, `ceil`, `round`,
   `fmin`, `fmax`, `copysign`, `nextafter` and 18 others (17 transcendental functions and `fma`) were
   host imports, the
   same silent-0 class as the `fmod` fix of 2026-09-07.
5. `lgamma` and `erf` were stubs in the shim that returned 0.0: a silent wrong answer on wasm.

**Fix.**
- `nova_runtime.c`: the forward declaration of `nova_rt_weak_invalidate` loses `static`;
  `nova_rt_tls_connect_insecure` joins the no-OpenSSL stand-ins (sets the error, returns 0, like its
  neighbours); `nova_rt_sleep_ms` and `nova_rt_write_raw` return `int64_t 0`. No tags-off output
  changes: the two results were unit and unused.
- `nova_runtime_wasm.c`: exact bodies for the nine functions that have one. `sqrt`, `fabs`, `floor`,
  `ceil` and `copysign` are single IEEE-exact wasm instructions (`__builtin_*` still lowers under
  `-fno-builtin`). `round` rounds halves away from zero by `trunc` plus an exact fraction test
  (`f64.nearest` rounds to even, and `floor(x + 0.5)` gets 0.49999999999999994 wrong). `fmin` and
  `fmax` follow C's NaN rule and, for equal operands, return the first one, which is what the native
  build returns (measured: `fmin(-0.0, 0.0)` is -0.0, `fmin(0.0, -0.0)` is 0.0). `nextafter` steps the
  bit pattern. The other 18 plus `lgamma` and `erf` now trap (`__builtin_trap`)
  through one macro, so a wasm program that calls one stops loudly instead of using a 0 a stub host
  made up; exact versions need a libm port (below).
- `tools/check_wasm_symbols.py`: reads every `declare` the live emitter writes
  (`ire_line(e, "declare ...")`, 1,450 functions; the `emit(cg, ...)` copy sits in
  `emit_runtime_declarations`, which nothing calls), builds `nova_runtime_wasm.c` for
  `wasm32-unknown-wasip1` in both tag modes, links it with a probe module that calls every declared
  function with its declared signature, WITHOUT `--allow-undefined`, and fails on a missing
  definition, a signature mismatch, any import the runtime itself makes, or a trapping entry whose
  body is not a bare trap or that no longer exists (the list may only shrink). Each non-void result
  goes to a volatile store, because a `readnone`/`readonly` call with an unused result is deleted even
  at -O0 and would then be checked against nothing (the first version of the probe missed exactly
  that). Negative controls: a symbol defined nowhere and `memset` called with a wrong signature must
  both be reported, the link must fail, and the probe must call as many functions as were declared.
  About 25 s. Wired into `windows-source.yml` (Linux job, after the roadmap 3.8 step).

**Evidence.**
- Check on the old runtime: 51 problems per tag mode (2 missing, 2 signature mismatches, 27 runtime
  imports, 2 silent stubs, 18 trapping bodies absent); new: 0 in both modes. Planted defects (a
  runtime function made `static`, `nextafter` renamed, `erf` back to `return 0.0`, `sleep_ms` given a
  second parameter) are each reported.
- New `c01_wasm_symbols_golden` (17 checks: `weak_invalidate`, `sleep`/`write_raw`, and the nine
  libm functions reached through untyped values so the runtime entries run; every value compared as
  an int or bool so it means the same on wasm). Old native runtime (rt60): fails to link (undefined
  `nova_rt_weak_invalidate`), tags off and on. New: 17/17 tags off and on, -O0 and -O2, and in
  NOVA_NO_FULLRC=1. On wasm (strict runner `_wasm_exec_run.js`, both tag modes): old runtime
  refuses to instantiate (10 unresolved imports, and wasm-ld warns of the two signature mismatches);
  new 17/17.
- New wasm execution case `_wasm_exec_cases/wx_libm.nova` (one power of ten per check):
  native 1111111111, wasm 1111111111 both tag modes; old wasm runtime: 9 unresolved imports. The six
  existing cases still give native == wasm in both tag modes.
- All 41 `c01_*golden` pass natively with the new compiler and runtime, tags off and on (82/82). On
  wasm none regressed against the old runtime; two that could not instantiate before
  (`c01_abs_golden`, missing `fabs`; `c01_float_slot_golden`, missing `exp`/`log`) now instantiate.
- Fixpoint `RECONVERGED 89b0218a03b04212`. check_ir_attrs: 0 problems. Prism KATs (tags off): 134/134
  in both memory modes. Sweep (quick tier, `--grep 'weak_|write_raw\(|tls_connect_insecure'`, 90 attempted
  = 90 expected): gate off 83 SAMEOUT, 5 FAILSAME, 2 OFF-CHANGED, both explained (this golden, which
  the old runtime cannot link, and `_f31_scalar_det`, which prints its elapsed ms); tags on 83 SAMEOUT,
  6 SKIP, 1 BOTHWRONG (`_f31_scalar_det`, the same timing line).

**Effect on speed, memory and safety.** Native: none (two functions return 0 instead of nothing).
Wasm: `sqrt`/`fabs`/`floor`/`ceil`/`copysign` become one instruction instead of a host call; a
missing or mismatched runtime symbol now fails CI instead of becoming a 0 or a trap at run time.

**Feeds and limits later phases.**
- The wasm build still has no exact `sin`, `cos`, `tan`, `asin`, `acos`, `atan`, `atan2`, `sinh`,
  `cosh`, `tanh`, `exp`, `log`, `log2`, `log10`, `pow`, `cbrt`, `hypot`, `fma`, `lgamma`, `erf`: they
  trap. A libm port (exact to the native results, e.g. from a permissively licensed libm) removes the
  `TRAPPING` list in the check.
- Running the c01 goldens on wasm shows the wasm value model is far from native beyond missing
  symbols: 17 of 41 goldens pass there with tags off and 18 with tags on (this one included). The shim's `vsnprintf` has no precision, so `%.15g` prints
  `.15g` and every float `str()` is wrong; a boxed float compares unequal to an equal literal (`<` and
  `>` work); big ints, bools compared with ints and some string slices give wrong answers. That is a
  separate wasm-correctness item.
- The OS stand-ins in the shim still answer plausibly instead of failing (`time()` is 0, `getenv` is
  unset, `sscanf` reads nothing); the check does not cover bodies that return a value.
- Found while writing the wasm case, not fixed (compiler, outside 1.7): `floor` and `ceil` of a
  proven float (`floor(sqrt(16.0))`, `floor(copysign(3.0, -1.0))`) return the double's bit pattern
  (4616189618054758400) instead of the int, tags off too. The math-intrinsic inline in the IR
  emitter (`_mintr`, "BEAT C") maps `nova_rt_floor`/`nova_rt_ceil` to `llvm.floor.f64`/`llvm.ceil.f64`
  and marks the result float, but those two builtins return `int`. And a float literal with a negative
  exponent, `2.220446049250313e-16`, lexes as `2.220446049250313 - 16` (= -13.78); `1.0e18` is fine.

### 8.47 Float math builtins: floor/ceil inlined as floats, float arguments read as raw bits, and a float callback summed as ints (Phase 1, 2026-12-14)

**Found by** earlier helpers' census notes (§8.44 write-up and batch notes): five answers that were
wrong in BOTH tag modes, so the reference is the mathematically correct answer, not tags off.
`floor(sqrt(16.0))` printed 4616189618054758400; `math_lerp(1.0, 3.0, 0.5)` and
`lerp_float(1.0, 3.0, 0.25)` gave 1.0; `math_round_to(2.345, 1)` gave 0.0;
`list_product_float([1.5, 2.0])` gave 0.0; `list_sum_by(xs, f)` with a float callback added up
box addresses. A scan of the same families (the raw-double return list, the raw-float-safe
argument list, every runtime `nova_rt_*` that memcpy's a parameter into a double) found four
more with the same defect: `clamp_float`, `math_abs_float` (`math_abs_float(-2.5)` gave -2.5),
`simd_scale` (the factor; `_kat_simd` failed "simd_scale then sum" in both modes) and
`offheap_get_f64` (its raw double result printed as the bits).

**Cause.** Three separate roots.
1. (floor/ceil) The emitter's "BEAT C" math inline maps `nova_rt_floor`/`nova_rt_ceil` to
   `llvm.floor.f64`/`llvm.ceil.f64`, bitcasts the double back to i64 and marks it proven float,
   exactly as for `sqrt`. But `floor`/`ceil` are registered `float -> int` and the runtime returns
   the int64: every consumer read the register as an int and saw the double's bits. The inline
   fires only for a proven raw argument (a float literal, float arithmetic, a math builtin), so
   `floor(x)` of a slot value was right and `floor(sqrt(x))` wrong. `round` and the other table
   entries were correct (`round` is not inlined; the rest return floats).
2. (float arguments) The builtin call edge passes a float register to a `nova_rt_*` builtin as a
   BOX unless the builtin is on `ir_builtin_raw_float_safe`'s list (whose runtime reads its
   argument with `nova_float_arg`, raw bits or box). `math_lerp`, `lerp_float`, `clamp_float`,
   `math_abs_float`, `math_round_to` and `simd_scale` are written ABOVE `nova_float_arg` in the
   runtime (it was defined in the math block, ~15,800 lines in) and memcpy'd the argument instead,
   so they computed on a box address (about 1e-309). `list_product_float` had the same reading
   for its elements after the §8.6 deopt (every element a box). Separately, `math_lerp`,
   `lerp_float`, `clamp_float`, `math_abs_float` and `offheap_get_f64` return raw double bits but
   were missing from `ir_builtin_returns_raw_double`, so their result was typed `val`.
3. (list_sum_by) Registered `fn([T], int) -> int` and summed `nova_uniform_to_int` of each
   callback result. Callback results are uniform (§8.44), so a float result is a box, and the
   checker accepts a float callback there: the sum was the boxes' addresses.

**Fix.**
1. The inline still calls `llvm.floor.f64`/`llvm.ceil.f64` but converts the result with
   `llvm.fptosi.sat.i64.f64` and does not mark it float. The runtime `nova_rt_floor`/`ceil`/`round`
   now convert with a new `nova_f2i_sat` (NaN 0, saturate at either end) that answers exactly as
   the intrinsic does; the old `(int64_t)` cast of an out-of-range double was undefined in C.
2. `i2f`/`f2i`/`nova_float_arg` moved up beside `nova_is_box`, ahead of every reader. The six
   builtins read their float arguments with `nova_float_arg`; `math_lerp` is now one line calling
   `lerp_float` (they were two copies of one formula). `list_product_float` reads elements with
   `nova_elem_to_double`, as `list_sum_float` does. `math_round_to` uses C `round()` (half away
   from zero, the rule it documented) and leaves a non-finite scaled value unchanged, in place of
   `(int64_t)(x + 0.5)` (undefined past the int64 range, and it rounds 0.49999999999999994 up).
   All six join `ir_builtin_raw_float_safe` (a raw register needs no box now), and the five raw
   double returners join `ir_builtin_returns_raw_double`.
3. `list_sum_by` is registered `fn(list(T), fn(T) -> U) -> U` (as `sum` is `list(T) -> T`), so the
   call is typed `val`, and the runtime returns a uniform value with `nova_rt_sum_any`'s rule: the
   wrapping int sum, encoded, when every result is an int; otherwise the double sum of all results
   in a float box. A bool result counts as its 0/1 (`nova_cb_key`).

**Evidence.** Golden `c01_math_float_golden.nova` (27 checks, two negative controls): the old build
(rc_e86 + rt61) fails 22 of 27 with tags on (and the same with tags off); the new build passes 27/27
tags off and on, at -O0, -O1 and -O2, and with NOVA_NO_FULLRC=1. All 44 `c01_*` goldens pass tags
off and on in both memory modes. `_kat_simd` now passes in both modes (failed before). Fixpoint
RECONVERGED 9167e7668c029477. Narrow sweep (`--grep` for the nine builtins plus floor/ceil/round, quick tier, --gate-off-run):
attempted 119 of 119; tags on 113 SAMEOUT, 5 FIXED, 1 BOTHWRONG (`_f31_scalar_det`, its
`elapsed_ms` timing line); gate off 114 OFF-SAMEOUT and 5 OFF-CHANGED, each a tags-off wrong answer
now right (`_fp2` "floor failed" assertion now passes, `_round_probe` and `math_test` print the
floor/ceil ints in place of the bits, `_kat_simd` "simd_scale then sum" passes, and the golden), so
the tool's "SWEEP FAIL" is these five explained changes only. Prism KATs 134/134 tags off, both memory modes.
`check_ir_attrs` 0 problems, `check_wasm_symbols` PASS.

**Effect on speed, memory and safety.** floor/ceil of a proven float stay inlined (roundsd plus a
saturating cvttsd2si, what C emits for `(long)floor(x)`). The six float builtins now take raw
registers without a box allocation per argument. `list_sum_by` returns a uniform value, so an int
sum is decoded at its use (one shift) where it was used raw. Two undefined float-to-int casts in
the runtime are gone.

**Feeds and limits later phases.** Found, not fixed (same answer in both modes): an INT argument to
a builtin's float parameter is passed raw and read as double bits (`sqrt(16)` prints
8.89e-162, `math_lerp(1, 3, 0.5)` prints 1). A blanket int-to-float promotion at the builtin edge
is wrong for `pow`, which is registered float but computes `pow(2, 10)` as the int 1024 from two
raw ints, so it needs a per-builtin decision. `nova_rt_float_to_int` (`int(x)`) still casts an
out-of-range double with `(int64_t)` (undefined in C); `nova_f2i_sat` is the fix when its
saturating answer is accepted. `simd_*` kernels refuse a boxed list (a list literal) and answer an
empty list or 0.0 by design (`simd_sum(simd_scale([1.0, 2.0], 2.0))` is 0.0).

### 8.48 A signed float exponent lexed as a subtraction, 48 unit builtins defined `void` but called `call i64`, and weak_alive printing 1/0 (Phase 1, 2026-12-14)

**Found by** earlier Phase 1 helpers, while reading wrong answers that were wrong in both tag modes:
`2.220446049250313e-16` evaluated to about -13.78, `str(buf_append(b, "x"))` printed 1, and
`str(weak_alive(w))` printed 1 rather than true.

**Cause 1 (lexer).** The number loop took `e`/`E` as a number character but not the sign after it, so
`2.2e-16` lexed as FLOAT `2.2e` then `-` then INT `16`; `1e-30` was `1.0 - 30`. `1.0e18` worked only
because no sign follows. Real code was affected: std/game2d/raycast2d compares `> 1.0e-10` (so against
-9.0) in seven places, std/numeric/newton uses `< 1e-30` and `< 1e-20` (never true), and
`_eps_test`/`_sci_test` printed `eps1=-9.0`, `x=3.98...`, `y=-5.49...`. The loop also accepted any
`e`, so `3e` with nothing after it was a FLOAT, and a second `e` or `.` after an exponent was kept.

**Cause 2 (unit builtins).** The live IR emitter calls every builtin through the generic
`call i64 @nova_rt_X(...)` site. 48 of the 1,300 runtime names that resolve_runtime_fn maps builtins
to were declared `declare void` and defined `void` in nova_runtime.c (buffer_append*, buf_clear,
log_*, tcp_close, deprecated_warn, assert, exit, bytes_set, deque/pq/smap/lru/ringbuf/counter
mutators, ptr_write, free_raw, weak_invalidate, stack_enter/exit, set_arena_mode, ...). A `call i64`
of a void function reads whatever the C body left in the return register: `buf_append` gave 2,
`buf_append_int` gave a heap address (93935236351280), and `str([buf_append(..), ..])` then walked
that address as a value and hung. On wasm, wasm-ld replaces each such call with a signature-mismatch
trap. tools/check_wasm_symbols.py did not see it: it compares the `declare` with the definition,
and both said void; the disagreement is between the declare and the call site.

**Cause 3 (weak_alive).** weak_alive is registered `nt_bool()` and returns a raw C 0/1, but the IR's
result kind for a builtin comes from a hand-written list in ir_infer (`rtype = "bool"`), which did not
name nova_rt_weak_alive, so its register was untyped and str() went to any_to_str (1/0, both modes).

**Fix.** (1) `_lex_exp_len` recognises an exponent only as `e`/`E` followed by a digit, or by `+`/`-`
and a digit, and the number loop consumes the marker with its sign; at most one exponent, and no `.`
after it. An `e` that no digit follows ends the number, so `4-e` and `2.0 - e` still subtract a
variable `e`. (2) The 48 runtime functions return `int64_t 0` (the unit value), every `return;` in
them became `return 0;`, both declare lists (ire_line and emit/cg) say `i64`, and the three
emitter-internal `call void` sites (stack_enter, stack_exit, set_arena_mode) are `call i64`. This is the
same rule §8.46 applied to sleep and write_raw. prof_dump/cov_dump are also passed to atexit, which
takes `void(void)`, so each gets a static `void` wrapper rather than a cast (calling through a
mismatched pointer is UB). check_wasm_symbols.py gains a source-only step that fails on any builtin
declared void (VOIDCALL), with a planted negative control and a floor on how many builtin names it
parsed; it reports 48 on the old source, 0 now. (3) nova_rt_weak_alive joins the bool-result list.
(Found on the way and fixed, 4 lines: buf_to_str consumes its buffer and sets cap 0, and
nova_buffer_grow doubled 0 forever on the next append; it now starts a consumed buffer at 64 and
stops doubling before signed overflow.)

**Evidence.** Goldens: c01_lex_float_exp_golden 14 checks (old: 9 FAIL, both modes),
c01_unit_result_golden 17 (old: 3 FAIL then a hang, killed by the timeout, every mode),
c01_weak_alive_bool_golden 5 (old: 5 FAIL, both modes); all pass on the new build tags off and on,
-O0 and -O2, and NOVA_NO_FULLRC=1. Sweep (quick tier with a narrow grep for the 46 unit builtins'
surface names other than exit/assert, signed-exponent literals, weak_alive, raycast2d and newton, plus
tcp_test and bytes_test): attempted 127 = expected 127; tags on SAMEOUT 117, FIXED 5 (_eps_test,
_sci_test and the three goldens), BOTHWRONG 3 and BOTHWRONG-WORSE-NOISE 2 (all five print elapsed
times). Gate off: OFF-SAMEOUT 117, OFF-CHANGED 10, each explained: the three new goldens, _eps_test
and _sci_test (now the right values), and _f31_scalar_det, bench_track8, bench_track8_big and the
csv/ini/properties KAT audits (elapsed_ms only). check_wasm_symbols PASS (1,456 declares, 1,300
builtins, 0 void); check_ir_attrs 0 problems; Prism KATs 134/134 in both memory modes; all 46 c01_ goldens pass
tags off and on. RECONVERGED
23f34a118d8d1c0f.

**Effect on speed, memory and safety.** None measurable: a unit builtin now sets one register.
Safety improves: a unit result is a defined 0 instead of register garbage that could be a pointer,
and wasm no longer traps on 48 builtins. The lexer change only affects tokens that were wrong.

**Feeds and limits later phases.** 85 other builtins are registered `nt_bool()` but absent from
the same hand-written bool list (is_digit, isnan, str_is_*, list_is_*, dict_has_key, smap_has, ...),
so str() of each prints 1/0 in both modes, and a bool read back from a dict prints 1. §8.22 chose to
type bool builtin results "int" so the two modes agree; the root fix (derive the IR result kind from
the registration) changes gate-off output for those programs and is a decision for the lead.
resolve_runtime_fn maps `chan_for_recv` to nova_rt_chan_for_recv, which has no `declare` and no
type registration, so the entry is unreachable (a dead table line).

### 8.49 Consumer edges: the int-position inventory, and extern C functions (Phase 1, 2026-12-14)

**Found by** roadmap item 1.5 ("remaining consumer edges, starting with builtins that take a raw
int position"). The item asked for an inventory first: for every runtime function the compiler
can call, which int parameters its C body reads as a raw C integer, and what the call edge passes
there from (a) a typed int and (b) a shared (`any`) value. The inventory was built mechanically,
then a golden called every builtin it could with both kinds of argument.

**How the inventory was built.** Three mechanical passes, all with a scratch build of the
compiler (not committed):

1. *Registration dump.* `ir_seed_builtin_int_abi` printed every stdlib registration as
   `name | runtime symbol | parameter kinds` (1,332 registrations). A script replayed the seeding
   rule on it (same symbol, same arity, plain `nt_int()` at the position, every surface name
   agreeing).
2. *Corpus edge dump.* The call edge printed every argument that is proven shared (`any`/`val`)
   and reaches a `nova_rt_` call WITHOUT being decoded, with the callee position and the call's
   argument count. All 4,511 test programs were compiled with tags on (2,116 print at least one
   such edge; 11,194 lines). Each undecoded position was joined with its registered kind.
3. *Golden.* Every builtin with an int parameter whose other parameters are strings, lists,
   floats or bools and that has no side effect (files, sockets, processes, time, randomness and
   handle-based families left out), plus a hand list for the families the filter drops (bytes,
   atomics, typed arrays, datetime) and for the calls the IR builder emits itself (`x[a:b]`,
   `a..b`, `s * n`, `[v] * n`, `a ** b`, `xs[i]`, `xs[i] = v`), called once with typed ints and
   once with dict values, compared with the tags-off answer.

**The inventory.**

| What the call edge sees | Positions | Typed int argument | Shared argument | C body | Status |
|---|---|---|---|---|---|
| Registered plain `nt_int()`, every surface name agrees | 428 positions in 345 symbols | passed raw | decoded (`@bpint@`, §8.15) | reads raw | complete; 213 positions (169 symbols) called by the golden, all pass |
| Registered `nt_int()` but the C body reads the bits as a shared value (`ir_builtin_int_param_read_uniform`) | 15 positions in 14 symbols (`tarray_set/fill/push`, `count_where_gt/lt`, `split_when`, `zip_with_default`, ...) | tagged (§8.20) | passed as is | decodes, compares with elements, or stores | complete; covered by `c01_builtin_int_arg_golden` and `_kat_typedarray` |
| Registered `nt_int()`, value travels raw in `any` registers (`ir_builtin_int_param_pass_raw`) | 1 (`kill`'s pid) | raw | raw | reads raw | by design (§8.18) |
| Registered `nt_int()` with disagreeing surface names (arity or kind) | 0 | | | | none exist today |
| Registered sized int (`u8` .. `i64`) at a parameter | 0 | | | | none exist today |
| Call with an argument count other than the registered one | 0 | | | | the type checker rejects every such call (`list_nth` takes its default explicitly) |
| Calls the IR builder emits itself: `slice_any` (1, 2), `range_from_to` (0, 1), `int_pow`, `repeat`, `list_repeat`, `list_create_filled` | 8 | raw | decoded (hand seeds or registration) | reads raw | complete; all in the golden |
| Index edge: `nova_rt_index_get/set` (and the `_r` forms) | 2 | raw (`ridx`, §8.20) | passed as is | the runtime decodes a shared index | complete; in the golden |
| Registered `any` and read raw by the C body: pids (`mailbox_of`, `pid_send`, `exit_reason`), addresses (`ptr_*`, `free_raw`, `memset_unsafe`, `str_from_cstr`), remote handles | about 30 | not tagged (FFI no-tag list, C01_FFI_NO_TAG_LIST.md) | passed as is | reads raw | consistent: their producers (`spawn`, `ptr_*`, `alloc_raw`, `remote_*`) hand the value raw in an `any` register (§8.19 open list). Not a consumer-edge gap; it closes when those producers are typed (Phase 2) |
| Registered `any`, a heap object (bytes, typed array, deque, tensor, ...) | the other reg-any positions | pointer | pointer | reads the pointer | not an int; same bits in both forms |
| **Extern C function, param declared `int`, `bool` or a sized int** | every declared extern (38 test programs; forge declares 22) | raw, **except a wrapped extern with a shared caller elsewhere: tagged** | **passed tagged** | reads raw | **fixed here** |
| Dynamic `**` (`any ** any`) | `nova_rt_pow` | | float parameter | reads float bits or guesses int | **open, wrong in both modes** (below) |

The compact list of every registered int position (symbol and parameter indexes; `*` = called by
the golden) is in the appendix at the end of this section.

**Cause.** One edge was left: a declared `extern fn`. The call edge decodes a shared argument
into a user function's declared `int` param through `@pdecl@`, but `@pdecl@` was seeded only for
NOVA functions (`all_fns`), never for externs, so the extern branch fell back to the call-site
union `fpt`, which is "any" as soon as one caller passes a shared value. `unsafe labs(d["a"])`
with `a = -7` passed the tag -13 and printed 13; `toupper(d["c"])` returned 195 for 97. A second
fault sat beside it on the producer side: an extern whose C signature needs a marshaling wrapper
(`abs(n: i32)`) is called by the wrapper's name `nova_ffi_abs` (`ir_ffi_wrapped`), but the "never
tag into an extern" guard is keyed `@extern@<name>`, so with one shared caller anywhere in the
program a TYPED `abs(-7)` was tagged too and printed 13. A `nova_rt_` symbol declared `extern` in a
module (forge's `nova_rt_os_random(n: int)`, `nova_rt_task_on_exit_close(fd: int)`) took the
registry branch, which has no entry for unregistered symbols.

**Fix.** One rule, at the seeding of the call-edge facts, not per extern:
- `ir_ffi_int_type(t)` names the declared types that cross the C boundary as a raw integer (`int`,
  `bool`, the sized ints, `int32`). It replaces the inline test of §8.36's extern return rule, so
  params and returns use one definition.
- In the gated seeding block, every extern param gets `@pdecl@<name>#<i>` = `int` when its
  declared type passes that test, else `ffi`, and the same key under `nova_ffi_<name>`. The call
  edge's existing declared-kind rule then decodes a shared argument into an `int` param and leaves
  every other param as it is.
- `@extern@nova_ffi_<name>` is seeded beside `@extern@<name>`, so the producer row's "never tag into
  an extern" guard holds for wrapped externs.
- At the call edge, a `nova_rt_` callee that is a declared extern takes the declared-kind rule, not
  the registry's: the module's declaration is the ABI that call uses (the producer row already
  treats it so).

**Evidence.** New golden `c01_consumer_edges_golden.nova` (370 checks: 172 builtins twice, plus 26
for other sources of a shared int: untyped params, lambda params, a struct `any` field, Result and
Option payloads, a channel, a loop variable, a boxed big int, and plain and wrapped externs with
typed and shared callers in one program). Old build (rc_e86 + rt61): tags off 370/370, tags on 9
fail (every shared-argument extern check, and the typed wrapped-extern ones). New build: 370/370
tags off and on, at -O0, -O1 and -O2, and with NOVA_NO_FULLRC=1. Every C-01 golden (44, this one
included) passes tags off and on in both memory modes. Gate-off IR byte-identical to the old build
for the golden and all 38 test programs that declare an extern (every new key is read only by a
gated row). Fixpoint 6ac59896d875151f. Sweep (quick tier plus every program that declares an extern or imports forge_pg,
forge_http_client, forge_auth or forge_tls; 148 programs, attempted == expected): tags off SAME 147
and FAILSAME 1 (`ffi_unsafe_required_test`, which must fail to compile) in both memory modes; tags on
SAMEOUT 116, FIXED 1 (the new golden), SKIP 31, none worse, SWEEP PASS. The 31 skipped are FFI and
wasm programs whose reference does not link in the sweep (a C companion file, sqlite, a wasm host);
the six FFI ones with a companion in test_programs (`ffi_test`, `ffi_full_test`, `ffi_byval_abi_test`,
`ffi_linksrc_test`, `_kat_ffi_float_ret`, `_ffi_byval`) were linked by hand: tags on matches tags off
with the old and the new build, and tags-off output is unchanged.

**Effect on speed, memory and safety.** Gate off: none (same IR). Gate on: one `nova_rt_untag_int`
call per shared argument into an extern's integer param; a typed argument is unchanged. Memory:
none. Safety: an extern C function no longer receives a tagged integer, which for a length, an
index, a file descriptor or a flag is a silent wrong value handed to code outside NOVA's checks.

**Found, not fixed (out of this item's scope, both wrong in both modes):**
- `any ** any` lowers to `nova_rt_pow` (`ir_op_method`: the left operand is not proven int), whose
  result is typed float. Its runtime guesses "both ints" from the bit patterns and returns a raw
  int, which the caller then reads as double bits: `d["a"] ** d["a"]` with a = 3 prints
  1.33e-322 tags off and 4.07e-318 tags on. A typed left operand takes `nova_rt_int_pow` and is
  right (in the golden). Needs a dynamic pow whose result is a shared value.
- `math_round_to(3.14159, 3)` returns 0.0 in every build: its runtime reads the float parameter
  with `memcpy` (raw double bits), but it is not on `ir_builtin_raw_float_safe`'s list, so the call
  passes a float box and the pointer bits are rounded. Using `nova_float_arg` in its body would fix
  it. Left out of the golden so it does not record a wrong answer.
- `[1, 2].take(n)` (a method name that is not a builtin) compiles to a call to an undefined
  `@nova_rt_take` and fails at link time instead of a compile error.

**Feeds and limits later phases.** The inventory shows the registered-builtin int edge is
complete for today's registry; what keeps it complete is the agreement rule plus the arity check
(a new registration with a disagreeing name marks nothing rather than something wrong) and the
read-uniform list, which still has to be extended by hand when a builtin that reads an int
parameter as a shared value is added. Phase 2 (typed handles) retires the reg-any raw-handle
rows: once `spawn`, `ptr_*` and `remote_*` return typed handles, their consumers can be registered
`int` and fall under the decoded row. The two dumps used here (registration and undecoded shared
edges) are a cheap rerun whenever the registry grows.

**Appendix: registered int positions** (runtime symbol without the `nova_rt_` prefix, parameter
indexes; `*` = called by the golden).

Decoded at the call (`@bpint@`): alloc_raw(0), arena_alloc(1), arena_scope_exit(0), arr_add(0,1), arr_create(0), arr_dot(0,1), arr_fill(0,1), arr_free(0), arr_get(0,1), arr_set(0,1,2), arr_size(0), atomic_add(1)*, atomic_cas(1,2), atomic_new(0)*, atomic_set(1), bin(0)*, buffer_append_char(1), buffer_append_int(1), buffer_create_cap(0), bytes_append(1)*, bytes_create(0)*, bytes_get(1)*, bytes_set(1,2)*, bytes_slice(1,2)*, bytes_view(1,2), center(1,2)*, channel_bounded(0), channel_recv_timeout(1), char_at(1)*, checked_add(0,1)*, checked_mul(0,1)*, checked_sub(0,1)*, chmod(1), chr(0)*, clz(0)*, counter_add(2), counter_most_common(1), cov_get(1), cov_hit(1), cov_mark(1), cstr_to_string(0), ctz(0)*, dap_breakpoint(1), datetime_add_days(0,1)*, datetime_add_hours(0,1), datetime_day(0), datetime_diff(0,1), datetime_format(0), datetime_hour(0), datetime_minute(0), datetime_month(0), datetime_second(0), datetime_weekday(0), datetime_year(0), dbg_hook(1), dbg_push_frame(2), dbg_remove_bp(0), dbg_set_bp(1), deque_get(1), ecs_destroy(0,1), ecs_entity(0), ecs_get(0,1), ecs_has(0,1), ecs_query(0), ecs_set(0,1), exit(0)*, f32_from_bits(0), file_chmod(1), file_close(0), file_eof(0), file_flush(0), file_read_bytes(0,1), file_read_line(0), file_seek(0,1), file_tell(0), file_write(0), float_from_bits(0)*, from_codepoint(0)*, gcd(0,1)*, gpu_alloc(0), gpu_free(0), gpu_kernel_run(1,2,3), gpu_read(0,1), gpu_write(0,1,2), hex(0)*, hot_call0(0), hot_call1(0), hot_call2(0), hot_call3(0), hot_reload(0), hot_reload_path(0), hot_sym(0), hot_unload(0), htonl(0)*, htons(0)*, http_accept_raw(0), http_close(0), http_listen(0), http_read_request(0), http_send_raw(0), int_pow(0,1)*, int_to_binary(0)*, int_to_float(0)*, int_to_octal(0)*, io_poll_add(0,1,2), io_poll_close(0), io_poll_remove(0,1), io_poll_wait(0,1), io_set_nonblocking(0), iter_range(0,1), iter_range_step(0,1,2), iter_skip(1), iter_take(1), lcm(0,1)*, list_chunk(1)*, list_combinations(1)*, list_create_filled(0)*, list_cycle(1)*, list_cycle_n(1)*, list_drop(1)*, list_drop_last(1)*, list_drop_right(1)*, list_each_cons(1)*, list_enumerate_from(1)*, list_every_nth(1)*, list_filled(1)*, list_flatten_depth(1)*, list_flatten_n(1)*, list_group_by_mod(1)*, list_group_by_size(1)*, list_head(1)*, list_insert(1)*, list_insert_at(1)*, list_insert_at_index(1), list_max_n(1)*, list_min_n(1)*, list_nth(1)*, list_nth_last(1)*, list_nth_or(1)*, list_of_range(0,1)*, list_partition_at(1)*, list_range(0,1,2)*, list_range_inclusive(0,1)*, list_range_step(0,1,2)*, list_remove_at(1)*, list_remove_at_index(1)*, list_repeat(1)*, list_repeat_val(1)*, list_replace_at(1)*, list_rotate(1)*, list_rotate_left(1)*, list_rotate_n(1)*, list_rotate_right(1)*, list_sample(1), list_sample_indices(1), list_slice(1,2)*, list_slice_from(1)*, list_sliding_max(1)*, list_sliding_min(1)*, list_sliding_window(1)*, list_split_at(1)*, list_swap(1,2)*, list_swap_at(1,2)*, list_tail_n(1)*, list_take(1)*, list_take_every(1)*, list_take_last(1)*, list_take_right(1)*, list_windowed(1)*, list_windows(1)*, list_windows_sum(1)*, list_windows_with_step(1,2)*, list_without_index(1)*, log_set_json(0), log_set_level(0), lru_create(0), math_clamp(0,1,2)*, math_factorial(0)*, math_fib(0)*, math_fibonacci(0)*, math_gcd(0,1)*, math_is_prime(0)*, math_lcm(0,1)*, math_pow_int(0,1)*, math_round_to(1), math_sign(0)*, memcpy_unsafe(2), memset_unsafe(1,2), mmap_byte(1), murmur3(1)*, node_accept(0), node_close(0), node_connect(1), node_listen(0), node_recv(0,1), node_send(0), ntohl(0)*, ntohs(0)*, oct(0)*, offheap_create(0), offheap_get(1), offheap_get_f64(1), offheap_set(1,2), offheap_set_f64(1), os_random(0), pad_left(1,2)*, pad_right(1,2)*, pbkdf2_sha256(2,3), pfor(0,1), popcount(0)*, pq_push(1), proc_close_stdin(0), proc_read_stdout(0), proc_wait(0), proc_write_stdin(0), process_demonitor(0), prof_stop(0), ptr_add(1), ptr_write_u16(1), ptr_write_u32(1), ptr_write_u64(1), ptr_write_u8(1), random_bytes(0), random_int(0,1), range(0)*, range_step(0,1,2)*, recv_begin_timed(0), remote_bind(0), remote_connect(1), remote_listen(0), repeat(1)*, ringbuf_create(0), rng_int(1)*, rng_new(0)*, rotl(0,1)*, rotr(0,1)*, sched_spawn_on(0), secure_bytes(0), set_arena_mode(0), sha256_bytes(1), sleep_ms(0), slice(1,2)*, socket_option(0,2), stack_set_max(0), stdin_read_n(0), str_byte_at(1)*, str_caesar_cipher(1)*, str_center(1)*, str_center_pad(1)*, str_center_pad_with(1)*, str_center_with(1,2)*, str_char_at(1)*, str_chop(1)*, str_codepoint_at(1)*, str_count_char(1)*, str_delete_at(1)*, str_drop(1)*, str_excerpt(1)*, str_format_int(0,1)*, str_from_char_code(0)*, str_insert(1)*, str_insert_at(1)*, str_left(1)*, str_ljust(1)*, str_mask(1)*, str_mask_middle(1)*, str_mul(1)*, str_overlay(2)*, str_pad_both(1)*, str_pad_center(1)*, str_pad_left(1)*, str_pad_left_char(1,2)*, str_pad_right(1)*, str_pad_right_char(1,2)*, str_pad_right_with(1)*, str_remove_char(1)*, str_repeat(1)*, str_repeat_char(1)*, str_repeat_each(1)*, str_repeat_n(1)*, str_replace_n(3)*, str_right(1)*, str_rjust(1)*, str_split_at(1)*, str_split_every(1)*, str_split_n(2)*, str_tab_to_spaces(1)*, str_take(1)*, str_to_int_or(1)*, str_truncate(1)*, str_truncate_ellipsis(1)*, str_word_at(1)*, str_wrap(1)*, str_wrap_at(1), str_zfill(1)*, tarray_get(1)*, tarray_getf(1), tarray_new(0,1)*, tarray_of_list(0), tarray_set(1)*, tarray_setf(1), task_cancel_exit(0), tcp_accept(0), tcp_close(0), tcp_connect(1), tcp_listen(0), tcp_peer_addr(0), tcp_peer_port(0), tcp_recv(0), tcp_recv_bytes(0), tcp_send(0), tcp_send_bytes(0), tcp_wait_readable(0,1), test_run_tap(2), tls_accept(0), tls_alpn(0), tls_close(0), tls_connect(1), tls_connect_alpn(1), tls_connect_insecure(1), tls_listen(0), tls_listen_alpn(0), tls_recv(0,1), tls_send(0), tls_upgrade(2), to_hex(0)*, udiv(0,1)*, udp_bind(0), udp_recv(0), udp_recv_from(0), udp_send(0,2), uge(0,1)*, ugt(0,1)*, ule(0,1)*, ult(0,1)*, umask(0), urem(0,1)*, ushr(0,1)*, wasm_free(0), wasm_run(0), ws_close(0), ws_init(0), ws_recv(0,1), ws_send(0), ws_upgrade(0)

Read as a shared value (`ir_builtin_int_param_read_uniform`, tagged at the call): bench_run(2), ecs_set(3), list_chunk_by_sum(1), list_count_where_gt(1), list_count_where_lt(1), list_find_all_indices(1), list_indices_where_gt(1), list_skip_while(1), list_span_indices(1), list_split_when(1), list_zip_with_default(2,3), tarray_fill(1), tarray_push(1), tarray_set(2)

Passed raw (`ir_builtin_int_param_pass_raw`): kill(0)

### 8.50 Imported modules' top-level variables are set up at first use, and a module cell no longer frees a value a reader still holds (Phase 1, 2026-12-14)

**Found by** roadmap 1.6 phase C (MODULE_STORAGE §11, open question 1 of §8.45). The owner chose
"first-use setup": an imported module's top-level variable is initialized lazily, per variable, the
first time it is read or written, under a once-lock, and an initializer that needs itself is a
cycle error naming the variable. Main-file module variables keep their eager order. Open question 2
(heap values across processes) was left to this unit to decide.

**Cause.** An imported module's top-level statements never run (an import contributes declarations
only), so a computed top-level variable of that module had no value its functions could see. Phase A
turned every such use into a compile error, E1015 (`parse_module_program` ran
`check_module_var_reads`); before that, a read gave 0 or "" and a write was lost. Ordinary library
state (a computed table, a counter, a cached config) could not be written in a module at all.
A second cause, found while deciding question 2: the §8.45 cell dropped its reference to the value it
replaced. A read hands the value out borrowed (compiled code takes no reference for a value it only
reads or keeps in a local), so the replaced value could be freed while a reader still used it. Measured
on the base build, one process, tags off and on, both memory modes: `let f = G` (a float module
variable), then a function sets `G` twice, and `print(f)` printed `1.0` (a reused box) instead of
`3.5`. Another process reading while one writes is the same race.

**Fix.**
- Which variables (compiler, `import_var_table`). An imported module's computed top-level variables
  (same selection as the main file's, `_module_computed_vars`, now also returning each initializer)
  that one of its functions names, and transitively every one such an initializer names, since the
  initializer runs as a function of its own. Each gets a cell numbered after the cells already
  declared (`b.ir_mvar_cells`: id, display name `module.X`, line, initializer); the main file's cells
  are numbered after all imports' (`module_var_table(stmts, first_id)`). While a module's functions
  are lowered, `b.ir_mvars` is that module's table and is restored after, so a module never resolves
  a name to another module's or the main file's cell. A name used only by an initializer (a baked
  list, a constant) is added to the module's referenced names so it is baked as for a function.
- Initializer. For each variable, `compile_module_ir` makes `fn __nova_mvinit_<id>()` whose body is
  the bare assignment `X = <its declaration's value>`. `ir_lower_function` sets `b.ir_mvar_init` to X
  for that function only (a lambda inside it gets ""), and `ir_mvar_store` then emits
  `nova_rt_mvar_init` instead of `nova_rt_mvar_set`; `ir_infer_one` gives it the same `_fbox`/`_bbox`/
  `_itag` forms as a write. `nova_rt_mvar_declare` takes a fourth argument, the initializer's address
  (`fn_ptr_of`), 0 for a main-file variable.
- E1015 removed: `parse_module_program` and `check_module_var_reads` are gone (one `parse_program`
  for main files and modules). `NOVA_CHECK_IMPORTS=1` binds each module variable before checking the
  module's bodies, as the main file does.
- Runtime state machine (per cell): UNSET -> RUNNING (one task wins a compare-and-swap and records its
  token) -> READY, or FAILED. `nova_rt_mvar_get` and a write take the slow path only when the state is
  not READY; for an imported cell (`init_fn != 0`) `nova_mvar_force` runs the initializer or waits.
  A write sets the variable up first, then replaces its value (Java's rule for a static field put).
  Other tasks wait without blocking a carrier (a green task re-queues itself, a thread yields, then
  sleeps 0.5 ms, as `select` does).
- Cycles. Same task: the cell is RUNNING and owned by this task's token; the message walks this
  task's chain (`mvar_init_top`, then each cell's `parent`): "module variable 'm.CY_A' is used while
  its own initializer is running (initialization cycle: m.CY_A -> m.CY_B -> m.CY_A)". Across tasks
  (A sets up X and waits for Y while B sets up Y and waits for X): every waiter records
  {token, cell} under a short spin lock and first walks the owners' waits; the second waiter finds
  itself and stops ("... through another process (initialization cycle across processes)"). A write
  during the variable's own setup is the same cycle. All errors go through `nova_panic`: fatal on the
  main thread (exit 1), contained in a spawned process.
- Faults inside an initializer. A nested fault boundary (the `nova_rt_defer_drain` pattern: save the
  task's `jmp_buf`, `switch (setjmp(...))`, restore) marks the cell FAILED and passes the fault (1)
  or kill (2) on to the task's own boundary, so a waiter or a later reader stops with "module variable
  'm.FA' has no value: its initializer failed" instead of waiting forever.
- Heap values (question 2, decided: retire, no lock on the data path). A per-cell lock cannot make a
  borrowed read safe, because the reader keeps the pointer after the runtime call returns and the
  runtime cannot see it. So the cell *retires* a replaced value: it keeps its reference instead of
  dropping it. `x = x` gives back the reference it just took. A reference the cell takes is capped at
  2^30 per object (`nova_mvar_retain`), so storing one object over and over cannot overflow its 32-bit
  count. Bools use two shared boxes (`nova_mvar_bool_box`), so a toggled flag allocates nothing.
  Values are published with release and read with acquire, so a process that sees a value sees the
  object its writer built. Single-process code pays nothing extra: a read is one acquire load of the
  state, a compare and the value load; a write adds one load of `init_fn` and skips the old
  `rc_dec`.
- Two new task fields (`NovaTaskState.mvar_token`, `mvar_init_top`), appended at the end.

**Evidence.**
- Golden `c01_modvar_init_golden.nova` with fixture `c01_modvar_init_fixture.nova` (the fixture logs
  each initializer that runs), 20 checks: main-file variables set up eagerly in order; no initializer
  before first use; first read runs it, second does not; an initializer reading a variable already set
  up; an initializer setting up the variable it reads (log `A,B,X,Y`); a write before the first read
  runs the initializer first, then the write is kept; float, string and bool read and written; a
  spawned process sets up and writes a variable and the main process reads the value; four processes
  racing to set up one variable see one value and its initializer ran once; an untouched variable and
  the module's own top-level statements (`mi_note("TOP")`, `MI_A = 999`) never ran. Old build
  (rc_e87 + rt62): rejected at compile time with E1015 (16 messages), tags off and on, so 0 of 20 run.
  New: 20/20 tags off and on, at link -O0, -O1 and -O2, default memory mode and `NOVA_NO_FULLRC=1`
  (tags off and on); 20 more runs each tags on (green) and tags off with `NOVA_GREEN=0` (OS threads),
  all pass.
- Negative: correctness row `modvar_import_cycle` (err, with `.errre` matching the full cycle
  message): prints `before`, then stops with exit 1 and the message, never `unreachable`. Ad hoc
  (not committed): the same cycle first used in a spawned process is contained (main continues); a
  panicking initializer in a spawned process makes the main thread's later read stop with "its
  initializer failed"; a two-process cycle (each initializer sleeps, then reads the other's
  variable) stops with the across-processes message instead of hanging.
- Correctness row `modvar_import_write` flips from err (E1015) to out (prints `2` then `5`: the
  initializer runs at first use, the write is kept). `_modvar_import_neg.nova` and its fixture, the
  E1015 negative of `_neg_type_tests.ps1`, are removed: that case now compiles and is a positive check
  in the golden.
- The borrowed-read probe above prints `3.5` / `5.5` with the new runtime, tags off and on, both
  memory modes (was `1.0`). A probe that copies a module bool, string and float into locals and
  reassigns the locals leaves the module values intact.
- Every `c01_*` golden and `module_var_scope_golden`: 50 programs x tags off/on = 100/100 pass with
  the final compiler.
- Sweep (quick tier plus `--grep '(?m)^[A-Za-z_]\w* = |modvar|module_var'`, `--gate-off-run`): 174
  attempted of 174. Tags off, both memory modes: 170 OFF-SAMEOUT, 2 FAILSAME (`http_test`, and the
  golden's fixture under its first name, renamed during the run), 1 OFF-CHANGED (`_f31_scalar_det`,
  its elapsed-ms line, timing noise, as in §8.45), 1 EXIT (the new golden: the old build rejects it
  with E1015, by design). Tags on: 170 SAMEOUT, 1 FIXED (`_f31_scalar_det`, the same timing line),
  3 SKIP (the golden, its fixture, `http_test`). The tool prints SWEEP FAIL only because of the
  expected EXIT.
- Prism KAT directory, tags off: 134 of 134 passed in the default memory mode and 134 of 134 with
  `NOVA_NO_FULLRC=1`.
- `check_ir_attrs.py`: 0 problems. `check_wasm_symbols.py`: PASS (1460 declared functions, the four
  new `nova_rt_mvar_init*` and the 4-argument `nova_rt_mvar_declare` included). Fixpoint:
  `RECONVERGED 08195de11f276ffe`.

**Effect on speed, memory and safety.** Programs with no module variable: IR unchanged. Main-file
module variables: the declare call gains an argument, reads and writes cost the same (10M int
read-plus-write iterations at -O2: 311 ms tags off, 167 ms tags on, base 353 / 177 ms; 5M float
writes: 504 / 572 ms, base 580 / 564 ms). An imported module's variable costs one initializer run
per program, then the same fast path. Memory: a replaced value that nothing else references is no
longer freed; measured on 5M float writes, peak memory is the same as the base (about 450 MB, both),
because the base already never freed those boxes (each `FV + 1.0` result keeps its producer's
reference). Safety: a read can no longer see a freed value through the cell (single process or
several); a cycle stops with its chain instead of reading 0 or hanging; a failed initializer stops
later users instead of hanging them.

**Feeds and limits later phases.**
- Semantics of an imported module, now stated: only each variable's own initializer runs, at first
  use. Other top-level statements of the module never run, including ones that write a variable
  (`MI_A = 999` in the fixture is ignored), as was already true for baked lists and dicts.
- Concurrent mutation of one shared heap value (two processes pushing into one module list) is not
  made safe: that is the share-or-copy question of the N>1 work (roadmap Tier 4), shared with baked
  lists. `x += 1` from two processes can lose an update: each read and each write is atomic, the
  pair is not.
- A hardware stack overflow inside an initializer on a fiber is caught by the fiber entry, not by
  the initializer's boundary, so that cell stays RUNNING and a later user waits (the software stack
  guard, the usual path, goes through `nova_panic` and is handled).
- Typed cells (the §8.45 follow-up) would remove the float boxes, and with them most retired values.
- Found, not fixed: a `-> bool` function that returns a dynamic bool box (a module variable, a dict
  value, a generic field) hands the box to its caller, which reads any box as true (`str(f())` prints
  `true` for a false box, tags off; tags on the return edge's `nova_rt_uniform_to_bool` passes boxes
  through by design). Reproduced on the base build with a main-file module variable. The golden reads
  its bool through `str()` inside the module to stay on this unit's cause. Likely fix: decode a bool
  box at the `-> bool` return edge in both modes.

### 8.51 Builtin result kinds come from the type registration; int(float) saturates (Phase 1, 2026-12-14)

**Found by** the lead's C-01 census of builtin results (the "kinds" helper task): ir_infer_one decided a builtin's
result register kind ("int", "bool", ...) from three hand lists that had drifted from the type registration in
ti_build_stdlib / ti_build_stdlib_ext. Separately, `int(x)` on a float did a raw C cast, which is UB for NaN,
±inf and anything outside the i64 range.

**Cause.** Two sources of truth for one fact. The checker typed about 85 builtins as `bool`, but
ir_seed_builtin_int_abi mapped a `bool` registration to the "int" kind, and only the builtins on a hand bool list
(starts_with and similar) got the "bool" kind. Effects:
- In both tag modes, every unlisted bool builtin (ult, math_is_prime, str_is_digit, list_any, list_all,
  dict_has_value, and the rest) printed as 1/0 under `str()`, in f-strings, and inside lists and dicts.
- With tags on, the hand-listed bools were wrong in dynamic arithmetic, as dict keys and list indexes, and in
  the dynamic abs/min/max: a raw 0/1 reached a slot that expects a tagged int, so `n + starts_with(..)` gave 5
  and `{starts_with(..): x}` gave the key 0.
- Seven builtins that really are predicates were registered `int`: path_exists, is_ok, is_err, is_some,
  is_none, iter_any and iter_all. nova_rt_set_add always returned 0, though STDLIB_API.md says it returns true
  when the item is newly added.
- nova_rt_float_to_int, nova_rt_to_int (float box and magnitude paths) and the format `d` spec cast a double
  to int64_t directly.

**Fix.**
- `ir_seed_builtin_abi(frt, tags)` replaces ir_seed_builtin_int_abi. It walks ti_build_stdlib() and seeds
  `@bret@<sym>`: "int" for a plain int result and "bool" for a plain bool result. Symbols reached from surface
  names with conflicting results get no entry. The entries are seeded in both tag modes; the `@bpint@` param ABI
  is still seeded with tags on only.
- ir_infer_one's call branch asks `ir_builtin_result_kind(frt, sym)`. That function first checks
  `ir_builtin_kind_exception`, which covers the 14 symbols the registry cannot type: lowering targets with no
  surface name (len, str_len, dict_len, abs_i, type_hash, dict_has, type_pred, is_null_u), polymorphic
  registrations that are already specialised to int at this point (max, min, sum, list_min, list_max), and
  nova_rt_bool, which returns a bool box and so gets "val". The int and bool hand lists are deleted. The
  str/list/dict lists are kept: pointer results describe themselves, so those lists affect speed, not
  correctness.
- The seven predicates are re-registered `bool`. nova_rt_set_add returns 1 when the item is new.
- Bool-register consumers with tags on use one new helper, ir_bool_raw_call. It feeds the dynamic arithmetic
  operand (then tags it), the index_get/index_set index, the dict_set key, and the existing eq/neq path, which
  now calls the helper instead of an inline copy. nova_rt_abs joins min and max on the dynamic tag-arg path.
- Lists can now hold bool boxes, so the runtime sum/min/max count them as 0/1 (`nova_list_count_at`):
  `sum([true, false, true])` is 2, not 2.0. The now-unused nova_is_nonint_box is removed.
- Float to int now goes through nova_f2i_sat at every site (nova_rt_float_to_int, both nova_rt_to_int float
  paths, and format `d`). This is Rust `as i64`: NaN gives 0, +inf or too large gives INT64_MAX, -inf or too
  small gives INT64_MIN, and everything else truncates toward zero. It is the same in both tag modes.
- New tool `tools/check_builtin_kinds.py`, run in CI, makes the rule mechanical. It fails on:
  - HANDLIST: any int or bool rtype literal left in the call-result block.
  - REDUNDANT: an exception the registry already covers.
  - BOOLRET: a bool-registered runtime body that returns something other than a 0/1 form.
  - INTRET: an int-registered body that returns a float conversion or a box.
  - NOBODY: a registered runtime symbol with no definition.

**Evidence.**
- New goldens:
  - c01_builtin_kinds_golden (38 checks). The old build (rc_e87 + rt62) fails 17 checks tags off and 19
    tags on.
  - c01_int_saturate_golden (18 checks). The old build fails 11 checks in both modes.
  - Both pass in full on the new build tags off and on, at -O0, -O1 and -O2, and with NOVA_NO_FULLRC=1.
- All 50 c01 goldens pass tags off and on (100/100) and with NOVA_NO_FULLRC=1 (100/100).
- Four existing goldens encoded the old 1/0 printing in both modes and are corrected to true/false:
  c01_consumer_edges (ult/ugt/ule/uge, math_is_prime), c01_hof_egress (list_any/list_all/list_none and the
  struct, float and dict any/all results), c01_review_edge (str_is_digit in a list) and c01_tvar_param
  (dict_has_value).
- Census: all 85 previously unlisted bool builtins now print true/false identically tags off and on, and the
  hand-listed bools now match between tag modes in arithmetic, keys, indexes and abs.
- check_builtin_kinds: PASS (1311 registrations, 505 int/bool runtime symbols, 14 exceptions). Negative
  control: on the pre-change source it FAILs with 7 problems (3 HANDLIST, 1 empty exceptions, 3 BOOLRET).
- Narrow sweep (quick tier plus programs that print or store a bool builtin result; attempted 117 = expected 117):
  - Tags on: 101 SAMEOUT, 7 FIXED, 8 SKIP, 1 timing-noise bench (_f31_scalar_det, elapsed_ms only).
  - Tags off: 108 same, 1 FAILSAME (_probe_hof_result, fails the same on the base), 8 OFF-CHANGED, all
    intended: the 2 new goldens, the 4 corrected goldens, _kat_kill (`kill_pending()` now prints false) and
    _f31_scalar_det (timing). The tool reports SWEEP FAIL because any tags-off change counts; each change
    above was checked by hand.
- Runtime gates: Prism KATs 134/134 in both memory modes; check_ir_attrs 0 problems; check_wasm_symbols PASS.
- check_builtin_kinds negative controls: a bool body mutated to `return 7` gives BOOLRET, and a reinserted
  `rtype = "int"` gives HANDLIST. The check now runs in CI (windows-source.yml, beside check_wasm_symbols).
- Fixpoint: RECONVERGED 259ebeab93604198.

**Effect on speed, memory and safety.**
- Speed: one frt lookup per builtin call at compile time. Runtime code is unchanged except for one extra
  `nova_rt_bool_raw` call where a bool feeds a dynamic edge with tags on; before, those edges were wrong.
- Memory: no change.
- Safety: float-to-int UB is removed at every site, and a registered kind can no longer disagree with codegen
  without check_builtin_kinds failing.
- User-visible change, in both tag modes: bool builtins print `true`/`false` instead of `1`/`0`.

**Feeds and limits later phases.**
- Float results still come from ir_builtin_returns_raw_double, because a registration cannot say whether a float
  result is raw or boxed. Moving that into the registry is a follow-up.
- Unit results stay "val".
- Found but not fixed:
  - `bool(x)` compiles as a call through a slot named "bool" and segfaults in both modes.
  - sorted() of bool boxes does not sort.
  - deque_is_empty, pq_is_empty, ringbuf_is_full, smap_has, lru_has, weak_alive and bytes_equal dereference a
    non-handle int argument.
  - A bool passed through an untyped param or a channel still prints 1/0, by the §8.21 design.

### 8.52 Ints into float parameters, `pow` and `**` by their operands' kinds, chunk_by keys (Phase 1, 2026-12-14)

**Found by** the batch 6 numeric-edge probe (lead's list): `print(sqrt(16))` printed 8.89e-162.
Probing near it turned up more wrong answers, almost all wrong in BOTH tag modes:
- `floor(7)` gave 0 and `log(1)` gave -744.4.
- `pow(2, 10)` printed 5.06e-321 and `pow(2.0, 3)` gave 1.0.
- `2.0 ** 3` gave 1.0, and `2 ** 0.5` gave 0 or a huge int.
- `xs[0] ** xs[1]` (3 and 4 from a mixed list) printed 1.2e-320 with tags off and 2.0e-316 with tags on.
- `sqrt` of a list element, dict value, json int or untyped parameter holding an int gave a
  different denormal in each mode.

**Cause.** Three edges.
1. *Int into a float parameter.* The type checker accepts an int where a builtin's parameter is
   registered `nt_float()` (`sqrt(16)`, `hypot(3, 4)`, `math_round_to(n, 0)`). The call edge only
   converted an int for a user function's declared float parameter (`pm["d<i>"]`). A builtin got the
   int's bits, and `nova_float_arg` read them as a denormal double. A uniform int (a list or dict
   element, a json value, an untyped parameter) went in as its own bits too: raw with tags off,
   `2n+1` with tags on.
2. *`pow` guessed kinds from bits.* `nova_rt_pow` treated any pattern below 2^52 as an int. For two
   such operands it answered `nova_rt_int_pow`'s raw int, and its float-typed result printed that int
   as a double. A float beside an int had the int's bits read as a double: `pow(2.0, 3)` is
   `pow(2.0, 1.5e-323)`, which is 1.0.
3. *`**` chose its form from the left operand alone.* A left operand of static type int went to
   `nova_rt_int_pow` whatever the right was. `2 ** 0.5` raised 2 to the address of a float box.
   Everything else went to `nova_rt_pow`, typed float. So a power of two `any` ints printed a float
   of an int, and with tags on it raised tagged patterns.
4. `list_chunk_by` compared callback keys without `nova_cb_key`, the §8.44 open item. Every int,
   string and bool key case tried here gave the same, right answer on the old build, because
   `nova_rt_eq` already compares a bool box against a tagged 0/1. The change makes its keys the
   same form as group_by's.
5. `math_round_to(3.14159, 3)` is already right after §8.47 (3.142). Only `math_round_to(int, k)`
   was wrong, which is case 1.

**Fix.**
- *Compiler: float parameter edge.* `ir_seed_builtin_int_abi` now also seeds
  `@bpflt@<sym>#<i>` = arity for every parameter registered plain `nt_float()`, under the same
  agreement rule (every surface name lowering to `<sym>` must agree). This runs in BOTH modes, so it
  takes a `gated` flag that keeps the int facts gated as before.
- *Compiler: call edge (`ir_infer_block`).* For such a parameter (not a declared extern, §8.49):
  - a typed int register goes through `nova_rt_int_to_float` (the existing `do_itof`);
  - a uniform (`any`/`val`) register goes through the new `nova_rt_uniform_to_float`.
  - The new `ir_float_arg_call` helper boxes the double for a builtin outside
    `ir_builtin_raw_float_safe`, as the float row already does.
  - A builtin with a float parameter is visited even when fpt has no entry for it
    (`ir_builtin_has_float_param`).
- *Compiler: `**`.* `**` and `**=` lower to one call, `nova_rt_pow_any`, and `ir_infer_one` picks
  the form from both operands' register kinds:
  - int and int: `nova_rt_int_pow`, typed int;
  - int or float on each side, at least one float: `nova_rt_pow`, typed float (the edge converts the
    int operand);
  - anything else: `nova_rt_pow_any`, typed `any`. Its operands are tagged or boxed through
    `ir_builtin_any_param`, with positions 0 and 1 added.
- *Runtime:*
  - `nova_rt_pow` is plain `pow(nova_float_arg(x), nova_float_arg(y))` (the bit-pattern guess is
    gone).
  - The new `nova_rt_uniform_to_float` is `nova_to_double`: a float box gives its value, and a
    tagged, raw or boxed int gives its number. This reads a non-box uniform value as an int, the rule
    `nova_is_likely_float` already states.
  - The new `nova_rt_pow_any` answers by the values' kinds. Two non-floats give
    `nova_int_to_uniform(nova_rt_int_pow(...))` (a tagged int with tags on, an overflow box past
    2^62). Anything with a float gives a float box.
  - `list_chunk_by` keys go through `nova_cb_key`.

**Decision (pow vs `**`).** I chose this myself, per the standing owner preference. Today neither
mode gives a usable answer for an int operand, so nothing correct can change.
- `pow(b, e)` always answers a float. It is registered `float, float -> float`,
  docs/STDLIB_API.md says "Float exponentiation", and its result is typed float everywhere.
  `pow(2, 10)` is 1024.0.
- `**` answers an exact, wrapping int when both operands are ints, statically or at run time.
  Anything with a float gives a float. A negative int exponent keeps `nova_rt_int_pow`'s 0.
- `int_pow` is unchanged.

**Evidence.**
- *Golden:* new `c01_num_edges_golden`, 38 checks:
  - int literal, int variable, list, dict, json and untyped-parameter ints into sqrt, floor, round,
    log, exp, hypot, clamp and math_round_to;
  - pow variants;
  - `**` with typed, mixed, any/any, untyped-parameter operands, `**=`, and 2 ** 62 through `any`;
  - chunk_by with int, string, bool-field and mod keys;
  - two negative controls.
- *Golden on the old build* (rc_e87 + rt62): 25 of 38 fail tags off, 25 tags on, and 25 tags on
  with NOVA_NO_FULLRC=1.
- *Golden on the new build:* 38/38 (`attempted=38 expected=38`) tags off and on, at -O0 and -O2,
  both memory modes.
- *Other goldens:* all 49 `c01_` goldens pass tags off and on.
- *Sweep 1* (quick tier plus `--grep '(?m)[^\w.](pow|sqrt|math_round_to|list_chunk_by)\(|[\w\])] \*\*=? '`):
  174 attempted = 174 expected.
  - Gate off: OFF-SAMEOUT 173 in both memory modes, plus OFF-CHANGED 1 (the golden itself).
  - Tags on: SAMEOUT 171, FIXED 1 (the golden), BOTHWRONG 1 (`_f31_scalar_det`, elapsed_ms),
    SKIP 1 (`ffi_full_test`, as before).
- *Sweep 2* (quick tier plus the 114 programs that import a std/lib module using pow, sqrt,
  round_to, chunk_by or `**`): 200 attempted = 200 expected.
  - Gate off: OFF-SAMEOUT 198/199, OFF-CHANGED the golden and `_f31_scalar_det` (elapsed_ms only;
    output identical with digits masked).
  - Tags on: SAMEOUT 199, FIXED 1.
  - The tool says SWEEP FAIL only for these explained lines.
- *Prism KATs:* 134/134 in both memory modes.
- *Checks:* check_ir_attrs 0 problems; check_wasm_symbols PASS (1458 declared, both modes).
- *Fixpoint:* RECONVERGED 69fcc20a7e1b70e0.

**Effect on speed, memory and safety.**
- *Speed:* an int argument to a float builtin costs one `nova_rt_int_to_float` call (readnone), and
  a uniform one costs one `nova_rt_uniform_to_float`. Float-typed arguments are unchanged.
- Typed int ** int is the same `nova_rt_int_pow` call as before. float ** int adds the int
  conversion. A uniform `**` now allocates a float box for a float result, as every float entering
  an `any` slot does.
- *Safety:* no new UB. `nova_rt_pow_any` uses the unsigned-wrapping `nova_rt_int_pow`.

**Feeds and limits later phases.**
- *Assumption:* the uniform conversion relies on decision T (a float in a uniform register is a
  box). A raw double that still leaks into an `any` register would now read as an int where it
  used to read right. Neither sweep found one.
- *Found, not fixed:*
  - `nova_rt_math_pow_int` (the `math_pow_int` builtin) multiplies signed int64s and overflows
    (UB). It should call `nova_rt_int_pow`.
  - `let f: float = 4` keeps 4 an int (`print(f)` prints 4).
  - `let a: any = 9` is held as a typed int register (the annotation is not a widening), so it is
    not a real uniform value. The golden uses list, dict, json and untyped-parameter values instead.
  - A bool register into a float parameter is not converted (none seen).

### 8.53 Bool-typed places take the raw 0/1; `bool(x)`; sorting bool boxes; bools into float params (Phase 1, 2026-12-14)

**Found by** earlier helpers' open items (§8.50 and §8.51 "found, not fixed", §8.52 `@bpflt@`), reproduced here on the base build (rc_e88 + rt63) before any change. Each case below is wrong in both tag modes:
- A `-> bool` function that returns a computed module variable (`let F = len(s) > 5`; its cell holds a bool box) or a field whose declaring types disagree (§8.35c) handed the box to its caller. `str(f())`, an f-string and `not f()` read any box as true, so `str(f())` printed `true` for a false box. With tags on, `if f()` was also true.
- A param declared `bool` was typed `int` in the IR (source_type_to_ir lowers bool to int). As a result:
  - `str(b)` printed `1`/`0`.
  - A bool box passed to it was read raw: `str(b)` printed the box's address and `if b` was true for a false box.
  - With tags on, the call edge decoded the box's address as a tagged int.
- `let b: bool = js[0]` kept the int 0/1 that an element read gives (§8.22 B3), so `str(b)` printed `0`.
- `bool(x)` had no lowering. It compiled as a call through an uninitialized slot named "bool" and segfaulted.
- `sorted([true, false, true, false])` and `sort` left a list of bool boxes in address order (`[false, true, false, true]`).
- A bool passed to a builtin's float param went in as raw bits: `sqrt(true)` printed 2.2e-162 and `hypot(t, false)` printed 4.9e-324.

Four cases the open items named are already right on the base: a `-> bool` function returning a list element, a dict value, a generic field (`Bx<bool>.val`) or a literal-initialized module variable.

**Cause.** A bool-typed place can receive a uniform value: a tagged 0/1, a bool box, or a raw 0/1 with tags off. The places are:
- a `-> bool` function's return;
- a declared `bool` param;
- an annotated `let`.

Only the return edge converted that value, only with tags on, and only for a tagged 0/1. A box passed through by design (§8.22 R), because a `-> bool` field reader then printed `[false, true]` under `map`. Every consumer of a bool register (bool_to_str, an `icmp` condition, `not`, the f-string) assumes 0/1, so the box reached them as "true". The other causes are separate:
- `bool` was missing from resolve_runtime_fn.
- nova_rt_list_sort picked cmp_int64 for any list with no float and no string, so it compared box addresses.
- The §8.52 float-param edge converted only int registers, not bool registers.

**Fix.**
- *One conversion, `nova_rt_to_bool` (runtime).* It is the truth `if x` gives for every value a condition can hold:
  - a tagged int decodes;
  - a bool box gives its payload, a float box its value, and a null box false;
  - a raw 0/1 with tags off is itself.
  
  A string, list, dict, bytes or typed array is "not empty", as in Python. `nova_rt_int_to_bool` (`n != 0`) is for a statically typed int, which is raw in both modes and needs no pointer test. `nova_rt_uniform_to_bool` (§8.22 R) is replaced and deleted.
- *Return edge (compiler).* When frt is bool and the returned register is any/val, the return goes through `nova_rt_to_bool` (helper `ir_to_bool_call`). This now happens in both modes, where before it was tags on only.
- *Declared bool params.*
  - `IrBuilder.ir_bool_params` (§8.44) is seeded into frt as `@pbool@<fn>#<i>` in both modes.
  - ir_infer_types, ir_analyze_return_type and ir_returns_raw_double give such a param the "bool" kind (`ir_param_declared_bool`). Its IR type stays int, so the C ABI is unchanged.
  - The direct call edge converts an any/val argument for it with `nova_rt_to_bool` in both modes. This replaces the tags-on untag, which decoded a box's address.
  - The call edge visits a user fn with a bool param even when fpt has no entry for it (`ir_fn_has_bool_param`). Method calls go through the same edge.
- *`let b: bool = e`.* Lowered as `bool(e)`.
- *`bool(x)`.*
  - resolve_runtime_fn maps `bool` to `nova_rt_to_bool`. Its registration (`T -> bool`) already gave the bool result kind through ir_seed_builtin_abi, and check_builtin_kinds now checks its body. That needed the comment moved above the `else if`, since the tool's parser expects the symbol on the line after the name.
  - ir_infer_one turns `bool(<bool register>)` into a copy and `bool(<int register>)` into `nova_rt_int_to_bool`.
  - Any other argument reaches `nova_rt_to_bool` uniform: it is in `ir_builtin_any_param`, so the call edge tags an int or bool with tags on and boxes a float in both modes.
- *Sort.* nova_rt_list_sort uses the new `cmp_elem_key` when a list that is not a typed int list holds a non-float box. `cmp_elem_key` is `nova_cb_key` + `nova_cb_key_cmp`, the same order sort_by gives its keys: a bool box as 0/1, and a boxed big int by value.
- *Float params.* At the §8.52 edge, a bool register for a float param takes `do_itof` like an int, so `sqrt(true)` is 1.0.

**Decisions (made by me, per the standing owner preference).**
1. *Truth of `bool(x)`.* It is `if x`'s truth wherever `if` accepts the value. Strings and containers answer "non-empty", Python-like, as the lead suggested. The checker rejects `if s` for a statically typed string or list, so the two cannot disagree on typed code. A dynamic `if` on an `any` empty string or list still answers true (nova_rt_truthy is unchanged). Making it Python-like too would change existing programs that test json values, so I left it as an open item rather than change `if`.
2. *Box results become 0/1 for callbacks.* A `-> bool` function whose result was a box now hands its callbacks the 0/1, like every other bool callback. So `str(map([ta, tb], d1))` prints `[0, 1]`, exactly as `map(xs, fn(x: int) -> bool ...)` always has. This is the trade §8.22 R refused. It is taken now because the box was wrong for every direct caller. Printing bools in uniform slots as `true`/`false` belongs to the representation work (below), not to one edge.
3. *A declared bool param prints `true`/`false`.* Before, it printed `1`/`0`. This is user-visible in both modes, and the same direction as §8.51 took for builtin results.

**Evidence.**
- *Golden:* new `c01_bool_edges_golden` (36 checks):
  - the return edge through a module cell and a disagreeing-owner field (str, f-string, `not`, `if`, list, filter);
  - declared params with raw, boxed and json arguments;
  - annotated lets;
  - `bool()` over int, float, string, list, dict, bool, json elements and boxes;
  - sort and sorted of bool literals and bool expressions, with int and string controls;
  - sqrt/hypot/float of a bool;
  - negative controls.
- *Golden on the old build:* it segfaults at the first `bool()` in both modes. Without the `bool()` checks it fails 17 of 27 tags off and 18 tags on.
- *Golden on the new build:* `attempted=36 expected=36` tags off and on, at -O0 and -O2, in both memory modes.
- *Two goldens updated* to the decided behaviour:
  - c01_review_edge "map over -> bool field fn" is now `[0, 1]`.
  - c01_kat_result_bool "ok(bool box false/true)" is now `0`/`1`, as `unwrap(ok(true))` already printed `1`.
- *All c01 goldens:* 53 pass tags off and on (106/106). Before the update, the base and new outputs differed only in those two goldens and the new one.
- *Sweep 1* (quick tier, plus every program whose source has a `-> bool` fn ending in a field, index or name read, a `bool(` call, an annotated bool let, or a sort of a bool literal, plus a 1-in-12 sample of programs with a declared bool param): 162 attempted = 162 expected.
  - Gate off: SAMEOUT 159 with FULLRC and 158 with NO_FULLRC. The changes are the 3 goldens above, plus `_f31_scalar_det` (elapsed_ms) in one mode.
  - Tags on: SAMEOUT 158, FIXED 3, plus `_f31_scalar_det` as BROKEN-NOISE (timing).
- *Sweep 2* (quick tier, plus all 63 programs that print a declared bool param in that function): 151 = 151.
  - Gate off: one more change, `_probe_bool_tag`, where `takes_typed(v: bool)` now prints `val=true` for `val=1` (decision 3).
  - Tags on: SAMEOUT 147, FIXED 4.
  - The tool says SWEEP FAIL only for these explained lines.
- *Prism KATs:* 134/134 in both memory modes.
- *Checks:* check_ir_attrs 0 problems; check_wasm_symbols PASS (1463 declared, both modes); check_builtin_kinds PASS. Negative control: a mutated `return 7` in nova_rt_to_bool gives BOOLRET.
- *Fixpoint:* RECONVERGED cda1677876f951d9.

**Effect on speed, memory and safety.**
- Speed:
  - One call at the return of a `-> bool` function whose result is dynamic. Gate off, this is new: a raw 0/1 hits the second test.
  - One call per uniform argument into a declared bool param.
  - sort scans for a box in the loop it already makes, and pays the key compare only when a box is present.
  - Typed bool and int paths are unchanged: copy and `n != 0`.
- Memory: none.
- Safety:
  - Removes a segfault (`bool(x)`).
  - Removes a class of silent wrong answers: a false box read as true at every bool consumer.
  - No new UB: every pointer test in `nova_rt_to_bool` is the classification nova_rt_type_of already uses.

**Feeds and limits later phases.**
- The representation of a bool in a uniform slot is still the int 0/1 (§8.21), so bools print `0`/`1` inside lists built by `map` or stored through `ok()`. Bool literals and builtin results print `true`/`false` (boxes). Unifying this, with bools as boxes or a third tag, is the real fix for display consistency, and it removes `nova_rt_bool_to_uniform`/`bool_raw`.
- Found, not fixed:
  - dynamic `if` on an empty `any` string or container is true (decision 1);
  - `min`/`max` of a bool list print `0`/`1`;
  - `type_of(b)`/`type_name(b)` of a bool register, a declared bool param included, say `int`;
  - a baked constant bool list (`let G = [false, true]` at top level) reads its elements as the ints 0/1.

### 8.54 A `float` annotation converts an int, an `any` annotation holds the uniform form, `math_pow_int` wraps, int-keyed dict literals type-check (Phase 1, 2026-12-14)

**Found by** the open items of §8.52 (lead's list, items 1-3) and an earlier helper's report of
E1000 on an int-keyed dict literal (item 4). Each was reproduced on rc_e88 + rt63 before fixing.
- `let f: float = 4; print(f)` printed 4, and `f / 2` gave 2. The same happened to a module
  `let G: float = 4`, to `f = 3` after the let, to a float struct field built from an int
  (`P{w: 3}` read back a denormal), to a float parameter default, and to `fn r() -> float` returning
  an int (`r() / 2` gave 3 for 7). Most of these were wrong in BOTH tag modes.
- `let a: any = 9` gave no visible wrong answer in either mode. The slot was simply a typed int, so
  the annotation did nothing.
- `math_pow_int(3, 40)` overflowed a signed int64 in C. Built with
  `-fsanitize=signed-integer-overflow -fsanitize-trap=...`, the old runtime trapped (SIGILL, exit
  132); the new one prints -6289078614652622815, the same as `3 ** 40`.
- `let d = {1: "a"}; d[1]` gave E1000: the dict literal rule typed every literal `Dict<string, any>`.
  A bare `-> dict` returning `{5: 1.5}` gave E1001, and `d: dict` indexed by an int gave E1000.

**Cause.**
1. *Float annotation.* The builder emitted the let's slot_store with the slot's type, but nothing
   converted the value. An int register reached a float slot as its int bits. Three more paths
   bypassed even that: the const-fold pass forwarded the stored register straight to later loads;
   `_module_const_map` inlined a never-reassigned `let G: float = 4` as the int literal 4; and the frt
   fixpoint re-derived a declared `-> float` function's return kind from its first `return`, so an
   int (or, tags off, a `val`) return replaced the declared float. Struct float fields from an `any`
   register used `nova_rt_unbox_float`, which reads a tagged or raw int's bits as a double.
2. *`any` annotation.* The annotation was dropped at the builder, so the slot took its kind from the
   value (int). It was not a real uniform value. A slot kind of plain "any" would also not have
   worked: fpt skips arguments typed "any" when it records parameter kinds, so `show(a)` beside
   `show(true)` would take its kind from the bool.
3. *`math_pow_int`.* Its own square-and-multiply loop on `int64_t`. Signed overflow is UB in C.
4. *Dict literals.* The TI `dict` rule never looked at the keys, and a bare `dict`/`Dict`/`Map`
   annotation meant `Dict<string, any>`.

**Fix.**
- *Builder.* A `let` with a type annotation records `@ann@<name>` (`ir_ann_bind_kind`: float/f64 ->
  "float", any -> "any") in `ir_locals`. The let, `x = e` and `x op= e` stores carry that type
  (`ir_ann_store_type`). A plain `let` clears it, so a shadowing let loses it. A module variable
  with a float annotation wraps its value in `nova_rt_to_float`.
- *`ir_infer_one`.* A float slot_store whose source is int/any/val gets value kind float. An `any`
  slot_store whose source is int or float gets kind `val` (uniform, and still recorded by fpt). A
  bool keeps its typed slot, so `str(b)` still prints true/false (c01_builtin_kinds_golden checks
  this).
- *`ir_infer_block`.* One new edge row: a float slot_store from an int/any/val register converts
  through the new `ir_float_dest_conv` (int -> `nova_rt_int_to_float`, any/val ->
  `nova_rt_uniform_to_float`), boxing the double when the slot is uniform. The same helper serves
  the return edge (frt float, register int/any/val, both modes). Struct float fields (make_struct and
  field_set) use `ir_float_field_conv`, which keeps the old `nova_rt_unbox_float` only for a register
  with no known kind. `ir_float_arg_call` (§8.52) now shares `ir_to_double_call` with these.
- *Const-fold.* A slot_store with a float or any type no longer forwards its register to loads.
- *Module constants.* `_module_const_map` turns an int literal under a float annotation into a float
  literal (`_int_literal_as_float`).
- *frt.* A function whose declared return is float keeps frt float when the analysis gives
  int/any/val/@uniform@ (`_decl_float`).
- *Runtime.* `nova_rt_math_pow_int` is `nova_rt_int_pow` (unsigned wrapping; negative exponent
  still 0).
- *Type checker.* A dict literal infers its keys: all int -> `Dict<int, any>`, all string ->
  `Dict<string, any>`, empty or mixed -> `Dict<any, any>`. A bare `dict`/`Dict`/`Map` annotation
  is `Dict<any, any>`. Explicit `Dict<K, V>` annotations are unchanged. This is a local change to two
  rules, not a type-system redesign.

**Decisions** (made myself, per the standing owner preference; none changes a correct answer):
- A bare `dict` annotation means any keys. It used to mean string keys, which rejected int-keyed
  code. Programs that index it with strings still type-check, since `any` unifies with string.
- An empty or mixed-key dict literal gets any keys, so `let e = {}; e[7] = "x"` works.
- `let a: any = <bool>` keeps a typed bool slot: tagging a bool would print 1 instead of true. Only
  int and float values go uniform, using kind `val`.
- A typed `any`/`val` register into a float field converts by `nova_rt_uniform_to_float` (§8.52's
  decision-T reading) instead of `nova_rt_unbox_float`.
- A declared `-> float` is authoritative for the return kind.

**Evidence.**
- *Golden:* new `c01_num_types_golden`, 37 checks (`attempted=37 expected=37`): float lets (literal,
  variable, expression, shared int, reassign, compound, list element, interpolation, zero, shadow),
  module `G: float` and `GA: any`, struct float fields (literal, set, shared int, int field beside
  it), int returned from `-> float` (direct and shared), a float parameter default and argument,
  `let a: any` (arithmetic, untyped param, beside a bool argument, closure capture), math_pow_int and
  its wrap, int-keyed literal, empty dict with int key, bare dict annotation; two negative controls.
- *Golden on the old build* (rc_e88 + rt63): does not compile (E1000/E1001 from the dict checks)
  in either mode. Without the five dict checks (32 checks): 20 of 32 fail tags off and 20 tags on.
- *Golden on the new build:* 37/37 tags off and on, at -O0, -O1 and -O2, and with
  NOVA_NO_FULLRC=1 tags off and on.
- *Other goldens:* all 53 `c01_` goldens pass tags off and on, in both memory modes.
- *Type-checker reach:* compile verdicts, old vs new, over 791 programs with dict literals or bare
  dict annotations: no new rejection; one new acceptance (the golden); `_kat_logger` fails in both
  with only the type in the message changed.
- *UB:* the trap-sanitizer demonstration above (old traps, new wraps).
- *Sweep* (quick tier plus `--grep` for float/any-annotated lets, float returns, float fields,
  int-keyed dict literals and math_pow_int): 236 attempted = 236 expected.
  - Gate off: OFF-SAMEOUT 227 (full RC) / 226 (no full RC), FAILSAME 5 (same compile errors as
    before), EXIT 1 (the golden: the old build cannot compile it).
  - OFF-CHANGED, each explained: `_s3probe` is a real fix (`P(3, 4)` into float fields printed
    3.5e-323 in both modes, now 7.0). `_gen_zerocost` and `_f31_scalar` seed their loops from
    `time_ms()`, so the answer changes from run to run (both old values appear on both builds).
    `_f31_scalar_det` prints elapsed_ms.
  - Tags on: SAMEOUT 215, FIXED 2 (`_s3probe`; `_f31_scalar`, time-seeded), BOTHWRONG 2
    (`_gen_zerocost`, time-seeded; `_f31_scalar_det`, elapsed_ms), SKIP 17 (programs whose
    tags-off build does not compile or link here on either build: FFI programs needing their C
    objects, ORM/forge programs, the 5 FAILSAME, the golden). No CAND-COMPILE or CAND-LINK.
  - The tool says SWEEP FAIL only for these explained lines.
- *Prism KATs:* 134/134 in both memory modes.
- *Checks:* check_ir_attrs 0 problems; check_wasm_symbols PASS (1462 declared, both modes);
  check_builtin_kinds PASS.
- *Fixpoint:* RECONVERGED da1edc83c9f0c1be.

**Effect on speed, memory and safety.**
- *Speed:* an int stored into a float-annotated slot, field or float return costs one
  `nova_rt_int_to_float` (readnone); a uniform one costs `nova_rt_uniform_to_float`. Float-typed
  values are unchanged. Float/any-annotated slots no longer get store-to-load forwarding in the
  const-fold pass (LLVM's mem2reg still promotes them). A `let a: any` int is held tagged with tags
  on, which costs tag/untag on use. Generated `<Struct>__field_get` functions for float fields now
  convert their fallback `return 0`; 0 and 0.0 have the same bits, so the result is unchanged.
- *Memory:* a float into a uniform `any` slot is boxed, as any float entering a uniform slot is.
- *Safety:* removes one signed-overflow UB in the runtime. No new UB.

**Feeds and limits later phases.**
- *Found, not fixed:*
  - `let x: f32 = 4` is still wrong: `nova_rt_to_f32` reads the int's bits.
  - A float-annotated module variable reassigned with an int inside a function is not converted
    (only the module-level let is).
  - A function parameter `x: float` reassigned with an int (`x = 3`) is not tracked; the
    annotation lives on the parameter, not on a let.
  - A never-reassigned module `let GA: any = 9` is inlined as a typed literal, so it is not
    uniform (no wrong answer seen).
- *Assumption:* the uniform-to-float conversion relies on decision T, as in §8.52.

### 8.55 Link-time failures become compile errors; handle builtins check their handle (Phase 1, 2026-12-14)

**Found by** the lead's batch list (three reports, none confirmed). All three reproduced on the
base build (rc_e88 + rt63), in both tag modes:
- `p.nrom()` on a `Pt` that has `norm`, `"hello".no_such_method()`, `5.lenx()`, `[1, 2].pushh(3)`
  compiled with no error. clang then failed with `use of undefined value '@nova_rt_nrom'`, which
  names no NOVA line.
- `strlen` declared as an `extern fn` by two imported modules, or by a module and the main file,
  compiled. clang then rejected the module with `invalid redefinition of function
  'nova_ffi_strlen'`. This happened with the same signature and with different signatures.
- `deque_is_empty(12345)`, `pq_is_empty`, `ringbuf_is_full`, `smap_has`, `lru_has`, `weak_alive`
  and `bytes_equal` with an int that is not a handle segfaulted. A live handle of the wrong kind
  gave a wrong answer or corrupted memory. `deque_is_empty(pq)` said false for an empty pq.
  `weak_alive(list)` said true. `smap_set(lru, ...)` corrupted the lru, and the next `lru_get`
  segfaulted.

**Cause.**
1. *Unknown method.* The IR's method-call lowering tries, in order:
   - a module function;
   - the receiver type's `T__m`;
   - dynamic dispatch;
   - the bare-name method table;
   - a closure held in a field;
   - a free function;
   - a field read by name.

   Its last resort is `resolve_method_fn`, which returns `nova_rt_<name>` for any name. For a name
   that no builtin has, that symbol does not exist. The type checker's `method_call` case ended in
   `return nt_any()` for a name it could not resolve, so nothing stopped it before link time.
2. *Duplicate extern.* `ir_register_extern` is shared by the main file and every imported module,
   and it pushed every declaration into `ir_externs`. The FFI emitter wrote one `nova_ffi_<name>`
   wrapper per entry. The type checker's duplicate-extern check (the 0.8 fuzzer fix, row
   `dup_extern`) sees one file only.
3. *Handle builtins.*
   - The pq, deque, sorted-map, lru and ring-buffer builtins (36 functions) cast their int argument
     straight to the struct. They are all RAW heap objects, so `nova_mem_find_tag` alone cannot
     tell one kind from another.
   - `weak_alive` and `weak_upgrade` dereferenced theirs. Weak refs are malloc'd, outside the NOVA
     heap.
   - `bytes_equal` and nine other bytes builtins (`bytes_len`, `view`, `slice`, `concat`,
     `append`, `append_str`, `to_str`, `to_hex`, `to_list`, `size`) cast without the R-08 check
     that `bytes_get` and `bytes_set` already make.

**Fix.**
1. *Unknown method: E1016, at two levels.*
   - **Type checker (`ti_check_method_resolves`).** At the end of `method_call`, after every other
     resolution has failed, it reports `type T has no method 'm'; did you mean 'n'?` with file,
     line and snippet. It only does so when the receiver's type is known: a builtin kind (int,
     float, bool, string, list, dict) or a struct the checker has the declaration of. It does not
     report when the name is any of these: a field of that struct (a closure called as a method),
     a trait method, a name in scope, or a builtin the IR maps under another symbol. An `any` or
     unresolved receiver is left alone.
   - **Suggestions.** They come from the receiver type's own methods first, then names in scope and
     builtins. `ti_suggest_name`'s distance loop became `ti_closest_name(cands, name)`, which both
     use. The result is the same: the same candidates are scanned in the same order.
   - **IR backstop (`ir_stop_unknown_method`).** The type checker does not type struct literals
     (see "Found, not fixed"), so `let p = Pt {..}; p.nrom()` reaches the IR as `any`. The
     lowering's last resort now stops when `resolve_method_fn` would invent a symbol and the name
     is not in the type checker's builtin table (`b.ir_builtin_names = ti_state.ti_stdlib`). It
     names the line and the function, as the IR-side E1007 does, and suggests a name from the
     receiver struct's own methods first. Dynamic dispatch, field closures and every function of
     every module have been tried before this point. So a call that reaches it, to a name that is
     not a builtin, could only ever have failed to link.
2. *Duplicate extern.*
   - `ir_register_extern` now takes the declaring file and line. It keeps
     `ir_extern_sigs[name] = [signature, "file:line"]`, where the signature is `(T1, T2) -> R`
     from the annotations.
   - A repeat with the same signature is dropped. It is still recorded in the new
     `ir_extern_decls`, which the `@link`/`@link_source`/`@link_object` marker loop now reads, so a
     dropped repeat's library is still linked.
   - A repeat with a different signature stops the compile with E1017, which names both
     declarations: `extern 'strlen' is declared with two different signatures: (string) -> i64 at
     extern_shared_a_mod.nova:2, and (string) -> i32 at extern_conflict_mod.nova:2`.
   - The type checker's same-file error (`dup_extern`) is unchanged.
3. *Handle builtins, in the runtime.*
   - Each of the five raw collection structs has a 64-bit kind word as its FIRST field, set at
     creation. `nova_handle_of(h, kind)` returns the struct only when `nova_mem_find_tag(h) ==
     NOVA_MEM_RAW` (owned, aligned, RC magic, rc >= 1) and the kind word matches. Reading the word
     is in bounds for every raw object, because the smallest body is 8 bytes.
   - All 36 accessors take their handle through it, not only the predicates. The mutators had the
     same hole: `deque_push_back(pq, 99)` wrote into the pq.
   - Weak refs are looked up in `g_weak_list` under its lock (`nova_weak_find`), instead of being
     dereferenced. The lock and unlock moved into `nova_weak_lock`/`nova_weak_unlock`, which
     `weak_create` uses too.
   - The bytes builtins use `nova_as_bytes`, the R-08 check shaped like `nova_as_list`.
   - Decision: an int that is not a live handle of the right kind gets the answer the builtin
     already gave the 0 handle. That means `is_empty` is true, `is_full`/`has`/`alive` are false, a
     mutator is a no-op, and a getter returns 0. This changes nothing for 0. It also means a loop
     `while not deque_is_empty(x)` ends on a bad handle. A "false" from `is_empty`, the other
     reading of the request, would spin forever, since `pop` returns 0.
   - `bytes_equal` is the exception: a value that is not bytes now equals nothing, so it returns
     0. Before, two NULLs compared equal, and so would two stray ints have.

**Evidence.**
- *Golden.* `c01_link_errors_golden` has 30 checks:
  - 13 are a negative control: real handles answering both ways;
  - 7 pass plain ints;
  - 7 pass live handles of another kind;
  - 3 check that a wrong-kind mutator leaves both handles intact.

  On the OLD build it segfaults at the first plain int in every configuration: tags off and on,
  `-O0` and `-O2`, and `NOVA_NO_FULLRC=1`. With the plain-int checks removed, the old build fails
  `deque of a pq` and `weak of a list`, then segfaults at `lru after an smap set`. On the new build
  it reports `attempted=30 expected=30` with 30 PASS: tags off and on, `-O0` and `-O2`, and
  `NOVA_NO_FULLRC=1` with tags on and off.
- *Correctness rows* (`run_correctness.py`). There are five new rows:
  - `method_unknown`: typed receiver, E1016 from the type checker with snippet and suggestion;
  - `method_unknown_literal`: struct-literal receiver, E1016 from the IR;
  - `method_resolves`: positive control for extension, UFCS, closure field, builtin, trait default
    and untyped-receiver calls;
  - `extern_shared`: the same extern in two modules and the main file, which now runs and prints
    10;
  - `extern_conflict`: E1017.

  On the old build four of them FAIL, at link, with the undefined `@nova_rt_nrom` or the
  `nova_ffi_strlen` redefinition. `method_resolves` passes on both builds. The full suite on the new
  build: attempted 74 of 74, PASS 63, FAIL 0, XFAIL 11, XPASS 0. `_neg_type_tests.ps1` gained the
  three err rows.
- *Corpus scan for E1016/E1017.* `nova check` ran on every `.nova` file in the repo (9,737 of them,
  excluding the compiler). The only hit is `nova-compiler/stdlib/list.nova` (`result.append(..)`),
  which already failed to link on the base build (undefined `@nova_rt_append`). For the IR
  backstop: of the 182 runtime symbols that are not type-checker builtins, every use as
  `.name(` in the repo resolves earlier, as a module call or a user method or function.
- *Goldens.* All 54 `c01_*` goldens pass with tags off and on.
- *Sweep.* The narrow sweep selected 192 programs and ran all of them (attempted 192 of 192): the
  collection, weak and bytes builtins, `extern fn`, the goldens and the quick list.
  - Tags off: SAMEOUT in 188 with full RC and 187 with `NOVA_NO_FULLRC`, FAILSAME 1
    (`ffi_unsafe_required_test`, which is meant to be rejected).
  - The OFF-CHANGED programs are the new golden (it segfaulted before) and three programs whose
    output changes between runs:
    - `_bytes_view_ro_neg` prints stack-trace addresses;
    - `_f31_scalar_det` prints `elapsed_ms`;
    - `_mn_churn` prints a slot count that is 2 or 3 from run to run on both builds (old 5/7, new
      4/8 in 12 runs).
  - Tags on: SAMEOUT 164 and FIXED 3 (the golden, plus the two programs above whose output
    varies). BOTHWRONG 1 is `_bytes_view_ro_neg`'s addresses. No new wrong output.
- *Prism KATs*, tags off, both memory modes: 134 of 134 passed.
- *Checks.* `check_ir_attrs` reports 0 problems. `check_wasm_symbols` and `check_builtin_kinds`
  both PASS.
- *Fixpoint* bc65c2928848bb47.

**Effect on speed, memory and safety.**
- *Compile time.* The checks run only on a call that has already failed every other resolution,
  so successful compiles pay nothing.
- *Runtime.*
  - Each collection accessor now pays one `nova_mem_find_tag` and one 8-byte compare. That is the
    same check every list and dict builtin already makes.
  - Each collection object is 8 bytes larger.
  - `weak_alive`/`weak_upgrade` are linear in the number of live weak refs. Every `nova_rc_free`
    already walks the same list, unlocked, in `weak_invalidate`.
- *Safety.* An arbitrary int can no longer make these builtins read or write an arbitrary address.

**Feeds and limits later phases.**
- The IR-level E1016 has no source snippet or file name. The builder does not track which imported
  file a function came from, the same limit as the IR-side E1007.
- A main-file extern that repeats one in the SAME file is still the type checker's error, even with
  the same signature. That is the earlier decision, kept: it is a duplicate definition, like a
  repeated `fn`. A same-file repeat inside an imported module is now silently deduplicated, because
  the type checker does not run its duplicate check on modules.

**Found, not fixed.**
- The type checker does not infer `struct_init`: there is no case for it, so the default is `any`.
  So `Pt { x: undefined_var, y: 2 }` compiles, and `p.x` prints 0. Unknown names inside a struct
  literal are never checked. This is a type-system soundness gap, outside this cause, and fixing it
  is RED (it would start type-checking every struct literal).
- `nova_rt_weak_invalidate` walks `g_weak_list` without the lock, on every RC free. That is a race
  with `weak_create` from another thread, and its cost grows with the number of weak refs.
- `method_resolves` (trait default methods) prints `unmatched match` warnings from the compiler
  itself, on the base build too.
- `nova-compiler/stdlib/list.nova` (a legacy copy) calls `.append`, which never existed. It now
  fails at compile time instead of at link time.

### 8.56 parse_float_safe puts a float box in its result (Phase 1, 2026-12-14)
**Found by** CI on the batch 6 push: `parse_safe_test` failed on Linux and Windows in both memory
modes (`assert_near: expected 3.14 but got 4.61e18`). **Cause.** `nova_rt_parse_float_safe` was the
one runtime builtin that stored a raw IEEE double in a result's payload. A result payload is a
uniform slot, where decision T keeps floats as boxes (NOVA's own `ok(x)` stores a box). The raw
bits read back as an int: `print(unwrap(p))` printed 4608308318706860032 and `unwrap_or(p, 0.0) * 2.0`
printed 9.2e18 in both tag modes on every earlier build. `assert_near` happened to work because the
runtime read its argument's bits as a double; §8.52 now converts a shared int into a float param by
value, which exposed the bad payload. **Fix.** The builtin wraps the double with
`nova_rt_box_float`. A survey of the registry found no other builtin whose result or option holds a
float. **Evidence.** Golden `c01_float_result_golden` (9 checks; 2 controls pass everywhere): the
old runtime fails 5 tags off and on at -O0 and -O2, the new one passes all 9 in both tag modes and
with NOVA_NO_FULLRC=1; `parse_safe_test` passes; Prism 134/134; check_wasm_symbols PASS.
**Effect on speed, memory and safety.** One 16-byte box per successful parse; no change elsewhere.
**Feeds and limits later phases.** Any new runtime builtin returning `Result<float, _>` or an option
of float must box the payload; check_builtin_kinds does not look inside sum types yet, so this
rule is by review until it does. Found alongside: a `const` whose initializer is impure
(`_kat_comptime`'s `ct_passthru`) is evaluated at every use, not once, so the KAT flakes when the
clock ticks between two calls; it is pre-existing (rc_e87 also emits two calls) and queued for
the next batch.

### 8.57 A const is evaluated once; a local wins over a const; `__file__` names the module's own file (Phase 1, 2026-12-14)

**Found by** CI flakes of `_kat_comptime` (noted under §8.56): `const NOT_FOLDABLE = ct_passthru(1)`
emitted two calls of `ct_passthru`, one per use. Items 2 and 3 of the batch were found by the lead.

**Cause.**
- The IR builder kept a const as its initializer expression (`b.ir_consts`) and lowered that
  expression again at every use. A const that `ce_try_fold_const` cannot fold to a literal (an impure
  call, a float result, a call the evaluator declines) therefore ran its initializer once per use: a
  clock or counter gave each use a different value, and a list const gave each use a fresh list, so
  `push(L, x)` through one use was lost to the next. An imported module's const did the same per call.
- `b.ir_consts` is program-wide and was consulted before the current function's locals, so
  `let K = 7` (or a parameter `K`) named like a const read the const, and a function-local const
  leaked into every later function (`let N = 9; print(N)` printed another function's `const N = 30`).
- `compile_module_ir` never set `b.ir_filename`, so `__file__` in an imported module's code was the
  main file's path.
- `_kat_comptime`'s `ct_passthru` was `x + time_ms() - time_ms()`: two clock readings, so it could
  fail even when evaluated once.

**Fix.**
- `lower_impure_consts` (run in `parse_program`, before `inline_module_consts`, so inference and the
  IR see the same statements) folds each top-level const with `ce_try_fold_const`. A const whose
  folded value can be pasted exactly (a literal, an operator over such values, another such const, a
  function reference, a lambda; a list only when it is a bakeable literal list, built once in the
  const store) stays a const, now holding the folded literal. Any other const becomes the `let` it
  is equivalent to (the folded value when there is one), so it takes the storage every top-level
  variable already has: in the main file a top-level local, or a module variable (§8.45) when a
  function names it, filled when its statement runs in source order; in an imported module a cell
  set up at its first use (§8.50); a non-literal const inside a function or block is a local `let`.
  Decided: main-file consts keep eager source order (as lets), and imports use first-use (their
  top-level code never runs, as for module variables). A folded nested-list table (`ct_grid`) is now
  baked once as module state instead of being rebuilt at each use.
- Ident lowering checks `b.ir_locals` before `b.ir_consts`: a parameter, `let`, loop or match binding
  of the same name wins.
- `compile_module_ir` sets `b.ir_filename` to the module's path for its own code and restores it.
- `_kat_comptime`'s `ct_passthru` reads the clock once (`let t = time_ms(); x + t - t`), still a
  runtime call, so the comptime gate's "impure stays a call" check is unchanged.

**Evidence.** Commit `8822557e`.
- Golden `c01_const_once_golden.nova` with fixture `c01_const_once_fixture.nova`, 14 checks; every
  initializer counts its runs, so a second evaluation is visible without timing. Main-file const read
  in a function, again, and at top level; a const list is one list; a `let` read in a function; no
  initializer ran again; a function-local const evaluated once; a local `let` and a parameter win over
  a const; an imported const read twice runs once; `__file__` in the module and in the main file.
  Controls that pass everywhere: a foldable const (`40 + 2`), and two direct calls of the counter
  must count 2 (proves the counter sees a second run). Old build (rc_e90 + rt65): 12 of 14 fail, tags
  off and on. New: 14/14 tags off and on, link -O0 and -O2, and with `NOVA_NO_FULLRC=1` (both tag modes).
- `_kat_comptime` passes tags off and on; the comptime gate's structural checks hold on the new IR
  (no call of ct_squares/first_over/collatz_len/banner/grid, ct_fib called exactly twice, time_ms,
  ct_half and ct_passthru still called).
- Every `c01_*` golden (57) tags off and on: 114/114 exit 0. `_s35_constfn`, `source_loc_test` and
  the four leetcode programs with consts: same output as the old build, tags off and on.
- Sweep, quick tier + `--grep '(?m)^\s*const |__file__'`, `--gate-off-run`: 98 attempted of 98.
  Tags off, both memory modes: 96 OFF-SAMEOUT, 2 OFF-CHANGED (the new golden, which the old build
  fails by design, and `_f31_scalar_det`, its `elapsed_ms` timing line). Tags on: 97 SAMEOUT, 1 FIXED
  (the golden).
- `check_ir_attrs.py` 0 problems, `check_wasm_symbols.py` PASS, `check_builtin_kinds.py` PASS (runtime
  unchanged). Prism KATs not run: no Prism file uses `const` or `__file__`, and no field, box,
  truthiness, equality or runtime path changed. Fixpoint: `RECONVERGED 6fa06185b43095a6`.

**Effect on speed, memory and safety.** Foldable consts are unchanged (a literal at each use). A
non-foldable const read by a function is now a module-variable cell read (a runtime call on a
uniform value, §8.45 costs) instead of re-running its initializer, which is cheaper for any real
initializer and one evaluation instead of N. Programs without `const` statements are unchanged
(`lower_impure_consts` returns early), the compiler's own IR included. Behaviour change, chosen to
match `let`: a function that reads a main-file const before the const's statement ran (top-level
code calls it above the `const` line) now stops with "module variable 'C' was read before its 'let'
ran (declared on line N)" instead of evaluating the initializer there; the message says `let` for a
const. A function that names a const declared later in the file now compiles (the old build gave
E1002) and reads it at run time. No program in the repository does either.

**Feeds and limits later phases.** A const that becomes a module variable is read as `any`, like
every module variable (typed getters are the open §8.45 follow-up). A const inside a match arm
expression body or a block lambda that is not lifted to a function is still pasted.
Not fixed here (lead's item 2): a bool read out of a list prints `0`/`1`, but this is not specific
to baked lists. `let g = [false, true]; print(g[0])` in a function prints `0` too, as do `for x in g:
print(x)`, a dict value `{"a": true}["a"]` and `[1, true, "x"][1]`, tags off and on alike, while
`print(g)` prints `[false, true]` and a typed binding (`let b: bool = g[0]`, a `-> bool` return)
prints `false`. Cause: the list holds bool boxes, `nova_rt_list_get` strips a bool box to 0/1 by
design (`nova_rt_unbox_elem`: a bool box is "not a legal any payload"), and the IR types an untyped
`index_get` as `val`, so print dispatches on an int. The fix is a bool element type in the IR's own
inference (a `boollist` beside `intlist`/`floatlist`, about 20 to 40 sites) or carrying the type
checker's element types into the IR; either changes tags-off output of every program that prints an
untyped bool element, so it is left for its own unit.

### 8.58 A bool in a uniform slot is its bool box, in both tag modes (Phase 1, 2026-12-14)

**Found by** the §8.53 follow-up list and probes against the e90 build (rc_e90 + rt65). Bool literals
and builtin or declared-bool results already printed `true`/`false` (§8.51, §8.53). A bool that passed
through a uniform slot did not, in either mode:

- a list built by `map` with a bool callback printed `[0, 1, 0]`;
- `ok(true)`, `some(false)` and `match` payloads printed `1`/`0`;
- so did a bool passed through an untyped parameter or return, sent over a channel, or read back
  from a dict or an `any` struct field;
- `min`/`max` of a bool list printed `0`/`1`;
- `json_encode` wrote `[0,1,0]`;
- `type_of`/`type_name` said `"int"`.

Separately, a dynamic `if` on an empty `any` string, list or dict was true, while `bool(x)` and
`let b: bool = x` said false (§8.53 decision 1).

**Cause.** Decision T (a bool in a uniform slot is a bool box) was applied only to literals and to
some builtin edges. Every other edge where a raw bool register enters a uniform slot still passed
the raw 0/1:

- the call edge into an untyped/any parameter (user functions and builtin any/elem/tvar params);
- the return edge of an any/val function;
- trampolines (the callback result: §8.22 R's trade kept it 0/1 with tags off, and tagged it with
  tags on);
- closure captures, dyn_call arguments and slot stores into generic slots;
- channel send, `ok`/`err`/`some`/`format_one`;
- make_struct and field_set into an `any` field.

With tags on, §8.22 B1/B2 tagged these bools as the int 0/1, so the value had lost its kind in
both modes.

Two runtime egresses made it worse:

- `nova_rt_unbox_elem_slow` turned a stored bool box back into the int (§8.22 B3);
- `min`/`max` of a list returned the count, not the element.

Once bools are boxes, every uniform→int edge must decode a box. Several of those edges were
tags-only, because with tags off a uniform int was raw:

- int params (`@pdecl@`), bitwise operands and int struct fields;
- the any→int return edge;
- list positions (the §8.14 index edge);
- the `@bpint@` builtin int params.

The IR constant folder also turned `x+0`, `x-0`, `x*1`, `x/1`, `x|0`, `x^0`, `x<<0`, `x&x` and
`x|x` into a copy of `x`. That fold runs before type inference, so on a uniform `x` (a bool box, or
a string) the "arithmetic" returned the box itself.

The dynamic `if` takes `nova_rt_truthy`, which tested only the handle for non-zero. A condition
whose register the IR had narrowed to `str`/`list`/`dict` (from `let a: any = ""`, or a dict read)
was not routed to truthy at all; it got a raw `icmp ne 0`.

**Fix.** Producers: bool → uniform is `nova_rt_bool_to_uniform`, which gives the shared immortal
`true`/`false` cell (`nova_rt_bool`), in both modes. There is no allocation per bool. The edges
that now box a bool register in both modes:

- the call edge (user any/val params and builtin any/elem/tvar params; not a declared-bool or
  `@pdecl@` param);
- the return edge (frt any/val);
- trampolines (`_tr_tags=2`);
- make_closure captures, dyn_call arguments and slot_store into a generic slot;
- channel/pid send, `ok`/`err`/`some`/`format_one`;
- make_struct and field_set into a declared-`any` field.

In each of these, int tagging stays tags-only.

Consumers (a uniform value bound for a raw int place) now decode in both modes:

- `ir_untag_int_reg` emits `nova_rt_untag_int` with tags on and `nova_rt_bool_raw` with tags off;
- `@pdecl@`, `@tramptgt@` and `@bpint@` are seeded in both modes (`ir_seed_builtin_abi` lost its
  `tags` parameter);
- the bitwise, make_struct "i", field_set int and return-edge frt-int rules are no longer gated;
- a new gate-off index edge (`ir_index_pos_uniform`) decodes a uniform position into a known
  list/str/bytes;
- a dyn_call result is recorded `any` in both modes, so a declared-bool parameter gets
  `nova_rt_to_bool`. Without this, `opt(o, is_sel(i))` in prism_ui_segment marked every option
  selected.

Runtime changes:

- `nova_rt_unbox_elem` keeps a bool box.
- `nova_bool_box_raw`/`nova_bool_box_int` give the 0/1 where a bool is used as a number. They use
  two pointer compares, because the only bool boxes are the two cells. They are used by:
  - callback keys (`nova_cb_key`: group_by/sort keys stay 0/1, as `d[b]` keys do);
  - list positions (`nova_index_get_at`/`set_at`, and `nova_rt_list_get` on its out-of-range path
    only);
  - dict key hashing (`d[bl[1]]` with int keys);
  - `nova_null0` (arithmetic);
  - `nova_rt_untag_int_slow` and `abs`.
- `min`/`max` of a list return the winning element (`nova_list_minmax_any`), compared as counts.
- `is_null(false)` stays true, as `false == null` already is.
- The oddball cells are made eagerly at the end of `nova_rt_init`. This is single-threaded, so
  plain reads of `g_true_box`/`g_false_box` race with nothing. The lazy init keeps its CAS for any
  entry without init.

Fold: the identity folds above are removed from `ir_const_fold`. LLVM folds them for typed ints.

Dynamic `if` (decision 1, decided here on corpus evidence, below):

- `nova_rt_truthy` answers non-box values with `nova_rt_to_bool`, so an empty string, list, dict
  or bytes is false. It has a small-int fast path with tags off.
- `nova_cb_truth` (HOF predicates) does the same.
- Branch conditions typed `str`/`list`/`intlist`/`floatlist`/`dict`/`bytes` are routed to truthy
  like `any` (`ir_cond_needs_truthy`). The checker rejects such conditions when it can see the
  type, so these come only from an `any` the IR narrowed.

Libraries that dispatched on `type_of(v) == "int"` and documented that a bool arrives as `"int"`:

- `std/encoding/rlp` (both copies) encodes a bool as the integer 1/0;
- `forge_statsd._statsd_fmt_num` writes a bool as 1/0.

Their KAT vectors are unchanged.

Decisions recorded:

- `min(true, 5)` and `max` of mixed values return the winning argument, as Python does.
- `and`/`or` on boxes return the operand (`true and false` → `false`).
- Callback, group and sort keys stay the int 0/1.
- `is_null(false)` stays true.
- `true + 1` is 2, as before. No language change was needed: every arithmetic edge decodes.

**Evidence.**

- Golden `c01_bool_uniform_golden.nova`: 38 checks, `attempted=38 expected=38`. Its negative
  controls show that ints in the same slots stay ints, and that `if` on an any int stays
  int-truth.
  - Old build (rc_e90 + rt65): 21 FAIL in each mode (tags off and tags on). Every failure is a
    0/1-for-bool print, `type_of` "int", or the three dynamic-`if` checks. The arithmetic checks
    pass on the old build too.
  - New build: 0 FAIL in tags off and tags on, at -O0 and -O2, with FULLRC and NOVA_NO_FULLRC.
- Probes: the same bool prints the same, tags off == tags on, for:
  - map named/lambda lists and their elements;
  - `ok`/`some`/`match` payloads;
  - untyped param and return, channel, dict read-back and `any` field;
  - min/max, `type_of`/`type_name`, json, sorted, reduce, filter and f-strings.
- The arithmetic results are identical to the old build:
  - `+1`, `*2`, unary minus, `5-b`, `& | <<`, `/1 *1 +0 -0`, `% 2`, `** 2`, `abs`, `int()`,
    `float()`, `sum`, `hash`;
  - an int parameter, an int field, an annotated int local;
  - `range(b+1)`, a list index, an int dict key.
- Decision 1 evidence: an instrumented runtime reported every `nova_rt_truthy` call whose answer
  `bool(x)` would flip, then re-ran with the flip.
  - Scope: 1,015 test programs with a bare or compound condition (`if`/`while` without a
    comparison), compiled with the new branch routing.
  - Result: 87 reached a dynamic condition and none ever met an empty string/list/dict there
    (0 HIT). The other 880 have no dynamic condition; 25 are compile-error tests and 23 failed to
    link (the sqlite/ODBC programs).
  - No program depends on the old truth.
- Tags-off output changes (narrow quick sweep plus the library sweep). Each one is a correction:
  - `_probe_bool_tag.nova`: `type_name` int → bool, and `is_bool` false → true, for a bool from a
    list index, a loop, an untyped parameter and a dict.
  - `_type_of_test.nova`: its "KNOWN RESIDUAL" check (`type_of` of a bool read back from a dict
    was `"int"`) now gets `"bool"`. The check is renamed `any_bool` and expects `"bool"`.
  - `generics_test.nova`: `print(identity(true))` printed `1`, now prints `true`.
  - Goldens whose bool expectations encoded 0/1 were updated. The bool tokens are the only
    change, and the old and new outputs are identical between tags off and on.
    - `c01_bool_callback_edge_golden`: three `true` lines, plus `[false, false, true, true]`.
    - `c01_builtin_kinds_golden`: "max of pushed bools" is `true`.
    - `c01_compare_param_edge_golden`: three `yes/no true|false` lines.
    - `c01_kat_result_bool_golden`: unwrap ok(true), format, ok(bool box).
    - `c01_review_edge_golden`: three `[false, true]` lines.
    - `c01_hof_egress_golden`: 11 strings. The bool typed and generic lists now agree, and the
      result callbacks print `15true227911`.
  - Timing-only lines (not changes): `_kat_ini_parse_audit`, `_kat_properties_audit`,
    `_kat_yaml_parse_audit`, `_f31_scalar_det` and `messagepack_perfscale_kat` print elapsed_ms.
  - `_kat_rlp` and `statsd_kat` are unchanged, after the two library fixes above.
- Library sweep: 85 programs that import one of the 61 modules that test `type_of(...) == "int"`
  with no `"bool"` branch. After the rlp and statsd fixes, 77 have the same output as the old
  build. Of the rest, 6 fail to link on both builds (sqlite/ODBC); `messagepack_perfscale_kat`
  differs only in timing lines; `_kat_prism_ui_segment` was the dyn_call bug fixed above.
- Fixpoint: RECONVERGED cc7f7b0fc97302f3 (gen5.ll == gen6.ll, from the committed source).
- Narrow quick sweep (bool-printing programs: map with a comparing callback, `ok`/`some` of a
  bool or comparison, `type_of`/`type_name`, dict/list stores, push and send of comparisons):
  - attempted 170 == expected 170.
  - Tags off with FULLRC: 156 same, 14 changed. Tags off without FULLRC: 158 same, 12 changed.
    The changes are exactly the corrections and timing lines listed above. The four timing
    programs were re-diffed by hand: only elapsed_ms or "parse in N ms" lines differ.
  - Tags on: 152 same, 10 FIXED (the corrected programs now match tags off), 4 BOTHWRONG (the
    four timing programs), 4 SKIP (no tags-on reference). Nothing BROKEN.
  - `_kat_prism_ui_segment` is the same as the old build in both modes.
- Golden `c01_bool_uniform_golden`, old against new, attempted=38 expected=38 every time:
  | config | old build | new build |
  |---|---|---|
  | tags off -O0 FULLRC | 21 FAIL | 0 FAIL |
  | tags on -O2 FULLRC | 21 FAIL | 0 FAIL |
  | tags off -O2 NO_FULLRC | 21 FAIL | 0 FAIL |
  | tags on -O0 NO_FULLRC | 21 FAIL | 0 FAIL |
- All 57 c01 goldens pass with the fixpointed compiler in the same four configs.
- Prism KATs: 134 of 134 passed, 0 failed, both with FULLRC and with NOVA_NO_FULLRC=1.
- `check_ir_attrs`: 0 problems. `nova_rt_bool_raw readonly` is now confirmed by LLVM, so it was
  removed from `tools/ir_attrs_debt.txt`. `nova_rt_bool_to_uniform` lost `readnone`, because its
  lazy path writes.
- `check_wasm_symbols`: PASS (1463 runtime functions, both tag modes). `check_builtin_kinds`: PASS
  (1311 registrations).

**Effect on speed, memory and safety.**

- Memory: none per bool. The two cells are immortal, and they are made once, at `nova_rt_init`.
- Tags on: the conversions replace §8.22's tags at the same edges, so the cost is unchanged.
- Tags off: new calls appear only where a uniform value meets a raw place:
  - `nova_rt_bool_raw` at any→int edges. This is two compares, and is now LLVM-confirmed
    `readonly`.
  - `nova_rt_bool_to_uniform` where a bool enters a uniform slot.
  - `nova_rt_to_bool` behind non-box dynamic conditions, behind a small-int fast path.
- A 20M-iteration micro loop (an any int into an int param, plus a dynamic `if`), tags off:
  - Cachegrind with cache simulation shows 112.4M instructions against 112.9M on the old build
    (an earlier build of this change read 117.9M with plain cachegrind). D1/LL misses and branch
    mispredicts are the same.
  - Wall time on this host still read about 217 ms old against 260-290 ms new. Padding the
    functions did not change it, and a hunk-by-hunk bisect found no single cause. A loop with only
    the int-param edge reads about +3%, which is noise level here. It is recorded for the GATE 4/5
    owner as unexplained, not as a measured instruction cost.
- Removing the identity folds costs nothing measurable on typed code: LLVM folds `add x, 0`. On
  uniform code it calls the runtime op, which is the correct answer.
- Safety:
  - The cells are published before any thread, and the lazy path keeps its CAS.
  - There is no new heap traffic.
  - A bool box can no longer be mistaken for an int position or a dict key (both decode it), nor
    for a pointer in arithmetic (`nova_null0`).

**Feeds and limits later phases.**

- A "." struct field, a declared `bool` field included, still holds a raw 0/1 with tags off and a
  tagged 0/1 with tags on (§8.22). Its typed reads take it raw. Boxing it needs the gate-off
  field_get for declared-bool fields to decode through `nova_rt_to_bool`.
- Trampoline int params with tags off (`ir_tramp_param_raw`) stay unconverted, for speed: a bool
  element into a declared-int callback parameter is the box there. This was already so for bool
  list literals before §8.58.
- `@cabi@` seeding stays tags-only, so the return edges of `@export` functions are unchanged with
  tags off.
- Dict keys print as stored. A bool key is its box, and `group_by` keys stay `"1"`/`"0"` by
  decision.
- The 59 other std/forge/prism modules that test `type_of(v) == "int"` with no `"bool"` branch
  only see a bool if a caller passes one. msgpack/cbor/bson/ubjson have native booleans, and
  should map `"bool"` to them, which would change those formats' bytes. That is left to their
  owners; none of their tests changes today.
- `x - x` → 0 and `x * 0` → 0 still fold before inference. They are wrong for a float `x`
  (int 0 for 0.0) and for NaN. This predates §8.58.
- `sorted(list)` sorts its argument in place, as well as returning it. This was found while
  writing the golden, and predates §8.58.
- §8.53's `none == 0` pairing can be revisited now that bools never travel as ints.

### 8.59 Struct literals are type-checked; `f32` annotations, float module variables and float parameters convert an int (Phase 1, 2026-12-14)

**Found by** the open items of §8.55 (struct literals) and §8.54 (f32, module variables written in a
function, float parameters). Each was reproduced on the base build (rc_e90 + rt65) first.
- `Pt { x: undefined_var, y: 2 }` compiled, and `p.x` printed 0. So did a misspelled field
  (`Pt { x: 1, yy: 2 }`: `yy` dropped, `y` stayed 0), a field given twice (the last one kept), a
  wrong type (`Pt { x: "str", y: 2.5 }` printed the string's address, 70368744177720, and the
  double's bits, 4612811918334230528) and an undeclared struct (`Nope { x: 1 }` was the int 0).
- A missing field was filled with 0. For an int field that read 0; a missing string field was a
  null pointer, and `print(d.s)` segfaulted. Struct declarations have no field defaults (the parser
  rejects `b: int = 7`), so there is no default to apply.
- `let a: f32 = 4` printed 4 and `a / 2` gave 2; `f32(4)` printed 0.0 and `f64(7) / 2` printed
  1.97626258336499e-323.
- `let G: float = 1.5` written `G = 3` in a function printed 3, and `G / 2` gave 1. An imported
  module's `let GF: float = 2` was wrong even before any write: its first-use initializer stored
  the int, and `GF / 4` gave 0.
- `fn half(x: float) -> float` with `x = 5` returned 2.0 (integer division, then the float return
  conversion).
All of these gave the same wrong answer with tags off and on.

**Cause.**
1. *Struct literals.* The type checker's `ti_infer_expr_inner` had no case for `struct_init`, so a
   literal fell to the default `any` and its field expressions were never inferred. Nothing else
   checks them: the IR's `struct_init` lowering places each named field by name, skips a name the
   struct does not have, leaves a missing field as the register "0", and lowers an unknown struct
   name to `const_int 0`.
2. *`f32`.* The annotation bridge is a `copy` typed `float` width f32 (`let x: f32 = e`), but
   `ir_infer_one`'s copy rule takes the kind of the source register, so an int source made an int
   copy: no conversion and no width. `f32`/`f64` were registered with an `any` parameter, so the call
   passed the int raw (or tagged) and `nova_rt_to_f32`/`nova_rt_to_f64`, which take double bits,
   read the int's bits.
3. *Module variable writes.* §8.54 converted only the module-level `let`. A bare `G = e`, `G op= e`
   or an assignment target that writes a module variable's cell (`ir_mvar_store`) stored the value as
   it was. An imported module's initializer is lowered as such a bare `GF = <init>`, so it had the
   same hole.
4. *Float parameters.* The annotation kind that makes `x = e` convert (§8.54's `@ann@<name>` in
   `ir_locals`) was only recorded by a `let`; a parameter's annotation lives on the parameter.

**Fix.**
1. *Type checker: `ti_infer_struct_init`.*
   - Every struct and enum variant declaration is recorded in a new `TiState.ti_struct_decls`
     (`ti_register_struct_decl`): its generic names, its field `Param`s in declaration order, and
     the type a literal of it has (the struct, or for a variant its enum, as the positional
     constructor returns). Recorded at the six places the checker registers a field map: same-file
     `type` and enum, and both import paths for structs and variants.
   - Each field expression is inferred, so an unknown name is the usual E1002. Its type is checked
     (a deferred constraint, `expected <field type>, found <value type>`, E1001) against the field
     type made from the declaration with a FRESH variable per generic parameter for each literal, so
     `Box { v: 41 }` and `Box { v: "s" }` both check.
   - An unknown field is E1010 (`struct Pt has no field 'yy'; did you mean 'y'?`). A field given
     twice, and a field left out, are E1018 (`this User literal is missing field 'name'`). A literal
     with `...base` takes the fields it does not name from `base`, which must have the literal's
     type, so it is not checked for missing fields.
   - An undeclared struct name (no declaration, and no binding of that name in scope) is E1002
     `unknown struct type 'Pointt'; did you mean 'Point'?`. A name with a binding but no recorded
     declaration keeps the old `any`, with its field expressions inferred.
   - The literal's own type is a fresh variable bound to the struct by a deferred constraint. That
     is exactly what the positional constructor `S(...)` gives, so what the checker knows downstream
     of a literal (field reads, method calls, arguments) is what it already knew downstream of the
     constructor call. In particular §8.55's IR-level E1016 for `let p = Pt {..}; p.nrom()` still
     fires (correctness row `method_unknown_literal` passes unchanged).
2. *`f32`.*
   - `ir_ann_bind_kind` gives "float" for `f32` too, so an `f32` let, a later `x = e`, an `f32`
     parameter and a declared `-> f32` return convert as §8.54's float ones do.
   - `ir_infer_one`: a float-typed `copy` whose source `ir_float_dest_conv` would convert is a
     float copy (with the annotation's width). `ir_infer_block` has the matching row: the copy reads
     `ir_float_dest_conv(source)` (int -> `nova_rt_int_to_float`, uniform ->
     `nova_rt_uniform_to_float`). Same test on both sides, as §8.54's slot_store row.
   - `f32`/`f64` are registered with a plain `float` parameter, so `ir_seed_builtin_abi` seeds
     `@bpflt@` for `nova_rt_to_f32`/`nova_rt_to_f64` and §8.52's call edge converts an int or
     uniform argument. A float argument is boxed as before (neither is raw-float-safe). No runtime
     change.
3. *Module variable writes: `ir_mvar_write`.* `module_var_anns(stmts, mvars)` records each module
   variable's annotation kind from its declaring top-level statement, in a new
   `IrBuilder.ir_mvar_anns` (swapped with `ir_mvars` while an imported module is lowered). The
   three write sites (bare assignment, compound assignment, assignment target) go through
   `ir_mvar_write`, which wraps the value in `nova_rt_to_float` when the declaring `let` is
   float-annotated, as §8.54's module-level `let` does. The `let` itself still converts by its own
   annotation.
4. *Float parameters.* `_ir_lower_function_body` records `@ann@<param> = "float"` for a parameter
   whose annotation `ir_ann_bind_kind` calls float, so `x = e` and `x op= e` in the body store the
   double (§8.54's slot_store row).

**Decisions** (made myself, per the standing owner preference):
- *A missing field is an error*, not a zero fill. NOVA structs have no field defaults, and the zero
  fill is not a value of every field type (a missing string, list or struct field was a null
  pointer that crashed on use; a missing bool read 0). Rust and Swift reject a missing field too.
  The corpus scan found no program that relied on the zero fill.
- *A field given twice is an error* (the last value was kept silently). No program in the repo
  does it.
- *The literal's type is bound by a deferred constraint*, like the constructor call, rather than
  being the struct type at once. The immediate type would also have checked every later use of the
  value (field reads, method calls), but generic field reads share one type variable across uses
  today (`fn f(b: Box) -> int` returning `ni(b.v)` makes `Box("s")` an error), so that would
  newly reject valid programs. That is a separate gap (below).
- *`f32` counts as a float annotation everywhere `float` does* (let, reassignment, parameter,
  module variable, declared return), and `f32(x)`/`f64(x)` take a float argument in the checker:
  `f32("1.5")` is now a type error. It used to read the string pointer's bits as a double. No
  program in the repo calls either with a non-number.

**Evidence.**
- *Golden* `c01_struct_literal_golden`, 27 checks (`attempted=27 expected=27`): f32 let of an int,
  its division, of an int variable, rounding 16777217 to 16777216, reassignment; `f32(4)`,
  `f64(7) / 2`; a main-file float module variable set, divided and compounded in functions; an
  imported module's float variable at first use and after a write (module `_c01_float_mvar_mod`);
  a float parameter reassigned with a literal and with an int variable; valid struct literals:
  plain, fields out of order, `...base`, nested, a float field from an int, generic `Box` with an
  int, a string and a list, string, list and bool fields; two negative controls.
  - Old build (rc_e90 + rt65): 14 of 27 FAIL, the same 14 tags off and on, at -O0 and -O2, and with
    `NOVA_NO_FULLRC=1` (all eight configurations).
  - New build: 27/27 in all eight configurations (tags off/on x -O0/-O2 x full RC/`NOVA_NO_FULLRC`).
- *Negative compile tests*: six correctness rows, kind err with `.errre`: `struct_lit_undefined`
  (E1002), `struct_lit_bad_field` (E1010 with suggestion), `struct_lit_missing` (E1018),
  `struct_lit_type` (E1001), `struct_lit_unknown_type` (E1002 with suggestion), `struct_lit_dup`
  (E1018); also in `_neg_type_tests.ps1`. On the old build all six FAIL ("ran to status 0"). Full
  suite on the new build: attempted 80 of 80, PASS 69, FAIL 0, XFAIL 11, XPASS 0.
- *Newly rejected programs.* `nova check` (parse + type check) with the old and the new compiler
  over the repo's .nova files (the compiler itself aside): 4,335 files in full order, then every
  remaining file whose text has a struct literal shape or an `f32(`/`f64(` call (179 of the other
  5,364; the change cannot affect a file with neither, since imported module bodies are not
  type-checked by default). About 130 files hold about 330 struct literals. Exactly ONE program is
  newly rejected: `forge/_zorm_probe_mod.nova`, `OrmDb { drv: Sqlite(ch, n) }`, where the enum
  variant declares `pool: chan`. `chan` is not a NOVA type (`channel`/`Channel` are), so the field
  is a struct named "chan" and a channel does not fit it. It is genuinely wrong, and was already
  rejected outside a literal: the old compiler gives the same E1001 for `let d = Sqlite(ch, n)`. It
  surfaced now because the constructor call inside the literal was never inferred before. No other
  file changed its verdict or its error count.
- *Goldens*: all 57 `c01_*` goldens pass tags off and on.
- *Sweep* (quick tier plus `--grep` for struct literal shapes and `f32`/`f64`, plus the golden's
  module): attempted 156 = expected 156.
  - Gate off: OFF-SAMEOUT 151 in both memory modes, FAILSAME 3 (`_negty_f32mix` and
    `_negty_f32width`, meant to be rejected, with the same width-mismatch message; `doc_sample`,
    rejected by both builds for an unread variable). OFF-CHANGED 2: the new golden (the old build
    gets 14 checks wrong) and `_f31_scalar_det`, which prints `elapsed_ms`.
  - Tags on: SAMEOUT 149, FIXED 2 (the golden; `_f31_scalar_det`, timing), SKIP 5 (the 3
    FAILSAME; `_kat_cdecl` and `_kat_orm_phase3`, OFF-SAMEOUT on both builds). No new wrong output.
  - The tool says SWEEP FAIL only for these explained lines.
- *Prism KATs*, tags off: 134 of 134 with full RC and with `NOVA_NO_FULLRC=1`.
- *Checks*: `check_builtin_kinds` PASS (1311 registrations); `check_wasm_symbols` PASS;
  `check_ir_attrs` 0 problems. The runtime is unchanged.
- *Fixpoint*: RECONVERGED 0ed36a8786ac001e.

**Effect on speed, memory and safety.**
- *Compile time*: one dictionary entry per struct declaration and one deferred constraint per
  literal field, the same work as the positional constructor call.
- *Runtime*: an int (or uniform) value stored into an f32 binding, a float module variable or a
  float parameter costs one conversion call; float values are unchanged, except that every write
  to a float-annotated module variable goes through `nova_rt_to_float` (as its `let` already did).
  An f32 binding now carries a float store type, so the const-fold pass no longer forwards its
  stored register to loads (§8.54's rule for float slots; LLVM's mem2reg still promotes it).
- *Safety*: closes a type-system soundness hole: a struct literal can no longer put a value of the
  wrong type in a field, leave a pointer field null, or read an undefined name as 0.

**Feeds and limits later phases.**
- *Found, not fixed:*
  - A generic struct's field read returns the struct's ONE shared type variable
    (`ti_structs[name]` holds it), so a use that fixes it in one place fixes it everywhere:
    `fn f(b: Box) -> int` returning `ni(b.v)` makes `Box("s")` elsewhere an E1001. Struct literals
    avoid it by instantiating fresh variables; the constructor and field reads do not.
  - A deferred constraint from top-level code is reported with the function the checker happens
    to be in when it solves it: `let w = Pt("str", 2)` at the top level says `(in function
    'Pt__show')`. Same for struct literals and annotated lets at the top level.
  - `str(nm.on)` for a bool struct field prints 1 in both modes (also from the constructor
    `Named("x", true)`); `let on: bool = nm.on` prints true. A bool field read is not typed bool.
  - The parser does not accept a struct literal that spans lines (`Pt {` NEWLINE `x: 7, ...`), nor
    field defaults in a struct declaration.
  - A struct literal error inside an imported module is found only with `NOVA_CHECK_IMPORTS=1`
    (imported bodies are not type-checked by default), as for every other type error there.
- *Assumption*: the uniform-to-float conversions rely on decision T, as in §8.52 and §8.54.

### 8.60 Declared bool fields read as bools; `sorted` copies; no int folds of float arithmetic; trampoline int params decode a bool box with tags off (Phase 1, 2026-12-14)

**Found by** open items of §8.58 ("found, not fixed") and earlier helpers, each reproduced on the
base build (rc_e91 + rt66) before any change. All four were wrong in BOTH tag modes unless noted.

- `type Nm  on: bool` then `str(nm.on)`, `f"{nm.on}"`, `print(nm.on)`, `[nm.on]` and
  `type_of(nm.on)` printed `1`/`0` and `int`, also for the positional constructor `Nm("c", false, 5)`,
  a chained read (`h.inner.on`) and an enum payload (`match s  Lamp(l, i) => str(l)`).
- `let ys = sorted(xs)` reordered `xs` too. `_ergo_survey` printed `reversed(items)` of the
  already-sorted list.
- `f * 0`, `0 * f` and `f % 1` gave the INT 0 for a float `f` (`str` printed `0`), `-2.5 * 0` gave
  `0` (not `-0.0`), `5.5 % 1` gave `0` (not `0.5`), and `nan * 0 == nan * 0` was true.
- Tags off only: `map([true, false, true], add1)` with `fn add1(x: int)` printed
  `[70368744178361, ...]` (the bool boxes' addresses plus 1); `reduce(bs, sum2, 0)` likewise. With
  tags on these were already right.

**Cause.**
1. *Field reads.* `ir_type_of_field_decl` types a field read only for `float`, `int` and `string`;
   a declared `bool` read was `any`. The slot of a bool field holds the uniform int 0/1 (raw with
   tags off, tagged with tags on: the §8.22 "." rule), so the `any` register reached str(), the
   f-string formatter and print as the int 0/1. The slot can also hold a bool box (a uniform value
   stored through an untyped receiver, `x.on = v`), and the address-taken by-name read
   (`nova_rt_field_get`) returns a box. The enum payload binder (`ir_bind_variant_payload_type`)
   had the same gap.
2. *sorted.* The parser renamed `sorted` to `sort` (as it renames `reversed` to `reverse`), and
   `nova_rt_list_sort` sorts in place and returns its argument. `reverse` builds a new list, so
   only `sorted` was wrong.
3. *Folds.* `ir_const_fold` runs before type inference and folded `x - x`, `x * 0`, `0 * x` and
   `x % 1` into `const_int 0` whatever `x` was. §8.58 removed the identity folds for the same
   reason and left these.
4. *Trampolines.* The trampoline decodes an argument for a target param that reads it raw
   (`ir_tramp_param_raw`: declared int, or typed int/bool by its callers) with
   `nova_rt_untag_int`, tags on only. Since §8.58 a uniform bool is its bool box in both modes, so
   with tags off the box went into the `int` param unconverted.

**Fix.**
1. `ir_type_of_field_decl("bool")` and the payload binder give `bool`. A new
   `ir_emit_field_read` emits every typed field read: a bool field is read as its uniform slot and
   converted by `nova_rt_to_bool`, which answers each form the slot can hold (raw 0/1, tagged 0/1,
   a bool box); every other field keeps the single typed `field_get`. The register is then a bool
   and every bool consumer (str, f-string, `not`, `if`, list store, compare, call edge) already
   handles it. The slot representation, the struct layout and the runtime readers of struct
   fields (str() of a struct, to_json, by-name reads) are unchanged.
2. `sorted` is its own builtin: `nova_rt_list_sorted` = `nova_rt_list_sort(nova_rt_list_copy(xs))`,
   registered like `sort` (resolve_runtime_fn, the type registry, both declare lists, the result
   kind list, the docs map) and in docs/STDLIB_API.md, whose `sort` row now says it sorts in place
   (it said "stable sort", and the compiler's doc map said "returns a new list"; both described
   `sorted`, not `sort`). A value that is not a list gives an empty list, as `list_copy` does, so
   the result is always a fresh list and its ownership never depends on the argument.
3. The `x - x`, `x * 0`, `0 * x` and `x % 1` folds are removed. LLVM folds them for typed ints
   (`sub x, x`, `mul x, 0`, `srem x, 1`). The bitwise absorbing folds (`x & 0`, `x ^ x`, `0 << x`,
   `0 >> x`) stay: their operands are decoded ints in every mode. The both-constant folds stay.
4. The trampoline decodes such a param in both modes: `nova_rt_untag_int` with tags on,
   `nova_rt_bool_raw` with tags off (the gate-off decode `ir_untag_int_reg` uses at every other
   uniform-to-int edge since §8.58).
5. Runtime: `nova_rt_to_bool` is split like `nova_rt_untag_int`. The 0, raw 1 and tagged-int cases
   are answered in a leaf function, and everything else goes to `NOVA_NOINLINE
   nova_to_bool_slow`. Before this, its prologue saved registers before the first test.
   Semantics are unchanged: for an odd `v`, `nova_tag_decode(v) != 0` is `v != 1`.

**Decisions (mine, per the standing owner preference).**
- *Read-side conversion, not a new slot representation.* The alternative was to make a bool field
  a raw "typed slot" like an int field ("i"): canonical raw 0/1 in both modes, read with no call.
  That needs every writer of a bool slot to canonicalize (make_struct, field_set, the by-name
  set, from_json/from_dict and the variant constructors in the runtime) and every runtime reader
  (`nova_field_slot_uniform`, str() of a struct, to_json, json_pretty, field_get_or) to change
  from `nova_cb_truth` to the raw 0/1. That is a much wider change with more ways to be
  half-done. The read-side call is cheap, which the measurement below confirms: the old `if p.on`
  already paid a `nova_rt_truthy` call on the `any` register. It is now one `nova_rt_to_bool`
  call, and the bool consumers that follow are free.
- `type_of(nm.on)` is now `"bool"`, and a declared bool field prints `true`/`false`. This is
  user-visible in both modes, and it is the same direction §8.53 (declared bool params) and
  §8.58 (uniform bools) took.
- `sort` keeps sorting in place. Twelve corpus programs call `sort(xs)` as a statement, so this
  is not changed. `reversed` was already a copy, so it is not touched.
- The trampoline decode is a plain call (about 13 instructions per callback per int param, tags
  off). An inline fast path needs either an address threshold, which wasm breaks (boxes may sit
  low there), or the two bool cells exported as data symbols. Tags on already pays the same call.

**Evidence.**
- Golden `c01_field_bool_golden.nova` (30 checks: 18 field and payload checks, 4 `sorted`/`sort`,
  5 folds, 3 trampoline). The negative controls are the int and string fields, `sort` in place,
  the int folds (`7 * 0`, `7 % 1`) and an int list through the same callback.
  | config | old (rc_e91 + rt66) | new |
  |---|---|---|
  | tags off, FULLRC | 17 FAIL | 0 FAIL |
  | tags on, FULLRC | 15 FAIL | 0 FAIL |
  | tags on, NO_FULLRC | 15 FAIL | 0 FAIL |
  | tags off, NO_FULLRC | 17 FAIL | 0 FAIL |

  The new build was checked at both -O0 and -O2, with `attempted=30 expected=30` every time. The
  two extra old failures with tags off are the trampoline checks.
- One golden updated: `c01_struct_iter_edge_golden` "bool field set" encoded the old `0`; it now
  expects `false`. All 60 c01 goldens pass with tags off and on on the fixpointed compiler.
- Sweep (quick tier plus every program that declares a bool field, calls `sorted(`, or has a
  `* 0` / `% 1` / `0 *` operand): attempted 157 == expected 157.
  - Gate off: 154 same with FULLRC and 153 with NO_FULLRC. The changes are:
    - the new golden;
    - the updated golden;
    - `_ergo_survey`: `reversed(items)` now reverses the unsorted list, as in Python. This is a
      correction;
    - `_f31_scalar_det` in one memory mode (elapsed_ms, timing only, as in §8.53/§8.58; on the
      first run of this sweep it was the FULLRC mode).
  - Tags on: 142 SAMEOUT, 3 FIXED (the three corrections above, now matching tags off), 1
    BOTHWRONG (`_f31_scalar_det`, timing), and 11 SKIP. The SKIPs are ORM/Postgres programs with no
    tags-on reference, and they are OFF-SAMEOUT. Nothing is BROKEN. The tool says SWEEP FAIL only for these explained OFF-CHANGED lines.
  The sweep ran on the final source except for one later rename of the runtime's slow-path
  helper (for check_builtin_kinds, no behaviour change). The goldens, the KATs and the checks
  below were rerun after the rename.
- Prism KATs (tags off): 134 of 134 passed in both FULLRC and NOVA_NO_FULLRC=1.
- check_ir_attrs: 0 problems. check_wasm_symbols: PASS (1464 declared, up from 1463 by
  `nova_rt_list_sorted`, in both tag modes). check_builtin_kinds: PASS (1312 registrations). It
  follows `nova_rt_to_bool` into `nova_to_bool_slow` (a helper without the `nova_rt_` prefix and
  with NOVA_NOINLINE on its own line, so the tool reads its body). Negative control: a mutated
  `return 7` in the slow path gives BOOLRET.
- Fixpoint: RECONVERGED 42086bc22bc465c7.

**Effect on speed, memory and safety.** All runs below are best of 5, linked at -O2, with
instruction counts from cachegrind (`--cache-sim=no`). The host is shared, so wall time is noisy.
- `bench_track8` and `_bench_struct` (int fields only): their IR is byte-identical to the old
  build except one added `declare`. Wall time: 12 ms against 12 ms elapsed, and 24 ms against
  25 ms.
- Bool-field micro (`if c.alive` over 1000 structs, 20M reads):
  - tags off: 2.988G → 2.862G instructions (-4.2%). The old `nova_rt_truthy` on the `any` read
    cost more than the split `nova_rt_to_bool`.
  - tags on: 2.9819G → 2.9815G (equal).
  - Before the runtime split, the new read cost +0.9% tags off and +6.0% tags on.
- Trampoline micro (`map(xs, add1)` over 1M ints, 10 rounds, tags off): 1.509G → 1.639G
  instructions (+8.6%). This is the `nova_rt_bool_raw` call per callback (see the decision
  above). Tags on is unchanged.
- Memory: no change. Struct layout is unchanged. `sorted` allocates the one copy it returns, as
  Python does.
- Safety: removes four classes of silent wrong answers. The trampoline case passed a heap address
  into int arithmetic.

**Feeds and limits later phases.**
- Found, not fixed:
  - A bare unit-variant pattern in a `match` (`Dark => ...` for an enum variant `Dark` with no
    payload) emits invalid IR (`call i64 @nova_rt_eq(i64 , ...)`) and fails to link in both modes.
    `_ =>` works.
  - `str(nan)` prints `nan.0` (Python: `nan`), and `str(inf - inf)` does too.
  - `call_by_name` param decoding (`ir_byname_abi` codes 1/2) is still tags-on only, so a bool box
    passed by name into a declared-int param is not decoded with tags off. It is the same class as
    cause 4, through the runtime.
  - `sort` is documented "stable" nowhere now, and qsort is not stable. That is invisible for
    ints, strings and bools; it is visible only for equal floats in different forms (raw against
    boxed).
- The bool-field slot still holds the uniform int 0/1 (raw tags off, tagged tags on). Making it a
  raw typed slot like "i" would let the read drop the call. That belongs to the representation
  work, and the field readers in the runtime would change with it.
- An inline gate-off decode for `nova_rt_bool_raw` (trampolines and `ir_untag_int_reg`) needs the
  two bool cells as exported data symbols; that is left for the gate flip (1.8).

### 8.61 Library serializers and kind-dispatch give a bool its own form (Phase 1, 2026-12-14)

**Found by** §8.58 follow-up. Since §8.58 a bool in a uniform slot is its bool box, and
`type_of`/`type_name` say `"bool"` (they used to say `"int"`). About 59 std/forge/prism modules
dispatch on `type_of(x) == "int"` (or `type_name`) with no `"bool"` branch. A survey grepped by
concept (`type_of(`, `type_name(`, `is_int(`, `== "int"`) across std/, nova-compiler/std/, forge/,
prism/ and test_programs/ (the local sqlitex copy).

**Cause.** These modules were written when a bool reached them as int 0/1. Now a bool misses the
`"int"` branch. Worse, `false == null` and `false == 0` are both true, so a `v == null` test placed
first catches `false`. Before this fix, with the e91 build (rc_e91 + rt66), in both tag modes:

- msgpack `true` encoded as `c0` (nil);
- a bson bool became a null element;
- a binary-plist bool became the int 0;
- bencode wrote `de`;
- edn and yaml wrote `false` as `nil`/`null`;
- an influx bool field was quoted as a string;
- otel sent `intValue "true"`;
- a cookie `Secure: true` flag was dropped;
- a template `false` section rendered;
- a workflow `true` guard failed;
- a sqlitex bool parameter was bound as text, so `forge_orm` bool columns read back as `""`.

The decoders gave back an int 0/1 where the format has a native boolean.

**Fix.** Each module now tests `t == "bool"` *before* `v == null` and `t == "int"`, and writes the
format's own boolean. Decoders give back a real bool. Where a module had an explicit marker
(`msgpack_bool`, bson/ubjson/plist/influx markers), the marker and the native bool share one small
helper, so there is no copy-paste:
`_mp_encode_bool`, `_bs_bool_byte`, `_ub_encode_bool`, `_plist_bool_desc`, `_infl_fmt_bool`.
Every std module is changed identically in `std/` and `nova-compiler/std/`.

| module | verdict | encode / decode |
|---|---|---|
| std/data/msgpack | FIXED | true/false to `c3`/`c2`; `c2`/`c3` decode to bool |
| std/encoding/messagepack | FIXED | same; the `msgpack_bool` marker shares the helper |
| std/data/cbor | FIXED | `f5`/`f4` (major 7, info 21/20); decode to bool; `cb_encode_bool(int)` unchanged |
| std/encoding/bson | FIXED | element type `0x08`, byte 01/00; decode: nonzero is true |
| std/encoding/ubjson | FIXED | `T`/`F`; decode to bool |
| std/encoding/plist (bplist00) | FIXED | `0x09`/`0x08`; decode to bool (before: encoded as int 0) |
| std/encoding/avro | FIXED (decode) | the boolean decoder returns a bool (the encoder already took any truthy value) |
| std/encoding/thrift | FIXED (decode) | BOOL field decodes to bool |
| std/data/bencode | FIXED | BEP-0003 has no boolean: `i1e`/`i0e`, the common convention; documented in the header |
| std/data/edn | FIXED | `true`/`false` written and parsed as bool (before: `false` was written `nil`) |
| std/data/yamlemit | FIXED | `true`/`false` (before: `false` was emitted as `null`) |
| std/net/cookie | FIXED | `_ck_truthy` treats a bool by its value |
| std/text/template_engine | FIXED | `_tme_truthy`: a bool is falsy iff false |
| forge/forge_influxdb | FIXED | line protocol `t`/`f` (before: a quoted string) |
| forge/forge_otel | FIXED | `{"boolValue": v}` |
| forge/forge_workflow | FIXED | guard: a bool is its own truth |
| forge/sqlitex + test_programs/sqlitex | FIXED | bool bound with `sqlite3_bind_int` 1/0 (SQLite has no bool type) |
| forge/forge_mongodb | FIXED | reply `ok` may now be a bool (the bson decode change); the check was pulled out as public `mongo_reply_status` |
| forge/forge_json_pretty | doc only | a decoded true/false already renders through `str()` per §8.58 |
| rlp, statsd | done in §8.58 | - |
| tomlwrite, toml (comment only), schema, inspect, diff, typename, gql_schema, migrate, mysql, orm, ops_config, schema_validator, zookeeper, prism_form, prism_node, prism_obs, prism_ui_switch, prism_event `flag_at`, prism_telemetry `tel_bool` | already correct | each has a bool branch, or a bool takes its documented path |
| getin, gametheory x3, proof x3, lambda_term, typesystem x5, syslog5424, forge.nova JWT exp/nbf, forge_admin, forge_errmap, forge_graphql | bool cannot reach / not in the documented domain | path steps are string/int; leaves or terms are int/string/tagged lists; JWT rejects a bool `exp` as invalid, which is correct; int-0 sentinels compared with fn |
| config_validator; the 22 prism validators (clipboard, download, route, session, sync, event, inspect, size, datetime, i18n, number, flag, telemetry, render_image, motion, print, find, select, textmodel, ui_segment, media, notice); `is_int` users forge_svg, prism_ui_chart, data, grid, pager, rating, table, content | documented "must be an int" | a bool is now correctly rejected as not-an-int |
| csvpivot, groupby, dataframe `_df_is_na`, query, validate, `di_compare` | behaviour unchanged | `int(v)` gives 0/1; `false` is NA exactly as int 0 was; numeric `*1.0`; documented falsy; `str` fallback keeps the order false < true (probed in both modes) |

Decisions, each an ordinary one:
- The bson, avro and thrift decoders treat any nonzero byte as true. That is lenient on input, and it
  matches what the previous int 0/1 path accepted.
- The `schema_validator` int-for-bool shim is now unnecessary but left in place, because removing it
  would change int behaviour.
- `cb_encode_bool` keeps its `b: int` signature and `b == 1` test, so int callers do not change.
- The mongo ok-check became a public function so a KAT can reach it. Private `_` names are not
  exported to importers.

**Evidence.**
- Four new KATs in test_programs, wired through `_orphan_coverage_manifest.txt`. Each has
  hardcoded `EXPECTED_CHECKS` with an attempted==expected line, spec byte vectors, round-trips, and an
  int-1/int-0 negative control for every codec.
  - `_kat_bool_codecs`: 57 checks.
  - `_kat_bool_messagepack`: 7 checks. It is a separate file because `std/data/msgpack` and
    `std/encoding/messagepack` both define `_mp_read_str` and cannot link together.
  - `_kat_bool_libs`: 19 checks.
  - `_kat_bool_sqlitex`: 4 checks.
  - Examples: bson `{"a":true}` is `090000000861000100`; cbor `[true,false]` is `82f5f4`; thrift
    struct is `020003010800040000000100`; influx is `m bad=f,n=1i,ok=t`.
  - They pass 32/32 configs: tags off and on, FULLRC and NO_FULLRC, -O0 and -O2.
  - With the old modules they fail: codecs 39/57 fail (every int control passes); messagepack 5/7
    fail; libs 6/15 fail (the mongo checks need the new function); sqlitex 2/4 fail.
- Old vs new modules, same compiler (rc_e91 + rt66): 103 programs that import a changed module, tags
  off and on, FULLRC and NO_FULLRC. After normalising backtrace addresses and timings, every
  difference is a bool now in its spec form, or a test that now passes:
  - `adv_ubjson_sentinel_v2`: the decoded `type_of` is now `bool`;
  - `_exf_forge_orm`: `u_active` reads back `"1"`/`"0"`, not `""`;
  - `_orm_probe`: `done=1`;
  - now pass: `_kat_orm_pool_balance` ("sqlite bool round-trip"), `_orm_fetch_test`,
    `_orm_zero_test`, `forge_orm_test` (two `assert_eq true` failures gone).
  - Nothing got worse. Tags-off output changed only by these corrections.
  - In the new set, tags-off output equals tags-on output for every program except the ~35
    SQLite/forge_db programs. Those crash with tags on in base and in new alike (see below).
- The 59 c01 goldens: all exit 0, with tags off and on. Off output equals on output. None of them
  imports a changed module.
- Narrow sweep: `nova_sweep.py --tier quick` with `--grep` set to the importers of every changed
  module, `--jobs 1 --gate-off-run`. Base and cand are both rc_e91 + rt66, since the compiler did
  not change.
  - attempted 199 == expected 199.
  - Tags off, FULLRC: SAME 197, FAILSAME 2. Tags off, NO_FULLRC: SAME 197, FAILSAME 2. The two
    FAILSAME are `_negty_ormcol`/`_negty_ormcol2`, negative type tests that are meant to fail.
  - Tags on: SAMEOUT 148, SKIP 51. The skips are the SQLite programs; the sweep does not link
    sqlite3. My own runs above link sqlite3 and cover them.
  - Result: SWEEP PASS.
  - The new KATs: SAME/SAME, with on_vs_off MATCH (sqlitex is a SKIP with tags on in the sweep; it
    passed tags on in the KAT matrix).
- No compiler or runtime change, so there is no fixpoint to check.

**Effect on speed, memory and safety.** One string compare (`t == "bool"`) is added ahead of the
existing chain in each changed dispatch. `messagepack_perfscale_kat` timings were within noise.
No allocation changes. Safety improves: a bool `false` no longer silently becomes null/nil (data
loss), and a bool no longer encodes as an unrelated type.

**Feeds and limits later phases.**
- Found, not fixed (pre-existing, outside this section's scope):
  - `mp_encode(0)` (std/data/msgpack) and `ed_write(0)` (edn) give nil, because `0 == null`. That is
    the language's int-0/null equality, not a bool issue.
  - A null inside an edn list prints 0.
  - `ck_serialize` stringifies unknown attributes, so `{"httponly": false}` gives `; Httponly=false`.
- Compiler/runtime oddities seen in probes, reported and not touched:
  - top-level `let b = id(true)`: then `is_bool(b)` is false and `is_int(b)` is true, while
    `type_of(b)` is `"bool"`;
  - `let a: any = true; print(is_bool(a))` prints `1`, not `true`, in both modes.
- Pre-existing tags-on crash, the same before and after this change: every program that uses
  forge_db/forge_orm over SQLite segfaults at start with tags on. gdb shows the fault in
  `sqlite3_exec` called from an FFI trampoline, which points at the db handle crossing the extern
  boundary still tagged. About 35 of the 103 importers are affected; with tags off they run.
  `_kat_tx_panic` also exits 1 with tags off before and after. These belong to the FFI/untag work,
  not to the libraries.

### 8.62 An @opaque handle is an int at the C boundary: decoded into an opaque param, tagged out of an opaque return, re-tagged after an out<> write into a shared slot (Phase 1, 2026-12-14)

**Found by** roadmap item 1.8 (tags on by default): every program that uses forge_db or forge_orm
over SQLite crashed with tags on (forge_orm_test, _orm_fetch_test, _orm_zero_test, the _kat_orm_*
KATs, forge_admin*, showcase_taskflow_test, ...); tags off all pass. gdb (-O0 -g):
`sqlite3SafetyCheckOk` <- `sqlite3_prepare_v2` <- `nova_ffi_sqlite3_prepare_v2` <- `db_write` <-
`_orm_sqlite_exec`, with `rdi = 0xffffe0009b51`: the connection pointer 0x7ffff0004da8 tagged,
(p<<1)|1.

**Cause.** The type checker gives an @opaque handle the plain `int` type: an extern's opaque
param and return are `nt_int()` (ti, extern registration), and the variable an `out<Handle>` param
writes is an int variable (`let db = 0`). So with tags on the handle is tagged wherever it enters a
uniform slot, like any int. forge_db's pool does exactly that: `pool_open` sends each `db_open(path)`
into a channel, `pool_acquire_to` returns `ok(r[1])` from `select_timeout`, `unwrap` hands the
tagged value to `db_write(c, ...)`, whose `db` parameter is shared. The consumer side never matched:
§8.49 seeded `@pdecl@` for extern params as `int` only for the C integer types
(`ir_ffi_int_type`); an opaque param got "ffi" and took its argument as it was, so C received the
tag. Two more holes of the same kind:
- an opaque RETURN had no `frt` kind, so its result was an unproven register: stored raw into a
  list, dict or channel, then decoded on the way into C. `strchr(s, 'e')` points one byte into an
  aligned buffer, an odd address, which the decode halves.
- an `out<T>` write (T a C integer or a handle) goes straight into the variable's slot. When
  inference made that slot uniform (`let end = d["x"]`), C's raw value sat in a shared slot
  untagged; an odd end pointer from `strtol` was decoded to half and crashed.

**Fix.** One rule: an @opaque handle is a NOVA int at the C boundary.
- `ir_ffi_int_like(b, t)` = `ir_ffi_int_type(t)` or `t` is an @opaque type (`b.ir_opaque_types`,
  which includes imported modules' types).
- The extern param seeding (§8.49) uses it: an opaque param's `@pdecl@` is `int`, so the call edge
  decodes a shared argument into it (tags on `nova_rt_untag_int`; tags off `nova_rt_bool_raw`, the
  §8.58 rule, which leaves a handle as it is). A typed handle is unchanged.
- The extern return seeding (§8.36) uses it: an opaque return is `frt` "int" (raw), so it is
  tagged where it widens and decoded where it narrows, exactly like a `-> int` pointer such as
  `sqlite3_column_text`.
- `@pout@<fn>#<i>` (both spellings, the wrapper's too) marks an `out<T>` param with T int-like.
  `ir_out_slot_retag`, run by `ir_infer_block` after each call, finds such an argument's
  `slot_addr`; when the slot is uniform (`any`/`val`) it emits `slot_load`, `nova_rt_tag_int`,
  `slot_store` right after the call. A typed int slot (the usual `let db = 0`) needs nothing.
  Gate on only: with tags off the raw int is the uniform form.
Chosen default: model "handle = int" (tag in shared slots, decode at C) rather than "handle = raw
address in every slot", because the type checker already types handles `int`, and a raw odd
address in a shared slot is indistinguishable from a tagged int (§2): only the int model is
consistent. The `@pdecl@`/return seeding runs in both modes like the rest of §8.49/§8.58.

**Evidence.** New golden `c01_ffi_ptr_golden.nova` (15 checks, libc only, no sqlite): an odd
`strchr` pointer typed and through a list, a dict, a channel, a Result, an Option, an untyped param
with a typed and a shared caller, `via_list(t) == t`; `strtol`'s end pointer through `out<CStr>`
into a typed slot, returned and queued in a channel (the forge_db pool shape), and into a shared
slot with an odd and an even end; `qsort` calling back a `@cdecl` function whose `fn_ptr` and buffer
went through lists. Old build (rc_e92 + rt67): tags off 15/15; tags on (both memory modes) 10 pass
then segfault at the channel-queued out pointer. With only the param/return half of the fix the
shared-slot out checks still crash. New: 15/15 tags off and on, at -O0, -O1, -O2, and with
NOVA_NO_FULLRC=1. All 63 `c01_*` goldens exit 0 tags off, on and on+NO_FULLRC.
Targets (every test that names forge_db, forge_orm, sqlitex or sqlite3_; 62): tags on now prints
what tags off prints in both memory modes for all of them, except output that varies run to run
(PG/MySQL connection-failure stack-trace addresses in _bdiag, _copybench, _mydiag, _myzero,
_nulldrop, _orm_probe2; a ms timing in _kat_orm_batch) and the two negative-type tests that must
not compile. Fixpoint aa47894287bfc5dd. Sweep (quick tier + `(?m)forge_db|forge_orm|sqlite|extern`,
229 of 229 attempted, linked with -lsqlite3 -lssl -lcrypto through a cc wrapper): tags off
OFF-SAMEOUT 200, FAILSAME 21, OFF-CHANGED 8 in each memory mode, all 8 identical after masking
addresses and ms timings (the 7 above plus `_f31_scalar_det`, §8.22 open list); tags on SAMEOUT 146,
FIXED 35 (33 forge_db/forge_orm/sqlite programs, the golden, and `_mn_churn`, whose tags-on IR is
byte-identical old vs new: a scheduler-timing flake), BOTHWRONG 8 (the same 8), SKIP 40 (wasm, the
nova_compiler_* sources, negative tests, and six FFI programs with a C companion). Those six were
linked by hand with their companion (ffi_test, ffi_full_test with ffi_helper.c; ffi_byval_abi_test;
ffi_linksrc_test; _kat_ffi_float_ret; _ffi_byval): tags on matches tags off and tags-off output is
unchanged, old and new. Gate-off IR: unchanged for programs without an opaque type (e.g.
_avltree_test byte-identical); forge programs gain one `nova_rt_bool_raw` per shared handle
argument (forge_orm_test: 6 call sites).

**Effect on speed, memory and safety.** Tags on: one `nova_rt_untag_int` per shared handle
argument into C, one `nova_rt_tag_int` per opaque result that enters a shared slot, and a
load/tag/store after an out<> call only when its slot is shared. Tags off: two pointer compares per
shared handle argument. Memory: none. Safety: C never receives a tagged handle (a wild pointer into
sqlite, a wrong fd or length), and a raw C pointer no longer sits untagged in a shared slot where a
later decode would halve it.

**Feeds and limits later phases.** Phase 2 typed handles: a handle is still an `int` to NOVA, so it
pays a tag/decode in shared slots; a real handle kind (never tagged, never arithmetic) would remove
both and let the checker reject `db + 1`. The builtin raw-address family (`ptr_*`, `free_raw`,
`is_null`, `str_from_cstr`; FFI no-tag list) still takes a shared argument as it is, so an opaque
handle passed through a container and then to `ptr_read` would arrive tagged; no program does this
today (no file uses both an @opaque type and a ptr_* builtin). A `@cdecl` callback's params arrive raw
from C; the golden's typed one and an untyped one that reads bytes with `ptr_read_u8` both work. Found, not fixed: `_kat_tx_panic`
fails tags off in the old and the new build (a panicking transaction's connection goes back to the
pool); `_ffi_byval` prints `pair_diff(10, 3) = 70368744187808 (expect 7)` in every build and mode.

### 8.63 Bare unit-variant patterns and or-patterns test the tag; NaN and infinities print without ".0"; type predicates box their argument and fold to a bool (Phase 1, 2026-12-14)

**Found by** the §8.61 probe list (four oddities reported, not touched) and probes against the
rc_e92 build with rt67. Each one is wrong in both tag modes, so the tags-off reference was wrong too.

1. A bare unit-variant pattern (`enum Theme` with `Light`, `Dark`, `Auto`; `match t` with
   `Light => 1` and `Dark => 2`) matched every value with its first arm: `code(Dark())` gave 1. When
   a constructor arm sat beside a bare variant or a binder (`Wrap(..) =>` beside `Plain =>`, or
   `Dark() =>` beside `other =>`), the emitted IR did not assemble:
   `call i64 @nova_rt_eq(i64 , i64 %r1)` (`nova_rt_eq_int` with tags on). An or-pattern of variants
   (`Light | Dark =>`) also matched every value.
2. `str`, `print`, f-strings, list printing and a float in an `any` slot gave `nan.0`, `inf.0` and
   `-inf.0`.
3. `fn id(x)` called only with bools, then `let d = id(false)`: `is_bool(d)` was false and
   `is_int(d)` true, while `type_of(d)` said `"bool"`. The top-level shape from the §8.61 list
   (`let b = id(true)` as a module variable) already answers true on rc_e92 (the module store boxes
   it, `nova_rt_mvar_set_bbox`); the same call inside a function did not.
4. `let a: any = true; print(is_bool(a))` printed `1`, while a predicate decided at run time printed
   `true`. Same for `is_int(5)`, `is_bool(1)` (`0`), and so on.

**Cause.**

1. The parser cannot know enum variants, so a bare identifier pattern is a `pat_var`. Inference
   already treats a `pat_var` that names a variant as that variant: `ti_check_exhaustive` counts it,
   and `ti_infer_pattern` rejects it against a scalar subject. But inference also defined it as a
   binder, and the IR lowering (the match expression, the match statement and the returned match)
   took it as a catch-all binder. That lowering also read the subject's type hash only when *no*
   arm was a value pattern (literal, string, range, or-pattern or binder). So one bare variant or
   binder beside a constructor arm left the hash register unset, and the constructor arm compared
   against an empty operand. The or-pattern lowering, copied three times, tested only literal,
   string and range alternatives. Any other alternative jumped straight to the arm.
2. `nova_rt_float_to_str` appends `.0` to any `%.15g` result with no `.`, `e` or `E`. `nan`, `inf`
   and `-inf` have none of these.
3. `is_*` lowers to `nova_rt_type_pred(v, id)`, which classifies `v` through `nova_rt_type_of`, so
   it reads `v` as a uniform value. Unlike `nova_rt_type_of` (§8.58), it was not in
   `ir_builtin_any_param`, so the call edge did not box a bool register. Here `id` is only ever given
   bools, so `id`'s parameter and result are a raw bool, and `type_pred` saw the int 0.
4. When the argument's type is known, `_eval_type_pred` folds the predicate to a constant. That
   constant was typed `int`. The runtime path is typed `bool` (`ir_builtin_kind_exception`, §8.51),
   so one predicate printed in two forms depending on whether its argument's type was known.

**Fix.**

- `ir_resolve_pattern(b, pat)`: a `pat_var` whose name is in `b.ir_enum_variants` becomes a field-less
  `pat_ctor`. It is applied at the three match lowerings, in `ir_destructure_ctor` (so `Wrap(Dark)`
  tests the inner tag) and in each or-pattern alternative.
- `ti_infer_pattern` no longer defines a binder for a variant name, at the top level or in a payload
  position. In the arm, `Light` is still the constructor.
- `ir_pattern_need(b, pat)` gives 1 for a value pattern, 2 for a constructor and 0 for a wildcard,
  and an or-pattern ORs in its alternatives. A match reads the type hash unless the arms' needs OR
  to exactly 1. Before, the hash was read only when no arm was a value pattern.
- `ir_lower_or_pattern` replaces the three inline or-pattern loops, which were byte-for-byte the
  same except for variable names and label prefixes. Its alternatives are literal, string, range,
  and now constructor: the hash against `ir_ctor_expected_tag`, as a constructor arm does. A binder
  or wildcard alternative still always holds. Label names (`mor_`/`sor_`/`ror_`) are unchanged.
- `nova_rt_float_to_str` spells a non-finite value `nan`, `inf` or `-inf` itself. A NaN's sign bit
  (glibc prints `-nan`) and a platform's own spelling do not reach the output. A finite value is
  unchanged. The `.0` append is now bounds-checked against the buffer.
- `nova_rt_type_pred` joins `nova_rt_type_of` in `ir_builtin_any_param` (idx 0). A bool register is
  boxed at the call edge in both modes (§8.58), a typed int is tagged with tags on, and a float was
  already boxed.
- The folded predicate is a `bool` constant (`const_int` with `ir_type_bool()`), the kind of the
  runtime result.

**Decisions taken (owner preference: ordinary decisions made here and stated).**

- A bare identifier pattern that names a user enum variant is that variant's tag test, as in Rust
  and Swift. It was already the language's typing rule (inference and exhaustiveness); only the
  lowering disagreed. A bare name of a variant that has a payload (`Move =>`) tests the tag and
  ignores the payload. That is the same reading exhaustiveness gives it.
- The `is_*` predicates print as booleans (`true`/`false`) everywhere. §8.51 already made the
  runtime result a bool. The type registration stays `-> int`, so `is_int(x) + is_float(y)` and
  `is_int(x) == 1` still type-check and give the same numbers (checked).
- Non-finite floats print as Python does: `nan`, `inf`, `-inf`. The sign of a NaN is not shown.

**Evidence.**

- Golden `c01_unitpat_golden.nova`: 38 checks, at the top level and in functions. It covers:
  - the return-match, match-expression and statement-match sites;
  - a constructor arm beside a binder;
  - a bare variant inside a payload pattern;
  - or-patterns of bare and parenthesised variants;
  - `str`, f-string, list and `any` printing of NaN, -NaN, inf and -inf, and a finite control;
  - `is_bool`/`is_int`/`type_of` of a bool returned raw;
  - folded predicates.

  Results:
  - Old build (rc_e92 + rt67): the golden does not assemble (the empty-operand `nova_rt_eq`) in
    either mode. With the two mixed matches rewritten so it links, 23 of 34 checks fail in both
    modes.
  - New build: 38 of 38 pass with tags off and on, at -O0 and -O2, and with `NOVA_NO_FULLRC=1`.
- Sweep, quick tier with a narrow grep (`^enum `, `nan`, `inf`, the `is_*` predicates, or-pattern
  arms): 133 attempted, 133 expected.
  - Tags on: 124 SAMEOUT, 2 FIXED, 7 SKIP. No new wrong output.
  - Gate off: 125 and 124 OFF-SAMEOUT, 6 FAILSAME (programs that fail in both builds: `_adtexh`, `_negty_exhaustive`,
    `_negty_nested_exhaustive` and `_enum_payload_bad_test`, which must not compile, plus `doc_sample`
    and `err_match`), and these
    OFF-CHANGED:
    - `c01_unitpat_golden`: the old build did not link it.
    - `_probe_bool_tag`: its "bare literal" line now says `is_bool=true` (was `1`), like its other
      five lines. A correction.
    - `_f31_scalar_det` (NO_FULLRC only): the BENCH elapsed_ms line, 32 vs 31. Timing.
- `check_ir_attrs.py`: 0 problems. `check_wasm_symbols.py`: PASS. `check_builtin_kinds.py`: PASS.
- Prism KATs (tags off): 134 of 134 pass, in both memory modes.
- Fixpoint: `RECONVERGED 794cceea1b48804f`.

**Effect on speed, memory and safety.**

- Patterns: no new runtime work for any program that compiled before. A match reads the type hash
  in exactly the cases that previously emitted invalid IR, and each or-pattern constructor
  alternative is one compare.
- `float_to_str`: two classification tests ahead of the `snprintf`.
- Type predicates: a bool argument now costs one `nova_rt_bool_to_uniform` call (no allocation,
  shared immortal boxes), only where the predicate cannot fold.
- Safety: a match no longer silently takes the wrong arm. The compiler had been emitting IR that
  did not assemble, and that is gone.

**Feeds and limits later phases.**

- Found, not fixed:
  - `json_encode` of NaN or an infinity writes bare `nan`/`inf`, which is invalid JSON. It shares no
    code with `float_to_str`, and choosing `null`, an error, or Python's `NaN` is a separate
    decision.
  - `buffer_append_float` uses `%.15g` without the `.0` rule, so it can write `-nan`.
- The unreachable AST code generator (`codegen_match_stmt`, `codegen_last_as_return`: their only
  callers are `emit_function` and `emit_nova_main`, which nothing calls) still has the old pattern
  handling. It was not edited.
- A program that used a capitalised binder spelled like a variant of some enum in scope now gets the
  tag test. No program in the sweep did, and inference already refused such a binder against a
  scalar subject.

### 8.64 call_by_name parameter forms in both modes; the weak registry walk takes its lock; collection handles release their buffers (Phase 1, 2026-12-14)

**Found by** the open items of §8.60 ("`call_by_name` param decoding is still tags-on only") and a
runtime audit (weak registry lock, collection frees). Each was reproduced on the base build
(rc_e92 + rt67) before any change.

- Tags off only: `call_by_name("show", [2.5])` with `fn show(x) str(x)` printed
  `4612811918334230528` (the double's bits), `[true]` printed `1`, and `type_of` through the same
  parameter said `int` for both. Tags on was right, so off and on disagreed. The declared
  int/bool/float/string parameters were right in both modes.
- `nova_rt_weak_invalidate`, which `nova_rc_free` calls on every free, walked `g_weak_list` and
  wrote `alive` with no lock, while `weak_create` pushes onto the list under `g_weak_mtx`.
  TSAN on a two-thread test (one thread makes weak refs, the other frees lists) reports the race in
  `nova_rt_weak_invalidate` against `nova_rt_weak_create`. `weak_upgrade`/`weak_alive` also read
  `alive` after dropping the lock.
- The five collection handles (`pq`, `deque`, `smap`, `lru`, `ringbuf`) are RAW heap objects.
  When one's count reached 0, `nova_rc_free`'s default arm freed the header and leaked its buffers:
  the data words of a pq, deque or ringbuf, the key and value arrays of an smap, and an lru's
  nodes and dict.

**Cause.**
1. *call_by_name.* `ir_byname_abi` emitted the two-bit parameter codes (§8.31) only with tags on,
   and `nova_byname_arg` with tags off ignored them and unboxed every argument. That was right
   before §8.58. Since §8.58 a bool or a float in a shared slot is a box in both modes, so a
   parameter the body reads uniform (code 2) must get the box. The unbox gave it the payload: the
   double's bits or the int 0/1. It is the §8.60 trampoline class (item 4), through the runtime.
2. *Weak registry.* The walk in `nova_rt_weak_invalidate` predates the §8.55 lock and was never
   moved under it.
3. *Collections.* They are tagged `NOVA_MEM_RAW`, like strings, so `nova_rc_free` could not tell a
   collection from a string and freed both as a bare header.

**Fix.**
1. The compiler emits the parameter codes in both modes (the result code 1, tag an int, stays
   tags-on only). `nova_byname_arg` reads the element uniform and converts it by its code in both
   modes. Code 2 passes it as it is. Code 1 is `nova_rt_untag_int` with tags on; with tags off it
   falls through to the old unbox, which gives a bool box's 0/1 and leaves a raw int as it is.
   Code 0 is the old unbox. Both the compiler and the runtime change: an old binary keeps the old
   behaviour with a new runtime, because its codes are 0 with tags off.
2. `nova_rt_weak_invalidate` takes `g_weak_mtx`. `weak_create` publishes the list head with a
   release store, and the invalidate starts with an acquire load: an empty list (no weak ref ever
   made) returns before locking, so programs without weak refs pay what they paid before. A
   non-empty list also proves `ensure_weak_init` ran (Windows critical section). `weak_upgrade` and
   `weak_alive` now share `nova_weak_live_obj`, which reads `alive` and the object under the lock.
   Lock order: `g_weak_mtx` is a leaf. Nothing is called while it is held (the mallocs in
   `weak_create` come before it), so it cannot invert with any lock a freeing caller holds (a
   channel's lock in the channel teardown, the scheduler's), and no free runs under it.
3. A collection is made by one helper, `nova_coll_alloc(size, kind)`. It allocates the RAW object,
   sets bit 16 of the tag word (`NOVA_RAW_KINDED_BIT`, the bit a struct uses for HASHED; a RAW
   object never set it) and writes the §8.55 kind word. `nova_rc_free` has a `NOVA_MEM_RAW` arm:
   a KINDED object goes to `nova_coll_release` first, then falls through to the header free as
   before. `nova_coll_release` switches on the kind word:
   - pq, deque and ringbuf share one helper, `nova_coll_free_words`, for their one data buffer;
   - smap frees its key and value arrays (the keys are borrowed strings, as before);
   - lru drops each node's allocation count while walking the list, then drops its dict. The
     dict's count on each node is the last one, so freeing the dict frees the nodes.
   The elements of all five are raw words or handles that the collection never counted, so
   nothing else is released. `nova_handle_of` (§8.55) also requires the KINDED bit now. Before,
   a one-char string in a reused block could carry a stale kind word and pass as a collection;
   with the bit it cannot, here or in `nova_rc_free`.

**Decisions (mine, per the standing owner preference).**
- Tags off, code 1 (a raw int parameter) keeps the old unbox and does not switch to
  `nova_rt_bool_raw`. Both give a bool box's 0/1 and leave an int alone. They differ only for a
  float box passed to an int parameter, which is wrong in both modes. Keeping the unbox leaves
  every other tags-off output as it was.
- The collection mark is a header bit, not a new memory tag. A new tag (like BYTES = 8) would
  change every `== NOVA_MEM_RAW` test in the runtime (string checks, `type_of`, `str`). The bit
  changes nothing that reads the tag, because `NOVA_RC_TAG` masks it and `NOVA_RC_VALID` already
  ignores it.
- The weak walk takes the mutex rather than a reader-writer lock. Measured below, this costs
  about 11 ns per free, and only while a weak ref exists.
- The sweep used `--grep '(?m)weak|by_name|byname|call_by_name|pq_|deque_|smap_|lru_|ringbuf_'`.
  The brief's `int_list|float_list|bytes` matched 471 programs, and none of the constructs
  changed here are int/float lists or bytes. The five structs are the §8.55 collection handles.

**Evidence.**
- Golden `c01_byname_golden.nova` (from §8.31) extended from 8 to 18 checks. The 5 new failing
  checks are a float and a bool through a shared parameter (str and type_of) and a bool test with
  a float result. The 5 controls are a shared parameter given an int and a string, a declared int
  parameter given a bool, a declared bool parameter, and a declared float parameter.
  | config | old (rc_e92 + rt67) | new |
  |---|---|---|
  | tags off, FULLRC | 5 FAIL | 0 FAIL |
  | tags off, NO_FULLRC | 5 FAIL | 0 FAIL |
  | tags on, FULLRC | 0 FAIL | 0 FAIL |
  | tags on, NO_FULLRC | 0 FAIL | 0 FAIL |

  The new build passes at -O0 and -O2 in all four, with `attempted=18 expected=18` each time. The
  old build fails with tags off, which is the wrong side here: tags on was already right.
- Collections (`/tmp/work/h_byname/t/coll_stress.c`, a C test against the runtime, ASAN on both
  the runtime and the test via gcc 13; clang has no ASAN runtime on this host): 3000 rounds, each
  making the five handles, filling each past its first capacity (lru evicts and reuses nodes),
  holding a second reference to the pq and dropping it first, then dropping all to count 0.
  | | base rt | new rt |
  |---|---|---|
  | malloc bytes gained per round (rounds 500-3000) | 1920 | 0 |
  | live NOVA objects gained (rounds 500-3000) | 12500 (5 per round: lru dict + 4 nodes) | 0 |
  | ASAN errors (double free, use after free) | none | none |

  LeakSanitizer alone does not see this leak: the freed header's slot still points at the
  buffers. That is why the test counts the allocated bytes. Both builds report the same 136
  bytes of runtime-start allocations, which are unrelated.
- Weak registry (`/tmp/work/h_byname/t/weak_race.c`, gcc TSAN on the runtime and the test):
  - TSAN reports in `nova_rt_weak_invalidate`/`nova_rt_weak_create`: 4 on base, 0 on new. The
    other reports in both builds are `nova_heap_alloc` and start-up races from calling list_create
    on raw pthreads that the test makes, outside the scheduler. They are unrelated.
  - Answers: `alive_checks=6000 expected=6000` on both.
- All 60 c01 goldens pass with tags off and on (120 runs) on the fixpointed compiler.
- Sweep (quick tier plus the grep above): attempted 129 == expected 129.
  - Gate off: 128 OFF-SAMEOUT in each memory mode, and 1 OFF-CHANGED, the extended golden itself.
  - Tags on: 128 SAMEOUT and 1 BROKEN-NOISE, `_f31_scalar_det` (`elapsed_ms` 39 against 40,
    timing only, as in §8.60). Nothing is BROKEN. The tool prints SWEEP FAIL only for these
    explained lines.
- Prism KATs (tags off): 134 of 134 passed in both FULLRC and NOVA_NO_FULLRC=1.
- check_ir_attrs: 0 problems. check_wasm_symbols: PASS (1464 declared, unchanged).
  check_builtin_kinds: PASS (1312 registrations).
- Fixpoint: RECONVERGED c19564634d65aabd.

**Effect on speed, memory and safety.**
- call_by_name: there is one switch per argument with tags off, where there was a plain unbox
  call. It is RPC dispatch and never a hot loop.
- Weak lock (`/tmp/work/h_byname/t/weak_cost.c`, 2M list create+free at -O2, 3 runs):
  - no weak ref: base 62-70 ms, new 60-67 ms (unchanged: the same one load of the list head);
  - one weak ref alive: base 61-62 ms, new 84-86 ms, about +11 ns per free (the uncontended lock
    and unlock).
- Memory: a collection that dies no longer leaks its buffers (1920 bytes and 5 objects per round
  in the stress test). Layout is unchanged except the tag-word bit.
- Safety:
  - removes a silent wrong answer with tags off (a heap double's bits read as an int);
  - removes a data race on every free while weak refs exist;
  - closes the leak;
  - makes the §8.55 kind check structural instead of probabilistic.

**Feeds and limits later phases.**
- Compiled NOVA code does not drop a collection handle today. Even with NOVA_T8_FULLRC, a local
  `let pq = pq_create()` gets no `rc_dec` at scope end, and the fresh-allocation list of the FULLRC
  pre-pass does not include the five constructors. So the free path fixed here runs only when the
  runtime drops a handle's last count. Adding the constructors to that list is the next step;
  the free path is now correct for it.
- Found, not fixed:
  - `NovaBuffer` (buf_create) is also a RAW object that owns a malloc'd buffer and has no kind
    word, so it leaks the same way when it dies without `buf_to_str`.
  - smap keys and the values of all five are borrowed, never counted. A value kept only in a
    collection can be freed under it; that is the §8.55 design and unchanged.
  - `weak_upgrade` returns the object without taking a count. Across threads, another thread can
    free the object right after the check. The weak registry never shrinks: weak refs and their
    nodes are never freed.
  - On Windows `ensure_weak_init` itself races between two threads' first `weak_create`. POSIX
    uses a static initializer and is not affected.
  - The tags-off unbox for code 1 turns a float box passed to an int parameter into the double's
    bits. Tags on gives the box address. Both are wrong, and the checker cannot see through
    call_by_name.

### 8.65 Serializers write only forms their readers accept; `null == 0` is a representation question (Phase 1, 2026-12-14)

**Found by** the census of wrong library outputs. Four reports, reproduced on the batch 10 build
(rc_e93 + rt68) in both tag modes before any change:

1. `0 == null` is true, so serializers that test `x == null` write the int 0 as nil:
   `mp_encode(0)` is `c0`, `ed_write(0)` is `nil`, `ed_write([1, null, 0])` is `[1 nil nil]`.
2. A null inside a list prints as 0: `print(ed_parse("[1 nil 2]"))` is `[1, 0, 2]`, `print([null])`
   is `[0]`, `str(null)` is `0`, and `type_of(null)` is `"int"`.
3. `ck_serialize("a", "b", {"httponly": false})` wrote `a=b; Httponly=false`.
4. `json_encode` wrote NaN and the infinities as bare `nan` / `-nan` / `inf` / `-inf` (not JSON; no
   parser reads them back), and `buf_append_float` wrote a run-time NaN as `-nan` where `str()`
   writes `nan` (§8.63).

Tags off and tags on gave the same output for all four, so none of them is a tag-mode split. Items
3 and 4 are plain library bugs and are fixed here. Items 1 and 2 are one cause, and it is not one
this phase can fix without a language decision; it is reported below and left unchanged.

**Cause (items 1 and 2).** `null` is lowered to `const_int 0` (`ir_lower_expr`, the `"null"` arm)
and the type checker gives it the type `any`. With tags off, the int 0 in a uniform slot is also
the raw word 0, so `null` and `0` are **the same bit pattern**: no `==`, `type_of`, printer or
serializer can tell them apart, whatever code it runs. (With tags on they differ in a uniform slot,
0 is the tagged word 1 and null the raw word 0, but every consumer decodes the raw 0 as the int 0,
on purpose, to match tags off.) The LSP hover text says so outright: "in NOVA, `null` is
indistinguishable from integer `0`". Because the brief says to stop rather than guess when the two
cannot be told apart with tags off, nothing about null is changed in this section.

The runtime already has a distinct null: the pinned singleton box `g_null_box`
(`NOVA_BOX_NULL`, `nova_rt_null()`), with `nova_rt_eq` treating a null box as equal only to another
null box, and arithmetic and truthiness treating it as 0 (the "NULL VALUE MODEL" note above
`nova_is_null_box`). JSON decode already produces it. The compiler has an experiment switch,
`NOVA_FIRSTCLASS_NULL=1`, that lowers the `null` literal to `nova_rt_null()`. Running the repro under
that switch (rc_e93 + rt68, both tag modes, identical output) shows it fixes the direct cases and
breaks others, so it is not ready to turn on:

| shape | default | `NOVA_FIRSTCLASS_NULL=1` |
|---|---|---|
| `0 == null`, `isn(0)` | true | false (correct) |
| `mp_encode(0)` first byte | `c0` (nil) | `00` (correct) |
| `ed_write(0)` | `nil` | `0` (correct) |
| `print([null])`, `str(null)`, `type_of(null)` | `[0]`, `0`, `int` | `[null]`, `null`, `null` (correct) |
| `ed_write({"k": null})` (dict literal) | `{"k" nil}` | `{"k" 0}` (the null is lost) |
| `ed_write(ed_parse("{:a nil}"))` | `nil` value | `0` (the decoder's null is lost) |
| `type_of([0, null, 1][1])` (list literal) | `int` | `int` (the null is lost) |
| `mp_decode(mp_encode([null, 1]))` | `[0, 1]` | `[0, 1]` (nil decodes to 0) |

So the singleton exists, but several producers (dict and list literal stores, library decoders that
assign `result = null` through a typed path) still turn it back into 0.

**Recommendation (for the owner; not done here).** Make `null` the `NOVA_BOX_NULL` singleton in
both tag modes, the same move §8.58 made for bools:

- Lower the literal to the singleton (one load of a global). `x == null` where `x` is uniform
  becomes a pointer compare against that global, so it stays one `icmp`. Where `x` has a scalar
  static type (int, float, bool) the compare can fold to false at compile time, provided the type
  checker also stops letting `null` (type `any` today) flow into a scalar slot; that rule is part
  of the decision.
- Keep null as 0 in arithmetic and falsy in truthiness (already true of the box), so `d[k] + 1` and
  `while node` keep working.
- Fix the producers the experiment shows losing it: list and dict literal stores, typed-path
  assignments of `null` in library decoders (edn, msgpack), and any `return null` from a function
  whose return kind is int.
- Decide the one user-visible change on purpose: a missing dict key or field read, and every
  `x == null` test on a value that may be the int 0, change meaning. There are 182 `== null` /
  `!= null` tests in 48 std/lib/forge files and 202 in test_programs; the experiment's own comment
  estimates 510 call sites. Each needs a look: some use `== null` to mean "0 or absent" today.

This is a language behaviour that is hard to reverse, so it is the owner's call.

**Fix (items 3 and 4).**

- `ck_serialize` (std/net/cookie, both copies) skips an attribute whose value is `false` (the bool,
  or the string `"false"`, matching how the existing `"true"` sentinel is read: by `str()` of the
  value). A cookie has no spelling for "HttpOnly off" other than leaving the flag out, which is what
  every browser cookie writer does. `_ck_truthy` (used by `ck_set_cookie`) already did this since
  §8.61. Decision taken here: the string `"false"` is omitted too, for symmetry with the string
  `"true"` being written as a bare flag; no real attribute value is the word `false`.
- JSON: one helper, `json_fmt_double` (+ `jbuf_double`), now writes every JSON number in the
  runtime: the float field of a struct, a float box in compact and in pretty JSON, a float
  typed-array element, and `nova_rt_json_encode_float` (a statically float argument). A non-finite
  value is written as `null`, as JavaScript's `JSON.stringify` does (lead's decision); finite values
  keep their old precision (15 significant digits, 17 for typed arrays), so no finite output moves.
- `buf_append_float` and `nova_rt_float_to_str` now share one helper, `nova_spell_nonfinite`, for
  `nan` / `inf` / `-inf`, so a NaN's sign bit never reaches the text.

**Evidence.** Golden `c01_nullzero_golden.nova`, 17 checks (cookie flags off by literal, string,
through a function and computed at run time; JSON list, dict, scalar, through an untyped function,
struct field, pretty, finite values kept; buffer NaN made at run time, through a function,
infinities, finite values). On the old build (rc_e93 + rt68 + the old std) it fails 13 of 17 with
tags off and with tags on. On the new build it passes 17/17 with tags off, tags on and
`NOVA_NO_FULLRC=1`, at -O0, -O1 and -O2. Library programs of every touched module (27 programs:
cookie, forge_cookie, msgpack, edn, json, ubjson, buffer users) give the same output old and new
with tags off, and the same output tags off and tags on; `_kat_json_pretty` does not compile on
either build (it calls `repr`, which does not exist), unchanged. Fixpoint `RECONVERGED 56b4aa693adc9116` (gen5.ll is byte-identical to rc_e93's: the compiler source is unchanged). Sweep (quick tier + `--grep 'json_encode|json_stringify|buf_append_float|std/net/cookie|forge_cookie|ck_serialize'`): attempted 149 = expected 149; gate off 137 OFF-SAMEOUT, 10 FAILSAME, 2 OFF-CHANGED (this golden, fixed; `_f31_scalar_det`, which prints elapsed ms); tags on 137 SAMEOUT, 1 FIXED (this golden), 1 BOTHWRONG (`_f31_scalar_det`, timing), 10 SKIP. ORM/SQLite sweep (`--grep '(?m)forge_db|forge_orm|sqlite'`, sqlite linked): attempted 163 = expected 163; gate off 152 OFF-SAMEOUT, 2 FAILSAME, 9 OFF-CHANGED, all explained: this golden, two timing prints (`_f31_scalar_det`, `_kat_orm_batch`), and six programs that need a PostgreSQL or MySQL server that is not running here (`_bdiag`, `_copybench`, `_mydiag`, `_myzero`, `_nulldrop`, `_orm_probe2`): they abort with a stack trace of ASLR addresses, and two runs of the OLD build differ the same way.
`check_ir_attrs` 0 problems, `check_wasm_symbols` PASS, `check_builtin_kinds` PASS. Prism KATs (tags off): 134 of 134 passed, and 134 of 134 with `NOVA_NO_FULLRC=1`.

**Effect on speed, memory and safety.** None on hot paths: the JSON and buffer helpers add one
`isfinite` test per float written. No allocation changes. Safety: JSON output is now always valid
JSON, which matters when it goes to another program (a browser, a log pipeline, `remote_send`).

**Feeds and limits later phases.** Items 1 and 2 stay open until the owner decides the null
representation; once decided, the producers listed in the table are the work list, and this golden
gains the null checks. `json_decode` cannot read back a NaN that was written as `null` (it reads
null); that is the JSON format's limit, the same as in JavaScript.

### 8.66 By-value struct ABI: registers already taken and the Win64 one-double struct; a panicking transaction's connection; raw addresses from shared slots (Phase 1, 2026-12-14)

**Found by** three reports. `_ffi_byval` printed `pair_diff(10, 3) = 70368744187808 (expect 7)` in
every build and mode; `_kat_tx_panic` failed with tags OFF in the old and new build; and the raw-address
builtins (`ptr_*`, `free_raw`, `str_from_cstr`) took a shared argument unchanged, which since §8.62
(an @opaque handle is tagged in a shared slot) reaches them tagged.

**Cause.**
1. `_ffi_byval` itself was stale, not the compiler: it predates `byval<T>` and declared
   `extern fn pair_diff(p: Pair)`. A plain @repr(C) param means "pass the heap data pointer" (the
   LOCK-11 contract `ffi_repr_c_test` relies on), while its C host takes the struct by value, so C read
   the pointer's bits as `p.a`. Checking every by-value shape against clang's own lowered signatures
   (`clang --target=<T> -S -emit-llvm` of the C companion, 24 functions, three targets) found two real
   classifier bugs of the same class:
   - **SysV register exhaustion.** `_abi_struct_param_types` classified each struct alone and never
     counted the argument registers the earlier parameters took (6 INTEGER, 8 SSE, one INTEGER for an
     sret pointer). C passes a struct that no longer fits in the registers LEFT on the stack whole
     (`ptr byval`); NOVA split it: `abi_p5(1,2,3,4,5, Pair(10,3))` put `p.a` in R9 and `p.b` on the
     stack, the callee read both from the stack (got -485, want 715); the int after it took the stack
     slot instead of R9; `Vec2` after seven doubles and after an `{i64, double}` the same.
   - **Win64 <=8-byte struct param.** Win64 passes a one-double struct in an INTEGER register as raw
     bits (clang: `double @abi_one_d(i64)`); NOVA declared `double`, which travels in XMM0 while the
     callee reads RCX. The RETURN side already had this rule; the param side did not.
   AAPCS64 matched clang already (its `[N x T]` array form leaves register allocation to LLVM).
2. `forge_db.with_tx` / `tx` cancelled the acquire's crash-safe return and released with
   `defer pool_release(pool, db)`, on the stated assumption that a defer does not run on a panic.
   Crash-safe defer (roadmap 3.7) made every defer run on the panic drain, so the dirty connection
   went back to the pool still inside its transaction: the next borrower was inside it
   (`db_in_tx` true, saw the abandoned INSERT). Not a tags issue: fails tags off too.
3. `ptr_read*`/`ptr_write*`/`ptr_add`/`ptr_diff`/`memcpy_unsafe`/`memset_unsafe`/`free_raw`/
   `str_from_cstr` registered their address params `nt_any()`. A typed int address was kept raw by
   the FFI no-tag list (`ir_tag_addr_param_unsafe`), but nothing decoded a SHARED argument: an @opaque
   handle read back from a list, dict, channel or `any` parameter reached `ptr_write` as `(p<<1)|1`
   and the program crashed (tags on). Likewise `ptr_add`'s result was `any`, so an odd address
   (`ptr_add(p, 1)`) stored in a list read back as a tag.

**Fix.**
1. `_abi_struct_param_types(b, T, triple, int_used, sse_used)`: on x86-64 SysV (`_abi_is_sysv_x64`)
   a struct whose INTEGER or SSE needs exceed the registers left is MEMORY (`ptr byval`). The extern
   lowering counts the registers each lowered param takes (`_abi_sysv_regs`: a `double` piece is SSE,
   any other piece INTEGER, `ptr byval` none), starting at one INTEGER for an sret return. Win64 <=8
   bytes is always `i64`. The wrapper now loads each 8-byte slot as its LOWERED type (split of the
   lowered list) instead of the field's kind, so the Win64 double field goes over as its i64 bits.
   `_ffi_byval.nova` now declares `byval<Vec2>`/`byval<Pair>` (plus the host's `vec2_scale` return),
   links its host with `@link_source`, and exits 1 on a wrong answer.
2. `forge_db._tx_release(pool, db)` replaces the defer's `pool_release`: if SQLite reports the
   connection inside a transaction (`sqlitex.db_in_tx`, new, `sqlite3_get_autocommit(db) == 0`), it
   rolls back; if one is still open, it closes the connection (closing rolls back and frees the write
   lock) instead of returning it. Decision: roll back and return rather than always discard, because
   nothing replaces a discarded SQLite connection, so N panics would empty the pool (an outage), and the
   KAT's own stated answer allows "rolled back before reuse". It also covers a COMMIT that fails and
   leaves the transaction open. `_kat_tx_panic` now accepts either documented answer and checks the
   returned connection is outside any transaction and cannot see the abandoned INSERT. The forge_pg and
   forge_mysql transaction helpers already release explicitly (no defer) and were not changed.
3. Registration-driven (§8.51): every raw-address param and result of those builtins is `nt_int()`
   (an address is an int). The existing `@bpint@` call edge (§8.15) then decodes a shared argument and
   passes a typed int raw; an address result is tagged where it enters a shared slot. Their entries
   left the hand lists `ir_tag_addr_param_unsafe` and `ir_builtin_any_param` (no longer `any`
   positions). Kept `nt_any()`: `ptr_write`'s VALUE (an int or a float's bits) and `is_null` (any
   value; §8.41c already decodes a shared argument there).

**Evidence.** Golden `c01_byval_golden.nova` (13 checks, libc only: handles through a list, dict,
channel and `any` param into ptr_read/write of every width, an odd ptr_add address through a list,
ptr_diff, memset result, str_from_cstr, is_null of a shared null handle, `lldiv` returned by value,
`cabs` passed by value): old build (rc_e93 + rt68) tags off 13/13, tags on SEGFAULT; new build passes
tags off and on at -O0, -O1, -O2 and with NOVA_NO_FULLRC=1. `ffi_byval_abi_test` (C companion) gains
mixed `{i64,double}`/`{double,i64}` params and returns and five exhaustion cases: old build fails
(715 -> -485, 7009 -> -5990, assert), new passes tags off and on and NO_FULLRC. Lowered signatures vs
clang, 24 functions: Win64 old 1 mismatch (`abi_one_d`) -> 0; SysV old 5 -> 0; AAPCS64 0 -> 0.
`_ffi_byval` prints 3.75 / 7 / (3.0, 4.5). `_kat_tx_panic` passes tags off and on; with the old
forge_db and the new KAT it fails (`inside=true, sees 1`), the negative control. All 63 c01 goldens
pass tags off and on. check_builtin_kinds PASS. Fixpoint ece2d35acf6262f9. Sweeps (attempted == expected both; each printed SWEEP FAIL only because of the OFF-CHANGED programs explained here): (a) quick tier plus every program that declares an extern or
uses a raw-address builtin, avro, ubjson or byval (151): gate off SAMEOUT 149/148 and FAILSAME 1
(`ffi_unsafe_required_test`, must not compile), OFF-CHANGED `_f31_scalar_det` (prints elapsed ms)
and, in NO_FULLRC only, `_mn_churn` (prints a scheduler slot count): both have byte-identical IR old
vs new; tags on SAMEOUT 125, FIXED 1 (the golden), BOTHWRONG 1 (`_f31_scalar_det`, timing), SKIP 24
(wasm hosts and C companions; the nine FFI programs with a companion were linked by hand: output
identical old vs new tags off and on, except `ffi_byval_abi_test`, now passing). (b) quick tier plus
forge_db / forge_orm / sqlite with sqlite linked (163): gate off SAMEOUT 153 and FAILSAME 2 (the
`_negty_ormcol*` negative tests); OFF-CHANGED 8, every one byte-identical IR old vs new: seven
forge_orm programs that fault on the absent PostgreSQL / MySQL server and print a stack trace whose
addresses change run to run (same binary run twice differs), and `_f31_scalar_det`; tags on SAMEOUT
153, FIXED 1, BOTHWRONG 7 (the same timing / no-server programs), SKIP 2. Every `_kat_*` importing
forge_db, forge_orm or sqlitex (14) passes tags off; forge_with_tx_test, forge_db_test,
forge_typed_db_test, forge_pool_park_test, sqlitex_test and _kat_defer_panic pass tags off and on.

**Effect on speed, memory and safety.** By-value calls: none (a different but equally short lowered
signature; only shapes that were wrong change). Address builtins: a shared address argument now costs
one decode call (`nova_rt_untag_int` tags on, `nova_rt_bool_raw` tags off); a typed address is
unchanged. forge_db transactions: one `sqlite3_get_autocommit` call per release (two on the panic path).
Safety: a struct no longer arrives half in a register and half on the stack, a C callee no longer reads
an uninitialised RCX on Win64, `ptr_write` no longer writes through a tagged address, and a pooled
SQLite connection never reaches the next request inside someone else's transaction.

**Feeds and limits later phases.** `ptr_write`'s value stays `any`: a shared int VALUE written with
tags on is written tagged (needs a typed value form or a float/int split; not changed because it would
make `ptr_write(p, 2.5)` a type error). Structs with f32, sized-int or nested fields remain a hard
"cannot classify" (unchanged). wasm32 by-value structs take the SysV-like path, which does not match
clang's wasm C ABI (aggregates indirect); no wasm program uses byval today. The PostgreSQL and MySQL
pools still discard (not close) a connection whose transaction body panicked.

### 8.67 A generic struct is instantiated at each use; deferred errors name the function that made them (Phase 1, 2026-12-14)

**Found by** the typesys task (RED, type-system soundness): `type Box<T>  v: T` used at two types
in one program. Reproduced with the e93 build (rc_e93 + rt68), tags off and on alike (this is a
checker bug; both modes compile the same accepted program):

- `fn fi(a: Box<int>) -> int  a.v + 1` and `fn fs(b: Box<string>) -> string  b.v + "x"` in one
  program: false error `expected int, found string (in function 'fs')`.
- `fn s1(b: Box<string>) -> string  b.v` and `fn i1(b: Box<int>) -> int  b.v`: false error in i1.
  A recursive `type Node<T>  val: T  kids: List<Node<T>>` used at int and string, and a generic
  method `fn<T> Box.get(self: Box<T>) -> T` called on a Box<int> and a Box<string>: false errors.
- `let b = Box("s")` then `let n: int = b.v` (also `print(b.v + 1)`): accepted; printed `s` or
  `70368744178935`. The same for a non-generic `type P  x: int`: `let s: string = p.x` accepted.
- `match Box("s")  Box(n) => print(n - 1)` and `let b: Box<int> = Box { v: "s" }`: accepted.
- Deferred errors: `let x: int = "s"` at top level, followed by `fn helper()`, reported
  `(in function 'helper')`.

**Cause.** Three in the checker (`TiState`), none in codegen.

1. A struct type was its bare name: `nt_struct("Box")` for every Box, and `Box<int>` in an
   annotation was erased to it (LOCK-10 kept arguments only when one was a const generic). With
   nothing per use to hold T, the field map in `ti_structs` was made ONCE at the declaration, with
   one fresh variable per generic name, and the member rule returned that shared variable. The
   first read that fixed T (`a.v + 1`) fixed it for every Box in the program; it even fixed the
   constructor, whose generalized scheme quantified that same variable (a quantified variable that
   is later bound is not renamed by `ti_instantiate`), so `Box("s")` after an int use was rejected.
   A positional pattern `Box(v)` bound `v` to a fresh variable, unrelated to the subject.
2. Constraints are solved in batches (`ti_solve` at the end of each function), so at a field read
   the type of a local built in the same function (`let b = Box("s")`) was still a variable, and
   the member rule gave `any` for a variable: every field read of such a local was unchecked.
3. `ti_error_full` names `st.ti_in_fn` at the moment of the error, i.e. the function whose
   `ti_solve` drained the constraint. Top-level code before a function is drained by that
   function's solve.

**Fix.** (`nova_compiler.nova`, comments tagged C-01 §8.67.)

- A struct type carries its type arguments, one per generic name in declaration order:
  `ti_struct_of`. The constructor returns `Box<T>` (and is generalized as before), a struct
  literal gives `Box<fresh>`, and `ti_ann_to_type_g` keeps the arguments of any struct annotation
  (`Box<int>`, `Pair<A, B>`, `Vec<3>`; the LOCK-10 const-only special case is now the general
  rule). `ti_unify_d` already compared struct arguments pairwise when both sides carry them; a
  bare `Box` (an annotation without arguments, an enum payload `Full(Box)`, an unannotated
  `self`) carries none and stays compatible with every instance, so nothing that was accepted for
  a bare annotation changes.
- `ti_field_type`: a field read makes the field type from the declaration with the reader's own
  type arguments (`ti_struct_gmap`: the value's arguments when it has one per generic name, else a
  fresh variable each). A positional pattern on a struct (`Box(v)`) binds its payload the same
  way from the subject's arguments (`ti_struct_args`); enum variants keep `ti_variant_ptypes`, and
  the old "skip a `var` declared type" guard is gone because it could only drop the link to T.
- The struct declaration, enum variant, imported struct/variant and import-check paths (six
  copies of the same field-map/declaration/constructor code) now call one `ti_declare_struct`.
- A field read whose object is still a variable first runs `ti_solve` and walks again, as `match`
  already does for its subject.
- `NConstraint` records `in_fn` (the function that made it); `ti_solve` sets `ti_in_fn` to it for
  each unification and restores it after, so an error is named by the code that made it.
  Top-level code gets no `(in function ...)` suffix.
- `ti_type_str` prints arguments: `expected Box<int>, found Box<string>`.

Decisions taken (owner preference: ordinary design decisions made here and reported):
- List literals stay `list<any>` by design (heterogeneous lists), so `[Box(1), Box("s")]` and
  `Node(1, [Node("s", [])])` still compile; the check stops at the list literal, as for
  `[1, "s"]`.
- An unannotated function returning `Box(1)` on one path and `Box("s")` on another still widens to
  `any` (the TIER 1 tolerant return join).
- Reassigning a local to another instance (`let b = Box(1)` then `b = Box("s")`) is now an error,
  like `let x = 1` then `x = "s"` already was.

**Evidence.**
- Golden `test_programs/c01_generic_field_golden.nova` (14 checks: two annotations of one struct,
  locals, generic fn returning a generic struct, two type params with swap, nested and
  nested-two-param, literals, `List<T>` field, patterns, enum payload, method, field assign, float
  field): old build (rc_e93) fails to compile with tags off and on (false `expected int, found
  string (in function 'str_bang')`); new build `attempted=14 expected=14`, exit 0, tags off and
  on, -O0 and -O2, and NOVA_NO_FULLRC=1.
- Negative tests (must fail to compile; all rejected by the new build): `_negty_generic_field`
  (Box<string> field read as int), `_negty_generic_arg` (Box<string> passed as Box<int>),
  `_negty_generic_pattern` (pattern binder of a Box<string> used as int),
  `_negty_generic_literal` (`let b: Box<int> = Box { v: "s" }`), `_negty_generic_local`
  (field of a just-built local). The old build ACCEPTED three of them (pattern, literal, local:
  wrong output); it rejected field and arg only by the shared-variable accident (field: at the
  wrong line and function).
- Compile census of all 4540 test programs (tags off, home with forge in lib), old vs new: the
  same set compiles, except the golden (now compiles) and the new negatives (now fail). No other
  program changed from accepted to rejected or back.
- Adversarial shapes (22, in /tmp/work/h_typesys/adv): nested `Box<Box<int>>` mismatch, generic fn
  returning a generic struct read at the wrong type, swapped `Pair<int, string>` field, both
  orders of `Box<int>` vs `Box<string>` (unify symmetric), occurs check `b.v = b` for
  `b: Box<T>` (reported as a recursive type), struct-literal spread changing T, recursive
  `Node<T>`, generic method at two instances, `Reg<K, V>` with a `Map<K, V>` field at two
  instances, closures over a list of boxes, unannotated params at two instances, bare `Box`
  annotation at three instances, const generics `Vec<3>` vs `Vec<4>` (still rejected). Every
  accepted one prints the same with tags off and on.
- Fixpoint: RECONVERGED 85a02bf07dc4e69f.
- Sweep `--grep '(?m)^type \w+<|<T>|_negty'` plus `_sroa_escape sroa_stress_test` (140
  programs): tags on SAMEOUT 124, FIXED 1, SKIP 15, no new wrong output. Gate off: every
  difference is intended or timing: the golden and three negatives change class because the old
  build rejected/accepted them (EXIT), `_negty_generic_field` FAILDIFF (still rejected, now at the
  right line and function), `_f31_scalar_det` OFF-CHANGED in one mode (prints elapsed ms).
  ORM/SQLite sweep (`forge_db|forge_orm|sqlite`, sqlite3 linked, 163 programs): tags on SAMEOUT
  152, BOTHWRONG 8; gate off OFF-CHANGED 8 = the same 8 (`_bdiag _copybench _f31_scalar_det
  _kat_orm_batch _mydiag _myzero _nulldrop _orm_probe2`), whose IR is byte-identical old vs new
  in both modes; they print timings or depend on the .db state (`_kat_orm_batch` prints a
  different output on every run of one binary). Prism KATs (tags off): 134 of 134 passed, in both
  memory modes. `_kat_query` and `_kat_query_import` (std/core/query, the only std generic
  struct) pass tags off and on.

**Effect on speed, memory and safety.** Checker only; generated IR is unchanged for every
program in the corpus that compiled before, except two: a tags-on IR census of all 4540
programs (old vs new) differs only in `_sroa_escape` and `sroa_stress_test`, where a closure reads
a field of a captured local (`fn() v.x + v.y`); the function's return is now known to be int, so
it is untagged once at the return. Both print the same as before, tags off and on. A field read now parses the field's
annotation per read (one short string per read); compile time is unchanged within noise. Safety:
three classes of wrongly accepted programs (field read of a fresh local, generic field read at a
wrong type, positional pattern of a generic struct) are now rejected, and the false errors that
pushed code toward untyped parameters are gone.

**Feeds and limits later phases.**
- The parser takes no type arguments in an enum variant payload (`Full(Box<int>)` is E0001) and
  generic enums (`enum Opt<T>`) do not parse; a payload names the struct bare and gets fresh
  variables per read.
- `Option<X>` in an annotation is the inner type `X`, not a sum, so `fn f(o: Option<Box<int>>)`
  rejects `f(some(Box(4)))` (pre-existing; found here, not changed).
- List literals are `list<any>`; generic struct instances inside one are not compared.
- A method's `self` without an annotation is a bare struct; `fn<T> Box.get(self: Box<T>) -> T`
  gives the precise type.

### 8.68 The whole CI suite with tags on: three causes, then 3576/3576 in both memory modes (Phase 1, 2026-12-14)

**Commit** b2995267 (branch h12_tagsuite).

**Found by** running the full POSIX CI suite (`.github/scripts/posix_full_suite.sh`, 3576 tests,
the list the Windows harness runs) with tags on, as readiness for roadmap 1.8: the compiler with
`NOVA_EMIT_TAGS=1` in the environment, the runtime object built with `-DNOVA_TAGS_ACTIVE=1`. The
script only had `$EXTRA_CFLAGS` for the runtime, which also builds the tests' own LINK_SOURCE C
files, so it gained `NOVA_RT_CFLAGS`, added to the runtime object alone (empty by default, so CI is
unchanged). Base rc_e94 + this runtime source: tags off passes 3576/3576 in both memory modes (the
lead's number); tags on passed **3573/3576 in both modes** (plain and `NOVA_NO_FULLRC=1`), and the
same three tests failed in both:

| test | first wrong line | cause |
|---|---|---|
| `_braille_test` | `FAIL roundtrip_hello: got cbbi expected hello` | a (dict key builtins) |
| `forge_graphql_test` | `FAIL todos[0].title = ` | b (uniform params the harvest skipped) |
| `hot_reload_test` | `Assertion failed: hot_add(3,4) == 7: 16` | c (hot_call at the C boundary) |

Each was reduced to a few lines and reproduced on the base build before any change.

#### 8.68a The key argument of the dict key builtins

**Cause.** A dict stores its keys uniform, so with tags on an int key is stored as its tag. The
dict-literal entry (§8.35), `d[k]` (§8.20) and `k in d` / contains (the element edge) tagged a
typed int key, but `get` / `d.get` (`nova_rt_dict_get_default`), `dict_get_or`, `dict_has_key`,
`dict_update_value`, `dict_delete`, `del` / `d.del` and both keys of `dict_swap` and
`dict_rename_key` passed it raw. Their parameter is the dict's key type variable, a position none
of the tables (`ir_builtin_any_param`, `_elem_param`, `_tvar_param`) lists, so the call edge left
it alone. A raw 19 is the tag of 9: std braille's `_br_mask_to_char(mask)` did
`t.get(mask, "")` on `{9: "c", 19: "h", ...}` and decoded "hello" as "cbbi". A raw key either
missed or, as there, found another entry.

Two of these runtime functions were also wrong with tags off, for any int key:
`nova_rt_dict_update_value` probed the pre-index open-addressing layout (`(h + i) % cap` over
the dense entry arrays) with a string hash of `nova_str_safe(key)`, so it never found an int key
and could write the wrong entry for a string key; `nova_rt_dict_rename_key` compared both keys
through `nova_str_safe`, so an int key never matched and the dict came back unrenamed.

**Fix.**
1. `ir_builtin_dict_key_param(name, idx)` lists the key positions: dict_set's (the §8.35 literal
   entry) and the eight above, derived from the registrations whose first parameter is
   `nt_dict(T, U)` and that take a bare `T` (a script over the registry; no other qualifies).
   `ir_tag_dict_literal_key`, which tagged dict_set's key, now handles every listed position the
   same way: an int key is tagged, a bool key is its raw 0/1 then tagged (§8.51: a bool keys as
   0/1). Tags on only; with tags off the raw int is the uniform form.
2. `nova_rt_dict_update_value` is `nova_rt_dict_has` then `nova_rt_dict_set` (which releases the
   value it replaces; the old body overwrote the slot with no count change). It still returns 1
   when the key was present and does not add it. `nova_rt_dict_rename_key` matches each stored
   key with `nova_dict_keymatch`, the dict's own key test. Both changes fix tags off too.

**Decision (mine).** Bool keys take the §8.51 rule (0/1, tagged) rather than the bool box the
type-variable table would give: a bool key must find the entry `d[true]` stored, which is keyed
by the int 1.

#### 8.68b A parameter that no typed caller reaches is uniform, and the harvest now sees it so

**Cause.** `ir_collect_param_types` types a parameter by the union of its call sites (fpt); a
parameter left out of fpt is `any` at codegen (`ir_infer_types` seeds it "any"), so at run time it
holds uniform values. That is every lambda parameter (the runtime calls the lambda through its
trampoline with list elements), every callback parameter, and a parameter whose every caller
passes an untyped value. The harvest seeded such a parameter "any", which it reads as an unknown
register: when it is forwarded, the call is not observed (`ir_pt_harvest` skips "any"). So
`[show(v) for v in xs]` beside `show(0)` typed show's parameter `int` from the one direct call.
With tags on, the lambda's call edge decoded the dict it passed (a pointer, so unchanged) into a
raw int parameter, and `type_of(p)` in show tagged that pointer and said "int". forge_graphql's
`_gql_resolve(fields, resolvers, parent)` is called with `root` (an int, 0) and, from
`_gql_apply_selections`' comprehension, with each list element, so every nested field read
`_gql_field_from_parent` took the non-dict branch and returned "". §8.39 fixed the same skip for
a parameter that is in fpt as "any" (seeded "val"); a parameter absent from fpt was left out.

**Fix.** Once a round has run (`chg` holds its count), a parameter absent from the previous
round's fpt is seeded "val", like §8.39's, so a call that forwards it is observed and collapses a
typed parameter beside it to `any`. The first round keeps "any": nothing is in fpt yet, and absent
means not yet known. At the fixpoint the previous round's fpt is the final one, so the harvest
then sees each parameter in the form codegen gives it. Both tag modes (it is a type decision; with
tags off an int in a uniform parameter is the same int, so output does not change).

**Decision (mine).** The rule is general (absent from fpt means uniform), not limited to lambdas
and address-taken functions: a parameter whose callers all pass untyped values is uniform at
codegen just the same, so a narrower rule would keep the same hole for it.

#### 8.68c hot_callN at the C boundary

**Cause.** `hot_call0..3` call a hot-loaded C symbol on int64 words (`_hot_plugin.c`:
`int64_t hot_add(int64_t a, int64_t b)`), but their registered arguments and result are `any`, so
with tags on the arguments arrive tagged and the result is read uniform. The runtime passed the
tags through (`hot_call2(add, 3, 4)` added 7 and 9 and returned 16) and handed the raw C result
back, where an odd one read as a tag (`hot_version` 1 read as 0).

**Fix.** `nova_rt_hot_call0..3` decode each argument with `nova_uniform_to_int` (a tagged int
decoded, a pointer unchanged) and return the C result through `nova_int_to_uniform`, as is the 0
of a null symbol. Both are the identity with tags off, so tags off is unchanged.

**Decision (mine).** The plugin ABI is int64 words, so a hot-loaded function's result is an int.
A plugin that returns a pointer would now come back tagged with tags on; no plugin in the tree
does, and the registration (`any`) does not say pointer, so int is the reading that matches the
only ABI the feature documents.

**Evidence.**
- Goldens, each failing on the old build (rc_e94 + rt69) with tags on in both memory modes and
  passing on the new one with tags off and on, at -O0, -O1 and -O2, and in `NOVA_NO_FULLRC=1`:
  - `c01_dict_key_builtin_golden.nova` (13 checks): old tags on fails 13/13, old tags off fails 2
    (dict_update_value, dict_rename_key, the tags-off runtime bugs above).
  - `c01_uniform_param_golden.nova` (7 checks): old tags on fails 3 (comprehension, map lambda,
    callback).
  - `c01_hot_call_golden.nova` (8 checks, needs `_hot_plugin` / `_hot_args` as hot_reload_test
    does): old tags on fails 5.
- All 68 `c01_*golden.nova` (with the three new ones): same output tags off, on and on +
  NOVA_NO_FULLRC, exit 0.
- The three suite tests pass with tags off and on.
- Full suite (`posix_full_suite.sh`, 3576 tests), new build (fixpoint compiler + this runtime):
  tags on **3576/3576** plain and **3576/3576** with `NOVA_NO_FULLRC=1` (base 3573/3576 in both);
  tags off 3576/3576 (plain).
- Fixpoint `RECONVERGED d2962fc8cd365685`. The compiler's own IR grows by 7 KB (the new helper);
  no other function signature changes.
- Sweep, quick tier with a grep for the key builtins, hot_call, `del`, comprehension calls and
  `.get(k, d)` lines (153 programs, attempted == expected): tags on 141 SAMEOUT, 4 FIXED (the three
  goldens and hot_reload_test), 7 SKIP (ORM/Postgres programs that need the sqlite link, run below,
  and probes), 1 BOTHWRONG with OFF-CHANGED: `_f31_scalar_det`, whose only difference is its
  `elapsed_ms` line (rerun: same value 4323323.6530479, time 31-38 ms on both builds). The other
  OFF-CHANGED are `c01_dict_key_builtin_golden` (the two tags-off runtime fixes, expected) and
  `forge_recover_test` in one memory mode: its concurrent-crash line prints `reason=""` or the
  panic text from run to run on the base build as well (a race in that test's output, not this
  change). ORM/SQLite sweep (`forge_db|forge_orm|sqlite`, sqlite linked, 168
  programs, attempted == expected): tags on 155 SAMEOUT, 3 FIXED (the goldens), 2 SKIP (negative
  tests, FAILSAME off), 7 BOTHWRONG and 1 BROKEN-NOISE. Each OFF-CHANGED there was rerun on both
  builds and is the same output once the backtrace addresses (ASLR) and timings are removed:
  `_bdiag`, `_copybench`, `_kat_orm_batch`, `_mydiag`, `_myzero`, `_nulldrop`, `_orm_probe2` print a
  backtrace (most fail to reach a Postgres/MySQL server, which this machine does not run), and
  `_f31_scalar_det` its elapsed time.
- `check_ir_attrs.py` 0 problems; `check_wasm_symbols.py` PASS; `check_builtin_kinds.py` PASS.
- Prism KATs (`run_kat_dir.py`, tags off): 134/134 plain and 134/134 with `NOVA_NO_FULLRC=1`.

**Effect on speed, memory and safety.** a: one inline tag per key argument with tags on, as `d[k]`
already pays. b: a function that is also reached from a lambda, a callback or an untyped caller
loses its int specialization of that parameter (it becomes `any`), which is the price of not
decoding a pointer as an int; the compiler's own IR is unchanged apart from the helper, so the
common case is unaffected. c: two inline tests per hot call. Safety: a, b and c each removed a
place where a pointer or a tag was read as an int.

**Feeds and limits later phases.** With these the whole CI suite passes with tags on in both
memory modes, which is the precondition for roadmap 1.8 (flip NOVA_EMIT_TAGS and NOVA_TAGS_ACTIVE).
The suite can now be run with tags on by setting `NOVA_EMIT_TAGS=1` and
`NOVA_RT_CFLAGS=-DNOVA_TAGS_ACTIVE=1`; a CI job that does so would keep it there until 1.8. The
dict builtins that take a LIST of keys (`dict_select_keys`, `dict_reject_keys`,
`dict_remove_keys`, `dict_has_all_keys`) read the keys as list elements, which are uniform after
`nova_list_deopt`, so they need no call-edge change. Two of them have the tags-off bug 8.68a fixed
in rename_key, in both modes alike and so left for a later item: `nova_rt_dict_remove_keys` and
`nova_rt_dict_has_all_keys` compare keys through `nova_str_safe`, so with int keys
`dict_remove_keys({4: .., 9: .., 19: ..}, [19])` returns `{}` and `dict_has_all_keys` answers true
for an absent int key. No suite test uses either with int keys.

### 8.69 Compiled code drops collection and buffer handles; weak_upgrade takes a count (Phase 1, 2026-12-14)

**Found by** the open items of §8.64 ("compiled NOVA code does not drop a collection handle",
"NovaBuffer leaks the same way", "`weak_upgrade` returns the object without taking a count").
Each was reproduced on the base build (rc_e94 + rt69) before any change.

- A loop that rebinds `let q = pq_create()` (or deque, smap, lru, ringbuf, `buffer()`) kept every
  handle. Scratch probe `/tmp/work/h_collctor/t/leak1.nova` (live objects from `live_count()`,
  allocator bytes from `mallinfo2` through an extern), one call of N rounds, tags off and on alike:
  | kind | base, N=2000 | base, N=8000 |
  |---|---|---|
  | pq | +2000 objects, +2.08 MB | +8000, +8.34 MB |
  | deque | +2000, +1.06 MB | +8000, +4.22 MB |
  | smap | +2000, +576 KB | +8000, +2.30 MB |
  | lru | +12000, +768 KB | +48000, +3.07 MB |
  | ringbuf | +2000, +160 KB | +8000, +640 KB |
  | buffer | +2000, +544 KB | +8000, +2.18 MB |
- A buffer whose count reached 0 freed its header and leaked its data block (C test below:
  2048 bytes per round for two 1 KB buffers; LeakSanitizer reports 6000 blocks of 1024 bytes).
- `weak_upgrade` returned the referent uncounted. With the owner's last drop on another thread
  right after the check, the caller read a freed object: TSAN reports the free in `nova_rc_free`
  (thread B) against the read of the upgraded list (thread A).

**Cause.**
1. *Collections.* The FULLRC pre-pass drops a slot on rebind, and a single-use temp after its
   consumer, only when the value comes from a call on `_wb6_is_fresh_alloc`. That list held the
   string producers only. The five constructors were never on it, so the §8.64 free path ran only
   when the runtime itself dropped the last count, which compiled code never did.
2. *Buffer.* `nova_rt_buffer_create(_cap)` made a plain RAW object, so `nova_rc_free` took it for a
   string and freed the header alone. The constructors were not on the list either.
3. *weak_upgrade.* `nova_weak_live_obj` read `alive` and the referent under the weak lock and
   returned the referent with no count. `nova_rc_free` runs `nova_rt_weak_invalidate` after the
   count reaches 0, so between the check and the caller's use another thread can free it.

**Fix.**
1. *The list.* `_wb6_is_fresh_alloc` ends in a new `_wb6_is_fresh_handle`: the five collection
   constructors, `nova_rt_buffer_create`, `nova_rt_buffer_create_cap` and `nova_rt_weak_upgrade`.
   Each hands back a count the caller owns, so a slot or a temp holding one is dropped exactly like
   a fresh string. The existing escape analysis still decides: a handle pushed into a list, stored
   in a field or a dict, passed to a user function or returned is never dropped.
   `tools/check_builtin_kinds.py` gets check 5: a runtime `nova_rt_` function whose body calls
   `nova_coll_alloc` must be on `_wb6_is_fresh_handle` (NOTFRESH), and every name there must have a
   runtime body (NOBODY). So a new collection kind cannot be added without being dropped.
2. *Buffer.* `NovaBuffer` gets the kind word first (`NOVA_HK_BUFFER`) and is made by
   `nova_coll_alloc`, which sets the KINDED bit. `nova_coll_release` frees its data block (NULL
   after `buf_to_str`, which already freed it). Nothing else about the layout is read elsewhere.
3. *weak_upgrade.* `weak_create` records whether the referent is a counted heap object
   (`heap_obj`). For such a referent, upgrade takes a count under the weak lock with
   `nova_rc_retain_live`: a compare-and-swap that never increments from 0. If the count is already
   0, the object's free is under way and is waiting on this lock to invalidate, so upgrade returns 0
   rather than reviving it. The header is readable there because `nova_rc_free` invalidates under
   the same lock before it releases anything. The lock stays a leaf: the swap calls nothing. A
   referent that is not a counted heap object (an int, a static string, a JSON oddball box) is
   returned as before; `nova_rc_dec` ignores it. `weak_alive` takes no count.
   One test, `nova_rc_counted`, now decides "do rc_inc/rc_dec act on this value" for `nova_rc_inc`,
   `nova_rc_dec_internal` and `weak_create`, so the upgrade counts exactly the referents a drop
   releases. `nova_rc_inc`'s machine code is unchanged (compared with objdump).

**Decisions (mine, per the standing owner preference).**
- *The list stays a name list.* The brief asked for registration if possible. Every other
  fresh-allocation builtin (the string producers, `channel_create`) is marked by name, and the
  registrations give these constructors `nt_any()` results. Marking them by registration would
  mean a new result type for handles, a user-visible typing change. Instead the list is checked
  against the runtime by `check_builtin_kinds.py` (check 5), and both negative controls fire
  (removing `buffer_create_cap` gives NOTFRESH; misspelling `weak_upgrade` gives NOBODY).
- *The count is taken even in arena mode.* `nova_rc_dec` does nothing in arena mode, so a drop
  there leaks the count. Not taking it would let a later drop outside arena mode free the object
  under its owner.
- *Buffer accessors still cast the handle.* `buf_append(5, "x")` still writes to address 5, as
  before. Checking the handle like the collections do (`nova_handle_of`) costs a `find_tag` per
  append on the string-building hot path, and it was not part of this task. Listed below.
- The sweep grep is the changed constructors plus the library modules that call them
  (`buffer()` in std csv/ini/toml/xml/properties/subtitles/safetensors, prism_intl,
  forge_zookeeper, and `deque_create` in the std monotonic queues; the pattern also matched two
  modules that only name a function `*_buffer`): 202 programs with the quick tier.

**Evidence.**
- Leak probe after the fix (FULLRC, the default; tags off and on the same):
  | kind | new, N=2000 | new, N=8000 |
  |---|---|---|
  | pq, deque, smap, ringbuf, buffer | +1 object | +1 object |
  | lru | +6 objects | +6 objects |
  The one handle left is the last round's, which no later store drops (see limits below). Bytes
  stay within allocator noise (0 to 42 KB, not growing with N). With `NOVA_NO_FULLRC=1` nothing is
  dropped, as for a fresh list or string in that mode (a list and string loop there keeps 1999 per
  2000 rounds before and after this change): that mode is unchanged by design.
- C test `/tmp/work/h_collctor/c/coll_stress.c` (gcc 13 ASAN on runtime and test), 3000 rounds of
  all five collections and three buffers (one finished by `buf_to_str`, one pq with a second count
  dropped first): base 2048 bytes gained per round and LeakSanitizer 6000 leaked blocks; new 0
  bytes, LeakSanitizer clean, no ASAN error. Live objects gained 0 in both.
- TSAN (`/tmp/work/h_collctor/c/weak_race.c`, gcc TSAN, the runtime source included so the test
  sets atomic counts as the scheduler does at N>1): 3000 rounds; each round thread A upgrades and
  reads the list while thread B drops the owner's count.
  | | base (old ABI: A drops nothing) | new (A drops its count) |
  |---|---|---|
  | free in nova_rc_free against A's read (use after free) | 1 | 0 |
  | count-word reports (find_tag's plain read of rc against an atomic change) | 0 | 5 |
  | answers checks=3000 expected=3000 | yes | yes |
  The count-word reports are the runtime's general pattern, not the upgrade: a control on the base
  runtime with no weak ref, two threads each dropping their own count, gives 3 of the same kind.
- Golden `c01_collctor_golden.nova`, 12 checks: values after 400 create/drop rounds of every kind,
  handles held across the rounds, handles that escape into a list or come back from a user
  function, and a weak-upgrade loop that alternates two referents so each rebind drops a different
  object than it stores. It passes on the new build at -O0 and -O2, tags off and on, FULLRC and
  `NOVA_NO_FULLRC=1` (8 configurations, `attempted=12 expected=12` each), and under ASAN (gcc
  runtime) with tags off and on. It also passes on the old build: this is a leak and a race, not a
  wrong value, so there is nothing for the old build to print wrong. What it does catch is the
  pairing: the new compiler with the old runtime fails "weak upgrades keep the referent"
  (`got=5:falsefalse:0`), because the compiler drops a count the old runtime never took.
- Library KATs that call the buffer through std modules, tags off with forge in lib: csv, ini,
  properties, toml, xmlpath, zookeeper audits and validation_i18n_misc all PASS.
- Sweep (quick tier plus the grep above): attempted 202 == expected 202.
  - Gate off, each memory mode: 183 OFF-SAMEOUT, 13 FAILSAME (the old `nova_compiler_*` snapshots,
    failing alike), 6 OFF-CHANGED. All 6 differ only in timing lines (`_f31_scalar_det`,
    `_kat_csv_parse_audit`, `_kat_ini_parse_audit`, `_kat_properties_audit`,
    `_kat_yaml_parse_audit`, `phase9_devx_test`), rerun and diffed by hand.
  - Tags on: 182 SAMEOUT, 14 SKIP, and those same timing lines as BOTHWRONG (5) and one
    BOTHWRONG-WORSE-NOISE. The new golden is OFF-SAMEOUT / SAMEOUT. The tool prints SWEEP FAIL only
    for these explained lines.
- ORM and SQLite sweep (`--grep '(?m)forge_db|forge_orm|sqlite'`, sqlite linked): attempted 166 ==
  expected 166. Gate off, each memory mode: 156 OFF-SAMEOUT, 2 FAILSAME, 8 OFF-CHANGED; tags on: 156
  SAMEOUT, 8 BOTHWRONG, 2 SKIP. The 8 are `_f31_scalar_det` and `_kat_orm_batch` (timing lines)
  and six probes that panic on purpose in both builds (`_bdiag`, `_copybench`, `_mydiag`,
  `_myzero`, `_nulldrop`, `_orm_probe2`), whose backtraces print addresses: a second run of the
  base binary differs from the first by the same lines, and the outputs match once the backtrace
  lines are removed.
- Prism KATs (tags off): 134 of 134 passed in both FULLRC and `NOVA_NO_FULLRC=1`.
- check_builtin_kinds: PASS (1312 registrations) with check 5. check_ir_attrs: 0 problems.
  check_wasm_symbols: PASS (1464 declared, unchanged).
- Fixpoint: RECONVERGED 97bc7e0790bc573d.

**Effect on speed, memory and safety.**
- Speed: a rebound collection or buffer slot now calls `nova_rt_rc_drop_reassign` and frees the
  old handle, which is the cost of freeing it. `weak_upgrade` adds one compare-and-swap under the
  lock it already took. `nova_rc_inc` is the same machine code; `nova_rc_dec` the same length.
- Memory: a loop of create/drop rounds no longer grows (from about 1 KB per pq round, 384 bytes
  and 6 objects per lru round, to nothing). A buffer that dies keeps no data block.
- Safety: removes the weak-upgrade use after free across threads, and a buffer leak. A count an
  upgrade takes and compiled code cannot release (the result passed to a user function, or kept in
  a slot that is never rebound) keeps the referent alive: a leak, never a free under a user.

**Feeds and limits later phases.**
- There is no drop at scope exit for FULLRC slots of any kind, strings included. A function that
  makes one handle per call (`fn work() let q = pq_create() ...`) keeps one handle per call, and so
  does an upgrade result kept to the end of its function. Only rebinding and single-use temps drop.
  Adding scope-exit drops would apply to every fresh string slot in every function, a much wider
  change than this one.
- `NOVA_NO_FULLRC=1` drops nothing, so there every upgrade now keeps its referent alive.
- Found, not fixed:
  - The buffer accessors (`buf_append*`, `buf_to_str`, `buf_len`, `buf_clear`) cast any int to a
    buffer; `buf_append(5, "x")` writes to address 5. `nova_handle_of(h, NOVA_HK_BUFFER)` would
    close it, at a `find_tag` per append.
  - `nova_rt_build_toml_format` and `nova_rt_fmt_format` make a buffer in C and never drop it
    (the handle leaks per call; the data goes with `buf_to_str`).
  - `ringbuf_create(cap)` computes `(size_t)cap * sizeof(int64_t)` without an overflow check; a
    cap near 2^61 wraps to a small block that `ringbuf_push` then writes past.
  - `nova_mem_find_tag` reads the count word plainly while other threads change it atomically
    (the TSAN count-word reports above, base and new alike).

### 8.70 `Option<T>` annotations are options; enum payloads take type arguments; generic enums instantiate per use (Phase 1, 2026-12-14)

**Found by** §8.67 (generic struct fields), which listed three gaps it left open; reproduced with the
e94 build (rc_e94 + rt69), tags off and on alike (checker and parser bugs, so both modes compile the
same accepted program):

- `fn f(o: Option<Box<int>>)` with `f(some(Box(4)))`: false error. `fn g(o: Option<int>)` with
  `match o  Some(x) => ...`: `E1000 cannot match constructor 'Some' against a value of type int`;
  `is_some(o)`: `expected ?T | unit, found int`. Roadmap 2.4 calls this "the Option<T> annotation
  bug"; `_kat_opt_sugar.nova` noted it as tracked.
- `enum Slot  Full(Box<int>)` and `Full(b: Box<int>)`: `E0001 expected ',' but found '<'`.
- `enum Tree<T>  Leaf  Node(T, Tree<T>, Tree<T>)`: `E0001 unexpected OP '<' in expression`.
- Found on the way: a top-level statement that starts with a name right after an enum
  (`enum E ...` then `print(A())` at column 1) was read as one more variant of E.

**Cause.**

1. `ti_ann_to_type_g` mapped `Option<X>` to X itself (its `Result<T, E>` twin was fixed earlier to
   `nt_sum(T, E)`; `Option` was not). So an `Option<int>` parameter had type int: every option
   argument was rejected, and a program that got through (a parameter only printed or passed on)
   had a slot the IR would read as a raw int with tags on while the caller passed a NovaResult.
2. `parse_enum_decl` read a payload type as ONE token (`Box` then `<` was a syntax error), took no
   generic header after the enum name, and broke out of the enum only at a column-1 token that is
   not a name.
3. Every enum variant constructor was defined monomorphic (`ti_mono`), so even with a parsed
   header one T would be shared by every `Node(...)` in the program; and a payload binder's type
   was made from its annotation with an empty generic map (`T` became a struct named T).

**Fix.** (`nova_compiler.nova`, comments tagged C-01 §8.70.)

- `Option<X>` is `nt_sum(X, unit)`, the type `some`/`none` make and the same as `X?`; a bare
  `Option<>` is a fresh option like bare `Option`. `Result<T, E>` / `Result<T>` were already sums
  (checked: parameters, returns, `Result<Box<int>, string>`, mismatches all behave).
- Parser: one helper `parse_type_args_tail` captures `<...>` type arguments (nested, `>>`, LOCK-10
  const arguments). The let, parameter, return, alias and two struct-field parsers each had a copy
  of this 20-line loop; all six now call the helper, and the enum payload parser uses it too.
  `parse_generic_names` + `generics_annotations` read `<T, U>` after a declaration name and record
  it as the declaration's "generics" annotation, shared by `type Box<T>` and `enum Tree<T>`.
- Enum payloads: `name: Type` takes a full type. A positional item keeps its old meaning (its word
  is the field name, the type is `any`: `NoKey(string)`, 86 such payloads in forge/tests) unless it
  is plainly a type: it has type arguments (`Full(Box<int>)`) or names a generic of the enum
  (`Node(T, Tree<T>)`); then it gets that type. The field name stays the first word, so a value
  prints as before (`Full { Box: Box { v: 3 } }`, like `A(int, int)` printing `int: 1, int: 2`).
- An enum ends at any column-1 token.
- `ti_define_ctor`: declare a struct or variant (`ti_declare_struct`) and define its constructor,
  generalized when it has generic names, else monomorphic. Used by the same-file enum, both
  imported-enum paths and both imported-struct paths (the latter two had the rule inline).
- Patterns: a variant's payload types are made with the subject's type arguments
  (`ti_struct_gmap(decl generics, ti_struct_args(subject, enum))`), as §8.67 did for struct
  patterns, so `Node(v, l, r)` of a `Tree<int>` binds `v: int`, `l: Tree<int>`.
  Exhaustiveness needed no change (it works on variant names); `missing Leaf` is reported for a
  generic enum as for any other.

Decisions taken (owner preference: ordinary decisions made here and reported):
- Bare positional scalar payloads (`Ready(int)`) stay `any`. Typing them would change the field
  type, and with it the IR field read, of 86 existing payloads in forge and the tests; that is a
  separate, wider change (listed below).
- The synthesized field name of a positional typed payload is its first word (`Box`, `T`, `Tree`),
  matching what the parser already did, so printing and `ir_fmap` behave as for `Full(Box)`.

**Evidence.**
- Golden `test_programs/c01_optenum_golden.nova` (20 checks: `Option<Box<int>>`, `Option<int>`,
  `Option<float>`, option return, `let o: Option<string>`, `Option<Option<int>>`,
  `Result<int, string>` param, `Result<Box<int>, string>` return, positional and named
  `Box<int>`/`Box<string>` payloads, `Tree<T>` at int and string, a generic fn returning
  `Tree<T>`, `Option<Tree<int>>` with a nested `Some(Node(...))` pattern, `Either<L, R>` at
  (int, string) and (string, float), a named generic payload `Cons(head: T, tail: Chain<T>)`,
  `List<Tree<int>>`, a `Tree<int>` struct field, a local's binder): old build fails to compile
  (E0001), tags off and on; new build `attempted=20 expected=20`, exit 0, tags off and on, -O0,
  -O1 and -O2, and NOVA_NO_FULLRC=1 in both modes.
- Negative tests (must fail to compile; all rejected by the new build at the offending line):
  `_negty_optenum_option_arg`, `_option_binder`, `_option_ret`, `_payload`, `_payload_named`,
  `_tree_arg`, `_tree_binder`, `_tree_mixed`, `_nonexhaustive` (E1009 missing Leaf),
  `_generic_fn`, `_either_swap`, `_result_ret`. The old build rejected all of them only by
  accident (parse errors, or the Option-is-int false error).
- Adversarial pass (48 shapes, /tmp/work/h_optenum/adv): 22 positive shapes print the same tags
  off and on (option of option, float/bool/list options, imported generic enum `ATree<T>` used at
  int and string from another module, generic fn over `Tree<T>`, wildcard arms, a generic enum in
  a struct field, printing of typed payloads); 26 negatives are all rejected, including an
  imported generic enum's binder misused, a mixed-T tree, a reassigned local at another instance,
  `orelse(some(1), "s")` for `fn<T> orelse(o: Option<T>, d: T) -> T`, `err("x")` as
  `Option<string>`, and an int where `Option<int>` is expected.
- Parser refactor: the old (rc_e94) and the new compiler emit byte-identical IR for the whole
  compiler source (40.7k lines, every annotation form the six loops handled).
- Fixpoint: RECONVERGED 443d731f62799d4f.
- Sweep `--grep '(?m)Option<|Result<|^enum \w+<|^enum |_negty_optenum|c01_'` (183 programs,
  attempted=expected=183): tags on SAMEOUT 145, SKIP 38, no new wrong output. Gate off: SAME 161,
  FAILSAME 10, and the only differences are the new files: the 11 new negatives FAILDIFF (the old
  build rejected them with a parse error) and the golden EXIT (old build cannot compile it).
  ORM/SQLite sweep `--grep '(?m)forge_db|forge_orm|sqlite'`, sqlite3 linked (166 programs,
  attempted=expected=166): gate off SAME 163, FAILSAME 2, EXIT 1 (the golden); tags on SAMEOUT
  163, SKIP 3.
- IR census, tags on, old vs new compiler, home with forge in lib: the 99 test programs that
  declare an enum or name `Option`/`Result<`/a generic type, and every 4th program of the whole
  suite (1136): every program that compiled before compiles to byte-identical IR (78 and 1083), the
  rest fail to compile with both builds, and no program changed from accepted to rejected or back.

**Effect on speed, memory and safety.** Parser and checker only. No IR changes for a program that
compiled before: an `Option<X>` annotation was never accepted with an option argument, positional
payload types change only for items that did not parse before, and the six parser loops are one
helper with identical output. Safety: option parameters, typed payloads and generic enums are now
checked per use; a program that previously had to leave such parameters untyped (losing every
check at that boundary) can now annotate them.

**Feeds and limits later phases.**
- A bare nullary variant used as a value (`let e = Empty`, `rd(Empty)`) is typed as its
  constructor function (`() -> Slot`) and lowered to 0: an annotated parameter rejects it, an
  untyped one accepts it and the match falls through ("unmatched match", prints 0). Only `Empty()`
  works. Pre-existing for every enum; the same for bare `none` (`none()` works).
- Imported generic functions are not instantiated per call (`advmod.ab_id("x")` then
  `advmod.ab_id(4) + 1` is a false error); pre-existing, independent of enums (std/core/result_ext
  documents it). So an imported `fn<T> mk(x: T) -> Tree<T>` works at one type per program.
- Derived struct helpers (`<S>__from_dict_list`) assign a local named `one` (and `out`, `r`), so a
  program with any struct and a user function `one` fails with a false type error in
  `P__from_dict_list`; pre-existing hygiene bug.
- Positional scalar payloads (`Ready(int)`, `NoKey(string)`) are still `any`, unchecked.
- `print(some(x))` prints `<struct>`; a nested variant inside a printed variant prints `<struct>`.

### 8.71 Key-list dict builtins use the dict's key test; Option, Result and payload-less variants print; collection sizes are checked; format builtins release their buffer (Phase 1, 2026-12-14)

**Found by** the open items of §8.68 / §8.69 / §8.70, each reproduced first on the base build
(rc_e95 + rt70). All four are wrong in both tag modes, so the tags-off reference was wrong too.

1. `dict_remove_keys(d, [19])` on `{4: .., 9: .., 19: ..}` returned `{}`;
   `dict_has_all_keys(d, [4, 7])` and `dict_has_all_keys(d, [keyed(5)])` answered true. The class
   audit found two more int-key answers: `dict_keys_sorted_desc` gave int keys back in insertion
   order (`[4, 9, 19]`), and `dict_min_key` / `dict_max_key` answered 0 for any int-keyed dict.
2. `ringbuf_create(2^61)` then 16 pushes: ASAN heap-buffer-overflow (WRITE of size 8 just past a
   0-byte block); `2^61 + 1` the same past an 8-byte block. Unsanitized, the NOVA program printed
   `pushed 16` and then glibc aborted with a corrupted heap (`malloc.c:2599 sysmalloc` assertion).
   `2^61 - 1` (no wrap, 2^64 - 8 bytes) asked malloc for the impossible size.
3. `build_toml_format` and `fmt_format` leaked per call: a C loop (results dropped by the caller)
   gained 27 live objects per round (the buffer handle, a NOVA string per appended piece, and
   toml's `dict_keys` list). `build_toml_format` of a dict with an int key segfaulted (the key was
   read as a C string), and `fmt_format` turned a line with trailing whitespace into its line plus
   a blank indented line (`let x = 1   ` gave `    let x = 1\n    \n`).
4. `print(some(3))`, `none()`, `ok(5)`, `err("bad")`, a variant with no payload (`Empty()`), and
   any of them in a list, a field, an f-string or another variant (`W { inner: <struct> }`,
   `[<struct>, <struct>]`) printed `<struct>`. A record with no fields printed `Unit0 {}` at the
   top level and `<struct>` in a list.

**Cause.**

1. Each of these builtins read keys through `nova_str_safe`, which answers `""` for any non-string,
   so every int key equalled every other int key (and `""` parsed to 0 for min/max).
   `has_all_keys` also walked `d->cap` slots of the dense arrays, past the live entries.
   `dict_select_keys` / `dict_reject_keys` compared with `nova_rt_eq`, which is right for ints and
   strings but strcmps a string against a struct's bytes for a mixed `any` key list; the dict's own
   key test (`nova_dict_keymatch`) guards that.
2. `nova_rt_ringbuf_create` computed `(size_t)cap * sizeof(int64_t)` unchecked. The other §8.55
   constructors used fixed sizes but handled a failed allocation by leaving capacity 0: the deque
   then computed `% 0`, a pq or smap grow of capacity 0 asked realloc for 0 bytes and wrote into it,
   a failed pq/smap grow silently dropped the pushed element, a failed deque grow overwrote the
   front element, and a failed smap grow (keys realloc'd, vals not) kept the freed keys pointer.
3. Both builtins made a buffer in C and returned `buffer_to_str(buf)` without dropping the handle
   (§8.69 limit); each piece went through `nova_rt_create_string` first and was never dropped; toml
   built a `dict_keys` list it never dropped. `fmt_format` resumed scanning at the stripped line
   end instead of the real one, so the stripped spaces became a line of their own.
4. `nova_struct_to_str` (the runtime renderer every erased print reaches: any, list, field,
   payload) found no metadata for a Result/Option cell (slot 0 is its 0/1 tag, not a type hash) and
   gave up on `fcount <= 0`. Option and Result were the same bytes (tag 0/1 + payload), so no
   reader could tell `Some(3)` from `Ok(3)`. A variant has no `__show`, so even a top-level
   `print(Empty())` went to the runtime, which also could not tell a payload-less variant from a
   field-less record.

**Fix.** (runtime unless noted)

1. `nova_list_holds_key` (new): "is this stored key among the list's keys" by `nova_dict_keymatch`.
   `dict_reject_keys` uses it; `dict_select_keys` calls `nova_dict_keymatch` directly;
   `dict_remove_keys` is `dict_reject_keys` (same contract); `dict_has_all_keys` asks `dict_has` per
   key (O(1) each through the hash index). `dict_keys_sorted_desc` is `list_sort(dict_keys(d))`
   reversed in place (the comparator list_sort already picks per element kind).
   `dict_min_key` / `dict_max_key` share `nova_dict_extreme_key`: a string key parsed base 10 (the
   documented contract), any other key decoded as the int it is. The string-only builtins whose
   contract is about text (`dict_filter_by_key_prefix`, `dict_keys_matching`, `dict_keys_longest`,
   `dict_keys_shortest`, `dict_to_query_string`) are unchanged.
2. `nova_coll_block(old, count, elem_size, who)`: every constructor and grow of the buffer, pq,
   deque, smap and ringbuf sizes its block here. A count that is not positive or whose bytes exceed
   `PTRDIFF_MAX` stops with `<who>: capacity N is too large`; a failed allocation stops with
   `<who>: out of memory for capacity N`, through `nova_panic` as `range` does (contained in a
   spawned process, fatal in main). It never returns NULL, so the smap grow commits each array as
   it goes and the zero-capacity states are gone. Constructors empty the handle's fields first, so
   a handle whose block failed is still safe to release. `lru_create(cap)` sizes nothing by cap
   (it is a count limit), unchanged.
3. `nova_buffer_put` appends C text to a buffer without a NOVA string; `nova_buffer_finish` takes
   the text and drops the handle. `build_toml_format` walks the dict's entries directly and skips a
   non-string key or value (no 2 KB line cut any more); `fmt_format` resumes at the real line end;
   `fmt_check` drops its own formatted string. A failed line copy in `fmt_format` now panics
   instead of silently dropping the line.
4. An Option cell has a third slot holding `NOVA_SUM_OPTION` (0x4F50: below 0x10000, so never
   taken for a heap pointer, and even, so never a tagged int). Slots 0 and 1 are unchanged, so
   match, unwrap, `?`, `else` and every accessor read them as before; `nova_result_probe` accepts
   the 3-slot shape; `result_map` / `result_map_err` repack with the input's kind, so mapping an
   Option stays an Option. `nova_struct_to_str` renders a probed cell as `Ok(x)`, `Err(e)`,
   `Some(x)` or `None`, the payload rendered as a field is (through `nova_rt_elem_to_str`, so a
   string payload is unquoted, as in `W { name: bob }`). Compiler: the init block registers each
   enum variant (`nova_rt_register_struct_variant(hash)`, one call after its meta; declared in the
   ire backend), and the renderer prints a payload-less variant as its bare name (`Empty`, as
   `None`) and a field-less record as its `__show`'s `Name {}`. Variants with fields keep
   `Circle { r: 3 }`.

Decisions taken (owner preference: choose the reasonable default and say so):
- Nullary variant prints bare (`Empty`), matching `None` and Rust's Debug for unit variants; a
  record keeps its existing `Name {}`.
- Payloads render like struct fields (`Some(hi)`, not `Some("hi")`), so `Some(x)` and
  `W { inner: x }` agree; lists keep quoting their string elements as before.
- The Option marker costs one word per Option cell (16 to 24 bytes of payload) rather than a
  compiler-wide tag renumbering (Some/None = 2/3), which would touch every match lowering, `?`
  and accessor in both backends.
- A collection size that cannot be allocated stops the process (or the spawned process) with a
  named error rather than returning a zero-capacity handle; there is no Result-returning
  constructor to report it through.

**Evidence.**
- Golden `c01_dictkeys_golden.nova` (27 checks, `attempted=27 expected=27`): old build (rc_e95 +
  rt70) fails 18 of 27 with tags off and with tags on; new passes 27 of 27 tags off and on, at -O0
  and -O2, and with `NOVA_NO_FULLRC=1` in both tag modes.
- Item 2 (`/tmp/work/h_dictkeys/c/sizes.c`, gcc ASAN on runtime and test): base `wrap` and `wrap8`
  heap-buffer-overflow, `big` ASAN allocation-size-too-big; new: all three stop with
  `ringbuf_create: capacity N is too large`, exit 1, no ASAN report. `buffer_create_cap(INT64_MAX)`
  with `allocator_may_return_null=1`: base returned a buffer of capacity 0 silently; new stops with
  `buffer_create_cap: out of memory for capacity 9223372036854775807`. Ordinary sizes (`ok` case,
  including `lru_create(INT64_MAX)`) work. NOVA level (`t/rb_big.nova`): base `pushed 16` then a
  glibc heap abort; new the named error, exit 1, tags off and on.
- Item 3 (`/tmp/work/h_dictkeys/c/fmtleak.c`, ASAN, rounds 500..3000, results dropped): base +27
  live objects and +64 malloc bytes per round (and a segfault with an int key in the dict); new 0
  and 0, outputs exact. NOVA level (`t/fmt_loop.nova`, 2500 rounds): base +72500 live objects, new
  +5000, which is the two result strings per round that compiled code does not drop (string
  builtins are not on `_wb6_is_fresh_alloc`; see limits).
- Fixpoint: RECONVERGED 47a97304f7d220fe. check_ir_attrs 0 problems; check_wasm_symbols PASS
  (1465 declared, both tag modes); check_builtin_kinds PASS.
- c01 goldens (71) tags off and on: 70 pass; `c01_hot_call_golden` needs the harness-built plugin
  `.so` and fails the same on the base build.
- Prism KATs (tags off): 134 of 134 passed, FULLRC and NOVA_NO_FULLRC. The 31 `_kat_*` programs
  that use Options, Results, the changed dict builtins or collections (forge and prism in lib):
  31 of 31 pass tags off and tags on.
- Sweep `--grep` on the changed builtins, `some(`/`none(`/`is_some`/`is_none`/`Some(`/`None`,
  and `^enum ` (195 programs): tags on SAMEOUT 174, FIXED 1 (the golden), SKIP 19, BROKEN-NOISE 1
  (`_f31_scalar_det`, prints elapsed ms); gate off OFF-SAMEOUT 174, FAILSAME 19, OFF-CHANGED 2 =
  the golden (old build fails it) and `_f31_scalar_det` (timing). No existing test printed an
  Option or a payload-less variant, so no expected output moved.
- ORM/SQLite sweep (`--grep forge_db|forge_orm|sqlite`, 171 programs, attempted=expected=171):
  tags on SAMEOUT 160, FIXED 1 (the golden), SKIP 2, BOTHWRONG 8; gate off OFF-SAMEOUT 160,
  FAILSAME 2, OFF-CHANGED 9 in both FULLRC and NO_FULLRC = the golden plus exactly the §8.67
  timing / .db-state list (`_bdiag _copybench _f31_scalar_det _kat_orm_batch _mydiag _myzero
  _nulldrop _orm_probe2`), which are also the 8 BOTHWRONG.

**Effect on speed, memory and safety.** An Option cell is one word larger (24 bytes of payload
instead of 16); a Result is unchanged. `nova_struct_to_str` does one extra `find_tag` for an
unhashed struct only. `dict_has_all_keys` is O(k) hash probes instead of O(k * cap) string
compares; `dict_keys_sorted_desc` O(n log n) instead of O(n^2). The format builtins stop leaking
~27 objects per call. Safety: closes the ringbuf size wrap (heap overflow), the deque divide by
zero, the zero-byte pq/smap writes and the smap freed-pointer after a failed grow, and the
build_toml_format wild read of a non-string key. IR: every program with an enum gains one init
call per variant.

**Feeds and limits later phases.**
- `print(d)` / `to_json` of a dict or list holding an Option or Result still writes the cell's
  address as a number (`{"a":70368744450632}`): `json_stringify_value` has no arm for a sum. The
  JSON encoding (payload / null for an Option, `{"Ok": x}` or similar for a Result) is a
  user-facing format decision, left to the owner.
- Results of string-returning builtins (`build_toml_format`, `fmt_format`, and most string
  builtins) are not on `_wb6_is_fresh_alloc`, so compiled code keeps one string per call; both
  now allocate on every path and could be added.
- A @repr(C) struct of two fields whose first is 0 or 1 (or three fields ending in 0x4F50) probes
  as a Result/Option and now prints as one (it printed `<struct>`); the same residual the probe
  already documents for `else` and `?`.
- `nova_struct_to_str` (unchanged here) never drops the per-field strings `elem_to_str` makes;
  `nova_sum_to_str` follows it.

### 8.74 Tags on by default: the flip (roadmap 1.8) (Phase 1, 2026-12-14)

**Found by** roadmap 1.8 itself, plus two problems the flip exposed on the way: the compiler, once
built with tags on, rejected `_hetreturn_test` (E1001 "expected int, found string" in `classify`)
and ran out of time on `resultx`; and the slowdown gate measured `list_push_1m` at 1.60x the
tags-off instructions.

**Cause.**
- The gates: the compiler emitted tags only with `NOVA_EMIT_TAGS=1` and the runtime defaulted to
  `NOVA_TAGS_ACTIVE 0`. `nova link`/`nova run` built `nova_runtime.c` with no flag, so a program
  compiled one way was linked with a runtime built the other way whenever the environment said
  something else (the new `c01_tags_default_golden` shows the mixed pairs fail: 3 checks either way).
- The miscompile: the infer pass's `field_set` rule looked up the field's type through the
  receiver register's inferred type only. For a receiver whose declaration is known but whose
  register is inferred `any` (a `st: TiState` parameter whose callers pass a shared value, a list
  element), it found nothing and stored the value unconverted, while the read side reads the field
  by its declared type. With tags on a `true` stored raw was read back through `nova_rt_to_bool`
  as the tag of 0 (false); that is TiState's `ti_ret_open`, hence the rejected program. A shared
  int went into an int field still tagged. The same gap is a bug with tags off too: an int written
  to a float field was stored as raw bits (read back 1.5e-323) and a bool written to an `any`
  field stayed a bare 1 (printed `1`).
- The slowdown: `nova_rt_list_append_itag` (every int push to a list once tags are on) looked the
  list's address up twice, then called `nova_rt_list_append`, which looked it up a third time and
  ran a retain on the raw int (another lookup of the int as a possible address).

**Fix.**
- `nova_emit_tags_active()` is true unless `NOVA_EMIT_TAGS` starts with "0"; the runtime defaults
  to `NOVA_TAGS_ACTIVE 1` and `-DNOVA_TAGS_ACTIVE=0` builds the off runtime. Tags off stays a
  supported mode until 1.9 (both modes reconverge).
- The toolchain matches the runtime to the mode: `nova_rt_mode_cflags()` adds `-DNOVA_TAGS_ACTIVE=0`
  to every runtime compile and link when tags are off, and `nova_rt_obj_path()` keeps the off
  object apart (`nova_runtime_tags0.o`) so the two modes never share a cached runtime object.
- `field_set` takes the field's declared type from the IR builder first (the builder already puts
  it in the instruction's type, CORE_GAP 0.8, from the same declaration that picked the slot), and
  falls back to the receiver register's type only when the builder had none.
- `nova_rt_list_append_itag` does one address lookup and stores a raw int into a kind-1 list as a
  plain word, with no retain; the grow-and-store code is shared with `nova_rt_list_append`
  (`nova_list_store_word`), which keeps its retain.
- Tooling that meant "off" by leaving the variable unset now says `NOVA_EMIT_TAGS=0` and builds
  the runtime with `-DNOVA_TAGS_ACTIVE=0`: nova_sweep (gate off/on are explicit =0/=1),
  nova_fuzz, check_cache_key (the dynamic flag is now `NOVA_EMIT_TAGS=0`, plus a negative control
  that fails if that build matches the default), check_ir_attrs and check_wasm_symbols (modes
  "tags off" = -D0, "tags on" = default), run_kat_dir, run_correctness, posix_full_suite.sh
  (derives the runtime flag from `NOVA_EMIT_TAGS`), _c01_egress_oracles.ps1. CI: the Linux
  regression matrix gains a `tagsoff` lane; the toolchain step runs `c01_tags_default_golden`
  through `nova run` in both modes; the slowdown gate builds its base compiler in tags-off mode
  (both sides) so a base runtime of either default never pairs with tagged code.
- Seeds: the four `nova_compiler_{linux,linux_arm64,macos,macos_x64}.ll` are regenerated from the
  fixpoint compiler (tags on); triples and datalayouts are unchanged, the bodies are identical, and
  the linux seed is byte-identical to the fixpoint IR.

**Decisions taken (owner preference: ordinary calls made and recorded).**
- "Off" is any value starting with "0" (so `0`, `00`, `0 `), everything else (unset, `1`, `yes`)
  is on. `NOVA_EMIT_TAGS=1` keeps working.
- nova_fuzz's separate "gate-on" class is gone: with tags on by default a tags-on difference is a
  plain finding. The summary counts findings by tag mode.
- Bootstrap from the pre-flip compiler: gen4 must be built with `NOVA_EMIT_TAGS=1` (the old
  compiler emits tags only when asked) and linked with the new default runtime.

**Evidence.**
- New `c01_field_set_declared_golden` (6 checks). Old build (rc_e95 + rt70): 2 fail tags off, 5
  fail tags on. Pre-fix flip build: 2 fail off, 5 fail on. New: 6/6 off and on, -O0 and -O2, with
  and without NOVA_NO_FULLRC, and under ASAN (gcc runtime) tags on.
- New `c01_tags_default_golden` (8 checks): passes with defaults and with explicit off; each mixed
  pair fails (tagged program + off runtime, untagged program + on runtime); `nova run` with the old
  compiler fails in both settings, with the new one passes in both.
- Fixpoint, tags on (gen4 by rc_e95 with NOVA_EMIT_TAGS=1, gen5/gen6 env unset):
  89c88643f8c91794. CI-exact seed bootstrap (clang -O2, seed -> gen4 -> gen5 -> gen6): reconverged,
  gen4 == gen5 (the seed is already the fixpoint). Fixpoint, explicit off (NOVA_EMIT_TAGS=0 +
  -DNOVA_TAGS_ACTIVE=0 everywhere): 38cc82614fb99525, and gen4 == gen5 there (the compiler's own
  tags-off IR is unchanged).
- Whole POSIX suite, 3576 programs: 3576/3576 with defaults in both memory modes, and 3576/3576 with explicit off (`NOVA_EMIT_TAGS=0`, runtime `-DNOVA_TAGS_ACTIVE=0`). Before the `field_set` fix the tags-on-built compiler failed 2 (`_hetreturn_test` rejected, `resultx` timed out) in all three runs.
- Prism KATs: 134/134 with defaults in both memory modes and 134/134 with explicit off. All 72 c01 goldens: 72/72 with defaults in both memory modes and with
  explicit off.
- check_ir_attrs: 0 problems; check_wasm_symbols: PASS both modes; check_builtin_kinds: PASS;
  check_cache_key: PASS (including the new teeth control).
- Sweep, quick tier plus every program with a field write or a C-01 mention plus the six programs
  that were blocking or failing (173): tags on 134 same, 1 fixed (the new golden), 38 skipped (33 fail to compile on both builds: negative-type tests and old compiler sources; 5 need sqlite or C files and are in the next sweep); tags off 138 same, 33 fail the same, 2 changed: the new golden (two wrong lines now right) and `_f31_scalar_det`, which prints its elapsed time. ORM/SQLite sweep (174, `--cc` with sqlite):
  tags on 162 same, 1 fixed, 4 skipped, 7 "both wrong"; tags off 163-164 same, 2 fail the same, 8-9 changed. Every changed or both-wrong program was checked by hand: six need a MySQL or PostgreSQL server and die on `unwrap` with a stack trace whose addresses differ run to run (identical once the addresses are masked), `_orm_probe2` dies the same way on purpose, `_kat_orm_batch` prints a timing, `_f31_scalar_det` prints a timing.
- `_forge_readiness`, `_exf_forge`, `forge_2sat_test`, `forge_omap_test` (listed as "must be fixed
  before the flip"): same output tags on and off, and same as the old build.

**Effect on speed, memory and safety.** Instruction counts (valgrind, the CI slowdown gate's
measure), old build tags off vs new default (tags on), default memory mode; NOVA_NO_FULLRC=1 gives
the same ratios:

| bench | old (off) | new (on) | ratio |
| --- | --- | --- | --- |
| dict_set_100k | 277,560,201 | 241,518,237 | 0.870 |
| fib_recursive | 192,570,134 | 192,578,443 | 1.000 |
| float_array_sum | 1,481,923,467 | 1,481,922,533 | 1.000 |
| list_push_1m | 263,413,048 | 239,919,657 | 0.911 (1.604 before the append fix) |
| matmul_64 | 202,759,987 | 203,383,464 | 1.003 |
| string_concat_10k | 106,816,442 | 106,816,716 | 1.000 |

Wall clock, best of 5 (ms, old off / new on): dyn 166/115, bench_dict 14/14, bench_list_ops 14/15, bench_string 14/14, bench_typed_ir 14/14, bench_track8 24/24, dict_set_100k 35/35, fib_recursive 24/24, float_array_sum 85/76, list_push_1m 24/25, matmul_64 24/25, string_concat_10k 36/37 (whole-process times, so the 1 ms steps are noise; every checksum matches). Memory: `_hof_bench` (tools/sweep_heavy.txt) passes 6 GB within about 6 s in every build, old tags off included, so its growth is not from tags; `_sched_rr_test` and `_sched_hrrn_test` now compile in 27 MB and run in 0.1 s in every build, so the heavy list is out of date. Safety: a shared
int is now exact in every uniform slot by default; the address sniffers remain (1.9).

**Feeds and limits later phases.** 1.9 can now remove the sniffers from typed paths: the default
build no longer relies on them for ints. Tags off stays supported (CI lane `tagsoff`) until 1.9
decides its fate. Not changed here, for the lead: `C01_GAP2_UNTAG_PASS.md` line 3 still describes
the gates as off; the committed `gen3_test.exe` is a tags-off-era compiler, so pairing it with the
new runtime default needs `-DNOVA_TAGS_ACTIVE=0`; `bench/bench_gate.py`, `bench/instr_gate.py` and
`bench/gate_selftest.py` build the runtime in its default mode and so assume `NOVA_EMIT_TAGS` is
unset (true in CI).

### 8.72 A bare unit variant is its value; compiler-generated names cannot meet user names (Phase 1, 2026-12-14)

**Found by** the nullary task. Reproduced with the e95 build (rc_e95 + rt70), tags off and on alike
(a checker and lowering bug, not a representation one):

- `enum Box  Empty  Full(n: int)`, `fn rd(b)` matching `Empty` / `Full(n)`: `rd(Empty)`,
  `let e = Empty; rd(e)`, `rd(mk(true))` where `mk` does `return Empty`, and the `Empty` of
  `[Empty, Full(1)]` all found no arm ("unmatched match" warning, fall-through value);
  `print(Empty)` and `print(none)` printed `0`. Only `Empty()` / `none()` worked.
- In a typed position the bare name was rejected with the wrong type: `return Empty` in a
  `-> Box` function, `rdt(Empty)` with `rdt(x: Box)`, `Empty == Empty()`, `Holder(Empty, "t")`,
  `let o: Option<int> = none` were all E1001 "found () -> Box" (11 such errors in the golden).
- A payload variant named bare as a function, `[1, 2].map(Full)` or `let mk = Full; mk(7)`,
  type-checked (it is the constructor function) and then SEGFAULTED: the name lowered to 0 and
  the call went through it.
- Any struct plus a user function named `one`, `out` or `r` (likewise `d`, `rows`, `e`, `name`
  for the other derived helpers, `b`/`val` with @builder): false E1001 inside
  `<S>__from_dict_list` / `<S>__builder` (20 errors in the golden), e.g.
  `expected (string) -> string, found List<any> (in function 'Pt__from_dict_list')`.

**Cause.** Two, one per part.

1. A bare identifier is typed by `ti_lookup` and lowered by `ir_lower_expr`'s `ident` case. For a
   variant name `ti_lookup` returns the constructor's scheme, `() -> Box` for a unit variant, and
   nothing in the lowering knew a constructor name: it is not a local, function (`ir_fnames`),
   module variable or const, so it fell through to `slot_load` of a slot nothing wrote -- the
   value 0. §8.63 had made a bare unit variant mean the variant in a PATTERN; value position never
   got the same rule.
2. The derived struct helpers (`expand_derives`: `__from_json`, `__from_json_safe`,
   `__from_dict`, `__from_dict_list`, `__to_json`, `__field_get`; and @builder's helpers) are
   ordinary AST fed through the normal pipeline, and they bound ordinary names. In NOVA an
   assignment to a name visible in an outer scope rebinds it, so `one = <S>__from_dict(r)` in a
   program with `fn one() -> int` assigned to the user's function and failed unification. The
   @memo wrapper (`__mc`, `__memo_v`, `__memo_r`), the @test runner (`__t_pass`, ...), the timed
   `receive` desugaring (`__recv_m`) and the multi-assign temporaries (`_ma<line>_<i>`) used
   names a program can also write.

**Fix.**

1. One rule in two halves that must agree. Type checker: `ti_unit_ctor_value` (called on every
   `ident` read) gives a name that is a unit-variant constructor declared at the program's top
   level (`ti_variant_enum`, bound in scope frame 0 to a zero-parameter function), or the builtin
   `none` not shadowed by any binding (`ti_binding_frame` = -1), the type of the constructor's
   RESULT instead of the function type. A local, parameter or user function of the same name keeps
   its own type. IR: `ir_ctor_ref_kind` (a name that is not a local, function, module variable or
   const; 1 = unit variant or `none`, 2 = payload variant) and `ir_ctor_ref_expr`, which rewrites
   the bare name to the AST its explicit form gives: `Empty` -> `Empty()`, and `Full` ->
   `fn(_$p0) Full(_$p0)` (an ordinary lambda, so map/filter/sort_by and a stored function value all
   take it; constructors are in `ir_sdefs`, so the lambda captures nothing).
   `ir_expr_struct_type` gives the bare unit name its call's struct type, so `let e = Empty` types
   the slot as the enum. Decision (the lead's): a bare unit-variant name in value position IS that
   value everywhere, in both tag modes, as Rust/Swift/Kotlin and §8.63's patterns; a payload
   variant named bare stays the constructor function.
2. `_hyg_name(base) = "_$" + base`, the single place a compiler-generated binding name is made.
   `$` is not an identifier character (the lexer reads `[A-Za-z_][A-Za-z0-9_]*`), so no user
   binding, function, module variable or const can equal one; LLVM accepts `$` in a plain local
   name (`%slot._$out`). Applied to every name the derived helpers bind (locals, parameters, loop
   and match binders, lambda parameters), @builder, @memo, the @test runner, the timed-receive and
   multi-assign desugarings, and the payload-constructor lambda above. Chosen over a reserved
   prefix (`__x`): a prefix is still writable, so it narrows the clash instead of removing it. Two
   names stay as they are on purpose because they are part of the language, not hidden helpers:
   `self` (a first parameter named `self` is the method receiver; as a parameter it is a fresh
   binding and cannot clash) and @ensures' `result` (the postcondition refers to it by name).

**Evidence.**
- Golden `test_programs/c01_nullary_golden.nova` (+ fixture module `c01_nullary_fixture.nova`
  for a variant declared in an imported module): 38 checks -- bare unit variant as let, argument,
  list element, untyped and typed return, typed parameter, `==`, dict value, struct field
  (positional and literal), generic `Nothing` (annotated and not), bare `none` (plain, annotated,
  matched), payload variant as a function value and as map's argument, a closure returning
  `Empty`, an imported module's `Off`; the same inside a function; and user functions named
  `one out r d rows b val name e` beside derived `__from_dict_list`, `__from_json`, @builder and
  @memo, plus a multi-assign. Old build (rc_e95 + rt70): does not compile, 31 errors (11 bare
  variant, 20 helper names), tags off and on. New: `attempted=38 expected=38`, exit 0, tags off
  and on, clang -O0 and -O2, and NOVA_NO_FULLRC=1 in both modes.
- The untyped-only probe on the old build ran to wrong output: six "nomatch", `print(e)` and
  `print(none)` gave `0`, and `map(Full)` segfaulted; on the new build it matches the explicit
  forms in both modes.
- Negative rows (correctness/ with `.errre`, also listed in `_neg_type_tests.ps1`):
  `nullary_int_slot` (`let n: int = Empty` -> "expected int, found Box"), `nullary_int_param`,
  `nullary_none_int` (an int parameter given bare `none` -> "found ?T | unit"), and
  `nullary_payload_value` (`let b: Box = Full` -> "found (int) -> Box"). The first three fail on
  the old build (its message named the constructor function); all four pass on the new one.
- All 71 `c01_*_golden` programs, tags off and on: 70 pass with attempted == expected;
  `c01_hot_call_golden` needs the hot-reload plugins the CI harness builds and fails the same way
  without them on any build.
- Fixpoint: RECONVERGED 1532c285d2cf05ab.
- Sweep (quick tier, `--grep '(?m)^enum |none\b|__from_dict'`, attempted 315 = expected 315,
  gate-off run): gate off 294 SAMEOUT, 15 FAILSAME, 3 OFF-CHANGED (elapsed_ms timings in
  _f31_scalar_det, _kat_ini_parse_audit, _kat_properties_audit), 3 EXIT (the new golden and its
  fixture, and _prism_dom_patch_tree, a module the old build rejected for `prism_gap(none)` and
  which now compiles; its importer _prism_dom_patch_html prints the same in both builds and both
  modes); tags on 291 SAMEOUT, 22 SKIP (base-rejected or needing sqlite), 2 BOTHWRONG (timing).
  ORM/SQLite sweep (`forge_db|forge_orm|sqlite`, -lsqlite3, 171 programs): 160 SAMEOUT, 2
  FAILSAME, 8 OFF-CHANGED all explained (backtrace addresses of programs that fail the same way
  on both builds without a database server; _kat_orm_batch identical when its .db is fresh), 1
  EXIT (the new golden); tags on 160 SAMEOUT, 8 BOTHWRONG (the same address-only programs).
  Correctness suite (tags off): attempted 91 of 91, PASS 84, XFAIL 7, FAIL 0. The
  `_neg_type_tests.ps1` rows (49, checked on Linux by their fragments): all still rejected.

**Effect on speed, memory and safety.** A bare unit variant compiles to exactly the code of
`Empty()` (one constructor call), so no cost against the explicit form; a bare payload variant
costs one capture-free closure record per use site, as `fn(a) Full(a)` would. Hygienic names
change only slot names in the IR; no instruction changes. Safety: a value that used to be a
silent 0 (a wrong-arm match, or a call through 0 that crashed) is now the right value, and a typed
slot that cannot hold it gets an error naming the real type.

**Feeds and limits later phases.**
- Any later compiler-generated AST that binds a name must use `_hyg_name`; a plain or `__`
  name reintroduces this class.
- Not fixed (found while testing, separate causes): a BUILTIN function named bare as a value,
  `map([1, 2], str)`, segfaults in both modes (the same fall-through to 0, for builtins, which
  have no `__fnref_` trampoline); derived helpers still CALL builtins by name (`str`, `map`,
  `push`, `contains`, `type_name`, `float`, `parse_int_safe`, `json_stringify`, `print`, `join`),
  so a user function shadowing one of those still changes a helper (only ok/err/is_ok/unwrap/
  unwrap_err are gated); `let Empty = 5` inside a function assigns to the top-level constructor
  (E1001, unchanged from the old build); `print` of an enum value prints `<struct>`.

### 8.73 Imported generic functions instantiate at every module-qualified call; positional scalar enum payloads are typed (Phase 1, 2026-12-15)

**Found by** §8.70, which listed both as open; reproduced with the e96 build (rc_e96 + rt71), tags
off and on alike (checker and parser, so both modes compile the same accepted program):

- `import advmod2` with `fn<T> ab_id(x: T) -> T` and `fn<T> ab_one(x: T) -> ABox<T>`:
  `advmod2.ab_id("x")` then `advmod2.ab_id(4) + 1` is a false `expected string, found int`; the
  same for `advmod2.ab_one(41).v + 1` after a string call, for `gm.pick(none(), "z")` after
  `gm.pick(some(3), 4)` with `fn <T> pick(o: Option<T>, d: T) -> T`, and for a generic enum
  (`gm.gi_root(gm.gi_one("n"), "")` after an int call). The same calls WITHOUT the module name
  (`ab_id("x")`, `ab_id(4)`) were already fine (finding #4). A module imported twice
  (`import gm2` and `import gm2 as g`) failed only through the second name.
- `enum Job  Ready(int)  Named(string)`: `Ready("s")`, `match j  Named(s) => s + 1` and a
  `Rate(r) => r` arm in a `-> string` function were all accepted (the payload was `any`); 86
  such payloads exist (78 `string`, 8 `int`) in 17 forge modules and `_adtty`.
- std/core/result_ext.nova and std/core/validate.nova documented the first as a limit (their
  claim that bare imported calls also fail was stale since finding #4).

**Cause.**

1. The import scan registers an imported function twice: under its bare name, as a scheme that
   quantifies its generic variables (finding #4), and under `alias.name` in `ti_modules`, as the
   RAW function type. The module-call rule (`mod.f(...)`) then did
   `ti_instantiate(ti_generalize(raw))` at each call. Generalizing at the call site subtracts the
   free variables of the environment, and `ti_scope_fv` collects every variable of every scheme
   body in scope, quantified or not, so the bare name's scheme (whose body holds the very same
   variables) put all of them "in scope": nothing was quantified, the instantiation was the
   identity, and the first `mod.f(...)` bound T for the program. A second import of the same
   module redefines the bare name with new variables, which is why `gm2.f` worked and `g.f` did
   not in the two-import case.
2. `parse_enum_decl` gave a positional payload item the type `any` unless it had type arguments
   or named a generic of the enum (§8.70 left scalar names out on purpose, to keep its IR
   unchanged).

**Fix.** (`nova_compiler.nova`, comments tagged C-01 §8.73.)

- The import scan builds ONE scheme per imported function (generalized when it has generic
  names, mono otherwise) and stores it under both names: `ti_define(name, scheme)` and
  `ti_modules[alias][name] = scheme`. The module-call rule instantiates that scheme directly,
  so each `mod.f(...)` gets fresh variables, exactly like a bare call. Named arguments,
  variadics and default-padding on that path are unchanged (they read the instantiated type).
- A positional enum payload item that is a scalar type name (`int`, `float`, `string`, `bool`:
  the four `ir_type_of_field_decl` reads as typed fields; new helper `_is_scalar_type_name`) has
  that type, like `name: int`. The field name stays the word, so values print as before
  (`Ready { int: 5 }`). Same-file and imported enums take it from the same parser, and the
  checker (constructor, binders, nested patterns) and the IR (field types, struct bitmaps, typed
  reads) already handled typed named payloads.
- std/core/result_ext.nova and validate.nova: the header that documented the limit now says
  imported generics instantiate per call (bare and module-qualified).

Decisions taken (owner preference: ordinary decisions made here and reported):
- Only the four scalar names are typed. A bare struct name (`Full(Box)`) and sized names
  (`u16`, `i32`, `byte`) stay `any`: the IR reads only the four scalars as typed fields, and no
  positional payload in the corpus uses the others.
- result_ext / validate keep their bare `Result`/`Option` parameters and `any` defaults: they
  are an existing API that accepts a default of another kind than the payload; tightening them
  to `Result<T, E>` / `default: T` is an API change, not part of this fix.
- `ti_scope_fv` still counts a scheme's quantified variables as free. With every imported
  function now instantiated from its scheme, no path unifies a scheme body directly, so the
  over-count only makes generalization conservative; changing it would touch every
  generalization in the checker and was not needed here.

**Evidence.**
- Golden `test_programs/c01_genimport_golden.nova` (24 checks) with fixture
  `test_programs/_c01_genimport_mod.nova`: module-qualified calls of `fn <T> gi_id`, a generic
  struct returner and unboxer, a generic enum builder and reader, `Option<T>`/`T` and
  `Result<T, E>` parameters, each at two or three types and through both the full module name
  and an alias; positional `int`/`float`/`string`/`bool`/two-item payloads same-file and
  imported, read in typed functions, through an untyped parameter, from a list and a dict,
  printed, JSON-serialized and compared. Old build: fails to compile (19 false errors), tags
  off and on. New build: `attempted=24 expected=24`, exit 0, tags off and on, -O0 and -O2, and
  NOVA_NO_FULLRC=1 in both modes.
- Negative tests (must fail to compile; all rejected by the new build at the offending line):
  `_negty_genimport_payload_arg` (`Ready("s")`), `_payload_binder`, `_payload_float`,
  `_imported_payload` (an imported enum's int payload given a string) — all four ACCEPTED by
  the old build — and `_qual_ret`, `_qual_box`, `_qual_mixed`, `_qual_tree` (real mismatches
  through a module-qualified generic call; the old build rejected them only because the first
  call happened to pin the same type).
- Adversarial pass (/tmp/work/h_genimport/adv: 12 positive and 11 negative shapes, plus 3 that
  exposed pre-existing limits, listed below): positive —
  named arguments and a defaulted parameter on a qualified generic call at two types, a
  variadic `T...` qualified call at two types, qualified calls inside plain, generic and lambda
  bodies, duplicate positional field names (`Two(int, int)`, `Mix(string, int, string)`),
  payloads built from untyped parameters and from `list<any>` elements, a generic enum with a
  scalar payload beside `Val(T)`, nested `Some(Ready(n))` patterns, an int literal into a
  `float` payload (converted, as for float fields), equality, dict and list round trips,
  closures over payload readers: every one prints the same old and new where the old build
  compiled it, and the same tags off and on. Negative — named-arg and variadic mismatches, a
  qualified result into a `string` parameter, `gm.gi_id(1) + gm.gi_id("s")`, an imported
  payload binder misused, `Two(1, "s")`, a payload binder returned at the wrong type,
  `Code("x")` in a generic enum, `let b: GiBox<int> = gm.gi_box("s")`, a qualified generic
  result into a typed `let`, `Rate("1.5")`: all rejected (five of them accepted by the old
  build). `Done(b) => b + 1` is accepted in both builds, as `b + 1` is for any bool.
- Compile census, tags on, old vs new, home with forge and prism in lib: every test program
  with an `import` or an `enum` line (3048): 2997 byte-identical IR, 30 fail to compile with
  both builds (same errors), 0 changed from accepted to rejected or back, and 21 with different
  IR — exactly the 21 programs whose import closure reaches a positional scalar payload
  (`_adtty`, 12 forge `_kat_*`, `_exf_forge_pwgen`, `forge_cassandra_kat`, 7 forge_obs tests).
  Their diffs are the payload reads and constructor stores (no tag/untag on an int payload,
  `int_to_str` in place of `any_to_str`, a non-escaping variant now SROA'd to the stack) and
  the field-type registration (`int` for `any`, no pointer bitmap for an int-only variant).
- The 17 forge modules with scalar payloads (three of which no test imports) were also compiled
  with NOVA_CHECK_IMPORTS=1 (body checking): the same errors old and new (pre-existing
  unknown-identifier noise in forge_obs and forge_cassandra), so body checking found no payload
  of the wrong kind.
- Fixpoint: RECONVERGED on 2f2b544a1e2c90d2.
- Sweep `--grep '(?m)^enum |^import _c01_genimport_mod|_negty_genimport|_kat_result_ext'` plus
  the 32 programs of the import-closure list (178 programs, attempted=expected=178): tags on
  SAMEOUT 154, SKIP 23 (negatives, and the golden the old build cannot compile), 1 NOISE
  (`_f31_scalar_det`, prints elapsed ms; IR byte-identical old vs new in both modes). Gate off:
  OFF-SAMEOUT 154/155, FAILSAME 18, and the only differences are the new files: the four
  payload negatives EXIT (the old build accepted them) and the golden EXIT (the old build cannot
  compile it); `_f31_scalar_det` OFF-CHANGED in one mode (timing).
  ORM/SQLite sweep `--grep '(?m)forge_db|forge_orm|sqlite'`, sqlite3 linked (174 programs,
  attempted=expected=174): tags on SAMEOUT 163, BOTHWRONG 7, FIXED 1 (`_f31_scalar_det`,
  timing), SKIP 3; gate off OFF-CHANGED 7 = `_bdiag _copybench _kat_orm_batch _mydiag _myzero
  _nulldrop _orm_probe2` (the same 7 as §8.67: timings and .db state), whose IR is
  byte-identical old vs new in both modes, and EXIT 1 (the golden).
- The 33 programs of the import-closure list plus `_kat_result_ext`, new build: all exit 0
  with no FAIL line, tags off and on, the same output in both modes.
- Prism KATs: 134 of 134 passed, tags off and on, in both memory modes.

**Effect on speed, memory and safety.** The import fix is checker-only: no IR change in the
census except through payloads. Typed payloads: a payload read is a typed field read and a
constructor stores the raw scalar, so with tags on the tag/untag pair at each construction and
read is gone, and a variant that does not escape can be kept on the stack. A micro-benchmark
(`/tmp/work/h_genimport/adv/bench_payload.nova`, 4M iterations of build-and-match over `Tick(int)`/`Rate(float)`/
`Note(string)`, -O2, tags on): 300 ms old, 85 ms new, same output. The perf programs (dyn and
the five benches) use no enum and no import: their IR is byte-identical old vs new, and
/tmp/work/perf/run.sh gives the same times (dyn 115 ms, bench_dict/list_ops/string/typed_ir
14 ms, bench_track8 24 ms, best of 5) and outputs for both. Tags off, the micro-benchmark is
465 ms old, 98 ms new. Safety: payload kinds are now checked
at construction and at every binder, and module-qualified generic calls are checked per call
instead of being pinned by the first one (which rejected correct programs and, for a second
call at a compatible type, inferred from the wrong instance).

**Feeds and limits later phases.**
- A module-qualified constructor (`gm.GiBox(1)`, `gm.GiCount(3)`) is `module 'gm' has no
  exported function` (pre-existing; the bare `GiBox(1)` works).
- A same-file function with the name of an imported one compiles and then fails at link
  (`invalid redefinition of function 'am_plain'`); the L11 check covers two modules only.
- `let f = fn(v) Box(v)` is monomorphic: `f(1)` then `f("w")` is a type error (a let-bound
  lambda is not generalized; same-file and imported alike).
- `let o: Option<J> = some(Ready(9))` then `match o  Some(Ready(n)) => ...  _ => ...` is a
  false E1000 "non-exhaustive nested match" (the wildcard arm is not counted); the same match
  on an unannotated option is accepted. Pre-existing, found here, not changed.
- result_ext / validate / result / opt could now offer typed signatures
  (`fn <T, E> r_unwrap_or(r: Result<T, E>, d: T) -> T`); that is an API decision.

### 8.75 Result/Option boxes made by a call are released (Phase 1, 2026-12-15)

**Found by** the correctness rows `try_loop_memory` and `result_rebind_memory` (xfail since they
were written, `.memlimit` 320 MiB): `s = s + step(i)?` and `let r = step(i)` in a 10M loop held
462 MB at exit, one 46-byte box per call.

**Cause.** A Result/Option box made by ok/err/some/none (nova_sum_pack: a non-hashed 2-slot struct,
3 slots with the §8.71 Option marker, count 1) and handed back by a user fn was never dropped by
compiled code, in either memory mode. The FULLRC slot pass and the Wave-B #6 temp pass only knew
fresh strings and the §8.69 handles; NO_FULLRC dropped nothing. So `f()?`, a rebound `let r = f()`,
`f() else d`, `unwrap(f())`, `is_ok(f())` and `match f()` each kept one live object per evaluation.

**Fix** (nova_compiler.nova; the runtime is unchanged).
- What is a fresh box: `_wb6_is_result_box_alloc` (ok, err, some, none, parse_int_safe,
  parse_float_safe, decode_utf8) and user fns proven to return one on every path
  (`@fresh_result@`): `_rb_return_needs` accepts a fn whose every `return` hands back a call result
  used nowhere else (or `?`'s error value whose operand is such a call), listing its non-builtin
  callees; a least fixpoint in `compile_ir_core_named` admits a fn once all of them are admitted
  (a recursive fn never is: only a missed release).
- Release points in the IR: `?` emits `result_release inner` at the start of its Ok block; a match
  statement and a match expression with an Ok/Err/Some/None pattern (`ir_pattern_is_sum`) emit
  `result_release subject` at their exit block. The op emits nothing unless the box was proven
  droppable.
- The proof, `ire_mark_result_box_drops`, runs per function in BOTH memory modes. A box is
  released only when every use of it is a reader: `?` (try_unwrap_value, wrap_error_ctx),
  field_get (match tag/payload), result_release, or a reader builtin (is_ok/is_err/is_some/
  is_none, unwrap, unwrap_err, unwrap_or, result_tag). Then: a temp read by one `?`/match is
  dropped at its result_release (`@resv@`); a temp read once by a reader call is dropped after the
  call (`@tmpv@`, the Wave-B #6 site); a slot all of whose stores are box defs stored nowhere else
  and whose loads are only read is dropped on rebind (the FULLRC slot drop). A box that is copied,
  stored twice, passed to any other call, returned, captured or put in a field or list is never
  released. Releasing a box frees its header only (nova_rc_free never walks a non-hashed struct's
  slots), so a payload is never freed by it.
- Not moved into containers: a box pushed into a list or dict keeps its extra count (it still
  leaks, as before), because a list holding a box's ONLY count is unsound today (below).
- Pre-existing hole fixed on the way (FULLRC slot pass): a runtime call returning a string or
  `any` that is not proven fresh may hand back an argument (str_zfill/str_truncate return their
  input when there is nothing to do, unwrap_or its default, dict_get a borrowed element). Its
  result now aliases the slot of every argument, like the index_get/field_get borrow; when one
  result aliases two slots, neither is dropped. Before, `let s = "abc"+str(i); let t =
  str_zfill(s, 2); if i == 0 keep = t` printed `abc3` (s's rebind freed keep's string).

**tools/check_builtin_kinds.py check 5** (extended). For `_wb6_is_result_box_alloc` it proves from
the runtime source that every return of EVERY definition (each #ifdef variant; c_defs keeps them
all) is a fresh box: nova_sum_pack/nova_result_pack, a function already proven (least fixpoint), a
ternary or cast of those, 0/NULL, or a local variable every assignment of which is fresh (not a
parameter, no &v, no ++/compound). At least one return must allocate. Failures: NOBODY, NOTBOX,
READONLY (declared readonly/readnone in the emitter), UNLISTED (a nova_rt_ function proven to return
only fresh boxes but not listed). Negative controls: listing result_map instead of decode_utf8
fails NOTBOX + UNLISTED decode_utf8; dropping parse_int_safe fails UNLISTED. PASS (1312
registrations).

**Fresh-string builtins: NOT added (blocked by a pre-existing FULLRC hole).** The same proof, with
nova_fat_str_create and nova_heap_alloc(..., NOVA_MEM_RAW) as base allocators, proves 74 string
builtins fresh on every path of every #ifdef variant (trim, upper, lower, join, chr, char_at, repeat,
read_file, json_stringify, ...; the list and the checker variant are kept in the helper's scratch
as fresh_str.txt and check_builtin_kinds.with_strings.py). Listing them in `_wb6_is_fresh_alloc` is
sound for the strings themselves, but it broke `_kat_crossmod_bool` under FULLRC (tags on and off):
std/text/anagram's an_sort_key pushes `chr(...)` into a list and insertion-sorts it with
`let key = chars[i]` ... `chars[j + 1] = chars[j]` ... `chars[j + 1] = key`. Once chr's string is
dropped after the push, the list holds its only count; `chars[j + 1] = chars[j]` (list_set: inc
new, dec old) frees the string `key` still names, and `listen` sorts to `llst`. The hole is older
than this section: the base build already prints `llst` when the pushed value is `char_at(s, i) +
""` (a concat, which is already on the fresh list), and `ys[0] <-> ys[3]` through a held `q =
ys[0]` on a list of `"p" + str(i)` loses p0. The root fix is to count a slot bound to a container
element (retain on bind, drop on rebind and scope exit) or to stop list_set from freeing an element
a slot may name; it touches every `let x = xs[i]`, so it is its own RED item. Until it lands, every
name added to the fresh list widens it, so none was added. The same hole is why boxes are not moved
into containers (keep_swap in the golden fails with the move).

**Evidence.**
- Golden `c01_result_release_golden.nova` (EXPECTED_CHECKS=23): 6 LEAK checks (live_count over
  500 rounds: `f()?`, rebound `let r = f()`, else/unwrap/is_ok/match on a call, a box relayed
  through a second fn, `parse_int_safe(s)?`, Option `?`) and 17 KEEP/value checks that hold
  payloads, aliases (`alias = r`), result_map pass-through, boxes passed to a fn that keeps them,
  boxes in struct fields and lists, the err payload through `?`, two `?` on one slot, a slot read
  by match and again after it, a call result in a lambda, and a string returned as-is by str_zfill.
  Old build (rc_e96 + rt71_on, tags on): 7 FAIL (kept 501, 501, 2000, 501, 501, 334 objects;
  `abc3` for `abc0`), attempted=23. New: 23/23 PASS for tags on/off x -O0/-O2 x FULLRC/NO_FULLRC
  (8 runs). ASAN (gcc runtime + program): 0 reports in both memory modes. Negative control: a
  hand-inserted drop of the aliased slot in keep_alias makes the golden abort.
- Correctness rows try_loop_memory and result_rebind_memory flipped xfail -> pass in MANIFEST.txt;
  the full correctness suite: attempted 93 of 93, PASS 86, FAIL 0, XFAIL 7, XPASS 0 in all four
  of tags on/off x FULLRC/NO_FULLRC.
- Peak RSS / time (10M iterations, -O2, best of 3), old -> new, both memory modes:
  try_loop_memory 462.6 MB 0.36 s -> 11.1 MB 0.34 s; result_rebind_memory 462.5 MB 0.36 s ->
  11.1 MB 0.35 s. Output identical.
- perf/run.sh (private copy): dyn 115/115 ms, bench_dict 14/14, bench_list_ops 14/14,
  bench_string 14/14, bench_typed_ir 14/14 (re-run, noise), bench_track8 24/24; outputs identical
  except bench_track8's own elapsed_ms line.
- Match expression probe (100 iterations): `let x = match step(i)` kept 100 boxes on the old
  build, 0 now; `if let Ok(v) = step(i)` 0; a match on a slot keeps only the last box.
- Sweeps: three construct sweeps (s1-s3) and the ORM sweep: every change is the new golden, timing lines or stack-trace addresses.
- Fixpoint: `RECONVERGED on e5398215546570dc` (gen5 built by gen4 with the new drops applied to
  the compiler itself).

**Decisions made.** (0) Fresh-string list held back and box move into containers left out, for the
hole above: a correctness regression in existing stdlib code outweighs the leak it would fix. (1) Boxes are released in BOTH memory modes, including NOVA_NO_FULLRC=1, which
otherwise drops nothing: the rows must pass in both modes, and the box proof needs no ownership
of anything but the box (its release never touches a payload), so it carries none of the risk the
FULLRC string drops do. (2) The box list is a checked name list rather than a registration flag, the same shape as
§8.69, so the checker proves each name from the runtime body.

**Effect on speed, memory and safety.** Memory: one box (46 B) per evaluation no longer leaks:
460 MB -> 11 MB on the rows. Speed: no change measured (one drop call per released box, on the
paths that already read it). Safety: a box is released only when every use reads it; the payload
is never released by it; ASAN clean; the pass-through alias hole above is closed.

**Feeds and limits later phases.**
- Payloads are still never owned by a box (nova_sum_pack does not take a count), so a fresh string
  payload made only for the box (`ok("x" + str(i))`) still leaks after the box is released. That
  needs the box to own its payload (count on pack, dec on free) and every reader to borrow.
- `?` on the error path when wrap_error_ctx makes a NEW box (context added) leaks the original.
- Not released: a returned match (`match f()` as the fn's value), match arms that leave by
  break/continue/return (they skip the exit block), recursive fns (never @fresh_result@), `catch`
  slots, boxes passed through result_map/map_err/and_then/or_else (pass-through by design).

**Follow-up fix (2026-12-21, found by the combined whole-suite run).** The alias rule above made every
runtime call returning a string or `any` alias its arguments' slots; `len_any` and `channel_recv`
return `any`, so `let n = len(d)` and `let w = receive(c)` pinned d and c and FULLRC stopped dropping a
rebound dict, channel or struct (leak_baseline_test, _struct_field_leak_test, _move6_insert_leak_test).
`_rb_call_may_return_arg`: a call whose registered result is int/bool or raw double, or a receive
(it returns the data taken out, never the endpoint), aliases nothing. Lesson recorded in the helper
brief: every helper now runs the whole POSIX suite before reporting.

### 8.76 A slot bound to a container element holds a count when a release can reach it (Phase 1, 2026-12-21)

**Found by** §8.75 ("Fresh-string builtins: NOT added"): listing chr's string as fresh broke
`_kat_crossmod_bool` under FULLRC, and the base build already printed `llst` for std/text/anagram's
an_sort_key when the pushed value was `char_at(s, i) + ""`; a swap through a held `q = ys[0]` on a
list of `"p" + str(i)` lost p0.

**Cause.** Under FULLRC a container can hold an element's ONLY count: a fresh string pushed or stored
into it is moved in (Wave-B #6 part 3). A local bound to that element (`let key = chars[i]`, `let q =
ys[0]`, `for y in ys`, a match binding of a field, `let v = pick(ys)?`, `let q = first(ys)`) held an
uncounted borrow. Anything that released the container's count while the local was live freed the
string the local still named: list_set over it (`chars[j + 1] = chars[j]`: inc new, dec old), a swap
through a held value, dict_set over it, remove / list_remove_at / dict_delete, a field write over a
held field value, a call to a user fn that did one of these (`clobber(xs)`), a borrowed argument
whose container the callee overwrote (`f(xs, xs[0])`). A struct literal or field write from an
element MOVEd the borrow into the struct (it was not a load, so not SHARED), and the struct's drop
freed the container's element (`Person(xs[0], k)` printed "p0,,,J0"). The old build fails 17 of the
27 golden checks (wrong text read from freed memory, reused by later allocations).

**Fix.** (nova_compiler.nova `ire_mark_elem_slots` and helpers, runtime `nova_rt_rc_rebind`.)
- *Candidates.* A slot is a candidate when a store into it may be a borrow (`_eh_may_borrow`: an
  element / field / payload read, a closure or by-name call, a call not proven to return a fresh
  allocation, a fresh box or a scalar), or a load of a candidate; a non-scalar parameter is one when a caller may pass it a
  borrow (below).
- *Counted only where needed.* A candidate is COUNTED when one of its variables (the slot, and the
  registers stored into it or loaded from it: the IR forwards a store to later uses) is live right
  after an instruction that may release a count (`_eh_release_reach`, one backward liveness pass per
  function). Releases are fail-closed (`_eh_inst_releases`): an element or field write (not a write of
  a declared int/float/bool field or a proven int list), a closure or by-name call, a user fn not
  proven `@relfree@`, a runtime call not on the proven release-free list, an unknown op. A store that
  drops a slot's old value (a FULLRC-owned or a counted slot) reaches a candidate only through its
  OWNER CHAIN (`_eh_owner_chains`: `cell = row[1]`, `row = grid[0]` -> {row, grid}; "*" when a link is
  a call result): while each link keeps its count the object keeps one too. A read loop (`for s in
  xs`, `let v = d[k]`, `klen(xs[i])` with klen releasing nothing) counts nothing.
- *Counting.* A counted slot's every store calls `nova_rt_rc_rebind(old, new, keep)` (inc new, then
  release old; a self-store does nothing), every return releases it, and a counted parameter takes a
  count at entry. `@elemk@` (a value that may leave the frame uncounted: returned, a box payload, a
  closure capture, a struct field, an argument a call may keep) makes the release keep a last count:
  a leak at worst, never a dangling value. A module-local `alwaysinline` front
  (`nova_rc_rebind_inl`) skips the no-op rebinds (0 -> 0 at a return, the same value again): 110M of
  347M calls when the compiler compiles itself.
- *No guard at the call.* A parameter a caller may pass a borrow to (`@bp@`, `_eh_mark_borrow_params`:
  a least fixpoint over direct calls; every parameter of a function with callers that are not all
  visible: a closure or function-pointer target, @export/@cdecl, address-taken, no direct caller,
  or any function once a by-name call exists) is a candidate in the callee, which sees its own
  releases and counts it only when one can reach it.
- *`@relfree@`* (compile_ir_core_named): a user fn whose own instructions release nothing and whose
  user callees are all `@relfree@` (greatest fixpoint) is no release point for its callers.
- *Release-free runtime calls* (`_eh_rt_release_free_names`, 148 names): proven from the runtime
  source by **tools/check_builtin_kinds.py check 6**: a least fixpoint over every function and
  function-like macro; a function releases when it is a release primitive (nova_rc_dec,
  nova_rc_free, the drops), decrements NOVA_RC_COUNT itself, names a function that releases (called
  or passed as a callback), makes a call the proof cannot follow (a function pointer, i.e. a
  closure; an external not on EXTERNAL_OK), or has a body whose braces do not balance within it
  (#if branches; never trusted). One audited exception, `exit` (never returns). Negative controls:
  listing dict_set / list_map / an unknown name, or adding an `nova_rc_dec(s)` to trim's body, each
  fails the check.
- *SHARE, not MOVE* (`@bv@`): make_struct and field_set take a count of a value that may be a borrow.
- *Then, with the hole closed (the two §8.75 left out):* the 74 string builtins §8.75 proved fresh
  are listed (`_wb6_is_fresh_string`, check 5b proves each and fails on an unlisted fresh string
  builtin; negative controls: listing str_zfill gives NOTFRESHSTR, dropping bin gives UNLISTED), and
  a fresh Result/Option box moves into a list or dict (Wave-B #6 part 3 now takes `_rb_is_box_call`
  results as owned temps).

**Evidence.**
- Golden `c01_elemhole_golden.nova` (EXPECTED_CHECKS=27): an_sort_key twice, swap through a held
  value and through `first(ys)`, dict_set over a held value, remove, dict_delete then return, for-each
  overwrite, `?` payload held and through a box, alias returned, parameter rebound, struct literal and
  field write from an element, a released row, a release inside a callee, a callee that releases
  nothing, a borrowed argument the callee overwrites, list_remove_at, a field write over a held
  field, the container slot rebound, boxes moved into a list then swapped, a counted owner slot
  rebound under a held cell, and 2 leak checks with their values (a held element rebound 500 times,
  a returned counted slot; no allocation inside the loop, so they hold in both memory modes). Old build (rc_e100 + rt71_on): 17 FAIL,
  attempted=27. New: 27/27 for tags on/off x -O0/-O2 x FULLRC/NO_FULLRC (8 runs). ASAN (gcc runtime
  + program): 0 reports, both memory modes.
- `_kat_crossmod_bool` (std/text/anagram through forge_anagram) passes with the fresh-string list,
  tags on/off x FULLRC/NO_FULLRC.
- FULLRC-only leak probes (not in the suite, since NO_FULLRC drops nothing by design): boxes pushed
  into a list rebound 2000 times, 4201 -> 601 objects kept; a held dict value replaced 500 times,
  2 -> 3 kept (no per-round leak either way); the other shapes keep what the base keeps (a slot with
  both fresh and borrowed stores, a list made per round and walked, a struct per round), and the
  value total matches NO_FULLRC (21069), which the base's does not (18572).
- Codegen on typed and read paths: perf/run.sh's six programs and the eh_bench probe (foreach over
  strings, indexed reads, `klen(xs[i])`, dict reads, an int foreach) compile to IR identical to the
  base's except one declare and the inline front; outputs identical (bench_track8 differs only in
  its own elapsed_ms line). Times equal within noise.
- Every c01_ golden, tags on and off (final compiler): 160 runs, 2 failed, both c01_hot_call_golden,
  which needs the suite harness's plugins and fails the same way on the base.
- Sweep 1 (quick tier + every program with an element copy at i +/- 1, a swap, remove /
  list_remove_at / dict_delete, a box pushed, insertion/bubble/anagram/swap): attempted 213 of
  213; gate off FULLRC 206 OFF-SAMEOUT, 4 OFF-CHANGED, 3 FAILSAME; NO_FULLRC 207 / 3 / 3; tags on
  205 SAMEOUT, 1 FIXED (this golden), 1 BOTHWRONG, 1 BOTHWRONG-WORSE-NOISE, 5 SKIP. Every
  OFF-CHANGED explained: this golden (the fix, tags off was wrong too), _f31_scalar_det and
  _kat_csv_parse_audit (elapsed_ms lines only; the base varies between its own runs),
  hot_reload_test (needs the harness's plugins). Sweep 2 (forge_db / forge_orm / sqlite, linked
  with -lsqlite3): attempted 177 of 177; gate off FULLRC 166 / 9 / 2, NO_FULLRC 168 / 7 / 2; tags on
  167 SAMEOUT, 1 FIXED, 7 BOTHWRONG (no MySQL/Postgres server), 2 SKIP; every OFF-CHANGED re-run
  base vs new from a clean database: only stack-trace addresses of the same connection failure
  (_bdiag, _copybench, _mydiag, _myzero, _nulldrop, _orm_probe2) or timing (_kat_orm_batch).
- Prism KATs (run_kat_dir.py, final compiler, the runtime source): 134 of 134 passed tags on
  FULLRC, tags on NO_FULLRC and tags off.
- KATs that call a now-fresh string builtin or import anagram, tags off with forge in lib: attempted
  64, 62 pass, 2 do not compile on the base either (_kat_json_pretty: `repr`; _kat_pdf_gen:
  forge_pdf names).
- tools/check_builtin_kinds.py PASS (checks 5b and 6 above), check_ir_attrs 0 problems,
  check_wasm_symbols PASS.
- Whole POSIX suite (fresh worktree of the commit, final compiler, tags on, normal memory mode):
  `=== POSIX FULL SUITE: 3576 PASS, 0 FAIL (of 3576) ===`.
- Fixpoint: `RECONVERGED on 4a319259b89ab59f` (gen5 built by gen4 with the counting applied to
  the compiler itself).

**Effect on speed, memory and safety.** Safety: a slot bound to a container element can no longer
be freed under it by a release in its own frame or a callee; ASAN clean. Speed: nothing on typed
and read paths (identical IR; perf/run.sh dyn 116/116 ms, bench_dict 15/15, bench_list_ops 15/15,
bench_string 15/12, bench_typed_ir 15/15, bench_track8 25/25, outputs identical). The compiler compiling itself (dict-heavy, untyped `match` bindings
across dict writes and non-relfree calls) is the worst case: 28,070 rebind sites, ~200M rebind
calls per self-compile, +8% (FULLRC) to +10% (NO_FULLRC) wall time, median of 3 interleaved runs on
a shared machine (25.6 -> 27.7 s, 22.9 -> 25.3 s); the analysis itself is ~0.9 s of that; peak RSS
6.0 -> 6.3 GB. Memory elsewhere: fresh strings and boxes that were kept are now released.

**Decisions made.** (1) Count only where a release can reach a live borrow, not on every bind:
counting every bind cost 2-2.5x on string read loops (eh_bench). (2) The callee counts a parameter,
not the caller around each call: guards cost 112M calls per self-compile; with `@bp@` the callee's
own liveness decides. (3) A fiber switch is not a release by the parked task (for_iter_init draining
a channel parks): another task releasing a container this frame borrows from is a race between
tasks, unsafe at N>1 carriers whatever this frame holds; wait_all is still not listed. (4) A counted
value that may have left the frame uncounted keeps its last count (leak over use-after-free).

**Feeds and limits later phases.**
- Residual cost on dynamic code (the compiler): most counted slots there are match bindings of a call
  result (`match ir_infer_one(...) IrInst(op, ...)`) live across a dict write. Two precise rules
  would remove most: a call result's chain through its arguments for fns proven to return a fresh
  value or one of their arguments, and a kind rule (a dict write cannot release a list or struct
  chain; needs field declared kinds for `any`-typed field reads).
- A borrow held only in a register (never stored in a slot) and live across a release is not
  covered (`f(xs[0], g(xs))` with g overwriting xs[0]); rare in practice.
- Another task mutating a shared container while this one is parked is not covered (see decision 3).
- A slot with both fresh and borrowed stores counts its fresh values too, so they still leak as in
  the base (`s = "m" + str(r)` then `s = base[k]`).

### 8.77 Builtins are function values; generated code always reaches the builtin; a program's own fn of a builtin's name is called (Phase 1, 2026-12-21)

**Found by** the builtinval task (the open items §8.72 recorded). Reproduced with the base build
(rc_e100 + rt71), tags off and on alike (a lowering and naming bug, not a representation one):

- A builtin named bare as a value -- `map([1, 2], str)`, `let f = len; f("abc")`,
  `apply(upper, "x")`, `filter(rs, is_ok)`, `sort_by(xs, len)` -- type-checked as the function and
  then SEGFAULTED: the name fell through `ir_lower_expr`'s `ident` case to `slot_load` of a slot
  nothing wrote, the value 0, and the call went through it. The same happened to `input()`
  (registered, never lowered) and to a registered builtin with no runtime function whose special
  lowering did not apply (`fields(x)` with no static struct type).
- Code the compiler writes called builtins by their plain names: the derived `__show`, `__to_json`,
  `__from_json`, `__from_json_safe`, `__from_dict`, `__from_dict_list`, `__field_get`, @memo,
  @ensures, `requires`, the @test runner, @deprecated, @log, the comprehension, set/dict literal,
  `?.`, `else`, destructuring and `receive` desugarings, and a few IR rewrites. A program's own
  `fn str`, `map`, `join`, `contains`, `type_name`, `float`, `json_stringify`, `parse_int_safe`,
  `push`, `flatten`, ... was called instead (`"{p}"` printed `U`, a list comprehension returned
  `[]`), or the helper failed to type-check (`fn type_name(p: P)` made every `P__from_dict` E1001).
  Only ok/err/is_ok/unwrap/unwrap_err were guarded, by not generating the Result helpers at all.
- The other direction: a program's own function with a builtin's name was not called where a
  builtin special form, a parser alias or the builtin's result kind took the call first:
  `fn type_of(x: int)` (folded to "int"), `fn is_int(x: int) -> string` (folded, and its result
  read as a raw int: printed an address), `fn error(msg)` (lowered as the function-error form:
  printed 0), `fn select(a, b)` (lowered as a channel select: segfault), `fn str(p: P)` with a
  struct argument (re-routed to `P__show`), `fn strip(s)` and a one-argument `fn min(xs)` /
  `fn max(xs)` (rewritten by the parser to trim / list_min / list_max before any name was known;
  this also made forge's own validation rule constructors `fn min(n: int)` / `fn max(n: int)`
  unreachable inside forge.nova).
- Enum, Option and Result values inside JSON (`print({"k": Red})`, `json_stringify(none)`,
  `json_stringify([Red, Circle(1)])`, a `Color` field's `to_json`) printed the value's ADDRESS
  (`{"k":70368744181464}`); an empty record printed an address too. Plain `print` of an enum value
  already printed by name after §8.71 (checked: unit, payload, nested, in a list, Option/Result,
  through `any`).
- `let Empty = 5` inside a function, with `Empty` a variant: an unrelated E1001
  (`expected Shape, found int`).

**Cause.** One naming rule was missing, in four places.

1. Value position: §8.72 taught the `ident` case constructor names (`ir_ctor_ref_kind`); builtin
   names had no case, and builtins have no `__fnref_` trampoline.
2. Generated code is ordinary AST resolved by ordinary name lookup, so a call it writes means
   whatever the program binds under that name. §8.72's `_hyg_name` fixed the names generated code
   BINDS; the names it CALLS had no equivalent.
3. `ir_lower_expr`'s `call` case tries every builtin special form (`move`, `type_of`, `is_*`,
   `cfg`, `fn_ptr`, the element-HOF fast path, `str`/`print`/`json_stringify` of a struct, `fields`,
   `type_name`, `field_types`, `field_names`, `asm`, `field_get`, `error`, `select`,
   `select_timeout`) by the callee's name before it asks whether the program binds that name.
   `parse_call_args` rewrote the aliases `strip`, `reversed`, one-argument `min`/`max` while
   parsing. `ir_seed_builtin_abi` recorded result and parameter kinds (`@bret@`, `@bpint@`) under
   the builtin's own name when it has no runtime function, so they applied to a program function
   of that name.
4. `json_stringify_value` (runtime) had no case for a Result/Option cell, a unit variant (a record
   with no fields that is a variant) or an empty record, so they reached the integer tail.

**Fix.** One rule: a name means the builtin exactly when nothing in the program binds it; code the
compiler writes always means the builtin.

1. Builtins as values. Type checker: a builtin named bare has its registered type (it already
   did); `builtin_value_refusal` names the few that cannot be values, each a compile error E1019
   with the reason -- the raw-memory builtins (`_is_unsafe_builtin`: a value could be called
   outside `unsafe`), `cfg`/`fn_ptr` (literal arguments), `from_json`/`from_json_safe`/`form_as`
   (result type from the annotation at the call), `fields`/`field_get` (resolved from the
   argument's struct type), `select_timeout` (any number of channels) and `error` (sets the error
   of the function it is written in). IR: `ir_builtin_value_arity` (registered with a function
   type, not bound by a local) and `ir_eta_lambda`, which rewrites the name to
   `fn(_$p0, ..) $name(_$p0, ..)` -- the §8.72 payload-constructor lambda, now shared
   (`ir_ctor_ref_expr` calls it). `print` and `move` are ordinary fixed-arity builtins and are
   values too. `ir_stop_unlowered_builtin`: a call that would go through the slot of a registered
   builtin with no runtime function is E1019 instead of a crash; `input` lowers to read_line.
2. Generated code. `_bi_call(name, ..)` builds a call whose callee is `_bi_ref(name)` =
   `"$" + name` (`$` is not an identifier character, as for `_hyg_name`), and `_bi_of` reads it
   back. Every generated call listed above uses it (about 90 sites). The type checker reads a
   marked call as the plain call when nothing in scope binds the name, else checks it against the
   builtin's registration (`ti_infer_builtin_call`); the IR lowers it as the builtin, looking the
   marked name (never matching) up in the program's own tables (`_ukey`: fns, defaults, externs,
   structs, locals); `collect_free_vars_inner` never captures it; `fmt_rp_expr` prints the source
   name; comptime (`ce_eval_call`) evaluates the builtin. The ok/err/is_ok/unwrap/unwrap_err
   gates in `expand_derives` are gone: the Result helpers are now generated for every struct.
3. Program functions with builtin names. `ir_name_is_user_bound` (the program's fn, struct, local
   or module variable); when it holds for an unmarked callee, `_bspec` is "" and no builtin
   special form applies. The type checker's variadic `select` typing applies only to the builtin.
   The call aliases moved from the parser to `_resolve_call_aliases`, run first in
   `parse_program` on the file's statements: a call alias is rewritten unless the file defines a
   top-level fn of that name (`_call_alias` is the one table). `ir_seed_builtin_abi` records no
   kinds under a builtin name that has no runtime function. `filter_captures` no longer captures
   a registered builtin that no local binds: a builtin with no runtime function called inside a
   closure (`[field_get(r, nm) for nm in names]` in forge_orm) was captured as a variable -- a
   slot nothing wrote -- which made the name a local inside the closure, so the new rule read the
   call as a program binding (the first ORM sweep caught it: the ORM KATs returned 0 rows).
4. Runtime `json_stringify_value`: Some(x) is x and None is null (an optional field, as most JSON
   APIs); Ok(x) is `{"Ok":x}` and Err(e) is `{"Err":e}` (distinguishable); a unit variant is its
   name as a string (serde's default for unit variants); a record with no fields is `{}`.
5. `let <constructor name> = ..`: E1020 "'Empty' is a constructor of enum 'Shape'; a variable
   cannot take its name" (`ti_ctor_name_kind`). Decision: reject. In a pattern the name always
   tests the constructor (§8.63) and a bare read of it is the constructor's value (§8.72), so a
   local of that name could never be matched or read as itself; letting it shadow would make the
   same name mean two things inside one function. Reversible: lifting the error later breaks no
   program.

Decisions taken here (ordinary, reversible): the JSON shapes in 4; E1020 in 5; the E1019 list in 1;
a program's top-level fn blocks a call alias only within its own file (an imported module's
`fn min(n)` does not change `min(xs)` in the importer, as before).

**Evidence.**
- Golden `test_programs/c01_builtinval_golden.nova`, 30 checks: builtins as values (`map str`,
  `let f = len`, `apply(upper)`, `twice(str)`, `map len`, `filter is_ok`, `let h = max`,
  `sort_by len`, `map type_name`, `map str` of structs, `map sqrt`, a closure passing `abs`,
  `let m = move`); `field_get` / `type_name` called inside a comprehension and a lambda; program
  fns `type_of`, `is_int`, `select`, `error`, `strip`, `reversed`, `min`
  (and builtin `max([..])` beside them); enum/Option/Result in str and JSON. Old build: does not
  compile (E1001: the one-argument `fn min` call was rewritten to list_min); without those three
  rows it segfaults on the first check. New: `attempted=30 expected=30`, exit 0.
- Golden `test_programs/c01_builtinval_shadow_golden.nova`, 13 checks: a program defining `str
  join map filter flatten contains push type_name float json_stringify dict_from_pairs
  parse_int_safe ok err is_ok is_err unwrap unwrap_err unwrap_or`, with derived __show, __to_json
  (with a list-of-struct field), __from_json, __from_json_safe, __from_dict, __from_dict_list,
  `else` fallback, list/filtered/nested/dict comprehensions and @memo. Old build: does not compile
  (4 errors: `P__from_json_safe`, `Row__from_dict`, `Row__from_dict_list` not generated). New:
  `attempted=13 expected=13`, exit 0.
- Both goldens: tags off and on, clang -O0 and -O2, and NOVA_NO_FULLRC=1 in both modes: all pass.
- Negative rows (correctness/ with `.errre`, also in `_neg_type_tests.ps1`):
  `builtinval_fields_value` (E1019), `builtinval_unsafe_value` (E1019), `ctor_local_name` (E1020)
  fail on the old build (it compiled the first two and segfaulted; E1001 for the third) and pass
  on the new; `builtinval_wrong_arg` (`let f = upper; f(5)`, E1001 expected string, found int) and
  `builtinval_hof_mismatch` (`use_fn(upper, 5)`, E1001) guard the builtin value's type and pass on
  both.
- All 78 `c01_*_golden` programs, tags off and on: 77 pass with attempted == expected, no FAIL line and exit 0;
  `c01_hot_call_golden` needs the hot-reload plugins the CI harness builds (fails the same without
  them on any build).
- Fixpoint: RECONVERGED 7acab7b019daeb44 (tags on, bootstrapped from rc_e100).
- check_ir_attrs 0 problems; check_wasm_symbols PASS; check_builtin_kinds PASS.
- Sweep (quick tier, base rc_e100 + rt71, `--grep` for programs that define a fn named like a
  builtin, pass a bare builtin as an argument, call `strip`/`reversed`, or json_stringify a sum
  value; attempted 299 = expected 299, gate-off run): gate off 274 OFF-SAMEOUT, 21 FAILSAME,
  2 EXIT (the two new goldens, which the base build cannot compile), 2 OFF-CHANGED explained
  (`_f31_scalar_det` elapsed_ms; `hot_reload_test` backtrace addresses, it needs the CI plugins
  and fails the same on both builds); tags on 272 SAMEOUT, 25 SKIP, 2 BOTHWRONG (the same two).
  ORM/SQLite sweep (`forge_db|forge_orm|sqlite`, -lsqlite3, 178 programs): gate off 166
  OFF-SAMEOUT, 2 FAILSAME, 2 EXIT (the goldens), 8 OFF-CHANGED all identical once addresses and
  timings are masked and each runs on a fresh database (`_bdiag _copybench _f31_scalar_det
  _kat_orm_batch _mydiag _myzero _nulldrop _orm_probe2`); tags on 167 SAMEOUT, 7 BOTHWRONG
  (the same address/timing programs), 4 SKIP. (The first ORM sweep, before the
  `filter_captures` fix, had 23 OFF-CHANGED: the ORM KATs' predicate queries returned 0 rows.)
- KATs that touch json_stringify / to_json (10, tags off, forge home): 9 pass, `_kat_json_pretty`
  fails to compile on both builds (`repr` is not a builtin). Prism KATs (`run_kat_dir.py`, tags
  off): 134 of 134 passed, normal and NOVA_NO_FULLRC=1.
- Whole POSIX suite (tags on, normal memory mode, this compiler, fresh worktree of the commit):
  `POSIX FULL SUITE: 3576 PASS, 0 FAIL (of 3576)`.

**Effect on speed, memory and safety.** Programs that bind none of the names: the marked call is
lowered exactly as the plain one, so their IR is unchanged: of 250 sampled test programs compiled by
the base and the new compiler, 183 give byte-identical LLVM IR, 65 fail to compile on both (they
need forge in NOVA_HOME), and the 2 that differ (`_setops_test`, `_it_partition_test`) differ only
in their `flatten` calls (3 and 1) -- a desugared spread/comprehension that called the imported std/core/collect
`flatten` now calls the builtin, the fix itself; their output is the same. A builtin named as a
value costs one capture-free closure record per use site, as `fn(x) str(x)` would. Safety: a call
through 0 (segfault) is now a working call or a compile error with a reason; generated helpers can
no longer be redirected by a program's names; JSON never prints a heap address for a sum value.

**Feeds and limits later phases.**
- Any later compiler-generated CALL of a builtin must use `_bi_call` (and any generated binding
  `_hyg_name`); a plain name reintroduces this class.
- A builtin special form added to `ir_lower_expr`'s call case must test `_bspec`, not `fn_name`.
- Not fixed (found, separate): function-type annotations (`f: fn(int) -> string`, `(int) ->
  string`) do not parse -- only a bare `fn` (= any) -- so "a builtin value where `(int) -> string`
  is expected" is checked through inference (`use_fn(upper, 5)` is rejected), not an annotation;
  `map` / `filter` type their callback loosely, so `map([1, 2], upper)` is accepted for a builtin
  value exactly as for `fn(s) upper(s)`; a program that imports forge and calls `min(3)` (the
  validation rule) still gets list_min(3) (aliases are per file; forge's own calls are now right);
  a program fn named `trim`/`reverse`/`list_min` still receives the alias calls (`strip(s)` calls
  the program's `trim`); the codes E1019 and E1020 are new here and should be checked against other batches by
  the lead; a marked call (`$contains`) whose first argument has a struct type with a program
  method of that name still dispatches to the method through `ir_method_dispatch` (left as is: it
  is the language's call-to-method rule, not a name clash).

### 8.78 Module-qualified constructors; one namespace for functions across modules; let-bound lambdas generalize; a catch-all ends the nested-match check (Phase 1, 2026-12-21)

**Found by** §8.73 (listed as open there, all present before it); reproduced with the e100 build
(rc_e100 + rt71), tags off and on alike (parser and checker, so both modes reject or compile the
same program):

1. `gm.McPt(3, 4)` (a struct or enum variant reached through the module name) is
   `error[E1000]: module 'gm' has no exported function 'McPt'`; a qualified pattern
   `gm.McRect(w, h) =>` is a parse error (`expected '=>' in match arm but found '.'`), and so is
   a struct literal `gm.McPt { x: 5, y: 6 }`. NOVA_LANGUAGE_FEATURES.md §7 trap 11 documented
   the qualified call as a limit.
2. `import _c01_modctor_base as mb` plus a same-file `fn mcb_show(n: int)` (a name the module
   also defines) compiles, then clang fails with `invalid redefinition of function 'mcb_show'`.
   The same for a module's `_private` function and for two modules defining one name. Three
   existing programs hit it (`_kat_lfu_cache`, `_kat_query_builder`, `_kat_state_machine`: the
   forge "thin wrapper" modules redefine the std function they import as
   `fn lfu_new(c) return lfu_new(c)`); none is in the regression list, and all three already
   failed at link.
3. `let f = fn(v) Box(v)` then `f(1)` and `f("w")`: `expected int, found string`; a let-bound
   lambda was monomorphic, unlike a nested `fn`.
4. `let o: Option<Job> = some(Ready(9))`, `match o  Some(Ready(n)) => ...  _ => ...`:
   `E1000 non-exhaustive nested match: 'Some' is only matched with Ready(...)`, although `_`
   covers everything.

**Cause.**

1. Constructors of an imported type are only reachable by their bare name. The module-call rule
   (`mod.f(...)`) looks the member up in the module's exported functions, and a constructor is
   not one; `parse_pattern` and the struct-literal rule of `parse_expr` accept only a plain
   identifier as the constructor name.
2. Every NOVA function is one LLVM symbol named after it, whichever file defines it (module
   functions are not mangled). The checker's duplicate-definition check sees the main file and
   its direct imports' public functions only, so a clash with a transitive import, a `_private`
   function or between two modules reached the linker.
3. `ti_infer_stmt` bound every `let` with `ti_mono(rhs)`; only `fn` declarations were
   generalized.
4. `ti_check_nested_exhaustive` built its outer-ctor -> inner-ctor table from the ctor arms
   only and never looked at a wildcard or binder arm, so a catch-all after `Some(Ready(n))`
   still left `Some(Wait)` "uncovered".

**Fix.** (`nova_compiler.nova`, comments tagged C-01 §8.78.)

- New pass `resolve_module_ctors` (with `McCtx` and `_mc_*` helpers) right after a file is
  parsed, in `compile_ir_core_named`, `compile_module_ir` (each imported module's own
  qualified uses), `nova_check_file`, the LSP inference and diagnostics paths, and the
  `NOVA_CHECK_IMPORTS` body check. For each import it reads the constructors the module
  declares at top level (structs not starting with `_`, and every enum variant), through the
  per-compilation parse cache, and rewrites `alias.Ctor(...)` (method-call shape) to the call
  `Ctor(...)`, `alias.Unit` (member) to the identifier, and the qualified `pat_ctor` /
  `struct_init` names (which the parser now keeps as `"alias.Ctor"`) to the bare name. Every
  later pass (inference, move check, IR, capture/escape analysis) already handles the bare
  constructor of an imported type, so the qualified form is typed and lowered exactly like it.
  The parser accepts `alias.Ctor(...)` / `alias.Unit` in patterns and `alias.Type { ... }` for
  an upper-case member of a plain name.
  Errors (E1002, in the usual diagnostic shape through the new `fmt_diag`, which
  `ti_error_full` and `ti_warn_full` now also format through instead of two copies of it): the
  qualified name also names a type declared in this file, or two imported modules declare it
  (type names share ONE namespace, so the qualifier cannot keep them apart and the compiler
  says so instead of picking one); a qualified pattern or struct literal naming no constructor
  of the module or a name that is not an import. A qualified CALL or member that names no
  constructor keeps its existing path (exported function, or its existing E1000).
- `ir_register_fn_origin` (new field `IrBuilder.ir_fn_origin`): every function definition, of
  the main file and of every imported module in compile order, registers `file:line`; a second
  definition stops the compile with `error[E1012]: function 'f' is defined twice: at A:n and at
  B:m` and a help line. E1012 is the existing "duplicate function definition" code.
- `ti_count_writes` (new field `TiState.ti_let_writes`, set per function body) counts the writes
  of each name, nested blocks and nested functions included. `let f = <lambda literal>` is
  generalized (`ti_solve`, then `ti_generalize(ti_zonk(rhs))`) when f is written exactly once in
  the function, has no annotation, and the lambda's body made no "open" operation: a field read
  an index, or a call of a method several types define, whose operand was still an unresolved
  type variable (new counter `TiState.ti_open_ops`, bumped in the `member`, `index` and
  ambiguous `method_call` rules). Such a use constrains
  nothing, so quantifying would let `g(5)` through `let g = fn(v) v.x` (a segfault at run time);
  the lambda stays monomorphic there and its first call fixes the type, as before.
- `ti_check_nested_exhaustive` returns at once when an arm is `_` or a binder that is not a
  variant name (a guarded catch-all counts, as a guarded ctor arm already does there).

Decisions taken (owner preference: ordinary decisions made here and reported):
- **Same name in this file and an import is a compile error, not shadowing.** Python lets a
  later `def` shadow a `from m import *` name and Rust lets a local item shadow a glob import,
  but both keep `m.f` meaning the module's f through separate symbols. NOVA has one flat symbol
  space: shadowing would need per-module mangling of every function, and `mod.f` would silently
  stop meaning the module's f (the forge wrappers above would become infinite recursion). Go
  and Rust (for an explicit `use m::f` plus a local `fn f`) reject the clash, and an error is
  the reversible choice: a later move to shadowing accepts every program accepted now, the
  reverse would not. The message names both places. This is user-visible but matches what the
  linker already did (no program that linked before is rejected now: module functions, generic
  ones included, were always emitted, so every clash was already a link error; checked with an
  unused generic module function too).
- **A qualified constructor whose name another type also has is an error, not a pick.** Type
  names are one namespace (a bare `McPt` is one symbol program-wide), so `gm.McPt` while this
  file or another import declares `McPt` would claim a distinction the program cannot keep.
- **No `Type.Variant` syntax.** NOVA variants are bare names (no test or doc uses
  `Shape.Circle(...)`), so the qualified forms are `mod.Variant` / `mod.Struct`.
- **Value restriction by write count, not by syntax.** NOVA `let` variables can be reassigned;
  a lambda assigned once is a value and is generalized, one written again stays monomorphic
  (`let f = fn(v) v` then `f = fn(v) v + 1` must not check `f("s")` against a fresh instance).
- **Top-level script lambdas stay monomorphic.** Statements outside any function have no write
  count, so the rule does not fire there; that only keeps the old behaviour.

**Evidence.**
- Golden `test_programs/c01_modctor_golden.nova` (27 checks) with fixtures
  `_c01_modctor_mod.nova` (a generic struct, a struct, an enum with float/int-pair/string/unit
  variants, a generic recursive enum, and functions that build and match another module's
  variants through its name) and `_c01_modctor_base.nova`: qualified calls, unit variants,
  struct literals, the full module name, qualified patterns (also nested, inside `Some(...)`,
  through an untyped parameter), equality with the bare form, printing, dict and lambda uses;
  let-bound lambdas at two or three types (identity, two params, a qualified generic ctor),
  with a capture, and a field-reading lambda kept monomorphic; nested matches with `_` and a
  binder arm. Old build: fails to compile (the fixture's qualified patterns are a parse error;
  each item separately: E1000 "no exported function", E1001 for the second lambda call, E1000
  false non-exhaustive, link error for the clash), tags off and on. New build:
  `attempted=27 expected=27`, exit 0, tags on and off at -O0 and -O2, and NOVA_NO_FULLRC=1.
- Negative tests (14, `_negty_modctor_*`, in `_neg_type_tests.ps1`): a qualified ctor with a
  wrong argument, a qualified pattern binder misused, a qualified generic field misused, an
  ambiguous qualified name (two modules), a clash with a same-file type, an unknown qualified
  pattern, a function clash with a module's public and with a transitive module's private
  function (E1012), and four soundness guards for the lambda rule (a parameter tied to a
  captured variable, a generalized instance misused, a reassigned lambda, a field-reading
  lambda and an ambiguous-method lambda called with an int) plus a nested match with no
  catch-all that must still fail. New build rejects all 14 with the expected message; the whole
  `_neg_type_tests` list attempted=59 rejected=59 (old: 51; the 8 it misses are the
  new-feature negatives, which it cannot compile at all or which fail only at link). The six
  lambda/nested guards are also rejected by the old build (negative controls: the old
  soundness is kept).
- Adversarial probes (/tmp/work/h_modctor/adv): `fn(v) v.x`, `v[0]`, `v["k"]` and
  `v.area()` (a method two types define) lambdas called at a second type are rejected as before
  (the first version of this fix accepted them; `v.x` then segfaulted, which is what added
  `ti_open_ops`); `v + 1`, `v * 2.0`, `v.upper()`, `v(1)`
  and `[x * 2 for x in v]` lambdas are rejected at a wrong second type; `str(v) + "!"` at four
  types runs. `len(v)` and `v.contains(...)` lambdas accept any argument, exactly as `len(5)` and
  `contains(5, "a")` written directly do.
- All 80 `c01_*` goldens, tags on and off (160 runs): 158 pass; the two misses are
  `c01_hot_call_golden` both modes, which needs the `_hot_*` plugin shared objects the harness
  builds (the old build fails it the same way here).
- Fixpoint: RECONVERGED on ff01797e3c994002 (`reconverge_mode.sh ... on`, seeded by rc_e100).
- Sweep `--grep '(?m)^\s*let \w+ = fn\s*\(|^\s*Some\(\w+\(|\b[a-z_]\w*\.[A-Z]\w*\(|^import _|modctor|genimport'`
  (let-bound lambdas, nested `Some(Ctor(`, qualified upper-case members, local module
  fixtures; 171 programs, attempted=expected=171): tags on SAMEOUT 146, SKIP 25 (negatives and
  the new files the old build cannot compile). Gate off (both memory modes): SAME 148,
  FAILSAME 13, and the only differences are the new files: 8 negatives FAILDIFF (the old build
  rejects them for another reason: the fixture does not parse, or it reaches the linker) and
  EXIT for the golden and the `_c01_modctor_mod` fixture (the old build cannot parse them).
  ORM/SQLite sweep `--grep '(?m)forge_db|forge_orm|sqlite'`, sqlite3 linked (177 programs,
  attempted=expected=177): tags on SAMEOUT 174, SKIP 3; gate off SAME 174, FAILSAME 2, EXIT 1
  (the golden).
- Compile census, tags on, home with forge and prism in lib: (a) every test program up to
  `_simpson_test` in name order (2572), old (rc_e98) against this fix before its last two
  checker refinements: 2456 compile with both to byte-identical IR, 112 fail with both, 1 newly
  compiles (the `_c01_modctor_mod` fixture), 3 newly rejected: `_kat_lfu_cache`,
  `_kat_query_builder`, `_kat_state_machine`, E1012 where the old build's IR failed at link
  (`invalid redefinition`; none is in the regression list). (b) the remaining 921 programs that
  import a module or write a qualified upper-case member, final build: 920 compile, 1 fails
  with the same error as the old build (`_xm_exhaustive_neg`, an intended negative). The last
  refinements only make generalization fall back to the old monomorphic rule, so they cannot
  add a rejection the old build did not have.
- Prism KATs (run_kat_dir): 134 of 134 passed, and 134 of 134 with NOVA_NO_FULLRC=1.
- Whole POSIX suite (tags on, normal memory mode, this compiler, fresh worktree of the commit):
  `=== POSIX FULL SUITE: 3576 PASS, 0 FAIL (of 3576) ===`.

**Effect on speed, memory and safety.** The constructor pass runs once per file and returns the
same list untouched when nothing is rewritten; the qualified form lowers to exactly the IR of
the bare form, so there is no run-time cost. The function registry is one dict insert per
function. Generalized lambdas are the same closure as before (one body, uniform parameters);
only the checker changes. Safety: a clash that reached the linker is now a compile error naming
both places; qualified constructors are type-checked like the bare ones; the lambda rule keeps
the value restriction (one write) and refuses to quantify over a variable the body uses
without constraining.

**Feeds and limits later phases.**
- Pre-existing, not fixed here: a field read on an unconstrained parameter of a NAMED function
  is `any` and constrains nothing, so `fn g(v)  v.x` then `g(5)` compiles and segfaults at run
  time (tags on; the same hole for a nested `fn`). Indexing an unconstrained parameter is the
  same, but returns 0 at run time. The real fix is a "has field x" constraint on the variable
  (row-polymorphic record types, or rejecting a field read whose receiver stays a variable at
  generalization); `ti_open_ops` is the hook that marks those sites.
- The three forge wrappers (`forge_lfu_cache`, `forge_query_builder`, `forge_state_machine`)
  define the very functions they import from std, so their `_kat_*` programs are now E1012 (they
  were link errors). They need their forwarding functions removed or renamed; left to their
  owner (library code outside this fix).
- NOVA_LANGUAGE_FEATURES.md §7 trap 11 ("constructors are file-local", both bare and qualified
  failing) is now stale: bare works since §8.73, qualified since this section.
- `ti_scope_fv` still counts quantified variables of schemes as free (noted in §8.73); the lambda
  rule inherits that conservative over-count.

### 8.74a Tags on by default: the C boundary (Phase 1 follow-up to roadmap 1.8, 2026-12-21)

**Found by** CI on batch 13 (windows-subgates, CDECL ABI gate), then reproduced on Linux:
`narrow_i32(-7, 3)` returned -5 through its @cdecl wrapper. A sized-int param (`a: i32`) is not a typed
int in the IR, so the body reads it uniform (tagged with tags on), and the wrapper passed C's raw word;
the return narrowing was also skipped for C-ABI fns, so a uniform result left tagged.
**Fix.** The wrapper tags a widened narrow-int argument unless the body reads that param raw
(`ir_tramp_param_raw`) and decodes a uniform int result before truncating; an @export/@cdecl fn whose
callers read `int` untags its uniform result at `ret` (a C host reads raw). `_kat_cdecl` passes tags on
and off. `_move_gate.ps1` now prints the program's output when an expected line is missing (it failed
on Windows CI with no detail; Linux gives the right output with `nova build`).

