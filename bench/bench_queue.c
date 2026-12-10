#include "p5deque.h"
#include "p5_queue_server.h"
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

/* 纯 C 基准：整批 vs 逐条、逐档放大、服务端任务路径。 */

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

int main(int argc, char **argv) {
    (void)argc; (void)argv;
    size_t ns[] = { 10000, 100000, 1000000, 10000000 };
    int *out = (int *)malloc(P5_DEQUE_WINDOW * sizeof(int));
    printf("%10s %14s %14s %10s %10s\n",
           "n", "整批 best(us)", "逐条 best(us)", "加速比", "us/元素");
    for (size_t t = 0; t < sizeof ns / sizeof ns[0]; t++) {
        size_t n = ns[t], cap = next_pow2(n);
        int *buf = (int *)malloc(cap * sizeof(int));
        p5_deque q;
        double best_batch = 1e30, best_each = 1e30;
        int rounds = n >= 10000000 ? 5 : 15;
        for (int r = 0; r < rounds; r++) {
            p5_deque_init(&q, buf, cap);
            for (size_t i = 0; i < n; i++) p5_deque_push(&q, (int)i);
            double t0 = now_s();
            size_t got = p5_deque_pop_all(&q, out, P5_DEQUE_WINDOW);
            double dt = now_s() - t0;
            if (got != n) dt = 1e30;
            if (dt < best_batch) best_batch = dt;
        }
        for (int r = 0; r < 3; r++) {
            p5_deque_init(&q, buf, cap);
            for (size_t i = 0; i < n; i++) p5_deque_push(&q, (int)i);
            double t0 = now_s();
            p5_deque_pop_each(&q, n);
            double dt = now_s() - t0;
            if (dt < best_each) best_each = dt;
        }
        printf("%10zu %14.2f %14.2f %9.1fx %10.3f\n", n,
               best_batch * 1e6, best_each * 1e6, best_each / best_batch,
               best_batch * 1e9 / (double)n);
        free(buf);
    }
    free(out);

    printf("\n服务端任务（入队 -> 整批弹空 -> 临时文件 -> SQLite）\n");
    size_t n = 1000000;
    size_t cap = next_pow2(n);
    int *buf = (int *)malloc(cap * sizeof(int));
    p5_deque q;
    p5_deque_init(&q, buf, cap);
    for (size_t i = 0; i < n; i++) p5_deque_push(&q, (int)i);
    p5_task_report rep;
    p5_task_status st = p5_task_run(&q, NULL, NULL, &rep);
    printf("  n=%zu 状态=%s 弹出 %.2f us 总计 %.2f ms 顺序=%s 弹空失败=%s\n",
           n, p5_task_strstatus(st), rep.drain_s * 1e6, rep.total_s * 1e3,
           rep.order_ok ? "是" : "否", rep.empty_fails ? "是" : "否");
    free(buf);
    return st == P5_TASK_OK ? 0 : 1;
}
