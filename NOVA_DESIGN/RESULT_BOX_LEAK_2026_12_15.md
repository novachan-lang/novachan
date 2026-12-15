# Hand-over: every Result box returned by a user fn is kept (roadmap Phase 4, "0.23 GB" finding)

Helper "mem", Worker 2, 2026-12-14. Branch w2/mem (base 00cf1a0). Compiler fix needed; nova_compiler.nova
was NOT edited (rules). Test rows are committed as xfail so the fix flips them.

## Summary

The leak is not specific to `?`. Every Result box built by ok/err/some/none inside a user function and
returned to a caller is never released, whatever the caller does with it: `?`, `let r = f(); r?`,
`f() else d`, `match f()`, or just `let _r = f()`. The compiler emits no drop for it on any path, in
either memory mode. The runtime could free the box safely (freeing a Result box never touches its
payload), but it cannot know when the last reference is gone, so the fix belongs in the compiler.

## Measurements (comb1 build, peak RSS from getrusage, same machine)

Loop body variants in `fn run(n) -> Result<int>`, `step(i) -> Result<int>` returning `ok(i + 1)`:

| variant | N=1M | N=5M |
|---|---|---|
| control: `step` returns int, no Result | 11.0 MB | 41.0 MB |
| `s = s + step(i)?` | 56.3 MB | 270.1 MB |
| `let _r = step(i)` (made and dropped) | 56.3 MB | 269.8 MB |
| `let r = step(i)` then `s = s + r?` | 56.4 MB | 269.9 MB |
| `let v = step(i) else 0` | 56.4 MB | 270.0 MB |
| `match step(i)` Ok(v)/Err(e) | 56.3 MB | 269.9 MB |
| in `main`, `unwrap(step(i))` | 56.4 MB | 269.9 MB |

Identical with NOVA_NO_FULLRC=1 (note: that switch is read by the COMPILER, line 28442, not by the
runtime; measured both ways, run-time only and compile+run). (270 - 41) MB / 5M = ~46 bytes per
iteration = one 2-slot struct with its RC header. The 41 MB of the control is `for i in 0..n`
materialising the whole range as a list (separate finding, not this bug).

Allocation site (callgrind call counts, runtime built -O1 -g -fno-inline, N=100000):
`nova_result_pack` 100001, `nova_rt_struct_alloc` 100001, `nova_oa_alloc` 100008,
`nova_rc_free` 0, `nova_oa_free` 0, `nova_rt_rc_drop_temp` 0, `nova_rt_rc_drop_reassign` 0.
Chain: `step` -> `nova_rt_ok` -> `nova_result_pack` -> `nova_rt_struct_alloc` (nova_runtime.c ~23331).
(massif/ASan don't see it: the runtime's slab allocator `nova_oa_*` hands out slab memory.)

Proof the proposed drops are right: hand-patching the emitted .ll
- `?` case: `call i64 @nova_rt_rc_drop_temp(i64 %r12)` as the first line of `try_okN`
  -> 5M: 270.1 MB -> 41.3 MB (= control), same output, both modes.
- rebind case: `load` old `%slot._r` + `call i64 @nova_rt_rc_drop_reassign(old, new)` before the store
  -> 5M: 269.8 MB -> 41.2 MB.
Patched .ll files: /tmp/w2/mem/v/a_try_fix.ll, b_drop_fix.ll, try_loop_memory_fix.ll,
result_rebind_memory_fix.ll. Probes: /tmp/w2/mem/v/*.nova (a_try, b_drop, c_stored, d_else, e_match,
f_ctrl, g_main).

## Minimal repro

```nova
fn step(i: int) -> Result<int>
    if i < 0
        return err("neg")
    ok(i + 1)

fn run(n: int) -> Result<int>
    let mut s = 0
    let mut i = 0
    while i < n
        s = s + step(i)?
        i = i + 1
    ok(s)

fn main()
    print(unwrap(run(10000000)))   // 460 MB peak RSS; ~11 MB once the box is released
```

## The IR (comb1, `s = s + step(i)?`)

```llvm
for_body4:
  ...
  call void @nova_rt_clear_is_result()
  %r12 = call i64 @step(i64 %r11)               ; fresh Result box, +1, owned only here
  %r13 = call i64 @nova_rt_try_unwrap_value(i64 %r12)   ; returns r->value (payload)
  %r14 = call i64 @nova_rt_take_error_flag()
  br i1 ..., label %try_err7, label %try_ok8
try_err7:
  %r17 = call i64 @nova_rt_wrap_error_context(i64 %r12, ...)
  call void @nova_rt_raise_error()
  ret i64 %r17
try_ok8:                                         ; <-- MISSING: call i64 @nova_rt_rc_drop_temp(i64 %r12)
  %r18 = call i64 @nova_rt_add(i64 %r10, i64 %r13)
  store i64 %r18, ptr %slot.s
```

Rebind case (`let _r = step(i)`): `%r11 = call i64 @step(...)` then a bare
`store i64 %r11, ptr %slot._r` with no `nova_rt_rc_drop_reassign` before it (compare a slot holding
`"x" + str(i)`, which gets one).

## Why no drop is emitted (all in nova_compiler.nova @ 00cf1a0)

1. `ir_lower_expr` (fn at 12107), tag `"try_unwrap"` at 13274-13293: lowers `x?` to
   `clear_is_result; inner = <x>; try_unwrap_value(inner); is_error; branch try_err/try_ok`, and on
   `try_ok` returns the unwrapped register. Nothing ever releases `inner`.
2. The only drop machinery is in `ire_emit_function` (fn at 28351), inside the FULLRC gate
   (`if not NOVA_NO_FULLRC`, 28442):
   - slot-rebind drop (28444-28572): a slot is droppable only if every store's value is in
     `_frc_owned`, which holds `make_*`, channel_create, `_wb6_is_fresh_alloc` calls and str `add`
     (28452-28472). A call to a user fn is never owned, and `nova_rt_ok/err/some/none` are not in
     `_wb6_is_fresh_alloc` (11391-11411).
   - owned-temp drop (28573-28666): a register is dropped after its consumer only if (a) its producer
     is `_wb6_is_fresh_alloc` or a user fn proven `@fresh@`, (b) it is used exactly once, (c) that use
     is a whitelisted non-retaining consumer (str concat, MOVE-on-insert value). `step` is not
     `@fresh@` because the prover (`compile_ir_core_named`, 31876-31920) only accepts returns defined
     by `_wb6_is_fresh_alloc` calls or str `add`, so `ok(...)`/`err(...)` disqualify it. And even if it
     were, `?` uses `inner` twice (try_unwrap_value and wrap_error_ctx) and try_unwrap_value is no
     consumer, so (b)/(c) fail.
3. Emission of `try_unwrap_value` (`ire_emit_inst`, 28124-28128) has no `@tmpv@` check, unlike calls
   (27545-27552).

Runtime facts the fix relies on (nova_runtime.c):
- `nova_result_pack` (~23331) always allocates a fresh 2-slot, NON-hashed struct; ok/err/some/none
  (23344-23365) always call it. So they are fresh allocations on every path.
- `nova_rc_free` (17082) for a non-hashed struct frees the header only and never rc_decs slots
  (17106-17130), so releasing a Result box can never free or corrupt its payload. The payload the
  unwrap returned stays valid. (Payload ownership is a separate, smaller leak: the box never owned it.)
- `nova_rt_try_unwrap_value` (23588) and `nova_rt_unwrap_or` (~23565) return the handle ITSELF when
  the value is not a Result. So a drop after `?`/`else` is only sound when the operand is proven to be
  a Result box, not merely "fresh": a fresh string through `?` comes back as itself and must not be
  freed. This is why the proposal below uses a Result-specific producer set.
- A runtime-only fix (free the box inside try_unwrap when RC==1) is unsound: slot stores do not
  rc_inc, so RC==1 does not mean unique (`let r = f(); let a = r?; let b = r?` would read freed memory).

## Proposed compiler change (three parts; A+B fix the headline, C the stored cases)

A. Result-box producers.
   - New `fn _wb6_is_result_box_alloc(fname) -> bool`: true for `nova_rt_ok`, `nova_rt_err`,
     `nova_rt_some`, `nova_rt_none` (comment: always allocate through nova_result_pack; freeing one
     never touches its payload).
   - In the prover loop (31890-31920) also compute a second set: a fn whose every `return` register is
     defined by a `_wb6_is_result_box_alloc` call gets `e.ire_s5_byval["@fresh_result@" + name] = 1`.
     (Also add these four to the `_fr_defs` of the existing `@fresh@` proof and to
     `_wb6_is_fresh_alloc`: they meet that function's own rule - allocate on every path, no
     pass-through. That alone makes `push(xs, ok(i))` and slot rebinds of `ok(...)` droppable via the
     existing paths.)
   - Helper used below: register R is a "result box" iff its defining inst is `call` to a
     `_wb6_is_result_box_alloc` fn or to a user fn in `@fresh_result@`.

B. `?` releases a consumed box (the headline).
   - `ir_lower_expr`, try_unwrap (13274-13293): right after `ir_start_block(b, ok_label)` emit
     `ir_emit_side(b, "result_release", "", ir_type_void(), [inner], "", 0)`. Only the Ok path: on Err
     the box (or the wrapped copy) is what the function returns.
   - `ire_emit_function` owned-temp pre-pass (inside the FULLRC gate, ~28597): for each result-box
     register R, mark `e.ire_fullrc_drop["@resv@" + R] = 1` iff every use of R anywhere in the function
     is arg0 of `try_unwrap_value`, `wrap_error_ctx` or `result_release` (true for `f()?`, false as
     soon as R is stored, passed on or returned).
   - `ire_emit_inst`: new op `result_release` -> `call i64 @nova_rt_rc_drop_temp(i64 R)` iff
     `@resv@R` is marked, else nothing. (Optionally the same op may also cover a bare
     `call @nova_rt_unwrap_or(R, d)`: mark R when its only use is arg0 of unwrap_or and emit the drop
     after that call, which fixes `f() else d`.)

C. Stored Results (`let r = step(i)` rebound per iteration; match scrutinee slots).
   - In the slot pass owned set (28452-28472) add: `call` whose callee is in `@fresh_result@` (or
     `@fresh@`) -> `_frc_owned[dest] = 1`. The existing escape analysis still gates it (a slot passed
     to a user fn, returned, stored elsewhere stays undroppable). Because the box free never touches
     the payload, the BORROW taint from `field_get` on a Result slot is over-conservative but harmless;
     leave it as is for the first step.
   - `match f()` on a temp: lower-priority follow-up. The scrutinee register is used by several
     `field_get`s; a `result_release` at each arm's end (and before an arm's `return`) would be sound
     for result boxes for the same payload reason.

Gates for the fix: FIXPOINT (expect IR change in the compiler itself if it uses ok/err in loops),
correctness both modes with rows `try_loop_memory` and `result_rebind_memory` flipped to pass, quick
sweep, `--grep '\?$|\?\)'` sweep on programs using `?`, ASan build of a few `?`-heavy programs
(the drop must never hit a box that is still referenced), prism KATs.

## Test rows added (committed on w2/mem, xfail now)

nova-compiler/test_programs/correctness/try_loop_memory.{nova,out,memlimit}
nova-compiler/test_programs/correctness/result_rebind_memory.{nova,out,memlimit}
Both run 10M iterations under a 320 MiB RLIMIT_AS. Old build: exit 1 "nova: OOM allocating Result"
(XFAIL). Hand-patched IR with the proposed drop: output matches, exit 0 (~11 MB RSS; passes down to
a 180 MiB cap on this 4-CPU box). try_loop_memory also checks that an Err still propagates through `?`.
