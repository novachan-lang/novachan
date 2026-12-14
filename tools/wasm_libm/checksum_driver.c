/* Used by tools/check_wasm_runtime.py --node. Computes an FNV-1a checksum of each libm function's
   result bits over a deterministic input stream. Built twice from the same source: for wasm32
   (F(f) = f, linked against the real wasm runtime object, run under node) and natively (-DNATIVE,
   F(f) = nlm_f, linked against a native build of nova_wasm_libm.c, whose accuracy ulp_test.c
   measures). Equal checksums show the wasm code computes exactly what was measured. */
#include <stdint.h>
#ifdef NATIVE
#define F(f) nlm_##f
#else
#define F(f) f
#endif
#define D1(f) double F(f)(double);
#define D2(f) double F(f)(double,double);
D1(acos)D1(asin)D1(atan)D2(atan2)D1(cbrt)D1(ceil)D2(copysign)D1(cos)D1(cosh)D1(erf)D1(exp)D1(fabs)D1(floor)
double F(fma)(double,double,double);
D2(fmax)D2(fmin)D2(hypot)D1(lgamma)D1(log)D1(log10)D1(log2)D2(nextafter)D2(pow)D1(round)D1(sin)D1(sinh)D1(sqrt)D1(tan)D1(tanh)
static uint64_t st;
static uint64_t rnd(void) { st ^= st << 13; st ^= st >> 7; st ^= st << 17; return st; }
static double bits(uint64_t u) { union { uint64_t u; double d; } c; c.u = u; return c.d; }
static uint64_t ub(double d) { union { uint64_t u; double d; } c; c.d = d; if (d != d) return 0x7ff8000000000000ULL; return c.u; }
/* mixture: raw bit patterns, and "reasonable" magnitudes (exponent in [-40, 40]) */
static double gen(void) { uint64_t r = rnd(); if (r & 1) return bits(rnd()); uint64_t e = (uint64_t)(1023 - 40 + (rnd() % 81)); return bits((r & 0x800fffffffffffffULL) | (e << 52)); }
__attribute__((export_name("checksum")))
uint64_t checksum(int fid, int n) {
  uint64_t h = 1469598103934665603ULL; st = 0x2545F4914F6CDD1DULL + (uint64_t)fid;
  for (int i = 0; i < n; i++) {
    double x = gen(), y = gen(), z = gen(), r;
    switch (fid) {
    case 0: r = F(acos)(x); break; case 1: r = F(asin)(x); break; case 2: r = F(atan)(x); break; case 3: r = F(atan2)(x, y); break;
    case 4: r = F(cbrt)(x); break; case 5: r = F(ceil)(x); break; case 6: r = F(copysign)(x, y); break; case 7: r = F(cos)(x); break;
    case 8: r = F(cosh)(x); break; case 9: r = F(erf)(x); break; case 10: r = F(exp)(x); break; case 11: r = F(fabs)(x); break;
    case 12: r = F(floor)(x); break; case 13: r = F(fma)(x, y, z); break; case 14: r = F(fmax)(x, y); break; case 15: r = F(fmin)(x, y); break;
    case 16: r = F(hypot)(x, y); break; case 17: r = F(lgamma)(x); break; case 18: r = F(log)(x); break; case 19: r = F(log10)(x); break;
    case 20: r = F(log2)(x); break; case 21: r = F(nextafter)(x, y); break; case 22: r = F(pow)(x, y); break; case 23: r = F(round)(x); break;
    case 24: r = F(sin)(x); break; case 25: r = F(sinh)(x); break; case 26: r = F(sqrt)(x); break; case 27: r = F(tan)(x); break;
    default: r = F(tanh)(x); break; }
    h = (h ^ ub(r)) * 1099511628211ULL;
  }
  return h;
}
#ifdef NATIVE
#include <stdio.h>
#ifndef CHECKSUM_N
#define CHECKSUM_N 100000
#endif
int main(void) { for (int f = 0; f < 29; f++) printf("%d %llu\n", f, (unsigned long long)checksum(f, CHECKSUM_N)); return 0; }
#endif
