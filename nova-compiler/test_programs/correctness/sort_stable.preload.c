/* Replaces libc qsort with a heap sort: a correct but UNSTABLE sort, like the qsort of several
   other C libraries (glibc's happens to be a merge sort). A runtime sort that relies on qsort keeping
   equal elements in input order then shows it here on Linux too. */
#include <stddef.h>
#include <string.h>

static void swp(char* a, char* b, size_t w) {
    char t[64];
    while (w) { size_t k = w < sizeof t ? w : sizeof t; memcpy(t, a, k); memcpy(a, b, k); memcpy(b, t, k); a += k; b += k; w -= k; }
}
static void sift(char* b, size_t i, size_t n, size_t w, int (*c)(const void*, const void*)) {
    for (;;) {
        size_t l = 2 * i + 1, m = i;
        if (l < n && c(b + l * w, b + m * w) > 0) m = l;
        if (l + 1 < n && c(b + (l + 1) * w, b + m * w) > 0) m = l + 1;
        if (m == i) return;
        swp(b + i * w, b + m * w, w);
        i = m;
    }
}
void qsort(void* base, size_t n, size_t w, int (*c)(const void*, const void*)) {
    char* b = (char*)base;
    if (n < 2) return;
    for (size_t i = n / 2; i-- > 0;) sift(b, i, n, w, c);
    for (size_t e = n - 1; e > 0; e--) { swp(b, b + e * w, w); sift(b, 0, e, w, c); }
}
