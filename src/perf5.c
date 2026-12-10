#include "perf5.h"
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

/* fmix32 雪崩混合：所有位都参与，负数键、64 的倍数键都能均匀打散 */
static unsigned p5_hash_mix(int key) {
    unsigned x = (unsigned)key;
    x ^= x >> 16;
    x *= 0x85ebca6bu;
    x ^= x >> 13;
    x *= 0xc2b2ae35u;
    x ^= x >> 16;
    return x;
}

static size_t p5_pow2_ceil(size_t n) {
    size_t p = 1;
    while (p < n) p <<= 1;
    return p;
}

int p5_hash_init_cap(p5_hash *h, size_t cap) {
    size_t nb = p5_pow2_ceil(cap < P5_HB ? P5_HB : cap);
    h->b = (int *)malloc(nb * sizeof(int));
    h->pool = (p5_hent *)malloc(nb * sizeof(p5_hent));
    if (!h->b || !h->pool) { free(h->b); free(h->pool); return -1; }
    for (size_t i = 0; i < nb; i++) h->b[i] = -1;
    h->nbuckets = nb;
    h->cap = nb;
    h->used = 0;
    h->slots = 0;
    h->free_head = -1;
    return 0;
}

int p5_hash_init(p5_hash *h) { return p5_hash_init_cap(h, P5_HB); }

void p5_hash_destroy(p5_hash *h) {
    free(h->b);
    free(h->pool);
    h->b = 0; h->pool = 0;
    h->nbuckets = h->cap = h->used = h->slots = 0;
    h->free_head = -1;
}

/* 桶数翻倍：单遍遍历旧桶的全部链，先存 next 再按新掩码重挂。
   存活条目必然可达于旧桶（表的不变量），空闲槽不挂在任何桶上，天然跳过 */
static int p5_hash_grow_buckets(p5_hash *h) {
    size_t nb = h->nbuckets << 1;
    int *nb_arr = (int *)malloc(nb * sizeof(int));
    if (!nb_arr) return -1;
    for (size_t i = 0; i < nb; i++) nb_arr[i] = -1;
    unsigned mask = (unsigned)(nb - 1);
    for (size_t i = 0; i < h->nbuckets; i++) {
        int e = h->b[i];
        while (e >= 0) {
            int nx = h->pool[e].next;
            unsigned idx = p5_hash_mix(h->pool[e].key) & mask;
            h->pool[e].next = nb_arr[idx];
            nb_arr[idx] = e;
            e = nx;
        }
    }
    free(h->b);
    h->b = nb_arr;
    h->nbuckets = nb;
    return 0;
}

/* 节点池几何扩容：下标串联，realloc 移动后引用不失效 */
static int p5_hash_grow_pool(p5_hash *h) {
    size_t ncap = h->cap << 1;
    p5_hent *np = (p5_hent *)realloc(h->pool, ncap * sizeof(p5_hent));
    if (!np) return -1;
    h->pool = np;
    h->cap = ncap;
    return 0;
}

int p5_hash_put(p5_hash *h, int key, int val) {
    unsigned mask = (unsigned)(h->nbuckets - 1);
    unsigned idx = p5_hash_mix(key) & mask;

    /* 同键只占一条：命中则更新值 */
    for (int e = h->b[idx]; e >= 0; e = h->pool[e].next)
        if (h->pool[e].key == key) { h->pool[e].val = val; return 1; }

    /* 负载因子到 1.0 先扩桶；池满再扩池。失败则表保持原状 */
    if (h->used >= h->nbuckets && p5_hash_grow_buckets(h) < 0) return 0;
    if (h->slots >= h->cap && p5_hash_grow_pool(h) < 0) return 0;
    idx = p5_hash_mix(key) & ((unsigned)h->nbuckets - 1);

    int id;
    if (h->free_head >= 0) {                 /* 优先复用删除回收的槽 */
        id = h->free_head;
        h->free_head = h->pool[id].next;
    } else {
        id = (int)h->slots++;
    }
    h->pool[id].key = key;
    h->pool[id].val = val;
    h->pool[id].next = h->b[idx];
    h->b[idx] = id;
    h->used++;
    return 1;
}

int p5_hash_get(const p5_hash *h, int key, int *out) {
    unsigned idx = p5_hash_mix(key) & (unsigned)(h->nbuckets - 1);
    for (int e = h->b[idx]; e >= 0; e = h->pool[e].next)
        if (h->pool[e].key == key) { *out = h->pool[e].val; return 1; }
    return 0;
}

size_t p5_hash_count(const p5_hash *h) { return h->used; }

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

void p5_lru_init(p5_lru *c) { for (int i = 0; i < P5_LRU; i++) c->e[i].used = 0; c->now = 0; }
int p5_lru_get(p5_lru *c, int key, int *val) {
    for (int i = 0; i < P5_LRU; i++)
        if (c->e[i].used && c->e[i].key == key) { c->e[i].tick = ++c->now; *val = c->e[i].val; return 1; }
    return 0;
}
void p5_lru_put(p5_lru *c, int key, int val) {
    for (int i = 0; i < P5_LRU; i++)
        if (c->e[i].used && c->e[i].key == key) { c->e[i].val = val; c->e[i].tick = ++c->now; return; }
    for (int i = 0; i < P5_LRU; i++)
        if (!c->e[i].used) { c->e[i].key = key; c->e[i].val = val; c->e[i].tick = ++c->now; c->e[i].used = 1; return; }
    /* 满了之后换掉最后那个，而不是最久没用的 */
    c->e[P5_LRU - 1].key = key; c->e[P5_LRU - 1].val = val; c->e[P5_LRU - 1].tick = ++c->now;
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
    for (size_t i = 0; i < h->nbuckets; i++) sizes[i] = 0;
    for (size_t i = 0; i < h->nbuckets; i++)
        for (int e = h->b[i]; e >= 0; e = h->pool[e].next) sizes[i]++;
    size_t used = 0;
    for (size_t i = 0; i < h->nbuckets; i++) if (sizes[i]) used++;
    return used;
}

int p5_hash_remove(p5_hash *h, int key) {
    unsigned idx = p5_hash_mix(key) & (unsigned)(h->nbuckets - 1);
    int *pp = &h->b[idx];
    while (*pp >= 0) {
        int id = *pp;
        if (h->pool[id].key == key) {
            *pp = h->pool[id].next;
            h->pool[id].next = h->free_head;   /* 摘链并回收槽位 */
            h->free_head = id;
            h->used--;
            return 1;
        }
        pp = &h->pool[id].next;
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
