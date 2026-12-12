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

/* 块池：线性 bump 分配 + LIFO 空闲链复用。
   init 把起点对齐到 obj（容量相应缩水），因此每块地址都落在 mem 区间内、
   互不重叠且是 obj 的整数倍。
   get 先复用最近归还的块，没有可复用块才推进 bump；可用块数为 0 时返回 0，
   连取多次仍是 0。
   p5_pool_put 归还一块：必须是 get 返回过且尚未归还的块。成功返回 1；
   空指针、不在池内、不是块首地址、从未分配或重复归还时返回 0，计数不变。
   left 是当前可用块数（含已归还的块），归还后加一、取走后减一。
   占用位图记录每块是否在调用方手里，占用 nblocks 位。
   obj >= sizeof(void *) 时空闲链指针写进块内；更小的块放不下指针，
   改用位图加游标扫描，不额外分配按块大小的数组。 */
typedef struct {
    unsigned char *mem;
    size_t cap;       /* 起点对齐后的可用容量 */
    size_t obj;       /* 块大小（obj 传 0 时按 1 处理） */
    size_t used;      /* bump 偏移，字节 */
    size_t nblocks;   /* 总块数 */
    size_t left;      /* 当前可用块数 */
    size_t hint;      /* 小块的扫描游标 */
    void  *free_head; /* 空闲链头（obj >= sizeof(void *) 时用） */
    unsigned char *live; /* 每块一位：1 表示已交给调用方 */
} p5_pool;
void   p5_pool_init(p5_pool *p, void *mem, size_t cap, size_t obj);
void   p5_pool_destroy(p5_pool *p);
void  *p5_pool_get(p5_pool *p);
int    p5_pool_put(p5_pool *p, void *blk);
/* 同一归还语义的别名，便于按惯例命名调用 */
int    p5_pool_return(p5_pool *p, void *blk);
int    p5_pool_free(p5_pool *p, void *blk);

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

/* ---- 第二批：向量变体 ---- */
int    p5_vec_get(const p5_vec *v, size_t i, int *out);
size_t p5_vec_reserve(p5_vec *v, size_t cap);
void   p5_vec_reverse(p5_vec *v);

#endif
