#!/usr/bin/env python3
"""Turn run_compare.sh output into the phase 5 gate table (markdown).

usage: run_compare.sh ... | gate_table.py [--strict]
Gate (ROADMAP phase 5): spawn_100k time <= 2x Go and peak RSS <= 1x Go; each channel program <= 1.5x Go.
Medians are compared. --strict exits 1 when a row fails (off by default: shared CI runners are noisy).
"""
import re, sys

rows = {}
for line in sys.stdin:
    m = re.match(r"(\S+) (go|nova)\s+runs=\d+ wall_min=([\d.]+) wall_med=([\d.]+) rss_min_kb=(\d+) rss_med_kb=(\d+) fails=(\d+)", line)
    if m:
        rows.setdefault(m.group(1), {})[m.group(2)] = (float(m.group(4)), int(m.group(6)), int(m.group(7)))

limits = [("spawn_100k", "time", 2.0), ("spawn_100k", "rss", 1.0),
          ("chan_unbuf", "time", 1.5), ("chan_buf1024", "time", 1.5), ("chan_mpmc_4x4", "time", 1.5)]
print("| program | Go | NOVA | NOVA / Go | gate | result |")
print("|---|---|---|---|---|---|")
bad = 0
for prog, what, lim in limits:
    r = rows.get(prog, {})
    if "go" not in r or "nova" not in r or r["go"][2] or r["nova"][2]:
        print("| %s %s | - | - | - | <= %gx | missing or failed run |" % (prog, what, lim)); bad += 1; continue
    i = 0 if what == "time" else 1
    g, n = r["go"][i], r["nova"][i]
    ratio = n / g if g else float("inf")
    ok = ratio <= lim
    bad += 0 if ok else 1
    fmt = (lambda v: "%.3f s" % v) if what == "time" else (lambda v: "%.0f MB" % (v / 1024))
    print("| %s %s | %s | %s | %.2fx | <= %gx | %s |" % (prog, what, fmt(g), fmt(n), ratio, lim, "pass" if ok else "FAIL"))
sys.exit(1 if bad and "--strict" in sys.argv else 0)
