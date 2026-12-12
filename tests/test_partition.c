#include <stdio.h>
#include <stdlib.h>
#include <limits.h>
#include <time.h>
#include "perf5.h"

#define NKEYS    6000000u
#define NBUCKETS 1000u
#define LIMIT_MS 29.0

static int failures;

#define CHECK(cond, msg) do { \
    if (cond) { printf("  PASS %s\n", msg); } \
    else { printf("  FAIL %s\n", msg); failures++; } \
} while (0)

static double now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1e3 + ts.tv_nsec / 1e6;
}

int main(void) {
    setbuf(stdout, NULL);

    int *keys = malloc((size_t)NKEYS * sizeof(int));
    size_t *counts = calloc(NBUCKETS, sizeof(size_t));
    if (!keys || !counts) { printf("oom\n"); return 2; }

    /* ---------- 场景 1：键全相同 ---------- */
    printf("[same key] all keys = 42\n");
    for (unsigned i = 0; i < NKEYS; i++) keys[i] = 42;
    p5_partition(keys, NKEYS, NBUCKETS, counts);
    size_t sum = 0, used = 0, where = 0;
    for (unsigned b = 0; b < NBUCKETS; b++) {
        sum += counts[b];
        if (counts[b]) { used++; where = b; }
    }
    CHECK(sum == NKEYS, "counts sum equals total keys");
    CHECK(used == 1 && counts[where] == NKEYS, "all keys land in one bucket");

    /* ---------- 场景 2：键各不同 ---------- */
    printf("[distinct keys] keys = 0 .. %u\n", NKEYS - 1);
    for (unsigned i = 0; i < NKEYS; i++) keys[i] = (int)i;
    double best = 1e9;
    for (int rep = 0; rep < 5; rep++) {
        double t0 = now_ms();
        p5_partition(keys, NKEYS, NBUCKETS, counts);
        double dt = now_ms() - t0;
        if (dt < best) best = dt;
    }
    printf("  best of 5 runs: %.2f ms (limit %.1f ms)\n", best, LIMIT_MS);
    sum = 0; used = 0;
    size_t lo = (size_t)-1, hi = 0;
    for (unsigned b = 0; b < NBUCKETS; b++) {
        sum += counts[b];
        if (counts[b]) used++;
        if (counts[b] < lo) lo = counts[b];
        if (counts[b] > hi) hi = counts[b];
    }
    double expect = (double)NKEYS / NBUCKETS;
    printf("  buckets used=%zu  min=%zu max=%zu expected=%.0f  bucket0 share=%.4f%%\n",
           used, lo, hi, expect, 100.0 * counts[0] / NKEYS);
    CHECK(sum == NKEYS, "counts sum equals total keys");
    CHECK(used == NBUCKETS, "every bucket receives keys");
    CHECK((double)hi <= expect * 1.15 && (double)lo >= expect * 0.85,
          "distribution roughly uniform (+-15%)");
    CHECK((double)counts[0] / NKEYS < 0.01, "bucket 0 holds far below 90% (under 1%)");
    CHECK(best <= LIMIT_MS, "6M keys partitioned within 29 ms");

    /* ---------- 场景 3：只有十个不同值 ---------- */
    printf("[low cardinality] keys = i %% 10\n");
    for (unsigned i = 0; i < NKEYS; i++) keys[i] = (int)(i % 10);
    p5_partition(keys, NKEYS, NBUCKETS, counts);
    sum = 0; used = 0;
    for (unsigned b = 0; b < NBUCKETS; b++) {
        sum += counts[b];
        if (counts[b]) used++;
    }
    CHECK(sum == NKEYS, "counts sum equals total keys");
    CHECK(used == 10, "ten distinct values land in ten distinct buckets");

    /* ---------- 场景 4：只有一个桶 ---------- */
    printf("[single bucket] nbuckets = 1\n");
    size_t one[1];
    p5_partition(keys, NKEYS, 1, one);
    CHECK(one[0] == NKEYS, "all keys land in the only bucket");

    /* ---------- 边界键：负数、INT_MIN、INT_MAX 也不崩且在范围内 ---------- */
    printf("[edge keys] negatives and INT_MIN/INT_MAX\n");
    int edge[6] = {0, -1, INT_MIN, INT_MAX, 12345, -12345};
    int in_range = 1;
    unsigned seen[6];
    for (int i = 0; i < 6; i++) {
        seen[i] = p5_bucket_of(edge[i], NBUCKETS);
        if (seen[i] >= NBUCKETS) in_range = 0;
    }
    CHECK(in_range, "bucket index always in [0, nbuckets)");
    CHECK(p5_bucket_of(42, NBUCKETS) == p5_bucket_of(42, NBUCKETS),
          "same key maps to the same bucket (deterministic)");
    CHECK(p5_bucket_of(7, 0) == 0, "nbuckets=0 returns 0 instead of dividing by zero");

    free(keys);
    free(counts);
    if (failures) { printf("\n%d check(s) FAILED\n", failures); return 1; }
    printf("\nall checks passed\n");
    return 0;
}
