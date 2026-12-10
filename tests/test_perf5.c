#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "perf5.h"

static int fails = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s\n", msg); fails++; } } while (0)

static void test_fast_paths(void) {
    /* 大块整批拷贝：正确性 + 与 libc 参考实现一致 */
    size_t n = 1 << 20;
    unsigned char *s = malloc(n), *d = malloc(n);
    CHECK(s && d, "alloc 1MB");
    for (size_t i = 0; i < n; i++) s[i] = (unsigned char)(i * 37 + 11);
    p5_copy(d, s, n);
    CHECK(memcmp(d, s, n) == 0, "p5_copy 1MB byte-exact");

    /* 同址与 0 长度不得出错 */
    p5_copy(d, d, n);
    p5_copy(d, s, 0);
    p5_move(d, s, 0);
    CHECK(memcmp(d, s, n) == 0, "same-address / zero-length safe");

    /* 重叠移动：目标在后（向前覆盖，需从尾部拷） */
    size_t m = 4096;
    unsigned char *buf = malloc(m);
    for (size_t i = 0; i < m; i++) buf[i] = (unsigned char)i;
    p5_move(buf + 64, buf, m - 128);
    int fwd_ok = 1;
    for (size_t i = 0; i < m - 128; i++)
        if (buf[64 + i] != (unsigned char)i) { fwd_ok = 0; break; }
    CHECK(fwd_ok, "p5_move forward-overlap correct");

    /* 重叠移动：目标在前（向后覆盖，需从头部拷） */
    for (size_t i = 0; i < m; i++) buf[i] = (unsigned char)i;
    p5_move(buf, buf + 64, m - 128);
    int bwd_ok = 1;
    for (size_t i = 0; i < m - 128; i++)
        if (buf[i] != (unsigned char)(i + 64)) { bwd_ok = 0; break; }
    CHECK(bwd_ok, "p5_move backward-overlap correct");

    /* fill 走 memset */
    p5_fill(d, 0x5a, n);
    int fill_ok = 1;
    for (size_t i = 0; i < n; i++) if (d[i] != 0x5a) { fill_ok = 0; break; }
    CHECK(fill_ok, "p5_fill 1MB byte-exact");

    free(buf); free(d); free(s);
}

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

    test_fast_paths();
    if (fails) { printf("%d CHECK(s) FAILED\n", fails); return 1; }
    printf("all checks passed\n");
    return 0;
}
