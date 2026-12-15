#!/usr/bin/env python3
"""Roadmap 0.6: run every _kat_*.nova in a directory (default prism/kat) on Linux, the way
nova-compiler/test_programs/_prism_kat_gate.ps1 does on Windows: compile, link, run with a timeout;
a KAT passes when it exits 0 and prints no line starting with FAIL. Fails on any failure, on an
empty KAT set (a broken path, not zero tests), and when attempted != found.

Imports resolve as the posix suite arranges them: forge/ and prism/ are flattened into
$NOVA_HOME/lib and std/ is copied to $NOVA_HOME/std, in a scratch NOVA_HOME under --work.

usage: run_kat_dir.py --compiler PATH --runtime nova_runtime.c|.o [--dir prism/kat] [--cc clang]
                      [--work DIR] [--jobs N] [--only NAME]

Tag mode (roadmap 1.8): tags are on by default. With NOVA_EMIT_TAGS=0 in the environment the KATs
are compiled tags off and a nova_runtime.c given as --runtime is built with -DNOVA_TAGS_ACTIVE=0 to
match (a prebuilt .o must already be in that mode).
"""
import argparse, glob, os, re, shutil, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
FAIL_LINE = re.compile(r"^\s*FAIL\b", re.M)


def run(cmd, timeout, cwd=None, env=None):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                           timeout=timeout, cwd=cwd, env=env)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as e:
        return None, (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or ""), "timed out"


def make_home(work):
    home = os.path.join(work, "home")
    shutil.rmtree(home, ignore_errors=True)
    lib = os.path.join(home, "lib")
    os.makedirs(lib)
    for top in ("forge", "prism"):
        for f in glob.glob(os.path.join(ROOT, top, "**", "*.nova"), recursive=True):
            if os.sep + "kat" + os.sep not in f:
                shutil.copy(f, lib)
    std = os.path.join(ROOT, "std")
    if os.path.isdir(std):
        shutil.copytree(std, os.path.join(home, "std"))
    return home


def one(path, a, env, rt_obj):
    name = os.path.basename(path)[:-5]
    d = os.path.join(a.work, name)
    os.makedirs(d, exist_ok=True)
    src = os.path.join(d, name + ".nova")
    shutil.copy(path, src)
    ll, exe = os.path.join(d, name + ".ll"), os.path.join(d, name + ".bin")
    rc, out, err = run([a.compiler, src, ll], 300, cwd=d, env=env)
    if rc != 0 or not os.path.isfile(ll):
        return name, "compile failed (rc=%s): %s" % (rc, (err or out).strip()[-300:])
    rc, out, err = run([a.cc, "-O2", "-w", "-o", exe, ll, rt_obj, "-lpthread", "-ldl", "-lm"], 300)
    if rc != 0:
        return name, "link failed: " + err.strip()[-300:]
    rc, out, err = run([exe], 60, cwd=d, env=env)
    if rc != 0 or FAIL_LINE.search(out):
        bad = [l for l in out.splitlines() if FAIL_LINE.match(l)][:3]
        return name, "exit %s %s %s" % (rc, " | ".join(bad), err.strip()[-200:])
    return name, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compiler", required=True)
    ap.add_argument("--runtime", required=True)
    ap.add_argument("--dir", default=os.path.join(ROOT, "prism", "kat"))
    ap.add_argument("--cc", default="clang")
    ap.add_argument("--work", default="_kat_work")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--only")
    a = ap.parse_args()
    a.work, a.compiler = os.path.abspath(a.work), os.path.abspath(a.compiler)
    os.makedirs(a.work, exist_ok=True)
    kats = sorted(glob.glob(os.path.join(os.path.abspath(a.dir), "_kat_*.nova")))
    if a.only:
        kats = [k for k in kats if os.path.basename(k)[:-5] == a.only]
    if not kats:
        print("KAT GATE FAILED: no _kat_*.nova in %s (a broken path, not zero tests)" % a.dir)
        return 1
    rt_obj = os.path.abspath(a.runtime)
    if rt_obj.endswith(".c"):
        obj = os.path.join(a.work, "nova_runtime.o")
        tags_off = os.environ.get("NOVA_EMIT_TAGS", "").startswith("0")
        mode = ["-DNOVA_TAGS_ACTIVE=0"] if tags_off else []
        rc, out, err = run([a.cc, "-O2", "-w", "-c"] + mode + ["-o", obj, rt_obj], 600)
        if rc != 0:
            print("KAT GATE FAILED: runtime build failed: " + err.strip()[-300:])
            return 1
        rt_obj = obj
    env = dict(os.environ, NOVA_HOME=make_home(a.work), NOVA_NO_CACHE="1")
    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
        results = list(ex.map(lambda k: one(k, a, env, rt_obj), kats))
    failed = [(n, e) for n, e in results if e]
    for n, e in results:
        print(("FAIL   %-40s %s" % (n, e)) if e else ("pass   %s" % n))
    print("attempted %d of %d: %d passed, %d failed" % (len(results), len(kats), len(results) - len(failed), len(failed)))
    ok = not failed and len(results) == len(kats)
    print("KAT GATE " + ("PASSED" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
