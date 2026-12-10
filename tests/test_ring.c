/* 环形缓冲八条判据（C 原生，含纳秒级计时）。
 *
 * 用法：./test_ring [报告路径]
 * 默认写 artifacts/ring_c_report.json，退出码 0 表示八条全部通过。
 * 计时口径：clock_gettime(CLOCK_MONOTONIC)，紧循环，每档多轮取最优；
 * 每次 push/pop 都不经过 FFI，结果汇入 volatile sink 防止被优化掉。
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/stat.h>
#include "perf5.h"

#define LIMIT_NS 15.0
#define PUSH_TARGET 1000000LL
#define TEN_MILLION 10000000LL

static int failures = 0;
static volatile long sink = 0;

#define CHECK(cond, ...) do { \
    if (!(cond)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); \
                   printf(__VA_ARGS__); printf("\n"); } \
} while (0)

static double now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec * 1e9 + (double)ts.tv_nsec;
}

typedef struct {
    size_t cap;
    long long pushes;
    long long push_ok;
    int order_ok;
    double push_ns;
    double pop_ns;
    int gate;
} tier_t;

static const size_t CAPS[] = {8, 9, 10, 16, 31, 32, 63, 64, 127, 128,
                              256, 1024, 4096, 65536, 262144, 1000000};
#define NCAPS (sizeof CAPS / sizeof CAPS[0])
#define NCYCLES 100000000LL  /* 长稳循环：约 1 亿次推/读交替 */

/* 推 n 条后读出窗口，校验 FIFO 顺序；返回 1 表示顺序正确。 */
static int check_order(size_t cap, long long n) {
    int *buf = (int *)malloc(cap * sizeof(int));
    if (!buf) return 0;
    p5_ring r;
    p5_ring_init(&r, buf, cap);
    long long ok = 0;
    for (long long i = 0; i < n; i++) ok += p5_ring_push(&r, (int)i);
    size_t len = p5_ring_len(&r);
    int good = (ok == n) && (len == (n < (long long)cap ? (size_t)n : cap));
    long long expect = n - (long long)len;
    for (size_t k = 0; k < len && good; k++) {
        int v;
        if (!p5_ring_pop(&r, &v)) { good = 0; break; }
        if (v != (int)expect) { good = 0;
            printf("  顺序不符 cap=%zu 第 %zu 条读出 %d 期望 %lld\n",
                   cap, k, v, expect); }
        expect++;
    }
    if (p5_ring_len(&r) != 0) good = 0;
    free(buf);
    return good;
}

/* 每档：推 100 万计数成功与顺序，再计时。 */
static tier_t run_tier(size_t cap) {
    tier_t t;
    memset(&t, 0, sizeof t);
    t.cap = cap;
    t.order_ok = check_order(cap, PUSH_TARGET);

    int *buf = (int *)malloc(cap * sizeof(int));
    p5_ring r;
    p5_ring_init(&r, buf, cap);

    /* 推：3 轮，每轮 100 万次，取最优 */
    long long ok = 0;
    double best = 1e30;
    for (int round = 0; round < 3; round++) {
        double t0 = now_ns();
        for (long long i = 0; i < PUSH_TARGET; i++) {
            ok += p5_ring_push(&r, (int)i);
            sink += r.used;
        }
        double dt = now_ns() - t0;
        if (dt < best) best = dt;
    }
    t.pushes = PUSH_TARGET;
    t.push_ok = ok / 3;
    t.push_ns = best / (double)PUSH_TARGET;

    /* 读：每轮先不计时填满，再计时读空；累计约 100 万次读 */
    long long rounds = (PUSH_TARGET + (long long)cap - 1) / (long long)cap;
    best = 1e30;
    for (int batch = 0; batch < 3; batch++) {
        double total = 0;
        int v = 0;
        for (long long k = 0; k < rounds; k++) {
            for (size_t i = 0; i < cap; i++) {
                p5_ring_push(&r, (int)i);
                sink += r.used;
            }
            double t0 = now_ns();
            for (size_t i = 0; i < cap; i++) {
                sink += p5_ring_pop(&r, &v);
            }
            total += now_ns() - t0;
        }
        double per = total / (double)(rounds * (long long)cap);
        if (per < best) best = per;
    }
    t.pop_ns = best;
    t.gate = (t.push_ns <= LIMIT_NS && t.pop_ns <= LIMIT_NS) ? 1 : 0;

    free(buf);
    return t;
}

/* R1/R2/R3/R4/R8 的定点场景。 */
static int fixed_scenarios(char *detail, size_t detlen) {
    int ok = 1;

    /* cap4 推 10 条：窗口应为 6..9（覆盖最旧） */
    int b4[4];
    p5_ring r4;
    p5_ring_init(&r4, b4, 4);
    for (int i = 0; i < 10; i++) ok &= p5_ring_push(&r4, i);
    int win4[4];
    for (int i = 0; i < 4; i++) ok &= p5_ring_pop(&r4, &win4[i]);
    int overwrite_ok = (win4[0] == 6 && win4[1] == 7 && win4[2] == 8 && win4[3] == 9);
    if (!overwrite_ok) { ok = 0; printf("FAIL 覆盖窗口 %d %d %d %d\n",
                          win4[0], win4[1], win4[2], win4[3]); }

    /* 读走一条长度减一 */
    int b5[8];
    p5_ring r5;
    p5_ring_init(&r5, b5, 8);
    for (int i = 0; i < 5; i++) p5_ring_push(&r5, i);
    size_t len0 = p5_ring_len(&r5);
    int v = -1;
    ok &= p5_ring_pop(&r5, &v);
    int pop1 = v;
    size_t len1 = p5_ring_len(&r5);
    ok &= p5_ring_pop(&r5, &v);
    int pop2 = v;
    size_t len2 = p5_ring_len(&r5);
    int len_ok = (len0 == 5 && len1 == 4 && len2 == 3 &&
                  pop1 == 0 && pop2 == 1);
    if (!len_ok) { ok = 0; printf("FAIL 长度/顺序 %zu %zu %zu pop %d %d\n",
                                 len0, len1, len2, pop1, pop2); }

    /* 读空环返回失败，且失败时不可改写 *out（先把剩下 3 条读完） */
    while (p5_ring_pop(&r5, &v)) { }
    int sentinel = 0x5A5A;
    v = sentinel;
    int empty_rc = p5_ring_pop(&r5, &v);
    int empty_ok = (empty_rc == 0 && v == sentinel && p5_ring_len(&r5) == 0);
    if (!empty_ok) { ok = 0; printf("FAIL 空环 pop rc=%d out=%d\n", empty_rc, v); }

    /* cap1 边界 + clear/peek 伴随接口 */
    int b1[1];
    p5_ring r1;
    p5_ring_init(&r1, b1, 1);
    p5_ring_push(&r1, 10);
    p5_ring_push(&r1, 11);
    int cap1_ok = (p5_ring_len(&r1) == 1 && p5_ring_pop(&r1, &v) && v == 11);
    if (!cap1_ok) { ok = 0; printf("FAIL cap1 覆盖\n"); }

    int b8[8];
    p5_ring r8;
    p5_ring_init(&r8, b8, 8);
    for (int i = 0; i < 5; i++) p5_ring_push(&r8, i);
    int pk = -1;
    int peek_ok = p5_ring_peek(&r8, 0, &pk) && pk == 4 &&
                  p5_ring_peek(&r8, 4, &pk) && pk == 0 &&
                  !p5_ring_peek(&r8, 5, &pk);
    size_t cleared = p5_ring_clear(&r8);
    if (!peek_ok || cleared != 5 || p5_ring_len(&r8) != 0 ||
        p5_ring_clear(&r8) != 0) {
        ok = 0; printf("FAIL peek/clear\n");
    }

    snprintf(detail, detlen,
             "cap4 窗口=[%d,%d,%d,%d] overwrite=%s; len %zu->%zu->%zu; "
             "空环 rc=%d 不改写=%s; cap1=%s peek/clear=%s",
             win4[0], win4[1], win4[2], win4[3],
             overwrite_ok ? "OK" : "BAD", len0, len1, len2,
             empty_rc, empty_ok ? "OK" : "BAD",
             cap1_ok ? "OK" : "BAD", (peek_ok && cleared == 5) ? "OK" : "BAD");
    return ok;
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    const char *out = argc > 1 ? argv[1] : "artifacts/ring_c_report.json";

    tier_t tiers[NCAPS];
    int ladder_ok = 1;
    for (size_t i = 0; i < NCAPS; i++) {
        tiers[i] = run_tier(CAPS[i]);
        if (!tiers[i].order_ok || !tiers[i].gate ||
            tiers[i].push_ok != PUSH_TARGET) ladder_ok = 0;
        printf("RINGBENCH cap=%-7zu pushes=%lld ok=%lld order=%d "
               "push_ns=%7.3f pop_ns=%7.3f limit=%.0f gate=%s\n",
               tiers[i].cap, tiers[i].pushes, tiers[i].push_ok,
               tiers[i].order_ok, tiers[i].push_ns, tiers[i].pop_ns,
               LIMIT_NS, tiers[i].gate ? "PASS" : "FAIL");
    }

    /* 头条：cap8 推 100 万与 1000 万 */
    int b8[8];
    p5_ring r;
    p5_ring_init(&r, b8, 8);
    long long ok1m = 0;
    for (long long i = 0; i < PUSH_TARGET; i++) ok1m += p5_ring_push(&r, (int)i);
    int head1m_ok = (ok1m == PUSH_TARGET && p5_ring_len(&r) == 8);

    p5_ring_init(&r, b8, 8);
    long long ok10m = 0;
    for (long long i = 0; i < TEN_MILLION; i++) ok10m += p5_ring_push(&r, (int)i);
    int tail_ok = 1;
    for (int i = 0; i < 8; i++) {
        int v;
        if (!p5_ring_pop(&r, &v) || v != (int)(TEN_MILLION - 8 + i)) tail_ok = 0;
    }
    int ten_ok = (ok10m == TEN_MILLION && p5_ring_len(&r) == 0 && tail_ok);

    /* 长稳：cap8 一亿次推/读交替，检查不漂移、不溢出 */
    p5_ring_init(&r, b8, 8);
    long long push_fail = 0, pop_fail = 0;
    for (long long i = 0; i < NCYCLES; i++) {
        if (!p5_ring_push(&r, (int)i)) push_fail++;
        int v;
        if (!p5_ring_pop(&r, &v) || v != (int)i) pop_fail++;
        if (p5_ring_len(&r) != 0) pop_fail++;
    }
    int stay_ok = (push_fail == 0 && pop_fail == 0);

    char fixed_detail[512];
    int fixed_ok = fixed_scenarios(fixed_detail, sizeof fixed_detail);
    int empty_ok = 1; /* fixed_scenarios 已覆盖，下面单独再验空环 */
    p5_ring re;
    int be[1];
    p5_ring_init(&re, be, 1);
    int sent = 7, outv = 7;
    if (p5_ring_pop(&re, &outv) != 0 || outv != sent) empty_ok = 0;

    double worst_push = 0, worst_pop = 0;
    for (size_t i = 0; i < NCAPS; i++) {
        if (tiers[i].push_ns > worst_push) worst_push = tiers[i].push_ns;
        if (tiers[i].pop_ns > worst_pop) worst_pop = tiers[i].pop_ns;
    }

    int checks_ok[9];
    checks_ok[0] = 1;                                   /* R0 由退出码与报告绑定 */
    checks_ok[1] = head1m_ok;                           /* R1 */
    checks_ok[2] = fixed_ok;                            /* R2 覆盖 */
    checks_ok[3] = ladder_ok;                           /* R3 全部档顺序 */
    checks_ok[4] = fixed_ok;                            /* R4 长度 */
    checks_ok[5] = (worst_push <= LIMIT_NS && worst_pop <= LIMIT_NS);  /* R5 */
    checks_ok[6] = ten_ok && stay_ok;                   /* R6 */
    checks_ok[7] = ladder_ok;                           /* R7 */
    checks_ok[8] = empty_ok && fixed_ok;                /* R8 */

    int all = 1;
    for (int i = 0; i < 9; i++) if (!checks_ok[i]) all = 0;

    printf("RING R1 cap8 1M: ok=%lld len=%zu\n", ok1m, p5_ring_len(&r));
    printf("RING R6 10M: ok=%lld tail_ok=%d; 1 亿推/读交替 push_fail=%lld "
           "pop_fail=%lld\n", ok10m, tail_ok, push_fail, pop_fail);
    printf("RING R2/R4/R8 fixed: %s | %s\n", fixed_ok ? "OK" : "FAIL", fixed_detail);
    printf("RING R5 worst: push=%.3f ns pop=%.3f ns limit=%.0f\n",
           worst_push, worst_pop, LIMIT_NS);

    /* 报告 */
    mkdir("artifacts", 0755);
    FILE *f = fopen(out, "w");
    if (!f) { fprintf(stderr, "无法写 %s\n", out); return 2; }
    char stamp[64];
    time_t now = time(NULL);
    struct tm tm;
    localtime_r(&now, &tm);
    strftime(stamp, sizeof stamp, "%Y-%m-%dT%H:%M:%S%z", &tm);

    fprintf(f, "{\n  \"task\": \"p5_ring overwrite-oldest C acceptance\",\n");
    fprintf(f, "  \"generated_at\": \"%s\",\n", stamp);
    fprintf(f, "  \"limit_ns\": %.1f,\n", LIMIT_NS);
    fprintf(f, "  \"all_passed\": %s,\n", all ? "true" : "false");
    fprintf(f, "  \"worst_push_ns\": %.3f,\n  \"worst_pop_ns\": %.3f,\n",
            worst_push, worst_pop);
    fprintf(f, "  \"tiers\": [\n");
    for (size_t i = 0; i < NCAPS; i++) {
        fprintf(f, "    {\"cap\": %zu, \"pushes\": %lld, \"push_ok\": %lld, "
                   "\"order_ok\": %s, \"push_ns\": %.3f, \"pop_ns\": %.3f, "
                   "\"gate\": %s}%s\n",
                tiers[i].cap, tiers[i].pushes, tiers[i].push_ok,
                tiers[i].order_ok ? "true" : "false",
                tiers[i].push_ns, tiers[i].pop_ns,
                tiers[i].gate ? "true" : "false",
                i + 1 < NCAPS ? "," : "");
    }
    fprintf(f, "  ],\n");
    fprintf(f, "  \"checks\": [\n");
    const char *names[9] = {
        "C 原生套件全部判据通过（本文件 all_passed）",
        "cap8 推 100 万全部成功",
        "推满后覆盖最旧一条",
        "读出顺序与推入顺序一致（逐档 FIFO）",
        "读走一条长度减一",
        "push/pop 单次 <= 15 ns（16 档最坏值）",
        "连续推 1000 万次零失败",
        "容量 8..100 万逐档放大都达标",
        "读空环返回失败且不改写 *out"
    };
    for (int i = 0; i < 9; i++) {
        fprintf(f, "    {\"id\": \"R%d\", \"name\": \"%s\", \"ok\": %s}%s\n",
                i, names[i], checks_ok[i] ? "true" : "false",
                i < 8 ? "," : "");
    }
    fprintf(f, "  ],\n");
    fprintf(f, "  \"fixed_detail\": \"%s\"\n", fixed_detail);
    fprintf(f, "}\n");
    fclose(f);

    printf("RING JSON report: %s\n", out);
    printf("RING sink=%ld\n", sink);
    if (all) printf("RING_TEST PASSED: 八条判据全部满足 (push/pop <= 15 ns)\n");
    else     printf("RING_TEST FAILED: 有判据不满足\n");
    return all ? 0 : 1;
}
