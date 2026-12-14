#!/usr/bin/env python3
"""Roadmap 0.8 fuzz driver (design: NOVA_DESIGN/FUZZ_0_8_DESIGN.md).

gen     generated programs, six builds each, every unit checked against the generator's oracle;
        a finding is shrunk on the AST to the smallest unit that still fails and saved with its
        expected output.
mutate  small edits to real test programs, built with sanitizers; a compiler that dies on a signal or
        a sanitizer report is a finding (a compile error is the normal answer to a bad edit).

    nova_fuzz.py gen --new NEW --prev PREV --rt-off rt_off.o --rt-on rt_on.o \\
        --seeds 1-200 --units 25 --jobs 4 --out fz_out --reduce
    nova_fuzz.py mutate --new NEW --rt-san rt_asan.o --tests nova-compiler/test_programs \\
        --count 500 --seed 1 --jobs 4 --out fz_mut

Every binary runs under `timeout -k`. Exit status: 0 when nothing was found, 1 when anything was,
2 when the run itself could not happen (a missing tool). `attempted` is printed and checked.
"""
import argparse
import concurrent.futures as cf
import copy
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nova_gen  # noqa: E402

COMPILE_TIMEOUT = 120
RUN_TIMEOUT = 20
LIBS = ["-lpthread", "-ldl", "-lm"]
LINE_RE = re.compile(r"^u(\d+)=(-?\d+)$")


class Build:
    """One of the six builds: which compiler, tags on or off, clang level."""

    def __init__(self, name, compiler_key, tags, opt):
        self.name, self.compiler_key, self.tags, self.opt = name, compiler_key, tags, opt


def builds(have_prev):
    b = [Build("new-off-O0", "new", False, "-O0"), Build("new-off-O2", "new", False, "-O2"),
         Build("new-on-O0", "new", True, "-O0"), Build("new-on-O2", "new", True, "-O2")]
    if have_prev:
        b += [Build("prev-off-O2", "prev", False, "-O2"), Build("prev-on-O2", "prev", True, "-O2")]
    return b


# Limits for every child. A mutated test can loop printing or allocating; with output captured in
# memory and no cap, four of those at once exhausted a CI runner (2026-12-14). Output goes to files
# capped by RLIMIT_FSIZE (a write past it kills the child with SIGXFSZ) and only a bounded tail is
# read back; address space is capped by RLIMIT_AS, except under ASan, whose shadow memory needs a
# huge mapping: there ASAN_OPTIONS caps resident memory instead (see SAN_ENV).
FILE_LIMIT = 256 << 20
MEM_LIMIT = 3 << 30
READ_LIMIT = 1 << 20


def _limits(mem):
    import resource
    resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_LIMIT, FILE_LIMIT))
    if mem:
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))


def run(cmd, cwd, timeout, env=None, mem=MEM_LIMIT):
    """Run with kill-on-timeout and the limits above. Returns (status, stdout, stderr); status None
    on timeout. Pass mem=0 for a sanitizer build."""
    full = ["timeout", "-k", "5", str(timeout)] + cmd
    with tempfile.TemporaryFile(dir=cwd) as fo, tempfile.TemporaryFile(dir=cwd) as fe:
        p = subprocess.run(full, cwd=cwd, env=env, stdout=fo, stderr=fe,
                           preexec_fn=lambda: _limits(mem))
        outs = []
        for f in (fo, fe):
            f.flush()
            size = os.fstat(f.fileno()).st_size
            f.seek(max(0, size - READ_LIMIT))
            outs.append(f.read().decode("utf-8", "replace"))
    status = None if p.returncode in (124, 137) else p.returncode
    return status, outs[0], outs[1]


def compile_ll(compiler, src, ll, cwd, tags):
    env = dict(os.environ, NOVA_NO_CACHE="1")
    env.pop("NOVA_EMIT_TAGS", None)
    if tags:
        env["NOVA_EMIT_TAGS"] = "1"
    # The output name is reused for every candidate the reducer tries, so a stale .ll from the
    # previous candidate must not stand in for one that failed to compile (that is how a reduced
    # finding once ended in a `for` with an empty body, a program the compiler rejects).
    out_path = os.path.join(cwd, ll)
    if os.path.exists(out_path):
        os.remove(out_path)
    st, out, err = run([compiler, src, ll], cwd, COMPILE_TIMEOUT, env)
    if st is None:
        return "compile-timeout", err[-2000:]
    if st != 0 or not os.path.exists(out_path):
        # A clean error exit is how the compiler rejects a program; a signal is a crash.
        kind = "compile-crash" if (st < 0 or st >= 128) else "compile-error"
        return kind, (out + err)[-2000:]
    return None, ""


def link(ll, exe, cwd, opt, rt, extra=()):
    st, out, err = run(["clang", opt, "-w", *extra, "-o", exe, ll, rt, *LIBS], cwd, COMPILE_TIMEOUT)
    return None if st == 0 else (out + err)[-2000:]


def parse_units(text):
    got = {}
    for line in text.splitlines():
        m = LINE_RE.match(line.strip())
        if m:
            got[int(m.group(1))] = int(m.group(2))
    return got


# ---------------------------------------------------------------- gen mode

def check_program(cfg, prog, names, wd, only=None):
    """Build `prog` (the units in `names`) with each build and compare with the oracle.
    Returns {build_name: (kind, bad_units, detail)} for the builds that are wrong."""
    want = {n: nova_gen.eval_unit(prog["units"][n], prog["helpers"]) for n in names}
    with open(os.path.join(wd, "p.nova"), "w") as f:
        f.write(nova_gen.render(prog, names))
    bad = {}
    lls = {}
    for b in builds(cfg.prev is not None):
        if only is not None and b.name != only:
            continue
        key = (b.compiler_key, b.tags)
        if key not in lls:
            ll = "p_%s_%d.ll" % key
            lls[key] = (ll,) + compile_ll(cfg.new if key[0] == "new" else cfg.prev,
                                          "p.nova", ll, wd, b.tags)
        ll, ckind, cdetail = lls[key]
        if ckind:
            bad[b.name] = (ckind, sorted(names), cdetail)
            continue
        exe = "p_" + b.name.replace("-", "_")
        err = link(ll, exe, wd, b.opt, cfg.rt_on if b.tags else cfg.rt_off)
        if err:
            bad[b.name] = ("link-error", sorted(names), err)
            continue
        st, out, rerr = run(["./" + exe], wd, RUN_TIMEOUT)
        got = parse_units(out)
        wrong = sorted(n for n in names if got.get(n) != want[n])
        if st is None:
            bad[b.name] = ("timeout", wrong, rerr[-1000:])
        elif st != 0:
            bad[b.name] = ("run-crash", wrong, ("status %d\n" % st) + rerr[-1000:])
        elif wrong:
            bad[b.name] = ("mismatch", wrong, "; ".join(
                "u%d want %d got %s" % (n, want[n], got.get(n)) for n in wrong[:5]))
    return bad


def still_fails(cfg, prog, n, build, kind, wd):
    try:
        nova_gen.eval_unit(prog["units"][n], prog["helpers"])
    except nova_gen.Undefined:
        return False          # the oracle rejects this candidate; it is not a valid program
    bad = check_program(cfg, prog, [n], wd, only=build)
    return build in bad and bad[build][0] == kind


def child_lists(stmts):
    """Yield every statement list inside stmts (itself first), for in-place edits."""
    yield stmts
    for s in stmts:
        if s[0] == "if":
            yield from child_lists(s[2])
            yield from child_lists(s[3])
        elif s[0] == "for":
            yield from child_lists(s[3])


def stmt_variants(s):
    """Smaller replacements for one statement (a list of statements each)."""
    if s[0] == "if":
        return [s[2], s[3]]
    if s[0] == "for":
        out = [[("for", s[1], 1, s[3])]] if s[2] > 1 else []
        if ("'%s'" % s[1]) not in repr(s[3]):      # the body does not read the loop variable
            out.append(list(s[3]))
        return out
    return []


def expr_slots(node, path=()):
    """Paths to every int-expression slot in a statement (for literal substitution)."""
    if isinstance(node, tuple):
        if node and node[0] in ("bin", "nz", "idx", "call", "dget") or (
                node and node[0] in ("var", "len", "slen", "field", "reduce")):
            yield path
        for i, c in enumerate(node):
            if isinstance(c, (tuple, list)) and i > 0:
                yield from expr_slots(c, path + (i,))
    elif isinstance(node, list):
        for i, c in enumerate(node):
            yield from expr_slots(c, path + (i,))


def set_path(node, path, value):
    if not path:
        return value
    seq = list(node)
    seq[path[0]] = set_path(node[path[0]], path[1:], value)
    return tuple(seq) if isinstance(node, tuple) else seq


def get_path(node, path):
    for i in path:
        node = node[i]
    return node


def reduce_finding(cfg, prog, n, build, kind, wd, budget=600):
    """Shrink unit n of prog on the AST until no single edit keeps the failure."""
    t0 = time.time()
    prog = {"helpers": prog["helpers"], "units": copy.deepcopy(prog["units"])}
    progress = True
    while progress and time.time() - t0 < budget:
        progress = False
        # 1. delete statements, larger chunks first
        for lst in list(child_lists(prog["units"][n])):
            size = max(1, len(lst) // 2)
            while size >= 1 and len(lst) > 0:
                i = 0
                while i < len(lst):
                    saved = lst[i:i + size]
                    del lst[i:i + size]
                    if still_fails(cfg, prog, n, build, kind, wd):
                        progress = True
                    else:
                        lst[i:i] = saved
                        i += size
                size //= 2
        # 2. replace an if or a for by something smaller
        for lst in list(child_lists(prog["units"][n])):
            i = 0
            while i < len(lst):
                saved = lst[i]
                for v in stmt_variants(saved):
                    lst[i:i + 1] = v
                    if still_fails(cfg, prog, n, build, kind, wd):
                        progress = True
                        break
                    lst[i:i + len(v)] = [saved]
                i += 1
        # 3. replace an expression by a literal or by one of its operands
        # (one successful edit per pass: it changes the tree, so the other paths are stale)
        unit = prog["units"][n]
        for path in list(expr_slots(unit)):
            if progress:
                break
            cur = get_path(unit, path)
            options = [("lit", 0), ("lit", 1)]
            if cur[0] == "bin":
                options += [cur[2], cur[3]]
            for opt in options:
                if opt == cur:
                    continue
                cand = set_path(unit, path, opt)
                prog["units"][n] = cand
                if still_fails(cfg, prog, n, build, kind, wd):
                    unit = cand
                    progress = True
                    break
                prog["units"][n] = unit
    # unused helpers become `0` so the saved test carries no dead code
    used = repr(prog["units"][n])
    prog["helpers"] = [h if "'h%d'" % i in used else ("helper", ("lit", 0))
                       for i, h in enumerate(prog["helpers"])]
    return prog


def gen_one(cfg, seed):
    wd = tempfile.mkdtemp(prefix="nfz_", dir=cfg.tmp)
    try:
        prog = nova_gen.make_file(seed, cfg.units)
        names = list(range(len(prog["units"])))
        bad = check_program(cfg, prog, names, wd)
        # Gate-on (tags) builds are known to be wrong until roadmap Phase 1 lands; a difference that
        # only tags-on builds show is classed "gate-on" so it is counted apart from new bugs.
        off_bad = any(not b.tags for b in builds(cfg.prev is not None) if b.name in bad)
        found = []
        reduced_units = set()
        for bname, (kind, wrong, detail) in sorted(bad.items()):
            tags = bname.split("-")[1] == "on"
            cls = "gate-on" if tags and not off_bad else "bug"
            rec = {"mode": "gen", "seed": seed, "units": cfg.units, "build": bname, "kind": kind,
                   "class": cls, "bad_units": wrong, "detail": detail}
            want_reduce = cfg.reduce and wrong and kind in ("mismatch", "run-crash", "timeout") and (
                cls == "bug" or seed in cfg.reduce_gate_on)
            if want_reduce and wrong[0] not in reduced_units:
                n = wrong[0]
                reduced_units.add(n)
                small = reduce_finding(cfg, prog, n, bname, kind, wd)
                text = nova_gen.render(small, [n])
                base = "fuzz_s%d_u%d_%s" % (seed, n, bname.replace("-", "_"))
                with open(os.path.join(cfg.out, base + ".nova"), "w") as f:
                    f.write(text)
                with open(os.path.join(cfg.out, base + ".out"), "w") as f:
                    f.write("\n".join(nova_gen.expected(small, [n])) + "\n")
                rec["reduced"] = base + ".nova"
                rec["reduced_lines"] = text.count("\n")
            found.append(rec)
        return seed, len(names), found
    finally:
        shutil.rmtree(wd, ignore_errors=True)


# ---------------------------------------------------------------- mutate mode

EDGE_LITS = ["0", "-1", "9223372036854775807", "(-9223372036854775807 - 1)", "64", "1"]
OP_SWAPS = [("+", "-"), ("*", "+"), ("<", "<="), (">", ">="), ("==", "!="), ("and", "or")]
SAN_RE = re.compile(r"(ERROR: AddressSanitizer|runtime error:|ERROR: LeakSanitizer)")
FRAME_RE = re.compile(r"#\d+ 0x[0-9a-f]+ in (\S+)")
# ASan's own resource failures (a mutant that spawns thousands of tasks can exhaust the shadow
# mappings: "AddressSanitizer failed to allocate ... errno: 12") say nothing about NOVA.
OWN_ERROR_RE = re.compile(r"AddressSanitizer(: (stack-overflow|hard rss limit exhausted|out of memory"
                          r"|requested allocation size|allocation-size-too-big)| failed to allocate)")
SAN_ENV = dict(os.environ, UBSAN_OPTIONS="print_stacktrace=1",
               ASAN_OPTIONS="detect_leaks=0:abort_on_error=0:hard_rss_limit_mb=2048"
                            ":max_allocation_size_mb=1024:allocator_may_return_null=1")


def mutate_text(text, rng):
    lines = text.split("\n")
    body = [i for i, l in enumerate(lines) if l.strip() and not l.lstrip().startswith("//")]
    if not body:
        return text, "none"
    i = rng.choice(body)
    k = rng.randrange(5)
    if k == 0 and len(body) > 1:
        del lines[i]
        return "\n".join(lines), "delete line %d" % (i + 1)
    if k == 1:
        lines.insert(i, lines[i])
        return "\n".join(lines), "duplicate line %d" % (i + 1)
    if k == 2:
        j = rng.choice(body)
        lines[i], lines[j] = lines[j], lines[i]
        return "\n".join(lines), "swap lines %d and %d" % (i + 1, j + 1)
    if k == 3:
        nums = list(re.finditer(r"(?<![\w.])\d+(?![\w.])", lines[i]))
        if nums:
            m = rng.choice(nums)
            lit = rng.choice(EDGE_LITS)
            lines[i] = lines[i][:m.start()] + lit + lines[i][m.end():]
            return "\n".join(lines), "line %d: literal -> %s" % (i + 1, lit)
    a, b = rng.choice(OP_SWAPS)
    if (" %s " % a) in lines[i]:
        lines[i] = lines[i].replace(" %s " % a, " %s " % b, 1)
        return "\n".join(lines), "line %d: %s -> %s" % (i + 1, a, b)
    lines.insert(i, lines[i])
    return "\n".join(lines), "duplicate line %d" % (i + 1)


def san_build_run(cfg, text, wd):
    """Compile, sanitizer-link and run one program. Returns (kind, detail, top_frame) where kind is
    None when nothing is wrong, or the normal "compile-error" answer to an invalid edit."""
    for f in ("m.ll", "m.o", "m"):
        if os.path.exists(os.path.join(wd, f)):
            os.remove(os.path.join(wd, f))
    with open(os.path.join(wd, "m.nova"), "w") as f:
        f.write(text)
    kind, detail = compile_ll(cfg.new, "m.nova", "m.ll", wd, False)
    if kind:
        return kind, detail, None
    # The runtime is built with gcc's sanitizers, so the program is instrumented by clang and
    # the whole is linked by gcc (one sanitizer runtime).
    san = "-fsanitize=address,undefined"
    st, out, err = run(["clang", "-c", "-O1", "-w", san, "-o", "m.o", "m.ll"], wd, COMPILE_TIMEOUT)
    if st != 0:
        return "invalid-ir", (out + err)[-2000:], None   # the compiler accepted it, LLVM did not
    st, out, err = run(["gcc", san, "-o", "m", "m.o", cfg.rt_san, *LIBS], wd, COMPILE_TIMEOUT)
    if st != 0:
        return "link-error", (out + err)[-2000:], None
    st, out, rerr = run(["./m"], wd, RUN_TIMEOUT, SAN_ENV, mem=0)
    m = SAN_RE.search(rerr)
    if not m or OWN_ERROR_RE.search(rerr[m.start():m.start() + 200]):
        # Unbounded recursion or memory use is the program's own error (an edit made a loop or a
        # size huge); in a normal build NOVA's guards report it, but ASan acts first. Not a
        # compiler or runtime defect. A NULL from the allocator (allocator_may_return_null) that
        # the runtime then dereferences is still reported, as a SEGV.
        return None, "", None
    frames = FRAME_RE.findall(rerr)
    top = next((fr for fr in frames if not fr.startswith("__")), "?")
    return "sanitizer", rerr[m.start():m.start() + 1500], top


def mutate_one(cfg, job):
    idx, path = job
    rng = random.Random("%d:%d" % (cfg.seed, idx))
    wd = tempfile.mkdtemp(prefix="nfm_", dir=cfg.tmp)
    try:
        with open(path, errors="replace") as f:
            original = f.read()
        text, how = mutate_text(original, rng)
        kind, detail, top = san_build_run(cfg, text, wd)
        if kind in (None, "compile-error"):
            return idx, None          # a compile error is the right answer to a bad edit
        if kind in ("link-error", "invalid-ir", "sanitizer", "compile-timeout"):
            # Only new behaviour counts: a library with no main, a test that overflows its stack on
            # purpose, or an extern the host lacks fails the same way unmutated.
            base_kind, _, base_top = san_build_run(cfg, original, wd)
            if base_kind == kind:
                return idx, None
        rec = {"mode": "mutate", "seed": cfg.seed, "index": idx, "source": os.path.relpath(path),
               "edit": how, "kind": kind, "detail": detail, "text": text}
        for pat, where in cfg.known:
            if re.search(pat, detail or ""):
                rec["class"] = "known"
                rec["filed"] = where
                break
        if top:
            rec["top_frame"] = top
        return idx, rec
    finally:
        shutil.rmtree(wd, ignore_errors=True)


# ---------------------------------------------------------------- main

def parse_range(s):
    a, _, b = s.partition("-")
    return range(int(a), int(b or a) + 1)


def main():
    ap = argparse.ArgumentParser(description="NOVA compiler fuzzing (roadmap 0.8)")
    sub = ap.add_subparsers(dest="mode", required=True)
    g = sub.add_parser("gen")
    g.add_argument("--new", required=True)
    g.add_argument("--prev")
    g.add_argument("--rt-off", required=True)
    g.add_argument("--rt-on", required=True)
    g.add_argument("--seeds", required=True, help="A-B, inclusive")
    g.add_argument("--units", type=int, default=25)
    g.add_argument("--reduce", action="store_true")
    g.add_argument("--reduce-gate-on", type=int, default=3,
                   help="also shrink gate-on-only findings from the first N seeds (they recur)")
    g.add_argument("--budget", type=float, default=0, help="stop starting files after N seconds")
    m = sub.add_parser("mutate")
    m.add_argument("--new", required=True)
    m.add_argument("--rt-san", required=True)
    m.add_argument("--tests", required=True)
    m.add_argument("--count", type=int, default=200)
    m.add_argument("--seed", type=int, default=1)
    m.add_argument("--budget", type=float, default=0)
    m.add_argument("--known", default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                   "known.txt"))
    for p in (g, m):
        p.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
        p.add_argument("--out", required=True)
    cfg = ap.parse_args()
    for tool in ("clang", "gcc", "timeout"):
        if not shutil.which(tool):
            print("missing tool: %s" % tool)
            return 2
    cfg.new = os.path.abspath(cfg.new)
    if getattr(cfg, "prev", None):
        cfg.prev = os.path.abspath(cfg.prev)
    for k in ("rt_off", "rt_on", "rt_san"):
        if getattr(cfg, k, None):
            setattr(cfg, k, os.path.abspath(getattr(cfg, k)))
    known_file = getattr(cfg, "known", None)
    cfg.known = []
    if known_file and os.path.isfile(known_file):
        # one finding per line: REGEX<TAB>where it is filed; # starts a comment
        for line in open(known_file, encoding="utf-8"):
            if line.strip() and not line.lstrip().startswith("#"):
                pat, _, where = line.rstrip("\n").partition("\t")
                cfg.known.append((pat, where.strip()))
    os.makedirs(cfg.out, exist_ok=True)
    cfg.out = os.path.abspath(cfg.out)
    cfg.tmp = tempfile.mkdtemp(prefix="nova_fuzz_")
    t0 = time.time()
    findings, attempted, programs = [], 0, 0
    if cfg.mode == "gen":
        jobs = list(parse_range(cfg.seeds))
        cfg.reduce_gate_on = set(jobs[:cfg.reduce_gate_on])
        fn = gen_one
    else:
        tests = sorted(os.path.join(cfg.tests, f) for f in os.listdir(cfg.tests)
                       if f.endswith(".nova"))
        rng = random.Random(cfg.seed)
        jobs = [(i, rng.choice(tests)) for i in range(cfg.count)]
        fn = mutate_one
    try:
        with cf.ProcessPoolExecutor(max_workers=cfg.jobs) as ex:
            pending = set()
            it = iter(jobs)
            while True:
                while len(pending) < cfg.jobs * 2:
                    if cfg.budget and time.time() - t0 > cfg.budget:
                        break
                    j = next(it, None)
                    if j is None:
                        break
                    pending.add(ex.submit(fn, cfg, j))
                if not pending:
                    break
                done, pending = cf.wait(pending, return_when=cf.FIRST_COMPLETED)
                for d in done:
                    r = d.result()
                    attempted += 1
                    if cfg.mode == "gen":
                        programs += r[1]
                        findings += r[2]
                    elif r[1]:
                        findings.append(r[1])
    finally:
        shutil.rmtree(cfg.tmp, ignore_errors=True)
    with open(os.path.join(cfg.out, "findings.jsonl"), "a") as f:
        for rec in findings:
            f.write(json.dumps(rec) + "\n")
    secs = time.time() - t0
    unit = "programs (units)" if cfg.mode == "gen" else "mutants"
    count = programs if cfg.mode == "gen" else attempted
    print("attempted %d files; %d %s in %.0f s (%.1f per second); findings %d" % (
        attempted, count, unit, secs, count / max(secs, 1e-9), len(findings)))
    bugs = [r for r in findings if r.get("class") not in ("gate-on", "known")]
    if cfg.mode == "mutate":
        print("already filed (tools/fuzz/known.txt): %d; new findings: %d" % (
            len(findings) - len(bugs), len(bugs)))
    if cfg.mode == "gen":
        print("gate-on-only differences (known, roadmap Phase 1): %d; other findings: %d" % (
            len(findings) - len(bugs), len(bugs)))
    for rec in findings:
        if rec.get("class") == "known" or (rec.get("class") == "gate-on" and "reduced" not in rec):
            continue
        print("FINDING %s" % json.dumps({k: v for k, v in rec.items() if k != "text"})[:600])
    if not cfg.budget and attempted != len(jobs):
        print("ERROR: attempted %d of %d" % (attempted, len(jobs)))
        return 2
    return 1 if bugs else 0


if __name__ == "__main__":
    sys.exit(main())
