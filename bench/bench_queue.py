# -*- coding: utf-8 -*-
"""ctypes 边界对照：整批弹空 vs Python 逐条封送。

服务路径 = pop_all：一次 FFI 进入 C，C 内按 8 KiB 窗口弹空。
对照路径 = 每元素一次 ctypes 调用（旧绑定形态）。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
import perf5  # noqa: E402

WINDOW = perf5.DEQUE_WINDOW


def make_filled(n):
    q = perf5.DequeArray(1 << max(0, (n - 1).bit_length()))
    q.fill_iota(n)
    return q


def best_pop_all(n, rounds=11):
    best = 1e30
    for _ in range(rounds):
        q = make_filled(n)
        out = perf5.alloc_ints(WINDOW)
        perf5.FFI_CALLS += 1
        t0 = time.perf_counter()
        k = perf5._LIB.p5_deque_pop_all(perf5.ctypes.byref(q._d), out, WINDOW)
        dt = time.perf_counter() - t0
        assert k == n
        best = min(best, dt)
    return best


def each_pop_us(n, sample=20000):
    """逐条封送：抽 sample 个实测，按比例外推到 n。"""
    q = make_filled(n)
    t0 = time.perf_counter()
    for _ in range(sample):
        perf5.FFI_CALLS += 1
        perf5._LIB.p5_deque_pop_batch(perf5.ctypes.byref(q._d),
                                      perf5.alloc_ints(1), 1)
    return (time.perf_counter() - t0) / sample * n


def main():
    print("%10s %16s %20s %10s" % ("n", "整批(us)", "逐条封送(外推 us)", "加速"))
    for n in (10_000, 100_000, 1_000_000):
        batch = best_pop_all(n) * 1e6
        each = each_pop_us(n) * 1e6
        print("%10d %16.2f %20.0f %9.0fx" % (n, batch, each, each / batch))
    print("\n服务路径每批只过一次 FFI；逐条路径每元素一次。")


if __name__ == "__main__":
    main()
