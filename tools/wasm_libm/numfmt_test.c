/* numfmt_test.c -- compare nova_wasm_numfmt.c (compiled natively with prefixed names) with the host
   glibc: strtod/strtof/strto(u)l(l)/ato*, snprintf for every conversion, sscanf.
   Build (see tools/check_wasm_runtime.py --numfmt-test):
     clang -O2 -I nova-compiler/compiler tools/wasm_libm/numfmt_test.c -o numfmt_test
   Run: numfmt_test N [seed]   -- N is the number of random cases per family. Prints one line
   "MISMATCH family input..." per difference (first 20 per family) and "RESULT family n=.. bad=..".
   Exit status 0 when there is no mismatch. */
#define _GNU_SOURCE 1
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stddef.h>
#include <stdarg.h>
#include <errno.h>
#include <math.h>
#include <float.h>
#include <limits.h>

#define NOVA_NUMFMT_NAME(f) nnf_##f
#include "nova_wasm_numfmt.c"

static uint64_t rs = 88172645463325252ULL;
static uint64_t rnd(void) { rs ^= rs << 13; rs ^= rs >> 7; rs ^= rs << 17; return rs; }
static int rint_(int n) { return (int)(rnd() % (uint64_t)n); }
static double dbits(uint64_t u) { double d; memcpy(&d, &u, 8); return d; }
static uint64_t bitsd(double d) { uint64_t u; memcpy(&u, &d, 8); return u; }
static uint32_t bitsf(float f) { uint32_t u; memcpy(&u, &f, 4); return u; }

static long total_bad = 0;
static long fam_n, fam_bad;
static const char *fam;
static void fam_begin(const char *name) { fam = name; fam_n = fam_bad = 0; }
static void fam_end(void) { printf("RESULT %s n=%ld bad=%ld\n", fam, fam_n, fam_bad); fflush(stdout); total_bad += fam_bad; }
static void report(const char *fmt, ...)
{
    fam_bad++;
    if (fam_bad <= 20) {
        va_list ap; va_start(ap, fmt);
        printf("MISMATCH %s ", fam); vprintf(fmt, ap); printf("\n");
        va_end(ap);
    }
}

/* random double: mostly random bit patterns, sometimes special classes */
static double rand_double(void)
{
    switch (rint_(10)) {
    case 0: return dbits(rnd() & 0x800fffffffffffffULL);            /* subnormal */
    case 1: return dbits((rnd() & 0x8000000000000000ULL) | ((uint64_t)(1023 + rint_(120) - 60) << 52) | (rnd() & 0xfffffffffffffULL));
    case 2: return (double)(int64_t)(rnd() >> rint_(64)) * (rint_(2) ? 1 : -1);
    case 3: return (double)(rint_(2000000) - 1000000) / (double)(1 + rint_(1000));
    case 4: { double d = (double)(rnd() >> 11) * 0x1p-53; return ldexp(d, rint_(40) - 20); }
    default: return dbits(rnd());
    }
}

/* ------------------------------------------------------------------ strtod / strtof */
/* glibc 2.39's strtod/strtof drop the bit just below the full-precision round bit when they
   denormalize (stdlib/strtod_l.c round_and_return: for 0 < shift < limb width only the bits BELOW
   the old round bit survive as "more_bits"), so a subnormal result can be misrounded
   (strtof("0x1.000003p-127") = 0x1p-127, correct 0x1.000004p-127; strtod("0x1.00000000000018p-1023")
   = 0x0.8p-1022, correct 0x0.8000000000001p-1022) and its ERANGE missed. It needs an input whose
   exact value has that bit pattern (a hex string, or a decimal of ~750 exact digits), never the
   output of printf. nova rounds correctly. For hex inputs with <= 16 significant digits strtold
   (64-bit significand) is exact, which gives an exact oracle; a difference is accepted (counted as
   known_glibc) only when nova equals that oracle and glibc does not. */
static long known_glibc = 0;
static int hex_sig_digits(const char *s)
{
    while (*s == ' ' || (unsigned)*s - '\t' < 5) s++;
    if (*s == '+' || *s == '-') s++;
    if (s[0] != '0' || (s[1] | 32) != 'x') return -1;
    s += 2;
    int n = 0, started = 0;
    for (;; s++) {
        if (*s == '.') continue;
        int c = *s | 32;
        if (!((*s >= '0' && *s <= '9') || (c >= 'a' && c <= 'f'))) break;
        if (*s != '0') started = 1;
        if (started) n++;
    }
    return n;
}
static int strtof_oracle(const char *s, float *val, int *er, char **end)
{
    int nd = hex_sig_digits(s);
    if (nd < 0 || nd > 16) return 0;
    long double ld = strtold(s, end);
    float f = (float)ld;
    long double ald = ld < 0 ? -ld : ld;
    int inexact = (long double)f != ld;
    int tiny = ald < 0x1p-126L && fabsf((float)(ld * 0x1p100L)) < 0x1p-26f;
    *val = f;
    *er = ((isinf(f) && !isinf(ld)) || (inexact && tiny)) ? ERANGE : 0;
    return 1;
}
static int strtod_oracle(const char *s, double *val, int *er, char **end)
{
    int nd = hex_sig_digits(s);
    if (nd < 0 || nd > 16) return 0;
    long double ld = strtold(s, end);
    double d = (double)ld;
    long double ald = ld < 0 ? -ld : ld;
    int inexact = (long double)d != ld;
    int tiny = ald < 0x1p-1022L && fabs((double)(ld * 0x1p100L)) < 0x1p-922;
    *val = d;
    *er = ((isinf(d) && !isinf(ld)) || (inexact && tiny)) ? ERANGE : 0;
    return 1;
}
static void cmp_strtod(const char *s)
{
    char *e1, *e2, *e3; int er1, er2, er3; double o;
    errno = 0; double a = strtod(s, &e1); er1 = errno;
    errno = 0; double b = nnf_strtod(s, &e2); er2 = errno;
    fam_n++;
    if ((bitsd(a) != bitsd(b) || er1 != er2) && e1 == e2 && strtod_oracle(s, &o, &er3, &e3)
        && bitsd(o) == bitsd(b) && er3 == er2 && e3 == e2 && (bitsd(o) != bitsd(a) || er3 != er1)) {
        if (known_glibc++ < 5) printf("KNOWN_GLIBC_STRTOD \"%s\" glibc=%a errno=%d nova=%a errno=%d (exact oracle agrees with nova)\n", s, a, er1, b, er2);
        return;
    }
    if (bitsd(a) != bitsd(b) || e1 != e2 || er1 != er2)
        report("\"%.200s\" glibc=%a(%016llx) end+%d errno=%d  nova=%a(%016llx) end+%d errno=%d", s, a,
               (unsigned long long)bitsd(a), (int)(e1 - s), er1, b, (unsigned long long)bitsd(b), (int)(e2 - s), er2);
}
static void cmp_strtof(const char *s)
{
    char *e1, *e2, *e3; int er1, er2, er3; float o;
    errno = 0; float a = strtof(s, &e1); er1 = errno;
    errno = 0; float b = nnf_strtof(s, &e2); er2 = errno;
    fam_n++;
    if ((bitsf(a) != bitsf(b) || er1 != er2) && e1 == e2 && strtof_oracle(s, &o, &er3, &e3)
        && bitsf(o) == bitsf(b) && er3 == er2 && e3 == e2 && (bitsf(o) != bitsf(a) || er3 != er1)) {
        if (known_glibc++ < 10) printf("KNOWN_GLIBC_STRTOF \"%s\" glibc=%a errno=%d nova=%a errno=%d (exact oracle agrees with nova)\n", s, (double)a, er1, (double)b, er2);
        return;
    }
    if (bitsf(a) != bitsf(b) || e1 != e2 || er1 != er2)
        report("\"%.200s\" glibc=%a end+%d errno=%d  nova=%a end+%d errno=%d", s, (double)a, (int)(e1 - s), er1,
               (double)b, (int)(e2 - s), er2);
}

static void rand_decimal(char *buf, int maxdig)
{
    char *p = buf;
    int nd = 1 + rint_(rint_(4) == 0 ? maxdig : 25);
    int lead0 = rint_(6) == 0 ? rint_(30) : 0;
    if (rint_(5) == 0) *p++ = rint_(2) ? '-' : '+';
    for (int i = 0; i < lead0; i++) *p++ = '0';
    int dot = rint_(nd + 2) - 1;
    for (int i = 0; i < nd; i++) {
        if (i == dot) *p++ = '.';
        int z = rint_(8);
        *p++ = (char)('0' + (z == 0 ? 0 : z == 1 ? 9 : rint_(10)));
    }
    if (rint_(3)) {
        *p++ = rint_(2) ? 'e' : 'E';
        if (rint_(2)) *p++ = rint_(2) ? '-' : '+';
        int ex;
        switch (rint_(4)) {
        case 0: ex = rint_(10); break;
        case 1: ex = rint_(400); break;
        case 2: ex = 280 + rint_(60) + (rint_(3) == 0 ? nd : 0); break;
        default: ex = rint_(1200); break;
        }
        p += sprintf(p, "%d", ex);
    }
    if (rint_(10) == 0) { const char *tails[] = { "x", "e", "e+", ".", ".5", "junk", " 1", "p3", "E-" }; p += sprintf(p, "%s", tails[rint_(9)]); }
    *p = 0;
}

static void rand_hex(char *buf)
{
    char *p = buf;
    static const char hx[] = "0123456789abcdefABCDEF";
    if (rint_(4) == 0) *p++ = rint_(2) ? '-' : '+';
    *p++ = '0'; *p++ = rint_(2) ? 'x' : 'X';
    int nd = rint_(rint_(3) ? 16 : 40);
    int dot = rint_(nd + 3) - 1;
    for (int i = 0; i < nd; i++) {
        if (i == dot) *p++ = '.';
        int z = rint_(6);
        *p++ = z == 0 ? '0' : z == 1 ? 'f' : hx[rint_(22)];
    }
    if (dot >= nd && rint_(2)) *p++ = '.';
    if (rint_(4)) {
        *p++ = rint_(2) ? 'p' : 'P';
        if (rint_(2)) *p++ = rint_(3) ? '-' : '+';
        int ex = rint_(3) ? 1000 + rint_(140) : rint_(2200);
        p += sprintf(p, "%d", ex);
    }
    if (rint_(10) == 0) *p++ = 'g';
    *p = 0;
}

/* exact decimal of the midpoint between d and its successor (and of points around it) */
static void hard_cases(double d, void (*cmp)(const char *))
{
    char buf[1600];
    long double lo = (long double)d, hi = (long double)nextafter(d, INFINITY);
    if (!isfinite(d) || !isfinite((double)hi)) return;
    long double mid = (lo + hi) / 2;          /* exact: 64-bit mantissa */
    int len = snprintf(buf, sizeof buf, "%.800Le", mid);
    /* strip trailing zeros of the mantissa */
    char *e = strchr(buf, 'e'); char ex[16]; strcpy(ex, e);
    char *q = e; while (q[-1] == '0') q--; if (q[-1] == '.') q--;
    *q = 0; char mant[1500]; strcpy(mant, buf);
    (void)len;
    snprintf(buf, sizeof buf, "%s%s", mant, ex); cmp(buf);                    /* exactly halfway */
    snprintf(buf, sizeof buf, "%s0000000000000000000001%s", strchr(mant, '.') ? mant : mant, ex);
    if (!strchr(mant, '.')) snprintf(buf, sizeof buf, "%s.0000000000000000000001%s", mant, ex);
    cmp(buf);                                                                 /* just above */
    { /* just below: decrement the last digit (mantissa has no trailing zero) */
        char m2[1500]; strcpy(m2, mant); size_t n = strlen(m2);
        if (m2[n - 1] >= '1' && m2[n - 1] <= '9') { m2[n - 1]--; snprintf(buf, sizeof buf, "%s999999%s", m2, ex); cmp(buf); }
    }
    /* the double itself to 17 and 16 digits and its shortest-ish forms */
    for (int pr = 14; pr <= 18; pr++) { snprintf(buf, sizeof buf, "%.*e", pr, d); cmp(buf); }
}

static void test_strtod(long n)
{
    char buf[2000];
    static const char *special[] = {
        "", " ", "-", "+", ".", "e5", ".e5", "0", "-0", "+0", "0.", ".0", "0e", "0e+", "0e-5", "1e", "1e+", "1e-",
        "1e+x", "1.5e", "1.5ex", "  \t\n\v\f\r 42", "inf", "INF", "-inf", "+Inf", "infinity", "-INFINITY", "infinit",
        "infin", "infx", "in", "i", "nan", "NAN", "-nan", "+nan", "nan(", "nan()", "nan(123)", "nan(0x7)", "-nan(0x7)",
        "nan(abc_123)", "nan(0x8000000000000)", "nan(0xfffffffffffffffff)", "nan(1", "nan(-1)", "nan( 1)", "na", "n",
        "nanx", "0x", "0X", "0x.", "0x.p1", "0xp1", "0x1p", "0x1p+", "0x1p-", "0x1.8", "0x1.8p1", "-0x1p-1074",
        "0x1p-1075", "0x1.8p-1075", "0x1.0000000000001p-1075", "0x1p-1076", "0x1p1024", "0x1.fffffffffffffp1023",
        "0x1.fffffffffffff8p1023", "0x1.fffffffffffff7ffffp1023", "0x.0000000000001p-1022", "0x0.fffffffffffff8p-1022",
        "0x0.fffffffffffff7p-1022", "0x0.fffffffffffffcp-1022", "0x1.00000000000011p0", "0x1.00000000000018p0",
        "0x1.00000000000008p0", "0x1.000000000000081p0", "0x1.0000000000000801p0", "0x8.0000000000000801p-3",
        "0x1.ffffffffffffffp0", "1e309", "-1e309", "1.7976931348623157e308", "1.7976931348623158e308",
        "1.797693134862315807e308", "1.7976931348623159e308", "2.2250738585072014e-308", "2.2250738585072011e-308",
        "2.2250738585072012e-308", "2.225073858507201136057409796709131975934819546351645648e-308",
        "4.9406564584124654e-324", "2.4703282292062327e-324", "2.4703282292062328e-324", "2.47032822920623272e-324",
        "1e-324", "1e-400", "1e-99999999999999999999", "1e99999999999999999999", "0e99999999999999999999",
        "0.000000000000000000000000000000000000000000000000000000000000000000000000000000001e81",
        "123456789012345678901234567890", "9007199254740993", "9007199254740992.5", "9007199254740993.0000000001",
        "0.1", "0.2", "0.3", "1.1", "3.14159265358979323846", "1e23", "8.98846567431158e307", "1..2", "1.2.3",
        "00000000000000000000000000000000000000000001", "-.5", "+.5e-3", "1E5", "1e05", "0x1P-2", "0X1p-2",
        "  -0x1.ABCp+10junk", "\n1", "1\n", "0x1g", "0xg", "0x.g", "0.0e-9999999", "1_000",
    };
    fam_begin("strtod");
    for (size_t i = 0; i < sizeof special / sizeof *special; i++) cmp_strtod(special[i]);
    for (long k = 0; k < n; k++) {
        switch (rint_(10)) {
        case 0: case 1: case 2: rand_decimal(buf, 800); break;
        case 3: rand_hex(buf); break;
        case 4: { double d = rand_double(); snprintf(buf, sizeof buf, "%.*g", 1 + rint_(20), d); break; }
        case 5: { double d = rand_double(); snprintf(buf, sizeof buf, "%a", d); break; }
        case 6: { double d = rand_double(); snprintf(buf, sizeof buf, "%.17g", d); break; }
        case 7: { double d = rand_double(); snprintf(buf, sizeof buf, "%.*f", rint_(30), d); break; }
        default: { double d = rand_double(); if (k % 50 == 0) hard_cases(d, cmp_strtod); snprintf(buf, sizeof buf, "%.*e", rint_(25), d); break; }
        }
        cmp_strtod(buf);
    }
    /* boundary hard cases: subnormal range, DBL_MIN, DBL_MAX, powers of two and ten */
    double edge[] = { 0x1p-1074, 0x1p-1073, 0x1.8p-1073, 0x0.fffffffffffffp-1022, 0x1p-1022, 0x1.0000000000001p-1022,
                      0x1.fffffffffffffp1023, 0x1.ffffffffffffep1023, 1.0, 0x1p-1, 0x1p53, 0x1p52, 1e22, 1e23, 0x1p-1060 };
    for (size_t i = 0; i < sizeof edge / sizeof *edge; i++) { hard_cases(edge[i], cmp_strtod); hard_cases(nextafter(edge[i], 0), cmp_strtod); }
    for (int e = -1074; e <= 1023; e++) { hard_cases(ldexp(1, e), cmp_strtod); hard_cases(nextafter(ldexp(1, e), 0), cmp_strtod); }
    for (int e = -323; e <= 308; e++) { snprintf(buf, sizeof buf, "1e%d", e); cmp_strtod(buf); snprintf(buf, sizeof buf, "5e%d", e); cmp_strtod(buf); }
    static const char *dsub[] = { "0x1.00000000000018p-1023", "0x1.00000000000008p-1023", "0x1.0000000000000cp-1024",
                                  "0x1.00000000000004p-1024", "-0x1.00000000000018p-1023", "0x1.fffffffffffff8p-1023" };
    for (size_t i = 0; i < sizeof dsub / sizeof *dsub; i++) cmp_strtod(dsub[i]);
    for (long k = 0; k < n / 8; k++) {   /* double-subnormal hex inputs (14-16 digits) with exact oracles */
        snprintf(buf, sizeof buf, "%s0x1.%013llx%xp-%d", rint_(2) ? "-" : "", (unsigned long long)(rnd() & 0xfffffffffffffULL),
                 rint_(16), 1023 + rint_(53));
        cmp_strtod(buf);
    }
    printf("RESULT strtod_known_glibc_misrounding count=%ld (accepted: exact oracle agrees with nova)\n", known_glibc);
    known_glibc = 0;
    fam_end();

    fam_begin("strtof");
    for (size_t i = 0; i < sizeof special / sizeof *special; i++) cmp_strtof(special[i]);
    const char *fspecial[] = { "3.4028235e38", "3.40282356779733661637539395458142568448e38", "3.4028236e38", "1.17549435e-38",
                               "1.1754942e-38", "1.17549428e-38", "1.4e-45", "7.0e-46", "7.006492321624085e-46", "7.0064923216240854e-46",
                               "0x1.fffffep127", "0x1.ffffffp127", "0x1p-149", "0x1p-150", "0x1.8p-150", "0x1.fffffcp-127",
                               "0x1.fffffep-127", "0x1.fffffdp-127", "16777217", "16777217.000001", "0x1.000001p0", "0x1.0000011p0",
                               "0x1.000003p-127", "0x1.000001p-127", "0x1.fffffbp-127", "0x1.fffffdp-127", "0x1.0000001p-127",
                               "0x1.000006p-128", "0x1.00000ap-129", "-0x1.000003p-127" };
    for (size_t i = 0; i < sizeof fspecial / sizeof *fspecial; i++) cmp_strtof(fspecial[i]);
    for (long k = 0; k < n / 4; k++) {
        switch (rint_(6)) {
        case 0: rand_decimal(buf, 120); break;
        case 1: rand_hex(buf); break;
        case 2: { float f; uint32_t u = (uint32_t)rnd(); memcpy(&f, &u, 4); snprintf(buf, sizeof buf, "%.*g", 1 + rint_(12), (double)f); break; }
        case 3: { float f; uint32_t u = (uint32_t)rnd(); memcpy(&f, &u, 4); float g = nextafterf(f, INFINITY);
                  snprintf(buf, sizeof buf, "%.60e", ((double)f + (double)g) / 2); break; }
        case 4: { uint32_t u = (uint32_t)rnd() & 0x00ffffff; float f; memcpy(&f, &u, 4); float g = nextafterf(f, INFINITY);
                  snprintf(buf, sizeof buf, "%.80e", ((double)f + (double)g) / 2 * (1 + (rint_(3) - 1) * 0x1p-40)); break; }
        default: { double d = rand_double(); snprintf(buf, sizeof buf, "%.*g", 1 + rint_(20), d); break; }
        }
        cmp_strtof(buf);
    }
    for (long k = 0; k < n / 8; k++) {   /* float-subnormal hex inputs with exact oracles */
        snprintf(buf, sizeof buf, "%s0x1.%06xp-%d", rint_(2) ? "-" : "", (unsigned)(rnd() & 0xffffff), 127 + rint_(24));
        cmp_strtof(buf);
    }
    printf("RESULT strtof_known_glibc_misrounding count=%ld (accepted: exact oracle agrees with nova)\n", known_glibc);
    fam_end();
}

/* ------------------------------------------------------------------ integers */
static void test_strtoint(long n)
{
    static const char *special[] = {
        "", "-", "+", " ", "0", "-0", "+0", "00", "0x", "0X", "0x10", "0xg", "-0x", "0b", "0b101", "0b2", "0B1", "0o7", "010",
        "08", "9223372036854775807", "9223372036854775808", "-9223372036854775808", "-9223372036854775809",
        "18446744073709551615", "18446744073709551616", "-18446744073709551615", "-18446744073709551616",
        "99999999999999999999999999", "-99999999999999999999999999", "2147483647", "2147483648", "-2147483648",
        "-2147483649", "4294967295", "4294967296", " \t\n42abc", "+-1", "-+1", "0x7fffffffffffffff", "0x8000000000000000",
        "-0x8000000000000000", "0xffffffffffffffff", "0x10000000000000000", "zz", "ZZ", "z", "1_0", "  -  1", "12 34",
    };
    static const int bases[] = { 0, 2, 8, 10, 16, 36, 3, 7, 1, 37, -1 };
    char buf[200];
    fam_begin("strtol*");
    for (long k = 0; k < n + (long)(sizeof special / sizeof *special) * 11; k++) {
        const char *s; int base;
        if (k < (long)(sizeof special / sizeof *special) * 11) { s = special[k / 11]; base = bases[k % 11]; }
        else {
            char *p = buf; static const char al[] = "0123456789abcdefxzXB- +\t";
            if (rint_(3) == 0) *p++ = ' ';
            if (rint_(3) == 0) *p++ = "+-"[rint_(2)];
            if (rint_(3) == 0) { *p++ = '0'; *p++ = "xXbB1"[rint_(5)]; }
            int len = rint_(rint_(4) ? 22 : 70);
            for (int i = 0; i < len; i++) *p++ = rint_(5) ? (char)('0' + rint_(10)) : al[rint_(sizeof al - 1)];
            *p = 0; s = buf; base = rint_(3) ? bases[rint_(6)] : rint_(40) - 1;
        }
        char *e1, *e2; int er1, er2;
        errno = 0; e1 = (char *)1; long long a = strtoll(s, &e1, base); er1 = errno;
        errno = 0; e2 = (char *)1; long long b = nnf_strtoll(s, &e2, base); er2 = errno;
        fam_n++;
        if (a != b || e1 != e2 || er1 != er2) report("strtoll(\"%s\",%d) glibc=%lld end%+ld errno=%d nova=%lld end%+ld errno=%d", s, base, a, (long)(e1 - s), er1, b, (long)(e2 - s), er2);
        errno = 0; e1 = (char *)1; unsigned long long ua = strtoull(s, &e1, base); er1 = errno;
        errno = 0; e2 = (char *)1; unsigned long long ub = nnf_strtoull(s, &e2, base); er2 = errno;
        fam_n++;
        if (ua != ub || e1 != e2 || er1 != er2) report("strtoull(\"%s\",%d) glibc=%llu end%+ld errno=%d nova=%llu end%+ld errno=%d", s, base, ua, (long)(e1 - s), er1, ub, (long)(e2 - s), er2);
        errno = 0; e1 = (char *)1; long la = strtol(s, &e1, base); er1 = errno;
        errno = 0; e2 = (char *)1; long lb = nnf_strtol(s, &e2, base); er2 = errno;
        fam_n++;
        if (la != lb || e1 != e2 || er1 != er2) report("strtol(\"%s\",%d) glibc=%ld nova=%ld", s, base, la, lb);
        errno = 0; e1 = (char *)1; unsigned long ula = strtoul(s, &e1, base); er1 = errno;
        errno = 0; e2 = (char *)1; unsigned long ulb = nnf_strtoul(s, &e2, base); er2 = errno;
        fam_n++;
        if (ula != ulb || e1 != e2 || er1 != er2) report("strtoul(\"%s\",%d) glibc=%lu nova=%lu", s, base, ula, ulb);
        if (base == 10) {
            fam_n += 3;
            if (atoi(s) != nnf_atoi(s)) report("atoi(\"%s\") glibc=%d nova=%d", s, atoi(s), nnf_atoi(s));
            if (atol(s) != nnf_atol(s)) report("atol(\"%s\")", s);
            if (atoll(s) != nnf_atoll(s)) report("atoll(\"%s\")", s);
        }
    }
    fam_end();
}


/* ------------------------------------------------------------------ snprintf */
static char pb1[8192], pb2[8192];
static size_t pcap;
static void cmp_fmt(const char *fmt, ...)
{
    va_list ap, ap2;
    va_start(ap, fmt); va_copy(ap2, ap);
    memset(pb1, 0x55, 64); memset(pb2, 0x55, 64);
    errno = 0; int r1 = vsnprintf(pcap ? pb1 : NULL, pcap, fmt, ap); int er1 = errno;
    errno = 0; int r2 = nnf_vsnprintf(pcap ? pb2 : NULL, pcap, fmt, ap2); int er2 = errno;
    va_end(ap); va_end(ap2);
    fam_n++;
    size_t cmpn = 0;
    if (pcap && r1 >= 0) cmpn = ((size_t)r1 < pcap ? (size_t)r1 + 1 : pcap);
    if (r1 != r2 || (cmpn && memcmp(pb1, pb2, cmpn)) || (r1 < 0 && er1 != er2)) {
        pb1[sizeof pb1 - 1] = pb2[sizeof pb2 - 1] = 0;
        report("fmt=\"%s\" cap=%zu glibc=%d \"%.300s\" nova=%d \"%.300s\"", fmt, pcap, r1, pcap ? pb1 : "", r2, pcap ? pb2 : "");
    }
}

static void rand_spec(char *f, const char *lens, char conv, int allow_star)
{
    char *q = f;
    *q++ = '%';
    static const char fl[] = "-+ #0'";
    int nf = rint_(3) == 0 ? 0 : rint_(4);
    for (int i = 0; i < nf; i++) *q++ = fl[rint_(6)];
    switch (rint_(5)) {
    case 0: break;
    case 1: q += sprintf(q, "%d", rint_(10)); break;
    case 2: q += sprintf(q, "%d", rint_(40)); break;
    case 3: if (allow_star) { *q++ = '*'; break; } /* fallthrough */
    default: q += sprintf(q, "%d", 1 + rint_(25)); break;
    }
    switch (rint_(6)) {
    case 0: case 1: break;
    case 2: *q++ = '.'; break;
    case 3: if (allow_star) { *q++ = '.'; *q++ = '*'; break; } /* fallthrough */
    case 4: q += sprintf(q, ".%d", rint_(20)); break;
    default: q += sprintf(q, ".%d", rint_(rint_(8) == 0 ? 400 : 40)); break;
    }
    q += sprintf(q, "%s%c", lens, conv);
    *q = 0;
}

static int64_t rand_i64(void)
{
    switch (rint_(8)) {
    case 0: return INT64_MIN;
    case 1: return INT64_MAX;
    case 2: return 0;
    case 3: return (int64_t)rint_(20) - 10;
    case 4: return (int64_t)(rnd() >> rint_(64));
    case 5: return -(int64_t)(rnd() >> (1 + rint_(63)));
    default: return (int64_t)rnd();
    }
}

/* values whose rounding carries into a new decade (9.99..5 * 10^k and neighbours) at every
   precision, for every flag combination of the e/f/g conversions: glibc decides the %g style
   before rounding */
static void test_printf_carry(void)
{
    static const char *F[] = { "%.*g", "%#.*g", "%.*G", "%#.*G", "%.*e", "%#.*e", "%.*f", "%#.*f", "%+#.*g", "%-#12.*g|", "%0#12.*g" };
    char num[64];
    int P, k, d, fi;
    fam_begin("snprintf_carry");
    pcap = sizeof pb1;
    for (P = 0; P <= 20; P++)
        for (k = -330; k <= 310; k++) {
            double x;
            snprintf(num, sizeof num, "%.*s5e%d", P + 2, "0.999999999999999999999999", k);   /* 0.99..95 * 10^k */
            x = strtod(num, NULL);
            for (d = -3; d <= 3; d++) {
                double y = x;
                int s;
                for (s = 0; s < (d < 0 ? -d : d); s++) y = nextafter(y, d < 0 ? 0 : INFINITY);
                for (fi = 0; fi < (int)(sizeof F / sizeof *F); fi++) {
                    if (F[fi][strlen(F[fi]) - 1] == 'f' && (k > 40 || k < -40)) continue;
                    cmp_fmt(F[fi], P, y);
                    cmp_fmt(F[fi], P, -y);
                }
            }
        }
    fam_end();
}

static void test_printf(long n)
{
    char f[128], f2[256];
    static const char *fixed[] = { "%.15g", "%.17g", "%.*f", "%10.1f", "%12.3f", "%14.3f", "%.1f", "%f", "%g", "%e", "%a" };
    fam_begin("snprintf");
    pcap = sizeof pb1;
    /* the formats the NOVA runtime uses, on many doubles */
    for (long k = 0; k < n; k++) {
        double d = rand_double();
        if (k % 997 == 0) d = (double[]){ 0.0, -0.0, INFINITY, -INFINITY, NAN, -NAN, 0.5, 1.5, 2.5, 1e21, 1e-5, 123456789012345680.0, 0.1, 5e-324, DBL_MAX, DBL_MIN, 9.5, 0.05, 1e15, 1e16, 1e17 }[(k / 997) % 21];
        int which = rint_(11);
        if (which == 2) cmp_fmt("%.*f", rint_(rint_(10) ? 20 : 340), d);
        else cmp_fmt(fixed[which], d);
    }
    /* random specs for every conversion */
    for (long k = 0; k < n; k++) {
        int c = rint_(22);
        pcap = rint_(20) == 0 ? (size_t)rint_(12) : sizeof pb1;
        int star = rint_(4) != 0;
        int wv = rint_(40) - 10, pv = rint_(30) - 8;
        #define RUN(...) do { if (strstr(f, ".*") && strchr(f, '*') != strstr(f, ".*") + 1) cmp_fmt(f, wv, pv, __VA_ARGS__); \
                              else if (strstr(f, ".*")) cmp_fmt(f, pv, __VA_ARGS__); \
                              else if (strchr(f, '*')) cmp_fmt(f, wv, __VA_ARGS__); \
                              else cmp_fmt(f, __VA_ARGS__); } while (0)
        switch (c) {
        case 0: case 1: { static const char *L[] = { "", "hh", "h", "l", "ll", "j", "z", "t", "q", "L" };
                          int li = rint_(10); rand_spec(f, L[li], "di"[rint_(2)], star); int64_t v = rand_i64();
                          if (li >= 3) RUN((long long)v); else RUN((int)v); break; }
        case 2: case 3: { static const char *L[] = { "", "hh", "h", "l", "ll", "j", "z", "t" };
                          int li = rint_(8); rand_spec(f, L[li], "uoxXbB"[rint_(6)], star); int64_t v = rand_i64();
                          if (li >= 3) RUN((unsigned long long)v); else RUN((unsigned)v); break; }
        case 4: rand_spec(f, "", 'c', star); RUN(rint_(10) ? 32 + rint_(95) : rint_(256)); break;
        case 5: { static const char *strs[] = { "", "a", "hello", "hello world, this is a longer string", "tab\there", NULL };
                  rand_spec(f, "", 's', star); RUN(strs[rint_(6)]); break; }
        case 6: { rand_spec(f, "", 'p', star); void *pv2 = rint_(4) == 0 ? NULL : (void *)(uintptr_t)(rnd() >> rint_(64)); RUN(pv2); break; }
        case 7: case 8: case 9: case 10: case 11: case 12: case 13: case 14: {
            rand_spec(f, "", "eEfFgGgf"[c - 7], star); RUN(rand_double()); break; }
        case 15: case 16: rand_spec(f, "", "aA"[c - 15], star); RUN(rand_double()); break;
        case 17: { rand_spec(f, "L", "efgEFG"[rint_(6)], star); long double ld = (long double)rand_double(); RUN(ld); break; }
        case 18: { /* several directives and literal text in one format */
            rand_spec(f, "ll", 'd', 0); char a1[64]; strcpy(a1, f);
            rand_spec(f, "", "efg"[rint_(3)], 0); char a2[64]; strcpy(a2, f);
            rand_spec(f, "", 's', 0);
            snprintf(f2, sizeof f2, "x=%s|%s|%s%%end", a1, a2, f);
            cmp_fmt(f2, (long long)rand_i64(), rand_double(), "str"); break; }
        case 19: { static const char *unk[] = { "%k", "%5.3k", "%-#y", "%+05.2r", "%v", "%-8.0w", "abc%", "%'I-#08.3k", "%w32d",
                                                "%w64x", "%wf16u", "%wf8d", "%w8d", "%w16d", "%w7d", "%w", "%5-d", "%.3.4f", "%lld %w64d" };
                   int u = rint_(19);
                   if (u >= 8 && u <= 13) cmp_fmt(unk[u], rand_i64()); else cmp_fmt(unk[u], 1LL, 2LL); break; }
        case 20: { int nn = -1; long long nl = -1; cmp_fmt("abc%n def %lln!", &nn, &nl); break; }
        default: { /* runtime-style integer formats */
            static const char *rf[] = { "%lld", "%llx", "%llu", "%llo", "%02x", "%04d", "%02d", "%10lld", "%12lld", "%-5d", "%-4lld", "%zu", "%ld", "%lu", "%u", "%d" };
            int ri = rint_(16); int64_t v = rand_i64();
            if (ri < 5 || ri == 7 || ri == 8 || ri == 10 || ri == 11 || ri == 12 || ri == 13) cmp_fmt(rf[ri], (long long)v); else cmp_fmt(rf[ri], (int)v);
            break; }
        }
        #undef RUN
    }
    pcap = sizeof pb1;
    /* exhaustive-ish: every precision 0..40 for %e/%f/%g on hard rounding values */
    for (long k = 0; k < n / 50; k++) {
        double d = rand_double();
        for (int pr = 0; pr <= 40; pr++) { cmp_fmt("%.*e", pr, d); cmp_fmt("%.*g", pr, d); cmp_fmt("%#.*g", pr, d); cmp_fmt("%.*a", pr, d); }
        for (int pr = 0; pr <= 30; pr++) cmp_fmt("%.*f", pr, d);
    }
    /* exact decimal ties: k + 0.5 at every scale, and values with long exact expansions */
    for (int e = -30; e <= 30; e++)
        for (int m = 0; m < 50; m++) { double d = ldexp(2 * m + 1, e); for (int pr = 0; pr < 25; pr++) { cmp_fmt("%.*f", pr, d); cmp_fmt("%.*e", pr, d); cmp_fmt("%.*g", pr, d); } }
    fam_end();
}

/* ------------------------------------------------------------------ sscanf */
typedef struct { long long ll[4]; unsigned long long ull[4]; int i[4]; unsigned u[4]; short h; signed char hh; long l;
                 double d[3]; float f; char s1[600], s2[600]; void *p; int n1, n2; } scan_out;
static long scan_hist[7], scan_errno;
static void cmp_scan(const char *in, const char *fmt, int kind)
{
    scan_out a, b;
    memset(&a, 0x5a, sizeof a); memset(&b, 0x5a, sizeof b);
    int r1, r2, e1, e2;
    errno = 0;
#define ARGS(o) \
    (kind == 0 ? sscanf(in, fmt, &o.i[0], &o.i[1], &o.i[2], &o.i[3], &o.n1, &o.n2) : \
     kind == 1 ? sscanf(in, fmt, &o.u[0], &o.n1, &o.u[1], &o.n2, &o.u[2]) : \
     kind == 2 ? sscanf(in, fmt, &o.ll[0], &o.ull[1], &o.n1, &o.ll[2], &o.n2) : \
     kind == 3 ? sscanf(in, fmt, &o.d[0], &o.n1, &o.d[1], &o.f, &o.n2) : \
     kind == 4 ? sscanf(in, fmt, o.s1, &o.n1, o.s2, &o.i[0], &o.n2) : \
     kind == 5 ? sscanf(in, fmt, &o.h, &o.hh, &o.l, &o.p, &o.n1) : 0)
    r1 = ARGS(a); e1 = errno;
#undef ARGS
#define sscanf nnf_sscanf
#define ARGS(o) \
    (kind == 0 ? sscanf(in, fmt, &o.i[0], &o.i[1], &o.i[2], &o.i[3], &o.n1, &o.n2) : \
     kind == 1 ? sscanf(in, fmt, &o.u[0], &o.n1, &o.u[1], &o.n2, &o.u[2]) : \
     kind == 2 ? sscanf(in, fmt, &o.ll[0], &o.ull[1], &o.n1, &o.ll[2], &o.n2) : \
     kind == 3 ? sscanf(in, fmt, &o.d[0], &o.n1, &o.d[1], &o.f, &o.n2) : \
     kind == 4 ? sscanf(in, fmt, o.s1, &o.n1, o.s2, &o.i[0], &o.n2) : \
     kind == 5 ? sscanf(in, fmt, &o.h, &o.hh, &o.l, &o.p, &o.n1) : 0)
    errno = 0;
    r2 = ARGS(b); e2 = errno;
#undef ARGS
#undef sscanf
    fam_n++;
    scan_hist[r1 + 1 < 0 ? 0 : r1 + 1 > 6 ? 6 : r1 + 1]++;
    if (e1) scan_errno++;
    if (r1 != r2 || memcmp(&a, &b, sizeof a) || e1 != e2) {
        report("sscanf(\"%.200s\", \"%s\") kind=%d glibc=%d nova=%d errno %d/%d i=%d,%d,%d u=%u,%u ll=%lld/%lld n=%d/%d,%d/%d d=%a/%a f=%a/%a s1=%.40s/%.40s", in, fmt, kind, r1, r2, e1, e2,
               a.i[0], a.i[1], a.i[2], a.u[0], b.u[0], a.ll[0], b.ll[0], a.n1, b.n1, a.n2, b.n2, a.d[0], b.d[0], (double)a.f, (double)b.f, a.s1, b.s1);
    }
}

static void rand_scan_input(char *buf, const char *alpha)
{
    int n = rint_(rint_(5) ? 16 : 60);
    char *p = buf;
    for (int i = 0; i < n; i++) *p++ = alpha[rint_((int)strlen(alpha))];
    *p = 0;
}

static void test_sscanf(long n)
{
    char in[2000], fmt[200];
    fam_begin("sscanf");
    /* the runtime's own uses */
    for (int c1 = 0; c1 < 256; c1++) for (int c2 = 0; c2 < 256; c2 += (c2 < 128 ? 1 : 37)) {
        in[0] = (char)c1; in[1] = (char)c2; in[2] = 'z'; in[3] = 0;
        if (c1 == 0) { in[0] = 0; }
        cmp_scan(in, "%2x", 1);
    }
    static const char *dates[] = { "2024-01-15 10:30:45", "2024-01-15T10:30:45", "2024-1-5", "2024-01", "1999-12-31 23:59",
                                   "  2024 - 01 - 15", "-5-+3-0x10 1:2:3", "", " ", "abc", "2024-01-15T", "99999999999-1-1",
                                   "2024-01-15 10:30:45.123Z", "2024/01/15" };
    for (size_t i = 0; i < sizeof dates / sizeof *dates; i++) {
        cmp_scan(dates[i], "%d-%d-%d %d:%d:%d", 0);   
    }
    for (long k = 0; k < n; k++) {
        switch (rint_(9)) {
        case 0: rand_scan_input(in, "0123456789-:T +x"); cmp_scan(in, (const char *[]){ "%d-%d-%d %d", "%d-%d-%dT%d", "%d:%d", "%2d%2d%n", "%i %i%%%i" }[rint_(5)], 0); break;
        case 1: rand_scan_input(in, "0123456789abcdefABCDEFxXbB+- \t"); {
                static const char *F[] = { "%x%n%o%n%u", "%2x%n%2x%n%2x", "%i%n%i%n%i", "%5o%n%b%n%x", "%*x%n%3i%n%u", "%u %n%X%n%b", "%1x%n%1u%n%1o" };
                cmp_scan(in, F[rint_(7)], 1); } break;
        case 2: rand_scan_input(in, "0123456789-+ 0x9"); {
                static const char *F[] = { "%lld%llu%n%lld%n", "%lli %llx%n%lld%n", "%20lld%llu%n%3lld%n", "%llo%llb%n%llu%n" };
                if (rint_(3) == 0) snprintf(in, sizeof in, "%lld %llu %lld", (long long)rand_i64(), (unsigned long long)rnd(), (long long)rnd());
                if (rint_(5) == 0) snprintf(in, sizeof in, "%s%llu0 -%llu9", rint_(2) ? "-" : "", (unsigned long long)rnd(), (unsigned long long)rnd());
                cmp_scan(in, F[rint_(4)], 2); } break;
        case 3: {
                static const char *F[] = { "%lf%n%lf%f%n", "%le %n%lg%e%n", "%5lf%n%3lf%2f%n", "%la%n%lA%a%n", "%lf,%n%lf;%f%n" };
                switch (rint_(4)) {
                case 0: rand_scan_input(in, "0123456789.eE+-xXpPinfaINFAy ,;"); break;
                case 1: snprintf(in, sizeof in, "%.17g %.*e %g", rand_double(), rint_(20), rand_double(), rand_double()); break;
                case 2: snprintf(in, sizeof in, "%a %.3a,%f", rand_double(), rand_double(), rand_double()); break;
                default: { static const char *sp[] = { "nan inf infinity", "-nan(12) +INF iNfInItY", "1e+ 2e- 3", "0x 0x. 0x1p", "1.5e3x 2..3 .5",
                                                         "infinit 1 2", "nanx 1 2", ". e5 1", "1e400 1e-400 -0", "0x1.8p1 0X.8P-1 1e5", "+ - 1" };
                           strcpy(in, sp[rint_(11)]); }
                }
                cmp_scan(in, F[rint_(5)], 3); } break;
        case 4: rand_scan_input(in, "abc xyz]-^019\t"); {
                static const char *F[] = { "%s%n %s%d%n", "%3s%n%5c%d%n", "%[a-c]%n%[^ ]%d%n", "%[]a]%n%[-xy]%d%n", "%[^]x]%n%2[a-z0-9]%d%n",
                                           "%c%n%3c%d%n", "x%s%n %[0-9]%d%n", "%[z-a]%n%s%d%n", "%[^a-c-]%n%s%d%n", "%*s %s%n%s%d%n" };
                int fi = rint_(10);
                if (fi == 5 || fi == 1) { memset(&in[strlen(in)], 'q', 10); in[strlen(in) + 10] = 0; }
                cmp_scan(in, F[fi], 4); } break;
        case 5: rand_scan_input(in, "0123456789-+ ()nilNIL0x"); {
                static const char *F[] = { "%hd%hhd%ld%p%n", "%hu%hhu%lu%p%n", "%hx%hhx%lx%4p%n", "%hi %hhi %li %p%n", "%w16d%w8d%w64d%p%n", "%wf16d%wf8d%wf32d%p%n" };
                if (rint_(4) == 0) strcpy(in, (const char *[]){ "1 2 3 (nil)", "1 2 3 (NIL)", "1 2 3 0x1234", "1 2 3 (ni", "1 2 3 -(nil)", "70000 300 -1 ffffffffffffffff" }[rint_(6)]);
                cmp_scan(in, F[rint_(6)], 5); } break;
        case 6: { /* literals, %%, whitespace */
                rand_scan_input(in, "12%% a-:\t\n");
                static const char *F[] = { "%d%%%d", " %d %% %d", "%d -%d", "%d:%d%n", "a%d", " a %d", "%%%d", "%d %%", "%d%", "%d%k" };
                cmp_scan(in, F[rint_(10)], 0); } break;
        case 7: { /* integers near the 32/64-bit limits */
                int64_t v = rand_i64();
                snprintf(in, sizeof in, rint_(2) ? "%lld" : "%llu", (long long)v);
                if (rint_(3) == 0) strcat(in, "9");
                if (rint_(2)) cmp_scan(in, (const char *[]){ "%d", "%u", "%x", "%i", "%o" }[rint_(5)], 0);
                else cmp_scan(in, (const char *[]){ "%lld", "%lli", "%llx%n" }[rint_(3)], 2);
                break; }
        default: { /* random format over a random input */
                char *q = fmt; int nconv = 0;
                for (int i = 0; i < 1 + rint_(4); i++) {
                    if (rint_(3) == 0) *q++ = " :-%x"[rint_(5)];
                    if (nconv < 3) { q += sprintf(q, "%%%s%s%c", rint_(5) == 0 ? "*" : "", rint_(3) == 0 ? (char[]){ (char)('1' + rint_(9)), 0 } : "", "duxoi"[rint_(5)]); nconv++; }
                }
                *q = 0;
                rand_scan_input(in, "0123456789abx-+: %");
                cmp_scan(in, fmt, 0); }
        }
    }
    printf("INFO sscanf glibc return values: EOF=%ld 0=%ld 1=%ld 2=%ld 3=%ld 4=%ld 5+=%ld, nonzero errno=%ld\n",
           scan_hist[0], scan_hist[1], scan_hist[2], scan_hist[3], scan_hist[4], scan_hist[5], scan_hist[6], scan_errno);
    fam_end();
}

int main(int argc, char **argv)
{
    long n = argc > 1 ? atol(argv[1]) : 100000;
    if (argc > 2) rs ^= strtoull(argv[2], 0, 0) * 0x9E3779B97F4A7C15ULL;
    for (int i = 0; i < 10; i++) rnd();
    test_strtod(n);
    test_strtoint(n / 4);
    test_printf(n);
    test_printf_carry();
    test_sscanf(n / 2);
    printf("TOTAL bad=%ld\n", total_bad);
    return total_bad != 0;
}
