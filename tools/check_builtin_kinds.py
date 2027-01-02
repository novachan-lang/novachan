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
     (C-01 §8.75) The same two-way check for fresh Result/Option boxes (_wb6_is_result_box_alloc)
     and (C-01 §8.76) fresh strings (_wb6_is_fresh_string): a listed name must return a new object
     on every path of every definition (NOTBOX / NOTFRESHSTR), proven from the runtime source by
     fresh_returns() below, and a function (for strings: a builtin registered to return a string)
     proven so must be listed (UNLISTED), or compiled code never drops its result.
  6. (C-01 §8.76) a runtime function on the compiler's release-free list (_eh_rt_release_free_names) can
     release a count it does not own: on some path it reaches nova_rc_dec / nova_rc_free / a drop,
     decrements a count itself, or calls something the proof cannot see (a function pointer, i.e. a
     closure, or an external routine not on EXTERNAL_OK). Compiled code holds no count of a borrowed
     element across such a call, so a listed name that releases would free a value still in use.

  7. (C-01 §8.97) a builtin registered to return a uniform value (`any` or a type variable) whose
     runtime returns a raw int on some path (RAWANY), or one that passes a parameter registered
     `any` straight to a runtime symbol registered to take an int there (ANYPARAM). With tags on a
     uniform slot holds an int tagged, so a raw int is misread: an even one as an address, an odd
     one halved (the §8.96c remote sockets). raw_int_form() below says what counts as raw; a handle
     odd by construction (`... | 1`, nova_task_encode) is a valid tag and passes. Such a builtin is
     registered `int` (its consumers too) or its runtime returns nova_int_to_uniform(n).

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
# C-01 §8.98 (the niche layout): some(v) of a heap value is v with a count the caller owns
# (nova_opt_retain), and none is the null singleton (nova_rt_null), which RC never moves; a drop of
# either gives back only what the call gave, so it never frees a value still named elsewhere.
BOX_BASE = {"nova_sum_pack", "nova_result_pack", "nova_opt_retain", "nova_rt_null"}
STR_BASE = {"nova_fat_str_create"}                # a new fat string, or NULL on OOM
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


def fresh_form(expr, params, body, proven, base, seen, raw_heap=False):
    e = strip_outer(expr)
    if e in ("0", "NULL"):
        return True
    t = split_ternary(e)
    if t:
        return all(fresh_form(x, params, body, proven, base, seen, raw_heap) for x in t)
    while CAST.match(e) and CAST.sub("", e, count=1):
        e = strip_outer(CAST.sub("", e, count=1))
    m = re.match(r"(\w+)\s*\(", e)
    if m and balanced(e, m.end() - 1) == len(e) - 1:
        f = m.group(1)
        # (strings) nova_heap_alloc(n, NOVA_MEM_RAW) is a new raw string object, or NULL
        return f in base or f in proven or \
            (raw_heap and f == "nova_heap_alloc" and e[:-1].rstrip().endswith("NOVA_MEM_RAW"))
    if re.fullmatch(r"[A-Za-z_]\w*", e):
        if e in params or e in seen:
            return False
        if re.search(r"&\s*" + e + r"\b|\b" + e + r"\s*(\+\+|--|[-+*/%&|^]=|<<=|>>=)|(\+\+|--)\s*" + e + r"\b", body):
            return False
        rhs = re.findall(r"(?<![\w.>])" + e + r"\s*=(?!=)\s*([^;]*);", body)
        return bool(rhs) and all(fresh_form(r, params, body, proven, base, seen | {e}, raw_heap) for r in rhs)
    return False


def fresh_returns(defs, base, raw_heap=False):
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
                        not all(fresh_form(r, params, body, proven, base, frozenset(), raw_heap) for r in rs):
                    ok = False
                    break
            if ok:
                proven.add(f)
                more = True
    return proven


# C-01 §8.76: the proof behind _eh_rt_release_free. A function RELEASES when it is a release
# primitive, decrements a count itself (a body naming NOVA_RC_COUNT with a decrement or a CAS), makes
# a call the proof cannot resolve, or names (calls, or passes as a callback) a function that
# releases: a least fixpoint over every function and function-like macro of the runtime, fail-closed.
# A body whose braces do not balance within one function (#if branches) is never trusted.
REL_BASE = {"nova_rc_dec", "nova_rc_dec_internal", "nova_rc_free", "nova_rc_release_keep_last",
            "nova_rt_rc_drop_temp", "nova_rt_rc_drop_reassign", "nova_rt_rc_rebind"}
REL_DEC = re.compile(r"--|-=|sub_and_fetch|fetch_sub|sub_fetch|Decrement|compare_exchange|compare_and_swap")
REL_KEYWORDS = {"if", "for", "while", "switch", "return", "sizeof", "case", "do", "else", "defined",
                "_Alignof", "alignof", "offsetof", "va_start", "va_end", "va_arg", "va_copy", "typeof",
                "__typeof__", "__attribute__", "__declspec", "_Static_assert", "static_assert",
                "__has_builtin", "__has_include", "__has_attribute", "__extension__"}
# External (libc, POSIX, Win32, OpenSSL) routines that never call back into the runtime, and the
# type or macro names the call pattern also matches. Registering a callback for thread or process
# exit (pthread_key_create, FlsAlloc, atexit) is blanked before the scan: it never runs in the call.
# Anything else unresolved (a function pointer such as fn or next_fn, pthread_create, sigaction,
# dlsym results) releases. A fiber switch (SwitchToFiber, the inline asm of nova_asm_switch, written
# `__asm__ volatile (...)`) is not a release by THIS task: it lets other tasks run, and another task
# releasing a container this frame borrows from is a race between tasks (they run in parallel at N>1
# carriers), outside what a count held by one frame can fix.
EXTERNAL_OK = {"volatile", "__volatile__", "SwitchToFiber"} | set("""
AcceptSecurityContext AcquireCredentialsHandleA CaptureStackBackTrace CertFreeCertificateChain
CertFreeCertificateContext CertGetCertificateChain CertVerifyCertificateChainPolicy CloseHandle
CopyFileA CreateDirectoryA CreateFileA CreateFileMappingA CreatePipe CreateSymbolicLinkA
CryptAcquireContextA CryptGenRandom CryptReleaseContext DecryptMessage DeleteCriticalSection
DeleteFileA DeleteSecurityContext DeviceIoControl ERR_clear_error EV_SET ElfW EncryptMessage
EnterCriticalSection FD_ISSET FD_SET FD_ZERO FindClose FindFirstFileA FindNextFileA FlsSetValue
FreeContextBuffer FreeCredentialsHandle FreeLibrary GetCurrentDirectoryA GetCurrentFiber
GetCurrentProcessId GetCurrentThreadId GetExceptionCode GetExitCodeProcess GetFileAttributesA
GetFileAttributesExA GetFileSizeEx GetFinalPathNameByHandleA GetLastError GetModuleFileNameA
GetModuleFileNameW GetModuleHandleA GetModuleHandleW GetSystemInfo GetSystemTimeAsFileTime
GetTempPathA GetTickCount IN6_IS_ADDR_V4MAPPED INT64_C InitOnceExecuteOnce
InitializeConditionVariable InitializeCriticalSection InitializeSecurityContextA
InterlockedCompareExchange InterlockedCompareExchange64 InterlockedDecrement
InterlockedDecrement64 InterlockedExchange InterlockedExchangeAdd64 InterlockedIncrement
InterlockedIncrement64 IsBadReadPtr IsThreadAFiber LeaveCriticalSection LoadLibraryA
MapViewOfFile MoveFileExA MultiByteToWideChar PeekNamedPipe QueryContextAttributesA
QueryPerformanceCounter QueryPerformanceFrequency ReadFile RemoveDirectoryA SSL_CTX_free
SSL_CTX_new SSL_CTX_set_default_verify_paths SSL_CTX_set_verify SSL_CTX_use_PrivateKey_file
SSL_CTX_use_certificate_file SSL_accept SSL_connect SSL_free SSL_get0_alpn_selected
SSL_get0_param SSL_get_error SSL_get_verify_result SSL_library_init SSL_load_error_strings
SSL_new SSL_read SSL_select_next_proto SSL_set_alpn_protos SSL_set_fd SSL_set_tlsext_host_name
SSL_shutdown SSL_write S_ISDIR S_ISREG SecureZeroMemory SetCurrentDirectoryA SetFileAttributesA
SetHandleInformation Sleep SleepConditionVariableCS SleepEx SwitchToThread TLS_client_method
TLS_server_method UnmapViewOfFile VirtualAlloc VirtualFree VirtualQuery WEXITSTATUS WIFEXITED
WIFSIGNALED WSAGetLastError WSAStartup WTERMSIG WaitForSingleObject WakeAllConditionVariable
WakeConditionVariable WideCharToMultiByte WinHttpAddRequestHeaders WinHttpCloseHandle
WinHttpConnect WinHttpOpen WinHttpOpenRequest WinHttpQueryDataAvailable WinHttpReadData
WinHttpReceiveResponse WinHttpSendRequest WinHttpSetTimeouts WriteFile
X509_VERIFY_PARAM_set1_host X509_VERIFY_PARAM_set1_ip_asc X509_verify_cert_error_string
YieldProcessor ZeroMemory _NSGetExecutablePath _chmod _dyld_get_image_header
_dyld_get_image_vmaddr_slide _dyld_image_count _exit _fileno _fseeki64 _ftelli64 _pclose _popen
_putenv _resetstkoflw _setmode _strdup _umask _write abort abs accept access acos aligned asin
atan atan2 atof atoi atoll backtrace backtrace_symbols_fd bind calloc cbrt ceil char chdir chmod
clock_gettime close closedir connect copysign cos cosh dl_iterate_phdr dlclose dlopen dup2
epoll_create1 epoll_ctl epoll_wait erf exit exp fabs fclose fcntl feof ferror fflush fgets floor
fma fmax fmin fmod fopen fprintf fputc fputs fread free freeaddrinfo fseek fseeko fstat ftell
ftello fwrite getaddrinfo getc getcwd getenv gethostname getnameinfo getpeername getpid
getsockopt gettimeofday htonl htons hypot inet_ntop inet_pton int int64_t ioctlsocket isalnum
isalpha isdigit isfinite isinf islower isnan isprint isspace isupper isxdigit kevent kqueue labs
lgamma listen llabs localtime localtime_r localtime_s log log10 log2 longjmp lstat
mach_task_self mach_vm_allocate mach_vm_protect malloc memchr memcmp memcpy memmove memset
memset_s mkdir mktime mmap mprotect munmap nextafter ntohs open opendir pclose pipe poll popen
pow printf pthread_cond_broadcast pthread_cond_destroy pthread_cond_init pthread_cond_signal
pthread_cond_timedwait pthread_cond_wait pthread_detach pthread_join pthread_mutex_destroy
pthread_mutex_init pthread_mutex_lock pthread_mutex_unlock pthread_mutexattr_destroy
pthread_mutexattr_init pthread_mutexattr_settype pthread_once pthread_self pthread_setspecific
putchar puts qsort rand read readdir readlink realloc realpath recv recvfrom rename rmdir round
sched_yield select send sendto setenv setsockopt setvbuf sigaltstack sigemptyset signbit sin
sinh snprintf socket sprintf sqrt srand sscanf stat strchr strcmp strcpy strdup strerror
strftime strlen strncmp strncpy strnlen strrchr strstr strtod strtof strtol strtoll strtoul
strtoull symlink sysconf tan tanh time tolower toupper trunc umask unlink unsetenv usleep
vsnprintf waitpid write
""".split())
# Worker 2, 2026-12-29: more external routines that never call back into the runtime (the stack pool,
# select parking, the Windows AFD netpoller, the overflow filter, the TOML line reader), plus the three
# ntdll entry points the AFD netpoller loads at run time (NtCreateFile as `create`, NtDeviceIoControlFile
# as g_afd_ioctl, NtCancelIoFileEx as g_afd_cancel): system calls, never a callback into NOVA code.
EXTERNAL_OK |= set("""
CreateIoCompletionPort GetCurrentProcess GetExceptionInformation GetQueuedCompletionStatusEx
GetStdHandle GetTickCount64 InterlockedExchange64 SetFileCompletionNotificationModes TerminateProcess
TryEnterCriticalSection WSAIoctl closesocket create fgetc fscanf g_afd_cancel g_afd_ioctl getsockname
madvise nanosleep pthread_mutex_trylock
""".split())
UNPARSED = " __unparsed_body__( "
# Listed although the proof sees a release, each checked by hand: exit runs the runtime's cleanup and
# never returns, so no borrowed value is read after it.
REL_NORETURN_OK = {"nova_rt_exit"}


def all_defs(rt):
    """name -> [body] for every function definition (any return type) and function-like macro."""
    clean = strip_c(rt)
    out = {}
    for m in re.finditer(r"^(?:static\s+|inline\s+|extern\s+|NOVA_\w+\s+|__attribute__\(\(\w+\)\)\s+)*"
                         r"[A-Za-z_][\w\s\*]*?\b([A-Za-z_]\w*)\s*\(([^;{)]*)\)\s*\{", clean, re.M):
        if m.group(1) in REL_KEYWORDS:
            continue
        depth = 0
        for j in range(m.end() - 1, len(clean)):
            c = clean[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    out.setdefault(m.group(1), []).append(clean[m.end():j])
                    break
            elif c == "\n" and depth > 0 and clean[j + 1:j + 2] not in ("", " ", "\t", "\n", "#", "}") \
                    and not re.match(r"\w+:", clean[j + 1:j + 64]):
                out.setdefault(m.group(1), []).append(UNPARSED)
                break
    for m in re.finditer(r"^[ \t]*#[ \t]*define[ \t]+(\w+)(\([^)]*\))?([^\n]*(?:\\\n[^\n]*)*)", clean, re.M):
        out.setdefault(m.group(1), []).append(m.group(3))
    return out


def releasing(d):
    ident = re.compile(r"\b([A-Za-z_]\w*)\b(\s*\()?")
    edges, bad = {}, set(REL_BASE)
    for name, bodies in d.items():
        es = set()
        for b in bodies:
            b = re.sub(r"^[ \t]*#[^\n]*", "", b, flags=re.M)
            b = re.sub(r"\b(?:pthread_key_create|FlsAlloc|atexit)\s*\([^;]*\)", "0", b)
            if "NOVA_RC_COUNT" in b and REL_DEC.search(b) and name != "nova_rc_inc":
                bad.add(name)
            for m in ident.finditer(b):
                w, call = m.group(1), m.group(2)
                if w in d:
                    if w != name:
                        es.add(w)
                elif call and w not in REL_KEYWORDS and w not in EXTERNAL_OK and \
                        not re.match(r"__(?:builtin|atomic|sync|asan)_", w):
                    bad.add(name)
        edges[name] = es
    changed = True
    while changed:
        changed = False
        for n, es in edges.items():
            if n not in bad and es & bad:
                bad.add(n)
                changed = True
    return bad


def list_names(src, fn):
    return set(re.findall(r"\b(nova_rt_\w+)\b", fn_text(src, fn)))


NON_INT = re.compile(r"\bf2i\s*\(|nova_rt_box_float|nova_box_|g_true_box|g_false_box")


# C-01 §8.97: what a runtime `return` gives a uniform (`any`) slot. RAW: an integer literal other than
# 0 (null) and -1 (whose tag is itself), a 0/1 comparison, top-level arithmetic, a call to a function
# registered int or bool or proven raw below or a libc call returning a descriptor, or a local every
# assignment of which is raw. Not raw: a parameter (handed back as received), a field or element read
# (a uniform slot), a pointer cast, a call to anything else, and an odd handle (`... | 1`). Fail-open
# by design: it finds the class; it cannot prove a body right.
LIBC_RAW = {"socket", "accept", "open", "getpid", "fileno", "dup", "dup2"}
UNIFORM_RET = {"nt_any()", "T", "U", "RT"}


def top_level(e):
    """e with every parenthesized or bracketed part removed, and `->` written `.`."""
    depth, out = 0, []
    for c in e.replace("->", "."):
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif depth == 0:
            out.append(c)
    return "".join(out)


def is_odd_handle(e):
    return re.search(r"\|\s*1$", top_level(e).strip()) is not None


def raw_int_form(expr, params, body, rawfns, seen=frozenset()):
    e = strip_outer(expr)
    if e in ("0", "NULL", "-1") or is_odd_handle(e):
        return False
    if re.fullmatch(r"-?\d+[LlUu]*", e):
        return True
    t = split_ternary(e)
    if t:
        return any(raw_int_form(x, params, body, rawfns, seen) for x in t)
    if is_bool_form(e.replace("->", "."), set(), {}):
        return True
    c = CAST.match(e)
    if c:
        return "*" not in c.group(0) and "intptr_t" not in c.group(0) and \
            raw_int_form(CAST.sub("", e, count=1), params, body, rawfns, seen)
    m = re.match(r"(\w+)\s*\(", e)
    if m and balanced(e, m.end() - 1) == len(e) - 1:
        return m.group(1) in rawfns or m.group(1) in LIBC_RAW
    if re.fullmatch(r"[A-Za-z_]\w*", e):
        if e in params or e in seen:
            return False
        rhs = re.findall(r"(?<![\w.>])" + e + r"\s*=(?!=)\s*([^;]*);", body)
        return any(raw_int_form(r, params, body, rawfns, seen | {e}) for r in rhs)
    return re.search(r"[-+*/%&|^]", top_level(e).lstrip("-")) is not None


def raw_functions(defs, kinds):
    """Runtime functions (least fixpoint) that return a raw int on some path and nothing else but
    0/-1: the int/bool registered symbols `kinds`, plus helpers proven so, not those registered
    to return anything else (`other`)."""
    raw, other, more = set(kinds["int"]), kinds["x"], True
    while more:
        more = False
        for f, variants in defs.items():
            if f in raw or f in other:
                continue
            rs = [(p, b, r) for p, b in variants for r in returns(b) if strip_outer(r) not in ("0", "-1", "NULL")]
            if rs and all(raw_int_form(r, p, b, raw) for p, b, r in rs):
                raw.add(f)
                more = True
    return raw


def registered_params(src):
    """surface name -> its registered parameter type texts."""
    text = fn_text(src, "ti_build_stdlib") + fn_text(src, "ti_build_stdlib_ext")
    out = {}
    for m in re.finditer(r'reg\["(\w+)"\]\s*=\s*NTypeScheme\(', text):
        body = text[m.end():balanced(text, m.end() - 1)]
        k = body.find("nt_fn(")
        args = split_top(body[k + 6:balanced(body, k + 5)]) if k >= 0 else []
        if args and args[0].startswith("["):
            out[m.group(1)] = split_top(args[0].strip()[1:-1])
    return out


def uniform_raw_problems(src, rt, regs, amap, verdict, exc):
    defs = c_defs(rt)
    kinds = {"int": {s for s, k in list(verdict.items()) + list(exc.items()) if k in ("int", "bool")},
             "x": {s for s, k in verdict.items() if k == "x"}}
    raw = raw_functions(defs, kinds)
    out, seen = [], set()
    for name, ret in sorted(regs.items()):
        sym = amap.get(name, "nova_rt_" + name)
        if ret not in UNIFORM_RET or sym in seen or sym in exc or sym not in defs:
            continue
        seen.add(sym)
        for params, body in defs[sym]:
            for r in returns(body):
                if raw_int_form(r, params, body, raw):
                    out.append(f"RAWANY {sym}: `{name}` is registered to return a uniform value, but "
                               f"returns `{r[:70]}`, a raw int")
    pregs, done = registered_params(src), set()
    symp = {}
    for n, ps in pregs.items():
        symp.setdefault(amap.get(n, "nova_rt_" + n), ps)
    for m in re.finditer(r"^(?:static\s+)?(?:inline\s+)?int64_t\s+(\w+)\s*\(([^;{)]*)\)\s*\{", strip_c(rt), re.M):
        sym, ps = m.group(1), symp.get(m.group(1))
        if not ps or sym in done:
            continue
        names = [(re.findall(r"\w+", p) or [""])[-1] for p in m.group(2).split(",")]
        anyp = {names[i] for i, p in enumerate(ps) if p == "nt_any()" and i < len(names)}
        for _, body in defs.get(sym, []):
            for c in re.finditer(r"\b(nova_rt_\w+)\s*\(", body):
                cps = symp.get(c.group(1), [])
                for i, a in enumerate(split_top(body[c.end():balanced(body, c.end() - 1)])):
                    if a in anyp and i < len(cps) and cps[i] == "nt_int()":
                        out.append(f"ANYPARAM {sym}: passes its `any` parameter `{a}` as argument "
                                   f"{i + 1} of {c.group(1)}, which is registered int")
        done.add(sym)
    return sorted(set(out))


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

    # 5b. (C-01 §8.75) fresh Result/Option boxes and (C-01 §8.76) fresh strings, both ways
    defs5 = c_defs(rt)
    str_syms = {amap.get(n, "nova_rt_" + n) for n, r in regs.items() if r == "nt_string()"}
    hand = list_names(src, "_wb6_is_fresh_alloc")   # the commented hand-audited names stay as they are
    checks = (("_wb6_is_result_box_alloc", fresh_returns(defs5, BOX_BASE),
               {b for b in bodies if b.startswith("nova_rt_")}, "NOTBOX", "a fresh Result/Option box"),
              ("_wb6_is_fresh_string", fresh_returns(defs5, STR_BASE, True), str_syms - hand,
               "NOTFRESHSTR", "a fresh string"))
    for fn, proven, scope, tag, what in checks:
        listed = list_names(src, fn)
        if not listed:
            problems.append(f"PARSER: {fn} not found or empty")
        for sym in sorted(listed):
            if sym not in bodies:
                problems.append(f"NOBODY {sym}: on {fn} but no runtime definition")
            elif sym not in proven:
                problems.append(f"{tag} {sym}: on {fn}, but a return is not {what}, so a drop "
                                "could free a value still named elsewhere")
            if re.search(r"declare i64 @" + sym + r"\([^\n]*\b(readonly|readnone)\b", src):
                problems.append(f"READONLY {sym}: on {fn} but declared readonly, so LLVM may merge "
                                "two calls and both results would be dropped")
        for sym in sorted(p for p in (scope & proven) - listed if p.startswith("nova_rt_")):
            problems.append(f"UNLISTED {sym}: returns {what} on every path but is not on {fn}, "
                            "so compiled code never drops it")

    # 6. (C-01 §8.76) release-free runtime calls
    rfn = fn_text(src, "_eh_rt_release_free_names")
    m = re.search(r'let names = "([^"]*)"', rfn)
    if not m or len(m.group(1)) < 10:
        problems.append("PARSER: _eh_rt_release_free_names's names not found")
    else:
        defs = all_defs(rt)
        bad = releasing(defs)
        for short in sorted(x for x in m.group(1).split("|") if x):
            sym = "nova_rt_" + short
            if sym not in defs:
                problems.append(f"NOBODY {sym}: on _eh_rt_release_free_names but no runtime definition")
            elif sym in bad and sym not in REL_NORETURN_OK:
                problems.append(f"RELEASES {sym}: on _eh_rt_release_free_names, but a path can release a "
                                "count (or makes a call the proof cannot follow)")

    # 7. (C-01 §8.97) uniform results and parameters that are raw ints
    problems.extend(uniform_raw_problems(src, rt, regs, amap, verdict, exc))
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
