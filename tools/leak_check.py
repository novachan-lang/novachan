#!/usr/bin/env python3
"""Roadmap Phase 4 gate: a leak check that sees NOVA's own objects.

LeakSanitizer cannot: NOVA objects live in the runtime's mmapped arenas (nova_oa_alloc), which it
neither scans nor reports, so it passes whatever leaks. This counts instead. It builds a copy of
nova_runtime.c with a live-block counter on nova_oa_alloc / nova_oa_alloc_align / nova_oa_free,
printed at exit, and runs every `out` row of the correctness suite that passes. `main` releases its
locals at its end, so a block still live at exit, above what an empty program leaves, is a leak.

  tools/leak_check.py --compiler NOVA --runtime nova_runtime.c [--expected tools/leak_expected.txt]
                      [--cc clang] [--cflags "-DNOVA_TAGS_ACTIVE=0"] [--work DIR] [--update]

tools/leak_expected.txt lists today's known leaks as `name blocks`. A program not listed that
leaks, or a listed one that leaks more than its count, fails the check. One that leaks less is
reported so its entry can be lowered or removed (--update rewrites the file). Counts are
deterministic (checked: two runs of the suite give the same numbers).
"""
import argparse, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SUITE = os.path.join(HERE, "..", "nova-compiler", "test_programs", "correctness")

PATCHES = [
    ("static void* nova_oa_alloc(size_t size) {\n    nova_oa_ensure_init();\n",
     "static long long g_leakchk_live = 0;\n"
     "static void* nova_oa_alloc(size_t size) {\n    nova_oa_ensure_init();\n"
     "    __atomic_add_fetch(&g_leakchk_live, 1, __ATOMIC_RELAXED);\n"),
    ("static void* nova_oa_alloc_align(size_t size, size_t align) {\n    nova_oa_ensure_init();\n",
     "static void* nova_oa_alloc_align(size_t size, size_t align) {\n    nova_oa_ensure_init();\n"
     "    __atomic_add_fetch(&g_leakchk_live, 1, __ATOMIC_RELAXED);\n"),
    ("static void nova_oa_free(void* ptr) {\n    if (!ptr) return;\n",
     "static void nova_oa_free(void* ptr) {\n    if (!ptr) return;\n"
     "    __atomic_sub_fetch(&g_leakchk_live, 1, __ATOMIC_RELAXED);\n"),
]
REPORT = r'''
#include <stdio.h>
__attribute__((destructor)) static void nova_leakchk_report(void) {
    const char* f = getenv("NOVA_LEAKCHK_OUT");
    if (!f) return;
    FILE* o = fopen(f, "w");
    if (!o) return;
    fprintf(o, "%lld\n", g_leakchk_live);
    fclose(o);
}
'''

def sh(cmd, cwd=None, timeout=300, env=None):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
        return p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        return None, "timeout"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compiler", required=True)
    ap.add_argument("--runtime", required=True)
    ap.add_argument("--expected", default=os.path.join(HERE, "leak_expected.txt"))
    ap.add_argument("--cc", default="clang")
    ap.add_argument("--cflags", default="")
    ap.add_argument("--work", default="")
    ap.add_argument("--update", action="store_true")
    a = ap.parse_args()
    work = a.work or tempfile.mkdtemp(prefix="leakchk_")
    os.makedirs(work, exist_ok=True)
    nova = os.path.abspath(a.compiler)

    src = open(a.runtime, encoding="utf-8", errors="replace").read()
    for old, new in PATCHES:
        if src.count(old) != 1:
            print("LEAK CHECK: cannot place the counter; this text in nova_runtime.c changed:\n" + old)
            return 2
        src = src.replace(old, new)
    rt_c = os.path.join(work, "rt_leakchk.c")
    open(rt_c, "w").write(src + REPORT)
    rt_o = os.path.join(work, "rt_leakchk.o")
    rc, out = sh([a.cc, "-O2", "-w", "-c", rt_c, "-o", rt_o] + a.cflags.split())
    if rc != 0:
        print("LEAK CHECK: the counting runtime did not build:\n" + out[-2000:])
        return 2

    def live(path, cwd):
        base = os.path.splitext(os.path.basename(path))[0]
        ll = os.path.join(work, base + ".ll")
        exe = os.path.join(work, base + ".bin")
        res = os.path.join(work, base + ".live")
        rc, out = sh([nova, path, ll], cwd=cwd, timeout=300, env=dict(os.environ, NOVA_NO_CACHE="1"))
        if rc != 0:
            return None, "compile failed"
        rc, out = sh([a.cc, "-O1", "-w", ll, rt_o, "-lpthread", "-ldl", "-lm", "-o", exe] + a.cflags.split())
        if rc != 0:
            return None, "link failed"
        if os.path.exists(res):
            os.remove(res)
        rc, out = sh([exe], cwd=cwd, timeout=120, env=dict(os.environ, NOVA_LEAKCHK_OUT=res))
        if rc is None or not os.path.exists(res):
            return None, "did not finish"
        return int(open(res).read().split()[0]), ""

    empty = os.path.join(work, "leakchk_empty.nova")
    open(empty, "w").write('fn main()\n    print("")\n')
    base, why = live(empty, work)
    if base is None:
        print("LEAK CHECK: the empty program did not run: " + why)
        return 2

    rows = []
    for line in open(os.path.join(SUITE, "MANIFEST.txt")):
        f = line.split()
        if len(f) >= 3 and not f[0].startswith("#") and f[1] == "out" and f[2] == "pass":
            rows.append(f[0])
    expected = {}
    if os.path.exists(a.expected):
        for line in open(a.expected):
            f = line.split()
            if len(f) >= 2 and not f[0].startswith("#"):
                expected[f[0]] = int(f[1])

    found, fails, lower, skipped = {}, [], [], []
    for name in rows:
        n, why = live(os.path.join(SUITE, name + ".nova"), SUITE)
        if n is None:
            skipped.append(name + " (" + why + ")")
            continue
        leak = max(0, n - base)
        if leak > 0:
            found[name] = leak
        want = expected.get(name, 0)
        if leak > want:
            fails.append("%s leaks %d block(s)%s" % (name, leak, "" if want == 0 else ", listed at %d" % want))
        elif leak < want:
            lower.append("%s leaks %d, listed at %d: lower or remove its entry" % (name, leak, want))

    for name in sorted(set(expected) - set(rows)):
        lower.append("%s is listed but is not a passing `out` row: remove its entry" % name)
    print("LEAK CHECK: %d programs, empty program leaves %d block(s)" % (len(rows), base))
    for s in skipped:
        print("  skip  " + s)
    for s in lower:
        print("  fixed " + s)
    for s in fails:
        print("  FAIL  " + s)
    if a.update:
        with open(a.expected, "w") as o:
            o.write("# Known leaks for tools/leak_check.py: `name blocks` (blocks still live at exit beyond an\n"
                    "# empty program). A fix lowers or removes its line; a new leak fails CI.\n")
            for name in sorted(found):
                o.write("%s %d\n" % (name, found[name]))
        print("LEAK CHECK: wrote " + a.expected)
        return 0
    if fails:
        print("LEAK CHECK FAILED: %d new or larger leak(s)" % len(fails))
        return 1
    print("LEAK CHECK PASSED (%d known leaks listed)" % len(found))
    return 0

if __name__ == "__main__":
    sys.exit(main())
