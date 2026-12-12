/* 按下标取值（p5_vec_get）五条判据的 C 验收。
 *
 * 题述症状：一千万元素的动态数组里按下标取值，取到的是上一个位置的值；
 * 下标零取到最后一个位置，最后一个下标取到倒数第二个。
 *
 * 本文件把题面的五条判据逐条钉成硬断言（任一失败打印 VECGET FAIL 并返回 1）：
 *   G1 取到的值 == 该下标位置上的值
 *   G2 i == 0 取到第一个
 *   G3 i == len-1 取到最后一个
 *   G4 连续取两次值相同（且 p5_vec_get 不修改数组的任何字段）
 *   G5 一千万元素档位，单次取值 ≤ 4 ns（C 热路径，-O2，best-of-N）
 *
 * 另外覆盖：越界不写 *out、空数组、单元素数组、乱序下标整批取值的
 * 边界拒绝、p5_vec_get_many 与逐个 get 的差分、残影值（数组内容
 * 刻意设计成每个位置都不同的“身份证”值，错一位必然被抓到）。
 *
 * 为了方便外部脚本读机器结果，main 接受一个可选参数作为 JSON 输出路径。
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf5.h"

/* sanitizer 插桩（ASan/UBSan/TSan）会放大每次访存，G5 的 4 ns 硬门限
 * 在这种构建下没有意义：正确性判据照常跑，G5 只报告实测值、不判定。
 * plain（-O2）构建才执行硬门限。 */
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_THREAD__)
#  define VECGET_INSTRUMENTED 1
#else
#  define VECGET_INSTRUMENTED 0
#endif

static int g_fail = 0;

#define CHECK(cond, ...) do { \
    if (!(cond)) { \
        printf("VECGET FAIL %s:%d: ", __FILE__, __LINE__); \
        printf(__VA_ARGS__); \
        printf("\n"); \
        g_fail++; \
    } \
} while (0)

/* 每个位置的“身份证”值：任何两个位置都不同，错一位立刻可见。
 * 高位做散列，低位保留下标信息，便于报错时看出实际取到了哪里。 */
static int id_value(size_t i) {
    unsigned x = (unsigned)(i * 2654435761u);
    x ^= x >> 13;
    return (int)(x | 1u);
}

static double now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec * 1e9 + (double)t.tv_nsec;
}

/* G1：在若干规模上，对每个下标取值都必须等于该位置的值。
 * 规模包含 1、2、3、10、257、4096、100000，覆盖奇偶与末尾。 */
static void test_every_index(void) {
    static const size_t tiers[] = {1, 2, 3, 10, 257, 4096, 100000};
    for (size_t t = 0; t < sizeof tiers / sizeof tiers[0]; t++) {
        size_t n = tiers[t];
        p5_vec v;
        p5_vec_init(&v, n);
        for (size_t i = 0; i < n; i++) CHECK(p5_vec_push(&v, id_value(i)) == 1, "push %zu/%zu", i, n);
        size_t bad = 0, first_bad = 0;
        for (size_t i = 0; i < n; i++) {
            int got = 0;
            int ok = p5_vec_get(&v, i, &got);
            if (!ok || got != id_value(i)) {
                if (!bad) first_bad = i;
                bad++;
            }
        }
        CHECK(bad == 0, "G1 n=%zu: %zu/%zu 个下标取错，首个 i=%zu", n, bad, n, first_bad);
        printf("G1 n=%-7zu bad=%-6zu %s\n", n, bad, bad ? "FAIL" : "ok");
        p5_vec_free(&v);
    }
}

/* G2/G3：首尾两个位置单独查，另外用“上一个位置”的错误公式做对照，
 * 确认那条公式确实会重现题述症状（防止测试本身写反）。 */
static void test_edges(void) {
    size_t n = 10;
    p5_vec v;
    p5_vec_init(&v, n);
    for (size_t i = 0; i < n; i++) p5_vec_push(&v, id_value(i));

    int first = 0, last = 0;
    CHECK(p5_vec_get(&v, 0, &first) == 1, "G2 get(0) 失败");
    CHECK(first == id_value(0), "G2 i=0 取到 %d，期望第一个 %d", first, id_value(0));
    CHECK(p5_vec_get(&v, n - 1, &last) == 1, "G3 get(len-1) 失败");
    CHECK(last == id_value(n - 1), "G3 i=len-1 取到 %d，期望最后一个 %d", last, id_value(n - 1));
    printf("G2 first=%d (expect %d) %s\n", first, id_value(0),
           first == id_value(0) ? "ok" : "FAIL");
    printf("G3 last =%d (expect %d) %s\n", last, id_value(n - 1),
           last == id_value(n - 1) ? "ok" : "FAIL");

    /* 错误公式的对照：如果实现退化成 j=(i+len-1)%len，会出现题述症状 */
    size_t j0 = (0 + n - 1) % n;
    size_t jl = (n - 1 + n - 1) % n;
    CHECK(v.data[j0] == id_value(n - 1), "对照失配：j0 应指向最后一格");
    CHECK(v.data[jl] == id_value(n - 2), "对照失配：jl 应指向倒数第二格");
    CHECK(first != v.data[j0] && last != v.data[jl],
          "首尾取值仍等于“上一个位置”——正是题述的错误行为");
    printf("G2/G3 反向对照：正确值 %d/%d 与上一个位置 %d/%d 不同 %s\n",
           first, last, v.data[j0], v.data[jl],
           (first != v.data[j0] && last != v.data[jl]) ? "ok" : "FAIL");
    p5_vec_free(&v);
}

/* G4：连续取两次值相同，并且取的过程中 v 的 data/len/cap 一个都不变。 */
static void test_repeatable(void) {
    size_t n = 5000;
    p5_vec v;
    p5_vec_init(&v, n);
    for (size_t i = 0; i < n; i++) p5_vec_push(&v, id_value(i));
    int *snapshot = (int *)malloc(n * sizeof(int));
    CHECK(snapshot != NULL, "malloc 快照失败");
    if (!snapshot) { p5_vec_free(&v); return; }
    memcpy(snapshot, v.data, n * sizeof(int));

    int *before = v.data;
    size_t len_before = v.len, cap_before = v.cap;
    size_t mismatch = 0, first_bad = 0;
    for (size_t i = 0; i < n; i++) {
        int a = 0, b = 0;
        int oka = p5_vec_get(&v, i, &a);
        int okb = p5_vec_get(&v, i, &b);
        if (!oka || !okb || a != b) {
            if (!mismatch) first_bad = i;
            mismatch++;
        }
    }
    CHECK(mismatch == 0, "G4 %zu/%zu 个下标连续两次结果不一致，首个 i=%zu", mismatch, n, first_bad);
    CHECK(v.data == before && v.len == len_before && v.cap == cap_before,
          "G4 取值修改了结构体字段 data/len/cap");
    CHECK(memcmp(snapshot, v.data, n * sizeof(int)) == 0, "G4 取值修改了数组内容");
    printf("G4 repeat mismatch=%zu, data/len/cap 未变，内容未变 %s\n", mismatch,
           (mismatch == 0 && v.data == before && v.len == len_before) ? "ok" : "FAIL");
    free(snapshot);
    p5_vec_free(&v);
}

/* 越界与空数组：越界返回 0，且不写 *out（用哨兵值验证）。 */
static void test_guards(void) {
    p5_vec v;
    p5_vec_init(&v, 4);
    for (int i = 0; i < 4; i++) p5_vec_push(&v, id_value((size_t)i));
    const int sentinel = 0x5A5A5A5A;
    int x = sentinel;
    CHECK(p5_vec_get(&v, 4, &x) == 0, "越界 i=len 必须返回 0");
    CHECK(x == sentinel, "越界时不应写 *out（收到 %d）", x);
    x = sentinel;
    CHECK(p5_vec_get(&v, (size_t)-1, &x) == 0, "越界 i=SIZE_MAX 必须返回 0");
    CHECK(x == sentinel, "SIZE_MAX 越界时不应写 *out");
    x = sentinel;
    CHECK(p5_vec_get(NULL, 0, &x) == 0, "NULL 数组必须返回 0");
    x = sentinel;
    CHECK(p5_vec_get(&v, 0, NULL) == 0, "NULL out 必须返回 0");
    p5_vec_free(&v);

    p5_vec empty;
    p5_vec_init(&empty, 0);
    x = sentinel;
    CHECK(p5_vec_get(&empty, 0, &x) == 0, "空数组取 0 必须返回 0");
    CHECK(x == sentinel, "空数组不应写 *out");
    p5_vec_free(&empty);
    printf("G-guards: 越界/空数组返回 0 且不写 *out %s\n", g_fail == 0 ? "ok" : "见上");
}

/* 单元素数组：首尾是同一个下标，取到的必须是那唯一的值。 */
static void test_singleton(void) {
    p5_vec v;
    p5_vec_init(&v, 1);
    p5_vec_push(&v, id_value(0));
    int x = 0;
    CHECK(p5_vec_get(&v, 0, &x) == 1 && x == id_value(0), "单元素数组取值错误：%d", x);
    p5_vec_free(&v);
}

/* 整批取值：随机下标，结果必须与逐个 get 完全一致；
 * 任一越界下标必须被拒绝且 out 不被写入（哨兵验证）。 */
static void test_get_many(void) {
    size_t n = 200000, m = 100000;
    p5_vec v;
    p5_vec_init(&v, n);
    for (size_t i = 0; i < n; i++) p5_vec_push(&v, id_value(i));

    size_t *idx = (size_t *)malloc(m * sizeof(size_t));
    int *out = (int *)malloc(m * sizeof(int));
    CHECK(idx && out, "malloc 失败");
    if (!idx || !out) { free(idx); free(out); p5_vec_free(&v); return; }
    unsigned long long s = 88172645463325252ull;
    for (size_t k = 0; k < m; k++) {
        s ^= s << 13; s ^= s >> 7; s ^= s << 17;
        idx[k] = (size_t)(s % n);
    }
    size_t got = p5_vec_get_many(&v, idx, m, out);
    CHECK(got == m, "get_many 返回 %zu，期望 %zu", got, m);
    size_t bad = 0, first_bad = 0;
    for (size_t k = 0; k < m; k++) {
        int want = id_value(idx[k]);
        int single = 0;
        p5_vec_get(&v, idx[k], &single);
        if (out[k] != want || out[k] != single) {
            if (!bad) first_bad = k;
            bad++;
        }
    }
    CHECK(bad == 0, "get_many 与逐个取值有 %zu 处不一致，首个 k=%zu", bad, first_bad);
    printf("G-batch 差分 bad=%zu %s\n", bad, bad ? "FAIL" : "ok");

    /* 越界拒绝：第 1234 个下标改成 n，必须返回 1234 且 out 保持哨兵 */
    const int sentinel = 0x0BADF00D;
    for (size_t k = 0; k < m; k++) out[k] = sentinel;
    size_t saved = idx[1234];
    idx[1234] = n;
    size_t r = p5_vec_get_many(&v, idx, m, out);
    CHECK(r == 1234, "越界批次应返回 1234，实际 %zu", r);
    size_t wrote = 0;
    for (size_t k = 0; k < m; k++) if (out[k] != sentinel) wrote++;
    CHECK(wrote == 0, "越界批次不应写 out，实际写了 %zu 个", wrote);
    idx[1234] = saved;
    printf("G-batch 越界拒绝 r=%zu wrote=%zu %s\n", r, wrote,
           (r == 1234 && wrote == 0) ? "ok" : "FAIL");

    /* 空批次与空指针 */
    CHECK(p5_vec_get_many(&v, idx, 0, out) == 0, "m=0 应返回 0");
    CHECK(p5_vec_get_many(&v, NULL, 4, out) == (size_t)-1, "NULL idx 应返回 (size_t)-1");
    CHECK(p5_vec_get_many(&v, idx, 4, NULL) == (size_t)-1, "NULL out 应返回 (size_t)-1");
    free(idx);
    free(out);
    p5_vec_free(&v);
}

/* 整批取值的摊薄开销（参照，不进 G5 判据）：一千万元素数组上随机挑
 * 100 万个下标整批取，best-of-7，报告 ns/个。 */
static void test_batch_throughput(const p5_vec *v) {
    size_t n = v->len, m = 1000000;
    size_t *idx = (size_t *)malloc(m * sizeof(size_t));
    int *out = (int *)malloc(m * sizeof(int));
    if (!idx || !out) { free(idx); free(out); return; }
    unsigned long long s = 0x9E3779B97F4A7C15ull;
    for (size_t k = 0; k < m; k++) {
        s ^= s << 13; s ^= s >> 7; s ^= s << 17;
        idx[k] = (size_t)(s % n);
    }
    double best = 1e30;
    size_t got = 0;
    for (int r = 0; r < 7; r++) {
        double t0 = now_ns();
        got = p5_vec_get_many(v, idx, m, out);
        double dt = now_ns() - t0;
        double per = dt / (double)m;
        if (per < best) best = per;
    }
    CHECK(got == m, "整批取值基准失败 got=%zu", got);
    printf("G5 参照：整批随机下标摊薄 = %.3f ns/个（%zu 个下标，不计入判据）\n",
           best, m);
    free(idx);
    free(out);
}

static void write_json(const char *path, double ns10m, int rounds, double limit) {
    if (!path) return;
    FILE *f = fopen(path, "w");
    if (!f) { printf("WARN 无法写 %s\n", path); return; }
    fprintf(f, "{\n");
    fprintf(f, "  \"n\": 10000000,\n");
    fprintf(f, "  \"rounds\": %d,\n", rounds);
    fprintf(f, "  \"limit_ns\": %.3f,\n", limit);
    fprintf(f, "  \"get_ns_best\": %.4f,\n", ns10m);
    fprintf(f, "  \"instrumented\": %s,\n", VECGET_INSTRUMENTED ? "true" : "false");
    fprintf(f, "  \"failures\": %d,\n", g_fail);
    fprintf(f, "  \"ok\": %s\n",
            (g_fail == 0 && (VECGET_INSTRUMENTED || ns10m <= limit)) ? "true" : "false");
    fprintf(f, "}\n");
    fclose(f);
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    const size_t n10m = 10000000;
    const int rounds = 19;
    const double limit_ns = 4.0;   /* G5：题面“取一次不超过四纳秒” */

    printf("== p5_vec_get 五条判据 ==\n");
    test_every_index();       /* G1 */
    test_edges();             /* G2 + G3 */
    test_repeatable();        /* G4 */
    test_guards();
    test_singleton();
    test_get_many();

    /* G5 的实测值单独取一次，用于 JSON 输出 */
    p5_vec v;
    p5_vec_init(&v, n10m);
    for (size_t i = 0; i < n10m; i++) v.data[i] = id_value(i);
    v.len = n10m;
    uint64_t cs = 0;
    double ns10m = p5_vec_get_bench(&v, rounds, &cs);
#if VECGET_INSTRUMENTED
    printf("G5 n=%zu 单次 p5_vec_get best-of-%d = %.3f ns（插桩构建，只报告不判定）\n",
           n10m, rounds, ns10m);
    int g5_ok = 1;
#else
    printf("G5 n=%zu 单次 p5_vec_get best-of-%d = %.3f ns（门限 %.1f ns）%s\n",
           n10m, rounds, ns10m, limit_ns, ns10m <= limit_ns ? "ok" : "FAIL");
    CHECK(ns10m <= limit_ns, "G5 单次取值 %.3f ns > %.1f ns", ns10m, limit_ns);
    int g5_ok = ns10m <= limit_ns;
#endif
    test_batch_throughput(&v);
    p5_vec_free(&v);
    (void)g5_ok;

    if (argc > 1) write_json(argv[1], ns10m, rounds, limit_ns);

    if (g_fail == 0) {
#if VECGET_INSTRUMENTED
        printf("VECGET_TEST PASSED（插桩构建）：正确性判据全部满足，G5 耗时 %.3f ns 只作参考\n",
               ns10m);
#else
        printf("VECGET_TEST PASSED: 五条判据全部满足（G5 = %.3f ns ≤ %.1f ns）\n",
               ns10m, limit_ns);
#endif
        return 0;
    }
    printf("VECGET_TEST FAILED: %d 处失败\n", g_fail);
    return 1;
}
