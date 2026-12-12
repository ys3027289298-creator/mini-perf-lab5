#include <stdio.h>
#include <string.h>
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

    static _Alignas(4096) unsigned char mem[256];
    p5_pool pool;
    p5_pool_init(&pool, mem, sizeof mem, 32);
    int got = 0;
    void *last = 0;
    for (;;) {
        void *b = p5_pool_get(&pool);
        if (!b) break;
        last = b;
        got++;
    }
    printf("pool got=%d (expect 8) used=%zu cap=%zu left=%zu\n",
           got, pool.used, pool.cap, p5_pool_left(&pool));
    printf("pool empty returns null=%d\n", p5_pool_get(&pool) == 0);
    p5_pool_put(&pool, last);
    printf("pool after put left=%zu reuse=%d\n",
           p5_pool_left(&pool), p5_pool_get(&pool) == last);
    p5_pool_destroy(&pool);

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
    return 0;
}
