#!/usr/bin/env bash
# Behavioural gate for prism_dom_patch, the browser's incremental update path (POSIX; needs clang
# with the wasm32 target, wasm-ld and node). Until 2026-12-12 the patch module had only ever been
# compile-checked. _prism_dom_patch_probe.nova mounts _prism_dom_patch_tree's v1 into a fake DOM
# and patches it to v2; the resulting DOM must equal prism_render_html's markup for v2
# (_prism_dom_patch_html.nova, native), attribute order normalised. v1 -> v2 covers: keyed
# reorder + insert + remove, a text change, a bool attr turning off, an entry value change, a kind
# change (replace), unkeyed children growing and shrinking, a gap going flexible -> fixed, a
# text-only button caption, a slider's bounds and value, and a dropdown's selection. The surviving
# keyed rows and every leaf patched in place must keep their element. A second case patches an
# opaque ROOT that must be rebuilt (an entry turning multiline), which re-mounts at the mount point.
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
cp "$here"/_prism_dom_patch_tree.nova "$here"/_prism_dom_patch_probe.nova "$here"/_prism_dom_patch_html.nova \
   "$here"/_prism_dom_patch_root_probe.nova "$here"/_prism_dom_patch_root_html.nova "$work/"
cd "$work"
fail() { echo "  FAIL prism_dom_patch: $*"; exit 1; }
clang --target=wasm32-wasip1 -ffreestanding -nostdlib -fno-builtin -O2 -c "$repo/nova-compiler/compiler/nova_runtime_wasm.c" -o vm.o -Wno-everything || fail "wasm runtime"
clang -O2 -c -o rt.o "$repo/nova-compiler/compiler/nova_runtime.c" -Wno-everything || fail "native runtime"
norm() { python3 -I -c 'import re,sys
s=sys.stdin.read().strip().replace("</input>","")  # the fake DOM closes void <input>
def fix(m):
    # A bare boolean attribute (render_html writes `selected`) equals name="name" (the DOM side).
    attrs=[(a.group(1), a.group(1) if a.group(2) is None else a.group(2)) for a in re.finditer(r"\s([a-zA-Z_:-]+)(?:=\"([^\"]*)\")?", m.group(2))]
    return "<"+m.group(1)+"".join(" %s=\"%s\""%a for a in sorted(attrs))+">"
print(re.sub(r"<([a-zA-Z0-9]+)((?:\s[a-zA-Z_:-]+(?:=\"[^\"]*\")?)*)>", fix, s))'; }
# check_case <name> <wasm probe> <native html program> <text both sides must contain>
# Mounts and patches in the fake DOM, renders the same v2 tree natively, and requires the two to
# match. The marker guards against both sides being wrong the same way: until MD.16 every dropdown
# option rendered with an empty value and label on BOTH paths, so DOM == HTML held and hid it.
check_case() {
  local name="$1" probe="$2" prog="$3" marker="$4"
  "$compiler" compile --target wasm -o "$name.w.ll" "$probe" > c.txt 2>&1 || { tail -5 c.txt; fail "$name: wasm compile"; }
  sed 's/thread_local global/global/g' "$name.w.ll" > "$name.w2.ll"
  clang --target=wasm32-wasip1 -O2 -nostdlib -Wl,--no-entry -Wl,--allow-undefined -Wl,--export=nova_user_main -Wl,--export=memory \
        -o "$name.wasm" "$name.w2.ll" vm.o -Wno-everything > link.txt 2>&1 || { head -5 link.txt; fail "$name: wasm link"; }
  node "$here/_prism_dom_run.js" "$name.wasm" > dom.txt 2>&1 || { cat dom.txt; fail "$name: wasm run"; }
  grep -q '^RC 0' dom.txt || { cat dom.txt; fail "$name: probe did not return 0 (mount or patch failed)"; }
  local dom html d h
  dom="$(grep '^DOM ' dom.txt | tail -1 | cut -c5-)"
  "$compiler" "$prog" "$name.ll" >/dev/null 2>&1 || fail "$name: native compile"
  clang -O2 -o "$name.bin" "$name.ll" rt.o -lpthread -ldl -lm -Wno-everything || fail "$name: native link"
  html="$(timeout 60 "./$name.bin")"
  d="$(norm <<<"$dom")"; h="$(norm <<<"$html")"
  if [ "$d" != "$h" ]; then
    echo "  DOM : $d"; echo "  HTML: $h"
    fail "$name: patched DOM differs from prism_render_html for the same tree"
  fi
  grep -qF "$marker" <<<"$d" || { echo "  DOM : $d"; fail "$name: expected markup missing: $marker"; }
}
check_case tree _prism_dom_patch_probe.nova _prism_dom_patch_html.nova '<option selected="selected" value="l">Large</option>'
check_case root _prism_dom_patch_root_probe.nova _prism_dom_patch_root_html.nova '<textarea aria-label="Notes" class="prism-entry">after</textarea>'
echo "  pass prism_dom_patch (tree and root: v1 mounted, patched to v2, DOM == render_html(v2))"
