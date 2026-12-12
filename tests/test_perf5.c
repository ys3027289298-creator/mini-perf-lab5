#include <stdio.h>
#include <string.h>
#include <time.h>
#include "perf5.h"

int main(void) {
    setbuf(stdout, NULL);
    char a[32], b[32];
    memset(a, 'x', 31); a[31] = 0;
    p5_copy(b, a, 32);
    printf("copy equal=%d\n", memcmp(a, b, 32) == 0);
    p5_fill(b, 'y', 31);
    printf("fill first=%c\n", b[0]);
    p5_move(b, a, 32);
    printf("move equal=%d\n", memcmp(a, b, 32) == 0);
    printf("compare=%d\n", p5_compare(a, b, 32));
    printf("scan y=%ld (expect -1)\n", p5_scan(a, 32, 'y'));

    int rbuf[8];
    p5_ring r;
    p5_ring_init(&r, rbuf, 8);
    for (int i = 0; i < 5; i++) p5_ring_push(&r, i);
    printf("ring len=%zu\n", p5_ring_len(&r));
    int v = 0;
    p5_ring_pop(&r, &v);
    printf("ring pop=%d\n", v);

    p5_vec vec;
    p5_vec_init(&vec, 4);
    for (int i = 0; i < 100; i++) p5_vec_push(&vec, i);
    printf("vec len=%zu cap=%zu\n", vec.len, vec.cap);
    p5_vec_free(&vec);

    static unsigned char mem[256];
    p5_pool pool;
    p5_pool_init(&pool, mem, sizeof mem, 32);
    int got = 0;
    while (p5_pool_get(&pool)) { if (++got > 20) break; }
    printf("pool got=%d used=%zu cap=%zu\n", got, pool.used, pool.cap);

    static p5_hash h;
    p5_hash_init(&h);
    for (int i = 0; i < 100; i++) p5_hash_put(&h, i * 7, i);
    int out = 0, miss = 0;
    for (int i = 0; i < 100; i++) if (!p5_hash_get(&h, i * 7, &out)) miss++;
    printf("hash miss=%d\n", miss);

    int hbuf[32];
    p5_heap hp;
    p5_heap_init(&hp, hbuf, 32);
    for (int i = 10; i > 0; i--) p5_heap_push(&hp, i);
    printf("heap pop first=%d", (p5_heap_pop(&hp, &v), v));
    printf(" second=%d\n", (p5_heap_pop(&hp, &v), v));

    static unsigned char bm[16];
    p5_bits bs;
    p5_bits_init(&bs, bm, 128);
    for (int i = 0; i < 10; i++) p5_bits_set(&bs, i);
    printf("bits count=%zu (expect 10)\n", p5_bits_count(&bs));

    double m1[4] = {1, 2, 3, 4}, m2[4] = {5, 6, 7, 8}, m3[4];
    p5_matmul(m1, m2, m3, 2);
    printf("matmul %g %g %g %g\n", m3[0], m3[1], m3[2], m3[3]);

    int keys[6] = {1, 2, 1, 2, 3, 1}, vals[6] = {10, 20, 30, 40, 50, 60};
    int uniq[6]; long sums[6];
    size_t g = p5_group_sum(keys, vals, 6, uniq, sums);
    printf("group_sum %zu:", g);
    for (size_t i = 0; i < g; i++) printf(" %d=%ld", uniq[i], sums[i]);
    printf("\n");

    /* LRU 五条验收 */
    int bad = 0;

    /* 1) 容量为零：不接受任何元素 */
    p5_lru c0; p5_lru_init(&c0, 0);
    p5_lru_put(&c0, 1, 100);
    int ok0 = p5_lru_get(&c0, 1, &v) == 0;
    printf("lru cap0 不接受=%d\n", ok0); bad += !ok0;
    p5_lru_free(&c0);

    /* 2) 容量为一：只留最后一个 */
    p5_lru c1; p5_lru_init(&c1, 1);
    p5_lru_put(&c1, 1, 10);
    p5_lru_put(&c1, 2, 20);
    p5_lru_put(&c1, 3, 30);
    int ok1 = p5_lru_get(&c1, 1, &v) == 0 && p5_lru_get(&c1, 2, &v) == 0
           && p5_lru_get(&c1, 3, &v) == 1 && v == 30;
    printf("lru cap1 只留最后=%d\n", ok1); bad += !ok1;
    p5_lru_free(&c1);

    /* 3) 容量大于元素数：全部留住 */
    p5_lru c8; p5_lru_init(&c8, 8);
    for (int i = 0; i < 5; i++) p5_lru_put(&c8, i, i * 10);
    int ok2 = 1;
    for (int i = 0; i < 5; i++) { if (!p5_lru_get(&c8, i, &v) || v != i * 10) ok2 = 0; }
    printf("lru cap>n 全留=%d\n", ok2); bad += !ok2;
    p5_lru_free(&c8);

    /* 4) 容量小于元素数：挤掉最久没用的，刚用过的留下 */
    p5_lru c3; p5_lru_init(&c3, 3);
    p5_lru_put(&c3, 1, 1); p5_lru_put(&c3, 2, 2); p5_lru_put(&c3, 3, 3);
    p5_lru_get(&c3, 1, &v);          /* 摸一下 1，2 变成最久没用的 */
    p5_lru_put(&c3, 4, 4);           /* 该挤 2，不是 1 */
    int ok3 = p5_lru_get(&c3, 2, &v) == 0
           && p5_lru_get(&c3, 1, &v) == 1
           && p5_lru_get(&c3, 3, &v) == 1
           && p5_lru_get(&c3, 4, &v) == 1;
    printf("lru 挤最久没用=%d\n", ok3); bad += !ok3;
    p5_lru_free(&c3);

    /* 5) 容量一万 + 塞一千万次 <= 140ms */
    p5_lru big; p5_lru_init(&big, 10000);
    for (int i = 0; i < 10000; i++) p5_lru_put(&big, i, i);
    p5_lru_get(&big, 0, &v);         /* 0 是刚用的，1 才是最久没用的 */
    p5_lru_put(&big, 10000, 10000);
    int ok4 = p5_lru_get(&big, 0, &v) == 1 && p5_lru_get(&big, 1, &v) == 0;
    printf("lru 容量一万 留新挤旧=%d\n", ok4); bad += !ok4;
    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    for (long i = 0; i < 10000000L; i++) p5_lru_put(&big, (int)i, (int)i);
    clock_gettime(CLOCK_MONOTONIC, &t1);
    double ms = (t1.tv_sec - t0.tv_sec) * 1e3 + (t1.tv_nsec - t0.tv_nsec) / 1e6;
    int ok5 = ms <= 140.0;
    printf("lru 一千万次 %.1f ms (上限 140) 达标=%d\n", ms, ok5); bad += !ok5;
    p5_lru_free(&big);

    if (bad) { printf("LRU 验收失败 %d 项\n", bad); return 1; }
    return 0;
}
