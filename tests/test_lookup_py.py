# -*- coding: utf-8 -*-
"""p5idx ctypes 绑定冒烟：python3 -I tests/test_lookup_py.py

性能硬门限在 C 层 tests/test_lookup.c 强制（ctypes 逐次调用有封送成本，
不能代表索引本身的查询耗时）；这里验证绑定的正确性、布局与 C 批量计时入口。
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf5  # noqa: E402


def main():
    # 一万键：64 的倍数（旧哈希塌缩场景），全部命中
    keys = [i * 64 for i in range(10000)]
    idx = perf5.LookupIndex(keys)
    assert len(idx) == 10000
    for i in range(10000):
        assert idx.has(i * 64), i
    assert not idx.has(1) and not idx.has(64 * 10000)
    print("一万键(64倍数) 全命中、缺失返回假 OK")

    # 键值并行数组随排序一起重排（值为 int64）
    keys = [30, 10, 20]
    vals = [300, 100, 200]
    kv = perf5.LookupIndex(keys, vals)
    assert kv.get(10) == 100 and kv.get(20) == 200 and kv.get(30) == 300
    assert kv.get(999, -1) == -1
    print("键值成对排序与取值 OK")

    # 负数与 int64 边界
    edge = [-1, -2147483648, -9223372036854775808, 0, 1,
            2147483647, 9223372036854775807]
    ei = perf5.LookupIndex(edge)
    for k in edge:
        assert k in ei, k
    # 超出 int64 范围的键由绑定层显式拒绝（C API 契约即 int64），
    # 而不是截断后误命中边界键
    for bad_k in (-9223372036854775809, 9223372036854775808):
        try:
            ei.has(bad_k)
        except OverflowError:
            pass
        else:
            raise AssertionError(f"越界键 {bad_k} 应抛 OverflowError")
    print("负数/INT64 边界与越界拒绝 OK")

    # 重复键不影响成员语义
    di = perf5.LookupIndex([5, 1, 5, 2, 1, 5])
    assert len(di) == 6 and all(k in di for k in (1, 2, 5))
    assert 3 not in di
    print("重复键成员语义 OK")

    # 与 Python set 差分：十万随机 64 位键 + 二十万随机查询
    import random
    rnd = random.Random(20261211)
    n = 100000
    keys = [rnd.getrandbits(63) - (1 << 62) for _ in range(n)]
    oracle = set(keys)
    big = perf5.LookupIndex(keys)
    qs = [rnd.randrange(-(1 << 63), 1 << 63) for _ in range(200000)]
    bad = 0
    t0 = time.perf_counter()
    for q in qs:
        if big.has(q) != (q in oracle):
            bad += 1
    py_call_ns = (time.perf_counter() - t0) / len(qs) * 1e9
    assert bad == 0, bad
    c_ns = big.bench_ns_per_op(qs[:n], rounds=11)
    print(f"十万随机键 + 20 万查询与 set 差分一致；"
          f"ctypes 逐次 {py_call_ns:.0f} ns/次（含封送），C 热路径 {c_ns:.1f} ns/次")

    # 自持有包装 + with 语法
    with perf5.OwnedIndex(range(10000), [i * 3 + 1 for i in range(10000)]) as oi:
        for i in range(10000):
            assert oi.get(i) == i * 3 + 1
        assert oi.get(100000, None) is None
    print("OwnedIndex 键值/上下文释放 OK")

    # 规模逐档构建与命中
    cap = 1000
    while cap <= 1 << 20:
        hh = perf5.LookupIndex([(i * 131 + 17) & 0x7fffffff for i in range(cap)])
        for i in range(cap):
            assert hh.has((i * 131 + 17) & 0x7fffffff)
        cap <<= 1
    print("规模 1k..1048576 逐档 OK")

    print("\nPython p5idx 绑定全部通过")


if __name__ == "__main__":
    main()
