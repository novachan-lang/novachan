#!/usr/bin/env python3
"""NOVA against C on the bench/programs set (each has a counterpart in bench/c/).

Builds each NOVA bench with `nova build` and its C counterpart with clang -O2, runs each --reps
times, and prints the best whole-process wall time of each, the ratio, and whether both printed the
same check= value as bench/expected.txt. Wall time includes process start-up (about 1 ms), so a row
whose C time is under 5 ms is reported but not counted against the 1.2x target.

Usage: vs_c.py --nova NOVA [--reps 7] [--work DIR] [--json OUT]
"""
import argparse, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))


def best(cmd, reps):
    t_best, out = None, ""
    for _ in range(reps):
        t = time.perf_counter()
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=120)
        dt = time.perf_counter() - t
        if r.returncode != 0:
            raise SystemExit("%s exited %d" % (cmd[0], r.returncode))
        out = r.stdout
        t_best = dt if t_best is None else min(t_best, dt)
    m = re.search(r"check=(-?\d+)", out)
    return t_best, (m.group(1) if m else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nova", required=True)
    ap.add_argument("--reps", type=int, default=7)
    ap.add_argument("--work", default="/tmp/nova_vs_c")
    ap.add_argument("--json")
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    expected = {}
    for l in open(os.path.join(HERE, "expected.txt")):
        p = l.split()
        if len(p) == 2 and not l.startswith("#"):
            expected[p[0]] = p[1]
    rows, bad = [], 0
    for f in sorted(os.listdir(os.path.join(HERE, "c"))):
        if not f.endswith(".c"):
            continue
        name = f[:-2]
        nsrc = os.path.join(HERE, "programs", name + ".nova")
        nexe, cexe = os.path.join(a.work, name + "_nova"), os.path.join(a.work, name + "_c")
        subprocess.run(["clang", "-O2", "-o", cexe, os.path.join(HERE, "c", f)], check=True)
        r = subprocess.run([a.nova, "build", nsrc, "-o", nexe], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if r.returncode != 0 or not os.path.exists(nexe):
            print("build failed: %s\n%s" % (name, r.stdout[-2000:])); bad += 1; continue
        tn, kn = best([nexe], a.reps)
        tc, kc = best([cexe], a.reps)
        ok = kn == expected.get(name) and kc == expected.get(name)
        bad += 0 if ok else 1
        rows.append({"bench": name, "nova_ms": round(tn * 1000, 1), "c_ms": round(tc * 1000, 1),
                     "ratio": round(tn / tc, 2), "check_ok": ok, "counted": tc * 1000 >= 5})
    print("| Bench | NOVA | C (clang -O2) | NOVA / C | Check |")
    print("| --- | --- | --- | --- | --- |")
    for r in rows:
        note = "" if r["counted"] else " (C under 5 ms: start-up dominates)"
        print("| %s | %.1f ms | %.1f ms | %.2fx%s | %s |" % (r["bench"], r["nova_ms"], r["c_ms"], r["ratio"], note,
                                                          "ok" if r["check_ok"] else "WRONG"))
    if a.json:
        json.dump(rows, open(a.json, "w"), indent=1)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
