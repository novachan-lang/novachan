# NOVA vs other languages: benchmark sources

The programs behind the scoreboard in [`../NOVA_VS_LANGUAGES_STUDY_2026_12_12.md`](../NOVA_VS_LANGUAGES_STUDY_2026_12_12.md).
Measured on 2026-12-12 against `master` 91f1c3b, on Linux x64 with 4 cores and clang 18.

## In CI (roadmap 0.2)

`ci_bench.py` builds and runs the nine rows below in NOVA, C, Rust and Go, checks they all print the
same answer, and posts best-of-3 wall time and peak RSS to the job summary of the
`cross-language-bench` job (JSON artifact kept 30 days). Locally:

```
python3 ci_bench.py --compiler NOVA_BIN --runtime-obj RT.o
```

The C, Rust and Go `strcat` take the count as a second argument (default 200000); CI passes 50000,
the count NOVA's `strcat2.nova` uses.

## How they were run

Build the compiler from the bootstrap IR (the bootstrap script fails on Linux, see the study):

```
cd nova-compiler/compiler
clang -O2 -o /tmp/nb/nova nova_compiler_linux.ll nova_runtime.c -lpthread -ldl -lm -Wno-everything
clang -O2 -c -o /tmp/rt.o nova_runtime.c -Wno-everything
```

Each NOVA program:

```
/tmp/nb/nova X.nova X.ll
clang -O2 -o X.bin X.ll /tmp/rt.o -lpthread -ldl -lm -Wno-everything
python3 run.py X 3 ./X.bin
```

`run.py` reports the best wall time of N runs and peak RSS. The other languages were built with
`clang -O2` (C), `rustc -O` (Rust), `go build` (Go), `javac` + `java` (Java, times include JVM
start-up), `node` (JS) and `python3` (Python).

| File | What it measures |
|---|---|
| `nova/fib.nova` | fib(35) with typed ints |
| `nova/floatsum.nova`, `nova/floatsum2.nova` | 1M floats summed 50 times, param `list` vs `list<float>` |
| `nova/dict.nova` | 500k string-key inserts and lookups |
| `nova/strcat.nova`, `nova/strcat2.nova` | string append in a loop (200k is killed for memory; 50k used) |
| `nova/structs.nova` | 20M calls of `add(P, P)` on a 2-field struct |
| `nova/generic.nova`, `nova/gen2.nova` | an untyped `add(a, b)` called with ints and floats (prints a wrong answer) |
| `nova/chan.nova` | 1M messages through one channel |
| `nova/spawn.nova` | spawn 100k tasks that report through a channel |
| `nova/probes.nova` | correctness probes: out-of-bounds, unmatched match, module global, divide by zero, overflow |
| `c/`, `rust/`, `go/`, `java/`, `js/`, `python/` | the same programs in each language (`go/sp.go` is the spawn test) |
| `nova_noann/` | the nine CI programs with every parameter and return annotation removed (`ci_bench.py --nova-dir nova_noann`; the Phase 2 gate measures both, see [`../PHASE2_GATE_2026_12_29.md`](../PHASE2_GATE_2026_12_29.md)); `floatsum` and `floatsum2` are then the same program |
