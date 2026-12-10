# -*- coding: utf-8 -*-
"""块池判据的 Python/ctypes 侧验证，对应 tests/test_pool.c。"""
import ctypes
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf5

_libc = ctypes.CDLL("libc.so.6")
_libc.posix_memalign.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_size_t, ctypes.c_size_t]
_libc.posix_memalign.restype = ctypes.c_int
_libc.free.argtypes = [ctypes.c_void_p]
_libc.free.restype = None


def aligned(cap, alignment=4096):
    ptr = ctypes.c_void_p()
    rc = _libc.posix_memalign(ctypes.byref(ptr), alignment, cap)
    assert rc == 0
    return ptr


def drain(p):
    addrs = []
    while True:
        r = perf5.pool_get(p)
        if not r:
            return addrs
        addrs.append(r)


def test_reported_bug():
    cap, obj = 256, 32
    ptr = aligned(cap)
    try:
        p = perf5.Pool()
        perf5._LIB.p5_pool_init(ctypes.byref(p), ptr, cap, obj)
        addrs = drain(p)
        assert len(addrs) == 8, f"256/32 应取 8 块，实际 {len(addrs)}"
        base = ptr.value
        for i, a in enumerate(addrs):
            assert base <= a and a + obj <= base + cap, f"第 {i} 块越界"
            assert a % obj == 0, f"第 {i} 块 {a} 未按 {obj} 对齐"
            assert a == base + i * obj, f"第 {i} 块不连续/重叠"
        for _ in range(10000):
            assert perf5.pool_get(p) is None, "池空后必须返回空"
        assert perf5.pool_left(p) == 0
        perf5.pool_reset(p)
        assert len(drain(p)) == 8, "reset 后应能重新取满 8 块"
    finally:
        _libc.free(ptr)
    print("py: 报告现场（256/32，含一万次空取）通过")


def test_sweep():
    # 判据 7、8：容量与块大小逐档放大，各档验证前三条件
    caps = [256, 1024, 4096, 65536, 1024 * 1024]
    objs = [8, 64, 512, 4096]
    for cap in caps:
        for obj in objs:
            ptr = aligned(cap)
            try:
                p = perf5.Pool()
                perf5._LIB.p5_pool_init(ctypes.byref(p), ptr, cap, obj)
                addrs = drain(p)
                base = ptr.value
                expect = (base + cap - addrs[0]) // obj if addrs else 0
                assert len(addrs) == expect, (cap, obj, len(addrs), expect)
                for i, a in enumerate(addrs):
                    assert base <= a and a + obj <= base + cap, (cap, obj, "越界", i)
                    assert a % obj == 0, (cap, obj, "未对齐", i)
                    assert a == addrs[0] + i * obj, (cap, obj, "重叠", i)
                assert perf5.pool_get(p) is None
            finally:
                _libc.free(ptr)
    print(f"py: 容量 x 块大小 {len(caps) * len(objs)} 档组合通过")


def test_guard_canary():
    # 判据 6：一万次取块后，池外字节未被写过
    guard, cap, obj, canary = 4096, 256, 32, 0xA5
    total = guard + cap + guard
    ptr = aligned(total)
    try:
        ctypes.memset(ptr, canary, total)
        base = ptr.value
        p = perf5.Pool()
        perf5._LIB.p5_pool_init(ctypes.byref(p), ctypes.c_void_p(base + guard), cap, obj)
        got = 0
        for _ in range(10000):
            r = perf5.pool_get(p)
            if r is None:
                continue
            ctypes.memset(ctypes.c_void_p(r), 0x5A, obj)
            got += 1
        assert got == 8
        front = (ctypes.c_ubyte * guard).from_address(base)
        back = (ctypes.c_ubyte * guard).from_address(base + guard + cap)
        assert all(x == canary for x in front), "池前守卫被写"
        assert all(x == canary for x in back), "池后守卫被写"
    finally:
        _libc.free(ptr)
    print("py: 一万次取块后池外无写入（金丝雀守卫）通过")


if __name__ == "__main__":
    test_reported_bug()
    test_sweep()
    test_guard_canary()
    print("py: 块池全部判据通过")
