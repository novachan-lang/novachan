#!/usr/bin/env bash
# Forge ORM KAT gate (POSIX; needs clang and libsqlite3). Compiles every _kat_orm_*.nova with the
# given compiler against a private NOVA_HOME synced from this checkout, links the native runtime and
# the system SQLite, and runs each in a scratch directory. A KAT passes when it exits 0 and prints
# no line starting with FAIL. PostgreSQL / MySQL sections skip themselves unless their env is set.
# Until 2026-12-12 these KATs had no Linux gate; _kat_orm_stream had never compiled, and
# _kat_orm_phase3 was recorded as crashing in orm_ensure (Windows) -- it passes here, also under
# valgrind (FORGE_STATUS F-ORM.1).
#   ./_forge_orm_kat_gate.sh <compiler-binary> [name-filter]
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
compiler="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
filter="${2:-}"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
home="$work/home"; mkdir -p "$home/lib" "$home/std"
find "$repo/forge" -maxdepth 1 -name '*.nova' -exec cp -f {} "$home/lib/" \;
cp -R "$repo/std/." "$home/std/"
export NOVA_HOME="$home" NOVA_NO_CACHE=1
clang -O2 -c -o "$work/rt.o" "$repo/nova-compiler/compiler/nova_runtime.c" -Wno-everything || { echo "  FAIL runtime build"; exit 1; }
pass=0; fail=0; failed=""
for src in "$here"/_kat_orm_*.nova; do
  b="$(basename "$src" .nova)"
  [ -n "$filter" ] && [[ "$b" != *"$filter"* ]] && continue
  d="$work/$b"; mkdir -p "$d"; cp "$src" "$d/"
  ( cd "$d"
    timeout 300 "$compiler" "$b.nova" "$b.ll" > compile.txt 2>&1 || { echo "COMPILE"; tail -3 compile.txt; exit 1; }
    clang -O1 -o "$b.bin" "$b.ll" "$work/rt.o" -lsqlite3 -lpthread -ldl -lm -Wno-everything > link.txt 2>&1 || { echo "LINK"; head -3 link.txt; exit 1; }
    timeout 180 "./$b.bin" > run.txt 2>&1; rc=$?
    if [ $rc -ne 0 ]; then echo "RUN rc=$rc"; tail -3 run.txt; exit 1; fi
    if grep -q '^FAIL' run.txt; then echo "FAIL lines"; grep '^FAIL' run.txt | head -3; exit 1; fi
  ) > "$work/$b.why" 2>&1
  if [ $? -eq 0 ]; then echo "  pass  $b"; pass=$((pass+1))
  else echo "  FAIL  $b: $(tr '\n' ' ' < "$work/$b.why" | cut -c1-200)"; fail=$((fail+1)); failed="$failed $b"; fi
done
echo "  [forge-orm] $((pass+fail)) KAT(s) run, $fail failed"
[ $fail -eq 0 ]
