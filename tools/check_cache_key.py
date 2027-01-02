#!/usr/bin/env python3
"""Roadmap 0.4: the compiler's .ll build cache must not serve a .ll built under other flags.

1. Static: every env("NOVA_...") read in nova_compiler.nova is either in nova_cache_key's `keyed`
   list (it can change the emitted .ll, so its value is part of the key) or in NOT_KEYED below
   (it only names where files and tools are). A new read in neither fails.
2. With --compiler: a program is built with the cache on, then rebuilt with NOVA_EMIT_TAGS=0 (tags
   are on by default since roadmap 1.8) and with NOVA_NO_FULLRC=1 into the same output; each
   rebuild must equal a cache-off build under the same flag, and a repeat build under the same
   flags must be served from the cache (key unchanged). Each flag's cache-off build must also differ
   from a cache-off default build, or the check could not tell a stale .ll from a fresh one.

usage: check_cache_key.py [--source nova_compiler.nova] [--compiler PATH] [--work DIR]
"""
import argparse, os, re, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
# NOVA_LSP_FULL: read only by the language server (a full check on every edit), never by a build.
# NOVA_NO_SPLIT, NOVA_SPLIT_MIN, NOVA_JOBS, NOVA_RELEASE: read only by nova_link, after the .ll is
# written (6.6, 6.5).
# NOVA_REQUIRE_SIGNED: read only by `nova install` (E.1), which decides whether an unsigned package
# may be installed; it never reaches a compile.
NOT_KEYED = {"NOVA_HOME", "NOVA_SYSROOT", "NOVA_RUNTIME", "NOVA_REGISTRY", "NOVA_CLANG", "NOVA_NO_CACHE",
             "NOVA_NO_SPLIT", "NOVA_SPLIT_MIN", "NOVA_JOBS", "NOVA_RELEASE", "NOVA_LSP_FULL",
             "NOVA_REQUIRE_SIGNED"}
PROGRAM = "fn main()\n    let xs = [1, 2, 3]\n    let d = {}\n    d[\"k\"] = xs[1]\n    print(str(d[\"k\"]) + \" \" + str(len(xs)))\n"


def static_check(src):
    text = open(src, encoding="utf-8").read()
    reads = set(re.findall(r'env\("(NOVA_[A-Z0-9_]+)"\)', text))
    m = re.search(r'^fn nova_cache_key\(.*?\n    let keyed = \[([^\]]*)\]', text, re.M | re.S)
    if not m:
        return ["nova_cache_key with a `let keyed = [...]` list not found"]
    keyed = set(re.findall(r'"(NOVA_[A-Z0-9_]+)"', m.group(1)))
    errs = ["%s is read by the compiler but is in neither nova_cache_key's list nor NOT_KEYED" % v
            for v in sorted(reads - keyed - NOT_KEYED)]
    errs += ["%s is in nova_cache_key's list and in NOT_KEYED" % v for v in sorted(keyed & NOT_KEYED)]
    errs += ["%s is in nova_cache_key's list but the compiler never reads it" % v for v in sorted(keyed - reads)]
    print("static: %d env reads, %d keyed, %d not keyed" % (len(reads), len(keyed), len(reads & NOT_KEYED)))
    return errs


def build(compiler, src, out, extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("NOVA_")}
    env.update(extra)
    try:
        p = subprocess.run([compiler, src, out], env=env, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return "timed out"
    return None if p.returncode == 0 and os.path.isfile(out) else "rc=%s %s" % (p.returncode, p.stderr[-200:])


def dynamic_check(compiler, work):
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    src = os.path.join(work, "p.nova")
    open(src, "w").write(PROGRAM)
    out, errs = os.path.join(work, "p.ll"), []
    read = lambda p: open(p, encoding="utf-8", errors="replace").read() if os.path.isfile(p) else None
    for flag in ({"NOVA_EMIT_TAGS": "0"}, {"NOVA_NO_FULLRC": "1"}):
        ref = os.path.join(work, "ref.ll")
        for f, x in ((out, {}), (ref, dict(flag, NOVA_NO_CACHE="1")), (out, flag)):
            e = build(compiler, src, f, x)
            if e:
                return ["build %s %s: %s" % (os.path.basename(f), x, e)]
        name = "%s=%s" % list(flag.items())[0]
        default = os.path.join(work, "default.ll")
        e = build(compiler, src, default, {"NOVA_NO_CACHE": "1"})
        if e:
            return ["build default.ll: %s" % e]
        if read(ref) == read(default):  # else the check below could not tell the two .ll apart
            errs.append("%s builds the same .ll as the default: the check has no teeth" % name)
        if read(out) != read(ref):
            errs.append("%s after a default build: the cached default .ll was served" % name)
        key_before, mt_before = read(out + ".key"), os.path.getmtime(out)
        e = build(compiler, src, out, flag)
        if e or key_before is None or read(out + ".key") != key_before or os.path.getmtime(out) != mt_before:
            errs.append("%s twice: the second build was not served from the cache" % name)
        print("dynamic %s: %s" % (name, "ok" if not errs else "FAIL"))
    return errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default=os.path.join(HERE, "..", "nova-compiler", "compiler", "nova_compiler.nova"))
    ap.add_argument("--compiler")
    ap.add_argument("--work", default="_cache_key_work")
    a = ap.parse_args()
    errs = static_check(a.source)
    if a.compiler:
        errs += dynamic_check(os.path.abspath(a.compiler), os.path.abspath(a.work))
    for e in errs:
        print("FAIL " + e)
    print("CACHE KEY CHECK " + ("FAILED" if errs else "PASSED"))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
