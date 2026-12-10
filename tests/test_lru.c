/* LRU 缓存契约测试：正确性（对照参考模型 + LRU 顺序）、容量逐档、内存占比、
 * 封送无关的 C 层性能判据。退出码 0 = 全部通过。 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <time.h>
#include "perf5.h"

static int g_fail = 0;

#define CHECK(cond, ...) do { \
    if (!(cond)) { \
        printf("LRU FAIL %s:%d: ", __FILE__, __LINE__); \
        printf(__VA_ARGS__); \
        printf("\n"); \
        g_fail++; \
    } \
} while (0)

static double now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1e9 + (double)ts.tv_nsec;
}

/* ---------- 参考模型：容量受限的 LRU，用 O(n) 线性数组实现，仅测试用 ---------- */
typedef struct { int key, val; } ref_ent;
typedef struct { ref_ent e[64]; int n; int cap; } ref_lru;

static void ref_init(ref_lru *r, int cap) {
    r->n = 0;
    r->cap = cap;
    memset(r->e, 0, sizeof r->e);  /* 槽位初始化为 0，避免未初始化读 */
}
static int ref_find(ref_lru *r, int key) {
    for (int i = 0; i < r->n; i++) if (r->e[i].key == key) return i;
    return -1;
}
static void ref_get(ref_lru *r, int key, int *hit, int *val) {
    int i = ref_find(r, key);
    if (i < 0) { *hit = 0; return; }
    *hit = 1;
    *val = r->e[i].val;
    ref_ent t = r->e[i];              /* 移到队首（最近使用） */
    for (int j = i; j > 0; j--) r->e[j] = r->e[j - 1];
    r->e[0] = t;
}
static void ref_put(ref_lru *r, int key, int val) {
    int i = ref_find(r, key);
    if (i >= 0) {
        /* 已有键：改值并移到队首 */
        ref_ent t = r->e[i];
        for (int j = i; j > 0; j--) r->e[j] = r->e[j - 1];
        t.val = val;
        r->e[0] = t;
        return;
    }
    /* 新键：所有已有条目右移一格，新条目放队首；满了则最久未用的被挤掉 */
    int last = r->n < r->cap ? r->n : r->cap - 1;
    for (int j = last; j > 0; j--) r->e[j] = r->e[j - 1];
    if (r->n < r->cap) r->n++;
    r->e[0].key = key;
    r->e[0].val = val;
}

/* ---------- 1. 随机操作逐条对照参考模型 ---------- */
static void test_model_random(void) {
    unsigned seed = 20261211u;
    for (int round = 0; round < 120; round++) {
        int cap = 1 + (int)(seed % 60);
        seed = seed * 1664525u + 1013904223u;
        p5_lru c;
        CHECK(p5_lru_init_cap(&c, (size_t)cap), "init cap=%d", cap);
        ref_lru r;
        ref_init(&r, cap);
        int bad = 0;
        for (int op = 0; op < 2000 && !bad; op++) {
            seed = seed * 1664525u + 1013904223u;
            int key = (int)(seed % 200);
            if (seed & 1) {
                int got = 0, val = 0, rh = 0, rv = 0;
                got = p5_lru_get(&c, key, &val);
                ref_get(&r, key, &rh, &rv);
                if (got != rh || (got && val != rv)) {
                    printf("LRU FAIL model get round=%d op=%d key=%d got=%d/%d ref=%d/%d\n",
                           round, op, key, got, val, rh, rv);
                    g_fail++; bad = 1;
                }
            } else {
                int val = op * 7 + round;
                p5_lru_put(&c, key, val);
                ref_put(&r, key, val);
            }
            /* 全量状态对照：模型里每个键的值都能取到，且缓存里没有多余键 */
            for (int i = 0; i < r.n; i++) {
                int v = 0;
                if (!p5_lru_peek(&c, r.e[i].key, &v) || v != r.e[i].val) {
                    printf("LRU FAIL model state round=%d op=%d key=%d\n", round, op, r.e[i].key);
                    g_fail++; bad = 1; break;
                }
            }
            if (!bad && p5_lru_len(&c) != (size_t)r.n) {
                printf("LRU FAIL model len round=%d op=%d len=%zu ref=%d\n",
                       round, op, p5_lru_len(&c), r.n);
                g_fail++; bad = 1;
            }
        }
        p5_lru_destroy(&c);
    }
    printf("model: 120 轮随机操作逐条对照通过\n");
}

/* ---------- 2. 淘汰顺序：满之后必须换掉最久未用的那条 ---------- */
static void test_lru_order(void) {
    p5_lru c;
    p5_lru_init_cap(&c, 4);

    /* 依次放 A B C D，然后 get A（A 变成最近使用），再放 E：
       淘汰的应是最久未用的 B */
    p5_lru_put(&c, 1, 10); /* A */
    p5_lru_put(&c, 2, 20); /* B */
    p5_lru_put(&c, 3, 30); /* C */
    p5_lru_put(&c, 4, 40); /* D */
    int v = 0;
    CHECK(p5_lru_get(&c, 1, &v) && v == 10, "A 命中");
    p5_lru_put(&c, 5, 50); /* E，淘汰 B */
    CHECK(!p5_lru_contains(&c, 2), "最久未用的 B 被淘汰");
    CHECK(p5_lru_contains(&c, 1) && p5_lru_contains(&c, 3) &&
          p5_lru_contains(&c, 4) && p5_lru_contains(&c, 5), "其余条目仍在");

    /* 更新已有键不算淘汰，且把它变成最近使用 */
    p5_lru_put(&c, 3, 333);
    CHECK(p5_lru_get(&c, 3, &v) && v == 333, "更新后取到新值");
    /* 此时顺序（新→旧）：C E A D，最久未用是 D(4) */
    p5_lru_put(&c, 6, 60);
    CHECK(!p5_lru_contains(&c, 4), "更新过 C 后淘汰最久未用的 D");
    CHECK(p5_lru_contains(&c, 1) && p5_lru_contains(&c, 3) &&
          p5_lru_contains(&c, 5) && p5_lru_contains(&c, 6), "其余条目仍在");
    CHECK(p5_lru_len(&c) == 4, "长度不超过容量");
    CHECK(p5_lru_evictions(&c) == 2, "淘汰计数 evictions=%llu",
          p5_lru_evictions(&c));

    /* 纯 FIFO 语义（不 get）：按放入顺序淘汰 */
    p5_lru f;
    p5_lru_init_cap(&f, 3);
    for (int k = 0; k < 9; k++) p5_lru_put(&f, k, k * 10);
    CHECK(!p5_lru_contains(&f, 0) && !p5_lru_contains(&f, 1) &&
          !p5_lru_contains(&f, 2) && !p5_lru_contains(&f, 3) &&
          !p5_lru_contains(&f, 4) && !p5_lru_contains(&f, 5),
          "FIFO 预热后淘汰最早放进去的");
    CHECK(p5_lru_contains(&f, 6) && p5_lru_contains(&f, 7) &&
          p5_lru_contains(&f, 8), "最近三条仍在");
    CHECK(p5_lru_get(&f, 8, &v) && v == 80, "值一致");
    p5_lru_destroy(&f);
    p5_lru_destroy(&c);
    printf("order: LRU/FIFO 淘汰顺序通过\n");
}

/* ---------- 3. 放进去的值取出来一致（含负数键、重复写、删除后重放） ---------- */
static void test_roundtrip(void) {
    enum { N = 30000 };
    p5_lru c;
    p5_lru_init_cap(&c, N);
    for (int i = 0; i < N; i++) {
        int key = i * 7919 - 100000000;   /* 含负数 */
        p5_lru_put(&c, key, i * 3 + 7);
    }
    int miss = 0;
    for (int i = 0; i < N; i++) {
        int key = i * 7919 - 100000000, v = 0;
        if (!p5_lru_get(&c, key, &v) || v != i * 3 + 7) miss++;
    }
    CHECK(miss == 0, "三万条负数/大键存取一致 miss=%d", miss);

    /* 覆盖写 */
    p5_lru_put(&c, -1, 111);
    p5_lru_put(&c, -1, 222);
    int v = 0;
    CHECK(p5_lru_get(&c, -1, &v) && v == 222, "重复写取到最新值");

    /* 删除后同键可重放 */
    CHECK(p5_lru_remove(&c, -1), "删除存在的键");
    CHECK(!p5_lru_remove(&c, -1), "再次删除返回 0");
    CHECK(!p5_lru_contains(&c, -1), "删除后查不到");
    p5_lru_put(&c, -1, 333);
    CHECK(p5_lru_get(&c, -1, &v) && v == 333, "删除后重放可取值");

    /* clear 后全空 */
    p5_lru_clear(&c);
    CHECK(p5_lru_len(&c) == 0, "clear 后长度 0");
    CHECK(!p5_lru_contains(&c, 0), "clear 后查不到");
    p5_lru_destroy(&c);
    printf("roundtrip: 值一致 / 负数键 / 删除重放 / clear 通过\n");
}

/* ---------- 4. 容量逐档：条目不丢、额外内存不超过表本身 ---------- */
static void test_capacity_sweep(void) {
    static const size_t caps[] = {1, 2, 3, 32, 100, 1000, 4096, 32000, 100000};
    for (size_t ci = 0; ci < sizeof caps / sizeof caps[0]; ci++) {
        size_t cap = caps[ci];
        p5_lru c;
        if (!p5_lru_init_cap(&c, cap)) { CHECK(0, "init cap=%zu", cap); continue; }
        /* 放 1.5 倍容量，触发淘汰 */
        size_t n = cap + cap / 2 + 1;
        for (size_t i = 0; i < n; i++) p5_lru_put(&c, (int)(i * 17 + 3), (int)i);
        CHECK(p5_lru_len(&c) == cap, "cap=%zu len=%zu", cap, p5_lru_len(&c));
        /* 最后 cap 条（未被淘汰的）必须全部可查且值正确 */
        size_t miss = 0;
        for (size_t i = n - cap; i < n; i++) {
            int v = 0;
            if (!p5_lru_peek(&c, (int)(i * 17 + 3), &v) || v != (int)i) miss++;
        }
        CHECK(miss == 0, "cap=%zu 最近 %zu 条全部可查 miss=%zu", cap, cap, miss);
        CHECK(p5_lru_aux_bytes(&c) <= p5_lru_table_bytes(&c),
              "cap=%zu 额外内存 %zuB <= 表 %zuB", cap,
              p5_lru_aux_bytes(&c), p5_lru_table_bytes(&c));
        CHECK(p5_lru_buckets(&c) >= 2 * cap, "cap=%zu 桶数 %zu >= 2*cap",
              cap, p5_lru_buckets(&c));
        p5_lru_destroy(&c);
    }
    printf("sweep: 1..100000 逐档不丢、额外内存 <= 表本身\n");
}

/* ---------- 5. 批量 API ---------- */
static void test_batch(void) {
    enum { N = 50000 };
    int *keys = (int *)malloc(N * sizeof(int));
    int *vals = (int *)malloc(N * sizeof(int));
    int *out = (int *)malloc(N * sizeof(int));
    CHECK(keys && vals && out, "batch malloc");
    if (!keys || !vals || !out) return;
    for (int i = 0; i < N; i++) { keys[i] = i - 25000; vals[i] = i * 5; }
    p5_lru c;
    p5_lru_init_cap(&c, N);
    CHECK(p5_lru_put_batch(&c, keys, vals, N) == N, "put_batch 全部写入");
    size_t hits = p5_lru_get_batch(&c, keys, out, N);
    CHECK(hits == N, "get_batch 全部命中 hits=%zu", hits);
    int bad = 0;
    for (int i = 0; i < N; i++) if (out[i] != i * 5) bad++;
    CHECK(bad == 0, "get_batch 值一致 bad=%d", bad);
    p5_lru_destroy(&c);
    free(keys); free(vals); free(out);
    printf("batch: 5 万批量写入/读回一致\n");
}

/* ---------- 6. 零容量与空表边界 ---------- */
static void test_edges(void) {
    p5_lru c;
    CHECK(p5_lru_init_cap(&c, 0), "零容量 init");
    int v = 0;
    CHECK(p5_lru_put(&c, 1, 1) == 0, "零容量 put 返回 0");
    CHECK(p5_lru_get(&c, 1, &v) == 0, "零容量 get 不命中");
    CHECK(p5_lru_len(&c) == 0, "零容量 len=0");
    p5_lru_destroy(&c);

    p5_lru_init_cap(&c, 8);
    CHECK(p5_lru_get(&c, 123, &v) == 0, "空表 get 不命中");
    CHECK(!p5_lru_contains(&c, 123), "空表 contains=0");
    CHECK(p5_lru_remove(&c, 123) == 0, "空表 remove=0");
    CHECK(p5_lru_peek(&c, 123, &v) == 0, "空表 peek=0");
    p5_lru_destroy(&c);
    printf("edges: 零容量与空表边界通过\n");
}

/* ---------- 7. C 层延迟判据 ---------- */
static double bench_puts_capacity(size_t cap, int fill, int n, int rounds, int stride) {
    int *keys = (int *)malloc((size_t)(fill + n) * sizeof(int));
    if (!keys) return -1;
    for (int i = 0; i < fill + n; i++) keys[i] = i * stride + 17;
    double best = 1e18;
    for (int r = 0; r < rounds; r++) {
        p5_lru c;
        if (!p5_lru_init_cap(&c, cap)) { free(keys); return -1; }
        for (int i = 0; i < fill; i++) p5_lru_put(&c, keys[i], i);
        double t0 = now_ns();
        for (int i = 0; i < n; i++) p5_lru_put(&c, keys[fill + i], i);
        double t1 = now_ns();
        double per = (t1 - t0) / n;
        if (per < best) best = per;
        p5_lru_destroy(&c);
    }
    free(keys);
    return best;
}

static void test_latency(void) {
    /* 预热：把分配器 / 页表 / 指令缓存都烘热，再取 best-of-11 */
    double warm = bench_puts_capacity(32000, 0, 10000, 3, 3);
    CHECK(warm > 0, "warmup");
    double t10k = bench_puts_capacity(32000, 0, 10000, 11, 3);
    double tfull = bench_puts_capacity(32000, 32000, 10000, 11, 3);
    printf("latency: 空表放 1 万 %.2f ns/次（判据 <= 8）；装满 32000 再放 1 万 %.2f ns/次（判据 <= 20）\n",
           t10k, tfull);
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_UNDEFINED__) || defined(__SANITIZE_THREAD__)
    printf("latency: sanitizer 构建，跳过绝对时限断言\n");
#else
    CHECK(t10k <= 8.0, "空表 1 万次 put %.2f ns > 8 ns", t10k);
    CHECK(tfull <= 20.0, "装满 32000 后 1 万次 put %.2f ns > 20 ns", tfull);
#endif
}

int main(void) {
    setbuf(stdout, NULL);
    test_model_random();
    test_lru_order();
    test_roundtrip();
    test_capacity_sweep();
    test_batch();
    test_edges();
    test_latency();
    if (g_fail) {
        printf("LRU_TEST FAILED: %d 项失败\n", g_fail);
        return 1;
    }
    printf("LRU_TEST PASSED: 全部契约与判据通过\n");
    return 0;
}
