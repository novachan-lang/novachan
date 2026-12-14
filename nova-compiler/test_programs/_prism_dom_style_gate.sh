#!/usr/bin/env bash
# DOM-backend gate for the presentation channel (POSIX; needs clang with the wasm32 target,
# wasm-ld and node). Builds _prism_dom_style_probe.nova for wasm, runs it in _prism_dom_run.js's
# fake DOM, and checks:
#   1. the probe builds at all with prism_dom_emit + prism_dom_patch + prism_render_html linked
#      together (it did not before 2026-12-12);
#   2. after mount + patch, the DOM equals prism_render_html's markup for the same final tree
#      (_prism_dom_style_html.nova, native), with attributes order-normalised -- hydration
#      consistency through the PATCH path, not just the first render;
#   3. a bool attr read under wasm is the value that was stored (the card's gap(8) carries
#      flexible: false, which until 2026-12-12 came back true in the browser);
#   4. no style_* key and no role="surface|danger|..." ever reaches the DOM as an attribute.
#
#   ./_prism_dom_style_gate.sh <compiler-binary>
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
compiler="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
home="$work/home"; mkdir -p "$home/lib" "$home/std"
find "$repo/forge" -maxdepth 1 -name '*.nova' -exec cp -f {} "$home/lib/" \;
find "$repo/prism" -name '*.nova' -not -path '*/kat/*' -exec cp -f {} "$home/lib/" \;
cp -R "$repo/std/." "$home/std/"
export NOVA_HOME="$home" NOVA_NO_CACHE=1
cp "$here/_prism_dom_style_probe.nova" "$here/_prism_dom_style_html.nova" "$work/"
cd "$work"
fail() { echo "  FAIL prism_dom_style: $*"; exit 1; }
"$compiler" compile --target wasm -o probe.w.ll _prism_dom_style_probe.nova >/dev/null 2>&1 || fail "wasm compile"
sed 's/thread_local global/global/g' probe.w.ll > probe.w2.ll
clang --target=wasm32-wasip1 -ffreestanding -nostdlib -fno-builtin -O2 -c "$repo/nova-compiler/compiler/nova_runtime_wasm.c" -o vm.o -Wno-everything || fail "wasm runtime"
clang --target=wasm32-wasip1 -O2 -nostdlib -Wl,--no-entry -Wl,--allow-undefined -Wl,--export=nova_user_main -Wl,--export=memory \
      -o probe.wasm probe.w2.ll vm.o -Wno-everything > link.txt 2>&1 || { head -5 link.txt; fail "wasm link (emit+patch+render_html together)"; }
node "$here/_prism_dom_run.js" probe.wasm > dom.txt 2>&1 || { cat dom.txt; fail "wasm run"; }
dom="$(grep '^DOM ' dom.txt | tail -1 | cut -c5-)"
"$compiler" _prism_dom_style_html.nova html.ll >/dev/null 2>&1 || fail "native compile"
clang -O2 -c -o rt.o "$repo/nova-compiler/compiler/nova_runtime.c" -Wno-everything || fail "native runtime"
clang -O2 -o html.bin html.ll rt.o -lpthread -ldl -lm -Wno-everything || fail "native link"
html="$(timeout 60 ./html.bin)"
norm() { python3 -I -c 'import re,sys
s=sys.stdin.read().strip()
def fix(m):
    attrs=re.findall(r"\s([a-zA-Z_:-]+)=\"([^\"]*)\"", m.group(2))
    return "<"+m.group(1)+"".join(" %s=\"%s\""%a for a in sorted(attrs))+">"
print(re.sub(r"<([a-zA-Z0-9]+)((?:\s[a-zA-Z_:-]+=\"[^\"]*\")*)>", fix, s))'; }
d="$(norm <<<"$dom")"; h="$(norm <<<"$html")"
echo "  DOM : $d"
echo "  HTML: $h"
[ -n "$d" ] || fail "empty DOM"
[ "$d" = "$h" ] || fail "patched DOM differs from prism_render_html for the same tree"
grep -q 'style_' <<<"$d" && fail "a style_* key reached the DOM"
grep -Eq 'role="(surface|field|action_primary|action_quiet|danger|muted)"' <<<"$d" && fail "a presentation role reached the DOM as an ARIA role"
grep -q 'prism-gap-flex' <<<"$d" && fail "gap(8) rendered flexible: wasm read a dict 'false' as true (see prism_node_attr_bool)"
grep -q 'prism-role-danger' <<<"$d" || fail "patch did not update the container class"
grep -q 'prism-tone-warn' <<<"$d" || fail "patch did not restyle the inner label"
echo "  pass prism_dom_style (mount + patch == render_html, no style leaks)"
