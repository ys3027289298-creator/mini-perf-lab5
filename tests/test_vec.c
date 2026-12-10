/* 动态数组验收测试：几何扩容、整批封送语义、扩容不丢元素、顺序完整、堆占比。
 * 退出码 0 = 全部通过；失败时打印 VEC FAIL 并返回 1。 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "perf5.h"

static int g_fail = 0;

#define CHECK(cond, ...) do { \
    if (!(cond)) { \
        printf("VEC FAIL %s:%d: ", __FILE__, __LINE__); \
        printf(__VA_ARGS__); \
        printf("\n"); \
        g_fail++; \
    } \
} while (0)

/* 校验 v 中内容严格等于 0..n-1（本文件所有构造都按该顺序写入） */
static void check_sequence(const p5_vec *v, size_t n) {
    int *got = (int *)malloc(n * sizeof(int));
    if (!got) { CHECK(0, "malloc verify buffer failed n=%zu", n); return; }
    size_t m = p5_vec_copy_out(v, got, n);
    CHECK(m == n, "copy_out returned %zu, expect %zu", m, n);
    for (size_t i = 0; i < n; i++) {
        if (got[i] != (int)i) {
            CHECK(0, "order/content mismatch at %zu: got %d expect %d", i, got[i], (int)i);
            break;
        }
    }
    free(got);
}

static int is_pow2(size_t x) { return x && (x & (x - 1)) == 0; }

/* 逐条 push 的几何扩容路径：扩容次数 O(log N)，且容量占用 < 2*N */
static void test_per_element(void) {
    const size_t tiers[] = {1, 2, 3, 10000, 100000, 1000000};
    for (size_t t = 0; t < sizeof(tiers) / sizeof(tiers[0]); t++) {
        size_t n = tiers[t];
        p5_vec v;
        p5_vec_init(&v, 0);
        for (size_t i = 0; i < n; i++) CHECK(p5_vec_push(&v, (int)i) == 1, "push failed at %zu", i);
        printf("VEC per-element n=%-7zu len=%-7zu cap=%-7zu grows=%-3zu heap=%zuB\n",
               n, v.len, v.cap, v.grows, v.cap * (size_t)sizeof(int));
        CHECK(v.len == n, "len=%zu expect %zu", v.len, n);
        CHECK(v.grows <= 30, "grows=%zu > 30 at n=%zu", v.grows, n);
        CHECK(is_pow2(v.cap), "cap=%zu not power of two", v.cap);
        CHECK(v.cap <= 2 * n, "heap ratio cap/len=%zu/%zu > 2", v.cap, n);
        CHECK(p5_vec_heap_bytes(&v) == v.cap * sizeof(int), "accessor mismatch");
        check_sequence(&v, n);
        p5_vec_free(&v);
    }
    /* 头条档位的精确扩容次数（从 cap=0 起，首次分到 cap=1 也算一次，
     * 之后 2 倍增长到最小 2 的幂：cap=2^17=131072 对应第 18 次扩容） */
    p5_vec v;
    p5_vec_init(&v, 0);
    for (int i = 0; i < 100000; i++) p5_vec_push(&v, i);
    CHECK(v.grows == 18, "100k per-element grows=%zu expect 18", v.grows);
    CHECK(v.cap == 131072, "100k cap=%zu expect 131072", v.cap);
    p5_vec_free(&v);
}

/* 整批推入：一次调用备足容量，只扩一次，memcpy 后顺序与内容完整 */
static void test_batch_one_shot(void) {
    const size_t n = 100000;
    int *src = (int *)malloc(n * sizeof(int));
    int *dst = (int *)malloc(n * sizeof(int));
    CHECK(src && dst, "malloc batch buffers failed");
    if (!src || !dst) return;
    for (size_t i = 0; i < n; i++) src[i] = (int)i;

    p5_vec v;
    p5_vec_init(&v, 0);
    size_t pushed = p5_vec_push_batch(&v, src, n);
    printf("VEC batch one-shot n=%zu pushed=%zu len=%zu cap=%zu grows=%zu\n",
           n, pushed, v.len, v.cap, v.grows);
    CHECK(pushed == n, "batch pushed=%zu expect %zu", pushed, n);
    CHECK(v.len == n, "len=%zu", v.len);
    CHECK(v.grows == 1, "batch from empty grows=%zu expect 1", v.grows);
    CHECK(v.cap == 131072, "batch cap=%zu expect 131072", v.cap);
    CHECK(p5_vec_copy_out(&v, dst, n) == n, "copy_out short");
    CHECK(memcmp(dst, src, n * sizeof(int)) == 0, "batch content memcmp mismatch");
    free(src); free(dst);
    p5_vec_free(&v);
}

/* 分两批推：第二批触发一次几何扩容，第一批元素不丢、顺序不乱 */
static void test_batch_two_chunks(void) {
    const size_t n1 = 10000, n2 = 90000, n = n1 + n2;
    int *all = (int *)malloc(n * sizeof(int));
    CHECK(all, "malloc failed");
    if (!all) return;
    for (size_t i = 0; i < n; i++) all[i] = (int)i;

    p5_vec v;
    p5_vec_init(&v, 0);
    CHECK(p5_vec_push_batch(&v, all, n1) == n1, "chunk1 failed");
    CHECK(v.grows == 1 && v.cap == 16384, "chunk1 cap=%zu grows=%zu", v.cap, v.grows);
    CHECK(p5_vec_push_batch(&v, all + n1, n2) == n2, "chunk2 failed");
    printf("VEC batch two-chunk n1=%zu n2=%zu len=%zu cap=%zu grows=%zu\n",
           n1, n2, v.len, v.cap, v.grows);
    CHECK(v.len == n, "len=%zu expect %zu", v.len, n);
    CHECK(v.grows == 2, "two-chunk grows=%zu expect 2", v.grows);
    CHECK(v.cap == 131072, "cap=%zu expect 131072", v.cap);
    check_sequence(&v, n);
    free(all);
    p5_vec_free(&v);
}

/* 先有固定初值的逐条元素，再整批追加：旧元素在扩容搬迁后必须保留 */
static void test_batch_after_singles(void) {
    const size_t prefix = 4, n = 100000;
    int *tail = (int *)malloc((n - prefix) * sizeof(int));
    CHECK(tail, "malloc tail failed");
    if (!tail) return;
    for (size_t i = prefix; i < n; i++) tail[i - prefix] = (int)i;

    p5_vec v;
    p5_vec_init(&v, 4); /* 与既有冒烟测试相同的初始容量 */
    for (size_t i = 0; i < prefix; i++) CHECK(p5_vec_push(&v, (int)i) == 1, "prefix push failed");
    CHECK(v.cap == 4 && v.grows == 0, "init cap4 should not grow yet: cap=%zu grows=%zu", v.cap, v.grows);
    CHECK(p5_vec_push_batch(&v, tail, n - prefix) == n - prefix, "tail batch failed");
    printf("VEC batch after %zu singles n=%zu len=%zu cap=%zu grows=%zu\n",
           prefix, n, v.len, v.cap, v.grows);
    CHECK(v.len == n, "len=%zu", v.len);
    CHECK(v.grows == 1, "append batch grows=%zu expect 1", v.grows);
    check_sequence(&v, n);
    free(tail);
    p5_vec_free(&v);
}

/* reserve 几何语义 + 预留后内容保持 + 小 reserve 是空操作 */
static void test_reserve(void) {
    p5_vec v;
    p5_vec_init(&v, 0);
    CHECK(p5_vec_reserve(&v, 1000) == 1024, "reserve(1000) cap=%zu expect 1024", v.cap);
    CHECK(v.grows == 1, "reserve grows=%zu expect 1", v.grows);
    for (int i = 0; i < 100; i++) p5_vec_push(&v, i);
    CHECK(p5_vec_reserve(&v, 2000) == 2048, "reserve(2000) cap=%zu expect 2048", v.cap);
    CHECK(v.grows == 2, "reserve grows=%zu expect 2", v.grows);
    CHECK(p5_vec_reserve(&v, 10) == 2048, "smaller reserve must be no-op");
    CHECK(v.grows == 2, "no-op reserve changed grows=%zu", v.grows);
    check_sequence(&v, 100);
    p5_vec_free(&v);
}

/* 旧慢路径：N 次扩容、每次 +1，计数器如实记录（基准对照，不在服务路径使用） */
static void test_legacy_slow(void) {
    const size_t n = 5000;
    p5_vec v;
    p5_vec_init(&v, 0);
    for (size_t i = 0; i < n; i++) CHECK(p5_vec_push_slow(&v, (int)i) == 1, "slow push failed at %zu", i);
    printf("VEC legacy-slow n=%zu len=%zu cap=%zu grows=%zu\n", n, v.len, v.cap, v.grows);
    CHECK(v.grows == n, "slow grows=%zu expect %zu", v.grows, n);
    CHECK(v.cap == n, "slow cap=%zu expect %zu", v.cap, n);
    check_sequence(&v, n);
    p5_vec_free(&v);
}

static void test_reverse_and_guards(void) {
    p5_vec v;
    p5_vec_init(&v, 8);
    for (int i = 0; i < 5; i++) p5_vec_push(&v, i);
    p5_vec_reverse(&v);
    int expect[5] = {4, 3, 2, 1, 0};
    for (int i = 0; i < 5; i++) {
        int x = -999;
        CHECK(p5_vec_get(&v, (size_t)i, &x) == 1 && x == expect[i],
              "reverse at %d got %d expect %d", i, x, expect[i]);
    }
    int tmp[4];
    CHECK(p5_vec_push_batch(&v, NULL, 10) == 0, "NULL src must fail");
    CHECK(p5_vec_push_batch(&v, tmp, 0) == 0, "n=0 must return 0");
    CHECK(p5_vec_copy_out(&v, NULL, 4) == 0, "NULL out must return 0");
    int x = 0;
    CHECK(p5_vec_get(&v, 5, &x) == 0, "out-of-range get must fail");
    p5_vec_free(&v);
    p5_vec_free(&v); /* 重复 free 已置空，安全 */
}

int main(void) {
    setbuf(stdout, NULL);
    test_per_element();
    test_batch_one_shot();
    test_batch_two_chunks();
    test_batch_after_singles();
    test_reserve();
    test_legacy_slow();
    test_reverse_and_guards();
    if (g_fail == 0) {
        printf("VEC_TEST PASSED: all vector contract checks ok\n");
        return 0;
    }
    printf("VEC_TEST FAILED: %d check(s) failed\n", g_fail);
    return 1;
}
