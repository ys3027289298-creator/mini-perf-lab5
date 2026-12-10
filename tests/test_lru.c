/* LRU 缓存契约 / 判据测试。
 *
 * 覆盖题述三类要求：
 *   正确性  放进能取出、值一致；没命中返回 0；满了淘汰最久未用；
 *           随机操作逐条对照参考模型。
 *   堆      缓存占用的堆 = 条目表 + 桶数组，没有逐条节点；get/put 运行期
 *           不分配任何内存。用 -Wl,--wrap=malloc/calloc/realloc 统计分配次数
 *           直接证明“取的过程中一次都不涨”。
 *   性能    单次 get <= 8 ns；装满 32000 条 <= 20 ns；条目 32 -> 32000
 *           单次 get 基本不变；比线性扫描旧实现快 >= 15 倍。
 *           sanitizer 构建跳过绝对时限断言。
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <time.h>
#include "perf5.h"

/* 分配计数：链接时 --wrap 把 perf5.o 里的 malloc/calloc/realloc 转到下面。 */
extern void *__real_malloc(size_t);
extern void *__real_calloc(size_t, size_t);
extern void *__real_realloc(void *, size_t);
static unsigned long long g_allocs;
void *__wrap_malloc(size_t n) { g_allocs++; return __real_malloc(n); }
void *__wrap_calloc(size_t a, size_t b) { g_allocs++; return __real_calloc(a, b); }
void *__wrap_realloc(void *p, size_t n) { g_allocs++; return __real_realloc(p, n); }

static int g_fail;
#define CHECK(cond, ...) do { \
    if (!(cond)) { \
        printf("LRU FAIL %s:%d: ", __FILE__, __LINE__); \
        printf(__VA_ARGS__); printf("\n"); g_fail++; \
    } \
} while (0)

static double now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1e9 + (double)ts.tv_nsec;
}

/* ---------- 参考模型：容量受限 LRU，线性数组；仅测试用 ---------- */
typedef struct { int key, val; } ref_ent;
typedef struct { ref_ent e[64]; int n, cap; } ref_lru;

static void ref_init(ref_lru *r, int cap) {
    memset(r, 0, sizeof *r);
    r->cap = cap;
}
static int ref_find(const ref_lru *r, int key) {
    for (int i = 0; i < r->n; i++) if (r->e[i].key == key) return i;
    return -1;
}
static void ref_get(ref_lru *r, int key, int *hit, int *val) {
    int i = ref_find(r, key);
    if (i < 0) { *hit = 0; return; }
    *hit = 1; *val = r->e[i].val;
    ref_ent t = r->e[i];
    for (int j = i; j > 0; j--) r->e[j] = r->e[j - 1];
    r->e[0] = t;
}
static void ref_put(ref_lru *r, int key, int val) {
    int i = ref_find(r, key);
    if (i >= 0) {
        ref_ent t = r->e[i];
        for (int j = i; j > 0; j--) r->e[j] = r->e[j - 1];
        t.val = val;
        r->e[0] = t;
        return;
    }
    int last = r->n < r->cap ? r->n : r->cap - 1;
    for (int j = last; j > 0; j--) r->e[j] = r->e[j - 1];
    if (r->n < r->cap) r->n++;
    r->e[0].key = key;
    r->e[0].val = val;
}

/* ---------- 1. 随机操作逐条对照参考模型 ---------- */
static void test_model_random(void) {
    unsigned seed = 20261211u;
    for (int round = 0; round < 100; round++) {
        seed = seed * 1664525u + 1013904223u;
        int cap = 1 + (int)(seed % 60);
        p5_lru c;
        CHECK(p5_lru_init_cap(&c, (size_t)cap), "init cap=%d", cap);
        ref_lru r;
        ref_init(&r, cap);
        int bad = 0;
        for (int op = 0; op < 1500 && !bad; op++) {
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
            for (int i = 0; i < r.n; i++) {
                int v = 0;
                if (!p5_lru_peek(&c, r.e[i].key, &v) || v != r.e[i].val) {
                    printf("LRU FAIL model state round=%d op=%d key=%d\n",
                           round, op, r.e[i].key);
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
    printf("model: 100 轮随机操作逐条对照通过\n");
}

/* ---------- 2. 淘汰顺序：满了换掉最久未用 ---------- */
static void test_lru_order(void) {
    p5_lru c;
    p5_lru_init_cap(&c, 4);
    p5_lru_put(&c, 1, 10);
    p5_lru_put(&c, 2, 20);
    p5_lru_put(&c, 3, 30);
    p5_lru_put(&c, 4, 40);
    int v = 0;
    CHECK(p5_lru_get(&c, 1, &v) && v == 10, "A 命中");
    p5_lru_put(&c, 5, 50);                 /* 淘汰最久未用的 B(2) */
    CHECK(!p5_lru_contains(&c, 2), "最久未用的 B 被淘汰");
    CHECK(p5_lru_contains(&c, 1) && p5_lru_contains(&c, 3) &&
          p5_lru_contains(&c, 4) && p5_lru_contains(&c, 5), "其余条目仍在");
    p5_lru_put(&c, 3, 333);                /* C 变成最近使用 */
    CHECK(p5_lru_get(&c, 3, &v) && v == 333, "覆盖写后取到新值");
    p5_lru_put(&c, 6, 60);                 /* 淘汰 D(4) */
    CHECK(!p5_lru_contains(&c, 4), "更新过 C 后淘汰 D");
    CHECK(p5_lru_contains(&c, 1) && p5_lru_contains(&c, 3) &&
          p5_lru_contains(&c, 5) && p5_lru_contains(&c, 6), "其余条目仍在");
    CHECK(p5_lru_len(&c) == 4, "长度不超过容量");
    CHECK(p5_lru_evictions(&c) == 2, "淘汰计数 == 2");
    p5_lru_destroy(&c);

    /* 纯 FIFO（不 get）：预热后换掉最早放进去的 */
    p5_lru_init_cap(&c, 3);
    for (int k = 1; k <= 3; k++) p5_lru_put(&c, k, k);
    p5_lru_put(&c, 4, 4);
    CHECK(!p5_lru_contains(&c, 1) && p5_lru_contains(&c, 2) &&
          p5_lru_contains(&c, 3) && p5_lru_contains(&c, 4), "FIFO 淘汰最早的");
    p5_lru_destroy(&c);
    printf("order: LRU 与 FIFO 淘汰顺序通过\n");
}

/* ---------- 3. 命中/未命中语义、值一致、删除重放 ---------- */
static void test_roundtrip(void) {
    p5_lru c;
    p5_lru_init_cap(&c, 1000);
    for (int i = 0; i < 1000; i++) p5_lru_put(&c, i * 3 - 500, i * 11 + 5);

    int miss = 0;
    for (int i = 0; i < 1000; i++) {
        int v = 0;
        if (!p5_lru_get(&c, i * 3 - 500, &v) || v != i * 11 + 5) miss++;
    }
    CHECK(miss == 0, "一千条放进去都能取出来且值一致 miss=%d", miss);

    int v = 0;
    size_t slot = 999, bucket = 999;
    CHECK(!p5_lru_get_info(&c, 1234567, &v, &slot, &bucket), "未命中返回 0");
    CHECK(!p5_lru_get(&c, 1234567, &v), "未命中 get 返回 0");
    CHECK(!p5_lru_peek(&c, 1234567, &v), "未命中 peek 返回 0");
    CHECK(p5_lru_misses(&c) == 2, "未命中计数 == 2");

    /* 命中回报槽位/桶：都在表范围内，且同一键稳定落在同一槽位 */
    size_t s1 = 0, b1 = 0, s2 = 0, b2 = 0;
    CHECK(p5_lru_get_info(&c, 100, &v, &s1, &b1), "get_info 命中");
    CHECK(p5_lru_get_info(&c, 100, &v, &s2, &b2), "get_info 再次命中");
    CHECK(s1 == s2 && b1 == b2, "同一键命中落在同一槽位/桶");
    CHECK(s1 < p5_lru_capacity(&c) && b1 < p5_lru_buckets(&c), "槽位/桶在范围内");

    /* 覆盖写与删除重放 */
    p5_lru_put(&c, 7, 1);
    p5_lru_put(&c, 7, 2);
    CHECK(p5_lru_get(&c, 7, &v) && v == 2, "重复写取到最新值");
    CHECK(p5_lru_remove(&c, 7) == 1, "删除存在的键");
    CHECK(!p5_lru_remove(&c, 7), "再次删除返回 0");
    CHECK(!p5_lru_contains(&c, 7), "删除后查不到");
    p5_lru_put(&c, 7, 3);
    CHECK(p5_lru_get(&c, 7, &v) && v == 3, "删除后重放可取值");
    p5_lru_clear(&c);
    CHECK(p5_lru_len(&c) == 0 && !p5_lru_contains(&c, 7), "clear 后全空");
    p5_lru_destroy(&c);
    printf("roundtrip: 值一致 / 未命中返回 0 / 槽位稳定 / 删除重放 / clear 通过\n");
}

/* ---------- 4. 容量逐档：不丢、堆只由表+桶组成 ---------- */
static void test_capacity_sweep(void) {
    static const size_t caps[] = {1, 2, 3, 32, 100, 1000, 4096, 32000, 100000};
    for (size_t ci = 0; ci < sizeof caps / sizeof caps[0]; ci++) {
        size_t cap = caps[ci];
        p5_lru c;
        if (!p5_lru_init_cap(&c, cap)) { CHECK(0, "init cap=%zu", cap); continue; }
        size_t n = cap + cap / 2 + 1;
        for (size_t i = 0; i < n; i++) p5_lru_put(&c, (int)(i * 17 + 3), (int)i);
        CHECK(p5_lru_len(&c) == cap, "cap=%zu len=%zu", cap, p5_lru_len(&c));
        size_t miss = 0;
        for (size_t i = n - cap; i < n; i++) {
            int v = 0;
            if (!p5_lru_peek(&c, (int)(i * 17 + 3), &v) || v != (int)i) miss++;
        }
        CHECK(miss == 0, "cap=%zu 最近 %zu 条全部可查 miss=%zu", cap, cap, miss);
        CHECK(p5_lru_aux_bytes(&c) <= p5_lru_table_bytes(&c),
              "cap=%zu 桶 %zuB <= 表 %zuB", cap,
              p5_lru_aux_bytes(&c), p5_lru_table_bytes(&c));
        CHECK(p5_lru_heap_bytes(&c) ==
              p5_lru_table_bytes(&c) + p5_lru_aux_bytes(&c),
              "cap=%zu 堆 = 表 + 桶", cap);
        CHECK(p5_lru_buckets(&c) >= 2 * cap, "cap=%zu 桶数 %zu >= 2*cap",
              cap, p5_lru_buckets(&c));
        p5_lru_destroy(&c);
    }
    printf("sweep: 1..100000 逐档不丢，堆 = 条目表 + 桶数组，桶 <= 表\n");
}

/* ---------- 5. 运行期零分配：装载后 get/put 都不再 malloc ---------- */
static void test_no_alloc(void) {
    p5_lru c;
    g_allocs = 0;
    CHECK(p5_lru_init_cap(&c, 32000), "init");
    CHECK(g_allocs == 2, "init 只分配两次（条目表 + 桶），实际 %llu", g_allocs);

    g_allocs = 0;
    for (int i = 0; i < 32000; i++) p5_lru_put(&c, i * 3 + 17, i);
    CHECK(g_allocs == 0, "装载 32000 条不再分配，实际 %llu", g_allocs);

    size_t heap_before = p5_lru_heap_bytes(&c);
    g_allocs = 0;
    int v;
    size_t s, b;
    for (int rep = 0; rep < 10; rep++)
        for (int i = 0; i < 1000; i++) p5_lru_get_info(&c, i * 3 + 17, &v, &s, &b);
    CHECK(g_allocs == 0, "取一万次一次都不分配，实际 %llu", g_allocs);
    CHECK(p5_lru_heap_bytes(&c) == heap_before, "取的过程中堆占用不涨");
    CHECK(heap_before == p5_lru_table_bytes(&c) + p5_lru_aux_bytes(&c),
          "堆占用就是缓存表本身（表 %zuB + 桶 %zuB）",
          p5_lru_table_bytes(&c), p5_lru_aux_bytes(&c));
    p5_lru_destroy(&c);
    printf("no-alloc: init 2 次分配；装载/取各 0 次；堆在取的过程中不涨\n");
}

/* ---------- 6. 批量 API ---------- */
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
    memset(out, 0, (size_t)N * sizeof(int));
    CHECK(p5_lru_get_batch(&c, keys, out, N) == N, "get_batch 全部命中");
    int bad = 0;
    for (int i = 0; i < N; i++) if (out[i] != i * 5) bad++;
    CHECK(bad == 0, "get_batch 值一致 bad=%d", bad);
    p5_lru_destroy(&c);
    free(keys); free(vals); free(out);
    printf("batch: 5 万批量写入/读回一致\n");
}

/* ---------- 7. 零容量与空表边界 ---------- */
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
    CHECK(!p5_lru_contains(&c, 123) && p5_lru_remove(&c, 123) == 0, "空表查/删");
    p5_lru_destroy(&c);
    printf("edges: 零容量与空表边界通过\n");
}

/* 均匀抽样：乘一个奇数再取模，命中位置铺满整张表，避免只落在靠前的槽位 */
static int spread_idx(int i, size_t cap) {
    return (int)(((unsigned)i * 2654435761u) % (unsigned)cap);
}

/* ---------- 8. 性能：单次 get 时限、规模不退化 ---------- */
static double bench_gets(size_t cap, int n, int rounds, int miss) {
    int *keys = (int *)malloc(cap * sizeof(int));
    if (!keys) return -1;
    for (size_t i = 0; i < cap; i++) keys[i] = (int)(i * 3 + 17);
    double best = 1e18;
    for (int r = 0; r < rounds; r++) {
        p5_lru c;
        if (!p5_lru_init_cap(&c, cap)) { free(keys); return -1; }
        for (size_t i = 0; i < cap; i++) p5_lru_put(&c, keys[i], (int)i);
        int v; size_t s, b;
        double t0 = now_ns();
        if (miss) {
            for (int i = 0; i < n; i++)
                p5_lru_get_info(&c, keys[spread_idx(i, cap)] + 1000000000, &v, &s, &b);
        } else {
            for (int i = 0; i < n; i++)
                p5_lru_get_info(&c, keys[spread_idx(i, cap)], &v, &s, &b);
        }
        double per = (now_ns() - t0) / n;
        if (per < best) best = per;
        p5_lru_destroy(&c);
    }
    free(keys);
    return best;
}

/* 旧线性扫描实现在同一进程内计时（只作“改造前”对照） */
static double bench_slow_gets(size_t cap, int n, int rounds) {
    int *keys = (int *)malloc(cap * sizeof(int));
    if (!keys) return -1;
    for (size_t i = 0; i < cap; i++) keys[i] = (int)(i * 3 + 17);
    double best = 1e18;
    for (int r = 0; r < rounds; r++) {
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

static void test_latency(void) {
    /* 预热 */
    bench_gets(32000, 20000, 3, 0);

    double t32 = bench_gets(32, 20000, 15, 0);
    double t32k = bench_gets(32000, 20000, 15, 0);
    double tmiss = bench_gets(32000, 20000, 15, 1);
    double slow = bench_slow_gets(32000, 20000, 5);
    double speedup = slow / t32k;
    double growth = t32k / t32;

    printf("latency: 32 条 %.2f ns/次；32000 条 %.2f ns/次；未命中 %.2f ns/次；"
           "规模比 %.2fx；较旧实现 %.0f ns/次 提速 %.0f 倍\n",
           t32, t32k, tmiss, growth, slow, speedup);

#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_UNDEFINED__) || defined(__SANITIZE_THREAD__)
    printf("latency: sanitizer 构建，跳过绝对时限断言\n");
#else
    CHECK(t32 <= 8.0, "32 条单次 get %.2f ns > 8 ns", t32);
    CHECK(t32k <= 20.0, "装满 32000 条单次 get %.2f ns > 20 ns", t32k);
    CHECK(tmiss <= 20.0, "32000 条未命中单次 get %.2f ns > 20 ns", tmiss);
    CHECK(growth <= 2.5, "32 -> 32000 单次 get 涨了 %.2fx（应基本不变）", growth);
    CHECK(speedup >= 15.0, "较旧实现只提速 %.1f 倍 < 15", speedup);
#endif
}

int main(void) {
    setbuf(stdout, NULL);
    test_model_random();
    test_lru_order();
    test_roundtrip();
    test_capacity_sweep();
    test_no_alloc();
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
