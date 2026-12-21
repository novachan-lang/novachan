#!/usr/bin/env bash
# Package one self-contained NOVA release archive for one platform.
#
#   package_release.sh <os> <arch> <nova-binary> <toolchain-archive> <out-archive>
#
#   <os>                 linux | macos | windows
#   <arch>               x64 | arm64
#   <nova-binary>        the built compiler (nova, or nova.exe on Windows)
#   <toolchain-archive>  an official LLVM release (LLVM-<ver>-<OS>-<arch>.tar.xz) for linux/macos,
#                        or an llvm-mingw release (.zip) for windows
#   <out-archive>        the .tar.xz (linux/macos) or .zip (windows) to write
#
# Called by .github/workflows/release.yml. Runs under bash on Linux, macOS (bash 3.2, BSD tools)
# and Git Bash on Windows.
#
# The archive holds one folder, nova-<os>-<arch>/, laid out so the compiler finds everything
# relative to its own executable, with no NOVA_HOME and no system clang (see nova_compiler.nova):
#
#   bin/nova[.exe]                  the compiler
#   compiler/nova_runtime.c         nova_find_runtime(): <exe_dir>/../compiler/nova_runtime.c
#   compiler/sqlite3.c              nova_link(): compiled next to the runtime on first sqlite use
#   lib/*.nova                      resolve_module_file(): <exe_dir>/../lib/<name>.nova
#                                   (nova-compiler/lib plus forge/ and prism/ flattened, as CI does)
#   std/**/*.nova                   resolve_module_file(): <exe_dir>/../std/<cat>/<name>.nova
#   toolchains/clang/bin/clang      nova_find_clang(): <exe_dir>/../toolchains/clang/bin/clang
#   toolchains/clang/lib/clang/<v>/ clang's resource dir (headers, compiler-rt builtins)
#   VERSION                         nova_find_version(), only when NOVA_RELEASE_VERSION is set
#   LICENSE, NOTICE, README.txt
#
# Compression: the archives are meant to stay under 100 MB (a static host rejects bigger files),
# which is why linux/macos use xz -9 rather than gzip.
#
# Environment:
#   NOVA_RELEASE_VERSION   e.g. v0.2.0 or 0.2.0; written (without the v) to VERSION
#   NOVA_PACKAGE_KEEP_WORK=1  keep the staging directory for inspection
set -euo pipefail

prog="package_release.sh"
die() { echo "$prog: error: $*" >&2; exit 1; }
log() { echo "$prog: $*"; }

usage() {
    echo "usage: $prog <linux|macos|windows> <x64|arm64> <nova-binary> <toolchain-archive> <out-archive>" >&2
    exit 2
}

[ "$#" -eq 5 ] || usage
OS="$1"; ARCH="$2"; NOVA_BIN="$3"; TC_ARCHIVE="$4"; OUT="$5"

case "$OS" in linux|macos|windows) ;; *) die "unknown os '$OS' (expected linux, macos or windows)";; esac
case "$ARCH" in x64|arm64) ;; *) die "unknown arch '$ARCH' (expected x64 or arm64)";; esac

[ -f "$NOVA_BIN" ] || die "nova binary not found (or not a regular file): $NOVA_BIN"
[ -s "$NOVA_BIN" ] || die "nova binary is empty: $NOVA_BIN"
[ -f "$TC_ARCHIVE" ] || die "toolchain archive not found: $TC_ARCHIVE"
[ -s "$TC_ARCHIVE" ] || die "toolchain archive is empty: $TC_ARCHIVE"

case "$OS" in
    windows) EXE=".exe"; OUT_KIND="zip"
             case "$OUT" in *.zip) ;; *) die "windows output must be a .zip: $OUT";; esac ;;
    *)       EXE="";     OUT_KIND="tar.xz"
             case "$OUT" in *.tar.xz) ;; *) die "$OS output must be a .tar.xz: $OUT";; esac ;;
esac
case "$TC_ARCHIVE" in
    *.tar.xz|*.txz) TC_KIND="tar.xz" ;;
    *.zip)          TC_KIND="zip" ;;
    *) die "toolchain archive must be a .tar.xz or .zip: $TC_ARCHIVE" ;;
esac

abspath() { (cd "$(dirname "$1")" && printf '%s/%s\n' "$(pwd)" "$(basename "$1")"); }
# Native Windows tools (7z.exe, powershell.exe) need C:\... paths, not Git Bash's /c/....
winpath() { if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"; else printf '%s\n' "$1"; fi; }
# PowerShell single-quoted literal: double any single quote.
psq() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/''/g")"; }

NOVA_BIN="$(abspath "$NOVA_BIN")"
TC_ARCHIVE="$(abspath "$TC_ARCHIVE")"
mkdir -p "$(dirname "$OUT")"
OUT="$(abspath "$OUT")"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
NC="$(cd "$SCRIPT_DIR/.." && pwd)"      # nova-compiler/
REPO="$(cd "$NC/.." && pwd)"            # repository root

for f in "$NC/compiler/nova_runtime.c" "$NC/compiler/sqlite3.c" "$REPO/LICENSE"; do
    [ -f "$f" ] || die "required file missing: $f"
done
[ -d "$NC/lib" ] || die "required directory missing: $NC/lib"
[ -d "$NC/std" ] || die "required directory missing: $NC/std"

NAME="nova-$OS-$ARCH"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/nova-pkg.XXXXXX")"
cleanup() {
    if [ "${NOVA_PACKAGE_KEEP_WORK:-0}" = "1" ]; then
        log "kept work directory: $WORK"
    else
        rm -rf "$WORK"
    fi
}
trap cleanup EXIT
STAGE="$WORK/$NAME"
mkdir -p "$STAGE/bin" "$STAGE/compiler" "$STAGE/lib" "$STAGE/std" "$STAGE/toolchains"

# -- 1. compiler, runtime, libraries -------------------------------------------------------------
log "staging $NAME"
cp "$NOVA_BIN" "$STAGE/bin/nova$EXE"
chmod 755 "$STAGE/bin/nova$EXE"
cp "$NC/compiler/nova_runtime.c" "$NC/compiler/sqlite3.c" "$STAGE/compiler/"

# copy_nova_tree <src-dir> <dst-dir>: every *.nova under src, keeping relative paths.
copy_nova_tree() {
    (cd "$1" && find . -type f -name '*.nova' -print) | while IFS= read -r rel; do
        rel="${rel#./}"
        mkdir -p "$2/$(dirname "$rel")"
        cp "$1/$rel" "$2/$rel"
    done
}

# lib/: nova-compiler/lib, then forge/*.nova and prism/**/*.nova FLATTENED on top -- the same
# install .github/scripts/posix_full_suite.sh and tools/nova_sweep.py build for CI.
copy_nova_tree "$NC/lib" "$STAGE/lib"
# gdb and lldb printers for NOVA values (workstream D.3): <install>/debug/nova_gdb.py, nova_lldb.py.
mkdir -p "$STAGE/debug"
cp -f "$REPO/tools/debug/"*.py "$STAGE/debug/"
# `nova repl` looks for <install>/lib/repl.nova (compiler_main, cmd == "repl").
cp -f "$NC/test_programs/repl.nova" "$STAGE/lib/repl.nova"
if [ -d "$REPO/forge" ]; then
    find "$REPO/forge" -maxdepth 1 -type f -name '*.nova' -exec cp -f {} "$STAGE/lib/" \;
fi
if [ -d "$REPO/prism" ]; then
    find "$REPO/prism" -type f -name '*.nova' -exec cp -f {} "$STAGE/lib/" \;
fi
# std/: nova-compiler/std, with the repository's std/ merged over it (again as CI does).
copy_nova_tree "$NC/std" "$STAGE/std"
[ -d "$REPO/std" ] && copy_nova_tree "$REPO/std" "$STAGE/std"

n_lib="$(find "$STAGE/lib" -type f -name '*.nova' | wc -l | tr -d ' ')"
n_std="$(find "$STAGE/std" -type f -name '*.nova' | wc -l | tr -d ' ')"
[ "$n_lib" -gt 0 ] || die "no lib/*.nova modules staged"
[ "$n_std" -gt 0 ] || die "no std/**/*.nova modules staged"
log "lib/ modules: $n_lib   std/ modules: $n_std"

if [ -n "${NOVA_RELEASE_VERSION:-}" ]; then
    printf '%s\n' "${NOVA_RELEASE_VERSION#v}" > "$STAGE/VERSION"
    log "VERSION: ${NOVA_RELEASE_VERSION#v}"
fi

cp "$REPO/LICENSE" "$STAGE/LICENSE"
[ -f "$REPO/NOTICE" ] && cp "$REPO/NOTICE" "$STAGE/NOTICE"

# -- 2. toolchain: extract only what linking a C program needs -----------------------------------
TC_EXTRACT="$WORK/tc"
mkdir -p "$TC_EXTRACT"

# Keep-lists, as extended regexes over paths relative to the toolchain root.
#   bin: the clang driver (clang is a symlink to clang-<N> in official releases) and lld with its
#   flavour names. Everything else (lldb, clang-tidy, clangd, static analyzers, mlir, flang, the
#   llvm-* utilities) is dropped.
KEEP_BIN_RE='^bin/(clang|clang\+\+|clang-[0-9]+|lld|ld\.lld|ld64\.lld|wasm-ld)$'
#   the clang resource directory: headers, plus compiler-rt builtins/crt objects/profile runtime.
KEEP_RES_RE='^lib/clang/[0-9][^/]*/include/'
KEEP_RT_RE='^lib/clang/[0-9][^/]*/lib/.*clang_rt\.(builtins|crtbegin|crtend|profile|osx|profile_osx)([-._][^/]*)?\.(a|o|lib)$'
#   shared libraries a driver might be linked against; unreferenced ones are pruned after extraction
KEEP_SO_RE='^lib/lib(LLVM|clang-cpp|lld)[^/]*\.(so(\.[0-9.]+)?|dylib)$'
#   license texts
KEEP_LIC_RE='^((LICENSE|NOTICE|COPYING|README)[^/]*|include/llvm/Support/LICENSE\.TXT)$'

if [ "$TC_KIND" = "tar.xz" ]; then
    log "listing $(basename "$TC_ARCHIVE")"
    tar -tJf "$TC_ARCHIVE" > "$WORK/tc-list.txt" || die "cannot list toolchain archive: $TC_ARCHIVE"
    [ -s "$WORK/tc-list.txt" ] || die "toolchain archive is empty: $TC_ARCHIVE"
    # Top-level folder (whatever it is called), or none when bin/ sits at the archive root.
    first="$(sed -n 's|^\./||; /\//{s|/.*||; p; q;}' "$WORK/tc-list.txt")"
    case "$first" in
        ""|bin|lib|include|share|libexec) PREFIX="" ;;
        *) PREFIX="$first/" ;;
    esac
    # Relative names (prefix and leading ./ stripped), dirs dropped.
    sed -e 's|^\./||' "$WORK/tc-list.txt" | grep -v '/$' | {
        if [ -n "$PREFIX" ]; then sed -n -e "s|^$PREFIX||p"; else cat; fi
    } > "$WORK/tc-rel.txt" || true
    grep -E "$KEEP_BIN_RE|$KEEP_RES_RE|$KEEP_RT_RE|$KEEP_SO_RE|$KEEP_LIC_RE" "$WORK/tc-rel.txt" \
        > "$WORK/tc-keep.txt" || true
    grep -Eq '^bin/clang$' "$WORK/tc-keep.txt" || die "no bin/clang in $(basename "$TC_ARCHIVE") (top-level folder: '${PREFIX:-<none>}')"
    grep -Eq '^lib/clang/[0-9][^/]*/include/' "$WORK/tc-keep.txt" || die "no clang resource headers (lib/clang/<ver>/include) in $(basename "$TC_ARCHIVE")"
    # Members as they are spelled in the archive (with the ./ if the archive used one).
    case "$(head -n 1 "$WORK/tc-list.txt")" in ./*) MPFX="./$PREFIX" ;; *) MPFX="$PREFIX" ;; esac
    sed -e "s|^|$MPFX|" "$WORK/tc-keep.txt" > "$WORK/tc-members.txt"
    log "extracting $(wc -l < "$WORK/tc-members.txt" | tr -d ' ') of $(wc -l < "$WORK/tc-rel.txt" | tr -d ' ') toolchain files"
    tar -xJf "$TC_ARCHIVE" -C "$TC_EXTRACT" -T "$WORK/tc-members.txt" \
        || die "extracting the toolchain failed: $TC_ARCHIVE"
    TC_ROOT="$TC_EXTRACT/${PREFIX%/}"
    [ -n "$PREFIX" ] || TC_ROOT="$TC_EXTRACT"
    # Official releases carry the LLVM license only under include/llvm/Support/; ship it at the
    # toolchain's top instead of a lone header folder.
    if [ -f "$TC_ROOT/include/llvm/Support/LICENSE.TXT" ]; then
        [ -e "$TC_ROOT/LICENSE.TXT" ] || mv "$TC_ROOT/include/llvm/Support/LICENSE.TXT" "$TC_ROOT/LICENSE.TXT"
        rm -rf "$TC_ROOT/include"
    fi
else
    log "extracting $(basename "$TC_ARCHIVE")"
    if command -v unzip >/dev/null 2>&1; then
        unzip -q "$TC_ARCHIVE" -d "$TC_EXTRACT" || die "unzip failed: $TC_ARCHIVE"
    elif command -v 7z >/dev/null 2>&1; then
        7z x -y "-o$(winpath "$TC_EXTRACT")" "$(winpath "$TC_ARCHIVE")" >/dev/null || die "7z failed: $TC_ARCHIVE"
    elif command -v powershell.exe >/dev/null 2>&1; then
        powershell.exe -NoProfile -Command "\$ProgressPreference='SilentlyContinue'; Expand-Archive -LiteralPath $(psq "$(winpath "$TC_ARCHIVE")") -DestinationPath $(psq "$(winpath "$TC_EXTRACT")") -Force" \
            || die "Expand-Archive failed: $TC_ARCHIVE"
    else
        die "no unzip, 7z or powershell.exe to extract $TC_ARCHIVE"
    fi
    # Root = the folder holding bin/clang[.exe], whatever the top-level folder is called.
    TC_ROOT=""
    for cand in "$TC_EXTRACT" "$TC_EXTRACT"/*; do
        if [ -f "$cand/bin/clang.exe" ] || [ -e "$cand/bin/clang" ]; then TC_ROOT="$cand"; break; fi
    done
    [ -n "$TC_ROOT" ] || die "no bin/clang[.exe] at the top of $(basename "$TC_ARCHIVE") or one folder down"

    # llvm-mingw is trimmed by DROPPING what is known to be unneeded rather than keeping a list:
    # its sysroot (headers, CRT, import libraries), target .cfg files and runtime DLLs are spread
    # over several folders, and all of that is what linking needs.
    shopt -s nullglob
    case "$ARCH" in x64) KEEP_TRIPLE="x86_64" ;; arm64) KEEP_TRIPLE="aarch64" ;; esac
    for t in x86_64 i686 aarch64 armv7 arm64ec; do
        [ "$t" = "$KEEP_TRIPLE" ] && continue
        rm -rf "$TC_ROOT/$t-w64-mingw32"
        rm -f "$TC_ROOT/bin/$t-"*
    done
    for pat in 'lldb*' 'liblldb*' 'clang-tidy*' 'clangd*' 'clang-format*' 'git-clang-format*' \
               'clang-query*' 'clang-doc*' 'clang-apply-replacements*' 'clang-include-*' \
               'clang-change-namespace*' 'clang-move*' 'clang-reorder-fields*' 'clang-scan-deps*' \
               'clang-check*' 'clang-refactor*' 'clang-repl*' 'clang-extdef-mapping*' \
               'clang-installapi*' 'clang-linker-wrapper*' 'clang-nvlink-wrapper*' 'clang-offload-*' \
               'clang-sycl-*' 'clang-pseudo*' 'find-all-symbols*' 'modularize*' 'pp-trace*' \
               'run-clang-tidy*' 'scan-build*' 'scan-view*' 'analyze-build*' 'intercept-build*' \
               'c-index-test*' 'diagtool*' 'hmaptool*' 'llvm-*' '*.py' '*.pdb'; do
        for f in "$TC_ROOT/bin/"$pat; do rm -rf "$f"; done
    done
    rm -rf "$TC_ROOT/share" "$TC_ROOT/python" "$TC_ROOT/lib/cmake" "$TC_ROOT/lib/python"* \
           "$TC_ROOT/libexec" "$TC_ROOT/lib/"liblldb*
    # compiler-rt: keep builtins/crt/profile for this arch only (drop sanitizers, other arches).
    for d in "$TC_ROOT"/lib/clang/*/lib/*; do
        [ -d "$d" ] || continue
        for f in "$d"/*; do
            b="$(basename "$f")"
            if printf '%s\n' "lib/clang/0/lib/x/$b" | grep -Eq "$KEEP_RT_RE" \
               && printf '%s\n' "$b" | grep -q "$KEEP_TRIPLE"; then
                continue
            fi
            rm -rf "$f"
        done
    done
    rm -rf "$TC_ROOT"/lib/clang/*/share
    shopt -u nullglob
fi

[ -e "$TC_ROOT/bin/clang$EXE" ] || die "trimmed toolchain has no bin/clang$EXE"
ls "$TC_ROOT"/lib/clang/*/include/stddef.h >/dev/null 2>&1 || die "trimmed toolchain has no lib/clang/<ver>/include/stddef.h"

# Prune shared libraries no kept binary references (official releases link clang/lld statically
# today; this keeps a future libLLVM-linked build working without shipping unused libraries).
if [ "$TC_KIND" = "tar.xz" ] && ls "$TC_ROOT"/lib/lib* >/dev/null 2>&1; then
    deps=""
    have_tool=0
    for b in "$TC_ROOT"/bin/*; do
        [ -f "$b" ] && [ ! -L "$b" ] || continue
        if command -v readelf >/dev/null 2>&1 && [ "$OS" = "linux" ]; then
            have_tool=1
            deps="$deps $( { readelf -d "$b" 2>/dev/null || true; } | sed -n 's/.*(NEEDED).*\[\(.*\)\].*/\1/p' | tr '\n' ' ')"
        elif command -v otool >/dev/null 2>&1 && [ "$OS" = "macos" ]; then
            have_tool=1
            deps="$deps $( { otool -L "$b" 2>/dev/null || true; } | sed -n 's|^[[:space:]]*@[a-z_]*path/\([^ ]*\) .*|\1|p' | tr '\n' ' ')"
        fi
    done
    if [ "$have_tool" = "1" ]; then
        for l in "$TC_ROOT"/lib/lib*; do
            [ -e "$l" ] || [ -L "$l" ] || continue
            base="$(basename "$l")"
            keep=0
            for d in $deps; do
                # libLLVM.so.22.1 is needed -> keep it and the file its symlink chain ends at.
                case "$base" in "$d"|"$d".*) keep=1 ;; esac
                case "$d" in "$base"|"$base".*) keep=1 ;; esac
            done
            if [ "$keep" = "0" ]; then rm -f "$l"; else log "keeping shared library lib/$base"; fi
        done
    else
        log "warning: no readelf/otool to check library dependencies; keeping lib/lib*"
    fi
fi

# Point the driver at the bundled linker and runtime so linking needs no system ld or GCC.
if [ "$OS" != "windows" ]; then
    if [ "$OS" = "linux" ]; then
        [ -e "$TC_ROOT/bin/ld.lld" ] || die "trimmed toolchain has no bin/ld.lld"
    else
        [ -e "$TC_ROOT/bin/ld64.lld" ] || die "trimmed toolchain has no bin/ld64.lld"
    fi
    rtlib=""
    if [ "$OS" = "linux" ] && ls "$TC_ROOT"/lib/clang/*/lib/*/libclang_rt.builtins*.a >/dev/null 2>&1 \
       && ls "$TC_ROOT"/lib/clang/*/lib/*/clang_rt.crtbegin*.o >/dev/null 2>&1; then
        rtlib="--rtlib=compiler-rt"
    fi
    for cfg in clang.cfg clang++.cfg; do
        if [ -e "$TC_ROOT/bin/$cfg" ]; then
            log "warning: toolchain already has bin/$cfg; leaving it unchanged"
            continue
        fi
        {
            echo "# Written by nova-compiler/scripts/package_release.sh for the NOVA bundle."
            if [ "$OS" = "linux" ]; then
                # Linux links with the system ld (binutils). The official lld binary needs
                # libxml2.so.2, which newer distributions (and GitHub's ubuntu-latest) no longer
                # ship: the first release dry run failed exactly there. lld stays in bin/ for
                # those who have it (-fuse-ld=lld).
                echo "# Link with the system ld; the bundled lld needs libxml2.so.2."
            else
                echo "# Link with the bundled lld rather than the system ld."
                echo "-fuse-ld=lld"
            fi
            if [ -n "$rtlib" ] && [ "$cfg" = "clang.cfg" ]; then
                echo "# compiler-rt builtins and crtbegin/crtend ship in lib/clang/, so no GCC install is needed."
                echo "$rtlib"
            fi
        } > "$TC_ROOT/bin/$cfg"
    done
fi

# macOS: upstream clang finds the SDK only through -isysroot or SDKROOT, which Apple's clang
# fills in from xcrun. Wrap the driver so `nova build` works with the Command Line Tools SDK
# and no environment set up.
if [ "$OS" = "macos" ]; then
    real="$(cd "$TC_ROOT/bin" && ls clang-[0-9]* 2>/dev/null | head -n 1)"
    [ -n "$real" ] || die "no bin/clang-<N> driver in the macOS toolchain"
    for drv in clang clang++; do
        [ -e "$TC_ROOT/bin/$drv" ] || [ -L "$TC_ROOT/bin/$drv" ] || continue
        rm -f "$TC_ROOT/bin/$drv"
        mode=""
        [ "$drv" = "clang++" ] && mode=" --driver-mode=g++"
        cat > "$TC_ROOT/bin/$drv" <<EOF
#!/bin/sh
# NOVA bundle: run the bundled $real with the macOS SDK found the way Apple's clang finds it.
if [ -z "\${SDKROOT:-}" ]; then
  if [ -x /usr/bin/xcrun ]; then SDKROOT=\$(/usr/bin/xcrun --show-sdk-path 2>/dev/null) || SDKROOT=; fi
  if [ -z "\$SDKROOT" ] && [ -d /Library/Developer/CommandLineTools/SDKs/MacOSX.sdk ]; then
    SDKROOT=/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk
  fi
  if [ -n "\$SDKROOT" ]; then export SDKROOT; fi
fi
exec "\$(dirname "\$0")/$real"$mode "\$@"
EOF
        chmod 755 "$TC_ROOT/bin/$drv"
    done
fi

# Official Linux releases ship clang and lld with their symbol tables (about 100 MB of the
# 470 MB the two weigh). Strip them when the host strip understands ELF. Not on macOS: stripping
# breaks the ad-hoc code signature arm64 requires, and llvm-mingw's binaries come stripped.
if [ "$OS" = "linux" ] && [ "$(uname -s)" = "Linux" ] && command -v strip >/dev/null 2>&1; then
    for b in "$TC_ROOT"/bin/*; do
        [ -f "$b" ] && [ ! -L "$b" ] || continue
        [ "$(od -An -tx1 -N4 "$b" | tr -d ' \n')" = "7f454c46" ] || continue   # ELF only
        strip "$b" || die "strip failed on $b"
    done
    log "stripped the toolchain binaries"
fi

mv "$TC_ROOT" "$STAGE/toolchains/clang"

# Sanity check the driver when it can run here.
host_os=""
case "$(uname -s)" in Linux) host_os=linux ;; Darwin) host_os=macos ;; MINGW*|MSYS*|CYGWIN*) host_os=windows ;; esac
host_arch=""
case "$(uname -m)" in x86_64|amd64) host_arch=x64 ;; aarch64|arm64) host_arch=arm64 ;; esac
if [ "$host_os" = "$OS" ] && [ "$host_arch" = "$ARCH" ]; then
    clang_ver="$("$STAGE/toolchains/clang/bin/clang$EXE" --version)" \
        || die "the bundled clang does not run: $STAGE/toolchains/clang/bin/clang$EXE"
    log "bundled $(printf '%s\n' "$clang_ver" | sed -n 1p)"
fi

# -- 3. README -----------------------------------------------------------------------------------
{
    echo "NOVA for $OS-$ARCH"
    echo "=================="
    echo
    echo "This folder is a complete NOVA install: the compiler (bin/nova$EXE), its C runtime"
    echo "(compiler/), the standard library (std/, lib/) and a trimmed clang + lld toolchain"
    echo "(toolchains/clang/). The compiler finds all of them relative to its own location, so no"
    echo "environment variables are needed. Put bin/ on your PATH, then:"
    echo
    echo "    nova toolchain status     # should name toolchains/clang inside this folder"
    echo "    nova run hello.nova"
    echo "    nova build hello.nova -o hello$EXE"
    echo
    echo "Overrides: NOVA_HOME (use another NOVA tree), NOVA_CLANG (use another clang),"
    echo "NOVA_RUNTIME (use another nova_runtime.c)."
    echo
    case "$OS" in
        linux)
            echo "Needs from the system: the glibc development files and a linker (on Debian/Ubuntu"
            echo "apt install libc6-dev binutils; on Fedora dnf install glibc-devel binutils), and"
            echo "libstdc++ and zlib, which the bundled clang links against. No system clang or GCC." ;;
        macos)
            echo "Needs from the system: the Xcode Command Line Tools SDK (xcode-select --install),"
            echo "for the macOS headers and libSystem. The bundled clang finds it through xcrun." ;;
        windows)
            echo "Needs nothing else: the toolchain is llvm-mingw with its own mingw-w64 UCRT sysroot." ;;
    esac
    echo
    echo "NOVA is licensed under the Apache License 2.0 (LICENSE, NOTICE). The toolchain under"
    echo "toolchains/clang is LLVM (Apache License 2.0 with LLVM Exceptions)$( [ "$OS" = windows ] && echo " and mingw-w64 (see its license files)" )."
} > "$STAGE/README.txt"

# -- 4. archive ----------------------------------------------------------------------------------
staged_kb="$(du -sk "$STAGE" | cut -f1)"
log "staged size: $((staged_kb / 1024)) MB"
rm -f "$OUT"
if [ "$OUT_KIND" = "tar.xz" ]; then
    export COPYFILE_DISABLE=1   # no macOS ._ AppleDouble files
    # Record files as root-owned rather than as the CI user (GNU tar; bsdtar takes --uid/--gid).
    TAR_OWNER=""
    case "$(tar --version 2>/dev/null || true)" in
        *"GNU tar"*) TAR_OWNER="--owner=0 --group=0 --numeric-owner" ;;
        *bsdtar*)    TAR_OWNER="--uid 0 --gid 0" ;;
    esac
    if command -v xz >/dev/null 2>&1; then
        (cd "$WORK" && tar $TAR_OWNER -cf - "$NAME") | xz -9 -T0 -c > "$OUT"
    else
        (cd "$WORK" && tar $TAR_OWNER -cJf "$OUT" "$NAME")
    fi
else
    if command -v zip >/dev/null 2>&1; then
        (cd "$WORK" && zip -qr -9 "$OUT" "$NAME")
    elif command -v 7z >/dev/null 2>&1; then
        (cd "$WORK" && 7z a -tzip -mx=9 "$(winpath "$OUT")" "$NAME" >/dev/null)
    elif command -v powershell.exe >/dev/null 2>&1; then
        powershell.exe -NoProfile -Command "\$ProgressPreference='SilentlyContinue'; Compress-Archive -LiteralPath $(psq "$(winpath "$STAGE")") -DestinationPath $(psq "$(winpath "$OUT")") -CompressionLevel Optimal -Force"
    else
        die "no zip, 7z or powershell.exe to write $OUT"
    fi
fi
[ -s "$OUT" ] || die "archive was not written: $OUT"

bytes="$(wc -c < "$OUT" | tr -d ' ')"
log "wrote $OUT ($bytes bytes, $(awk -v b="$bytes" 'BEGIN { printf "%.1f", b / 1048576 }') MB)"
