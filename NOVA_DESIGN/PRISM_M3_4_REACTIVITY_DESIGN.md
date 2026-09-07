# PRISM M3.4 — REACTIVITY: DESIGN

**Date:** 2026-09-04
**Status:** DESIGN ONLY. No compiler or runtime code. Implementation needs owner GO/NO-GO.
**Licensed by:** `M1_7_FALSIFIER_RESULT.md` (Bet 1 survives; two techniques measured tractable)
**Blocked behind:** T11 / M0.3 (runtime split) for the *browser* path only — the model below is
testable on the ANSI/HTML backends first, which is how it should be proven.

---

## 1. The problem, stated precisely

A face is a pure function `f(s: T) -> PrismNode`. A screen is many faces over one state tree. When
state changes, **which faces must re-run?**

Getting this wrong in either direction is fatal:
- Re-run everything ⇒ O(screen) work per keystroke. This is React's default, and the reason
  `memo`/`useMemo`/`useCallback` exist.
- Re-run too little ⇒ stale UI. A correctness bug, and the worst kind: intermittent and invisible
  in tests that re-render from scratch.

## 2. Why NOVA can do this statically when nobody else does

Every shipping framework tracks dependencies **at runtime**, and that is not a coincidence:

| Framework | Mechanism | Why not static |
|---|---|---|
| React | re-render subtree, diff a virtual DOM | JS components read arbitrary dynamic properties; no static read-set is derivable |
| Solid / Svelte 5 | signals — reads recorded via getters during execution | same; the wrapper *is* the tracking |
| Vue / MobX | observable proxies | same |

The blocker in all four is the host language: dynamic property access, mutable closure scope,
`eval`, and `any`-typed state make a static read-set undecidable in practice. **PRISM's faces are
different in four ways that together make static inference possible:**

1. State is an **immutable value**, not a mutable object graph.
2. Faces are **pure functions of their parameters** (PRISM axiom — no ambient state).
3. NOVA already runs **whole-program Hindley–Milner inference**, so every field access has a known
   type and a known owner.
4. There is no `eval` and no dynamic property naming on the common path.

**This is the actual novelty, and it is the answer to "why hasn't anyone tried this."** They have
not tried it because no mainstream UI framework's host language offers all four. It is not that
static inference was tried and failed; it is that it was never available.

**Consequence: PRISM pays zero runtime tracking cost.** Solid's fine granularity costs a getter on
every read plus a reactive wrapper on all state. PRISM's costs a compile-time pass and an integer
set-intersection per update. That is the performance case against Solid, and it is the one place
PRISM can beat the best reactive framework rather than tie it.

## 3. The mechanism

**Compile time.** For each face `f(s: T) -> Node`, compute `reads(f) ⊆ leafpaths(T)`:
- direct field reads `s.a.b`, at **leaf granularity** — required, because M1.7 measured that a
  god-object state type otherwise collapses granularity to 100% (`PrismCanvasCtx`: 88% mean,
  median 100%) and no amount of inference cleverness recovers it;
- transitively through callees, via the fixed point M1.7 prototyped;
- **sliced through field-wise reconstructors** — `g(p: T, …) -> T` returning `T(p.f0, p.f1, …)`.
  Result field *i* flows from arg *i*. M1.7 measured 90 such reconstructors in the corpus with a
  mean 49% identical pass-through, and slicing took `prism_ss_is_usable` from 11/11 leaves to
  **4/11**, matching a hand-derived answer.

**Runtime.** A state update produces a new immutable tree plus a **changeset**: the set of leaf
paths that differ. This is cheap precisely because updates are already functional reconstructions —
`_ss_advance` *knows* it replaced `ss_seen_ms` and passed ten fields through. The changeset is a
by-product of the update, not a diff.

**Invalidate** `f` iff `reads(f) ∩ changeset ≠ ∅`. Re-run only those faces.

Both sides are static integer sets, so the intersection is a bitmask AND — not a graph walk.

⛔ **The changeset as described here is INCOMPLETE — §9.4 found the hole.** Leaf paths alone
describe a *field* changing value. They cannot describe an element being **inserted into or removed
from a collection**, because no leaf's value changed — the collection's *shape* did. A structural
edit is therefore invisible to the model above, which would leave a table stale after a row is
added: a correctness bug, not a performance one.

So the changeset carries **two** kinds of entry:
- `path → v'` — a leaf's value changed (as above);
- `path +key` / `path -key` — an element entered or left a keyed collection.

This is a prerequisite for both §4(b) invalidation of a keyed row and §9's aggregate deltas, and it
is why keying and the changeset format must be designed together rather than in sequence.

## 4. ⛔ The hard part: collections

**This is the one thing M1.7 did not measure, and it is where this design earns or loses.**

A `list` field is one leaf to the analyser (14% of reachable leaves in the corpus are
collection-backed). At runtime it is N elements. A face reading `s.rows` scores one leaf and
depends on all N rows — so naive leaf invalidation re-renders a 10,000-row table when one cell
changes. That is worse than React, which at least diffs.

Three candidate designs, and the tradeoff is real:

**(a) Path wildcards.** Read-set entries become `rows.*.name`. Changing row 3's `name` matches, so
the whole table re-runs. Simple, sound, and insufficient — it is the naive case above.

**(b) Keyed sub-faces (recommended).** A face that renders a collection is *structurally* a face
per element: `row_face(item)` applied over `rows`. Each element face gets its own read-set over the
element type, and the changeset carries `rows[key].name`. Invalidation then hits exactly one row
face. This is what React's `key` and Solid's `<For>` achieve — but here it is **derived from the
program's shape rather than requested by the developer**, which is the whole point of Bet 1.
Cost: the compiler must recognise "map a face over a collection" as a first-class pattern, and the
element type needs a stable identity (a key) to address the changeset. Requiring a key is
acceptable *only* if it is inferred where derivable and diagnosed clearly where not — "this
collection needs an identity to update incrementally; `id` looks like one" beats React's silent
index-key correctness trap.

**(c) Runtime granularity for collections only.** Static for scalars, signal-style tracking for
collection elements. Hybrid, and honest about the fact that the static approach's weak point is
exactly the dynamic one's strong point. Falls back to Solid's per-read cost, but only for
collections.

★ **UPGRADED TO REQUIRED 2026-09-05 — on COST, not read-set size.** Modelling this on the 133-leaf console app (`tools/m34_keyed_subfaces.py`) showed the reason first given here (read-set size) was the metric M1.7 had just retired, and that fan-out passes with or without keying. The real argument is **invalidated WORK** (`M1_7_FALSIFIER_RESULT.md` §CRITERION): without keying, editing one comment re-runs `prism_con_selected_project`, which walks every project × issue × comment — **O(rows), unbounded in collection size**. With keying it re-runs one comment face, O(1). Marginal read-set mean 8.15 → 2.85, max 51 → 13; `selected_project` 51 → 1, `project_list` 32 → 0. That is a categorical difference, not a constant factor, and it is the one place PRISM would otherwise lose outright to React — which at least diffs its output. §4(b) is **load-bearing.**

**Recommendation: (b), with (a) as the sound fallback when a key cannot be inferred, and (c)
explicitly rejected** — a hybrid means two dependency systems, two failure modes, and two mental
models, which violates "one obvious way" and is how frameworks become C++.

### §4b measured against the corpus (2026-09-04)

Before designing key inference, I measured whether the pattern it depends on actually occurs.

**Getting the population right mattered, exactly as it did in M1.7.** A first pass found 132
"per-element faces" of which only **8%** read a key-ish field — apparently fatal. But that
population included `for sep in ["/", "\\"]` and loops over characters, where a key is meaningless.
Restricted to loops whose element is a **struct** (the body reads a declared field of it), the real
population is **43 faces**, and:

| | count | |
|---|---|---|
| element type resolvable from the read-set alone | **42/43** | key inference has something to work with |
| ...whose type carries an identity field (`id`/`key`/`name`/`slug`/`code`/`label`/`title`) | **26** | **62% directly keyable** |
| ...lacking any identity field | 16 | falls back to §4(a) |

**The 38% without an identity field are mostly POSITIONAL collections, where the index genuinely
*is* the identity** — `rt_seg_*` (route segments: segment 0, 1, 2 — the order *is* the meaning),
`a11y_*` findings, `gd_issue_*` audit issues. React's index-key trap is specifically about
**reordering and insertion**; a positional list that is rebuilt wholesale from a parse is not
subject to it, so index-keying those is correct rather than a compromise.

So key inference has three tiers, and only the third is a real loss:
1. **natural key present** — 62% of struct collections;
2. **positional, rebuilt wholesale** — index-keyed soundly, covering most of the remainder;
3. **genuinely unkeyable and reorderable** — falls back to §4(a) whole-collection invalidation,
   and must emit a diagnostic naming the collection, because this is the case where PRISM would
   silently re-render a large table.

**This does not settle §4** — it shows the pattern is present and mostly keyable in a *library*.
The load-bearing test is still a real table over a large collection, which is step 3 of §8.

## 5. Failure hunt — where this breaks

| Case | Static read-set | Consequence | Verdict |
|---|---|---|---|
| Conditional read `if s.a then s.b else s.c` | `{a,b,c}` | spurious re-run when `c` changes | **Acceptable** — over-approximation, still 3 leaves |
| Dynamic index `s.items[i].x` | `items.*.x` | see §4 | **The real problem**; §4(b) is the answer |
| Face takes `any` | undecidable | must assume "reads everything" ⇒ re-runs always | **Sound but useless.** This is a hard argument for the standing project law that `any` is only for genuinely dynamic data |
| Higher-order face (takes a fn) | depends on the passed closure | see below — the compiler already decides this | ✅ **RESOLVED 2026-09-05 against the compiler source** |
| Face reads a module-level `let` | not a parameter, so invisible | stale UI — a **correctness** bug, not a perf bug | ⛔ **Must reject at compile time.** A face reading mutable module state is unsound and must be an error, not a warning |
| Recursive state (tree of nodes) | cycle-safe closure gives finite paths | coarse over depth | Acceptable; same as §4 |

★ **A gap the original hunt missed: AGGREGATES.** `prism_con_stat_row` counts across every element of a collection (50 of 52 leaves). Keying cannot reduce it — an aggregate genuinely depends on every element, so any insert, delete or field change invalidates it. Keyed sub-faces solve *per-row rendering*; they do nothing for *fold over all rows*. Making that incremental needs a separate mechanism (maintain the aggregate as state and update it from the changeset, i.e. incremental view maintenance), which this design does **not** currently address. Every realistic dashboard has counts and totals, so this is not an edge case — it is the next design question after §4.

### Higher-order faces — resolved from the compiler, not assumed

This row was recorded as open, with "specialise per call site" guessed as the likely answer. The
compiler already answers it, and the answer is **partly worse than guessed** — which is why it was
worth reading rather than assuming:

1. **Call-site specialisation is already the norm.** `nova_compiler.nova` specialises unannotated
   parameters to the argument type seen at the call site — it is what "makes unannotated struct
   params lower to `fmul` instead of `nova_rt_mul`", and *"in NOVA unannotated is the NORM"*. So an
   ordinary face gets an **exact** read-set per specialisation. No conservative union needed.
2. **An explicit `any` blocks it** — the compiler treats `any` as *"a declaration that the parameter
   is polymorphic, so call-site specialization must not narrow it"* (`ir_any_params`). This
   independently confirms §5's `any` row: an `any`-typed face genuinely cannot have a static
   read-set, and the compiler already says so.
3. ⛔ **An ADDRESS-TAKEN function cannot be specialised at all.** When a function is passed as a
   value it is reachable through a `__fnref_` trampoline, so *"its call sites are NOT all visible
   and it cannot be specialized"* — it is compiled generically and **reads its fields BY NAME**
   through `nova_field_get_or`. That is precisely the higher-order case, and a by-name dynamic read
   has no derivable static read-set.

**Design consequence.** M3.4 does not need to invent this analysis: the compiler already computes
the address-taken set. So the rule is — exact read-set for specialised faces (the common case);
conservative "reads all of type `T`" plus a **diagnostic** for an address-taken face. The compiler's
own note that *"address-taken functions are rare, so this costs approximately nothing"* is an
existing claim about performance; whether it also holds for *faces specifically* is unmeasured, and
is the one number to check before relying on it.

**The one that must not be waved away is the module-level `let`.** Every other row costs
performance; that row costs correctness, silently. PRISM already has the mechanism to catch it —
faces are declared, so the pass can prove a face's inputs are exactly its parameters and reject
otherwise.

## 6. Competitive scorecard

| Property | React | Solid / Svelte 5 | PRISM (this design) |
|---|---|---|---|
| Dependency tracking cost at runtime | none (re-renders instead) | getter per read + reactive wrapper | **none — compile-time** ✅ |
| Granularity | component subtree | per-signal | **per state leaf** ✅ |
| Annotation burden | `memo`/`useMemo`/`useCallback`/`key` | runes / signals / `<For>` | **zero for scalars**; key inferred or diagnosed for collections ✅ |
| Collections | `key` (silent index-key trap) | `<For>` | inferred keyed sub-faces; **explicit diagnostic** when not derivable ✅ |
| Stale-UI risk | low (re-renders everything) | real (untracked async reads) | **rejected at compile time** ✅ |
| Escape hatch to dynamic state | ubiquitous | ubiquitous | `any` ⇒ degrades to always-re-run ⚠️ **loses** |
| Proven at scale | 10+ years, millions of apps | years, large apps | **zero apps** ⛔ **loses decisively** |

Two honest losses. The `any` fallback is a real regression versus a runtime tracker, which handles
dynamic state natively. And "zero apps" is not a detail — every row above is a design claim, and
none of it is evidence until a real application runs on it.

## 7. What would prove this WRONG

Falsifiable, in order of cost:

1. **Read-sets do not stay small on a nested >100-leaf app state tree.** Measured directly by
   `tools/m17_readset.py` on `prism_app_console` (in progress). Criterion: median ≤3 / mean ≤6
   leaves, no face >25%.
2. **Keyed sub-faces cannot be inferred** for a realistic table/list without developer annotation.
   Then §4 degrades to (a) and PRISM loses to React on the most common UI shape.
3. **Higher-order faces force a conservative union that swamps the read-set.** If specialisation is
   not tractable, HOF-heavy code loses granularity — and HOFs are mandated project style, so this
   would be self-inflicted.
4. ~~**Changeset construction is not cheap.**~~ ✅ **MEASURED 2026-09-04 — not a risk.** The design
   assumes a functional update knows which fields it replaced. Over the 90 reconstructors in the
   corpus, the changeset (fields *not* passed through identically) is **median 1 field, mean 1.99,
   and ≤2 fields for 88% of them**:

   | fields changed | 0 | 1 | 2 | 3 | ≥6 |
   |---|---|---|---|---|---|
   | reconstructors | 8 | **47** | 24 | 2 | 8 |

   Two notes on reading this. The *fractional* form says "51% of fields change", which is the same
   small-denominator artifact M1.7 exposed — a 2-field change on a 4-field type is 50%. Absolute is
   the meaningful measure. And the 8 wide outliers are **detector artifacts, not wide updates**:
   `prism_ss_begin_refresh` shows 11/11 because it constructs from `adv` (the result of
   `_ss_advance(s, now_ms)`) rather than from `s`, so no argument matches `s.field`. Its true
   changeset is 3 fields — `ss_status`, `ss_inflight_since`, `ss_seen_ms`. Composing reconstructors
   transitively removes these, so **1.99 is an upper bound; the real mean is lower.**

## 8. Recommended sequence (if GO)

1. **Measure on `prism_app_console`** — the M1.7 scale question. Cheap, and gates everything.
2. **Prototype the pass out-of-tree**, as `tools/m17_readset.py` already is. No compiler edit until
   the numbers hold on a real app.
3. **Design keyed sub-face inference** (§4b) against a real table before writing any of it.
4. **Reject faces reading module state** — smallest, highest-value correctness gate; independently
   useful even if reactivity is deferred. Split in two, because only the second half touches the
   compiler:
   - ✅ **detection — DONE**, `tools/m34_face_purity.py`, exit-code gated. Result over all 130
     modules: 21 declare a module-level `let`, 41 function-to-binding references, **0 mutating** —
     every one is a read-only constant — and **0 computed initialisers** (the separate known
     import-zero defect class). **The library is structurally compatible with this design today**,
     which also means the enforcement gate can be added without first fixing violations.
   - ⬜ enforcement in the compiler — a rejection, not a warning. Needs GO.
5. **Design the changeset format and keying TOGETHER** — §3's structural-delta hole means they are
   one design, not two. A keyed row cannot be invalidated, and an aggregate delta cannot be
   computed, from a changeset that only carries leaf values.
6. **Aggregates (§9) — REQUIRED**, and strictly after keying since a delta needs element
   identity. §9.6 measured them as 82% group-class with zero holistic, and §12 showed that
   without them three of six realistic actions stay O(N) however well collections are keyed.
   Build Tier 1 (`count`/`sum`) only; Tiers 2–3 remain out of scope.
7. Only then: compiler pass, RED tier, full arc (reconverge + both memory modes).

Steps 1–3 and 4(detection) need no compiler change and no GO. Steps 5–6 are design and also need
no GO. **Step 4(enforcement) and step 7 do.**

### Dependency order (the thing to get right)

```
§4b keyed sub-faces ──┬──> §3 changeset w/ structural deltas ──> §9 aggregates
                      └──> per-row invalidation
```

Keying is upstream of everything: it is required for bounded per-row cost (§CRITERION), it is the
prerequisite for aggregate deltas (§9.3), and it forces the changeset format (§3). Building it
first is not a preference — nothing downstream is well-defined without it.

---

## 9. Aggregates — incremental view maintenance

§5 identified aggregates as the gap keyed sub-faces cannot close: `prism_con_stat_row` reads 50 of
52 leaves because it *folds over every element*, so any insert, delete or field change invalidates
it. Keying fixes per-row rendering; it does nothing for a fold. This section designs the mechanism.
**Whether to build it is gated on measurement** (`tools/m34_aggregates.py`) — see §9.5.

### 9.1 Prior art, and why no frontend framework does this

| System | Approach | Relevance |
|---|---|---|
| Materialized views (Oracle, PG) | maintain the view, apply deltas | The classic result below comes from here |
| Differential Dataflow / DBSP (Materialize, Feldera) | Z-sets with multiplicities; aggregates as deltas | Strongest theory; proven at scale in databases |
| Adapton / self-adjusting computation | general incremental recomputation | General, but high constant factor per node |
| React / Solid / Vue / MobX | **none — the fold is recomputed in full** | A `computed` count over 10k rows re-runs entirely |

**No mainstream UI framework maintains aggregates incrementally.** Solid's memo avoids recomputing
when inputs are unchanged, but when one row *does* change it re-folds all N. So this is a genuine
differentiator — and also a warning: the reason nobody ships it is that the general case is
complex, and complexity is the thing PRISM must not accumulate.

### 9.2 The classical result that makes it tractable

An aggregate is **self-maintainable** iff its combining operator forms a **group** — associative,
with an identity and an **inverse**. The inverse is what lets a departing element be subtracted
without rescanning.

| Class | Examples | Insert | Delete |
|---|---|---|---|
| **Group** | `count`, `sum`, XOR-fold | O(1) | **O(1)** — subtract |
| **Semigroup only** | `min`, `max` | O(1) — compare | **O(N) rescan** when the current extreme leaves |
| **Holistic** | median, percentile, distinct-count, top-N | — | no bounded update |

This three-way split is not a heuristic; it is a property of the operator, so the compiler can
classify a recognised fold **statically and with certainty**, which is exactly what a
zero-annotation design needs.

### 9.3 Mechanism, and its dependency on §4

For a recognised fold `agg(op, xs, f)`:

1. Maintain the aggregate's current value as derived state beside the collection.
2. On a changeset entry for element `E` field `F` (`v → v'`), apply the delta:
   `count` → `p(E') - p(E) ∈ {-1, 0, +1}`; `sum` → `f(E') - f(E)`.
3. `min`/`max`: update on insert and on a non-extreme change; **rescan only** when the current
   extreme is removed or worsened.
4. Holistic: no incremental path — rescan, and **emit a diagnostic** so the developer knows that
   particular readout is O(N) per change rather than discovering it as jank.

⛔ **This depends on §4(b), and that ordering is not optional.** Computing a delta requires knowing
*which element* changed — i.e. element identity. Without keyed collections the changeset says only
"something under `rows` changed", which is precisely the information a delta cannot be derived
from. **Keyed sub-faces are a prerequisite for incremental aggregates, not a parallel feature.**

### 9.4 Failure hunt

| Case | Consequence | Handling |
|---|---|---|
| **Insert / delete** changes the *collection*, not a leaf | §3's changeset carries leaf paths only, so a structural edit is invisible | ⛔ **Extends §3**: the changeset must also carry structural deltas (element added / removed, with key) |
| **Predicate reads other state** — `count(issues where status == s.filter)` | changing `filter` invalidates the whole count | Correct and unavoidable: the aggregate's dependencies include its predicate's free variables. Full rescan, and it is *rare* — a filter change is a deliberate user action, not a data tick |
| **Float `sum`** | subtracting on delete accumulates rounding error | Real: databases hit this. Periodic full recomputation, or restrict incremental `sum` to integers. **Integer-only is the right v1** — silently drifting totals are worse than an O(N) recount |
| Fold not statically recognised | falls back to full recompute | Sound, and the honest default |
| Nested aggregate (count of projects whose issue-count > 0) | delta must propagate through two levels | Deferred. Compose only if the measurement shows nested aggregates actually occur |

### 9.5 Is it worth building? — gated on data

The mechanism above is sound, but it is **new machinery**, and this project's design principles say
a feature must justify itself against the complexity it adds. The deciding question is empirical:
**how many faces are aggregates, and what share are group-class (the cheap, high-value case)?**

- If aggregates are rare and mostly holistic → **do not build this.** Diagnose the O(N) readouts
  and move on; `stat_row` alone does not justify incremental view maintenance.
- If aggregates are common and mostly `count`/`sum` → build **Tier 1 only** (group class over keyed
  collections). That is a small, closed, statically-decidable mechanism covering the dashboard case
  every real app has.
- Tiers 2 (min/max) and 3 (holistic) are **not** v1 under any outcome — semigroup rescan-on-delete
  and holistic folds add real complexity for cases the data is unlikely to show as hot.

**Measured. See §9.6 below — the verdict is: build Tier 1, and only Tier 1.**

---

## 10. Key inference — the algorithm

§4(b) established keyed sub-faces are **required**, and §3/§9 established everything downstream
depends on them. This is the part that has to actually work: **where does the key come from, without
the developer writing one?** React makes the developer supply `key` and silently accepts a wrong
one. Getting this inferred — and refusing safely when it cannot be — is the whole of Bet 1 applied
to collections.

### 10.1 Recognising the pattern

A face is a **collection face** when its body iterates a collection-typed field of its state
parameter and builds output per element: `for x in s.rows` / `s.rows.map(…)` where the body reads
fields of `x` and produces nodes. The compiler sees this in the IR as a loop over a collection
whose body constructs nodes — no new analysis is required to *detect* it. The corpus population is
43 such faces (§4b), so the pattern is real and common.

### 10.2 Choosing the key — four rules, in priority order

**Rule 1 — the program's own lookup key. (Strongest; behavioural, not nominal.)**
If anywhere in the program an element of this collection is selected by a field —
`find(xs, fn(x) x.f == target)`, a filter to one element, an index built on `x.f` — then **`f` is
the identity the program itself already uses.** `prism_con_selected_project` is exactly this shape.

This is the rule that matters, because it is derived from *behaviour* rather than from naming. A
program that looks a row up by `conprj_id` has already declared what identifies a row; the compiler
is reading an existing fact, not guessing. It is also strictly better than React, where the
developer states the key separately from the lookup and the two can silently disagree.

**Rule 2 — a declared primary key.** If the element type is ORM-mapped, its primary key is the
identity, by definition. NOVA has an ORM with real primary keys, so this is free information for
exactly the data most likely to be rendered in a table. Cross-system link worth taking.

**Rule 3 — a nominal identity field.** `id` / `<prefix>_id` / `key` / `slug` / `uuid` / `code`.
Weakest of the three, a naming heuristic — but it covers 62% of struct collections corpus-wide and
9/10 element types in the console app, so it earns its place as a fallback rather than a basis.

**Rule 4 — positional.** If the collection is only ever *rebuilt wholesale* and never inserted into
or removed from mid-list, the index is a sound key. This is decidable from the reducers: if no
reducer produces a structural `+key`/`-key` delta (§3) for that collection, positional keying is
safe. `rt_seg_*` route segments are the canonical case — parsed as a unit, order *is* the meaning.

⛔ **This is precisely where React's index-key trap lives, so the condition must be checked, not
assumed.** React lets any developer use the index; it corrupts state on reorder or insert. Here the
index is used *only* when the compiler can prove no insert or removal occurs.

**Otherwise — refuse, and say so.** Whole-collection invalidation (§4a) plus a diagnostic naming
the collection: *"`s.rows` has no inferable identity, so editing one row re-renders all of them;
add an `id` field or select rows by a stable field."* Actionable, and it names the cost rather than
hiding it.

### 10.3 What makes a key VALID, and what cannot be proven

A key must be **unique** within the collection and **stable** across updates. Neither is provable
statically in general — and pretending otherwise is how this design would produce silent
corruption, which is worse than the O(N) it is trying to avoid.

- **Uniqueness:** not statically provable, but **cheaply checkable at runtime on insert** (the key
  is being added to an index regardless). A duplicate key is a real bug in the developer's data, so
  the honest behaviour is to *detect and report* it, not to silently mis-associate rows. Rule 2's
  ORM primary key is the one case where uniqueness is guaranteed by construction.
- **Stability:** a key field that a reducer *mutates* is not an identity. This **is** statically
  checkable with machinery that already exists — §9's changeset tells us exactly which fields
  reducers write. **A candidate key field that appears in any reducer's write-set is rejected**,
  falling through to the next rule.

That second point is the one to get right: an unstable key silently swaps two rows' state, which
presents as a UI bug with no stack trace. Rejecting it at compile time costs nothing.

### 10.4 Failure hunt

| Case | Consequence | Handling |
|---|---|---|
| Two rules disagree (lookup field ≠ `id` field) | ambiguous identity | **Rule 1 wins** — behaviour beats naming. If they disagree, the `id` field is probably not what identifies the row *to this program* |
| Key is a compound (`(project, number)`) | single-field rules all miss | Falls to §4(a) + diagnostic. Compound keys are a v2 extension, not a v1 hole to paper over |
| Collection of primitives (`list<string>`) | no field to key on | Positional (Rule 4) or whole-collection. Fine — these are short in practice |
| Nested collections (issue → comments) | inner needs its own key | Applies recursively; the console app exercises this at depth 3 |
| Key changes type across branches | unsound to index on | Reject; fall through |

### 10.5 Why this beats React, stated precisely

| | React | PRISM (this design) |
|---|---|---|
| Who supplies the key | **the developer, every list** | inferred; developer writes nothing |
| Wrong key | silently corrupts row state | Rule 1 derives it from the lookup the program already does |
| Index key | always permitted, corrupts on insert/reorder | permitted **only** when no structural delta is provable |
| Unstable key | undetected | **rejected at compile time** — key fields in a reducer write-set are disqualified |
| No key available | renders anyway, subtly wrong | refuses to key, invalidates whole collection, **names the cost** |

The claim is not that PRISM keys better than a careful React developer. It is that PRISM keys
correctly **without requiring one**, and fails loudly rather than silently where React fails
silently. That difference is the entire point of Bet 1.

### 10.6 Unmeasured

Rule 1's coverage is **not yet measured** — §4b measured how many element types *have* an identity
field (nominal, Rule 3), not how many are *looked up by* one (behavioural, Rule 1). Rule 1 is the
load-bearing rule, so this is the next measurement, and it should be done before any of this is
built.

### 9.6 VERDICT — measured 2026-09-05: **build Tier 1, and only Tier 1**

`tools/m34_aggregates.py` over the whole corpus (131 state types, 2245 fns, 414 app-state faces):

| | count | share |
|---|---|---|
| **Aggregate faces** | **38** of 414 | 9.2% |
| — **self-maintainable** (group: `count`, `sum`) | **31** | **82%** |
| — not self-maintainable on delete (`min`/`max`) | 5 | 13% |
| — **holistic** (median, percentile, distinct, top-N) | **0** | **0%** |
| — unclassified | 2 | 5% |

**§9.5 said: "if aggregates are common and mostly `count`/`sum` → build Tier 1 only." That is
exactly what the data shows.**

Three findings decide it:

1. **Zero holistic aggregates.** The class with no bounded incremental update simply does not occur
   in real PRISM code. Tier 3 was designed for a case that does not exist here — do not build it.
2. **82% are group-class**, i.e. O(1) on both insert and delete. That is the cheap, closed,
   statically-decidable mechanism, and it covers essentially all of the real cost.
3. **The 5 `min`/`max` cases are concentrated in the root page composers** (`prism_con_console`,
   `_html`, `_ansi`, `breadcrumb`) — which inherit the worst class from something they call rather
   than folding themselves. Tier 2 therefore buys little: **do not build it either.**

**Cost.** Aggregate faces carry a **median read-set of 2.5 leaves against 1.0 for non-aggregates** —
2.5× — so they are meaningfully the more expensive faces despite being under a tenth of the
population. (The tool also reports mean 14.97 vs 3.19, but that mean is **skewed by the root
composers** at 89 leaves each and should not be quoted; the median is the robust figure. Same
population trap as §CRITERION, third occurrence.)

**What they actually fold over** is exactly what the design predicted: `nq_items` (unread
notification badge), `conws_projects` (open- and urgent-issue counts), `rt_router_routes`,
`sy_conflicts`, `gd_ar_issues`. Dashboard counters — the case every real application has.

★ **UPGRADED BY §12: this is NECESSARY, not merely justified.** The invalidation simulation found that with keying fully applied, **three of six realistic user actions remain O(N)** and an aggregate is the cause in every case — `stat_row` folds over every issue on `add_new_issue`, and three aggregates fold on `dismiss_notification`, where keying therefore buys **1.0×**. Aggregates, not collections, are the dominant remaining cost.

**Decision: implement group-class incremental aggregates only** (`count`, `sum`, and folds with a
group inverse), strictly after §4(b) keying, since a delta needs element identity. `min`/`max` and
holistic folds fall back to full recomputation with a diagnostic — which the data says costs
almost nothing.

**Limits of this measurement.** The tool was written by a subagent that hit its session limit before
running it; I ran it and checked its population against the known figures (414 app-state faces
reproduced from `m17_readset.py`). It is static and syntactic, so a fold hidden behind an unusual
helper is missed, and 2 of 38 remain unclassified (`prism_sy_flush_ready`, `prism_sy_in_conflict`).
Neither gap changes the verdict: zero holistic and 82% group-class are not close calls.

### 10.7 MEASURED 2026-09-05 — Rule 1 is NOT load-bearing. Rule 3 is.

> ⛔ **EVERY Rule 1 COVERAGE FIGURE IN §10.7–§10.10 IS INFLATED.** §10.12 found the
> detector counts *filter predicates* (`x.nn_auto == 0`) as identity lookups. The percentages
> below are upper bounds pending a re-measure with the literal/variable discriminator. The
> *conclusions* they support are affected too — read §10.12 before quoting any of this.

§10.6 named Rule 1's coverage as the load-bearing unknown and said it should be measured before any
of this is built. Measured (`tools/m34_key_inference.py`), and **the design's own premise is wrong**:

| | collections | share |
|---|---|---|
| **both rules fire** | 3 | 30% |
| **Rule 1 only** (behavioural) | **0** | **0%** |
| **Rule 3 only** (nominal) | **6** | **60%** |
| neither | 1 | 10% |
| **Rule 1 coverage** | 3 | **30%** (lower bound) |
| **any rule fires** | 9 | **90%** |

**Rule 1 never fires alone.** Every collection it identifies, Rule 3 also identifies — and the two
**never disagree**: the looked-up fields are `concmt_id`, `coniss_id`, `conprj_id`, which are
exactly the nominal identity fields. So §10.4's "Rule 1 wins on disagreement" tiebreak is
**low-stakes**, because there are no disagreements to break.

**I over-claimed Rule 1.** §10.2 called it "the strongest; behavioural, not nominal" and "the rule
that matters." On this evidence the naming heuristic I ranked *third and weakest* is carrying 90% of
the coverage, and the principled behavioural rule adds nothing on top of it.

**But Rule 1's real value is different from what I designed it for.** Zero disagreements across
every case where both fire means Rule 1 works as a **validator**, not a primary source: where the
program's own lookup agrees with the nominal `id`, that is independent confirmation the name is a
real identity and not just a suggestive label. That is worth keeping — it converts Rule 3 from a
naming *guess* into a naming guess *corroborated by behaviour*. **Revised ordering: Rule 3 proposes,
Rule 1 confirms or overrides.**

### ⛔ 10.8 The finding that matters more: key inference needs TYPED collections

The corpus has **131 state types but only 10 collection fields whose element type is knowable** —
and **all 10 are in `prism_app_console.nova`**, the one file that types its collections as
`list<PrismConX>` rather than bare `list`.

Everywhere else in PRISM's 131 modules, a collection is a bare `list`, so **the element type is not
recoverable and no key can be inferred at all.** The analysis is not failing to find keys; there is
nothing for it to look at.

This makes the corpus-wide numbers above *entirely* a measurement of one file, and it is a hard
prerequisite the design had not identified:

- **Key inference — and therefore §4(b), §3's structural deltas, and §9's aggregate deltas — all
  require `list<T>`-typed collection fields.** Everything downstream in this design assumes an
  element type that mostly does not exist in the code today.
- The console app got 90% coverage *because* it was written with typed collections. That was
  described as a technique for making the falsifier work; it is in fact a **precondition of the
  whole reactivity design**.
- So there is a concrete, unglamorous prerequisite task ahead of any compiler work: **type the
  collection fields across `prism/`**. It is mechanical, it is not RED-tier, and nothing in §3, §4b,
  §9 or §10 functions without it.

**⛔ CORRECTION 2026-09-05 — the prerequisite is 14 fields, not 63.** The "63 bare collection
fields" figure above (and in the trackers) was an overstatement by 4.5×. Breaking it down properly:

| | count | |
|---|---|---|
| collection fields, total | 63 | |
| — `dict`/`map`/`set` | **21** | **excluded**: iterating one yields KEYS (strings), not element structs — and a dict's key is *already explicit*, so key inference does not need it |
| — `list` | 42 | |
|   of which **solidly typeable** | **11** | one candidate struct, ≥2 distinct field reads in the loop body |
|   thin evidence (1 field read) | 3 | needs a human look |
|   lists of primitives / never iterated | 28 | a list of strings has no key anyway — irrelevant to key inference |

**So the real work is ~14 field declarations**, a small reviewable batch rather than a sweep of the
library.

Getting here took two wrong passes, both mine, and both the same class of error that has recurred
throughout this campaign: the first collected field reads on the loop variable **across the whole
corpus** instead of within the loop body, which produced nonsense like
`wz_done -> list<PrismCanvasCtx>`; the second failed to exclude **dicts**, and since `for k in
look.props` iterates a dict's string keys, it "inferred" `PrismLook.props -> list<PrismLook>` and
`PrismNode.attrs -> list<PrismPickOption>` — the latter contradicting an explicit design note that
`attrs` *"stays a generic dict"*. Verified against the source before correcting rather than after.

Sanity checks passed before trusting any of this: the tool reproduces the known 9/10 nominal
keyability for the console app and independently identifies `PrismConReaction` as the single
unkeyable element type, matching §4b.

### 10.9 RE-MEASURED after typing the 11 fields — the population doubled, and both §10.7 claims shift

Typing the 11 collection fields took the visible population from **10 collections to 21**, which is
the first library-wide (rather than one-file) measurement of key inference:

| | before typing (10 colls) | **after typing (21 colls)** |
|---|---|---|
| both rules fire | 3 (30%) | 9 (**42.9%**) |
| **Rule 1 only** | **0 (0%)** | **1 (4.8%)** |
| Rule 3 only | 6 (60%) | 7 (33.3%) |
| neither | 1 (10%) | 4 (**19.0%**) |
| **Rule 1 coverage** ⛔[INFLATED — see §10.12] | 30% | **47.6%** |
| **any rule fires** | 90% | **81.0%** |

**Two corrections to §10.7, both against my earlier wording:**

1. **"Rule 1 never fires alone" is no longer true.** It fires alone in one case (4.8%). So Rule 1 is
   *not* purely redundant with the naming heuristic — it contributes coverage the nominal rule
   cannot. Its coverage nearly doubled (30% → 47.6%) simply by making more collections visible. It
   is still not load-bearing (Rule 3 remains the wider net), but "validator only" understates it.
   **Revised: Rule 3 proposes and covers; Rule 1 both corroborates and extends.**

2. **Overall coverage is 81%, not 90% — the console app flattered it.** `prism_app_console`'s
   structs were written with explicit `_id`/`_name` fields, so it scored 9/10. Across real library
   code the figure is 81%, and **19% of collections can be keyed by neither rule** — those fall to
   §4(a) whole-collection invalidation plus a diagnostic. That is the honest number to design
   against, and it is exactly the sort of flattering-sample error this campaign has hit repeatedly.

**Still zero disagreements** where both rules fire, across a doubled population — so §10.4's
"Rule 1 wins" tiebreak remains untested by real data, and remains low-stakes.

### 10.10 FINAL — all 14 fields typed. And my §10.7 refutation was itself an artifact.

With every typeable collection field annotated (24 collections visible, up from 10):

| collections visible | 10 | 21 | **24** |
|---|---|---|---|
| **Rule 1 coverage** ⛔[INFLATED — see §10.12] | 30% | 47.6% | **54.2%** |
| Rule 1 fires *alone* | 0 | 1 | **2** |
| any rule fires | 90%* | 81% | **83.3%** |
| neither | 10%* | 19% | **16.7%** |

<sub>*the 10-collection figure was one file (`prism_app_console`), whose structs were written with explicit `_id` fields.</sub>

**⛔ The trend is the finding.** Rule 1's coverage rose monotonically — 30% → 47.6% → 54.2% — **as
collections became visible, not as anything about the rule changed.** §10.7 concluded "Rule 1 is
not load-bearing; the naming heuristic I ranked weakest carries the coverage." That conclusion was
drawn on a corpus where 85% of collections were invisible to the analysis, and it weakened with
every field typed. My original §10.2 ranking — Rule 1 strongest — may simply have been right, and
its refutation was an artifact of missing type information rather than evidence against it.

**The honest position** — ⛔ **superseded by §10.12: the 54.2% is INFLATED (it counted filter
predicates as lookups) and a disagreement HAS since appeared.** As written at the time:
**Rule 1 and Rule 3 are comparably strong** (54.2% vs 75%), they never
disagree across 24 collections, and Rule 1 now contributes 2 collections the naming rule cannot
reach. Neither is "the" rule.

**And the 16.7% remainder is not a gap — it is exactly Rule 4's case.** All four:

| collection | element | why it has no field key |
|---|---|---|
| `GdAuditReport.gd_ar_issues` | `GdIssue` | a **derived report list**, rebuilt wholesale each audit |
| `PrismExplain.ex_hotspots` | `PrismHotspot` | a **derived report list**, rebuilt wholesale |
| `PrismDoc.tm_doc_runs` | `PrismRun` | **inherently positional** — run order *is* the document, and runs are rebuilt canonically on every edit |
| `PrismConComment.concmt_reactions` | `PrismConReaction` | needs a **compound key** `(emoji, by)` |

Three of four are rebuilt-wholesale lists, which is precisely the condition §10.2 Rule 4 requires
for index-keying to be *sound* rather than React's trap. So **effective coverage is ~100%**, and the
single genuine gap is compound keys — already recorded in §10.4 as a v2 extension, and now known to
affect exactly one collection in the corpus.

### 10.11 Verification of the typing change

The 14 field annotations touched 12 library modules, so the 13 KATs run initially were not a
sufficient gate. Built the transitive dependency graph over `prism/`: 11 changed modules reach
**18 modules**, exercised by **20 of the 130 KATs**. All 20 rebuilt and re-run under
kill-on-timeout: **RAN=20, FAILURES=0**, with zero-length output counted as a failure so a silent
pass cannot register as green.

⛔ **The first attempt at this was a FALSE GREEN and is worth recording.** The work-list was written
by Python (CRLF) and read by a bash loop, so every `$k` carried a trailing `
`, every `cp` failed,
and `|| continue` skipped all twenty **silently** — printing `build failures: 0`. The tell was that
`0 failures` came with **one** artifact instead of twenty; the single success was the last line,
which had no trailing newline and therefore no `
`.

**Rule adopted:** every batch reports an **attempted** count beside its failure count, and the
caller asserts attempted == expected. A failure count alone cannot distinguish "all passed" from
"nothing ran" — the same failure mode as the four instruments in the macOS campaign that reported
success while measuring nothing.

---

## 12. SIMULATED — what one user action costs (2026-09-05)

`tools/m34_invalidation_sim.py`, over `PrismConState` (**133 leaves** — the 109 quoted earlier is
stale; typing the collections grew the tree). Work per action, charging a collection-iterating face
N units and a scalar face 1, at **N = 1000**:

| action | A: no reactivity | B: leaf-granular, unkeyed | C: keyed | B/C | C is |
|---|---|---|---|---|---|
| **edit one comment's text** | 11015 | 6007 | **1** | **6007×** | **O(1)** |
| add an issue (`+key`) | 11015 | 6007 | 1006 | 6.0× | O(N) |
| dismiss a notification (`-key`) | 11015 | 3004 | 3000 | **1.0×** | O(N) |
| change the sort column | 11015 | 2004 | 2004 | **1.0×** | O(N) |
| session token refresh | 11015 | 5 | 5 | 1.0× | O(1) |
| toggle a preference | 11015 | 5 | 5 | 1.0× | O(1) |

### ⛔ Keying reaches O(1) for ONE of six actions

`edit_comment_text` — the commonest editing action — goes **11015 → 1 unit**. That is the design
working exactly as intended, and it is the single strongest number in this campaign.

But three actions stay O(N) *with keying fully applied*, and the reason is the same each time:

* **`add_new_issue` (6.0×, still O(N))** — the row faces key perfectly; `prism_con_stat_row` still
  folds over every issue workspace-wide.
* **`dismiss_notification` (1.0× — keying buys literally nothing)** — two causes at once.
  `PrismNotice` (`nn_level`/`nn_text`/`nn_auto`/`nn_ttl`) has **no identity field**, so §10 cannot
  key it in either direction; and three aggregates (`stat_row`, `notification_badge`,
  `unread_notification_count`) fold regardless.
* **`change_sort_column` (1.0×)** — a global predicate change. Every row's position may change, so
  keying is inapplicable *by design*, not by omission. Correct and unavoidable.

### The conclusion that changes priority

**Aggregates — not collections — are now the dominant remaining cost.** §9.6 measured aggregates as
82% group-class with zero holistic and concluded "build Tier 1 only." This simulation upgrades that
from *justified* to **necessary**: without incremental aggregates, three of six realistic actions
remain O(N) no matter how well collections are keyed.

Revised ordering: **§4b keying → §3 structural changeset → §9 Tier-1 aggregates**, and the third is
no longer optional.

### One concrete, small fix

**`PrismNotice` should carry an identity field.** A notification queue is among the most common UI
elements in existence, and today it is unkeyable — which is why `dismiss_notification` is the worst
row in the table. This is a one-field change to `prism/widget/prism_notice.nova`, not a design
problem, and it converts that action from 1.0× to keyable. (Deferred here: it is a library edit
needing its own KAT re-run, not a design change.)

### Limits, as flagged by the tool itself

* **Model B already assumes §3's structural changeset fix.** A genuinely pre-§3 system could not
  observe a row insert at all — a *correctness* bug, not a cost one. So B is not "the worst possible
  system"; B and C are compared on cost with both already correct.
* The simulator's `build_models()` duplicates `m34_keyed_subfaces.main()`'s orchestration order
  rather than importing it — a maintenance risk if that order changes.
* `m34_keyed_subfaces.py`'s generic scanner only detects `fn(v) EXPR` closures, so plain `for`-loop
  aggregates need a hand override. Verified load-bearing: **0 of those 3 faces** ever receive a
  `PrismNotice`-owned field from any generic detector.
* All six actions run with `in_scope=True`; the scoping fallback is documented but unexercised.

### ⛔ 10.12 §10.4's "Rule 1 wins" is UNSAFE AS WRITTEN — a real false positive found it

§10.10 concluded that Rule 1 and Rule 3 "never disagree across 24 collections, so §10.4's
Rule-1-wins ordering remains low-stakes." **A disagreement has now appeared, and it is the
catastrophic kind:**

| collection | Rule 1 says the key is | Rule 3 says |
|---|---|---|
| `PrismNoticeQueue.nq_items` | **`nn_auto`** — a 0/1 flag | `nn_id` |

**Following §10.4 as written would key a notification queue by a two-valued flag**, collapsing every
auto-dismissing notice into one key. Not a subtle imprecision — total collapse of row identity.

**Why the detector was fooled.** Rule 1 looks for an equality comparison on an element field. In
`prism_notice.nova` those are `if it.nn_auto == 0` (line 140) and `it.nn_auto == 1` (113, 160) — the
overflow-eviction logic "find the oldest AUTO-DISMISSING entry". Those are **filter predicates**, not
identity lookups, and a bare "is there an `==` on this field" test cannot tell them apart.

### The discriminator, and it is precise

An **identity lookup** compares a field against a **variable or parameter** — `x.id == target`, where
the right-hand side is the thing being searched for. A **filter predicate** compares against a
**literal constant** — `x.nn_auto == 0`. So:

> **Rule 1 admits a candidate only when the comparison's other operand is a variable, never a
> literal.** A field compared solely against constants is a *classifier*, not an identity.

Additional guards worth having, since one false positive nearly keyed a UI by a boolean:
* **reject a field whose domain is provably tiny** — an `int` flag documented `0/1`, or an enum with
  a handful of variants, cannot be an identity however it is compared;
* **require the field be read but never written by any reducer** (§10.3 already demands stability);
* where Rule 1 and Rule 3 disagree, **prefer neither silently** — diagnose, because a disagreement
  now means one of the two detectors is wrong, which is exactly what happened here.

### Two of my own conclusions are revised

1. **§10.4's "behaviour beats naming" is withdrawn as an unconditional rule.** It is sound only for
   comparisons against a variable. Unguarded, naming (Rule 3) was the *safer* signal — the opposite
   of what §10.2 claimed.
2. **Rule 1's measured coverage is INFLATED.** The 30% → 47.6% → 54.2% progression in §10.7/§10.10
   counted filter predicates as lookups. The true Rule 1 coverage is lower by an unmeasured amount,
   and the "Rule 1 rose as visibility rose" trend is partly an artifact of that. **Re-measure with
   the literal/variable discriminator before relying on any Rule 1 figure.**

**The lesson, which is the campaign's recurring one at a new level:** every earlier error was a
measurement artifact that made a number wrong. This one would have made the *shipped framework*
wrong — a UI keyed by a boolean. It was caught only because an agent questioned a tool it was told
to reuse rather than trust, and because a `nn_id` field added an hour earlier finally created the
first disagreement for the policy to be tested against.

### 10.13 DISCRIMINATOR BUILT AND RE-MEASURED (2026-09-05) — and §10.7 was right after all

§10.12's literal/variable discriminator is implemented (`tools/m34_key_inference.py`): Rule 1 now
admits a candidate **only when the far side of the `==` is a variable**, never a literal, and the
rejections are printed rather than silently filtered.

**It rejected three fields — all `0/1` flags, all compared only against constants:**

| field | comparisons | |
|---|---|---|
| `PrismNotice.nn_auto` | `0`, `1` | the one that would have keyed a notification queue by a boolean |
| `RtRoute.rt_route_is_sheet` | `0`, `1` | **same class, newly found** |
| `RtSegment.rt_seg_lit` | `0`, `1` | **same class, newly found** |

So it was not an isolated slip: **three of the corpus's Rule 1 candidates were filter predicates.**

| | before | **after** |
|---|---|---|
| both rules fire | 12 | 11 |
| **Rule 1 only** | 1 | **0** |
| Rule 3 only | 7 | 8 |
| neither | 4 | **5** |
| **Rule 1 coverage** | 54.2% | **45.8%** |
| any rule fires | 83.3% | **79.2%** |

**⭐ This settles a back-and-forth in my own analysis.** §10.7 concluded *"Rule 1 is not
load-bearing; Rule 3 is"* — Rule 1 never fired alone. §10.10 then **withdrew** that, arguing the
low coverage was an artifact of the untyped corpus, since Rule 1 rose 30% → 47.6% → 54.2% as
collections became visible.

**§10.10's withdrawal was itself wrong.** That rise was inflated by filter predicates. With the
discriminator, **Rule 1 fires alone 0% of the time** — exactly as §10.7 originally found. The naming
heuristic I ranked *third and weakest* in §10.2 carries the coverage; the behavioural rule
corroborates but never reaches a collection the nominal rule misses.

**Final position on §10.2's rule ordering:** Rule 3 (nominal) proposes and covers. Rule 1
(behavioural) **validates** — its value is confirming that a nominal `id` is the identity the
program actually uses, and, now, *nothing else*. "Behaviour beats naming" is withdrawn for good.

**Unchanged:** the simulator's six action rows are byte-identical (`attempted 6, completed 6`), since
it asks only the boolean "is any key derivable" and Rule 3 independently supplies `nn_id`.

### 12.1 ⛔ The simulator UNDERSTATES keying for sort and filter — a unit-model limitation

`m34_invalidation_sim.py` marks `change_sort_column` as `global_predicate=True` and charges a full
rescan under both models, giving **1.0× — keying appears to buy nothing.** That is an artifact of
the cost model, not a property of the design.

**Sorting changes the ORDER of rows, not their CONTENT.** Under §4(b) keying:

* each row face's read-set is *that row's own fields*;
* `consrt_field` lives in the viewer slice and appears in **no row's read-set**;
* therefore **no row face is invalidated** — the rows are unchanged, only their sequence differs.

A keyed reconciler handles that by **moving** already-rendered rows, which is exactly what React's
`key` buys. Unkeyed, every row must be re-rendered because nothing identifies which output
corresponds to which element.

**The same holds for a FILTER change**: rows that remain are untouched; only rows *entering* the
view need rendering, and rows leaving need removing.

**Where the model goes wrong:** it charges "a collection-iterating face = N units" without
distinguishing two very different costs —

| cost | sort/filter under keying | relative expense |
|---|---|---|
| recompute the **ordering** | O(N log N) comparisons on extracted keys | cheap |
| re-**render** each row (build its node subtree) | **0 rows** | expensive |

The table face genuinely does re-run to recompute the ordering — that part is real. But it re-runs
a *comparison*, not N *renders*, and rendering is the dominant term. The simulator collapses both
into one unit.

**Consequence: keying is MORE valuable than §12's table shows**, on two of the most common
interactions in any real UI. The honest reading of that 1.0× row is *"the simulator cannot see the
difference here"*, not *"there is no difference"*.

**Not fixed here deliberately.** Correcting it means splitting the unit model into compare-cost vs
render-cost and re-deriving every row of §12, which is a larger change than the finding warrants
today — and a wrong fix would silently move numbers the design now depends on. Recorded so the 1.0×
is not quoted as evidence against keying.

---

## 14. ⛔ IMPLEMENTATION PREREQUISITE FOUND (2026-09-05, on receiving GO)

Before writing any compiler code, one check: **the compiler has ZERO occurrences of `face`.** It has
no notion of one. Every §3–§13 mechanism assumes the pass can identify *which functions are faces*,
and nothing in the compiler can.

### The shortcut that must be refused

The obvious fix — "a face is any fn returning `PrismNode`" — would **hardcode PRISM into a
general-purpose compiler.** NOVA is a language, not a UI framework; `nova_compiler.nova` must not
know what a `PrismNode` is. That coupling would be far harder to remove later than to avoid now.

### The correct decomposition

**The read-set analysis is a GENERAL capability. PRISM is a consumer of it, not its owner.**

> For a function `F` and a parameter `p` of struct type `T`, compute the set of leaf paths of `T`
> that `F` reads — transitively through callees, sliced through field-wise reconstructors.

Stated that way it mentions no UI concept at all, and it is independently useful (dead-field
elimination, effect analysis, incremental recomputation generally).

### Where it lands in the compiler

Field reads are **already visible in the IR**: `x.price` lowers to a `field_get` instruction
(`nova_compiler.nova:11501`), and struct reflection (`__field_get`) is already generated. So the
pass is: walk each function's instruction list, trace `field_get` chains back to a parameter, record
the leaf path, then take the fixed point over the call graph (the algorithm `tools/m17_readset.py`
already prototypes and `m17_slicing.py` extends).

### Revised order under GO

| # | step | tier | depends on |
|---|---|---|---|
| 1 | **general read-set pass over IR** — no PRISM knowledge | RED, full arc | nothing |
| 2 | expose it (attribute or query) so a consumer can ask "what does `F` read of `p`?" | RED | 1 |
| 3 | **a way to mark a face** — M3.1's `face` declaration, or an attribute | YELLOW | — |
| 4 | face-purity enforcement (reject a face reading module state) | YELLOW | 3 |
| 5 | changeset + keyed invalidation (§3/§4b) | RED | 1, 3 |
| 6 | Tier-1 aggregates (§9) | RED | 5 |

**Step 4 was previously listed as the smallest first increment. It is not available first** — it
cannot be written until step 3 exists, because "a face reading module state" is unstatable while the
compiler cannot identify a face. Step 1 is the true starting point, and it is the largest single
piece.

**Consequence for the M0.3-vs-M3.4 ordering:** unchanged. M3.4 step 1 still needs no browser and is
still provable on the ANSI/HTML backends. But its first increment is bigger than the §8 sequence
implied, which is worth knowing before committing weeks to it.

## 15. IMPLEMENTATION SPEC — the general read-set pass (step 1)

Written on receiving GO, before any compiler edit. This is the algorithm, precisely, so
implementation is mechanical rather than exploratory.

### 15.1 Hook point: the AST, not the IR

`nova_compiler.nova:11501` notes that in some lowering paths (e.g. inside `.map(fn(x) x.price)`) a
receiver type is erased to `any` in the **IR**. The AST, walked after type inference has run, does
not have this problem — every `member` expression's base still carries whatever type information
the checker assigned it. **The pass therefore runs on the typed AST, not on IR instructions.**

Field access is `Expr("member", fieldName, 0, [baseExpr], [], line)` (`nova_compiler.nova:21-27`,
construction sites e.g. line 1208). A chain `x.a.b` is nested: `Expr("member","b",0,[Expr("member",
"a",0,[Expr("ident","x",...)],[],_)],[],_)`.

### 15.2 The core function

```
fn readset_of(fn_name: string, param_name: string, param_type: string) -> dict
    // returns {leaf_path: 1} -- a set, encoded as a dict for O(1) membership
```

**Algorithm**, matching `tools/m17_readset.py`'s prototype, now scope-correct instead of
regex-matched:

1. Build a local alias set `{param_name}`, seeded with the parameter itself.
2. Walk the function body's statement list. On `let y = <expr containing only param/alias
   references and non-branching field/index access>`, add `y` to the alias set — this is what lets
   `let s = state; s.field` resolve.
3. For every `member` expression whose base (after resolving through aliases) is a name in the alias
   set: record the dotted path from the parameter, e.g. `member(base=member(base=ident("s"),
   "workspace"), "projects")` with `s` aliasing `state` records `workspace.projects`.
4. **Leaf vs. struct field**: if the field's declared type (from the struct's field table, already
   built by the compiler for `__field_get`, see `nova_compiler.nova:4908`) is itself a known struct
   type, do not stop — a subsequent `.sub_field` on the same chain extends the path. If the type is
   not a struct (or is `list`/`dict` without a type parameter), the path terminates there: a leaf.
5. **Calls**: when an alias (or the parameter itself) is passed as an argument to another
   user-defined function `G` at parameter position `i`, recurse into `readset_of(G, G's i-th param
   name, param_type)` and union the (path-prefixed) result. Memoize per `(fn_name, param_name)` to
   handle recursion and to make the whole-program fixed point terminate.
6. **Reconstructor slicing** (§10.11's technique, already proven in `m17_slicing.py`): if `G`'s
   return type equals `param_type` and its body is `param_type(arg0, arg1, ...)` positionally
   matching the struct's declared field order, do not union `G`'s whole read-set — instead, for each
   result field the caller subsequently reads, resolve which of `arg0..argN` produced it and recurse
   only into that argument's sub-expression.

### 15.3 What step 1 does NOT do yet

* No notion of a "face" — this computes a read-set for **any** function given a parameter, which is
  the general capability §14 argued for. PRISM-specific consumption (marking a face, rejecting one
  that reads module state) is step 3+.
* No changeset, no keying, no invalidation. Step 1 is read-only analysis.
* No codegen change. The pass computes a value; nothing yet consumes it to alter emitted output.
  **This keeps early iterations reconverge-safe by construction** — if the pass's own code is
  deterministic (no hash-map iteration leaking into output, no timestamps; see the LLVM-IR
  determinism rule in `quality-standards.md`), self-compilation is unaffected.

### 15.4 First deliverable, concretely

An internal query, exercised by a KAT rather than by end-user syntax (there is no `face` keyword
yet): a compiler-internal test harness that calls `readset_of` on known functions in a fixture
`.nova` file and asserts the exact leaf-path set, including:
* a direct read (`s.field`);
* a chain through nesting (`s.a.b`);
* an alias (`let t = s; t.field`);
* a call-graph traversal (`f` calls `g(s)`, `g` reads `s.field`);
* a reconstructor slice (matching `m17_slicing.py`'s `_ss_advance`-shaped case);
* a negative: a field NOT read must NOT appear.

### 15.5 Gate

RED tier, full arc: reconverge (`gen5.ll == gen6.ll`), `nova_ci` both memory modes, the new KAT
wired into the gate. No exception for "it's just an analysis pass" — §14 already found the general
shortcut everyone reaches for (typing to `PrismNode`) is exactly the mistake to avoid, and the same
discipline applies to verification.

### 15.6 Compiler reconnaissance (done 2026-09-05, before redispatch) — resolves §15's open questions

Investigated the actual structures rather than leaving them for the implementer to rediscover.

**The struct field-type oracle exists and is safe to use as complete.** `b.ir_sdefs: dict`
(`IrBuilder.ir_sdefs`, declared line 11813) maps every struct AND enum-variant name to its
`list<Param(name, type, default)>` field list. It is populated at `nova_compiler.nova:26639`
(`b.ir_sdefs[name] = params`) inside a pass that walks every `type`/`enum` declaration across the
whole program — **before** individual function bodies are code-generated (confirmed by tracing
several consumers, e.g. `ir_bind_variant_payload_type` at line ~11887, which reads `b.ir_sdefs`
while processing an arbitrary function body and assumes it is already complete).

**Consequence for §15.2 point 4 ("is this field's type a struct"):** `contains(b.ir_sdefs, ftype)` —
exactly the check the pass needs, reusing the existing table rather than building a second one.

**⛔ There is no existing "function name → body" table — build one.** Grepped `tag == "fn"`: ~15
separate one-off sweeps over the program's top-level statement list exist (arity collection, default
handling, generics instantiation, etc.), each for its own narrow purpose. None persists a reusable
`fn_name -> Stmt("fn", ...)` map. **The read-set pass's call-graph step (§15.2 point 5) needs one**,
to resolve callee `g` at a call site into `g`'s actual body and parameter list.

Consistent with the existing style (one more sweep of the same top-level statement list these other
passes already walk), build `fn_bodies: dict` once, before computing any read-set, as
`{fn_name: Stmt("fn", ...)}` over every top-level `Stmt` with `tag == "fn"` in the fully-resolved,
post-import program (the same list the ~15 existing sweeps iterate). This is new state, not a
reuse — say so plainly in the implementation, and build it exactly once per compilation, not once
per `readset_of` call.

**Net effect on §15.2:** point 4's oracle already exists (`ir_sdefs`); point 5 needs one new,
cheaply-built table (`fn_bodies`) that nothing in the compiler currently provides. Both facts are
now settled, not open questions for whoever implements next.

---

## 16. ✅ STEP 1 IMPLEMENTED AND GATED (2026-09-06)

`readset_of(fn_name, param_name, param_type) -> dict` is now real code in
`nova_compiler.nova` (~406 lines, before `run_self_test()`), wired into CI as
`_readset_gate.ps1` / `[CI 2h2/3]`. Full RED-tier gate passed: reconverge byte-identical,
direct `self-test` observation of the 6-case KAT, full regression both memory modes
(3592 PASS / 0 FAIL / 0 SKIP).

### §15.6 correction — the implementation does NOT reuse `ir_sdefs`

§15.6 assumed the pass would query a live `IrBuilder.ir_sdefs`. The implementation instead
builds its **own** self-contained `sdefs`/`field_types`/`fn_bodies` tables directly from the
parsed statement list. This is the right call, not a deviation to fix: `ir_sdefs` only exists
**mid-codegen**, inside a live `IrBuilder` — and §15.4's own KAT design parses the fixture via
`tokenize`+`parse_program` directly, **never invoking codegen at all**. Requiring `ir_sdefs`
would have made the pass inseparable from the codegen pipeline, exactly the kind of coupling
this design has repeatedly refused elsewhere. §15.6 undersold this; corrected here.

### Two things reviewed and found true, one limitation found and NOT yet fixed

- **Verified independently**: `let` and plain reassignment desugar to the *identical*
  `Stmt("assign", ...)` — there is no separate AST tag for a fresh binding (confirmed against
  a pre-existing comment at `nova_compiler.nova:3792`, itself left by earlier match-arm work).
  The whole alias-tracking mechanism depends on this being true.
- **Call-graph traversal specializes per call-site** using the *argument's* resolved type
  rather than the callee's declared parameter type — this is deliberate and correct: it
  matches the compiler's own existing call-site specialization for unannotated struct params
  (the property found in §5's HOF investigation), rather than fighting it.
- ⛔ **The six-case KAT exercises only straight-line code** — assign, return, call. No `if`,
  `while`, `for`, or `match`. The generic statement walker *claims* a uniform
  `(tag,name,expr,body,else_body)` shape covers every statement kind, including conditionals
  and loops, but **nothing in this diff tests that claim**. Real PRISM faces use `if`/`match`
  constantly (`prism_ss_is_usable`, for one). **This must be broadened before the pass is
  trusted for real face read-sets** — it is fine for step 1's scope (general capability, no
  consumer yet) but is the first thing step 2/3 needs to close.
- The memoization is an honestly-disclosed **least-fixed-point-from-empty approximation**:
  sound for termination on a recursive call graph, not a claim of precision on mutual
  recursion. For M3.4's actual purpose this direction of error is dangerous (an omitted read
  means a face that should re-run doesn't — stale UI, the exact failure §1 named as the worst
  kind). Real PRISM code has essentially no relevant recursion, so this is acceptable for now
  but must be revisited before the pass is relied on for a real face's correctness.

### Environmental lesson worth keeping

Two spurious `exit=-1 timedout=False` failures during verification, on this exact source and
on an unrelated pre-existing test, neither reproducible by hand. Root cause: a stray
`nova_p1.exe` left running by the implementation agent's own incomplete session, racing file
writes in the shared `test_programs/` directory with every subsequent verification attempt.
Found by checking `Get-Process` before assuming a code regression. **A future `-1
timedout=False` on this host should be investigated as environmental (stray process, file
lock) before being read as a real failure** — this is now the second documented instance of
that exact signature.

### 16.1 The concrete validation target for the control-flow gap

`prism_ss_is_usable` (`prism/app/prism_session.nova`) is the case that proves §16's gap matters, and
should be the acceptance test once §16's KAT broadening lands:

```nova
fn prism_ss_is_usable(s: PrismSession, now_ms) -> bool
    if type_of(now_ms) != "int"
        return false
    let adv = _ss_advance(s, now_ms)          // reconstructor -- sliced (§10.11)
    if adv.ss_access_sec == 0                 // read inside an `if` condition
        return false
    let st = prism_ss_status_name(adv.ss_status)   // read passed into a CALL
    if st != "active" and st != "refreshing"
        return false
    adv.ss_seen_ms < adv.ss_expires_at        // reads in the tail expression
```

It exercises **every mechanism the pass has, simultaneously**: four `if` statements, an alias
(`adv`) bound to a reconstructor result requiring the §10.11 slice, a call into another function
(`prism_ss_status_name`), and reads in a tail expression.

⛔ **Why this is the right target and not just a nice example:** *every* field that matters here —
`ss_access_sec`, `ss_status`, `ss_seen_ms`, `ss_expires_at` — is read **inside or after an `if`**.
If the generic statement walker mishandled conditionals, this function would return an
**incomplete** read-set — and an omitted read is precisely the failure §1 named as the worst kind:
a face that should re-run doesn't, so the UI goes stale, intermittently and invisibly. A read-set
that is too *large* costs performance; one that is too *small* costs correctness.

**Expected result** (hand-derived, matching §SCALE's independent measurement of this same function):
`{ss_access_sec, ss_status, ss_seen_ms, ss_expires_at}` — four leaves, sliced, **not** all 11 fields
of `PrismSession`. `tools/m17_readset.py` computes the same answer by a completely different route
(regex over source text rather than the real AST), so the two are a genuine cross-check of each
other rather than one restating the other.

### 16.2 ✅ Control-flow gap CLOSED — and §16's environmental diagnosis was only half right

**The gap is closed.** The KAT went 6 → 12 cases (`if` both-branches, `if` no-else, `while`,
`for`, `match` arms, plus a negative spanning all of them). The algorithm was **not touched** —
these are tests that verify `rs_walk_stmt`'s uniform-walk claim rather than a patch working around
it. The claim held. Gated RED-tier: reconverge byte-identical, direct `self-test` observation of
`ALL 12 KAT CASES PASSED`, full regression both modes 3592/0/0.

**★ Structural fact the KAT surfaced, worth keeping:** a `match` arm is **not** shaped like an `if`
body. It is its own `Stmt("arm", ...)` with the **pattern occupying the `expr` slot**. The generic
walker handles it only because pattern tags (`pat_ctor`, `pat_var`, …) never collide with the
`member`/`call` tags the expression walker acts on — so patterns are walked *harmlessly* rather than
*by design*. That is a real invariant the pass now depends on. If a future pattern form ever lowers
to something containing a `member` expression, this silently starts recording phantom reads.

### ⛔ §16's "Environmental lesson" was WRONG in its cause — corrected

§16 attributed the spurious `exit=-1 timedout=False` failures to *a stray leftover process*. That
was a symptom, not the cause, and the correction matters because the real cause is a **standing
infrastructure hazard**, not a one-off.

**Actual cause:** an **orphaned `nova_ci.ps1`** (PID 28060), left running by an implementation agent
that died on its session limit mid-verification, still active 20+ minutes later.

**Mechanism:** `_proc_util.ps1` rewrites `$NOVA_HOME/lib` and `$NOVA_HOME/std` — copying `prism/`,
`forge/`, `std/` in — **unconditionally, every time any script dot-sources it**. Two concurrent runs
each rewrite the library files the other is compiling against. Concurrency is unsafe *by
construction*.

**Why it resisted diagnosis for four attempts:** the failure moved between passes (1, then 3, then
1 again) and never reproduced by hand, because it depended on the timing of an invisible background
job. It was misdiagnosed three times — stray process, then disk pressure, then `Invoke-Timed`
itself. It **also inflated a perf bench by 168%**, which read as a genuine performance regression
and vanished the instant the orphan was killed.

**Fixed, not just documented** (commit `3974a2a1`): `Stop-StrayCompilers` now includes `clang` (an
orphaned *link* holds files open exactly as an orphaned compile does), and a new
`Assert-NoConcurrentNovaRun` guard makes both entry points **refuse to start** while another run is
active, naming the offending PID. A build that declines to run is a minor annoyance; one that
reports a false FAIL — or a false PASS — costs hours and can be believed.

**The generalisable lesson:** on this host, `exit=-1 timedout=False` on a build step that runs fine
by hand means **check for a concurrent or orphaned run first**. Not disk, not the timeout wrapper,
not the code.

## 17. Marking a face — no new syntax needed (2026-09-06)

§14 listed "a way to mark a face" as step 3, tier YELLOW, and assumed it meant M3.1's `face`
declaration syntax. **It does not have to.** The compiler already has a general annotation
mechanism, and using it collapses §14 steps 3 and 4 into one small change.

### The mechanism already exists

`nova_compiler.nova` parses annotations generically into `Expr("ann", name, ...)` /
`Expr("ann_with_arg", name, [arg], ...)` attached to a `Stmt`'s `annotations` list. Existing
consumers: `@test`, `@entity`, `@service`, `@deprecated`, `@get`/`@post`/`@put`/`@delete`/`@patch`,
`@export`, `@repr(C)`, `@redact`, `@opaque`. **Adding `@face` requires no parser change at all** —
only a consumer.

### `@test` is the template to copy, and it is a good one

`@test` (`nova_compiler.nova:4720`) does not merely tag a function — it **enforces its contract at
compile time**: the function must return `bool` and take no parameters, or compilation fails with a
clear diagnostic. The reasoning in its own comment is worth preserving: NOVA's uniform `i64`
lowering means a `void`/`int` return would silently slip through the generated `if name()` and
report a passing test as failed. So it rejects at compile time rather than producing a silently
wrong answer later.

**That is exactly the shape face-marking needs**, and exactly the shape §5's face-purity rule
demands.

### What `@face` should enforce

A function marked `@face` must satisfy, checked at compile time with a named diagnostic:

1. **At least one parameter of a known struct type** — otherwise there is no state to compute a
   read-set over, and the annotation is meaningless.
2. **⛔ It must not read mutable module-level state** — §5 identified this as the one failure mode
   that costs *correctness* rather than performance: such a read is invisible to read-set analysis,
   so the face never re-runs and the UI goes stale, intermittently and invisibly. `tools/
   m34_face_purity.py` already measured that **0 of 131 PRISM modules violate this**, so the rule
   can be enforced immediately with no cleanup backlog — the rare, valuable case of a correctness
   gate that costs nothing to adopt.
3. **It must not return its own state parameter's type** — that is a *reducer*, not a face
   (§CRITERION's distinction; conflating the two was the original 71.9% category error).

### Why this ordering is now better than §14's

§14 said step 4 (face-purity enforcement) was blocked behind step 3 (marking a face) and could not
be built first. With `@face` as an annotation, **they are the same change**: the annotation gives
the compiler the set of faces, and the enforcement is the annotation's own contract check — the
`@test` pattern exactly. Tier stays YELLOW (no codegen change, a new diagnostic and a pass over
already-parsed annotations), but the full RED-tier gate still applies because it edits
`nova_compiler.nova`.

**Deliberately still deferred:** `readset_of` is not yet *called* on faces. `@face` marks and
validates; wiring the read-set through to invalidation is §3/§4b and needs the changeset design.
Keeping those separate keeps each change independently gateable.

### 16.3 ⛔ A committed stale `_gen4.exe` makes two gates silently test the WRONG compiler

Found while gating `@face` (2026-09-06). The move-semantics gate failed with 7 assertions —
**reproducibly**, which ruled out the concurrency hazard of §16.2 and initially looked like a real
regression from the `@face` change.

It was neither. `_move_gate.ps1:20` (and `_farray_perf_gate.ps1:30`, identically) resolve the
compiler as:

```powershell
$nova = if (Test-Path "$PSScriptRoot\_gen4.exe") { ..._gen4.exe } else { ...gen3_test.exe }
```

`_gen4.exe` is meant to be a **freshly built** gen4 (that is what `_gen4build.ps1` exists for). But a
**stale copy is committed to the repo** — 1.49 MB against the real compiler's 2.65 MB — and a stale
file satisfies `Test-Path` exactly as well as a fresh one. So the gate silently ran a compiler old
enough to predate the very feature it validates:

```
error[E1002]: unknown identifier 'move'; did you mean 'remove'?
```

**Proof it was the binary, not the code:** with the stale `_gen4.exe` moved aside and *no source
change whatsoever*, the same gate reports `MOVE-GATE OK (14/14 assertions)`.

**Why this one was more dangerous than §16.2's race.** The concurrency bug produced *non*-reproducible
failures, which at least signals "environment". This one reproduces perfectly, so every instinct says
"real regression in your diff" — it burns time in exactly the wrong direction, and it silently
weakens two gates for anyone who never notices.

**The fix is not "delete the file"** — `Test-Path`-then-prefer is the actual defect. A gate that can
transparently run a stale binary is a gate that can pass while proving nothing. It should either
rebuild `_gen4.exe` itself, or verify freshness (timestamp/hash against `gen3_test.exe`) and **fail
loudly** rather than fall back silently. Refreshed the committed copy for now so the gates are
honest; the `Test-Path` pattern remains a live hazard in both scripts.

**Generalised rule for this repo, now three-for-three:** when a gate fails, ask *"is it testing what I
think it is?"* before asking *"what did I break?"* — tonight that was a concurrent orphaned run
(§16.2), a stale mismatched `.ll`/`.exe` pair, and now a stale committed compiler. All three made a
gate report something true about the **wrong artifact**.

### 17.1 ✅ `@face` LANDED AND GATED (2026-09-06)

Committed `f6765c12`. Reconverge byte-identical, direct self-test observation, full regression both
memory modes **3592 PASS / 0 FAIL / 0 SKIP**.

**§17's prediction held**: no parser change was needed. The general annotation mechanism absorbed
`@face` as a pure consumer, and §14's steps 3 and 4 genuinely collapsed into one change.

**One deviation from spec, reviewed and accepted.** Rule 2 is implemented *stricter* than
`tools/m34_face_purity.py`: the Python tool flags a module-level cell only when the same function
also mutates it; the compiler rejects **any read** of one. That is the sound reading — staleness does
not require the *reading* function to be the mutator, only that some code *can* mutate the cell.
Verified safe empirically rather than by argument: **no existing code uses `@face`**, so the stricter
rule cannot break anything, and a fast-path guard makes the check free until someone opts in.

**Verified behaviours** (probed by hand against the real compiler, not inferred from the KAT):

| case | result |
|---|---|
| valid `@face` | compiles clean |
| no struct parameter | **E1320** |
| reads mutable module state | **E1321** |
| returns its own state type | **E1322** |
| **unannotated** fn violating all three | **compiles** — opt-in proven |

That last row is the load-bearing one: it proves this cannot break existing code.

### ⭐ 17.2 What is now true, and what the next step is

The **foundation is complete**: the compiler can compute a face's read-set (§16), and can identify
and validate a face (§17). Both are general capabilities with no PRISM coupling.

⛔ **Nothing consumes either yet.** `readset_of` is not called from `@face`. That is deliberate and
is why every change so far has been reconverge-safe: they add analysis without altering emitted
output.

**The next step is the one that changes behaviour** — §3's changeset plus §4b's keyed invalidation:
a state update must produce the set of changed leaf paths, and invalidation must re-run only the
faces whose read-sets intersect it. That is where reactivity stops being analysis and starts being
a framework, and it is the first change in this sequence that will *not* be trivially
reconverge-safe, because it touches what the runtime does at update time.

Acceptance target remains §16.1's `prism_ss_is_usable`: four sliced leaves, not eleven fields, with
the read-set computed through four `if` statements, an aliased reconstructor result, and a call into
another function.

## 18. §3's runtime bridge — reconnaissance before implementation (2026-09-06)

§3 says *"Both sides are static integer sets, so the intersection is a bitmask AND — not a graph
walk."* Implementing that raises a question §3 never answered: **how does the runtime learn a face's
read-set?** It is computed at compile time by `readset_of`; nothing carries it into the running
program.

### The precedent exists, and it is exact

`@redact` already does precisely this shape of thing. The compiler folds a per-struct bitmap at
compile time (`ir_sredact`, populated at `nova_compiler.nova:26628`) and **emits a registration
call** into the generated program (`:29364`):

```llvm
call void @nova_rt_register_struct_redact(i64 <struct_hash>, i64 <bitmask>)
```

and the runtime stores it against the struct's metadata (`nova_runtime.c:22296`). Read-set emission
can follow this pattern exactly: fold each `@face`'s read-set into a mask at compile time, emit a
`nova_rt_register_face_readset(face_id, mask…)` call, and let the runtime hold it.

This matters because it means **§3's runtime side needs no new mechanism** — only a new consumer of
an established one. It is also the point where these changes stop being reconverge-trivial: this is
the first one that alters emitted output.

### ⛔ BUT: the 64-bit assumption is already violated by the acceptance target

`redact_mask` is a `uint64_t`. §3's "bitmask AND" silently assumes a state type has **≤64 reachable
leaves**. Measured against the real corpus:

| state type | reachable leaves |
|---|---|
| **`PrismConState`** | **134** ⛔ |
| `PrismConWorkspace` | 50 |
| `PrismConProject` | 32 |
| `PrismConIssue` | 23 |

Exactly one type exceeds 64 — and it is **`PrismConState`, the state of the ops console**, which
§16.1 names as the acceptance target for this whole feature. So the very case the design must
handle is the case a single-word mask cannot represent. This is not a hypothetical future scaling
concern; it is true today, on the only realistic app in the corpus.

### Consequences for the implementation

1. **A single `i64` mask is insufficient.** Options: a multi-word mask (an array of `i64`, index =
   leaf/64, bit = leaf%64 — keeps the AND cheap and is the obvious extension of the existing
   pattern), or an interned path-set id with a runtime-side set structure (more general, loses the
   "one instruction" property §3 was buying).
2. **Prefer the multi-word mask.** §3's whole performance argument is that invalidation is a
   register-level AND rather than a graph walk; a 3-word AND for a 134-leaf state preserves that
   property, where a hash-set lookup would not.
3. **The leaf→bit assignment must be deterministic and stable**, or the emitted IR is
   non-deterministic and *reconverge breaks* (`quality-standards.md`'s LLVM determinism rule). The
   ordering must come from the struct's declared field order walked in a fixed traversal, never
   from dict iteration.

**Recorded before implementation deliberately.** Discovering the 64-leaf ceiling *after* building a
single-word mask would mean rewriting both the emission and the runtime side, and would likely be
found by `PrismConState` failing in a way that looks like an analysis bug rather than a
representation limit.

---

## §19 — ⛔ THE EMITTED METADATA WAS NOT SELF-DESCRIBING (found in review of §18's slice, 2026-09-06)

§18's read-set emission was implemented, reconverged byte-identical, and hand-verified correct on a
nested-struct probe (`EpWrap`: 5 leaves, `ep_render_tag` → mask 16, `ep_render_inner` → mask 3 —
declared-field-order depth-first numbering, exactly right). Review before commit found **two gaps
that share one fix**, and one incorrect belief about what had been proven.

### 19.1 What reconverge did NOT prove

`nova_compiler.nova` contains **zero `@face` annotations** (`grep -c '^@face'` = 0), and
`build_face_readsets` returns `{}` immediately when a program has no face. So the compiler's
self-compilation **never executes the emission path** — the byte-identical fixpoint passed
*trivially* with respect to this change, exactly as the three prior analysis-only commits did.

⛔ **Reconverge cannot be the determinism gate for face emission.** The gate must be:
compile a face-bearing program **twice** and compare the `.ll` hashes. Any future slice whose
output is only reachable from a `@face` program inherits this blind spot.

### 19.2 Gap 1 — the mask's index space is type-relative, and the type was not recorded

Emitted: `nova_rt_register_face_readset_meta(face_id, leaf_count, word_count)` + per-word calls.
Stored: `{face_id, leaf_count, word_count, words}`. **No state type anywhere.**

Bit *j* only means anything relative to `leaf_paths_of(T)` for a specific `T`. §4b's contract is
"a state update produces the set of changed leaf paths; invalidation re-runs the faces whose
read-sets intersect it" — a consumer holding a changeset over `PrismConState` **cannot determine
whether face F's bit 3 indexes `PrismConState` or some other struct.** The data is unusable by its
own next consumer. Caught now it is one extra `i64`; caught after commit it is a breaking ABI
change across compiler *and* runtime.

### 19.3 Gap 2 — a second struct param's reads are invisible (74 real functions)

`_check_one_face` rule 1 requires **at least one** struct param. `build_face_readsets` selects the
**first** (`if sp_type == "" and contains(tables.sdefs, ptype)`) and ignores the rest. So
`fn render(state: AppState, theme: Theme) -> Node` is legal, and **every read of `theme.*` is
absent from the read-set** ⇒ a theme change never invalidates the face ⇒ it never re-renders.

This is the *same* correctness failure mode E1321 exists to prevent for mutable module state,
re-entering through a parameter instead of a global. Measured incidence of the two-struct-param
shape in the live corpus: **74 functions** — the first being
`prism_con_prefs(theme: PrismConTheme, density: PrismConDensity)`, i.e. the theme case itself.
Rejecting the shape (a new E1323) was considered and **rejected**: `(state, ctx)` and
`(state, theme)` are legitimate, common UI shapes, and M1.7 already found `PrismCanvasCtx` passed
alongside state. Forbidding it would make `@face` unusable on the real corpus.

### 19.4 The fix (one change closes both)

Key each read-set group by **(face_id, state_type_hash)** and emit **one group per struct
parameter** rather than one per face:

```
nova_rt_register_face_readset_meta(i64 face_id, i64 state_type_hash, i64 leaf_count, i64 word_count)
nova_rt_register_face_readset_word(i64 face_id, i64 state_type_hash, i64 word_idx, i64 word_bits)
```

- **Self-describing.** A changeset over `T` intersects only groups whose `state_type_hash` is
  `type_name_hash(T)` — the same DJB2 the struct-name registry already uses, so a consumer that
  has a `T` value can find its groups without new machinery.
- **Multi-param becomes correct rather than silent.** `theme.*` reads land in the `Theme` group.
- **Dedupe key widens** from `face_id` to the pair; the runtime's idempotence check must compare
  both, or a face's second param overwrites its first.
- **Ordering stays structural:** params in declared order, leaves in declared order. Determinism
  argument is unchanged — but must now be proven by 19.1's double-compile, not by reconverge.

---

## §20 — THE INVALIDATION MECHANISM (M3.4 §4b) — design complete, measured


### 20.1 The cost model — establish WHAT to optimize before choosing a mechanism

Two costs, three orders of magnitude apart:

| cost | magnitude | when |
|---|---|---|
| computing the changeset | O(leaves) scalar compares — **134** for `PrismConState` | per state update (user interaction, ~10²/sec) |
| **re-running a face** | builds a whole `PrismNode` tree — M1.7's "invalidated work" unit, up to **11015** for `edit_comment_text` | per invalidated face |

~13k compares/sec is **nothing**. The expensive thing is re-running faces, which is exactly what
the compile-time read-sets let us skip.

⇒ **Optimize face re-runs. Do not optimize changeset computation.**

### Rejected: compile-time write-sets

`ReconInfo.ctor_args` (`nova_compiler.nova:34607`) already records a reconstructor's positional
constructor arguments, so for a reducer `g(p: T, …) -> T` with body `T(p.f0, p.f1, x, p.f3)` the
**write-set** is derivable statically: argument *i* is either literally `p.f_i` (unchanged) or
something else (written). Invalidation edges would then be fully static —
`readset(F) ∩ writeset(G) ≠ ∅` — with zero runtime diffing.

**Measured and rejected.** Of 97 reducer-shaped functions `g(p:T,…)->T` in `prism/`, only **13
(13.4%)** satisfy `detect_reconstructor`'s admissibility test (single-statement body that is a
positional ctor call of the return type); 71 have multi-statement bodies and 13 call a
constructor *wrapper function* (e.g. `_prism_con_with_viewer` → `prism_con_state(state.con_workspace,
v, …)`) rather than the raw type name. Widening the test would lift coverage — but it is
**optimizing the cost that does not matter** (20.1). Kept as a possible future fast path; not on
the critical path.

*This is the second time in M3.4 that an elegant static mechanism lost to measurement (cf.
§CRITERION's four criterion revisions). Establish the cost model before designing the optimization.*

### 20.2 Changeset production — runtime structural diff

`diff(old: T, new: T) -> changeset`, a multi-word bitmask over `leaf_paths_of(T)` using **the
identical leaf numbering the compiler emitted** for read-sets (declared-field-order depth-first,
`nova_compiler.nova:34948`). Same numbering is the whole point: it makes §20.4 a word-wise AND
rather than a path-string comparison.

### 20.3 The structural-sharing short-circuit — and its soundness condition

Reducers rebuild only the parts that change, so an unchanged nested struct field is the **same
pointer** in old and new. Pointer equality therefore proves a whole subtree unchanged, making the
diff **O(changed)** rather than O(leaves) — the same property that makes React's `===` check and
Clojure's persistent structures cheap.

⛔ **This is only sound if `T` is never mutated in place.** NOVA *permits* mutation: `x.f = v`
lowers to a `field_set` instruction (`nova_compiler.nova:14956`, whose own comment covers
`arr[i].f = x`). A mutation leaves the pointer identical while the contents change ⇒
**under-invalidation ⇒ permanently stale UI**, the worst failure class in a reactive system.

Measured: in-place struct field assignment appears **0 times** in `prism/*/*.nova` — the corpus is
purely functional. So the fast path applies to 100% of the real corpus, but it must be **guarded,
not assumed**: a library written in the permitted mutating style would silently stop re-rendering.

**Guard (compile-time, per state type):** does any `field_set` in the program target a value whose
type is `T` or reachable from `T`? If **no** → mark `T` pointer-diffable. If **yes** → fall back to
the full leaf-wise diff for `T`. The developer writes functional reducers and gets O(changed)
invalidation; if they mutate, the compiler quietly takes the correct slower path.

**The analysis must be conservative in exactly one direction.** `pointer-equal ⇒ unchanged` must
never be wrong (under-invalidation = stale UI = correctness bug). `pointer-different ⇒
maybe-changed` merely over-invalidates (an extra render = wasted work, still correct). So when the
analysis cannot prove mutation-freedom, it must assume mutation.

### 20.4 The intersection

Face F re-runs iff, for some word *i*: `changeset.words[i] & readset.words[i] != 0`, where both
masks are indexed over the same leaf numbering for the same `state_type_hash`. Cost:
`ceil(L/64)` AND-plus-branch — **3 words** for `PrismConState`'s 134 leaves. Register-level, as §3
promised.

§19.4's per-parameter groups are what make this correct for the 74 real two-struct-param functions:
a changeset over `Theme` intersects the face's `Theme` group, not its `AppState` group.

### 20.5 Keyed sub-faces — the actual §4b deliverable

A face over `list<T>` has a read-set over `T`'s leaves, but the mask cannot say *which element*
changed. Unkeyed, any single element's change intersects the read-set and invalidates the entire
list ⇒ **O(N) re-render for a 1-element edit**. That is M1.7's headline measurement:
`edit_comment_text` costs **11015 units unkeyed → 1 unit keyed**.

So the changeset for a collection must be `(key → leaf mask)`, not a single mask, and the key must
be **stable caller-supplied identity** — the reason `nn_id: string` was added to `PrismNotice`
(`prism/widget/prism_notice.nova:55`, "Never empty").

⛔ A key must be **stable and identifying**. An earlier draft of this policy proposed keying a
notice queue by `nn_auto` — a 0/1 flag — which would collapse every auto-dismissing notice into one
key. Withdrawn. A boolean, a positional index, and any value the reducer itself rewrites are all
disqualified.

### 20.6 Where this stands against the alternatives

| system | dependency tracking | per-read cost | precision |
|---|---|---|---|
| React | none — re-renders the subtree, diffs the **output** VDOM | 0 | work ∝ output size |
| SolidJS / Svelte 5 | runtime signal subscriptions | subscription bookkeeping on **every read** | exact, incl. conditional reads |
| Vue | runtime proxies | proxy trap per access | exact |
| **NOVA** | **compile-time read-sets** | **0** | union over all control-flow paths |

NOVA's win: dependencies are known before the program runs, so there is **no subscription
bookkeeping, no proxy, and no dependency graph to maintain at runtime** — invalidation is a 3-word
AND.

⚠ **Where NOVA loses, stated plainly:** a static read-set is the **union over all control-flow
paths** (`rs_walk_stmt` walks both `if` branches — verified by the KAT cases "if-both-branches" /
"if-one-branch"). A signal system tracks what a read *actually* did on this run. So a face with
`if show_details { read a.b.c }` carries `a.b.c` in its read-set even on renders where
`show_details` was false ⇒ **over-invalidation NOVA cannot avoid and Solid can**. The cost is
bounded by construction (extra renders, never stale ones), but it is a real loss, not a tie.

### 20.7 What would prove this design wrong — MEASURED

The falsifier: if over-invalidation from union-over-branches costs more than a runtime-tracked
system's per-read bookkeeping saves, §20.6's tradeoff goes the wrong way.

**Bounded by measurement** (`NOVA_DESIGN/tools/m34_conditional_reads.py`, over `prism/*/*.nova`).
For each face, every read of its state param is classified UNCONDITIONAL (executes on every call,
at the function's base indentation) or CONDITIONAL (lexically inside `if`/`else`/`while`/`for`/a
`match` arm). Reads reachable *only* conditionally are exactly what a signal system can exclude and
a static read-set cannot:

| | |
|---|---|
| faces analysed (reducers excluded) | **391** |
| distinct field reads | **489** |
| reachable ONLY conditionally | **18 — 3.7%** ← upper bound on over-invalidation |
| faces with zero conditional-only reads | **384 — 98.2%** ← static *is* runtime-precise |

So for **98.2% of real faces the static read-set equals what a runtime tracker would compute**, and
the theoretical loss is capped at 3.7% of reads — against which NOVA saves *all* subscription
bookkeeping. It is an upper bound twice over: a conditional read still usually executes when its
branch is taken. Worst offenders are small predicate helpers (`prism_ev_describe` 5/7,
`prism_ev_same` 5/8) — a `match` over an event type where each arm touches different fields, i.e.
cheap faces where an extra re-run costs almost nothing.

### Closed transitively — the direct bound was not the whole story, and it held anyway

The measurement above counts only DIRECT `p.field` reads, so a *delegated* read behind a conditional
(`if x { helper(p) }`, where the whole of `helper`'s read-set is conditional) was invisible to it.
Since M1.7 found direct-only counting undercounts read-sets by **34%** once callees are followed,
that bound could not be trusted as final. `NOVA_DESIGN/tools/m34_conditional_transitive.py` closes
it by reusing `m17_readset.py`'s own delegation fixed point and running it **twice** — once over all
edges (the static read-set), once over **unconditional edges only, seeded with unconditional direct
reads** (what always executes). The difference is precisely what a signal tracker can exclude:

| variant | face/param pairs | leaves | conditional-only | static == runtime-exact |
|---|---|---|---|---|
| loops treated as executing | 936 | 1904 | **63 — 3.3%** | **893 — 95.4%** |
| loops counted as conditional (worst case) | 936 | 1904 | **128 — 6.7%** | 865 — 92.4% |

A `for`/`while` body runs whenever its collection is non-empty — the normal case for a UI list, and
a signal system would register those reads too — so counting loops as conditional *overstates* the
loss. Both are reported; the honest figure is the first, with 6.7% as the pessimistic ceiling.

**The two measurements are independent and agree in magnitude** (3.7% direct over 391 faces; 3.3%
transitive over 936 face/param pairs — the transitive population is larger because it covers every
struct param, not just the first). So §20.6's conceded loss is real but small: **~3%, at most ~7%**,
against which NOVA eliminates *all* per-read subscription bookkeeping. §20.7 is closed; the
tradeoff is favourable and now rests on measurement rather than assertion.

Residual imprecision, stated: both tools classify conditionality **lexically** (indentation +
`if`/`match` keywords), not by real path feasibility, and neither weights a branch by how often it
is actually taken. A read inside a branch taken 99% of the time counts identically to one taken 1%
of the time. Frequency weighting would need a running system, which is what §4b builds — so it is
the right thing to re-measure once invalidation exists, not before.
