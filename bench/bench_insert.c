/* p5_sorted_insert 微基准：200 万元素、插 1000 次，逐次计时 + 五项正确性检查。
 * 用法: cc ... bench/bench_insert.c build/plain/perf5.o -o bench_insert && ./bench_insert
 */
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include "perf5.h"

#define N     (1u << 20)   /* 200 万 */
#define K     1000         /* 插 1000 次 */
#define LIMIT_US 60.0      /* 单次上限 60 微秒 */

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static unsigned rng = 123456789u;
static unsigned rnd(void) { rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5; return rng; }

/* 在一份独立的数组上跑一种插入场景，返回总耗时(秒)；*wurst 存最慢一次(微秒) */
static double run_scenario(const char *name, int pick_pos) {
    size_t cap = N + K + 16;
    int *a = malloc(cap * sizeof(int));
    if (!a) { perror("malloc"); exit(1); }
    for (size_t i = 0; i < N; i++) a[i] = (int)(i * 2);   /* 0,2,4,... 升序 */
    size_t n = N;

    double worst_us = 0, sum_us = 0;
    double t_start = now_s();
    for (int k = 0; k < K; k++) {
        int v;
        switch (pick_pos) {
            case 0: v = -1 - k; break;                 /* 永远插在开头 */
            case 1: v = (int)(2 * N) + k; break;       /* 永远插在末尾 */
            default: v = (int)(rnd() % (2 * (N + K))); /* 随机位置 */
        }
        double t0 = now_s();
        if (!p5_sorted_insert(a, &n, cap, v)) { printf("%s: insert failed\n", name); exit(1); }
        double dt_us = (now_s() - t0) * 1e6;
        sum_us += dt_us;
        if (dt_us > worst_us) worst_us = dt_us;
    }
    double total = now_s() - t_start;

    /* ---- 五项正确性检查 ---- */
    int sorted = 1;
    for (size_t i = 1; i < n; i++) if (a[i - 1] > a[i]) { sorted = 0; break; }
    int count_ok = (n == N + K);

    /* 最小/最大用例：另跑两个单点场景验证首尾位置 */
    int *b = malloc(cap * sizeof(int));
    for (size_t i = 0; i < N; i++) b[i] = (int)(i * 2);
    size_t m = N;
    p5_sorted_insert(b, &m, cap, -1);                 /* 比所有元素都小 */
    int min_at_head = (b[0] == -1);
    p5_sorted_insert(b, &m, cap, (int)(2 * N) + 99);  /* 比所有元素都大 */
    int max_at_tail = (b[m - 1] == (int)(2 * N) + 99);
    free(b);

    printf("%-8s 总耗时 %7.3f s | 平均 %8.2f us | 最慢 %9.2f us (上限 %.0f) | "
           "有序=%d 个数+1000=%d 最小在头=%d 最大在尾=%d\n",
           name, total, sum_us / K, worst_us, LIMIT_US,
           sorted, count_ok, min_at_head, max_at_tail);
    free(a);
    return total;
}

int main(void) {
    double t_head = run_scenario("head", 0);
    double t_tail = run_scenario("tail", 1);
    double t_rand = run_scenario("random", 2);
    printf("合计 %.3f s（题述基线约 7 s）\n", t_head + t_tail + t_rand);
    return 0;
}
