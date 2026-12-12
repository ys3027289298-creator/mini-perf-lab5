#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf5.h"

static int fails = 0;

static void check(long got, long want, const char *what) {
    if (got != want) {
        printf("FAIL %s: got %ld, want %ld\n", what, got, want);
        fails++;
    }
}

/* 每个位图大小下，逐位单独置零，答案必须正好是该位（覆盖块交界处） */
static void test_single_zero(size_t nbits) {
    size_t nbytes = (nbits + 7) / 8;
    unsigned char *mem = malloc(nbytes);
    p5_bits b;
    p5_bits_init(&b, mem, nbits);
    check(p5_bits_first_zero(&b), 0, "all-zero -> 0");
    memset(mem, 0xFF, nbytes);
    check(p5_bits_first_zero(&b), -1, "all-ones -> -1");
    for (size_t z = 0; z < nbits; z++) {
        memset(mem, 0xFF, nbytes);
        mem[z / 8] = (unsigned char)(0xFFu ^ (1u << (z % 8)));
        check(p5_bits_first_zero(&b), (long)z, "single zero");
    }
    /* 最低位为一、次低位为零 -> 1 */
    memset(mem, 0xFF, nbytes);
    if (nbits >= 2) {
        mem[0] = (unsigned char)(0xFFu ^ (1u << 1));
        check(p5_bits_first_zero(&b), 1, "bit0 set, bit1 zero -> 1");
    }
    free(mem);
}

/* 非 8 字节对齐的内存也要工作 */
static void test_unaligned(void) {
    size_t nbits = 256;
    unsigned char *raw = malloc((nbits + 7) / 8 + 1);
    for (size_t off = 0; off < 2; off++) {
        unsigned char *mem = raw + off;
        p5_bits b;
        p5_bits_init(&b, mem, nbits);
        memset(mem, 0xFF, (nbits + 7) / 8);
        check(p5_bits_first_zero(&b), -1, "unaligned all-ones");
        for (size_t z = 0; z < nbits; z++) {
            memset(mem, 0xFF, (nbits + 7) / 8);
            mem[z / 8] = (unsigned char)(0xFFu ^ (1u << (z % 8)));
            check(p5_bits_first_zero(&b), (long)z, "unaligned single zero");
        }
    }
    free(raw);
}

/* 非 8 倍数宽度：填充位是脏的也不能被当成零位返回 */
static void test_dirty_padding(size_t nbits) {
    size_t nbytes = (nbits + 7) / 8;
    unsigned char *mem = malloc(nbytes);
    p5_bits b;
    p5_bits_init(&b, mem, nbits);
    memset(mem, 0xFF, nbytes);
    check(p5_bits_first_zero(&b), -1, "dirty padding ignored (full)");
    if (nbits % 8) {
        memset(mem, 0xFF, nbytes);
        mem[nbytes - 1] = (unsigned char)((1u << (nbits % 8)) - 1);
        check(p5_bits_first_zero(&b), -1, "dirty padding ignored (last byte mask)");
    }
    free(mem);
}

static double now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1e9 + ts.tv_nsec;
}

int main(void) {
    setbuf(stdout, NULL);

    /* 1~200 位穷举：包含 1/2/3/4 块（8 字节）交界处的每一位 */
    for (size_t n = 1; n <= 200; n++) test_single_zero(n);
    test_single_zero(256);
    test_single_zero(1024);
    test_unaligned();
    for (size_t n = 1; n <= 130; n++) test_dirty_padding(n);

    /* 性能：全满位图最坏情况，取 5 轮最好值，要求每次 <= 11 ns。
       消毒构建有近 10 倍插桩开销，设 P5_SKIP_PERF=1 只验正确性 */
    int skip_perf = getenv("P5_SKIP_PERF") != NULL;
    int ok_ns = 1;
    size_t sizes[] = {64, 128, 256, 1024};
    for (size_t k = 0; k < sizeof sizes / sizeof sizes[0]; k++) {
        size_t nbits = sizes[k];
        size_t nbytes = (nbits + 7) / 8;
        unsigned char *mem = malloc(nbytes);
        p5_bits b;
        p5_bits_init(&b, mem, nbits);
        memset(mem, 0xFF, nbytes);
        long sink = 0;
        int reps = 200000;
        double best = 1e18;
        if (skip_perf) reps = 100;
        for (int round = 0; round < 5; round++) {
            double t0 = now_ns();
            for (int i = 0; i < reps; i++) sink += p5_bits_first_zero(&b);
            double dt = (now_ns() - t0) / reps;
            if (dt < best) best = dt;
        }
        printf("bench nbits=%4zu  %.2f ns/call%s\n", nbits, best,
               skip_perf ? " (gate skipped)" : "");
        if (!skip_perf && best > 11.0) ok_ns = 0;
        long expect_sink = -1L * reps * 5;
        if (sink != expect_sink) { printf("FAIL: all-ones did not return -1 in bench\n"); fails++; }
        free(mem);
    }

    if (fails) { printf("%d check(s) failed\n", fails); return 1; }
    printf("all correctness checks passed; performance %s\n",
           skip_perf ? "gate skipped (sanitizer build)" :
                       (ok_ns ? "PASS (<=11 ns)" : "FAIL (>11 ns)"));
    return ok_ns ? 0 : 1;
}
