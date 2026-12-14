# Module-level variables get real storage (design, Account B, 2026-12-13)

Standard 2 (fail closed, no silent wrong output). RED: compiler storage model. Written before code.
Found while fixing negative constants (`C01_GAP2_UNTAG_PASS.md` §8.12, `ff931569`).

**Status.** Draft 1 (§3-§7 below) was **rejected** by an independent adversarial review (§8). The
direction holds, but it rested on mechanisms that do not exist. So the work is split:

- **Phase A, landed with this document: fail closed.** A function that names a top-level variable
  it cannot see is a compile error (E1015) instead of a silent 0, and a reassigned top-level name is
  no longer pasted into functions with its first value. §9.
- **Phase B: real storage for the main file's module variables**, redesigned against every review
  finding. §10 lists the questions it must answer before code.
- **Phase C: imported modules.** Their top-level code never runs today (review finding 1), so they
  need an initialization rule of their own (the leading option is Java/Rust-style lazy
  initialization on first use). §10.

## 1. Problem (measured with the current compiler, gate off)

A top-level `let` is a local of `@nova_main`. Functions cannot see that frame. Two stopgaps cover
part of the gap: `inline_module_consts` pastes a FOLDABLE scalar initializer into every function
body, and `_is_module_state_init` bakes a LITERAL list/dict or `channel()` into the const cache in a
prologue. Everything else falls through to a function-local slot that nothing ever writes:

| Source | Read in a function (or in `main`) | Probe |
|---|---|---|
| `let X = len("abcd")` | `0` | p1 |
| `let Y = 2.0 * 3.0`, `let S = "a" + "b"`, `let T = not true` | `0`, `""`, `false` | p1 |
| `let up = upper(s)`; `fn show() return up` | `""` | q3 |
| same, captured by a top-level lambda and called from `main` | empty output | q4 |
| same, read in a spawned process | `""` | q5 |
| `let LIBV = len("abcde")` inside an IMPORTED module, read by its own function | `0` | q2 |
| `let B = 3` then top-level `B = B + 10` | top level prints 13, a function prints **3** (the first initializer was pasted in) | p3 |
| a mixed program of the above | segmentation fault | q1 |

None of these produce a compile error or a warning. Library modules are affected (q2), so a std
module that computes a table at load time silently reads zeros. Only a script's own top-level code
sees the right value. `let` with a negative literal was the most common case and is already fixed.

## 2. How other languages handle module state, and what NOVA takes from each

- **Python.** Module globals live in a dict; functions read them at call time, so they always see
  the current value. Reading before the assignment ran raises `NameError`. Assigning from a
  function needs `global x`, otherwise it makes a local. Cost: a dict lookup per read (LOAD_GLOBAL
  has an inline cache since 3.11, still ~10x a C load).
- **JavaScript (ES modules).** Top-level code runs once in source order. A `let` read before its
  declaration ran throws `ReferenceError` (the temporal dead zone). Closures see the binding, not a
  copy.
- **Go.** Package-level vars are initialized before `main`, ordered by dependency analysis; then
  `init()` functions run. Functions read them as plain memory. Racy writes are the programmer's
  problem (the race detector finds them).
- **C.** Static storage with CONSTANT initializers only; anything computed at run time is assigned in
  `main`. A read is one load. Racy writes are undefined behavior.
- **Rust.** A `static` must be const-evaluable; computed state uses `LazyLock`/`OnceLock` (init on
  first use, synchronized). `static mut` is `unsafe` to touch.
- **Java.** Static fields are initialized by the class initializer on first use, under a lock.
- **Erlang.** No mutable globals at all; `persistent_term` for read-mostly data.

What NOVA takes: **Python's and JavaScript's semantics** (program-order initialization, functions
see the current value, reading before initialization is a loud error, closures share the binding)
with **C's cost** (a read is one load from static storage) and, for scalars, **Java's memory
rule** (a racing read sees some value that was written, never a torn one and never undefined
behavior). This means NOVA should NOT copy Python's dict lookup, and should NOT copy C's "racing
write is UB". NOVA has no `global` keyword: `let` declares, `=` assigns the nearest binding (the
JavaScript rule, and the rule NOVA's module lists and dicts already follow).

## 3. Draft 1 decision (REJECTED by review, kept for the record; see §8-§10)

### 3.1 Three classes of top-level `let` (decided per name, at compile time)

- **P, propagated constant.** The initializer folds to a scalar literal AND the name is never
  assigned again anywhere (top level, any function, any lambda). Unchanged from today: the literal is
  pasted into function bodies, zero cost. **New:** a name that is assigned again is no longer P.
  That alone closes the stale-value bug (p3).
- **G, module variable.** Not P, not a literal aggregate already baked, and named (read or assigned)
  by at least one function or lambda body as a free name. Gets real static storage. All reads and
  writes of it, in every function AND in top-level code, go to that storage.
- **L, top-level local.** Everything else: used only by top-level code. Unchanged, stays an
  `alloca` in `@nova_main`, so script hot loops keep their speed.

The free-name test reuses `collect_free_vars_stmt` with params and `collect_locals` as the bound
set, so a function's own `let X`, its params, its `for` and match bindings shadow the module name,
exactly as they do today.

### 3.2 Storage: one LLVM global per G variable, not a runtime table

For each G name, emitted in first-declaration order (deterministic IR):

```
@nova.mv.<name>      = internal global i64 0, align 8
@nova.mv.<name>.init = internal global i8 0, align 1
```

Rejected alternative: reuse the runtime `g_const_cache` table through `nova_rt_const_get/set`. It
costs a call per read (about 3x a load and opaque to LICM), shares a 4,096-slot cap that is silently
ignored when exceeded today, and its setter reference-counts every value, which would count a raw
int that happens to equal a live heap address. Per-variable globals have no cap, no ambiguity, and a
read is the same instruction C emits.

### 3.3 Representation: the slot holds exactly what a local of the same type would hold

The type is the one inference already resolved for the top-level binding, recorded after the final
`ti_solve` into a new `TiState.ti_module_var_kinds` (name -> IR kind via `ti_to_ir_kind`). Reads are
typed with it. The write normalizes the value to that representation first, with the same
conversion an annotated local (`let y: float = v`) gets, so a float slot always holds raw double
bits and an `any` slot always holds an `any` value (tagged when the gate is on). One rule, both
gate modes, no new representation.

- **int, float, bool:** no reference counting. Store and load are `store atomic ... unordered` /
  `load atomic ... unordered`. `unordered` is the LLVM ordering made for Java's plain fields: the
  same `mov` as a plain access on x86-64 and AArch64, still hoistable out of loops and mergeable by
  the optimizer (`monotonic` is not), but a race is defined: no tearing, no undefined behavior,
  which a plain access in LLVM IR does not promise.
- **every heap kind and `any`:** the setter is a new runtime function
  `nova_rt_modvar_set_rc(ptr slot, i64 v)`: `rc_inc(v)`, atomic exchange, `rc_dec(old)`. Reads are
  an `unordered` atomic load. **Known limit, stated plainly:** a process that reads a heap value
  while ANOTHER process replaces it can see the old value freed between its load and its own
  reference increment. Module lists and dicts have exactly this window today through
  `nova_rt_const_set`. Closing it needs deferred reclamation (hazard pointers or an epoch), which
  belongs with the spawn-write lint in §7, not in this unit. Single-process programs, and programs
  whose processes only read module values, are fully safe.

### 3.4 Reading before initialization fails loudly

The writer stores the value, then the init flag with `release`. A read loads the flag with
`acquire`; if it is 0 it calls the cold `nova_rt_modvar_uninit(name, line)`, which prints
`error: module variable 'X' was read before its 'let' ran (declared on line N)` and exits non-zero
(the JavaScript TDZ rule). When it is 1, the value load follows. Cost: one predictable branch.

When the check is provably dead it is not emitted: in a program with `fn main()`, if no top-level
statement before the last G declaration can reach a user function (no call, no spawn, no lambda
call at top level in that span), every function runs after every G is initialized. That covers
almost every real program. A script that calls functions between declarations keeps the check,
and a wasm build always keeps it (there `@nova_main` does not run, see below).

This also turns the wasm gap into a loud failure instead of a silent one: under wasm `@nova_main`
never runs (the host calls `@nova_user_main`), so today every computed module value reads 0 there.
With the check it reports the variable. Running top-level code from `@nova_prog_init` under wasm is
a separate item.

### 3.5 Writes

- `let X = e` at top level, X in G: evaluate `e`, normalize, store, set the flag.
- Bare `X = e` and `X += e` (top level, or in a function where X is not a local): store. This is
  the rule module non-scalars already follow (`const_set` on reassignment, line ~14144), now uniform.
- `let X = e` inside a function declares a fresh local, as today.

### 3.6 Closures and processes

- A lambda that names a G variable does NOT capture it by value; it reads the global, like Python
  and JavaScript. `filter_captures` already excludes baked module names; G is added to that set.
- A spawned process reads G safely (atomic loads, reference taken on read). Concurrent WRITES from
  several processes are defined but unordered (last writer wins). That is weaker than NOVA's
  process-isolation ideal; a follow-up lint should flag a G write reachable from `spawn`.

### 3.7 Imports

An imported module's top-level `let`s are lowered through the same path, so q2 is covered with no
extra work. The global's IR name is derived from the binding name the compiler already uses for the
module's top level. What happens today when two modules both declare `CACHE` is not checked yet;
it is checked during implementation, and the design must not make it worse.

## 4. Where it changes the compiler

1. `inline_module_consts`: collect every assigned module name (top level and inside function and
   lambda bodies) and keep those out of the propagation map.
2. TI: record `ti_module_var_kinds` after the final solve (a new `TiState` field, initialized
   in every constructor).
3. IR build: classify G names next to `ir_const_baked`; ident lowering gets a G branch (before the
   `slot_load` fallback, after locals); `let`/assign/compound-assign get a G store branch;
   `filter_captures` gets G.
4. Two new IR ops, `mvar_get` (non-pure: never CSE'd across a call or an `mvar_set`) and `mvar_set`
   (side effect). The optimizer's purity tables learn both.
5. The IR emitter: the global definitions, the atomic load and store, the init check and its cold
   call. Checked during implementation whether the older `emit`/`cg` backend lowers user programs; if
   it does, it gets the same lowering, because both backends must agree.
6. Runtime: `nova_rt_modvar_set_rc` and `nova_rt_modvar_uninit`.

## 5. How it is verified (all before the commit)

- Reconverge gen5 == gen6 (the compiler itself has top-level lets, so this exercises it).
- Gate-off IR over all 4,458 programs, old vs new: every program whose IR changes is listed and
  checked to use a G name; output compared for each.
- New golden `module_storage_golden.nova`, counted (attempted == expected): every kind (int, float,
  bool, string, list from a call, struct from a call) read in a function, in `main`, in a closure, in
  a spawned process and in an imported module; top-level reassignment seen by a function; a function
  write seen by top-level code; compound assignment; locals and params still shadow. Gate off and on,
  ASan + UBSan.
- Negative test: a script that reads a G variable before its `let` exits non-zero with the message
  (the check must not be elided there), and the old compiler prints 0 instead (negative control).
- Speed: a hot loop that reads a G int bound, against the same loop with a P constant and against C
  reading a global. Target: within 1.2x of C (Standard 1).

## 6. What would prove this design wrong

- A program in the corpus that relies on a function seeing the FIRST value of a reassigned module
  scalar (the IR diff would show it; none is expected, since that behavior differs from top-level
  code in the same program).
- The elision rule in §3.4 removing a check that a real program needs: the negative test is built to
  catch exactly that.
- A measurable slowdown on a benchmark that only uses P constants (P is unchanged, so any change
  there means classification is wrong).

## 7. Follow-ups, not in this unit

- Lint: a G write reachable from `spawn`.
- wasm: run top-level code from `@nova_prog_init`.
- Two imported modules declaring the same top-level name.
- `NOVA_MAX_CONSTS`: the baked-aggregate table still ignores ids past 4,096 silently; make the
  compiler reject it (cheap, can ride along in this unit).

## 8. Adversarial review of draft 1 (independent reviewer, 2026-12-13): REJECT

Each finding was checked against the code with probes (`/tmp/work/advprobe/`, not committed).

1. **Blocker: imports.** `compile_module_ir` lowers only fn, extern_fn, type, enum, const and baked
   literal lets of an imported module; its other top-level statements never run (a module's top-level
   `print` never prints). Inference registers only imported signatures. §3.7's "no extra work" was false.
2. **Blocker: captures.** `filter_captures` keeps a captured local only when the name is not baked
   (~11328), so a baked module name beats a function's own captured local (probe: 101 instead of 6).
   Adding G there spreads that bug to every computed module name. The name map is flat across imports.
3. **Blocker: writes.** `collect_locals` counts a bare `X = e` in a function as a local declaration,
   so "a function write seen by top-level code" (§3.5, §5) was unreachable as specified.
4. **Major: other read paths.** Calling a closure held in a module name (~12715), a struct `call`
   overload (~12707) and the read half of `X += e` (~14172) load by name without ident lowering.
5. **Major: representation.** No "normalize like an annotated local" rule exists (only sized widths
   are converted). `ti_to_ir_kind` maps bool to int (would print 1), loses struct names (use
   `ti_to_ir_stype`), and maps enum/option/tuple/fn/chan/set to any.
6. **Major: reassignment.** A top-level re-`let` is not a bare assignment (`let B = 3`, `let B = 20`:
   both `main` and a function printed 3). "Assigned anywhere" needs binding resolution, not names.
7. **Major: init-check elision unsound.** Implicit user calls (operator overloads, `for x in obj`
   via `iter`, `Struct__call`, functions passed by name to builtins) and `let`s inside top-level
   blocks that may not run.
8. **Major: memory/concurrency.** A heap value published by exchange and read with an `unordered`
   load has no acquire, so the reader's reads of the object race (UB); the read protocol
   contradicted itself (borrow vs reference); `rc_inc` on write leaks unless ownership moves; an
   `any` slot with the gate off still RC-counts raw ints; shared mutable lists across processes
   remove the isolation that spawn's deep copy gives.
9. **Major: verification.** `nova_compiler.nova` has no top-level `let`, so reconverge does not
   exercise G. The speed test ignored the non-elided check blocking LICM.
10. **Minor: wasm** gets worse for literal-initialized mutable scalars (static init with a preset flag
    would keep them working).
11. **Minor:** the legacy `emit`/`cg` path is dead (`new_codegen()` has no callers); `unordered` i64
    atomics are a libcall or unsupported on 32-bit targets.
12. **Minor:** a read before a later `let X` in the same function reads an empty local slot, which
    matches neither Python's `UnboundLocalError` nor JavaScript's TDZ.

## 9. Phase A: fail closed (landed)

- `_module_const_map` (shared by propagation and the new check): a top-level name that is bound
  again (a second top-level `let`, or a bare `=` or `+=` anywhere in top-level control flow) is not a
  propagated constant, and nothing folds through its first value. Closes review finding 6 and the
  stale-value bug for propagation.
- `check_module_var_reads` (E1015), on the post-substitution AST of EVERY parsed module (main file
  and imports, through `parse_program`): a `fn` whose body names a top-level `let` that is neither a
  propagated constant nor baked shared storage is rejected, naming the function, the variable and
  both lines. Scoping uses params, `collect_locals` (lets, for and match bindings) and the capture
  analysis (lambda params, nested fns); compound-assignment targets count as reads (finding 4's
  `+=` path; the closure-call path is covered because a call's callee name is a free name).
- **Verified:** gen5 == gen6 (44dce708e7b4ec9c). Gate-off IR, all 4,458 programs, previous compiler
  vs this one: 3,190 identical, 1,268 fail to compile with both (identical messages), **0 changed**.
  `nova check` over all 9,499 `.nova` files (std, lib, forge, prism, test programs): E1015 fires on
  exactly the 7 new fixtures and nothing else, so no existing program used the pattern (it never
  worked) and the check has no false positive in the corpus. Six rejection tests, registered in
  `_neg_type_tests.ps1`, are all accepted by the previous compiler (negative control) and all
  rejected now. `module_var_scope_golden` (7 checks: parameter, local, for, lambda-parameter and
  match bindings shadow; constants and baked lists stay visible; top-level code sees computed
  values) passes gate off and on, ASan + UBSan clean. `nova_ci.ps1` not run (no PowerShell here).
- An error inside an imported module was reported as "failed to parse"; the wording is now "has an
  error", since that list also carries checks like E1015 and E1301.
- Not covered by Phase A, stated plainly: a function that assigns a module name with bare `=` and
  then reads it gets its own local (finding 12's class); top-level lambdas that name module
  variables are fine when called from top-level code and are caught when a function calls them.

## 10. Before Phase B and C code: the questions the review left open

- **Write rule.** Does a bare `X = e` in a function write the module variable (JavaScript) or
  declare a local (today's `collect_locals`, Python without `global`)? This changes what existing
  programs mean, so the corpus decides: count functions that bare-assign a top-level name.
- **Capture rule.** DONE (2026-12-13): a local now always beats a module name in `filter_captures`,
  baked names included (finding 2). A name is in `ir_locals` only when it has a real slot (baked
  top-level lets are removed from `top_stmts`, and a bare write of a baked name goes through
  `const_set` without touching `ir_locals`), so the old "not baked" guard was not needed for safety.
  Golden `closure_local_shadow_golden` (8 checks): the old compiler fails all 8 and also corrupted
  the module list through the closures; the new one passes 8/8 in both modes.
- **Representation.** Store the register's own representation and record its IR type (including
  `ir_type_bool` and struct names via `ti_to_ir_stype`), not a lossy kind.
- **Heap values.** Reads take their own reference under a lock-free protocol with acquire ordering,
  or heap-kind module variables stay write-once (initialized by top-level code, then read-only).
  Write-once is simpler and matches Go and Rust practice; choose with the corpus count above.
- **Initialization.** Real call-graph reachability, implicit calls included, before eliding any
  check; `let`s inside top-level blocks are not module variables.
- **Imports.** Lazy initialization on first use with a cycle check, or a rule that an imported
  module's top-level `let` must be a constant. Must not run std modules' top-level test sections.
- **Verification.** A golden that exercises every class in the compiler's own reconverge is not
  possible (it has no top-level lets), so the golden and the IR diff carry that weight.

## 11. Phases B and C (landed 2026-12-14, C01 §8.45)

Write rule: option 1 (owner's decision, EXECUTION_STATE line 27). How §10's questions were answered:

- **Write rule.** Option 1, bound progressively: in a function, `x = e` / `x += e` writes the module
  variable unless a parameter, `let`, `for`/match binding or capture bound `x` earlier in that
  function. Corpus count (all 9724 `.nova` files, 137 pre-filtered candidates compiled old and new):
  8 programs gain module variables; 1 changes output (`_modglobal_test`, `counter=0` to the correct
  `counter=3`); 3 benchmarks used bare `x = e` for locals named like top-level script variables and
  now declare them with `let`, as option 1 requires (`bench_g5_matmul`, `floatsum`, `floatsum2`).
- **Capture rule.** Unchanged from §10, plus: a module variable is never captured; closures and
  spawned processes use the cell and see later writes.
- **Representation.** NOT as §10 asked, stated plainly: the cell holds the uniform form (as a dict
  value: tagged int with tags on, float box, bool box) and a read is typed `any`. Correct for every
  kind, slower than a typed slot, and a typed callee that receives a module variable loses its
  call-site specialisation. Typed getters from the inferred type are the follow-up.
- **Storage.** A runtime table (`nova_rt_mvar_declare/get/set`), not LLVM globals: one cell per
  name, declared in `nova_const_init` with its name and line, so both entry paths have every cell
  before code runs and the error can name the variable.
- **Heap values.** Mutable (option 1 lets a function write a string). Single-process borrowed reads
  are safe (ASan probe). Cross-process replace and mutation races remain, as for baked lists: open,
  see question 2 below.
- **Initialization.** A read before the variable's `let` ran stops with "module variable 'X' was
  read before its 'let' ran (declared on line N)" (fatal on the main thread, contained in a
  process). The check is a load and a branch on every read; no reachability analysis elides it yet,
  so §10's "real call-graph reachability before eliding any check" holds trivially (nothing is
  elided). `let`s inside top-level blocks are not module variables.
- **Imports.** (Phase B; phase C below replaced this.) Fail-closed: E1015 for any function of an imported module that names one of the
  module's computed top-level variables, now for writes and bare top-level declarations too. The
  initialization rule for imports is an open language decision (question 1 below).
- **Verification.** `c01_modvar_storage_golden` (23 checks, old build rejects it with 10 E1015),
  correctness rows `probe_module_global` (xfail to pass), `modvar_before_let`, `modvar_import_write`.

Owner's answers (2026-12-14) and phase C (C01 §8.50):
1. **Imports: first-use setup** (owner's choice). Each computed top-level variable of an imported
   module gets its own initializer function, run by the runtime the first time any process reads
   or writes the variable. A per-cell state (unset, running, ready, failed) with a compare-and-swap
   lets exactly one task run it; others wait without blocking a carrier. A variable needed by its
   own initializer, directly or through another, stops with the chain named; a failing initializer
   marks the cell failed so later users stop instead of hanging. Only each variable's own
   initializer runs; the module's other top-level statements never run (as for baked lists).
   E1015 is gone.
2. **Heap values: retire, not a lock** (decided by Account B under the owner's standing
   preference). A read hands the value out without a reference, so a lock cannot protect a reader
   that keeps the pointer; the §8.45 cell freed the replaced value (one process: `let f = G` then
   two writes printed a reused box). The cell now keeps replaced values alive (reference cap 2^30
   per object, shared bool boxes). Reads and writes take no lock.

**Effect.** Speed: 10M int read+write 311/167 ms (tags off/on) vs 353/177 ms before. Memory: every
replaced heap value stays alive for the run, so a program that rewrites a module string or list in
a loop grows; ints, bools and the 5M-float probe are unchanged (the base never freed those boxes).
Safety: no use-after-free; a cycle or failed initializer is a clear error, not a hang.

**Feeds and limits later phases.** Phase 4 (memory) must replace retiring with reference-taking
reads, so replaced values are freed at their last use (Perceus can then drop most of the counts).
Phase 5 (N>1 concurrency) owns the races that stay: `x += 1` from two processes can lose an update
(each read and write is atomic, the pair is not), and two processes mutating one shared module list
is unsafe until share-or-copy is decided. A hardware stack overflow inside an initializer on a fiber
leaves its cell running, so a later user waits; the software stack guard is handled. Typed getters
(item 1.6 follow-up) remain open.
