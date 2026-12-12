# -*- coding: utf-8 -*-
"""分桶基准：6M 键 / 1000 桶，对照 29ms 上限。

注意：Python 路径里 6M 个 int 的 ctypes 封送本身就是秒级开销，
所以这里把"封送"和"C 函数本体"分开计时，29ms 约束针对后者。
"""
import ctypes
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf5

N = 6_000_000
B = 1000


def bench(name, keys):
    # 先封送好，只让 C 调用进入计时区间
    ka = (ctypes.c_int * N)(*keys)
    ca = (ctypes.c_size_t * B)()
    best = float("inf")
    for _ in range(5):
        t0 = time.perf_counter()
        perf5._LIB.p5_partition(ka, N, B, ca)
        dt = (time.perf_counter() - t0) * 1e3
        best = min(best, dt)
    counts = list(ca)
    assert sum(counts) == N, "桶计数之和必须等于键总数"
    top = max(counts)
    print(f"  {name:12s} C 调用 best={best:7.2f} ms  used={sum(c > 0 for c in counts):4d}  "
          f"max_share={100*top/N:6.3f}%  bucket0={100*counts[0]/N:6.3f}%")
    return best


def main():
    print(f"keys={N} buckets={B}（计时只含 C 函数本体，不含 Python 封送）")
    distinct = list(range(N))
    same = [42] * N
    low = [i % 10 for i in range(N)]
    best = bench("distinct", distinct)
    bench("same-key", same)
    bench("10-values", low)
    print(f"\n最快 {best:.2f} ms，上限 29 ms -> {'达标' if best <= 29 else '超标'}")


if __name__ == "__main__":
    main()
