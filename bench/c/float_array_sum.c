/* C counterpart of bench/programs/float_array_sum.nova: a 2M growable double array, summed 50 times. */
#include <stdio.h>
#include <stdlib.h>
int main(void) {
    long n = 2000000, cap = 8, len = 0; double* xs = malloc(cap * sizeof(double));
    for (long i = 0; i < n; i++) { if (len == cap) { cap *= 2; xs = realloc(xs, cap * sizeof(double)); } xs[len++] = i * 1.5; }
    double total = 0.0;
    for (int r = 0; r < 50; r++) { double s = 0.0; for (long j = 0; j < n; j++) s += xs[j]; total += s; }
    printf("BENCH float_array_sum check=%lld\n", (long long)total);
    return 0;
}
