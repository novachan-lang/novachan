#!/usr/bin/env bash
# Gate for _prism_build_web.sh (POSIX). Builds _prism_dom_style_probe.nova into a servable directory
# and checks: every file is there; index.html links ./prism.css, carries the strict CSP, and has no
# inline <script> or <style>; prism.css defines the presentation classes for the chosen palette,
# light AND dark; the built wasm, run in _prism_dom_run.js's fake DOM, returns 0 and renders the
# styled card; and a bad palette name fails the build instead of shipping an empty sheet.
#   ./_prism_build_web_gate.sh <compiler-binary>
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
compiler="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
fail() { echo "  FAIL prism_build_web: $*"; exit 1; }
cd "$work"
"$here/_prism_build_web.sh" "$compiler" "$here/_prism_dom_style_probe.nova" "" ocean > build.txt 2>&1 || { tail -20 build.txt; fail "build"; }
d="$work/web__prism_dom_style_probe"
for f in _prism_dom_style_probe.wasm prism_dom_host.js boot.js prism.css index.html; do
  [ -s "$d/$f" ] || fail "missing $f"
done
grep -q '<link rel="stylesheet" href="./prism.css">' "$d/index.html" || fail "index.html does not link prism.css"
grep -q "Content-Security-Policy\" content=\"default-src 'self'; script-src 'self' 'wasm-unsafe-eval'" "$d/index.html" || fail "strict CSP missing"
grep -q '<style' "$d/index.html" && fail "inline <style> in index.html"
grep -Eq '<script>|<script type="module">' "$d/index.html" && fail "inline <script> in index.html"
grep -q '^\.prism-role-danger { ' "$d/prism.css" || fail "prism.css lacks the role rules"
grep -q '@media (prefers-color-scheme: dark)' "$d/prism.css" || fail "prism.css lacks the dark rules"
[ "$(grep -c '^\.prism-' "$d/prism.css")" -eq 21 ] || fail "prism.css should have 21 light rules"
grep -q '#4f46e5' "$d/prism.css" && fail "palette ignored: classic's accent in an ocean sheet"
node "$here/_prism_dom_run.js" "$d/_prism_dom_style_probe.wasm" > run.txt 2>&1 || { cat run.txt; fail "wasm run"; }
grep -q '^RC 0' run.txt || { cat run.txt; fail "wasm main did not return 0"; }
grep -q 'prism-role-danger' run.txt || fail "the built app did not render the styled card"
"$here/_prism_build_web.sh" "$compiler" "$here/_prism_dom_style_probe.nova" "" nosuchpalette > bad.txt 2>&1 && fail "an unknown palette built anyway"
echo "  pass prism_build_web (servable dir, linked theme, strict CSP, app renders)"
