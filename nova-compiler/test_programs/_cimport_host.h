/* Header for cimport_test.nova (roadmap B.1: `import c` reads this through clang). */
#ifndef CIMPORT_HOST_H
#define CIMPORT_HOST_H
#define CIH_ANSWER 42
#define CIH_MASK 0x1F
#define CIH_NEG (-7)
#define CIH_BIG 4000000000UL
#define CIH_MACRO(x) ((x) + 1)
typedef long cih_long;
typedef cih_long cih_count;
typedef struct cih_box cih_box;
enum cih_color { CIH_RED, CIH_GREEN = 5, CIH_BLUE };
int cih_add(int a, int b);
cih_count cih_mul(cih_long a, cih_long b);
double cih_half(double x);
long cih_strlen(const char *s);
cih_box *cih_box_new(int v);
int cih_box_get(const cih_box *b);
void cih_box_free(cih_box *b);
int cih_make(cih_box **out, int v);
int cih_neg(void);
const char *cih_greeting(void);
unsigned int cih_umax(void);
int cih_printf(const char *fmt, ...);
float cih_f32(float x);
/* B.2: structs whose fields are all 8 bytes, passed by value, by pointer and returned */
typedef struct { double x; double y; } cih_pt;
typedef struct cih_span { long long lo; long long hi; const char *label; } cih_span;
struct cih_mixed { int a; double b; };
double cih_pt_len2(cih_pt p);
cih_pt cih_pt_add(cih_pt a, cih_pt b);
void cih_pt_scale(cih_pt *p, double k);
long long cih_span_width(cih_span s);
cih_span cih_span_make(long long lo, long long hi);
int cih_mixed_a(struct cih_mixed m);
/* B.2: smaller fields and float go through a generated C shim */
typedef struct { short id; unsigned char flags; float w; const char *name; } cih_rec;
struct cih_mixed cih_mixed_make(int a, double b);
cih_rec cih_rec_make(short id, float w);
float cih_rec_w2(cih_rec r);
/* B.2: a callback, given a @cdecl NOVA function through fn_ptr */
int cih_apply(int (*f)(int), int v);
#endif
