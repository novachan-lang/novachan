#!/usr/bin/env python3
"""S20.7 FALSIFIER (bound) -- how much does a STATIC read-set over-approximate a RUNTIME one?

S20.6 concedes one real loss to SolidJS/Svelte-style signals: a static read-set is the UNION over
all control-flow paths, so a face that reads `a.b.c` only inside `if show_details` carries that
leaf on EVERY render.  A signal system tracks what the render ACTUALLY read.

This bounds that loss WITHOUT needing a runtime.  For each face body, classify every field read as:

  UNCONDITIONAL -- executes on every call (at the function's base indentation level)
  CONDITIONAL   -- lexically inside an `if` / `else` / `match` arm / `while` / `for` block

`conditional / total` is the UPPER BOUND on over-invalidation: it is the fraction of a face's
read-set that a runtime tracker could sometimes exclude and a static one never can.  It is an upper
bound, not the actual loss, because a conditional read still often executes (the branch is taken).

NOVA blocks are INDENTATION-delimited, so nesting is measured by leading whitespace -- no parser
needed.  Reducers (fn whose first param type == return type) are excluded, exactly as m17_readset.py
does: they read everything by construction and are not faces (the 71.9% category error).
"""
import re, glob, sys

FN = re.compile(r'^fn\s+([a-z_0-9]+)\(([^)]*)\)(?:\s*->\s*([A-Za-z][A-Za-z0-9_]*))?\s*$')
COND_KW = re.compile(r'^(if|else|while|for|match)\b')
# a `match` ARM is `Pattern(..) =>` or `_ =>` -- itself a conditional level
ARM = re.compile(r'^.*=>\s*$|^.*=>\s+\S')


def indent_of(line):
    return len(line) - len(line.lstrip())


def analyse(path):
    lines = open(path, encoding='utf-8', errors='replace').read().split('\n')
    out = []
    i = 0
    while i < len(lines):
        m = FN.match(lines[i].rstrip())
        if not m:
            i += 1
            continue
        name, params, ret = m.group(1), m.group(2), m.group(3)
        # collect indented body
        body = []
        j = i + 1
        while j < len(lines):
            ln = lines[j]
            if ln.strip() == '':
                j += 1
                continue
            if indent_of(ln) == 0 and ln.strip():
                break
            body.append(ln)
            j += 1
        i = j
        if not params.strip() or ':' not in params.split(',')[0]:
            continue
        p0 = params.split(',')[0].strip()
        pname, ptype = [x.strip() for x in p0.split(':', 1)]
        if ret and ptype == ret:
            continue                      # reducer, not a face
        if not body:
            continue
        base = min(indent_of(l) for l in body if l.strip())
        # walk the body tracking whether we are inside a conditional block
        rd = re.compile(r'\b' + re.escape(pname) + r'\.([a-z_][a-z_0-9]*)')
        cond_stack = []                   # indents at which a conditional opened
        uncond, cond = set(), set()
        for ln in body:
            s = ln.strip()
            if not s or s.startswith('//'):
                continue
            ind = indent_of(ln)
            while cond_stack and ind <= cond_stack[-1]:
                cond_stack.pop()
            inside = len(cond_stack) > 0
            for f in rd.findall(ln):
                (cond if inside else uncond).add(f)
            if COND_KW.match(s) or ARM.match(s):
                cond_stack.append(ind)
        tot = len(uncond | cond)
        if tot == 0:
            continue
        only_cond = cond - uncond
        out.append((name, tot, len(only_cond)))
    return out


def main():
    rows = []
    for f in sorted(glob.glob('prism/*/*.nova')):
        rows.extend(analyse(f))
    if not rows:
        print('no faces found -- run from the repo root')
        return 1
    tot_leaves = sum(r[1] for r in rows)
    tot_cond = sum(r[2] for r in rows)
    fully_uncond = sum(1 for r in rows if r[2] == 0)
    print('faces analysed                        : %d' % len(rows))
    print('distinct field reads (union)          : %d' % tot_leaves)
    print('reads reachable ONLY conditionally    : %d  (%.1f%%)  <-- UPPER BOUND on over-invalidation'
          % (tot_cond, 100.0 * tot_cond / tot_leaves))
    print('faces with NO conditional-only read   : %d  (%.1f%%)  <-- static == runtime-precise here'
          % (fully_uncond, 100.0 * fully_uncond / len(rows)))
    worst = sorted(rows, key=lambda r: -r[2])[:8]
    print('\n-- faces where a signal system would win most --')
    for n, t, c in worst:
        if c == 0:
            break
        print('  %-38s %2d/%2d conditional-only' % (n, c, t))
    return 0


if __name__ == '__main__':
    sys.exit(main())
