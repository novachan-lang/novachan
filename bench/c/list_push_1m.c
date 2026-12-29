/* C counterpart of bench/programs/list_push_1m.nova: push 1M ints to a growable array, sum, free. */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
static int64_t build(long n) {
    long cap = 8, len = 0; int64_t* xs = malloc(cap * sizeof(int64_t));
    for (long i = 0; i < n; i++) { if (len == cap) { cap *= 2; xs = realloc(xs, cap * sizeof(int64_t)); } xs[len++] = i; }
    int64_t total = 0; for (long j = 0; j < len; j++) total += xs[j];
    free(xs); return total;
}
int main(void) { printf("BENCH list_push_1m check=%lld\n", (long long)build(1000000)); return 0; }
