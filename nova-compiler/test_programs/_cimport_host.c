/* C side of cimport_test.nova (roadmap B.1). */
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <stdio.h>
#include "_cimport_host.h"
struct cih_box { int v; };
int cih_add(int a, int b) { return a + b; }
cih_count cih_mul(cih_long a, cih_long b) { return a * b; }
double cih_half(double x) { return x / 2.0; }
long cih_strlen(const char *s) { return (long)strlen(s); }
cih_box *cih_box_new(int v) { cih_box *b = malloc(sizeof *b); b->v = v; return b; }
int cih_box_get(const cih_box *b) { return b->v; }
void cih_box_free(cih_box *b) { free(b); }
int cih_make(cih_box **out, int v) { if (!out) return -1; *out = cih_box_new(v); return 0; }
int cih_neg(void) { return -5; }
const char *cih_greeting(void) { return "hello from C"; }
unsigned int cih_umax(void) { return 4294967295u; }
int cih_printf(const char *fmt, ...) { (void)fmt; return 0; }
float cih_f32(float x) { return x; }

double cih_pt_len2(cih_pt p) { return p.x * p.x + p.y * p.y; }
cih_pt cih_pt_add(cih_pt a, cih_pt b) { cih_pt r = { a.x + b.x, a.y + b.y }; return r; }
void cih_pt_scale(cih_pt *p, double k) { p->x *= k; p->y *= k; }
long long cih_span_width(cih_span s) { return s.hi - s.lo + (s.label ? 1000 : 0); }
cih_span cih_span_make(long long lo, long long hi) { cih_span s = { lo, hi, "made" }; return s; }
int cih_mixed_a(struct cih_mixed m) { return m.a; }
int cih_apply(int (*f)(int), int v) { return f(v) + 1; }
struct cih_mixed cih_mixed_make(int a, double b) { struct cih_mixed m = { a, b }; return m; }
cih_rec cih_rec_make(short id, float w) { cih_rec r = { id, 3, w, "rec" }; return r; }
float cih_rec_w2(cih_rec r) { return r.w * 2.0f + r.flags + r.id; }
