#!/usr/bin/env python3
"""W-ANY census (C-01 §8.99, roadmap 2.6): W1006 fallbacks to `any`, per program and per reason.

The POSIX suite compiles every program with NOVA_WARN_ANY=1 and writes, in its result directory
(nova-compiler/test_programs/_posix_res), one compile log per program and _any_warnings.tsv (name,
W1006 count, or - when the program did not compile). This script reads them and prints the totals
and the most frequent reasons (what fell back: parameter, return value or local; and why, with
names and line numbers taken out). With --baseline it also writes the per-program counts as the
baseline the suite compares against (tools/any_warn_baseline.tsv): the suite fails when the total
over its programs grows over the baseline's.

usage: python3 tools/any_census.py [--res nova-compiler/test_programs/_posix_res] [--top 25]
                                   [--baseline tools/any_warn_baseline.tsv]
"""
import argparse
import collections
import os
import re
import sys

W = re.compile(r"^warning\[W1006\]: (.*)$", re.M)
WHAT = re.compile(r"^(parameter '[^']*'|the return value|local '[^']*') falls back to `any`: (.*?)(?: \(in (?:function '[^']*'|top-level code)\))?$")


def reason_class(reason):
    """The reason with names, kinds and line numbers taken out, except a dynamic builtin's name."""
    r = re.sub(r" \(line \d+\)", "", reason)
    r = re.split(r", joined with ", r)[0]
    m = re.match(r"the result of the dynamic builtin '([^']*)'", r)
    if m:
        return "the result of the dynamic builtin '%s'" % m.group(1)
    r = re.sub(r"'[^']*'", "'X'", r)
    return re.split(r" \(", r)[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--res", default="nova-compiler/test_programs/_posix_res")
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--baseline", default="")
    a = ap.parse_args()
    tsv = os.path.join(a.res, "_any_warnings.tsv")
    rows = []
    with open(tsv) as fh:
        for ln in fh:
            name, n = ln.rstrip("\n").split("\t")
            rows.append((name, n))
    by_what = collections.Counter()
    by_reason = collections.Counter()
    by_pair = collections.Counter()
    counted = 0
    logs = 0
    for name, n in rows:
        if not n.isdigit() or int(n) == 0:
            continue
        log = os.path.join(a.res, name + ".log")
        if not os.path.exists(log):
            continue
        logs += 1
        for w in W.findall(open(log, errors="replace").read()):
            m = WHAT.match(w)
            what = re.sub(r" '[^']*'", "", m.group(1)) if m else "?"
            rc = reason_class(m.group(2)) if m else w
            by_what[what] += 1
            by_reason[rc] += 1
            by_pair[(what, rc)] += 1
            counted += 1
    total = sum(int(n) for _, n in rows if n.isdigit())
    progs = sum(1 for _, n in rows if n.isdigit() and int(n) > 0)
    compiled = sum(1 for _, n in rows if n.isdigit())
    print("W-ANY CENSUS: %d W1006 warnings in %d of %d compiled programs (%d listed; reasons read from %d logs: %d)"
          % (total, progs, compiled, len(rows), logs, counted))
    print("by what: " + ", ".join("%s %d" % kv for kv in by_what.most_common()))
    print("top reasons:")
    for (what, rc), c in by_pair.most_common(a.top):
        print("%6d  %-16s %s" % (c, what, rc))
    if a.baseline:
        with open(a.baseline, "w") as fh:
            fh.write("# W-ANY baseline (C-01 §8.99): W1006 warnings per program of the POSIX suite; the suite fails\n")
            fh.write("# when the total over its programs grows over this. Rewrite with tools/any_census.py --baseline.\n")
            fh.write("# total %d in %d of %d compiled programs\n" % (total, progs, compiled))
            for name, n in sorted(rows):
                if n.isdigit() and int(n) > 0:
                    fh.write("%s\t%s\n" % (name, n))
        print("baseline -> " + a.baseline)
    return 0 if counted == total else 1


if __name__ == "__main__":
    sys.exit(main())
