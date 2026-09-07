# ▶ RESUME HERE — paused 2026-09-07 (night). Tomorrow: **M0.3, start to finish.**

## The one decision to make first (owner asked to start M0.3 "completely")

**Vertical slice, or full runtime split in roadmap order?** My recommendation is the **vertical
slice** — see §M0.3 SCOPE below for the numbers that justify it. If no answer is given, take the
vertical slice; it is reversible and it proves the SPA claim fastest.

---

## Where the current work stands (M3.4 §19 — read-set ABI)

**Uncommitted but VERIFIED green**, 478 lines across `nova_compiler.nova` (+404) and
`nova_runtime.c` (+75). Backed up to `NOVA_DESIGN/WIP_s19_readset_abi.patch` (538 lines) in case
the tree is clobbered.

| gate | result |
|---|---|
| gen4 build from current source | clean |
| self-test (all KATs, incl. new §19.4 two-struct-param) | **PASS** |
| **negative control** (pre-fix binary vs new) | old emits **1** group, new emits **2** — bug reproduced AND fixed |
| **double-compile determinism** (§19.1's gate) | byte-identical, both probes |
| reconverge | **byte-identical** `FABF25ADE4A1D7A9…` |
| 14 CI sub-gates incl. wasm32 type-check | all PASS |
| Full regression **NORMAL** | **3592 PASS / 0 FAIL / 0 SKIP** (1615s) |
| Full regression **FULLRC** | **3592 PASS / 0 FAIL / 0 SKIP** (1384.5s) — finished after the pause |
| CI overall | `=== NOVA CI: ALL GREEN (reconverged + perf-native + regression both modes) ===`, `REAL_EXIT=0` |

**So the entire RED-tier arc is COMPLETE and green.** The 3 `SUSPECT` entries (`move_tiny_test`,
`wasm_stackguard_test`, `_kat_null_absence`) are byte-identical to the pre-change baseline — no new
ones. The commit is blocked on exactly ONE thing: the perf A/B below. Tomorrow's step 1 is that A/B,
not re-running any gate.

### ⛔ The ONE open question blocking the commit

`float_array_sum` perf: **129ms → 207ms (+60%)**, min-of-3 `[207, 210, 226]` so it is consistent,
not a single outlier. History for the same commit tag shows **98ms** on the pre-fix binary at 21:09
and **207ms** post-fix. The tracker calls it "informational" — **do not accept that label**, 60% is
GATE 4/5 territory.

Two live hypotheses, not yet separated:
1. **Real.** `g_face_readset[4096]` grew from 24B to 32B per entry = **96KB → 128KB of BSS**. A
   face-less program never touches it, but shifting global layout can change cache-set conflicts,
   and `float_array_sum` is a tight float loop — exactly that workload.
2. **Measurement pollution.** Greps and Python analysis were running alongside that CI (my fault);
   the same run reported `NOISY-HOST` on `dict_set_100k`, and this bench has a **440ms** outlier in
   its own history.

**Settle it with a controlled A/B on an IDLE host** — time the bench against the pre-fix and
post-fix runtimes back to back. Pre-fix compiler is preserved at
`<scratchpad>/gen3_PREFIX_firstparam.exe`.
If real, the fix is easy: `NOVA_MAX_FACE_READSETS = 4096` is an arbitrary cap (real programs have
tens of faces, not thousands) — shrink it, or heap-allocate the table on first use so a face-less
program carries **zero** BSS. Then commit.

---

## M0.3 SCOPE — verified today, not taken from the roadmap

| fact | value |
|---|---|
| `nova_runtime.c` | **34,659 lines**, **1,522** `nova_rt_*` functions |
| lines touching sockets / pthreads / fopen / SSL / epoll / dlopen | **~481** (rough indicator — the OS surface is a small minority) |
| `nova_runtime_wasm.c` (compiler/) | 488 lines, essentially all no-op stubs — **wasm cannot even print today** |
| `prism/backend/dom/` | **empty** — no browser renderer exists at all |
| roadmap estimate | 6–10 weeks, RED tier |

**The reframe that matters:** the great majority of the runtime is pure computation (allocator,
strings, lists, dicts, refcounting, math) that is already wasm-portable. Sockets/epoll/OpenSSL do
**not** need porting for a browser — they need **excluding**. That is a much smaller job than
"split 34k lines."

### Recommended path — thinnest end-to-end slice first

1. **wasm core runtime** — allocator + strings + lists + dicts + refcounting: enough to build a
   PRISM node tree in wasm.
2. **DOM bridge** (`prism/backend/dom/`) — apply a node tree to real DOM.
3. **Event plumbing** — DOM event → NOVA handler → new state → re-render.

That yields a **real reactive page in a real browser**, which proves or kills the SPA claim. Widen
the runtime afterwards. Note: full re-render is acceptable at this stage (React-parity behaviour);
M3.4 §4b invalidation is what later makes it *faster* than React — it is an optimisation, not a
prerequisite.

### ⛔ M0.3's first action — a known landmine

There are **TWO** `nova_runtime_wasm.c` files:
- `nova-compiler/compiler/nova_runtime_wasm.c` — 31,379 bytes, Aug 31 ← **canonical**
- `nova-compiler/test_programs/nova_runtime_wasm.c` — 11,011 bytes, Aug 15 ← **stale shadow**

This is the documented stale-runtime-copy bug class that has already cost this project real time.
**Delete the stale one before writing any wasm code**, or you will debug a file nothing compiles.

Also relevant: a missing `nova_rt_*` under wasm **silently returns 0** rather than failing to link
(see the `wasm_allow_undefined_silent_zero` memory). Every stub ported must be verified to actually
run, not merely to link.

---

## Design state (no action needed — done)

`PRISM_M3_4_REACTIVITY_DESIGN.md` is now §1–§20 (1620 lines). §19 records the two ABI defects found
in review; **§20 designs invalidation and is complete and measured**:
- static write-sets **rejected on measurement** (13.4% of 97 real reducers qualify — and it
  optimises changeset computation, which is ~13k compares/sec, i.e. the wrong target)
- pointer-equality diff short-circuit is **unsound in general** (NOVA permits `x.f = v` via
  `field_set`); PRISM uses it **0 times**, so it needs a compile-time guard, not an assumption
- §20.7 closed: static read-sets are runtime-exact for **95.4%** of face/param pairs;
  over-invalidation **3.3%** (6.7% worst case)

## Standing constraints (unchanged)

`site/` off limits · don't touch `README.md` (another session) · max 2 agents · name specific files
in `git add`, never `-A` · check `.git/index.lock` if git hangs · Sonnet writes code, Opus designs
and reviews · kill-on-timeout on every binary run.
