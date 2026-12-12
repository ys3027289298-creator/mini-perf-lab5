#ifndef PERF5_H
#define PERF5_H
#include <stddef.h>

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

/* ---- 第二批：跳表（数组化多层索引，规模 800 万节点） ----
 * 层号从 0 开始：第 0 层（“第一层”）是包含全部键的升序数组；
 * 每个键按 p=1/2 随机抽到一个最高层 top（0..P5_SK_MAXLV-1），
 * 该键在 0..top 的每一层上都存在。p5_skip_level 返回的正是 top：
 *   键只在第一层（top=0）-> 返回 0；
 *   键在表的最高层       -> 返回对应的最高层下标；
 *   键不存在             -> 返回 -1。
 * 装载采用“先收集、首次查询时批量构建”：insert 只追加键，
 * build 时排序去重并生成各层视图，800 万键只排序一次，与插入顺序无关。
 */
#define P5_SK_MAXLV 24
#define P5_SK_NMAX  8000000u
#define P5_SK_BLK   64          /* 第 0 层块目录的块长（键数） */

typedef struct p5_skip {
    int *keys;                       /* 收集期为追加缓冲；构建后为升序去重的第 0 层 */
    unsigned char *top;             /* top[r]：排序第 r 个键的最高层下标 */
    int *dir;                        /* 块目录：dir[b]=keys[b*P5_SK_BLK]，两级查找的第一级 */
    size_t dir_n;                    /* 目录条目数 = ceil(n / P5_SK_BLK) */
    int *layer[P5_SK_MAXLV];        /* 各层升序键数组；layer[0] 与 keys 别名 */
    size_t lsize[P5_SK_MAXLV];      /* 各层键数 */
    size_t n;                       /* 收集期为原始键数；构建后为去重键数 */
    size_t cap;                     /* keys 缓冲容量 */
    unsigned rng;                   /* 层数随机数状态（固定种子，可复现） */
    int built;
} p5_skip;

void   p5_skip_init(p5_skip *s);
void   p5_skip_free(p5_skip *s);
int    p5_skip_insert(p5_skip *s, int key);
int    p5_skip_insert_many(p5_skip *s, const int *keys, size_t n);
int    p5_skip_build(p5_skip *s);                 /* 显式构建；查询会自动构建 */
int    p5_skip_level(p5_skip *s, int key);         /* 命中返回最高层下标(>=0)，缺失 -1 */
int    p5_skip_find(p5_skip *s, int key);         /* 兼容旧契约：命中 1，否则 0 */
size_t p5_skip_size(const p5_skip *s);
int    p5_skip_key_at(const p5_skip *s, size_t rank, int *out);
int    p5_skip_top_at(const p5_skip *s, size_t rank);
size_t p5_skip_layer_size(const p5_skip *s, int level);
int    p5_skip_layer_has(const p5_skip *s, int level, int key);
/* 批量层数查询的计时入口：在 C 内连续查 n 次，返回整批耗时纳秒（out 可传 NULL） */
double p5_skip_bench_levels(p5_skip *s, const int *keys, size_t n, int *out);
/* 顺序键 0..n-1 多轮全量扫描：返回最佳一轮 ns/次，median/avg 可传 NULL */
double p5_skip_bench_sweep(p5_skip *s, int n, int rounds,
                           double *median_ns, double *avg_ns);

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

/* ---- 第二批：向量变体 ---- */
int    p5_vec_get(const p5_vec *v, size_t i, int *out);
size_t p5_vec_reserve(p5_vec *v, size_t cap);
void   p5_vec_reverse(p5_vec *v);

#endif
