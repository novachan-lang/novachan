#!/usr/bin/env bash
# Build NOVA from the checked-in bootstrap IR on Linux or macOS (roadmap 7.2).
#
# NOVA's compiler is written in NOVA, so building it needs a NOVA compiler. One generation ships as
# LLVM IR per platform ("seeds", in compiler/), each emitted with `nova compile --target <t>` so it
# carries that platform's triple and data layout. A seed plus the C runtime is all this script needs.
#
#   ./bootstrap.sh                 build ./nova for this machine
#   ./bootstrap.sh --check         also rebuild the compiler with itself 3 times and prove gen5 == gen6
#   NOVA_SEED=path ./bootstrap.sh  use another seed (CI passes the seeds it just generated)
#
# Seeds: Linux x86_64 nova_compiler_linux.ll, Linux aarch64 nova_compiler_linux_arm64.ll,
# macOS arm64 nova_compiler_macos.ll, macOS x86_64 nova_compiler_macos_x64.ll.
# Regenerate all four with tools/regen_seeds.sh.
#
# Requires: clang and a C library. Nothing else. Works with macOS's bash 3.2.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
cd "$here/compiler"

os="$(uname -s)"
arch="$(uname -m)"
case "$os/$arch" in
    Linux/x86_64|Linux/amd64)   seed="nova_compiler_linux.ll";       triple="x86_64-unknown-linux-gnu" ;;
    Linux/aarch64|Linux/arm64)  seed="nova_compiler_linux_arm64.ll"; triple="aarch64-unknown-linux-gnu" ;;
    Darwin/arm64|Darwin/aarch64) seed="nova_compiler_macos.ll";      triple="aarch64-apple-darwin" ;;
    Darwin/x86_64)              seed="nova_compiler_macos_x64.ll";   triple="x86_64-apple-darwin" ;;
    *) echo "error: no bootstrap seed for $os/$arch (Linux x86_64/aarch64 and macOS arm64/x86_64 have one)"; exit 1 ;;
esac
seed="${NOVA_SEED:-$seed}"
case "$os" in
    Darwin) libs="-lm -D_DARWIN_C_SOURCE" ;;
    *)      libs="-lpthread -ldl -lm" ;;
esac

runtime="nova_runtime.c"
out="$here/nova"

command -v clang >/dev/null 2>&1 || {
    echo "error: clang not found. Install it (Linux: apt install clang; macOS: xcode-select --install)."
    exit 1
}
[ -f "$seed" ] || { echo "error: bootstrap IR missing: $seed"; exit 1; }
[ -f "$runtime" ] || { echo "error: runtime missing: compiler/$runtime"; exit 1; }

# A seed emitted for another platform compiles far enough to waste time, then fails or (worse)
# miscompiles with the wrong data layout. Check the triple before anything else.
grep -m1 '^target triple' "$seed" | grep -q "\"$triple" || {
    echo "error: $seed is not targeted at $triple:"
    grep -m1 '^target triple' "$seed" || true
    echo "Regenerate the seeds with tools/regen_seeds.sh."
    exit 1
}

echo "[1/2] $os $arch: compiling $seed + runtime -> nova"
# shellcheck disable=SC2086  # $libs is a list of flags
clang -O2 -o "$out" "$seed" "$runtime" $libs -Wno-everything

echo "[2/2] verifying"
"$out" --version

# Install the frameworks where the compiler looks for modules (<nova-compiler>/lib), as CI and the
# release bundles do: forge/*.nova and prism/**/*.nova, flattened. Without this a source build
# cannot compile `import forge`, which is what `nova new` scaffolds. lib/ is generated (see
# .gitignore); the few copies git tracks there are left as they are.
root="$(cd "$here/.." && pwd)"
mkdir -p "$here/lib"
installed=0
for f in "$root"/forge/*.nova $(find "$root/prism" -name '*.nova' 2>/dev/null); do
    [ -f "$f" ] || continue
    dest="$here/lib/$(basename "$f")"
    if git -C "$root" ls-files --error-unmatch "nova-compiler/lib/$(basename "$f")" > /dev/null 2>&1; then
        continue
    fi
    cp -f "$f" "$dest" && installed=$((installed + 1))
done
echo "installed $installed framework modules into nova-compiler/lib"

if [ "${1:-}" = "--check" ]; then
    echo
    echo "=== self-host check: seed -> gen4 -> gen5 -> gen6, then gen5 == gen6 ==="
    export NOVA_NO_CACHE=1
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT
    prev="$out"
    for g in 4 5 6; do
        # `nova <in.nova> <out.ll>` is positional.
        env -u NOVA_NO_FULLRC "$prev" nova_compiler.nova "$tmp/gen$g.ll" > "$tmp/gen$g.log" 2>&1 || {
            tail -30 "$tmp/gen$g.log"; echo "error: gen$g failed"; exit 1; }
        if [ "$g" != 6 ]; then
            # shellcheck disable=SC2086
            clang -O2 -o "$tmp/nova_gen$g" "$tmp/gen$g.ll" "$runtime" $libs -Wno-everything
            prev="$tmp/nova_gen$g"
        fi
    done
    if cmp -s "$tmp/gen5.ll" "$tmp/gen6.ll"; then
        echo "RECONVERGED: gen5 == gen6 (byte-identical) on $os $arch"
    else
        echo "DIVERGED: gen5 != gen6"
        diff "$tmp/gen5.ll" "$tmp/gen6.ll" | head -40
        exit 1
    fi
    # Ship the compiler the source builds of itself, not the seed's build.
    cp "$tmp/nova_gen5" "$out"
fi

echo
echo "Done. Binary at: $out"
echo "Try:  $out run <your-program>.nova"
