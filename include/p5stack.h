#ifndef P5STACK_H
#define P5STACK_H
#include <stddef.h>
#include "perf5.h"

/*
 * 服务端任务栈的批量压/弹快路径（perf lab 5 · S 系列）。
 *
 * 旧路径：Python 侧逐条 push，一百万个元素 = 一百万次 ctypes 封送 +
 * 一百万次逐元素调用；容量放大到一千万时最后一批整块搬运就是毫秒量级
 * （题面观察到的 ~2.1 ms）。
 *
 * 新路径：整批 n 个连续 int 一次进 C，内核只做一次有界拷贝（大块走
 * AVX2 非临时存储，避免写分配污染缓存），逐条压的耗时不再与元素个数
 * 相乘；栈本身是调用方提供的定容缓冲，库内热路径零堆分配。
 *
 * 返回值约定（题面“压满之后返回失败，返回值一直是零”）：
 *   批量函数返回“实际处理的元素个数”；满栈 / 空栈 / 非法入参一律返回 0。
 *   0 就是稳定的失败信号，成功时返回值 > 0（压入数 / 弹出数）。
 */

/* 批量压栈：把 xs[0..n) 一次写到栈顶，返回实际压入个数。
 * 空间不足时只压能放下的部分（部分成功）；满栈或入参非法返回 0。 */
size_t p5_stack_push_batch(p5_stack *s, const int *xs, size_t n);

/* 批量弹栈：按 LIFO 顺序写 out（out[0] 是最后压入的元素），
 * 返回实际弹出个数；空栈返回 0。 */
size_t p5_stack_pop_batch(p5_stack *s, int *out, size_t m);

/* 分块弹空：在 C 内按至多 m 个一块反复弹到空，返回总数。
 * out 只需 m 个 int（常驻 L1/L2 的输出窗口），额外内存与栈容量无关；
 * 服务端任务用固定窗口 8192 个 int（32 KiB）。 */
size_t p5_stack_drain(p5_stack *s, int *out, size_t m);

/* 逐条压/弹对照路径，与批量路径同语义，仅用于基准 A/B 与正确性对拍。 */
size_t p5_stack_push_each(p5_stack *s, const int *xs, size_t n);
size_t p5_stack_pop_each(p5_stack *s, size_t m);

/* 实际走的大块拷贝后端："nt-avx2"（非临时流式存储）或 "memcpy"。 */
const char *p5_stack_copy_backend(void);
/* 测试钩子：设置触发 NT 后端的最小字节数；0 表示强制只用 memcpy。
 * 默认 16 MiB（4M 个 int 以上才走流式存储，小批仍用 memcpy 最快路径）。 */
void p5_stack_set_nt_threshold(size_t bytes);

/* C 内核侧的批量封送账本（进程全局）：每进入一次批量压/弹函数 +1，
 * 与 Python 包装层的实例账本互相独立、互相核对。 */
void   p5_stack_reset_marshal_counters(void);
size_t p5_stack_marshal_in_calls(void);
size_t p5_stack_marshal_out_calls(void);
size_t p5_stack_marshal_calls(void);

/* 服务端分块输出窗口：8192 个 int = 32 KiB，常驻 L1/L2。 */
#define P5_STACK_WINDOW 8192

#endif
