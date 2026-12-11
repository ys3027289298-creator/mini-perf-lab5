/*
 * bench_stack.c —— 栈批量压/弹 C 层基准，各档硬门限判定，可选落 JSON。
 *
 * 口径与 tests/test_stack.c 一致，额外给出：
 *   - 逐条 vs 批量的绝对耗时与倍数；
 *   - 分块弹空（服务端窗口 8192）的耗时与逐条弹耗时；
 *   - 额外内存只统计库内窗口（32 KiB），与栈容量无关；
 *   - --json 输出机器可读报告（artifacts/stack_acceptance.json 的 gates/tiers）。
 *
 * 用法： ./build/plain/bench_stack [--json artifacts/stack_acceptance.json]
 * 退出码：硬门限（1e6<=300us、1e7<=3ms、1e6 倍数>=10、十档 LIFO）全过为 0。
 */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <stdint.h>
#include "perf5.h"
#include "p5stack.h"

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

typedef struct { p5_stack *s; const int *src; size_t n; int *ws; } ctx;

static double run_batch(void *p) {
    ctx *c = (ctx *)p; c->s->n = 0;
    p5_stack_push_batch(c->s, c->src, c->n); return 0;
}
static double run_each(void *p) {
    ctx *c = (ctx *)p; c->s->n = 0;
    p5_stack_push_each(c->s, c->src, c->n); return 0;
}
static double run_drain(void *p) {
    ctx *c = (ctx *)p; c->s->n = c->n;
    p5_stack_drain(c->s, c->ws, P5_STACK_WINDOW); return 0;
}
static double run_pop1(void *p) {
    ctx *c = (ctx *)p; c->s->n = c->n;
    p5_stack_pop_each(c->s, c->n); return 0;
}

static double min_of(int iters, double (*fn)(void *), void *c) {
    double best = 1e18;
    for (int r = 0; r < iters; r++) {
        double t = now_s(); fn(c); double d = now_s() - t;
        if (d < best) best = d;
    }
    return best;
}

/* 32B 对齐缓冲，使 AVX2 NT 快路径在基准中可命中；C 内核另有对齐闸门兜底。 */
static int *alloc_aligned_ints(size_t n) {
    size_t bytes = n * sizeof(int);
    size_t rounded = (bytes + 31u) & ~(size_t)31u;
    void *p = aligned_alloc(32, rounded);
    if (!p) p = malloc(rounded);
    return (int *)p;
}

typedef struct {
    size_t n;
    double push_batch_us, push_each_us, drain_us, pop_each_us;
    double speedup;
    double per_elem_ns;
    int    lifo_ok;
} row;

/* 压入 0..n-1 后逐条 pop，必须得到 n-1..0（LIFO 终检）。 */
static int cmp_lifo(p5_stack *s, size_t n) {
    s->n = n;
    int v; size_t prev = n;
    while (p5_stack_pop(s, &v)) {
        if ((size_t)v != prev - 1) return 0;
        prev = (size_t)v;
    }
    return prev == 0;
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    const char *json_path = NULL;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--json") && i + 1 < argc) json_path = argv[++i];
    }

    const size_t caps[] = {80000, 100000, 200000, 400000, 800000,
                           1000000, 2000000, 4000000, 8000000, 10000000};
    const size_t nc = sizeof caps / sizeof caps[0];
    row rows[sizeof caps / sizeof caps[0]];

    printf("stack bench (C), copy backend = %s\n", p5_stack_copy_backend());
    printf("window = %d ints (%d KiB)\n\n", P5_STACK_WINDOW,
           (int)(P5_STACK_WINDOW * (int)sizeof(int) / 1024));
    printf("%10s %12s %12s %12s %12s %8s %8s\n",
           "cap", "push(batch)", "push(each)", "drain", "pop(each)", "speedup", "ns/elem");
    printf("------------------------------------------------------------------------------------\n");

    int all_ok = 1;
    for (size_t c = 0; c < nc; c++) {
        size_t n = caps[c];
        int *buf = alloc_aligned_ints(n);
        int *src = alloc_aligned_ints(n);
        int *ws  = alloc_aligned_ints(P5_STACK_WINDOW);
        if (!buf || !src || !ws) { fprintf(stderr, "alloc fail @%zu\n", n); return 2; }
        for (size_t i = 0; i < n; i++) src[i] = (int)i;

        p5_stack s; p5_stack_init(&s, buf, n);
        ctx k = { &s, src, n, ws };
        int it = n >= 8000000 ? 11 : (n >= 1000000 ? 15 : 31);

        double tb = min_of(it, run_batch, &k);
        double te = min_of(it, run_each, &k);
        double td = min_of(it, run_drain, &k);
        double tp = min_of(it, run_pop1, &k);

        int lifo = cmp_lifo(&s, n);

        rows[c].n = n;
        rows[c].push_batch_us = tb * 1e6;
        rows[c].push_each_us = te * 1e6;
        rows[c].drain_us = td * 1e6;
        rows[c].pop_each_us = tp * 1e6;
        rows[c].speedup = tb > 0 ? te / tb : 0.0;
        rows[c].per_elem_ns = tb * 1e9 / (double)n;
        rows[c].lifo_ok = lifo;
        if (!lifo) all_ok = 0;

        printf("%10zu %12.1f %12.1f %12.1f %12.1f %7.2fx %8.3f %s\n",
               n, tb * 1e6, te * 1e6, td * 1e6, tp * 1e6,
               rows[c].speedup, rows[c].per_elem_ns, lifo ? "" : "<LIFO FAIL>");
        free(buf); free(src); free(ws);
    }
    printf("------------------------------------------------------------------------------------\n");

    /* 硬门限：S3/S4 绝对时限；S5 只点名 1e6（1e7 批量与逐条都受带宽限制） */
    const double lim1 = 300.0, lim10 = 3000.0;
    row *r1 = NULL, *r10 = NULL;
    for (size_t c = 0; c < nc; c++) {
        if (rows[c].n == 1000000) r1 = &rows[c];
        if (rows[c].n == 10000000) r10 = &rows[c];
    }
    int g3 = r1 && r1->push_batch_us <= lim1;
    int g4 = r10 && r10->push_batch_us <= lim10;
    int g5 = r1 && r1->speedup >= 10.0;
    printf("\nG3 push 1e6  <= 300 us : %s (%.1f us)\n", g3 ? "PASS" : "FAIL",
           r1 ? r1->push_batch_us : -1);
    printf("G4 push 1e7  <= 3 ms   : %s (%.1f us)\n", g4 ? "PASS" : "FAIL",
           r10 ? r10->push_batch_us : -1);
    printf("G5 batch >= 10x (1e6) : %s (%.1fx; 1e7 %.1fx bandwidth-bound)\n",
           g5 ? "PASS" : "FAIL", r1 ? r1->speedup : -1, r10 ? r10->speedup : -1);
    printf("G2 LIFO all tiers     : %s\n", all_ok ? "PASS" : "FAIL");
    printf("\nOVERALL: %s\n", (g3 && g4 && g5 && all_ok) ? "PASS" : "FAIL");

    if (json_path) {
        FILE *f = fopen(json_path, "w");
        if (f) {
            fprintf(f, "{\n  \"copy_backend\": \"%s\",\n", p5_stack_copy_backend());
            fprintf(f, "  \"window_ints\": %d,\n", P5_STACK_WINDOW);
            fprintf(f, "  \"gates\": {\"push_1e6_300us\": %d, \"push_1e7_3ms\": %d, "
                       "\"speedup_1e6_10x\": %d, \"lifo_all\": %d},\n",
                    g3, g4, g5, all_ok);
            fprintf(f, "  \"tiers\": [\n");
            for (size_t c = 0; c < nc; c++) {
                fprintf(f, "    {\"n\": %zu, \"push_batch_us\": %.3f, "
                           "\"push_each_us\": %.3f, \"drain_us\": %.3f, "
                           "\"pop_each_us\": %.3f, \"speedup\": %.3f, "
                           "\"per_elem_ns\": %.4f, \"lifo_ok\": %d}%s\n",
                        rows[c].n, rows[c].push_batch_us, rows[c].push_each_us,
                        rows[c].drain_us, rows[c].pop_each_us, rows[c].speedup,
                        rows[c].per_elem_ns, rows[c].lifo_ok,
                        c + 1 < nc ? "," : "");
            }
            fprintf(f, "  ]\n}\n");
            fclose(f);
        }
    }
    return (g3 && g4 && g5 && all_ok) ? 0 : 1;
}
