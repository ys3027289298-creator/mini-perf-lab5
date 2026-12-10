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

#endif
