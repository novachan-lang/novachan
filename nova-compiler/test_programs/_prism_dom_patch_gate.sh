#!/usr/bin/env bash
# Behavioural gate for prism_dom_patch, the browser's incremental update path (POSIX; needs clang
# with the wasm32 target, wasm-ld and node). Until 2026-12-12 the patch module had only ever been
# compile-checked. _prism_dom_patch_probe.nova mounts _prism_dom_patch_tree's v1 into a fake DOM
# and patches it to v2; the resulting DOM must equal prism_render_html's markup for v2
# (_prism_dom_patch_html.nova, native), attribute order normalised. v1 -> v2 covers: keyed
# reorder + insert + remove, a text change, a bool attr turning off, an entry value change, a kind
# change (replace), unkeyed children growing and shrinking, a gap going flexible -> fixed, a
# text-only button caption, a slider's bounds and value, and a dropdown's selection. The surviving
# keyed rows and every leaf patched in place must keep their element.
#   ./_prism_dom_patch_gate.sh <compiler-binary>
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
compiler="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
home="$work/home"; mkdir -p "$home/lib" "$home/std"
find "$repo/forge" -maxdepth 1 -name '*.nova' -exec cp -f {} "$home/lib/" \;
find "$repo/prism" -name '*.nova' -not -path '*/kat/*' -exec cp -f {} "$home/lib/" \;
cp -R "$repo/std/." "$home/std/"
export NOVA_HOME="$home" NOVA_NO_CACHE=1
cp "$here"/_prism_dom_patch_tree.nova "$here"/_prism_dom_patch_probe.nova "$here"/_prism_dom_patch_html.nova "$work/"
cd "$work"
fail() { echo "  FAIL prism_dom_patch: $*"; exit 1; }
"$compiler" compile --target wasm -o probe.w.ll _prism_dom_patch_probe.nova > c.txt 2>&1 || { tail -5 c.txt; fail "wasm compile"; }
sed 's/thread_local global/global/g' probe.w.ll > probe.w2.ll
clang --target=wasm32-wasip1 -ffreestanding -nostdlib -fno-builtin -O2 -c "$repo/nova-compiler/compiler/nova_runtime_wasm.c" -o vm.o -Wno-everything || fail "wasm runtime"
clang --target=wasm32-wasip1 -O2 -nostdlib -Wl,--no-entry -Wl,--allow-undefined -Wl,--export=nova_user_main -Wl,--export=memory \
      -o probe.wasm probe.w2.ll vm.o -Wno-everything > link.txt 2>&1 || { head -5 link.txt; fail "wasm link"; }
node "$here/_prism_dom_run.js" probe.wasm > dom.txt 2>&1 || { cat dom.txt; fail "wasm run"; }
grep -q '^RC 0' dom.txt || { cat dom.txt; fail "probe did not return 0 (mount or patch failed)"; }
dom="$(grep '^DOM ' dom.txt | tail -1 | cut -c5-)"
"$compiler" _prism_dom_patch_html.nova html.ll >/dev/null 2>&1 || fail "native compile"
clang -O2 -c -o rt.o "$repo/nova-compiler/compiler/nova_runtime.c" -Wno-everything || fail "native runtime"
clang -O2 -o html.bin html.ll rt.o -lpthread -ldl -lm -Wno-everything || fail "native link"
html="$(timeout 60 ./html.bin)"
norm() { python3 -I -c 'import re,sys
s=sys.stdin.read().strip().replace("</input>","")  # the fake DOM closes void <input>
def fix(m):
    attrs=re.findall(r"\s([a-zA-Z_:-]+)(?:=\"([^\"]*)\")?", m.group(2))
    return "<"+m.group(1)+"".join(" %s=\"%s\""%a for a in sorted(attrs))+">"
print(re.sub(r"<([a-zA-Z0-9]+)((?:\s[a-zA-Z_:-]+(?:=\"[^\"]*\")?)*)>", fix, s))'; }
d="$(norm <<<"$dom")"; h="$(norm <<<"$html")"
if [ "$d" != "$h" ]; then
  echo "  DOM : $d"; echo "  HTML: $h"
  fail "patched DOM differs from prism_render_html for the same tree"
fi
echo "  pass prism_dom_patch (v1 mounted, patched to v2, DOM == render_html(v2))"
