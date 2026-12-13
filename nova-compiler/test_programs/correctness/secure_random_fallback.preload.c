/* Makes the OS random source fail for this test: /dev/urandom cannot be opened and the
   getrandom/getentropy calls report ENOSYS. Everything else goes to the real libc. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>

static int is_rand(const char* p) { return p && (!strcmp(p, "/dev/urandom") || !strcmp(p, "/dev/random")); }

FILE* fopen(const char* p, const char* m) {
    static FILE* (*real)(const char*, const char*);
    if (is_rand(p)) { errno = ENOENT; return NULL; }
    if (!real) real = (FILE* (*)(const char*, const char*))dlsym(RTLD_NEXT, "fopen");
    return real(p, m);
}
FILE* fopen64(const char* p, const char* m) { return fopen(p, m); }

static int open_common(const char* sym, int dirfd, const char* p, int fl, mode_t md) {
    if (is_rand(p)) { errno = ENOENT; return -1; }
    if (dirfd == -999) {
        int (*real)(const char*, int, ...) = (int (*)(const char*, int, ...))dlsym(RTLD_NEXT, sym);
        return real(p, fl, md);
    }
    int (*real)(int, const char*, int, ...) = (int (*)(int, const char*, int, ...))dlsym(RTLD_NEXT, sym);
    return real(dirfd, p, fl, md);
}
static mode_t mode_arg(int fl, va_list ap) { return (fl & O_CREAT) ? (mode_t)va_arg(ap, int) : 0; }
int open(const char* p, int fl, ...) { va_list ap; va_start(ap, fl); mode_t m = mode_arg(fl, ap); va_end(ap); return open_common("open", -999, p, fl, m); }
int open64(const char* p, int fl, ...) { va_list ap; va_start(ap, fl); mode_t m = mode_arg(fl, ap); va_end(ap); return open_common("open64", -999, p, fl, m); }
int openat(int d, const char* p, int fl, ...) { va_list ap; va_start(ap, fl); mode_t m = mode_arg(fl, ap); va_end(ap); return open_common("openat", d, p, fl, m); }

ssize_t getrandom(void* b, size_t n, unsigned f) { (void)b; (void)n; (void)f; errno = ENOSYS; return -1; }
int getentropy(void* b, size_t n) { (void)b; (void)n; errno = ENOSYS; return -1; }
