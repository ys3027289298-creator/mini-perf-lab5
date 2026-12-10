#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include "perf5.h"

static int failures;

#define CHECK(cond, msg) do { \
    if (!(cond)) { printf("FAIL: %s\n", msg); failures++; } \
} while (0)

static double now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1e9 + (double)ts.tv_nsec;
}

static size_t max_chain(const p5_hash *h) {
    size_t *sizes = (size_t *)calloc(h->nbuckets, sizeof(size_t));
    p5_hash_bucket_dist(h, sizes);
    size_t mx = 0;
    for (size_t i = 0; i < h->nbuckets; i++)
        if (sizes[i] > mx) mx = sizes[i];
    free(sizes);
    return mx;
}

/* 全部键一个不丢 */
static void test_no_loss(size_t n, const char *tag) {
    p5_hash h;
    if (p5_hash_init(&h) < 0) { CHECK(0, "init"); return; }
    for (size_t i = 0; i < n; i++) {
        int rc = p5_hash_put(&h, (int)i, (int)(i * 3 + 1));
        if (!rc) { printf("FAIL: %s put 失败 i=%zu\n", tag, i); failures++; break; }
    }
    if (p5_hash_count(&h) != n) { printf("FAIL: %s 存活数应等于插入数\n", tag); failures++; }
    int miss = 0, val = 0;
    for (size_t i = 0; i < n; i++)
        if (!p5_hash_get(&h, i, &val) || val != (int)(i * 3 + 1)) miss++;
    if (miss) { printf("FAIL: %s 一个不丢且值正确, miss=%d\n", tag, miss); failures++; }
    printf("%s: n=%zu 桶=%zu 最长链=%zu miss=%d\n",
           tag, n, h.nbuckets, max_chain(&h), miss);
    p5_hash_destroy(&h);
}

/* 老哈希的塌缩场景：键全是 64 的倍数，旧实现全部落同一个桶 */
static void test_multiples_of_64(void) {
    p5_hash h;
    p5_hash_init(&h);
    enum { N = 10000 };
    for (int i = 0; i < N; i++) p5_hash_put(&h, i * 64, i);
    int miss = 0, val = 0;
    for (int i = 0; i < N; i++)
        if (!p5_hash_get(&h, i * 64, &val) || val != i) miss++;
    CHECK(miss == 0, "64 的倍数键一个不丢");
    CHECK(max_chain(&h) <= 8, "64 的倍数键应均匀分布，不能全落一个桶");
    printf("倍数键: 桶=%zu 最长链=%zu miss=%d\n", h.nbuckets, max_chain(&h), miss);
    p5_hash_destroy(&h);
}

/* 同键插两次只占一条 */
static void test_dedup(void) {
    p5_hash h;
    p5_hash_init(&h);
    p5_hash_put(&h, 42, 1);
    p5_hash_put(&h, 42, 2);
    CHECK(p5_hash_count(&h) == 1, "重复插入只占一条");
    int val = 0;
    CHECK(p5_hash_get(&h, 42, &val) && val == 2, "重复插入后取到新值");
    p5_hash_destroy(&h);
}

/* 删除一个，其余不受影响；槽位被回收复用 */
static void test_remove(void) {
    p5_hash h;
    p5_hash_init(&h);
    for (int i = 0; i < 500; i++) p5_hash_put(&h, i, i);
    CHECK(p5_hash_remove(&h, 250) == 1, "删除存在的键返回 1");
    CHECK(p5_hash_remove(&h, 250) == 0, "再删同一个键返回 0");
    CHECK(p5_hash_count(&h) == 499, "删除后存活数减一");
    int val = 0, miss = 0;
    CHECK(!p5_hash_get(&h, 250, &val), "被删的键查不到");
    for (int i = 0; i < 500; i++)
        if (i != 250 && (!p5_hash_get(&h, i, &val) || val != i)) miss++;
    CHECK(miss == 0, "删除一个后其余不受影响");

    size_t before = h.slots;
    p5_hash_put(&h, 250, 999);                 /* 复用回收槽 */
    CHECK(h.slots == before, "回收槽被复用，池水位不涨");
    CHECK(p5_hash_get(&h, 250, &val) && val == 999, "复用槽写入后可查");
    CHECK(p5_hash_count(&h) == 500, "补回后存活数恢复");
    p5_hash_destroy(&h);
}

/* 负数键也能查到，且不与正数键混淆 */
static void test_negative(void) {
    p5_hash h;
    p5_hash_init(&h);
    p5_hash_put(&h, -1, 11);
    p5_hash_put(&h, -2147483647 - 1, 22); /* INT_MIN */
    p5_hash_put(&h, 0, 33);
    p5_hash_put(&h, 1, 44);
    int val = 0;
    CHECK(p5_hash_get(&h, -1, &val) && val == 11, "负数键 -1 可查");
    CHECK(p5_hash_get(&h, -2147483647 - 1, &val) && val == 22, "INT_MIN 可查");
    CHECK(p5_hash_get(&h, 0, &val) && val == 33, "0 可查");
    CHECK(p5_hash_get(&h, 1, &val) && val == 44, "正数键 1 可查");
    p5_hash_destroy(&h);
}

/* 查询耗时：10 万键全量查询，平均每次不超过 50 ns（仅在非插桩构建下计时） */
static void test_latency(void) {
    enum { N = 100000 };
    p5_hash h;
    p5_hash_init_cap(&h, N);
    for (int i = 0; i < N; i++) p5_hash_put(&h, (int)((size_t)i * 7 + 3), i);
    volatile size_t sink = 0;
    int val = 0;
    double t0 = now_ns();
    for (int rep = 0; rep < 5; rep++)
        for (int i = 0; i < N; i++) {
            p5_hash_get(&h, (int)((size_t)i * 7 + 3), &val);
            sink += val;
        }
    double per = (now_ns() - t0) / (5.0 * N);
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_UNDEFINED__)
    printf("查询均耗: %.1f ns/次 (sanitizer 插桩构建，跳过 50ns 断言)\n", per);
#else
    printf("查询均耗: %.1f ns/次 (要求 <= 50)\n", per);
    CHECK(per <= 50.0, "单次查询不超过 50 纳秒");
#endif
    (void)sink;
    p5_hash_destroy(&h);
}

/* 容量从 64 到一百万逐档放大，每档都不丢 */
static void test_capacity_sweep(void) {
    for (size_t cap = 64; cap <= (1u << 20); cap <<= 1) {
        p5_hash h;
        if (p5_hash_init_cap(&h, cap) < 0) { CHECK(0, "init_cap"); continue; }
        size_t n = cap;
        for (size_t i = 0; i < n; i++) {
            int key = (int)(((i * 131u + 17u) % 2000000000u) - 1000000000u);
            if (!p5_hash_put(&h, key, (int)i)) {
                printf("FAIL: cap=%zu 插入失败 i=%zu\n", cap, i);
                failures++; break;
            }
        }
        int miss = 0, val = 0;
        for (size_t i = 0; i < n; i++) {
            int key = (int)(((i * 131u + 17u) % 2000000000u) - 1000000000u);
            if (!p5_hash_get(&h, key, &val)) miss++;
        }
        if (miss) { printf("FAIL: cap=%zu miss=%d\n", cap, miss); failures++; }
        if (p5_hash_count(&h) != n) { printf("FAIL: cap=%zu count 错\n", cap); failures++; }
        p5_hash_destroy(&h);
    }
    printf("容量逐档 64..1048576 全部不丢\n");
}

/* 重建场景：销毁后重新建表，反复多轮不泄漏、不串数据 */
static void test_rebuild_cycles(void) {
    for (int round = 0; round < 20; round++) {
        p5_hash h;
        p5_hash_init_cap(&h, 1000);
        for (int i = 0; i < 1000; i++) p5_hash_put(&h, i, i + round);
        int val = 0;
        for (int i = 0; i < 1000; i++)
            if (!p5_hash_get(&h, i, &val) || val != i + round) {
                printf("FAIL: rebuild round=%d i=%d\n", round, i);
                failures++; break;
            }
        p5_hash_destroy(&h);
    }
    printf("20 轮重建均正常\n");
}

int main(void) {
    setbuf(stdout, NULL);
    test_no_loss(1000, "一千键");
    test_no_loss(10000, "一万键");
    test_no_loss(100000, "十万键");
    test_multiples_of_64();
    test_dedup();
    test_remove();
    test_negative();
    test_latency();
    test_capacity_sweep();
    test_rebuild_cycles();
    if (failures) { printf("\n%d 项失败\n", failures); return 1; }
    printf("\n全部哈希测试通过\n");
    return 0;
}
