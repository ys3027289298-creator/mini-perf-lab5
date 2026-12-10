# -*- coding: utf-8 -*-
"""栈弹出基准（Python/ctypes 侧）。

逐条 pop：每个元素一次 ctypes 封送，是改造前 2.2ms/百万 的根因。
批量 drain：整栈一次封送，C 内单条 memcpy 快路径。
真实阈值（1e6<=300us、1e7<=3ms）以 bench/bench_stack.c 的纯 C 测量为准；
本脚本展示封送开销在两种调用方式下的差异。
"""
import ctypes
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf5

LIB = perf5._LIB


def bench_bulk(st, n, out, repeat):
    best = float("inf")
    for _ in range(repeat):
        st._s.n = n
        t = time.perf_counter()
        k = LIB.p5_stack_drain(ctypes.byref(st._s), out, ctypes.c_size_t(n))
        e = time.perf_counter() - t
        assert k == n and st._s.n == 0
        best = min(best, e)
    return best


def bench_one_by_one(st, n):
    st._s.n = n
    o = ctypes.c_int()
    t = time.perf_counter()
    cnt = 0
    while LIB.p5_stack_pop(ctypes.byref(st._s), ctypes.byref(o)):
        cnt += 1
    e = time.perf_counter() - t
    assert cnt == n
    return e


def main():
    for n in (100_000, 1_000_000, 10_000_000):
        st = perf5.TaskStack(n)
        for i in range(n):
            st.push(i)
        out = (ctypes.c_int * n)()
        repeat = 3 if n >= 10_000_000 else 10
        t_bulk = bench_bulk(st, n, out, repeat)
        print(f"n={n:>9}: 批量drain(单次封送) {t_bulk*1e6:9.0f} us", end="")
        if n <= 1_000_000:
            t_one = bench_one_by_one(st, n)
            print(f" | 逐条封送 {t_one*1e6:10.0f} us | {t_one/t_bulk:8.0f}x")
        else:
            print(" | 逐条封送过慢，跳过")

    # 正确性：批量与逐条同序，空栈失败
    st = perf5.TaskStack(1000)
    for i in range(1000):
        st.push(i)
    seq = st.pop_all()
    assert seq == list(range(999, -1, -1))
    assert st.pop_all() == []
    try:
        st.pop()
        raise AssertionError("空栈应抛 IndexError")
    except IndexError:
        pass
    print("正确性: PASS（批量 LIFO 与逐条一致；空栈 pop 抛 IndexError、drain 返回空）")


if __name__ == "__main__":
    main()
