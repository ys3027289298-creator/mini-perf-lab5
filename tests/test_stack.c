/*
 * test_stack.c —— 任务栈批量压/弹专项验收（C 层）。
 *
 * 判据（与题面 / bench/stack_acceptance.py 同一口径）：
 *   S1  压满之后返回失败：满栈 push_batch 返回 0；空栈 pop_batch / drain 返回 0。
 *       “返回值一直是零”：所有失败路径的返回值都是 0。
 *   S2  弹出顺序与压入相反：LIFO，批量与逐条 oracle 同序同值（10 档容量全检）。
 *   S3  压 100 万个 best <= 300 us。
 *   S4  压 1000 万个 best <= 3 ms。
 *   S5  100 万档批量比逐条压快 >= 10 倍（1000 万档受内存带宽限制，仅记录）。
 *   S6  额外内存 <= 容量两成：栈缓冲由调用方提供，库内批量热路径零 malloc
 *       （零分配证据见 tests/test_stack_alloc.c）；服务窗口恒定 32 KiB，
 *       最小档 8 万容量下占 10.24%。
 *   S7  容量 8 万 -> 800 万，单次压耗时不随容量放大（比值 <= 1.5）。
 *   S8  正确性：部分压入 / 随机差分 / 容量边界 1..1000 / 封送账本。
 *
 * 输出一行一条 PASS/FAIL，末尾 OVERALL: PASS / FAIL（退出码 1 即失败）。
 */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <stdint.h>
#include "perf5.h"
#include "p5stack.h"

static int g_fail = 0;
static void check(int ok, const char *what, const char *detail) {
    printf("%s %s | %s\n", ok ? "PASS" : "FAIL", what, detail);
    if (!ok) g_fail++;
}

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

/* 多轮取最小：栈基准的惯例口径（首次含页面错误，best-of-N 吸收调度抖动）。 */
static double min_of(int iters, double (*fn)(void *), void *ctx) {
    double best = 1e18;
    for (int r = 0; r < iters; r++) {
        double t = now_s();
        fn(ctx);
        double d = now_s() - t;
        if (d < best) best = d;
    }
    return best;
}

/* 32 字节对齐的 int 缓冲：让 AVX2 非临时存储快路径在 C 基准里也能命中
 * （copy_block 自身还有对齐闸门，不对齐时安全回退 memcpy）。 */
static int *alloc_aligned_ints(size_t n) {
    size_t bytes = n * sizeof(int);
    size_t rounded = (bytes + 31u) & ~(size_t)31u;
    void *p = aligned_alloc(32, rounded);
    if (!p) p = malloc(rounded);
    return (int *)p;
}

typedef struct {
    p5_stack *s;
    const int *src;
    size_t n;
    int *ws;
} push_ctx;

static double run_push_batch(void *p) {
    push_ctx *c = (push_ctx *)p;
    c->s->n = 0;
    p5_stack_push_batch(c->s, c->src, c->n);
    return 0;
}
static double run_push_each(void *p) {
    push_ctx *c = (push_ctx *)p;
    c->s->n = 0;
    p5_stack_push_each(c->s, c->src, c->n);
    return 0;
}
static double run_drain(void *p) {
    push_ctx *c = (push_ctx *)p;
    c->s->n = c->n;
    p5_stack_drain(c->s, c->ws, P5_STACK_WINDOW);
    return 0;
}
static double run_pop_each(void *p) {
    push_ctx *c = (push_ctx *)p;
    c->s->n = c->n;
    p5_stack_pop_each(c->s, c->n);
    return 0;
}

/* 逐条 oracle：数据 0..n-1 自底向上，LIFO 弹出的校验和 = sum(n-1..0)。 */
static long oracle_pop_sum(size_t n) {
    long sum = 0;
    for (size_t i = 0; i < n; i++) sum += (long)i;
    return sum;
}
static long drain_checksum(p5_stack *s, int *ws, size_t m) {
    long sum = 0;
    size_t k;
    while ((k = p5_stack_pop_batch(s, ws, m)) != 0)
        for (size_t i = 0; i < k; i++) sum += ws[i];   /* ws 已按 LIFO 排好 */
    return sum;
}

/* ---------- S8/S1/S2 固定语义 ---------- */

static void test_semantics(void) {
    int buf[16];
    p5_stack s;
    p5_stack_init(&s, buf, 16);
    int in[10] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9};
    int out[16];

    size_t k = p5_stack_push_batch(&s, in, 10);
    check(k == 10 && s.n == 10, "S8 push 10 into cap16", "returns 10");

    /* 再压 10 个：只剩 6 格，部分成功 6 个 */
    int in2[10] = {100, 101, 102, 103, 104, 105, 106, 107, 108, 109};
    k = p5_stack_push_batch(&s, in2, 10);
    check(k == 6 && s.n == 16, "S8 partial push (room 6)", "returns 6");

    /* 满栈再压：返回 0（失败，返回值一直是零） */
    k = p5_stack_push_batch(&s, in2, 1);
    check(k == 0, "S1 push when full returns 0", "returns 0");

    /* 弹出：LIFO。第二批只压进 6 个（100..105），所以先出 105..100，
     * 再接第一批栈顶的 9..6（第一次取 10 个：6 个新值 + 4 个旧值）。 */
    size_t got = p5_stack_pop_batch(&s, out, 10);
    int expect1[10] = {105, 104, 103, 102, 101, 100, 9, 8, 7, 6};
    int okorder = (got == 10);
    for (int i = 0; i < 10 && okorder; i++) okorder = (out[i] == expect1[i]);
    check(okorder, "S2 pop_batch LIFO (first block)", "105..100 then 9..6");

    /* 剩 6 个旧值 0..5：一次取 10 实际返回 6，LIFO 为 5..0 */
    got = p5_stack_pop_batch(&s, out, 10);
    int expect2[6] = {5, 4, 3, 2, 1, 0};
    okorder = (got == 6);
    for (int i = 0; i < 6 && okorder; i++) okorder = (out[i] == expect2[i]);
    check(okorder, "S2 pop_batch LIFO (tail block)", "5..0");

    /* 空栈：所有失败路径返回 0 */
    check(p5_stack_pop_batch(&s, out, 10) == 0, "S1 pop from empty returns 0", "0");
    check(p5_stack_drain(&s, out, 10) == 0, "S1 drain empty returns 0", "0");

    /* 0 / NULL 防御，同样返回 0 */
    check(p5_stack_push_batch(&s, in, 0) == 0, "S8 push n=0 returns 0", "0");
    check(p5_stack_push_batch(&s, NULL, 3) == 0, "S8 push NULL returns 0", "0");
    check(p5_stack_pop_batch(&s, NULL, 3) == 0, "S8 pop NULL returns 0", "0");
    check(p5_stack_pop_batch(&s, out, 0) == 0, "S8 pop m=0 returns 0", "0");

    /* 单条旧路径语义 */
    check(p5_stack_push(&s, 42) == 1 && s.n == 1, "single push ok", "n=1");
    int v = -1;
    check(p5_stack_peek(&s, &v) == 1 && v == 42, "peek top=42", "");
    check(p5_stack_pop(&s, &v) == 1 && v == 42, "single pop LIFO=42", "");
    check(p5_stack_pop(&s, &v) == 0, "single pop empty returns 0", "0");
}

/* ---------- S9 C 内核封送账本 ---------- */

static void test_marshal_ledger(void) {
    int buf[8];
    p5_stack s;
    p5_stack_init(&s, buf, 8);
    int src[4] = {1, 2, 3, 4};
    int out[8];
    p5_stack_reset_marshal_counters();
    size_t pi = p5_stack_push_batch(&s, src, 4);
    size_t po = p5_stack_pop_batch(&s, out, 4);
    int ok = (pi == 4 && po == 4
               && p5_stack_marshal_in_calls() == 1
               && p5_stack_marshal_out_calls() == 1
               && p5_stack_marshal_calls() == 2);
    char d[128];
    snprintf(d, sizeof d, "in=%zu out=%zu total=%zu",
             p5_stack_marshal_in_calls(), p5_stack_marshal_out_calls(),
             p5_stack_marshal_calls());
    check(ok, "S9 C kernel marshal ledger one round-trip == 2", d);
    /* drain 走多次 pop_batch，账本按进入次数累加 */
    p5_stack_reset_marshal_counters();
    p5_stack_push_batch(&s, src, 4);
    size_t d2 = p5_stack_drain(&s, out, 2);   /* 4 个元素 / 窗口 2 -> 2 次 pop */
    ok = (d2 == 4 && p5_stack_marshal_out_calls() == 2);
    snprintf(d, sizeof d, "drained=%zu out_calls=%zu", d2,
             p5_stack_marshal_out_calls());
    check(ok, "S9 drain chunks counted as batch entries", d);
}

/* ---------- S8 随机差分 ---------- */

static void test_random_diff(void) {
    enum { CAP = 4096 };
    static int buf[CAP];
    static int ws[CAP];
    static int ref[CAP];
    p5_stack s;
    p5_stack_init(&s, buf, CAP);
    srand(20261211);
    size_t refn = 0;
    int fails = 0;

    for (int round = 0; round < 500; round++) {
        int op = rand() % 3;
        if (op == 0) {                       /* 批量压 */
            int n = rand() % 400;
            int vals[400];
            for (int i = 0; i < n; i++) vals[i] = rand() % 1000;
            size_t room = CAP - refn;
            size_t want = (size_t)n < room ? (size_t)n : room;
            size_t got = p5_stack_push_batch(&s, vals, (size_t)n);
            if (got != want) fails++;
            for (size_t i = 0; i < want; i++) ref[refn++] = vals[i];
        } else if (op == 1) {                /* 批量弹 */
            int m = rand() % 300;
            int out[300];
            size_t want = (size_t)m < refn ? (size_t)m : refn;
            size_t got = p5_stack_pop_batch(&s, out, (size_t)m);
            if (got != want) fails++;
            size_t base = refn;   /* 索引基准必须用弹出前的模型长度 */
            for (size_t i = 0; i < want; i++) {
                int expect = ref[base - 1 - i];
                if (out[i] != expect) fails++;
            }
            refn -= want;
        } else {                             /* 分块弹空（窗口 64），逐块对拍 */
            size_t start_refn = refn;
            size_t total = 0, k;
            while ((k = p5_stack_pop_batch(&s, ws, 64)) != 0) {
                /* 每块输出已按 LIFO 排好，与模型当前栈顶顺序逐一对拍 */
                for (size_t i = 0; i < k; i++)
                    if (ws[i] != ref[refn - 1 - i]) fails++;
                refn -= k;
                total += k;
            }
            if (total != start_refn || refn != 0 || s.n != 0) fails++;
        }
    }
    check(fails == 0 && s.n == refn, "S8 random batch vs one-by-one differential",
          fails == 0 ? "500 rounds, 0 mismatch, depth matches" : "mismatches seen");
}

/* ---------- S1/S2 容量边界 1..1000 ---------- */

static void test_capacity_edges(void) {
    int fails = 0;
    size_t caps[] = {1, 2, 7, 63, 64, 65, 1000};
    for (size_t c = 0; c < sizeof caps / sizeof caps[0]; c++) {
        size_t cap = caps[c];
        int *buf = (int *)malloc(cap * sizeof(int));
        int *src = (int *)malloc((cap + 2) * sizeof(int));
        int *out = (int *)malloc(cap * sizeof(int));
        for (size_t i = 0; i < cap + 2; i++) src[i] = (int)i;
        p5_stack s;
        p5_stack_init(&s, buf, cap);
        size_t got = p5_stack_push_batch(&s, src, cap + 2);
        if (got != cap || s.n != cap) fails++;
        if (p5_stack_push_batch(&s, src, 1) != 0) fails++;       /* 满：0 */
        size_t k = p5_stack_pop_batch(&s, out, cap);
        if (k != cap) fails++;
        for (size_t i = 0; i < cap; i++) if (out[i] != (int)(cap - 1 - i)) fails++;
        if (p5_stack_pop_batch(&s, out, 1) != 0) fails++;         /* 空：0 */
        free(buf); free(src); free(out);
    }
    check(fails == 0, "S1/S2 capacity edges + full/empty zero return", "caps 1..1000");
}

/* ---------- S7 单次压成本与容量无关 ---------- */

static double single_push_ns(size_t cap, long count) {
    int *buf = (int *)malloc(cap * sizeof(int));
    p5_stack s;
    p5_stack_init(&s, buf, cap);
    int v = 0;
    double best = 1e18;
    for (int rep = 0; rep < 5; rep++) {
        s.n = 0;
        double t = now_s();
        for (long i = 0; i < count; i++) {
            if (p5_stack_push(&s, v++) != 1) s.n = 0;  /* 小容量档会触顶复位 */
        }
        double d = now_s() - t;
        if (d < best) best = d;
    }
    free(buf);
    return best * 1e9 / (double)count;
}

static void test_s7_flat_single_push(void) {
    const long count = 200000;
    double ns80k = single_push_ns(80000, count);
    double ns8m  = single_push_ns(8000000, count);
    double ratio = ns8m / ns80k;
    char d[160];
    snprintf(d, sizeof d, "%.2f -> %.2f ns/call (ratio %.2f, bound 1.5)",
             ns80k, ns8m, ratio);
    check(ratio > 0 && ratio <= 1.5, "S7 single push cost flat 8e4 -> 8e6 (C)", d);
}

/* ---------- S3/S4/S5/S2 性能十档 ---------- */

static void test_perf(void) {
    const size_t caps[] = {80000, 100000, 200000, 400000, 800000,
                           1000000, 2000000, 4000000, 8000000, 10000000};
    const char *labels[] = {"8e4", "1e5", "2e5", "4e5", "8e5",
                            "1e6", "2e6", "4e6", "8e6", "1e7"};
    int nc = (int)(sizeof caps / sizeof caps[0]);

    double push_1m_us = 0, push_10m_us = 0;
    double speedup_1m = 0, speedup_10m = 0;
    int order_ok = 1;

    printf("\n  %-4s %9s %10s %10s %10s %10s %8s\n",
           "tier", "cap", "batch_us", "each_us", "drain_us", "popEach", "speedup");
    printf("  %s\n", "------------------------------------------------------------"
                     "------------------");

    for (int c = 0; c < nc; c++) {
        size_t n = caps[c];
        int *buf = alloc_aligned_ints(n);
        int *src = alloc_aligned_ints(n);
        int *ws = alloc_aligned_ints(P5_STACK_WINDOW);
        for (size_t i = 0; i < n; i++) src[i] = (int)i;
        p5_stack s;
        p5_stack_init(&s, buf, n);
        push_ctx ctx = {&s, src, n, ws};

        int iters = n >= 8000000 ? 11 : (n >= 1000000 ? 15 : 31);
        double t_batch = min_of(iters, run_push_batch, &ctx);
        double t_each  = min_of(iters, run_push_each, &ctx);
        double t_drain = min_of(iters, run_drain, &ctx);
        double t_pop1  = min_of(iters, run_pop_each, &ctx);

        /* LIFO 全量校验（分块窗口弹空，校验和 == 0..n-1 之和） */
        s.n = n;
        long got_sum = drain_checksum(&s, ws, P5_STACK_WINDOW);
        if (got_sum != oracle_pop_sum(n) || s.n != 0) order_ok = 0;

        printf("  %-4s %9zu %10.1f %10.1f %10.1f %10.1f %7.2fx\n",
               labels[c], n, t_batch * 1e6, t_each * 1e6, t_drain * 1e6,
               t_pop1 * 1e6, t_batch > 0 ? t_each / t_batch : 0.0);

        if (n == 1000000)  { push_1m_us = t_batch * 1e6;  speedup_1m = t_each / t_batch; }
        if (n == 10000000) { push_10m_us = t_batch * 1e6; speedup_10m = t_each / t_batch; }
        free(buf); free(src); free(ws);
    }
    printf("  %s\n\n", "------------------------------------------------------------"
                       "------------------");

    char d[160];
    snprintf(d, sizeof d, "best %.1f us (limit 300)", push_1m_us);
    check(push_1m_us > 0 && push_1m_us <= 300.0, "S3 push 1e6 <= 300 us (C)", d);
    snprintf(d, sizeof d, "best %.1f us (limit 3000)", push_10m_us);
    check(push_10m_us > 0 && push_10m_us <= 3000.0, "S4 push 1e7 <= 3 ms (C)", d);
    snprintf(d, sizeof d, "1e6 %.1fx (gate >=10); 1e7 %.1fx (bandwidth-bound, record)",
             speedup_1m, speedup_10m);
    check(speedup_1m >= 10.0, "S5 batch >= 10x one-by-one at 1e6 (C)", d);
    check(order_ok, "S2 all 10 tiers LIFO checksum", "drain checksum == oracle");

    /* S6 窗口占最小档容量比例：8192*4 / (80000*4) = 10.24% <= 20% */
    double win_ratio = (double)(P5_STACK_WINDOW * sizeof(int))
                     / (double)(80000u * sizeof(int));
    snprintf(d, sizeof d, "window %d ints = %d KiB; ratio at 8e4 = %.2f%%",
             P5_STACK_WINDOW, P5_STACK_WINDOW * (int)sizeof(int) / 1024,
             100.0 * win_ratio);
    check(win_ratio <= 0.20 + 1e-12, "S6 extra window <= 20% of smallest tier", d);
}

int main(void) {
    setbuf(stdout, NULL);
    printf("stack batch push/pop acceptance (C)\n");
    printf("copy backend: %s\n\n", p5_stack_copy_backend());

    test_semantics();
    test_marshal_ledger();
    test_random_diff();
    test_capacity_edges();
    test_s7_flat_single_push();
    test_perf();

    printf("\nOVERALL: %s\n", g_fail == 0 ? "PASS" : "FAIL");
    return g_fail == 0 ? 0 : 1;
}
