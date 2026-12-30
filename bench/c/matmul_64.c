/* C counterpart of bench/programs/matmul_64.nova: 200 products of two 64x64 double matrices (i-k-j order). */
#include <stdio.h>
#include <stdlib.h>
#define N 64
int main(void) {
    static double A[N][N], B[N][N], C[N][N];
    for (int i = 0; i < N; i++) for (int j = 0; j < N; j++) { A[i][j] = (i + 2 * j) % 7; B[i][j] = (3 * i + j) % 5; }
    for (int r = 0; r < 200; r++) {
        for (int i = 0; i < N; i++) for (int j = 0; j < N; j++) C[i][j] = 0;
        for (int i = 0; i < N; i++) for (int k = 0; k < N; k++) { double a = A[i][k]; for (int j = 0; j < N; j++) C[i][j] += a * B[k][j]; }
    }
    double t = 0; for (int i = 0; i < N; i++) for (int j = 0; j < N; j++) t += C[i][j];
    printf("BENCH matmul_64 check=%lld\n", (long long)t);
    return 0;
}
