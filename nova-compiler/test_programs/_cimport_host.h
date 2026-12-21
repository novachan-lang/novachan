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
#endif
