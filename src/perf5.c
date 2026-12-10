#include "perf5.h"
#include <string.h>
#include <stdlib.h>
#include <stdint.h>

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
size_t p5_queue_room(const p5_queue *q) { return q->cap - (q->tail - q->head); }

/* ================= 高性能环形队列（服务端任务路径热路径） =================
 * 语义与上面的单条实现完全一致：定容、FIFO、推满返回失败且状态不变。
 * head/tail 是自 0 单调递增的虚拟下标，只有取环内落点时才 % cap；
 * 批量路径只算一次起点，跨环尾拆成“尾段 + 头段”最多两段，每段一次原生
 * 拷贝，不逐元素取模、不逐元素过 FFI。一百万 / 一千万个元素都只是
 * 一次 push_batch + 一次 pop_batch（合计两次数据封送）。
 * 整批入队全有或全无：剩余容量放不下整批时返回 0，队列一个元素都不变。 */

/* 内核侧真实的批量封送账本：每进入一次批量函数 +1。验收脚本在探针前清零，
 * 然后用它独立核对“整批只过两次封送”，不依赖 Python 包装层自报。 */
static unsigned long p5_q_batch_in_calls = 0;
static unsigned long p5_q_batch_out_calls = 0;
void p5_queue_reset_marshal_counters(void) {
    p5_q_batch_in_calls = 0;
    p5_q_batch_out_calls = 0;
}
unsigned long p5_queue_marshal_in_calls(void)  { return p5_q_batch_in_calls; }
unsigned long p5_queue_marshal_out_calls(void) { return p5_q_batch_out_calls; }
unsigned long p5_queue_marshal_calls(void) {
    return p5_q_batch_in_calls + p5_q_batch_out_calls;
}

#if defined(__x86_64__) || defined(__i386__)
#include <emmintrin.h>   /* SSE2：x86-64 基线 */
#if defined(__GNUC__)
#include <immintrin.h>
#define P5_Q_HAVE_AVX2 1
#endif
#endif

/* 段达到该字节数才改用非临时流式存储；可用 -DP5_QUEUE_NT_MIN_BYTES 覆盖。 */
#ifndef P5_QUEUE_NT_MIN_BYTES
#define P5_QUEUE_NT_MIN_BYTES ((size_t)4 << 20)
#endif

#if defined(__x86_64__) || defined(__i386__)
/* SSE2 流式拷贝：目标先对齐到 16B，主体每轮 128B（8 条 16B 流存）。 */
static void p5_q_stream_sse2(unsigned char *d, const unsigned char *s, size_t n) {
    size_t head = (16 - ((size_t)(uintptr_t)d & 15)) & 15;
    if (head > n) head = n;
    while (head--) *d++ = *s++;
    size_t nb = n & ~(size_t)127;
    for (size_t i = 0; i < nb; i += 128) {
        __m128i a0 = _mm_loadu_si128((const __m128i *)(s + i));
        __m128i a1 = _mm_loadu_si128((const __m128i *)(s + i + 16));
        __m128i a2 = _mm_loadu_si128((const __m128i *)(s + i + 32));
        __m128i a3 = _mm_loadu_si128((const __m128i *)(s + i + 48));
        __m128i a4 = _mm_loadu_si128((const __m128i *)(s + i + 64));
        __m128i a5 = _mm_loadu_si128((const __m128i *)(s + i + 80));
        __m128i a6 = _mm_loadu_si128((const __m128i *)(s + i + 96));
        __m128i a7 = _mm_loadu_si128((const __m128i *)(s + i + 112));
        _mm_stream_si128((__m128i *)(d + i), a0);
        _mm_stream_si128((__m128i *)(d + i + 16), a1);
        _mm_stream_si128((__m128i *)(d + i + 32), a2);
        _mm_stream_si128((__m128i *)(d + i + 48), a3);
        _mm_stream_si128((__m128i *)(d + i + 64), a4);
        _mm_stream_si128((__m128i *)(d + i + 80), a5);
        _mm_stream_si128((__m128i *)(d + i + 96), a6);
        _mm_stream_si128((__m128i *)(d + i + 112), a7);
    }
    d += nb; s += nb; n -= nb;
    if (n) memcpy(d, s, n);
    _mm_sfence();
}

#if defined(P5_Q_HAVE_AVX2)
/* AVX2 流式拷贝：目标先对齐到 32B，主体每轮 256B（8 条 32B 流存）。 */
__attribute__((target("avx2")))
static void p5_q_stream_avx2(unsigned char *d, const unsigned char *s, size_t n) {
    size_t head = (32 - ((size_t)(uintptr_t)d & 31)) & 31;
    if (head > n) head = n;
    while (head--) *d++ = *s++;
    size_t nb = n & ~(size_t)255;
    for (size_t i = 0; i < nb; i += 256) {
        __m256i a0 = _mm256_loadu_si256((const __m256i *)(s + i));
        __m256i a1 = _mm256_loadu_si256((const __m256i *)(s + i + 32));
        __m256i a2 = _mm256_loadu_si256((const __m256i *)(s + i + 64));
        __m256i a3 = _mm256_loadu_si256((const __m256i *)(s + i + 96));
        __m256i a4 = _mm256_loadu_si256((const __m256i *)(s + i + 128));
        __m256i a5 = _mm256_loadu_si256((const __m256i *)(s + i + 160));
        __m256i a6 = _mm256_loadu_si256((const __m256i *)(s + i + 192));
        __m256i a7 = _mm256_loadu_si256((const __m256i *)(s + i + 224));
        _mm256_stream_si256((__m256i *)(d + i), a0);
        _mm256_stream_si256((__m256i *)(d + i + 32), a1);
        _mm256_stream_si256((__m256i *)(d + i + 64), a2);
        _mm256_stream_si256((__m256i *)(d + i + 96), a3);
        _mm256_stream_si256((__m256i *)(d + i + 128), a4);
        _mm256_stream_si256((__m256i *)(d + i + 160), a5);
        _mm256_stream_si256((__m256i *)(d + i + 192), a6);
        _mm256_stream_si256((__m256i *)(d + i + 224), a7);
    }
    d += nb; s += nb; n -= nb;
    if (n) memcpy(d, s, n);
    _mm_sfence();
}

static int p5_q_cpu_has_avx2(void) {
    static int cached = -1;
    if (cached < 0) {
        __builtin_cpu_init();
        cached = __builtin_cpu_supports("avx2") ? 1 : 0;
    }
    return cached;
}
#endif /* P5_Q_HAVE_AVX2 */
#endif /* x86 */

/* 小/中段走 libc memcpy（glibc 在 Zen 上的 ERMS/AVX 搬运已接近带宽上限，
 * 且复用时目标行常在缓存里）；超大段用非临时流存，绕开目标行的 RFO。 */
static void p5_q_copy(void *dst, const void *src, size_t nbytes) {
    if (nbytes >= P5_QUEUE_NT_MIN_BYTES) {
#if defined(P5_Q_HAVE_AVX2)
        if (p5_q_cpu_has_avx2()) { p5_q_stream_avx2((unsigned char *)dst,
                                                    (const unsigned char *)src, nbytes); return; }
#endif
#if defined(__x86_64__) || defined(__i386__)
        p5_q_stream_sse2((unsigned char *)dst, (const unsigned char *)src, nbytes);
        return;
#endif
    }
    memcpy(dst, src, nbytes);
}

size_t p5_queue_push_batch(p5_queue *q, const int *xs, size_t n) {
    p5_q_batch_in_calls++;
    if (q == 0 || xs == 0 || n == 0) return 0;
    size_t len = q->tail - q->head;
    if (n > q->cap - len) return 0;              /* 放不下：整批失败，状态不变 */
    size_t start = q->tail % q->cap;
    size_t seg = q->cap - start;               /* 到环尾的连续段长度（元素数） */
    if (seg > n) seg = n;
    p5_q_copy(q->a + start, xs, seg * sizeof(int));
    if (n > seg) p5_q_copy(q->a, xs + seg, (n - seg) * sizeof(int));
    q->tail += n;
    return n;
}

size_t p5_queue_pop_batch(p5_queue *q, int *out, size_t m) {
    p5_q_batch_out_calls++;
    if (q == 0 || out == 0 || m == 0) return 0;
    size_t len = q->tail - q->head;
    if (m > len) m = len;
    if (m == 0) return 0;
    size_t start = q->head % q->cap;
    size_t seg = q->cap - start;
    if (seg > m) seg = m;
    memcpy(out, q->a + start, seg * sizeof(int));
    if (m > seg) memcpy(out + seg, q->a, (m - seg) * sizeof(int));
    q->head += m;
    return m;
}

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
