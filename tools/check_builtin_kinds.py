#!/usr/bin/env python3
"""C-01 §8.51: check that a builtin's result kind has ONE source, its registration.

The IR builder (ir_infer_one in nova_compiler.nova) types the result of a builtin call from the
builtin's registered return type in ti_build_stdlib()/ti_build_stdlib_ext(): nt_int() is a raw int,
nt_bool() a raw C 0/1 (ir_seed_builtin_abi records them as @bret@<runtime symbol>). The only
hand-kept kinds are the commented exceptions in ir_builtin_kind_exception. This tool fails when:

  1. ir_infer_one's call-result block names an int or bool result itself (a hand list, the cause of
     every "builtin prints 1/0 instead of true/false" bug before §8.51);
  2. an exception is redundant: the registration already gives that symbol the same kind;
  3. a runtime body disagrees with its registration: a symbol registered bool returns something
     other than a 0/1 form, or one registered int returns a box or raw double bits (f2i), unless
     the exception table gives that symbol another kind;
  4. a symbol registered int or bool (and not lowered elsewhere) has no definition in the runtime;
  5. (C-01 §8.69) a runtime nova_rt_ function makes a handle with nova_coll_alloc (a kinded object
     nova_rc_free releases) but is not on the compiler's fresh-handle list (_wb6_is_fresh_handle),
     so compiled code would never drop what it returns, or a name on that list has no definition.
     (C-01 §8.75) The same two-way check for fresh Result/Option boxes (_wb6_is_result_box_alloc):
     a listed name must return a new box on every path of every definition (NOTBOX), proven from
     the runtime source by fresh_returns() below, and a function proven so must be listed
     (UNLISTED), or compiled code never drops its result.

Usage: python3 tools/check_builtin_kinds.py [--compiler-src F] [--runtime F]
Prints one line per problem and PASS / FAIL. Exit 0 on PASS, 1 on FAIL.
"""
import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEF_SRC = os.path.join(ROOT, "nova-compiler", "compiler", "nova_compiler.nova")
DEF_RT = os.path.join(ROOT, "nova-compiler", "compiler", "nova_runtime.c")
MIN_REGS = 1000          # ~1,300 registrations; far fewer means the parser broke, not the source

# A bool runtime body whose return is a variable or a cast the 0/1 pattern below cannot see, each
# checked by hand: regex_match returns re_exec's 1/0 match flag, path_within its 0/1 `within` flag.
BOOL_RETURN_OK = {
    "nova_rt_regex_match": {"(int64_t)result"},
    "nova_rt_path_within": {"within"},
}
# Registered int or bool names whose call is lowered to another symbol before codegen (the
# is_int / is_str / ... family to nova_rt_type_pred), so no runtime body exists by that name.
LOWERED = {"nova_rt_is_int", "nova_rt_is_float", "nova_rt_is_string", "nova_rt_is_bool",
           "nova_rt_is_list", "nova_rt_is_dict", "nova_rt_is_struct", "nova_rt_is_numeric",
           "nova_rt_asm", "nova_rt_cfg", "nova_rt_fn_ptr"}


def fn_text(src, name):
    m = re.search(r"^fn " + re.escape(name) + r"\(.*?(?=^fn |\Z)", src, re.M | re.S)
    return m.group(0) if m else ""


def balanced(s, i):
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "(":
            depth += 1
        elif s[j] == ")":
            depth -= 1
            if depth == 0:
                return j
    return -1


def split_top(s):
    out, depth, cur = [], 0, ""
    for c in s:
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        if c == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += c
    if cur.strip():
        out.append(cur.strip())
    return out


def registrations(src):
    """name -> registered return-type text (last registration wins, as in the compiler's dict)."""
    text = fn_text(src, "ti_build_stdlib") + fn_text(src, "ti_build_stdlib_ext")
    regs = {}
    for m in re.finditer(r'reg\["(\w+)"\]\s*=\s*NTypeScheme\(', text):
        end = balanced(text, m.end() - 1)
        body = text[m.end():end]
        k = body.find("nt_fn(")
        if k < 0:
            regs[m.group(1)] = None
            continue
        args = split_top(body[k + 6:balanced(body, k + 5)])
        regs[m.group(1)] = args[-1] if args else None
    return regs


def runtime_names(src):
    """surface name -> runtime symbol, as resolve_runtime_fn maps it (fallback nova_rt_<name>)."""
    body = fn_text(src, "resolve_runtime_fn")
    amap = {}
    for m in re.finditer(r'name == "(\w+)"((?:\s+or\s+name == "\w+")*)\s*\n\s*"(\w+)"', body):
        for n in [m.group(1)] + re.findall(r'"(\w+)"', m.group(2)):
            amap.setdefault(n, m.group(3))
    return amap


def verdicts(regs, amap):
    """runtime symbol -> "int" / "bool" / "x" (ir_seed_builtin_abi's agreement rule)."""
    out = {}
    for name, ret in regs.items():
        want = {"nt_int()": "int", "nt_bool()": "bool"}.get(ret, "x")
        sym = amap.get(name, "nova_rt_" + name)
        out[sym] = want if out.get(sym, want) == want else "x"
    return out


def exceptions(src):
    """symbol -> kind, from ir_builtin_kind_exception's `if name == ... return "K"` groups."""
    body = fn_text(src, "ir_builtin_kind_exception")
    out = {}
    for m in re.finditer(r"^\s*if (name == .*?)\n\s*return \"(\w+)\"", body, re.M):
        for n in re.findall(r'name == "(\w+)"', m.group(1)):
            out[n] = m.group(2)
    return out


def strip_c(text):
    """C source with comments, string and char literals blanked (so braces in them are inert)."""
    text = re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group(0)), text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    text = re.sub(r'"(?:\\.|[^"\\\n])*"', '""', text)
    return re.sub(r"'(?:\\.|[^'\\\n])+'", "'c'", text)


def c_bodies(rt):
    """function -> its definition's body (int64_t functions, the runtime's own static helpers too)."""
    clean = strip_c(rt)
    out = {}
    for m in re.finditer(r"^(?:static\s+)?(?:inline\s+)?int64_t\s+(\w+)\s*\([^;{)]*\)\s*\{", clean, re.M):
        depth = 0
        for j in range(m.end() - 1, len(clean)):
            if clean[j] == "{":
                depth += 1
            elif clean[j] == "}":
                depth -= 1
                if depth == 0:
                    out[m.group(1)] = clean[m.end():j]
                    break
    return out


def returns(body):
    return [r.strip() for r in re.findall(r"\breturn\b\s*([^;]*);", body)]


def is_bool_form(expr, bool_syms, bodies, seen=()):
    e = expr.strip()
    while e.startswith("(") and balanced(e, 0) == len(e) - 1:
        e = e[1:-1].strip()
    if e in ("0", "1"):
        return True
    if re.search(r"\?\s*1\s*:\s*0$", e):
        return True
    if e.startswith("!"):
        return True
    m = re.match(r"(\w+)\s*\(", e)
    if m and balanced(e, m.end() - 1) == len(e) - 1:
        f = m.group(1)
        if f in bool_syms:
            return True
        # a call to a runtime helper whose own returns are all 0/1 forms (nova_result_tag_is)
        if f in bodies and f not in seen and not f.startswith("nova_rt_"):
            rs = returns(bodies[f])
            return bool(rs) and all(is_bool_form(r, bool_syms, bodies, seen + (f,)) for r in rs)
        return False
    # a top-level comparison or logical operator (outside any parentheses) yields 0/1 in C
    depth, i = 0, 0
    while i < len(e):
        c = e[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif depth == 0:
            two = e[i:i + 2]
            if two in ("==", "!=", "<=", ">=", "&&", "||"):
                return True
            if c in "<>" and e[i + 1:i + 2] not in ("<", ">") and e[i - 1:i] not in ("<", ">", "-"):
                return True
        i += 1
    return False


# C-01 §8.75: the proof behind _wb6_is_result_box_alloc. A function returns a FRESH object when every
# `return` is one of: a call to a base constructor (an allocation whose count the caller owns), a call
# to a function already proven fresh, 0/NULL (nothing to drop), a ternary both of whose arms are
# fresh, a cast of one of those, or a local variable every assignment of which is fresh, whose
# address is never taken and which is never stepped (++, +=). A parameter, a literal, a cache slot
# or anything else fails, so the proof is fail-closed.
BOX_BASE = {"nova_sum_pack", "nova_result_pack"}  # a new Result/Option cell (exits on OOM)
CAST = re.compile(r"^\((?:const\s+)?(?:unsigned\s+)?\w+\s*\**\s*\)\s*")


def c_defs(rt):
    """function -> [(parameter names, body)], one entry per definition: a function defined once per
    platform or build (#ifdef) has several, and a proof must hold for each of them."""
    clean = strip_c(rt)
    out = {}
    for m in re.finditer(r"^(?:static\s+)?(?:inline\s+)?int64_t\s+(\w+)\s*\(([^;{)]*)\)\s*\{", clean, re.M):
        names = set()
        for piece in m.group(2).split(","):
            w = re.findall(r"\w+", piece)
            if w and w[-1] != "void":
                names.add(w[-1])
        depth = 0
        for j in range(m.end() - 1, len(clean)):
            if clean[j] == "{":
                depth += 1
            elif clean[j] == "}":
                depth -= 1
                if depth == 0:
                    out.setdefault(m.group(1), []).append((names, clean[m.end():j]))
                    break
    return out


def strip_outer(e):
    e = e.strip()
    while e.startswith("(") and balanced(e, 0) == len(e) - 1:
        e = e[1:-1].strip()
    return e


def split_ternary(e):
    """(then, else) for a top-level `c ? a : b`, else None."""
    depth, q = 0, -1
    for i, c in enumerate(e):
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif depth == 0 and c == "?" and q < 0:
            q = i
        elif depth == 0 and c == ":" and q >= 0:
            return e[q + 1:i], e[i + 1:]
    return None


def fresh_form(expr, params, body, proven, base, seen):
    e = strip_outer(expr)
    if e in ("0", "NULL"):
        return True
    t = split_ternary(e)
    if t:
        return all(fresh_form(x, params, body, proven, base, seen) for x in t)
    while CAST.match(e) and CAST.sub("", e, count=1):
        e = strip_outer(CAST.sub("", e, count=1))
    m = re.match(r"(\w+)\s*\(", e)
    if m and balanced(e, m.end() - 1) == len(e) - 1:
        f = m.group(1)
        return f in base or f in proven
    if re.fullmatch(r"[A-Za-z_]\w*", e):
        if e in params or e in seen:
            return False
        if re.search(r"&\s*" + e + r"\b|\b" + e + r"\s*(\+\+|--|[-+*/%&|^]=|<<=|>>=)|(\+\+|--)\s*" + e + r"\b", body):
            return False
        rhs = re.findall(r"(?<![\w.>])" + e + r"\s*=(?!=)\s*([^;]*);", body)
        return bool(rhs) and all(fresh_form(r, params, body, proven, base, seen | {e}) for r in rhs)
    return False


def fresh_returns(defs, base):
    """The functions (least fixpoint) every return of every definition of which is a fresh object."""
    proven, more = set(), True
    while more:
        more = False
        for f, variants in defs.items():
            if f in proven:
                continue
            ok = True
            for params, body in variants:
                rs = returns(body)
                # at least one return must allocate: a function that only returns 0 makes nothing
                if not any(strip_outer(r) not in ("0", "NULL") for r in rs) or \
                        not all(fresh_form(r, params, body, proven, base, frozenset()) for r in rs):
                    ok = False
                    break
            if ok:
                proven.add(f)
                more = True
    return proven


def list_names(src, fn):
    return set(re.findall(r"\b(nova_rt_\w+)\b", fn_text(src, fn)))


NON_INT = re.compile(r"\bf2i\s*\(|nova_rt_box_float|nova_box_|g_true_box|g_false_box")


def check(src, rt):
    problems = []
    regs = registrations(src)
    if len(regs) < MIN_REGS:
        return [f"PARSER: only {len(regs)} registrations found (expected at least {MIN_REGS})"]
    amap = runtime_names(src)
    verdict = verdicts(regs, amap)
    exc = exceptions(src)
    if not exc:
        problems.append("PARSER: ir_builtin_kind_exception not found or empty")

    # 1. no hand list for an int or bool result in ir_infer_one's call-result block
    one = fn_text(src, "ir_infer_one")
    a = one.find("let _rawfloat = 0")
    b = one.find('value == "nova_rt_tarray_getf"', a)
    if a < 0 or b < 0:
        problems.append("PARSER: ir_infer_one's call-result block not found")
    else:
        for m in re.finditer(r'rtype = "(int|bool)"', one[a:b]):
            problems.append(f"HANDLIST: ir_infer_one's call-result block sets rtype = \"{m.group(1)}\" "
                            "itself; register the builtin (or add a commented exception) instead")

    # 2. redundant exceptions
    for sym, kind in sorted(exc.items()):
        if verdict.get(sym) == kind:
            problems.append(f"REDUNDANT {sym}: excepted as {kind}, which its registration already says")

    # 3./4. runtime bodies against registrations
    bodies = c_bodies(rt)
    bool_syms = {s for s, k in verdict.items() if k == "bool"} | {s for s, k in exc.items() if k == "bool"}
    for sym in sorted(verdict):
        kind = verdict[sym]
        if kind not in ("int", "bool") or sym in exc or sym in LOWERED:
            continue
        if sym not in bodies:
            problems.append(f"NOBODY {sym}: registered {kind} but no runtime definition")
            continue
        for r in returns(bodies[sym]):
            if kind == "bool" and not is_bool_form(r, bool_syms, bodies) and r not in BOOL_RETURN_OK.get(sym, ()):
                problems.append(f"BOOLRET {sym}: registered bool, returns `{r}` (not a 0/1 form)")
            if kind == "int" and NON_INT.search(r):
                problems.append(f"INTRET {sym}: registered int, returns `{r}` (a box or raw double bits)")

    # 5. handle constructors against the compiler's fresh-handle list
    fresh_fn = fn_text(src, "_wb6_is_fresh_handle")
    fresh = set(re.findall(r"\b(nova_rt_\w+)\b", fresh_fn))
    if not fresh:
        problems.append("PARSER: _wb6_is_fresh_handle not found or empty")
    for sym in sorted(fresh):
        if sym not in bodies:
            problems.append(f"NOBODY {sym}: on _wb6_is_fresh_handle but no runtime definition")
    for sym in sorted(bodies):
        if sym.startswith("nova_rt_") and "nova_coll_alloc(" in bodies[sym] and sym not in fresh:
            problems.append(f"NOTFRESH {sym}: returns a nova_coll_alloc handle but is not on "
                            "_wb6_is_fresh_handle, so compiled code never drops it")

    # 5b. (C-01 §8.75) fresh Result/Option boxes, both ways
    proven = fresh_returns(c_defs(rt), BOX_BASE)
    fn = "_wb6_is_result_box_alloc"
    listed = list_names(src, fn)
    if not listed:
        problems.append(f"PARSER: {fn} not found or empty")
    for sym in sorted(listed):
        if sym not in bodies:
            problems.append(f"NOBODY {sym}: on {fn} but no runtime definition")
        elif sym not in proven:
            problems.append(f"NOTBOX {sym}: on {fn}, but a return is not a fresh Result/Option box, "
                            "so a drop could free a box still named elsewhere")
        if re.search(r"declare i64 @" + sym + r"\([^\n]*\b(readonly|readnone)\b", src):
            problems.append(f"READONLY {sym}: on {fn} but declared readonly, so LLVM may merge "
                            "two calls and both results would be dropped")
    for sym in sorted(p for p in proven - listed if p.startswith("nova_rt_")):
        problems.append(f"UNLISTED {sym}: returns a fresh Result/Option box on every path but is "
                        f"not on {fn}, so compiled code never drops it")
    return problems, len(regs), sum(1 for k in verdict.values() if k in ("int", "bool")), len(exc)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compiler-src", default=DEF_SRC)
    ap.add_argument("--runtime", default=DEF_RT)
    args = ap.parse_args()
    src = open(args.compiler_src, encoding="utf-8", errors="replace").read()
    rt = open(args.runtime, encoding="utf-8", errors="replace").read()
    res = check(src, rt)
    if isinstance(res, list):
        problems, counts = res, ""
    else:
        problems, nreg, nkind, nexc = res
        counts = f" ({nreg} registrations, {nkind} int/bool runtime symbols, {nexc} exceptions)"
    for p in problems:
        print(p)
    print(("FAIL: %d problem(s)" % len(problems) if problems else "PASS") + counts)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
