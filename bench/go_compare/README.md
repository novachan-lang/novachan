# NOVA vs Go: spawn and channel throughput (roadmap phase 5 gate)

The phase 5 gate asks for: spawn 100k tasks within 2x of Go's time and at or below Go's memory;
channel throughput within 1.5x of Go. Each `.nova` program here has a `.go` twin doing the same
work and printing the same `BENCH ... check=` line.

| program | work |
|---|---|
| spawn_100k | spawn 100k tasks, each sends one int to an unbounded channel; main sums them |
| chan_unbuf | 10M ints, one producer task, main consumes; NOVA `channel_bounded(1)` vs Go `make(chan int)` (NOVA has no rendezvous channel) |
| chan_buf1024 | the same through `channel_bounded(1024)` / `make(chan int, 1024)` |
| chan_mpmc_4x4 | 10M ints through one bounded(1024) channel, 4 producer and 4 consumer tasks |

Run: `bench/go_compare/run_compare.sh NOVA_COMPILER nova_runtime.c [RUNS]` (needs clang, python3,
go). `measure.py` runs a binary N times and reports min/median wall time and peak RSS (wait4's
ru_maxrss, what `/usr/bin/time -v` reports). Default carriers (NOVA_CARRIERS unset = CPU count) and
GOMAXPROCS unset.

Measured 2026-12-29, 4 vCPU Linux VM (kernel 6.18), Go 1.27, 5 runs, medians:

| program | Go | NOVA before | NOVA after | after / Go | gate |
|---|---|---|---|---|---|
| spawn_100k time | 0.224 s | 2.83 s | 0.321 s | 1.43x | pass (<= 2x) |
| spawn_100k peak RSS | 270 MB | 19 MB | 43 MB | 0.16x | pass (<= 1x) |
| chan_unbuf | 2.23 s | > 30 s (timeout) | 2.84 s | 1.27x | pass |
| chan_buf1024 | 0.81 s | 3.72 s | 1.14-1.22 s | 1.40-1.50x | borderline |
| chan_mpmc_4x4 | 0.99 s | 4.69 s | 4.07-4.30 s | ~4.3x | fail |

"before" is the runtime at b888ee87. At NOVA_CARRIERS=1 vs GOMAXPROCS=1, spawn_100k keeps all 100k
tasks alive at once: NOVA 0.46 s / 476 MB, Go 0.37 s / 273 MB (a parked task costs one 4 KB stack
page plus ~0.4 KB of heap; a goroutine starts on a 2 KB stack).

Where the remaining channel time goes (callgrind, chan_buf1024 at N=1): about 60% is dynamic
integer arithmetic on the received value and on untyped parameters of spawned functions
(`nova_rt_add`/`nova_rt_lt` -> `nova_is_readable_str`/`nova_mem_find_tag`), and ~15% is the deep
copy of each sent int; the channel itself (lock, queue, wake) is ~200 instructions a message.
chan_mpmc_4x4 is bound by the one channel mutex shared by 4 carriers (an adaptive, spinning mutex
measured slower).
