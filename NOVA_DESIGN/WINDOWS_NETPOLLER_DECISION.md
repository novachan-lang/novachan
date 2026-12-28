# Windows netpoller: decision (roadmap 5.6, R-21)

Date: 2026-12-28. Status: decided; the AFD backend is implemented behind `NOVA_WIN_AFD=1` (off by
default) and gated in Windows CI (`_afd_netpoll_ci.ps1`). select() stays the default until that gate is
green, then the default flips (migration plan below).

## Where the netpoller stands

All three platforms share one readiness model: a green task whose socket call would block parks a
`NovaIOWaiter` (fd + READ/WRITE + optional deadline) on `nova_io_waiters`
(`nova_sched_park_io_ex` / `nova_sched_park_io_timeout`), and one poll round at a time
(`nova_sched_poll_io`: the lone carrier at N=1, the single poller thread at N>1) wakes the waiters whose
fd is ready or whose deadline passed. The woken task retries its syscall. Spurious wakes are allowed
everywhere; a missed wake is a hang.

| Platform | Backend today | Cost per round | Limits |
| --- | --- | --- | --- |
| Linux | epoll, level-triggered, refcounted per-fd interest map kept in sync at park / wake / tcp_close; falls back to poll() | O(ready) in the kernel | none |
| macOS / BSD | poll() over one pollfd per waiter | O(waiters) | none (no kqueue backend yet; the user-facing io_poll API uses kqueue) |
| Windows | select() with `FD_SETSIZE` raised to 4096 | O(waiters^2): `FD_SET` deduplicates by a linear scan, and each `FD_ISSET` is a linear scan | 4096 sockets per set |

Windows problems found while deciding (the first two are fixed in the default select() path by this
change, see below):

1. Past 4096 parked sockets in one set, `FD_SET` drops the socket silently and its waiter never wakes.
2. If any socket in the sets was closed without `tcp_close` (so its waiter was not removed), select()
   fails as a whole with `WSAENOTSOCK` every round, and every parked task hangs.
3. Building and scanning the sets is quadratic in the number of waiters, every round (every 1 ms at
   N>1). At a few thousand connections the poller spends most of its time in `FD_SET`/`FD_ISSET`.

## Options

**(a) IOCP with overlapped WSARecv/WSASend/AcceptEx/ConnectEx (completion model, what Go does).**
Fastest and the official API. But it does not fit NOVA's park/wake API: the I/O is issued before the
park, so every socket builtin needs a per-operation buffer that stays pinned until the completion
arrives (also after a timeout, which must cancel and then wait for the cancelled completion before the
buffer can be freed), accept and connect move to AcceptEx/ConnectEx (extension function pointers,
`SO_UPDATE_ACCEPT_CONTEXT`), and the read path changes from "retry recv when ready" to "consume a
completed buffer". That is a rewrite of tcp_recv/send/accept/connect, the bytes variants, remote_*,
Schannel TLS and Forge's paths, on the one platform we cannot run locally. Highest risk, largest effort.

**(b) AFD poll (the wepoll technique; also mio/tokio since 2019 and libuv's uv_poll).** Open a handle on
`\Device\Afd`, bind it to an I/O completion port, and send `IOCTL_AFD_POLL` (one socket, an event mask)
for each socket with parked waiters. The request completes through the port when the socket is readable,
writable, has a pending connection, failed to connect, or was closed. It is readiness, like epoll: the
park/wake API, every socket builtin and the wake protocol stay as they are. The request is one-shot, which
matches NOVA's model (a waiter leaves the list when woken); re-submitting each round while interest
remains gives level-triggered behaviour like select/poll/epoll here. Cost is O(ready) per round, no fd
cap, and one bad socket fails only its own request. The cost: `IOCTL_AFD_POLL` and its request layout are
not in the public SDK (stable since Windows XP and relied on by the runtimes above), and the
NT entry points come from ntdll at run time.

**(c) WSAPoll from the poller thread.** Simple and documented, but still O(waiters) per call, and it has
known bugs: before Windows 10 2004 it did not report a failed non-blocking connect (a refused connect
parks forever, the exact hang the select() path watches exceptfds to avoid), and this runtime already
records it missing POLLIN on a listening socket (see `nova_poll_blocking`). Little gain over select()
for real risk.

**(d) Keep select().** Known behaviour, but quadratic, capped, and with the two hangs above.

## Decision: (b) AFD poll, select() kept as the fallback

- **Fit**: it is the only option that is both scalable and readiness-based, so it slots into
  `nova_sched_poll_io` exactly like the Linux epoll backend (same interest-map shape, same sync sites,
  same wake scan) and no socket builtin changes. (a) would need every builtin rewritten.
- **Correctness**: it reports connect failure (`AFD_POLL_CONNECT_FAIL`), local close
  (`AFD_POLL_LOCAL_CLOSE`), abort/reset and listener readiness explicitly, and isolates bad sockets.
- **Risk without local testing is containable**: it is opt-in, every init step falls back to select(),
  init runs a loopback self-test that proves the request layout, IOCTL code and completion delivery on the
  running Windows before it is used, and a CI gate exercises it. The code is small (about 350 lines,
  all under `#ifdef _WIN32`). Linux and macOS objects are unchanged (verified byte-identical `.text`).
- **Effort**: one unit of work, versus a multi-week rewrite for (a).

IOCP with overlapped I/O (a) stays possible later for bulk transfer paths (for example large file or
`send_bytes` writes), but it is not needed for the netpoller.

## What is implemented (`nova-compiler/compiler/nova_runtime.c`, all `#ifdef _WIN32`)

- `NOVA_WIN_AFD=1` enables the AFD backend; `NOVA_WIN_AFD=2` also prints one stderr line,
  `NOVA_NETPOLL afd` or `NOVA_NETPOLL select (afd init failed: <step>)`. Unset: select(), unchanged.
- `nova_afd_ensure` (lazy, once): `NtCreateFile`, `NtDeviceIoControlFile`, `NtCancelIoFileEx` from ntdll;
  a completion port; `\Device\Afd\Nova` opened and bound to it with
  `FILE_SKIP_SET_EVENT_ON_HANDLE`; then `nova_afd_self_test` (loopback listener with one queued
  connection must report `AFD_POLL_ACCEPT` through the port). Any failure: select() for the process.
- Interest map `NovaAfdSock` (per fd: read/write refcounts, the in-flight request's iosb and poll info),
  kept in sync at the epoll sites: `park_io_ex`, `park_io_timeout`, the wake scan, `tcp_close`
  (`nova_afd_forget` unmaps the fd before `closesocket`, since Windows reuses SOCKET values at once).
- `nova_sched_poll_io_afd`: submit pass (arm a request for every fd with interest and none in flight;
  cancel one whose mask no longer covers the interest; retire structs with no interest), then
  `GetQueuedCompletionStatusEx` with the deadline-folded timeout, then the wake scan copied from the epoll
  backend (exclusive wake-one, deadline sweep, F1 spin, home-carrier enqueue).
- Lifetime rule: a struct with a request in flight is never freed; one that lost its fd moves to a zombie
  list and is freed when its (cancelled or local-close) packet arrives. A request refused at submit
  (socket closed behind our back) force-wakes its waiters so their syscall reports the error.
- Default select() path hardening (default-on, small): a waiter that did not fit in a full fd_set is
  marked and woken every round instead of never (the POSIX guard did the same); a select() that fails as a
  whole wakes every waiter that was in the sets.

## Migration plan

1. (this change) AFD opt-in + CI gate `_afd_netpoll_ci.ps1` (picked up by the windows-subgates job from
   `nova_ci.ps1` stage 2b1): green socket tests at N=1 and N=4 with `NOVA_WIN_AFD=2`, failing if AFD did
   not initialise or any run hangs or lacks its pass line.
2. When that gate is green on two consecutive CI runs: flip the default (AFD on unless `NOVA_WIN_AFD=0`),
   keep select() as the init-failure fallback, and run the full Windows regression on the flipped default.
3. Follow-ups, independent: hash the fd map (both the epoll and the AFD map are linked lists, O(interest)
   per park); wake the blocked `GetQueuedCompletionStatusEx` with `PostQueuedCompletionStatus` on park at
   N>1 so a new waiter does not wait out the current round; a kqueue backend for macOS, the same shape.

## Test plan

- Linux (done): object files of the runtime before and after are identical apart from the source name
  (plain and `NOVA_TAGS_ACTIVE=1`); fixpoint, correctness suite in both memory modes, Prism KATs, wasm
  symbol and IR attribute checks.
- Windows compile (done locally): the new code and the edited select() round checked with
  `clang -fsyntax-only --target=x86_64-w64-mingw32` (and i686) against stand-in declarations that mirror
  mingw-w64's signatures, with static asserts on the NT struct layouts (iosb 16, AFD poll info 32,
  object attributes 48 bytes on x64).
- Windows run (CI must confirm): the windows-build job compiles the runtime with the real headers; the
  regression shards prove the default select() path still passes; the `_afd_netpoll_ci.ps1` gate proves the
  AFD path (accept with N acceptors, recv/send, connect, timed parks, keep-alive, WebSocket, remote
  channels) at N=1 and N=4, and that AFD really initialised.
- Still uncovered by any test: more than 4096 parked sockets (both the select() fix and AFD's no-cap
  claim), a socket closed behind the netpoller's back, and connect-refused under AFD. A soak test with
  5000 idle connections and a refused-connect test should be added to the gate before the default flips.
