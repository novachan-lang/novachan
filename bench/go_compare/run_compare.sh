#!/bin/bash
# Roadmap phase 5 gate: NOVA vs Go on spawn and channel throughput (see README.md here).
# usage: bench/go_compare/run_compare.sh NOVA_COMPILER RUNTIME(.o or .c) [RUNS=5]
# Needs clang, python3 and go on PATH. Prints one line per program and side: wall min/median, peak RSS.
set -euo pipefail
NC=$(realpath "$1"); RT=$(realpath "$2"); RUNS=${3:-5}
HERE=$(cd "$(dirname "$0")" && pwd); W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
if [[ "$RT" == *.c ]]; then clang -O2 -w -c -o "$W/rt.o" "$RT"; RT="$W/rt.o"; fi
for p in spawn_100k chan_unbuf chan_buf1024 chan_mpmc_4x4; do
  NOVA_NO_CACHE=1 "$NC" "$HERE/$p.nova" "$W/$p.ll" > /dev/null
  clang -O2 -w -o "$W/$p.nova.bin" "$W/$p.ll" "$RT" -lpthread -ldl -lm
  (cd "$W" && cp "$HERE/$p.go" . && go build -o "$p.go.bin" "$p.go")
  echo "$p go   $(python3 "$HERE/measure.py" --runs "$RUNS" -- "$W/$p.go.bin")"
  echo "$p nova $(python3 "$HERE/measure.py" --runs "$RUNS" -- "$W/$p.nova.bin")"
done
