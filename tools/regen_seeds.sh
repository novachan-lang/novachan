#!/usr/bin/env bash
# Regenerate the four bootstrap seeds from the current nova_compiler.nova (roadmap 7.2).
#
#   tools/regen_seeds.sh [NOVA] [OUTDIR]
#
# NOVA is a compiler built from the current source (default: nova-compiler/nova, as bootstrap.sh
# --check leaves it). OUTDIR defaults to nova-compiler/compiler, i.e. the checked-in seeds; CI passes
# a scratch folder and hands the result to the bootstrap jobs. Required in the same commit as any
# runtime change that removes or renames a nova_rt_* symbol (the old seeds would not link).
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
nova="${1:-$root/nova-compiler/nova}"
out="${2:-$root/nova-compiler/compiler}"
src="$root/nova-compiler/compiler/nova_compiler.nova"
mkdir -p "$out"
export NOVA_NO_CACHE=1
case "$nova" in /*) ;; *) nova="$PWD/$nova" ;; esac
case "$out" in /*) ;; *) out="$PWD/$out" ;; esac
emit() {  # target file triple
    # Compiled from the compiler directory with a relative source path: the run-time stop for an
    # unmatched match names its file, and an absolute path would put this checkout's path in a seed.
    ( cd "$(dirname "$src")" && env -u NOVA_NO_FULLRC "$nova" compile --target "$1" -o "$out/$2" "$(basename "$src")" > /dev/null )
    rm -f "$out/$2.key"
    grep -m1 '^target triple' "$out/$2" | grep -q "\"$3\"" \
        || { echo "error: $2 is not $3"; exit 1; }
    echo "$2  $3  $(wc -c < "$out/$2") bytes"
}
emit linux       nova_compiler_linux.ll        x86_64-unknown-linux-gnu
emit linux-arm64 nova_compiler_linux_arm64.ll  aarch64-unknown-linux-gnu
emit macos-arm64 nova_compiler_macos.ll        aarch64-apple-darwin
emit macos-x64   nova_compiler_macos_x64.ll    x86_64-apple-darwin
