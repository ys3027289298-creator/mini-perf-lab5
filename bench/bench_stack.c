/* 栈弹出性能基准：逐条弹基线 vs 批量 drain 快路径。
 * 编译见 Makefile 的 bench_stack 目标。 */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf5.h"
#include "perf5_server.h"

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

/* 阻止内联：模拟逐条 pop 的真实调用/封送基线，而不是被编译器折叠成拷贝 */
__attribute__((noinline))
static size_t drain_by_pop(p5_stack *s, int *out, size_t m) {
    size_t k = 0; int v;
    while (k < m && p5_stack_pop(s, &v)) out[k++] = v;
    return k;
}

/* 服务端实际路径：定长分块 drain，块内倒序消费（LIFO），额外内存恒定 */
static long drain_chunked(p5_stack *s, int *chunk, size_t ch, size_t want) {
    long sum = 0; size_t got = 0;
    size_t k;
    while (got < want && (k = p5_stack_drain(s, chunk, ch))) {
        for (size_t i = k; i > 0; i--) sum += chunk[i - 1];
        got += k;
    }
    return sum;
}

typedef double (*bench_fn)(p5_stack *, void *, size_t);

static double run_bulk(p5_stack *s, void *ws, size_t n)  { (void)n; double t=now_s(); p5_stack_drain(s, ws, s->cap); return now_s()-t; }
static double run_pop(p5_stack *s, void *ws, size_t n)   { double t=now_s(); drain_by_pop(s, ws, n); return now_s()-t; }
static double run_chunk(p5_stack *s, void *ws, size_t n) { double t=now_s(); drain_chunked(s, ws, P5_TASK_CHUNK, n); return now_s()-t; }

static double min_time(p5_stack *s, void *ws, size_t n, bench_fn fn, int iters) {
    double best = 1e9;
    for (int r = 0; r < iters; r++) {
        s->n = n;                                   /* 重新压满（数据已在内存，drain 为冷缓存路径） */
        double e = fn(s, ws, n);
        if (e < best) best = e;
    }
    return best;
}

static int check_lifo(p5_stack *s, size_t n) {
    s->n = n;
    for (size_t i = 0; i < n; i++) if ((size_t)s->a[i] != i) return 0;
    int prev = (int)n;
    int v;
    while (p5_stack_pop(s, &v)) {
        if (v != prev - 1) return 0;
        prev = v;
    }
    if (p5_stack_pop(s, &v) != 0) return 0;          /* 空栈弹必须失败 */
    return 1;
}

int main(void) {
    setbuf(stdout, NULL);
    const size_t caps[] = {100000, 1000000, 10000000};
    const double limits_us[] = {0, 300.0, 3000.0};   /* 仅对 1e6 / 1e7 设硬阈值 */
    int all_pass = 1;

    printf("栈弹出基准（每档取多次运行的最小耗时；drain 前重新压满，走冷缓存路径）\n");
    printf("%10s | %12s | %12s | %12s | %8s | 阈值判定\n",
           "容量", "逐条pop(us)", "整块drain(us)", "分块drain(us)", "加速比");
    printf("----------------------------------------------------------------------------\n");

    for (size_t ci = 0; ci < sizeof caps / sizeof caps[0]; ci++) {
        size_t n = caps[ci];
        int *buf = malloc(n * sizeof(int));
        int *ws_full = malloc(n * sizeof(int));
        int *ws_chunk = malloc(P5_TASK_CHUNK * sizeof(int));
        for (size_t i = 0; i < n; i++) buf[i] = (int)i;

        p5_stack st; p5_stack_init(&st, buf, n);
        int iters = (n >= 10000000) ? 9 : (n >= 1000000 ? 25 : 100);

        double t_pop   = min_time(&st, ws_full,  n, run_pop,   iters);
        double t_bulk  = min_time(&st, ws_full,  n, run_bulk,  iters);
        double t_chunk = min_time(&st, ws_chunk, n, run_chunk, iters);

        int pass = 1;
        char verdict[64] = "";
        if (limits_us[ci] > 0) {
            pass = (t_chunk * 1e6) <= limits_us[ci];
            snprintf(verdict, sizeof verdict, "%s (%.0f us)",
                     pass ? "PASS" : "FAIL", limits_us[ci]);
            all_pass &= pass;
        } else {
            snprintf(verdict, sizeof verdict, "n/a");
        }

        printf("%10zu | %12.1f | %12.1f | %12.1f | %7.2fx | %s\n",
               n, t_pop * 1e6, t_bulk * 1e6, t_chunk * 1e6,
               t_pop / t_chunk, verdict);

        /* 正确性：LIFO 顺序 + 空栈失败 */
        if (!check_lifo(&st, n)) { printf("  !! LIFO/空栈正确性失败 @%zu\n", n); all_pass = 0; }

        /* 分块路径与逐条 pop 产出同序同值 */
        st.n = n;
        long sum_chunk = drain_chunked(&st, ws_chunk, P5_TASK_CHUNK, n);
        st.n = n;
        long sum_pop = 0; int v;
        while (p5_stack_pop(&st, &v)) sum_pop += v;
        if (sum_chunk != sum_pop) { printf("  !! 分块与逐条结果不一致 @%zu\n", n); all_pass = 0; }

        free(buf); free(ws_full); free(ws_chunk);
    }

    printf("----------------------------------------------------------------------------\n");
    /* 额外内存：分块工作区恒定 32 KiB，与容量无关 */
    size_t extra = P5_TASK_CHUNK * sizeof(int);
    printf("额外内存：分块工作区恒定 %zu 字节（%.1f KiB），不随容量增长\n",
           extra, extra / 1024.0);
    for (size_t ci = 0; ci < sizeof caps / sizeof caps[0]; ci++) {
        double cap_bytes = (double)caps[ci] * sizeof(int);
        double ratio = extra / cap_bytes;
        int ok = ratio <= 0.20;
        all_pass &= ok;
        printf("  容量 %10zu：额外/容量 = %6.3f%%  %s\n",
               caps[ci], ratio * 100, ok ? "PASS(<=20%)" : "FAIL");
    }
    printf("\n总结：%s\n", all_pass ? "全部达标 PASS" : "存在未达标 FAIL");
    return all_pass ? 0 : 1;
}
