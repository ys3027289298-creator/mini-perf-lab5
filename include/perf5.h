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

/* ================= 字节块快速比较（服务端读写路径） =================
 *
 * 旧 p5_compare 是逐字节循环（-O2 下也不会向量化早退循环），1 MiB 相同块
 * 在本机约 0.21 ms；本小节是字宽/SIMD 流式首差内核：
 *   - 只把每块数据顺序走一遍，比较途中零堆分配、零临时缓冲；
 *   - 严格不越界：SIMD 只处理整宽块，尾部交有界标量内核；
 *   - 返回“第一处不同的位置”，与逐字节 oracle 逐位一致。
 *
 * 返回口径（任务书两条同时满足）：
 *   p5_cmp_code / p5_cmp_batch 的 code：两块相同返回 0；
 *   第一处不同在 0-based 位置 i 时返回 (long)i + 1（位置 0 的差异返回 1）。
 *   p5_cmp_first：相同返回 (size_t)-1，否则返回 0-based 下标。
 *   p5_compare_fast：memcmp 式符号（与旧 p5_compare 一致），first 可空。
 */
const char *p5_cmp_kernel(void);
size_t      p5_cmp_first(const void *a, const void *b, size_t n);
long        p5_cmp_code(const void *a, const void *b, size_t n);
int         p5_compare_fast(const void *a, const void *b, size_t n, size_t *first);

/* 整批 m 对块一次 C 调用：aa/bb 为指针数组，lens 为每对长度
 * （约定同一对内两块等长），codes 写 p5_cmp_code 口径结果。
 * 返回全部对的长度之和（本批比较覆盖的总字节）。零分配。 */
size_t      p5_cmp_batch(const void *const *aa, const void *const *bb,
                         const size_t *lens, size_t m, long *codes);

#endif
