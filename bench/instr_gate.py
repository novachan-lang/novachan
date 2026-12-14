#!/usr/bin/env python3
"""Speed gate (roadmap 0.1): every bench/programs/*.nova is built by a BASE compiler+runtime and by
the NEW one, run once each under valgrind (cachegrind, cache simulation off), and the NEW build FAILS
when it executes more than --max-ratio times the base's instructions. Instruction counts are
deterministic to about 0.1% run to run (the hash seed is the only noise), unlike wall time on a
shared CI host, so a 10% slowdown is visible. Also fails on any compile/link/run failure, a missing
`Ir` count, a NEW check that differs from bench/expected.txt, attempted != listed, or no bench
compared at all. A BASE check that differs from expected.txt means the base itself was wrong under
valgrind (valgrind loads the image at a low address, which once exposed an int-read-as-text bug);
that bench is reported and not compared, since a wrong program's speed is no baseline.

usage: instr_gate.py --base-compiler P --base-runtime nova_runtime.c|.o --compiler P --runtime R
                     [--max-ratio 1.10] [--programs DIR] [--expected FILE] [--cc clang] [--work DIR]
"""
import argparse, os, re, sys
from bench_gate import run, read_expected, LINE, HERE

IREFS = re.compile(r"I\s+refs:\s+([\d,]+)")


def runtime_obj(cc, path, work, tag):
    """A .c runtime is compiled once to an object; an object is used as is."""
    if not path.endswith(".c"):
        return path, None
    obj = os.path.join(work, "rt_%s.o" % tag)
    rc, out, err = run([cc, "-O2", "-w", "-c", "-o", obj, path], 600)
    return (obj, None) if rc == 0 else (None, "runtime build failed: " + err.strip()[-300:])


def measure(name, compiler, rt, cc, programs, work, tag):
    """Returns (instructions, check, error)."""
    src = os.path.join(programs, name + ".nova")
    ll = os.path.join(work, "%s.%s.ll" % (name, tag))
    exe = os.path.join(work, "%s.%s.bin" % (name, tag))
    rc, out, err = run([compiler, src, ll], 120)
    if rc != 0 or not os.path.exists(ll):
        return None, None, "%s compile failed (%s): %s" % (tag, rc, (err or out).strip()[-200:])
    rc, out, err = run([cc, "-O2", "-o", exe, ll, rt, "-lpthread", "-ldl", "-lm", "-w"], 300)
    if rc != 0:
        return None, None, "%s link failed (%s): %s" % (tag, rc, err.strip()[-200:])
    rc, out, err = run(["valgrind", "--tool=cachegrind", "--cache-sim=no",
                        "--cachegrind-out-file=/dev/null", exe], 600, cwd=work)
    if rc != 0:
        return None, None, "%s run failed (%s): %s" % (tag, rc, (err or out).strip()[-200:])
    m = IREFS.search(err)
    lines = [LINE.match(x) for x in out.splitlines()]
    lines = [x for x in lines if x]
    if not m or len(lines) != 1:
        return None, None, "%s: no instruction count or no BENCH line" % tag
    return int(m.group(1).replace(",", "")), lines[0].group(3), None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-compiler", required=True)
    ap.add_argument("--base-runtime", required=True)
    ap.add_argument("--compiler", required=True)
    ap.add_argument("--runtime", required=True)
    ap.add_argument("--max-ratio", type=float, default=1.10)
    ap.add_argument("--programs", default=os.path.join(HERE, "programs"))
    ap.add_argument("--expected", default=os.path.join(HERE, "expected.txt"))
    ap.add_argument("--cc", default="clang")
    ap.add_argument("--work", default="_instr_work")
    a = ap.parse_args()
    work, programs = os.path.abspath(a.work), os.path.abspath(a.programs)
    os.makedirs(work, exist_ok=True)
    names = sorted(f[:-5] for f in os.listdir(programs) if f.endswith(".nova"))
    builds = []
    for tag, comp, rtp in (("base", a.base_compiler, a.base_runtime), ("new", a.compiler, a.runtime)):
        obj, err = runtime_obj(a.cc, os.path.abspath(rtp), work, tag)
        if err:
            print("INSTR GATE FAILED: %s %s" % (tag, err))
            return 1
        builds.append((tag, os.path.abspath(comp), obj))
    exp = read_expected(a.expected)
    bad = attempted = compared = 0
    print("%-20s %15s %15s %7s" % ("bench", "base Ir", "new Ir", "ratio"))
    for name in names:
        attempted += 1
        res = [measure(name, comp, obj, a.cc, programs, work, tag) for tag, comp, obj in builds]
        errs = [e for _, _, e in res if e]
        if name not in exp:
            errs.append("no expected check in %s" % os.path.basename(a.expected))
        if errs:
            bad += 1
            print("%-20s FAIL %s" % (name, "; ".join(errs)))
            continue
        (bi, bc, _), (ni, nc, _) = res
        ratio = ni / bi if bi else float("inf")
        verdict = "ok"
        if nc != exp[name]:
            verdict = "FAIL wrong answer under valgrind: check=%s, expected %s" % (nc, exp[name])
        elif bc != exp[name]:
            verdict = "not compared: the base answers %s under valgrind, expected %s" % (bc, exp[name])
        elif ratio > a.max_ratio:
            verdict = "FAIL slower than %.2fx the base" % a.max_ratio
        bad += verdict.startswith("FAIL")
        compared += verdict == "ok" or verdict.startswith("FAIL slower")
        print("%-20s %15d %15d %7.3f %s" % (name, bi, ni, ratio, verdict))
    print("attempted %d of %d, compared %d" % (attempted, len(names), compared))
    if bad or attempted != len(names) or not compared:
        print("INSTR GATE FAILED")
        return 1
    print("INSTR GATE PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
