/*
 * p5idx.c —— 紧凑有序键索引（排序数组 + 二分查找）
 *
 * 见 include/p5idx.h 的设计说明。热路径只有有序数组上的下界二分，
 * 不做任何哈希、不分配节点；推荐路径的全部内存就是调用方读入的键数组
 * 本身，构建时原地排序，库侧堆峰值为 0。
 */
#define _POSIX_C_SOURCE 200809L
#include "p5idx.h"

#include <stdlib.h>
#include <string.h>
#include <time.h>

/* ================= 原地排序（introsort：快排 + 中位数三取 + 插入收尾 + 堆排兜底） ================= */

#define P5_INSERTION_CUTOFF 24

static void p5_swap_pair(int64_t *keys, int64_t *vals, size_t i, size_t j) {
    int64_t tk = keys[i];
    keys[i] = keys[j];
    keys[j] = tk;
    if (vals) {
        int64_t tv = vals[i];
        vals[i] = vals[j];
        vals[j] = tv;
    }
}

/* 小数组插入排序；键与可选值成对移动。 */
static void p5_insertion_sort(int64_t *keys, int64_t *vals, size_t lo, size_t hi) {
    for (size_t i = lo + 1; i < hi; i++) {
        int64_t kk = keys[i];
        int64_t vv = vals ? vals[i] : 0;
        size_t j = i;
        while (j > lo && keys[j - 1] > kk) {
            keys[j] = keys[j - 1];
            if (vals) vals[j] = vals[j - 1];
            j--;
        }
        keys[j] = kk;
        if (vals) vals[j] = vv;
    }
}

/* 堆排序下沉：堆段为 [lo, hi)，根在 root。 */
static void p5_heap_sift(int64_t *keys, int64_t *vals, size_t lo, size_t hi, size_t root) {
    for (;;) {
        size_t left = lo + 2 * (root - lo) + 1;
        size_t right = left + 1;
        size_t m = root;
        if (left < hi && keys[left] > keys[m]) m = left;
        if (right < hi && keys[right] > keys[m]) m = right;
        if (m == root) return;
        p5_swap_pair(keys, vals, root, m);
        root = m;
    }
}

static void p5_heap_sort(int64_t *keys, int64_t *vals, size_t lo, size_t hi) {
    size_t len = hi - lo;
    if (len < 2) return;
    for (size_t t = len / 2; t > 0; t--)
        p5_heap_sift(keys, vals, lo, hi, lo + t - 1);
    for (size_t end = hi; end > lo + 1; ) {
        end--;
        p5_swap_pair(keys, vals, lo, end);
        p5_heap_sift(keys, vals, lo, end, lo);
    }
}

/*
 * 递归/尾循环混合的 introsort。depth 为剩余递归深度预算，耗尽后当前段
 * 改用堆排序，保证最坏 O(n log n) 且不会因退化输入栈过深。
 * 分区用 Lomuto + 三取中 pivot（pivot 放到段尾），重复键也能正确收敛。
 */
static void p5_intro_sort(int64_t *keys, int64_t *vals,
                          size_t lo, size_t hi, unsigned depth) {
    while (hi - lo > P5_INSERTION_CUTOFF) {
        if (depth == 0) {
            p5_heap_sort(keys, vals, lo, hi);
            return;
        }
        depth--;

        size_t mid = lo + (hi - lo) / 2;
        /* 三取中，把中值换到 hi-1 当 pivot */
        if (keys[lo] > keys[mid]) p5_swap_pair(keys, vals, lo, mid);
        if (keys[mid] > keys[hi - 1]) p5_swap_pair(keys, vals, mid, hi - 1);
        if (keys[lo] > keys[mid]) p5_swap_pair(keys, vals, lo, mid);
        p5_swap_pair(keys, vals, mid, hi - 1);
        int64_t pivot = keys[hi - 1];

        size_t store = lo;
        for (size_t j = lo; j < hi - 1; j++) {
            if (keys[j] <= pivot) {
                p5_swap_pair(keys, vals, store, j);
                store++;
            }
        }
        p5_swap_pair(keys, vals, store, hi - 1);
        size_t p = store;  /* pivot 最终位置 */

        /* 递归较小一侧，较大一侧走尾循环，控制栈深度 */
        size_t left_len = p - lo;
        size_t right_len = hi - (p + 1);
        if (left_len <= right_len) {
            if (left_len > P5_INSERTION_CUTOFF)
                p5_intro_sort(keys, vals, lo, p, depth);
            else
                p5_insertion_sort(keys, vals, lo, p);
            lo = p + 1;
        } else {
            if (right_len > P5_INSERTION_CUTOFF)
                p5_intro_sort(keys, vals, p + 1, hi, depth);
            else
                p5_insertion_sort(keys, vals, p + 1, hi);
            hi = p;
        }
    }
    p5_insertion_sort(keys, vals, lo, hi);
}

void p5_keys_sort(int64_t *keys, size_t n) {
    if (!keys || n < 2) return;
    unsigned depth = 0;
    for (size_t x = n; x > 1; x >>= 1) depth++;
    depth *= 2;
    p5_intro_sort(keys, NULL, 0, n, depth);
}

void p5_kv_sort(int64_t *keys, int64_t *vals, size_t n) {
    if (!keys || n < 2) return;
    unsigned depth = 0;
    for (size_t x = n; x > 1; x >>= 1) depth++;
    depth *= 2;
    p5_intro_sort(keys, vals, 0, n, depth);
}

/* ================= 有序数组二分热路径 ================= */

size_t p5_sorted_lb(const int64_t *keys, size_t n, int64_t key) {
    size_t lo = 0, hi = n;
    while (lo < hi) {
        size_t mid = lo + (hi - lo) / 2;
        if (keys[mid] < key)
            lo = mid + 1;
        else
            hi = mid;
    }
    return lo;
}

int p5_sorted_has(const int64_t *keys, size_t n, int64_t key) {
    if (!keys || n == 0) return 0;
    size_t i = p5_sorted_lb(keys, n, key);
    return (i < n && keys[i] == key) ? 1 : 0;
}

int p5_sorted_get(const int64_t *keys, const int64_t *vals, size_t n,
                  int64_t key, int64_t *out_val) {
    if (!keys || n == 0) return 0;
    size_t i = p5_sorted_lb(keys, n, key);
    if (i >= n || keys[i] != key) return 0;
    if (out_val) {
        if (vals) *out_val = vals[i];
        else *out_val = key;  /* 无并行值时回传键本身，便于调用方统一取结果 */
    }
    return 1;
}

/* ================= 结构体包装 ================= */

void p5_sidx_init(p5_sidx *idx, int64_t *keys, size_t n, int64_t *vals) {
    idx->keys = keys;
    idx->vals = vals;
    idx->n = n;
    if (vals)
        p5_kv_sort(keys, vals, n);
    else
        p5_keys_sort(keys, n);
}

int p5_sidx_has(const p5_sidx *idx, int64_t key) {
    if (!idx) return 0;
    return p5_sorted_has(idx->keys, idx->n, key);
}

int p5_sidx_get(const p5_sidx *idx, int64_t key, int64_t *out_val) {
    if (!idx) return 0;
    return p5_sorted_get(idx->keys, idx->vals, idx->n, key, out_val);
}

/* ================= 自持有包装 ================= */

int p5_idx_build(p5_idx *t, const int64_t *keys, const int64_t *vals, size_t n) {
    if (!t) return -1;
    t->keys = NULL;
    t->vals = NULL;
    t->n = 0;
    if (n == 0) return 0;
    if (n > (size_t)-1 / sizeof(int64_t)) return -1;

    t->keys = (int64_t *)malloc(n * sizeof(int64_t));
    if (!t->keys) return -1;
    memcpy(t->keys, keys, n * sizeof(int64_t));

    if (vals) {
        t->vals = (int64_t *)malloc(n * sizeof(int64_t));
        if (!t->vals) {
            free(t->keys);
            t->keys = NULL;
            return -1;
        }
        memcpy(t->vals, vals, n * sizeof(int64_t));
        p5_kv_sort(t->keys, t->vals, n);
    } else {
        p5_keys_sort(t->keys, n);
    }
    t->n = n;
    return 0;
}

int p5_idx_has(const p5_idx *t, int64_t key) {
    if (!t) return 0;
    return p5_sorted_has(t->keys, t->n, key);
}

int p5_idx_get(const p5_idx *t, int64_t key, int64_t *out_val) {
    if (!t) return 0;
    return p5_sorted_get(t->keys, t->vals, t->n, key, out_val);
}

void p5_idx_free(p5_idx *t) {
    if (!t) return;
    free(t->keys);
    free(t->vals);
    t->keys = NULL;
    t->vals = NULL;
    t->n = 0;
}

double p5_sidx_bench_has(const int64_t *keys, size_t n,
                         const int64_t *queries, size_t nq,
                         int rounds, uint64_t *checksum) {
    if (!keys || !queries || nq == 0 || rounds <= 0) return 0.0;
    struct timespec t0, t1;
    uint64_t cs = checksum ? *checksum : 0;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    for (int r = 0; r < rounds; r++) {
        for (size_t i = 0; i < nq; i++)
            cs += (uint64_t)p5_sorted_has(keys, n, queries[i]);
    }
    clock_gettime(CLOCK_MONOTONIC, &t1);
    if (checksum) *checksum = cs;
    double elapsed_ns = (double)(t1.tv_sec - t0.tv_sec) * 1e9
                     + (double)(t1.tv_nsec - t0.tv_nsec);
    return elapsed_ns / ((double)rounds * (double)nq);
}

double p5_idx_bench_has(const p5_idx *t, const int64_t *queries, size_t nq,
                        int rounds, uint64_t *checksum) {
    if (!t) return 0.0;
    return p5_sidx_bench_has(t->keys, t->n, queries, nq, rounds, checksum);
}
