#include "p5deque.h"
#include "p5_queue_server.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define CHUNK P5_DEQUE_WINDOW

/* 队列契约 + 判据 C 验收。退出码 0 全部通过、1 有失败。 */

/* Sanitizer 插桩会让耗时成倍放大，性能门限只在普通构建下硬判定；
 * 插桩构建仍完整跑契约/顺序/弹空检查，性能只打印报告。 */
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_THREAD__)
#  define P5_INSTRUMENTED 1
#elif defined(__has_feature)
#  if __has_feature(address_sanitizer) || __has_feature(thread_sanitizer)
#    define P5_INSTRUMENTED 1
#  endif
#endif
#ifndef P5_INSTRUMENTED
#  define P5_INSTRUMENTED 0
#endif

static int fails = 0;
static void check(int ok, const char *msg) {
    printf("[%s] %s\n", ok ? "PASS" : "FAIL", msg);
    if (!ok) fails++;
}

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static size_t next_pow2(size_t n) {
    size_t c = 1;
    while (c < n) c <<= 1;
    return c;
}

/* ---- 契约测试 ---- */

static void test_contract(void) {
    enum { CAP = 8 };
    int buf[CAP], out[CAP];
    p5_deque q;
    p5_deque_init(&q, buf, CAP);

    check(p5_deque_len(&q) == 0 && p5_deque_empty(&q), "初始化后为空");
    check(p5_deque_pop(&q, out) == 0, "空队列 pop 返回失败(0)");
    check(p5_deque_pop_batch(&q, out, CAP) == 0, "空队列批量 pop 返回失败(0)");

    for (int i = 0; i < CAP; i++) check(p5_deque_push(&q, i) == 1, "入队成功");
    check(p5_deque_full(&q), "装满后 full");
    check(p5_deque_push(&q, 99) == 0, "满队列 push 返回失败(0)");

    size_t k = p5_deque_pop_batch(&q, out, CAP);
    check(k == CAP && p5_iota_ok(out, CAP, 0), "整批弹出顺序与推入一致");
    check(p5_deque_empty(&q), "弹空后 len==0");
    check(p5_deque_pop_batch(&q, out, 1) == 0, "弹空后再弹返回失败(0)");

    /* 环形回绕：先弹一部分再推，跨越缓冲末尾 */
    p5_deque_init(&q, buf, CAP);
    for (int i = 0; i < 5; i++) p5_deque_push(&q, i);
    p5_deque_pop(&q, out);
    p5_deque_pop(&q, out);
    for (int i = 5; i < 10; i++) p5_deque_push(&q, i);   /* 回绕写入，余量正好 5 个 */
    k = p5_deque_pop_batch(&q, out, CAP);
    check(k == 8 && p5_iota_ok(out, 8, 2), "回绕后整批弹出顺序仍正确");

    /* 批量入队 + 部分弹出：容量不足只放能放下的部分 */
    p5_deque_init(&q, buf, CAP);
    int in[12];
    for (int i = 0; i < 12; i++) in[i] = i;
    k = p5_deque_push_batch(&q, in, 12);
    check(k == CAP && p5_deque_len(&q) == CAP, "批量入队容量不足只入能放下的");
    k = p5_deque_pop_batch(&q, out, 3);
    check(k == 3 && p5_iota_ok(out, 3, 0), "部分批量弹出");
    k = p5_deque_push_batch(&q, in + 8, 4);             /* 空出 3 格，只能放 3 个 */
    check(k == 3, "部分批量入队返回实际入队数");
    k = p5_deque_pop_batch(&q, out, CAP);
    check(k == CAP && p5_iota_ok(out, CAP, 3), "混合后内容为 3..10 的回绕序");
    check(out[0] == 3 && out[4] == 7 && out[5] == 8 && out[7] == 10,
          "回绕混合内容逐项正确");

    /* 逐条与整批同序 */
    p5_deque_init(&q, buf, CAP);
    for (int i = 0; i < CAP; i++) p5_deque_push(&q, i);
    int each[CAP];
    for (int i = 0; i < CAP; i++) check(p5_deque_pop(&q, &each[i]) == 1, "逐条弹出");
    check(p5_iota_ok(each, CAP, 0), "逐条弹出顺序与推入一致");
}

/* ---- 性能：整批弹空 n 个（填充不计时，每次重建队列） ---- */

static void fill_iota(p5_deque *q, size_t n) {
    int tmp[65536];
    size_t done = 0;
    while (done < n) {
        size_t m = n - done < 65536 ? n - done : 65536;
        for (size_t i = 0; i < m; i++) tmp[i] = (int)(done + i);
        size_t got = p5_deque_push_batch(q, tmp, m);
        if (!got) break;
        done += got;
    }
}

/* 单轮：填充（不计时）+ pop_all 计时。 */
static double drain_once(int *buf, size_t cap, size_t n, int *out, int *ok) {
    p5_deque q;
    p5_deque_init(&q, buf, cap);
    fill_iota(&q, n);
    if (p5_deque_len(&q) != n) { *ok = 0; return 1e30; }
    double t0 = now_s();
    size_t popped = p5_deque_pop_all(&q, out, CHUNK);
    double dt = now_s() - t0;
    if (popped != n || p5_deque_len(&q) != 0) *ok = 0;
    return dt;
}

static double drain_ns(int *buf, size_t cap, size_t n, int rounds, int *order_ok) {
    p5_deque q;
    int *out = (int *)malloc((size_t)CHUNK * sizeof(int));
    int *verify = (int *)malloc((size_t)CHUNK * sizeof(int));
    double best = 1e30;
    *order_ok = 1;
    for (int r = 0; r < rounds; r++) {
        double dt = drain_once(buf, cap, n, out, order_ok);
        if (dt < best) best = dt;
    }
    /* 顺序校验放在计时窗口之外，避免污染测得的弹出成本 */
    if (*order_ok) {
        p5_deque_init(&q, buf, cap);
        fill_iota(&q, n);
        size_t seen = 0;
        while (seen < n) {
            size_t k = p5_deque_pop_batch(&q, verify, CHUNK);
            if (!k) break;
            for (size_t i = 0; i < k; i++)
                if (verify[i] != (int)(seen + i)) *order_ok = 0;
            seen += k;
        }
        if (seen != n || p5_deque_len(&q) != 0 ||
            p5_deque_pop_batch(&q, verify, 1) != 0) *order_ok = 0;
    }
    free(out);
    free(verify);
    return best * 1e9;
}

static double each_ns(int *buf, size_t cap, size_t n, int rounds) {
    p5_deque q;
    double best = 1e30;
    for (int r = 0; r < rounds; r++) {
        p5_deque_init(&q, buf, cap);
        for (size_t i = 0; i < n; i++) p5_deque_push(&q, (int)i);
        double t0 = now_s();
        size_t k = p5_deque_pop_each(&q, n);
        double dt = now_s() - t0;
        if (k != n) dt = 1e30;
        if (dt < best) best = dt;
    }
    return best * 1e9;
}

int main(void) {
    setbuf(stdout, NULL);
    test_contract();

    struct { size_t n; double limit_us; } tiers[] = {
        { 10000, 3.2 },
        { 100000, 32.0 },
        { 1000000, 320.0 },
        { 10000000, 3200.0 },
    };
    printf("\n整批弹空耗时（取多轮最优）\n");
    for (size_t t = 0; t < sizeof tiers / sizeof tiers[0]; t++) {
        size_t n = tiers[t].n;
        size_t cap = next_pow2(n);
        int *buf = (int *)malloc(cap * sizeof(int));
        int order_ok = 0;
        int rounds = n >= 10000000 ? 15 : 21;
        double ns = drain_ns(buf, cap, n, rounds, &order_ok);
        double us = ns / 1e3;
        char msg[256];
        snprintf(msg, sizeof msg,
                 "弹 %zu 个：%.2f us <= %.1f us，顺序=%s，弹空失败=%s%s",
                 n, us, tiers[t].limit_us, order_ok ? "是" : "否",
                 order_ok ? "是" : "否", P5_INSTRUMENTED ? "（插桩构建，只报告）" : "");
        check((P5_INSTRUMENTED || us <= tiers[t].limit_us) && order_ok, msg);
        if (n == 1000000 || n == 10000000) {
            double en = each_ns(buf, cap, n, 7);
            /* 与 C 内逐条循环的比值只作参考；题面“快十倍”的口径是
             * 相对逐条跨 ctypes 封送的旧路径，由 Python 验收 C3 卡硬门限。 */
            printf("       逐条弹出 %zu 个：%.2f us（整批快 %.1fx，对照）\n",
                   n, en / 1e3, en / ns);
        }
        free(buf);
    }

    /* C7：容量放大 16 倍，弹同一批耗时基本不变（<= 1.3x，交错多轮取最优） */
    {
        size_t n = 1000000;
        size_t cap1 = 1u << 20, cap2 = 1u << 24;
        int *b1 = (int *)malloc(cap1 * sizeof(int));
        int *b2 = (int *)malloc(cap2 * sizeof(int));
        int *out = (int *)malloc((size_t)CHUNK * sizeof(int));
        int o1 = 1, o2 = 1;
        double t1 = 1e30, t2 = 1e30;
        for (int r = 0; r < 31; r++) {
            double a = drain_once(b1, cap1, n, out, &o1);
            double b = drain_once(b2, cap2, n, out, &o2);
            if (a < t1) t1 = a;
            if (b < t2) t2 = b;
        }
        char msg[256];
        snprintf(msg, sizeof msg,
                 "容量 1M -> 16M 弹同一批：%.2f us -> %.2f us（%.2fx，上限 1.3x）%s",
                 t1 * 1e6, t2 * 1e6, t2 / t1,
                 P5_INSTRUMENTED ? "（插桩构建，只报告）" : "");
        check(o1 && o2 && (P5_INSTRUMENTED || t2 / t1 <= 1.3), msg);
        free(out); free(b1); free(b2);
    }

    printf("\n%s\n", fails ? "QUEUE C ACCEPTANCE FAILED" : "QUEUE C ACCEPTANCE PASSED");
    return fails ? 1 : 0;
}
