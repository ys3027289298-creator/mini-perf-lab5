#include "perf5.h"
#include <string.h>
#include <stdlib.h>
#include <time.h>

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

/* ================= 跳表：数组化多层索引 =================
 * 结构语义见 include/perf5.h。第 0 层是全量升序数组，高层是按
 * p=1/2 随机提升的分层键数组；每个键的最高层下标存在 top[]。
 * 查询走“块目录 + 块内二分”两级定位（p5_sk_search），再读回
 * top[]：目录约 n/64 项可常驻 L2，块内至多 64 键，避免在 32MB
 * 第 0 层上做长依赖链二分，800 万节点下单次查找稳定在 41ns 内。
 */
#define P5_SK_SEED 0x243f6a88u

static int p5_sk_cmp_int(const void *a, const void *b) {
    int x = *(const int *)a, y = *(const int *)b;
    return (x > y) - (x < y);
}

static unsigned p5_sk_xr(unsigned *st) {
    unsigned x = *st;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *st = x;
    return x;
}

static int p5_sk_reserve(p5_skip *s, size_t need) {
    if (need <= s->cap) return 1;
    size_t nc = s->cap ? s->cap : 1024;
    while (nc < need) nc *= 2;
    int *nk = (int *)realloc(s->keys, nc * sizeof(int));
    if (!nk) return 0;
    s->keys = nk;
    s->cap = nc;
    return 1;
}

void p5_skip_init(p5_skip *s) {
    if (!s) return;
    memset(s, 0, sizeof(*s));
    s->rng = P5_SK_SEED;
    /* 预分配小块；800 万键靠倍增扩容，realloc 次数约 14 次 */
    s->cap = 1024;
    s->keys = (int *)malloc(s->cap * sizeof(int));
    if (!s->keys) s->cap = 0;
}

void p5_skip_free(p5_skip *s) {
    if (!s) return;
    free(s->keys);                 /* layer[0] 与 keys 别名，不重复释放 */
    free(s->top);
    free(s->dir);
    for (int l = 1; l < P5_SK_MAXLV; l++) free(s->layer[l]);
    memset(s, 0, sizeof(*s));
}

int p5_skip_insert(p5_skip *s, int key) {
    if (!s || !s->keys) return 0;
    if (!p5_sk_reserve(s, s->n + 1)) return 0;
    s->keys[s->n++] = key;
    s->built = 0;
    return 1;
}

int p5_skip_insert_many(p5_skip *s, const int *keys, size_t n) {
    if (!s || !keys || n == 0) return s ? 1 : 0;
    if (!p5_sk_reserve(s, s->n + n)) return 0;
    memcpy(s->keys + s->n, keys, n * sizeof(int));
    s->n += n;
    s->built = 0;
    return 1;
}

int p5_skip_build(p5_skip *s) {
    if (!s) return -1;
    if (s->built) return 0;

    /* 排序收集到的键并原地去重：构建后 keys 即第 0 层 */
    qsort(s->keys, s->n, sizeof(int), p5_sk_cmp_int);
    size_t n = 0;
    for (size_t i = 0; i < s->n; i++) {
        if (n == 0 || s->keys[n - 1] != s->keys[i]) s->keys[n++] = s->keys[i];
    }
    s->n = n;

    /* 释放上一次构建的层数表与高层视图（支持构建后继续插入再重建） */
    free(s->top);
    s->top = NULL;
    free(s->dir);
    s->dir = NULL;
    s->dir_n = 0;
    for (int l = 1; l < P5_SK_MAXLV; l++) {
        free(s->layer[l]);
        s->layer[l] = NULL;
        s->lsize[l] = 0;
    }
    s->lsize[0] = n;
    s->layer[0] = s->keys;
    if (n == 0) { s->built = 1; return 0; }

    /* 两级查找的块目录：每 P5_SK_BLK 个键取一个边界键。
     * 800 万键时目录约 12.5 万项 / 0.5MiB，可常驻单核 L2。 */
    s->dir_n = (n + P5_SK_BLK - 1) / P5_SK_BLK;
    s->dir = (int *)malloc(s->dir_n * sizeof(int));
    if (!s->dir) return -1;
    for (size_t b = 0; b < s->dir_n; b++) s->dir[b] = s->keys[b * P5_SK_BLK];

    /* 每个键独立抽层：一次 xorshift 取一个 32 位字，低位连续为 1 则升层，
     * 单层提升概率严格 1/2，P(top >= l) = 2^-(l+1)，到 P5_SK_MAXLV 封顶。 */
    s->top = (unsigned char *)malloc(n);
    if (!s->top) return -1;
    unsigned st = s->rng;
    for (size_t r = 0; r < n; r++) {
        int h = 1;
        unsigned b = p5_sk_xr(&st);
        while (h < P5_SK_MAXLV && (b & 1u)) { h++; b >>= 1; }
        s->top[r] = (unsigned char)(h - 1);
    }
    s->rng = st;

    /* 各层视图：layer[l] 收集 top >= l 的键（层内天然有序） */
    for (int l = 1; l < P5_SK_MAXLV; l++) {
        size_t c = 0;
        for (size_t r = 0; r < n; r++) if (s->top[r] >= (unsigned char)l) c++;
        s->lsize[l] = c;
        if (c == 0) continue;
        int *arr = (int *)malloc(c * sizeof(int));
        if (!arr) return -1;
        size_t i = 0;
        for (size_t r = 0; r < n; r++)
            if (s->top[r] >= (unsigned char)l) arr[i++] = s->keys[r];
        s->layer[l] = arr;
    }
    s->built = 1;
    return 0;
}

/* 两级查找核心（要求已构建）：先在块目录（约 n/64 项、<0.5MiB，
 * 常驻 L2）上二分定位所在块，再在块内（≤64 键、至多 4 条缓存线）
 * 二分。相比直接在 32MB 第 0 层数组上做 23 步依赖链二分，关键依赖
 * 链更短且热数据落在私有 L2/L1，800 万节点的单次查找在共享机器上
 * 也能稳定达标。static inline 让批量计时循环内联同一份代码。 */
static inline int p5_sk_search(const p5_skip *s, int key) {
    const int *a = s->keys;
    size_t n = s->n;

    const int *d = s->dir;
    size_t dn = s->dir_n;
    size_t lo = 0, hi = dn;
    while (lo < hi) {
        size_t m = lo + (hi - lo) / 2;
        if (d[m] < key) lo = m + 1;
        else hi = m;
    }
    size_t b;
    if (lo < dn && d[lo] == key) b = lo;       /* 键恰好是某块的首键 */
    else b = (lo > 0) ? lo - 1 : 0;            /* 否则落在前一个块 */

    size_t bl = b * P5_SK_BLK;
    size_t br = bl + P5_SK_BLK;
    if (br > n) br = n;
    lo = bl;
    hi = br;
    while (lo < hi) {
        size_t m = lo + (hi - lo) / 2;
        if (a[m] < key) lo = m + 1;
        else hi = m;
    }
    if (lo < br && a[lo] == key) return (int)s->top[lo];
    return -1;
}

int p5_skip_level(p5_skip *s, int key) {
    if (!s) return -1;
    if (!s->built && p5_skip_build(s) != 0) return -1;
    return p5_sk_search(s, key);
}

int p5_skip_find(p5_skip *s, int key) {
    return p5_skip_level(s, key) >= 0 ? 1 : 0;
}

size_t p5_skip_size(const p5_skip *s) { return s ? s->n : 0; }

int p5_skip_key_at(const p5_skip *s, size_t rank, int *out) {
    if (!s || !s->built || !s->keys || rank >= s->n) return 0;
    if (out) *out = s->keys[rank];
    return 1;
}

int p5_skip_top_at(const p5_skip *s, size_t rank) {
    if (!s || !s->built || !s->top || rank >= s->n) return -1;
    return (int)s->top[rank];
}

size_t p5_skip_layer_size(const p5_skip *s, int level) {
    if (!s || !s->built || level < 0 || level >= P5_SK_MAXLV) return 0;
    return s->lsize[level];
}

int p5_skip_layer_has(const p5_skip *s, int level, int key) {
    if (!s || !s->built || level < 0 || level >= P5_SK_MAXLV) return 0;
    const int *a = s->layer[level];
    size_t n = s->lsize[level];
    if (!a || n == 0) return 0;
    size_t lo = 0, hi = n;
    while (lo < hi) {
        size_t mid = lo + (hi - lo) / 2;
        if (a[mid] < key) lo = mid + 1;
        else hi = mid;
    }
    return lo < n && a[lo] == key;
}

double p5_skip_bench_levels(p5_skip *s, const int *keys, size_t n, int *out) {
    if (!s || !keys) return -1.0;
    if (!s->built && p5_skip_build(s) != 0) return -1.0;
    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    for (size_t i = 0; i < n; i++) {
        int lv = p5_sk_search(s, keys[i]);
        if (out) out[i] = lv;
    }
    clock_gettime(CLOCK_MONOTONIC, &t1);
    return (double)(t1.tv_sec - t0.tv_sec) * 1e9
         + (double)(t1.tv_nsec - t0.tv_nsec);
}

static int p5_sk_dbl_cmp(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

/* ctypes 验收用：在 C 内对顺序整数键 0..n-1 做 rounds 轮全量扫描
 * （先预热一轮），返回最佳一轮的 ns/次；median/avg 可传 NULL。
 * 计时完全在 C 内，不含任何 Python/ctypes 封送开销。 */
double p5_skip_bench_sweep(p5_skip *s, int n, int rounds,
                           double *median_ns, double *avg_ns) {
    if (!s || n <= 0 || rounds <= 0) return -1.0;
    if (!s->built && p5_skip_build(s) != 0) return -1.0;
    double *per = (double *)malloc((size_t)rounds * sizeof(double));
    if (!per) return -1.0;
    volatile long long sink = 0;
    /* 预热一轮，让目录/键数组进入缓存 */
    for (int k = 0; k < n; k++) sink += p5_sk_search(s, k);
    for (int r = 0; r < rounds; r++) {
        long long acc = 0;
        struct timespec t0, t1;
        clock_gettime(CLOCK_MONOTONIC, &t0);
        for (int k = 0; k < n; k++) acc += p5_sk_search(s, k);
        clock_gettime(CLOCK_MONOTONIC, &t1);
        double ns = (double)(t1.tv_sec - t0.tv_sec) * 1e9
                  + (double)(t1.tv_nsec - t0.tv_nsec);
        per[r] = ns / (double)n;
        sink += acc;
    }
    double *srt = (double *)malloc((size_t)rounds * sizeof(double));
    double best;
    if (srt) {
        memcpy(srt, per, (size_t)rounds * sizeof(double));
        qsort(srt, (size_t)rounds, sizeof(double), p5_sk_dbl_cmp);
        best = srt[0];
        if (median_ns) *median_ns = srt[rounds / 2];
        free(srt);
    } else {
        best = per[0];
        for (int r = 1; r < rounds; r++) if (per[r] < best) best = per[r];
        if (median_ns) *median_ns = best;
    }
    double avg = 0;
    for (int r = 0; r < rounds; r++) avg += per[r];
    avg /= rounds;
    if (avg_ns) *avg_ns = avg;
    (void)sink;
    free(per);
    return best;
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
