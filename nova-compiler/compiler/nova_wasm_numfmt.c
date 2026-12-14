/* nova_wasm_numfmt.c -- number <-> text conversion for the freestanding WASM runtime (roadmap 1.7).

   WHY THIS FILE EXISTS. nova_runtime_wasm.c is a libc shim without a sysroot. Its first strtod had
   no exponent support and was not correctly rounded, and its vsnprintf printed every %f/%g/%e as
   "integer part . 6 truncated digits", so on wasm str(0.1) or float("1e300") gave a silently WRONG
   answer (the runtime prints floats with "%.15g"/"%.17g"/"%.*f" and parses them with strtod/atof).
   strtoll/strtol ignored overflow (and strtoll ignored the base), and sscanf was a stub returning 0,
   which made hex/URL decoding ("%2x") fail on wasm.

   WHAT IS HERE. Included ONLY by nova_runtime_wasm.c (native builds never compile it; they use glibc).
   The definitions replace the shim's earlier ones with the same names and signatures:
     strtod strtof atof   strtol strtoll strtoul strtoull atoi atol atoll
     vsnprintf snprintf vsprintf sprintf   vsscanf sscanf
   The TARGET is the behaviour of glibc as the NATIVE runtime sees it (glibc 2.39, compiled with
   _GNU_SOURCE, i.e. the C23 __isoc23_* entry points), so wasm prints and parses exactly what native
   does. tools/check_wasm_runtime.py --numfmt-test compiles this same file natively with prefixed
   names (NOVA_NUMFMT_NAME) and compares it with glibc on millions of inputs; --node runs it as wasm.
     - strtod/strtof: musl 1.2.4's __floatscan (src/internal/floatscan.c), transcribed for a target
       where the working type is double (musl's own LDBL_MANT_DIG == 53 configuration, as on arm32):
       exact base-1e9 big-number scaling, correctly rounded for every input length and exponent,
       subnormals, hex floats, inf/infinity/nan. Changes from musl, each marked "NOVA":
         * glibc's errno: ERANGE on overflow to +-inf and when the result is tiny (|r| < DBL_MIN
           after rounding, or 0) and inexact; no EINVAL when nothing was converted;
         * glibc's NaN: "-nan" is negative and "nan(n-char-seq)" puts strtoull(seq, 0) into the
           payload when the whole sequence is a number;
         * reading from a string instead of a FILE.
     - %e %f %g %E %F %G: musl 1.2.4's fmt_fp (src/stdio/vfprintf.c) for double: exact big-number
       digit generation, round-half-even on the exact binary value -- the same digits as glibc for
       every precision. %a/%A follow glibc's printf_fphex layout (leading 0 for subnormals, rounding
       that may give a leading 2), not musl's.
     - integer conversions, %s %c %p %n %%, flags "-+ #0'", width/precision incl. '*', length
       modifiers hh h l ll q j z t L: glibc's output, including "(nil)" for a NULL %p and "(null)"
       for a NULL %s (empty when the precision is < 6). Positional arguments (%1$d) and %m are not
       supported (the runtime uses neither); an unknown conversion is printed literally, as glibc
       does. %Lf etc. read a long double and print its value rounded to double.
     - strto(u)l(l): glibc semantics, including C23 "0b" prefixes for base 0 and 2, the "0x"-with-
       no-hex-digit rule (value 0, end at the 'x'), saturation with ERANGE, and unsigned negation.
       atoi is (int)strtoll(s, 0, 10), which equals glibc's (int)strtol on LP64 hosts; atol is
       strtol (32-bit long on wasm32).
     - vsscanf: whitespace, literals, %% and the conversions d i u o x X b(none) n c s [ p f e g a
       E G A with '*', widths and length modifiers, glibc's integer semantics (an int conversion is
       parsed as a 64-bit number and truncated, as LP64 glibc does).

   LICENSE. The strtod and %e/%f/%g code is derived from musl libc 1.2.4 (https://musl.libc.org):

     Copyright (c) 2005-2020 Rich Felker, et al.

     Permission is hereby granted, free of charge, to any person obtaining a copy of this software
     and associated documentation files (the "Software"), to deal in the Software without
     restriction, including without limitation the rights to use, copy, modify, merge, publish,
     distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
     Software is furnished to do so, subject to the following conditions:

     The above copyright notice and this permission notice shall be included in all copies or
     substantial portions of the Software.

     THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING
     BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
     NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
     DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
     OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

   The glibc-compatible parts (integer parsing, %a, %p, NaN payloads, sscanf, the printf driver)
   are written here from the documented glibc behaviour and checked against it; no glibc code is
   copied. Everything is plain double/integer arithmetic: no long double operation (on wasm32 that
   would be a soft-float import) and no libm call. Requires FLT_EVAL_METHOD == 0 (wasm32, x86-64
   SSE2) and the default rounding mode; do not build it with -ffast-math. */

#include <stdint.h>   /* compiler-provided headers, usable freestanding */
#include <stddef.h>
#include <stdarg.h>

#ifndef NOVA_NUMFMT_NAME
#define NOVA_NUMFMT_NAME(f) f
#endif
#ifndef ERANGE
#define ERANGE 34
#endif
#ifndef EINVAL
#define EINVAL 22
#endif
#ifndef EOVERFLOW
#define EOVERFLOW 75
#endif

#define _NNF_INT_MAX   2147483647
#define _NNF_LLONG_MAX 9223372036854775807LL
#define _NNF_LLONG_MIN (-_NNF_LLONG_MAX - 1)
#define _NNF_ULLONG_MAX 18446744073709551615ULL
#define _NNF_LONG_MAX  ((long)(~0UL >> 1))

static int _nnf_isspace(int c) { return c == ' ' || (unsigned)c - '\t' < 5; }
static int _nnf_isdigit(int c) { return (unsigned)c - '0' < 10; }

static uint64_t _nnf_bits(double x) { union { double d; uint64_t u; } v; v.d = x; return v.u; }
static double _nnf_from_bits(uint64_t u) { union { double d; uint64_t u; } v; v.u = u; return v.d; }

/* musl src/math/scalbn.c (exact; pre-scales to avoid double rounding of subnormal results) */
static double _nnf_scalbn(double x, int n)
{
    double y = x;
    if (n > 1023) {
        y *= 0x1p1023; n -= 1023;
        if (n > 1023) { y *= 0x1p1023; n -= 1023; if (n > 1023) n = 1023; }
    } else if (n < -1022) {
        y *= 0x1p-1022 * 0x1p53; n += 1022 - 53;
        if (n < -1022) { y *= 0x1p-1022 * 0x1p53; n += 1022 - 53; if (n < -1022) n = -1022; }
    }
    return y * _nnf_from_bits((uint64_t)(0x3ff + n) << 52);
}

/* fmod(x, 2^k) for an integer-valued |x| < 2^54 and 0 <= k <= 53: exact (division and multiplication
   by a power of two, an exact trunc, and an exact subtraction). The only fmodl uses in floatscan. */
static double _nnf_fmod_pow2(double x, double p2) { return x - __builtin_trunc(x / p2) * p2; }

/* ================================ integer parsing (glibc) ================================ */

static int _nnf_digval(int c)
{
    if ((unsigned)c - '0' < 10) return c - '0';
    c |= 32;
    if ((unsigned)c - 'a' < 26) return c - 'a' + 10;
    return 99;
}

/* Core of strtol/strtoll/strtoul/strtoull. maxpos = largest positive result (LONG_MAX, ULONG_MAX, ...);
   for a signed type a negative result may reach -(maxpos+1). Returns the result as unsigned bits. */
static unsigned long long _nnf_strtoint(const char *nptr, char **endp, int base,
                                        unsigned long long maxpos, int is_signed)
{
    const unsigned char *s = (const unsigned char *)nptr, *save;
    int neg = 0, ovf = 0, any = 0;
    unsigned long long u = 0, lim;
    if (base < 0 || base == 1 || base > 36) { errno = EINVAL; return 0; }
    while (_nnf_isspace(*s)) s++;
    if (*s == '-') { neg = 1; s++; } else if (*s == '+') s++;
    if (*s == '0') {
        if ((base == 0 || base == 16) && (s[1] | 32) == 'x') { s += 2; base = 16; }
        else if ((base == 0 || base == 2) && (s[1] | 32) == 'b') { s += 2; base = 2; }  /* C23 */
        else if (base == 0) base = 8;
    } else if (base == 0) base = 10;
    save = s;
    lim = (is_signed && neg) ? maxpos + 1 : maxpos;
    for (;; s++) {
        int d = _nnf_digval(*s);
        if (d >= base) break;
        any = 1;
        if (ovf) continue;
        if (u > (lim - (unsigned)d) / (unsigned)base) ovf = 1;
        else u = u * (unsigned)base + (unsigned)d;
    }
    if (!any) {
        if (endp) {
            if (save - (const unsigned char *)nptr >= 2 && ((save[-1] | 32) == 'x' || (save[-1] | 32) == 'b')
                && save[-2] == '0')
                *endp = (char *)&save[-1];
            else
                *endp = (char *)nptr;
        }
        return 0;
    }
    if (endp) *endp = (char *)s;
    if (ovf) {
        errno = ERANGE;
        if (!is_signed) return maxpos;
        return neg ? (unsigned long long)0 - (maxpos + 1) : maxpos;
    }
    return neg ? (unsigned long long)0 - u : u;
}

long long NOVA_NUMFMT_NAME(strtoll)(const char *s, char **end, int base)
{ return (long long)_nnf_strtoint(s, end, base, (unsigned long long)_NNF_LLONG_MAX, 1); }
unsigned long long NOVA_NUMFMT_NAME(strtoull)(const char *s, char **end, int base)
{ return _nnf_strtoint(s, end, base, _NNF_ULLONG_MAX, 0); }
long NOVA_NUMFMT_NAME(strtol)(const char *s, char **end, int base)
{ return (long)_nnf_strtoint(s, end, base, (unsigned long long)_NNF_LONG_MAX, 1); }
unsigned long NOVA_NUMFMT_NAME(strtoul)(const char *s, char **end, int base)
{
    /* glibc strtoul: a negated value wraps modulo ULONG_MAX+1 */
    unsigned long long r = _nnf_strtoint(s, end, base, (unsigned long long)(~0UL), 0);
    return (unsigned long)r;
}
int NOVA_NUMFMT_NAME(atoi)(const char *s) { return (int)_nnf_strtoint(s, (char **)0, 10, (unsigned long long)_NNF_LLONG_MAX, 1); }
long NOVA_NUMFMT_NAME(atol)(const char *s) { return (long)_nnf_strtoint(s, (char **)0, 10, (unsigned long long)_NNF_LONG_MAX, 1); }
long long NOVA_NUMFMT_NAME(atoll)(const char *s) { return (long long)_nnf_strtoint(s, (char **)0, 10, (unsigned long long)_NNF_LLONG_MAX, 1); }

/* ============================= strtod: musl floatscan for double ============================= */

/* A string reader standing in for musl's shgetc/shunget. Reading at the terminating NUL returns 0
   and still advances (so an unget restores the position), but never reads past the NUL. */
typedef struct { const char *p; const char *nul; int fail; } _nnf_rd;
static int _nnf_get(_nnf_rd *r)
{
    int c;
    if (r->nul && r->p >= r->nul) { r->p++; return 0; }
    c = (unsigned char)*r->p;
    if (!c) r->nul = r->p;
    r->p++;
    return c;
}
#define _nnf_unget(r) ((r)->p--)

/* LDBL_MANT_DIG == 53 configuration of floatscan.c */
#define _NNF_B1B_DIG 2
#define _NNF_B1B_MAX 9007199, 254740991
#define _NNF_KMAX 128
#define _NNF_MASK (_NNF_KMAX - 1)
#define _NNF_MANT 53
#define _NNF_DBL_MAX 0x1.fffffffffffffp1023
#define _NNF_DBL_MIN 0x1p-1022
#define _NNF_EPS 0x1p-52

static long long _nnf_scanexp(_nnf_rd *f, int pok)
{
    int c, x, neg = 0;
    long long y;
    c = _nnf_get(f);
    if (c == '+' || c == '-') {
        neg = (c == '-');
        c = _nnf_get(f);
        if ((unsigned)c - '0' >= 10U && pok) _nnf_unget(f);
    }
    if ((unsigned)c - '0' >= 10U) { _nnf_unget(f); return _NNF_LLONG_MIN; }
    for (x = 0; (unsigned)c - '0' < 10U && x < _NNF_INT_MAX / 10; c = _nnf_get(f)) x = 10 * x + c - '0';
    for (y = x; (unsigned)c - '0' < 10U && y < _NNF_LLONG_MAX / 100; c = _nnf_get(f)) y = 10 * y + c - '0';
    for (; (unsigned)c - '0' < 10U; c = _nnf_get(f));
    _nnf_unget(f);
    return neg ? -y : y;
}

/* NOVA: *inexact is set when the returned value differs from the decimal input and *tiny when the
   input is below the smallest normal number even after rounding to the full precision (glibc's
   "tininess after rounding", x86-64); together they give glibc's underflow ERANGE. musl's own errno
   updates are left out. */
static double _nnf_decfloat(_nnf_rd *f, int c, int bits, int emin, int sign, int pok, int *inexact, int *tiny)
{
    uint32_t x[_NNF_KMAX];
    static const uint32_t th[] = { _NNF_B1B_MAX };
    int i, j, k, a, z;
    long long lrp = 0, dc = 0;
    long long e10 = 0;
    int lnz = 0;
    int gotdig = 0, gotrad = 0;
    int rp;
    int e2;
    int emax = -emin - bits + 3;
    int denormal = 0;
    double y;
    double frac = 0;
    double bias = 0;
    static const int p10s[] = { 10, 100, 1000, 10000, 100000, 1000000, 10000000, 100000000 };

    j = 0;
    k = 0;

    /* Don't let leading zeros consume buffer space */
    for (; c == '0'; c = _nnf_get(f)) gotdig = 1;
    if (c == '.') {
        gotrad = 1;
        for (c = _nnf_get(f); c == '0'; c = _nnf_get(f)) gotdig = 1, lrp--;
    }

    x[0] = 0;
    for (; (unsigned)c - '0' < 10U || c == '.'; c = _nnf_get(f)) {
        if (c == '.') {
            if (gotrad) break;
            gotrad = 1;
            lrp = dc;
        } else if (k < _NNF_KMAX - 3) {
            dc++;
            if (c != '0') lnz = dc;
            if (j) x[k] = x[k] * 10 + c - '0';
            else x[k] = c - '0';
            if (++j == 9) { k++; j = 0; }
            gotdig = 1;
        } else {
            dc++;
            if (c != '0') {
                lnz = (_NNF_KMAX - 4) * 9;
                x[_NNF_KMAX - 4] |= 1;
            }
        }
    }
    if (!gotrad) lrp = dc;

    if (gotdig && (c | 32) == 'e') {
        e10 = _nnf_scanexp(f, pok);
        if (e10 == _NNF_LLONG_MIN) {
            if (pok) _nnf_unget(f);
            else { f->fail = 1; return 0; }
            e10 = 0;
        }
        lrp += e10;
    } else if (c >= 0) {
        _nnf_unget(f);
    }
    if (!gotdig) { f->fail = 1; return 0; }   /* NOVA: glibc sets no EINVAL */

    /* Handle zero specially to avoid nasty special cases later */
    if (!x[0]) return sign * 0.0;

    /* Optimize small integers (w/no exponent) and over/under-flow */
    if (lrp == dc && dc < 10 && (bits > 30 || x[0] >> bits == 0))
        return sign * (double)x[0];
    if (lrp > -emin / 2) {
        *inexact = 1;
        return sign * _NNF_DBL_MAX * _NNF_DBL_MAX;
    }
    if (lrp < emin - 2 * _NNF_MANT) {
        *inexact = 1;
        *tiny = 1;
        return sign * _NNF_DBL_MIN * _NNF_DBL_MIN;
    }

    /* Align incomplete final B1B digit */
    if (j) {
        for (; j < 9; j++) x[k] *= 10;
        k++;
        j = 0;
    }

    a = 0;
    z = k;
    e2 = 0;
    rp = lrp;

    /* Optimize small to mid-size integers (even in exp. notation) */
    if (lnz < 9 && lnz <= rp && rp < 18) {
        if (rp == 9) return sign * (double)x[0];
        if (rp < 9) return sign * (double)x[0] / p10s[8 - rp];
        int bitlim = bits - 3 * (int)(rp - 9);
        if (bitlim > 30 || x[0] >> bitlim == 0)
            return sign * (double)x[0] * p10s[rp - 10];
    }

    /* Drop trailing zeros */
    for (; !x[z - 1]; z--);

    /* Align radix point to B1B digit boundary */
    if (rp % 9) {
        int rpm9 = rp >= 0 ? rp % 9 : rp % 9 + 9;
        int p10 = p10s[8 - rpm9];
        uint32_t carry = 0;
        for (k = a; k != z; k++) {
            uint32_t tmp = x[k] % p10;
            x[k] = x[k] / p10 + carry;
            carry = 1000000000 / p10 * tmp;
            if (k == a && !x[k]) {
                a = ((a + 1) & _NNF_MASK);
                rp -= 9;
            }
        }
        if (carry) x[z++] = carry;
        rp += 9 - rpm9;
    }

    /* Upscale until desired number of bits are left of radix point */
    while (rp < 9 * _NNF_B1B_DIG || (rp == 9 * _NNF_B1B_DIG && x[a] < th[0])) {
        uint32_t carry = 0;
        e2 -= 29;
        for (k = ((z - 1) & _NNF_MASK); ; k = ((k - 1) & _NNF_MASK)) {
            uint64_t tmp = ((uint64_t)x[k] << 29) + carry;
            if (tmp > 1000000000) {
                carry = (uint32_t)(tmp / 1000000000);
                x[k] = (uint32_t)(tmp % 1000000000);
            } else {
                carry = 0;
                x[k] = (uint32_t)tmp;
            }
            if (k == ((z - 1) & _NNF_MASK) && k != a && !x[k]) z = k;
            if (k == a) break;
        }
        if (carry) {
            rp += 9;
            a = ((a - 1) & _NNF_MASK);
            if (a == z) {
                z = ((z - 1) & _NNF_MASK);
                x[(z - 1) & _NNF_MASK] |= x[z];
            }
            x[a] = carry;
        }
    }

    /* Downscale until exactly number of bits are left of radix point */
    for (;;) {
        uint32_t carry = 0;
        int sh = 1;
        for (i = 0; i < _NNF_B1B_DIG; i++) {
            k = ((a + i) & _NNF_MASK);
            if (k == z || x[k] < th[i]) {
                i = _NNF_B1B_DIG;
                break;
            }
            if (x[(a + i) & _NNF_MASK] > th[i]) break;
        }
        if (i == _NNF_B1B_DIG && rp == 9 * _NNF_B1B_DIG) break;
        /* FIXME: find a way to compute optimal sh */
        if (rp > 9 + 9 * _NNF_B1B_DIG) sh = 9;
        e2 += sh;
        for (k = a; k != z; k = ((k + 1) & _NNF_MASK)) {
            uint32_t tmp = x[k] & ((1u << sh) - 1);
            x[k] = (x[k] >> sh) + carry;
            carry = (1000000000u >> sh) * tmp;
            if (k == a && !x[k]) {
                a = ((a + 1) & _NNF_MASK);
                i--;
                rp -= 9;
            }
        }
        if (carry) {
            if (((z + 1) & _NNF_MASK) != a) {
                x[z] = carry;
                z = ((z + 1) & _NNF_MASK);
            } else x[(z - 1) & _NNF_MASK] |= 1;
        }
    }

    /* Assemble desired bits into floating point variable */
    for (y = i = 0; i < _NNF_B1B_DIG; i++) {
        if (((a + i) & _NNF_MASK) == z) x[(z = ((z + 1) & _NNF_MASK)) - 1] = 0;
        y = 1000000000.0 * y + x[(a + i) & _NNF_MASK];
    }

    /* NOVA: tininess. Here 2^52 <= y < 2^53 and the value is (y + tail) * 2^e2 with 0 <= tail < 1.
       It is tiny unless it reaches the smallest normal 2^(emin+bits-1) after rounding to `bits` bits,
       i.e. unless e2 > emin+bits-54, or e2 == emin+bits-54 and y + tail >= 2^53 - 2^(52-bits). */
    {
        int e2c = emin + bits - 54;
        if (e2 < e2c) *tiny = 1;
        else if (e2 == e2c) {
            if (bits >= _NNF_MANT) {
                int half = ((a + i) & _NNF_MASK) != z && x[(a + i) & _NNF_MASK] >= 500000000;
                *tiny = !(y == 0x1p53 - 1 && half);
            } else *tiny = !(y >= 0x1p53 - _nnf_scalbn(1, 52 - bits));
        }
    }

    y *= sign;

    /* Limit precision for denormal results */
    if (bits > _NNF_MANT + e2 - emin) {
        bits = _NNF_MANT + e2 - emin;
        if (bits < 0) bits = 0;
        denormal = 1;
    }

    /* Calculate bias term to force rounding, move out lower bits */
    if (bits < _NNF_MANT) {
        bias = __builtin_copysign(_nnf_scalbn(1, 2 * _NNF_MANT - bits - 1), y);
        frac = _nnf_fmod_pow2(y, _nnf_scalbn(1, _NNF_MANT - bits));
        y -= frac;
        y += bias;
    }

    /* Process tail of decimal input so it can affect rounding */
    if (((a + i) & _NNF_MASK) != z) {
        uint32_t t = x[(a + i) & _NNF_MASK];
        if (t < 500000000 && (t || ((a + i + 1) & _NNF_MASK) != z))
            frac += 0.25 * sign;
        else if (t > 500000000)
            frac += 0.75 * sign;
        else if (t == 500000000) {
            if (((a + i + 1) & _NNF_MASK) == z)
                frac += 0.5 * sign;
            else
                frac += 0.75 * sign;
        }
        if (_NNF_MANT - bits >= 2 && frac == __builtin_trunc(frac))   /* !fmodl(frac, 1) */
            frac++;
    }
    if (frac != 0) *inexact = 1;   /* NOVA: frac holds every dropped bit and the decimal tail */

    y += frac;
    y -= bias;

    if (((e2 + _NNF_MANT) & _NNF_INT_MAX) > emax - 5) {
        if (__builtin_fabs(y) >= 2 / _NNF_EPS) {
            if (denormal && bits == _NNF_MANT + e2 - emin)
                denormal = 0;
            y *= 0.5;
            e2++;
        }
    }

    return _nnf_scalbn(y, e2);
}

/* NOVA: hex floats are NOT musl's hexfloat (which keeps 14 hex digits and treats any further
   nonzero digit as exactly half an ulp, so "0x1.00000000000011p0" rounded up). Hex is binary, so
   this is exact: the first 16 significant digits go into a 64-bit integer, the rest into a sticky
   bit, and one round-to-nearest-even step at the target precision (fewer bits for a subnormal
   result) gives the value. The digit/radix/exponent scanning and the end-pointer rules are musl's.
   Returns |value|; *inexact and *tiny as in decfloat. */
static double _nnf_hexfloat(_nnf_rd *f, int bits, int emin_n, int emax, int *inexact, int *tiny)
{
    uint64_t m = 0, kept, half, rest;
    int nm = 0, sticky = 0, gotrad = 0, gotdig = 0, lz, keep, drop;
    long long ip = 0, e2, E;
    int c = _nnf_get(f);

    /* Skip leading zeros */
    for (; c == '0'; c = _nnf_get(f)) gotdig = 1;
    if (c == '.') {
        gotrad = 1;
        /* Count zeros after the radix point before significand */
        for (c = _nnf_get(f); c == '0'; c = _nnf_get(f)) { gotdig = 1; ip--; }
    }
    for (;; c = _nnf_get(f)) {
        int d;
        if (c == '.') {
            if (gotrad) break;
            gotrad = 1;
            continue;
        }
        d = _nnf_digval(c);
        if (d >= 16) break;
        gotdig = 1;
        if (nm < 16) { m = m * 16 + (unsigned)d; nm++; }
        else if (d) sticky = 1;
        if (!gotrad) ip++;
    }
    if (!gotdig) {
        _nnf_unget(f);
        _nnf_unget(f);
        if (gotrad) _nnf_unget(f);
        return 0;
    }
    e2 = 0;
    if ((c | 32) == 'p') {
        e2 = _nnf_scanexp(f, 1);
        if (e2 == _NNF_LLONG_MIN) { _nnf_unget(f); e2 = 0; }
    } else {
        _nnf_unget(f);
    }
    if (!m) return 0;

    /* value = m * 16^(ip - nm) * 2^e2; normalize m to [2^63, 2^64), E = exponent of its top bit */
    lz = __builtin_clzll(m);
    m <<= lz;
    E = e2 + 4 * (ip - nm) + 63 - lz;
    if (E > emax) { *inexact = 1; return __builtin_inf(); }
    if (E < emin_n - bits - 1) { *inexact = 1; *tiny = 1; return 0; }

    /* tininess after rounding to `bits` bits with an unbounded exponent */
    if (E < emin_n - 1) *tiny = 1;
    else if (E == emin_n - 1) {
        uint64_t k = m >> (64 - bits);
        int h = (int)((m >> (63 - bits)) & 1);
        int r = (m & ((1ull << (63 - bits)) - 1)) != 0 || sticky;
        if (h && (r || (k & 1))) k++;
        *tiny = !(k >> bits);
    }

    keep = E >= emin_n ? bits : bits - (int)(emin_n - E);   /* -1 .. bits */
    drop = 64 - keep;                                         /* 11 .. 65 */
    if (drop >= 65) { kept = 0; half = 0; rest = 1; }
    else if (drop == 64) { kept = 0; half = m >> 63; rest = (m << 1) != 0 || sticky; }
    else {
        kept = m >> drop;
        half = (m >> (drop - 1)) & 1;
        rest = (m & ((1ull << (drop - 1)) - 1)) != 0 || sticky;
    }
    if (half || rest) *inexact = 1;
    if (half && (rest || (kept & 1))) kept++;
    /* exact: kept < 2^54 lies on the target grid; a carry out of the top or into the normal range
       is just the next binade, and a result beyond the largest finite value becomes inf */
    return _nnf_scalbn((double)kept, (int)(E - keep + 1));
}

/* glibc strtod_nan: the n-char-sequence becomes the payload when it is wholly a strtoull(.., 0) number
   (and an over-long number sets errno to ERANGE, as in glibc). Returns the payload bits:
   the low 51 bits for double, the low 22 for float. */
static uint64_t _nnf_nan_payload(const char *seq, const char *seq_end, uint64_t mask)
{
    char *e;
    unsigned long long mant = _nnf_strtoint(seq, &e, 0, _NNF_ULLONG_MAX, 0);
    return e == seq_end ? (mant & mask) : 0;
}

/* prec 0 = float, 1 = double. Returns the value and sets *endp like strtod. A float NaN is
   returned through *fnan (bits), since a NaN payload may not survive a double->float conversion. */
static double _nnf_floatscan(const char *s, char **endp, int prec, uint32_t *fnan)
{
    _nnf_rd rd = { s, 0, 0 };
    _nnf_rd *f = &rd;
    int sign = 1, bits, emin, c, inexact = 0, tiny = 0;
    size_t i;
    double y;

    if (prec == 0) { bits = 24; emin = -125 - bits; }
    else { bits = 53; emin = -1021 - bits; }

    while (_nnf_isspace((c = _nnf_get(f))));

    if (c == '+' || c == '-') {
        sign -= 2 * (c == '-');
        c = _nnf_get(f);
    }

    for (i = 0; i < 8 && (c | 32) == "infinity"[i]; i++)
        if (i < 7) c = _nnf_get(f);
    if (i == 3 || i == 8 || i > 3) {
        if (i != 8) {
            _nnf_unget(f);
            for (; i > 3; i--) _nnf_unget(f);
        }
        if (endp) *endp = (char *)f->p;
        return sign * __builtin_inf();
    }
    if (!i) for (i = 0; i < 3 && (c | 32) == "nan"[i]; i++)
        if (i < 2) c = _nnf_get(f);
    if (i == 3) {
        /* NOVA: glibc's NaN (sign and payload) */
        uint64_t payload = 0;
        const char *after = f->p;
        if (*after == '(') {
            const char *q = after + 1;
            while (_nnf_isdigit(*q) || (unsigned)(*q | 32) - 'a' < 26U || *q == '_') q++;
            if (*q == ')') {
                payload = _nnf_nan_payload(after + 1, q, prec == 0 ? 0x3fffffULL : 0x0007ffffffffffffULL);
                after = q + 1;
            }
        }
        if (endp) *endp = (char *)after;
        if (prec == 0) {
            *fnan = 0x7fc00000u | (uint32_t)payload | (sign < 0 ? 0x80000000u : 0);
            return 0;
        }
        return _nnf_from_bits(0x7ff8000000000000ULL | payload | (sign < 0 ? 0x8000000000000000ULL : 0));
    }

    if (i) {
        if (endp) *endp = (char *)s;
        return 0;
    }

    if (c == '0') {
        c = _nnf_get(f);
        if ((c | 32) == 'x') {
            y = _nnf_hexfloat(f, bits, emin + bits - 1, prec == 0 ? 127 : 1023, &inexact, &tiny);
            if (sign < 0) y = -y;
            goto done;
        }
        _nnf_unget(f);
        c = '0';
    }
    y = _nnf_decfloat(f, c, bits, emin, sign, 1, &inexact, &tiny);
done:
    if (f->fail) { if (endp) *endp = (char *)s; return 0; }
    if (endp) *endp = (char *)f->p;
    /* NOVA: glibc's ERANGE: overflow to infinity, or a tiny inexact result. */
    if ((prec == 0 ? __builtin_isinf((float)y) : __builtin_isinf(y)) || (inexact && tiny)) errno = ERANGE;
    return y;
}

double NOVA_NUMFMT_NAME(strtod)(const char *s, char **end) { return _nnf_floatscan(s, end, 1, (uint32_t *)0); }
double NOVA_NUMFMT_NAME(atof)(const char *s) { return _nnf_floatscan(s, (char **)0, 1, (uint32_t *)0); }
float NOVA_NUMFMT_NAME(strtof)(const char *s, char **end)
{
    union { float f; uint32_t u; } r;
    uint32_t nanbits = 0;
    double d = _nnf_floatscan(s, end, 0, &nanbits);
    if (nanbits) { r.u = nanbits; return r.f; }
    return (float)d;   /* exact: the value already has float precision (or overflows to inf) */
}

/* ===================================== printf family ===================================== */

typedef struct { char *buf; size_t cap; size_t n; } _nnf_sink;

static void _nnf_out(_nnf_sink *o, const char *s, size_t l)
{
    size_t i;
    for (i = 0; i < l; i++, o->n++)
        if (o->n + 1 < o->cap) o->buf[o->n] = s[i];
}
static void _nnf_padc(_nnf_sink *o, char c, long n)
{
    for (; n > 0; n--, o->n++)
        if (o->n + 1 < o->cap) o->buf[o->n] = c;
}

/* flags, as bits */
#define _NNF_ALT   1
#define _NNF_ZERO  2
#define _NNF_LEFT  4
#define _NNF_SPACE 8
#define _NNF_PLUS  16
#define _NNF_GROUP 32   /* ' and I: no effect in the C locale, but printed back in an unknown directive */
#define _NNF_I18N  64

#define _NNF_MAX(a, b) ((a) > (b) ? (a) : (b))
#define _NNF_MIN(a, b) ((a) < (b) ? (a) : (b))

/* musl's pad(): pad to width w a field of length l, unless LEFT/ZERO in fl */
static void _nnf_pad(_nnf_sink *o, char c, int w, int l, int fl)
{
    if ((fl & (_NNF_LEFT | _NNF_ZERO)) || l >= w) return;
    _nnf_padc(o, c, w - l);
}

static char *_nnf_fmt_u(uint64_t x, char *s)
{
    for (; x; x /= 10) *--s = (char)('0' + x % 10);
    return s;
}

/* musl fmt_fp (src/stdio/vfprintf.c) for e/f/g in double: exact digits from a base-1e9 expansion
   of the binary value, round-half-even on the exact value. Returns the field length. */
static int _nnf_fmt_fp(_nnf_sink *f, double y, int w, int p, int fl, int t)
{
    uint32_t big[(_NNF_MANT + 28) / 29 + 1          /* mantissa expansion */
                 + (1024 + _NNF_MANT + 28 + 8) / 9]; /* exponent expansion */
    uint32_t *a, *d, *r, *z;
    int e2 = 0, e, e0, i, j, l;
    char buf[9 + _NNF_MANT / 4];
    const char *prefix = "-0X+0X 0X-0x+0x 0x";
    int pl;
    char ebuf0[3 * sizeof(int)], *ebuf = &ebuf0[3 * sizeof(int)], *estr = ebuf;
    uint64_t ybits = _nnf_bits(y);

    pl = 1;
    if (ybits >> 63) {
        y = -y;
    } else if (fl & _NNF_PLUS) {
        prefix += 3;
    } else if (fl & _NNF_SPACE) {
        prefix += 6;
    } else prefix++, pl = 0;

    if (((ybits >> 52) & 0x7ff) == 0x7ff) {
        const char *ss = (t & 32) ? "inf" : "INF";
        if (y != y) ss = (t & 32) ? "nan" : "NAN";
        _nnf_pad(f, ' ', w, 3 + pl, fl & ~_NNF_ZERO);
        _nnf_out(f, prefix, pl);
        _nnf_out(f, ss, 3);
        _nnf_pad(f, ' ', w, 3 + pl, fl ^ _NNF_LEFT);
        return _NNF_MAX(w, 3 + pl);
    }

    /* y = frexp(y, &e2) * 2, without libm */
    if (y != 0) {
        uint64_t u = _nnf_bits(y);
        int ex = (int)((u >> 52) & 0x7ff);
        if (!ex) { y *= 0x1p64; u = _nnf_bits(y); ex = (int)((u >> 52) & 0x7ff) - 64; }
        e2 = ex - 1023;
        y = _nnf_from_bits((u & 0x800fffffffffffffULL) | 0x3ff0000000000000ULL);   /* in [1,2) */
    }

    if (p < 0) p = 6;

    if (y) y *= 0x1p28, e2 -= 28;

    if (e2 < 0) a = r = z = big;
    else a = r = z = big + sizeof(big) / sizeof(*big) - _NNF_MANT - 1;

    do {
        *z = (uint32_t)y;
        y = 1000000000 * (y - *z++);
    } while (y);

    while (e2 > 0) {
        uint32_t carry = 0;
        int sh = _NNF_MIN(29, e2);
        for (d = z - 1; d >= a; d--) {
            uint64_t x = ((uint64_t)*d << sh) + carry;
            *d = (uint32_t)(x % 1000000000);
            carry = (uint32_t)(x / 1000000000);
        }
        if (carry) *--a = carry;
        while (z > a && !z[-1]) z--;
        e2 -= sh;
    }
    while (e2 < 0) {
        uint32_t carry = 0, *b;
        int sh = _NNF_MIN(9, -e2), need = 1 + (p + _NNF_MANT / 3U + 8) / 9;
        for (d = a; d < z; d++) {
            uint32_t rm = *d & ((1u << sh) - 1);
            *d = (*d >> sh) + carry;
            carry = (1000000000u >> sh) * rm;
        }
        if (!*a) a++;
        if (carry) *z++ = carry;
        /* Avoid (slow!) computation past requested precision */
        b = (t | 32) == 'f' ? r : a;
        if (z - b > need) z = b + need;
        e2 += sh;
    }

    if (a < z) for (i = 10, e = 9 * (int)(r - a); *a >= (uint32_t)i; i *= 10, e++);
    else e = 0;
    e0 = e;

    /* Perform rounding: j is precision after the radix (possibly neg) */
    j = p - ((t | 32) != 'f') * e - ((t | 32) == 'g' && p);
    if (j < 9 * (z - r - 1)) {
        uint32_t x;
        /* We avoid C's broken division of negative numbers */
        d = r + 1 + ((j + 9 * 1024) / 9 - 1024);
        j += 9 * 1024;
        j %= 9;
        for (i = 10, j++; j < 9; i *= 10, j++);
        x = *d % i;
        /* Are there any significant digits past j? */
        if (x || d + 1 != z) {
            double round = 2 / _NNF_EPS;
            double small;
            if ((*d / i & 1) || (i == 1000000000 && d > a && (d[-1] & 1)))
                round += 2;
            if (x < (uint32_t)i / 2) small = 0x0.8p0;
            else if (x == (uint32_t)i / 2 && d + 1 == z) small = 0x1.0p0;
            else small = 0x1.8p0;
            if (pl && *prefix == '-') round *= -1, small *= -1;
            *d -= x;
            /* Decide whether to round by probing round+small */
            if (round + small != round) {
                *d = *d + i;
                while (*d > 999999999) {
                    *d-- = 0;
                    if (d < a) *--a = 0;
                    (*d)++;
                }
                for (i = 10, e = 9 * (int)(r - a); *a >= (uint32_t)i; i *= 10, e++);
            }
        }
        if (z > d + 1) z = d + 1;
    }
    for (; z > a && !z[-1]; z--);

    if ((t | 32) == 'g') {
        if (!p) p++;
        if (p > e && e >= -4) {
            t--;
            p -= e + 1;
        } else if ((fl & _NNF_ALT) && e == p && e0 == p - 1) {
            /* glibc picks %f style before rounding; when the rounding carry then makes the P integer
               digits 10^P, it switches to %e but keeps %f's fraction length (zero): %#.2g of 99.5
               is "1.e+02", not "1.0e+02". */
            t -= 2;
            p = 0;
        } else {
            t -= 2;
            p--;
        }
        if (!(fl & _NNF_ALT)) {
            /* Count trailing zeros in last place */
            if (z > a && z[-1]) for (i = 10, j = 0; z[-1] % i == 0; i *= 10, j++);
            else j = 9;
            if ((t | 32) == 'f')
                p = _NNF_MIN(p, _NNF_MAX(0, 9 * (int)(z - r - 1) - j));
            else
                p = _NNF_MIN(p, _NNF_MAX(0, 9 * (int)(z - r - 1) + e - j));
        }
    }
    if (p > _NNF_INT_MAX - 1 - (p || (fl & _NNF_ALT)))
        return -1;
    l = 1 + p + (p || (fl & _NNF_ALT));
    if ((t | 32) == 'f') {
        if (e > _NNF_INT_MAX - l) return -1;
        if (e > 0) l += e;
    } else {
        estr = _nnf_fmt_u((uint64_t)(e < 0 ? -e : e), ebuf);
        while (ebuf - estr < 2) *--estr = '0';
        *--estr = (e < 0 ? '-' : '+');
        *--estr = (char)t;
        if (ebuf - estr > _NNF_INT_MAX - l) return -1;
        l += (int)(ebuf - estr);
    }

    if (l > _NNF_INT_MAX - pl) return -1;
    _nnf_pad(f, ' ', w, pl + l, fl);
    _nnf_out(f, prefix, pl);
    _nnf_pad(f, '0', w, pl + l, fl ^ _NNF_ZERO);

    if ((t | 32) == 'f') {
        if (a > r) a = r;
        for (d = a; d <= r; d++) {
            char *ss = _nnf_fmt_u(*d, buf + 9);
            if (d != a) while (ss > buf) *--ss = '0';
            else if (ss == buf + 9) *--ss = '0';
            _nnf_out(f, ss, buf + 9 - ss);
        }
        if (p || (fl & _NNF_ALT)) _nnf_out(f, ".", 1);
        for (; d < z && p > 0; d++, p -= 9) {
            char *ss = _nnf_fmt_u(*d, buf + 9);
            while (ss > buf) *--ss = '0';
            _nnf_out(f, ss, _NNF_MIN(9, p));
        }
        _nnf_pad(f, '0', p + 9, 9, 0);
    } else {
        if (z <= a) z = a + 1;
        for (d = a; d < z && p >= 0; d++) {
            char *ss = _nnf_fmt_u(*d, buf + 9);
            if (ss == buf + 9) *--ss = '0';
            if (d != a) while (ss > buf) *--ss = '0';
            else {
                _nnf_out(f, ss++, 1);
                if (p > 0 || (fl & _NNF_ALT)) _nnf_out(f, ".", 1);
            }
            _nnf_out(f, ss, _NNF_MIN(buf + 9 - ss, p));
            p -= (int)(buf + 9 - ss);
        }
        _nnf_pad(f, '0', p + 18, 18, 0);
        _nnf_out(f, estr, ebuf - estr);
    }

    _nnf_pad(f, ' ', w, pl + l, fl ^ _NNF_LEFT);

    return _NNF_MAX(w, pl + l);
}

/* %a / %A with glibc's layout (printf_fphex): leading digit 1, or 0 for zero and subnormals (whose
   exponent is then -1022); 13 hex digits with trailing zeros removed; a precision rounds to
   nearest-even on the digit string and may carry into the leading digit (0x1.f8p0 %.0a -> 0x2p+0). */
static void _nnf_fmt_a(_nnf_sink *o, double v, int w, int p, int fl, int t)
{
    uint64_t u = _nnf_bits(v), mant = u & 0xfffffffffffffULL;
    int neg = (int)(u >> 63), bexp = (int)((u >> 52) & 0x7ff), up = !(t & 32);
    const char *xd = up ? "0123456789ABCDEF" : "0123456789abcdef";
    char num[13], ebuf[8], *es = ebuf + sizeof ebuf;
    int nd, exponent, expneg, signch = neg || (fl & (_NNF_PLUS | _NNF_SPACE)), k;
    char leading;

    if (bexp == 0x7ff) {
        const char *sp = mant ? (up ? "NAN" : "nan") : (up ? "INF" : "inf");
        w -= 3 + signch;
        if (!(fl & _NNF_LEFT)) _nnf_padc(o, ' ', w);
        if (neg) _nnf_out(o, "-", 1); else if (fl & _NNF_PLUS) _nnf_out(o, "+", 1); else if (fl & _NNF_SPACE) _nnf_out(o, " ", 1);
        _nnf_out(o, sp, 3);
        if (fl & _NNF_LEFT) _nnf_padc(o, ' ', w);
        return;
    }
    for (k = 12; k >= 0; k--) num[k] = xd[(mant >> (4 * (12 - k))) & 15];
    leading = bexp == 0 ? '0' : '1';
    if (bexp == 0) { exponent = mant ? 1022 : 0; expneg = mant != 0; }
    else if (bexp >= 1023) { exponent = bexp - 1023; expneg = 0; }
    else { exponent = 1023 - bexp; expneg = 1; }

    if (mant) {
        nd = 13;
        while (num[nd - 1] == '0') nd--;
        if (p >= 0 && p < nd) {
            int last = _nnf_digval(p > 0 ? num[p - 1] : leading);
            int next = _nnf_digval(num[p]);
            int more = (next & 7) != 0 || p + 1 < nd;
            if (next >= 8 && ((last & 1) || more)) {
                int c = p;
                while (--c >= 0) {
                    char ch = num[c];
                    if (ch == '9') { num[c] = up ? 'A' : 'a'; break; }
                    else if ((ch | 32) < 'f') { num[c]++; break; }
                    else num[c] = '0';
                }
                if (c < 0) leading++;   /* '0' -> '1' or '1' -> '2'; a double never reaches 'f' */
            }
        }
        if (p < 0) p = nd;
    } else {
        if (p < 0) p = 0;
        nd = 0;
    }

    if (exponent == 0) *--es = '0';
    for (k = exponent; k; k /= 10) *--es = (char)('0' + k % 10);

    w -= signch + 2 + 1 + p + 1 + 1 + (int)(ebuf + sizeof ebuf - es);
    if (p > 0 || (fl & _NNF_ALT)) w--;
    if (!(fl & _NNF_LEFT) && !(fl & _NNF_ZERO)) _nnf_padc(o, ' ', w);
    if (neg) _nnf_out(o, "-", 1); else if (fl & _NNF_PLUS) _nnf_out(o, "+", 1); else if (fl & _NNF_SPACE) _nnf_out(o, " ", 1);
    _nnf_out(o, "0", 1);
    _nnf_out(o, up ? "X" : "x", 1);
    if (!(fl & _NNF_LEFT) && (fl & _NNF_ZERO)) _nnf_padc(o, '0', w);
    _nnf_out(o, &leading, 1);
    if (p > 0 || (fl & _NNF_ALT)) _nnf_out(o, ".", 1);
    if (p > 0) {
        _nnf_out(o, num, (size_t)_NNF_MIN(nd, p));
        _nnf_padc(o, '0', p - nd);
    }
    _nnf_out(o, up ? "P" : "p", 1);
    _nnf_out(o, expneg ? "-" : "+", 1);
    _nnf_out(o, es, (size_t)(ebuf + sizeof ebuf - es));
    if (fl & _NNF_LEFT) _nnf_padc(o, ' ', w);
}

/* A long double argument (%Lf etc.) printed as its value rounded to double. The conversion is done
   on the bits, because on wasm32 long double is binary128 and any long double ARITHMETIC would be a
   compiler-rt soft-float import. */
static double _nnf_ld_to_double(const void *ldp)
{
#if defined(__LDBL_MANT_DIG__) && (__LDBL_MANT_DIG__ == 113 || __LDBL_MANT_DIG__ == 64)
    const unsigned char *b = (const unsigned char *)ldp;
    uint64_t lo = 0, hi = 0, m, kept, half, rest;
    int i, sticky, neg, ex, keep, drop;
    long long E;
    double r;
    for (i = 7; i >= 0; i--) lo = (lo << 8) | b[i];
    for (i = 15; i >= 8; i--) hi = (hi << 8) | b[i];
#if __LDBL_MANT_DIG__ == 113
    /* IEEE binary128: sign, 15-bit exponent, 112-bit fraction */
    neg = (int)(hi >> 63);
    ex = (int)((hi >> 48) & 0x7fff);
    m = ((hi & 0xffffffffffffULL) << 15) | (lo >> 49);   /* top 63 fraction bits */
    sticky = (lo & ((1ULL << 49) - 1)) != 0;
    if (ex == 0x7fff)
        return _nnf_from_bits(((uint64_t)neg << 63) | 0x7ff0000000000000ULL | ((m || sticky) ? 0x8000000000000ULL | (m >> 11) : 0));
    if (ex == 0) return neg ? -0.0 : 0.0;                   /* below 2^-16382: rounds to zero */
    m |= 1ULL << 63;
    E = ex - 16383;
#else
    /* x87 extended: 64-bit significand with an explicit integer bit, then sign and 15-bit exponent */
    neg = (int)((hi >> 15) & 1);
    ex = (int)(hi & 0x7fff);
    m = lo;
    sticky = 0;
    if (ex == 0x7fff)
        return _nnf_from_bits(((uint64_t)neg << 63) | 0x7ff0000000000000ULL | ((m << 1) ? 0x8000000000000ULL | ((m << 1) >> 12) : 0));
    if (ex == 0 || !m) return neg ? -0.0 : 0.0;           /* zero, or below 2^-16382 */
    E = ex - 16383 - __builtin_clzll(m);
    m <<= __builtin_clzll(m);
#endif
    /* m in [2^63, 2^64) has weight 2^E: one round-to-nearest-even step, as in _nnf_hexfloat */
    if (E > 1023) r = __builtin_inf();
    else if (E < -1022 - 53 - 1) r = 0;
    else {
        keep = E >= -1022 ? 53 : 53 - (int)(-1022 - E);
        drop = 64 - keep;
        if (drop >= 65) { kept = 0; half = 0; rest = 1; }
        else if (drop == 64) { kept = 0; half = m >> 63; rest = (m << 1) != 0 || sticky; }
        else { kept = m >> drop; half = (m >> (drop - 1)) & 1; rest = (m & ((1ull << (drop - 1)) - 1)) != 0 || sticky; }
        if (half && (rest || (kept & 1))) kept++;
        r = _nnf_scalbn((double)kept, (int)(E - keep + 1));
    }
    return neg ? -r : r;
#else
    return (double)*(const long double *)ldp;
#endif
}

/* Integer field with glibc's rules (vfprintf-process-arg.c "number"): precision default 1, '0'
   flag ignored when a precision is given, "0x"/"0b" only for nonzero values, octal '#' adds a
   leading 0 only when the digits do not already start with one. */
static void _nnf_fmt_int(_nnf_sink *o, uint64_t mag, int neg, int base, int upper, int w, int p, int fl,
                         int signok, char spec)
{
    char tmp[72], *end = tmp + sizeof tmp, *s = end;
    const char *dig = upper ? "0123456789ABCDEF" : "0123456789abcdef";
    int len, prec_inc, octal_marker, pfx, sign;
    int zero = (fl & _NNF_ZERO) && !(fl & _NNF_LEFT);
    if (p < 0) p = 1; else zero = 0;
    if (!(p == 0 && mag == 0)) {
        uint64_t v = mag;
        do { *--s = dig[v % (unsigned)base]; v /= (unsigned)base; } while (v);
    } else if (base == 8 && (fl & _NNF_ALT)) *--s = '0';
    len = (int)(end - s);
    octal_marker = p <= len && mag != 0 && (fl & _NNF_ALT) && base == 8;
    prec_inc = _NNF_MAX(0, p - len);
    pfx = mag != 0 && (fl & _NNF_ALT) && (base == 16 || base == 2);
    sign = neg ? '-' : (signok && (fl & _NNF_PLUS)) ? '+' : (signok && (fl & _NNF_SPACE)) ? ' ' : 0;
    w -= len + prec_inc + (pfx ? 2 : 0) + octal_marker + (sign != 0);
    if (!(fl & _NNF_LEFT) && !zero) { _nnf_padc(o, ' ', w); w = 0; }
    if (sign) { char c = (char)sign; _nnf_out(o, &c, 1); }
    if (pfx) { char x[2]; x[0] = '0'; x[1] = spec; _nnf_out(o, x, 2); }
    if (!(fl & _NNF_LEFT)) { _nnf_padc(o, '0', w + prec_inc); w = 0; }
    else _nnf_padc(o, '0', prec_inc);
    if (octal_marker) _nnf_out(o, "0", 1);
    _nnf_out(o, s, (size_t)len);
    if (fl & _NNF_LEFT) _nnf_padc(o, ' ', w);
}

static void _nnf_fmt_str(_nnf_sink *o, const char *str, int w, int p, int fl)
{
    size_t len = 0;
    if (!str) {
        if (p == -1 || p >= 6) { str = "(null)"; len = 6; } else { str = ""; len = 0; }
    } else if (p >= 0) { while (len < (size_t)p && str[len]) len++; }
    else { while (str[len]) len++; }
    if (!(fl & _NNF_LEFT)) _nnf_padc(o, ' ', (long)w - (long)len);
    _nnf_out(o, str, len);
    if (fl & _NNF_LEFT) _nnf_padc(o, ' ', (long)w - (long)len);
}

enum { _NNF_LEN_NONE, _NNF_LEN_HH, _NNF_LEN_H, _NNF_LEN_L, _NNF_LEN_LL, _NNF_LEN_J, _NNF_LEN_Z, _NNF_LEN_T, _NNF_LEN_BIGL };

static int _nnf_vprintf_core(_nnf_sink *o, const char *fmt, va_list *ap)
{
    const char *s = fmt;
    while (*s) {
        const char *spec, *lit;
        int fl = 0, w = 0, p = -1, len = _NNF_LEN_NONE, t;
        if (*s != '%') {
            for (lit = s; *s && *s != '%'; s++);
            _nnf_out(o, lit, (size_t)(s - lit));
            continue;
        }
        spec = s++;
        /* flags (glibc also accepts 'I', locale digits, which are the ASCII digits in C) */
        for (;; s++) {
            if (*s == '-') fl |= _NNF_LEFT;
            else if (*s == '+') fl |= _NNF_PLUS;
            else if (*s == ' ') fl |= _NNF_SPACE;
            else if (*s == '#') fl |= _NNF_ALT;
            else if (*s == '0') fl |= _NNF_ZERO;
            else if (*s == '\'') fl |= _NNF_GROUP;
            else if (*s == 'I') fl |= _NNF_I18N;
            else break;
        }
        if (*s == '*') {
            w = va_arg(*ap, int);
            if (w < 0) { fl |= _NNF_LEFT; w = -w; }
            s++;
        } else {
            for (; _nnf_isdigit(*s); s++) w = w > (_NNF_INT_MAX - 9) / 10 ? _NNF_INT_MAX : w * 10 + (*s - '0');
        }
        if (*s == '.') {
            s++;
            if (*s == '*') {
                p = va_arg(*ap, int);
                if (p < 0) p = -1;
                s++;
            } else {
                for (p = 0; _nnf_isdigit(*s); s++) p = p > (_NNF_INT_MAX - 9) / 10 ? _NNF_INT_MAX : p * 10 + (*s - '0');
            }
        }
        if (fl & _NNF_LEFT) fl &= ~_NNF_ZERO;
        /* length modifiers */
        if (*s == 'h') { s++; len = _NNF_LEN_H; if (*s == 'h') { s++; len = _NNF_LEN_HH; } }
        else if (*s == 'l') { s++; len = _NNF_LEN_L; if (*s == 'l') { s++; len = _NNF_LEN_LL; } }
        else if (*s == 'q') { s++; len = _NNF_LEN_LL; }
        else if (*s == 'L') { s++; len = _NNF_LEN_BIGL; }
        else if (*s == 'j') { s++; len = _NNF_LEN_J; }
        else if (*s == 'z' || *s == 'Z') { s++; len = _NNF_LEN_Z; }
        else if (*s == 't') { s++; len = _NNF_LEN_T; }
        else if (*s == 'w') {   /* C23 wN / wfN (glibc 2.37+) */
            int fast = 0, bw = 0;
            if (*++s == 'f') { fast = 1; s++; }
            for (; _nnf_isdigit(*s); s++) bw = bw > 1000 ? bw : bw * 10 + (*s - '0');
            if (fast) bw = bw == 8 ? (int)sizeof(int_fast8_t) * 8 : bw == 16 ? (int)sizeof(int_fast16_t) * 8
                         : bw == 32 ? (int)sizeof(int_fast32_t) * 8 : bw == 64 ? (int)sizeof(int_fast64_t) * 8 : bw;
            if (bw == 8) len = _NNF_LEN_HH;
            else if (bw == 16) len = _NNF_LEN_H;
            else if (bw == 32) len = _NNF_LEN_NONE;
            else if (bw == 64) len = _NNF_LEN_LL;
            else { errno = EINVAL; return -1; }
        }
        t = (unsigned char)*s;
        if (!t) { errno = EINVAL; return -1; }    /* glibc: a directive cut off by the end */
        s++;
        switch (t) {
        case '%':
            _nnf_out(o, "%", 1);
            break;
        case 'd': case 'i': {
            long long v;
            switch (len) {
            case _NNF_LEN_HH: v = (signed char)va_arg(*ap, int); break;
            case _NNF_LEN_H: v = (short)va_arg(*ap, int); break;
            case _NNF_LEN_L: v = va_arg(*ap, long); break;
            case _NNF_LEN_LL: case _NNF_LEN_BIGL: v = va_arg(*ap, long long); break;
            case _NNF_LEN_J: v = (long long)va_arg(*ap, intmax_t); break;
            case _NNF_LEN_Z: v = (long long)va_arg(*ap, ptrdiff_t); break;   /* ssize_t: same size */
            case _NNF_LEN_T: v = (long long)va_arg(*ap, ptrdiff_t); break;
            default: v = va_arg(*ap, int); break;
            }
            _nnf_fmt_int(o, v < 0 ? (uint64_t)0 - (uint64_t)v : (uint64_t)v, v < 0, 10, 0, w, p, fl, 1, 'd');
            break;
        }
        case 'u': case 'o': case 'x': case 'X': case 'b': case 'B': {
            uint64_t v;
            switch (len) {
            case _NNF_LEN_HH: v = (unsigned char)va_arg(*ap, int); break;
            case _NNF_LEN_H: v = (unsigned short)va_arg(*ap, int); break;
            case _NNF_LEN_L: v = va_arg(*ap, unsigned long); break;
            case _NNF_LEN_LL: case _NNF_LEN_BIGL: v = va_arg(*ap, unsigned long long); break;
            case _NNF_LEN_J: v = (uint64_t)va_arg(*ap, uintmax_t); break;
            case _NNF_LEN_Z: v = va_arg(*ap, size_t); break;
            case _NNF_LEN_T: v = (uint64_t)(size_t)va_arg(*ap, ptrdiff_t); break;
            default: v = va_arg(*ap, unsigned int); break;
            }
            _nnf_fmt_int(o, v, 0, t == 'u' ? 10 : t == 'o' ? 8 : (t | 32) == 'x' ? 16 : 2, t == 'X', w, p, fl, 0, (char)t);
            break;
        }
        case 'p': {
            void *ptr = va_arg(*ap, void *);
            if (ptr) _nnf_fmt_int(o, (uint64_t)(uintptr_t)ptr, 0, 16, 0, w, p, fl | _NNF_ALT, 1, 'x');
            else _nnf_fmt_str(o, "(nil)", w, p < 5 ? 5 : p, fl);
            break;
        }
        case 'c': case 'C': {
            int c = va_arg(*ap, int);
            char ch = (char)c;
            if ((len == _NNF_LEN_L || t == 'C') && (unsigned)c > 0x7f) { errno = 84; return -1; }  /* EILSEQ in the C locale */
            if (!(fl & _NNF_LEFT)) _nnf_padc(o, ' ', w - 1);
            _nnf_out(o, &ch, 1);
            if (fl & _NNF_LEFT) _nnf_padc(o, ' ', w - 1);
            break;
        }
        case 's': case 'S':
            if (len == _NNF_LEN_L || t == 'S') {
                /* wide string in the C locale: ASCII only */
                const int *ws = (const int *)va_arg(*ap, void *);   /* wchar_t is 32-bit on both targets */
                char tmp[256]; size_t n = 0;
                if (!ws) { _nnf_fmt_str(o, (const char *)0, w, p, fl); break; }
                while (ws[n] && n < sizeof tmp - 1 && (p < 0 || n < (size_t)p)) {
                    if ((unsigned)ws[n] > 0x7f) { errno = 84; return -1; }
                    tmp[n] = (char)ws[n]; n++;
                }
                tmp[n] = 0;
                _nnf_fmt_str(o, tmp, w, -1, fl);
            } else _nnf_fmt_str(o, va_arg(*ap, const char *), w, p, fl);
            break;
        case 'n': {
            void *dst = va_arg(*ap, void *);
            switch (len) {
            case _NNF_LEN_HH: *(signed char *)dst = (signed char)o->n; break;
            case _NNF_LEN_H: *(short *)dst = (short)o->n; break;
            case _NNF_LEN_L: *(long *)dst = (long)o->n; break;
            case _NNF_LEN_LL: case _NNF_LEN_BIGL: *(long long *)dst = (long long)o->n; break;
            case _NNF_LEN_J: *(intmax_t *)dst = (intmax_t)o->n; break;
            case _NNF_LEN_Z: *(size_t *)dst = o->n; break;
            case _NNF_LEN_T: *(ptrdiff_t *)dst = (ptrdiff_t)o->n; break;
            default: *(int *)dst = (int)o->n; break;
            }
            break;
        }
        case 'e': case 'f': case 'g': case 'E': case 'F': case 'G': case 'a': case 'A': {
            double v;
            if (len == _NNF_LEN_BIGL) { long double ld = va_arg(*ap, long double); v = _nnf_ld_to_double(&ld); }
            else v = va_arg(*ap, double);
            if ((t | 32) == 'a') _nnf_fmt_a(o, v, w, p, fl, t);
            else if (_nnf_fmt_fp(o, v, w, p, fl, t) < 0) { errno = EOVERFLOW; return -1; }
            break;
        }
        default:
            /* glibc prints an unknown directive back: '%', its flags, width and precision, the letter */
            {
                char tmp[64]; int n = 0, k;
                tmp[n++] = '%';
                if (fl & _NNF_ALT) tmp[n++] = '#';
                if (fl & _NNF_GROUP) tmp[n++] = '\'';
                if (fl & _NNF_PLUS) tmp[n++] = '+'; else if (fl & _NNF_SPACE) tmp[n++] = ' ';
                if (fl & _NNF_LEFT) tmp[n++] = '-';
                if (fl & _NNF_ZERO) tmp[n++] = '0';
                if (fl & _NNF_I18N) tmp[n++] = 'I';
                _nnf_out(o, tmp, (size_t)n); n = 0;
                if (w) { char wb[16], *we = wb + 16, *ws = _nnf_fmt_u((uint64_t)w, we); _nnf_out(o, ws, (size_t)(we - ws)); }
                if (p != -1) { char pb[16], *pe = pb + 16, *ps = _nnf_fmt_u((uint64_t)p, pe); _nnf_out(o, ".", 1); if (ps == pe) *--ps = '0'; _nnf_out(o, ps, (size_t)(pe - ps)); }
                k = t; tmp[0] = (char)k; _nnf_out(o, tmp, 1);
                (void)spec;
            }
            break;
        }
    }
    return 0;
}

int NOVA_NUMFMT_NAME(vsnprintf)(char *buf, size_t cap, const char *fmt, va_list ap)
{
    _nnf_sink o;
    va_list ap2;
    int r;
    o.buf = buf; o.cap = cap; o.n = 0;
    va_copy(ap2, ap);
    r = _nnf_vprintf_core(&o, fmt, &ap2);
    va_end(ap2);
    if (cap) buf[o.n < cap ? o.n : cap - 1] = 0;
    if (r < 0) return -1;
    if (o.n > (size_t)_NNF_INT_MAX) { errno = EOVERFLOW; return -1; }
    return (int)o.n;
}
int NOVA_NUMFMT_NAME(snprintf)(char *buf, size_t cap, const char *fmt, ...)
{
    va_list ap; int r;
    va_start(ap, fmt); r = NOVA_NUMFMT_NAME(vsnprintf)(buf, cap, fmt, ap); va_end(ap);
    return r;
}
int NOVA_NUMFMT_NAME(vsprintf)(char *buf, const char *fmt, va_list ap)
{
    return NOVA_NUMFMT_NAME(vsnprintf)(buf, (size_t)_NNF_INT_MAX, fmt, ap);
}
int NOVA_NUMFMT_NAME(sprintf)(char *buf, const char *fmt, ...)
{
    va_list ap; int r;
    va_start(ap, fmt); r = NOVA_NUMFMT_NAME(vsnprintf)(buf, (size_t)_NNF_INT_MAX, fmt, ap); va_end(ap);
    return r;
}

/* ======================================= sscanf ======================================= */
/* glibc's vfscanf rules (C23 mode, as the native runtime gets with _GNU_SOURCE): whitespace in the
   format skips input whitespace lazily; integers read sign, a 0x/0X (base 0 or 16) or 0b/0B (base
   0 or 2) prefix whose letter is consumed but not part of the number, then digits, and convert like
   64-bit strtoll/strtoull (then truncate to the destination, as LP64 glibc does); floats accept
   glibc's character set (sign, inf/infinity/nan, 0x, digits, one '.', one exponent letter followed
   by an optional sign) and convert with strtod/strtof. A conversion that reads nothing is a
   matching failure; end of input before the first conversion returns EOF (-1). Not supported: %m and
   %a allocation, positional %N$, wide %lc/%ls/%l[ (they store bytes like %c/%s/%[). */

/* The reader keeps glibc's errno quirk: the first read that hits the end of the input remembers
   errno, and every later read at the end puts errno back to that value (so an ERANGE from one
   conversion is undone when a later directive finds the input exhausted). */
typedef struct { const unsigned char *p; int eof, eerr; } _nnf_in;
static int _nnf_inc(_nnf_in *in)
{
    if (in->eof) { errno = in->eerr; return -1; }
    if (*in->p) return *in->p++;
    in->eof = 1; in->eerr = errno;
    return -1;
}
static void _nnf_unc(_nnf_in *in, int c) { if (c >= 0) in->p--; }

/* long double store without long double arithmetic (binary128 on wasm32) */
static void _nnf_store_ld(void *dst, double d)
{
#if defined(__LDBL_MANT_DIG__) && __LDBL_MANT_DIG__ == 113
    uint64_t u = _nnf_bits(d), hi, lo, m = u & 0xfffffffffffffULL;
    int ex = (int)((u >> 52) & 0x7ff);
    unsigned char *b = (unsigned char *)dst;
    int i;
    hi = (u >> 63) << 63;
    if (ex == 0x7ff) { hi |= 0x7fffULL << 48 | m >> 4; lo = m << 60; }
    else if (ex == 0 && !m) lo = 0;
    else {
        long long E = ex - 1023;
        if (!ex) { int lz = __builtin_clzll(m) - 11; m = (m << lz) & 0xfffffffffffffULL; E = -1022 - lz; }
        hi |= (uint64_t)(E + 16383) << 48 | m >> 4;
        lo = m << 60;
    }
    for (i = 0; i < 8; i++) { b[i] = (unsigned char)(lo >> (8 * i)); b[8 + i] = (unsigned char)(hi >> (8 * i)); }
#else
    *(long double *)dst = (long double)d;
#endif
}

int NOVA_NUMFMT_NAME(vsscanf)(const char *str, const char *fmt, va_list ap0)
{
    const unsigned char *f = (const unsigned char *)fmt;
    _nnf_in in;
    int done = 0, skip_space = 0, c;
    va_list ap;
    va_copy(ap, ap0);
    in.p = (const unsigned char *)str;
    in.eof = 0; in.eerr = 0;

#define _NNF_INPUT_ERROR() do { if (!done) done = -1; goto out; } while (0)
#define _NNF_CONV_ERROR() goto out

    while (*f) {
        int fc = *f++, suppress = 0, width = 0, size = 0;   /* size: -2 hh, -1 h, 0, 1 l, 2 ll/L/q */
        void *dst = 0;
        if (fc != '%') {
            if (_nnf_isspace(fc)) { skip_space = 1; continue; }
            c = _nnf_inc(&in);
            if (c < 0) _NNF_INPUT_ERROR();
            if (skip_space) {
                while (_nnf_isspace(c)) if ((c = _nnf_inc(&in)) < 0) _NNF_INPUT_ERROR();
                skip_space = 0;
            }
            if (c != fc) { _nnf_unc(&in, c); _NNF_CONV_ERROR(); }
            continue;
        }
        while (*f == '*' || *f == '\'' || *f == 'I') { if (*f == '*') suppress = 1; f++; }
        while (_nnf_isdigit(*f)) { width = width > 100000000 ? width : width * 10 + (*f - '0'); f++; }
        if (*f == '$') _NNF_CONV_ERROR();                      /* positional: unsupported */
        if (width == 0) width = -1;
        switch (*f) {
        case 'h': f++; size = -1; if (*f == 'h') { f++; size = -2; } break;
        case 'l': f++; size = 1; if (*f == 'l') { f++; size = 2; } break;
        case 'q': case 'L': f++; size = 2; break;
        case 'j': f++; size = sizeof(intmax_t) > sizeof(long) ? 2 : sizeof(intmax_t) > sizeof(int) ? 1 : 0; break;
        case 'z': f++; size = sizeof(size_t) > sizeof(long) ? 2 : sizeof(size_t) > sizeof(int) ? 1 : 0; break;
        case 't': f++; size = sizeof(ptrdiff_t) > sizeof(long) ? 2 : sizeof(ptrdiff_t) > sizeof(int) ? 1 : 0; break;
        case 'w': {
            int fast = 0, bw = 0;
            if (*++f == 'f') { fast = 1; f++; }
            while (_nnf_isdigit(*f)) { bw = bw > 1000 ? bw : bw * 10 + (*f - '0'); f++; }
            if (fast) bw = bw == 8 ? (int)sizeof(int_fast8_t) * 8 : bw == 16 ? (int)sizeof(int_fast16_t) * 8
                         : bw == 32 ? (int)sizeof(int_fast32_t) * 8 : bw == 64 ? (int)sizeof(int_fast64_t) * 8 : bw;
            if (bw == 8) size = -2; else if (bw == 16) size = -1; else if (bw == 32) size = 0;
            else if (bw == 64) size = 2; else { errno = EINVAL; goto out; }
            break;
        }
        case 'm': _NNF_CONV_ERROR();                           /* allocating conversions: unsupported */
        default: break;
        }
        if (!*f) _NNF_CONV_ERROR();
        fc = *f++;
        if (skip_space || (fc != '[' && fc != 'c' && fc != 'C' && fc != 'n')) {
            while (_nnf_isspace(*in.p)) in.p++;
            if (!*in.p && !in.eof) { in.eof = 1; in.eerr = 0; }   /* glibc reads EOF here with errno 0 */
            skip_space = 0;
        }
        switch (fc) {
        case '%':
            c = _nnf_inc(&in);
            if (c < 0) _NNF_INPUT_ERROR();
            if (c != '%') { _nnf_unc(&in, c); _NNF_CONV_ERROR(); }
            break;
        case 'n':
            if (!suppress) {
                long long cnt = (long long)(in.p - (const unsigned char *)str);
                dst = va_arg(ap, void *);
                if (size == 2) *(long long *)dst = cnt;
                else if (size == 1) *(long *)dst = (long)cnt;
                else if (size == -1) *(short *)dst = (short)cnt;
                else if (size == -2) *(signed char *)dst = (signed char)cnt;
                else *(int *)dst = (int)cnt;
            }
            break;
        case 'c': case 'C': {
            char *out = suppress ? (char *)0 : va_arg(ap, char *);
            if (width < 0) width = 1;
            c = _nnf_inc(&in);
            if (c < 0) _NNF_INPUT_ERROR();
            do { if (out) *out++ = (char)c; } while (--width > 0 && (c = _nnf_inc(&in)) >= 0);
            if (!suppress) done++;
            break;
        }
        case 's': case 'S': {
            char *out = suppress ? (char *)0 : va_arg(ap, char *);
            c = _nnf_inc(&in);
            if (c < 0) _NNF_INPUT_ERROR();
            do {
                if (_nnf_isspace(c)) { _nnf_unc(&in, c); break; }
                if (out) *out++ = (char)c;
            } while ((width <= 0 || --width > 0) && (c = _nnf_inc(&in)) >= 0);
            if (out) { *out = 0; done++; }
            break;
        }
        case '[': {
            unsigned char set[256];
            int invert = 0, i, n = 0, sc;
            char *out;
            for (i = 0; i < 256; i++) set[i] = 0;
            if (*f == '^') { invert = 1; f++; }
            if (*f == ']' || *f == '-') set[*f++] = 1;   /* a leading ] or - is a member */
            while ((sc = *f++) != 0 && sc != ']') {
                if (sc == '-' && *f && *f != ']' && f[-2] <= *f)
                    for (i = f[-2]; i < *f; i++) set[i] = 1;   /* range; its end is added next round */
                else set[sc] = 1;
            }
            if (!sc) _NNF_CONV_ERROR();                       /* unterminated scanset */
            out = suppress ? (char *)0 : va_arg(ap, char *);
            c = _nnf_inc(&in);
            if (c < 0) _NNF_INPUT_ERROR();
            do {
                if ((!set[c]) != invert) { _nnf_unc(&in, c); break; }
                if (out) *out++ = (char)c;
                n++;
            } while ((width <= 0 || --width > 0) && (c = _nnf_inc(&in)) >= 0);
            if (!n) _NNF_CONV_ERROR();
            if (out) { *out = 0; done++; }
            break;
        }
        case 'd': case 'i': case 'u': case 'o': case 'x': case 'X': case 'b': case 'p': {
            int base = fc == 'd' || fc == 'u' ? 10 : fc == 'i' ? 0 : fc == 'o' ? 8 : fc == 'b' ? 2 : 16;
            int is_signed = fc == 'd' || fc == 'i', neg = 0, hadsign = 0, ndig = 0, ovf = 0, d;
            unsigned long long u = 0, res;
            if (fc == 'p') size = sizeof(void *) > sizeof(int) ? 1 : 0;
            c = _nnf_inc(&in);
            if (c < 0) _NNF_INPUT_ERROR();
            if (c == '-' || c == '+') {
                neg = c == '-';
                hadsign = 1;
                if (width > 0) --width;
                c = _nnf_inc(&in);
            }
            if (width != 0 && c == '0') {
                if (width > 0) --width;
                ndig++;
                c = _nnf_inc(&in);
                if (width != 0 && (c | 32) == 'x') {
                    if (base == 0) base = 16;
                    if (base == 16) { if (width > 0) --width; c = _nnf_inc(&in); }
                } else if (width != 0 && (c | 32) == 'b' && (base == 2 || base == 0)) {
                    base = 2;
                    if (width > 0) --width;
                    c = _nnf_inc(&in);
                } else if (base == 0) base = 8;
            }
            if (base == 0) base = 10;
            while (c >= 0 && width != 0) {
                d = _nnf_digval(c);
                if (d >= base) break;
                if (u > (_NNF_ULLONG_MAX - (unsigned)d) / (unsigned)base) ovf = 1;
                else u = u * (unsigned)base + (unsigned)d;
                ndig++;
                if (width > 0) --width;
                c = _nnf_inc(&in);
            }
            if (!ndig) {
                /* %p also reads "(nil)" */
                if (fc == 'p' && !hadsign && (width < 0 || width >= 5) && c == '(' && (in.p[0] | 32) == 'n' && (in.p[1] | 32) == 'i'
                    && (in.p[2] | 32) == 'l' && in.p[3] == ')') { in.p += 4; u = 0; neg = 0; }
                else { _nnf_unc(&in, c); _NNF_CONV_ERROR(); }
            } else _nnf_unc(&in, c);
            /* strtoll / strtoull semantics on the collected digits */
            if (is_signed) {
                unsigned long long lim = neg ? (unsigned long long)_NNF_LLONG_MAX + 1 : (unsigned long long)_NNF_LLONG_MAX;
                if (ovf || u > lim) { errno = ERANGE; res = neg ? (unsigned long long)_NNF_LLONG_MIN : (unsigned long long)_NNF_LLONG_MAX; }
                else res = neg ? 0 - u : u;
            } else {
                if (ovf) { errno = ERANGE; res = _NNF_ULLONG_MAX; }
                else res = neg ? 0 - u : u;
            }
            if (!suppress) {
                dst = va_arg(ap, void *);
                if (fc == 'p') *(void **)dst = (void *)(uintptr_t)res;
                else if (size == 2) *(unsigned long long *)dst = res;
                else if (size == 1) *(unsigned long *)dst = (unsigned long)res;
                else if (size == -1) *(unsigned short *)dst = (unsigned short)res;
                else if (size == -2) *(unsigned char *)dst = (unsigned char)res;
                else *(unsigned int *)dst = (unsigned int)res;
                done++;
            }
            break;
        }
        case 'e': case 'E': case 'f': case 'F': case 'g': case 'G': case 'a': case 'A': {
            const unsigned char *start;
            char tmp[1100];
            int got_digit = 0, got_dot = 0, got_e = 0, hex = 0, prev = 0, simple = 0, got_sign = 0;
            size_t len;
            char *end;
            double v;
            uint32_t fnan = 0;
            c = _nnf_inc(&in);
            if (width > 0) --width;
            if (c < 0) _NNF_INPUT_ERROR();
            start = in.p - 1;
            if (c == '-' || c == '+') {
                got_sign = 1;
                if (width == 0 || (c = _nnf_inc(&in)) < 0) _NNF_CONV_ERROR();
                if (width > 0) --width;
            }
            if ((c | 32) == 'n') {
                if (width == 0 || (c = _nnf_inc(&in)) < 0 || (c | 32) != 'a') _NNF_CONV_ERROR();
                if (width > 0) --width;
                if (width == 0 || (c = _nnf_inc(&in)) < 0 || (c | 32) != 'n') _NNF_CONV_ERROR();
                if (width > 0) --width;
                simple = 1;
            } else if ((c | 32) == 'i') {
                if (width == 0 || (c = _nnf_inc(&in)) < 0 || (c | 32) != 'n') _NNF_CONV_ERROR();
                if (width > 0) --width;
                if (width == 0 || (c = _nnf_inc(&in)) < 0 || (c | 32) != 'f') _NNF_CONV_ERROR();
                if (width > 0) --width;
                if (width != 0 && (c = _nnf_inc(&in)) >= 0) {
                    if ((c | 32) == 'i') {
                        static const char rest[] = "nity";
                        int k;
                        if (width > 0) --width;
                        for (k = 0; k < 4; k++) {
                            if (width == 0 || (c = _nnf_inc(&in)) < 0 || (c | 32) != rest[k]) _NNF_CONV_ERROR();
                            if (width > 0) --width;
                        }
                    } else _nnf_unc(&in, c);
                }
                simple = 1;
            }
            if (!simple) {
                if (width != 0 && c == '0') {
                    prev = c;
                    c = _nnf_inc(&in);
                    if (width > 0) --width;
                    if (width != 0 && (c | 32) == 'x') {
                        hex = 1;
                        prev = 'x';
                        c = _nnf_inc(&in);
                        if (width > 0) --width;
                    } else got_digit = 1;
                }
                for (;;) {
                    int ec = hex ? 'p' : 'e';
                    if (_nnf_isdigit(c)) got_digit = 1;
                    else if (!got_e && hex && _nnf_digval(c) < 16) got_digit = 1;
                    else if (got_e && (prev | 32) == ec && (c == '-' || c == '+')) { }
                    else if (got_digit && !got_e && (c | 32) == ec) got_e = got_dot = 1;
                    else if (!got_dot && c == '.') got_dot = 1;
                    else { _nnf_unc(&in, c); break; }
                    prev = c;
                    if (width == 0 || (c = _nnf_inc(&in)) < 0) break;
                    if (width > 0) --width;
                }
                /* nothing after the sign, or a bare "0x": glibc rejects these before converting */
                if (in.p - start == got_sign || (hex && in.p - start == 2 + got_sign)) _NNF_CONV_ERROR();
            }
            /* convert exactly the characters read (a NUL-terminated copy; the scan never accepts a
               character that would let strtod read on past the field, except for an over-long field) */
            len = (size_t)(in.p - start);
            if (len < sizeof tmp) {
                size_t k;
                for (k = 0; k < len; k++) tmp[k] = (char)start[k];
                tmp[len] = 0;
                v = _nnf_floatscan(tmp, &end, size == 0 ? 0 : 1, &fnan);
                if (end == tmp) _NNF_CONV_ERROR();
            } else {
                v = _nnf_floatscan((const char *)start, &end, size == 0 ? 0 : 1, &fnan);
                if (end == (const char *)start) _NNF_CONV_ERROR();
            }
            if (!suppress) {
                dst = va_arg(ap, void *);
                if (size == 2) _nnf_store_ld(dst, v);
                else if (size == 1) *(double *)dst = v;
                else if (fnan) *(uint32_t *)dst = fnan;
                else *(float *)dst = (float)v;
                done++;
            }
            break;
        }
        default:
            _NNF_CONV_ERROR();
        }
    }
out:
    va_end(ap);
    return done;
#undef _NNF_INPUT_ERROR
#undef _NNF_CONV_ERROR
}

int NOVA_NUMFMT_NAME(sscanf)(const char *str, const char *fmt, ...)
{
    va_list ap; int r;
    va_start(ap, fmt); r = NOVA_NUMFMT_NAME(vsscanf)(str, fmt, ap); va_end(ap);
    return r;
}
