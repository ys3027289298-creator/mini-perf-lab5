#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf5.h"

static int failures = 0;
#define CHECK(cond, ...) do { \
    if (!(cond)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); \
        printf(__VA_ARGS__); printf("\n"); } } while (0)

/* 判据 1：连拿的每一块地址都不相同 */
static void test_distinct(void) {
    static _Alignas(4096) unsigned char mem[4096];
    p5_pool p;
    p5_pool_init(&p, mem, sizeof mem, 32);
    void *b[128];
    size_t n = 0;
    while (n < 128) { void *r = p5_pool_get(&p); if (!r) break; b[n++] = r; }
    CHECK(n == 128, "4096/32 应取到 128 块，实际 %zu", n);
    for (size_t i = 0; i < n; i++)
        for (size_t j = i + 1; j < n; j++)
            CHECK(b[i] != b[j], "第 %zu 块与第 %zu 块地址相同 %p", i, j, b[i]);
    /* 池用完时返回失败 */
    for (int k = 0; k < 1000; k++) CHECK(p5_pool_get(&p) == 0, "池空第 %d 次取未返回空", k);
    CHECK(p5_pool_left(&p) == 0, "池空 left 应为 0");
    p5_pool_destroy(&p);
}

/* 判据 2/3/4：归还后剩余块数加一；能再拿到且地址相同 */
static void test_return_reuse(void) {
    static _Alignas(4096) unsigned char mem[256];
    p5_pool p;
    p5_pool_init(&p, mem, sizeof mem, 32);
    void *b[8];
    for (int i = 0; i < 8; i++) { b[i] = p5_pool_get(&p); CHECK(b[i] != 0, "第 %d 块为空", i); }
    CHECK(p5_pool_left(&p) == 0, "取满 8 块后 left 应为 0");
    CHECK(p5_pool_get(&p) == 0, "取满后再取应失败");

    /* 归还最后一块，剩余数必须加一 */
    CHECK(p5_pool_put(&p, b[7]) == 1, "归还第 7 块失败");
    CHECK(p5_pool_left(&p) == 1, "归还一块后 left 应为 1，实际 %zu", p5_pool_left(&p));
    void *again = p5_pool_get(&p);
    CHECK(again == b[7], "归还后再拿到 %p，期望同一地址 %p", again, b[7]);
    CHECK(p5_pool_left(&p) == 0, "再取走后 left 应回到 0");

    /* 归还全部 8 块，按 LIFO 逆序取回，地址一一对应 */
    for (int i = 0; i < 8; i++) {
        CHECK(p5_pool_put(&p, b[i]) == 1, "归还第 %d 块失败", i);
        CHECK(p5_pool_left(&p) == (size_t)(i + 1), "归还 %d 块后 left 应 %d", i + 1, i + 1);
    }
    for (int i = 7; i >= 0; i--) {
        void *r = p5_pool_get(&p);
        CHECK(r == b[i], "LIFO 取回 %p，期望 %p", r, b[i]);
    }
    CHECK(p5_pool_left(&p) == 0, "再取满后 left 应为 0");
    CHECK(p5_pool_get(&p) == 0, "再取满后再取应失败");
    p5_pool_destroy(&p);
}

/* 判据 3 的重复场景：取一块还一块，反复很多次，地址一直复用同一块 */
static void test_single_block_cycle(void) {
    static _Alignas(4096) unsigned char mem[16];
    p5_pool p;
    p5_pool_init(&p, mem, sizeof mem, 16);
    void *first = p5_pool_get(&p);
    CHECK(first != 0, "首块为空");
    CHECK(p5_pool_left(&p) == 0, "单块池取走后 left 应为 0");
    p5_pool_put(&p, first);
    for (int i = 0; i < 100000; i++) {
        void *r = p5_pool_get(&p);
        CHECK(r == first, "第 %d 次循环拿到 %p，期望 %p", i, r, first);
        CHECK(p5_pool_left(&p) == 0, "第 %d 次取走后 left 应为 0", i);
        CHECK(p5_pool_put(&p, r) == 1, "第 %d 次归还失败", i);
        CHECK(p5_pool_left(&p) == 1, "第 %d 次归还后 left 应为 1", i);
    }
    p5_pool_destroy(&p);
}

/* 非法归还：空指针、池外、非块首、重复归还都必须被拒绝且不改计数 */
static void test_bad_put(void) {
    static _Alignas(4096) unsigned char mem[256];
    static unsigned char outside[16];
    p5_pool p;
    p5_pool_init(&p, mem, sizeof mem, 32);
    void *a = p5_pool_get(&p);
    CHECK(p5_pool_put(&p, 0) == 0, "空指针归还应失败");
    CHECK(p5_pool_put(&p, outside) == 0, "池外地址归还应失败");
    CHECK(p5_pool_put(&p, (unsigned char *)a + 4) == 0, "非块首地址归还应失败");
    CHECK(p5_pool_left(&p) == 7, "非法归还后 left 应仍为 7");
    CHECK(p5_pool_put(&p, a) == 1, "合法归还失败");
    CHECK(p5_pool_put(&p, a) == 0, "重复归还应失败");
    CHECK(p5_pool_left(&p) == 8, "重复归还后 left 应仍为 8");
    /* 别名走同一语义 */
    void *b = p5_pool_get(&p);
    CHECK(p5_pool_return(&p, b) == 1 && p5_pool_get(&p) == b, "p5_pool_return 未复用同一块");
    void *c = p5_pool_get(&p);
    CHECK(p5_pool_free(&p, c) == 1 && p5_pool_get(&p) == c, "p5_pool_free 未复用同一块");
    p5_pool_destroy(&p);
}

/* 小块（obj < sizeof(void*)）放不下链指针，走位图+游标：不重不漏，
   归还的块能被再次拿到、地址不变，计数正确 */
static void test_small_obj(void) {
    static _Alignas(4096) unsigned char mem[256];
    p5_pool p;
    p5_pool_init(&p, mem, sizeof mem, 8);
    void *b[32];
    size_t n = 0;
    while (n < 32) { void *r = p5_pool_get(&p); if (!r) break; b[n++] = r; }
    CHECK(n == 32, "256/8 应取到 32 块，实际 %zu", n);
    for (size_t i = 0; i < n; i++)
        for (size_t j = i + 1; j < n; j++)
            CHECK(b[i] != b[j], "小块第 %zu 与第 %zu 块重复 %p", i, j, b[i]);
    CHECK(p5_pool_get(&p) == 0, "小块取满后再取应失败");

    /* 归还一块后再拿，必须还是那块 */
    CHECK(p5_pool_put(&p, b[7]) == 1, "小块归还 b[7] 失败");
    CHECK(p5_pool_left(&p) == 1, "小块归还后 left 应为 1，实际 %zu", p5_pool_left(&p));
    CHECK(p5_pool_get(&p) == b[7], "小块归还后再拿不是同一块");

    /* 全部归还后能再取满，且地址集合不重不漏 */
    for (size_t i = 0; i < n; i++) CHECK(p5_pool_put(&p, b[i]) == 1, "小块归还 b[%zu] 失败", i);
    CHECK(p5_pool_left(&p) == 32, "全部归还后 left 应为 32");
    for (int t = 0; t < 32; t++) {
        void *r = p5_pool_get(&p);
        int seen = 0;
        for (size_t i = 0; i < n; i++) if (b[i] == r) seen = 1;
        CHECK(r && seen, "小块重取第 %d 次拿到陌生地址 %p", t, r);
    }
    CHECK(p5_pool_get(&p) == 0, "小块再取满后再取应失败");
    p5_pool_destroy(&p);
}

/* 逐档：容量与块大小组合，乱序取还都不重不漏、地址稳定 */
static void test_sweep(void) {
    static const size_t caps[] = {256, 1024, 4096, 65536, 1024 * 1024};
    static const size_t objs[] = {8, 16, 32, 64, 512, 4096};
    unsigned seed = 12345;
    for (size_t ci = 0; ci < sizeof caps / sizeof caps[0]; ci++) {
        for (size_t oi = 0; oi < sizeof objs / sizeof objs[0]; oi++) {
            size_t cap = caps[ci], obj = objs[oi];
            unsigned char *base = 0;
            if (posix_memalign((void **)&base, 4096, cap)) { CHECK(0, "对齐分配失败"); continue; }
            p5_pool p;
            p5_pool_init(&p, base, cap, obj);
            size_t nblocks = p.nblocks;
            /* 取满 */
            unsigned char **blk = (unsigned char **)malloc(nblocks * sizeof(*blk));
            for (size_t i = 0; i < nblocks; i++) {
                blk[i] = (unsigned char *)p5_pool_get(&p);
                CHECK(blk[i] != 0, "cap=%zu obj=%zu 第 %zu 块为空", cap, obj, i);
                CHECK(blk[i] >= p.mem && blk[i] + obj <= p.mem + p.cap,
                      "cap=%zu obj=%zu 第 %zu 块越界", cap, obj, i);
                CHECK((size_t)blk[i] % obj == 0, "cap=%zu obj=%zu 第 %zu 块未对齐", cap, obj, i);
            }
            CHECK(p5_pool_get(&p) == 0, "cap=%zu obj=%zu 取满后再取应失败", cap, obj);
            /* 随机乱序归还再取回，每次地址必须与归还的相同 */
            for (int t = 0; t < 2000 && nblocks; t++) {
                size_t i = (size_t)(rand_r(&seed) % (unsigned)nblocks);
                if (!blk[i]) continue;
                CHECK(p5_pool_put(&p, blk[i]) == 1, "随机归还失败");
                void *r = p5_pool_get(&p);
                CHECK(r == blk[i], "cap=%zu obj=%zu 乱序复用 %p != %p", cap, obj, r, blk[i]);
            }
            free(blk);
            free(base);
            p5_pool_destroy(&p);
        }
    }
}

/* 调用方起点不对齐时，API 仍保证块对齐且不越出调用方给的区间 */
static void test_unaligned_base(void) {
    enum { CAP = 1024, OBJ = 64 };
    unsigned char *raw = 0;
    if (posix_memalign((void **)&raw, 4096, CAP + 128)) { CHECK(0, "unaligned 分配失败"); return; }
    for (int off = 1; off <= 16; off++) {
        unsigned char *base = raw + off;
        p5_pool p;
        p5_pool_init(&p, base, CAP, OBJ);
        CHECK(p.mem >= base, "off=%d 对齐后起点跑到了区间前", off);
        CHECK((size_t)p.mem % OBJ == 0, "off=%d 起点 %p 未按 %d 对齐", off, (void *)p.mem, OBJ);
        size_t got = 0;
        void *prev = 0;
        for (;;) {
            unsigned char *r = (unsigned char *)p5_pool_get(&p);
            if (!r) break;
            CHECK(r >= base && r + OBJ <= base + CAP, "off=%d 第 %zu 块越出调用方区间", off, got);
            CHECK((size_t)r % OBJ == 0, "off=%d 第 %zu 块 %p 未对齐", off, got, (void *)r);
            CHECK(r != prev, "off=%d 第 %zu 块与上一块相同", off, got);
            /* 归还后应能再拿到同一地址 */
            CHECK(p5_pool_put(&p, r) == 1, "off=%d 第 %zu 块归还失败", off, got);
            CHECK(p5_pool_get(&p) == r, "off=%d 第 %zu 块归还后未复用同一地址", off, got);
            prev = r;
            got++;
        }
        CHECK(got == (size_t)p.nblocks, "off=%d 取到 %zu 块，与 nblocks=%zu 不符", off, got, p.nblocks);
        CHECK(got > 0, "off=%d 一块都没取到", off);
        p5_pool_destroy(&p);
    }
    free(raw);
}

/* reset 之后按全新池工作：可用块数恢复、旧空闲链清空 */
static void test_reset(void) {
    static _Alignas(4096) unsigned char mem[256];
    p5_pool p;
    p5_pool_init(&p, mem, sizeof mem, 32);
    void *a = p5_pool_get(&p);
    void *b = p5_pool_get(&p);
    p5_pool_put(&p, a);
    p5_pool_reset(&p);
    CHECK(p5_pool_left(&p) == 8, "reset 后 left 应为 8，实际 %zu", p5_pool_left(&p));
    void *c = p5_pool_get(&p);
    CHECK(c == mem, "reset 后首块应从头开始 %p，实际 %p", (void *)mem, c);
    void *d = p5_pool_get(&p);
    CHECK(d == mem + 32, "reset 后第二块应在 mem+32");
    (void)b;
    p5_pool_destroy(&p);
}

/* 判据 5：取一块不超过 13ns（最佳轮，批量）。 */
static void test_latency(void) {
    enum { ROUNDS = 7, PER_ROUND = 1000000, OBJ = 32 };
    unsigned char *base = 0;
    if (posix_memalign((void **)&base, 4096, (size_t)PER_ROUND * OBJ)) {
        CHECK(0, "latency 分配失败"); return;
    }
    double best = 1e9;
    for (int r = 0; r < ROUNDS; r++) {
        p5_pool p;
        p5_pool_init(&p, base, (size_t)PER_ROUND * OBJ, OBJ);
        struct timespec t0, t1;
        clock_gettime(CLOCK_MONOTONIC, &t0);
        for (int i = 0; i < PER_ROUND; i++) {
            if (!p5_pool_get(&p)) { CHECK(0, "latency 中途池空"); break; }
        }
        clock_gettime(CLOCK_MONOTONIC, &t1);
        double ns = ((t1.tv_sec - t0.tv_sec) * 1e9 + (t1.tv_nsec - t0.tv_nsec)) / PER_ROUND;
        if (ns < best) best = ns;
        p5_pool_destroy(&p);
    }
    printf("p5_pool_get 延迟: %.2f ns/次（最佳轮，判据 <= 13ns）\n", best);
    CHECK(best <= 13.0, "取块延迟 %.2fns 超过 13ns", best);
    free(base);
}

int main(void) {
    setbuf(stdout, NULL);
    test_distinct();
    test_return_reuse();
    test_single_block_cycle();
    test_bad_put();
    test_small_obj();
    test_sweep();
    test_unaligned_base();
    test_reset();
    test_latency();
    if (failures) { printf("pool 测试失败 %d 处\n", failures); return 1; }
    printf("pool 全部判据通过\n");
    return 0;
}
