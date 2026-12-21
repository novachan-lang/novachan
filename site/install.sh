#!/bin/sh
# NOVA installer for Linux and macOS.
#
#   curl -fsSL https://novachan.org/install.sh | sh
#
# Downloads the NOVA release archive for this machine from GitHub Releases
# (github.com/novachan-lang/novachan), checks it against the release's checksums.txt, and installs
# it into ~/.nova (bin/nova, its runtime, the standard library and a bundled clang/lld toolchain).
# It changes nothing outside that folder unless NOVA_MODIFY_PATH=1 is set.
#
# Environment:
#   NOVA_VERSION           release tag to install, e.g. v0.2.0 (default: the latest release)
#   NOVA_RELEASE_BASE_URL  folder holding the release assets, instead of GitHub Releases:
#                          an https:// or file:// URL, or a local path
#   NOVA_INSTALL_DIR       where to install (default: $HOME/.nova)
#   NOVA_SKIP_VERIFY=1     install without checking the SHA256 checksum (not recommended)
#   NOVA_MODIFY_PATH=1     add NOVA's bin folder to PATH in your shell's startup file
#
# The whole script is one function called on the last line, so a partly downloaded copy piped
# into sh runs nothing.

nova_install() {
    set -eu

    REPO="novachan-lang/novachan"

    say() { printf 'nova-install: %s\n' "$*"; }
    warn() { printf 'nova-install: warning: %s\n' "$*" >&2; }
    die() { printf 'nova-install: error: %s\n' "$*" >&2; exit 1; }
    has() { command -v "$1" >/dev/null 2>&1; }

    # -- platform --------------------------------------------------------------------------------
    os_raw="$(uname -s)"
    arch_raw="$(uname -m)"
    case "$os_raw" in
        Linux) os=linux ;;
        Darwin) os=macos ;;
        MINGW*|MSYS*|CYGWIN*) die "this is Windows; use install.ps1 instead: irm https://novachan.org/install.ps1 | iex" ;;
        *) die "unsupported operating system: $os_raw (NOVA releases cover Linux and macOS here, Windows via install.ps1)" ;;
    esac
    case "$arch_raw" in
        x86_64|amd64) arch=x64 ;;
        aarch64|arm64) arch=arm64 ;;
        *) die "unsupported CPU architecture: $arch_raw" ;;
    esac
    # An x86_64 shell under Rosetta 2 on Apple Silicon still wants the native arm64 build.
    if [ "$os" = macos ] && [ "$arch" = x64 ] \
       && [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = 1 ]; then
        arch=arm64
    fi
    target="$os-$arch"
    case "$target" in
        linux-x64|macos-arm64) ;;
        *) die "no NOVA release is published for $target yet (available: linux-x64, macos-arm64, windows-x64). You can build from source: https://github.com/$REPO" ;;
    esac
    asset="nova-$target.tar.xz"

    # -- where from, where to --------------------------------------------------------------------
    version="${NOVA_VERSION:-}"
    case "$version" in ""|latest) version="" ;; v*) ;; *) version="v$version" ;; esac
    if [ -n "${NOVA_RELEASE_BASE_URL:-}" ]; then
        base="${NOVA_RELEASE_BASE_URL%/}"
    elif [ -n "$version" ]; then
        base="https://github.com/$REPO/releases/download/$version"
    else
        base="https://github.com/$REPO/releases/latest/download"
    fi

    install_dir="${NOVA_INSTALL_DIR:-${HOME:?HOME is not set; set NOVA_INSTALL_DIR}/.nova}"
    case "$install_dir" in
        /*) ;;
        *) install_dir="$(pwd)/$install_dir" ;;
    esac
    install_dir="${install_dir%/}"
    if [ -z "$install_dir" ] || [ "$install_dir" = "${HOME:+${HOME%/}}" ]; then
        die "refusing to install into '$install_dir/' itself; pick a folder of its own (NOVA_INSTALL_DIR)"
    fi
    # Only ever replace a folder that is empty or holds a NOVA install, never anything else.
    if [ -e "$install_dir" ]; then
        [ -d "$install_dir" ] || die "$install_dir exists and is not a folder"
        if [ ! -f "$install_dir/.nova-install" ] && [ ! -f "$install_dir/bin/nova" ] \
           && [ -n "$(ls -A "$install_dir" 2>/dev/null)" ]; then
            die "$install_dir exists and does not look like a NOVA install; move it away or set NOVA_INSTALL_DIR"
        fi
    fi

    # -- download --------------------------------------------------------------------------------
    tmp="$(mktemp -d 2>/dev/null || mktemp -d -t nova-install)" || die "cannot create a temporary folder"
    stage=""
    old=""
    cleanup() {
        rm -rf "$tmp"
        if [ -n "$stage" ]; then rm -rf "$stage"; fi
    }
    trap cleanup EXIT
    trap 'cleanup; exit 130' INT TERM

    fetch() { # fetch <url> <file>
        case "$1" in
            file://*) cp "${1#file://}" "$2" ;;
            /*) cp "$1" "$2" ;;
            *)
                if has curl; then
                    curl -fsSL --proto '=https' --tlsv1.2 --retry 3 -o "$2" "$1"
                elif has wget; then
                    wget -q --https-only -O "$2" "$1"
                else
                    die "neither curl nor wget is installed"
                fi ;;
        esac
    }

    say "downloading $asset${version:+ ($version)} from $base"
    fetch "$base/$asset" "$tmp/$asset" || die "download failed: $base/$asset"
    [ -s "$tmp/$asset" ] || die "downloaded file is empty: $base/$asset"

    # -- verify ----------------------------------------------------------------------------------
    if [ "${NOVA_SKIP_VERIFY:-0}" = 1 ]; then
        warn "NOVA_SKIP_VERIFY=1: installing WITHOUT checking the SHA256 checksum"
    else
        fetch "$base/checksums.txt" "$tmp/checksums.txt" || die "download failed: $base/checksums.txt"
        expected="$(awk -v f="$asset" '$2 == f || $2 == "*" f { print tolower($1); exit }' "$tmp/checksums.txt")"
        [ -n "$expected" ] || die "checksums.txt has no entry for $asset"
        if has sha256sum; then
            actual="$(sha256sum "$tmp/$asset" | awk '{ print tolower($1) }')"
        elif has shasum; then
            actual="$(shasum -a 256 "$tmp/$asset" | awk '{ print tolower($1) }')"
        else
            die "no sha256sum or shasum to verify the download (set NOVA_SKIP_VERIFY=1 to install unverified)"
        fi
        if [ "$actual" != "$expected" ]; then
            die "checksum mismatch for $asset (expected $expected, got $actual); nothing was installed"
        fi
        say "checksum OK ($actual)"
    fi

    # -- extract next to the destination, then swap it in ----------------------------------------
    parent="$(dirname "$install_dir")"
    mkdir -p "$parent" || die "cannot create $parent"
    stage="$(mktemp -d "$parent/.nova-install.XXXXXX")" || die "cannot create a temporary folder in $parent"
    if has xz; then
        xz -dc "$tmp/$asset" > "$tmp/nova.tar" || die "cannot decompress $asset"
        tar -xf "$tmp/nova.tar" -C "$stage" || die "cannot extract $asset"
        rm -f "$tmp/nova.tar"
    else
        tar -xJf "$tmp/$asset" -C "$stage" \
            || die "cannot extract $asset; install xz (xz-utils) and try again"
    fi
    new="$stage/nova-$target"
    [ -f "$new/bin/nova" ] || die "$asset does not contain nova-$target/bin/nova"
    if ! new_version="$("$new/bin/nova" --version 2>&1)"; then
        die "the downloaded nova does not run on this system: $new_version"
    fi
    printf 'version=%s\nsource=%s/%s\n' "${version:-latest}" "$base" "$asset" > "$new/.nova-install"

    if [ -e "$install_dir" ]; then
        old="$parent/.nova-old.$$"
        rm -rf "$old"
        mv "$install_dir" "$old" || die "cannot move the existing install aside: $install_dir"
        if ! mv "$new" "$install_dir"; then
            mv "$old" "$install_dir" || true
            die "cannot move the new install into place; the previous install was left as it was"
        fi
        rm -rf "$old"
        say "replaced the previous install in $install_dir"
    else
        mv "$new" "$install_dir" || die "cannot move the new install into $install_dir"
    fi
    say "installed $new_version into $install_dir"

    # -- what this system still needs ------------------------------------------------------------
    if [ "$os" = linux ] && [ ! -f /usr/include/stdio.h ]; then
        warn "no C library headers found (/usr/include/stdio.h). Install them before building:"
        warn "  Debian/Ubuntu: sudo apt install libc6-dev    Fedora: sudo dnf install glibc-devel"
    fi
    if [ "$os" = macos ] && ! /usr/bin/xcrun --show-sdk-path >/dev/null 2>&1; then
        warn "no macOS SDK found. Install the Command Line Tools before building: xcode-select --install"
    fi

    # -- PATH ------------------------------------------------------------------------------------
    bin="$install_dir/bin"
    line="export PATH=\"$bin:\$PATH\""
    case ":${PATH:-}:" in
        *":$bin:"*) on_path=1 ;;
        *) on_path=0 ;;
    esac
    if [ "${NOVA_MODIFY_PATH:-0}" = 1 ]; then
        shell_name="$(basename "${SHELL:-sh}")"
        case "$shell_name" in
            zsh)  rc="${ZDOTDIR:-$HOME}/.zshrc" ;;
            bash) if [ "$os" = macos ]; then rc="$HOME/.bash_profile"; else rc="$HOME/.bashrc"; fi ;;
            fish) rc="$HOME/.config/fish/conf.d/nova.fish"; line="fish_add_path \"$bin\"" ;;
            *)    rc="$HOME/.profile" ;;
        esac
        if [ -f "$rc" ] && grep -F "$bin" "$rc" >/dev/null 2>&1; then
            say "$rc already adds $bin to PATH"
        else
            mkdir -p "$(dirname "$rc")"
            printf '\n# Added by the NOVA installer\n%s\n' "$line" >> "$rc"
            say "added $bin to PATH in $rc (open a new terminal to use it)"
        fi
    elif [ "$on_path" = 0 ]; then
        say ""
        say "To use nova, add its bin folder to your PATH. For this shell:"
        say "    export PATH=\"$bin:\$PATH\""
        say "To keep it, add that line to your shell's startup file (~/.bashrc, ~/.zshrc or ~/.profile),"
        say "or re-run this installer with NOVA_MODIFY_PATH=1 to have it done for you."
    fi
    say ""
    say "Try:  nova toolchain status   then   nova run hello.nova"
}

nova_install "$@"
