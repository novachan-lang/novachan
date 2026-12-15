#!/usr/bin/env python3
"""Roadmap 1.7: every runtime function the compiler can declare must link on wasm, with the same
signature, and the wasm runtime itself must import nothing.

A wasm program is linked with -Wl,--allow-undefined, so a symbol the wasm runtime does not define
is not a link error: it becomes a host import, and a host that fills unknown imports with a
zero-returning stub answers every call with 0. That is how `i % 2` was always 0 on wasm (nova_rt_mod,
2026-08-15) and how fmod and sqrt silently returned 0 (C-01 §8.46). A wrong signature is the same
hazard in another form: wasm-ld replaces the call with a stub that traps.

What this check does, in both tag modes (NOVA_TAGS_ACTIVE=0, and the default on):
  1. Reads every `declare` the live IR emitter writes (`ire_line(e, "declare ...")` in
     nova_compiler.nova). The emit/cg copy of the list is in emit_runtime_declarations, which
     nothing calls, so it is not read.
  2. Compiles nova_runtime_wasm.c (which #includes nova_runtime.c) for wasm32 the way the wasm gate
     does, writes a probe module that CALLS every declared function with the declared signature,
     and links the two WITHOUT --allow-undefined.
  3. Fails on: a declared function the runtime does not define; a declaration whose signature
     differs from the definition; any symbol the runtime itself leaves undefined (a host import,
     e.g. a libm function); a TRAPPING entry whose wasm body is not a trap, or that is no longer
     defined (the list may only shrink).
  4. (C-01 §8.48) Fails on a BUILTIN declared `void`: every name resolve_runtime_fn maps a builtin
     to is called through the generic `call i64 @nova_rt_X(...)` site, so a void runtime function
     hands back whatever its body left in the return register (natively) or traps (wasm). A unit
     builtin returns int64_t 0. This step runs on the source alone, so it also catches the
     mismatch natively.
Negative controls, so the check cannot pass by matching nothing: the probe also calls one symbol
that exists nowhere and calls memset with a wrong signature; both must be reported, or the run fails.

Usage: check_wasm_symbols.py [--compiler-src PATH] [--wasm-runtime PATH] [--cc clang]
Needs clang with the WebAssembly target and wasm-ld (Ubuntu: apt-get install clang lld).
"""
import argparse, os, re, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRIPLE = "wasm32-unknown-wasip1"          # the triple _wasm_exec_gate.ps1 builds and links with
RT_FLAGS = ["-ffreestanding", "-nostdlib", "-fno-builtin", "-O2", "-w"]
MIN_DECLS = 1000                          # the emitter declares ~1,450; far fewer means the parser broke
MIN_BUILTINS = 1000                       # resolve_runtime_fn maps ~1,300 runtime names; same reasoning

# Defined on wasm as a trap on purpose, with the reason. A program that calls one stops loudly
# instead of computing with a 0. The check proves each body is a trap. Remove an entry when its
# real wasm version lands (a stale entry fails the run).
LIBM_PORT = "libm function with no wasm instruction; traps until the libm port (C-01 §8.46 follow-up)"
TRAPPING = {name: LIBM_PORT for name in (
    "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sinh", "cosh", "tanh",
    "exp", "log", "log2", "log10", "pow", "cbrt", "hypot", "fma", "lgamma", "erf")}

CANARY_ABSENT = "nova_rt__wasm_check_canary_absent"   # defined nowhere: must be reported missing
CANARY_MISMATCH = "memset"                            # defined by the shim as (i32,i32,i32)->i32

ZERO = {"i64": "i64 0", "i32": "i32 0", "i8": "i8 0", "i1": "i1 0", "double": "double 0.0", "ptr": "ptr null"}


def declared(src):
    """{name: (return type, [param types], declare text)} from the live emitter."""
    out, bad = {}, []
    for m in re.finditer(r'ire_line\(e, "(declare\s+([^@"]*?)\s*@([\w.]+)\(([^)"]*)\)[^"]*)"\)', src):
        text, ret, name, params = m.group(1), m.group(2).strip(), m.group(3), m.group(4).strip()
        if name.startswith("llvm."):
            continue                                   # intrinsics are lowered, never linked
        ptypes = [p.split()[0] for p in params.split(",")] if params else []
        sig = (ret.split()[-1], ptypes)
        if name in out and out[name][:2] != sig:
            bad.append(f"{name} is declared with two signatures: {out[name][2]!r} and {text!r}")
        out.setdefault(name, (sig[0], sig[1], text))
    return out, bad


def builtin_targets(src):
    """The runtime names resolve_runtime_fn maps builtins to (each one's own line in that function)."""
    m = re.search(r"^fn resolve_runtime_fn\(.*?(?=^fn )", src, re.M | re.S)
    return set(re.findall(r'^\s+"(nova_rt_\w+)"\s*$', m.group(0), re.M)) if m else set()


def void_builtins(decls, builtins):
    """Problems for builtins declared void: the generic builtin call site is `call i64` (C-01 §8.48)."""
    return [f"VOIDCALL {n}: a builtin (resolve_runtime_fn maps a name to it), so every call is `call i64`, "
            f"but it is declared void ({decls[n][2]!r}); define it int64_t returning 0 and declare it i64"
            for n in sorted(builtins) if n in decls and decls[n][0] == "void"]


def call_line(i, name, ret, ptypes):
    fixed = [t for t in ptypes if t != "..."]
    for t in fixed + ([ret] if ret != "void" else []):
        if t not in ZERO:
            raise ValueError(f"{name}: type {t!r} has no probe value; extend ZERO")
    args = ", ".join(ZERO[t] for t in fixed)
    callee = f"{ret} ({', '.join(ptypes)})" if "..." in ptypes else ret
    call = f"call {callee} @{name}({args})"
    if ret == "void":
        return "  " + call
    # The result goes to a volatile store: a readnone/readonly call whose result is unused is
    # deleted even at -O0, and a deleted call references nothing, so the link would not check it.
    return f"  %r{i} = {call}\n  store volatile {ret} %r{i}, ptr @nova_wasm_probe_sink"


def write_probe(path, decls):
    lines = [f'target triple = "{TRIPLE}"']
    lines += [decls[n][2] for n in sorted(decls)]
    lines.append(f"declare i64 @{CANARY_ABSENT}()")
    lines.append("@nova_wasm_probe_sink = global [8 x i8] zeroinitializer, align 8")
    lines.append("define void @nova_wasm_symbol_probe() {")
    lines += [call_line(i, n, decls[n][0], decls[n][1]) for i, n in enumerate(sorted(decls))]
    lines.append(f"  %canary = call i64 @{CANARY_ABSENT}()")
    lines += ["  ret void", "}"]
    open(path, "w").write("\n".join(lines) + "\n")
    return len(decls)


def write_canary(path):
    open(path, "w").write(f'target triple = "{TRIPLE}"\n'
                          f"declare i64 @{CANARY_MISMATCH}(i64)\n"
                          "define i64 @nova_wasm_symbol_canary() {\n"
                          f"  %r = call i64 @{CANARY_MISMATCH}(i64 0)\n  ret i64 %r\n}}\n")


def trap_bodies(rt_ll):
    """{name: True if the function's body is a trap and nothing else} for TRAPPING names."""
    ll = open(rt_ll).read()
    out = {}
    for name in TRAPPING:
        m = re.search(r"^define [^@\n]*@" + re.escape(name) + r"\([^\n]*\{\n(.*?)\n\}", ll, re.M | re.S)
        if m:
            body = m.group(1)
            out[name] = "@llvm.trap()" in body and not re.search(r"^\s*ret\b", body, re.M)
    return out


def check_mode(cc, wasm_rt, probe_o, canary_o, defines, work, label):
    problems = []
    rt_ll = os.path.join(work, f"rt_{label}.ll")
    rt_o = os.path.join(work, f"rt_{label}.o")
    subprocess.run([cc, f"--target={TRIPLE}", *RT_FLAGS, *defines, "-S", "-emit-llvm", "-o", rt_ll, wasm_rt],
                   check=True, timeout=900)
    subprocess.run([cc, f"--target={TRIPLE}", "-O2", "-w", "-c", "-o", rt_o, rt_ll], check=True, timeout=900)
    link = subprocess.run([cc, f"--target={TRIPLE}", "-nostdlib", "-Wl,--no-entry",
                           "-Wl,--export=nova_wasm_symbol_probe", "-Wl,--export=nova_wasm_symbol_canary",
                           "-Wl,--error-limit=0", probe_o, canary_o, rt_o, "-o", os.path.join(work, "p.wasm")],
                          capture_output=True, text=True, timeout=600)
    log = link.stdout + link.stderr
    undefined = {}
    for m in re.finditer(r"error: ([^\n]*?): undefined symbol: (\S+)", log):
        undefined.setdefault(m.group(2), set()).add(os.path.basename(m.group(1)))
    mismatch = set(re.findall(r"function signature mismatch: (\S+)", log))

    if CANARY_ABSENT not in undefined:
        problems.append("negative control: the canary that exists nowhere was not reported undefined "
                        "(the link output no longer parses)")
    if CANARY_MISMATCH not in mismatch:
        problems.append("negative control: the canary with a wrong signature was not reported "
                        "(the link output no longer parses)")
    for name, objs in sorted(undefined.items()):
        if name == CANARY_ABSENT:
            continue
        if "probe.o" in objs:
            problems.append(f"MISSING  {name}: the compiler declares it and the wasm runtime does not define "
                            "it (wasm would import it and a stub host returns 0). Define it in nova_runtime.c, "
                            "or in nova_runtime_wasm.c for a wasm-only body; if wasm cannot have it, define a "
                            "trapping body there and list it in TRAPPING with the reason")
        else:
            problems.append(f"IMPORT   {name}: the wasm runtime calls it and nothing defines it, so every "
                            "program that reaches it imports it (" + ", ".join(sorted(objs)) + "). Define it "
                            "in nova_runtime_wasm.c")
    for name in sorted(mismatch - {CANARY_MISMATCH}):
        problems.append(f"SIGNATURE {name}: the compiler's declare and the runtime's definition disagree "
                        "(wasm-ld turns the call into a trap; native silently passes junk)")
    if link.returncode == 0:
        problems.append("negative control: the link succeeded although the canary is undefined")
    traps = trap_bodies(rt_ll)
    for name in sorted(TRAPPING):
        if name not in traps:
            problems.append(f"STALE    {name}: listed in TRAPPING but no longer defined in the wasm runtime")
        elif not traps[name]:
            problems.append(f"NOTRAP   {name}: listed in TRAPPING but its wasm body is not a bare trap "
                            "(if it is real now, remove it from the list)")
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--compiler-src", default=os.path.join(ROOT, "nova-compiler/compiler/nova_compiler.nova"))
    ap.add_argument("--wasm-runtime", default=os.path.join(ROOT, "nova-compiler/compiler/nova_runtime_wasm.c"))
    ap.add_argument("--cc", default="clang")
    a = ap.parse_args()

    decls, bad = declared(open(a.compiler_src).read())
    if len(decls) < MIN_DECLS:
        print(f"FAIL: only {len(decls)} runtime declarations found (expected at least {MIN_DECLS}); "
              "the parser no longer matches the emitter")
        return 1
    problems = list(bad)
    builtins = builtin_targets(open(a.compiler_src).read())
    if len(builtins) < MIN_BUILTINS:
        print(f"FAIL: only {len(builtins)} builtin runtime names found in resolve_runtime_fn (expected at "
              f"least {MIN_BUILTINS}); the parser no longer matches the compiler")
        return 1
    # Negative control: a builtin planted as void must be reported, or the void check matches nothing.
    canary = sorted(builtins)[0]
    if not void_builtins({canary: ("void", [], "declare void @" + canary + "()")}, {canary}):
        problems.append("negative control: a builtin declared void was not reported")
    voids = void_builtins(decls, builtins)
    print(f"builtins={len(builtins)} declared void={len(voids)}")
    problems += voids
    with tempfile.TemporaryDirectory() as work:
        probe_ll, canary_ll = os.path.join(work, "probe.ll"), os.path.join(work, "canary.ll")
        probe_o, canary_o = os.path.join(work, "probe.o"), os.path.join(work, "canary.o")
        called = write_probe(probe_ll, decls)
        write_canary(canary_ll)
        for src, obj in ((probe_ll, probe_o), (canary_ll, canary_o)):
            subprocess.run([a.cc, f"--target={TRIPLE}", "-O0", "-w", "-c", "-o", obj, src], check=True, timeout=300)
        print(f"declared={len(decls)} called={called}" + ("" if called == len(decls) else "  MISMATCH"))
        if called != len(decls):
            problems.append("the probe does not call every declared function")
        # Roadmap 1.8: tags on is the runtime's default; tags off needs -DNOVA_TAGS_ACTIVE=0.
        for label, defines in (("tags off", ["-DNOVA_TAGS_ACTIVE=0"]), ("tags on", [])):
            mode = check_mode(a.cc, a.wasm_runtime, probe_o, canary_o, defines, work, label.replace(" ", "_"))
            print(f"{label}: {len(mode)} problem(s)")
            problems += [f"[{label}] {p}" for p in mode]
    for p in problems:
        print(p)
    if problems:
        print(f"FAIL: {len(problems)} problem(s)")
        return 1
    print(f"PASS: all {len(decls)} declared runtime functions link on wasm with matching signatures in both "
          f"tag modes; the wasm runtime imports nothing; {len(TRAPPING)} trapping libm bodies verified; "
          f"no builtin of {len(builtins)} is declared void")
    return 0


if __name__ == "__main__":
    sys.exit(main())
