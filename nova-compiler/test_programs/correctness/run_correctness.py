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
The suite also fails when any row's files are missing or when attempted != listed.
Every compiler, clang and program run is killed on timeout.
"""
import argparse, os, re, subprocess, sys

COMPILE_S, LINK_S, RUN_S = 120, 300, 20


def run(cmd, timeout, cwd=None):
    """Return (rc, stdout, stderr); rc is None on timeout or when the program can't start."""
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=timeout)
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
    rc, out, err = run([a.compiler, src, ll], COMPILE_S, cwd=here)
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
    extra = []
    link_file = os.path.join(here, name + ".link")
    if sys.platform.startswith("linux") and os.path.isfile(link_file):
        extra = open(link_file).read().split()
    rc, out, err = run([a.cc, "-O1", "-w"] + extra + ["-o", exe, ll, rt_obj, "-lpthread", "-ldl", "-lm"], LINK_S)
    if rc != 0:
        return False, "link failed: " + norm(err)[-200:]
    rc, out, err = run([exe], RUN_S, cwd=a.work)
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
    if rt_obj.endswith(".c"):
        obj = os.path.join(a.work, "nova_runtime.o")
        rc, _, err = run([a.cc, "-O2", "-w", "-c", "-o", obj, rt_obj], LINK_S)
        if rc != 0:
            sys.exit("runtime build failed: " + norm(err)[-300:])
        rt_obj = obj
    counts = {"PASS": 0, "FAIL": 0, "XFAIL": 0, "XPASS": 0, "MISSING": 0}
    attempted = 0
    for name, kind, status in rows:
        met, detail = check(name, kind, status, a, here, rt_obj)
        attempted += 1
        if met is None:
            verdict = "MISSING"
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
