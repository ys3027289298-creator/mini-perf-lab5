/* LRU 慢/快对照基准：复现题述“条目 32 -> 32000 单次取慢约 40 倍”，
 * 再给出新实现同档位的数值。计时全在 C 层原生循环，不含 ctypes 封送。
 *
 * 输出 JSON：[{"cap":32,"slow_get_ns":..,"fast_get_ns":..,...}, ...]
 * 用法： ./build/plain/lru_bench [out.json]
 */
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include "perf5.h"

static double now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1e9 + (double)ts.tv_nsec;
}

#define ROUNDS 9

/* 均匀抽样，命中位置铺满整张表（否则只测到靠前槽位，低估旧实现的退化） */
static int spread_idx(int i, size_t cap) {
    return (int)(((unsigned)i * 2654435761u) % (unsigned)cap);
}

static double best_fast_get(size_t cap, int n, int miss) {
    int *keys = (int *)malloc(cap * sizeof(int));
    double best = 1e18;
    for (size_t i = 0; i < cap; i++) keys[i] = (int)(i * 3 + 17);
    for (int r = 0; r < ROUNDS; r++) {
        p5_lru c;
        p5_lru_init_cap(&c, cap);
        for (size_t i = 0; i < cap; i++) p5_lru_put(&c, keys[i], (int)i);
        int v; size_t s, b;
        double t0 = now_ns();
        if (miss)
            for (int i = 0; i < n; i++) p5_lru_get_info(&c, keys[spread_idx(i, cap)] + 1000000000, &v, &s, &b);
        else
            for (int i = 0; i < n; i++) p5_lru_get_info(&c, keys[spread_idx(i, cap)], &v, &s, &b);
        double per = (now_ns() - t0) / n;
        if (per < best) best = per;
        p5_lru_destroy(&c);
    }
    free(keys);
    return best;
}

static double best_fast_put(size_t cap, int n) {
    int *keys = (int *)malloc((cap + (size_t)n) * sizeof(int));
    double best = 1e18;
    for (size_t i = 0; i < cap + (size_t)n; i++) keys[i] = (int)(i * 3 + 17);
    for (int r = 0; r < ROUNDS; r++) {
        p5_lru c;
        p5_lru_init_cap(&c, cap);
        for (size_t i = 0; i < cap; i++) p5_lru_put(&c, keys[i], (int)i);
        double t0 = now_ns();
        for (int i = 0; i < n; i++) p5_lru_put(&c, keys[cap + (size_t)i], i);
        double per = (now_ns() - t0) / n;
        if (per < best) best = per;
        p5_lru_destroy(&c);
    }
    free(keys);
    return best;
}

static double best_slow_get(size_t cap, int n) {
    int *keys = (int *)malloc(cap * sizeof(int));
    double best = 1e18;
    for (size_t i = 0; i < cap; i++) keys[i] = (int)(i * 3 + 17);
    for (int r = 0; r < 5; r++) {
        p5_lru_slow c;
        p5_lru_slow_init(&c, cap);
        for (size_t i = 0; i < cap; i++) p5_lru_slow_put(&c, keys[i], (int)i);
        int v;
        double t0 = now_ns();
        for (int i = 0; i < n; i++) p5_lru_slow_get(&c, keys[spread_idx(i, cap)], &v);
        double per = (now_ns() - t0) / n;
        if (per < best) best = per;
        p5_lru_slow_destroy(&c);
    }
    free(keys);
    return best;
}

static double best_slow_put(size_t cap, int n) {
    int *keys = (int *)malloc((cap + (size_t)n) * sizeof(int));
    double best = 1e18;
    for (size_t i = 0; i < cap + (size_t)n; i++) keys[i] = (int)(i * 3 + 17);
    for (int r = 0; r < 5; r++) {
        p5_lru_slow c;
        p5_lru_slow_init(&c, cap);
        for (size_t i = 0; i < cap; i++) p5_lru_slow_put(&c, keys[i], (int)i);
        double t0 = now_ns();
        for (int i = 0; i < n; i++) p5_lru_slow_put(&c, keys[cap + (size_t)i], i);
        double per = (now_ns() - t0) / n;
        if (per < best) best = per;
        p5_lru_slow_destroy(&c);
    }
    free(keys);
    return best;
}

int main(int argc, char **argv) {
    const char *out = argc > 1 ? argv[1] : "artifacts/lru_baseline.json";
    static const size_t caps[] = {32, 1000, 32000, 100000};
    FILE *f = fopen(out, "w");
    if (!f) { perror(out); return 1; }

    /* 预热分配器 / 页表 / 指令缓存 */
    best_fast_get(32000, 20000, 0);

    fprintf(f, "{\n  \"tiers\": [\n");
    for (size_t i = 0; i < sizeof caps / sizeof caps[0]; i++) {
        size_t cap = caps[i];
        int n = (cap <= 1000) ? 20000 : 10000;
        double sg = best_slow_get(cap, cap <= 1000 ? n : 500);
        double fg = best_fast_get(cap, n, 0);
        double fm = best_fast_get(cap, n, 1);
        double sp = best_slow_put(cap, cap <= 1000 ? n : 300);
        double fp = best_fast_put(cap, n);
        fprintf(f,
            "    {\"cap\": %zu, \"slow_get_ns\": %.2f, \"fast_get_ns\": %.3f, "
            "\"get_speedup_x\": %.1f, \"fast_miss_ns\": %.3f, "
            "\"slow_put_ns\": %.2f, \"fast_put_ns\": %.3f, \"put_speedup_x\": %.1f}%s\n",
            cap, sg, fg, sg / (fg > 1e-9 ? fg : 1e-9), fm, sp, fp,
            sp / (fp > 1e-9 ? fp : 1e-9),
            i + 1 < sizeof caps / sizeof caps[0] ? "," : "");
        fflush(f);
    }
    fprintf(f, "  ]\n}\n");
    fclose(f);
    printf("对照结果已写: %s\n", out);
    return 0;
}
