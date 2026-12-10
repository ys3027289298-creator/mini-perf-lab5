#include "perf5.h"
#include <stdint.h>
#include <string.h>
#include <stdlib.h>

void p5_copy(void *dst, const void *src, size_t n) {
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    for (size_t i = 0; i < n; i++) d[i] = s[i];
}

void p5_fill(void *dst, int v, size_t n) {
    unsigned char *d = (unsigned char *)dst;
    for (size_t i = 0; i < n; i++) d[i] = (unsigned char)v;
}

void p5_move(void *dst, const void *src, size_t n) {
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    /* 每次都先拷到临时缓冲，再拷回去 */
    unsigned char *tmp = (unsigned char *)malloc(n);
    if (!tmp) return;
    for (size_t i = 0; i < n; i++) tmp[i] = s[i];
    for (size_t i = 0; i < n; i++) d[i] = tmp[i];
    free(tmp);
}

int p5_compare(const void *a, const void *b, size_t n) {
    const unsigned char *x = (const unsigned char *)a;
    const unsigned char *y = (const unsigned char *)b;
    for (size_t i = 0; i < n; i++) if (x[i] != y[i]) return (int)x[i] - (int)y[i];
    return 0;
}

long p5_scan(const void *p, size_t n, int v) {
    const unsigned char *s = (const unsigned char *)p;
    for (size_t i = 0; i < n; i++) if (s[i] == (unsigned char)v) return (long)i;
    return -1;
}

void p5_ring_init(p5_ring *r, int *buf, size_t cap) {
    r->buf = buf; r->cap = cap; r->head = 0; r->tail = 0;
}
int p5_ring_push(p5_ring *r, int v) {
    if (r->tail - r->head >= r->cap) return 0;
    r->buf[r->tail % r->cap] = v;
    r->tail++;
    return 1;
}
int p5_ring_pop(p5_ring *r, int *out) {
    if (r->head == r->tail) return 0;
    *out = r->buf[r->head % r->cap];
    r->head++;
    return 1;
}
size_t p5_ring_len(const p5_ring *r) { return r->tail - r->head; }

/* 每次只扩一格，且每次扩容都把整份重拷 */
void p5_vec_init(p5_vec *v, size_t cap) {
    v->data = (int *)malloc(cap * sizeof(int));
    v->len = 0; v->cap = v->data ? cap : 0;
}
int p5_vec_push(p5_vec *v, int x) {
    if (v->len >= v->cap) {
        int *n = (int *)malloc((v->cap + 1) * sizeof(int));
        if (!n) return 0;
        for (size_t i = 0; i < v->len; i++) n[i] = v->data[i];
        free(v->data);
        v->data = n;
        v->cap += 1;
    }
    v->data[v->len++] = x;
    return 1;
}
void p5_vec_free(p5_vec *v) { free(v->data); v->data = 0; v->len = v->cap = 0; }

void p5_pool_init(p5_pool *p, void *mem, size_t cap, size_t obj) {
    p->mem = (unsigned char *)mem; p->cap = cap; p->obj = obj; p->used = 0;
}
void *p5_pool_get(p5_pool *p) {
    /* 满判断写成 used > cap，最后一块越界 */
    if (p->used > p->cap) return 0;
    void *r = p->mem + p->used;
    p->used += p->obj;
    return r;
}

void p5_hash_init(p5_hash *h) {
    for (int i = 0; i < P5_HB; i++) h->b[i] = 0;
    h->used = 0;
}
int p5_hash_put(p5_hash *h, int key, int val) {
    if (h->used >= 1024) return 0;
    unsigned idx = ((unsigned)key * 2654435761u) % P5_HB;
    p5_hent *e = &h->pool[h->used++];
    e->key = key; e->val = val; e->next = h->b[idx];
    h->b[idx] = e;
    return 1;
}
int p5_hash_get(const p5_hash *h, int key, int *out) {
    unsigned idx = ((unsigned)key * 2654435761u) % P5_HB;
    for (p5_hent *e = h->b[idx]; e; e = e->next) if (e->key == key) { *out = e->val; return 1; }
    return 0;
}

void p5_heap_init(p5_heap *h, int *buf, size_t cap) { h->a = buf; h->n = 0; h->cap = cap; }
static void heap_up(int *a, size_t i) {
    while (i > 0) {
        size_t p = (i - 1) / 2;
        if (a[p] <= a[i]) break;
        int t = a[p]; a[p] = a[i]; a[i] = t;
        i = p;
    }
}
static void heap_down(int *a, size_t n, size_t i) {
    for (;;) {
        size_t l = 2 * i + 1, r = l + 1, m = i;
        if (l < n && a[l] < a[m]) m = l;
        if (r < n && a[r] < a[m]) m = r;
        if (m == i) return;
        int t = a[i]; a[i] = a[m]; a[m] = t;
        i = m;
    }
}
int p5_heap_push(p5_heap *h, int v) {
    if (h->n >= h->cap) return 0;
    h->a[h->n++] = v;
    heap_up(h->a, h->n - 1);
    return 1;
}
int p5_heap_pop(p5_heap *h, int *out) {
    if (!h->n) return 0;
    *out = h->a[0];
    h->a[0] = h->a[--h->n];
    heap_down(h->a, h->n, 0);
    return 1;
}

void p5_bits_init(p5_bits *b, void *mem, size_t nbits) {
    b->bm = (unsigned char *)mem; b->nbits = nbits;
    for (size_t i = 0; i < (nbits + 7) / 8; i++) b->bm[i] = 0;
}
void p5_bits_set(p5_bits *b, size_t i) { if (i < b->nbits) b->bm[i / 8] |= (unsigned char)(1u << (i % 8)); }
size_t p5_bits_count(const p5_bits *b) {
    size_t c = 0;
    for (size_t i = 0; i < b->nbits; i++) if (b->bm[i / 8] & (1u << (i % 8))) c++;
    return c;
}

/* 矩阵乘：按最差的内存访问顺序，每次重算下标 */
void p5_matmul(const double *a, const double *b, double *c, size_t n) {
    for (size_t i = 0; i < n; i++) {
        for (size_t j = 0; j < n; j++) {
            double s = 0;
            for (size_t k = 0; k < n; k++) s += a[i * n + k] * b[k * n + j];
            c[i * n + j] = s;
        }
    }
}

size_t p5_group_sum(const int *keys, const int *vals, size_t n, int *uniq, long *sums) {
    size_t m = 0;
    for (size_t i = 0; i < n; i++) {
        size_t f = m;
        for (size_t j = 0; j < m; j++) if (uniq[j] == keys[i]) { f = j; break; }
        if (f == m) { uniq[m] = keys[i]; sums[m] = 0; m++; }
        sums[f] += vals[i];
    }
    return m;
}


/* ================= 第二批 35 个 ================= */

void p5_stack_init(p5_stack *s, int *buf, size_t cap) { s->a = buf; s->n = 0; s->cap = cap; }
int p5_stack_push(p5_stack *s, int v) { if (s->n >= s->cap) return 0; s->a[s->n++] = v; return 1; }
int p5_stack_pop(p5_stack *s, int *out) { if (!s->n) return 0; *out = s->a[--s->n]; return 1; }
int p5_stack_peek(const p5_stack *s, int *out) { if (!s->n) return 0; *out = s->a[s->n - 1]; return 1; }

void p5_queue_init(p5_queue *q, int *buf, size_t cap) { q->a = buf; q->head = q->tail = 0; q->cap = cap; }
int p5_queue_push(p5_queue *q, int v) {
    if (q->tail - q->head >= q->cap) return 0;
    q->a[q->tail % q->cap] = v; q->tail++; return 1;
}
int p5_queue_pop(p5_queue *q, int *out) {
    if (q->head == q->tail) return 0;
    *out = q->a[q->head % q->cap]; q->head++; return 1;
}
size_t p5_queue_len(const p5_queue *q) { return q->tail - q->head; }

void p5_tree_init(p5_tree *t) { t->root = -1; t->used = 0; for (int i = 0; i < P5_TN; i++) t->n[i].used = 0; }
int p5_tree_insert(p5_tree *t, int key) {
    if (t->used >= P5_TN) return 0;
    int id = t->used++;
    t->n[id].key = key; t->n[id].left = -1; t->n[id].right = -1; t->n[id].used = 1;
    if (t->root < 0) { t->root = id; return 1; }
    int cur = t->root;
    for (;;) {
        if (key == t->n[cur].key) { t->used--; return 0; }
        if (key < t->n[cur].key) {
            if (t->n[cur].left < 0) { t->n[cur].left = id; return 1; }
            cur = t->n[cur].left;
        } else {
            if (t->n[cur].right < 0) { t->n[cur].right = id; return 1; }
            cur = t->n[cur].right;
        }
    }
}
int p5_tree_find(const p5_tree *t, int key) {
    int cur = t->root;
    while (cur >= 0) {
        if (t->n[cur].key == key) return 1;
        cur = (key < t->n[cur].key) ? t->n[cur].left : t->n[cur].right;
    }
    return 0;
}
static int tree_h(const p5_tree *t, int id) {
    if (id < 0) return 0;
    int l = tree_h(t, t->n[id].left), r = tree_h(t, t->n[id].right);
    return 1 + (l > r ? l : r);
}
int p5_tree_height(const p5_tree *t) { return tree_h(t, t->root); }
size_t p5_tree_count(const p5_tree *t) {
    size_t c = 0;
    for (int i = 0; i < t->used; i++) if (t->n[i].used) c++;
    return c;
}

void p5_skip_init(p5_skip *s) { s->head = -1; s->used = 0; }
int p5_skip_insert(p5_skip *s, int key) {
    if (s->used >= P5_SL) return 0;
    int id = s->used++;
    s->n[id].key = key;
    /* 只挂第一层，第二层空着 */
    s->n[id].next = s->head;
    s->head = id;
    return 1;
}
int p5_skip_find(const p5_skip *s, int key) {
    for (int i = s->head; i >= 0; i = s->n[i].next) if (s->n[i].key == key) return 1;
    return 0;
}

/* ================= LRU 缓存（哈希索引 + 侵入式双向链表） =================
 * 旧实现：定长 32 条数组，get/put 线性扫描，条目一多单次取就退化几十倍。
 * 新实现：开放寻址哈希 + 双向链表，get/put/淘汰均摊 O(1)，容量任意。
 * 详见 include/perf5.h 中 p5_lru 的说明。 */

#define P5_LRU_EMPTY (-1)

static size_t p5_lru_nb_for(size_t cap) {
    /* 桶数取 >= 2*cap 的最小 2 的幂（负载 <= 0.5）；最小 2，
       使极小表的桶数组也不超过条目表本身 */
    size_t nb = 2;
    while (nb < 2 * cap) {
        if (nb > (SIZE_MAX >> 1)) return 0;
        nb <<= 1;
    }
    return nb;
}

static unsigned p5_lru_shift_for(size_t nb) {
    unsigned shift = 32;
    while (nb > 1) { nb >>= 1; shift--; }
    return shift;
}

int p5_lru_init_cap(p5_lru *c, size_t cap) {
    if (!c) return 0;
    memset(c, 0, sizeof *c);
    c->head = c->tail = P5_LRU_EMPTY;
    c->free_head = P5_LRU_EMPTY;
    c->shift = 32;
    if (cap == 0) return 1;  /* 零容量：put 不存，get 全不命中 */
    /* 散列下标是 32 位：桶数不超过 2^32，即容量不超过 2^31 */
    if (cap > ((size_t)1 << 31)) return 0;
    size_t nb = p5_lru_nb_for(cap);
    if (!nb) return 0;
    if (cap > SIZE_MAX / sizeof(p5_lru_ent)) return 0;
    if (nb > SIZE_MAX / sizeof(int)) return 0;
    c->e = (p5_lru_ent *)malloc(cap * sizeof(p5_lru_ent));
    c->b = (int *)calloc(nb, sizeof(int));
    if (!c->e || !c->b) {
        free(c->e); free(c->b);
        c->e = 0; c->b = 0;
        return 0;
    }
    c->cap = cap;
    c->nb = nb;
    c->shift = p5_lru_shift_for(nb);
    return 1;
}

int p5_lru_init(p5_lru *c) { return p5_lru_init_cap(c, P5_LRU_DEFAULT_CAP); }

void p5_lru_destroy(p5_lru *c) {
    if (!c) return;
    free(c->e);
    free(c->b);
    c->e = 0; c->b = 0;
    c->cap = c->nb = c->n = c->used = 0;
    c->shift = 32;
    c->free_head = c->head = c->tail = P5_LRU_EMPTY;
}

static inline uint32_t p5_lru_ideal(const p5_lru *c, int key) {
    return ((uint32_t)key * 2654435761u) >> c->shift;
}

/* 从 LRU 链表摘下槽位 s（不动哈希） */
static inline void p5_lru_unlink(p5_lru *c, int s) {
    p5_lru_ent *e = &c->e[s];
    if (e->prev >= 0) c->e[e->prev].next = e->next; else c->head = e->next;
    if (e->next >= 0) c->e[e->next].prev = e->prev; else c->tail = e->prev;
}

/* 把槽位 s 挂到链表头（最近使用） */
static inline void p5_lru_link_front(p5_lru *c, int s) {
    p5_lru_ent *e = &c->e[s];
    e->prev = P5_LRU_EMPTY;
    e->next = c->head;
    if (c->head >= 0) c->e[c->head].prev = s;
    c->head = s;
    if (c->tail < 0) c->tail = s;
}

static inline void p5_lru_touch(p5_lru *c, int s) {
    if (s != c->head) { p5_lru_unlink(c, s); p5_lru_link_front(c, s); }
}

/* 后移删除：清空桶 i，再把探测链上“洞落在其探测路径内”的条目前移填补。
   删除后探测链保持连续、不带墓碑；条目表地址不变。 */
static void p5_lru_hash_del(p5_lru *c, uint32_t i) {
    uint32_t nb = (uint32_t)c->nb, mask = nb - 1;
    uint32_t j = i;
    for (uint32_t steps = 0; steps < nb; steps++) {
        j = (j + 1) & mask;
        int bb = c->b[j];
        if (!bb) break;
        uint32_t k = p5_lru_ideal(c, c->e[bb - 1].key);
        int hole_on_path = (j > i) ? (k <= i || k > j) : (k <= i && k > j);
        if (hole_on_path) {
            c->b[i] = bb;
            c->e[bb - 1].bpos = (int)i;
            i = j;
        }
    }
    c->b[i] = 0;
}

static void p5_lru_release(p5_lru *c, int s) {
    p5_lru_unlink(c, s);
    p5_lru_hash_del(c, (uint32_t)c->e[s].bpos);
    c->e[s].next = c->free_head;
    c->free_head = s;
    c->n--;
}

int p5_lru_put(p5_lru *c, int key, int val) {
    if (!c || c->cap == 0) return 0;
    uint32_t mask = (uint32_t)c->nb - 1;
    uint32_t i = p5_lru_ideal(c, key);
    for (;;) {
        int bb = c->b[i];
        if (!bb) break;
        p5_lru_ent *e = &c->e[bb - 1];
        if (e->key == key) {          /* 命中：改值并置为最近使用 */
            e->val = val;
            p5_lru_touch(c, bb - 1);
            c->puts++;
            return 1;
        }
        i = (i + 1) & mask;
    }
    int slot;
    if (c->n < c->cap) {
        slot = (c->free_head >= 0) ? c->free_head : (int)c->used++;
        if (c->free_head >= 0) c->free_head = c->e[slot].next;
    } else {
        /* 装满：淘汰最久未用（tail），空出的槽位复用 */
        slot = c->tail;
        p5_lru_release(c, slot);
        c->evictions++;
        i = p5_lru_ideal(c, key);
        while (c->b[i]) i = (i + 1) & mask;
    }
    p5_lru_ent *e = &c->e[slot];
    e->key = key;
    e->val = val;
    e->bpos = (int)i;
    p5_lru_link_front(c, slot);
    c->b[i] = slot + 1;
    c->n++;
    c->puts++;
    return 1;
}

int p5_lru_get_info(p5_lru *c, int key, int *val, size_t *slot, size_t *bucket) {
    if (!c || c->cap == 0) { if (c) c->misses++; return 0; }
    uint32_t mask = (uint32_t)c->nb - 1;
    uint32_t i = p5_lru_ideal(c, key);
    for (;;) {
        int bb = c->b[i];
        if (!bb) { c->misses++; return 0; }
        p5_lru_ent *e = &c->e[bb - 1];
        if (e->key == key) {
            if (val) *val = e->val;
            if (slot) *slot = (size_t)(bb - 1);
            if (bucket) *bucket = (size_t)i;
            p5_lru_touch(c, bb - 1);
            c->hits++;
            return 1;
        }
        i = (i + 1) & mask;
    }
}

int p5_lru_get(p5_lru *c, int key, int *val) {
    return p5_lru_get_info(c, key, val, 0, 0);
}

int p5_lru_peek(const p5_lru *c, int key, int *val) {
    if (!c || c->cap == 0) return 0;
    uint32_t mask = (uint32_t)c->nb - 1;
    uint32_t i = p5_lru_ideal(c, key);
    for (;;) {
        int bb = c->b[i];
        if (!bb) return 0;
        p5_lru_ent *e = &c->e[bb - 1];
        if (e->key == key) { if (val) *val = e->val; return 1; }
        i = (i + 1) & mask;
    }
}

int p5_lru_contains(const p5_lru *c, int key) { return p5_lru_peek(c, key, 0); }

int p5_lru_remove(p5_lru *c, int key) {
    if (!c || c->cap == 0) return 0;
    uint32_t mask = (uint32_t)c->nb - 1;
    uint32_t i = p5_lru_ideal(c, key);
    for (;;) {
        int bb = c->b[i];
        if (!bb) return 0;
        p5_lru_ent *e = &c->e[bb - 1];
        if (e->key == key) { p5_lru_release(c, bb - 1); return 1; }
        i = (i + 1) & mask;
    }
}

void p5_lru_clear(p5_lru *c) {
    if (!c) return;
    memset(c->b, 0, c->nb * sizeof(int));
    c->n = c->used = 0;
    c->free_head = c->head = c->tail = P5_LRU_EMPTY;
}

size_t p5_lru_put_batch(p5_lru *c, const int *keys, const int *vals, size_t n) {
    if (!c || !keys || !vals) return 0;
    size_t done = 0;
    for (size_t i = 0; i < n; i++) done += (size_t)p5_lru_put(c, keys[i], vals[i]);
    return done;
}

size_t p5_lru_get_batch(p5_lru *c, const int *keys, int *vals, size_t n) {
    if (!c || !keys || !vals) return 0;
    size_t hits = 0;
    for (size_t i = 0; i < n; i++) hits += (size_t)p5_lru_get(c, keys[i], &vals[i]);
    return hits;
}

size_t p5_lru_get_batch_info(p5_lru *c, const int *keys, int *vals,
                             int *slots, int *buckets, size_t n) {
    if (!c || !keys) return 0;
    size_t hits = 0;
    for (size_t i = 0; i < n; i++) {
        size_t s = 0, b = 0;
        if (p5_lru_get_info(c, keys[i], vals ? &vals[i] : 0,
                            (slots || buckets) ? &s : 0,
                            (slots || buckets) ? &b : 0)) {
            hits++;
            if (slots) slots[i] = (int)s;
            if (buckets) buckets[i] = (int)b;
        } else {
            if (slots) slots[i] = -1;
            if (buckets) buckets[i] = -1;
        }
    }
    return hits;
}

size_t p5_lru_len(const p5_lru *c) { return c ? c->n : 0; }
size_t p5_lru_capacity(const p5_lru *c) { return c ? c->cap : 0; }
size_t p5_lru_buckets(const p5_lru *c) { return c ? c->nb : 0; }
size_t p5_lru_table_bytes(const p5_lru *c) { return c ? c->cap * sizeof(p5_lru_ent) : 0; }
size_t p5_lru_aux_bytes(const p5_lru *c) { return c ? c->nb * sizeof(int) : 0; }
size_t p5_lru_heap_bytes(const p5_lru *c) { return p5_lru_table_bytes(c) + p5_lru_aux_bytes(c); }
unsigned long long p5_lru_puts(const p5_lru *c) { return c ? c->puts : 0; }
unsigned long long p5_lru_hits(const p5_lru *c) { return c ? c->hits : 0; }
unsigned long long p5_lru_misses(const p5_lru *c) { return c ? c->misses : 0; }
unsigned long long p5_lru_evictions(const p5_lru *c) { return c ? c->evictions : 0; }

/* ---- 旧慢路径：线性扫描、tick 记时，仅作基准对照 ---- */
int p5_lru_slow_init(p5_lru_slow *c, size_t cap) {
    memset(c, 0, sizeof *c);
    if (cap == 0) return 1;
    c->e = (p5_lent_slow *)calloc(cap, sizeof(p5_lent_slow));
    if (!c->e) return 0;
    c->cap = cap;
    return 1;
}

void p5_lru_slow_destroy(p5_lru_slow *c) {
    if (!c) return;
    free(c->e);
    c->e = 0;
    c->cap = c->n = c->now = 0;
}

void p5_lru_slow_put(p5_lru_slow *c, int key, int val) {
    if (!c || c->cap == 0) return;
    for (size_t i = 0; i < c->cap; i++)
        if (c->e[i].used && c->e[i].key == key) {
            c->e[i].val = val; c->e[i].tick = ++c->now; return;
        }
    for (size_t i = 0; i < c->cap; i++)
        if (!c->e[i].used) {
            c->e[i].key = key; c->e[i].val = val;
            c->e[i].tick = ++c->now; c->e[i].used = 1; c->n++; return;
        }
    size_t victim = 0;
    unsigned oldest = c->e[0].tick;
    for (size_t i = 1; i < c->cap; i++)
        if (c->e[i].tick < oldest) { oldest = c->e[i].tick; victim = i; }
    c->e[victim].key = key; c->e[victim].val = val;
    c->e[victim].tick = ++c->now;
}

int p5_lru_slow_get(p5_lru_slow *c, int key, int *val) {
    if (!c || c->cap == 0) return 0;
    for (size_t i = 0; i < c->cap; i++)
        if (c->e[i].used && c->e[i].key == key) {
            c->e[i].tick = ++c->now;
            if (val) *val = c->e[i].val;
            return 1;
        }
    return 0;
}

void p5_mat_transpose(const double *a, double *out, size_t n) {
    for (size_t i = 0; i < n; i++)
        for (size_t j = 0; j < n; j++)
            out[j * n + i] = a[i * n + j];
}

void p5_mat_vec(const double *a, const double *v, double *out, size_t n) {
    for (size_t i = 0; i < n; i++) {
        double s = 0;
        for (size_t j = 0; j < n; j++) s += a[i * n + j] * v[j];
        out[i] = s;
    }
}

int p5_sorted_insert(int *a, size_t *n, size_t cap, int v) {
    if (*n >= cap) return 0;
    size_t i = *n;
    while (i > 0 && a[i - 1] > v) { a[i] = a[i - 1]; i--; }
    a[i] = v;
    (*n)++;
    return 1;
}

size_t p5_sorted_merge(const int *a, size_t na, const int *b, size_t nb, int *out) {
    size_t i = 0, j = 0, m = 0;
    while (i < na && j < nb) {
        if (a[i] <= b[j]) out[m++] = a[i++];
        else out[m++] = b[j++];
    }
    while (i < na) out[m++] = a[i++];
    while (j < nb) out[m++] = b[j++];
    return m;
}

void p5_list_reverse(int *next, int head) {
    int prev = -1, cur = head;
    while (cur >= 0) {
        int nx = next[cur];
        next[cur] = prev;
        prev = cur;
        cur = nx;
    }
}

size_t p5_list_count(const int *next, int head) {
    size_t c = 0;
    for (int cur = head; cur >= 0; cur = next[cur]) c++;
    return c;
}

size_t p5_hash_bucket_dist(const p5_hash *h, size_t *sizes) {
    for (int i = 0; i < P5_HB; i++) sizes[i] = 0;
    for (int i = 0; i < P5_HB; i++)
        for (p5_hent *e = h->b[i]; e; e = e->next) sizes[i]++;
    size_t used = 0;
    for (int i = 0; i < P5_HB; i++) if (sizes[i]) used++;
    return used;
}

int p5_hash_remove(p5_hash *h, int key) {
    unsigned idx = ((unsigned)key * 2654435761u) % P5_HB;
    p5_hent **pp = &h->b[idx];
    while (*pp) {
        if ((*pp)->key == key) { *pp = (*pp)->next; return 1; }
        pp = &(*pp)->next;
    }
    return 0;
}

long p5_bits_first_zero(const p5_bits *b) {
    for (size_t i = 0; i < b->nbits; i++) if (!(b->bm[i / 8] & (1u << (i % 8)))) return (long)i;
    return -1;
}

size_t p5_pool_left(const p5_pool *p) {
    if (p->used >= p->cap) return 0;
    return (p->cap - p->used) / (p->obj ? p->obj : 1);
}
void p5_pool_reset(p5_pool *p) { p->used = 0; }

size_t p5_ring_peek(const p5_ring *r, size_t back, int *out) {
    if (r->head == r->tail) return 0;
    if (back >= r->tail - r->head) return 0;
    *out = r->buf[(r->tail - 1 - back) % r->cap];
    return 1;
}
size_t p5_ring_clear(p5_ring *r) {
    size_t n = r->tail - r->head;
    r->head = r->tail = 0;
    return n;
}

int p5_vec_get(const p5_vec *v, size_t i, int *out) {
    if (i >= v->len) return 0;
    *out = v->data[i];
    return 1;
}

size_t p5_vec_reserve(p5_vec *v, size_t cap) {
    if (cap <= v->cap) return v->cap;
    int *n = (int *)malloc(cap * sizeof(int));
    if (!n) return v->cap;
    for (size_t i = 0; i < v->len; i++) n[i] = v->data[i];
    free(v->data);
    v->data = n;
    v->cap = cap;
    return v->cap;
}

void p5_vec_reverse(p5_vec *v) {
    for (size_t i = 0, j = v->len ? v->len - 1 : 0; i < j; i++, j--) {
        int t = v->data[i]; v->data[i] = v->data[j]; v->data[j] = t;
    }
}
