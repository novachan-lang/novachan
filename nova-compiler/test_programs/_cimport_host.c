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
