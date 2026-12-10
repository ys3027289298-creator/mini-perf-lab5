# -*- coding: utf-8 -*-
"""Hash 绑定冒烟测试：python3 -I tests/test_hash_py.py"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf5


def main():
    # 一万键不丢（含 64 的倍数，旧实现的塌缩场景）
    with perf5.Hash() as h:
        for i in range(10000):
            h[i * 64] = i
        assert len(h) == 10000
        for i in range(10000):
            assert h[i * 64] == i
        print(f"一万键(64倍数)全命中, 桶={h.nbuckets}, 最长链={max(h.bucket_dist()[1])}")

    # 去重：同键两次只占一条
    h = perf5.Hash()
    h[7000] = 1
    h[7000] = 2
    assert len(h) == 1 and h[7000] == 2
    print("去重 OK")

    # 删除一个其余不受影响，槽位复用
    for i in range(500):
        h[i] = i
    assert len(h) == 501
    del h[250]
    assert (250 not in h) and len(h) == 500
    assert all(h[i] == i for i in range(500) if i != 250)
    assert h.remove(99999) is False
    h[250] = -5
    assert h[250] == -5 and len(h) == 501
    print("删除与槽位复用 OK")

    # 负数键
    h[-1] = 11
    h[-2147483648] = 22
    assert h[-1] == 11 and h[-2147483648] == 22
    assert h.get(123456789, -1) == -1
    print("负数键 OK")
    h.close()

    # 十万键全量命中（50ns 指标在 C 层 tests/test_hash.c 验证；
    # 这里的耗时主要是 ctypes 每次调用的封送成本，不是哈希查询本身）
    h = perf5.Hash(100000)
    for i in range(100000):
        h.put(i * 3 + 1, i)
    t0 = time.perf_counter()
    for i in range(100000):
        assert h.get(i * 3 + 1) == i
    dt = (time.perf_counter() - t0) / 100000 * 1e9
    print(f"十万键全命中, Python 侧 {dt:.0f} ns/次 (含 ctypes 封送；C 层实测约 8 ns)")
    h.close()

    # 容量逐档
    cap = 64
    while cap <= 1 << 20:
        hh = perf5.Hash(cap)
        for i in range(cap):
            hh[(i * 131 + 17) & 0x7fffffff] = i
        assert len(hh) == cap
        for i in range(cap):
            assert hh[(i * 131 + 17) & 0x7fffffff] == i
        hh.close()
        cap <<= 1
    print("容量 64..1048576 逐档 OK")

    print("\nPython 绑定全部通过")


if __name__ == "__main__":
    main()
