#!/usr/bin/env python3
"""Phase 0 gate self-test: proves on every push that the two bench gates can turn CI red.

1. Planted wrong checksum: bench_gate.py runs one bench against an expected value off by one and
   must FAIL; with the right value it must PASS (so the failure is the checksum, not the setup).
2. Planted slowdown: a copy of the runtime gets a constructor that burns a measured number of extra
   instructions, sized to make the bench 12-20% slower. instr_gate.py must FAIL that build against the
   untouched runtime, and must PASS the untouched runtime against itself.

usage: gate_selftest.py --compiler P --runtime nova_runtime.c [--bench string_concat_10k] [--work DIR]
Exit 0 only when every expectation above holds.
"""
import argparse
import os
import shutil
import sys

from bench_gate import run, read_expected, HERE
import instr_gate

PLANT = """
/* gate_selftest: planted slowdown, never part of a real build */
__attribute__((constructor)) static void nova_gate_selftest_plant(void) {
    for (volatile long nova_plant_i = 0; nova_plant_i < %dL; nova_plant_i++) { }
}
"""


def build_rt(cc, src_text, work, tag):
    c = os.path.join(work, "rt_%s.c" % tag)
    with open(c, "w") as f:
        f.write(src_text)
    obj = os.path.join(work, "rt_%s.o" % tag)
    rc, out, err = run([cc, "-O2", "-w", "-c", "-o", obj, c], 900)
    if rc != 0:
        sys.exit("SELFTEST BROKEN: runtime %s did not build: %s" % (tag, err.strip()[-300:]))
    return obj


def gate(argv_mod, argv):
    """Run a gate's main() with argv; returns its exit status."""
    saved = sys.argv
    sys.argv = [argv_mod.__file__] + argv
    try:
        return argv_mod.main()
    except SystemExit as e:              # bench_gate.main() ends with sys.exit
        return e.code if isinstance(e.code, int) else 1
    finally:
        sys.argv = saved


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compiler", required=True)
    ap.add_argument("--runtime", required=True, help="nova_runtime.c")
    ap.add_argument("--bench", default="string_concat_10k")
    ap.add_argument("--cc", default="clang")
    ap.add_argument("--work", default="_gate_selftest")
    a = ap.parse_args()
    work = os.path.abspath(a.work)
    shutil.rmtree(work, ignore_errors=True)
    progs = os.path.join(work, "programs")
    os.makedirs(progs)
    shutil.copy(os.path.join(HERE, "programs", a.bench + ".nova"), progs)
    right = read_expected(os.path.join(HERE, "expected.txt"))[a.bench]
    import bench_gate
    failures = []

    def expected_file(tag, value):
        p = os.path.join(work, "expected_%s.txt" % tag)
        with open(p, "w") as f:
            f.write("%s %s\n" % (a.bench, value))
        return p

    # 1. planted wrong checksum
    common = ["--compiler", os.path.abspath(a.compiler), "--runtime", os.path.abspath(a.runtime),
              "--programs", progs, "--repeat", "1", "--cc", a.cc]
    wrong = str(int(right) + 1)
    if gate(bench_gate, common + ["--expected", expected_file("wrong", wrong),
                                  "--work", os.path.join(work, "bg_wrong")]) == 0:
        failures.append("bench gate PASSED with a planted wrong checksum (%s)" % wrong)
    if gate(bench_gate, common + ["--expected", expected_file("right", right),
                                  "--work", os.path.join(work, "bg_right")]) != 0:
        failures.append("bench gate FAILED with the right checksum (control)")

    # 2. planted slowdown, sized from measurements
    src = open(os.path.abspath(a.runtime), encoding="utf-8", errors="replace").read()
    base_rt = build_rt(a.cc, src, work, "base")
    probe_n = 1000000
    probe_rt = build_rt(a.cc, src + PLANT % probe_n, work, "probe")
    comp = os.path.abspath(a.compiler)
    base_i, _, e1 = instr_gate.measure(a.bench, comp, base_rt, a.cc, progs, work, "m_base")
    probe_i, _, e2 = instr_gate.measure(a.bench, comp, probe_rt, a.cc, progs, work, "m_probe")
    if e1 or e2 or not base_i or probe_i <= base_i:
        sys.exit("SELFTEST BROKEN: could not size the plant: %s %s %s %s" % (e1, e2, base_i, probe_i))
    per_iter = (probe_i - base_i) / probe_n
    n = int(0.15 * base_i / per_iter)
    slow_rt = build_rt(a.cc, src + PLANT % n, work, "slow")
    slow_i, _, e3 = instr_gate.measure(a.bench, comp, slow_rt, a.cc, progs, work, "m_slow")
    ratio = (slow_i or 0) / base_i
    print("plant: %d iterations of %.2f instructions; bench %d -> %s instructions, ratio %.3f"
          % (n, per_iter, base_i, slow_i, ratio))
    if e3 or not (1.10 < ratio < 1.25):
        failures.append("planted slowdown is %.3fx, outside 1.10-1.25 (%s)" % (ratio, e3))
    ig = ["--base-compiler", comp, "--compiler", comp, "--programs", progs,
          "--expected", expected_file("right2", right), "--cc", a.cc]
    if gate(instr_gate, ig + ["--base-runtime", base_rt, "--runtime", slow_rt,
                              "--work", os.path.join(work, "ig_slow")]) == 0:
        failures.append("slowdown gate PASSED a %.3fx slower build" % ratio)
    if gate(instr_gate, ig + ["--base-runtime", base_rt, "--runtime", base_rt,
                              "--work", os.path.join(work, "ig_same")]) != 0:
        failures.append("slowdown gate FAILED the same build against itself (control)")

    for f in failures:
        print("SELFTEST FAIL: " + f)
    print("GATE SELFTEST %s" % ("FAILED" if failures else "PASSED"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
