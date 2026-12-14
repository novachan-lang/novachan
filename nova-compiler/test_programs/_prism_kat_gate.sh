#!/usr/bin/env bash
# PRISM KAT gate for Linux/macOS -- the POSIX twin of _prism_kat_gate.ps1.
#
# Same contract as the PowerShell gate: DISCOVER every prism/kat/_kat_*.nova (never a hard-coded
# list), compile it with the given compiler, link it against the runtime, run it with a timeout, and
# fail on a non-zero exit OR any line starting with FAIL. An empty KAT set is a failure (a broken
# path, not zero tests).
#
# It also does the install-time sync that _proc_util.ps1 does on Windows, into a PRIVATE temporary
# NOVA_HOME rather than nova-compiler/: prism/ and forge/ flattened into lib/, std/ copied
# hierarchically. Using a private home means the run cannot rewrite the tracked nova-compiler/lib
# copies, and two runs cannot race on one lib/ (the hazard _proc_util.ps1 guards against).
#
#   ./_prism_kat_gate.sh <compiler-binary> [kat-name-filter]
#
# Example:  ./_prism_kat_gate.sh ../nova            # all KATs
#           ./_prism_kat_gate.sh ../nova ui_card    # only KATs whose name contains "ui_card"
set -uo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
compiler="${1:?usage: $0 <compiler-binary> [filter]}"
compiler="$(cd "$(dirname "$compiler")" && pwd)/$(basename "$compiler")"
filter="${2:-}"
kat_dir="$repo/prism/kat"
runtime_c="$repo/nova-compiler/compiler/nova_runtime.c"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
home="$work/home"
mkdir -p "$home/lib" "$home/std"

# Install-time sync (mirrors _proc_util.ps1): forge + prism flattened, std hierarchical.
find "$repo/forge" -maxdepth 1 -name '*.nova' -exec cp -f {} "$home/lib/" \;
find "$repo/prism" -name '*.nova' -not -path '*/kat/*' -exec cp -f {} "$home/lib/" \;
cp -R "$repo/std/." "$home/std/"
export NOVA_HOME="$home"
export NOVA_NO_CACHE=1

echo "  [prism] building runtime object"
clang -O2 -c -o "$work/nova_runtime.o" "$runtime_c" -Wno-everything || { echo "  FAIL runtime build"; exit 1; }

shopt -s nullglob
kats=("$kat_dir"/_kat_*.nova)
if [ ${#kats[@]} -eq 0 ]; then
    echo "  [prism] prism/kat contains no _kat_*.nova -- treating as a FAILURE"
    exit 1
fi

ran=0; failed=0; failed_names=()
for k in "${kats[@]}"; do
    name="$(basename "$k" .nova)"
    if [ -n "$filter" ] && [[ "$name" != *"$filter"* ]]; then continue; fi
    cp -f "$k" "$work/$name.nova"
    ( cd "$work" && timeout 300 "$compiler" "$name.nova" "$name.ll" ) > "$work/$name.compile.txt" 2>&1
    if [ ! -s "$work/$name.ll" ]; then
        echo "  FAIL  $name -- compile produced no IR"; sed -n 1,15p "$work/$name.compile.txt"
        failed=$((failed+1)); failed_names+=("$name"); continue
    fi
    if ! clang -O2 -o "$work/$name.bin" "$work/$name.ll" "$work/nova_runtime.o" -lpthread -ldl -lm -Wno-everything > "$work/$name.link.txt" 2>&1; then
        echo "  FAIL  $name -- link failed"; sed -n 1,15p "$work/$name.link.txt"
        failed=$((failed+1)); failed_names+=("$name"); continue
    fi
    out="$( cd "$work" && timeout 60 "./$name.bin" 2>&1 )"; code=$?
    ran=$((ran+1))
    if [ $code -ne 0 ] || grep -Eq '^[[:space:]]*FAIL\b' <<<"$out"; then
        echo "  FAIL  $name  (exit=$code)"; grep -E '^[[:space:]]*FAIL\b' <<<"$out" | head -20
        [ $code -ne 0 ] && tail -5 <<<"$out"
        failed=$((failed+1)); failed_names+=("$name")
    else
        echo "  pass  $name"
    fi
    rm -f "$work/$name.ll" "$work/$name.bin"
done

echo "  [prism] $ran KAT(s) run, $failed failed"
[ $failed -gt 0 ] && printf '  failed: %s\n' "${failed_names[@]}"
[ $failed -gt 0 ] && exit 1
exit 0
