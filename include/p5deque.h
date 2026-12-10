#ifndef P5DEQUE_H
#define P5DEQUE_H
#include <stddef.h>

/*
 * 定容 FIFO 队列（环形缓冲）+ 批量弹出快路径。
 *
 * 存储由调用方提供（int 数组），队列自身不做任何堆分配。head/len 用
 * 下标推进而不是每次取模；p5_deque_pop_batch 一次弹出至多 max 个元素，
 * 最多两次 memcpy（跨环尾时），顺序与 push 完全一致（FIFO）。
 * 弹空后 p5_deque_pop / p5_deque_pop_batch 返回 0（失败语义）。
 */
typedef struct {
    int   *buf;   /* 调用方提供的定容缓冲 */
    size_t cap;   /* 容量（元素数） */
    size_t head;  /* 队首下标，始终 < cap */
    size_t len;   /* 当前元素数，始终 <= cap */
} p5_deque;

void   p5_deque_init(p5_deque *d, int *buf, size_t cap);
size_t p5_deque_cap(const p5_deque *d);
size_t p5_deque_len(const p5_deque *d);
int    p5_deque_empty(const p5_deque *d);
int    p5_deque_full(const p5_deque *d);

int    p5_deque_push(p5_deque *d, int v);
int    p5_deque_pop(p5_deque *d, int *out);

/* 批量入队：返回实际入队个数（容量不足时只入队能放下的部分）。 */
size_t p5_deque_push_batch(p5_deque *d, const int *in, size_t n);

/* 批量出队：按 FIFO 顺序写入 out，返回实际弹出个数；空队列返回 0。 */
size_t p5_deque_pop_batch(p5_deque *d, int *out, size_t max);

/*
 * 弹空：在 C 内按 m 个一块反复 pop_batch，直到队列为空，返回总数。
 * out 只需 m 个 int（常驻 L1/L2 的窗口），不随队列容量增长；空队列返回 0。
 */
size_t p5_deque_pop_all(p5_deque *d, int *out, size_t m);

/* 服务路径固定输出窗口：2048 个 int = 8 KiB，常驻 L1。
 * 额外内存恒定为 8 KiB，在最小验收档（1 万元素 = 64 KiB 容量）也只占 12.5%。 */
#define P5_DEQUE_WINDOW 2048

/* 逐条出队的 C 循环，仅用于“整批 vs 逐条”对照计时，不用于服务路径。 */
size_t p5_deque_pop_each(p5_deque *d, size_t max);

/* 验收辅助：a[i] == start + i 时返回 1。 */
int    p5_iota_ok(const int *a, size_t n, int start);

/* 验收/基准辅助：把 0..n-1 直接写进队列缓冲，返回写入个数。 */
size_t p5_deque_fill_iota(p5_deque *d, size_t n);

#endif
