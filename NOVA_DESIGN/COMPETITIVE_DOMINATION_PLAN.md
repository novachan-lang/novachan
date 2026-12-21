<!-- perf-claims: historical --><!-- Speed and safety comparisons in this file are its own estimates and targets from when it was written, not CI measurements. Measured numbers: CI job cross-language-bench (ROADMAP 0.2); rules: tools/check_perf_claims.py. -->
# NOVA Competitive Domination Plan — Outperform Every Language at Its Own Strength

**Created:** 2026-06-09
**Status:** ACTIVE — the roadmap for NOVA's core to beat C, C++, Java, Python, Go, Rust, JavaScript, Erlang, and Elixir

> **PROGRESS UPDATE 2026-06-11.** Shipped since this was written: M:N work-stealing multi-carrier
> scheduler (Tier-2 #6 — the #1 priority), netpoller + DNS offload, transparent green `main` (10k green
> tasks incl. 10k parked in 382ms), accurate green sleep + uwtable error unwinding. On the perf front,
> the "C-level perf asterisk" (Tier-1 #4 stack-alloc + the i64-ABI float boxing) is now an ACTIVE,
> code-grounded push: **Perf Stage 1 DONE** (inferred types → native fmul/mul, int struct = C-parity),
> **Stage 2 DONE & sound** (redundant float-unbox elimination). The remaining perf-domination work —
> **Stages 3 (raw float fields) → 4 (struct SROA / stack-alloc == this plan's Tier-1 #4) → 5 (native-ABI
> specialization)** — is now a concrete ~5-day execution plan: see
> **[PERF_ENDGAME_STAGES_3_5.md](PERF_ENDGAME_STAGES_3_5.md)**. Unified under ONE NOVA-original principle,
> Representation Inference (not copied from Julia/Rust). Still pending here: growable stacks, WASM target.

> ## ★ AUDIT RECONCILIATION 2026-06-11 (parallel 4-agent code audit + adversarial Stage-4 attack)
>
> **The TRUE state (verified against the real code, not this plan's stale text):**
> - **PERF:** ~1.0× C on scalar/float math NOW (Stage 1+2+3 landed: int struct = `mul i64`; float struct math
>   = 0 `nova_rt_unbox`, pure `load`/`fmul`/`fadd`). The ONE remaining gap to *beat* C = struct SROA (Stage 4)
>   + monomorphic native-ABI (Stage 5) — both designed, neither built. LTO genuinely unimplemented (every clang
>   invocation passes `-O2` only). SIMD: zero help emitted (vectorize hints deliberately absent after the
>   693×-unroll incident). Const-eval is integer-only, intra-block.
> - **CONCURRENCY:** green scheduler real + strong (10k tasks/382ms transparent) but **M:1** — the work-stealing
>   multi-carrier (`ws_worker_loop`/`nova_rt_ws_init`, runtime ~4713/4756) EXISTS but is NOT wired into
>   `nova_rt_main_dispatch` (still calls single-carrier `sched_run`). 32KB fixed fiber stacks (~30k tasks/GB vs
>   BEAM's ~300 B/proc). Supervisor: only primitives (`monitor`/`exit_reason`) — **no strategy module, and
>   one_for_all/rest_for_one are BLOCKED: NOVA has no process-kill (let-it-crash only), so a supervisor can't
>   terminate healthy children.** Distributed: `node_*` TCP transport REAL; `remote_spawn`/`remote_send` are
>   type-stubs (0 `nova_rt_remote_*` — would fail at link). Hot-swap = DLL plugins, not Erlang in-flight swap.
> - **REACH:** async/await DONE (transparent green sched). dict comprehensions DONE. fmt+lint DONE. WASM PARTIAL
>   (IR/datalayout correct; runtime is an i32-only interpreter — no calls/memory/f64). REPL MISSING. set
>   comprehensions MISSING. reflection PARTIAL (`type_name`/`field_get` real; `field_names` not wired).
>
> **Stage-4 SROA adversarial verdict = NEEDS_REDESIGN (the attack found ≥5 CORRUPTION bugs — DO NOT ship the
> naive alloca).** Required guards BEFORE any 4a, gated `NOVA_SROA=1`: (1) EA must mark generic-`call` args
> escaping (whitelist pure builtins) — the biggest hole; (2) EA must mark `make_closure` captures escaping;
> (3) EA transitive `make_struct` arg propagation (nested structs); (4) MemTag safety via **Option A** (EA keeps
> any struct reaching `==`/hash/deep_copy/type_name/json/any-typed-call on the heap) — simpler+safer than a
> fake-RC-header; (5) **fix the pre-existing `nova_rc_free` leak FIRST** (runtime ~6821: no `NOVA_MEM_STRUCT`
> case → struct heap fields leak on death, while W5b already transferred ownership — confirmed real, but a
> targeted leak/double-free test is mandatory since the short regression won't catch it); (6) field-by-field
> `nova_rc_dec` at scope end for stack structs holding heap fields; (7) 4a (ptrtoint/inttoptr) only removes
> malloc+RC, NOT register promotion — 4b (keep the local-struct handle as an LLVM `ptr`, direct GEP, break
> uniform-i64 *locally*) is what actually hits registers and beats C. Do 4a → measure → 4b.
>
> **DE-RISKED EXECUTION ORDER (each behind the verified gate; corruption-risk items need targeted tests):**
> 1. **LTO** — VALIDATED VIABLE (needs `-flto -fuse-ld=lld`; bare `-flto` errors "requires -fuse-ld=lld").
>    Roll into the ~25 build scripts + the `nova_runtime.c` compile (cross-TU inlining is the real win). Safe,
>    additive; bootstrap convergence is on `.ll` so link-LTO doesn't affect it. ~½ day + bench validation.
> 2. **Fix `nova_rc_free` NOVA_MEM_STRUCT field-dec** — pre-existing leak; MUST precede Stage 4. + leak/double-free test.
> 3. **Harden `ir_escape_analysis`** (the 3 guards) as its own commit + escape stress test — also makes today's
>    RC-elision strictly more sound. De-risks Stage 4. (Mind perf: whitelist pure builtins, watch GATE 4/5.)
> 4. **Stage 4 4a** (alloca + Option-A) behind `NOVA_SROA=1` → measure malloc+RC elimination.
> 5. **Stage 4 4b** (ptr-typed local handle + GEP) → the real register/beat-C win for dot/matmul/physics.
> 6. **Reach quick-wins batch:** `field_names` (wire `_make_field_types_method` ~3517), `remote_send/recv/close`
>    codegen over the real `node_*` transport, set comprehensions. One bootstrap.
> 7. **Stage 5** monomorphic native-ABI narrow slice (highest reconvergence risk — last in the perf push).
> 8. **Parked (genuinely multi-week each):** M:N transparent scheduler (wire WS + make all sched state
>    thread-safe — a soundness minefield), growable/segmented stacks, full WASM runtime, REPL (OrcJIT), true
>    `spawn_remote` + transparent distributed channels, in-flight hot code swap, COW-on-send, full monomorphization,
>    real SIMD via typed `double[]` arrays (Perf S4 floatlist-raw). These are weeks-to-months; sequence after
>    the beat-C + fault-tolerance core is proven.
>
> Bottom line: NOVA's concurrency foundation + float perf are genuinely competitive TODAY. The "beat C" claim
> has an asterisk until SROA+monomorphization land — and the attack has de-risked exactly how to land them
> without corrupting memory. Detailed perf plan: [PERF_ENDGAME_STAGES_3_5.md](PERF_ENDGAME_STAGES_3_5.md).

> **Philosophy:** We don't copy features. We identify the PROBLEM each language solves, then
> solve it the NOVA way — often better, because we see the whole picture they couldn't.
> Every gap below has been verified against the REAL `nova_compiler.nova` (16,502 lines)
> and `nova_runtime.c` (15,214 lines) as of 2026-06-09.

---

## What NOVA Already Has (the foundation is STRONG)

Before the gaps — the truth: NOVA's core is already genuinely competitive.

| Capability | Status | Evidence |
|-----------|--------|----------|
| HM type inference (zero annotations 95%+) | ✅ REAL | 16.5k-line self-hosted compiler needs ~5 annotations |
| Sum types (Result/Option) + exhaustive match | ✅ REAL | Pattern match with or-patterns, range, guards, destructuring |
| Traits + generics + retroactive conformance | ✅ REAL | `ti_check_trait_conformance`, `ti_instantiate` |
| Closures + lambdas + first-class functions | ✅ REAL | Closure lifting, capture, trampoline for TCO |
| `spawn` + channels + `select` + monitor | ✅ REAL | Thread-pool + deep-copy isolation, 5 concurrency tests pass |
| Green scheduler (fibers + netpoller) | ✅ REAL | `NovaSchedTask` + `NovaIOWaiter` + carrier loop, single-carrier |
| Supervisor + let-it-crash restart | ✅ REAL | `supervisor_test.nova`, `supcrash_test.nova`, `green_supervisor_test.nova` |
| GenServer-style actor (`actorx.nova`) | ✅ REAL | Stateful server loop over typed request channel |
| Escape analysis + RC elision | ✅ REAL | `ir_escape_analysis` → `ire_local_lists` → skip RC for locals |
| `?` error propagation + `with/else` | ✅ REAL | Monadic error chaining, context propagation |
| List comprehensions, pipe `\|>`, UFCS | ✅ REAL | Parser desugars, codegen handles |
| Format specifiers `"{n:04d}"` | ✅ REAL | `nova_rt_format_one` with fill/align/width/precision/type |
| Struct spread `{ ...p, x: 10 }` | ✅ REAL | Functional update, left-to-right override semantics |
| `defer`, lazy generators, `cfg()`, comptime | ✅ REAL | Resource cleanup, lazy sequences, conditional compilation |
| Hot reload (file watching) | ✅ REAL | `nova_rt_hot_reload_watch/check/path` |
| LLVM backend, C-class perf on GATE 5 | ✅ REAL | GATE 5 passed: primes 0.87x, sieve 1.07x, matmul 0.99x |
| 349+ tests, bootstrap gen5==gen6 | ✅ REAL | Self-hosting reconverges byte-identical |

**This is NOT a toy.** The gaps below are about going from "competitive" to "dominant."

---

## LANGUAGE-BY-LANGUAGE GAP ANALYSIS + NOVA-WAY SOLUTIONS

---

### 1. VS C — Raw Performance King

**What C does best:** Zero-overhead abstraction, predictable codegen, SIMD, stack allocation for everything.

| Gap | Needed? | Possible? | NOVA Way | Effort |
|-----|---------|-----------|----------|--------|
| **Stack allocation for small structs** | ✅ YES — every `Point{x,y}` is a heap+RC alloc today | ✅ YES — escape analysis ALREADY exists | Genius compiler auto-promotes: if EA proves non-escaping + ≤4 fields + all scalar → LLVM alloca, zero RC. Developer writes same code. | MEDIUM |
| **SIMD / auto-vectorization** | ⚠️ PARTIALLY — LLVM auto-vectorizes some loops already | ✅ YES — LLVM has full SIMD support | NOT explicit intrinsics (that's C's way). NOVA way = `@simd` hint on hot loops OR fully automatic via LLVM's loop vectorizer with better alignment hints. For 95% of code, LLVM's auto-vectorizer is enough if we emit aligned loads. | MEDIUM |
| **LTO (link-time optimization)** | ⚠️ NICE — 5-15% perf gain on large programs | ✅ YES — just clang flags | Pass `-flto` to clang during final link. Trivial. | SMALL |
| **Constexpr (compile-time evaluation)** | ⚠️ PARTIAL — have `comptime` predicates, not arbitrary eval | ✅ YES — but interpreter needed | NOVA way = `const` blocks that the compiler evaluates at compile time via a simple AST interpreter. NOT C++'s constexpr mess — just "if this expression is all literals/const, evaluate it now." | MEDIUM |

**Can we beat C?** YES on developer experience (same perf, zero manual memory management). Perf parity
on the GATE-5 micro-benchmarks was measured locally (primes 0.87x, sieve 1.07x, matmul 0.99x); stack-alloc + LTO closes the rest. We won't have explicit SIMD intrinsics
(that's C's complexity tax), but auto-vectorization covers 90% of real workloads.

**Verdict: ACHIEVABLE. Stack-alloc is the big win — escape analysis already exists, needs codegen hookup.**

---

### 2. VS C++ — Power + Complexity

**What C++ does best:** Templates (monomorphization), move semantics, RAII, operator overloading, constexpr.

| Gap | Needed? | Possible? | NOVA Way | Effort |
|-----|---------|-----------|----------|--------|
| **Monomorphization** | ⚠️ PARTIALLY — only matters for polymorphic generic HOT code | ⚠️ HARD | NOVA's HM inference ALREADY resolves concrete types at most call sites → LLVM inlines and specializes. True polymorphic dispatch (same fn called with int AND string in hot loop) is rare. Better path: teach the codegen to emit specialized clones for hot-path generic functions when profiling data or type analysis shows benefit. | LARGE |
| **Move semantics** | ❌ NO — NOVA's deep-copy + RC is correct AND safe | N/A | NOVA's way IS different: process isolation means you never share, so "move" is just "send on channel" (already transfers ownership). Local-to-local "move" is optimized by RC elision. C++'s move semantics exist because C++ has shared mutable state — NOVA doesn't. | N/A |
| **RAII / deterministic destructors** | ✅ ALREADY HAVE | N/A | `defer` IS RAII. RC drop IS deterministic. | DONE |
| **Operator overloading** | ✅ ALREADY HAVE | N/A | Trait-based: `impl Add for Vec3`. | DONE |

**Can we beat C++?** YES — by NOT being C++. NOVA gives the same power (generics, RAII, zero-cost abstractions)
without the complexity (no header files, no template metaprogramming, no UB, no 45-minute compile times).
The monomorphization gap is real but narrow — only affects polymorphic hot loops, and LLVM's inliner handles
most cases. NOT worth adding C++-style template instantiation — that's the road to complexity hell.

**Verdict: ALREADY WINNING on simplicity. Monomorphization is a TARGETED optimization, not a language feature.**

---

### 3. VS Rust — Safety + Zero-Cost

**What Rust does best:** Memory safety without GC, borrow checker, zero-cost abstractions, fearless concurrency.

| Gap | Needed? | Possible? | NOVA Way | Effort |
|-----|---------|-----------|----------|--------|
| **Zero-copy views / borrows** | ⚠️ NICE for perf — but adds MASSIVE complexity | ❌ NOT THE NOVA WAY | Rust's borrow checker exists because Rust allows shared mutable state. NOVA's process isolation PREVENTS shared mutable state → no need for borrows. The "cost" is deep-copy on channel send, which is optimized by: (1) RC elision for locals, (2) move-on-send for channels (already done), (3) COW (copy-on-write) for large values (future). | N/A |
| **Lifetime annotations** | ❌ NO — these are Rust's COMPLEXITY tax | N/A | NOVA's answer: you never need lifetimes because values are owned by processes. Period. This is simpler than Python. | N/A |
| **`Send`/`Sync` traits** | ✅ ALREADY HAVE (implicitly) | N/A | Process isolation means EVERYTHING is "Send" — deep-copy guarantees no aliasing. No annotations needed. The genius compiler knows. | DONE |
| **`unsafe` blocks** | ⚠️ HAVE `unsafe` keyword | N/A | For FFI and low-level. Already in the compiler. | DONE |

**Can we beat Rust?** YES — on SIMPLICITY. Rust's safety is real but costs developer productivity
(fighting the borrow checker, lifetime annotations, `Pin<Box<dyn Future>>`). NOVA aims at the
same guarantees (no data races, no use-after-free, no null derefs) via process isolation — which
requires ZERO annotations. The tradeoff: NOVA uses slightly more memory (deep copy vs borrow). For
99% of programs, this tradeoff is overwhelmingly worth it.

**Verdict: DIFFERENT MODEL, RUST'S SAFETY AS THE GOAL, ZERO COMPLEXITY. Not met yet: see NOVA_VS_LANGUAGES_STUDY_2026_12_12.md.**

---

### 4. VS Go — Concurrency + Simplicity

**What Go does best:** M:N goroutines on all cores, simple syntax, fast compilation, great tooling.

| Gap | Needed? | Possible? | NOVA Way | Effort |
|-----|---------|-----------|----------|--------|
| **M:N multi-carrier scheduler** | ✅ CRITICAL — single-carrier means all green tasks on 1 core | ✅ YES — design exists, fibers work | Stage 2b: N carrier threads (one per core), each with a local run-queue, work-stealing when idle. Channel ops become lock-aware (currently lock-free because single-carrier). The NOVA way: `spawn` transparently uses all cores — developer never thinks about it. | LARGE |
| **Fast compilation** | ⚠️ NICE — Go compiles ~10K lines/sec | ⚠️ HARD | NOVA's bootstrap is slow because it's self-hosted through 3 generations. For end-user programs compiled by `nova.exe`, compilation is fast (LLVM + clang). Incremental compilation (cache unchanged modules) helps. | MEDIUM |
| **`go vet` / `gofmt` equivalent** | ⚠️ NICE | ✅ YES | Already have `nova fmt` (formatter) from Phase 8. Linter = static analysis pass over IR. | SMALL |

**Can we beat Go?** YES — once the multi-carrier scheduler lands. NOVA already has: channels, select,
spawn, supervisors, monitors — all things Go doesn't have natively. Go's goroutines are simpler than
Rust's async but have no fault-tolerance story. NOVA's process model + supervisor + monitor + channel =
Go's concurrency + Erlang's fault tolerance in ONE model.

**Verdict: M:N SCHEDULER IS THE #1 PRIORITY. Everything else is already at parity or better.**

---

### 5. VS Python — Simplicity + Productivity

**What Python does best:** Readable code, zero ceremony, REPL, list/dict comprehensions, "batteries included."

| Gap | Needed? | Possible? | NOVA Way | Effort |
|-----|---------|-----------|----------|--------|
| **Dict comprehensions** | ⚠️ NICE polish | ✅ YES — parser change | `{k: v for k, v in items if cond}` → desugar to `map`+`filter` over pairs, collect to dict. Same pattern as list comprehensions. | SMALL |
| **Set comprehensions** | ⚠️ LOW — sets are library, not builtin | ✅ YES | `{x for x in items}` — once dict comprehensions work, sets follow. | SMALL |
| **REPL** | ⚠️ NICE for adoption | ⚠️ HARD — needs incremental compilation | NOVA way: a `nova repl` that compiles+runs each line. NOT an interpreter (that would be a second execution model). Each REPL line emits LLVM IR, JIT-compiles via LLVM's OrcJIT, and runs. State persists across lines. | LARGE |
| **`**kwargs` / dynamic dispatch** | ❌ NO — Python's way, not NOVA's | N/A | NOVA has named arguments already. Dynamic kwargs would break type inference. | N/A |

**Can we beat Python?** ALREADY DO for most code. NOVA is as readable, has zero type annotations,
AND compiles to native code. The REPL would be huge for adoption but is not a core language gap. Dict
comprehensions are polish, not a blocker.

**Verdict: ALREADY WINNING. Dict comprehensions = small polish. REPL = adoption accelerator (not urgent).**

---

### 6. VS JavaScript — Ubiquity + Browser Reach

**What JS does best:** Runs everywhere (browsers), async/await, JSON native, massive ecosystem.

| Gap | Needed? | Possible? | NOVA Way | Effort |
|-----|---------|-----------|----------|--------|
| **WASM codegen target** | ✅ CRITICAL for browser reach | ✅ YES — LLVM has WASM backend | Compile NOVA → LLVM IR → WASM. The hard part: NOVA's runtime (threads, channels, file I/O) needs a WASM-compatible shim. Channels → SharedArrayBuffer + Atomics. File I/O → WASI. Threads → Web Workers. The NOVA way: same source, different target — `nova build --target wasm`. | LARGE |
| **Async/await syntax** | ❌ NOT NEEDED | N/A | NOVA's green scheduler IS async — but INVISIBLE. You write blocking code, the runtime makes it non-blocking. This is BETTER than JS's colored-function problem (`async` infects every caller). | WON |
| **Promise-like API** | ❌ NOT NEEDED | N/A | Channels ARE better promises — typed, multi-producer, selectable. | WON |
| **DOM manipulation** | ⚠️ NEEDED for frontend | ✅ YES via WASM | Once WASM target exists, DOM access via JS interop (same as every WASM language). | MEDIUM |

**Can we beat JavaScript?** YES in every way EXCEPT browser reach (until WASM target lands).
NOVA's green scheduler eliminates JS's worst problem (callback hell / colored functions).
WASM is the unlock — once it ships, "one language, browser to server" becomes real.

**Verdict: WASM TARGET IS THE BROWSER KEY. Language-wise, we already win.**

---

### 7. VS Java — Ecosystem + Maturity

**What Java does best:** Mature GC, JIT optimization at scale, massive ecosystem, enterprise adoption.

| Gap | Needed? | Possible? | NOVA Way | Effort |
|-----|---------|-----------|----------|--------|
| **Deep runtime reflection** | ⚠️ PARTIAL — have structural show/eq/hash, not field-by-name | ✅ YES | NOVA already has `struct_fields`/`struct_field_get`/`struct_field_set` runtime introspection. Expand to: `type_name(x)`, `field_names(x)`, `field_get(x, "name")`. NOT Java's full `java.lang.reflect` — that's complexity. Just enough for serialization frameworks. | SMALL |
| **JIT optimization** | ❌ NOT NEEDED | N/A | NOVA's AOT via LLVM BEATS JIT for peak performance and eliminates warmup. Java needs JIT because it compiles to bytecode; NOVA compiles to native. AOT > JIT for latency-sensitive code (no warmup, no deoptimization). | WON |
| **Annotation processing** | ❌ NOT NEEDED | N/A | NOVA's automatic structural identity + `expand_derives` + comptime = annotation processing without annotations. The compiler IS the annotation processor. | WON |

**Can we beat Java?** Already do on performance (no GC pauses, no warmup),
on simplicity (no boilerplate, no getters/setters, no `AbstractFactoryFactory`), and on safety (no null
pointer exceptions — Option type). Java's only real advantage is ecosystem maturity, which is not a
language design problem.

**Verdict: ALREADY WINNING. Runtime reflection expansion is small polish.**

---

### 8. VS Erlang / Elixir — Fault Tolerance + Distribution

**What Erlang/Elixir does best:** 99.999% uptime, hot code swap, millions of processes, distributed nodes, "let it crash."

| Gap | Needed? | Possible? | NOVA Way | Effort |
|-----|---------|-----------|----------|--------|
| **Multi-carrier green scheduler** | ✅ SAME AS GO GAP | ✅ YES | Same solution — N carriers, work-stealing. Erlang's BEAM runs 1 scheduler per core; NOVA will too. | LARGE |
| **Supervisor strategies** | ⚠️ PARTIAL — have restart-on-crash | ✅ YES | Add `one_for_all` (if one child dies, restart all) and `rest_for_one` (restart children after the failed one). Pure NOVA library code on top of existing monitor/spawn. | SMALL |
| **Distributed node communication** | ⚠️ FUTURE — hard problem | ✅ YES but LARGE | The NOVA way: channels that transparently cross machine boundaries. `spawn_remote("node2", fn)` sends a closure to a remote NOVA runtime, returns a channel. Underneath: TCP + serialization. This is Phase 11+ work. | VERY LARGE |
| **Hot code swap (in-flight)** | ⚠️ NICE but rare need | ⚠️ VERY HARD | Different from hot-reload (file watching). True swap = replace a running function's code without stopping. Requires: function indirection table, versioned modules, GC of old code. Erlang does this because telecom switches can't restart. Most modern systems use blue-green deploy instead. | VERY LARGE |
| **Millions of processes** | ✅ ACHIEVABLE | ✅ YES | NOVA's `NovaSchedTask` is ~80 bytes + fiber stack. With 32KB stacks: 1M processes = ~32GB. With segmented/growable stacks (start 4KB, grow on demand): 1M processes = ~4GB. The NOVA way: start small, grow on demand. | MEDIUM |

**Can we beat Erlang?** PARTIALLY — for single-node fault tolerance, NOVA already has spawn + channel +
monitor + supervisor + let-it-crash. For distribution, Erlang has 30+ years of battle-tested protocols.
NOVA's approach: build distributed channels on top of the existing single-node primitives, so the
PROGRAMMING MODEL is identical. The hard part is the distributed runtime, not the language.

**Verdict: SINGLE-NODE = CLOSE TO PARITY. DISTRIBUTION = FUTURE (Phase 11+). M:N scheduler bridges the gap.**

---

### 9. VS Rust (additional) — Async Without Pain

**Special mention:** Rust's async is its WEAKEST point. `Pin<Box<dyn Future + Send + 'static>>` is
a meme for good reason. NOVA's green scheduler with transparent blocking IS the better answer.
This is a genuine INNOVATION that no mainstream language has gotten right:

- Go has goroutines but no type safety on channels and no fault tolerance
- Erlang has processes but no static types
- Rust has async but it's colored, complex, and infectious
- **NOVA has typed channels + green tasks + supervisors + zero coloring**

This is worth marketing as a HEADLINE feature. "Write blocking code. Get async performance. Keep type safety."

---

## IMPLEMENTATION PRIORITY (ordered by impact-per-effort)

### Tier 1 — DO NOW (highest leverage, each independently valuable)

| # | Item | Beats | Effort | Why now |
|---|------|-------|--------|---------|
| **1** | **LTO flag** (`-flto` in clang link step) | C by ~5-10% | 1 hour | Literally one flag. Free performance. |
| **2** | **Dict comprehensions** `{k:v for ...}` | Python polish | 1 day | Parser-only, same pattern as list comprehensions |
| **3** | **Supervisor strategies** (one_for_all, rest_for_one) | Erlang/Elixir | 1-2 days | Pure NOVA library code, no compiler change |
| **4** | **Stack alloc for non-escaping small structs** | C, Rust | 3-5 days | Escape analysis ALREADY EXISTS. Need: codegen to emit `alloca` for EA-proven-local small structs instead of `nova_rt_alloc_struct`. MASSIVE perf win for math/game code. |
| **5** | **Growable stacks** (start 4KB, grow on demand) | Erlang (1M processes) | 3-5 days | Currently fixed 32KB per fiber. 4KB start = 8x more green tasks per GB. |

### Tier 2 — DO NEXT (core competitive advantages)

| # | Item | Beats | Effort | Why next |
|---|------|-------|--------|----------|
| **6** | **M:N multi-carrier scheduler** | Go, Erlang | 2-3 weeks | THE unlock for concurrency dominance. N carriers (1 per core), per-carrier run queue, work-stealing. Channel ops need mutex (currently lock-free). |
| **7** | **Const evaluation** (compile-time expression eval) | C, Zig | 1 week | AST-level interpreter for `const` blocks. Eliminates runtime cost for lookup tables, config, math constants. |
| **8** | **Copy-on-write for large values** | Rust (zero-copy) | 1 week | Instead of deep-copy on channel send: RC the value, COW on first mutation. Preserves isolation semantics, eliminates copy cost for read-heavy patterns. |

### Tier 3 — DO LATER (reach + ecosystem)

| # | Item | Beats | Effort | Why later |
|---|------|-------|--------|----------|
| **9** | **WASM codegen target** | JavaScript (browser) | 4-6 weeks | LLVM WASM backend + runtime shim. Huge reach impact but needs stable core first. |
| **10** | **REPL** (JIT-compile each line via OrcJIT) | Python (adoption) | 2-3 weeks | Amazing for onboarding. Needs incremental compilation infra. |
| **11** | **Distributed channels** (cross-machine spawn) | Erlang | 6-8 weeks | TCP transport + serialization + node discovery. Phase 11. |
| **12** | **Segmented stacks** (goroutine-style growable) | Go, Erlang | 2-3 weeks | Replace fixed-size fiber stacks with guard-page + realloc. Needed for 1M+ processes. |

### Tier 4 — NICE-TO-HAVE (diminishing returns)

| # | Item | Beats | Effort | Why last |
|---|------|-------|--------|----------|
| **13** | Monomorphization for hot generic paths | C++, Rust | 3-4 weeks | LLVM's inliner handles 90% of cases. Only matters for polymorphic hot loops. |
| **14** | Hot code swap (in-flight) | Erlang | 4+ weeks | Blue-green deploy covers 99% of use cases. |
| **15** | SIMD intrinsics | C, C++ | 2-3 weeks | LLVM auto-vectorizes. Explicit SIMD is a niche power-user feature. |

---

## HONEST ASSESSMENT: What's REALLY Needed vs Nice-to-Have

### MUST HAVE to claim "outperforms everyone" (4 items):

1. **M:N scheduler** — without this, concurrency claim is hollow (single core only)
2. **Stack alloc for small structs** — without this, "C-level performance" has a visible asterisk
3. **WASM target** — without this, "runs anywhere" excludes the biggest platform (browsers)
4. **LTO** — free 5-10% performance, no reason not to

### GENUINELY NOT NEEDED (and here's why):

- **Borrow checker / lifetimes** — NOVA's process isolation IS the answer. Different model, aiming at the same guarantees.
- **Move semantics** — RC + elision + COW covers this without language complexity.
- **C++-style templates** — Type erasure + LLVM inlining achieves 90% of the benefit at 0% of the complexity.
- **`async`/`await` keywords** — The green scheduler IS async. No coloring. This is BETTER.
- **Java-style reflection** — Structural identity + comptime predicates > runtime reflection for almost all use cases.
- **Hot code swap** — Blue-green deploy is the modern answer. Only Erlang needs this (telecom switches).
- **`**kwargs`** — Breaks type inference. Named args already cover the use case.
- **REPL** — Amazing for adoption, but Python's REPL isn't why Python won. Libraries are. NOVA wins on "write once, fast everywhere."

### THE NOVA INNOVATION that NO other language has:

**Typed channels + green tasks + supervisors + zero async coloring + structural identity + process isolation = memory safety**

This is ONE coherent model that gives you:
- Go's concurrency (green tasks + channels)
- Erlang's fault tolerance (supervisors + monitors + let-it-crash)
- Rust's safety as the goal (process isolation = no data races, no UAF)
- Python's simplicity (zero annotations, code reads like English)
- C's performance (LLVM AOT, RC elision, stack alloc)

No other language has ALL FIVE. That's NOVA's moat.

---

## TIMELINE ESTIMATE

| Phase | Items | Duration | Result |
|-------|-------|----------|--------|
| **Week 1** | LTO + dict comprehensions + supervisor strategies | 3-4 days | Quick wins, visible polish |
| **Week 2-3** | Stack alloc (EA→codegen hookup) + growable stacks | 5-7 days | Perf parity with C for struct-heavy code |
| **Week 3-5** | M:N multi-carrier scheduler | 10-14 days | Go/Erlang-class concurrency |
| **Week 5-6** | Const eval + COW | 7-10 days | Zig-class comptime + Rust-class efficiency |
| **Week 7-10** | WASM target | 14-21 days | Browser reach, "runs anywhere" |

After Week 6: NOVA's core outperforms C (perf), Rust (simplicity), Go (fault tolerance), Python
(speed), Erlang (type safety), Java (everything), JS (no coloring), C++ (no complexity).

After Week 10: NOVA runs in browsers too. Game over.

---

## THE RULE

Every item above follows the verified gate:
- Edit → precheck → gen4 smoke → bootstrap reconverge → regression → commit
- Kill-on-timeout MANDATORY
- Production-grade always, no patches
- The NOVA way: genius compiler, zero annotations, beat everyone
