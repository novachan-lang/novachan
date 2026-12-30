#!/usr/bin/env python3
"""Run a command N times; print min/median wall time and peak RSS (ru_maxrss from wait4).

usage: measure.py [--runs 5] [--timeout 60] [--env K=V ...] -- cmd args...
Prints: runs=<n> wall_min=<s> wall_med=<s> rss_min_kb=<k> rss_med_kb=<k> fails=<n> | <last BENCH line>
(/usr/bin/time -v is not installed everywhere; wait4 reports the same peak RSS.)
"""
import os, statistics, sys, tempfile, time

def run_once(cmd, env, tmo):
    with tempfile.TemporaryFile() as out:
        pid = os.fork()
        if pid == 0:
            try:
                os.dup2(out.fileno(), 1)
                fd = os.open(os.devnull, os.O_WRONLY); os.dup2(fd, 2)
                os.execvpe(cmd[0], cmd, env)
            finally:
                os._exit(127)
        t0 = time.monotonic()
        while True:
            r, status, ru = os.wait4(pid, os.WNOHANG)
            if r:
                break
            if time.monotonic() - t0 > tmo:
                os.kill(pid, 9); os.wait4(pid, 0)
                return None, None, "timeout"
            time.sleep(0.001)
        wall = time.monotonic() - t0
        out.seek(0)
        bench = [l for l in out.read().decode(errors="replace").splitlines() if l.startswith("BENCH")]
        if not (os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0) or not bench:
            return None, None, "status=%d no BENCH line" % status if not bench else "status=%d" % status
        return wall, ru.ru_maxrss, bench[-1]

def main():
    a = sys.argv[1:]
    runs, tmo, env = 5, 60.0, dict(os.environ)
    while a and a[0] != "--":
        if a[0] == "--runs": runs = int(a[1]); a = a[2:]
        elif a[0] == "--timeout": tmo = float(a[1]); a = a[2:]
        elif a[0] == "--env": k, v = a[1].split("=", 1); env[k] = v; a = a[2:]
        else: sys.exit("unknown option " + a[0])
    cmd = a[1:]
    walls, rss, fails, last = [], [], 0, ""
    for _ in range(runs):
        w, m, info = run_once(cmd, env, tmo)
        last = info
        if w is None: fails += 1
        else: walls.append(w); rss.append(m)
    f = lambda xs, g: ("%.3f" % g(xs)) if xs else "NA"
    k = lambda xs, g: ("%d" % g(xs)) if xs else "NA"
    print("runs=%d wall_min=%s wall_med=%s rss_min_kb=%s rss_med_kb=%s fails=%d | %s" % (
        runs, f(walls, min), f(walls, statistics.median), k(rss, min), k(rss, statistics.median), fails, last))
    sys.exit(1 if fails else 0)

if __name__ == "__main__":
    main()
