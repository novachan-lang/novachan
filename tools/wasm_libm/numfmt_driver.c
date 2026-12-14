/* Used by tools/check_wasm_runtime.py --numfmt-node. Computes an FNV-1a checksum per family of the
   number formatting and parsing functions (snprintf, strtod, strtof, strtoll, strtoull, atoi, atoll,
   atof, sscanf) over a deterministic input stream: output bytes, return values, end offsets, stored
   values and errno all go into the hash. Built three times from the same source:
     - for wasm32 (F(f) = f, linked against the real wasm runtime object, run under node);
     - natively with -DNATIVE -DNOVA (F(f) = nnf_f, nova_wasm_numfmt.c compiled for the host, which
       numfmt_test.c compares against glibc case by case);
     - natively with -DNATIVE alone (F(f) = f, the host glibc).
   wasm must equal the native NOVA build in every family (same code, different target: 32-bit
   pointers and size_t, binary128 long double). Families marked GLIBC_EQUAL in check_wasm_runtime.py
   must also equal glibc; the others can differ in rare cases (glibc's subnormal misrounding for
   strtod/strtof, long double precision for %Lg) and are reported only.
   Only types of the same width on both targets are used (no long, no %ld, no %p). */
#ifdef NATIVE
#define _GNU_SOURCE
#endif
#include <stdint.h>
#include <stddef.h>
#include <stdarg.h>
#ifdef NATIVE
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef NOVA
#define NOVA_NUMFMT_NAME(f) nnf_##f
#include "nova_wasm_numfmt.c"
#define F(f) nnf_##f
#else
#define F(f) f
#endif
#else
#define F(f) f
extern int errno;
int snprintf(char *, size_t, const char *, ...);
int sscanf(const char *, const char *, ...);
double strtod(const char *, char **);
float strtof(const char *, char **);
long long strtoll(const char *, char **, int);
unsigned long long strtoull(const char *, char **, int);
int atoi(const char *);
long long atoll(const char *);
double atof(const char *);
#endif

#define NFAM 12

static uint64_t st, h;
static uint64_t rnd(void) { st ^= st << 13; st ^= st >> 7; st ^= st << 17; return st; }
static int rn(int n) { return (int)(rnd() % (uint64_t)n); }
static double bits(uint64_t u) { union { uint64_t u; double d; } c; c.u = u; return c.d; }
static void hb(const void *p, size_t n) { const unsigned char *b = (const unsigned char *)p; while (n--) h = (h ^ *b++) * 1099511628211ULL; }
static void hu(uint64_t v) { hb(&v, sizeof v); }
static void hs(const char *s) { size_t n = 0; while (s[n]) n++; hu(n); hb(s, n); }
static void hd(double d) { union { uint64_t u; double d; } c; c.d = d; hu(c.u); }
static void hf(float f) { union { uint32_t u; float f; } c; c.f = f; hu(c.u); }

/* raw bit patterns, ordinary magnitudes, integers, subnormals */
static double gen(void)
{
    uint64_t r = rnd();
    switch (r & 3) {
    case 0: return bits(rnd());
    case 1: return bits((rnd() & 0x800fffffffffffffULL) | ((uint64_t)(1023 - 60 + rn(121)) << 52));
    case 2: return (double)(long long)(rnd() >> rn(64)) * ((r & 4) ? -1 : 1);
    default: return bits(rnd() >> (12 + rn(52)));
    }
}

static void digits(char *p, int n, const char *alpha, int na)
{
    int i;
    for (i = 0; i < n; i++) p[i] = alpha[rn(na)];
    p[n] = 0;
}

static void parse_d(const char *s)
{
    char *e;
    double d;
    errno = 0;
    d = F(strtod)(s, &e);
    hd(d); hu((uint64_t)(e - s)); hu((uint64_t)errno);
}

__attribute__((export_name("numfmt_checksum")))
uint64_t numfmt_checksum(int fid, int n)
{
    static const char *dspec[] = { "%.17g", "%.15g", "%g", "%e", "%f", "%a", "%A", "%E", "%G", "%#g", "%+.3e", "% .0f",
                                   "%-12.4g|", "%012.3f", "%10.1f", "%12.3f", "%14.3f", "%.1f", "%#.0e" };
    static const char *ispec[] = { "%lld", "%llu", "%llx", "%llX", "%llo", "%#llx", "%#llo", "%+lld", "% lld", "%-20lld|",
                                   "%020lld", "%.25lld", "%5.3lld", "%'lld", "%llb", "%#llB" };
    static const char *sp[] = { "inf", "-INFINITY", "nan", "-nan(0x1234)", "nan(", "1e400", "-1e-400", "4.9e-324", "2.4703282292062328e-324",
                                "0x1p-1075", "0x1.fffffffffffff8p1023", "1e", "1e+", ".e1", "0x", "0x.p1", "  +.5e-3x", "1_000", "",
                                "2.2250738585072011e-308", "2.2250738585072014e-308", "179769313486231580793728971405301e276" };
    char buf[1200], in[1200];
    int i;
    h = 1469598103934665603ULL;
    st = 0x9E3779B97F4A7C15ULL + (uint64_t)fid * 0x2545F4914F6CDD1DULL;
    for (i = 0; i < n; i++) {
        switch (fid) {
        case 0: { double x = gen(); hu((uint64_t)F(snprintf)(buf, sizeof buf, "%.17g", x)); hs(buf); break; }
        case 1: { double x = gen(); hu((uint64_t)F(snprintf)(buf, sizeof buf, "%.15g", x)); hs(buf); break; }
        case 2: { /* %.*f of moderate magnitudes (keeps the output within buf) */
            double x = bits((rnd() & 0x800fffffffffffffULL) | ((uint64_t)(1023 - 80 + rn(150)) << 52));
            int p = rn(30);
            hu((uint64_t)F(snprintf)(buf, sizeof buf, "%.*f", p, x)); hs(buf); break; }
        case 3: { /* other double specs, random precision via a second pass, small buffers */
            double x = gen();
            const char *f = dspec[rn((int)(sizeof dspec / sizeof *dspec))];
            int cap = rn(4) ? (int)sizeof buf : rn(12);
            int r;
            if (f[1] == '.' || f[2] == '.' || rn(2)) r = F(snprintf)(buf, (size_t)cap, f, x);
            else r = F(snprintf)(buf, (size_t)cap, "%.*e|%.*g|%#.*a", rn(25), x, rn(25), x, rn(16), x);
            hu((uint64_t)r); if (cap) hs(buf); break; }
        case 4: { /* integers: 64-bit and int, with flags/width/precision; %c %s %% too */
            long long v = (long long)(rnd() >> rn(64));
            int iv = (int)rnd(), r;
            if (rn(2)) v = -v;
            if (rn(8) == 0) v = rn(2) ? (long long)0x8000000000000000ULL : 0;
            r = F(snprintf)(buf, sizeof buf, ispec[rn((int)(sizeof ispec / sizeof *ispec))], v);
            hu((uint64_t)r); hs(buf);
            r = F(snprintf)(buf, sizeof buf, "%d|%02x|%u|%zu|%c|%5s|%-4.2s|%%|%hhd|%hu", iv, iv & 0xff, (unsigned)iv, (size_t)(unsigned)iv,
                            'A' + rn(26), "ab", "xyz", iv, iv);
            hu((uint64_t)r); hs(buf); break; }
        case 5: { /* strtod: printed doubles at every precision, random digit strings, specials */
            int k = rn(4);
            if (k == 0) F(snprintf)(in, sizeof in, "%.*e", rn(40), gen());
            else if (k == 1) F(snprintf)(in, sizeof in, "%.*g", 1 + rn(20), gen());
            else if (k == 2) { int len = 1 + rn(rn(8) ? 25 : 400); digits(in, len, "0123456789", 10);
                               in[rn(len + 1)] = '.'; F(snprintf)(in + len + 1, 40, "e%d", rn(700) - 350); }
            else { const char *s = sp[rn((int)(sizeof sp / sizeof *sp))]; int j = 0; while ((in[j] = s[j])) j++; }
            parse_d(in); break; }
        case 6: { /* strtod: hex floats and junk */
            int len = 1 + rn(24);
            in[0] = '0'; in[1] = "xX"[rn(2)];
            digits(in + 2, len, "0123456789abcdefABCDEF.", 23);
            F(snprintf)(in + 2 + len, 40, "%c%d", "pPq"[rn(3)], rn(2300) - 1150);
            parse_d(in); break; }
        case 7: { /* strtof */
            char *e;
            float f;
            if (rn(2)) F(snprintf)(in, sizeof in, "%.*g", 1 + rn(12), gen() * 1e-280);
            else F(snprintf)(in, sizeof in, "%.*e", rn(12), bits((rnd() & 0x800fffffffffffffULL) | ((uint64_t)(1023 - 160 + rn(300)) << 52)));
            errno = 0;
            f = F(strtof)(in, &e);
            hf(f); hu((uint64_t)(e - in)); hu((uint64_t)errno); break; }
        case 8: { /* strtoll/strtoull */
            static const int bases[] = { 0, 2, 8, 10, 16, 36, 1, 37 };
            int b = bases[rn(8)], len = rn(30);
            char *e;
            const char *pre[] = { "", "-", "+", " \t-", "0x", "-0X", "0b", "0", "  " };
            int pl = 0;
            const char *pp = pre[rn(9)];
            while ((in[pl] = pp[pl])) pl++;
            digits(in + pl, len, "0123456789abcdefxzABZ", rn(3) ? 10 : 21);
            if (rn(6) == 0) F(snprintf)(in, sizeof in, rn(2) ? "%lld" : "%llu9", (long long)rnd());
            errno = 0;
            if (rn(2)) hu((uint64_t)F(strtoll)(in, &e, b)); else hu(F(strtoull)(in, &e, b));
            hu((uint64_t)(e - in)); hu((uint64_t)errno); break; }
        case 9: { /* atoi/atoll/atof */
            if (rn(2)) F(snprintf)(in, sizeof in, " %lld", (long long)rnd() >> rn(64));
            else F(snprintf)(in, sizeof in, "%+.9e", gen());
            if (rn(3) == 0) F(snprintf)(in, sizeof in, "%.12g", gen());
            hu((uint64_t)(long long)F(atoi)(in)); hu((uint64_t)F(atoll)(in)); hd(F(atof)(in)); break; }
        case 10: { /* sscanf: the runtime's formats and number conversions */
            int a[16] = { 0 }, r, nn = -1;   /* %s / %[ below may store up to 30 bytes into a */
            unsigned u = 0;
            long long ll = 0;
            double d = 0;
            float f = 0;
            char s1[64] = { 0 };
            switch (rn(5)) {
            case 0: in[0] = "0123456789abcdefAFg%"[rn(20)]; in[1] = "0123456789abcdefAFxz"[rn(20)]; in[2] = 0;
                    errno = 0; r = F(sscanf)(in, "%2x", &u); hu((uint64_t)r); hu(u); break;
            case 1: F(snprintf)(in, sizeof in, "%d-%02d-%02d%c%d:%d:%d", rn(3000), rn(14), rn(33), " Tx"[rn(3)], rn(25), rn(61), rn(61));
                    if (rn(4) == 0) in[rn(19)] = 0;
                    errno = 0;
                    r = F(sscanf)(in, rn(2) ? "%d-%d-%d %d:%d:%d" : "%d-%d-%dT%d:%d:%d", &a[0], &a[1], &a[2], &a[3], &a[4], &a[5]);
                    hu((uint64_t)r); hb(a, sizeof a); break;
            case 2: F(snprintf)(in, sizeof in, "%lld %.*g %s", (long long)rnd() >> rn(64), rn(20), gen(), rn(2) ? "0x1p3" : "1e999");
                    errno = 0;
                    r = F(sscanf)(in, "%lli%lf %f%n", &ll, &d, &f, &nn);
                    hu((uint64_t)r); hu((uint64_t)ll); hd(d); hf(f); hu((uint64_t)nn); break;
            case 3: digits(in, rn(30), "0123456789abx-+ :%]", 19);
                    errno = 0;
                    r = F(sscanf)(in, (const char *[]){ "%i %x%n", "%3d%2u%n", "%[0-9a-]%n", "%s %d%n", "%*d %% %o%n" }[rn(5)], &a[0], &a[1], &nn);
                    hu((uint64_t)r); hb(a, sizeof a); hu((uint64_t)nn); break;
            default: F(snprintf)(in, sizeof in, "%llu%c%s", (unsigned long long)rnd(), "09 "[rn(3)], rn(2) ? "77777777777777777777" : "x");
                    errno = 0;
                    r = F(sscanf)(in, "%llu%9s", (unsigned long long *)&ll, s1);
                    hu((uint64_t)r); hu((uint64_t)ll); hs(s1); break;
            }
            hu((uint64_t)errno); break; }
        default: { /* long double: sscanf %Lf stores binary128 on wasm, then snprintf %Lg/%Le read it */
            long double ld = 0;
            int r;
            F(snprintf)(in, sizeof in, "%.17g", gen());
            r = F(sscanf)(in, "%Lf", &ld);
            hu((uint64_t)r);
            r = F(snprintf)(buf, sizeof buf, "%.17Lg|%Le|%La", ld, ld, ld);
            hu((uint64_t)r); hs(buf); break; }
        }
    }
    return h;
}

#ifdef NATIVE
#ifndef CHECKSUM_N
#define CHECKSUM_N 20000
#endif
int main(void) { int f; for (f = 0; f < NFAM; f++) printf("%d %llu\n", f, (unsigned long long)numfmt_checksum(f, CHECKSUM_N)); return 0; }
#endif
