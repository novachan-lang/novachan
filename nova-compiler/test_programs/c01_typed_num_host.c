/* C host for c01_typed_num_golden.nova (C-01 §8.103): calls the golden's @cdecl functions through
   their true C prototypes, as a C library would. Each tn_c_* takes plain int64/double (the NOVA
   extern ABI) and narrows to the declared C type before the call. */
#include <stdint.h>

extern double  tn_mul_i8__cdecl(double x, int8_t k);
extern double  tn_mul_u16__cdecl(double x, uint16_t k);
extern double  tn_mul_i32__cdecl(double x, int32_t k);
extern double  tn_mul_i64__cdecl(double x, int64_t k);
extern double  tn_mul_u64__cdecl(double x, uint64_t k);
extern double  tn_add_usize__cdecl(double x, uint64_t k);
extern double  tn_sub_isize__cdecl(double x, int64_t k);
extern float   tn_mul_f32_u32__cdecl(float x, uint32_t k);
extern double  tn_div_u64_rev__cdecl(double x, uint64_t k);
extern int64_t tn_twice_i64__cdecl(int64_t k);
extern uint64_t tn_twice_u64__cdecl(uint64_t k);
extern int32_t tn_twice_i32__cdecl(int32_t k);

double  tn_c_mul_i8(double x, int64_t k)     { return tn_mul_i8__cdecl(x, (int8_t)k); }
double  tn_c_mul_u16(double x, int64_t k)    { return tn_mul_u16__cdecl(x, (uint16_t)k); }
double  tn_c_mul_i32(double x, int64_t k)    { return tn_mul_i32__cdecl(x, (int32_t)k); }
double  tn_c_mul_i64(double x, int64_t k)    { return tn_mul_i64__cdecl(x, k); }
double  tn_c_mul_u64(double x, int64_t k)    { return tn_mul_u64__cdecl(x, (uint64_t)k); }
double  tn_c_add_usize(double x, int64_t k)  { return tn_add_usize__cdecl(x, (uint64_t)k); }
double  tn_c_sub_isize(double x, int64_t k)  { return tn_sub_isize__cdecl(x, k); }
double  tn_c_mul_f32_u32(double x, int64_t k){ return (double)tn_mul_f32_u32__cdecl((float)x, (uint32_t)k); }
double  tn_c_div_u64_rev(double x, int64_t k){ return tn_div_u64_rev__cdecl(x, (uint64_t)k); }
int64_t tn_c_twice_i64(int64_t k)            { return tn_twice_i64__cdecl(k); }
int64_t tn_c_twice_u64(int64_t k)            { return (int64_t)tn_twice_u64__cdecl((uint64_t)k); }
int64_t tn_c_twice_i32(int64_t k)            { return (int64_t)tn_twice_i32__cdecl((int32_t)k); }
