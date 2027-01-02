#!/usr/bin/env python3
"""Null safety stage 1 census (C-01 §8.88): W1005 null warnings per source file.

Runs `<compiler> check <file>` (parse + type check, no codegen) on every .nova file under the
given roots and writes a TSV: `#` lines with the totals per root, then one row per file that warns
(path, W1005 count, check status); a file not listed has none. Stage 1 only warns, so the counts are
a record of how much code a later stage would flag; they never fail the build.

usage: python3 tools/null_census.py --compiler <nova> [--home <NOVA_HOME>] [--out tools/null_warn_counts.tsv]
                                    [--jobs N] [root ...]
Default roots: nova-compiler/test_programs, std, forge, prism. Each check is killed after
--timeout seconds (default 60).
"""
import argparse
import concurrent.futures
import os
import re
import subprocess
import sys

W = re.compile(rb"^warning\[W1005\]", re.M)
DEFAULT_ROOTS = ["nova-compiler/test_programs", "std", "forge", "prism"]


def check(compiler, home, timeout, path):
    env = dict(os.environ, NOVA_NO_CACHE="1")
    if home:
        env["NOVA_HOME"] = home
    try:
        p = subprocess.run([compiler, "check", os.path.basename(path)], cwd=os.path.dirname(path) or ".",
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        out, status = p.stdout, ("ok" if p.returncode == 0 else "error")
    except subprocess.TimeoutExpired as e:  # subprocess.run kills the child on timeout
        out, status = e.stdout or b"", "timeout"
    return path, len(W.findall(out)), status


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compiler", required=True)
    ap.add_argument("--home", default="")
    ap.add_argument("--out", default="tools/null_warn_counts.tsv")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("roots", nargs="*", default=DEFAULT_ROOTS)
    a = ap.parse_args()
    compiler = os.path.abspath(a.compiler)
    files = []
    for root in a.roots:
        for d, _, names in os.walk(root):
            files += [os.path.join(d, n) for n in sorted(names) if n.endswith(".nova")]
    files.sort()
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as ex:
        rows = list(ex.map(lambda f: check(compiler, a.home, a.timeout, os.path.abspath(f)), files))
    cwd = os.getcwd()
    lines = []
    for root in a.roots:
        rr = [r for r in rows if os.path.relpath(r[0], cwd).startswith(root.rstrip("/") + "/")]
        lines.append("%s: %d warnings in %d of %d files" % (root, sum(r[1] for r in rr),
                                                            sum(1 for r in rr if r[1] > 0), len(rr)))
    lines.append("NULL CENSUS: %d W1005 warnings in %d of %d files (attempted=%d expected=%d)"
                 % (sum(r[1] for r in rows), sum(1 for r in rows if r[1] > 0), len(rows), len(rows), len(files)))
    with open(a.out, "w") as fh:
        fh.writelines("# %s\n" % ln for ln in lines)
        fh.write("path\tw1005\tcheck\n")
        for path, n, status in rows:
            if n > 0:
                fh.write("%s\t%d\t%s\n" % (os.path.relpath(path, cwd), n, status))
    print("\n".join(lines) + " -> " + a.out)
    return 0 if len(rows) == len(files) else 1


if __name__ == "__main__":
    sys.exit(main())
