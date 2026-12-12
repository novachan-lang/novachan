> ⚠️ **STALE (2026-09-07).** Superseded. Start from [`../COORDINATION.md`](../COORDINATION.md) and the top
> entry of [`EXECUTION_STATE.md`](EXECUTION_STATE.md). Kept for history only.

# ▶ RESUME HERE — updated 2026-09-07 (M0.3 in flight)

## Where we are in one line

**PRISM renders to real DOM in wasm.** The DOM backend is live and committed; three wasm bugs that
blocked it are fixed. The remaining work is the click round-trip in a real browser, then the
incremental update path.

---

## ✅ Committed and gated

| commit | what |
|---|---|
| `6b12acb9` | M3.4 §19 — per-param face read-sets keyed `(face_id, state_type_hash)`; double-compile determinism gate |
| `032d6c12` | **M0.3 DOM backend** — 22 primitives → real DOM, proven identical to the HTML renderer |

## 🔄 Uncommitted (gates green except the final regression, which is RUNNING)

The **wasm program-init fix** — the big one. See `EXECUTION_STATE.md`'s 2026-09-07 entry for the
full story. Short version: the whole init prologue lived in `@main`, which the wasm link
(`--no-entry`, exporting only `nova_user_main`) never calls, so string-literal relocation,
struct-name RTTI, the `call_by_name` registry **and M3.4's face-readset registration** all silently
never ran under wasm. `type_name()` therefore degraded to `"struct"` whenever the compiler could not
fold it — which made `prism_node_new` reject every child and took the whole PRISM library out in the
browser.

Fixed: the prologue is now an emitted `@nova_prog_init()`, `@main` calls it, and `nova_user_main`
calls it too — with the once-guard **inside the callee** so any number of callers is safe.

Gates already green on this: self-test ALL PASS · reconverge byte-identical `E59CC9F2…` ·
wasm repro pre-fix `VALUE 0` → post-fix `VALUE 1` · wasm exec 6/6 · stack-guard ALL PASS ×2 ·
PRISM KAT 130/130. **Remaining: `nova_ci.ps1` both modes** (justified here — this alters the emitted
IR of EVERY program, native included).

Also in the tree: `prism_node_new`'s `"struct"` workaround **fully reverted** to a strict check, and
`_wasm_stackguard_probe.ps1`'s cache flake fixed (per-case filenames + `NOVA_NO_CACHE=1`).

---

## ▶ NEXT, in order

1. Commit the init fix once both CI modes are green (tracker entry is already written).
2. **Click round-trip in a real browser** — `prism_dom_host.js` end to end. Everything needed exists;
   the fake-DOM verifier already proves the emit path and the listener binding.
3. `prism/backend/dom/prism_dom_patch.nova` — the incremental update path. **This is what finally
   consumes M3.4's read-sets**, so it joins the two campaigns.
4. Then M3.4 §4b keyed invalidation (design complete and measured — `PRISM_M3_4_REACTIVITY_DESIGN.md`
   §20; static read-sets are runtime-exact for 95.4% of face/param pairs, over-invalidation 3.3%).

---

## ⛔ Landmines confirmed the hard way today — read before debugging anything

1. **Right-size the gate to the blast radius.** A wasm-only change wholly inside
   `#ifdef __wasm__` does NOT need the 45-minute native regression — the native `#else` path is
   byte-identical, which is why its reconverge returned an unchanged hash. Conversely a change to
   the emitted IR of every program DOES need the full arc. Owner pushed back on over-gating and was
   right.
2. **Reconverge is blind to any feature the compiler does not use itself.** `grep -c '^@face'` on
   `nova_compiler.nova` is 0, so the fixpoint passed *trivially* for face emission. Such features
   need a DOUBLE-COMPILE gate (now in `_readset_gate.ps1`), never reconverge.
3. **Compile-success is ZERO evidence for wasm.** The link uses `--allow-undefined`, so a missing
   `nova_rt_*` becomes an import that a host stub answers with `0` — no link error, no trap, no
   failing test. All three bugs fixed today compile, link, and produce a `.wasm` file.
4. **A failure that MOVES between runs is a harness flake, not a defect.** The stack-guard gate
   failed at depth 5000, then at 20000 — it wrote both cases to one filename with the cache enabled.
5. **Never trust a wrapped exit code, and never trust a task notification's "exit code 0"** — that
   is the wrapper's status. Append `REAL_EXIT=$?` into the log file itself. A CI that "failed" today
   had actually never started (the concurrency guard refused it).
6. **A stray-process check can match ITSELF.** `powershell -Command "...match 'nova_ci'..."`
   contains `nova_ci` in its own command line, so it reports a phantom concurrent run. The real
   `Assert-NoConcurrentNovaRun` excludes `$PID`; ad-hoc greps must too.
7. **Two files named `nova_runtime_wasm.c`** — `compiler/` was canonical (includes the real
   runtime), `test_programs/` was a stale compute-only shadow that every gate silently preferred.
   Deleted, but the *class* recurs: only `compiler/` is ever live.

## Standing constraints (unchanged)

`site/` off limits · don't touch `README.md` (another session) · max 2 agents · name specific files
in `git add`, never `-A` · `nova-compiler/lib` is gitignored — `prism/` and `forge/` are canonical,
`lib/` is the synced copy · Sonnet writes code, Opus designs and reviews · kill-on-timeout on every
binary run.
