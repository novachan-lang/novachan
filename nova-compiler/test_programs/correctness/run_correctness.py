#!/usr/bin/env python3
"""Roadmap 0.3 correctness suite runner.

usage: run_correctness.py --compiler PATH --runtime nova_runtime.c|.o [--cc clang] [--work DIR]
                          [--manifest MANIFEST.txt] [--only NAME]

Each MANIFEST.txt row is `name kind status note...`:
  kind   out  compiles, exits 0, and stdout equals name.out
         err  the compiler rejects it, or the program exits with status 1..127
              (a signal or a timeout is a crash, not a clean error); when name.errre exists,
              the compiler's or the program's message must match that regex too, and a
              pass row must have one, so a typo that fails to compile cannot pass
         ir   compiles, and no regex in name.irbad matches the LLVM IR
  status pass   must meet its kind, or the suite fails
         xfail  a known bug: must NOT meet its kind yet; if it does (XPASS) the suite fails
                too, so a fix has to flip the row to pass in the same commit
Optional name.link holds extra link flags, used on Linux only. `-no-pie` there loads the program
image at 0x400000, so ordinary integers reach its addresses: the layout macOS and valgrind give
every program, which a default PIE build at ~1e14 never shows.
Optional sidecars for bugs that only show under a tool (Linux only; elsewhere the row is SKIP,
which is reported but never counts as a pass):
  name.sanitize   line 1 `address` or `thread`; optional line 2 a regex a report must match to
                  count (e.g. a function name, so a report about another bug does not decide the
                  row). The runtime and the program are built with that sanitizer, and a matching
                  report means the row does NOT meet its kind, whatever the output was
  name.runtime    extra C flags for this row's runtime build (e.g. -DNOVA_HAVE_OPENSSL)
  name.preload.c  a shim built as a shared library and loaded with LD_PRELOAD, to make an OS
                  service fail (e.g. the random source) so the program's handling of it is seen
  name.setup      one command (split like a shell line, no shell) run in the work dir before the
                  program, e.g. to make a throwaway certificate, so no key is ever committed
  name.env        NOVA_X=V lines set for the row's compile (a compiler switch the row tests)
  name.memlimit   an address-space limit in MiB (RLIMIT_AS, as `ulimit -v` sets) for the program's
                  run, so a program that cannot start or allocate under a capped sandbox is seen
A sidecar that cannot be built or run (runtime, sanitizer, shim, setup) is a FAIL even on an xfail row, so a
missing tool can never pass as the known bug. Rows with a sanitizer or extra runtime flags build
their own runtime from source: --runtime when it
is a .c file, otherwise --runtime-src (default: the compiler dir next to this one). Each distinct
build is made once per run.
The suite also fails when any row's files are missing or when attempted != listed.
Every compiler, clang and program run is killed on timeout.
"""
import argparse, os, re, shlex, subprocess, sys

COMPILE_S, LINK_S, RUN_S = 120, 300, 20
# The compiler runs under an address cap on Linux, so a compile that runs away (the parser loop in
# ctor_pattern_runaway did) fails this row instead of taking the machine's memory.
COMPILE_MEM_MB = 4096
LINUX = sys.platform.startswith("linux")
SAN_REPORT = re.compile(r"ERROR: AddressSanitizer|WARNING: ThreadSanitizer|runtime error:")


def run(cmd, timeout, cwd=None, env=None, limit_mb=None):
    """Return (rc, stdout, stderr); rc is None on timeout or when the program can't start.
    limit_mb caps the child's address space (Linux)."""
    def cap():
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (limit_mb << 20, limit_mb << 20))
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=timeout,
                           preexec_fn=cap if limit_mb else None)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return None, "", "timeout after %d s" % timeout
    except OSError as e:
        return None, "", str(e)


def read_manifest(path):
    rows = []
    with open(path) as f:
        for n, line in enumerate(f, 1):
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            parts = line.split(None, 3)
            if len(parts) < 3 or parts[1] not in ("out", "err", "ir") or parts[2] not in ("pass", "xfail"):
                sys.exit("MANIFEST line %d is malformed: %s" % (n, line))
            rows.append((parts[0], parts[1], parts[2]))
    return rows


def norm(s):
    return s.replace("\r\n", "\n").rstrip("\n")


def err_ok(here, name, text, how):
    """An err row met its kind by `how`; check the message against name.errre if present."""
    path = os.path.join(here, name + ".errre")
    if not os.path.isfile(path):
        return True, how
    pat = open(path).read().strip()
    if re.search(pat, text, re.M):
        return True, how + ", message matches"
    return False, how + ", but the message does not match /%s/: %s" % (pat, norm(text)[-160:])


def sidecar(here, name, ext):
    path = os.path.join(here, name + ext)
    return open(path).read() if os.path.isfile(path) else None


def runtime_for(a, cflags, san):
    """Build (once) and return the runtime object for these flags, or (None, error)."""
    key = (tuple(cflags), san)
    if key not in a.rt_cache:
        obj = os.path.join(a.work, "nova_runtime_%d.o" % len(a.rt_cache))
        cc, opt = (a.san_cc, ["-O1", "-g", "-fsanitize=" + san]) if san else (a.cc, ["-O2"])
        rc, _, err = run([cc] + opt + ["-w", "-c", "-o", obj, a.runtime_src] + a.base_cflags + cflags, LINK_S)
        a.rt_cache[key] = (obj, None) if rc == 0 else (None, "runtime build failed: " + norm(err)[-200:])
    return a.rt_cache[key]


def san_reports(text, pat):
    """Sanitizer report blocks in `text` that match `pat` (all of them when pat is empty)."""
    blocks = re.split(r"^={10,}$", text, flags=re.M)
    return [b for b in blocks if SAN_REPORT.search(b) and (not pat or re.search(pat, b, re.M))]


def check(name, kind, status, a, here, rt_obj):
    """Return (met, detail): whether the program meets its kind."""
    src = os.path.join(here, name + ".nova")
    ll = os.path.join(a.work, name + ".ll")
    exe = os.path.join(a.work, name + ".bin")
    side = {"out": name + ".out", "ir": name + ".irbad"}.get(kind)
    if kind == "err" and status == "pass":
        side = name + ".errre"
    for need in [src] + ([os.path.join(here, side)] if side else []):
        if not os.path.isfile(need):
            return None, "missing file " + os.path.basename(need)
    if not LINUX and any(os.path.exists(os.path.join(here, name + e)) for e in (".sanitize", ".preload.c", ".memlimit")):
        return "skip", "needs a Linux sanitizer, LD_PRELOAD or rlimit"
    # name.env: NOVA_X=V lines set for this row's compile (a compiler switch the row tests).
    cenv = None
    env_lines = [l.strip() for l in (sidecar(here, name, ".env") or "").splitlines() if l.strip()]
    if env_lines:
        cenv = dict(os.environ)
        for l in env_lines:
            k, _, v = l.partition("=")
            cenv[k.strip()] = v.strip()
        cenv["NOVA_NO_CACHE"] = "1"
    rc, out, err = run([a.compiler, src, ll], COMPILE_S, cwd=here, env=cenv,
                       limit_mb=COMPILE_MEM_MB if LINUX else None)
    if rc != 0 or not os.path.isfile(ll):
        if kind == "err" and rc is not None and rc > 0:
            return err_ok(here, name, err + out, "compiler rejected it")
        return False, "compile failed (rc=%s): %s" % (rc, norm(err or out)[-200:])
    if kind == "ir":
        text = open(ll, encoding="utf-8", errors="replace").read()
        for pat in open(os.path.join(here, name + ".irbad")).read().splitlines():
            if pat.strip() and re.search(pat, text, re.M):
                return False, "IR matches /%s/" % pat
        return True, "IR clean"
    extra = (sidecar(here, name, ".link") or "").split() if LINUX else []
    san_spec = (sidecar(here, name, ".sanitize") or "").splitlines()
    san = san_spec[0].strip() if san_spec else ""
    san_pat = san_spec[1].strip() if len(san_spec) > 1 else ""
    rt_flags = (sidecar(here, name, ".runtime") or "").split()
    shim = os.path.join(here, name + ".preload.c")
    env = None
    if san or rt_flags:
        rt_obj, why = runtime_for(a, rt_flags, san)
        if why:
            return "broken", why
    if san:
        obj = os.path.join(a.work, name + ".o")
        rc, out, err = run([a.cc, "-c", "-O1", "-w", "-fsanitize=" + san, "-o", obj, ll], LINK_S)
        if rc != 0:
            return "broken", "sanitizer compile failed: " + norm(err)[-200:]
        link = [a.san_cc, "-fsanitize=" + san, "-o", exe, obj, rt_obj]
    else:
        link = [a.cc, "-O1", "-w", "-o", exe, ll, rt_obj]
    rc, out, err = run(link + extra + ["-lpthread", "-ldl", "-lm"], LINK_S)
    if rc != 0:
        return False, "link failed: " + norm(err)[-200:]
    if os.path.isfile(shim):
        so = os.path.join(a.work, name + ".preload.so")
        rc, out, err = run([a.san_cc, "-shared", "-fPIC", "-w", "-o", so, shim, "-ldl"], LINK_S)
        if rc != 0:
            return "broken", "preload shim build failed: " + norm(err)[-200:]
        env = dict(os.environ, LD_PRELOAD=so)
    setup = sidecar(here, name, ".setup")
    if setup:
        rc, out, err = run(shlex.split(setup), LINK_S, cwd=a.work)
        if rc != 0:
            return "broken", "setup failed (rc=%s): %s" % (rc, norm(err or out)[-200:])
    if san:
        # exitcode=0: ThreadSanitizer otherwise exits 66 on ANY report, so a report about another bug
        # (one the row's regex filters out, e.g. the scheduler's own start-up flags) would still fail
        # the row through its exit status. Reports are judged below from stderr, by the regex.
        env = dict(env or os.environ, ASAN_OPTIONS="detect_leaks=0", TSAN_OPTIONS="halt_on_error=0 exitcode=0")
    limit = sidecar(here, name, ".memlimit")
    rc, out, err = run([exe], RUN_S, cwd=a.work, env=env, limit_mb=int(limit) if limit else None)
    if san:
        found = san_reports(err, san_pat)
        if found:
            return False, "%d %s sanitizer report(s): %s" % (len(found), san,
                          " ".join(norm(found[0]).split())[:200])
    if kind == "err":
        if rc is not None and 1 <= rc <= 127:
            return err_ok(here, name, err + out, "stopped with status %d" % rc)
        return False, "ran to status %s instead of stopping with an error" % rc
    if rc != 0:
        return False, "exit status %s" % rc
    want = norm(open(os.path.join(here, name + ".out"), encoding="utf-8").read())
    if norm(out) != want:
        return False, "output %r, expected %r" % (norm(out)[:120], want[:120])
    return True, "output matches"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compiler", required=True)
    ap.add_argument("--runtime", required=True)
    ap.add_argument("--cc", default="clang")
    ap.add_argument("--san-cc", default="gcc", help="builds sanitized runtimes and links sanitized programs")
    ap.add_argument("--runtime-src", default=None, help="runtime .c for rows that need their own build")
    ap.add_argument("--runtime-cflags", default="", help="C flags for every runtime this script builds; "
                    "-DNOVA_TAGS_ACTIVE=0 is added when NOVA_EMIT_TAGS=0 (tags are on by default since "
                    "roadmap 1.8), as the untagged programs need it")
    ap.add_argument("--work", default="_correctness_work")
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--only", default=None)
    a = ap.parse_args()
    here = os.path.dirname(os.path.abspath(a.manifest or __file__))
    a.compiler, a.work = os.path.abspath(a.compiler), os.path.abspath(a.work)
    os.makedirs(a.work, exist_ok=True)
    rows = read_manifest(a.manifest or os.path.join(here, "MANIFEST.txt"))
    if a.only:
        rows = [r for r in rows if r[0] == a.only]
    rt_obj = os.path.abspath(a.runtime)
    a.runtime_src = os.path.abspath(a.runtime_src or (rt_obj if rt_obj.endswith(".c") else
                                    os.path.join(here, "..", "..", "compiler", "nova_runtime.c")))
    a.rt_cache = {}
    a.base_cflags = a.runtime_cflags.split()
    if os.environ.get("NOVA_EMIT_TAGS", "").startswith("0") and "-DNOVA_TAGS_ACTIVE=0" not in a.base_cflags:
        a.base_cflags.append("-DNOVA_TAGS_ACTIVE=0")
    if rt_obj.endswith(".c"):
        obj = os.path.join(a.work, "nova_runtime.o")
        rc, _, err = run([a.cc, "-O2", "-w", "-c", "-o", obj, rt_obj] + a.base_cflags, LINK_S)
        if rc != 0:
            sys.exit("runtime build failed: " + norm(err)[-300:])
        rt_obj = obj
    counts = {"PASS": 0, "FAIL": 0, "XFAIL": 0, "XPASS": 0, "MISSING": 0, "SKIP": 0}
    attempted = 0
    for name, kind, status in rows:
        met, detail = check(name, kind, status, a, here, rt_obj)
        attempted += 1
        if met is None:
            verdict = "MISSING"
        elif met == "skip":
            verdict = "SKIP"
        elif met == "broken":
            verdict = "FAIL"
        elif status == "pass":
            verdict = "PASS" if met else "FAIL"
        else:
            verdict = "XPASS" if met else "XFAIL"
        counts[verdict] += 1
        print("%-6s %-24s %-4s %s" % (verdict, name, kind, " | ".join(detail.splitlines())))
    print("attempted %d of %d: %s" % (attempted, len(rows),
          ", ".join("%s %d" % kv for kv in counts.items())))
    bad = counts["FAIL"] + counts["XPASS"] + counts["MISSING"]
    if bad or attempted != len(rows) or not rows:
        print("CORRECTNESS SUITE FAILED")
        return 1
    print("CORRECTNESS SUITE PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
