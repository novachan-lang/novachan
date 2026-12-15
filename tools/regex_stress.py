#!/usr/bin/env python3
"""Differential stress check of the runtime regex engine against Python's re (Linux/macOS).

The engine (re_compile / re_exec, the block from "Regex Engine (parser + Pike VM" through re_free
in nova_runtime.c) is cut out of the runtime source and built with a small driver, so no NOVA
compiler is needed. Random patterns use the whole supported syntax: capturing, named and
non-capturing groups, alternation (empty branches too), * + ? {n} {n,} {n,m} on atoms and groups,
their lazy forms, classes, \\d \\w \\s \\D, . ^ $. Each is searched in a few random texts and
compared with Python's re.search (ASCII; $ as \\Z): match or not, the match bounds, and every
group's span (a group that took no part is -1 -1; regex_captures reports it as "").

The match loop (re_iter_next: regex_find_all, regex_split, regex_replace_all) is checked against
re.finditer the same way: every match's bounds and group spans, on ASCII texts with the whole syntax
and on UTF-8 texts with ASCII-only atoms (an empty match steps over a whole character, as Python's
str does; offsets compared in bytes).

Python's sre is the reference, but it has known capture quirks inside repeats that match empty
(a group set on a path that later failed can stay set). When Perl is installed, a case where Python
disagrees is re-checked with Perl, and counted as a Python quirk when Perl agrees with the engine.
Cases where Python's backtracking takes over 2 s are skipped and counted.

usage: regex_stress.py [--runtime nova-compiler/compiler/nova_runtime.c] [--cases N] [--seed S]
                       [--cc clang] [--work DIR] [--iter-cases N]
Exit status 0 when there is no mismatch.
"""
import argparse, os, random, re, shutil, signal, subprocess, sys, tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

DRIVER = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "engine.c"
/* stdin: "pattern\ttext" lines. stdout per line: "<m0> <m2> <s0> <e0> | <m> g<ngroups> <spans>":
   m0 = match with no slots (regex_match), m2/s0/e0 = match bounds with 2 slots (regex_find),
   then every slot with all of them (regex_captures); -1 = no value; m = -1 for an invalid pattern */
static int run1(const char* p, const char* t, int ns, long* offs, int* ng) {
    ReProg prog; memset(&prog, 0, sizeof(prog));
    for (int i = 0; i < RE_MAX_SAVE; i++) offs[i] = -1;
    if (re_compile(p, &prog) != 0) { re_free(&prog); *ng = 0; return -1; }
    *ng = prog.ngroups;
    const char* sv[RE_MAX_SAVE]; for (int i = 0; i < RE_MAX_SAVE; i++) sv[i] = NULL;
    int r = re_exec(&prog, t, ns ? sv : NULL, ns);
    if (r) for (int i = 0; i < ns; i++) offs[i] = sv[i] ? (long)(sv[i] - t) : -1;
    re_free(&prog);
    return r;
}
/* "iter" mode: every match re_iter_next finds (what regex_find_all / regex_split /
   regex_replace_all loop over): "<ngroups>" then " ; <s> <e> <group spans>" per match, or "-1" for
   an invalid pattern. */
static void iter1(const char* p, const char* t) {
    ReProg prog; memset(&prog, 0, sizeof(prog));
    if (re_compile(p, &prog) != 0) { re_free(&prog); printf("-1\n"); return; }
    int ns = 2 + 2 * prog.ngroups; if (ns > RE_MAX_SAVE) ns = RE_MAX_SAVE;
    printf("%d", prog.ngroups);
    ReIter it; re_iter_init(&it, t);
    const char* sv[RE_MAX_SAVE];
    for (int guard = 0; guard < 100000; guard++) {
        for (int i = 0; i < RE_MAX_SAVE; i++) sv[i] = NULL;
        if (!re_iter_next(&prog, t, &it, sv, ns)) break;
        printf(" ;");
        for (int i = 0; i < ns; i++) printf(" %ld", sv[i] ? (long)(sv[i] - t) : -1L);
    }
    printf("\n");
    re_free(&prog);
}
int main(int argc, char** argv) {
    static char line[1 << 16];
    int iter = argc > 1 && strcmp(argv[1], "iter") == 0;
    while (fgets(line, sizeof line, stdin)) {
        size_t n = strlen(line); if (n && line[n-1] == '\n') line[--n] = 0;
        char* tab = strchr(line, '\t'); if (!tab) continue; *tab = 0;
        const char* p = line; const char* t = tab + 1;
        if (iter) { iter1(p, t); continue; }
        long o[RE_MAX_SAVE]; int ng;
        int m0 = run1(p, t, 0, o, &ng);
        int m2 = run1(p, t, 2, o, &ng);
        printf("%d %d %ld %ld |", m0, m2, o[0], o[1]);
        int m = run1(p, t, RE_MAX_SAVE, o, &ng);
        printf(" %d g%d", m, ng);
        for (int i = 0; i < 2 + 2 * ng && i < RE_MAX_SAVE; i++) printf(" %ld", o[i]);
        printf("\n");
    }
    return 0;
}
'''

ALPHA = "abc1 "
ATOMS = ["a", "b", "c", "a", "b", ".", "[ab]", "[^b]", "[a-c]", "\\d", "\\w", "\\s", "\\D", "1", " "]


# Atoms that only ever match ASCII bytes: patterns made of these are used on UTF-8 texts, where the
# engine (bytes) and Python (code points) must find the same matches.
ATOMS_ASCII = ["a", "b", "c", "a", "b", "[ab]", "[a-c]", "\\d", "\\w", "\\s", "1", " "]
UNI = ["\u00e9", "\u65e5", "\U0001F600"]   # 2-, 3- and 4-byte UTF-8 characters


class Gen:
    """Random pattern in the engine's syntax, at most 8 capturing groups (RE_MAX_SAVE = 20)."""

    def __init__(self, rnd, atoms=None):
        self.r, self.ncap, self.nname = rnd, 0, 0
        self.atoms = atoms or ATOMS

    def quant(self):
        r = self.r
        q = r.choice(["*", "+", "?", "{%d}", "{%d,}", "{%d,%d}"])
        if "%" in q:
            m = r.randint(0, 3)
            q = q % ((m,) if q.count("%") == 1 else (m, m + r.randint(0, 3)))
        return q + ("?" if r.random() < 0.3 else "")

    def atom(self, depth):
        r = self.r
        if depth < 3 and r.random() < 0.35:
            if r.random() < 0.5 and self.ncap < 8:
                self.ncap += 1
                if r.random() < 0.2:
                    self.nname += 1
                    return "(?<n%d>" % self.nname + self.alt(depth + 1) + ")"
                return "(" + self.alt(depth + 1) + ")"
            return "(?:" + self.alt(depth + 1) + ")"
        return r.choice(self.atoms)

    def seq(self, depth):
        r = self.r
        out = []
        for _ in range(r.randint(0, 3)):
            if r.random() < 0.06:
                out.append(r.choice(["^", "$"]))   # never quantified: Python rejects ^*
                continue
            a = self.atom(depth)
            if r.random() < 0.4:
                a += self.quant()
            out.append(a)
        return "".join(out)

    def alt(self, depth):
        parts = [self.seq(depth)]
        while self.r.random() < 0.3:
            parts.append(self.seq(depth))
        return "|".join(parts)


PERL = r'''
my ($p, $s, $ng) = @ARGV;
if ($s =~ /$p/a) {
    my @o = ("1 1 $-[0] $+[0] | 1 g$ng $-[0] $+[0]");
    for my $i (1..$ng) { push @o, (defined $-[$i] ? "$-[$i] $+[$i]" : "-1 -1"); }
    print join(" ", @o);
} else { print "nomatch"; }
'''


PERL_ITER = r'''
use Encode;
my ($p, $s, $ng) = @ARGV;
$s = decode("UTF-8", $s);
sub b { my $x = shift; return length(encode("UTF-8", substr($s, 0, $x))); }
my @o = ($ng);
while ($s =~ /$p/ga) {
    push @o, ";", b($-[0]) . " " . b($+[0]);
    for my $i (1..$ng) { push @o, (defined $-[$i] ? b($-[$i]) . " " . b($+[$i]) : "-1 -1"); }
}
print join(" ", @o);
'''


def iter_agrees(got, want, perl):
    """Same matches as Python, and each match's group spans equal to Python's or to Perl's (the two
    disagree on some captures inside repeats that match empty; the engine follows one of them)."""
    g, w, q = (x.split(" ; ") for x in (got, want, perl))
    if len(g) != len(w) or len(g) != len(q) or g[0] != w[0]:
        return False
    for a, b, c in zip(g[1:], w[1:], q[1:]):
        if a.split()[:2] != b.split()[:2] or (a != b and a != c):
            return False
    return True


class Slow(Exception):
    pass


def _alarm(*_):
    raise Slow()


def expected(m, ngroups):
    if m is None:
        return "0 0 -1 -1 | 0 g%d" % ngroups + " -1" * (2 + 2 * ngroups)
    spans = [m.span(0)] + [m.span(k) for k in range(1, ngroups + 1)]
    return "1 1 %d %d | 1 g%d %s" % (m.start(), m.end(), ngroups, " ".join("%d %d" % s for s in spans))


def expected_iter(rx, t):
    """Python's re.finditer spans (bytes offsets into t's UTF-8), in the driver's iter format."""
    off = [0]
    for ch in t:
        off.append(off[-1] + len(ch.encode()))
    o = [str(rx.groups)]
    for m in rx.finditer(t):
        o.append(";")
        for k in range(rx.groups + 1):
            a, b = m.span(k)
            o.append("-1 -1" if a < 0 else "%d %d" % (off[a], off[b]))
    return " ".join(o)


def check_iter(exe, rnd, ncases, have_perl):
    """The match loop (re_iter_next) against re.finditer: ASCII texts with the whole syntax, and
    UTF-8 texts with ASCII-only atoms (empty matches must step over whole characters)."""
    cases = []
    while len(cases) < ncases:
        uni = rnd.random() < 0.35
        p = Gen(rnd, ATOMS_ASCII if uni else None).alt(0)
        if rnd.random() < 0.2:   # anchored or empty-matching on purpose
            pre, post = rnd.choice([("^", ""), ("", "$"), ("^", "$"), ("(?:", ")*"), ("(?:", ")?"),
                                    ("^(?:", ")*"), ("(?:", "|)"), ("", "|")])
            p = pre + p + post
        alpha = list(ALPHA) + (UNI if uni else [])
        for _ in range(3):
            cases.append((p, "".join(rnd.choice(alpha) for _ in range(rnd.randint(0, 10)))))
    cases = cases[:ncases]
    inp = "".join("%s\t%s\n" % c for c in cases)
    out = subprocess.run([exe, "iter"], input=inp.encode(), capture_output=True, timeout=1800,
                         check=True).stdout.decode().splitlines()
    bad = slow = quirk = invalid = 0
    for (p, t), got in zip(cases, out):
        try:
            rx = re.compile(re.sub(r"\(\?<(n\d+)>", r"(?P<\1>", p).replace("$", r"\Z"), re.ASCII)
        except re.error:
            invalid += 1   # e.g. an unbalanced wrapper: the engine must reject it too
            if got != "-1":
                bad += 1
                if bad <= 20:
                    print("ITER MISMATCH pattern %r text %r: Python rejects it, engine %s" % (p, t, got))
            continue
        signal.setitimer(signal.ITIMER_REAL, 2.0)
        try:
            want = expected_iter(rx, t)
        except Slow:
            slow += 1
            continue
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
        if got == want:
            continue
        if have_perl:
            r = subprocess.run(["perl", "-e", PERL_ITER, p.replace("$", r"\z"), t, str(rx.groups)],
                               capture_output=True, timeout=60)
            if iter_agrees(got, want, r.stdout.decode()):
                quirk += 1
                continue
        bad += 1
        if bad <= 20:
            print("ITER MISMATCH pattern %r text %r\n  python %s\n  engine %s" % (p, t, want, got))
    print("regex_stress iter: %d cases (%d invalid patterns), %d mismatches; %d where Python's sre "
          "differs and Perl agrees with the engine (per match); %d skipped (Python over 2 s)"
          % (len(out), invalid, bad, quirk, slow))
    return bad == 0 and len(out) == ncases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime", default=os.path.join(ROOT, "nova-compiler", "compiler", "nova_runtime.c"))
    ap.add_argument("--cases", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--cc", default="clang")
    ap.add_argument("--work", default=None)
    ap.add_argument("--iter-cases", type=int, default=None,
                    help="cases for the match-loop check (default: --cases)")
    a = ap.parse_args()

    src = open(a.runtime, encoding="utf-8", errors="replace").read()
    start = src.find("/* ── Regex Engine (parser + Pike VM")
    if start < 0:
        sys.exit("regex engine block not found in " + a.runtime)
    end = src.index("static void re_free(ReProg* prog) {", start)
    end = src.index("\n}\n", end) + 3
    work = a.work or tempfile.mkdtemp(prefix="regex_stress_")
    os.makedirs(work, exist_ok=True)
    with open(os.path.join(work, "engine.c"), "w") as f:
        f.write(src[start:end])
    with open(os.path.join(work, "drv.c"), "w") as f:
        f.write(DRIVER)
    exe = os.path.join(work, "drv")
    subprocess.run([a.cc, "-O2", "-w", "-o", exe, os.path.join(work, "drv.c")], check=True)

    rnd = random.Random(a.seed)
    cases = []
    while len(cases) < a.cases:
        p = Gen(rnd).alt(0)
        for _ in range(4):
            cases.append((p, "".join(rnd.choice(ALPHA) for _ in range(rnd.randint(0, 10)))))
    inp = "".join("%s\t%s\n" % c for c in cases[:a.cases])
    out = subprocess.run([exe], input=inp.encode(), capture_output=True, timeout=1800,
                         check=True).stdout.decode().splitlines()
    have_perl = shutil.which("perl") is not None
    signal.signal(signal.SIGALRM, _alarm)
    bad = slow = quirk = 0
    for (p, t), got in zip(cases, out):
        rx = re.compile(re.sub(r"\(\?<(n\d+)>", r"(?P<\1>", p).replace("$", r"\Z"), re.ASCII)
        signal.setitimer(signal.ITIMER_REAL, 2.0)
        try:
            m = rx.search(t)
        except Slow:
            slow += 1
            continue
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
        want = expected(m, rx.groups)
        if got == want:
            continue
        if have_perl:
            r = subprocess.run(["perl", "-e", PERL, p.replace("$", r"\z"), t, str(rx.groups)],
                               capture_output=True, timeout=60)
            if r.stdout.decode() == got:
                quirk += 1
                continue
        bad += 1
        if bad <= 20:
            print("MISMATCH pattern %r text %r\n  python %s\n  engine %s" % (p, t, want, got))
    print("regex_stress seed %d: %d cases, %d mismatches; %d where Python's sre differs and Perl "
          "agrees with the engine; %d skipped (Python over 2 s)%s"
          % (a.seed, len(out), bad, quirk, slow, "" if have_perl else " [no perl]"))
    iter_ok = check_iter(exe, rnd, a.cases if a.iter_cases is None else a.iter_cases, have_perl)
    if not a.work:
        shutil.rmtree(work, ignore_errors=True)
    sys.exit(1 if bad or len(out) != a.cases or not iter_ok else 0)


main()
