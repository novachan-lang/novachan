/* C counterpart of bench/programs/string_concat_10k.nova: append "x" 10,000 times to a growable string. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int main(void) {
    size_t cap = 16, len = 0; char* s = malloc(cap); s[0] = 0;
    for (int i = 0; i < 10000; i++) { if (len + 2 > cap) { cap *= 2; s = realloc(s, cap); } s[len++] = 'x'; s[len] = 0; }
    printf("BENCH string_concat_10k check=%zu\n", strlen(s));
    return 0;
}
