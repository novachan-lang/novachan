# A.6 — Data-race freedom at compile time (design and tests)

Roadmap item A.6 (Workstream A, layer 4 "isolation and moves for concurrency"): *sending a mutable
value to another task without a move or a lock is a compile error.* This note is the design and
the test corpus only. The compiler half lives in Account B's inference and ownership code (A.1 on
`claude/b-int`), so nothing here edits `nova_compiler.nova`; section 9 is the split of the work and
the question to Account B.

Author: Account C, 2027-01-01, on master `9bcab9aa` (compiler built from that source, Linux x86-64,
4 CPUs). Every "today" claim below was run, not read; the programs are the `a6_` rows of the
correctness suite.

---

## 1. The problem, measured

NOVA's concurrency story is "process isolation IS memory safety": `spawn` deep-copies what a task
captures, and a channel send deep-copies the value. Those two paths are sound today (rows
`a6_ok_spawn_copy`, `a6_ok_send_then_mutate`, and a closure sent over a channel keeps its own copy of
its captures). But five other paths let two tasks reach the same mutable object, and none of them is
checked. Each was run on master:

| # | How two tasks share a mutable object | Program (row) | What happens today |
|---|---|---|---|
| 1 | A module variable changed by task code | 8 tasks do `counter = counter + 1` 100,000 times (`a6_modvar_counter_spawn` is the 20,000 version) | 246,801 to 279,158 of 800,000 on 4 carriers (lost updates); exact with `NOVA_CARRIERS=1` |
| 1 | same, a module list | 8 tasks `push(log, i)` (`a6_modvar_list_spawn`) | aborts: `double free or corruption` / `realloc(): invalid old size` |
| 1 | same, reached through a function value (the Forge shape) | handler passed to a spawn-per-connection loop writes a module dict (`a6_modvar_handler_value`) | runs (dict writes happened not to collide); same race |
| 1 | same, through an alias | `let c = log` then `push(c, i)` in tasks (`a6_modvar_alias_task`) | aborts in realloc |
| 2 | A parallel builtin's closure changes what it captured | `pfor(0, n, fn(i) push(out, i))` (`a6_par_closure_push`) | segfault or realloc abort |
| 2 | same, the write inside a helper | `pmap(xs, fn(x) note(seen, x))`, note writes `seen[...]` (`a6_par_closure_helper`) | `malloc(): mismatching next->prev_size` abort |
| 2 | same, disjoint indexes | pfor workers write only their own `out[k]` (`a6_par_index_disjoint`) | ~1 run in 20-30 loses writes (4,085 of 200,000 in one run). ThreadSanitizer: every worker runs `nova_list_deopt` (via `nova_rt_list_set`) on the shared list at once |
| 3 | `async` and its caller both touch a captured value | closure and caller push onto one list (`a6_async_closure_write`); closure reads while the caller pushes (`a6_async_caller_write`) | realloc abort; the reader variant runs by luck |
| 4 | A move-send of a value the sender still reaches | `send(ch, param)` as a parameter's only use (existing row `send_move_borrowed`, roadmap 5.5) | the receiver's `push` shows up in the caller's list |
| 5 | `spawn`'s copy shares collection handles | 4 tasks capture one `deque_create()` and push (`a6_spawn_handle_shared`) | `double free or corruption`, every run |

Three smaller findings from the same work, recorded so they are not lost:

- **A single-task miscompile (row `modvar_compound_only`, xfail).** A module variable that functions
  change only with `+=` (no plain `x = ...` anywhere) is treated as a constant and the `+=` is
  dropped: `bump(); bump(); print(counter)` prints 0. The IR of `bump` has no module-variable call
  at all. It also hid the lost updates of the first row until the test used `x = x + 1`. Roadmap 1.6
  follow-up, compiler (Account B's area).
- **Move errors reuse E1003.** `move_check_program` prints `error[E1003]: value 'x' used ... after
  being moved`, but `nova explain E1003` describes "wrong number of arguments". Moves need their own
  code (section 5 gives them E1405).
- **`offheap_*` needs no `unsafe`.** `offheap_create/set/get/free` work outside an `unsafe` block.
  The handle is a plain word that spawn's copy passes through, and `offheap_free` is manual, so two
  tasks holding one buffer can use freed memory. That belongs on A.5's `unsafe` list, not in A.6's
  checker (not probed further).

Item 5 and the offheap note are runtime isolation gaps, not compile-time checks; A.6 lists them so
its soundness argument (section 4) is honest about what it relies on.

## 2. What the others do, and what NOVA should take

Only the points that change NOVA's design are kept here.

- **Rust (2015-).** `Send`/`Sync` auto-traits plus the borrow checker: a value crosses a thread only
  if its type is `Send`; shared mutation needs `Mutex<T>`/atomics. Sound and zero-cost, at the price
  of lifetimes, `Arc<Mutex<T>>` ceremony and, for parallel loops, library tricks (Rayon's
  `par_iter_mut` and `chunks_mut` split one `&mut` into disjoint ones). **Take:** the lock owns the
  data (`Mutex<T>`, not a free-standing mutex beside it), because only then can a compiler see what
  the lock protects. **Leave:** annotations and lifetimes (NOVA's syntax rule 1).
- **Swift 6 (2024).** Strict concurrency: globals must be `let` of a `Sendable` type or isolated to
  an actor, closures crossing tasks must be `@Sendable`, and data-race checks became errors in the
  Swift 6 language mode. The migration was painful enough that Swift 6.2 added "approachable
  concurrency" (SE-0466 lets a module make its code main-actor isolated by default). **Take:** the rule for global
  state, and the lesson: isolation should be the *default*, with an error only where a task really
  touches the state. **Leave:** every annotation; NOVA infers isolation from the call graph.
- **Go.** Data races are possible and defined only as "don't"; `go test -race` (ThreadSanitizer)
  finds them at run time when a test happens to hit them. **NOVA beats this** by construction, and
  the `a6_` rows show why a run-time detector is not enough: `a6_par_index_disjoint` fails 1 run in
  20-30.
- **Pony (2015).** Reference capabilities (`iso`, `val`, `ref`, `box`, `trn`, `tag`) make races
  impossible; the price is six capabilities the programmer writes and reasons about, which is the
  main reason people give for not using Pony. **Take:** the theorem (only `iso` — uniquely owned —
  or `val` — immutable — values cross actors). **Leave:** writing the capabilities; A.1 already
  infers owned, borrowed and shared per value.
- **Erlang/BEAM.** Nothing is shared: every message and every spawn copies (except large binaries).
  NOVA's spawn and send already match this; A.6 keeps it as the default and adds moves (5.5) so the
  copy disappears when the sender gives the value up.
- **Java / Python.** Java defines races (the JMM) but allows them; free-threaded CPython 3.13+
  exposes races the GIL used to hide. NOVA beats both by rejecting them.

**This means NOVA should** keep copy-by-default isolation, reject the five sharing paths above at
compile time when they involve a write, accept them when nothing writes, and offer one
lock-owning type for the cases where sharing is the point. It should **not** add capability
keywords, `Send`/`Sync` markers or `@Sendable` closures.

## 3. The rules

Terms. A **task** is anything that may run at the same time as other code: a `spawn` body or
target, the closure given to `async`, `pmap`, `pfilter` or `pfor` (these run it on several OS
threads at once), and any function reachable from those. The **main task** is `main` and what it
calls outside those. A **write** of a value is anything that changes it in place: `x = e`, `x += e`
and the other compound forms for a variable; `x[i] = e`, `x.f = e`; a mutating builtin with the
value in a written position (`push`, `pop`, `insert`, `remove`, `del`, `clear`, `sort`, `set_add`,
the `deque_*`/`lru_*`/... writers, and every builtin A.1's `own_use_verdict` calls "written
through"); or passing it to a function whose summary says that parameter is written (A.1's
`own_effects`). **Safe-to-share** values are channels, atomics (`atomic_new`), `locked` cells
(below) and immutable values (strings, numbers, and lists/dicts/structs nobody writes after they are
made).

**Rule I (isolation, unchanged).** `spawn` copies what it captures and a send copies what it sends.
A task that changes its copy changes only its copy. Nothing to check; the runtime must keep the
promise (item 5 above is a bug in it).

**Rule M (module variables).** A module variable that some code writes after its `let` may be read
or written only by the main task. A function reachable from a task that reads or writes it is error
**E1401** — unless the variable holds a safe-to-share value and is never reassigned. Three cases stay
accepted without any change to the program:

1. never written after its `let` (a table, a configuration literal): any task may read it
   (`a6_ok_modvar_readonly_tsan`);
2. written only by main-task code that no task reaches: main may keep its own bookkeeping
   (`a6_ok_main_only_modvar`);
3. written by main-task code and *read* by tasks (Forge's `set_max_body`, which is called once at
   startup and read by every request handler; row `a6_ok_modvar_config_first`). Compile-time
   accepted; at run time every write site the compiler cannot prove happens before the first task
   starts goes through a checked write that stops with "module variable 'cfg' was changed after
   tasks started; tasks read it (line N)". The check is one flag load per such write; reads pay
   nothing. This is the checked-runtime fallback Workstream A prescribes, used only where the
   compiler cannot order the write.

A value read out of a module variable carries the variable with it: `let c = log` then `push(c, 1)`
in task code is a write of `log` (provenance tracking, section 4).

**Rule P (parallel closures).** The closure given to `pmap`, `pfilter` or `pfor` runs on several
threads at once and shares its captures (no copy, by design: copying the input per thread would
undo the point). It may read captured values; writing one is error **E1402**, whether the write is
in the closure or in a function it calls. Module variables it reaches fall under Rule M. Disjoint
index writes are included on purpose: in NOVA a list write can change how the whole list is stored,
and `a6_par_index_disjoint` shows the workers racing in `nova_list_deopt`.

**Rule A (async).** The `async` closure follows Rule P (no writes to captures). The caller must not
write a value the closure captured until it has awaited the future: a write in between is error
**E1403**. When the future may outlive the function (returned, stored, passed on, or not awaited on
every path), the compiler cannot see the caller's later writes, so the runtime copies the captured
values when the task starts (Rule I, as spawn does). Because the closure cannot write its captures,
copying or sharing them gives the same answers; the copy is only a cost, paid only for an escaping
future.

**Rule S (sends and moves).** A send copies unless the compiler proves the sender gives the value
up: an owned, fresh local (every store into it is a fresh allocation), sent once on every path, not
used after, not captured by a closure, not a parameter, module variable or loop-carried value. Then
it emits the move-send (`nova_rt_channel_send_move`, roadmap 5.5). Anything not proven is a copy,
never an error. An explicit `move(x)` of a value the function does not own (a parameter) is error
**E1404**, because `move` promises something the compiler cannot deliver. Use-after-move keeps its
check under its own code **E1405** (today it prints E1003).

**The lock type.** `locked(v)` makes a cell that owns `v`; `with(cell, fn(v) ...)` takes the lock,
runs the closure with the value, and releases the lock when the closure returns, also when it
fails. The cell is safe to share (spawn and send share it like a channel). Inside the closure `v`
may be written; what the closure returns leaves the lock, so a returned part of `v` is copied
unless the compiler proves it fresh, and a `v` the closure tries to keep (stores in a captured
variable, sends) is copied at that point, the same value rule as everywhere else. The runtime stops
with a clear error on re-entry (the same task calling `with` on a cell it already holds) and marks
the cell poisoned if the task dies inside `with`, so the next `with` stops instead of reading a
half-changed value (Rust's choice; NOVA fails closed). The existing `std/sync/mutex` (a token beside
the data) stays for coordination, but it protects nothing the compiler can see, so data changed
under it by tasks is still E1401/E1402, and the fix points at `locked`.

## 4. Why the rules are enough (the soundness argument)

Two tasks can reach the same heap object or module cell in exactly these ways, and each is closed:

| Path | Closed by |
|---|---|
| spawn captures | Rule I: copied. Channels, atomics and `locked` cells are shared on purpose |
| send / pid send | Rule I or Rule S: copied, or moved with no sender reference left (compiler proof, and the runtime's `nova_send_movable` uniqueness check as a second line) |
| module variables | Rule M, with the run-time check for case 3 |
| parallel closure captures | Rule P (no writes); pmap, pfilter and pfor block their caller until done |
| async captures | Rule A: no closure writes; no caller writes before await, or a copy for an escaping future |
| an awaited result | the task has finished, so the result has one owner |
| raw memory (`offheap_*`, `mmap_*`, FFI pointers) | outside A.6: A.5's `unsafe` (offheap needs adding, section 1) |

What the compiler must get right for this to hold, and the conservative choice where precision is
hard:

- **Which functions a task reaches.** Direct calls, plus every function whose value is taken
  (passed, stored or returned by name, or a lambda), because a function value can reach a task
  through a parameter (the Forge handler). A call through an unknown function value may call any of
  those. Precise flow of function values is a later refinement; until then the conservative set can
  only add errors, never miss one.
- **Writes through calls.** A.1's `own_effects` already records, per function, which element and
  field writes it (and everything it calls) may do. A.6 asks the same question per parameter: does
  this call write argument i? An unknown callee (`any`, a function value) writes everything it is
  given.
- **Aliasing.** A register that came from a module-variable read, or from a captured value, keeps
  that origin through copies, slot stores and reloads, element and field reads of it (they name part
  of the same object), and builtins that may return their argument — the same following A.1's
  `own_param_verdict` does for a parameter. A write through any of those registers is a write of the
  origin.
- **Fresh locals for moves.** A.1's §8.101 already defines a "stable" value (a fresh allocation, a
  constant, a slot every store into which is stable); Rule S's "owned fresh local" is that, plus
  "used once, not in a loop, not captured".

**Falsifiable.** The design is wrong if (a) a program the checker accepts shows a ThreadSanitizer
report in user code or in a value the rules say is not shared (the `_tsan` accept rows are the
first such checks; every new accept row on 4 carriers adds one), or (b) a race-free program in the
corpus is rejected (measured by the warn-mode pass in section 8: target zero, and every rejection
listed with its fix), or (c) the common case gets longer (section 6 shows it does not).

## 5. Error messages (D.1 style: the line, what is wrong in plain words, the fix)

Codes E1401-E1405 are unused on master and on `claude/b-int` (E1000-E1037 and E13xx are taken).
Each message names the value and both places; each `nova explain` entry shows wrong and right code.

```
error[E1401]: module variable 'counter' is changed by code that runs in another task
  --> app.nova:9
   |
 9 |         counter = counter + 1
   |         ^^^^^^^
   = note: bump() runs in a task started on line 17 (spawn bump(20000, done))
   = help: tasks share nothing by default. For a count, make it an atomic:
           let counter = atomic_new(0)   ...   atomic_add(counter, 1)
           For a list or dict, put it in a lock: let log = locked([])
           ...   with(log, fn(l) push(l, i))
           Or keep the state in one task and send it messages.
```

```
error[E1402]: this closure runs on several threads at once and changes 'out', which it shares
  --> app.nova:6
   |
 6 |     pfor(0, 100000, fn(i) push(out, i))
   |                           ^^^^^^^^^^^^
   = help: return the values instead of writing them: let out = pmap(xs, fn(i) i)
```

When the write is in a called function, a second note names it:
`= note: note() writes its first argument on line 5 (seen[str(x % 1000)] = x)`.

```
error[E1403]: 'xs' is changed here while a task started on line 16 may still read it
  --> app.nova:19
   |
19 |         push(xs, j)
   |         ^^^^^^^^^^^
   = help: change xs after await(f), or give the task its own copy: async(fn() total(copy(xs)))
```

```
error[E1404]: 'xs' cannot be moved: it is a parameter, so the caller still has it
  --> app.nova:2
   = help: send(ch, xs) sends a copy. To move, let the caller move it: worker(ch, move(data))
```

E1405 is today's use-after-move message with its own code (it is E1003 today, which `nova explain`
describes as a wrong argument count).

## 6. Before and after (roadmap syntax rule 5)

The common case does not change: code that shares nothing mutable compiles as it does today.

```nova
// Before and after A.6: the same lines, race-free, accepted
fn square(x, out)
    send(out, x * x)

fn main()
    let out = channel()
    for i in 0..10
        spawn square(i, out)        // the task gets its own copy of i and out's handle
    let xs = [1, 2, 3]
    let ys = pmap(xs, fn(x) x * 2)  // reads only: accepted
```

A shared counter: the racy version gets an error, the fix is one word longer per line.

```nova
// Today: compiles, loses updates on more than one carrier
let visits = 0
fn handle(req)
    visits = visits + 1             // A.6: error E1401, with the fix below

// After
let visits = atomic_new(0)
fn handle(req)
    atomic_add(visits, 1)
```

A shared cache in a web server (Go's `sync.Mutex` + map, Rust's `Mutex<HashMap>`):

```nova
// Today: compiles; a dict written from many request tasks at once
let cache = {}
fn handle(req)
    cache[req.path] = render(req)   // A.6: error E1401

// After: the lock owns the dict, so no handler can forget it
let cache = locked({})
fn handle(req)
    with(cache, fn(c) c[req.path] = render(req))
```

A parallel loop that wrote into a shared list:

```nova
// Today: compiles, crashes or loses writes
let out = []
pfor(0, n, fn(i) push(out, f(i)))   // A.6: error E1402

// After: shorter
let out = pmap(xs, fn(x) f(x))
```

Configuration set once at start-up (Forge's `set_max_body`): unchanged, accepted (Rule M case 3).

Measured corpus effect (a regex scan of the source text, not the compiler, so an upper bound):
of 9,932 `.nova` files, 30 start tasks (spawn, async, pmap, pfilter, pfor, serve), and 15 of those
also change a module variable inside some function. Most are test helpers' `g_fail`/`g_total`
counters called only from main, which Rule M accepts; `forge.nova`'s `_max_body_cfg` is case 3.
The exact count comes from the compiler's warn mode (section 8) before anything becomes an error.

## 7. Interaction with the rest of NOVA

- **Values / Processes / Channels.** A.6 is the compile-time half of "process isolation is memory
  safety": processes own their values, channels are the transfer points (copy, or move under Rule
  S), and the only shared things are the ones made to be shared (channels, atomics, `locked`).
- **Erlang-style processes** (a task that owns state and answers messages; `a6_ok_process_state`)
  are unaffected and are the recommended shape for state with invariants across several fields;
  the E1401 help names them.
- **pmap / pfilter / pfor** keep sharing their input without a copy (reads are free); only writes
  are refused, so their speed is unchanged.
- **async** keeps sharing captures when the future is awaited in the same function; an escaping
  future copies them (Rule A).
- **A.1.** A.6 adds no new inference: it asks A.1's existing questions (is this parameter written?
  is this register derived from X? is this local fresh?) about new origins (module cells, captures).
- **5.5.** Rule S is the 5.5 compiler half: it turns the xfail row `send_move_borrowed` to pass by
  emitting a copy for a parameter.
- **Performance (GATE 4/5).** Compile time: one call-graph reachability pass plus the provenance
  query, linear in the IR. Run time: zero for proven code; one flag load per Rule M case-3 write;
  a copy only for escaping async futures; `with` costs an uncontended lock (tens of ns). Rule S
  *removes* copies (moves), which helps the Phase 5 channel gate.
- **Null safety, overflow, FULLRC/NO_FULLRC.** No interaction: the checks run before code
  generation and add no IR in the accepted case except the case-3 checked write.

## 8. Rollout under the safety contract

1. **Warn mode first.** `NOVA_RACE=warn` prints the errors as warnings and compiles anyway; nothing
   else changes, so compiled output stays byte-identical (contract check 2). Run it over the whole
   corpus; every hit is either a real race (fix the program, add a row) or a false positive (fix the
   checker).
2. **Error by default** only when the corpus has zero unexplained hits, with `NOVA_RACE=off` as the
   escape hatch for one release, then removed.
3. **Each slice flips its rows** from xfail to pass in the same commit (the suite fails on XPASS).
4. **Gates per slice:** reconverge gen5 == gen6 (the compiler has no tasks or module variables that
   tasks reach, so its own output must not change); correctness in both memory modes; the quick
   sweep; the `_tsan` rows; leak check.

## 9. Work split, and the question to Account B

| Slice | What | Rows it flips | Where | Depends on |
|---|---|---|---|---|
| 1 | AST pass beside `move_check_program`: task roots, call graph with function values, **direct** writes of module variables in task code (E1401), **direct** writes to captures in parallel and async closures (E1402), caller writes between `async` and `await` in one function (E1403), move codes E1404/E1405, warn mode | counter_spawn, list_spawn, handler_value, spawn_block, par_modvar_pfilter, par_closure_push, async_caller_write | new functions + one call site next to `move_check_program` | nothing |
| 2 | IR pass on A.1: writes through calls (`own_effects`), provenance of module reads and captures, fresh-local proof for moves (Rule S, the 5.5 half) | par_closure_helper, par_index_disjoint, async_closure_write, modvar_alias_task, `send_move_borrowed` | beside `own_infer` | b-int landed |
| 3 | Runtime: `locked`/`with` (a shared-by-copy tag, re-entry stop, poison), the case-3 checked module write, capture copy for an escaping async future, deep copy of collection handles | `a6_spawn_handle_shared`; new rows for `locked` | `nova_runtime.c` (worker 2's area) | nothing for the handle fix |
| — | Single-task bug: `+=`-only module variable dropped | `modvar_compound_only` | 1.6 code | nothing |

**Question to Account B** (also in the COORDINATION handoff): may Account C build slice 1 now, on
its own branch off master, as new functions plus one call next to `move_check_program` (no change to
inference, IR or emission)? Or would you rather own all of it? Slice 2 touches `own_infer` and
`own_effects`, so it waits until b-int is on master and is yours unless you hand it over. Which of
you takes the `+=` miscompile?

## 10. Competitive scorecard (data races)

| | C | Rust | Go | Swift 6 | Pony | Erlang | Java | Python 3.13t | NOVA after A.6 |
|---|---|---|---|---|---|---|---|---|---|
| Races rejected before run time | no | yes | no (`-race` at run time) | yes | yes | n/a (nothing shared) | no | no | **yes: tie with Rust/Swift/Pony** |
| Annotations needed | — | `Send`/`Sync` bounds, lifetimes, `Arc<Mutex<>>` | — | `Sendable`, `@Sendable`, isolation | 6 capabilities | — | — | — | **none in the common case: NOVA wins** |
| Shared mutable state when wanted | raw | `Mutex<T>` | `sync.Mutex` | actors | actors | ETS / processes | `synchronized` | locks | `locked(v)` + `with`, atomics, processes: tie |
| Parallel disjoint writes into one array | yes | yes (`chunks_mut`) | yes (racy-safe by luck) | yes (unsafe buffers) | no | no | yes | yes | **no: NOVA loses** (pmap result instead; a chunked `pfor` over moved slices is an open question) |
| Cost of the check at run time | — | 0 | 2-20x under `-race` | 0 | 0 | copies | — | — | 0, except case-3 writes and escaping async copies |

## 11. Open questions

1. **Disjoint parallel writes.** Should NOVA offer a `pfor` over chunks that moves each chunk to one
   worker and back (Rayon's `chunks_mut`), so numeric code can fill one array in parallel without
   `pmap`'s extra list? It needs the list storage conversion (`nova_list_deopt`) done once before the
   workers start, as `nova_rt_pmap` already does for its input.
2. **A lint for surprising copies.** A spawned task that changes its captured copy while the spawner
   reads the original afterwards is legal (Rule I) but may surprise a Go programmer. Warn (W1401)?
3. **Function-value precision.** The conservative "every function whose value is taken may run in a
   task" may reject main-only code in programs that also start tasks; warn mode will say how often.
4. **Lock poisoning vs release.** Poison (recommended here, fail closed) or release and continue
   (Go)? The owner's call if the corpus shows a reason.
5. **Collection handles in spawn's copy** (item 5): copy them (isolation, recommended) or make them
   shared-on-purpose like channels with internal locks? Worker 2's call; the row assumes copy.
