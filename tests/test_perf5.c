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

    /* ---- 栈：LIFO、空栈/满栈失败、批量 drain 与逐条 pop 同序 ---- */
    enum { SCAP = 128, SN = 128 };
    int sbuf[SCAP];
    p5_stack st;
    p5_stack_init(&st, sbuf, SCAP);
    int sfail = 0, sv;
    if (p5_stack_pop(&st, &sv) != 0) sfail++;                /* 空栈弹必须失败(返回0) */
    for (int i = 0; i < SN; i++) if (!p5_stack_push(&st, i)) sfail++;
    if (p5_stack_push(&st, 1) != 0) sfail++;                 /* 满栈压必须失败(返回0) */
    for (int j = 0; j < SN; j++) {
        int expect = SN - 1 - j;
        if (p5_stack_pop(&st, &sv) != 1 || sv != expect) sfail++; /* 顺序与压入相反 */
    }
    if (p5_stack_pop(&st, &sv) != 0) sfail++;                /* 弹回空栈再失败(返回0) */
    printf("stack LIFO/空栈 fail=%d (expect 0)\n", sfail);

    for (int i = 0; i < 100; i++) p5_stack_push(&st, i);
    int dout[100];
    size_t k = p5_stack_drain(&st, dout, 100);
    int dord = (k == 100 && st.n == 0);
    /* drain 前向拷出栈顶段，按下标倒序消费必须得到 99..0（LIFO）：dout[i-1] == i-1 */
    for (size_t i = k; i > 0 && dord; i--)
        if (dout[i - 1] != (int)(i - 1)) dord = 0;
    if (p5_stack_drain(&st, dout, 1) != 0) dord = 0;        /* 空 drain 返回 0 */
    printf("stack drain LIFO/空栈 ok=%d\n", dord);

    /* 部分 drain：弹出数受栈内剩余限制；dout 前向存放，LIFO 首元素在末尾 */
    for (int i = 0; i < 10; i++) p5_stack_push(&st, i);
    k = p5_stack_drain(&st, dout, 100);
    printf("stack partial drain k=%zu (expect 10) lifo-first=%d (expect 9) last=%d (expect 0)\n",
           k, dout[k - 1], dout[0]);
    return 0;
}
