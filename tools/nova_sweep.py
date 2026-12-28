#!/usr/bin/env python3
"""nova_sweep.py -- differential sweep of the NOVA test programs: a BASELINE build against a
CANDIDATE build, run in parallel, with a cache that skips only work whose every input is unchanged.

WHAT IT CHECKS (per program, the same checks the hand-run sweeps of C01 §8.14-§8.22 made)
  1. Gate off, compiled IR: baseline vs candidate, in BOTH real memory modes (default FULLRC and
     NOVA_NO_FULLRC=1). SAME / DIFF / FAILSAME (both refuse to compile, same message) / FAILDIFF /
     EXIT (one compiles, the other does not).  --gate-off-run: when the IR differs (an intended
     gate-off change), link and run both and compare the output (OFF-SAMEOUT / OFF-CHANGED).
     Gate off is NOVA_EMIT_TAGS=0 with the RT_OFF.o runtime (-DNOVA_TAGS_ACTIVE=0: since roadmap
     1.8 the default is tags on).
  2. Gate on (NOVA_EMIT_TAGS=1, the default since roadmap 1.8, + the RT_ON.o runtime, built with
     the default NOVA_TAGS_ACTIVE=1): baseline and candidate outputs
     against the candidate's gate-off output (the reference):
        SAMEOUT  candidate prints what the baseline printed
        FIXED    candidate now prints the reference; the baseline did not
        BROKEN   the baseline printed the reference; the candidate does not       -> gate fails
        BOTHWRONG / BOTHWRONG-WORSE  neither prints the reference; WORSE when the candidate's
                 output is further from it (more differing lines)                   -> WORSE fails
     A BROKEN or WORSE program is re-run fresh (the reference twice, the candidate twice). If
     either varies between runs the program is NOISE (its output is not a function of the
     binary, e.g. timing lines or thread order) and is listed for a human, not counted as a pass.
  Exit status 0 only when there is no DIFF/FAILDIFF/EXIT (unless --gate-off-run shows the same
  output) and no un-NOISE BROKEN or WORSE, AND attempted == expected (a sweep that ran nothing
  cannot pass).

TIERS
  --tier quick : every *golden*.nova, the list in tools/sweep_quick.txt, programs matching
                 --grep REGEX in their source, and any names given on the command line.
                 For use after each change.
  --tier full  : every .nova program in test_programs. Once per push.
  Programs in tools/sweep_heavy.txt (12-14 GB with tags on) are left out unless --include-heavy,
  which runs them one at a time after the rest.

PARALLELISM
  --jobs N (default: the CPU count). Before each compile or run a worker waits until the machine
  has --min-free-mb free (Linux /proc/meminfo). While a step runs, if free memory falls under
  --floor-mb, any step holding more than --hog-mb is killed and its program is retried ALONE after
  the rest (its result is then exactly what a one-lane sweep gives). Free memory is the smaller of
  MemAvailable and the room under the memory cgroup's limit. A program that exhausts memory even
  alone gets the result MEMLIMIT: if both builds do, it is listed MEMLIMIT-BOTH for a human (the
  machine is too small for it); if only the candidate does, it counts as BROKEN or WORSE like any
  other changed result. No step is left to the kernel's OOM killer, which picks its victim at random.

INSTALL
  Like the CI harnesses, every compile gets NOVA_HOME = a fresh install (<out>/novahome): the
  nova-compiler/ tree with the repository's forge/ and prism/ modules flattened into lib/ and std/
  merged into std/, so `import forge`, `import prism_*` and `import std/...` resolve. Each compiler
  runs from a private copy under <cache>/bin/<sha>/, so files near the original binary cannot
  change what an import resolves to.

THE CACHE (never changes what is checked, only whether a step must be redone)
  A COMPILE is reused when all of these are unchanged: the compiler binary (SHA-256), the
  program's path, the content of every .nova/.toml file of the nova-compiler/ tree and of the
  installed lib/ and std/, every NOVA_* variable the sweep sets (--env; the shell's own NOVA_*
  variables are not passed), and the working folder. Any edit to any of those recompiles.
  A RUN (link + run) is reused when all of these are unchanged: the compiled IR (SHA-256), the
  runtime object (SHA-256), the C compiler's identity and flags, every NOVA_* variable of the run,
  the timeout, the platform, and the content of every non-.nova file in test_programs (the data a
  program can read), except the files listed in tools/sweep_volatile.txt, which the suite itself
  rewrites on every run (a program that reads one reads what it wrote moments before). The sweep
  prints DATA CHANGED DURING SWEEP for any other data file a program changed, so the list is
  checked on every run. A run that timed out, was killed by a signal, or was found NOISE is never
  stored, so a slow moment or a flaky program cannot be replayed as a result.
  What the cache CANNOT see: inputs from outside the repository at run time (network, clock,
  files under /tmp written by an earlier program). A program whose output depends on those is
  not a function of its binary in the first place; it shows up as NOISE when it changes. Use
  --no-cache for the sweep that gates a push if in doubt; the push gate in COORDINATION.md
  requires the full tier, and the cache is allowed there because a skipped step is byte-for-byte
  the same inputs as one already checked.

Usage (Linux):
  tools/nova_sweep.py --base COMPILER,RT_OFF.o,RT_ON.o --cand COMPILER,RT_OFF.o,RT_ON.o \
                      --tier full --jobs 4 --out /tmp/sweep1
"""
import argparse, hashlib, json, os, platform, re, shutil, signal, subprocess, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NC = os.path.join(REPO, "nova-compiler")
TP = os.path.join(NC, "test_programs")
TOOLS = os.path.join(REPO, "tools")
MODES = [("fullrc", {}), ("nofullrc", {"NOVA_NO_FULLRC": "1"})]
OUT_CAP = 4 << 20  # outputs above this are compared by hash only


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_fingerprint(root, keep, skip=()):
    """SHA-256 over (relative path, content hash) of every file under root that keep() accepts."""
    h = hashlib.sha256()
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for f in sorted(files):
            p = os.path.join(d, f)
            if p in skip or not keep(f) or not os.path.isfile(p):
                continue
            h.update(os.path.relpath(p, root).encode() + b"\0" + sha_file(p).encode() + b"\n")
    return h.hexdigest()


def build_home(home):
    """A fresh NOVA_HOME at `home`, laid out like the CI harnesses' install: every entry of
    nova-compiler/ linked in, except lib/ and std/, which are real copies with the repository's
    forge/*.nova and prism/**/*.nova flattened into lib/ and std/**/*.nova merged over std/."""
    if os.path.isdir(home):
        shutil.rmtree(home)
    os.makedirs(home)
    for e in os.listdir(NC):
        if e not in ("lib", "std"):
            os.symlink(os.path.join(NC, e), os.path.join(home, e))
    if os.path.isdir(os.path.join(NC, "std")):
        shutil.copytree(os.path.join(NC, "std"), os.path.join(home, "std"), symlinks=True)
    lib = os.path.join(home, "lib")
    if os.path.isdir(os.path.join(NC, "lib")):
        shutil.copytree(os.path.join(NC, "lib"), lib, symlinks=True)
    os.makedirs(lib, exist_ok=True)
    flat = [os.path.join(REPO, "forge", f) for f in sorted(os.listdir(os.path.join(REPO, "forge")))
            if f.endswith(".nova")] if os.path.isdir(os.path.join(REPO, "forge")) else []
    for d, dirs, files in sorted(os.walk(os.path.join(REPO, "prism"))):
        dirs.sort()
        flat += [os.path.join(d, f) for f in sorted(files) if f.endswith(".nova")]
    for f in flat:
        shutil.copy2(f, os.path.join(lib, os.path.basename(f)))
    std_src = os.path.join(REPO, "std")
    for d, dirs, files in os.walk(std_src):
        for f in files:
            if f.endswith(".nova"):
                dst = os.path.join(home, "std", os.path.relpath(os.path.join(d, f), std_src))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(os.path.join(d, f), dst)
    return home


def data_files(skip):
    """{relative path: SHA-256} of every non-.nova file under test_programs, minus `skip`."""
    out = {}
    for d, dirs, files in os.walk(TP):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for f in sorted(files):
            p = os.path.join(d, f)
            if f.endswith(".nova") or not os.path.isfile(p) or p in skip \
                    or any(p.startswith(d) for d in skip if d.endswith(os.sep)):
                continue
            out[os.path.relpath(p, TP)] = sha_file(p)
    return out


def nova_env(env):
    return sorted((k, v) for k, v in env.items() if k.startswith("NOVA_"))


def link_markers(ir):
    """What `nova build` adds to the link for this IR (nova_link): `; LINK_LIB: x` is -lx,
    `; LINK_SOURCE: f.c` and `; LINK_OBJECT: f.o` are files beside the program (the sweep runs in
    test_programs). Without them a program using @link/@link_source or `import c ... link` could
    not link here although `nova run` builds it."""
    extra = []
    try:
        with open(ir, encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.startswith("; LINK_"):
                    continue
                k, _, v = line[2:].partition(":")
                v = v.strip()
                if not v:
                    continue
                if k == "LINK_LIB":
                    extra.append("-l" + v)
                elif k in ("LINK_SOURCE", "LINK_OBJECT"):
                    extra.append(os.path.join(TP, v))
    except OSError:
        pass
    return extra


class MemoryHog(Exception):
    pass


def kill_group(p):
    try:
        if os.name == "posix":
            os.killpg(p.pid, signal.SIGKILL)
        else:
            p.kill()
    except (ProcessLookupError, PermissionError):
        pass


def rss_mb(pid):
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 0


def _cgroup_mem_files():
    """(limit file, usage file) of this process's memory cgroup, v2 or v1, or None."""
    try:
        lines = open("/proc/self/cgroup").read().splitlines()
    except OSError:
        return None
    for line in lines:
        _, ctrl, path = line.split(":", 2)
        if ctrl == "":  # v2
            d = "/sys/fs/cgroup" + path
            if os.path.isfile(d + "/memory.max"):
                return d + "/memory.max", d + "/memory.current"
        elif "memory" in ctrl.split(","):  # v1
            d = "/sys/fs/cgroup/memory" + path
            if os.path.isfile(d + "/memory.limit_in_bytes"):
                return d + "/memory.limit_in_bytes", d + "/memory.usage_in_bytes"
    return None


CGROUP = _cgroup_mem_files()


# Every child process still running. Each runs in its own process group (so a timeout kills its
# whole tree), which also means killing this script does NOT reach them: without the handler below
# a stopped sweep left test binaries running with no guard (found 2026-12-13: two orphans of a
# stopped sweep grew to 14 GB and the kernel OOM-killed one).
LIVE = set()


def stop_children(signum, frame):
    for p in list(LIVE):
        kill_group(p)
    os._exit(128 + signum)  # worker threads would keep a plain exit waiting


def mem_free_mb():
    """Free memory as the OOM killer will see it: the smaller of the machine's MemAvailable and
    the room left under this process's memory cgroup limit. A container's cgroup limit is often
    below /proc/meminfo's total (here 14.3 GB against 16 GB), and the guard must use the real one."""
    free = 1 << 30  # not Linux: no guard
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    free = int(line.split()[1]) // 1024
    except OSError:
        pass
    if CGROUP:
        try:
            lim = open(CGROUP[0]).read().strip()
            if lim.isdigit() and int(lim) < (1 << 60):
                # working set = usage minus inactive page cache, which the kernel drops before it
                # OOM-kills anything (the same measure container runtimes use)
                used = int(open(CGROUP[1]).read().strip())
                for line in open(os.path.join(os.path.dirname(CGROUP[1]), "memory.stat")):
                    k, v = line.split()
                    if k in ("total_inactive_file", "inactive_file"):
                        used -= int(v)
                        break
                free = min(free, (int(lim) - max(used, 0)) // (1 << 20))
        except (OSError, ValueError):
            pass
    return free


class Sweep:
    def __init__(self, a):
        self.a = a
        self.cache = None if a.no_cache else a.cache
        if self.cache:
            for sub in ("compile", "run", "out"):
                os.makedirs(os.path.join(self.cache, sub), exist_ok=True)
        os.makedirs(a.out, exist_ok=True)
        # A fixed work folder, so a program that prints its own path prints the same thing each sweep.
        self.tmp = os.path.join(os.path.abspath(a.out), "work")
        os.makedirs(self.tmp, exist_ok=True)
        self.lock = threading.Lock()
        self.solo = False  # True while retrying programs one at a time
        self.stats = {"compile_hit": 0, "compile_miss": 0, "run_hit": 0, "run_miss": 0}
        self.builds = {}
        for tag, spec in (("base", a.base), ("cand", a.cand)):
            comp, rt_off, rt_on = [os.path.abspath(x) for x in spec.split(",")]
            for p in (comp, rt_off, rt_on):
                if not os.path.isfile(p):
                    sys.exit(f"missing: {p}")
            # The compiler is run from a private copy (bin/<sha>/bin/nova): it also looks for modules
            # beside itself and one folder up, so running it from a shared folder (say /tmp/work,
            # full of worktrees) would let unrelated files decide what an import resolves to.
            csha = sha_file(comp)
            staged = os.path.join(os.path.abspath(self.cache or a.out), "bin", csha, "bin", "nova")
            if not os.path.isfile(staged):
                os.makedirs(os.path.dirname(staged), exist_ok=True)
                shutil.copy2(comp, staged + ".tmp")
                os.replace(staged + ".tmp", staged)
            self.builds[tag] = {"comp": staged, "comp_sha": csha,
                                "rt": {"off": rt_off, "on": rt_on},
                                "rt_sha": {"off": sha_file(rt_off), "on": sha_file(rt_on)},
                                "src_fp": None}
        cc_ver = subprocess.run([a.cc, "--version"], capture_output=True, text=True).stdout
        self.cc_id = sha_bytes((cc_ver + "\0" + " ".join(a.ldflags)).encode())
        # NOVA_HOME: the toolchain install the Windows harness (_proc_util.ps1) and the POSIX suite
        # (.github/scripts/posix_full_suite.sh) build before every run: nova-compiler/ with forge/ and
        # prism/ flattened into lib/ and std/ merged into std/. Without it every `import forge`,
        # `import prism_*` and some `import std/...` fail to compile on BOTH builds and the program is
        # never checked (found 2026-12-13: it hid about 1,000 programs from earlier sweeps).
        self.home = build_home(os.path.join(os.path.abspath(a.out), "novahome"))
        # Compile inputs besides the program: every .nova/.toml the install can resolve (the
        # nova-compiler/ tree minus the compiler source, whose effect is the compiler binary, plus
        # the installed lib/ and std/ copies).
        src = lambda f: f.endswith(".nova") or f.endswith(".toml")
        nc_fp = tree_fingerprint(NC, src, skip={os.path.join(NC, "compiler", "nova_compiler.nova")})
        home_fp = tree_fingerprint(os.path.join(self.home, "lib"), src) + tree_fingerprint(os.path.join(self.home, "std"), src)
        for b in self.builds.values():
            b["src_fp"] = sha_bytes((nc_fp + home_fp).encode())
        # Run inputs: every non-.nova file in test_programs, taken once before anything runs,
        # except the files the suite itself rewrites on every run (tools/sweep_volatile.txt).
        # Those cannot be inputs a program depends on from one sweep to the next; keeping them in
        # made every run a miss after any earlier sweep. main() re-reads the folder at the end and
        # names any other file a program changed, so the list cannot silently go stale.
        self.volatile = {os.path.join(TP, n) + (os.sep if n.endswith("/") else "")
                         for n in read_list(os.path.join(TOOLS, "sweep_volatile.txt"))}
        self.data_map = data_files(self.volatile)
        self.data_fp = sha_bytes(json.dumps(sorted(self.data_map.items())).encode())

    # ---- helpers -------------------------------------------------------------------------
    def wait_mem(self):
        while mem_free_mb() < self.a.min_free_mb:
            time.sleep(0.5)

    def cget(self, kind, key):
        if not self.cache:
            return None
        p = os.path.join(self.cache, kind, key + ".json")
        try:
            with open(p) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def cput(self, kind, key, val):
        if not self.cache:
            return
        p = os.path.join(self.cache, kind, key + ".json")
        t = p + f".{os.getpid()}.{threading.get_ident()}"
        with open(t, "w") as f:
            json.dump(val, f)
        os.replace(t, p)  # atomic: a crash never leaves half an entry

    def bump(self, k):
        with self.lock:
            self.stats[k] += 1

    def proc(self, argv, env, timeout, out_path):
        """Run argv; output goes to out_path. Kill-on-timeout of the whole process group.
        Memory watchdog: if the machine drops below --floor-mb free while this child holds more
        than --hog-mb, the child is killed and MemoryHog is raised, so the program is retried
        alone after the rest (a parallel sweep must never get a process OOM-killed at random).
        Returns (code, output bytes)."""
        with open(out_path, "wb") as out:
            p = subprocess.Popen(argv, cwd=TP, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                 stderr=subprocess.STDOUT, start_new_session=(os.name == "posix"))
            LIVE.add(p)
            try:
                code = self._watch(p, timeout)
            finally:
                LIVE.discard(p)
        with open(out_path, "rb") as f:
            data = f.read()
        os.remove(out_path)
        return code, data

    def _watch(self, p, timeout):
            t_end = time.monotonic() + timeout
            code = None
            while code is None:
                try:
                    code = p.wait(timeout=0.05)
                except subprocess.TimeoutExpired:
                    hog = mem_free_mb() < self.a.floor_mb and rss_mb(p.pid) > self.a.hog_mb
                    if hog or time.monotonic() > t_end:
                        kill_group(p)
                        p.wait()
                        if hog and not self.solo:
                            raise MemoryHog()
                        if hog:  # alone and still out of memory: a result, never cached
                            code = "MEMLIMIT"
                            break
                        code = "TIMEOUT"
            return code

    def env_for(self, extra, tags):
        e = {k: v for k, v in os.environ.items() if not k.startswith("NOVA_")}
        e.update({"NOVA_NO_CACHE": "1", "NOVA_HOME": self.home})
        e.update(self.a.env_kv)  # --env: set for every compile and run, and part of every cache key
        e.update(extra)
        # Roadmap 1.8 (C-01 §8.74): tags are on by default, so the gate-off side must say
        # NOVA_EMIT_TAGS=0; both sides are explicit, so a compiler from before or after the flip
        # builds the mode asked for. RT_OFF.o must be built with -DNOVA_TAGS_ACTIVE=0.
        e["NOVA_EMIT_TAGS"] = "1" if tags else "0"
        return e

    # ---- compile -------------------------------------------------------------------------
    def compile(self, tag, prog, extra, tags, keep_ir, irs):
        """Returns {"code", "ir_sha", "log_sha", "ir": path or None}. A fresh IR file is kept in
        irs (one per variant, deleted when the program is done), so no variant compiles twice."""
        b = self.builds[tag]
        env = self.env_for(extra, tags)
        vkey = (tag, tuple(sorted(extra.items())), tags)
        if vkey in irs:
            return irs[vkey]
        key = sha_bytes(json.dumps([b["comp_sha"], b["comp"], prog, b["src_fp"], nova_env(env), TP]).encode())
        hit = self.cget("compile", key)
        if hit and not keep_ir:
            self.bump("compile_hit")
            return dict(hit, ir=None)
        self.bump("compile_miss")
        self.wait_mem()
        ir = os.path.join(self.tmp, f"{prog}.{tag}.{'on' if tags else 'off'}.{len(extra)}.ll")
        code, log = self.proc([b["comp"], prog, ir], env, self.a.compile_timeout, ir + ".log")
        ok = code == 0 and os.path.isfile(ir) and os.path.getsize(ir) > 0
        res = {"code": code if not ok else 0, "ir_sha": sha_file(ir) if ok else None, "log_sha": sha_bytes(log)}
        if code != "TIMEOUT":
            self.cput("compile", key, res)
        if not ok and os.path.exists(ir):
            os.remove(ir)
        irs[vkey] = dict(res, ir=ir if ok else None)
        return irs[vkey]

    # ---- link + run ----------------------------------------------------------------------
    def run(self, tag, prog, extra, tags, mode_extra_run, irs, fresh=False):
        """Gate `tags` build of prog, linked with that build's runtime, run with mode_extra_run.
        Returns {"code", "out_sha", "out": bytes or None} or {"code": "COMPILE"/"LINK"}."""
        b = self.builds[tag]
        rk = "on" if tags else "off"
        c = self.compile(tag, prog, extra, tags, False, irs)
        if c["ir_sha"] is None:
            return {"code": "COMPILE"}
        renv = self.env_for(mode_extra_run, False)  # tags are a compile-time switch
        key = sha_bytes(json.dumps([c["ir_sha"], b["rt_sha"][rk], self.cc_id, nova_env(renv),
                                    self.a.run_timeout, platform.platform(), self.data_fp]).encode())
        hit = None if fresh else self.cget("run", key)
        if hit:
            self.bump("run_hit")
            return dict(hit, out=self.read_out(hit["out_sha"]))
        self.bump("run_miss")
        want = c["ir_sha"]
        if c["ir"] is None:
            c = self.compile(tag, prog, extra, tags, True, irs)  # cached hash only: need the IR itself now
        if c["ir"] is None:
            return {"code": "COMPILE"}
        if c["ir_sha"] != want:  # the run key was built from the cached hash: they must agree
            sys.exit(f"compiler output not deterministic for {prog} ({tag}): cache unusable")
        exe = c["ir"][:-3] + (".exe" if os.name == "nt" else "")
        self.wait_mem()
        lc, _ = self.proc([self.a.cc, self.a.opt, "-o", exe, c["ir"], b["rt"][rk]] + link_markers(c["ir"])
                          + self.a.ldflags, None, self.a.compile_timeout, exe + ".link")
        if lc != 0:
            return {"code": "LINK"}
        self.wait_mem()
        code, out = self.proc([exe], renv, self.a.run_timeout, out_path=exe + ".out")
        if os.path.exists(exe):
            os.remove(exe)
        res = {"code": code, "out_sha": sha_bytes(out)}
        if self.cache and len(out) <= OUT_CAP:
            op = os.path.join(self.cache, "out", res["out_sha"])
            if not os.path.exists(op):
                with open(op + f".{threading.get_ident()}", "wb") as f:
                    f.write(out)
                os.replace(op + f".{threading.get_ident()}", op)
        if not fresh and isinstance(code, int) and code >= 0:  # never store a timeout or a signal death
            self.cput("run", key, res)
        return dict(res, out=out if len(out) <= OUT_CAP else None)

    def read_out(self, s):
        try:
            with open(os.path.join(self.cache, "out", s), "rb") as f:
                return f.read()
        except OSError:
            return None

    # ---- one program ---------------------------------------------------------------------
    def check(self, prog):
        irs = {}
        try:
            return self.check1(prog, irs)
        except MemoryHog:
            return {"prog": prog, "retry": True}
        finally:
            for c in irs.values():
                if c.get("ir") and os.path.exists(c["ir"]):
                    os.remove(c["ir"])

    def check1(self, prog, irs):
        r = {"prog": prog}
        for mname, menv in MODES:
            a = self.compile("base", prog, menv, False, False, irs)
            c = self.compile("cand", prog, menv, False, False, irs)
            if (a["ir_sha"] is None) != (c["ir_sha"] is None):
                v = "EXIT"
            elif a["ir_sha"] is None:
                v = "FAILSAME" if a["log_sha"] == c["log_sha"] else "FAILDIFF"
            else:
                v = "SAME" if a["ir_sha"] == c["ir_sha"] else "DIFF"
            # Same IR proves nothing when the two runtimes differ (a runtime-only change): run both then.
            rt_differs = self.builds["base"]["rt_sha"]["off"] != self.builds["cand"]["rt_sha"]["off"]
            if (v == "DIFF" or (v == "SAME" and rt_differs)) and self.a.gate_off_run:
                oa = self.run("base", prog, menv, False, menv, irs)
                oc = self.run("cand", prog, menv, False, menv, irs)
                v = "OFF-SAMEOUT" if same(oa, oc) else "OFF-CHANGED"
            r["off_" + mname] = v
        if not self.a.no_gate_on:
            ref = self.run("cand", prog, {}, False, {}, irs)
            if ref["code"] in ("COMPILE", "LINK", "MEMLIMIT"):
                r["on"] = "SKIP"
                return r
            oa = self.run("base", prog, {}, True, {}, irs)
            ob = self.run("cand", prog, {}, True, {}, irs)
            if oa["code"] in ("COMPILE", "LINK"):
                r["on"] = "SKIP"
                return r
            if ob["code"] in ("COMPILE", "LINK"):
                r["on"] = "CAND-" + ob["code"]
                return r
            r["on"] = classify(oa, ob, ref)
            # Census view, independent of the baseline: does the gate-on candidate print what
            # its own gate-off build prints? (SAMEOUT alone cannot say, when both builds are wrong.)
            r["on_vs_off"] = "MATCH" if same(ob, ref) else "DIFF"
            if r["on"] == "SAMEOUT" and ob["code"] == "MEMLIMIT":
                r["on"] = "MEMLIMIT-BOTH"  # listed for a human; not a pass of anything
            if r["on"] in ("BROKEN", "BOTHWRONG-WORSE"):
                refs = [ref] + [self.run("cand", prog, {}, False, {}, irs, fresh=True) for _ in range(2)]
                cands = [ob] + [self.run("cand", prog, {}, True, {}, irs, fresh=True) for _ in range(2)]
                if len({x.get("out_sha") for x in refs}) > 1 or len({x.get("out_sha") for x in cands}) > 1:
                    r["on"] += "-NOISE"
                else:
                    r["on"] = classify(oa, cands[-1], refs[-1])
        return r


def same(x, y):
    if x["code"] == "MEMLIMIT" and y["code"] == "MEMLIMIT":
        return True  # both exceed this machine's memory even alone: no output to compare
    return x["code"] == y["code"] and x.get("out_sha") == y.get("out_sha")


def difflines(x, y):
    if x.get("out") is None or y.get("out") is None:
        return 1 << 30
    a, b = x["out"].splitlines(), y["out"].splitlines()
    return sum(1 for i in range(max(len(a), len(b))) if (a[i] if i < len(a) else None) != (b[i] if i < len(b) else None))


def classify(old, new, ref):
    if same(old, new):
        return "SAMEOUT"
    if same(new, ref):
        return "FIXED"
    if same(old, ref):
        return "BROKEN"
    return "BOTHWRONG-WORSE" if difflines(new, ref) > difflines(old, ref) else "BOTHWRONG"


def read_list(p):
    if not os.path.isfile(p):
        return []
    return [l.split("#")[0].strip() for l in open(p) if l.split("#")[0].strip()]


def programs(a):
    allp = sorted(f for f in os.listdir(TP) if f.endswith(".nova"))
    heavy = set(n if n.endswith(".nova") else n + ".nova" for n in read_list(os.path.join(TOOLS, "sweep_heavy.txt")))
    if a.tier == "full":
        sel = allp
    else:
        want = set(n if n.endswith(".nova") else n + ".nova" for n in read_list(os.path.join(TOOLS, "sweep_quick.txt")) + a.names)
        sel = [f for f in allp if "golden" in f or f in want]
        if a.grep:
            rx = re.compile(a.grep)
            sel += [f for f in allp if f not in sel and rx.search(open(os.path.join(TP, f), errors="replace").read())]
        missing = sorted(want - set(allp))
        if missing:
            sys.exit("not found in test_programs: " + ", ".join(missing))
    light = [f for f in sel if f not in heavy]
    hv = [f for f in sel if f in heavy] if a.include_heavy else []
    return light, hv


def main():
    for sig in (signal.SIGTERM, signal.SIGINT) + ((signal.SIGHUP,) if hasattr(signal, "SIGHUP") else ()):
        signal.signal(sig, stop_children)
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", required=True, help="COMPILER,RT_OFF.o,RT_ON.o of the last verified build (RT_OFF.o: -DNOVA_TAGS_ACTIVE=0)")
    ap.add_argument("--cand", required=True, help="COMPILER,RT_OFF.o,RT_ON.o of the build under test")
    ap.add_argument("--tier", choices=["quick", "full"], default="quick")
    ap.add_argument("names", nargs="*", help="extra programs for the quick tier")
    ap.add_argument("--grep", help="quick tier: also every program whose source matches this regex")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--min-free-mb", type=int, default=3000, help="wait for this much free memory before starting a step")
    ap.add_argument("--floor-mb", type=int, default=1500, help="below this much free memory, kill the biggest steps ...")
    ap.add_argument("--hog-mb", type=int, default=1500, help="... those holding more than this, and retry them alone")
    ap.add_argument("--include-heavy", action="store_true")
    ap.add_argument("--gate-off-run", action="store_true")
    ap.add_argument("--no-gate-on", action="store_true")
    ap.add_argument("--cache", default=os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "nova_sweep"))
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--out", default=os.path.join(tempfile.gettempdir(), "nova_sweep_out"))
    ap.add_argument("--cc", default=os.environ.get("NOVA_CLANG", "clang"))
    ap.add_argument("--opt", default="-O1")
    ap.add_argument("--ldflags", nargs="*", default=(["-lws2_32", "-ladvapi32"] if os.name == "nt" else ["-lpthread", "-ldl", "-lm"]) + ["-Wno-everything"])
    ap.add_argument("--env", action="append", default=[], metavar="NOVA_X=V",
                    help="set for every compile and run (other NOVA_* variables of the shell are NOT passed)")
    ap.add_argument("--compile-timeout", type=int, default=120)
    ap.add_argument("--run-timeout", type=int, default=20)
    a = ap.parse_args()
    a.env_kv = dict(kv.split("=", 1) for kv in a.env)
    if any(not k.startswith("NOVA_") for k in a.env_kv):
        sys.exit("--env takes NOVA_* variables only")
    t0 = time.perf_counter()
    sw = Sweep(a)
    light, heavy = programs(a)
    expected = len(light) + len(heavy)
    results = []
    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
        futs = {ex.submit(sw.check, p): p for p in light}
        for f in as_completed(futs):
            results.append(f.result())
    retry = [r["prog"] for r in results if r.get("retry")]
    results = [r for r in results if not r.get("retry")]
    sw.solo = True
    for p in retry + heavy:  # one at a time: killed for memory in parallel, or 12-14 GB each
        results.append(sw.check(p))
    results.sort(key=lambda r: r["prog"])
    with open(os.path.join(a.out, "results.jsonl"), "w") as f:
        for r in results:
            f.write(json.dumps(r) + "\n")
    summary = {}
    for r in results:
        for k in ("off_fullrc", "off_nofullrc", "on"):
            if k in r:
                summary.setdefault(k, {}).setdefault(r[k], 0)
                summary[k][r[k]] += 1
    bad = [r["prog"] + " " + k + "=" + r[k] for r in results for k in ("off_fullrc", "off_nofullrc", "on")
           if r.get(k) in ("DIFF", "FAILDIFF", "EXIT", "OFF-CHANGED", "BROKEN", "BOTHWRONG-WORSE", "CAND-COMPILE", "CAND-LINK")]
    noise = [r["prog"] + " on=" + r["on"] for r in results if r.get("on", "").endswith("-NOISE") or r.get("on") == "MEMLIMIT-BOTH"]
    wall = time.perf_counter() - t0
    try:
        os.rmdir(sw.tmp)
    except OSError:
        pass
    print(json.dumps({"tier": a.tier, "attempted": len(results), "expected": expected, "wall_s": round(wall, 1),
                      "jobs": a.jobs, "cache": sw.stats, "summary": summary}, indent=1))
    for line in bad:
        print("FAIL", line)
    for line in noise:
        print("NOISE (check by hand)", line)
    after = data_files(sw.volatile)
    drift = sorted(k for k in set(sw.data_map) | set(after) if sw.data_map.get(k) != after.get(k))
    for k in drift:  # not a failure of the change under test: a stale volatile list or a leaky test
        print("DATA CHANGED DURING SWEEP (run cache key will differ next time):", k)
    ok = len(results) == expected and expected > 0 and not bad
    print("SWEEP", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
