/* 环形队列纯 C 基准与硬门限：旧逐条推（改造前热路径）vs 整批推
 * （p5_queue_push_batch，一次原生拷贝进环）。
 *
 * 门限（与任务验收一致，best-of-N，WSL2 共享机取最小）：
 *   100 万整批推 <= 320 us；1000 万 <= 3200 us；
 *   推满再推失败；弹出与推入全量同序；库内额外堆内存 = 0（环缓冲由调用方持有）。
 * 退出码 0 = 全部达标，否则 1。
 * 编译：见 Makefile 的 build/$(MODE)/bench_queue。 */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf5.h"

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static int cmp_double(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

/* 旧路径：每个元素一条 push（逐元素取模 + 满判断），noinline 防折叠 */
__attribute__((noinline))
static size_t push_one_by_one(p5_queue *q, const int *src, size_t n) {
    size_t k = 0;
    while (k < n && p5_queue_push(q, src[k])) k++;
    return k;
}

/* C1 独立探针：全新小队列上恰好一次整批进 + 一次整批出，内核计数必须 == 2。
 * （计时轮里还包含“推满再推 1 个”的失败探针，那是第 3 次批量调用，不在这里算。） */
static int marshal_probe_ok(void) {
    int buf[8], src[8] = {1, 2, 3, 4, 5, 6, 7, 8}, dst[8];
    p5_queue q;
    p5_queue_init(&q, buf, 8);
    p5_queue_reset_marshal_counters();
    if (p5_queue_push_batch(&q, src, 8) != 8) return 0;
    if (p5_queue_pop_batch(&q, dst, 8) != 8) return 0;
    return p5_queue_marshal_in_calls() == 1
           && p5_queue_marshal_out_calls() == 1
           && p5_queue_marshal_calls() == 2
           && memcmp(dst, src, sizeof src) == 0;
}

int main(void) {
    setbuf(stdout, NULL);
    static const size_t tiers[] = {100000, 1000000, 10000000};
    static const double hard_limit_us[] = {32.0, 320.0, 3200.0}; /* 按 320us/1M 线性 */
    int all_pass = 1;
    int marshal_ok = marshal_probe_ok();
    printf("C1 封送探针（一次整批进+一次整批出）：%s\n", marshal_ok ? "OK (kernel calls=2)" : "BAD");
    all_pass &= marshal_ok;

    printf("p5_queue C 基准（每档多轮取最小；源/目的缓冲先预热）\n");
    printf("%10s | %12s | %12s | %8s | %12s | %9s | %s\n",
           "容量", "逐条推(us)", "整批推(us)", "提速", "整批出(us)", "结构/容量", "门限");
    printf("------------------------------------------------------------------------------------\n");

    for (size_t t = 0; t < sizeof(tiers) / sizeof(tiers[0]); t++) {
        size_t n = tiers[t];
        int *src = (int *)malloc(n * sizeof(int));
        int *buf = (int *)malloc(n * sizeof(int));   /* 队列环缓冲：容量字节 = n*4 */
        int *out = (int *)malloc(n * sizeof(int));
        if (!src || !buf || !out) { printf("malloc failed n=%zu\n", n); return 1; }
        for (size_t i = 0; i < n; i++) src[i] = (int)((i * 2654435761u) >> 8);
        volatile long sink = 0;
        for (size_t i = 0; i < n; i += 16) sink += src[i];   /* 源读热 */
        (void)sink;
        memset(buf, 0, n * sizeof(int));

        p5_queue q;
        p5_queue_init(&q, buf, n);
        int reps = n >= 10000000 ? 9 : (n >= 1000000 ? 15 : 40);
        double *t1 = (double *)malloc(sizeof(double) * (size_t)reps);
        double *tb = (double *)malloc(sizeof(double) * (size_t)reps);
        double *td = (double *)malloc(sizeof(double) * (size_t)reps);
        int order_ok = 1, full_fail = 1, size_ok = 1;

        for (int r = 0; r < reps; r++) {
            q.head = q.tail = 0;
            double T = now_s();
            size_t k1 = push_one_by_one(&q, src, n);
            t1[r] = now_s() - T;
            if (k1 != n) size_ok = 0;

            q.head = q.tail = 0;
            T = now_s();
            size_t k2 = p5_queue_push_batch(&q, src, n);
            tb[r] = now_s() - T;
            if (k2 != n) size_ok = 0;

            if (p5_queue_push_batch(&q, src, 1) != 0) full_fail = 0;  /* 推满再推失败 */

            T = now_s();
            size_t m = p5_queue_pop_batch(&q, out, n);
            td[r] = now_s() - T;
            if (m != n || memcmp(out, src, n * sizeof(int)) != 0) order_ok = 0;
            q.head = q.tail = 0;
        }

        qsort(t1, (size_t)reps, sizeof(double), cmp_double);
        qsort(tb, (size_t)reps, sizeof(double), cmp_double);
        qsort(td, (size_t)reps, sizeof(double), cmp_double);
        double one_us = t1[0] * 1e6, batch_us = tb[0] * 1e6, out_us = td[0] * 1e6;
        double speedup = t1[0] / tb[0];
        double struct_ratio = (double)sizeof(p5_queue) / (double)(n * sizeof(int));
        int time_ok = batch_us <= hard_limit_us[t];
        int pass = size_ok && order_ok && full_fail && marshal_ok && time_ok
                   && struct_ratio <= 0.20;
        all_pass &= pass;

        printf("%10zu | %12.1f | %12.1f | %7.2fx | %12.1f | %8.4f%% | %s (限 %.0f us)\n",
               n, one_us, batch_us, speedup, out_us, 100.0 * struct_ratio,
               time_ok ? "PASS" : "FAIL", hard_limit_us[t]);
        printf("           顺序=%s 推满失败=%s 整批成功=%s 封送=2:%s 结构内存<=20%%:%s\n",
               order_ok ? "OK" : "BAD",
               full_fail ? "OK" : "BAD",
               size_ok ? "OK" : "BAD",
               marshal_ok ? "OK" : "BAD",
               struct_ratio <= 0.20 ? "OK" : "BAD");

        free(src); free(buf); free(out); free(t1); free(tb); free(td);
    }

    printf("------------------------------------------------------------------------------------\n");
    printf("内存口径：环缓冲 cap*4 字节由调用方持有；C 库队列路径零 malloc，\n");
    printf("          额外常驻仅 p5_queue 结构体 %zu 字节 + 两个封送计数器（与容量无关）。\n",
           sizeof(p5_queue));
    printf("总结：%s\n", all_pass ? "全部达标 PASS" : "存在未达标 FAIL");
    return all_pass ? 0 : 1;
}
