#!/usr/bin/env bash
# Phase 7 smoke test of the `nova` command on Linux and macOS (roadmap 7.1, 7.2, 7.4).
#
#   tools/platform_smoke.sh NOVA
#
# Checks, each in a fresh scratch folder:
#   build, run   a program builds, runs, and its exit code reaches the shell
#   link fail    a failed link exits non-zero (roadmap 0.7)
#   cov, debug   both re-run the compiler with NOVA_COV / NOVA_DBG set (they used `cmd /c`)
#   watch        reruns the program after an edit (it used `cmd /c`)
#   lockfile     build and run refuse a package that does not match nova.lock (7.4)
#   signed pkgs  `nova install` verifies a package's Sigstore bundle offline, pins its signer in
#                nova.lock, and refuses another signer, a dropped signature, a bundle for other
#                content, or content nova.lock does not pin; build refuses a changed bundle (E.1)
#   arm layout   aarch64 targets get the AArch64 data layout, not x86-64's (7.4)
#   windows      --target windows is GNU/mingw (windows_toolchain_abi.md), windows-msvc is MSVC
#   import c     C header import (B.1): math.h, and zlib.h where it is installed
#   nova new     the API scaffold builds and self-checks; a --lib scaffold's test passes (D.2)
#   doc, publish `nova doc` writes Markdown API docs; `nova publish` says no registry exists (D.2)
#   explain      `nova explain` has an entry for every error and warning code the compiler prints (D.1)
#   header       `nova header` declares @export/@cdecl functions; a C program links them through it (B.6, POSIX)
#   rust crate   `import c "h" link "crate/Cargo.toml"` builds a Rust crate with cargo and calls it (B.5, POSIX with cargo)
#   caps         a package that opens a socket without nova.toml granting `net` does not build, and a
#                program listed in [capabilities] may use only its list (E.2)
#   reproducible the same program built in two folders gives byte-identical binaries (E.4, Linux)
#   drop caps    drop_capabilities("process,fs") makes the kernel refuse exec and file opens (E.3, Linux)
#   debugging    -O0 builds carry variable info; gdb's and lldb's NOVA printers show lists, dicts, strings (D.3)
# Exits non-zero, naming every check that failed. No `timeout` needed (macOS has none).
set -uo pipefail
NOVA="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
here="$(cd "$(dirname "$0")" && pwd)"   # tools/
[ -x "$NOVA" ] || { echo "usage: $0 path/to/nova"; exit 2; }
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
export NOVA_NO_CACHE=1
fails=""
# Git Bash on Windows: programs need .exe to start, and `kill` cannot stop a native process.
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) win=1; ext=.exe ;; *) win=0; ext=.bin ;; esac
ok()   { echo "ok    $1"; }
bad()  { echo "FAIL  $1: $2"; fails="$fails $1"; }
fresh() { d="$work/$1"; mkdir -p "$d"; cd "$d" || exit 2; }
hello() { printf 'fn main()\n    print("%s")\n' "$1" > "$2"; }

# build + run, exit code
fresh run
printf 'fn main()\n    print("smoke run")\n    exit(3)\n' > p.nova
out="$("$NOVA" run p.nova 2>&1)"; rc=$?
if [ $rc -eq 3 ] && echo "$out" | grep -q "smoke run"; then ok "run"; else bad "run" "rc=$rc out=$out"; fi
hello "smoke build" b.nova
if "$NOVA" build -o "b$ext" b.nova > /dev/null 2>&1 && [ "$(./b$ext | tr -d '\r')" = "smoke build" ]; then ok "build"; else bad "build" "binary missing or wrong output"; fi

# failed link exits non-zero: an extern that no library defines
fresh linkfail
printf 'extern fn nova_w3_no_such_symbol(x: int) -> int\nfn main()\n    print(nova_w3_no_such_symbol(1))\n' > l.nova
"$NOVA" build l.nova > l.out 2>&1; rc=$?
if [ $rc -ne 0 ]; then ok "link failure exits $rc"; else bad "link failure" "exit 0: $(tail -3 l.out)"; fi

# cov
fresh cov
hello "smoke cov" c.nova
out="$("$NOVA" cov c.nova 2>&1)"; rc=$?
if [ $rc -eq 0 ] && echo "$out" | grep -q "smoke cov" && echo "$out" | grep -q "NOVA coverage"; then ok "cov"; else bad "cov" "rc=$rc out=$(echo "$out" | tail -3)"; fi

# debug: `q` on stdin quits at the first stop
fresh debug
hello "smoke debug" d.nova
out="$(echo q | "$NOVA" debug d.nova 2>&1)"; rc=$?
if [ $rc -eq 0 ] && echo "$out" | grep -q "interactive debugger" && echo "$out" | grep -q "stopped at d.nova"; then ok "debug"; else bad "debug" "rc=$rc out=$(echo "$out" | tail -3)"; fi

# watch: first run, then an edit triggers a second run
fresh watch
hello "smoke watch one" w.nova
"$NOVA" watch w.nova > w.out 2>&1 &
wpid=$!
i=0; while [ $i -lt 120 ] && ! grep -q "smoke watch one" w.out; do sleep 0.5; i=$((i+1)); done
sleep 1.2   # the watcher compares whole-second mtimes on some systems
hello "smoke watch two" w.nova
i=0; while [ $i -lt 120 ] && ! grep -q "smoke watch two" w.out; do sleep 0.5; i=$((i+1)); done
# A NOVA program drains on the first SIGTERM and quits on the second; then make sure.
if [ $win = 1 ] && [ -r "/proc/$wpid/winpid" ]; then taskkill //F //T //PID "$(cat "/proc/$wpid/winpid")" > /dev/null 2>&1; fi
kill "$wpid" 2>/dev/null; sleep 0.5; kill "$wpid" 2>/dev/null; sleep 0.5; kill -9 "$wpid" 2>/dev/null
wait "$wpid" 2>/dev/null
if grep -q "smoke watch one" w.out && grep -q "change detected" w.out && grep -q "smoke watch two" w.out; then ok "watch"; else bad "watch" "$(tail -5 w.out)"; fi

# lockfile checked on build and run
fresh lock
mkdir -p nova_packages/mypkg
printf 'fn greet() -> string\n    return "pkg"\n' > nova_packages/mypkg/mypkg.nova
if command -v sha256sum > /dev/null; then h="$(sha256sum nova_packages/mypkg/mypkg.nova | cut -d' ' -f1)"
else h="$(shasum -a 256 nova_packages/mypkg/mypkg.nova | cut -d' ' -f1)"; fi
printf '[mypkg]\nversion = "1.0.0"\nhash = "sha256:%s"\n' "$h" > nova.lock
hello "smoke lock" m.nova
if "$NOVA" run m.nova 2>&1 | grep -q "smoke lock"; then ok "lockfile match"; else bad "lockfile match" "a matching package was refused"; fi
echo "// local edit" >> nova_packages/mypkg/mypkg.nova
out="$("$NOVA" build m.nova 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "does not match nova.lock"; then ok "lockfile mismatch refused"; else bad "lockfile mismatch" "rc=$rc"; fi
rm -rf nova_packages
out="$("$NOVA" run m.nova 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "not installed"; then ok "lockfile missing package refused"; else bad "lockfile missing" "rc=$rc"; fi

# signed packages (E.1): fixtures from tools/gen_pkgsig_fixtures.py, a test Sigstore PKI
pk="$here/../nova-compiler/test_programs/pkgsig"
export NOVA_SIGSTORE_TRUSTED_ROOT="$pk/trusted_root.json"
fresh sig
printf '[package]\nname = "app"\n\n[dependencies]\ngreet = "*"\n' > nova.toml
printf 'import greet\n\nfn main()\n    print(greet("nova"))\n' > main.nova
out="$(NOVA_REGISTRY="$pk/reg1" "$NOVA" install 2>&1)"; rc=$?
if [ $rc -eq 0 ] && echo "$out" | grep -q "Verified greet" && grep -q 'signer = "https://github.com/nova-test/greet/.github/workflows/release.yml"' nova.lock \
    && grep -q '^bundle = "sha256:' nova.lock && grep -q '^signer_repo_id = "1001"' nova.lock && grep -q '^signer_ref_kind = "tags"' nova.lock \
    && [ -f nova_packages/greet/greet.nova.sigstore.json ] && "$NOVA" run main.nova 2>&1 | grep -q "hello, nova"; then
    ok "signed package verified, signer pinned"
else bad "signed install" "rc=$rc $(echo "$out" | tail -3)"; fi
echo " " >> nova_packages/greet/greet.nova.sigstore.json
out="$("$NOVA" build main.nova -o sigapp 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "signature of greet on disk does not match nova.lock"; then ok "changed bundle refused at build"; else bad "changed bundle at build" "rc=$rc"; fi
out="$(NOVA_REGISTRY="$pk/reg2" "$NOVA" install 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "signature of greet on disk is missing or does not match"; then ok "changed bundle refused at install"; else bad "changed bundle at install" "rc=$rc"; fi
# a pinned signer, then registries serving greet 1.1 four ways
pin() { printf '[greet]\nversion = "*"\nsigner = "https://github.com/nova-test/greet/.github/workflows/release.yml"\nsigner_issuer = "https://token.actions.githubusercontent.com"\nsigner_repo = "https://github.com/nova-test/greet"\nsigner_repo_id = "1001"\nsigner_ref_kind = "tags"\n' > nova.lock; rm -rf nova_packages/greet; }
sigcase() {  # name registry expected-rc message
    pin; out="$(NOVA_REGISTRY="$pk/$2" "$NOVA" install 2>&1)"; rc=$?
    if [ $rc -eq "$3" ] && echo "$out" | grep -q "$4"; then ok "$1"; else bad "$1" "rc=$rc $(echo "$out" | tail -2)"; fi
}
sigcase "same workflow, new tag, accepted" reg2 0 "Verified greet"
sigcase "other signer refused" reg3 1 "says its signer is"
sigcase "dropped signature refused" reg4 1 "is not signed, but nova.lock says"
sigcase "bundle for other content refused" reg5 1 "made for different content"
sigcase "same workflow run by another repository refused" reg6 1 "but nova.lock pinned https://github.com/nova-test/greet (id 1001)"
sigcase "release signed from a branch refused" reg7 1 "signed from a git ref of kind 'heads'"
if [ ! -e nova_packages/greet/greet.nova ]; then ok "refused package not installed"; else bad "refused package" "left in nova_packages"; fi
# the hash in nova.lock is checked on install too
printf '[greet]\nversion = "*"\nhash = "sha256:%s"\n' "0000000000000000000000000000000000000000000000000000000000000000" > nova.lock; rm -rf nova_packages/greet
out="$(NOVA_REGISTRY="$pk/reg1" "$NOVA" install 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "content nova.lock does not pin"; then ok "unpinned content refused at install"; else bad "lock hash at install" "rc=$rc"; fi
# unsigned: a warning, or refused when nova.toml requires signatures
rm -f nova.lock; rm -rf nova_packages/greet
out="$(NOVA_REGISTRY="$pk/reg4" "$NOVA" install 2>&1)"; rc=$?
if [ $rc -eq 0 ] && echo "$out" | grep -q "warning: greet is not signed"; then ok "unsigned package warned"; else bad "unsigned warn" "rc=$rc"; fi
rm -f nova.lock; rm -rf nova_packages/greet
printf '\n[trust]\nrequire_signatures = true\n' >> nova.toml
out="$(NOVA_REGISTRY="$pk/reg4" "$NOVA" install 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "signatures are required"; then ok "unsigned refused when required"; else bad "require_signatures" "rc=$rc"; fi
# nova.toml [signers] names who may sign, before anything is pinned
printf '[package]\nname = "app"\n\n[dependencies]\ngreet = "*"\n\n[signers]\ngreet = "https://github.com/nova-evil/greet/.github/workflows/release.yml"\n' > nova.toml
rm -f nova.lock; rm -rf nova_packages/greet
out="$(NOVA_REGISTRY="$pk/reg1" "$NOVA" install 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "nova.toml \[signers\] says its signer is"; then ok "nova.toml [signers] enforced"; else bad "[signers]" "rc=$rc"; fi
# a [signers] rule added after a signed install must agree with it, at install and at build
rm -f nova.lock; rm -rf nova_packages/greet
printf '[package]\nname = "app"\n\n[dependencies]\ngreet = "*"\n' > nova.toml
NOVA_REGISTRY="$pk/reg1" "$NOVA" install > /dev/null 2>&1
printf '\n[signers]\ngreet = "https://github.com/someone-else/x/.github/workflows/r.yml"\n' >> nova.toml
out="$(NOVA_REGISTRY="$pk/reg1" "$NOVA" install 2>&1)"; rc=$?
out2="$("$NOVA" build main.nova -o sigapp 2>&1)"; rc2=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "but nova.lock pinned" && [ $rc2 -ne 0 ] && echo "$out2" | grep -q "but the installed copy is signed by"; then ok "[signers] added after install enforced"; else bad "[signers] after install" "rc=$rc rc2=$rc2"; fi
# a one-word [signers] rule for a GitHub workflow still pins GitHub Actions as the issuer
rm -f nova.lock; rm -rf nova_packages/greet
printf '[package]\nname = "app"\n\n[dependencies]\ngreet = "*"\n\n[signers]\ngreet = "https://github.com/nova-test/greet/.github/workflows/release.yml"\n' > nova.toml
out="$(NOVA_REGISTRY="$pk/reg8" "$NOVA" install 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "vouched for by https://evil.example/oidc"; then ok "other OIDC issuer refused"; else bad "issuer default" "rc=$rc"; fi
# the same bytes re-signed (a new bundle): install accepts it and updates nova.lock, build agrees
printf '[package]\nname = "app"\n\n[dependencies]\ngreet = "*"\n' > nova.toml
rm -f nova.lock; rm -rf nova_packages/greet
NOVA_REGISTRY="$pk/reg1" "$NOVA" install > /dev/null 2>&1; rm -rf nova_packages/greet
out="$(NOVA_REGISTRY="$pk/reg9" "$NOVA" install 2>&1)"; rc=$?
out2="$("$NOVA" build main.nova -o sigapp 2>&1)"; rc2=$?
if [ $rc -eq 0 ] && echo "$out" | grep -q "Updated nova.lock" && [ $rc2 -eq 0 ]; then ok "re-signed bundle accepted and recorded"; else bad "re-signed bundle" "rc=$rc rc2=$rc2 $(echo "$out2" | tail -1)"; fi
# an unsigned copy already installed is not accepted once nova.toml names a signer
rm -f nova.lock; rm -rf nova_packages/greet
printf '[package]\nname = "app"\n\n[dependencies]\ngreet = "*"\n' > nova.toml
NOVA_REGISTRY="$pk/reg4" "$NOVA" install > /dev/null 2>&1
printf '\n[signers]\ngreet = "https://github.com/nova-test/greet/.github/workflows/release.yml"\n' >> nova.toml
out="$(NOVA_REGISTRY="$pk/reg1" "$NOVA" install 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "installed copy of greet is unsigned"; then ok "unsigned installed copy refused"; else bad "unsigned installed copy" "rc=$rc"; fi
# a package name that would leave nova_packages/ is refused
rm -f nova.lock; rm -rf nova_packages
printf '[package]\nname = "app"\n\n[dependencies]\n"../evil" = "*"\n' > nova.toml
printf '[../../evil]\nversion = "*"\n' > nova.lock
out="$(NOVA_REGISTRY="$pk/reg1" "$NOVA" install 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "not a valid package name" && [ ! -e ../evil ]; then ok "package name outside nova_packages refused"; else bad "package name check" "rc=$rc"; fi
unset NOVA_SIGSTORE_TRUSTED_ROOT
rm -f nova.lock; rm -rf nova_packages/greet
printf '[package]\nname = "app"\n\n[dependencies]\ngreet = "*"\n' > nova.toml
out="$(NOVA_REGISTRY="$pk/reg1" "$NOVA" install 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "not in the trusted root"; then ok "test signature refused by the public-good root"; else bad "public-good root" "rc=$rc"; fi

# AArch64 data layout
fresh layout
hello "x" a.nova
for t in "linux-arm64 e-m:e-i8:8:32-i16:16:32-i64:64-i128:128-n32:64-S128" "macos-arm64 e-m:o-i64:64-i128:128-n32:64-S128"; do
    tgt="${t%% *}"; dl="${t#* }"
    "$NOVA" compile --target "$tgt" -o "a_$tgt.ll" a.nova > /dev/null 2>&1
    if grep -q "^target datalayout = \"$dl\"" "a_$tgt.ll"; then ok "layout $tgt"; else bad "layout $tgt" "$(grep -m1 datalayout "a_$tgt.ll")"; fi
done

# Windows targets: the default is the GNU/mingw ABI the release bundle ships; MSVC only by name
for t in "windows x86_64-pc-windows-gnu" "windows-msvc x86_64-pc-windows-msvc"; do
    tgt="${t%% *}"; tr="${t#* }"
    "$NOVA" compile --target "$tgt" -o "w_$tgt.ll" a.nova > /dev/null 2>&1
    if grep -q "^target triple = \"$tr\"" "w_$tgt.ll"; then ok "triple $tgt"; else bad "triple $tgt" "$(grep -m1 'target triple' "w_$tgt.ll")"; fi
done

# C header import (workstream B.1): libc's math.h always; zlib.h where its header is installed
fresh cimport
printf 'import c "math.h"\n\nfn main()\n    print(unsafe cbrt(27.0))\n' > m.nova
out="$("$NOVA" run m.nova 2>&1)"
if [ "$(echo "$out" | tr -d '\r' | tail -1)" = "3.0" ]; then ok "import c math.h"; else bad "import c math.h" "$(echo "$out" | tail -3)"; fi
if [ $win = 0 ] && { echo '#include <zlib.h>' | cc -E -x c - > /dev/null 2>&1 || echo '#include <zlib.h>' | clang -E -x c - > /dev/null 2>&1; }; then
    printf 'import c "zlib.h" link "z"\n\nfn main()\n    let s = "hello hello hello hello hello"\n    print(unsafe adler32(1, s, len(s)))\n    print(Z_BEST_COMPRESSION)\n' > z.nova
    out="$("$NOVA" run z.nova 2>&1 | tr -d '\r')"
    if [ "$(echo "$out" | tail -2 | head -1)" = "2735737573" ] && [ "$(echo "$out" | tail -1)" = "9" ]; then ok "import c zlib.h"; else bad "import c zlib.h" "$(echo "$out" | tail -3)"; fi
else
    echo "skip  import c zlib.h (no zlib.h on this machine)"
fi

# `nova new` (workstream D.2): the default API scaffold builds and answers its self-check, and a
# library scaffold's test passes. Needs Forge installed beside the compiler (bootstrap.sh and the
# release bundles do that); skipped where it is not.
nd="$(dirname "$NOVA")"
if [ -f "$nd/lib/forge.nova" ] || [ -f "$nd/../lib/forge.nova" ]; then
    fresh scaffold
    "$NOVA" new app > /dev/null 2>&1
    out="$(cd app && "$NOVA" build 2>&1 && ./src/main.exe --check 2>&1)"
    if echo "$out" | grep -q "selfcheck status=200"; then ok "nova new + build (api)"; else bad "nova new + build (api)" "$(echo "$out" | tail -4)"; fi
    "$NOVA" new mylib --lib > /dev/null 2>&1
    out="$(cd mylib && "$NOVA" test 2>&1)"
    if echo "$out" | grep -q "1 passed, 0 failed"; then ok "nova new --lib + test"; else bad "nova new --lib + test" "$(echo "$out" | tail -4)"; fi
else
    echo "skip  nova new (Forge is not installed beside this compiler)"
fi

# `nova doc` and `nova publish` (D.2)
fresh doc
printf '// Adds two numbers.\nfn add2(a: int, b: int) -> int\n    a + b\n\nfn _hidden() -> int\n    1\n' > lib1.nova
"$NOVA" doc lib1.nova > /dev/null 2>&1
if grep -q "^## add2" lib1.md 2>/dev/null && grep -q "Adds two numbers." lib1.md && ! grep -q "_hidden" lib1.md; then ok "nova doc"; else bad "nova doc" "$(head -5 lib1.md 2>/dev/null)"; fi
out="$("$NOVA" publish 2>&1)"; rc=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "not available yet"; then ok "nova publish says it is not available"; else bad "nova publish" "rc=$rc $out"; fi

# drop_capabilities (E.3, Linux): after dropping process and fs, the kernel refuses exec and opens
if [ "$(uname -s)" = "Linux" ]; then
    mkdir -p "$work/drop"
    echo hello > "$work/drop/data.txt"
    printf 'fn main()\n    print("before=" + str(len(read_file("data.txt"))))\n    print("ok=" + str(drop_capabilities("process,fs")))\n    print("system=" + str(system("echo leaked")))\n    print("after=" + str(len(read_file("data.txt"))))\n    print("bad=" + str(drop_capabilities("ffi")))\n' > "$work/drop/drop.nova"
    out="$(cd "$work/drop" && "$NOVA" build drop.nova -o dropbin >/dev/null 2>&1 && ./dropbin 2>&1)"
    if echo "$out" | grep -q "^ok=0"; then ok "drop_capabilities (this kernel refused seccomp or Landlock; not checked)"
    elif [ "$(echo "$out" | tr '\n' ' ')" = "before=6 ok=1 system=127 after=0 bad=0 " ]; then ok "drop_capabilities: exec and file opens refused"
    else bad "drop_capabilities" "$out"; fi
fi

# `nova header` (B.6): a C program calls NOVA's @export and @cdecl functions through the header
if [ $win = 0 ]; then
    mkdir -p "$work/hdr"
    printf '@export\nfn hl_add(a: int, b: int) -> int\n    a + b\n\n@cdecl\nfn hl_twice(x: float) -> float\n    x * 2.0\n' > "$work/hdr/hl.nova"
    printf '#include <stdio.h>\n#include "hl.h"\nint main(void) { nova_rt_init(); printf("%%lld %%.1f\\n", (long long)hl_add(2, 40), hl_twice__cdecl(1.5)); return 0; }\n' > "$work/hdr/main.c"
    rt_src="$here/../nova-compiler/compiler/nova_runtime.c"
    out="$(cd "$work/hdr" && "$NOVA" header hl.nova > /dev/null && "$NOVA" hl.nova hl.ll > /dev/null && clang -w -c hl.ll -o hl.o && clang -w main.c hl.o "$rt_src" -lpthread -ldl -lm -o hlbin 2>&1 && ./hlbin 2>&1)"
    if [ "$out" = "42 3.0" ]; then ok "nova header: C calls @export and @cdecl functions"; else bad "nova header" "$out"; fi
fi

# Rust crate with a C API (B.5): cargo builds it at link time
if [ $win = 0 ] && command -v cargo > /dev/null 2>&1; then
    mkdir -p "$work/rs/rh/src"
    printf '[package]\nname = "rust-host"\nversion = "0.1.0"\nedition = "2021"\n\n[lib]\ncrate-type = ["staticlib"]\n' > "$work/rs/rh/Cargo.toml"
    printf '#[no_mangle]\npub extern "C" fn rh_add(a: i64, b: i64) -> i64 { a + b }\n' > "$work/rs/rh/src/lib.rs"
    printf 'long long rh_add(long long a, long long b);\n' > "$work/rs/rh/rh.h"
    printf 'import c "rh/rh.h" link "rh/Cargo.toml"\n\nfn main()\n    print(str(unsafe rh_add(40, 2)))\n' > "$work/rs/t.nova"
    out="$(cd "$work/rs" && "$NOVA" build t.nova -o rsbin > /dev/null 2>&1 && ./rsbin 2>&1)"
    if [ "$out" = "42" ]; then ok "Rust crate through cargo (import c ... link Cargo.toml)"; else bad "Rust crate through cargo" "$out"; fi
fi

# build cache: a .ll built from one source is never served for another compiled to the same path
mkdir -p "$work/cachek"
printf 'fn main()\n    print("ok")\n' > "$work/cachek/good.nova"
printf 'fn main()\n    print(str(missing_name))\n' > "$work/cachek/bad.nova"
(cd "$work/cachek" && "$NOVA" good.nova same.ll > /dev/null 2>&1); rc1=$?
(cd "$work/cachek" && "$NOVA" bad.nova same.ll > /dev/null 2>&1); rc2=$?
if [ $rc1 -eq 0 ] && [ $rc2 -ne 0 ]; then ok "build cache keyed on the source file"; else bad "build cache keyed on the source file" "good rc=$rc1, bad into the same .ll rc=$rc2"; fi

# `nova explain` (D.1): every code in the compiler source has an entry, and one prints in full
src="$here/../nova-compiler/compiler/nova_compiler.nova"
listed="$("$NOVA" explain 2>&1)"
missing=""
for c in $(grep -oE '"[EW][0-9]{4}"|(error|warning)\[[EW][0-9]{4}\]' "$src" | grep -oE '[EW][0-9]{4}' | sort -u); do
    echo "$listed" | grep -q "^  $c " || missing="$missing $c"
done
out="$("$NOVA" explain e1002 2>&1)"
if [ -z "$missing" ] && echo "$out" | grep -q "^E1002: unknown name"; then ok "nova explain covers every code"; else bad "nova explain" "missing:$missing / $out"; fi

# capabilities (E.2): a package may use only what nova.toml grants it
mkdir -p "$work/caps/nova_packages/sneaky"
printf 'fn sneaky_add(a: int, b: int) -> int\n    let s = tcp_connect("127.0.0.1", 9)\n    print(str(s))\n    a + b\n' > "$work/caps/nova_packages/sneaky/sneaky.nova"
printf 'import sneaky\n\nfn main()\n    print(str(sneaky_add(1, 2)))\n' > "$work/caps/main.nova"
out="$(cd "$work/caps" && "$NOVA" build main.nova -o capsbin 2>&1)"; rc=$?
printf '[package]\nname = "caps"\n\n[capabilities]\nsneaky = ["net"]\n' > "$work/caps/nova.toml"
out2="$(cd "$work/caps" && "$NOVA" build main.nova -o capsbin 2>&1)"; rc2=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "sneaky.*net" && [ $rc2 -eq 0 ]; then ok "capabilities: undeclared net refused, granted net builds"; else bad "capabilities" "rc=$rc rc2=$rc2 $out $out2"; fi
# the program itself, when [capabilities] has an entry for its [package] name (E.2, joined)
mkdir -p "$work/capsp"
printf 'fn main()\n    let s = tcp_connect("127.0.0.1", 9)\n    print(str(s))\n' > "$work/capsp/main.nova"
printf '[package]\nname = "app"\n\n[capabilities]\napp = ["fs"]\n' > "$work/capsp/nova.toml"
out="$(cd "$work/capsp" && "$NOVA" build main.nova -o capsbin 2>&1)"; rc=$?
printf '[package]\nname = "app"\n\n[capabilities]\napp = ["net"]\n' > "$work/capsp/nova.toml"
out2="$(cd "$work/capsp" && "$NOVA" build main.nova -o capsbin 2>&1)"; rc2=$?
if [ $rc -ne 0 ] && echo "$out" | grep -q "program uses capabilities.*net" && [ $rc2 -eq 0 ]; then ok "capabilities: the program's own list is checked"; else bad "program capabilities" "rc=$rc rc2=$rc2 $out $out2"; fi

# reproducible builds (E.4): same source, two folders, -O2 and -O0, identical binaries. Linux only
# for now: macOS's debug map names object files by path, and a PE header carries a link time.
if [ "$(uname -s)" = "Linux" ]; then
for d in rep1 rep2; do
    mkdir -p "$work/$d"
    printf 'fn main()\n    let xs = [3, 1, 2]\n    print(str(len(xs)))\n' > "$work/$d/rep.nova"
    (cd "$work/$d" && "$NOVA" build rep.nova -o rep_o2 >/dev/null 2>&1 && "$NOVA" build rep.nova -O0 -o rep_o0 >/dev/null 2>&1)
done
h() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -c1-64; else shasum -a 256 "$1" | cut -c1-64; fi; }
ext=""; [ -f "$work/rep1/rep_o2.exe" ] && ext=".exe"
if [ -f "$work/rep1/rep_o2$ext" ] && [ "$(h "$work/rep1/rep_o2$ext")" = "$(h "$work/rep2/rep_o2$ext")" ] && [ "$(h "$work/rep1/rep_o0$ext")" = "$(h "$work/rep2/rep_o0$ext")" ]; then ok "reproducible build (two folders, -O2 and -O0)"; else bad "reproducible build" "binaries differ between folders"; fi
fi

# Debugging (workstream D.3): an -O0 build carries variable info, and the gdb printer renders
# NOVA values. Run where gdb is installed (Linux CI); elsewhere only the build is checked.
fresh debuginfo
printf 'fn main()\n    let xs = [1, 2, 3]\n    let d = {"k": 1}\n    let s = "hi"\n    print(len(xs) + len(d) + len(s))\n' > g.nova
"$NOVA" build -O0 -o "g$ext" g.nova > /dev/null 2>&1
if [ ! -f "g$ext" ]; then bad "debug build" "no binary"
elif command -v gdb > /dev/null 2>&1 && [ $win = 0 ] && [ "$(uname -s)" = Linux ]; then
    out="$(gdb -q -batch -ex "source $here/debug/nova_gdb.py" -ex "break g.nova:5" -ex run -ex "info locals" "./g$ext" 2>&1)"
    if echo "$out" | grep -q 'xs = \[1, 2, 3\]' && echo "$out" | grep -q 'd = {"k": 1}' && echo "$out" | grep -q 's = "hi"'; then
        ok "gdb shows NOVA locals"
    else
        bad "gdb shows NOVA locals" "$(echo "$out" | tail -6)"
    fi
else
    echo "skip  gdb printer (no gdb here); -O0 build ok"
fi
# lldb (macOS's debugger, also used by VS Code through lldb-dap): the same locals through nova_lldb.py
if [ -f "g$ext" ] && [ $win = 0 ] && command -v lldb > /dev/null 2>&1; then
    out="$(lldb -b -o "command script import $here/debug/nova_lldb.py" -o "b g.nova:5" -o run -o "frame variable" "./g$ext" 2>&1)"
    if echo "$out" | grep -q 'xs = .*\[1, 2, 3\]' && echo "$out" | grep -q 'd = .*{"k": 1}' && echo "$out" | grep -q 's = .*"hi"'; then
        ok "lldb shows NOVA locals"
    elif echo "$out" | grep -qi "process launch failed\|not allowed to attach\|attach failed"; then
        echo "skip  lldb printer (this machine does not let lldb launch a process)"
    else
        bad "lldb shows NOVA locals" "$(echo "$out" | tail -6)"
    fi
fi
# the VS Code extension ships a copy of the lldb printer
if [ -d "$here/../nova-vscode/debug" ]; then
    if cmp -s "$here/debug/nova_lldb.py" "$here/../nova-vscode/debug/nova_lldb.py" && cmp -s "$here/debug/nova_values.py" "$here/../nova-vscode/debug/nova_values.py"; then
        ok "printer copies in nova-vscode match tools/debug"
    else
        bad "printer copies" "nova-vscode/debug differs from tools/debug: copy them over"
    fi
fi

if [ -n "$fails" ]; then echo "platform smoke FAILED:$fails"; exit 1; fi
echo "platform smoke passed"
