/* C counterpart of bench/programs/dict_set_100k.nova: 100k string-keyed inserts, then 100k lookups.
   Open addressing with FNV-1a, keys owned by the table, as a NOVA dict does. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
typedef struct { char* k; int64_t v; } Ent;
static Ent* tab; static size_t cap = 16, used = 0;
static uint64_t h(const char* s) { uint64_t x = 1469598103934665603ULL; while (*s) { x ^= (unsigned char)*s++; x *= 1099511628211ULL; } return x; }
static void put(char* k, int64_t v);
static void grow(void) {
    Ent* old = tab; size_t oc = cap; cap *= 2; tab = calloc(cap, sizeof(Ent)); used = 0;
    for (size_t i = 0; i < oc; i++) if (old[i].k) put(old[i].k, old[i].v);
    free(old);
}
static void put(char* k, int64_t v) {
    if ((used + 1) * 4 > cap * 3) grow();
    size_t i = h(k) & (cap - 1);
    while (tab[i].k) { if (!strcmp(tab[i].k, k)) { tab[i].v = v; free(k); return; } i = (i + 1) & (cap - 1); }
    tab[i].k = k; tab[i].v = v; used++;
}
static int64_t get(const char* k) {
    size_t i = h(k) & (cap - 1);
    while (tab[i].k) { if (!strcmp(tab[i].k, k)) return tab[i].v; i = (i + 1) & (cap - 1); }
    return 0;
}
int main(void) {
    tab = calloc(cap, sizeof(Ent));
    char buf[32];
    for (int64_t i = 0; i < 100000; i++) { snprintf(buf, sizeof buf, "%lld", (long long)i); put(strdup(buf), i * 2); }
    int64_t total = 0;
    for (int64_t j = 0; j < 100000; j++) { snprintf(buf, sizeof buf, "%lld", (long long)j); total += get(buf); }
    printf("BENCH dict_set_100k check=%lld\n", (long long)total);
    return 0;
}
