# A.6 — Data-race freedom at compile time (design and tests)

Roadmap item A.6 (Workstream A, layer 4 "isolation and moves for concurrency"): *sending a mutable
value to another task without a move or a lock is a compile error.* This note is the design and
the test corpus only. The compiler half lives in Account B's inference and ownership code (A.1 on
`claude/b-int`), so nothing here edits `nova_compiler.nova`; section 9 is the split of the work and
the question to Account B.

Author: Account C. Written 2027-01-01 on master `9bcab9aa` (compiler built from that source, Linux
x86-64, 4 CPUs). **Revised 2027-01-02 after an independent adversarial review** rejected the first
draft: it found three more ways tasks share mutable data (`sched_spawn`/`ws_spawn`, reads that
rewrite a list's storage, and several kinds spawn's copy does not copy), that `with` is already a
keyword, that `own_effects` does not record list writes, and that two ThreadSanitizer checks could
not fail. All of those were re-run by the author before this revision; sections 1, 3, 4, 5, 6 and 9
changed. Every "today" claim below was run, not read; the programs are the `a6_` rows of the
correctness suite.

---

## 1. The problem, measured

NOVA's concurrency story is "process isolation IS memory safety": `spawn` deep-copies what a task
captures, and a channel send deep-copies the value. For plain lists, dicts, structs, strings,
numbers and closures that holds today (rows `a6_ok_spawn_copy`, `a6_ok_send_then_mutate`; a closure
sent over a channel keeps its own copy of its captures). Everything else in the table below lets two
tasks reach the same mutable object, and none of it is checked. Each was run on master:

| # | How two tasks share a mutable object | Program (row) | What happens today |
|---|---|---|---|
| 1 | A module variable changed by task code | 8 tasks do `counter = counter + 1` 100,000 times; the row `a6_modvar_counter_spawn` is the 20,000 version | 246,801 to 279,158 of 800,000 on 4 carriers; the row prints 51,669 to 87,796 of 160,000. Exact with `NOVA_CARRIERS=1`. ThreadSanitizer reports nothing (the cell's get and set are each atomic; the pair is not) |
| 1 | same, a module list | 8 tasks `push(log, i)` (`a6_modvar_list_spawn`) | aborts: `double free or corruption` / `realloc(): invalid old size` |
| 1 | same, through a function value | a handler passed to a spawn-per-connection loop writes a module dict (`a6_modvar_handler_value`) | runs (the dict writes happened not to collide); same race |
| 1 | same, through an alias | `let c = log` then `push(c, i)` in tasks (`a6_modvar_alias_task`) | aborts in realloc |
| 2 | A parallel builtin's closure changes what it captured | `pfor(0, n, fn(i) push(out, i))` (`a6_par_closure_push`) | segfault or realloc abort |
| 2 | same, the write inside a helper | `pmap(xs, fn(x) note(seen, x))`, note writes `seen[...]` (`a6_par_closure_helper`) | `malloc(): mismatching next->prev_size` abort |
| 2 | same, disjoint indexes | pfor workers write only their own `out[k]` (`a6_par_index_disjoint`) | 1 run in 10 to 1 in 30 (two measurements) loses writes, 4,085 of 200,000 in one run. ThreadSanitizer: every worker runs `nova_list_deopt` (from `nova_rt_list_set`) on the shared list at once |
| 2 | `sched_spawn`, `sched_spawn_on`, `ws_spawn`: tasks that share their captures | 4 `sched_spawn(fn(z) worker(xs, done))` tasks push onto `xs` (`a6_sched_spawn_write`) | one carrier: main's list gets all 80,000 pushes; 4 carriers: `double free or corruption`. These run the closure with no copy (`nova_rt_sched_spawn_at_mask`, `nova_rt_ws_spawn` hand it to `fiber_create`), and Forge's request loop uses them (`forge.nova` 5073, 5117, 5134, 5197, 5219) |
| 3 | `async` and its caller both touch a captured value | closure and caller push onto one list (`a6_async_closure_write`); closure reads while the caller pushes (`a6_async_caller_write`) | realloc abort; the reader variant runs by luck on master and aborts on b-int |
| 4 | A move-send of a value the sender still reaches | `send(ch, param)` as a parameter's only use (existing row `send_move_borrowed`, roadmap 5.5) | the receiver's `push` shows up in the caller's list |
| 5 | **A read that rewrites storage** | a pmap closure only calls `list_count_val(xs, k)` on a captured list (`a6_par_read_only_list`) | a wrong `sum(xs)` on every parallel run (160000600000, 158353886204, 159777345950; right: 19999900000); the same code with `map` is right. About 278 runtime entry points call `nova_list_deopt`, which converts a raw-int list to the uniform form in place, among them "reads" such as `contains` with a non-int needle, `list_count_val`, `join`, `list_first` |
| 6 | spawn's copy shares kinds it does not know | 4 tasks capture one `deque_create()` (`a6_spawn_handle_shared`); a tensor and a string buffer (`a6_spawn_copy_kinds`); a generator (`a6_spawn_gen_capture`) | deque: double free every run. Tensor and buffer: the task's writes show in main (7.0, "task"). Generator: the task resumes main's generator, whose body pushes onto main's list. Also shared, per the review's probes: weak references (the task's push through `weak_upgrade` shows in main; 4 tasks abort) and iterators (`iter_next` in the task advances main's). `nova_deep_copy_rec` returns unknown objects as they are and shares every `NOVA_MEM_RAW` object (collection handles pq, deque, smap, lru, ringbuf; the string buffer; tensors). A counter and a set are copied |
| 6 | spawn's copy shares on out-of-memory | — (not testable in the suite) | when copying a list, dict or struct cannot allocate, `nova_deep_copy_rec` returns the original (`if (!dst) { nova_rc_inc(v); return v; }`) |

Three smaller findings from the same work, recorded so they are not lost:

- **A single-task miscompile (row `modvar_compound_only`, xfail).** A module variable that functions
  change only with `+=` (no plain `x = ...` anywhere) is treated as a constant and the `+=` is
  dropped: `bump(); bump(); print(counter)` prints 0. The IR of `bump` is `ret i64 0`. It also hid
  the lost updates of the first row until the test used `x = x + 1`. Roadmap 1.6 follow-up,
  compiler (Account B's area).
- **Move errors reuse E1003.** `move_check_program` prints `error[E1003]: value 'x' used ... after
  being moved`, but `nova explain E1003` describes "wrong number of arguments". Moves need their own
  code (section 5 gives them E1405).
- **`offheap_*` needs no `unsafe`.** `offheap_create/set/get/free` work outside an `unsafe` block.
  The handle is a `NOVA_MEM_RAW` object that spawn's copy shares by reference count, and
  `offheap_free` is manual, so two tasks holding one buffer can use freed memory. That belongs on
  A.5's `unsafe` list, not in A.6's checker.

Rows 5 and 6 are runtime gaps, not compile-time checks. A.6 lists them because its soundness
argument (section 4) rests on the runtime keeping two promises: a copy is a copy, and a read does
not write.

## 2. What the others do, and what NOVA should take

Only the points that change NOVA's design are kept here.

- **Rust (2015-).** `Send`/`Sync` auto-traits plus the borrow checker: a value crosses a thread only
  if its type is `Send`; shared mutation needs `Mutex<T>`/atomics. Sound and zero-cost, at the price
  of lifetimes, `Arc<Mutex<T>>` ceremony and, for parallel loops, library tricks (Rayon's
  `par_iter_mut` and `chunks_mut` split one `&mut` into disjoint ones). Rust also has interior
  mutability in "read" paths (`Cell`, `RefCell`) and forbids it across threads by making those types
  `!Sync`, which is the same problem as NOVA's row 5: a read that writes. **Take:** the lock owns the
  data (`Mutex<T>`, not a free-standing mutex beside it), because only then can a compiler see what
  the lock protects; and `!Send` for values that cannot be moved to a thread (Rust's `Rc`, NOVA's
  generators and iterators). **Leave:** annotations and lifetimes (NOVA's syntax rule 1).
- **Swift 6 (2024).** Strict concurrency: globals must be `let` of a `Sendable` type or isolated to
  an actor, closures crossing tasks must be `@Sendable`, and data-race checks became errors in the
  Swift 6 language mode. The migration was painful enough that Swift 6.2 added "approachable
  concurrency" (SE-0466 lets a module make its code main-actor isolated by default). **Take:** the
  rule for global state, and the lesson: isolation should be the *default*, with an error only where
  a task really touches the state. **Leave:** every annotation; NOVA infers isolation from the call
  graph.
- **Go.** Data races are possible and defined only as "don't"; `go test -race` (ThreadSanitizer)
  finds them at run time when a test happens to hit them. **NOVA beats this** by construction, and
  the `a6_` rows show why a run-time detector is not enough: `a6_par_index_disjoint` fails only 1
  run in 10 to 30, and ThreadSanitizer sees nothing at all in `a6_modvar_counter_spawn`.
- **Pony (2015).** Reference capabilities (`iso`, `val`, `ref`, `box`, `trn`, `tag`) make races
  impossible; the price is six capabilities the programmer writes and reasons about, which is the
  main reason people give for not using Pony. **Take:** the theorem (only `iso` — uniquely owned —
  or `val` — immutable — values cross actors). **Leave:** writing the capabilities; A.1 already
  infers owned, borrowed and shared per parameter.
- **Erlang/BEAM.** Nothing is shared: every message and every spawn copies (except large binaries).
  NOVA's spawn and send match this for the common kinds; A.6 makes it true for every kind and adds
  moves (5.5) so the copy disappears when the sender gives the value up.
- **Java / Python.** Java defines races (the JMM) but allows them; free-threaded CPython 3.13+
  exposes races the GIL used to hide. NOVA beats both by rejecting them.

**This means NOVA should** keep copy-by-default isolation and make the runtime keep it for every
kind; reject at compile time the sharing paths that involve a write; accept them when nothing
writes, which needs reads that really only read; refuse to hand a task a value that cannot be
copied; and offer one lock-owning type for the cases where sharing is the point. It should **not**
add capability keywords, `Send`/`Sync` markers or `@Sendable` closures.

## 3. The rules

**Terms.** A **task** is code that may run at the same time as other code. A **task root** is
where one starts: a `spawn` body or target; the closure given to `async`, `pmap`, `pfilter`, `pfor`,
`sched_spawn`, `sched_spawn_on` or `ws_spawn`; and every function reachable from those (section 4
says how "reachable" treats function values). The **main task** is `main` and what it calls outside
those. Which builtins start tasks is one table in the compiler (a column of the builtin kind table
that `tools/check_builtin_kinds.py` already checks), with three values: runs the closure here, runs
it in a task with a copy (spawn), runs it in tasks that share the captures (the rest above). It
**fails closed**: a builtin that takes a closure and is not in the table is treated as sharing.

A **write** of a value changes it in place: `x = e`, `x += e` and the other compound forms for a
variable; `x[i] = e`, `x.f = e`; a mutating builtin with the value in a written position (`push`,
`pop`, `insert`, `remove`, `del`, `clear`, `sort`, `set_add`, the `deque_*`/`lru_*`/`tensor_set`/
`buf_append` writers, every builtin A.1's `own_use_verdict` calls "written through"); or passing it
to a function whose per-parameter write summary (new, section 4) says that parameter is written.
**Safe-to-share** values are channels, atomics (`atomic_new`), `locked` cells (below) and immutable
values (strings, numbers, and lists, dicts and structs nobody writes while they are shared).

**Rule I (isolation).** `spawn` copies what it captures and a send copies what it sends; a task that
changes its copy changes only its copy. Today the runtime breaks this for the kinds in row 6, so:
(a) the copy must copy every mutable kind it meets (collection handles, the string buffer,
tensors, bytes, typed arrays; slice 3); (b) a value that cannot be copied into another task — a
generator (its body and state belong to the task that made it), an iterator over another value, a
weak reference (copying it would copy a reference to something the task does not own) — is error
**E1406** when the compiler sees one captured by a task or sent (its type is known), and a run-time
stop in the copy when the type is `any`; (c) a copy that cannot allocate stops with an out-of-memory
error instead of sharing the original.

**Rule R (reads only read).** A builtin the compiler treats as a read must not change the storage
of its argument. Today about 278 runtime entry points call `nova_list_deopt` and convert a raw-int
list in place (row 5). Two fixes, both runtime: short term, put every list a task will share into
its settled form once, on the caller's thread, before the task starts (what `nova_rt_pmap` already
does for its input list, extended to the closure's captured lists and to `async`/`sched_spawn`
captures); long term, give the read paths a way to read a raw-int list without converting it. Until
one of them lands, Rules M, P and A may accept reads that race; the row `a6_par_read_only_list`
stays xfail to say so. For the compiler this means: A.1's "borrowed" verdict is not enough to call a
builtin a read; a builtin that may convert its argument counts as a write for Rule P until Rule R is
true in the runtime.

**Rule M (module variables).** A module variable that some code writes after its `let` may be read
or written only by the main task. A function reachable from a task that reads or writes it is error
**E1401**, unless the variable holds a safe-to-share value and is never reassigned. Three cases stay
accepted without any change to the program:

1. never written after its `let` (a table, a configuration literal): any task may read it
   (`a6_ok_modvar_readonly_tsan`);
2. written only by main-task code that no task reaches: main may keep its own bookkeeping
   (`a6_ok_main_only_modvar`);
3. written by main-task code and *read* by tasks (Forge's `set_max_body`, called at startup and read
   by the request code; row `a6_ok_modvar_config_first`). Accepted at compile time and checked at
   run time: each such cell counts the live tasks that can read it (the compiler knows, for every
   task root, which of these cells it reaches; starting the task adds one to each, its end takes one
   away; `async`, `pmap`, `pfilter` and `pfor` count while they run). A write to the cell while its
   count is above zero stops with "module variable 'cfg' was changed while tasks that read it were
   running (line N)". A phased program (start tasks, wait for them all, change the setting, start
   more) passes; the check costs one atomic add per cell at task start and end, and one load per
   write. This is the checked run-time fallback Workstream A prescribes, used only where the
   compiler cannot order the write.

A value read out of a module variable carries the variable with it: `let c = log` then `push(c, 1)`
in task code is a write of `log` (provenance, section 4).

**Rule P (parallel closures).** The closure given to `pmap`, `pfilter`, `pfor`, `sched_spawn`,
`sched_spawn_on` or `ws_spawn` shares its captures (no copy, by design: copying the input per thread
would undo the point of `pmap`, and Forge passes its app to every request this way). It may read
captured values (under Rule R); writing one is error **E1402**, whether the write is in the closure
or in a function it calls. Module variables it reaches fall under Rule M. Disjoint index writes are
included on purpose: in NOVA a list write can change how the whole list is stored, and
`a6_par_index_disjoint` shows the workers racing in `nova_list_deopt`.

**Rule A (async).** The `async` closure follows Rule P (no writes to captures). The caller must not
write a value the closure captured until it has awaited the future: a write in between is error
**E1403**. When the future may outlive the function (returned, stored, passed on, or not awaited on
every path), the compiler cannot see the caller's later writes, so the captured values are copied at
the `async(...)` call, on the caller's thread, before the task is queued (as `nova_rt_spawn` does);
a copy made later, on the pool worker, would race with the caller. Because the closure cannot write
its captures, copying or sharing them gives the same answers; the copy is only a cost, paid only for
an escaping future.

**Rule S (sends and moves).** A send copies unless the compiler proves the sender gives the value
up: an owned, fresh local (every store into it is a fresh allocation), sent once on every path, not
used after, not captured by a closure, not a parameter, module variable or loop-carried value. Then
it emits the move-send (`nova_rt_channel_send_move`, roadmap 5.5). Anything not proven is a copy,
never an error. An explicit `move(x)` of a value the function does not own (a parameter) is error
**E1404**, because `move` promises something the compiler cannot deliver. Use-after-move keeps its
check under its own code **E1405** (today it prints E1003).

**The lock type.** `locked(v)` makes a cell that owns `v`; `with_lock(cell, fn(v) f(v))` takes the
lock, calls the closure with the value, and releases the lock when the closure returns, also when
it fails. (`with` is taken: it is the Elixir-style `with ... else` chain, `parse_with_stmt`. The
name `with_lock` is the one `std/sync/mutex.nova` already reserves for this "scoped helper,
deferred".) The cell is safe to share (spawn, send and the shared-capture builtins share it like a
channel). Inside the closure `v` may be written; what the closure returns leaves the lock, so a
returned part of `v` is copied unless the compiler proves it fresh, and a `v` the closure tries to
keep (stores in a captured variable, sends) is copied at that point, the same value rule as
everywhere else. The runtime stops with a clear error on re-entry (the same task calling
`with_lock` on a cell it holds) and marks the cell poisoned if the task dies inside `with_lock`, so
the next `with_lock` stops instead of reading a half-changed value (Rust's choice; NOVA fails
closed). A NOVA lambda body is one expression and an assignment is a statement, so a write of
several steps goes in a small named function (section 6); block lambdas would shorten it, and are a
separate language item. The existing `std/sync/mutex` (a token beside the data) stays for
coordination, but it protects nothing the compiler can see, so data changed under it by tasks is
still E1401/E1402, and the fix points at `locked`.

## 4. Why the rules are enough (the soundness argument)

Two tasks can reach the same heap object or module cell in exactly these ways, and each is closed:

| Path | Closed by |
|---|---|
| spawn captures | Rule I: copied, every kind (slice 3 makes that true); uncopyable kinds are E1406 or a run-time stop; out-of-memory stops |
| send / pid send | Rule I or Rule S: copied, or moved with no sender reference left (compiler proof, and the runtime's `nova_send_movable` uniqueness check as a second line) |
| module variables | Rule M, with the run-time reader count for case 3 |
| captures shared by `pmap`, `pfilter`, `pfor`, `sched_spawn`, `sched_spawn_on`, `ws_spawn` | Rule P (no writes) and Rule R (reads only read); pmap, pfilter and pfor also block their caller until done |
| async captures | Rule A: no closure writes; no caller writes before await, or a copy at the call for an escaping future |
| an awaited result | the task has finished, so the result has one owner |
| a builtin not in the task table that runs a closure elsewhere | fails closed: treated as sharing (Rule P) |
| raw memory (`offheap_*`, `mmap_*`, FFI pointers) | outside A.6: A.5's `unsafe` (offheap needs adding, section 1) |

What the compiler must get right for this to hold, and the conservative choice where precision is
hard:

- **Which functions a task reaches.** Direct calls, plus every function whose value is taken
  (passed, stored or returned by name, or a lambda), because a function value can reach a task
  through a parameter (the Forge handler). A call through an unknown function value may call any of
  those. Precise flow of function values is a later refinement; until then the conservative set can
  only add errors, never miss one.
- **Writes through calls: new work, not in A.1 today.** A.1's `own_effects` (on b-int) records, per
  function, labels for the instructions that may *release* a value, and `list_append*`, `list_sort`
  and `list_concat` are on its release-free list, so a helper that only pushes or sorts has no
  effect there; its labels are per function, not per parameter. A.6 needs a per-parameter write
  summary: for each function and each parameter position, may this call write that argument (or
  something reachable from it), with the same greatest fixpoint over the call graph A.1 uses. It can
  live beside `own_effects` and reuse its call-graph walk. An unknown callee (`any`, a function
  value) writes everything it is given.
- **Aliasing.** A register that came from a module-variable read, or from a captured value, keeps
  that origin through copies, slot stores and reloads, element and field reads of it (they name part
  of the same object), and builtins that may return their argument, the same following A.1's
  `own_param_verdict` does for a parameter. A write through any of those registers is a write of the
  origin.
- **Fresh locals for moves.** A.1's §8.101 already defines a "stable" value (a fresh allocation, a
  constant, a slot every store into which is stable); Rule S's "owned fresh local" is that, plus
  "used once, not in a loop, not captured".
- **Types for E1406.** Generator, iterator and weak-reference values are known to the type checker
  when they are typed; an `any` value is covered by the run-time stop in the copy.

**Falsifiable.** The design is wrong if (a) a program the checker accepts shows a race: a
ThreadSanitizer report anywhere in the program (the two `_tsan` accept rows now fail on any report,
and each was shown to fail on its negative control: a task write in the first, a caller write before
await in the second), or a wrong exact answer on 4 carriers (ThreadSanitizer cannot see lost updates
on a module cell, so the accept rows check exact totals); or (b) a race-free program in the corpus
is rejected (measured by the warn-mode pass in section 8: target zero, every rejection listed with
its fix); or (c) the common case gets longer (section 6 shows it does not).

## 5. Error messages (D.1 style: the line, what is wrong in plain words, the fix)

Codes E1401-E1406 are unused on master and on `claude/b-int` (E1000-E1037 and E13xx are taken).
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
           ...   with_lock(log, fn(l) push(l, i))
           Or keep the state in one task and send it messages.
```

```
error[E1402]: this closure runs on several threads at once and changes 'out', which it shares
  --> app.nova:6
   |
 6 |     pfor(0, 100000, fn(i) push(out, i))
   |                           ^^^^^^^^^^^^
   = help: return the values instead of writing them: let out = pmap(0..100000, fn(i) i)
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

```
error[E1406]: generator 'g' cannot go to another task: it belongs to the task that made it
  --> app.nova:18
   |
18 |         gen_next(g)
   |         ^^^^^^^^^^^
   = note: the task starts on line 17 (spawn fn() ...)
   = help: make the generator inside the task, or collect its values first and send the list
```

## 6. Before and after (roadmap syntax rule 5)

The common case does not change: code that shares nothing mutable compiles as it does today. (The
first snippet compiles and runs on master.)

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
    print(ys)
```

A shared counter: the racy version gets an error; the fix keeps the line count.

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

A shared cache in a web server (Go's `sync.Mutex` + map, Rust's `Mutex<HashMap>`). The fix adds a
two-line helper, because a lambda body cannot be an assignment; the page is rendered outside the
lock so the lock is held only for the store.

```nova
// Today: compiles; a dict written from many request tasks at once
let cache = {}
fn handle(req)
    cache[req.path] = render(req)   // A.6: error E1401

// After: the lock owns the dict, so no handler can forget it
let cache = locked({})
fn remember(c, key, page)
    c[key] = page
fn handle(req)
    let page = render(req)
    with_lock(cache, fn(c) remember(c, req.path, page))
```

A parallel loop that wrote into a shared list:

```nova
// Today: compiles, crashes or loses writes
let out = []
pfor(0, n, fn(i) push(out, f(i)))   // A.6: error E1402

// After: shorter
let out = pmap(0..n, fn(i) f(i))
```

Configuration set once at start-up (Forge's `set_max_body`): unchanged, accepted (Rule M case 3).

**Corpus effect** (a regex scan of the source text, not the compiler, so an upper bound; the
review's script, run again by the author): of 9,955 `.nova` files outside `nova-compiler/lib`
(11,218 with the installed copies there), 290 start tasks (spawn, async, pmap, pfilter, pfor,
sched_spawn, ws_spawn), and 28 of those also change a module variable somewhere in indented code,
which includes main's own code that Rule M accepts. Most hits are test helpers' `g_fail`/`g_total`
counters called from main; `forge.nova`'s `_max_body_cfg` is case 3. (The first draft said 9,932,
30 and 15: its scan skipped every file without a top-level `let` before counting task starters.)
The exact count comes from the compiler's warn mode (section 8) before anything becomes an error.
Forge itself needs that pass early: its request tasks share the app dict through `sched_spawn`, so
any Forge code that writes into the app or its route tables from a request is a Rule P hit.

## 7. Interaction with the rest of NOVA

- **Values / Processes / Channels.** A.6 is the compile-time half of "process isolation is memory
  safety": processes own their values, channels are the transfer points (copy, or move under Rule
  S), and the only shared things are the ones made to be shared (channels, atomics, `locked`, and
  read-only captures of the shared-capture builtins).
- **Erlang-style processes** (a task that owns state and answers messages; `a6_ok_process_state`)
  are unaffected and are the recommended shape for state with invariants across several fields;
  the E1401 help names them.
- **pmap / pfilter / pfor** keep sharing their input without a copy; only writes are refused, so
  their speed is unchanged, except the one-time settling of captured lists Rule R's short-term fix
  adds (linear in the size of lists still in raw-int form; zero for lists already settled).
- **sched_spawn / ws_spawn** keep sharing their captures; Forge's request loop is unchanged unless
  it writes what it shares.
- **async** keeps sharing captures when the future is awaited in the same function; an escaping
  future copies them at the call (Rule A).
- **A.1.** A.6 reuses A.1's questions (is this register derived from X? is this local fresh?) for
  new origins (module cells, captures), and adds one analysis A.1 does not have: the per-parameter
  write summary (section 4).
- **5.5.** Rule S is the 5.5 compiler half: it turns the xfail row `send_move_borrowed` to pass by
  emitting a copy for a parameter.
- **Performance (GATE 4/5).** Compile time: one call-graph reachability pass, the write summary and
  the provenance query, linear in the IR. Run time: zero for proven code; Rule M case 3 costs an
  atomic add per reached cell at task start and end and a load per write; a copy only for escaping
  async futures; `with_lock` costs an uncontended lock. Rule S *removes* copies (moves), which helps
  the Phase 5 channel gate.
- **Null safety, overflow, FULLRC/NO_FULLRC.** No interaction: the checks run before code
  generation and add no IR in the accepted case except the case-3 checked write.

## 8. Rollout under the safety contract

1. **Warn mode first.** `NOVA_RACE=warn` prints the errors as warnings and compiles anyway; nothing
   else changes, so compiled output stays byte-identical (contract check 2). Run it over the whole
   corpus, Forge and PRISM first; every hit is either a real race (fix the program, add a row) or a
   false positive (fix the checker).
2. **Error by default** only when the corpus has zero unexplained hits, with `NOVA_RACE=off` as the
   escape hatch for one release, then removed.
3. **Each slice flips its rows** from xfail to pass in the same commit (the suite fails on XPASS).
4. **Gates per slice:** reconverge gen5 == gen6 (the compiler starts no tasks, so its own output must
   not change); correctness in both memory modes; the quick sweep; the `_tsan` rows; leak check.

## 9. Work split, and the question to Account B

| Slice | What | Rows it flips | Where | Depends on |
|---|---|---|---|---|
| 1 | AST pass beside `move_check_program`: the task-root table, the call graph with function values, **direct** writes of module variables in task code (E1401), **direct** writes to captures in shared-capture and async closures (E1402), caller writes between `async` and `await` in one function (E1403), typed uncopyable captures (E1406), move codes E1404/E1405, warn mode | counter_spawn, list_spawn, handler_value, spawn_block, par_modvar_pfilter, par_closure_push, async_caller_write, spawn_gen_capture | new functions + one call site next to `move_check_program` | nothing |
| 2 | IR pass on A.1: the per-parameter write summary (new), provenance of module reads and captures, fresh-local proof for moves (Rule S, the 5.5 half) | par_closure_helper, par_index_disjoint, async_closure_write, modvar_alias_task, sched_spawn_write, `send_move_borrowed` | beside `own_infer` / `own_effects` | b-int landed |
| 3 | Runtime: copy every mutable kind and stop on uncopyable `any` values and on out-of-memory (Rule I); settle captured lists before sharing, then reads that do not convert (Rule R); `locked`/`with_lock` (shared-by-copy tag, re-entry stop, poison); the case-3 reader counts; the copy at the call for an escaping async future | spawn_handle_shared, spawn_copy_kinds, par_read_only_list; new rows for `locked` | `nova_runtime.c` (worker 2's area) | nothing for Rules I and R |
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
| Shared mutable state when wanted | raw | `Mutex<T>` | `sync.Mutex` | actors | actors | ETS / processes | `synchronized` | locks | `locked(v)` + `with_lock`, atomics, processes: tie (the closure form needs a helper for multi-step writes: NOVA loses a little until block lambdas) |
| Parallel disjoint writes into one array | yes | yes (`chunks_mut`) | yes (racy-safe by luck) | yes (unsafe buffers) | no | no | yes | yes | **no: NOVA loses** (pmap result instead; a chunked `pfor` over moved slices is an open question) |
| Cost of the check at run time | — | 0 | 2-20x under `-race` | 0 | 0 | copies | — | — | 0, except case-3 writes, escaping async copies and settling raw-int lists once before sharing |

## 11. Open questions

1. **Disjoint parallel writes.** Should NOVA offer a `pfor` over chunks that moves each chunk to one
   worker and back (Rayon's `chunks_mut`), so numeric code can fill one array in parallel without
   `pmap`'s extra list? It needs Rule R first.
2. **A lint for surprising copies.** A spawned task that changes its captured copy while the spawner
   reads the original afterwards is legal (Rule I) but may surprise a Go programmer. Warn (W1401)?
3. **Function-value precision.** The conservative "every function whose value is taken may run in a
   task" may reject main-only code in programs that also start tasks; warn mode will say how often.
4. **Lock poisoning vs release.** Poison (recommended here, fail closed) or release and continue
   (Go)? The owner's call if the corpus shows a reason.
5. **Which kinds are copied and which are uncopyable** (Rule I): this design copies collection
   handles, buffers and tensors and makes generators, iterators and weak references E1406. Making
   some of them shared on purpose, with internal locks, is the alternative; worker 2's call, and the
   rows assume copy.
6. **Rule R's long-term fix.** Reads that never convert touch about 278 call sites in the runtime;
   is settling lists before sharing enough on its own (it is linear, once per pmap/async call)?
