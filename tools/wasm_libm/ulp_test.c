/* Accuracy test of nova-compiler/compiler/nova_wasm_libm.c, the wasm runtime's libm.
   Built NATIVELY by tools/check_wasm_runtime.py --libm-test: the libm is compiled with
   NOVA_LIBM_NAME(f)=nlm_##f and linked against this file and the host libm. For every function it
   measures the error of nlm_f against a long-double reference (glibc's *l functions; 64-bit mantissa
   on x86-64, 113-bit on aarch64, so the reference itself is ~2^-11 ulp or better), the distance to the
   host's double result, and whether special inputs (+-0, +-inf, NaN, +-1, +-denorm_min, +-DBL_MIN,
   +-DBL_MAX, all pairs of them for binary functions) give bit-identical results to the host.
   Output: one "RESULT" line per function and one "SPECIAL" line per special-input mismatch; the
   python checker applies the thresholds. Usage: ulp_test [N random inputs per function] */
#define _GNU_SOURCE
#include <math.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <float.h>
#define D1(f) double nlm_##f(double);
#define D2(f) double nlm_##f(double,double);
D1(acos)D1(asin)D1(atan)D2(atan2)D1(cbrt)D1(ceil)D2(copysign)D1(cos)D1(cosh)D1(erf)D1(exp)D1(fabs)D1(floor)
double nlm_fma(double,double,double);
D2(fmax)D2(fmin)D2(hypot)D1(lgamma)D1(log)D1(log10)D1(log2)D2(nextafter)D2(pow)D1(round)D1(sin)D1(sinh)D1(sqrt)D1(tan)D1(tanh)

static uint64_t s = 0x9E3779B97F4A7C15ULL;
static uint64_t rnd(void) { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return s; }
static double bits(uint64_t u) { double d; memcpy(&d, &u, 8); return d; }
static uint64_t ubits(double d) { uint64_t u; memcpy(&u, &d, 8); return u; }
static double unif(double a, double b) { return a + (b - a) * ((rnd() >> 11) * 0x1p-53); }
/* log-uniform magnitude in [2^lo, 2^hi), random sign if sg */
static double logu(int lo, int hi, int sg) { int e = lo + (int)(rnd() % (uint64_t)(hi - lo)); double m = 1.0 + (rnd() >> 12) * 0x1p-52; double r = ldexp(m, e); return (sg && (rnd() & 1)) ? -r : r; }
static double anyd(void) { return bits(rnd()); }

static const double SPEC[] = { 0.0, -0.0, INFINITY, -INFINITY, NAN, -NAN, 1.0, -1.0, 0x1p-1074, -0x1p-1074, DBL_MIN, -DBL_MIN, DBL_MAX, -DBL_MAX };
/* ordinary but hard inputs: counted in the ulp statistics only */
static const double HARD[] = { 2.0, -2.0, 0.5, -0.5, 3.0, -3.0, 0.25, 1.5, -1.5, 2.5, -2.5, 0x1.fffffffffffffp-1023, DBL_EPSILON, 1.0 - 0x1p-53, 1.0 + 0x1p-52, -1.0 - 0x1p-52,
  M_PI, -M_PI, M_PI_2, -M_PI_2, M_PI_4, 709.782712893384, 709.79, -745.1332191019411, -745.14, 710.5, -708.4, 1e300, -1e300, 1e-300, 0x1p1023, 0x1p-1022 * 0.5,
  0.49999999999999994, -0.49999999999999994, 4503599627370495.5, -4503599627370495.5, 4503599627370496.0, 9007199254740993.0, 0x1p52, 0x1p53, 0x1p63, 0x1p64,
  1e22, 6381956970095103.0 * 0x1p797, 0x1.6ac5b262ca1ffp+849, 22.0, 1e10, 0x1.921fb54442d18p+1023, 0.1, -0.1, 10.0, 100.0, -0.75, 0.75, 1024.0, -1075.0, -1074.0, 0.9999999999999999,
  710.4758600739439, -710.4758600739439, 20.0, 0.0625, -0.0625, 0.5493061443340548, 0x1p-26, 0x1p-27, 0.4375, 1.1875, 2.4375, 7.0/16, 11.0/16, 19.0/16 };
#define NHARD (int)(sizeof HARD / sizeof HARD[0])
#define NSPEC (int)(sizeof SPEC / sizeof SPEC[0])

static int same(double a, double b) { if (isnan(a) && isnan(b)) return 1; return ubits(a) == ubits(b); }
/* error of y in units of ulp(r) (r exact-ish, long double) */
static double ulperr(double y, long double r) {
  if (isnan(y) && isnan((double)r)) return 0;
  if (isnan(y) || isnan((double)r)) return 1e99;
  double rd = (double)r;
  if (same(y, rd)) return 0;
  if (isinf(y) || isinf(rd)) {   /* overflow boundary: measure against DBL_MAX + 1ulp */
    if (isinf(y) && !isinf(rd)) { long double big = (long double)DBL_MAX + 0x1p970L; return (double)(fabsl(copysignl(big, y) - r) / 0x1p971L); }
    return 1e99;
  }
  int e; frexp(rd == 0 ? 0x1p-1074 : rd, &e);
  double u = ldexp(1.0, e - 53); if (u < 0x1p-1074) u = 0x1p-1074;
  return (double)(fabsl((long double)y - r) / u);
}
static long long ulpdist(double a, double b) {
  if (same(a, b)) return 0; if (isnan(a) || isnan(b)) return 1LL << 62;
  int64_t ia = (int64_t)ubits(a), ib = (int64_t)ubits(b);
  if (ia < 0) ia = INT64_MIN - ia; if (ib < 0) ib = INT64_MIN - ib;
  long long d = ia - ib; return d < 0 ? -d : d;
}

typedef struct { const char* name; double maxerr; double maxerr_g; long long maxd; double wx, wy, wz; long n, nspec, specbad, diff; } St;
static void rec1(St* st, double x, double y, double z, double got, double glibc, long double ref, int isspec) {
  st->n++;
  double e = ulperr(got, ref), eg = ulperr(glibc, ref);
  long long d = ulpdist(got, glibc);
  if (d) st->diff++;
  if (e > st->maxerr) { st->maxerr = e; st->wx = x; st->wy = y; st->wz = z; }
  if (eg > st->maxerr_g) st->maxerr_g = eg;
  if (d > st->maxd) st->maxd = d;
  if (isspec) { st->nspec++; if (!same(got, glibc)) { st->specbad++; printf("SPECIAL %s %a %a %a got %a host %a\n", st->name, x, y, z, got, glibc); } }
}
static void report(St* st) {
  printf("RESULT %s n=%ld maxerr=%.6f host_maxerr=%.6f maxdist=%lld differ=%ld special=%ld specialbad=%ld worst=%a,%a,%a\n",
    st->name, st->n, st->maxerr, st->maxerr_g, st->maxd, st->diff, st->nspec, st->specbad, st->wx, st->wy, st->wz);
  fflush(stdout);
}

typedef double (*f1)(double); typedef long double (*l1)(long double);
typedef double (*f2)(double, double); typedef long double (*l2)(long double, long double);

static void t1(const char* nm, f1 mine, f1 g, l1 ref, long N, double (*gen)(int)) {
  St st = {0}; st.name = nm;
  for (int i = 0; i < NSPEC; i++) { double x = SPEC[i]; rec1(&st, x, 0, 0, mine(x), g(x), ref ? ref(x) : (long double)g(x), 1); }
  for (int i = 0; i < NHARD; i++) { double x = HARD[i]; rec1(&st, x, 0, 0, mine(x), g(x), ref ? ref(x) : (long double)g(x), 0); }
  for (long i = 0; i < N; i++) { double x = gen((int)(i % 8)); rec1(&st, x, 0, 0, mine(x), g(x), ref ? ref(x) : (long double)g(x), 0); }
  report(&st);
}
static void t2(const char* nm, f2 mine, f2 g, l2 ref, long N, void (*gen)(int, double*, double*)) {
  St st = {0}; st.name = nm;
  for (int i = 0; i < NSPEC; i++) for (int j = 0; j < NSPEC; j++) { double x = SPEC[i], y = SPEC[j]; rec1(&st, x, y, 0, mine(x, y), g(x, y), ref ? ref(x, y) : (long double)g(x, y), 1); }
  { double A[NSPEC + NHARD]; for (int i = 0; i < NSPEC; i++) A[i] = SPEC[i]; for (int i = 0; i < NHARD; i++) A[NSPEC + i] = HARD[i];
    for (int i = 0; i < NSPEC + NHARD; i++) for (int j = 0; j < NSPEC + NHARD; j++) if (i >= NSPEC || j >= NSPEC) { double x = A[i], y = A[j]; rec1(&st, x, y, 0, mine(x, y), g(x, y), ref ? ref(x, y) : (long double)g(x, y), 0); } }
  for (long i = 0; i < N; i++) { double x, y; gen((int)(i % 8), &x, &y); rec1(&st, x, y, 0, mine(x, y), g(x, y), ref ? ref(x, y) : (long double)g(x, y), 0); }
  report(&st);
}

/* generators: k selects a sub-distribution */
static double g_any(int k) { switch (k) { case 0: case 1: return anyd(); case 2: return unif(-10, 10); case 3: return logu(-1074, 1024, 1); case 4: return unif(-1, 1); case 5: return logu(-30, 30, 1); case 6: return unif(-800, 800); default: return logu(-60, 12, 1); } }
static double g_trig(int k) { switch (k) { case 0: return anyd(); case 1: return logu(20, 1024, 1); case 2: return unif(-10, 10); case 3: return logu(-1074, 1024, 1); case 4: return unif(-1e6, 1e6);
  case 5: { double n = floor(unif(-1e6, 1e6)); return n * M_PI_2 + unif(-1e-9, 1e-9); } case 6: return unif(-4, 4); default: return logu(-60, 60, 1); } }
static double g_unit(int k) { switch (k) { case 0: return anyd(); case 1: case 2: case 3: return unif(-1, 1); case 4: return logu(-1074, 0, 1); case 5: return copysign(1.0 - logu(-53, -1, 0), (rnd()&1)?1:-1); default: return unif(-1.01, 1.01); } }
static double g_pos(int k) { switch (k) { case 0: return anyd(); case 1: return logu(-1074, 1024, 0); case 2: return unif(0, 10); case 3: return 1.0 + unif(-1e-3, 1e-3); case 4: return 1.0 + unif(-0.1, 0.1); case 5: return logu(-1074, -1022, 0); case 6: return unif(0.5, 2); default: return logu(-60, 60, 0); } }
static double g_exp(int k) { switch (k) { case 0: return anyd(); case 1: return unif(-746, 710); case 2: return unif(-5, 5); case 3: return logu(-1074, 10, 1); case 4: return unif(-760, 760); case 5: return unif(705, 712); case 6: return unif(-750, -700); default: return logu(-60, 4, 1); } }
static double g_round(int k) { switch (k) { case 0: return anyd(); case 1: return floor(unif(-1e6, 1e6)) + 0.5; case 2: return unif(-10, 10); case 3: return logu(-1074, 1024, 1); case 4: return logu(50, 54, 1); case 5: return floor(logu(0, 52, 1)) + 0.5; default: return logu(-3, 60, 1); } }
static double g_lgam(int k) { switch (k) { case 0: return anyd(); case 1: return unif(-20, 20); case 2: return unif(0, 200); case 3: return logu(-1074, 1024, 1); case 4: return unif(0.5, 3.5); case 5: return logu(-60, 0, 1); default: return unif(0, 1e6); } }
static double g_erf(int k) { switch (k) { case 0: return anyd(); case 1: case 2: return unif(-6, 6); case 3: return logu(-1074, 4, 1); default: return unif(-1, 1); } }

static void gp_any(int k, double* x, double* y) { *x = g_any(k); *y = g_any((k + 3) % 8); }
static void gp_atan2(int k, double* x, double* y) { *x = g_any(k); *y = (k & 1) ? g_any(k) : *x * unif(0.5, 2); }
static void gp_hypot(int k, double* x, double* y) { switch (k) { case 0: *x = anyd(); *y = anyd(); break; case 1: *x = logu(500, 1024, 1); *y = logu(500, 1024, 1); break; case 2: *x = logu(-1074, -900, 1); *y = logu(-1074, -900, 1); break; case 3: *x = unif(-10, 10); *y = unif(-10, 10); break; case 4: *x = logu(-60, 60, 1); *y = *x * unif(-1e-8, 1e-8); break; default: *x = logu(-1074, 1024, 1); *y = logu(-1074, 1024, 1); } }
static void gp_pow(int k, double* x, double* y) { switch (k) {
  case 0: *x = anyd(); *y = anyd(); break;
  case 1: *x = g_pos(k); *y = unif(-100, 100); break;
  case 2: *x = unif(-10, 10); *y = floor(unif(-60, 60)); break;
  case 3: *x = 1.0 + unif(-1e-6, 1e-6); *y = logu(10, 60, 1); break;
  case 4: *x = logu(-1074, 1024, 0); *y = unif(-2, 2); break;
  case 5: *x = unif(0, 4); *y = unif(-1100, 1100); break;
  case 6: *x = -logu(-30, 30, 0); *y = floor(logu(0, 60, 1)); break;
  default: *x = unif(0.5, 2); *y = logu(-60, 12, 1); } }
static void gp_next(int k, double* x, double* y) { *x = g_any(k); switch (k) { case 0: *y = anyd(); break; case 1: *y = *x; break; case 2: *y = -*x; break; case 3: *y = INFINITY; break; case 4: *y = -INFINITY; break; case 5: *y = 0; break; default: *y = g_any(k); } }
static void gp_minmax(int k, double* x, double* y) { *x = g_any(k); *y = (k == 1) ? -*x : (k == 2 ? *x : g_any(k)); if (k == 3) *y = NAN; }

int main(int argc, char** argv) {
  long N = argc > 1 ? atol(argv[1]) : 2000000;
  printf("INFO N=%ld random inputs per function, %d special values, %d hard values\n", N, NSPEC, NHARD);
  t1("sin", nlm_sin, sin, sinl, N, g_trig); t1("cos", nlm_cos, cos, cosl, N, g_trig); t1("tan", nlm_tan, tan, tanl, N, g_trig);
  t1("asin", nlm_asin, asin, asinl, N, g_unit); t1("acos", nlm_acos, acos, acosl, N, g_unit); t1("atan", nlm_atan, atan, atanl, N, g_any);
  t2("atan2", nlm_atan2, atan2, atan2l, N, gp_atan2);
  t1("sinh", nlm_sinh, sinh, sinhl, N, g_exp); t1("cosh", nlm_cosh, cosh, coshl, N, g_exp); t1("tanh", nlm_tanh, tanh, tanhl, N, g_exp);
  t1("exp", nlm_exp, exp, expl, N, g_exp); t1("log", nlm_log, log, logl, N, g_pos); t1("log2", nlm_log2, log2, log2l, N, g_pos); t1("log10", nlm_log10, log10, log10l, N, g_pos);
  t2("pow", nlm_pow, pow, powl, N, gp_pow); t1("cbrt", nlm_cbrt, cbrt, cbrtl, N, g_any); t2("hypot", nlm_hypot, hypot, hypotl, N, gp_hypot);
  t1("erf", nlm_erf, erf, erfl, N, g_erf); t1("lgamma", nlm_lgamma, lgamma, lgammal, N, g_lgam);
  /* exact functions: reference = glibc (bit-identical required) */
  t1("sqrt", nlm_sqrt, sqrt, 0, N, g_pos); t1("ceil", nlm_ceil, ceil, 0, N, g_round); t1("floor", nlm_floor, floor, 0, N, g_round);
  t1("fabs", nlm_fabs, fabs, 0, N, g_any); t1("round", nlm_round, round, 0, N, g_round);
  t2("copysign", nlm_copysign, copysign, 0, N, gp_any); t2("fmax", nlm_fmax, fmax, 0, N, gp_minmax); t2("fmin", nlm_fmin, fmin, 0, N, gp_minmax);
  t2("nextafter", nlm_nextafter, nextafter, 0, N, gp_next);
  { /* fma: exact; compare bitwise to glibc's fma (correctly rounded) */
    St st = {0}; st.name = "fma";
    for (int i = 0; i < NSPEC; i++) for (int j = 0; j < NSPEC; j++) for (int k = 0; k < NSPEC; k++) { double x = SPEC[i], y = SPEC[j], z = SPEC[k]; rec1(&st, x, y, z, nlm_fma(x, y, z), fma(x, y, z), fma(x, y, z), 1); }
    for (long i = 0; i < N; i++) { double x, y, z; switch (i % 8) {
      case 0: x = anyd(); y = anyd(); z = anyd(); break;
      case 1: x = g_any(2); y = g_any(2); z = -(x * y); break;                 /* catastrophic cancellation */
      case 2: x = logu(-600, -400, 1); y = logu(-700, -500, 1); z = logu(-1074, -1000, 1); break;  /* subnormal results */
      case 3: x = logu(400, 600, 1); y = logu(400, 450, 1); z = logu(900, 1024, 1); break;  /* overflow */
      case 4: x = 1.0 + (rnd() >> 12) * 0x1p-52; y = 1.0 + (rnd() >> 12) * 0x1p-52; z = -1.0 - (rnd() >> 12) * 0x1p-52; break;
      case 5: x = g_any(5); y = g_any(5); z = x * y * unif(-1, 1) * 0x1p-60; break;
      case 6: x = logu(-1074, 1024, 1); y = logu(-1074, 1024, 1); z = logu(-1074, 1024, 1); break;
      default: x = logu(-540, -500, 1); y = logu(-540, -520, 1); z = -x * y; break; }
      double r = fma(x, y, z); rec1(&st, x, y, z, nlm_fma(x, y, z), r, r, 0); }
    report(&st);
  }
  return 0;
}
