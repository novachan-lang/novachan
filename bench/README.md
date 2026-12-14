# NOVA Continuous Benchmarks

This directory tracks compiler performance across commits. Every bench is a small NOVA program that:

1. Does measurable work (so timing is meaningful)
2. Records its own elapsed time and RC stats
3. Prints structured output the harness can parse

## Running

```powershell
# From the repo root
powershell ./bench/run_bench.ps1
```

This compiles each bench in `bench/programs/`, runs it once, and appends a JSON line to `bench/history.jsonl` keyed by the current commit SHA.

## Regression check

```powershell
powershell ./bench/regression_check.ps1
```

This reads the last two entries from `history.jsonl` and exits non-zero if any bench got more than 20% slower. Run this in CI after every push.

## Adding a bench

Create `bench/programs/yourname.nova`. It must:

- Print one line of the form `BENCH yourname elapsed_ms=<n> check=<v>` to stdout, where `<v>` is an
  exact answer that depends on all the work (a sum, a count), and add `yourname <v>` to
  `bench/expected.txt`, worked out outside NOVA. A wrong or missing check fails the bench.
- Optionally call `rc_stats_dump()` so the harness records RC ops
- Run for ≥ 10 ms but ≤ 5 s (the harness times out at 30 s). A fastest run of 0 ms fails: repeat
  the work until it is measurable.

The harness picks up every `.nova` file in `bench/programs/`.

## The gate (roadmap 0.1)

```bash
python3 bench/bench_gate.py --compiler nova-compiler/compiler/nova --runtime nova-compiler/compiler/nova_runtime.c
```

Compiles, links and runs every bench three times (kill on timeout) and fails on a compile, link or
run failure, a missing or wrong `check=`, a bench with no line in `expected.txt` (or a line with no
bench), or a fastest run of 0 ms. It never fails on timing: hosted CI machines are too noisy for
that, so speed is tracked in `history.jsonl` and compared by `regression_check.ps1`. CI runs it on
Linux in both memory modes (`windows-source.yml`, step "Bench gate").

## Slowdown gate (`instr_gate.py`)

Wall time on a shared CI runner moves by more than 10%, so speed is gated on instruction counts
instead: each bench is built by the commit before the push and by the push, run once each under
`valgrind --tool=cachegrind --cache-sim=no`, and the push fails when it executes more than 1.10x
the base's instructions (run-to-run spread is about 0.1%). The new build's answer must match
`expected.txt`; a base whose answer is wrong under valgrind is reported and not compared. CI step
"Slowdown gate" in `windows-source.yml`, both memory modes; it warns and passes when there is no
base to build. A planted 50-iteration loop in `nova_rt_int_to_str` made `dict_set_100k` 1.14x and
failed it.

## Why JSONL not a database

Cross-platform, diff-friendly, grep-friendly, never corrupts on partial write. If we outgrow it later we can re-index.

## What's recorded

```json
{
  "ts": "2026-05-31T03:00:00Z",
  "commit": "9379af3",
  "bench": "list_push_1m",
  "elapsed_ms": 782,
  "rc_inc": 0,
  "rc_dec": 1000,
  "mode": "default"
}
```

Since 2026-12-13 `fib_recursive` runs fib(34) instead of fib(30) and `matmul_64` runs 200 products
of non-uniform matrices instead of one product of all-ones matrices, so their earlier records
measured smaller work and are not comparable.

Modes: `default`, `no_track8`, `auto_arena`, `track8_drop`. The harness records the mode it ran in so cross-mode comparisons make sense.
