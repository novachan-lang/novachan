#!/usr/bin/env bash
# TIER 2 -- run the FULL NOVA test suite on a POSIX host (Linux / macOS).
#
# WHY THIS EXISTS. The linux-selfhosted / macos-selfhosted jobs run a HAND-LISTED 60-test core
# suite. That was never a design choice, it was a limitation: those jobs never synced forge/ and
# prism/ into $NOVA_HOME/lib, so ANY test doing `import forge...` could not resolve and had to be
# left out. Windows runs all ~3,590 because _proc_util.ps1 does that sync. So "NOVA works on
# three platforms" really meant "the COMPILER works on three platforms" -- the whole library and
# framework surface was Windows-only.
#
# Deliberately written in bash rather than reusing _run_final_regression.ps1. pwsh does exist on
# the runners, but that script is threaded with Windows-isms -- literal "$PSScriptRoot\..\x"
# backslash paths (on Unix `\` is a filename character, not a separator), .exe names, and
# ws2_32/advapi32 link flags. Porting it blind, with no local pwsh to test against, would be a
# guess. This reimplements the same contract in a way that can actually be reasoned about.
#
# CONTRACT: compile -> link -> run, assert exit 0 and no "FAIL assert" in output. One result file
# per test so a parallel run stays tallyable, and kill-on-timeout on every binary -- a hung test
# must never wedge the runner.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT/nova-compiler"
export NOVA_HOME="$(pwd)"
export NOVA_NO_CACHE=1

NOVA="$NOVA_HOME/compiler/nova"
RUNTIME_SRC="$NOVA_HOME/compiler/nova_runtime.c"
[ -x "$NOVA" ] || { echo "::error title=posix-full::compiler not built at $NOVA"; exit 1; }

# ── platform-specific link flags ───────────────────────────────────────────────────────────
# The Windows equivalent is $NovaLinkFlags = "-lws2_32 -ladvapi32" in _proc_util.ps1. macOS folds
# pthread and dl into libSystem, so naming them is at best redundant and at worst an error.
case "$(uname -s)" in
  Darwin) LINKF="-lm"; EXTRA_CFLAGS="-D_DARWIN_C_SOURCE" ;;
  *)      LINKF="-lpthread -ldl -lm"; EXTRA_CFLAGS="" ;;
esac

# ── TLS ────────────────────────────────────────────────────────────────────────────────────
# nova_rt_tls_upgrade has THREE implementations: SChannel (Windows), OpenSSL (guarded by
# -DNOVA_HAVE_OPENSSL), and -- if neither is compiled in -- a stub that returns 0. POSIX built
# without OpenSSL, so macOS and Linux had NO TLS AT ALL: every https:// request and every
# tls_upgrade() silently failed. forge_tls_upgrade_test reported `expected 1 but got -1`, which
# reads like a broken handshake but is really "the feature was never compiled in".
#
# Both hosted runners already ship OpenSSL (ubuntu: libssl-dev; macOS: brew openssl@3), so this
# is a build-flag gap, not a dependency we need to install. Detected rather than hard-coded so a
# machine without it still builds -- just with the stub, exactly as before.
SSL_PREFIX=""
if command -v pkg-config >/dev/null 2>&1 && pkg-config --exists openssl 2>/dev/null; then
  EXTRA_CFLAGS="$EXTRA_CFLAGS -DNOVA_HAVE_OPENSSL $(pkg-config --cflags openssl)"
  LINKF="$LINKF $(pkg-config --libs openssl)"
  echo "TLS: OpenSSL via pkg-config ($(pkg-config --modversion openssl))"
elif command -v brew >/dev/null 2>&1 && SSL_PREFIX="$(brew --prefix openssl@3 2>/dev/null)" && [ -d "$SSL_PREFIX" ]; then
  EXTRA_CFLAGS="$EXTRA_CFLAGS -DNOVA_HAVE_OPENSSL -I$SSL_PREFIX/include"
  LINKF="$LINKF -L$SSL_PREFIX/lib -lssl -lcrypto"
  echo "TLS: OpenSSL via brew at $SSL_PREFIX"
elif [ -f /usr/include/openssl/ssl.h ]; then
  EXTRA_CFLAGS="$EXTRA_CFLAGS -DNOVA_HAVE_OPENSSL"
  LINKF="$LINKF -lssl -lcrypto"
  echo "TLS: OpenSSL via system headers"
else
  echo "::warning title=tls::OpenSSL not found -- tls_upgrade/https stay STUBBED on this host"
fi

# ── portable kill-on-timeout (macOS has no GNU `timeout`) ──────────────────────────────────
# IT MUST ACTUALLY KILL. Plain `timeout N` sends SIGTERM, and the NOVA runtime CATCHES SIGTERM --
# it logs `event=shutdown detail="signal received; draining (signal again to force quit)"` and
# keeps running. So a hung test ignored its cap entirely: one deadlocked server test consumed the
# whole 330-minute job budget instead of 150 seconds, and the shard was killed by the job cap
# having emitted nothing but a repeating `879/893 done` progress line. Every Linux and aarch64
# full-suite run this session died that way, which is why the platform had never once reported a
# result -- the underlying hang was only ever costing us the ability to SEE the other 879 results.
#
# -k sends SIGKILL a grace period after SIGTERM, which the runtime cannot catch. The project rule
# is "kill-on-timeout is mandatory for EVERY binary run"; on POSIX it silently was not.
# The grace period is written INLINE, not read from a variable. TMO is `export -f`d into the
# `xargs -P` subshells, but a plain variable is NOT exported alongside it -- so a `$GRACE` here
# expanded to the empty string in every parallel worker, producing `timeout -k "" 150 ...` ->
# "invalid time interval" -> exit 125 -> 887 of 893 tests failed at COMPILE. An exported FUNCTION
# that closes over an un-exported VARIABLE is a trap; keep this self-contained.
if   command -v timeout  >/dev/null 2>&1; then TMO() { timeout -k 10 "$@"; }
elif command -v gtimeout >/dev/null 2>&1; then TMO() { gtimeout -k 10 "$@"; }
else
  # perl fallback (macOS without coreutils): SIGALRM's default action terminates, but the runtime
  # may install a handler for it too, so escalate to an uncatchable SIGKILL rather than trusting it.
  TMO() {
    local _s=$1; shift
    perl -e '
      my $secs = shift; my $grace = shift;
      my $pid = fork(); die "fork: $!" unless defined $pid;
      if ($pid == 0) { exec @ARGV or die "exec: $!"; }
      my $done = 0;
      $SIG{ALRM} = sub {
        kill "TERM", $pid; sleep $grace; kill "KILL", $pid;
      };
      alarm $secs;
      waitpid($pid, 0);
      my $st = $?;
      alarm 0;
      exit($st >> 8 ? $st >> 8 : ($st & 127 ? 128 + ($st & 127) : 0));
    ' "$_s" 10 "$@"
  }
fi

# ── install the framework into the toolchain stdlib ────────────────────────────────────────
# Mirrors _proc_util.ps1: forge/ and prism/ are FLATTENED into $NOVA_HOME/lib (every module has a
# globally-unique prefix, so `import forge_html` resolves from anywhere). std/ is already tracked
# under nova-compiler/std, so it needs no copy.
mkdir -p "$NOVA_HOME/lib"
cp -f "$REPO_ROOT"/forge/*.nova "$NOVA_HOME/lib/" 2>/dev/null || true
find "$REPO_ROOT/prism" -name '*.nova' -exec cp -f {} "$NOVA_HOME/lib/" \; 2>/dev/null || true

# SYNC std/ TOO. I previously assumed nova-compiler/std was complete because it is tracked, and
# skipped this -- _proc_util.ps1 does NOT skip it: it bundles <repo>/std into $NOVA_HOME/std on
# every run, PRESERVING SUBDIRS. The assumption was wrong by exactly one file:
# std/core/version.nova is tracked canonically but its installed copy never was, so
# `import std/core/version` could not resolve on a clean clone and _version_test failed to
# COMPILE. Copying the canonical tree over the installed one makes that whole class impossible
# rather than fixing the one file that happened to be missing today.
if [ -d "$REPO_ROOT/std" ]; then
  ( cd "$REPO_ROOT/std" && find . -name '*.nova' -print0 \
      | while IFS= read -r -d '' f; do
          mkdir -p "$NOVA_HOME/std/$(dirname "$f")"
          cp -f "$f" "$NOVA_HOME/std/$f"
        done ) 2>/dev/null || true
fi
echo "lib/ modules: $(ls "$NOVA_HOME"/lib/*.nova 2>/dev/null | wc -l)  std/ modules: $(find "$NOVA_HOME/std" -name '*.nova' 2>/dev/null | wc -l)"

cd "$NOVA_HOME/test_programs"
OUT=_posix_res
rm -rf "$OUT"; mkdir -p "$OUT"

# DB CREDENTIALS: the runner images export these while running NO SERVER, which DEFEATS the
# tests' own skip guards. _mysql_test does exactly the right thing --
#     let pw = env("MYSQLPASSWORD")
#     if len(pw) == 0 -> print "skipped" and return
# -- but an exported password makes it conclude a database exists, connect to nothing, and fail.
# Identical to the PostgreSQL trap already handled in the Windows job. Clearing them lets each
# test take the skip path its author wrote, instead of failing against an absent server.
export MYSQLPASSWORD="" PGPASSWORD=""

# ── pre-compile the shared objects once ────────────────────────────────────────────────────
# Same reason the PowerShell harness does it: recompiling nova_runtime.c (and the ~250k-line
# sqlite3 amalgamation) per test would dominate wall time entirely.
echo "pre-compiling runtime + sqlite3 ..."
# The clang error MUST reach an ANNOTATION, not just stdout. This step failed on all 20 POSIX jobs
# with the bare message "runtime pre-compile FAILED" and nothing else -- and because the Actions
# LOGS endpoint is 403 without a token, the actual cause was unreadable. Diagnosing it took a full
# CI cycle plus a documentation lookup, for what turned out to be one undefined symbol
# (SSL_set1_ip_asc, which does not exist in OpenSSL). A gate that says only "it broke" is barely
# better than no gate; the first `error:` lines are what make it actionable.
# Tag mode (roadmap 1.8, C-01 §8.74): tags are on by default in the compiler and the runtime. With
# NOVA_EMIT_TAGS=0 in the environment the compiler emits tags off, and the runtime object is built
# with -DNOVA_TAGS_ACTIVE=0 to match (a mixed pair misreads every int in a uniform slot).
# NOVA_RT_CFLAGS (optional) adds flags to the RUNTIME object only (e.g. -DNOVA_TAGS_ACTIVE=0, which
# the line below already adds under NOVA_EMIT_TAGS=0). It is kept off EXTRA_CFLAGS because that
# also builds the tests' own LINK_SOURCE C files.
RT_MODE=""
case "${NOVA_EMIT_TAGS:-}" in 0*) RT_MODE="-DNOVA_TAGS_ACTIVE=0" ;; esac
echo "tag mode: NOVA_EMIT_TAGS=${NOVA_EMIT_TAGS:-<unset, on>} runtime flags: ${RT_MODE} ${NOVA_RT_CFLAGS:-}"
clang -c -O2 $EXTRA_CFLAGS $RT_MODE ${NOVA_RT_CFLAGS:-} "$RUNTIME_SRC" -o "$OUT/nova_runtime.o" -w 2>"$OUT/_rt.log" \
  || { RTERR="$(grep -m3 -E 'error:' "$OUT/_rt.log" | tr '\n' '|' | cut -c1-500)"
       echo "::error title=posix-full runtime pre-compile::${RTERR:-no 'error:' line found; see the step log}"
       echo "----- nova_runtime.c compile log (last 25) -----"; tail -25 "$OUT/_rt.log"; exit 1; }
SQLITE_SRC="$NOVA_HOME/compiler/sqlite3.c"
SQLITE_OBJ=""
if [ -f "$SQLITE_SRC" ]; then
  if clang -c -O2 -DSQLITE_THREADSAFE=0 "$SQLITE_SRC" -o "$OUT/sqlite3.o" -w 2>"$OUT/_sq.log"; then
    SQLITE_OBJ="$OUT/sqlite3.o"
  else
    echo "::notice title=posix-full::sqlite3 pre-compile failed; sqlite FFI tests will fail to link"
  fi
fi

# ── build the hot-reload plugins natively ──────────────────────────────────────────────────
# hot_reload_test dlopen()s _hot_plugin / _hot_plugin_v2 / _hot_args. Only the WINDOWS .dll is
# committed (a PE binary, unloadable here), while the .c sources ARE tracked -- so on POSIX the
# shared objects simply did not exist and the test failed on a missing file rather than on
# anything about hot reloading. Build them with the platform's own extension.
DLEXT=".so"; DLFLAGS="-shared -fPIC"
if [ "$(uname -s)" = "Darwin" ]; then DLEXT=".dylib"; DLFLAGS="-dynamiclib"; fi
for hp in _hot_plugin _hot_plugin_v2 _hot_args; do
  if [ -f "$hp.c" ]; then
    clang -O2 $DLFLAGS "$hp.c" -o "$hp$DLEXT" -w 2>>"$OUT/_hot.log" \
      && echo "  built $hp$DLEXT" || echo "  WARN: $hp$DLEXT failed to build"
  fi
done

# ── enumerate tests: use the SAME canonical list Windows runs ──────────────────────────────
# The first version of this script globbed every .nova with its own main(). That was wrong, and
# the first macOS run proved it: 3771 "tests" discovered vs the 3590 Windows actually runs, and
# 205 failures dominated by files that are NOT positive tests --
#   * NEGATIVE tests (_aroute_nopath_neg, _atest_paramneg, _enum_payload_bad_test) where a
#     COMPILE FAILURE IS THE PASS CONDITION, scored here as a failure
#   * benchmarks (_bench_dispatch, _hof_bench, _cyc_overhead) that blow a 25s cap by design
#   * probes and scratch programs never meant to be gated
# The explicit arrays in _run_final_regression.ps1 exist precisely to make those distinctions.
# Reproducing the heuristic was never going to work; read the real list instead, so POSIX and
# Windows gate the IDENTICAL set and a difference in results means a platform difference.
python3 - "$NOVA_HOME/test_programs" > "$OUT/_tests.txt" <<'PYEOF'
import re, sys, os
tp = sys.argv[1]
src = open(os.path.join(tp, '_run_final_regression.ps1'), encoding='utf-8', errors='ignore').read()
names = []
for arr in ('core_tests','track7_tests','new_tests','domain_tests','concurrency_tests','server_tests'):
    m = re.search(r'\$' + arr + r'\s*=\s*@\((.*?)\)', src, re.S)
    if not m:
        continue
    names += [a or b for a, b in re.findall(r"'([^']+)'|\"([^\"]+)\"", m.group(1))]
mf = os.path.join(tp, '_orphan_coverage_manifest.txt')
if os.path.isfile(mf):
    for line in open(mf, encoding='utf-8', errors='ignore'):
        n = line.strip()
        if n and not n.startswith('#'):
            names.append(n)
# C-01 goldens (C01 §8.96): every c01_*_golden.nova is a test, found by name like the Windows
# harness's $c01_golden_tests, so a new golden is gated the day it lands. Each one prints
# `attempted=N expected=N` as its last count line, which run_one checks below. They run in every
# lane this script runs in: tags on and the tagsoff lane, both memory modes.
names += sorted(f[:-5] for f in os.listdir(tp) if re.fullmatch(r'c01_.+_golden\.nova', f))
# Excluded on Windows too (see _remote_gate.ps1): these hang or assume a spawn-dispatch
# protocol node_recv does not provide. Keeping them out means this job measures THE PORT
# rather than re-reporting a defect Windows already tracks separately.
# SHARDING. Linux ran the full list for 330 MINUTES without even finishing the parallel phase,
# while macOS completes the same 3571 tests in 49. GitHub's hard job ceiling is 360 minutes, so
# raising the cap cannot fix that -- the work has to be split across MACHINES, not just cores.
# Each shard takes every Nth test, which spreads slow tests evenly instead of clumping them the
# way a contiguous range would.
SHARD_I = int(os.environ.get('NOVA_SHARD_INDEX', '0'))
SHARD_N = int(os.environ.get('NOVA_SHARD_TOTAL', '1'))

skip = {'distributed_serialize_test', 'distributed_spawn_test'}
# ARCH-SCOPED EXCLUSION. _asm_inline_test embeds x86 AT&T assembly ("mov $$42, $0") via the 7.1
# inline-asm feature. Inline asm is ASSEMBLED REGARDLESS OF REACHABILITY, so it cannot be made
# portable by branching on arch_name() -- an unreachable x86 template still fails to assemble in
# an aarch64 module, and NOVA deliberately has no #if to exclude it lexically. The test is
# inherently x86-only; running it on arm64 measures the architecture, not the compiler.
# NOTE a real gap this leaves: inline asm is consequently UNGATED on arm64. Closing it needs a
# separate arm64-flavoured test file, not a change to this one.
if os.uname().machine not in ('x86_64', 'amd64'):
    skip.add('_asm_inline_test')
# SERVER tests must run SERIALLY. _run_final_regression.ps1 separates them for a documented
# reason: "they each run their OWN in-process green TCP server + client (real I/O). Running
# many concurrently starves the green server's scheduling under CPU load -> intermittent
# failures (they each pass reliably given the box to themselves)."
# Running them in the parallel pool is what produced the TIMEOUT cluster (demo_http_server_test,
# real_http_api, forge_ws_echo_test, forge_p256_test...) in the first clean POSIX run.
srv = re.search(r'\$server_tests\s*=\s*@\((.*?)\)', src, re.S)
server = set()
if srv:
    server = {a or b for a, b in re.findall(r"'([^']+)'|\"([^\"]+)\"", srv.group(1))}
seen = set()
par, ser = [], []
ordinal = 0
for n in names:
    if n in skip or n in seen:
        continue
    if not os.path.isfile(os.path.join(tp, n + '.nova')):
        continue          # absent source: Windows fails these loudly; here it is not our subject
    seen.add(n)
    # Shard AFTER dedup/skip so the split is stable and every test lands in exactly one shard.
    if ordinal % SHARD_N != SHARD_I:
        ordinal += 1
        continue
    ordinal += 1
    (ser if n in server else par).append(n)
# Full (unsharded) count, so a CI aggregate can check that the shards add up to the whole list.
with open(os.path.join(tp, '_posix_res', '_full_count.txt'), 'w') as f:
    f.write("%d\n" % ordinal)
with open(os.path.join(tp, '_posix_res', '_serial.txt'), 'w') as f:
    f.write("\n".join(ser) + ("\n" if ser else ""))
sys.stderr.write("parallel=%d serial=%d\n" % (len(par), len(ser)))
for n in par:
    print(n)
PYEOF
TOTAL=$(( $(wc -l < "$OUT/_tests.txt" | tr -d ' ') + $(wc -l < "$OUT/_serial.txt" 2>/dev/null | tr -d ' ') ))
SHARD_N="${NOVA_SHARD_TOTAL:-1}"; SHARD_I="${NOVA_SHARD_INDEX:-0}"
echo "canonical test list: $TOTAL tests in shard $SHARD_I/$SHARD_N (same source of truth as the Windows harness)"
echo "SHARDLIST shard=$SHARD_I/$SHARD_N full=$(tr -d ' \n' < "$OUT/_full_count.txt") mine=$TOTAL"
# Guard scaled to the shard: a broken extractor must never masquerade as a small clean run.
MIN_EXPECT=$(( 3000 / SHARD_N ))
[ "$TOTAL" -gt "$MIN_EXPECT" ] || { echo "::error title=posix-full::only $TOTAL tests resolved for shard $SHARD_I/$SHARD_N (expected >$MIN_EXPECT) -- extraction is broken, refusing to report a misleadingly small run"; exit 1; }

# PROGRESS TICKER. Both the 180m and 330m Linux runs were KILLED at the cap having emitted
# nothing at all, so "how far did it get" was unanswerable and every diagnosis was a guess.
# A heartbeat every 5 minutes means even a killed job leaves a trail.
( while true; do sleep 300; echo "::notice title=posix progress::shard $SHARD_I/$SHARD_N -- $(ls "$OUT"/*.res 2>/dev/null | wc -l | tr -d ' ')/$TOTAL done"; done ) &
TICKER_PID=$!
trap 'kill $TICKER_PID 2>/dev/null' EXIT

# ── run one test ───────────────────────────────────────────────────────────────────────────
# Timeouts MATCH the Windows worker (_test_worker.ps1) rather than being invented here:
# compile 150s, link 300s, run 60s. The first run used 25s for the run stage and reported
# TIMEOUT for tests that are simply SLOW BY DESIGN -- argon2 is a deliberately expensive KDF,
# and the benchmarks exist to burn CPU. A cap tighter than the reference harness does not
# measure the platform, it measures the cap.
run_one() {
  local t="$1"
  local ll="$OUT/$t.ll" exe="$OUT/$t.bin" log="$OUT/$t.log"
  # PER-TEST WALL TIME. Linux burned 330 minutes on work macOS does in 49, and a bare
  # completion count cannot distinguish "everything is uniformly slow" from "a handful of tests
  # hang and eat their 60s/150s caps". Those need completely different fixes -- a faster linker
  # versus finding the hang -- so the slowest-test list is the measurement that actually decides.
  local t0=$SECONDS
  # NOVA_WARN_ANY=1 (C-01 §8.99, roadmap 2.6): the compile also prints W1006, each fallback to `any`;
  # the .ll is the same with and without it.
  if ! TMO 150 env NOVA_WARN_ANY=1 "$NOVA" compile -o "$ll" "$t.nova" >"$log" 2>&1; then echo "COMPILE" >"$OUT/$t.res"; echo "$((SECONDS-t0)) $t COMPILE" >>"$OUT/_times.txt"; return; fi
  # Null safety stage 1 (C-01 §8.88): W1005 warnings this program's compile printed (tallied below).
  grep -c '^warning\[W1005\]' "$log" >"$OUT/$t.nullw" 2>/dev/null || true
  grep -c '^warning\[W1006\]' "$log" >"$OUT/$t.anyw" 2>/dev/null || true

  # HONOUR THE FFI LINK DIRECTIVES the compiler emits into the .ll. The regression links
  # manually rather than shelling to nova_link, so it must obey the same markers -- exactly as
  # _test_worker.ps1 does on Windows. Omitting them is why the first macOS run reported LINK
  # failures for every FFI test (_kat_cdecl, _ffi_byval, _kat_ffi_float_ret, _kat_lfu_cache):
  # their C side was simply never compiled in. That was my harness, not the platform.
  local xsrc="" xlib="" sp obj op lb
  while IFS= read -r sp; do
    [ -f "$sp" ] || continue
    obj="$OUT/$(basename "$sp").o"
    # Rebuild only when the source is newer, matching the Windows semantics: an existence-only
    # check silently links a STALE object and surfaces as a misleading "undefined symbol".
    if [ ! -f "$obj" ] || [ "$sp" -nt "$obj" ]; then
      TMO 60 clang -c -O2 $EXTRA_CFLAGS "$sp" -o "$obj" -w >>"$log" 2>&1 || true
    fi
    [ -f "$obj" ] && xsrc="$xsrc $obj"
  done < <(sed -n 's/^; LINK_SOURCE: *//p' "$ll" | tr -d '\r')
  while IFS= read -r op; do
    [ -f "$op" ] && xsrc="$xsrc $op"
  done < <(sed -n 's/^; LINK_OBJECT: *//p' "$ll" | tr -d '\r')
  while IFS= read -r lb; do
    case "$lb" in m|pthread|dl|rt) continue ;; esac   # same skip list as the Windows worker
    xlib="$xlib -l$lb"
  done < <(sed -n 's/^; LINK_LIB: *//p' "$ll" | tr -d '\r')

  # sqlite3 is linked ONLY when the IR actually references it, mirroring Windows. Linking a
  # ~250k-line object into all 3,500 binaries otherwise is pure waste.
  local sq=""
  if [ -n "$SQLITE_OBJ" ] && grep -q '@sqlite3_' "$ll" 2>/dev/null; then sq="$SQLITE_OBJ"; fi

  if ! TMO 300 clang -O2 $EXTRA_CFLAGS -o "$exe" "$ll" "$OUT/nova_runtime.o" $sq $xsrc $LINKF $xlib -w >>"$log" 2>&1; then
    echo "LINK" >"$OUT/$t.res"; echo "$((SECONDS-t0)) $t LINK" >>"$OUT/_times.txt"; return
  fi
  # Server/demo tests do ~40s of REAL I/O each by design (their own harness says so), so a flat
  # 60s cap is marginal rather than generous -- a slower runner turns "slow but correct" into
  # TIMEOUT. They get 150s; everything else keeps the Windows-matching 60s.
  local rtmo="${2:-60}"
  # KNOWN-SLOW TESTS. A run cap is a HANG DETECTOR, not a performance budget -- its job is to stop
  # a deadlocked process eating the whole 330-minute shard, not to fail honest work that is simply
  # slow on slower hardware.
  #
  # forge_chain_test passes on Apple Silicon and every other platform, and TIMEOUTs on
  # macos-15-intel -- twice, same job, same shard, so not a flake. Measured there: 81s and killed
  # (rc=137, i.e. the SIGKILL escalation did its job), while the NEXT-slowest test in the entire
  # 893-test shard is 30s. That is Intel-Mac slowness against a 60s default, not a NOVA defect.
  # Raising only this test's cap keeps the 60s default doing its real job for the other 892.
  # Never lower a cap that was passed in explicitly (the serial path passes 150).
  case "$t" in
    forge_chain_test) [ "$rtmo" -lt 180 ] && rtmo=180 ;;
    # ⛔ DELIBERATELY NOT RAISED for _argon2id_*. Raising it was my first instinct and it is
    # WRONG: both argon2id tests use m=32 KiB with t=2..3, which is MILLISECONDS of work, so 60s
    # is not a tight cap -- the test HANGS. A longer cap would only make the hang take 3x longer
    # to report, which is "measuring the cap, not the platform" in reverse.
    # Evidence it is a hang and not slowness: 60/60 clean on Windows at NOVA_CARRIERS=1/4/8, but
    # macOS shows CARRIERS=1 0/6 vs CARRIERS=4 2/6 -- i.e. it needs multiple carriers. The
    # watchdog is enabled for the macOS probe runs so the next occurrence names where it is stuck.
  esac
  # RUN(1) failures print their own diagnosis to stdout/stderr; keep the first meaningful line.
  # stdout goes to its own file first (then onto the log) so the wrong-output check below reads
  # exactly what the program printed, the same stream the Windows worker checks.
  TMO "$rtmo" "./$exe" >"$OUT/$t.out" 2>>"$log"; local rc=$?
  cat "$OUT/$t.out" >>"$log" 2>/dev/null
  if [ "$rc" -eq 0 ]; then
    # A C-01 golden is judged by its own verdict (exit status, PASS/FAIL lines, the count line
    # below), not by assert text on stderr: c01_eq_repr_golden's subject is assert_eq itself, and
    # its negative controls print "FAIL assert_eq" by design.
    if ! is_c01_golden "$t" && grep -q "FAIL assert" "$log" 2>/dev/null; then
      # Carry the assertion text. "ASSERT" alone cannot distinguish a slightly-wrong number from
      # a wildly-wrong one, and that difference is the whole diagnosis: a corrupted large integer
      # looks nothing like an off-by-one. Two theories have already died for want of this.
      # 400, not 120. THE OLD LIMIT ACTIVELY CAUSED A MISDIAGNOSIS. forge_jwt_test's assertion
      # message is 140 chars, so `cut -c1-120` chopped the EXPECTED value mid-string and the
      # annotation read:
      #     got [<43 chars>] expected [SflKxwRJSMeKKF2QT4fwpMeJ]
      # which looks exactly like a 43-char string LITERAL being truncated to 24 at runtime -- i.e.
      # like memory corruption, and it was chased as such. It was this harness's own display limit.
      # These annotations are the ONLY channel out of CI (the logs endpoint is 403 without a
      # token), so they must carry the WHOLE comparison. A diagnostic that invents a symptom is
      # worse than no diagnostic.
      echo "ASSERT[$(grep -m1 'FAIL assert' "$log" 2>/dev/null | tr '\n\r' '  ' | cut -c1-400)]" >"$OUT/$t.res"
    elif ! golden_count_ok "$t" "$OUT/$t.out"; then
      echo "COUNT[$(grep -E 'attempted=' "$OUT/$t.out" | tail -1 | tr '\n\r' '  ' | cut -c1-200)]" >"$OUT/$t.res"
    elif [ "${NOVA_STRICT_OUTFAIL:-0}" = "1" ] && outfail "$t" "$OUT/$t.out"; then
      # Exit 0 while printing a failure report: the Windows harness's SUSPECT-OUTFAIL rule, made a
      # failure here. Off unless the job sets NOVA_STRICT_OUTFAIL=1 (the branch from-source jobs do).
      echo "OUTFAIL[$(grep -m1 -E 'FAIL|Assertion failed' "$OUT/$t.out" | tr '\n\r' '  ' | cut -c1-300)]" >"$OUT/$t.res"
    else echo "PASS" >"$OUT/$t.res"; fi
    echo "$((SECONDS-t0)) $t ok" >>"$OUT/_times.txt"
  else
    local c=$rc
    # 124 = GNU timeout, 142 = 128+SIGALRM, 137 = 128+SIGKILL. All three mean "hung".
    # 137 is new and NOT optional: now that TMO escalates to SIGKILL, a process that ignores
    # SIGTERM exits 137 rather than 124, and without this it would be misfiled as an ordinary
    # RUN failure -- the timeout fix would have quietly corrupted the failure taxonomy it exists
    # to make readable.
    if [ "$c" -eq 124 ] || [ "$c" -eq 142 ] || [ "$c" -eq 137 ]; then
      # A bare "TIMEOUT" says nothing about WHERE it stopped -- whether the server never bound,
      # never accepted, or simply ran long. The last log line usually distinguishes those.
      echo "TIMEOUT[$(grep -viE 'alarm clock|perl -e|exec @ARGV|_suite\.sh' "$log" 2>/dev/null | tail -c 90 | tr '\n\r' '  ')]" >"$OUT/$t.res"
    else echo "RUN($c)[$(grep -m1 -iE 'fail|expect|got|error' "$log" 2>/dev/null | tr '\n\r' '  ' | cut -c1-400)]" >"$OUT/$t.res"; fi
    echo "$((SECONDS-t0)) $t rc=$c" >>"$OUT/_times.txt"
  fi
  rm -f "$ll" "$exe"
  # NOVA_SUITE_KEEP_OUT=1 keeps each program's stdout as $OUT/<name>.out, so two runs (tags on and
  # the tags-off reference) can be compared program by program (the Phase 1 gate, C01 §8.96).
  [ "${NOVA_SUITE_KEEP_OUT:-0}" = "1" ] || rm -f "$OUT/$t.out"
}
# A C-01 golden (C01 §8.96) passes only when its stdout's last count line is `attempted=N
# expected=N` with equal numbers: a golden that exits 0 having run fewer checks than it lists
# (an early return, a skipped block) is not a pass. Every other test passes this check.
is_c01_golden() { case "$1" in c01_*_golden) return 0 ;; *) return 1 ;; esac; }
golden_count_ok() {
  is_c01_golden "$1" || return 0
  local l a e
  l="$(grep -E '^attempted=[0-9]+ expected=[0-9]+$' "$2" 2>/dev/null | tail -1)"
  [ -n "$l" ] || return 1
  a="${l#attempted=}"; a="${a%% *}"; e="${l##*expected=}"
  [ "$a" = "$e" ]
}
# Same rule as $_of in nova-compiler/test_programs/_test_worker.ps1: an uppercase FAIL word or
# "Assertion failed" on stdout, unless the only FAIL is a zero-count summary like "FAIL=0", and
# not for the two tests whose subject is the test framework itself or the one owned by its own gate.
# One deliberate difference: an "Assertion failed" line is never excused by a FAIL=0 summary here.
outfail() {
  case "$1" in _atest_test|_atest_fixes_test|_kat_null_absence) return 1 ;; esac
  local f="$2"
  grep -qE '(^FAIL|[^A-Za-z]FAIL)([^A-Za-z]|$)' "$f" 2>/dev/null || grep -q 'Assertion failed' "$f" 2>/dev/null || return 1
  if grep -qE 'FAIL[[:space:]]*[=:][[:space:]]*0([^0-9]|$)' "$f" && ! grep -qE '^[[:space:]]*FAIL[ :]' "$f" \
     && ! grep -q 'Assertion failed' "$f"; then return 1; fi
  return 0
}
export -f outfail golden_count_ok is_c01_golden
export -f run_one
export OUT NOVA LINKF EXTRA_CFLAGS SQLITE_OBJ
export -f TMO 2>/dev/null || true

JOBS="$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)"

# ── OVERSUBSCRIPTION GUARD: NOVA_CARRIERS=1 for the PARALLEL BATCH ONLY ────────────────────
# WHY THIS EXISTS. Every `run_one` shells out to a freshly linked NOVA binary, and NOVA's M:N
# scheduler is implicit-async BY DEFAULT: with NOVA_CARRIERS unset, nova_rt_main_dispatch
# auto-detects the HOST's cpu_count and spawns that many carrier OS threads plus one poller
# thread, for EVERY program -- even a purely single-threaded one like _argon2id_test that never
# calls spawn()/channels. So each of the $JOBS test PROCESSES this xargs -P line runs
# concurrently ALSO fans out to ~JOBS carrier threads internally (JOBS == this same
# getconf _NPROCESSORS_ONLN), which makes the real OS-thread count contending for the runner's
# cores JOBS * JOBS, not JOBS. On a 3-4 vCPU macOS runner that is 9-16 runnable threads on 3-4
# cores -- severe oversubscription, not a slow machine or a slow test.
#
# THIS IS A CREDIBLE, EVIDENCED CAUSE of the macos-15-intel _argon2id_test/_argon2id_kat
# TIMEOUTs. Both are RFC 9106 m=32KiB t=2..3 -- MILLISECONDS of work by design (see the
# deliberately-NOT-raised timeout for _argon2id_* below) -- so a 60s stall under this load is
# scheduling starvation, and a longer cap would only delay the same finding, never fix it.
#
# THE FIX, and why NOT the alternatives:
#   * Cap NOVA_CARRIERS alone (say =2) without touching JOBS -- still multiplies against
#     JOBS==nproc concurrent processes, so total threads stay a multiple of core count. Only a
#     partial fix.
#   * Reduce JOBS instead -- does nothing about the per-process fan-out (one process alone still
#     auto-detects nproc carriers), and directly reopens the wall-clock problem this script's own
#     history warns about: Linux ran the equivalent serial-ish list for 330 minutes against a
#     360-minute hard job ceiling; JOBS==nproc throughput is why macOS finishes in 49. Trading
#     the timeout bug for a slipped job cap is not a fix, it is a different failure.
#   * NOVA_CARRIERS=1 for the PARALLEL BATCH, JOBS left at nproc. JOBS * 1 == nproc: exactly
#     matched to the machine, zero oversubscription, full process-level throughput kept. N=1 is
#     BYTE-IDENTICAL correctness to the pre-M:N scheduler (nova_rt_main_dispatch skips carrier
#     AND poller thread creation entirely at ncar<=1), so no test's PASS/FAIL verdict changes --
#     only whether the scheduler ALSO exercises real OS-level parallelism while it runs.
#
# WHAT THIS COSTS, STATED PLAINLY. The ~3,500 tests in the parallel batch below no longer get
# real multi-core execution as an (uncontrolled, oversubscribed) side effect of this script.
# That coverage is not silently dropped -- it already lives, deliberately and without this
# script's oversubscription risk, in three other places:
#   * the SERVER tests just below run strictly SERIALLY (one process alive at a time) and are
#     deliberately left with NOVA_CARRIERS UNSET, so they keep auto-detecting real N>1
#     concurrency with no oversubscription risk -- their own in-process green TCP server + client
#     is exactly the kind of path M:N scheduling exists to exercise;
#   * the actual N>1 GATE is Windows' nova_ci.ps1 "[CI 2b/3] N>1 multi-core gate" plus
#     _n_carriers_ci.ps1 / _forge_mn_ci.ps1 / _ws_mn_ci.ps1, which run the concurrency flagships
#     at NOVA_CARRIERS=4 and 8 with kill-on-timeout;
#   * cross-platform.yml's "Intermittent-failure probe" step explicitly bisects
#     NOVA_CARRIERS=1 vs 4 on macOS for the crypto cluster.
# A future M:N-scheduler bug reachable ONLY at N>1 could therefore go uncaught by the bulk
# 3,500-test POSIX sweep specifically; it would still be caught by the three points above. That
# is a real, named tradeoff, not a silent one. (A residual gap this does NOT close: the separate
# work-stealing thread pool behind pmap/pfilter/pfor/future sizes itself from sysconf directly,
# not from NOVA_CARRIERS, so a test using those primitives still fans out to nproc pool threads
# regardless of this guard -- out of scope here; tracked as a follow-up, not silently ignored.)
export NOVA_CARRIERS=1

echo "running $(wc -l < "$OUT/_tests.txt" | tr -d ' ') tests with $JOBS parallel workers (NOVA_CARRIERS=1 each -- see oversubscription-guard comment above) ..."
# `xargs -P` because a SERIAL pass over ~3,500 tests would run for hours and risk the job cap.
xargs -P "$JOBS" -I{} bash -c 'run_one "$@"' _ {} < "$OUT/_tests.txt"

# SERVER tests strictly one at a time, exactly as the Windows harness does. Each spins up its own
# in-process green TCP server plus client; several at once starve the green scheduler and they
# time out despite passing fine given the machine to themselves.
# PROGRESS MARKER. A step that hits its timeout is KILLED and emits NO annotation at all -- the
# ubuntu run died at exactly 180.2 min and reported nothing, which is indistinguishable from a
# crash. Printing the parallel-phase tally as an annotation means even a later timeout leaves
# evidence of how far it actually got.
PDONE=$(ls "$OUT"/*.res 2>/dev/null | wc -l | tr -d ' ')
echo "::notice title=posix parallel phase done::$PDONE results after the parallel batch on $(uname -s)"

# Restore auto-detect for the SERVER tests below: they run strictly one at a time (the `while
# read` loop, not xargs -P), so there is no other process to oversubscribe against -- letting
# each spawn its natural carrier count is genuine, safe N>1 coverage (see the guard comment
# above for why that coverage is not otherwise lost).
unset NOVA_CARRIERS

if [ -s "$OUT/_serial.txt" ]; then
  echo "running $(wc -l < "$OUT/_serial.txt" | tr -d ' ') SERVER tests serially ..."
  while read -r st; do [ -n "$st" ] && run_one "$st" 150; done < "$OUT/_serial.txt"
  cat "$OUT/_serial.txt" >> "$OUT/_tests.txt"
fi

# ── 5.2 WORK-STEALING GATE (shard 0 only, ~10 s) ───────────────────────────────────────────
# Work stealing between carriers is on by default on Linux x86-64/AArch64, macOS x86-64/arm64 and
# Windows x86-64 (NOVA_TLS in nova_runtime.c). The parallel batch above runs everything at
# NOVA_CARRIERS=1, so nothing there migrates a task. Here the flagship concurrency tests run at
# NOVA_CARRIERS=4 with NOVA_STEAL=2 (steal without a backlog: maximal migration) under a kill-on-
# timeout, and steal_spread_test (64 tasks homed on one carrier) must report steals > 0 on stderr
# (NOVA_CARRIER_STATS=1) in every NOVA_STEAL=2 run and in at least one default run. A hang, a crash,
# a wrong answer or zero steals fails the job after the tally (not a tally row: see below).
if [ "$SHARD_I" = "0" ]; then
  WS_RES="PASS"; WS_DEFAULT=0
  for ws in steal_spread_test:"steal_spread_test: total=50176128" _mn_stress_test:MN_STRESS_OK \
            green_scale_test:"GREEN SCALE PASS" _mn_churn:"MN CHURN OK" \
            showcase_concurrency_test:"showcase_concurrency_test passed"; do
    wt="${ws%%:*}"; wok="${ws#*:}"
    wsrc="$NOVA_HOME/test_programs/$wt.nova"
    [ -f "$wsrc" ] || { echo "WS-GATE: $wt missing"; WS_RES="FAIL"; continue; }
    if ! TMO 150 "$NOVA" compile -o "$OUT/_ws_$wt.ll" "$wsrc" >"$OUT/_ws_$wt.log" 2>&1 || \
       ! TMO 300 clang -O2 $EXTRA_CFLAGS -o "$OUT/_ws_$wt.bin" "$OUT/_ws_$wt.ll" "$OUT/nova_runtime.o" $LINKF -w >>"$OUT/_ws_$wt.log" 2>&1; then
      echo "WS-GATE: $wt did not build"; WS_RES="FAIL"; continue
    fi
    for wmode in 2 2 2 1 1 1; do
      wout=$(NOVA_CARRIERS=4 NOVA_STEAL=$wmode NOVA_CARRIER_STATS=1 TMO 60 "$OUT/_ws_$wt.bin" 2>"$OUT/_ws_$wt.err"); wrc=$?
      wst=$(sed -n 's/.*steals=\([0-9][0-9]*\).*/\1/p' "$OUT/_ws_$wt.err" | head -1); wst=${wst:-0}
      echo "WS-GATE: $wt NOVA_STEAL=$wmode rc=$wrc steals=$wst"
      case "$wout" in *"$wok"*) ;; *) echo "WS-GATE: $wt NOVA_STEAL=$wmode wrong output / hang (rc=$wrc)"; WS_RES="FAIL" ;; esac
      [ "$wrc" -eq 0 ] || WS_RES="FAIL"
      if [ "$wt" = "steal_spread_test" ]; then
        if [ "$wmode" = "2" ] && [ "$wst" -eq 0 ]; then echo "WS-GATE: steal_spread_test made no steals at NOVA_STEAL=2"; WS_RES="FAIL"; fi
        [ "$wmode" = "1" ] && WS_DEFAULT=$((WS_DEFAULT + wst))
      fi
    done
  done
  [ "$WS_DEFAULT" -gt 0 ] || { echo "WS-GATE: steal_spread_test made no steals by default -- stealing is off on $(uname -s)/$(uname -m)"; WS_RES="FAIL"; }
  # Not a tally row: the shard-totals jobs check that a shard's results cover exactly its SHARDLIST
  # tests, so an extra row (895 of 894) failed them. A failing gate fails the job after the tally.
  WS_GATE_RES="$WS_RES"
  echo "::notice title=work-stealing gate::$WS_RES on $(uname -s)/$(uname -m) (default-mode steals in steal_spread_test: $WS_DEFAULT)"
fi

# ── tally ──────────────────────────────────────────────────────────────────────────────────
PASS=0; FAIL=0; FAILED=""
while read -r t; do
  r="$(cat "$OUT/$t.res" 2>/dev/null || echo 'NORESULT')"
  if [ "$r" = "PASS" ]; then PASS=$((PASS+1)); else FAIL=$((FAIL+1)); FAILED="$FAILED $t($r)"; fi
done < "$OUT/_tests.txt"

if [ -s "$OUT/_times.txt" ]; then
  SLOW=$(sort -rn "$OUT/_times.txt" | head -12 | awk '{printf "%ss %s(%s) ", $1, $2, $3}')
  TOTSEC=$(awk '{s+=$1} END {print s+0}' "$OUT/_times.txt")
  echo "::notice title=posix slowest tests::cumulative ${TOTSEC}s across $(wc -l < "$OUT/_times.txt" | tr -d ' ') tests | slowest: $SLOW"
fi
# Null safety stage 1 (C-01 §8.88): one row per program (name, W1005 count, or - when it did not
# compile) in $OUT/_null_warnings.tsv, and the total as an annotation. Warnings never fail the suite.
NW_TOTAL=0; NW_PROGS=0
while read -r t; do
  n="$(cat "$OUT/$t.nullw" 2>/dev/null || echo -)"
  printf '%s\t%s\n' "$t" "$n"
  case "$n" in ''|-|0) ;; *) NW_TOTAL=$((NW_TOTAL+n)); NW_PROGS=$((NW_PROGS+1)) ;; esac
done < "$OUT/_tests.txt" > "$OUT/_null_warnings.tsv"
echo "::notice title=null warnings (stage 1)::$NW_TOTAL W1005 warnings in $NW_PROGS of $TOTAL programs ($OUT/_null_warnings.tsv)"
# W-ANY (C-01 §8.99, roadmap 2.6): one row per program (name, W1006 count, or - when it did not
# compile) in $OUT/_any_warnings.tsv. The total over this shard's programs must not grow over the
# checked-in baseline (tools/any_warn_baseline.tsv; a program not in it counts 0 there): a new
# fallback to `any` is a regression. tools/any_census.py lists the reasons and rewrites the baseline.
AW_TOTAL=0; AW_BASE=0; AW_GROWN=""
AW_BASEF="$REPO_ROOT/tools/any_warn_baseline.tsv"
[ -f "$AW_BASEF" ] || AW_BASEF=/dev/null
while read -r t; do
  n="$(cat "$OUT/$t.anyw" 2>/dev/null || echo -)"
  printf '%s\t%s\n' "$t" "$n"
done < "$OUT/_tests.txt" > "$OUT/_any_warnings.tsv"
read -r AW_TOTAL AW_BASE AW_GROWN < <(awk -F'\t' 'FILENAME == ARGV[1] { if ($1 !~ /^#/ && $2 ~ /^[0-9]+$/) b[$1]=$2; next }
  { n = ($2 ~ /^[0-9]+$/) ? $2 : 0; t += n; bb += b[$1]; if (n > b[$1]+0) g = g " " $1 "(" b[$1]+0 "->" n ")" }
  END { printf "%d %d %s\n", t, bb, (g == "" ? "-" : substr(g, 2)) }' "$AW_BASEF" "$OUT/_any_warnings.tsv")
echo "::notice title=any fallbacks (W1006)::$AW_TOTAL W1006 warnings against a baseline of $AW_BASE ($OUT/_any_warnings.tsv)"
AW_FAIL=0
if [ "$AW_TOTAL" -gt "$AW_BASE" ]; then
  AW_FAIL=1
  echo "::error title=W1006 count grew::$AW_TOTAL fallbacks to \`any\` against a baseline of $AW_BASE; programs that grew: $AW_GROWN (see C-01 §8.99; if a fallback is intended, rewrite the baseline with tools/any_census.py --baseline)"
elif [ "$AW_TOTAL" -lt "$AW_BASE" ]; then
  echo "::notice title=W1006 count fell::$AW_TOTAL against a baseline of $AW_BASE; lower the baseline with tools/any_census.py --baseline"
fi
echo "=== POSIX FULL SUITE: $PASS PASS, $FAIL FAIL (of $TOTAL) ==="
echo "::notice title=posix full suite::$PASS PASS, $FAIL FAIL of $TOTAL on $(uname -s)"
if [ "${WS_GATE_RES:-PASS}" != "PASS" ]; then
  echo "::error title=work-stealing gate::FAIL on $(uname -s)/$(uname -m) (see the WS-GATE lines)"
  [ "$FAIL" -gt 0 ] || exit 1
fi
if [ "$FAIL" -gt 0 ]; then
  SHOWN=$(echo "$FAILED" | tr ' ' '\n' | grep -v '^$' | head -40 | tr '\n' ' ')
  echo "::error title=posix full suite failures (first 40 of $FAIL)::$SHOWN"
  echo "FAILURES:$FAILED"
  exit 1
fi
[ "$AW_FAIL" -eq 0 ] || exit 1
