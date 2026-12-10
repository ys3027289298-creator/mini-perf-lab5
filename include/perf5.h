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

/* ---- 第二批：跳表 ---- */
#define P5_SL 64
typedef struct { int key; int next; } p5_snode;
typedef struct { p5_snode n[P5_SL]; int head; int used; } p5_skip;
void   p5_skip_init(p5_skip *s);
int    p5_skip_insert(p5_skip *s, int key);
int    p5_skip_find(const p5_skip *s, int key);

/* ---- 第二批：LRU 缓存 ----
 * 旧实现是定长 P5_LRU(32) 条的数组：每次 get/put 都线性扫描全表，
 * 条目数一多，单次取就从几十纳秒退化到几微秒（32 -> 32000 约 40 倍）。
 * 新实现（哈希索引 + 侵入式双向链表）支持任意容量，get/put/淘汰均摊 O(1)：
 *   - 开放寻址哈希索引，桶数为 >= 2*cap 的 2 的幂（负载 <= 0.5）；
 *     散列取斐波那契乘性哈希的高位，负数键、等差数列键都能打散。
 *   - 条目表按容量一次分配；条目用槽位下标相互串联成双向链表，
 *     head 最近使用、tail 最久未用；命中把条目移到 head，装满淘汰 tail。
 *   - 条目记录自己的桶位 bpos，删除时做后移删除（backward-shift），
 *     探测链不带墓碑，查/放/删都是均摊 O(1)。
 *   - 运行期 get/put 不再 malloc/free：堆开销只有“条目表 + 桶数组”，
 *     桶数组 <= 16 字节/条目 < 条目表本身的 20 字节/条目。
 */
#define P5_LRU 32
#define P5_LRU_DEFAULT_CAP P5_LRU

typedef struct {
    int key;
    int val;
    int prev;   /* LRU 链表前驱槽位，-1 为头 */
    int next;   /* LRU 链表后继槽位，-1 为尾 */
    int bpos;   /* 条目所在的桶下标，删除时定位 */
} p5_lru_ent;

typedef struct {
    p5_lru_ent *e;             /* 条目表，长度 cap */
    int        *b;             /* 桶，存槽位 + 1，0 为空桶 */
    size_t      cap;           /* 容量（条目数） */
    size_t      nb;            /* 桶数，2 的幂 */
    unsigned    shift;         /* 32 - log2(nb)，散列取高位移位量 */
    size_t      n;             /* 当前存活条目数 */
    size_t      used;          /* 条目表槽位高水位 */
    int         free_head;     /* 删除回收的空闲槽位链，-1 为空 */
    int         head;          /* 最近使用槽位 */
    int         tail;          /* 最久未用槽位 */
    unsigned long long puts;
    unsigned long long hits;
    unsigned long long misses;
    unsigned long long evictions;
} p5_lru;

int    p5_lru_init(p5_lru *c);                  /* 默认容量 P5_LRU_DEFAULT_CAP */
int    p5_lru_init_cap(p5_lru *c, size_t cap);  /* 指定容量，cap=0 表示不缓存 */
void   p5_lru_destroy(p5_lru *c);
int    p5_lru_put(p5_lru *c, int key, int val); /* 返回 1 写入/更新，0 容量为 0 */
int    p5_lru_get(p5_lru *c, int key, int *val);/* 命中返回值并置为最近使用 */
/* 同 get，额外回报条目落在哪个槽位(slot)与桶(bucket)；未命中返回 0，
 * slot/bucket 不被写入。服务端据此把会话命中的槽位记进数据库。 */
int    p5_lru_get_info(p5_lru *c, int key, int *val, size_t *slot, size_t *bucket);
int    p5_lru_peek(const p5_lru *c, int key, int *val);  /* 只查，不改使用顺序 */
int    p5_lru_contains(const p5_lru *c, int key);
int    p5_lru_remove(p5_lru *c, int key);
void   p5_lru_clear(p5_lru *c);
/* 批量：整段连续 int 一次封送。put 返回写入条数；get 返回命中数，
 * 命中项写入 vals[i]，未命中项不动。 */
size_t p5_lru_put_batch(p5_lru *c, const int *keys, const int *vals, size_t n);
size_t p5_lru_get_batch(p5_lru *c, const int *keys, int *vals, size_t n);
/* 同 get_batch，另把每个命中键的槽位/桶写入 slots/buckets（长度 n）。
 * 未命中的位置 slots/buckets 为 -1、vals 不动。整批一次调用（一次 FFI）。 */
size_t p5_lru_get_batch_info(p5_lru *c, const int *keys, int *vals,
                             int *slots, int *buckets, size_t n);
size_t p5_lru_len(const p5_lru *c);
size_t p5_lru_capacity(const p5_lru *c);
size_t p5_lru_buckets(const p5_lru *c);
size_t p5_lru_table_bytes(const p5_lru *c);  /* 条目表字节数 */
size_t p5_lru_aux_bytes(const p5_lru *c);    /* 桶数组字节数（表外唯一内存） */
size_t p5_lru_heap_bytes(const p5_lru *c);   /* 两者之和：缓存占用的全部堆 */
unsigned long long p5_lru_puts(const p5_lru *c);
unsigned long long p5_lru_hits(const p5_lru *c);
unsigned long long p5_lru_misses(const p5_lru *c);
unsigned long long p5_lru_evictions(const p5_lru *c);

/* 旧慢实现（复现基线）：线性扫描、容量可指定，只在基准对照里使用 */
typedef struct { int key; int val; unsigned tick; int used; } p5_lent_slow;
typedef struct { p5_lent_slow *e; size_t cap; size_t n; unsigned now; } p5_lru_slow;
int    p5_lru_slow_init(p5_lru_slow *c, size_t cap);
void   p5_lru_slow_destroy(p5_lru_slow *c);
void   p5_lru_slow_put(p5_lru_slow *c, int key, int val);
int    p5_lru_slow_get(p5_lru_slow *c, int key, int *val);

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
