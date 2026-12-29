#!/usr/bin/env python3
"""Roadmap 0.2: the 9 study benchmarks, NOVA against C, Rust and Go on one machine.

Builds every program, runs each one --reps times (best wall time, peak RSS of that process), checks
that each language printed the same answer, and writes a markdown table (to stdout and, in GitHub
Actions, to the job summary) plus a JSON record.

What fails the run:
  - a build or run error, a timeout, or a non-zero exit, in any language;
  - C, Rust and Go disagreeing with each other on a row (then the reference itself is wrong);
  - NOVA printing a different answer than the reference, unless the row is marked known_wrong;
  - a known_wrong row that now prints the right answer (update the row, as an XPASS in the
    correctness suite is handled);
  - attempted != expected.
Timing never fails the run: shared CI machines are too noisy for a wall-time gate, and the slowdown
gate (bench/instr_gate.py) already guards NOVA against its own previous build by instruction count.
The table is the record that performance claims in the docs cite (roadmap 7.5).

Usage: ci_bench.py --compiler NOVA --runtime-obj RT.o [--reps 3] [--work DIR] [--json OUT] [--only RE] [--cap-mb N]
                   [--nova-dir nova_noann]
--nova-dir picks the NOVA sources: nova/ (default, the study's programs) or nova_noann/ (the same
programs with every parameter and return annotation removed; the Phase 2 gate runs both).
"""
import argparse, json, os, re, select, shutil, signal, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))

# name, NOVA source, argument for the C/Rust/Go programs (None: that language has no version),
# known_wrong reason or None. The answer compared is the last line each program prints.
ROWS = [
    ("fib(35), typed ints",                 "fib.nova",       "fib",      None),
    ("float sum 1M x 50, list<float>",      "floatsum2.nova", "floatsum", None),
    ("float sum 1M x 50, untyped list",     "floatsum.nova",  "floatsum", None),
    ("dict, 500k string inserts+lookups",   "dict.nova",      "dict",     None),
    ("string append, 50k",                  "strcat2.nova",   "strcat 50000", None),
    ("structs, 20M add(P, P)",              "structs.nova",   "structs",  None),
    ("generic add() with ints and floats",  "generic.nova",   "generic",  None),
    ("channel, 1M messages",                "chan.nova",      "chan",     None),
    ("spawn 100k tasks",                    "spawn.nova",     "spawn",    None),
]
LANGS = ["c", "rust", "go"]
# Rows a language has no program for (the study left these cells empty).
MISSING = {("c", "chan"), ("c", "spawn"), ("rust", "spawn")}


MEM_CAP_MB = 12288   # a GitHub runner has 16 GB; a program past this is killed, not left to take the job down


def run_timed(cmd, timeout, cwd=None, cap_mb=MEM_CAP_MB):
    """Run cmd once. Returns (rc, stdout, stderr, secs, maxrss_kb); rc is None when it was killed
    (stderr then says why). The wait is on a pidfd, so the time is exact; every 20 ms the resident
    size is read and the whole process group is killed past cap_mb. maxrss is this process's own,
    from wait4."""
    import tempfile
    with tempfile.TemporaryFile() as fo, tempfile.TemporaryFile() as fe:
        t0 = time.perf_counter()
        p = subprocess.Popen(cmd, cwd=cwd, stdout=fo, stderr=fe, start_new_session=True)
        fd = os.pidfd_open(p.pid)
        why = ""
        try:
            while True:
                r, _, _ = select.select([fd], [], [], 0.02)
                if r:
                    break
                if time.perf_counter() - t0 > timeout:
                    why = "timeout"
                elif rss_mb(p.pid) > cap_mb:
                    why = f"over {cap_mb} MB"
                if why:
                    os.killpg(p.pid, signal.SIGKILL)
                    break
            _, status, ru = os.wait4(p.pid, 0)
        finally:
            os.close(fd)
        secs = time.perf_counter() - t0
        p.returncode = os.waitstatus_to_exitcode(status)
        fo.seek(0); fe.seek(0)
        out, err = fo.read().decode(errors="replace"), fe.read().decode(errors="replace")
    if why:
        return None, out, why, secs, ru.ru_maxrss
    return p.returncode, out, err, secs, ru.ru_maxrss


def rss_mb(pid):
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 0


def last_line(s):
    lines = [l.strip() for l in s.strip().splitlines() if l.strip()]
    return lines[-1] if lines else ""


def same_answer(a, b):
    """Integers must match exactly; floats to 9 significant digits (formatting differs)."""
    if a == b:
        return True
    if re.fullmatch(r"-?\d+", a) and re.fullmatch(r"-?\d+", b):
        return False
    try:
        x, y = float(a), float(b)
    except ValueError:
        return False
    return abs(x - y) <= 1e-9 * max(1.0, abs(x), abs(y))


def build_all(args, work, log):
    """Returns {lang: [cmd prefix]} for the languages that built, logging every failure."""
    ok = {}
    c_bin = os.path.join(work, "c_all")
    rc, _, err, _, _ = run_timed(["clang", "-O2", "-o", c_bin, os.path.join(HERE, "c", "all.c")], 300)
    if rc == 0: ok["c"] = [c_bin]
    else: log.append(f"C build failed: {err.strip()[:300]}")
    r_bin = os.path.join(work, "rust_main")
    rc, _, err, _, _ = run_timed(["rustc", "-O", "-o", r_bin, os.path.join(HERE, "rust", "main.rs")], 600)
    if rc == 0: ok["rust"] = [r_bin]
    else: log.append(f"Rust build failed: {err.strip()[:300]}")
    gdir = os.path.join(work, "go")
    os.makedirs(gdir, exist_ok=True)
    for name in ("main", "sp"):
        src = os.path.join(gdir, name)
        os.makedirs(src, exist_ok=True)
        shutil.copy(os.path.join(HERE, "go", name + ".go"), os.path.join(src, "main.go"))
        env_bin = os.path.join(work, "go_" + name)
        rc, _, err, _, _ = run_timed(["go", "build", "-o", env_bin, "main.go"], 600, cwd=src)
        if rc != 0: log.append(f"Go build ({name}) failed: {err.strip()[:300]}")
    if os.path.exists(os.path.join(work, "go_main")): ok["go"] = [os.path.join(work, "go_main")]
    return ok


def lang_cmd(lang, prefix, arg, work):
    if lang == "go" and arg == "spawn":
        return [os.path.join(work, "go_sp")]
    return prefix + arg.split()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compiler", required=True)
    ap.add_argument("--runtime-obj", required=True)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--work", default="/tmp/nova_ci_bench")
    ap.add_argument("--json", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--cc", default="clang")
    ap.add_argument("--cap-mb", type=int, default=MEM_CAP_MB)
    ap.add_argument("--nova-dir", default="nova")
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    log = []
    langs = build_all(a, a.work, log)

    rows = [r for r in ROWS if not a.only or re.search(a.only, r[0])]
    results, bad, attempted = [], [], 0
    for name, src, arg, known_wrong in rows:
        attempted += 1
        rec = {"name": name, "known_wrong": known_wrong, "langs": {}}
        # NOVA
        base = os.path.join(a.work, os.path.splitext(src)[0])
        rc, _, err, _, _ = run_timed([a.compiler, os.path.join(HERE, a.nova_dir, src), base + ".ll"], 600)
        if rc == 0:
            rc, _, err, _, _ = run_timed([a.cc, "-O2", "-w", "-o", base + ".bin", base + ".ll",
                                          a.runtime_obj, "-lpthread", "-ldl", "-lm"], 600)
        cmds = {}
        if rc == 0: cmds["nova"] = [base + ".bin"]
        else: rec["langs"]["nova"] = {"error": "build: " + err.strip()[:300]}
        for lang in LANGS:
            if (lang, arg.split()[0]) in MISSING:
                continue
            if lang not in langs:
                rec["langs"][lang] = {"error": "not built"}
                continue
            cmds[lang] = lang_cmd(lang, langs[lang], arg, a.work)
        for lang, cmd in cmds.items():
            best, out, why, rss = None, "", "", 0
            for _ in range(a.reps):
                rc, o, err, secs, maxrss = run_timed(cmd, 300, cap_mb=a.cap_mb)
                if rc != 0:
                    why = err if rc is None else f"exit {rc}: {err.strip()[:200]}"
                    break
                best = secs if best is None else min(best, secs)
                rss = max(rss, maxrss)
                out = last_line(o)
            if why:
                rec["langs"][lang] = {"error": why}
                continue
            rec["langs"][lang] = {"ms": round(best * 1000, 1), "rss_mb": round(rss / 1024, 1), "answer": out}
        # Reference answer: every non-NOVA language that ran must agree.
        refs = {l: v["answer"] for l, v in rec["langs"].items() if l != "nova" and "answer" in v}
        ref = next(iter(refs.values()), None)
        for l, v in refs.items():
            if not same_answer(v, ref):
                bad.append(f"{name}: reference languages disagree ({refs})")
                break
        for l, v in rec["langs"].items():
            if "error" in v:
                bad.append(f"{name} [{l}]: {v['error']}")
        nv = rec["langs"].get("nova", {})
        if "answer" in nv and ref is not None:
            right = same_answer(nv["answer"], ref)
            rec["nova_right"] = right
            if not right and not known_wrong:
                bad.append(f"{name}: NOVA printed {nv['answer']}, reference {ref}")
            if right and known_wrong:
                bad.append(f"{name}: marked known_wrong but NOVA is now right; update ROWS")
        elif "answer" in nv:
            bad.append(f"{name}: no reference language ran")
        results.append(rec)

    # Table
    def cell(rec, l):
        v = rec["langs"].get(l)
        if v is None: return ""
        if "error" in v: return "error: " + v["error"][:40]
        s = f"{v['ms']:.0f} ms"
        if v.get("rss_mb") is not None and v["rss_mb"] >= 50: s += f" ({v['rss_mb']:.0f} MB)"
        if l == "nova" and rec.get("nova_right") is False: s = "wrong answer"
        return s
    def ratio(rec):
        n = rec["langs"].get("nova", {})
        if "ms" not in n or rec.get("nova_right") is False: return ""
        best = [rec["langs"][l]["ms"] for l in LANGS if "ms" in rec["langs"].get(l, {})]
        return f"{n['ms'] / max(min(best), 0.1):.2f}x" if best else ""
    lines = ["| Program | NOVA | C | Rust | Go | NOVA / fastest |", "| --- | --- | --- | --- | --- | --- |"]
    for rec in results:
        lines.append("| " + " | ".join([rec["name"]] + [cell(rec, l) for l in ["nova"] + LANGS] + [ratio(rec)]) + " |")
    table = "\n".join(lines)
    print(table)
    for l in log: print("note: " + l)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write("### NOVA (%s/) vs C, Rust, Go (roadmap 0.2; best of %d, wall time)\n\n%s\n\n" % (a.nova_dir, a.reps, table))
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"reps": a.reps, "rows": results, "notes": log}, f, indent=1)

    print(f"\nCROSS-LANGUAGE BENCH: attempted {attempted} of {len(rows)}, problems {len(bad)}")
    for b in bad: print("  " + b)
    if attempted != len(rows) or not rows:
        print("FAIL: attempted != expected"); return 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
