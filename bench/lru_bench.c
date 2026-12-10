/* LRU 慢/快对照基准（C 层，不含任何 FFI 封送）。
 *
 * 慢路径 p5_lru_slow_*：定长容量 + 每次 put/get 线性扫描全表 + tick 记时，
 *   就是旧代码的写法（旧代码固定 32 条，且满了换掉“最后那个”）。
 * 快路径 p5_lru_*：哈希索引 + 双向链表，放/取/淘汰均摊 O(1)。
 *
 * 每档多轮取最优；输出机器可读的一行 JSON，便于 benchmark 脚本落库。
 * 用法： ./build/plain/lru_bench [--json 输出路径]
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf5.h"

static double now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1e9 + (double)ts.tv_nsec;
}

typedef struct { size_t cap; int n; int slow_n; } tier;

static double slow_put_ns(size_t cap, int n, int rounds) {
    int *keys = (int *)malloc((size_t)(cap + n) * sizeof(int));
    for (size_t i = 0; i < cap + (size_t)n; i++) keys[i] = (int)i * 3 + 17;
    double best = 1e18;
    for (int r = 0; r < rounds; r++) {
        p5_lru_slow c;
        if (!p5_lru_slow_init(&c, cap)) { free(keys); return -1; }
        for (size_t i = 0; i < cap; i++) p5_lru_slow_put(&c, keys[i], (int)i);
        double t0 = now_ns();
        for (int i = 0; i < n; i++) p5_lru_slow_put(&c, keys[cap + (size_t)i], i);
        double t1 = now_ns();
        double per = (t1 - t0) / n;
        if (per < best) best = per;
        p5_lru_slow_destroy(&c);
    }
    free(keys);
    return best;
}

static double slow_get_ns(size_t cap, int rounds) {
    int *keys = (int *)malloc(cap * sizeof(int));
    for (size_t i = 0; i < cap; i++) keys[i] = (int)i * 3 + 17;
    double best = 1e18;
    for (int r = 0; r < rounds; r++) {
        p5_lru_slow c;
        if (!p5_lru_slow_init(&c, cap)) { free(keys); return -1; }
        for (size_t i = 0; i < cap; i++) p5_lru_slow_put(&c, keys[i], (int)i);
        double t0 = now_ns();
        for (size_t i = 0; i < cap; i++) {
            int v = 0;
            p5_lru_slow_get(&c, keys[i], &v);
        }
        double t1 = now_ns();
        double per = (t1 - t0) / cap;
        if (per < best) best = per;
        p5_lru_slow_destroy(&c);
    }
    free(keys);
    return best;
}

/* fill 条预填后再放 n 条新键，单位 ns/次 */
static double fast_put_ns(size_t cap, size_t fill, int n, int rounds) {
    int *keys = (int *)malloc((fill + (size_t)n) * sizeof(int));
    int *vals = (int *)malloc((fill + (size_t)n) * sizeof(int));
    if (!keys || !vals) { free(keys); free(vals); return -1; }
    for (size_t i = 0; i < fill + (size_t)n; i++) {
        keys[i] = (int)i * 3 + 17;
        vals[i] = (int)i;
    }
    double best = 1e18;
    for (int r = 0; r < rounds; r++) {
        p5_lru c;
        if (!p5_lru_init_cap(&c, cap)) { free(keys); free(vals); return -1; }
        if (fill) p5_lru_put_batch(&c, keys, vals, fill);
        double t0 = now_ns();
        p5_lru_put_batch(&c, keys + fill, vals + fill, (size_t)n);
        double t1 = now_ns();
        double per = (t1 - t0) / n;
        if (per < best) best = per;
        p5_lru_destroy(&c);
    }
    free(keys); free(vals);
    return best;
}

static double fast_get_ns(size_t cap, int rounds) {
    int *keys = (int *)malloc(cap * sizeof(int));
    int *vals = (int *)malloc(cap * sizeof(int));
    int *out = (int *)malloc(cap * sizeof(int));
    if (!keys || !vals || !out) { free(keys); free(vals); free(out); return -1; }
    for (size_t i = 0; i < cap; i++) { keys[i] = (int)i * 3 + 17; vals[i] = (int)i; }
    double best = 1e18;
    for (int r = 0; r < rounds; r++) {
        p5_lru c;
        if (!p5_lru_init_cap(&c, cap)) { break; }
        p5_lru_put_batch(&c, keys, vals, cap);
        double t0 = now_ns();
        p5_lru_get_batch(&c, keys, out, cap);
        double t1 = now_ns();
        double per = (t1 - t0) / cap;
        if (per < best) best = per;
        p5_lru_destroy(&c);
    }
    free(keys); free(vals); free(out);
    return best;
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    const char *json_path = argc > 1 ? argv[1] : 0;

    static const tier tiers[] = {
        {32,    10000, 20000},   /* 题述最小档 */
        {1000,  10000, 5000},
        {32000, 10000, 300},     /* 题述最大档：慢路径单次 O(n)，规模压到 300 */
    };
    size_t ntiers = sizeof tiers / sizeof tiers[0];

    printf("%-8s %10s %12s %10s %12s %12s %10s\n",
           "cap", "slow_put", "fast_put", "put_x", "slow_get", "fast_get", "get_x");
    for (size_t i = 0; i < ntiers; i++) {
        const tier *t = &tiers[i];
        double sp = slow_put_ns(t->cap, t->slow_n, 3);
        double fp = fast_put_ns(t->cap, t->cap, t->n, 9);
        double sg = slow_get_ns(t->cap, 3);
        double fg = fast_get_ns(t->cap, 9);
        printf("%-8zu %10.1f %12.2f %9.0fx %12.1f %12.2f %9.0fx\n",
               t->cap, sp, fp, sp / fp, sg, fg, sg / fg);
    }

    if (json_path) {
        FILE *f = fopen(json_path, "w");
        if (f) {
            fprintf(f, "{\n  \"tiers\": [\n");
            for (size_t i = 0; i < ntiers; i++) {
                const tier *t = &tiers[i];
                double sp = slow_put_ns(t->cap, t->slow_n, 3);
                double fp = fast_put_ns(t->cap, t->cap, t->n, 9);
                double sg = slow_get_ns(t->cap, 3);
                double fg = fast_get_ns(t->cap, 9);
                fprintf(f, "    {\"cap\": %zu, \"slow_put_ns\": %.2f, \"fast_put_ns\": %.2f, "
                           "\"put_speedup_x\": %.1f, \"slow_get_ns\": %.2f, \"fast_get_ns\": %.2f, "
                           "\"get_speedup_x\": %.1f}%s\n",
                        t->cap, sp, fp, sp / fp, sg, fg, sg / fg,
                        i + 1 < ntiers ? "," : "");
            }
            fprintf(f, "  ]\n}\n");
            fclose(f);
        }
    }
    return 0;
}
