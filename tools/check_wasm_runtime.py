#!/usr/bin/env python3
"""Check that the wasm build of the NOVA runtime defines everything a NOVA program can call.

Why: NOVA programs for wasm link with `-Wl,--allow-undefined`, so any symbol the wasm runtime object
(nova-compiler/compiler/nova_runtime_wasm.c, which #includes nova_runtime.c) does not define becomes a
wasm IMPORT, and a host that stubs imports answers 0 -- a silent wrong answer (this happened with
nova_rt_mod/fmod, see test_programs/_wasm_exec_gate.ps1, and with the whole of libm).

What it checks (stdlib python + clang + llvm-nm):
  1. builds the wasm runtime object exactly as documented in nova_runtime_wasm.c;
  2. collects every runtime symbol the compiler can declare, from nova_compiler.nova:
       - every `declare ... @NAME(` string literal (nova_rt_*, puts/printf/strcmp, ...),
       - the builtin -> runtime-symbol tables (string literals in resolve_runtime_fn/resolve_method_fn),
       - the libm functions behind the llvm.<fn>.f64 intrinsics it declares (LLVM lowers llvm.sin.f64
         to a call to `sin` on wasm);
     (user `extern fn` declarations are the program's own symbols and are not included);
  3. FAILS if any of those is not a global definition in the wasm object;
  4. FAILS if the wasm object has any undefined symbol other than the linker-provided ALLOWED_UNDEFINED;
  5. --native {fail,report,off} (default fail): the same declared-symbol check against a native object
     of nova_runtime.c built with the host's default flags (no -DNOVA_HAVE_OPENSSL). Failing by default
     because a declared runtime symbol with no native definition means a program using that builtin
     cannot link at all (nova_rt_weak_invalidate and nova_rt_tls_connect_insecure were such cases);
     libc names (puts, printf, ...) are left to the host libc there.
Optional:
  --libm-test N   build tools/wasm_libm/ulp_test.c natively against nova_wasm_libm.c and fail if any
                  function exceeds its ulp bound or a special input differs from the host libm
                  (except the documented, deliberate differences in KNOWN_SPECIAL_DIFFS).
  --node NODE     link tools/wasm_libm/checksum_driver.c against the real wasm runtime object, run it
                  under node, and fail unless the module has no imports and every libm function's
                  result checksum equals the native build of the same code ("auto": use `node` from
                  PATH if present, else skip). It also links tools/wasm_libm/numfmt_driver.c (snprintf,
                  strtod/strtof, strtoll/strtoull, atoi/atoll/atof, sscanf) and fails unless every family's
                  checksum equals the native build of nova_wasm_numfmt.c and, on a glibc >= 2.38 host,
                  the families in NUMFMT_GLIBC_EQUAL also equal the host glibc.
  --numfmt-test N build tools/wasm_libm/numfmt_test.c natively (it #includes nova_wasm_numfmt.c with
                  prefixed names) and fail on any mismatch against the host glibc over roughly 8*N
                  cases (strtod/strtof/strto*ll/ato*/snprintf/sscanf: values, output bytes, return
                  values, end pointers, errno). Needs a glibc >= 2.38 x86-64 host (C23 strtol/scanf
                  "0b" rules, 80-bit long double reference). glibc 2.39's own misrounding of some
                  subnormal results is not copied; those cases are counted as KNOWN_GLIBC when an
                  exact reference agrees with nova.
Exit status: 0 = all checks passed, 1 = a check failed, 2 = could not build/run the tools.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMPILER_DIR = os.path.join(ROOT, "nova-compiler", "compiler")
LIBM_TEST_DIR = os.path.join(ROOT, "tools", "wasm_libm")

# Provided by wasm-ld itself when the program is linked; nothing else may stay undefined.
ALLOWED_UNDEFINED = {"__heap_base", "__stack_pointer"}

WASM_CFLAGS = ["--target=wasm32-wasip1", "-ffreestanding", "-nostdlib", "-fno-builtin", "-O2", "-w"]

# llvm.<op>.f64 intrinsics the compiler may emit that are NOT single wasm instructions -> libm calls.
# (llvm.sqrt/fabs/floor/ceil/trunc/copysign lower to f64.* instructions, but the runtime defines those
# functions too, so mapping them is harmless.)
INTRINSIC_LIBCALL = {"sin", "cos", "tan", "exp", "exp2", "log", "log2", "log10", "pow", "sqrt", "fabs",
                     "floor", "ceil", "trunc", "round", "copysign", "fma", "minnum", "maxnum"}
INTRINSIC_RENAME = {"minnum": "fmin", "maxnum": "fmax"}
MEM_INTRINSICS = {"memcpy", "memmove", "memset"}

# libm accuracy bounds (ulp, measured against a long-double reference). The 27 functions NOVA's
# runtime calls are held to <= 1 ulp, the exact ones to 0. lgamma is musl/fdlibm's algorithm, whose
# relative error is unbounded next to the zeros of lgamma for x < 0 (absolute error stays ~1e-14):
# it is reported, and only held to a sanity bound.
EXACT = {"sqrt", "ceil", "floor", "fabs", "round", "copysign", "fmax", "fmin", "nextafter", "fma"}
ULP_BOUND = {"lgamma": None}
# Special inputs where nova_wasm_libm deliberately differs from glibc:
#  fmax(-0,+0)/fmin(+0,-0): C Annex F/IEEE 754-2019 prefer +0 / -0; glibc returns the first operand.
#  cbrt(+-denorm_min): the exact answer is +-2^-358; glibc's cbrt is 1 ulp low there.
KNOWN_SPECIAL_DIFFS = {
    ("fmax", "-0x0p+0", "0x0p+0"), ("fmin", "0x0p+0", "-0x0p+0"),
    ("cbrt", "0x0.0000000000001p-1022", None), ("cbrt", "-0x0.0000000000001p-1022", None),
}
LIBM_FUNCS = ["acos", "asin", "atan", "atan2", "cbrt", "ceil", "copysign", "cos", "cosh", "erf", "exp",
              "fabs", "floor", "fma", "fmax", "fmin", "hypot", "lgamma", "log", "log10", "log2",
              "nextafter", "pow", "round", "sin", "sinh", "sqrt", "tan", "tanh"]


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def die(msg):
    print("check_wasm_runtime: ERROR: " + msg)
    sys.exit(2)


def find_clang(arg):
    c = arg or os.environ.get("CLANG") or shutil.which("clang")
    if not c or not shutil.which(c):
        die("clang not found (pass --clang or put clang on PATH)")
    return shutil.which(c)


def clang_major(clang):
    m = re.search(r"version (\d+)", run([clang, "--version"]).stdout)
    return m.group(1) if m else None


def find_tool(arg, envvar, name, clang):
    """llvm-nm / wasm-ld: explicit arg, env, PATH, next to the real clang binary, or name-<major>."""
    cands = [arg, os.environ.get(envvar), shutil.which(name),
             os.path.join(os.path.dirname(os.path.realpath(clang)), name)]
    major = clang_major(clang)
    if major:
        cands.append(shutil.which("%s-%s" % (name, major)))
    for c in cands:
        if c and shutil.which(c):
            return shutil.which(c)
    return None


def nm_symbols(nm, obj):
    """-> (defined_globals, undefined) from `llvm-nm -P` (name type [value size])."""
    r = run([nm, "-P", obj])
    if r.returncode != 0:
        die("%s failed on %s:\n%s" % (nm, obj, r.stderr[-2000:]))
    defined, undefined = set(), set()
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        name, kind = parts[0], parts[1]
        if kind in ("U", "w", "v"):
            undefined.add(name)
        elif kind in ("T", "D", "B", "R", "W", "V", "C", "S"):
            defined.add(name)
    return defined, undefined


def declared_symbols(src_path):
    """Runtime symbols the compiler can reference, with where each came from."""
    src = open(src_path, encoding="utf-8").read()
    out = {}
    for name in re.findall(r'"declare [^"\n]*?@([\w.]+)\(', src):
        if name.startswith("llvm."):
            parts = name.split(".")
            op = parts[1] if len(parts) > 1 else ""
            if op in INTRINSIC_LIBCALL and name.endswith(".f64"):
                out.setdefault(INTRINSIC_RENAME.get(op, op), "intrinsic " + name)
            elif op in MEM_INTRINSICS:
                out.setdefault(op, "intrinsic " + name)
            continue
        out.setdefault(name, "declare")
    for fn in ("resolve_runtime_fn", "resolve_method_fn"):
        m = re.search(r"\nfn %s\(.*?(?=\nfn )" % fn, src, flags=re.S)
        if not m:
            die("could not find fn %s in %s (the builtin name table moved?)" % (fn, src_path))
        for name in re.findall(r'"(nova_\w*[A-Za-z0-9])"', m.group(0)):
            out.setdefault(name, "table " + fn)
    return out


def build_wasm_object(clang, work):
    obj = os.path.join(work, "nova_runtime_wasm.o")
    r = run([clang] + WASM_CFLAGS + ["-c", os.path.join(COMPILER_DIR, "nova_runtime_wasm.c"), "-o", obj])
    if r.returncode != 0:
        die("building the wasm runtime object failed:\n" + r.stderr[-3000:])
    return obj


def check_declared(label, declared, defined, only_nova):
    names = sorted(n for n in declared if (n.startswith("nova_") or not only_nova))
    missing = [n for n in names if n not in defined]
    print("  [%s] %d declared runtime symbols checked, %d missing" % (label, len(names), len(missing)))
    for n in missing:
        print("      MISSING %-40s (%s)" % (n, declared[n]))
    return missing


def libm_test(clang, work, n):
    print("libm accuracy (native build of nova_wasm_libm.c vs a long-double reference, N=%d):" % n)
    lobj = os.path.join(work, "nlm.o")
    wrapper = '#define NOVA_LIBM_NAME(f) nlm_##f\n#include "nova_wasm_libm.c"\n'
    r = run([clang, "-O2", "-fno-math-errno", "-w", "-I", COMPILER_DIR, "-x", "c", "-c", "-", "-o", lobj], input=wrapper)
    if r.returncode != 0:
        die("native libm build failed:\n" + r.stderr[-3000:])
    exe = os.path.join(work, "ulp_test")
    r = run([clang, "-O2", "-w", os.path.join(LIBM_TEST_DIR, "ulp_test.c"), lobj, "-lm", "-o", exe])
    if r.returncode != 0:
        die("ulp_test build failed:\n" + r.stderr[-3000:])
    r = run([exe, str(n)], timeout=1800)
    if r.returncode != 0:
        die("ulp_test failed to run:\n" + r.stdout[-2000:] + r.stderr[-2000:])
    bad = []
    seen = set()
    for line in r.stdout.splitlines():
        if line.startswith("SPECIAL "):
            p = line.split()
            fn, x, y = p[1], p[2], p[3]
            if (fn, x, y) in KNOWN_SPECIAL_DIFFS or (fn, x, None) in KNOWN_SPECIAL_DIFFS:
                print("    special %-9s %s  (known, deliberate)" % (fn, " ".join(p[2:])))
            else:
                bad.append("special input differs from host libm: " + line)
        elif line.startswith("RESULT "):
            p = line.split()
            fn = p[1]
            kv = dict(x.split("=", 1) for x in p[2:])
            err = float(kv["maxerr"])
            seen.add(fn)
            bound = 0.0 if fn in EXACT else ULP_BOUND.get(fn, 1.0)
            ok = bound is None or err <= bound
            print("    %-9s max %.4f ulp  (host libm %.4f ulp; max distance to host %s ulp; %s inputs)%s"
                  % (fn, err, float(kv["host_maxerr"]), kv["maxdist"], kv["n"],
                     "" if ok else "   <-- exceeds %.1f ulp" % bound))
            if not ok:
                bad.append("%s: max error %.4f ulp > %.1f (worst input %s)" % (fn, err, bound, kv["worst"]))
    for fn in LIBM_FUNCS:
        if fn not in seen:
            bad.append("ulp_test printed no result for " + fn)
    return bad


NODE_RUNNER = r"""
const fs = require('fs');
const mod = new WebAssembly.Module(fs.readFileSync(process.argv[2]));
const imps = WebAssembly.Module.imports(mod).map(i => i.module + '.' + i.name);
console.log('IMPORTS ' + JSON.stringify(imps));
const e = new WebAssembly.Instance(mod, {}).exports;
const n = parseInt(process.argv[3], 10);
for (let f = 0; f < 29; f++) console.log(f + ' ' + BigInt.asUintN(64, e.checksum(f, n)).toString());
"""


def node_test(clang, work, wasm_obj, node, n):
    print("wasm execution under %s (libm results must equal the native build bit for bit, N=%d):" % (node, n))
    wasm_ld = find_tool(None, "WASM_LD", "wasm-ld", clang)
    if not wasm_ld:
        return ["wasm-ld not found (needed for --node)"]
    drv = os.path.join(LIBM_TEST_DIR, "checksum_driver.c")
    dobj, wasm = os.path.join(work, "drv.o"), os.path.join(work, "drv.wasm")
    r = run([clang] + WASM_CFLAGS + ["-c", drv, "-o", dobj])
    if r.returncode != 0:
        die("checksum driver (wasm) build failed:\n" + r.stderr[-2000:])
    r = run([wasm_ld, "--no-entry", "--gc-sections", "--allow-undefined", dobj, wasm_obj, "-o", wasm])
    if r.returncode != 0:
        die("wasm-ld failed:\n" + r.stderr[-2000:])
    js = os.path.join(work, "run.js")
    open(js, "w").write(NODE_RUNNER)
    r = run([node, js, wasm, str(n)], timeout=900)
    if r.returncode != 0:
        die("node failed:\n" + r.stderr[-2000:])
    lobj = os.path.join(work, "nlm.o")
    if not os.path.exists(lobj):
        wrapper = '#define NOVA_LIBM_NAME(f) nlm_##f\n#include "nova_wasm_libm.c"\n'
        rr = run([clang, "-O2", "-fno-math-errno", "-w", "-I", COMPILER_DIR, "-x", "c", "-c", "-", "-o", lobj], input=wrapper)
        if rr.returncode != 0:
            die("native libm build failed:\n" + rr.stderr[-3000:])
    nexe = os.path.join(work, "drv_native")
    rr = run([clang, "-O2", "-w", "-DNATIVE", "-DCHECKSUM_N=%d" % n, drv, lobj, "-lm", "-o", nexe])
    if rr.returncode != 0:
        die("checksum driver (native) build failed:\n" + rr.stderr[-2000:])
    native = run([nexe], timeout=900).stdout.split("\n")
    lines = r.stdout.splitlines()
    bad = []
    imports = lines[0][len("IMPORTS "):] if lines and lines[0].startswith("IMPORTS ") else "?"
    if imports != "[]":
        bad.append("the linked libm test module has wasm imports: " + imports)
    wasm_sums = [l for l in lines[1:] if l.strip()]
    native_sums = [l for l in native if l.strip()]
    diff = [LIBM_FUNCS_DRV[int(a.split()[0])] for a, b in zip(wasm_sums, native_sums) if a != b]
    if len(wasm_sums) != 29 or len(native_sums) != 29:
        bad.append("checksum output incomplete (wasm %d, native %d lines)" % (len(wasm_sums), len(native_sums)))
    if diff:
        bad.append("wasm results differ from the native build for: " + ", ".join(diff))
    print("    imports: %s; %d/29 functions bit-identical to native" % (imports, 29 - len(diff)))
    return bad


NUMFMT_FAMS = ["snprintf %.17g", "snprintf %.15g", "snprintf %.*f", "snprintf e/f/g/a specs", "snprintf integers",
               "strtod decimal", "strtod hex", "strtof", "strtoll/strtoull", "atoi/atoll/atof", "sscanf", "long double %Lf/%Lg"]
# families whose checksum must also equal the host glibc's. strtod/strtof can differ where glibc 2.39
# misrounds a subnormal (nova rounds correctly); %Lg/%La differ because nova formats long double at
# double precision.
NUMFMT_GLIBC_EQUAL = {0, 1, 2, 3, 4, 8, 9, 10}

NUMFMT_RUNNER = r"""
const fs = require('fs');
const mod = new WebAssembly.Module(fs.readFileSync(process.argv[2]));
const imps = WebAssembly.Module.imports(mod).map(i => i.module + '.' + i.name);
console.log('IMPORTS ' + JSON.stringify(imps));
const e = new WebAssembly.Instance(mod, {}).exports;
const n = parseInt(process.argv[3], 10), nf = parseInt(process.argv[4], 10);
for (let f = 0; f < nf; f++) console.log(f + ' ' + BigInt.asUintN(64, e.numfmt_checksum(f, n)).toString());
"""


def host_glibc_ok():
    import platform
    lib, ver = platform.libc_ver()
    try:
        return lib == "glibc" and tuple(int(x) for x in ver.split(".")[:2]) >= (2, 38)
    except ValueError:
        return False


def numfmt_node_test(clang, work, wasm_obj, node, n):
    nf = len(NUMFMT_FAMS)
    print("wasm number formatting/parsing under %s (checksums must equal the native build, N=%d):" % (node, n))
    wasm_ld = find_tool(None, "WASM_LD", "wasm-ld", clang)
    if not wasm_ld:
        return ["wasm-ld not found (needed for --node)"]
    drv = os.path.join(LIBM_TEST_DIR, "numfmt_driver.c")
    dobj, wasm = os.path.join(work, "numfmt_drv.o"), os.path.join(work, "numfmt_drv.wasm")
    r = run([clang] + WASM_CFLAGS + ["-c", drv, "-o", dobj])
    if r.returncode != 0:
        die("numfmt driver (wasm) build failed:\n" + r.stderr[-2000:])
    r = run([wasm_ld, "--no-entry", "--gc-sections", "--allow-undefined", dobj, wasm_obj, "-o", wasm])
    if r.returncode != 0:
        die("wasm-ld failed:\n" + r.stderr[-2000:])
    js = os.path.join(work, "numfmt_run.js")
    open(js, "w").write(NUMFMT_RUNNER)
    r = run([node, js, wasm, str(n), str(nf)], timeout=900)
    if r.returncode != 0:
        die("node failed:\n" + r.stderr[-2000:])
    lines = r.stdout.splitlines()
    imports = lines[0][len("IMPORTS "):] if lines and lines[0].startswith("IMPORTS ") else "?"
    wasm_sums = [l for l in lines[1:] if l.strip()]
    sums = {}
    for label, extra in (("nova", ["-DNOVA", "-I", COMPILER_DIR]), ("glibc", [])):
        if label == "glibc" and not host_glibc_ok():
            print("    (host is not glibc >= 2.38: skipping the comparison with the host libc)")
            continue
        exe = os.path.join(work, "numfmt_drv_" + label)
        rr = run([clang, "-O2", "-w", "-DNATIVE", "-DCHECKSUM_N=%d" % n] + extra + [drv, "-lm", "-o", exe])
        if rr.returncode != 0:
            die("numfmt driver (native %s) build failed:\n%s" % (label, rr.stderr[-2000:]))
        sums[label] = [l for l in run([exe], timeout=900).stdout.split("\n") if l.strip()]
    bad = []
    if imports != "[]":
        bad.append("the linked numfmt test module has wasm imports: " + imports)
    if len(wasm_sums) != nf or len(sums["nova"]) != nf or ("glibc" in sums and len(sums["glibc"]) != nf):
        bad.append("numfmt checksum output incomplete")
        return bad
    for i in range(nf):
        st = []
        if wasm_sums[i] != sums["nova"][i]:
            bad.append("wasm numfmt results differ from the native build for: " + NUMFMT_FAMS[i])
            st.append("DIFFERS from native nova")
        else:
            st.append("= native")
        if "glibc" in sums:
            same = wasm_sums[i] == sums["glibc"][i]
            if i in NUMFMT_GLIBC_EQUAL:
                st.append("= glibc" if same else "DIFFERS from glibc")
                if not same:
                    bad.append("wasm numfmt results differ from glibc for: " + NUMFMT_FAMS[i])
            else:
                st.append("= glibc" if same else "differs from glibc (allowed)")
        print("    %-24s %s" % (NUMFMT_FAMS[i], ", ".join(st)))
    print("    imports: %s" % imports)
    return bad


def numfmt_test(clang, work, n):
    print("number formatting/parsing (native build of nova_wasm_numfmt.c vs the host glibc, N=%d):" % n)
    if not host_glibc_ok():
        print("    skipped: needs a glibc >= 2.38 host")
        return []
    exe = os.path.join(work, "numfmt_test")
    r = run([clang, "-O2", "-w", "-I", COMPILER_DIR, os.path.join(LIBM_TEST_DIR, "numfmt_test.c"), "-lm", "-o", exe])
    if r.returncode != 0:
        die("numfmt_test build failed:\n" + r.stderr[-3000:])
    r = run([exe, str(n)], timeout=3600)
    for line in r.stdout.splitlines():
        if line.startswith("RESULT ") or line.startswith("INFO "):
            print("    " + line)
    bad = [l for l in r.stdout.splitlines() if l.startswith("MISMATCH")]
    if r.returncode != 0 or bad:
        return ["numfmt_test: %d mismatch(es) against glibc, e.g. %s" % (len(bad), (bad[:1] or [r.stderr[-500:]])[0][:300])]
    return []


# order of the fid switch in checksum_driver.c
LIBM_FUNCS_DRV = ["acos", "asin", "atan", "atan2", "cbrt", "ceil", "copysign", "cos", "cosh", "erf", "exp",
                  "fabs", "floor", "fma", "fmax", "fmin", "hypot", "lgamma", "log", "log10", "log2",
                  "nextafter", "pow", "round", "sin", "sinh", "sqrt", "tan", "tanh"]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--clang", help="clang to use (default: $CLANG or clang on PATH)")
    ap.add_argument("--nm", help="llvm-nm to use (default: $LLVM_NM, PATH, next to clang, llvm-nm-<major>)")
    ap.add_argument("--native", choices=["fail", "report", "off"], default="fail",
                    help="also check the declared set against a native nova_runtime.c object (default: fail)")
    ap.add_argument("--libm-test", type=int, metavar="N", default=0,
                    help="run the libm accuracy test with N random inputs per function")
    ap.add_argument("--node", metavar="NODE", help="run the wasm-vs-native libm checksum test under NODE ('auto' = node on PATH)")
    ap.add_argument("--node-n", type=int, default=100000, help="inputs per function for --node (default 100000)")
    ap.add_argument("--numfmt-test", type=int, metavar="N", default=0,
                    help="run the native numfmt-vs-glibc test with N as its size parameter (~8*N cases)")
    ap.add_argument("--work", help="keep build products in this directory (default: a temp dir)")
    a = ap.parse_args()

    clang = find_clang(a.clang)
    nm = find_tool(a.nm, "LLVM_NM", "llvm-nm", clang)
    if not nm:
        die("llvm-nm not found (pass --nm, set LLVM_NM, or install llvm)")
    work = a.work or tempfile.mkdtemp(prefix="check_wasm_rt_")
    os.makedirs(work, exist_ok=True)
    print("check_wasm_runtime: clang=%s nm=%s" % (clang, nm))

    failures = []
    declared = declared_symbols(os.path.join(COMPILER_DIR, "nova_compiler.nova"))
    n_nova = sum(1 for n in declared if n.startswith("nova_"))
    print("compiler declares %d runtime symbols (%d nova_*, %d libc/libm: %s)"
          % (len(declared), n_nova, len(declared) - n_nova,
             " ".join(sorted(n for n in declared if not n.startswith("nova_")))))

    wasm_obj = build_wasm_object(clang, work)
    wdef, wund = nm_symbols(nm, wasm_obj)
    print("wasm runtime object: %d global definitions, %d undefined symbols" % (len(wdef), len(wund)))
    missing = check_declared("wasm", declared, wdef, only_nova=False)
    if missing:
        failures.append("wasm object lacks %d declared symbol(s): %s" % (len(missing), " ".join(missing)))
    extra = sorted(wund - ALLOWED_UNDEFINED)
    print("  [wasm] undefined symbols: %s (allowed: %s)" % (" ".join(sorted(wund)) or "none", " ".join(sorted(ALLOWED_UNDEFINED))))
    for n in extra:
        print("      UNDEFINED %s -- would become a wasm import that a stubbing host answers with 0" % n)
    if extra:
        failures.append("wasm object has %d disallowed undefined symbol(s): %s" % (len(extra), " ".join(extra)))

    if a.native != "off":
        nobj = os.path.join(work, "nova_runtime_native.o")
        r = run([clang, "-O0", "-w", "-c", os.path.join(COMPILER_DIR, "nova_runtime.c"), "-o", nobj])
        if r.returncode != 0:
            die("building the native runtime object failed:\n" + r.stderr[-3000:])
        ndef, _ = nm_symbols(nm, nobj)
        nmiss = check_declared("native", declared, ndef, only_nova=True)
        if nmiss:
            msg = "native object lacks %d declared nova_* symbol(s): %s" % (len(nmiss), " ".join(nmiss))
            if a.native == "fail":
                failures.append(msg)
            else:
                print("  (report only) " + msg)

    if a.libm_test:
        failures += libm_test(clang, work, a.libm_test)

    if a.numfmt_test:
        failures += numfmt_test(clang, work, a.numfmt_test)

    if a.node:
        node = shutil.which("node") if a.node == "auto" else shutil.which(a.node)
        if not node:
            if a.node == "auto":
                print("wasm execution test skipped: node not on PATH")
            else:
                die("node not found: " + a.node)
        else:
            failures += node_test(clang, work, wasm_obj, node, a.node_n)
            failures += numfmt_node_test(clang, work, wasm_obj, node, max(1, a.node_n // 5))

    if not a.work:
        shutil.rmtree(work, ignore_errors=True)
    if failures:
        print("check_wasm_runtime: FAIL")
        for f in failures:
            print("  - " + f)
        return 1
    print("check_wasm_runtime: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
