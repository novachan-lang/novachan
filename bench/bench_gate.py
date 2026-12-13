#!/usr/bin/env python3
"""Benchmark gate: compile, link and run every bench/programs/*.nova and FAIL on any of
  - a compile, link or run failure, or a run that exceeds its time limit (killed);
  - no `BENCH <name> elapsed_ms=<n> check=<v>` line, or a check that differs from bench/expected.txt;
  - a bench with no expected value, or an expected value with no bench;
  - a fastest sample of 0 ms (the clock resolution: the bench measures nothing; make it repeat).
Timing itself is never a failure here: CI hosts are too noisy. regression_check.ps1 compares history.

usage: bench_gate.py --compiler PATH --runtime nova_runtime.c [--repeat 3] [--programs DIR]
                     [--expected FILE] [--cc clang] [--work DIR]
"""
import argparse, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LINE = re.compile(r"^BENCH (\S+) elapsed_ms=(-?\d+) check=(\S+)\s*$")


def run(cmd, timeout, cwd=None):
    """Run cmd; on timeout the child is killed (subprocess.run does kill, then waits)."""
    try:
        p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return p.returncode, p.stdout.decode(errors="replace"), p.stderr.decode(errors="replace")
    except subprocess.TimeoutExpired:
        return None, "", "timed out after %d s" % timeout
    except OSError as e:
        return None, "", "could not start: %s" % e


def read_expected(path):
    exp = {}
    with open(path) as f:
        for raw in f:
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            name, val = s.split()
            exp[name] = val
    return exp


def gate_one(name, a, work):
    """Returns (ok, message)."""
    src = os.path.join(a.programs, name + ".nova")
    ll = os.path.join(work, name + ".ll")
    exe = os.path.join(work, name + ".bin")
    rc, out, err = run([a.compiler, src, ll], 120)
    if rc != 0 or not os.path.exists(ll):
        return False, "compile failed (%s): %s" % (rc, (err or out).strip()[-300:])
    rc, out, err = run([a.cc, "-O2", "-o", exe, ll, a.runtime, "-lpthread", "-ldl", "-lm", "-w"], 300)
    if rc != 0:
        return False, "link failed (%s): %s" % (rc, err.strip()[-300:])
    samples = []
    check = None
    for rep in range(a.repeat):
        rc, out, err = run([exe], 60, cwd=work)
        if rc != 0:
            return False, "run %d failed (%s): %s" % (rep + 1, rc, (err or out).strip()[-300:])
        m = [LINE.match(x) for x in out.splitlines()]
        m = [x for x in m if x]
        if len(m) != 1 or m[0].group(1) != name:
            return False, "run %d: expected one `BENCH %s elapsed_ms=<n> check=<v>` line" % (rep + 1, name)
        if check is not None and m[0].group(3) != check:
            return False, "check changed between runs: %s then %s" % (check, m[0].group(3))
        check = m[0].group(3)
        samples.append(int(m[0].group(2)))
    fastest = min(samples)
    if check != a.exp[name]:
        return False, "wrong answer: check=%s, expected %s" % (check, a.exp[name])
    if fastest <= 0:
        return False, "fastest sample is %d ms: the bench measures nothing; make it repeat its work" % fastest
    return True, "min of %d %s ms" % (len(samples), samples)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compiler", required=True)
    ap.add_argument("--runtime", required=True)
    ap.add_argument("--programs", default=os.path.join(HERE, "programs"))
    ap.add_argument("--expected", default=os.path.join(HERE, "expected.txt"))
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--cc", default="clang")
    ap.add_argument("--work", default=None)
    a = ap.parse_args()
    a.compiler = os.path.abspath(a.compiler)
    a.runtime = os.path.abspath(a.runtime)
    a.exp = read_expected(a.expected)
    names = sorted(f[:-5] for f in os.listdir(a.programs) if f.endswith(".nova"))
    a.programs = os.path.abspath(a.programs)
    work = os.path.abspath(a.work or tempfile.mkdtemp(prefix="nova_bench_"))
    os.makedirs(work, exist_ok=True)
    fails = []
    for n in sorted(set(a.exp) - set(names)):
        fails.append("%s: listed in %s but there is no %s.nova" % (n, os.path.basename(a.expected), n))
    attempted = 0
    for n in names:
        if n not in a.exp:
            fails.append("%s: no expected check in %s" % (n, os.path.basename(a.expected)))
            continue
        attempted += 1
        ok, msg = gate_one(n, a, work)
        print("%s %s: %s" % ("PASS" if ok else "FAIL", n, msg), flush=True)
        if not ok:
            fails.append("%s: %s" % (n, msg))
    print("=== bench gate: attempted %d of %d benches, %d failure(s) ===" % (attempted, len(names), len(fails)))
    for f in fails:
        print("FAIL " + f)
    sys.exit(1 if fails or attempted != len(names) or attempted == 0 else 0)


if __name__ == "__main__":
    main()
