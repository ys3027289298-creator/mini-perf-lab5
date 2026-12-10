/* 环形队列 p5_queue 契约测试：单条/整批语义一致、推满失败、FIFO 顺序、
 * 跨环尾两段拆拷、全有或全无、封送计数、随机模型对照、容量放大正确性。
 * 退出码 0 = 全部通过；失败打印 QUEUE FAIL 并返回 1。 */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "perf5.h"

static int g_fail = 0;
static int g_checks = 0;

#define CHECK(cond, msg) do { \
    g_checks++; \
    if (!(cond)) { printf("QUEUE FAIL: %s (line %d)\n", msg, __LINE__); g_fail = 1; } \
} while (0)

/* 最小确定性 LCG，返回非负 [0, 2^31)；需要 int 负载时直接 (int) 转换即可 */
static uint64_t g_rng = 0x123456789abcdef0ULL;
static int rnd(void) {
    g_rng = g_rng * 6364136223846793005ULL + 1442695040888963407ULL;
    return (int)((g_rng >> 33) & 0x7fffffff);
}

static void test_basic_single(void) {
    enum { CAP = 8 };
    int buf[CAP];
    p5_queue q;
    p5_queue_init(&q, buf, CAP);
    CHECK(p5_queue_len(&q) == 0, "init len 0");
    CHECK(p5_queue_room(&q) == CAP, "init room cap");
    for (int i = 0; i < CAP; i++) CHECK(p5_queue_push(&q, 100 + i) == 1, "push ok");
    CHECK(p5_queue_len(&q) == CAP, "len == cap");
    CHECK(p5_queue_room(&q) == 0, "room 0 when full");
    CHECK(p5_queue_push(&q, 999) == 0, "full single push fails");
    CHECK(p5_queue_len(&q) == CAP, "len unchanged after failed push");
    int v = -1;
    for (int i = 0; i < CAP; i++) {
        CHECK(p5_queue_pop(&q, &v) == 1, "pop ok");
        CHECK(v == 100 + i, "FIFO value");
    }
    CHECK(p5_queue_len(&q) == 0, "empty len 0");
    CHECK(p5_queue_pop(&q, &v) == 0, "pop empty fails");
    /* 清空后仍可继续用（单调下标 + 取模回环） */
    CHECK(p5_queue_push(&q, 7) == 1, "push after drain");
    CHECK(p5_queue_pop(&q, &v) == 1 && v == 7, "pop after drain");
}

static void test_batch_exact_and_full(void) {
    enum { CAP = 16 };
    int buf[CAP], src[CAP], dst[CAP];
    for (int i = 0; i < CAP; i++) src[i] = i * 3 - 5;
    p5_queue q;
    p5_queue_init(&q, buf, CAP);
    CHECK(p5_queue_push_batch(&q, src, CAP) == CAP, "batch exact fit returns n");
    CHECK(p5_queue_len(&q) == CAP, "batch len cap");
    CHECK(p5_queue_push_batch(&q, src, 1) == 0, "batch one into full fails");
    CHECK(p5_queue_push_batch(&q, src, CAP) == 0, "batch full-size into full fails");
    CHECK(p5_queue_len(&q) == CAP, "full failures leave len");
    size_t k = p5_queue_pop_batch(&q, dst, CAP);
    CHECK(k == CAP, "pop batch returns n");
    CHECK(memcmp(dst, src, CAP * sizeof(int)) == 0, "batch FIFO equal");
    CHECK(p5_queue_len(&q) == 0, "drained");
}

static void test_batch_all_or_nothing(void) {
    enum { CAP = 8 };
    int buf[CAP];
    int src[5] = {1, 2, 3, 4, 5};
    p5_queue q;
    p5_queue_init(&q, buf, CAP);
    CHECK(p5_queue_push_batch(&q, src, 5) == 5, "push 5");
    CHECK(p5_queue_len(&q) == 5, "len 5");
    /* 只剩 3 格，整批 4 个放不下 -> 全部拒绝，原 5 个不变 */
    int big[4] = {9, 9, 9, 9};
    CHECK(p5_queue_push_batch(&q, big, 4) == 0, "oversize batch rejected");
    CHECK(p5_queue_len(&q) == 5, "all-or-nothing keeps len");
    int out[8];
    CHECK(p5_queue_pop_batch(&q, out, 8) == 5, "pop existing 5");
    CHECK(out[0] == 1 && out[4] == 5, "existing order intact");
    /* 恰好 3 格的整批成功 */
    int tail[3] = {6, 7, 8};
    CHECK(p5_queue_push_batch(&q, tail, 3) == 3, "fit remainder batch ok");
    CHECK(p5_queue_len(&q) == 3, "len 3");
    CHECK(p5_queue_pop_batch(&q, out, 3) == 3 && out[0] == 6 && out[2] == 8,
          "remainder order");
}

/* 制造 head 偏移后整批推入必然跨环尾（尾段 + 头段） */
static void test_push_wrap(void) {
    enum { CAP = 100 };
    static int buf[CAP];
    p5_queue q;
    p5_queue_init(&q, buf, CAP);
    int head_vals[60];
    for (int i = 0; i < 60; i++) head_vals[i] = i + 1;
    CHECK(p5_queue_push_batch(&q, head_vals, 60) == 60, "occupy 60");
    int tmp[60];
    CHECK(p5_queue_pop_batch(&q, tmp, 60) == 60, "pop prefix 60 -> head=60");
    /* tail=60, head=60；再推 80：起点 60，尾段 40(位置60..99) + 头段 40(0..39) */
    int tail_vals[80];
    for (int i = 0; i < 80; i++) tail_vals[i] = 1000 + i;
    CHECK(p5_queue_push_batch(&q, tail_vals, 80) == 80, "wrap push 80");
    CHECK(p5_queue_len(&q) == 80, "len 80 after wrap push");
    int out[80];
    CHECK(p5_queue_pop_batch(&q, out, 80) == 80, "wrap pop 80");
    CHECK(memcmp(out, tail_vals, 80 * sizeof(int)) == 0, "wrap push FIFO exact");
}

/* 队列里有数据且跨环尾时整批弹出也拆两段 */
static void test_pop_wrap(void) {
    enum { CAP = 32 };
    static int buf[CAP];
    p5_queue q;
    p5_queue_init(&q, buf, CAP);
    int a[24];
    for (int i = 0; i < 24; i++) a[i] = 200 + i;
    CHECK(p5_queue_push_batch(&q, a, 24) == 24, "push 24 (tail 24)");
    int pre[16];
    CHECK(p5_queue_pop_batch(&q, pre, 16) == 16, "pop 16 -> head 16");
    /* 剩余 8 个在位置 16..23；再推 24 个：tail=48 -> start=16，
     * 尾段 16(位置16..31) + 头段 8(0..7)，队列共 32 个恰好满 */
    int b[24];
    for (int i = 0; i < 24; i++) b[i] = 300 + i;
    CHECK(p5_queue_push_batch(&q, b, 24) == 24, "refill across tail");
    CHECK(p5_queue_len(&q) == 32, "full again");
    int out[32];
    size_t k = p5_queue_pop_batch(&q, out, 32);
    CHECK(k == 32, "pop all wrapped");
    int expect[32];
    memcpy(expect, a + 16, 8 * sizeof(int));   /* 旧的后 8 个 */
    memcpy(expect + 8, b, 24 * sizeof(int));   /* 新推的 24 个 */
    CHECK(memcmp(out, expect, 32 * sizeof(int)) == 0, "pop-wrap FIFO exact");
}

static void test_cap_one(void) {
    int buf[1];
    p5_queue q;
    p5_queue_init(&q, buf, 1);
    int x = 42, out = 0;
    CHECK(p5_queue_push_batch(&q, &x, 1) == 1, "cap1 batch push");
    CHECK(p5_queue_push_batch(&q, &x, 1) == 0, "cap1 full rejects");
    CHECK(p5_queue_pop_batch(&q, &out, 1) == 1 && out == 42, "cap1 pop");
    CHECK(p5_queue_push(&q, 5) == 1 && p5_queue_pop(&q, &out) == 1 && out == 5,
          "cap1 scalar reuse");
}

static void test_marshal_counters(void) {
    p5_queue_reset_marshal_counters();
    CHECK(p5_queue_marshal_calls() == 0, "counters reset");
    enum { CAP = 4 };
    int buf[CAP], src[CAP] = {1, 2, 3, 4}, dst[CAP];
    p5_queue q;
    p5_queue_init(&q, buf, CAP);
    CHECK(p5_queue_push_batch(&q, src, CAP) == CAP, "one batch push");
    CHECK(p5_queue_pop_batch(&q, dst, CAP) == CAP, "one batch pop");
    CHECK(p5_queue_marshal_in_calls() == 1, "kernel in calls == 1");
    CHECK(p5_queue_marshal_out_calls() == 1, "kernel out calls == 1");
    CHECK(p5_queue_marshal_calls() == 2, "total marshal crossings == 2");
    /* 单条路径不经过批量计数器 */
    CHECK(p5_queue_push(&q, 1) == 1 && p5_queue_pop(&q, dst) == 1, "scalar path");
    CHECK(p5_queue_marshal_calls() == 2, "scalar ops do not add batch crossings");
}

/* 随机模型：用 C 数组做朴素 FIFO 模型，混合单条/整批（含越界整批）操作 */
static void test_random_model(void) {
    for (int trial = 0; trial < 300; trial++) {
        size_t cap = 1 + (size_t)(rnd() % 40);
        int *buf = (int *)malloc(cap * sizeof(int));
        int *model = (int *)malloc((cap + 8) * sizeof(int));
        p5_queue q;
        p5_queue_init(&q, buf, cap);
        size_t mlen = 0;
        for (int step = 0; step < 400; step++) {
            int op = rnd() % 10;
            if (op < 5) {
                /* 整批推：k 可能超过容量，验证全有或全无 */
                size_t k = 1 + (size_t)(rnd() % (cap + 6));
                int *vals = (int *)malloc(k * sizeof(int));
                for (size_t i = 0; i < k; i++) vals[i] = rnd();
                size_t got = p5_queue_push_batch(&q, vals, k);
                if (mlen + k <= cap) {
                    CHECK(got == k, "model: fit batch accepted");
                    memcpy(model + mlen, vals, k * sizeof(int));
                    mlen += k;
                } else {
                    CHECK(got == 0, "model: oversize batch all-rejected");
                    CHECK(p5_queue_len(&q) == mlen, "model: len unchanged");
                }
                free(vals);
            } else if (op < 7) {
                /* 单条推 */
                int v = rnd();
                int ok = p5_queue_push(&q, v);
                if (mlen < cap) { CHECK(ok == 1, "scalar push accepted"); model[mlen++] = v; }
                else CHECK(ok == 0, "scalar push full rejected");
            } else if (op < 9) {
                /* 整批弹 */
                size_t m = 1 + (size_t)(rnd() % (cap + 2));
                int *out = (int *)malloc(m * sizeof(int));
                size_t k = p5_queue_pop_batch(&q, out, m);
                size_t expect = m < mlen ? m : mlen;
                CHECK(k == expect, "model: pop count");
                CHECK(memcmp(out, model, expect * sizeof(int)) == 0, "model: FIFO prefix");
                memmove(model, model + expect, (mlen - expect) * sizeof(int));
                mlen -= expect;
                free(out);
            } else {
                int v = 0;
                if (mlen > 0) {
                    CHECK(p5_queue_pop(&q, &v) == 1, "scalar pop ok");
                    CHECK(v == model[0], "model: scalar FIFO");
                    memmove(model, model + 1, (mlen - 1) * sizeof(int));
                    mlen--;
                } else {
                    CHECK(p5_queue_pop(&q, &v) == 0, "scalar pop empty");
                }
            }
            CHECK(p5_queue_len(&q) == mlen, "model: len tracks");
        }
        /* 全部弹空并比对 */
        int *out = (int *)malloc((mlen ? mlen : 1) * sizeof(int));
        size_t k = p5_queue_pop_batch(&q, out, mlen);
        CHECK(k == mlen && memcmp(out, model, mlen * sizeof(int)) == 0,
              "model: final drain exact");
        free(out); free(model); free(buf);
    }
}

/* 放大到 100 万的顺序正确性（计时门限在 bench_queue / Python 验收里） */
static void test_large_order(void) {
    enum { N = 1000000 };
    int *src = (int *)malloc(N * sizeof(int));
    int *buf = (int *)malloc(N * sizeof(int));
    int *dst = (int *)malloc(N * sizeof(int));
    CHECK(src && buf && dst, "large alloc");
    for (size_t i = 0; i < N; i++) src[i] = (int)(i ^ (i >> 13) ^ 0x5a5a);
    p5_queue q;
    p5_queue_init(&q, buf, N);
    CHECK(p5_queue_push_batch(&q, src, N) == N, "1M batch push");
    CHECK(p5_queue_push_batch(&q, src, 1) == 0, "1M full reject");
    CHECK(p5_queue_pop_batch(&q, dst, N) == N, "1M batch pop");
    CHECK(memcmp(dst, src, N * sizeof(int)) == 0, "1M order exact");
    free(src); free(buf); free(dst);
}

int main(void) {
    setbuf(stdout, NULL);
    test_basic_single();
    test_batch_exact_and_full();
    test_batch_all_or_nothing();
    test_push_wrap();
    test_pop_wrap();
    test_cap_one();
    test_marshal_counters();
    test_random_model();
    test_large_order();
    if (g_fail) {
        printf("QUEUE FAIL: %d check(s) failed out of %d\n", g_fail, g_checks);
        return 1;
    }
    printf("QUEUE_TEST PASSED: all %d ring-queue contract checks ok\n", g_checks);
    return 0;
}
