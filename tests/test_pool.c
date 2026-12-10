#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf5.h"

static int failures = 0;
#define CHECK(cond, ...) do { \
    if (!(cond)) { \
        failures++; \
        printf("FAIL %s:%d: ", __FILE__, __LINE__); \
        printf(__VA_ARGS__); \
        printf("\n"); \
    } \
} while (0)

/* 判据 1-4：报告里的现场，256 字节池 / 32 字节块，应正好 8 块 */
static void test_reported_bug(void) {
    static _Alignas(4096) unsigned char mem[256];
    p5_pool p;
    p5_pool_init(&p, mem, sizeof mem, 32);

    void *blocks[16];
    int got = 0;
    for (int i = 0; i < 16; i++) {
        blocks[i] = p5_pool_get(&p);
        if (blocks[i]) got++;
    }
    CHECK(got == 8, "256/32 应取到 8 块，实际 %d", got);

    for (int i = 0; i < got; i++) {
        unsigned char *r = blocks[i];
        /* 判据 2：返回地址在池内（含整块都在池内） */
        CHECK(r >= mem && r + 32 <= mem + sizeof mem,
              "第 %d 块 %p 越出池 [%p,%p)", i, (void *)r, (void *)mem, (void *)(mem + sizeof mem));
        /* 判据 4：地址是块大小的整数倍 */
        CHECK(((unsigned long)r % 32) == 0, "第 %d 块 %p 未按 32 对齐", i, (void *)r);
        /* 判据 3：互不重叠，且严格按 obj 步进 */
        CHECK(r == mem + (size_t)i * 32, "第 %d 块地址 %p，期望 %p", i, (void *)r, (void *)(mem + i * 32));
    }
    /* 判据 1：池空后必须返回空，连取多次都为空 */
    for (int i = 0; i < 100; i++)
        CHECK(p5_pool_get(&p) == 0, "池空后第 %d 次取块未返回空", i);
    CHECK(p5_pool_left(&p) == 0, "池空后 left 应为 0");

    /* reset 后可重新取满 8 块 */
    p5_pool_reset(&p);
    int again = 0;
    while (p5_pool_get(&p)) again++;
    CHECK(again == 8, "reset 后应重新取到 8 块，实际 %d", again);
}

/* 判据 7、8：容量 256..1MiB、块大小 8..4096 逐档（倍增）组合，
   每档都满足：池空返回空、块在池内、不重叠、按块大小对齐；
   每档额外连取到一万次，验证空池下持续返回空。 */
static void test_sweep(void) {
    static const size_t caps[] = {256, 512, 1024, 2048, 4096, 8192,
                                  16384, 32768, 65536, 131072, 262144,
                                  524288, 1024 * 1024};
    static const size_t objs[] = {8, 16, 32, 64, 128, 256, 512,
                                  1024, 2048, 4096};
    for (size_t ci = 0; ci < sizeof caps / sizeof caps[0]; ci++) {
        for (size_t oi = 0; oi < sizeof objs / sizeof objs[0]; oi++) {
            size_t cap = caps[ci], obj = objs[oi];
            unsigned char *base = 0;
            if (posix_memalign((void **)&base, 4096, cap) != 0) {
                CHECK(0, "posix_memalign 失败 cap=%zu", cap);
                continue;
            }
            p5_pool p;
            p5_pool_init(&p, base, cap, obj);
            size_t expect_blocks = (cap - (size_t)(p.mem - base)) / obj;

            size_t got = 0;
            for (;;) {
                void *r = p5_pool_get(&p);
                if (!r) break;
                unsigned char *b = r;
                CHECK(b >= base && b + obj <= base + cap,
                      "cap=%zu obj=%zu 第 %zu 块 %p 越界", cap, obj, got, r);
                CHECK(((unsigned long)b % obj) == 0,
                      "cap=%zu obj=%zu 第 %zu 块 %p 未对齐", cap, obj, got, r);
                CHECK(b == p.mem + got * obj,
                      "cap=%zu obj=%zu 第 %zu 块地址不连续/重叠", cap, obj, got);
                got++;
                CHECK(got <= expect_blocks, "cap=%zu obj=%zu 取出块数超出预期", cap, obj);
            }
            CHECK(got == expect_blocks,
                  "cap=%zu obj=%zu 取到 %zu 块，期望 %zu", cap, obj, got, expect_blocks);
            CHECK(p5_pool_left(&p) == 0, "cap=%zu obj=%zu 耗尽后 left 非 0", cap, obj);

            /* 判据 1 的压力版：连取到一万次，每次都必须为空 */
            for (int k = 0; k < 10000; k++) {
                void *r = p5_pool_get(&p);
                CHECK(r == 0, "cap=%zu obj=%zu 空池第 %d 次取块返回非空 %p",
                      cap, obj, k, r);
                if (r) break;
            }
            free(base);
        }
    }
}

/* 判据 6：连续取一万次，池外一个字节都不能被写。
   池前后各放 4096 字节金丝雀守卫，池中只写成功取出的块。 */
static void test_guard_canary(void) {
    enum { GUARD = 4096, CAP = 256, OBJ = 32, CALLS = 10000 };
    unsigned char *page = 0;
    if (posix_memalign((void **)&page, 4096, GUARD + CAP + GUARD) != 0) {
        CHECK(0, "guard 分配失败");
        return;
    }
    memset(page, 0xA5, GUARD + CAP + GUARD);
    unsigned char *base = page + GUARD;

    p5_pool p;
    p5_pool_init(&p, base, CAP, OBJ);
    int got = 0;
    for (int i = 0; i < CALLS; i++) {
        unsigned char *r = p5_pool_get(&p);
        if (!r) continue;
        got++;
        memset(r, 0x5A, OBJ);   /* 只允许写取出的块 */
    }
    CHECK(got == 8, "guard 用例应取到 8 块，实际 %d", got);

    for (int i = 0; i < GUARD; i++) {
        CHECK(page[i] == 0xA5, "池前守卫第 %d 字节被写", i);
        CHECK(page[GUARD + CAP + i] == 0xA5, "池后守卫第 %d 字节被写", i);
    }
    /* 池内未分配的尾部也不应被动过 */
    for (size_t i = p.used; i < p.cap; i++)
        CHECK(base[i] == 0xA5, "池内偏移 %zu 的未分配字节被写", i);
    free(page);
}

/* 调用方给的起点不对齐时，API 仍须保证块地址对齐且不越原始区间 */
static void test_unaligned_base(void) {
    enum { CAP = 1024, OBJ = 64 };
    unsigned char *raw = 0;
    if (posix_memalign((void **)&raw, 4096, CAP + 16) != 0) {
        CHECK(0, "unaligned 分配失败");
        return;
    }
    for (int off = 1; off <= 8; off++) {
        unsigned char *base = raw + off;
        p5_pool p;
        p5_pool_init(&p, base, CAP, OBJ);
        CHECK(((unsigned long)p.mem % OBJ) == 0,
              "off=%d 初始化后起点 %p 未按 %d 对齐", off, (void *)p.mem, OBJ);
        size_t got = 0;
        for (;;) {
            unsigned char *r = p5_pool_get(&p);
            if (!r) break;
            CHECK(r >= base && r + OBJ <= base + CAP,
                  "off=%d 第 %zu 块越出调用方区间", off, got);
            CHECK(((unsigned long)r % OBJ) == 0, "off=%d 块 %p 未对齐", off, (void *)r);
            got++;
        }
        CHECK(got > 0, "off=%d 一块都没取到", off);
    }
    free(raw);
}

/* 容量不是块大小整数倍时，尾块不够一整块，不许返回半块 */
static void test_tail_waste(void) {
    static _Alignas(64) unsigned char mem[300];
    p5_pool p;
    p5_pool_init(&p, mem, sizeof mem, 32);   /* 300/32 = 9 块，余 12 字节 */
    size_t got = 0;
    while (p5_pool_get(&p)) got++;
    CHECK(got == 9, "300/32 应取 9 块，实际 %zu", got);
    CHECK(p.used == 288, "已用应为 288，实际 %zu", p.used);
    CHECK(p5_pool_get(&p) == 0, "尾块不足 32 字节时不应返回地址");
}

/* 极小池：一块都放不下 */
static void test_too_small(void) {
    static unsigned char mem[4];
    p5_pool p;
    p5_pool_init(&p, mem, sizeof mem, 8);
    CHECK(p5_pool_get(&p) == 0, "4 字节池取 8 字节块应直接返回空");
    CHECK(p5_pool_left(&p) == 0, "极小池 left 应为 0");
}

/* 判据 5：取一块不超过 10ns。取 7 轮选最好值，压低调度噪声。 */
static void test_latency(void) {
    enum { ROUNDS = 7, PER_ROUND = 1000000, OBJ = 32 };
    unsigned char *base = 0;
    if (posix_memalign((void **)&base, 4096, (size_t)PER_ROUND * OBJ) != 0) {
        CHECK(0, "latency 分配失败");
        return;
    }
    double best_ns = 1e9;
    for (int r = 0; r < ROUNDS; r++) {
        p5_pool p;
        p5_pool_init(&p, base, (size_t)PER_ROUND * OBJ, OBJ);
        struct timespec t0, t1;
        clock_gettime(CLOCK_MONOTONIC, &t0);
        for (int i = 0; i < PER_ROUND; i++) {
            void *blk = p5_pool_get(&p);
            if (!blk) { CHECK(0, "latency 测试中途池空"); break; }
        }
        clock_gettime(CLOCK_MONOTONIC, &t1);
        double ns = ((t1.tv_sec - t0.tv_sec) * 1e9 + (t1.tv_nsec - t0.tv_nsec)) / PER_ROUND;
        if (ns < best_ns) best_ns = ns;
    }
    printf("p5_pool_get 延迟: %.2f ns/次（最佳轮，判据 <= 10ns）\n", best_ns);
    CHECK(best_ns <= 10.0, "取块延迟 %.2fns 超过 10ns", best_ns);
    free(base);
}

int main(void) {
    setbuf(stdout, NULL);
    test_reported_bug();
    test_sweep();
    test_guard_canary();
    test_unaligned_base();
    test_tail_waste();
    test_too_small();
    test_latency();
    if (failures) {
        printf("pool 测试失败 %d 处\n", failures);
        return 1;
    }
    printf("pool 全部判据通过\n");
    return 0;
}
