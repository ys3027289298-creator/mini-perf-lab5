# -*- coding: utf-8 -*-
"""块池归还/复用的 Python/ctypes 侧判据，对应 tests/test_pool.c。"""
import ctypes
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf5


def drain(p):
    addrs = []
    while True:
        r = perf5.pool_get(p)
        if not r:
            return addrs
        addrs.append(r)


def test_distinct_and_exhaust():
    p, _buf = perf5.pool(4096, 32)
    try:
        addrs = drain(p)
        assert len(addrs) == 128, f"4096/32 应取 128 块，实际 {len(addrs)}"
        assert len(set(addrs)) == 128, "连拿的块地址有重复"
        for _ in range(1000):
            assert perf5.pool_get(p) is None, "池空后必须返回失败"
        assert perf5.pool_left(p) == 0
    finally:
        perf5.pool_destroy(p)
    print("py: 连拿地址互不相同、池空返回失败 通过")


def test_return_reuse():
    p, buf = perf5.pool(256, 32)
    try:
        base = ctypes.cast(p.mem, ctypes.c_void_p).value  # 对齐后的池起点
        addrs = [perf5.pool_get(p) for _ in range(8)]
        assert all(addrs), "取满 8 块失败"
        assert perf5.pool_left(p) == 0
        assert perf5.pool_get(p) is None

        # 归还一块后剩余数加一，且能再拿到同一地址
        assert perf5.pool_put(p, addrs[7]), "归还失败"
        assert perf5.pool_left(p) == 1, f"归还后剩余数应为 1，实际 {perf5.pool_left(p)}"
        again = perf5.pool_get(p)
        assert again == addrs[7], f"归还后再拿到 {again}，期望 {addrs[7]}"
        assert perf5.pool_left(p) == 0

        # 全部归还，能重新取满，地址集合与原集合一致（不重不漏）
        for a in addrs:
            assert perf5.pool_put(p, a), "归还失败"
            # 每个地址都落在池内、按块对齐
            assert base <= a < base + 256, "归还地址越界"
            assert (a - base) % 32 == 0, "归还地址未对齐"
        assert perf5.pool_left(p) == 8
        got = drain(p)
        assert sorted(got) == sorted(addrs), "归还后重取的地址集合不一致"
        assert perf5.pool_get(p) is None
    finally:
        perf5.pool_destroy(p)
    print("py: 归还后剩余数加一、能再拿到且地址相同 通过")


def test_bad_put():
    p, buf = perf5.pool(256, 32)
    try:
        base = ctypes.cast(p.mem, ctypes.c_void_p).value
        a = perf5.pool_get(p)
        assert not perf5.pool_put(p, None), "空指针归还应失败"
        assert not perf5.pool_put(p, base + 1024), "池外地址归还应失败"
        assert not perf5.pool_put(p, a + 4), "非块首归还应失败"
        assert perf5.pool_left(p) == 7
        assert perf5.pool_put(p, a), "合法归还失败"
        assert not perf5.pool_put(p, a), "重复归还应失败"
        assert perf5.pool_left(p) == 8, "重复归还后计数被改动"
    finally:
        perf5.pool_destroy(p)
    print("py: 非法/重复归还被拒绝且计数不变 通过")


def test_small_obj():
    p, _buf = perf5.pool(256, 8)
    try:
        addrs = drain(p)
        assert len(addrs) == 32
        assert len(set(addrs)) == 32, "小块地址有重复"
        assert perf5.pool_put(p, addrs[7])
        assert perf5.pool_left(p) == 1
        assert perf5.pool_get(p) == addrs[7], "小块归还后未复用同一地址"
        for a in addrs:
            perf5.pool_put(p, a)
        assert perf5.pool_left(p) == 32
        assert sorted(drain(p)) == sorted(addrs)
    finally:
        perf5.pool_destroy(p)
    print("py: 小块（跑位图+游标）复用与计数 通过")


def main():
    test_distinct_and_exhaust()
    test_return_reuse()
    test_bad_put()
    test_small_obj()
    print("py: 块池全部判据通过")


if __name__ == "__main__":
    main()
