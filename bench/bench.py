# -*- coding: utf-8 -*-
"""基线。"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf5


def timed(fn, *a, repeat=1):
    t0 = time.perf_counter()
    for _ in range(repeat):
        fn(*a)
    return (time.perf_counter() - t0) / repeat


def main():
    n = 1 << 20
    src = bytes((i * 37) % 256 for i in range(n))
    dst = bytes(n)
    print("bytes =", n)
    print(f"  copy    {timed(perf5.copy, dst, src)*1e3:8.2f} ms")
    print(f"  move    {timed(perf5.move, dst, src)*1e3:8.2f} ms")
    print(f"  fill    {timed(perf5.fill, n, 7)*1e3:8.2f} ms")
    t0 = time.perf_counter()
    for _ in range(200):
        perf5.copy(dst, src)
    print(f"  copy x200 (逐条封送) {time.perf_counter()-t0:8.3f} s")
    print()
    print("逐条调用：上面每次调用都过一次封送")


if __name__ == "__main__":
    main()
