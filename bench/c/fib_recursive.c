/* C counterpart of bench/programs/fib_recursive.nova. */
#include <stdio.h>
#include <stdint.h>
static int64_t fib(int64_t n) { return n < 2 ? n : fib(n - 1) + fib(n - 2); }
int main(void) { printf("BENCH fib_recursive check=%lld\n", (long long)fib(34)); return 0; }
