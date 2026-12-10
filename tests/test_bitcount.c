#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <time.h>
#include "perf5.h"

/*
 * 位统计（128 位一组）C 契约测试。
 *
 * 判据：
 *   R1 结果正确：随机图样与逐位实现一致（含尾部非 128 整数倍）
 *   R2 全 1 返回位数本身
 *   R3 全 0 返回 0
 *   R4 每组明细之和等于总数，明细逐组正确
 *   R5 组数 1 万 / 10 万 / 100 万 / 1000 万逐档：单次调用总时长满足预算
 *      （1000 万位 ≤ 3 ms；其余按 3ms/1000万位 线性外推）
 *   R6 单组（128 位）在 C 层 ≤ 3 ns（门限的 C 层口径；ctypes 边界由 Python 侧另行
 *      说明，见 bench 报告）
 *   R7 不分配内存、不写调用方缓冲之外（金丝雀校验）
 */

static int failures = 0;
#define CHECK(cond, ...) do { \
    if (!(cond)) { failures++; \
        printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } \
} while (0)

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static void fill_pattern(unsigned char *p, size_t bytes, uint32_t seed) {
    uint32_t x = seed ? seed : 1;
    for (size_t i = 0; i < bytes; i++) {
        x ^= x << 13; x ^= x >> 17; x ^= x << 5;
        p[i] = (unsigned char)(x >> 24);
    }
}

/* R1/R4：随机图样 + 尾部长度扫描，与逐位实现逐位比对 */
static void test_correctness(void) {
    for (size_t bits = 1; bits <= 5000; bits += (bits < 300 ? 1 : 37)) {
        size_t bytes = (bits + 7) / 8;
        unsigned char *bm = (unsigned char *)malloc(bytes + 16);
        fill_pattern(bm, bytes, (uint32_t)bits * 2654435761u);
        /* 尾部组的未用位随机撒 1，验证掩码 */
        if (bits % 8) bm[bytes - 1] |= (unsigned char)(0xFFu << (bits % 8));
        size_t want = p5_bits_count_slow(bm, bits);
        size_t got = p5_bits_count_fast(bm, bits);
        CHECK(got == want, "bits=%zu total %zu != %zu", bits, got, want);

        size_t ngroups = (bits + 127) / 128;
        uint32_t *per = (uint32_t *)malloc((ngroups + 1) * sizeof *per);
        size_t total = p5_bits_count_groups(bm, bits, per, ngroups + 1);
        CHECK(total == want, "bits=%zu groups total %zu != %zu", bits, total, want);
        size_t sum = 0;
        for (size_t g = 0; g < ngroups; g++) {
            size_t gb = bits - g * 128;
            if (gb > 128) gb = 128;
            size_t w = p5_bits_count_slow(bm + g * 16, gb);
            CHECK(per[g] == w, "bits=%zu group %zu %u != %zu", bits, g, per[g], w);
            CHECK(per[g] <= 128, "组置位数超过 128");
            sum += per[g];
        }
        CHECK(sum == total, "bits=%zu 明细之和 %zu != 总数 %zu", bits, sum, total);
        free(per);
        free(bm);
    }
    printf("R1/R4 随机图样与尾部长度比对通过\n");
}

/* R2：全 1 时返回位数本身 */
static void test_all_ones(void) {
    for (size_t bits = 1; bits <= 5000; bits += (bits < 300 ? 1 : 61)) {
        size_t bytes = (bits + 7) / 8;
        unsigned char *bm = (unsigned char *)malloc(bytes + 16);
        memset(bm, 0xFF, bytes);
        size_t got = p5_bits_count_fast(bm, bits);
        CHECK(got == bits, "全 1 bits=%zu 返回 %zu", bits, got);
        CHECK(p5_bits_count_groups(bm, bits, NULL, 0) == bits,
              "全 1 分组入口 bits=%zu 未返回位数", bits);
        free(bm);
    }
    printf("R2 全 1 返回位数通过\n");
}

/* R3：全 0 时返回 0 */
static void test_all_zeros(void) {
    for (size_t bits = 1; bits <= 5000; bits += (bits < 300 ? 1 : 61)) {
        size_t bytes = (bits + 7) / 8;
        unsigned char *bm = (unsigned char *)calloc(bytes + 16, 1);
        CHECK(p5_bits_count_fast(bm, bits) == 0, "全 0 bits=%zu 返回非 0", bits);
        free(bm);
    }
    printf("R3 全 0 返回 0 通过\n");
}

static size_t best_ns(void (*fn)(const void *, size_t, uint32_t *, size_t),
                      const void *bm, size_t bits, size_t ngroups,
                      uint32_t *per, int reps) {
    double best = 1e30;
    for (int r = 0; r < reps; r++) {
        double t0 = now_s();
        fn(bm, bits, per, ngroups);
        double t1 = now_s();
        if (t1 - t0 < best) best = t1 - t0;
    }
    return (size_t)(best * 1e9);
}

static void groups_entry(const void *bm, size_t bits, uint32_t *per, size_t ngroups) {
    volatile size_t s = p5_bits_count_groups(bm, bits, per, ngroups);
    (void)s;
}
static void total_entry(const void *bm, size_t bits, uint32_t *per, size_t ngroups) {
    (void)per; (void)ngroups;
    volatile size_t s = p5_bits_count_fast(bm, bits);
    (void)s;
}

/* R5：组数 1 万 / 10 万 / 100 万 / 1000 万（每组 128 位）逐档计时 */
static void test_tiers(void) {
    static const size_t group_tiers[] = {10000, 100000, 1000000, 10000000};
    /* 预算：1000 万位（78125 组）3 ms，按位数线性外推 */
    const double budget_ns_per_bit = 3e6 / 1e7;
    for (size_t ti = 0; ti < sizeof group_tiers / sizeof group_tiers[0]; ti++) {
        size_t ngroups = group_tiers[ti];
        size_t bits = ngroups * 128;
        size_t bytes = bits / 8;
        unsigned char *bm = (unsigned char *)malloc(bytes);
        fill_pattern(bm, bytes, 0xC0FFEEu + (uint32_t)ti);
        uint32_t *per = (uint32_t *)malloc(ngroups * sizeof *per);
        int reps = ngroups <= 100000 ? 200 : (ngroups <= 1000000 ? 40 : 8);

        size_t ns_total = best_ns(total_entry, bm, bits, ngroups, NULL, reps);
        size_t ns_groups = best_ns(groups_entry, bm, bits, ngroups, per, reps);
        double budget_ns = budget_ns_per_bit * (double)bits;

        size_t total = p5_bits_count_fast(bm, bits);
        size_t sum = 0;
        for (size_t g = 0; g < ngroups; g++) sum += per[g];
        CHECK(sum == total, "档 %zu 组明细之和 != 总数", ngroups);

        printf("R5 组数=%-9zu 位数=%-10zu 总数 %-9zu 单次 %.3f ms / %.3f ms（明细） 预算 %.3f ms %s\n",
               ngroups, bits, total, ns_total / 1e6, ns_groups / 1e6, budget_ns / 1e6,
               ((double)ns_total <= budget_ns) ? "PASS" : "FAIL");
        CHECK((double)ns_total <= budget_ns, "档 %zu 组 %.3f ms 超预算 %.3f ms",
              ngroups, ns_total / 1e6, budget_ns / 1e6);
        CHECK((double)ns_groups <= budget_ns, "档 %zu 组（明细）%.3f ms 超预算 %.3f ms",
              ngroups, ns_groups / 1e6, budget_ns / 1e6);
        free(bm);
        free(per);
    }
}

/* R6：单组 128 位 ≤ 3 ns（C 层，多轮取最优） */
static void test_single_group(void) {
    unsigned char g[16];
    fill_pattern(g, sizeof g, 0x12345678u);
    volatile unsigned sink = 0;
    double best = 1e30;
    const size_t N = 20000000;
    for (int r = 0; r < 5; r++) {
        double t0 = now_s();
        for (size_t i = 0; i < N; i++) sink += p5_bits_count_one(g);
        double t1 = now_s();
        double ns = (t1 - t0) * 1e9 / (double)N;
        if (ns < best) best = ns;
    }
    unsigned c = p5_bits_count_one(g);
    printf("R6 单组 128 位 %.3f ns/组（C 层，popcnt/AVX 后端=%s），结果 %u\n",
           best, p5_bits_popcount_backend(), c);
    CHECK(best <= 3.0, "单组 %.3f ns 超过 3 ns", best);
}

/* R7：金丝雀——只读输入、只按 out_cap 写输出；前后哨兵不被破坏 */
static void test_no_write(void) {
    enum { GUARD = 256, BITS = 128 * 1000 };
    unsigned char *page = (unsigned char *)malloc(GUARD + BITS / 8 + GUARD);
    memset(page, 0x5A, GUARD + BITS / 8 + GUARD);
    unsigned char *bm = page + GUARD;
    memset(bm, 0xC3, BITS / 8);

    uint32_t *out = (uint32_t *)malloc((1000 + 16) * sizeof *out);
    for (size_t i = 0; i < 1000 + 16; i++) out[i] = 0xDEADBEEFu;
    size_t total = p5_bits_count_groups(bm, BITS, out, 1000);
    CHECK(total == 0 || total <= BITS, "总数越界");
    for (size_t i = 0; i < GUARD; i++) {
        CHECK(page[i] == 0x5A, "输入前哨兵被写");
        CHECK(page[GUARD + BITS / 8 + i] == 0x5A, "输入后哨兵被写");
    }
    for (size_t i = 1000; i < 1000 + 16; i++) {
        CHECK(out[i] == 0xDEADBEEFu, "超出 out_cap 的输出被写");
    }
    /* 输入在多次调用后不变 */
    unsigned char *copy = (unsigned char *)malloc(BITS / 8);
    memcpy(copy, bm, BITS / 8);
    p5_bits_count_fast(bm, BITS);
    CHECK(memcmp(copy, bm, BITS / 8) == 0, "统计过程修改了输入");
    free(copy);
    free(out);
    free(page);
    printf("R7 只读输入 / 输出边界通过\n");
}

int main(void) {
    setbuf(stdout, NULL);
    printf("p5 位统计后端: %s\n", p5_bits_popcount_backend());
    test_correctness();
    test_all_ones();
    test_all_zeros();
    test_single_group();
    test_tiers();
    test_no_write();
    if (failures) {
        printf("BITCOUNT FAILED: %d 项失败\n", failures);
        return 1;
    }
    printf("BITCOUNT PASSED: 全部判据满足\n");
    return 0;
}
