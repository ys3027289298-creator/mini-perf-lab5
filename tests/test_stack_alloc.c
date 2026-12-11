/*
 * test_stack_alloc.c —— 批量压/弹热路径“不申请额外内存”的链接期证据。
 *
 * 与 lab5 既有分配拦截同一口径：拦截 malloc/calloc/realloc/free，
 * 只在被测 p5_stack_push_batch / p5_stack_drain / p5_stack_pop_batch 窗口内计数。
 * 合格标准：分配次数 == 0 且累计字节 == 0 且最大块 == 0（所有档位）。
 * 输入缓冲、栈缓冲、输出窗口全部在计数窗口外准备。
 *
 * 用法： ./build/plain/test_stack_alloc
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>
#include "perf5.h"
#include "p5stack.h"

static long g_alloc_count = 0;
static long g_total_bytes = 0;
static size_t g_max_block = 0;
static int g_tracking = 0;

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

static int check_tier(size_t n) {
    int *buf = (int *)malloc(n * sizeof(int));
    int *src = (int *)malloc(n * sizeof(int));
    int *ws  = (int *)malloc(P5_STACK_WINDOW * sizeof(int));
    for (size_t i = 0; i < n; i++) src[i] = (int)i;
    p5_stack s; p5_stack_init(&s, buf, n);

    g_alloc_count = 0; g_total_bytes = 0; g_max_block = 0; g_tracking = 1;
    size_t pushed = p5_stack_push_batch(&s, src, n);       /* 被测窗口 */
    size_t popped = p5_stack_drain(&s, ws, P5_STACK_WINDOW);
    size_t extra  = p5_stack_pop_batch(&s, ws, 1);         /* 空栈，应 0 */
    g_tracking = 0;

    int correct = (pushed == n && popped == n && extra == 0);
    int no_alloc = (g_alloc_count == 0 && g_total_bytes == 0 && g_max_block == 0);
    printf("tier n=%-9zu pushed=%-9zu popped=%-9zu allocs=%-3ld bytes=%-4ld "
           "maxblock=%-3zu => %s\n",
           n, pushed, popped, g_alloc_count, g_total_bytes, g_max_block,
           (correct && no_alloc) ? "PASS" : "FAIL");
    free(buf); free(src); free(ws);
    return correct && no_alloc;
}

int main(void) {
    setbuf(stdout, NULL);
    int ok = 1;
    size_t sizes[] = {0, 1, 80000, 100000, 1000000, 10000000};
    for (size_t i = 0; i < sizeof sizes / sizeof sizes[0]; i++)
        ok &= check_tier(sizes[i]);
    printf("\n%s\n", ok ? "STACK ALLOC TEST ALL PASS" : "STACK ALLOC TEST FAILURE");
    return ok ? 0 : 1;
}
