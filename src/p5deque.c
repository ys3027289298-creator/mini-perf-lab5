#include "p5deque.h"
#include <string.h>

void p5_deque_init(p5_deque *d, int *buf, size_t cap) {
    d->buf = buf;
    d->cap = cap;
    d->head = 0;
    d->len = 0;
}

size_t p5_deque_cap(const p5_deque *d) { return d->cap; }
size_t p5_deque_len(const p5_deque *d) { return d->len; }
int p5_deque_empty(const p5_deque *d) { return d->len == 0; }
int p5_deque_full(const p5_deque *d) { return d->len >= d->cap; }

int p5_deque_push(p5_deque *d, int v) {
    if (d->len >= d->cap) return 0;
    size_t tail = d->head + d->len;
    if (tail >= d->cap) tail -= d->cap;
    d->buf[tail] = v;
    d->len++;
    return 1;
}

int p5_deque_pop(p5_deque *d, int *out) {
    if (d->len == 0) return 0;          /* 空：失败 */
    *out = d->buf[d->head];
    if (++d->head == d->cap) d->head = 0;
    d->len--;
    return 1;
}

/* 批量入队：最多两次 memcpy，返回实际入队数 */
size_t p5_deque_push_batch(p5_deque *d, const int *in, size_t n) {
    size_t room = d->cap - d->len;
    size_t k = n < room ? n : room;
    if (k == 0) return 0;
    size_t tail = d->head + d->len;
    if (tail >= d->cap) tail -= d->cap;
    size_t first = d->cap - tail;
    if (first > k) first = k;
    memcpy(d->buf + tail, in, first * sizeof(int));
    if (k > first) memcpy(d->buf, in + first, (k - first) * sizeof(int));
    d->len += k;
    return k;
}

/* 批量出队：一次边界判断 + 最多两次 memcpy，零分配 */
size_t p5_deque_pop_batch(p5_deque *d, int *out, size_t max) {
    size_t k = d->len < max ? d->len : max;
    if (k == 0) return 0;               /* 空：失败 */
    size_t first = d->cap - d->head;
    if (first > k) first = k;
    memcpy(out, d->buf + d->head, first * sizeof(int));
    if (k > first) memcpy(out + first, d->buf, (k - first) * sizeof(int));
    d->head += k;
    if (d->head >= d->cap) d->head -= d->cap;
    d->len -= k;
    return k;
}

size_t p5_deque_pop_all(p5_deque *d, int *out, size_t m) {
    if (m == 0) return 0;
    size_t total = 0;
    for (;;) {
        size_t k = p5_deque_pop_batch(d, out, m);
        if (!k) break;
        total += k;
    }
    return total;
}

size_t p5_deque_pop_each(p5_deque *d, size_t max) {
    size_t k = 0;
    int v;
    while (k < max && p5_deque_pop(d, &v)) k++;
    return k;
}

int p5_iota_ok(const int *a, size_t n, int start) {
    for (size_t i = 0; i < n; i++)
        if (a[i] != (int)(start + (long)i)) return 0;
    return 1;
}

/* 验收/基准专用：把 0..n-1 直接写进队列缓冲，返回写入个数。
 * 只是省去“在 Python 里造 n 个 int 再逐批封送”的构造成本，
 * 不影响被测的弹出路径。 */
size_t p5_deque_fill_iota(p5_deque *d, size_t n) {
    size_t room = d->cap - d->len;
    size_t k = n < room ? n : room;
    for (size_t i = 0; i < k; i++) {
        size_t tail = d->head + d->len;
        if (tail >= d->cap) tail -= d->cap;
        d->buf[tail] = (int)i;
        d->len++;
    }
    return k;
}
