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

    /* sorted_insert：空数组、头/中/尾、重复值放在相等元素之后、容量满 */
    int si[8]; size_t sn = 0;
    int si_ok = 1;
    si_ok &= p5_sorted_insert(si, &sn, 8, 5) == 1 && sn == 1;          /* 空数组 */
    si_ok &= p5_sorted_insert(si, &sn, 8, 9) == 1 && si[1] == 9;       /* 末尾 */
    si_ok &= p5_sorted_insert(si, &sn, 8, 1) == 1 && si[0] == 1;       /* 开头 */
    si_ok &= p5_sorted_insert(si, &sn, 8, 5) == 1;                     /* 重复值 */
    static const int expect_si[5] = {1, 5, 5, 9, 0};
    for (int i = 0; i < 4; i++) si_ok &= (si[i] == expect_si[i]);      /* 第二个 5 在第一个之后 */
    si_ok &= p5_sorted_insert(si, &sn, 4, 7) == 0;                     /* 容量满，拒绝且不改动 */
    si_ok &= sn == 4;
    {
        int sorted = 1;
        for (size_t i = 1; i < sn; i++) if (si[i - 1] > si[i]) sorted = 0;
        printf("sorted_insert ok=%d sorted=%d n=%zu (arr 1,5,5,9)\n", si_ok, sorted, sn);
    }
    return 0;
}
