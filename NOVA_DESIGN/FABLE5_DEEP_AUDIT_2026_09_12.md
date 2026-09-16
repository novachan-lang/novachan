# NOVA Deep Audit — Fable 5 (2026-09-12)

Two Fable 5 agents audited `nova_compiler.nova` (36,215 lines) and `nova_runtime.c` (34,754 lines).
Coverage: ~60% of the runtime read directly; compiler audited by targeted section (type inference,
codegen, module resolution, LSP, toolchain). NOT a line-by-line exhaustive audit.

**50 total findings** across both files, prioritized by severity.

---

## ⬤ LEDGER — every finding, DONE or OPEN (authoritative; read this first)

Committed `85c7fdab`. **24 of 52 closed. 28 open.** Per-finding status below; the
individual `STATUS:` lines further down describe whether a finding was *previously
tracked*, NOT whether it is fixed — this table is the one that says fixed.

**✅ DONE (24)**

| Runtime (11) | Compiler (13) |
|---|---|
| R-01 term_decode varint overflow | C-02 field_index slot-0 default |
| R-02 repeat len*count overflow | C-03 method-suffix ambiguity |
| R-03 range n*sizeof overflow | C-04 match fall-through (warn/strict) |
| R-06 json int-keyed dict deref | C-05 interpolation W1002 |
| R-07 str_safe on 8 builtins | C-09 wasm post-link import audit |
| R-10 JSON number signed-overflow UB | C-11 strict unifier depth fail-closed |
| R-11 product/average/sum_by UB | C-13 farray null guard |
| R-13 localtime() N>1 race (10 sites) | C-13b **list_len null segfault** |
| R-17 shuffle rand() | C-13c **field_get/field_set null segfault** |
| R-18 monitor realloc unchecked | C-14 liveness fixpoint cap |
| R-23 dict/intern hash seeding | C-17 --old backend deleted |
| | C-18 cache key honours build flags |
| | + stage-1b Docker gate gap (CI integrity) |

### ⬤ BATCH 2 + 3a RESULTS (arcs 7-8)

**Batch 2 — concurrency (all 5 DONE, arc 7 green incl. N>1 at CARRIERS=4/8):**
R-09 ProcessInfo UAF · R-14 channel teardown (defers while waiters exist; destroys BOTH
condvars — `not_full` was never destroyed, leaking one per channel; releases queued items)
· R-15 recv_timeout green path (poll-yield; deliberately did NOT invent a timed-park
primitive — two waiter lists for one task is a double-wake hazard) · R-16 wake-spin
backoff · R-19 futures leak.

**Batch 3a — type checker:**
- **C-12 DONE** — `NOVA_EXPLAIN_ANY=1` reports the 6 most informative points where the
  checker gives up and widens to `any`. Env-gated: unset ⇒ byte-identical behaviour.
- **C-10 SKIPPED, deliberately** — narrowing `bool` vs int/float requires a "condition
  context" signal the unifier DOES NOT HAVE; implementing it means threading new context
  through `ti_unify`. Second hazard found: `assert()` is typed `fn(bool, string)`, so any
  legacy `assert(some_int, msg)` would flip from accepted to a hard error — an
  unenumerable caller class. Reported rather than guessed. **Still OPEN.**
- **C-06(a) DONE** — imported-module parse errors were collected and NEVER READ; a syntax
  error in a dependency silently dropped its functions, surfacing as an unrelated E1002 or
  link error far from the cause. Now fatal, naming the module.
- **C-06(b) DONE — after removing the phantom import it exposed.** An unresolved TRANSITIVE
  import was silently skipped (the top level correctly errored). Turning the check on
  revealed a REAL defect in the shipped tree: `prism/ui/prism_ui_header.nova`, its
  `nova-compiler/lib/` copy, and BOTH KATs each carried `import prism_link` — **no such
  module exists anywhere**. The module defining `prism_link()` is `prism_interact`, which
  all four files ALREADY import on the line directly above, and none referenced the
  phantom. Dead line removed from all four; the check then landed. *The defect was found
  only by trying to enable the check — which is the argument for the check.*
- **C-06(c) NOT ATTEMPTED** — type-checking imported BODIES is a large change that would
  reject code corpus-wide. Still OPEN.

### ⬤ BATCH 3b + TOOLCHAIN (awaiting arc 9)

- **C-07 DONE** — indexing returns the REAL element/value type (`list<T>`→T, `dict<K,V>`→V,
  string→string) instead of `nt_any()` unconditionally. The walked types were already being
  COMPUTED for checking and then thrown away. Safety argument (traced, not assumed):
  `ti_unify_d` treats a concrete `any` as a silent no-op and an unresolved var simply binds,
  so the ONLY new rejection surface is two already-concrete incompatible types meeting.
  Newly caught: `names[0] + 1` on `list<string>` (was silently accepted via `any`),
  and `xs[0].emial` typos on `list<Todo>` (now a real "no such field" error).
- **C-08 DONE** — lambdas now infer as `nt_fn([params], body)` with a pushed scope and fresh
  vars per param, instead of `nt_any()`. All HOF/callback code (map/filter/every Prism
  callback across ~55k lines) becomes visible to the checker for the first time.
  Verified `map(xs, fn(x) x + 1)` still checks by tracing the stdlib scheme. Non-ident
  params (tuple-destructure edge cases) still fall back to `nt_any()`.
- **C-19 DONE** — package manager integrity. `sha256()` exists as a builtin, so real content
  hashing was possible: per-package `hash = "sha256:..."` in the lockfile, verified on EVERY
  build; `pkg_version` now actually selects content (versioned registry layout); marker-file
  hit no longer skips verification; the `raw/main` moving-branch fallback now fetches the
  requested ref and PINS whatever ref resolved. Fails ONLY on a genuine mismatch — a missing
  lockfile or missing hash proceeds exactly as before.
- **C-25 DONE (float only — deliberately narrower than first specified).** The original
  instruction was to emit pointer DWARF types for strings/structs. That would have been a
  REGRESSION: `nova_lldb.py` registers its structural pretty-printer BY DWARF TYPE NAME
  (`nova_value`) and decodes via the heap RC-header at runtime, so strings/lists/structs
  already render correctly. Retyping them would rename them away from `nova_value` and
  break the working summary. Only FLOAT slots lack a header — that is the actual mechanism
  behind "a float shows as a bit pattern" — so only floats got `DW_ATE_float`.
  `NOVA_DWARF_VARS`-off output stays byte-identical (CI gates exactly this).

### ⛔ R-22 ATTEMPTED AND REVERTED (arc 13, 2026-09-14) — read before retrying

Per-carrier allocation magazines were fully implemented — all four pieces, including the
thread-exit handoff (`FlsAlloc` callback on Windows / `pthread_key_create` destructor on
POSIX → `nova_oa_mag_reclaim`) that was the reason this was deferred in the first place.
Both targets compiled clean. Reconverge passed byte-identical.

**It still FAILED the N>1 gate, and not marginally:**
```
FAIL green_scale_test @ N=4 iter 1,2,3   (3/3 — deterministic)
FAIL green_scale_test @ N=8 iter 1,2,3   (3/3 — deterministic)
FAIL showcase_concurrency_test @ N=8 iter 1  (1/3 — intermittent)
=== N>1 GATE FAILED: 7 problem(s) ===
```

REVERTED rather than debugged. This is the documented standard for allocator work: a
subtly broken allocator produces corruption that surfaces weeks later as unrelated bugs,
so a red N>1 gate is a stop signal, not a puzzle to push through under time pressure.

**What this proves for the next attempt** — and it is worth more than the code was:
- Compiling clean, reconverging byte-identical, and passing single-threaded tests are ALL
  insufficient signals for this change. The design review said the hard part was thread-exit
  handoff; the handoff was implemented and it STILL broke. So the defect is elsewhere —
  most likely in the alloc/free fast-path interaction with concurrent carriers, or in a
  block being visible to two magazines at once.
- 3/3 determinism at N=4 means it reproduces trivially: `green_scale_test` at
  `NOVA_CARRIERS=4` is the minimal repro. A retry should start there, under ASAN, BEFORE
  writing any code.
- The reclaim splice itself was reviewed and looks sound (whole chain spliced under the
  lock, O(1) per class, `free(m)` pairing plain `malloc`, no recursion into the allocator).
  Do not assume that is where the bug is.

The 7-step design outline remains valid and is unchanged; what it now also has is a
**failing test to develop against**, which it did not have before.

### ⚠ NEW FINDINGS (not in the original 52 — found while fixing, 2026-09-13)

**N-01. A user enum with a variant named `Ok` is SILENTLY MIS-DISPATCHED today.**
The name-based Ok/Err/Some/None handling is smeared across ~6 sites with **mutually
inconsistent** shadowing rules: inference (`~19733`) is shadow-sensitive and types the
value as the USER enum, but expression lowering (`~13361-13372`) treats Ok/Err/Some/None
as "ALWAYS built-in" for an unmarked pattern and emits the builtin sum-tag compare.
So such a match is typed one way and lowered another — wrong arm, no diagnostic.
Other sites: exhaustiveness `~19917` (shadow-sensitive), statement lowering `~14471`,
`~14758`, `~13601`. **Deliberately NOT half-fixed**: patching inference alone de-syncs it
from exhaustiveness and yields spurious "missing variant" errors. Needs ONE coordinated
change across all six sites, with a KAT per site. OPEN.

**N-02. `catch` cannot carry a non-string error payload — runtime, pre-existing.**
Codegen fills the catch variable via `load_error_msg` → `nova_rt_take_error_msg()`
(`nova_runtime.c:234`). It returns string payloads correctly, but `strlen`-wraps a STRUCT
payload into a garbage fat string and would segfault on an INT payload. C-24 made the
static typing honest (catch binds the real `E` of `Result<T,E>`), but the runtime path
must deliver the raw payload before non-string `E` is actually usable. The typing is
therefore correct-but-ahead-of-the-runtime. OPEN.

**⬜ OPEN (28 original + 2 new)** — nothing below has been touched

| Tier | Findings | Why still open |
|---|---|---|
| **Mechanical, ready to do** | R-04 (OOM-path, ~12 sites), R-05/C-15 (pthread_create), R-08 (container find_tag guards), R-12 (sum_float boxed), R-18-adjacent, R-20 (spawn leak) | Straightforward; each needs its own probe + an arc. R-04 is one batch. |
| **Bounded but delicate** | R-09 (ProcessInfo UAF), R-14 (channel teardown), R-15 (recv_timeout carrier stall), R-16 (wake spins), R-19 (futures leak), C-16 (const_fold escape), C-20 (trait conformance), C-24 (catch error types) | Concurrency/lifetime work — RED tier, full arc each, adversarial review warranted. |
| **Correctness, wide blast radius** | C-06 (imported bodies unchecked), C-07 (indexing → any), C-08 (lambdas untyped), C-10 (bool unifies with numerics), C-12 (any-widening lattice) | Each changes what the type checker ACCEPTS, so each can red thousands of tests. Do one at a time. |
| **Architectural (multi-day each)** | C-01 (tagged values), C-21 (per-module compilation), C-23 (monomorphization), C-22 (compiler-backed LSP), R-21 (epoll/kqueue/IOCP), R-22 (per-carrier alloc) | Genuine rewrites. C-01 changes the representation of every value in the language. Not startable as a session tail-end task. |
| **Polish / ecosystem** | R-24 (O(n²) hot spots), R-25 (HTTP/WS/IPv6), C-19 (package integrity), C-25 (typed DWARF) | Real but non-blocking. C-19 matters before any third-party ecosystem exists. |

**Recommended next batch** (one arc, mechanical, high value): R-04 + R-08 + R-12 + R-20.
The correct OOM/guard patterns already exist in-file; this is applying them uniformly.

---

## ⬤ STATUS 2026-09-12 — FIXES APPLIED & VERIFIED

23 fixes landed (12 runtime + 11 compiler). Reconverge `gen5.ll == gen6.ll` PASSED.
Each fix was verified by a test exercising the real failure path **with a negative control**,
so none can pass vacuously:

| Fix | Proof it works | Negative control |
|---|---|---|
| C-04 match fall-through | warns / panics under strict | normal matches unaffected |
| C-05 interpolation | W1002 fires on typo | literal braces + real vars stay clean |
| R-02 `repeat` overflow | `overflow_len=0` | `repeat("ab",3)` = `ababab` |
| R-03 `range` overflow | `overflow_len=0` | `range(5)` = 5 elements |
| R-06 json | correct output | nested list serializes correctly |
| C-13b `len(null)` | returns 0, no segfault | normal `len()` unchanged |

### ⚠ C-04 REVISED — warn by default, fatal on demand

The first cut panicked unconditionally. That **broke real code**: PRISM's caps KAT
deliberately forges an out-of-range enum tag and documents the empty name it gets back
(`[known compiler gap, not scored] ... kind_name=''`). Panicking there is defensible in
the abstract but is a breaking change for an existing corpus written against the old
fall-through. Final design (`nova_rt_match_fail`):

- **default** → name the site on stderr, then RETURN (caller's IR already stores the old
  `0`, so behaviour is byte-for-byte pre-check). Existing code keeps working.
- **`NOVA_MATCH_STRICT=1`** → panic. The strict end-state once a corpus is clean.

Mirrors `NOVA_TI_STRICT`'s opt-out shape, phased the other way because the corpus predates
the check. The win over the ORIGINAL behaviour is **visibility**: the fall-through is no
longer silent. Honest limitation: warn-and-continue still lets a corrupt value flow on.

### ⛔ TWO PROCESS FAILURES WORTH MORE THAN THE BUGS

**1. R-13 broke the wasm build; only native was checked.** `localtime_r` does not exist in
the freestanding wasm shim (`nova_runtime_wasm.c` has `localtime` only), so wasm failed to
compile while native was clean. Fixed with a `__wasm__` branch (wasm32 is single-threaded,
so the race the reentrant variant prevents cannot occur). **Rule: every runtime edit must be
compiled for native AND `--target=wasm32` before it is called done.**

**2. The gate that should have caught it cannot run.** `_posix_typecheck.ps1` — whose whole
job is "compile the branches Windows never compiles", explicitly including wasm32 — does
`exit 0` when Docker is unavailable, **before** reaching its wasm32 check, which needs no
Docker at all. On this machine that check has therefore never run. Same class as the
stage-2k exit-code bug the CI already documents: *a gate that cannot run is a decoration*.
**NOT YET FIXED** — move the wasm carve above the Docker probe.

### ✅ C-13b SIBLING FAMILY — ALL 9 SITES CLOSED (probed, not assumed)

Every site was given a null-reachability PROBE rather than a blanket guard. This mattered:
blanket-patching would have put a branch in `strcmp` on every string comparison in the
language to fix bugs that **do not exist**, while the two that do exist were real segfaults.

| Site | Op | Verdict |
|---|---|---|
| 24601 | `eq` (str) | SAFE — `s == "x"` on a null string returns false |
| 24663 | `neq` | SAFE |
| 24721 | `lt` | SAFE |
| 24754 | `le` | SAFE |
| 24787 | `gt` | SAFE |
| 24820 | `ge` | SAFE |
| 25357 | `field_get` | **CRASHED — FIXED** (C-13c). Null now yields 0 |
| 25380 | `field_set` | **FIXED** (C-13c). Write to null is dropped |
| 25550 | `copy` | SAFE — `copy(null)` returns a 0-field value |

Repro for the two real ones: `fn f() -> Point` returning `null`, then `f().px` — segfaulted
before the guard, returns 0 after. Negative control (`p_field_ok`) confirms ordinary int/float/
string field reads and writes are still exactly correct, and the CI perf gate confirms
`_perf_gate_struct -- 4 native ops, 0 dynamic`, i.e. the added branch costs nothing (LLVM folds it).

### ✅ THE STAGE-1B GATE GAP — FIXED AND PROVEN BOTH WAYS

`_posix_typecheck.ps1`'s wasm32 carve now runs ABOVE the Docker probe (it never needed a
container). Verified in both directions, because a gate that cannot fail is worthless:
- sabotage (reintroduce `localtime_r`) → `FAIL wasm32 freestanding carve`, exit 1, error named
- revert → `PASS`, exit 0

`$fail` was also moved to the top; the POSIX loop used to re-zero it, which would have
discarded the wasm result.

### Not fixed / not verified
- **`_kat_prism_runtime` link failure** — PRE-EXISTING and unrelated: proven by building it with
  the pre-change compiler (identical `prism_dom_*` undefined symbols). The file is UNTRACKED WIP;
  its header says it should run natively, but `import prism_runtime` pulls in DOM externs that do
  not exist off-wasm, so it cannot link. The author's stated intent was never achieved.
- All Priority-3 architectural items (epoll netpoller, per-carrier allocation, monomorphization,
  per-module compilation, tagged values) remain open — these are multi-day projects, untouched.

---

## PART A — RUNTIME (`nova_runtime.c`) — 25 Findings

### A1. MEMORY SAFETY — Attacker-Reachable Heap Corruption

**R-01. `term_decode_value` — varint length + `malloc(n+1)` integer overflow (CVE-class)**
- WHERE: `nova_runtime.c:7390-7398` (STR) and `:7409-7414` (DICT key)
- WHAT: `n = ntr_varint(r)` is attacker-controlled up to 2^64-1. `malloc((size_t)n + 1)` with `n == SIZE_MAX` wraps to `malloc(0)`, succeeds, then loop writes past end forever. This codec is the wire format for `remote_send`/`node_send` — network-facing.
- FIX: Validate every decoded length against `r->len - r->pos` before allocating.
- STATUS: **NEW — not previously tracked**

**R-02. `nova_rt_repeat` — unchecked `len * count` multiply**
- WHERE: `nova_runtime.c:3481`
- WHAT: `size_t total = len * (size_t)count;` with no overflow check. `repeat("16-byte-string!!", 1<<60)` wraps `total` to 0, allocates 1 byte, memcpys 2^64 bytes. Reachable from dynamic `*`: `nova_rt_mul` routes `string * int` here.
- FIX: Use `nova_size_mul_ok` (already exists at `:2595`).
- STATUS: **NEW — not previously tracked**

**R-03. `nova_rt_range` / `nova_rt_range_from_to` / `nova_rt_list_create_filled` — unchecked `n * sizeof(int64_t)`**
- WHERE: `nova_runtime.c:5135, 5149, 2902-2904`
- WHAT: `range(1<<61)` computes `n * 8` which wraps, mallocs a tiny buffer, writes `n` elements. `nova_rt_list_filled` (`:4862`) caps at 10M — these three don't.
- FIX: Same `nova_size_mul_ok` guard + sane element cap.
- STATUS: **NEW — not previously tracked**

**R-04. OOM-path corruption: container growth updates `cap` before checking the new buffer**
- WHERE: Multiple sites:
  - `nova_rt_list_append` (`:2925-2931`)
  - `list_insert` (`:3139`)
  - `list_append_fraw` (`:3026`)
  - `list_concat` (`:5113`)
  - `list_slice` (`:5346`)
  - `dict_maybe_grow` (`:2532`)
  - `nova_rt_dict_set` (`:5473-5481`) — three parallel arrays; vals grows but hashes fails = arrays disagree
  - `channel_enqueue` (`:8211-8221`) — unchecked malloc while holding channel lock = deadlock after crash
  - `jbuf_init`/`jbuf_append` (`:6890-6903`)
  - `hbuf_append` (`:15370-3`)
  - `nova_rt_list_to_str` (`:3264, 3273, 3285`)
- WHAT: On malloc failure, `data == NULL` and `cap` is already doubled. Next operation null-derefs.
- FIX: Grow into a temp, check, only then commit cap. Template: `nova_rt_intlist_to_str` (`:3320-3325`).
- STATUS: **Partially known** (quality-standards.md says "every malloc has a failure path") but sites not enumerated

**R-05. `pmap`/`pfilter`/`pfor` — thread-creation results unchecked**
- WHERE: `nova_runtime.c:13061-13074, 13117-13130, 13185-13198`
- WHAT: `pthread_create`/`CreateThread` return values ignored. On failure: `pthread_join` on uninitialized `pthread_t` is UB; unwritten `output[]` entries get `nova_rc_inc` on random heap values.
- FIX: Check creation; on failure run that chunk inline.
- STATUS: **Known** — in 2026-09-04 runtime audit (9 findings), still unfixed

**R-06. `json_stringify_value` / `term_encode_value` assume dict keys are C strings**
- WHERE: `nova_runtime.c:6982, 7310`
- WHAT: `json_stringify_str(b, (const char*)d->keys[i])` walks `while (*s)`. Int-keyed dict `{1: "x"}` dereferences integer 1 as a `char*` = segfault or heap leak.
- FIX: Route keys through `nova_rt_elem_to_str` with a tag check.
- STATUS: **NEW — not previously tracked**

**R-07. Guard-drift: string/IO builtins take raw handles with no `nova_str_safe`**
- WHERE: Multiple functions that skip the tag check sibling functions use:
  - `nova_rt_rpartition` (`:4973-4977`) — raw `strlen(d)`, while `partition` above uses `nova_str_safe`
  - `nova_rt_parse_int`/`parse_float` (`:6412-6421`) — `atoll` on raw handle
  - `nova_rt_system` (`:6142`)
  - `nova_rt_mkdir`/`mkdir_p`/`path_exists` (`:6337+`)
  - `nova_rt_udp_send` (`:17387`)
  - `nova_rt_proc_write_stdin` (`:6231`)
  - `nova_rt_write_file`/`append_file` (`:6581+`) — `strlen(c)` on raw handle
  - `nova_rt_env` (`:12554`)
- FIX: One sweep replacing `(const char*)(uintptr_t)x` with `nova_str_safe(x)`.
- STATUS: **Extends known pattern** — some documented, many new sites

**R-08. Guard-drift: container builtins skip the find_tag check core accessors have**
- WHERE:
  - `nova_rt_list_get` (`:3071`) / `list_set` (`:3090`) — no tag/NULL guard
  - `nova_rt_list_map`/`filter`/`any`/`all`/`find`/`count` (`:5228-5333`) — cast and deref unconditionally
  - `nova_rt_dict_del` (`:5608`) — no dict guard
  - `nova_rt_bytes_get`/`bytes_set` (`:19168/19174`) — cast raw
  - `dict_get_concat2`/`set_concat2` (`:5637/5671`) — guard nothing
  - Channel ops (`channel_send` `:8236`) — `EnterCriticalSection` on whatever handle points at
- FIX: Same one-line `if (nova_mem_find_tag(...) != NOVA_MEM_X) return safe_default;` already used 173+ times elsewhere.
- STATUS: **NEW enumeration** of known pattern

**R-09. `NovaProcessInfo` lifetime — UAF by API sequence**
- WHERE: `nova_runtime.c:12923-12932` (`wait_all` frees proc structs), `:12840` (`monitor`), `:12896` (`exit_reason`)
- WHAT: After `wait_all`, the spawn handle is still a live NOVA value. Calling `monitor(p)` or `exit_reason(p)` on it is use-after-free. Also `proc_wait` (`:6259/6323`) frees `ph` — calling twice is double-free.
- FIX: Generation-encode OS-pool handles (like green-task `nova_task_encode`).
- STATUS: **NEW — not previously tracked**

### A2. UNDEFINED BEHAVIOR

**R-10. JSON number parsing — signed overflow UB on attacker input**
- WHERE: `nova_runtime.c:6780`
- WHAT: `val = val * 10 + (p->src[i]-'0')` in `int64_t`. A JSON body with `99999999999999999999999999` is signed-overflow UB on the network-input path.
- FIX: Accumulate in `uint64_t` or saturate past 19 digits.
- STATUS: **NEW — not previously tracked**

**R-11. Aggregate builtins still do raw signed arithmetic**
- WHERE: `nova_rt_list_product` (`:4346`), `list_average` (`:4245`), `list_sum_by` (`:4786`), `iter_sum` (`:21008+`)
- WHAT: `nova_rt_add/sub/mul` were fixed to cast through `uint64_t`; these were missed. Cross-platform divergence possible.
- FIX: Same `(int64_t)((uint64_t)a * (uint64_t)b)` cast.
- STATUS: **NEW — not previously tracked**

**R-12. `nova_rt_list_sum_float` computes garbage on boxed floats**
- WHERE: `nova_runtime.c:4224-4234`
- WHAT: Never checks `nova_is_box`; a boxed float element's pointer bits are reinterpreted as a double (~1e-310 denormal ~ 0). `sum([1.5, 2.5])` on boxed representation returns ~0.0 silently.
- FIX: Route elements through `nova_elem_to_double` (already exists at `:1781`).
- STATUS: **NEW — not previously tracked**

### A3. THREAD SAFETY

**R-13. `localtime()` — non-reentrant, raced by every datetime builtin**
- WHERE: `nova_runtime.c:21313, 21329, 21335, 21341, 21347, 21353, 21359, 21365, 21371, 23675`
- WHAT: `localtime` returns shared static `struct tm`. Two carriers formatting timestamps = torn dates.
- FIX: `localtime_r` (POSIX) / `localtime_s` (Windows). ~10 sites.
- STATUS: **NEW — not previously tracked**

**R-14. Channel teardown vs. blocked threads**
- WHERE: `nova_runtime.c:14482-14507`
- WHAT: `nova_rc_free` destroys mutex with no check that threads are blocked in `pthread_cond_wait`. Destroying a mutex others hold = UB. Also never destroys `not_full` condvar.
- FIX: Refuse to free channel with non-empty waiter lists; destroy both condvars.
- STATUS: **NEW — not previously tracked**

**R-15. `nova_rt_channel_recv_timeout` not green-aware — stalls a whole carrier**
- WHERE: `nova_runtime.c:8831-8878`
- WHAT: No `nova_sched_in_task()` path. A green task calling `recv_timeout(ch, 30000)` blocks the carrier OS thread for up to 30s, freezing all other green tasks on that carrier.
- FIX: Add park-with-deadline green path.
- STATUS: **NEW — not previously tracked**

**R-16. Unbounded wake-spins under channel lock**
- WHERE: `nova_runtime.c:10473, 10486, 10585, 10733, 11189, 17189`
- WHAT: `while (!t->park_committed) { }` — raw spin with no pause/backoff, executed while holding `ch->lock`. Priority-inversion livelock under load.
- FIX: `_mm_pause`/`YieldProcessor` in loop + bounded-spin-then-yield fallback.
- STATUS: **NEW — not previously tracked**

**R-17. `rand()` — thread-unsafe, biased, used for user-facing randomness**
- WHERE: `nova_runtime.c:4373` (shuffle), `:12624` (random_int)
- WHAT: `rand() % (i+1)` — modulo bias + data race on shared PRNG state at N>1. Seeded with `time(NULL)`.
- FIX: Per-thread xoshiro (runtime already ships `nova_rt_rng_*` at `:13294`).
- STATUS: **NEW — not previously tracked**

**R-18. Monitor-list `realloc` unchecked**
- WHERE: `nova_runtime.c:12833, 12852, 12865`
- WHAT: `gt->monitors = realloc(...)` then immediate deref. OOM = null-deref + leak of old list.
- FIX: Standard temp-check-commit.
- STATUS: **NEW — not previously tracked**

### A4. RESOURCE LEAKS

**R-19. Futures leak permanently**
- WHERE: `nova_runtime.c:21075-21084`
- WHAT: Every future pinned immortal (extra rc_inc). Each `async()` permanently leaks `sizeof(NovaFuture)` + a mutex+condvar. Server doing `async` per request grows unbounded.
- FIX: Generation-handle pool (like green-task slot-map).
- STATUS: **NEW — not previously tracked**

**R-20. `nova_rt_spawn` past `MAX_PROCESSES` silently leaks and orphans**
- WHERE: `nova_runtime.c:12766-12775`
- WHAT: If registry full, proc not registered but IS enqueued. `wait_all` never frees it. No error reported.
- FIX: Report failure or grow the table.
- STATUS: **NEW — not previously tracked**

### A5. PERFORMANCE / SCALABILITY

**R-21. The netpoller is `select()` — hard ~1024 fd wall, O(n) per poll**
- WHERE: `nova_runtime.c:10617-10743`
- WHAT: Above 1024 concurrent sockets on Linux, the runtime degenerates into a 1kHz spurious-wake busy loop. Waiter list is a linked list scanned under `g_sched_lock` on every poll.
- FIX: `epoll` (Linux) / `kqueue` (macOS) / IOCP (Windows) backend. **#1 item for real frameworks.**
- STATUS: **Known** (tracked in code comments), unfixed

**R-22. One global lock in front of every allocation**
- WHERE: `nova_runtime.c:837-887` (`nova_oa_alloc`/`nova_oa_free`)
- WHAT: Every RC-heap allocation serializes on `g_oa_lock`. Multicore scaling wall.
- FIX: Per-carrier magazine caches on the size-class freelists.
- STATUS: **Known** (architectural), unfixed

**R-23. Unseeded FNV-1a + linear probing = hash-flood DoS**
- WHERE: `nova_runtime.c:5416, 2328, 4392`
- WHAT: Fixed public basis. Attacker precomputes colliding keys, drives `dict_set` probe chain to O(n) per insert = O(n^2) per request. Forge keys HTTP headers/JSON by these dicts.
- FIX: Per-process random seed folded into basis at `nova_rt_init`.
- STATUS: **NEW — not previously tracked**

**R-24. O(n^2)/O(n) stdlib hot spots**
- WHERE: Multiple:
  - `nova_rt_dict_get_or` (`:4873`) / `dict_has_key` (`:4882`) — linear scans ignoring hash index
  - `nova_rt_list_unique` (`:3553`) — O(n^2)
  - `list_frequency` (`:4032`) — linear rescan per element
  - `dict_eq` (`:7999`) — O(n*m)
  - `list_sorted_by` (`:4170`) — insertion sort O(n^2) while `list_sort` uses qsort
  - `nova_rt_dict_del` (`:5625`) — shift + full index rebuild O(n) per delete
  - `term_encode`/`decode` (`:7358, 7430`) — one byte per call through `bytes_set`/`bytes_get`
- STATUS: **Partially known** (set builtins O(n) tracked), many new sites

**R-25. HTTP/WS protocol-layer gaps**
- WHERE: `nova_runtime.c:17694/17734, 26626, 26614, 16769/16838`
- WHAT:
  - Hard 64KB POST body cap — silently truncated, no 413
  - `Content-Length` parsed with `atol`, mixed-case variants missed
  - WebSocket: no ping/pong, no fragmented frames (FIN=0), binary frames truncate at NUL
  - `ws_send` uses `strlen` — can't send binary
  - TCP is IPv4-only (`AF_INET` hardcoded) — no IPv6 anywhere
- STATUS: **Partially known**, IPv6 gap is **NEW**

---

## PART B — COMPILER (`nova_compiler.nova`) — 25 Findings

### B1. SOUNDNESS — Silent Wrong Results

**C-01. The `any` value model decides int-vs-pointer by ADDRESS SNIFFING**
- WHERE: `nova_compiler.nova:21957-21966` (self-documented); `nova_runtime.c:1438` (`nova_mem_find_tag`), `:233` (`nova_is_readable_str`)
- WHAT: Every `any`-typed operation classifies an i64 as pointer-or-integer by heap-range heuristics. Already produced real corruption 3 times (macOS reconverge divergence, int-equal-to-literal-address, bitwise-op untyped-result).
- FIX: Migrate `any` to tagged representation (low-bit tagging or NaN-boxing). Staged migration.
- STATUS: **Known** (documented extensively), unfixed — THE deepest soundness risk

**C-02. `get_field_index` returns slot 0 for unknown field — silent wrong-memory access**
- WHERE: `nova_compiler.nova:9535-9538`; aggravated by global last-wins `field_map` (`:26430`)
- WHAT: Missing field name yields index 0. Access compiles and reads the wrong field. Silent data corruption.
- FIX: Make unknown-field a hard compile error; per-struct slot maps only; delete global fallback.
- STATUS: **Known pattern** (field-slot collision tracked), but slot-0 default NOT tracked as a finding

**C-03. Method dispatch by bare suffix, unconditional overwrite in main module**
- WHERE: `nova_compiler.nova:26573-26576` (no ambiguity check) vs import path (`:29788-29804`, which drops ambiguous suffixes)
- WHAT: Two local types each defining `.size()` — one silently wins. Unresolvable method names become invented `nova_rt_*` symbols that fail at LINK, not type-check.
- FIX: Apply import path's ambiguity-drop to main module; replace `nova_rt_<name>` fabrication with compile error.
- STATUS: **Partially known** (`nova_rt_sql` class tracked), ambiguity-overwrite is **NEW**

**C-04. Match fall-through silently yields default value; exhaustiveness has 3 holes**
- WHERE: `nova_compiler.nova:19825-19890`; comment at `:19733-19734`
- WHAT:
  - (a) Guards ignored by outer check — `Ok(x) if x > 0 => ..., Err(e) => ...` passes as exhaustive; `Ok(-1)` falls through
  - (b) Non-enum subjects have no check and no trap — int/string match with no matching arm produces 0/""
  - (c) Bare const identifier in pattern binds instead of comparing — first arm always wins, zero warnings (Trap 17)
- FIX: Emit `nova_rt_panic("unmatched match")` default block; count guarded arms as non-covering; make const-pattern a compile error.
- STATUS: **Known** (Trap 17 tracked, const-bind tracked), guard bypass and non-enum fall-through are **NEW**

**C-05. String interpolation parts never type-checked — `"{typo}"` compiles and prints 0**
- WHERE: `nova_compiler.nova:18291-18298` (deliberately skipped with tracking comment)
- WHAT: Bypasses identifier resolution inside strings. Already cost a real bug (prism_route).
- FIX: Infer each part; bare identifier that fails lookup = E1002 with "\{" hint.
- STATUS: **Known** (tracked in memory + code comment), unfixed

**C-06. Imported module bodies never type-checked; parse errors discarded**
- WHERE: `nova_compiler.nova:20228-20260` (signature-only registration); `:20227-20228` (parse errors collected into `mod_pe`, never read)
- WHAT: Syntax error in dependency makes its functions silently vanish. Type error inside dependency invisible until standalone compilation. Missing transitive import silently ignored (`:29744-29753`).
- FIX: Propagate `_mpe`; error on unresolved transitive imports; run full inference per module with cached typed-interface file.
- STATUS: **NEW — not previously tracked as a formal finding**

**C-07. Every indexing expression types as `any` — element type thrown away**
- WHERE: `nova_compiler.nova:18723-18760`
- WHAT: The `index` branch checks the key type, then `return nt_any()` unconditionally. `iwp[0]`/`iwp[1]` (list element / dict value types) computed but never returned. `xs[i] + 1` on `list<string>` compiles.
- FIX: Return the walked element/value type. Days, not weeks.
- STATUS: **NEW — not previously tracked as a formal finding**

**C-08. Lambdas are completely untyped**
- WHERE: `nova_compiler.nova:18786-18791`
- WHAT: `lambda` branch checks only for `?`-in-lambda, then `return nt_any()`. Neither params nor body inferred. All HOF code invisible to checker.
- FIX: Infer as `nt_fn([fresh...], body_t)` with params in pushed scope.
- STATUS: **NEW — not previously tracked as a formal finding**

**C-09. WASM links with `--allow-undefined` — missing runtime symbol silently returns 0**
- WHERE: `nova_compiler.nova:34968`
- WHAT: Any `nova_rt_*` the wasm runtime doesn't provide becomes an import stub returning 0. Programs run and produce wrong values.
- FIX: Scan wasm import section post-link; fail on unexpected `env.nova_rt_*` imports.
- STATUS: **Known** (tracked in memory), unfixed

**C-10. `bool` unifies with `int` and `float` — annotations meaningless**
- WHERE: `nova_compiler.nova:16350-16355`
- WHAT: `let flag: bool = 3.14` type-checks. Erases the value of writing an annotation.
- FIX: Make bool unify with numerics only in condition position.
- STATUS: **Known** (tracked in memory: "a bool CANNOT be type-validated"), unfixed

### B2. FAIL-OPEN CHECKING

**C-11. Silent fail-open bailouts in the unifier, even in strict mode**
- WHERE: `nova_compiler.nova:16249-16251` (depth>50 silent return), `:15856-15858` (`ti_walk_depth` >500 returns `nt_any()`), `:16257-16259` (non-strict budget 5000 stops silently)
- WHAT: Strict-mode budget correctly fails CLOSED at 1M, but depth bound stays silent. Nested 51+ constructors pass unchecked.
- FIX: In strict mode, report depth exhaustion as an error.
- STATUS: **NEW — not previously tracked**

**C-12. The `any`-widening lattice silently disables checking at every join point**
- WHERE: ~430 `nt_any()` sites across the file
- WHAT: Heterogeneous returns widen to `any`; ambiguous method-name call -> `any`; `?` on non-Result -> `any`; tuple destructuring -> `any`; `ti_apply` maps every unresolved var to `any`. No way to see where checking stopped.
- FIX: `--explain-any` mode listing every point where checker introduced `any`.
- STATUS: **NEW — not previously tracked**

**C-13. Float-array fast path dereferences list header before validating pointer**
- WHERE: `nova_compiler.nova:24117-24125`
- WHAT: `inttoptr` then unconditional `load` at +8/+24. NOVA's `null` IS 0; a zero or stale "list" segfaults at address 8 with no diagnostic.
- FIX: Prepend `icmp ne i64 harg, 0` branching to slow path.
- STATUS: **NEW — not previously tracked**

**C-13b. `list_len` emits an inlined size load with NO null guard — `len(null)` segfaults**
- WHERE: `nova_compiler.nova:25481` (`op == "list_len"` in the IR emitter)
- WHAT: emits `inttoptr` → `getelementptr i64, ptr, i64 1` → `load` directly on the handle.
  A `0` handle (NOVA's `null` IS `0`; the runtime also returns `0` for a refused/over-cap
  allocation) loads from address 8 → SIGSEGV with no diagnostic. The runtime's
  `nova_rt_list_len` is fully guarded (`if (!p || find_tag(p) != NOVA_MEM_LIST) return 0`)
  — the compiler simply never calls it, so the guard is dead code on this path.
- WHY: same bug class as C-13, different emitter. `len()` is one of the hottest calls in
  the language (every loop bound), so the blast radius is wide.
- HOW IT WAS FOUND: **not by the audit** — by verifying the R-03 fix. Capping `range(huge)`
  to a `0` handle made this pre-existing latent crash reachable, which is exactly what a
  verification pass with a negative control is for. Pre-existing, not introduced by R-03.
- FIX APPLIED: null test → fast path (inlined load, unchanged) / slow path (call the
  guarded `nova_rt_list_len`) → phi. Mirrors the C-13 farray pattern exactly.
- STATUS: **NEW — found and FIXED during verification 2026-09-12**

**⚠ SIBLING SITES NOT YET AUDITED (same class, follow-up):** other unguarded
`inttoptr args[0]` derefs in the same emitter at `nova_compiler.nova:24601, 24663, 24721,
24754, 24787, 24820` (FFI ptr_read/write family), `:25357, 25380`, and `:25550` (struct
field record). These were NOT verified in this pass — each needs the same null-reachability
question asked of it before being declared safe or fixed.

**C-14. Liveness fixpoint silently truncated at 64 iterations — premature drops under W8**
- WHERE: `nova_compiler.nova:25658`
- WHAT: `while changed and iters < 64` — non-converged backward dataflow under-approximates liveness. Slot still live in distant successor gets dropped early = use-after-free.
- FIX: Iterate to convergence (finite lattice, terminates) or disable W8 for that function.
- STATUS: **NEW — not previously tracked**

**C-15. Unchecked `pthread_create` in parallel primitives (compiled program contract)**
- WHERE: `nova_runtime.c:13071, 13127, 13195, 12038, 12333`
- WHAT: Same as R-05. Under memory pressure, `pmap` returns garbage.
- FIX: Check rc, run inline on failure.
- STATUS: **Known** (2026-09-04 audit), unfixed. (Duplicate of R-05, listed here for compiler contract completeness)

**C-16. `ir_const_fold` slot-forwarding invalidation narrower than escape surface**
- WHERE: `nova_compiler.nova:21297-21337`
- WHAT: `slot_load` forwards last `slot_store` in-block; invalidation only fires when `slot_addr` result is passed as call argument. Escape via store-into-container not covered.
- FIX: Invalidate on any instruction consuming an `addr_regs` member, not just `call`.
- STATUS: **NEW — not previously tracked**

### B3. TOOLCHAIN INTEGRITY

**C-17. The `--old` backend still ships: no type check, discarded parse errors, last-wins field map**
- WHERE: `nova_compiler.nova:35067-35068` -> `compile()` at `:26408-26453`
- WHAT: One CLI flag from compiling silently-wrong binaries with zero diagnostics. Doubles backend-parity obligation.
- FIX: Delete it. Port three self-tests to `compile_ir_core`.
- STATUS: **NEW — not previously tracked as actionable**

**C-18. Incremental cache key is mtime-only and ignores build-affecting flags**
- WHERE: `nova_compiler.nova:30078-30082`
- WHAT: Cache hit if `out_mt >= in_mt`. `NOVA_DBG`, `NOVA_STRUCT_RET`, `NOVA_TI_STRICT` all affect output but not cache decision. Same-second edits on coarse-mtime filesystems = stale cache.
- FIX: Cache key = content hash + build flags + compiler version.
- STATUS: **Known** (tracked in memory: "incremental cache SKIPS the compile"), root cause is **NEW**

**C-19. Package manager: versions ignored, no integrity verification, HEAD-of-main fetches**
- WHERE: `nova_compiler.nova:31904-31936`
- WHAT: `pkg_version` never used. Existence of marker file short-circuits. Fallback fetches `raw/main` (moving HEAD). No checksum, no signature, no lockfile.
- FIX: Lockfile with SHA-256 per package; fetch by tag/commit; make version actually select content.
- STATUS: **NEW — not previously tracked**

**C-20. Trait conformance: user types and generics always pass**
- WHERE: `nova_compiler.nova:20631-20640`
- WHAT: `_sig_type_compatible` returns `true` for any user type vs any other user type. `impl Shape for Circle` with `fn area() -> Circle` where trait declares `-> Square` conforms. Unresolved generic call sites get no bound checking.
- FIX: Reject provably-distinct nominal types; warn on unresolved bounds at solve-end.
- STATUS: **NEW — not previously tracked**

### B4. ARCHITECTURE AT SCALE

**C-21. Whole-program compilation with no per-module separation**
- WHERE: TI pass parses every import for signatures (`:20222-20228`); codegen parses same files again (`:29730-29732`); no typed-interface caching.
- WHAT: Compile time O(total transitive source) per invocation, twice. Root cause under C-06 and C-18.
- FIX: Per-module artifact = (content hash, exported signature table, IR fns). Reuse when hash matches.
- STATUS: **Known** (architectural), unfixed

**C-22. LSP is a text-pattern engine sitting next to a real compiler it doesn't use**
- WHERE: Go-to-definition = line-prefix string scan (`:32236-32260`); hover types = `"number"`/`"variable"` strings (`:32204-32234`); rename = word-match.
- WHAT: Same binary contains full AST, scope stack, and HM inferrer — LSP ignores all of it for navigation/hover.
- FIX: After `ti_infer_program_named` in LSP path, retain TiState + AST; answer definition/hover/rename from binder positions and inferred types.
- STATUS: **Known** (we just fixed import resolution), deeper integration is **NEW scope**

**C-23. Generics erased to uniform i64 — no monomorphization**
- WHERE: Polymorphic schemes at TI level (`:16197, 20274-20276`); codegen has one representation (every value an i64).
- WHAT: `list<float>` in generic code goes through boxing and `any` runtime helpers. Permanent performance tax on every generic library.
- FIX: Monomorphize per concrete instantiation at IR level for hot kinds (int/float/struct-by-value).
- STATUS: **Known** (Tier 2 perf mountain), unfixed

**C-24. Error handling: `catch` erases error types to string; Result special-cased by constructor name**
- WHERE: `nova_compiler.nova:18863-18864` (`catch` binds as `nt_string()` unconditionally); `:19666-19668` (Ok/Err matched by string name)
- WHAT: Structured errors die at first catch boundary. User enum named `Ok` changes match semantics at a distance.
- FIX: Type `catch`'s binder as the thrown error type where known; resolve Ok/Err against actual Result sum type.
- STATUS: **NEW — not previously tracked**

**C-25. Debug experience: variables untyped in DWARF; `nova run` at -O0 vs `build` at -O2**
- WHERE: `nova_compiler.nova:24020-24022` (all locals = i64 to lldb); `:35057-35060` (run/build optimization split)
- WHAT: Floats show as bit patterns, strings as integers in debugger. Binary developers test != binary they ship.
- FIX: Emit `DW_ATE_float`/pointer types from tracked reg types; consider `-O1` for `run`.
- STATUS: **NEW — not previously tracked**

---

## SUMMARY — What This Compiler Needs To Become Production-Grade

### Priority 1: Safety (blocks trust)
1. **Tagged value representation** — kills address-sniffing class (C-01, feeds R-06/R-07/R-08)
2. **Trap on unmatched match** + close 3 exhaustiveness holes (C-04)
3. **Element-type-preserving indexing** (C-07) + **typed lambdas** (C-08)
4. **OOM-path sweep** in runtime (R-04, 12+ sites, correct template exists in-file)
5. **Package integrity**: lockfile + SHA-256 + version-honoring fetch (C-19)

### Priority 2: Correctness (blocks real apps)
6. **Close overflow holes**: term_decode (R-01), repeat (R-02), range (R-03), JSON parse (R-10)
7. **Guard-drift sweep**: str_safe (R-07) + find_tag (R-08) — one mechanical campaign
8. **Thread safety sweep**: localtime (R-13), rand (R-17), channel teardown (R-14)
9. **Hash-flood mitigation**: per-process seed (R-23)
10. **String interpolation type-check** (C-05)

### Priority 3: Scale (blocks frameworks)
11. **epoll/kqueue/IOCP netpoller** (R-21) — the #1 wall for real servers
12. **Per-carrier allocation caches** (R-22) — multicore scaling wall
13. **Per-module compilation with cached interfaces** (C-21) — compile time wall
14. **Compiler-backed LSP** (C-22) — developer experience wall
15. **Monomorphization for hot generics** (C-23) — Tier 2 perf mountain

### Priority 4: Polish (blocks adoption)
16. Delete `--old` backend (C-17)
17. Fix incremental cache key (C-18)
18. IPv6 support (R-25)
19. WebSocket ping/pong + fragmentation (R-25)
20. Typed DWARF debug info (C-25)

---

## Audit Coverage

| Section | Coverage | Method |
|---------|----------|--------|
| Runtime: allocator, find_tag, strings, lists, dicts | ~90% | Direct read |
| Runtime: JSON, term codec, arithmetic | ~80% | Direct read |
| Runtime: channels, fibers, scheduler, netpoller | ~70% | Direct read |
| Runtime: sockets, HTTP, WebSocket, bytes, files | ~60% | Direct read |
| Runtime: RC/free, pmap, arenas, FFI, init/cleanup | ~50% | Direct read |
| Compiler: type inference (`ti_*`) | ~40% | Targeted grep + key functions |
| Compiler: IR emission (`ire_*`, `cg_*`) | ~30% | Targeted grep + key functions |
| Compiler: module resolution, import handling | ~50% | Direct read |
| Compiler: LSP functions | ~60% | Direct read |
| Compiler: toolchain (build, link, cache, pkg) | ~30% | Targeted grep |
| **Overall: ~55% of 70,000 lines** | | |

**Not audited**: large sections of IR optimization, most of the self-test harness, the WASM-specific
codegen paths, platform-specific ifdef blocks for Linux/macOS, the profiler/coverage instrumentation,
and approximately 40% of the type inference engine.
