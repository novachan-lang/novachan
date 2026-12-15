#!/usr/bin/env python3
"""Roadmap 3.8: every `readonly` / `readnone` the compiler puts on a runtime declaration must be true.

The compiler declares runtime functions with LLVM memory attributes so LLVM can hoist, merge and
delete calls. A wrong one is a miscompile, not a slowdown: `readonly` on a function that sets the
error flag lets LLVM delete an unused call and lose the error; `readnone` on a function that reads
a boxed float lets LLVM move the call past the code that frees the box.

This check compiles nova_runtime.c to LLVM IR at -O2, in both tag modes, and reads the memory
effects LLVM infers for each function body. A declaration is confirmed when the inferred effects
are no stronger than the attribute (readnone: no memory access at all; readonly: no write anywhere).
LLVM's inference is conservative (an atomic, a lock or a libm call that may set errno reads as a
write), so a declaration it cannot confirm may still be true; such a declaration must be listed in
tools/ir_attrs_debt.txt with a reason. The run fails on:
  - an unconfirmed declaration not in the debt list (a new or changed attribute must be proved);
  - a debt entry that is now confirmed or no longer declared (the list must only shrink);
  - a declared function the runtime does not define (the attribute names nothing);
  - zero declarations found (a parser that matches nothing would pass).

Usage: check_ir_attrs.py [--compiler-src PATH] [--runtime PATH] [--debt PATH] [--cc clang]
"""
import argparse, os, re, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def inferred_effects(cc, runtime, defines):
    """{function: [effect values]} from clang -O2's inferred memory(...) attributes."""
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "rt.ll")
        subprocess.run([cc, "-O2", "-S", "-emit-llvm", "-w", *defines, "-o", out, runtime],
                       check=True, timeout=900)
        ll = open(out).read()
    groups = {m.group(1): m.group(2) for m in re.finditer(r"^attributes #(\d+) = \{(.*)\}$", ll, re.M)}
    eff = {}
    for m in re.finditer(r"^define [^@]*@([\w.]+)\(.*?\)([^{]*)\{", ll, re.M):
        vals = ["readwrite"]   # no memory(...) attribute: may read and write anything
        for g in re.findall(r"#(\d+)", m.group(2)):
            mm = re.search(r"\bmemory\(([^)]*)\)", groups.get(g, ""))
            if mm:
                vals = [v.split(":")[-1].strip() for v in mm.group(1).split(",")]
        eff[m.group(1)] = vals
    return eff


def declared(src):
    """{(function, attr)} for every runtime declaration string carrying readonly or readnone."""
    out = set()
    for m in re.finditer(r'"declare [^"\n]*?@(nova_[\w.]+)\([^)"]*\)([^"\n]*)"', src):
        if re.search(r"\breadnone\b", m.group(2)): out.add((m.group(1), "readnone"))
        elif re.search(r"\breadonly\b", m.group(2)): out.add((m.group(1), "readonly"))
    return out


def confirmed(attr, vals):
    if attr == "readnone":
        return all(v == "none" for v in vals)
    return all("write" not in v for v in vals)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compiler-src", default=os.path.join(ROOT, "nova-compiler/compiler/nova_compiler.nova"))
    ap.add_argument("--runtime", default=os.path.join(ROOT, "nova-compiler/compiler/nova_runtime.c"))
    ap.add_argument("--debt", default=os.path.join(ROOT, "tools/ir_attrs_debt.txt"))
    ap.add_argument("--cc", default="clang")
    ap.add_argument("--write-debt", action="store_true",
                    help="print the current unconfirmed set in debt-file form (for review, not CI)")
    a = ap.parse_args()

    decls = declared(open(a.compiler_src).read())
    if not decls:
        print("FAIL: no readonly/readnone runtime declarations found; the parser no longer matches"); return 1
    # Roadmap 1.8: tags on is the runtime's default; tags off needs -DNOVA_TAGS_ACTIVE=0.
    modes = {"tags off": inferred_effects(a.cc, a.runtime, ["-DNOVA_TAGS_ACTIVE=0"]),
             "tags on": inferred_effects(a.cc, a.runtime, [])}

    debt = {}
    if os.path.exists(a.debt):
        for line in open(a.debt):
            line = line.split("#", 1)[0].strip()
            if line:
                name, attr, reason = (line.split(None, 2) + ["", ""])[:3]
                debt[(name, attr)] = reason

    problems, unconfirmed = [], {}
    for name, attr in sorted(decls):
        why = []
        for mode, eff in modes.items():
            if name not in eff:
                problems.append(f"{name}: declared {attr} but the runtime defines no such function ({mode})")
            elif not confirmed(attr, eff[name]):
                why.append(f"{mode}: {','.join(eff[name])}")
        if why:
            unconfirmed[(name, attr)] = "; ".join(why)
    if a.write_debt:
        for (name, attr), w in sorted(unconfirmed.items()):
            print(f"{name} {attr} unreviewed ({w})")
        return 0
    for key, w in sorted(unconfirmed.items()):
        if key not in debt:
            problems.append(f"{key[0]}: declared {key[1]}, LLVM infers [{w}]; prove it and list it in "
                            f"{os.path.relpath(a.debt, ROOT)} with the reason, or drop the attribute")
    for key in sorted(debt):
        if key not in decls:
            problems.append(f"{key[0]} {key[1]}: in the debt list but no longer declared that way; remove the line")
        elif key not in unconfirmed:
            problems.append(f"{key[0]} {key[1]}: in the debt list but now confirmed; remove the line")

    print(f"IR ATTRS: {len(decls)} readonly/readnone declarations, {len(decls) - len(unconfirmed)} confirmed "
          f"by LLVM in both tag modes, {len(unconfirmed)} unconfirmed ({len(debt)} listed as debt), "
          f"{len(problems)} problem(s)")
    for p in problems:
        print("  " + p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
