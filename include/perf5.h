#ifndef PERF5_H
#define PERF5_H
#include <stddef.h>
#include <stdint.h>

void   p5_copy(void *dst, const void *src, size_t n);
void   p5_fill(void *dst, int v, size_t n);
void   p5_move(void *dst, const void *src, size_t n);
int    p5_compare(const void *a, const void *b, size_t n);
long   p5_scan(const void *p, size_t n, int v);

/* 环形缓冲 */
typedef struct { int *buf; size_t cap; size_t head; size_t tail; } p5_ring;
void   p5_ring_init(p5_ring *r, int *buf, size_t cap);
int    p5_ring_push(p5_ring *r, int v);
int    p5_ring_pop(p5_ring *r, int *out);
size_t p5_ring_len(const p5_ring *r);

/* 动态数组：每次扩容只加一格 */
typedef struct { int *data; size_t len; size_t cap; } p5_vec;
void   p5_vec_init(p5_vec *v, size_t cap);
int    p5_vec_push(p5_vec *v, int x);
void   p5_vec_free(p5_vec *v);

/* 块池 */
typedef struct { unsigned char *mem; size_t cap; size_t obj; size_t used; } p5_pool;
void   p5_pool_init(p5_pool *p, void *mem, size_t cap, size_t obj);
void  *p5_pool_get(p5_pool *p);

/* 两级链式哈希 */
#define P5_HB 64
typedef struct p5_hent { int key; int val; struct p5_hent *next; } p5_hent;
typedef struct { p5_hent *b[P5_HB]; p5_hent pool[1024]; int used; } p5_hash;
void   p5_hash_init(p5_hash *h);
int    p5_hash_put(p5_hash *h, int key, int val);
int    p5_hash_get(const p5_hash *h, int key, int *out);

/* 二叉堆 */
typedef struct { int *a; size_t n; size_t cap; } p5_heap;
void   p5_heap_init(p5_heap *h, int *buf, size_t cap);
int    p5_heap_push(p5_heap *h, int v);
int    p5_heap_pop(p5_heap *h, int *out);

/* 位集 */
typedef struct { unsigned char *bm; size_t nbits; } p5_bits;
void   p5_bits_init(p5_bits *b, void *mem, size_t nbits);
void   p5_bits_set(p5_bits *b, size_t i);
size_t p5_bits_count(const p5_bits *b);

/* 矩阵乘 */
void   p5_matmul(const double *a, const double *b, double *c, size_t n);

/* 分组求和 */
size_t p5_group_sum(const int *keys, const int *vals, size_t n, int *uniq, long *sums);


/* ---- 第二批：栈与队列 ---- */
typedef struct { int *a; size_t n; size_t cap; } p5_stack;
void   p5_stack_init(p5_stack *s, int *buf, size_t cap);
int    p5_stack_push(p5_stack *s, int v);
int    p5_stack_pop(p5_stack *s, int *out);
int    p5_stack_peek(const p5_stack *s, int *out);

typedef struct { int *a; size_t head; size_t tail; size_t cap; } p5_queue;
void   p5_queue_init(p5_queue *q, int *buf, size_t cap);
int    p5_queue_push(p5_queue *q, int v);
int    p5_queue_pop(p5_queue *q, int *out);
size_t p5_queue_len(const p5_queue *q);

/* ---- 第二批：二叉搜索树 ---- */
#define P5_TN 64
typedef struct { int key; int left; int right; int used; } p5_tnode;
typedef struct { p5_tnode n[P5_TN]; int root; int used; } p5_tree;
void   p5_tree_init(p5_tree *t);
int    p5_tree_insert(p5_tree *t, int key);
int    p5_tree_find(const p5_tree *t, int key);
int    p5_tree_height(const p5_tree *t);
size_t p5_tree_count(const p5_tree *t);

/* ---- 第二批：跳表 ---- */
#define P5_SL 64
typedef struct { int key; int next; } p5_snode;
typedef struct { p5_snode n[P5_SL]; int head; int used; } p5_skip;
void   p5_skip_init(p5_skip *s);
int    p5_skip_insert(p5_skip *s, int key);
int    p5_skip_find(const p5_skip *s, int key);

/* ---- 第二批：LRU 缓存 ---- */
#define P5_LRU 32
typedef struct { int key; int val; unsigned tick; int used; } p5_lent;
typedef struct { p5_lent e[P5_LRU]; unsigned now; } p5_lru;
void   p5_lru_init(p5_lru *c);
int    p5_lru_get(p5_lru *c, int key, int *val);
void   p5_lru_put(p5_lru *c, int key, int val);

/* ---- 第二批：二维 ---- */
void   p5_mat_transpose(const double *a, double *out, size_t n);
void   p5_mat_vec(const double *a, const double *v, double *out, size_t n);

/* ---- 第二批：有序插入与合并 ---- */
int    p5_sorted_insert(int *a, size_t *n, size_t cap, int v);
size_t p5_sorted_merge(const int *a, size_t na, const int *b, size_t nb, int *out);

/* ---- 第二批：链表 ---- */
void   p5_list_reverse(int *next, int head);
size_t p5_list_count(const int *next, int head);

/* ---- 第二批：哈希变体 ---- */
size_t p5_hash_bucket_dist(const p5_hash *h, size_t *sizes);
int    p5_hash_remove(p5_hash *h, int key);

/* ---- 第二批：位图与池 ---- */
long   p5_bits_first_zero(const p5_bits *b);
size_t p5_pool_left(const p5_pool *p);
void   p5_pool_reset(p5_pool *p);

/* ---- 第二批：环形变体 ---- */
size_t p5_ring_peek(const p5_ring *r, size_t back, int *out);
size_t p5_ring_clear(p5_ring *r);

/* ---- 第二批：向量变体 ----
 *
 * 题述症状是“按下标取到上一个位置的值”：下标 0 取到最后一个位置、最后一个
 * 取到倒数第二个。对应的错误写法是
 *     j = (i + len - 1) % len;   *out = v->data[j];
 * 本实现取 v->data[i] 本身，并用 tests/test_vecget.c 把五条判据钉死：
 *   1) 取到的值 == 该下标位置上的值；
 *   2) i == 0 取第一个；
 *   3) i == len-1 取最后一个；
 *   4) 同一输入连续两次取值相同（只读，不改 v 的任何字段）；
 *   5) 一千万元素档位单次取值 ≤ 4 ns（C 热路径，-O2，见
 *      bench/vecget_acceptance.py 与 tests/test_vecget.c 的计时段）。
 */
int    p5_vec_get(const p5_vec *v, size_t i, int *out);
/* 整批按下标取值：一次 C 调用取 m 个，第二遍带固定距离软件预取。
 * 返回 m；任一 idx[k] 越界时返回该 k（此时 out 不被写入）；参数为空返回
 * (size_t)-1。m == 0 返回 0。 */
size_t p5_vec_get_many(const p5_vec *v, const size_t *idx, size_t m, int *out);
/* C 热路径计时：对 v 的全部元素顺序调用 p5_vec_get，跑 rounds 轮，
 * 返回单轮最优的每次取值纳秒数（CLOCK_MONOTONIC）。checksum 可为 NULL，
 * 非空时累加每次取到的值，防止编译器把取值优化掉。只用于基准。 */
double p5_vec_get_bench(const p5_vec *v, int rounds, uint64_t *checksum);
size_t p5_vec_reserve(p5_vec *v, size_t cap);
void   p5_vec_reverse(p5_vec *v);

#endif
