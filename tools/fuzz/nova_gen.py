#!/usr/bin/env python3
"""Random NOVA program generator for roadmap item 0.8 (design: NOVA_DESIGN/FUZZ_0_8_DESIGN.md).

The generator is also the oracle: every program is built as a small AST, evaluated here with NOVA's
defined integer rules, and rendered to source. So a file comes with the exact lines a correct build
must print, and a bug that every build shares is still caught.

    python3 nova_gen.py --seed 7 --units 25 > case.nova        # the program
    python3 nova_gen.py --seed 7 --units 25 --expected         # what it must print

Same seed, same program, on every machine (only `random.Random(seed)` is used).
"""
import argparse
import copy
import random
import sys

U64 = 1 << 64
I64_MIN = -(1 << 63)
I64_MAX = (1 << 63) - 1
FOLD = 1000003
MAX_DEPTH = 3          # statement nesting
MAX_EXPR = 3           # expression depth
LOOP_MAX = 6           # for i in range(K), K <= LOOP_MAX
LIST_CAP = 4096        # a list longer than this makes the unit invalid (keeps runs fast)
STR_CAP = 4096
EDGE = [0, 1, -1, 2, 7, 31, 32, 63, 64, 65, 255, 1000003, 2147483647, -2147483648,
        I64_MAX, I64_MIN, I64_MAX - 1, I64_MIN + 1]


class Undefined(Exception):
    """The candidate program would do something NOVA leaves to a panic (divide by zero, empty
    index, missing key). The generator never emits those; the reducer skips such candidates."""


def wrap(x):
    x %= U64
    return x - U64 if x >= (1 << 63) else x


def c_div(a, b):
    if b == 0:
        raise Undefined("div by zero")
    if a == I64_MIN and b == -1:
        raise Undefined("min / -1 overflows")   # roadmap 3.4: a checked `/` panics here
    q = abs(a) // abs(b)
    return wrap(q if (a < 0) == (b < 0) else -q)


def c_mod(a, b):
    if b == 0:
        raise Undefined("mod by zero")
    if a == I64_MIN and b == -1:
        return 0
    return a - b * c_div(a, b)


def shl(a, n):
    n %= U64                     # the count is read as unsigned
    return 0 if n >= 64 else wrap(a << n)


def shr(a, n):
    n %= U64
    if n >= 64:
        return -1 if a < 0 else 0
    return a >> n                # Python >> on a negative int is arithmetic, like ashr


# Roadmap 3.4: `+ - *` panic on overflow, `wrapping_add/sub/mul` wrap. The oracle notes every
# `bin` node that overflowed while the kept units ran (OVERFLOWED, by node id) and render() writes
# those as wrapping_* calls, the rest as plain operators, so a file exercises both the checked
# and the wrapping forms and never panics.
EXACT = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b}
WRAPPING = {"+": "wrapping_add", "-": "wrapping_sub", "*": "wrapping_mul"}
OVERFLOWED = set()


def bin_node(e, a, b):
    if e[1] in EXACT:
        r = EXACT[e[1]](a, b)
        if not I64_MIN <= r <= I64_MAX:
            OVERFLOWED.add(id(e))
        return wrap(r)
    return BINOPS[e[1]](a, b)


BINOPS = {
    "+": lambda a, b: wrap(a + b),
    "-": lambda a, b: wrap(a - b),
    "*": lambda a, b: wrap(a * b),
    "/": c_div,
    "%": c_mod,
    "&": lambda a, b: wrap(a & b),
    "|": lambda a, b: wrap(a | b),
    "^": lambda a, b: wrap(a ^ b),
    "<<": shl,
    ">>": shr,
}
CMPS = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b,
        ">=": lambda a, b: a >= b, "==": lambda a, b: a == b, "!=": lambda a, b: a != b}

# Locals every unit declares on its first lines (never deleted by the reducer).
INT_VARS = ["v0", "v1", "v2", "v3"]
LIST_VARS = ["xs0", "xs1"]


def lit_src(n):
    if n == I64_MIN:
        return "(-9223372036854775807 - 1)"
    return "(%d)" % n if n < 0 else str(n)


def nz_div(op, a, b):
    """`/` and `%` divide by nz(b), a helper that maps 0 to 1, so no generated program divides by 0."""
    return ("bin", op, a, ("nz", b))


# ---------------------------------------------------------------- generation

class Gen:
    def __init__(self, rng, helpers):
        self.r = rng
        self.helpers = helpers           # number of h* helpers in this file

    def lit(self):
        r = self.r.random()
        if r < 0.35:
            return ("lit", self.r.randint(-10, 10))
        if r < 0.6:
            return ("lit", self.r.choice(EDGE))
        return ("lit", self.r.randint(-100000, 100000))

    def expr(self, depth, scope, params=None):
        """An int expression. scope: loop variables visible here; params: helper parameters."""
        r = self.r
        if depth >= MAX_EXPR or r.random() < 0.25:
            leaves = ["lit"] * 2 + ["var"] * 3
            if params is None:
                leaves += ["len", "idx", "slen", "field", "dget"]
            k = r.choice(leaves)
            names = list(params) if params is not None else INT_VARS + scope
            if k == "lit":
                return self.lit()
            if k == "var":
                return ("var", r.choice(names))
            if k == "len":
                return ("len", r.choice(LIST_VARS))
            if k == "idx":
                return ("idx", r.choice(LIST_VARS), self.expr(depth + 1, scope))
            if k == "slen":
                return ("slen", "s0")
            if k == "field":
                return ("field", "p0", r.choice(["a", "b"]))
            return ("dget", "d0", self.expr(depth + 1, scope))
        k = r.random()
        if params is None and self.helpers and k < 0.1:
            return ("call", "h%d" % r.randrange(self.helpers),
                    self.expr(depth + 1, scope), self.expr(depth + 1, scope))
        if params is None and k < 0.16:
            return ("reduce", r.choice(LIST_VARS), r.choice(["+", "^"]), self.lit())
        op = r.choice(list(BINOPS))
        a, b = self.expr(depth + 1, scope, params), self.expr(depth + 1, scope, params)
        return nz_div(op, a, b) if op in ("/", "%") else ("bin", op, a, b)

    def cond(self, scope, depth=0):
        r = self.r
        k = r.random()
        if depth < 2 and k < 0.15:
            return ("and" if r.random() < 0.5 else "or", self.cond(scope, depth + 1),
                    self.cond(scope, depth + 1))
        if depth < 2 and k < 0.22:
            return ("not", self.cond(scope, depth + 1))
        return ("cmp", r.choice(list(CMPS)), self.expr(1, scope), self.expr(1, scope))

    def stmt(self, depth, scope):
        r = self.r
        k = r.random()
        if depth < MAX_DEPTH and k < 0.12:
            then = self.block(depth + 1, scope)
            els = self.block(depth + 1, scope) if r.random() < 0.5 else []
            return ("if", self.cond(scope), then, els)
        if depth < MAX_DEPTH and k < 0.22:
            iv = "i%d" % depth
            return ("for", iv, r.randint(1, LOOP_MAX), self.block(depth + 1, scope + [iv]))
        if k < 0.30:
            return ("push", r.choice(LIST_VARS), self.expr(1, scope))
        if k < 0.36:
            return ("setidx", r.choice(LIST_VARS), self.expr(1, scope), self.expr(1, scope))
        if k < 0.40:
            return ("map", r.choice(LIST_VARS), r.choice(LIST_VARS), self.lit(), self.lit())
        if k < 0.44:
            return ("filter", r.choice(LIST_VARS), r.choice(LIST_VARS), r.choice(list(CMPS)),
                    self.lit())
        if k < 0.50:
            return ("sapp", "s0", self.expr(1, scope))
        if k < 0.56:
            return ("dset", "d0", self.expr(1, scope), self.expr(1, scope))
        if k < 0.62:
            return ("fset", "p0", r.choice(["a", "b"]), self.expr(1, scope))
        return ("assign", r.choice(INT_VARS), self.expr(0, scope))

    def block(self, depth, scope):
        return [self.stmt(depth, scope) for _ in range(self.r.randint(1, 4 if depth else 12))]

    def helper(self):
        return ("helper", self.expr(0, [], params=("a", "b")))


def make_file(seed, units):
    """A file: helpers, then `units` units, each a valid (oracle-accepted) program."""
    rng = random.Random(seed)
    nh = rng.randint(0, 3)
    g = Gen(rng, nh)
    helpers = [g.helper() for _ in range(nh)]
    body = []
    for _ in range(units):
        for _attempt in range(50):
            u = g.block(0, [])
            try:
                eval_unit(u, helpers)
                break
            except Undefined:
                continue
        else:
            u = [("assign", "v0", ("lit", 0))]
        body.append(u)
    return {"helpers": helpers, "units": body}


# ---------------------------------------------------------------- oracle

class State:
    def __init__(self):
        self.ints = {v: 0 for v in INT_VARS}
        self.lists = {"xs0": [3, -4, 5], "xs1": [1, 2]}
        self.s0 = "x"
        self.d0 = {"k%d" % i: i for i in range(8)}
        self.p0 = {"a": 1, "b": 2}
        self.t = 0
        self.key = ""
        self.ck = 0

    def epilogue(self):
        """Every local ends in the checksum: NOVA rejects a local that is never read, and the final
        state is checked too."""
        for v in [self.ints[n] for n in INT_VARS] + [self.t, len(self.key)] + [
                len(self.lists[n]) for n in LIST_VARS] + [
                len(self.s0), len(self.d0), self.p0["a"], self.p0["b"]]:
            self.fold(v)

    def fold(self, v):
        self.ck = wrap(self.ck * FOLD + v)


def ev(e, st, env, helpers):
    k = e[0]
    if k == "lit":
        return e[1]
    if k == "var":
        return env[e[1]] if e[1] in env else st.ints[e[1]]
    if k == "bin":
        return bin_node(e, ev(e[2], st, env, helpers), ev(e[3], st, env, helpers))
    if k == "nz":
        v = ev(e[1], st, env, helpers)
        return 1 if v == 0 else v
    if k == "len":
        return len(st.lists[e[1]])
    if k == "idx":
        xs = st.lists[e[1]]
        return xs[safe_index(ev(e[2], st, env, helpers), len(xs))]
    if k == "slen":
        return len(st.s0)
    if k == "field":
        return st.p0[e[2]]
    if k == "dget":
        key = "k%d" % (ev(e[2], st, env, helpers) & 7)
        if key not in st.d0:
            raise Undefined("missing key")
        return st.d0[key]
    if k == "call":
        a, b = ev(e[2], st, env, helpers), ev(e[3], st, env, helpers)
        return ev(helpers[int(e[1][1:])][1], st, {"a": a, "b": b}, helpers)
    if k == "reduce":
        acc = e[3][1]
        for x in st.lists[e[1]]:
            acc = BINOPS[e[2]](acc, x)
        return acc
    raise AssertionError(k)


def safe_index(i, n):
    if n == 0:
        raise Undefined("index into empty list")
    return c_mod(c_mod(i, n) + n, n)


def ev_cond(c, st, env, helpers):
    k = c[0]
    if k == "cmp":
        return CMPS[c[1]](ev(c[2], st, env, helpers), ev(c[3], st, env, helpers))
    if k == "and":
        return ev_cond(c[1], st, env, helpers) and ev_cond(c[2], st, env, helpers)
    if k == "or":
        return ev_cond(c[1], st, env, helpers) or ev_cond(c[2], st, env, helpers)
    return not ev_cond(c[1], st, env, helpers)


def exec_block(stmts, st, env, helpers):
    for s in stmts:
        exec_stmt(s, st, env, helpers)


def exec_stmt(s, st, env, helpers):
    k = s[0]
    if k == "assign":
        st.ints[s[1]] = ev(s[2], st, env, helpers)
        st.fold(st.ints[s[1]])
    elif k == "push":
        xs = st.lists[s[1]]
        xs.append(ev(s[2], st, env, helpers))
        if len(xs) > LIST_CAP:
            raise Undefined("list too long")
        st.fold(len(xs))
    elif k == "setidx":
        xs = st.lists[s[1]]
        i = safe_index(ev(s[2], st, env, helpers), len(xs))
        st.t = i
        xs[i] = ev(s[3], st, env, helpers)
        st.fold(xs[i])
    elif k == "map":
        st.lists[s[1]] = [wrap(x * s[3][1] + s[4][1]) for x in st.lists[s[2]]]
        st.fold(len(st.lists[s[1]]))
    elif k == "filter":
        ys = [x for x in st.lists[s[2]] if CMPS[s[3]](x, s[4][1])]
        ys.append(s[4][1])           # rendered as a push, so the list is never empty
        st.lists[s[1]] = ys
        st.fold(len(ys))
    elif k == "sapp":
        st.s0 = st.s0 + str(ev(s[2], st, env, helpers))
        if len(st.s0) > STR_CAP:
            raise Undefined("string too long")
        st.fold(len(st.s0))
    elif k == "dset":
        key = "k%d" % (ev(s[2], st, env, helpers) & 7)
        st.key = key
        st.d0[key] = ev(s[3], st, env, helpers)
        st.fold(st.d0[key])
    elif k == "fset":
        st.p0[s[2]] = ev(s[3], st, env, helpers)
        st.fold(st.p0[s[2]])
    elif k == "if":
        exec_block(s[2] if ev_cond(s[1], st, env, helpers) else s[3], st, env, helpers)
    elif k == "for":
        for i in range(s[2]):
            inner = dict(env)
            inner[s[1]] = i
            exec_block(s[3], st, inner, helpers)
    else:
        raise AssertionError(k)


def eval_unit(unit, helpers):
    st = State()
    exec_block(unit, st, {}, helpers)
    st.epilogue()
    return st.ck


# ---------------------------------------------------------------- rendering

def src(e):
    k = e[0]
    if k == "lit":
        return lit_src(e[1])
    if k == "var":
        return e[1]
    if k == "bin":
        if e[1] in WRAPPING and id(e) in OVERFLOWED:
            return "%s(%s, %s)" % (WRAPPING[e[1]], src(e[2]), src(e[3]))
        return "(%s %s %s)" % (src(e[2]), e[1], src(e[3]))
    if k == "nz":
        return "nz(%s)" % src(e[1])
    if k == "len":
        return "len(%s)" % e[1]
    if k == "idx":
        n = "len(%s)" % e[1]
        return "%s[((%s %% %s) + %s) %% %s]" % (e[1], src(e[2]), n, n, n)
    if k == "slen":
        return "len(%s)" % e[1]
    if k == "field":
        return "%s.%s" % (e[1], e[2])
    if k == "dget":
        return '%s["k" + str(%s & 7)]' % (e[1], src(e[2]))
    if k == "call":
        return "%s(%s, %s)" % (e[1], src(e[2]), src(e[3]))
    if k == "reduce":
        body = "%s(acc, x)" % WRAPPING[e[2]] if e[2] in WRAPPING else "acc %s x" % e[2]
        return "list_reduce(%s, %s, fn(acc, x) %s)" % (e[1], src(e[3]), body)
    raise AssertionError(k)


def csrc(c):
    k = c[0]
    if k == "cmp":
        return "%s %s %s" % (src(c[2]), c[1], src(c[3]))
    if k in ("and", "or"):
        return "(%s) %s (%s)" % (csrc(c[1]), k, csrc(c[2]))
    return "not (%s)" % csrc(c[1])


def render_block(stmts, ind, out):
    for s in stmts:
        render_stmt(s, ind, out)


def fold_line(ind, v):
    return "%sck = wrapping_add(wrapping_mul(ck, %d), %s)" % (ind, FOLD, v)


def render_stmt(s, ind, out):
    k = s[0]
    if k == "assign":
        out += ["%s%s = %s" % (ind, s[1], src(s[2])), fold_line(ind, s[1])]
    elif k == "push":
        out += ["%spush(%s, %s)" % (ind, s[1], src(s[2])), fold_line(ind, "len(%s)" % s[1])]
    elif k == "setidx":
        n = "len(%s)" % s[1]
        at = "((%s %% %s) + %s) %% %s" % (src(s[2]), n, n, n)
        out += ["%st = %s" % (ind, at), "%s%s[t] = %s" % (ind, s[1], src(s[3])),
                fold_line(ind, "%s[t]" % s[1])]
    elif k == "map":
        out += ["%s%s = map(%s, fn(x) wrapping_add(wrapping_mul(x, %s), %s))" % (ind, s[1], s[2], lit_src(s[3][1]),
                                                         lit_src(s[4][1])),
                fold_line(ind, "len(%s)" % s[1])]
    elif k == "filter":
        out += ["%s%s = filter(%s, fn(x) x %s %s)" % (ind, s[1], s[2], s[3], lit_src(s[4][1])),
                "%spush(%s, %s)" % (ind, s[1], lit_src(s[4][1])),
                fold_line(ind, "len(%s)" % s[1])]
    elif k == "sapp":
        out += ["%ss0 = s0 + str(%s)" % (ind, src(s[2])), fold_line(ind, "len(s0)")]
    elif k == "dset":
        key = '"k" + str(%s & 7)' % src(s[2])
        out += ["%skey = %s" % (ind, key), "%sd0[key] = %s" % (ind, src(s[3])),
                fold_line(ind, "d0[key]")]
    elif k == "fset":
        out += ["%sp0.%s = %s" % (ind, s[2], src(s[3])), fold_line(ind, "p0.%s" % s[2])]
    elif k == "if":
        out.append("%sif %s" % (ind, csrc(s[1])))
        render_block(s[2], ind + "    ", out)
        if s[3]:
            out.append("%selse" % ind)
            render_block(s[3], ind + "    ", out)
    elif k == "for":
        out.append("%sfor %s in range(%d)" % (ind, s[1], s[2]))
        render_block(s[3], ind + "    ", out)
    else:
        raise AssertionError(k)


PRELUDE = """type P
    a: int
    b: int

fn nz(b: int) -> int
    if b == 0
        return 1
    return b
"""


def render(prog, names=None):
    """Source text. names: the unit numbers to keep (all when None); a reduced file keeps its
    original unit number so the finding still reads u17=..."""
    OVERFLOWED.clear()                  # which `bin` nodes overflow, in exactly the units kept
    for n in (names if names is not None else range(len(prog["units"]))):
        try:
            eval_unit(prog["units"][n], prog["helpers"])
        except Undefined:
            pass
    out = [PRELUDE]
    for i, h in enumerate(prog["helpers"]):
        out.append("fn h%d(a: int, b: int) -> int\n    return %s\n" % (i, src(h[1])))
    idx = names if names is not None else range(len(prog["units"]))
    for n in idx:
        lines = ["fn u%d() -> int" % n,
                 "    let ck = 0"] + ["    let %s = 0" % v for v in INT_VARS] + [
                 "    let xs0 = [3, -4, 5]", "    let xs1 = [1, 2]", '    let s0 = "x"',
                 "    let d0 = {}", "    for i in range(8)", '        d0["k" + str(i)] = i',
                 "    let p0 = P(1, 2)", "    let t = 0", '    let key = ""']
        render_block(prog["units"][n], "    ", lines)
        tail = INT_VARS + ["t", "len(key)"] + ["len(%s)" % n for n in LIST_VARS] + [
            "len(s0)", "len(d0)", "p0.a", "p0.b"]
        lines += [fold_line("    ", v) for v in tail] + ["    ck"]
        out.append("\n".join(lines) + "\n")
    out.append("fn main()")
    for n in idx:
        out.append('    print("u%d=" + str(u%d()))' % (n, n))
    return "\n".join(out) + "\n"


def expected(prog, names=None):
    idx = names if names is not None else range(len(prog["units"]))
    return ["u%d=%d" % (n, eval_unit(prog["units"][n], prog["helpers"])) for n in idx]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--units", type=int, default=25)
    ap.add_argument("--expected", action="store_true", help="print the oracle's lines instead")
    a = ap.parse_args()
    prog = make_file(a.seed, a.units)
    sys.stdout.write("\n".join(expected(prog)) + "\n" if a.expected else render(prog))


if __name__ == "__main__":
    main()
