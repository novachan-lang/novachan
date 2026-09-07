#!/usr/bin/env python3
"""S20.7 FALSIFIER, TRANSITIVE -- closes the stated limitation of m34_conditional_reads.py.

m34_conditional_reads.py measured only DIRECT `p.field` reads, so a delegated read behind a
conditional (`if x { helper(p) }`, where ALL of helper's read-set is conditional) was invisible.
M1.7 showed direct-only counting undercounts read-sets by 34% once callees are followed, so that
bound was necessarily incomplete.

This reuses m17_readset.py's own machinery (load_fns + the delegation fixed point) and runs it
TWICE:

  trans        -- the fixed point over ALL delegation edges          (the static read-set)
  trans_uncond -- the fixed point over UNCONDITIONAL edges only, seeded with UNCONDITIONAL
                  direct reads only                                  (what always executes)

`trans - trans_uncond` is the set of leaves a face reads only on SOME paths -- exactly what a
runtime signal tracker can exclude and a static read-set cannot. That difference is the
over-invalidation NOVA concedes in S20.6.

LOOPS.  A `for`/`while` body executes whenever the collection is non-empty, which for UI lists is
the normal case, and a signal system would register those reads too.  Counting loops as
"conditional" therefore OVERSTATES the loss.  Both variants are reported: `if`/`else`/`match`-arm
are always conditional (they genuinely branch); loops are switchable.
"""
import os
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from m17_readset import load_fns, load_types, reach  # noqa: E402

BRANCH = re.compile(r'^(if|else|elif)\b')
LOOP = re.compile(r'^(while|for)\b')
ARM = re.compile(r'=>')


def cond_line_map(body, loops_conditional):
    """index -> True if that body line sits inside a branching construct."""
    lines = body.split('\n')
    out = [False] * len(lines)
    stack = []                              # indents at which a conditional opened
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s or s.startswith('//'):
            continue
        ind = len(ln) - len(ln.lstrip())
        while stack and ind <= stack[-1]:
            stack.pop()
        out[i] = len(stack) > 0
        opens = bool(BRANCH.match(s)) or (ARM.search(s) and s.endswith('=>'))
        if loops_conditional:
            opens = opens or bool(LOOP.match(s))
        if opens:
            stack.append(ind)
    return lines, out


def run(F, loops_conditional):
    direct, direct_u = defaultdict(set), defaultdict(set)
    edges, edges_u = defaultdict(set), defaultdict(set)

    for fn, (typed, pos, ret, body, mod) in F.items():
        lines, cond = cond_line_map(body, loops_conditional)
        pvars = {pv for pv, _ in typed}
        for i, ln in enumerate(lines):
            for pv in pvars:
                for fm in re.finditer(re.escape(pv) + r'((?:\.[a-z_]\w*)+)', ln):
                    leaf = fm.group(1)[1:]
                    direct[(fn, pv)].add(leaf)
                    if not cond[i]:
                        direct_u[(fn, pv)].add(leaf)
            for cm in re.finditer(r'\b([a-z_]\w*)\s*\(([^()]*)\)', ln):
                callee, args = cm.group(1), cm.group(2)
                if callee not in F or callee == fn:
                    continue
                cpos = F[callee][1]
                for idx, a in enumerate(args.split(',')):
                    if a.strip() in pvars and idx < len(cpos):
                        edges[(fn, a.strip())].add((callee, cpos[idx]))
                        if not cond[i]:
                            edges_u[(fn, a.strip())].add((callee, cpos[idx]))

    def fixpoint(seed, eds):
        t = {k: set(v) for k, v in seed.items()}
        for k in eds:
            t.setdefault(k, set())
        for _ in range(64):
            changed = False
            for k, outs in eds.items():
                acc = set(t.get(k, ()))
                for c in outs:
                    acc |= t.get(c, set())
                if acc != t.get(k, set()):
                    t[k] = acc
                    changed = True
            if not changed:
                break
        return t

    return fixpoint(direct, edges), fixpoint(direct_u, edges_u)


def main():
    root = 'prism'
    F = load_fns(root)
    types = load_types(root)
    for loops_conditional in (False, True):
        trans, trans_u = run(F, loops_conditional)
        rows = []
        for fn, (typed, pos, ret, body, mod) in F.items():
            for pv, pt in typed:
                if pt not in types:
                    continue                       # not a struct param
                if ret and pt == ret:
                    continue                       # reducer, not a face (M1.7 correction 1)
                tot = trans.get((fn, pv), set())
                if not tot:
                    continue
                only = tot - trans_u.get((fn, pv), set())
                rows.append((fn, pv, len(tot), len(only)))
        if not rows:
            print('no faces found -- run from the repo root')
            return 1
        tl = sum(r[2] for r in rows)
        cl = sum(r[3] for r in rows)
        clean = sum(1 for r in rows if r[3] == 0)
        label = 'loops COUNTED as conditional' if loops_conditional else 'loops treated as executing'
        print('=== %s ===' % label)
        print('  face/param pairs                    : %d' % len(rows))
        print('  transitive read-set leaves (sum)    : %d' % tl)
        print('  conditional-only leaves             : %d  (%.1f%%)' % (cl, 100.0 * cl / max(tl, 1)))
        print('  pairs where static == runtime-exact : %d  (%.1f%%)' % (clean, 100.0 * clean / len(rows)))
        worst = sorted(rows, key=lambda r: -r[3])[:5]
        shown = [w for w in worst if w[3] > 0]
        if shown:
            print('  worst (a signal system would win):')
            for fn, pv, t, c in shown:
                print('    %-40s %3d/%3d' % (fn, c, t))
        print()
    return 0


if __name__ == '__main__':
    sys.exit(main())
