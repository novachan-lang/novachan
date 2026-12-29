# M:N Per-Carrier Work-Stealing Deque Scheduler — Design & Staged Plan

**Status:** DESIGNED + adversarially vetted (2026-06-22, read-only 5-agent workflow wf_14c090f9: 3 runtime-designers
+ devil's-advocate + synthesis, all grounded against the real nova_runtime.c). Feasibility verdict: **tractable-
incremental**. This is the implementation blueprint. GOAL: replace the single GLOBAL run-queue (one g_sched_lock)
with PER-CARRIER work-stealing deques, to (a) kill the N>1 lock-convoy throughput ceiling and (b) establish a
SINGLE-OWNER-PER-TASK invariant that makes N>1 fiber reclamation + the double-enqueue/lost-wakeup races safe.

## Why (the problem)
At N>1, ALL green tasks live in one global FIFO run-queue (nova_rq_head/tail) behind ONE lock (g_sched_lock). Every
spawn/wake/pop/yield contends on it -> a lock convoy (the pure-yield reschedule storm was throughput-bound). It's
also where the double-enqueue/lost-wakeup races live. N=1 (the ONLY production mode today) is unaffected (the lock is
a no-op at g_carrier_count<=1). Reference designs: Go GMP (P-local runq + global runq + steal), Tokio (per-worker
queue + LIFO slot + global injector + steal), .NET/Java ForkJoinPool (Chase-Lev deque).

## Current state (verified)
- Global run-queue: nova_rq_push/pop (L5512-5529), nova_sched_lock = EnterCriticalSection(g_sched_lock) gated
  g_carrier_count>1 (no-op at N=1). 7 push sites: spawn (L6026), the 5 wake paths (wake_one L5594, wake_send_one
  L5607, wake_sleepers L5685, poll_io L5779, check_offload L5929), and yield_runnable re-enqueue (carrier loop L6376).
- Carriers: nova_carrier_thread (L6385) -> nova_rt_sched_run (loop L6264-6382). park-commit spine: park_committed +
  yield_runnable (the shipped park-then-commit fix). in_rq DOUBLE-PUSH detector at L5514 (watchdog-only TODAY).
- The EXISTING ws_worker_loop / ws_deque (L6570-6727) is a DEAD, INCOMPATIBLE parallel scheduler: no park-commit, no
  nova_ensure_carrier (can't run is_task fibers), no netpoller/sleep/offload integration (parked tasks abandoned),
  mutex-guards even owner ops, global non-atomic RNG (race), no overflow check. REUSE the deque CONCEPT only; the
  ws_* SCHEDULER builtins (ws_init/ws_spawn/ws_task_count/ws_shutdown) are dead -> remove (NOT the same-prefixed
  WebSocket builtins; and delete/rewrite ws_sched_test.nova in the same commit so the regression count holds).
- N=1 byte-identical via systematic `if (g_carrier_count > 1)` gating (L5486+). MUST preserve.

## Target architecture
- NovaCarrierDeque g_carriers[64]: a per-carrier bounded ring (cap 4096) + a per-deque mutex (carriers are few, <=64;
  a mutex-per-carrier is fine — owner pop is uncontended in the common case; lock-free Chase-Lev is an optional later
  refinement, NOT required for the win). Owner push/pop at the bottom; thief steal from the top.
- The GLOBAL list (nova_rq_head/tail) becomes the INJECTOR (overflow + wakes that have no natural home carrier),
  still under the single RECURSIVE g_sched_lock.
- SINGLE-OWNER-PER-TASK invariant: a task is in EXACTLY ONE of {a carrier deque, the injector, running on a carrier,
  parked on a waiter list}. in_rq (promoted to a hard guard) enforces "in a queue at most once." Steal removes from
  the victim's top atomically (under the victim's deque lock) before the thief owns it.
- spawn + yield_runnable -> the CURRENT carrier's local deque (locality); overflow spills to the injector.
- wakes (channel/sleep/io/offload) -> the injector (simplest correct choice; preserves park_committed safety; a later
  refinement can target home_carrier). The recursive lock lets wake paths hold g_sched_lock then call rq_push.
- steal: when local + injector empty, pick a random victim (PER-CARRIER RNG seeded carrier_id^clock — NOT the global
  L6670 RNG), steal ONE task (NOVA tasks are heavy/few -> steal-one, not steal-half). Time-based idle/drain (NOT Go's
  61-iteration counter — NOVA is cooperative, so a fixed iteration count is unbounded wall-time; use now_ms()).

## ★ N=1 stays GENUINELY zero-NEW-overhead
DO NOT put a per-carrier deque on the N=1 path. Keep the EXISTING nova_rq_head/tail linked list as the queue when
g_carrier_count<=1; gate ALL deque/injector/steal logic behind the already-proven `if (g_carrier_count > 1)` branch
(same load+predicted-not-taken branch nova_sched_lock/live_inc already use). At N=1: nova_rq_pop stays L5524-5528
verbatim, spawn/yield/wake stay nova_rq_push verbatim, the g_carriers[64] arrays are never touched (cold pages). Zero
new instructions execute at N=1. "Byte-identical" is verified by reconverge (gen5.ll==gen6.ll — compiler determinism)
+ the full behavioral suite both modes (NOT exe SHA — clang -O2 link is non-deterministic on Windows).

## ★★ THREE non-negotiable corrections (the adversary caught these — bake in BEFORE stealing)
1. KEEP a SINGLE RECURSIVE g_sched_lock for {injector + waiter lists}. Do NOT split into inject_lock/poller_lock: the
   recursion is LOAD-BEARING (wake_sleepers L5675->rq_push L5513, poll_io L5764->L5513, check_offload L5921->L5513 all
   re-acquire; POSIX recursive set L6506). A naive split self-deadlocks. Per-carrier deque locks are LEAF (never
   nested under a deque lock). Lock order: ch->lock OUTER, g_sched_lock INNER, deque locks LEAF.
2. In yield_runnable set park_committed=1 BEFORE the deque push (invert L6376/L6377) -> a task is published-parked
   before it is stealable, else stealing introduces a NEW double-enqueue -> abort.
3. Fix the watchdog reclaim TOCTOU (L6450 reads st->fiber, L6453 derefs fb; reclaim L5991/5997 frees it) BEFORE
   removing the N>1 reclaim gate -- the watchdog is the tool you debug N>1 with. (Snapshot st->fiber once + null-check
   before deref, OR skip when st->status==3.)
DROP from the proposals: the LIFO/runnext slot (unmeasured, worst race -> Stage E, defer); Go's 61-iteration injector
drain (use time-based).

## Staged plan (each stage = 1 commit, independently revertible, its own gate)
- **STAGE 0 — ✅ DONE (2026-06-22):** Promoted in_rq from watchdog-only to a HARD guard at N>1 (abort on double-push)
  + the lock-order law comment. N=1 inert (guard gated off). ★ FINDING: ran green_scale N=4 + reschedule-storm N=4,
  BOTH under NOVA_SCHED_WATCHDOG=1 + ASAN -> the guard NEVER fired -> **there is NO latent double-enqueue in the
  current N>1 scheduler** (green_scale passes clean; the reschedule storm only lock-convoys/times-out, never
  double-enqueues). This REFINES the reclaim-defer worry: the N>1 reclaim UAF was NOT a simple double-enqueue in these
  paths (the reclaim analysis was medium-confidence on that). The guard is now permanent enforcement that will LOUDLY
  catch any double-enqueue introduced by the stealing stages (B+). Gate: N=1 reconverge + 551/551 both modes (inert).
- **STAGE A — ✅ DONE (2026-06-22):** Added NovaCarrierDeque g_carriers[64] (bounded ring cap 4096 + per-deque
  CRITICAL_SECTION, nova_deque_init_all in main_dispatch when ncar>1) + nova_deque_pop_local (owner pop from bottom,
  clears in_rq) + wired nova_rq_pop to consult the local deque first at N>1 (empty -> falls through to the global
  injector). Nothing pushes yet -> N=1 AND N>1 behavior unchanged (pure infra). ★ GOTCHA: the first cut locked the
  deque mutex on EVERY pop (even when empty). Non-ASAN was fine (304ms N=4), but under ASAN the per-pop
  EnterCriticalSection in the carrier pop loop was CATASTROPHIC (green_scale N=4 ASAN 1.2s -> TIMEOUT 70-150s). FIX =
  the standard owner fast-path: an UNLOCKED emptiness check (bottom<=top -> NULL, no lock) before locking. Race-safe:
  the owner is the sole writer of bottom (accurate); a stale (smaller) top only makes "empty" MORE true -> never a
  false-empty. After: N=4 ASAN+watchdog 728ms clean, N=1 312ms unchanged. LESSON for Stage C: the owner pop/steal
  hot path MUST stay lock-free in the common case (a per-op lock is a perf cliff, ASAN-amplified). GATE: reconverge +
  551/551 both modes (N=1 inert) + N>1 green_scale ASAN+watchdog clean.
- **STAGE B — ATTEMPTED + REVERTED (2026-06-22): a lost-task hang at N=4 (blocker found).** Implemented spawn +
  yield_runnable push to the current carrier's deque (+ overflow spill to the injector + cap check + park_committed=1
  BEFORE the push + an in_rq guard on the deque push). Results: N=1 PASS; ASAN-clean; the Stage-0 in_rq guard NEVER
  fired (-> NO double-enqueue). BUT green_scale at N=4 (non-ASAN AND ASAN) HANGS: the watchdog shows "GREEN SCALE
  PASS" PRINTS (the test logic COMPLETES) yet the process never exits -- live=2, all 4 carriers idle, injector empty
  -> 2 tasks stay LIVE but unreachable (a parked task with a LOST WAKEUP), so the carrier loop's while(live>0) never
  terminates. Stage A exits cleanly (728ms), so the deque-routing TIMING CHANGE exposed the documented N>1 channel
  lost-wakeup at high oversubscription ([[project-mn-scheduler-step1]]) -- masked at Stage A by the global-queue
  timing. ★ Stage B CANNOT land until that LOST-WAKEUP is hunted + fixed FIRST, and the fix is NOT in the deque code
  -- it's in the channel park/wake path (a park-vs-send race, or a wake hitting the wrong queue). REVERTED to the
  sound Stage-A state. NEXT SESSION for Stage B: (1) instrument the watchdog to identify the 2 stuck tasks + what
  they're parked on; (2) fix the park/wake race; (3) THEN re-do the deque push. GATE (when re-done): N=1 reconverge +
  551 both modes; N>1 green_scale + reschedule storm ASAN+watchdog must EXIT cleanly (live->0), zero double-enqueue.
- **STAGE C (~45 LOC):** work-stealing in the nova_rq_pop fallthrough (steal-one, per-carrier RNG, time-based drain).
  GATE: green_scale N=2/4/8 ASAN+wd, reschedule-storm completes (no lock-convoy!), no hang/abort; MEASURE throughput
  vs the global queue (the payoff).
- **STAGE D (~15 LOC):** enable N>1 fiber reclamation (remove the L6367 gate) AFTER the watchdog TOCTOU fix
  (correction #3). The single-owner invariant now makes it safe. GATE: 10k spawn+finish churn at N>2 under ASAN +
  NOVA_SCHED_WATCHDOG=1, zero UAF, zero abort. (This closes the deferred N>1-reclamation item.)
- STAGE E (defer): LIFO/runnext slot (only if Stage C profiling shows channel-handoff cache misses dominate).
- STAGE F (defer): per-carrier netpoller (only if poll_io becomes the next ceiling).
Estimated 6 core commits; budget 8-10 (1-2 debug iterations on Stage C stealing + Stage D TOCTOU verify).

## ★★ ROOT CAUSE FOUND (2026-06-22): N>1 deadlock = wake-spin-under-ch->lock (NOT the pollution hypothesis)
The lost-wakeup investigation (workflow wf_ee22cb09) proposed a MEDIUM-confidence "swallowed-finish via pollution"
root cause (fix: volatile nova_current_fiber + a done_flag) and DISMISSED Analyst-2's spin-under-lock deadlock. The
synthesis itself mandated INSTRUMENT-FIRST before fixing. That step OVERTURNED the verdict: running the CURRENT
committed code (485ed40/Stage A, NO deque routing) at NOVA_CARRIERS=4 + NOVA_SCHED_WATCHDOG=1 DEADLOCKS intermittently
-- watchdog: live=7447 STUCK (t=8s..24s, not decreasing), **c2=SPIN-WAKE** (stuck in wake_one's park_committed spin),
c0/c3=resume committed=0, pollution=ONLY 8 (so the swallowed-finish theory is NOT the driver). 
- ★ THE REAL BUG: nova_sched_wake_one / wake_send_one (and wake_sleepers/poll_io/check_offload) SPIN
  `while(!t->park_committed)` (L5677/5690...) WHILE HOLDING ch->lock (wake_one is called under ch->lock by
  channel_send/close/notify). DEADLOCK: carrier C2 holds chX->lock + spins for task T's park_committed; T is RUNNING
  on another carrier (committed=0) and needs chX->lock to reach its park point (where park_committed would be set) ->
  T blocks on chX->lock held by C2 -> circular wait -> permanent hang. It is INTERMITTENT (timing) and PRE-EXISTING
  in the committed code (the Stage-A/485ed40 gate passed by luck; the per-carrier-deque timing made it more likely,
  which is how Stage B surfaced it). N=1 is unaffected (the spin is gated g_carrier_count>1).
- ★ THE FIX (deferred wake -- do NOT spin under ch->lock): wake_one should POP the waiter under ch->lock, the CALLER
  releases ch->lock, THEN a post-unlock step spins on park_committed + nova_rq_push. I.e. split wake_one into
  pop-under-lock + commit-after-unlock, and update every caller (channel_send 4390/4403/4425/4438, channel_close,
  notify_channel 6054, the recv-side wake_send_one). Higher blast radius (~6 call sites) but it is the SOUND fix and
  it does NOT touch the double-resume guard (the spin still happens, just after releasing ch->lock, so a task can
  reach its park point). Alternative (setting park_committed at park_on time) is UNSOUND -- it would let a waker
  re-enqueue a task still executing between park_on and yield -> the f->active double-resume guard would abort.
- ★ LESSON: a static "cannot deadlock" proof was WRONG; the watchdog's live SPIN-WAKE breadcrumb is the truth. Always
  instrument-confirm a scheduler root cause before fixing (the synthesis was right to demand it). The volatile
  nova_current_fiber + done_flag fix is a SEPARATE, real-but-secondary hardening (pollution=8 shows a small residual
  pollution window) -- do it AFTER the deadlock fix, not instead of it.
- NEXT (focused session): implement the deferred-wake fix; gate (N=1 551 both modes + reconverge; N>1 green_scale +
  reschedule storm at N=4/8 under watchdog must EXIT cleanly with live->0 over >=50 repeated runs, c2 never stuck in
  SPIN-WAKE). THEN the per-carrier-deque Stages B/C/D become unblocked.

## ★★ CORRECTION (2026-06-22): the deferred-wake fix FAILED -> the lock-holding theory is DISPROVEN
Implemented the deferred-wake fix (wake_one/wake_send_one chain to a thread-local pending list; nova_rq_pop flushes
= spin park_committed + push, OUTSIDE ch->lock). Validated N=4 + watchdog x10: **7/10 STILL HANG**. So moving the spin
out of ch->lock did NOT fix it -> the deadlock is NOT (just) the lock-holding. REVERTED (sound Stage-A state, 93e061c).
- ★ DECISIVE NEW EVIDENCE (watchdog on the deferred-wake hang): ALL 4 carriers fixate on the ROOT task (main):
  c0=resume it, c1+c2+c3 all SPIN-WAKE for it. main = tstatus=2 (parked) + fstatus=1 (fiber RUNNING) + factive=1 (a
  carrier IS executing main's fiber) + committed=0 (park NOT committed). rq_head non-NULL, pollution=16 (low).
- ★ REAL ROOT CAUSE (now high-confidence): a MULTIPLE-WAKE / park_committed-REUSE-ACROSS-CYCLES race -- i.e. Analyst
  1's hypothesis that the synthesis under-weighted. park_committed is a SINGLE flag REUSED every park cycle. Scenario:
  main is in a tight recv loop (results channel). Cycle 1: main parks, its carrier sets park_committed=1. A waker
  pops main + (eventually) pushes. main is resumed (park_committed cleared to 0), runs, RE-parks (cycle 2,
  committed=0 mid-yield). A second waker reads the STALE park_committed=1 (left from cycle 1, not yet re-cleared, OR
  observed across the clear/set window) and pushes main PREMATURELY -> a carrier resumes main while it is mid-yield
  (factive=1, fstatus=1) AND still tstatus=2 -> main is simultaneously "being woken" by c1/c2/c3 and "being resumed"
  by c0 -> the f->active CAS does NOT abort (it is one fiber, resumed sequentially, not two concurrent SwitchToFiber)
  -> main never cleanly completes a park -> committed stays 0 -> the wakers spin forever. The single reused flag
  cannot distinguish "committed THIS park" from "committed a PRIOR park."
- ★ LIKELY FIX (next, dedicated): replace the boolean park_committed with a per-park EPOCH (monotonic counter). A
  waker, when it pops a waiter, records the park epoch E it is waking; it only re-enqueues once the task has
  committed park epoch >= E (the carrier bumps the epoch when it commits THAT specific park). A stale commit from a
  prior cycle (epoch < E) is then NOT mistaken for the current park. This de-races the wake/re-park cycle without a
  lock. Must preserve the f->active double-resume guard + N=1 zero-cost. Validate with N=4/8 + watchdog x50 clean.
- LESSON #2: the FIRST fix attempt (deferred wake, from the instrument-first SPIN-WAKE evidence) was ALSO wrong --
  but it generated the decisive multiple-wake evidence. Two disproven theories (lock-holding, pollution) before the
  real one (park_committed epoch). N>1 is genuinely hard; N=1 (production) is unaffected throughout.

## Open questions to resolve during implementation
- PRE-EXISTING (today, N>1) non-atomic status race: park_io/sleep/offload poller writes w->task->status=0 (L5777)
  while the parking task's fiber may still execute. Independent of deque topology. ASAN/TSan it; may need atomic status.
- Steal granularity steal-one vs thrash at N=8 bursty spawn (confirm a victim isn't drained-then-re-stolen).
- Bounded 4096 deque overflow under a real Forge accept-loop (spill RATE under C10k bursts unmeasured).
- Confirm generators (is_task=0) and scheduler tasks (is_task=1, L6005) are disjoint fiber sets (so a generator
  resume can't race a carrier steal -> the L5157 CAS would abort).

## Honest scope
This is a multi-session, fully-gated effort. N=1 (production) is untouched throughout. It properly fixes the N>1
lock-convoy liveness AND (Stage D) the deferred N>1 reclamation, via the single-owner invariant. Start: Stage 0 + A.

## ★★ 2026-06-22 — THE EPOCH FIX ALSO FAILED. Root cause is NOT the commit flag — it is a MIGRATION race.
The per-park EPOCH was implemented (dual scheme: channel path used `parks`/`parks_committed`; sleep/io/offload
kept the boolean untouched), built clean, N=1 perfect. **N=4 + watchdog: still ~6/10 HANG** — identical failure
rate to the boolean. This DECISIVELY rules out the entire "commit-flag staleness" class (boolean AND epoch fail
the same way). All three flag/wake fixes (deferred-wake, then epoch) were attacking a SYMPTOM.

### The decisive watchdog evidence (N=4, captured 2026-06-22, frozen at first pollution)
Hang fingerprint (identical at t=4s and t=8s — a true deadlock, zero progress):
- **c0 = SPIN-WAKE on the ROOT task**: `parks=30 parks_committed=1 tstatus=0(runnable) factive=1 resumer=c2`.
  The root PARKED 30 times but only ONE park ever committed. A legitimate waker (c0) is spinning forever for a
  commit (`parks_committed >= ~30`) that never arrives.
- c1, c3 = `resume` (inside `fiber_resume`, `factive=1`) on tasks with `status=1` (running, not yielding).
- c2 = `init` (idle at loop top) — YET it is the root's `resumer`.
- pollution count = 17 (NOT 8 as a prior session saw — and it IS causal here, contra that session's dismissal).

### Why this is a migration race, not a flag race
`factive=1` means a `fiber_resume`'s `SwitchToFiber(root)` is *still outstanding* — the matching `f->active=0`
(runtime L~5167, right after SwitchToFiber returns) NEVER RAN. So the carrier that resumed the root never got
control back. Therefore the carrier-loop COMMIT (`parks_committed = parks`, the else-branch after `fiber_resume`
returns) also never ran — which is EXACTLY why `parks_committed` froze at 1 while `parks` climbed to 30. The
commit flag was never the problem; the **commit code is unreachable because a resume's SwitchToFiber doesn't
return.** And `resumer=c2` while `c2=init` proves the resumer bookkeeping is stale/cross-thread.
- The trace shows it directly: `[127017] t31592 RES_ENTER a=7830 b=c0carrier` (carrier c0/thread t31592 resumes
  task 7830) ... `[127024] t18344 RES_ENTER a=94B0 b=7830` — a DIFFERENT OS thread (t18344) resumes another task
  with **a TASK FIBER (7830) as the resumer `me`**. `me` should ALWAYS be a carrier fiber (the loop cleanses
  `nova_current_fiber=&nova_carrier_fiber` before every resume). A task fiber appearing cross-thread as `me` ⇒ a
  migrated fiber's per-thread fiber bookkeeping (`nova_current_fiber`, `resumer`, `active`) got confused when the
  task ran on more than one carrier thread across its life.

### Conclusion — every unresolved thread is a MIGRATION race
The yield-to-`&nova_carrier_fiber` machinery (L5179/5109) + the resume cleanse (L6439) were added to MAKE
migration safe, but there is a residual hole: a green task that runs on carrier A, parks, is woken, and is
resumed by carrier B can leak `f->active`, freeze its carrier-produced commit, and orphan itself — deadlocking
its waker. Three flag-based fixes failed because they never touched migration. **The fix must eliminate or
fully serialize migration**, not tweak the wake handshake.

### DECISION (extreme-care directive): revert + pivot to NO-MIGRATION (task pinning)
- Reverted the epoch entirely → runtime back to the sound committed baseline (`git checkout`, 0 epoch refs,
  N=1 green_scale 10k = 307ms PASS). Soundness #1: do not ship speculative scheduler code.
- N=1 (the production default) is UNAFFECTED and rock-solid throughout. N>1 stays opt-in/experimental.
- The real fix = **pin each green task to a home carrier (no migration)**: a woken task is re-enqueued ONLY to
  the carrier that last ran it; each carrier drains its own queue; the global queue is for INITIAL spawn
  distribution only; NO work-stealing initially (add later once the pinned base is provably race-free). This
  removes the cross-thread fiber-state race BY CONSTRUCTION (a fiber only ever runs on one thread). `home_carrier`
  already exists (init -1, claimed on first run). This subsumes Stage B–D. Cost = load imbalance, acceptable for
  correctness-first; stealing is a later, separately-gated optimization.
- LESSON #3: do NOT attempt another speculative scheduler fix without first PROVING the mechanism (instrument or
  lldb). Three disproven theories now: lock-holding, commit-flag-staleness(boolean), commit-flag-staleness(epoch).
  The proven-by-evidence cause is migration (leaked `active` + frozen carrier-commit + cross-thread resumer).

## ★★★ 2026-06-22 — FIXED. No-migration task PINNING works. N>1 multi-carrier scheduler is LIVE.
The migration diagnosis was correct, and the fix predicted by it WORKS. Implemented "Stage P1" (de-risked):
- **Per-carrier run-queue = an MPSC intrusive linked list** (head/tail/count + LEAF lock), links through
  `t->next` (free while a task is runnable; sleep/io/offload parks use a separate waiter struct's next).
  UNBOUNDED -> no overflow -> no spill-to-global -> no accidental migration (the ring's fatal flaw, caught
  by the adversarial review: a spilled home>=0 task in the global queue would run on a non-home carrier).
  Replaced the Stage-A ring (slots/bottom/top) in place; the unlocked owner empty-check now reads `count`.
- **Claim on first global pop**: `nova_rq_pop`, under g_sched_lock, sets `home_carrier = nova_carrier_id`
  for a freshly-spawned (home<0) task. Thereafter home is immutable. Spawn still -> global (home=-1).
- **All 6 wake / re-enqueue sites route to the HOME carrier's queue** via a new `nova_sched_enqueue_task`
  (wake_one, wake_send_one, wake_sleepers, poll_io, check_offload, the yield_runnable re-enqueue). The
  spawn push (global, claimable) is the ONLY remaining nova_rq_push, by design.
- **F1 park_committed spins KEPT** (P1 de-risk): under pinning they are guaranteed instant no-ops (the home
  carrier set park_committed before it could pop the task), but keeping them made this diff orthogonal to
  spin-removal. P2 (next) removes them as dead code.
- All gated g_carrier_count>1; at N=1 home stays -1 forever -> every path falls through to nova_rq_push/pop
  -> byte-identical production path.

### Validation (the make-or-break gate) — ALL GREEN
- green_scale 10k: **N=1 294ms PASS; N=4 x(20+50)=70/70 CLEAN; N=8 x50 50/50 CLEAN** (was ~6/10 HANG with
  the boolean AND the epoch). 120/120 clean, zero SPIN-WAKE, zero double-enqueue abort, correct sums.
- **ASAN N=4 x6: 6/6 clean** (PASS + zero AddressSanitizer/abort/UAF).
- reschedule-storm (_mns, exercises the yield_runnable reroute): N=1/4/8 x10 each, MN_STRESS_OK n=500, no abort.
- **Bootstrap reconverged: gen5.ll == gen6.ll = FDCE3132...** (compiler logic unchanged; new runtime installed).
- **Full regression 551/551 PASS in BOTH modes** (NORMAL + NOVA_T8_FULLRC) -> N=1 production path proven intact.

### Why this worked when 3 flag-fixes failed
The flag fixes (deferred-wake, boolean, epoch) all tried to fix the WAKE side. The bug was the RESUME side:
a migrated fiber wedged its carrier (SwitchToFiber never returned), so no flag scheme could ever advance the
commit. Pinning makes a fiber only ever run on ONE OS thread -> the wedge precondition is gone. The waker
just hands the task to its home carrier's queue; the home carrier (the sole resumer, currently blocked inside
its own resume until the task fully yields) picks it up next loop -> no double-resume, no spin needed, no wedge.

### Remaining (separately gated, NON-blocking — N>1 is now usable opt-in)
- P2: delete the now-dead F1 spins (pure cleanup; re-gate + re-validate).
- N>1 fiber RECLAMATION still gated OFF (the carrier-finish reclaim at L~6505 stays `g_carrier_count<=1`):
  under pinning the resume is single-threaded so it's likely now safe, but the watchdog `st->fiber` read is a
  separate TOCTOU; fix that first. Memory grows with task count at N>1 until then (bounded per run).
- No work-stealing -> load imbalance possible (acknowledged; a later, separately-gated optimization).
- Socket/netpoller at N>1 not re-validated here (green_scale is channel/sleep/offload). Forge runs N=1.

## ★★★ 2026-12-21 — 5.2 WORK STEALING: the migration root cause, and stealing on top of it
**Why migration wedged (proven, Linux x86-64, clang 18 -O2):** LLVM treats a thread-local's address as
constant inside a function (`llvm.threadlocal.address` is readnone), so it computes `%fs:0 + offset` once
and keeps it in a callee-saved register across calls -- including across the fiber switch. In
`nova_rt_fiber_yield` the address of `nova_current_fiber` was formed before `nova_asm_switch` and the
post-switch `nova_current_fiber = me` stored through it; `nova_rt_channel_recv` hoisted the addresses of
`nova_sched_current`, `nova_current_fiber`, `nova_carrier_fiber` and `nova_current_task` out of its park
loop. A task resumed on another carrier therefore wrote the OLD carrier's `nova_current_fiber` /
`nova_current_task` (the "pollution" and the task-fiber-as-resumer seen in the June traces: the old
carrier's next resume/yield then saves into the wrong fiber, which is the wedge) and read the old
carrier's `nova_sched_current`. No park/commit flag could fix that; pinning avoided it by never
migrating. glibc's `__errno_location` is `const`, so `errno` has the same problem.

**Fix (runtime):**
- `NOVA_TLS(var)`: every access to the runtime's 12 `__thread` variables recomputes the address from the
  thread pointer in an `asm volatile` (x86-64 `mov %fs:0; lea var@tpoff`, AArch64 `mrs tpidr_el0; add
  :tprel_hi12:; add :tprel_lo12_nc:`). Verified in the -O2 assembly: all 3405 TLS references are inside
  those asm blocks, none formed by the compiler. Linux x86-64/AArch64 executables only
  (`NOVA_TLS_FRESH`); elsewhere it is the plain access and stealing is off.
- Stealing: an idle carrier with an empty deque and an empty injector takes one task from another
  carrier's deque (under that deque's leaf lock) and becomes its home. A task is taken only if
  `park_committed` is 1 (acquire), it is not `pinned` (sched_spawn_on), and `steal_ok` is 1: it suspended
  in `nova_sched_yield_now` (channel/select/mailbox park) or `nova_sched_yield_runnable` (reschedule,
  reduction preemption, select polling). Socket, sleep and offload parks leave `steal_ok` 0: the runtime
  frames on those stacks read errno after the switch. Checked on the IR: no function that can reach a
  stealable park, and no runtime function that calls a closure, reads errno.
- A victim needs a backlog (2+ queued, or 1 queued while it runs another task). A push that leaves 2+
  in a deque wakes one idle carrier (`g_carrier_idle`); the 10 ms idle timeout remains the backstop.
- Each carrier thread installs its signal stack (a stolen fiber can overflow there).
- ThreadSanitizer builds announce every switch with `__tsan_switch_to_fiber` (each fiber has its own
  TSan context); without it a migrated fiber crashed libtsan.
- `NOVA_STEAL=0` disables stealing; `NOVA_CARRIER_STATS=1` prints the steal count.

## ★★★ 2026-12-29 — 5.2 stealing on macOS and Windows (NOVA_TLS per target)
Measured first (clang 18 -O2, `-S` for each target): the same hoisting happens everywhere. macOS
x86-64 `nova_rt_fiber_yield` called the TLV thunk for `nova_current_fiber` once, kept the result in
`%rbx` and stored through it after `nova_asm_switch`; arm64 did the same with `x19`/`x20`;
`nova_rt_channel_recv` called the thunks for `nova_current_fiber`, `nova_carrier_fiber` and
`nova_current_task` before its park loop. Windows (mingw and MSVC targets alike; clang uses native
TLS on mingw, not emutls) formed `nova_current_fiber@SECREL32(%rdi)` before `SwitchToFiber` and
stored through it after, and hoisted `&nova_sched_current` out of channel_recv's loop.
- **Windows x86-64, clang:** `NOVA_TLS` is an `asm volatile` with clang's own sequence
  (`_tls_index`, `%gs:0x58` = TEB.ThreadLocalStoragePointer, `var@SECREL32`), recomputed per access.
  All 3342 runtime TLS references in the generated assembly are inside those blocks (the only
  others are the 27 of `g_npy_tl_attached`, which no switch crosses, as on Linux).
- **macOS x86-64/arm64:** a noinline accessor per variable (`NOVA_TLS_ACCESSOR`) doing the ordinary
  TLV access, with an empty `asm volatile` so LLVM cannot infer it `memory(none)` and merge or hoist
  calls. Chosen over calling the thunk from inline asm, which would have to handle the red zone,
  stack alignment and the thunk's preserved-register set by hand. Every `@TLVP` reference except
  `g_npy_tl_attached`'s is inside the 13 accessors; after the switch the code calls them again.
  Cost: one extra call per access (the thunk call was already there).
- **Still pinned:** Windows built with GCC, Windows on Arm, 32-bit targets, freestanding/wasm.
- errno: macOS and Windows tasks parked on sockets/sleep/offload stay unstealable as on Linux;
  every Windows `GetLastError`/`WSAGetLastError` read directly follows its failing call.
- CI: posix_full_suite.sh (shard 0, all four POSIX runners) and `_n_carriers_ci.ps1` (windows-subgates)
  run the concurrency flagships at `NOVA_CARRIERS=4 NOVA_STEAL=2` and require `steals>0` from
  steal_spread_test (`NOVA_CARRIER_STATS=1`), in every stress run and in at least one default run.
