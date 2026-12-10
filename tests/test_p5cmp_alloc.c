/*
 * test_p5cmp_alloc.c — 快比过程“不申请额外内存”的链接期证据（验收第 7 条）。
 *
 * 与 tests/test_hash_alloc.c 同一口径：拦截 malloc/calloc/realloc/free，
 * 只在被测 p5_cmp_code / p5_cmp_batch 调用窗口内计数。
 *
 * 合格标准（所有档位，含 1 MiB 单块、100 MiB 单块与 1 MiB 批量）：
 *   分配次数 == 0 且累计字节 == 0 且最大块 == 0。
 * 内核只有寄存器/栈上的向量与循环变量，堆占用恒为 O(0)，与块长无关。
 * 输入缓冲与描述符数组全部在计数窗口外准备。
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>
#include <stdint.h>
#include "perf5.h"

static long g_alloc_count = 0;
static long g_total_bytes = 0;
static size_t g_max_block = 0;
static int g_tracking = 0;

/* 真实分配器符号（glibc 提供 __libc_* 兜底，避免 dlsym 自循环）。 */
extern void *__libc_malloc(size_t);
extern void *__libc_calloc(size_t, size_t);
extern void *__libc_realloc(void *, size_t);
extern void __libc_free(void *);

void *malloc(size_t n) {
    if (g_tracking) { g_alloc_count++; g_total_bytes += (long)n;
                     if (n > g_max_block) g_max_block = n; }
    return __libc_malloc(n);
}
void *calloc(size_t a, size_t b) {
    size_t n = a * b;
    if (g_tracking) { g_alloc_count++; g_total_bytes += (long)n;
                     if (n > g_max_block) g_max_block = n; }
    return __libc_calloc(a, b);
}
void *realloc(void *p, size_t n) {
    if (g_tracking) { g_alloc_count++; g_total_bytes += (long)n;
                     if (n > g_max_block) g_max_block = n; }
    return __libc_realloc(p, n);
}
void free(void *p) { __libc_free(p); }

static int check_single(size_t n) {
    unsigned char *a = (unsigned char *)malloc(n ? n : 1);   /* 窗口外 */
    unsigned char *b = (unsigned char *)malloc(n ? n : 1);
    for (size_t i = 0; i < n; i++) {
        unsigned char v = (unsigned char)((i * 131 + 7) & 0xff);
        a[i] = v; b[i] = v;
    }

    g_alloc_count = 0; g_total_bytes = 0; g_max_block = 0; g_tracking = 1;
    long code = p5_cmp_code(a, b, n);                       /* 被测窗口 */
    g_tracking = 0;

    int correct = (code == 0);
    int no_alloc = (g_alloc_count == 0 && g_total_bytes == 0 && g_max_block == 0);
    printf("single n=%-8zu code=%ld allocs=%-3ld bytes=%-5ld maxblock=%-6zu "
           "correct=%s => %s\n",
           n, code, g_alloc_count, g_total_bytes, g_max_block,
           correct ? "yes" : "NO", (correct && no_alloc) ? "PASS" : "FAIL");
    free(a); free(b);
    return correct && no_alloc;
}

static int check_batch(void) {
    enum { N = 128, K = 8192 };   /* 128 × 8 KiB = 1 MiB */
    const void *aa[N]; const void *bb[N]; size_t ll[N]; long codes[N];
    unsigned char *stA[N], *stB[N];

    for (int i = 0; i < N; i++) {
        stA[i] = (unsigned char *)malloc(K);
        stB[i] = (unsigned char *)malloc(K);
        for (int j = 0; j < K; j++) {
            unsigned char v = (unsigned char)((i * 13 + j * 7) & 0xff);
            stA[i][j] = v; stB[i][j] = v;
        }
        if (i == 7) stB[i][K - 1] ^= 0x01;   /* 一条有差异，验证结果仍正确 */
        aa[i] = stA[i]; bb[i] = stB[i]; ll[i] = K;
    }

    g_alloc_count = 0; g_total_bytes = 0; g_max_block = 0; g_tracking = 1;
    size_t total = p5_cmp_batch(aa, bb, ll, N, codes);      /* 被测窗口 */
    g_tracking = 0;

    int correct = (total == (size_t)N * K && codes[7] == (long)K &&
                   codes[0] == 0 && codes[N - 1] == 0);
    int no_alloc = (g_alloc_count == 0 && g_total_bytes == 0 && g_max_block == 0);
    printf("batch  pairs=%-4d total=%-8zu allocs=%-3ld bytes=%-5ld maxblock=%-6zu "
           "correct=%s => %s\n",
           N, total, g_alloc_count, g_total_bytes, g_max_block,
           correct ? "yes" : "NO", (correct && no_alloc) ? "PASS" : "FAIL");
    for (int i = 0; i < N; i++) { free(stA[i]); free(stB[i]); }
    return correct && no_alloc;
}

int main(void) {
    setbuf(stdout, NULL);
    int ok = 1;
    size_t sizes[] = {0, 1, 63, 64, 65, 4096, 1048576, 100u << 20};
    for (size_t i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++)
        ok &= check_single(sizes[i]);
    ok &= check_batch();
    printf("\n%s\n", ok ? "ALLOC TEST ALL PASS" : "ALLOC TEST FAILURE");
    return ok ? 0 : 1;
}
