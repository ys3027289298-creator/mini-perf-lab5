# -*- coding: utf-8 -*-
"""bitcount_baseline.py —— 旧逐位路径 vs 分组快路径的 A/B 对照。

复现题述的两组数字：
  1) 128 位一组逐位数一次要 ~24 us；
  2) 一千万位逐位数完要 ~2 s（批次从一万到一千万，耗时随之放大）。

第 2 条在原代码是**纯 Python 逐 bit 循环**（每 bit 一次索引 + 移位 + 加法），
这里用同一语义的 Python 版本做基线（C 侧旧循环更快，见 ``--c-slow``），
快路径走 C 的分组实现（AVX-512 VPOPCNTDQ / popcnt），整批一次封送。

    python3 -I bench/bitcount_baseline.py
"""
import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))
import perf5  # noqa: E402

TIERS = [10_000, 100_000, 1_000_000, 10_000_000]


def py_group_count(bitmap, nbits):
    """旧路径的 Python 等价：逐字节、逐 bit 累加（与 p5_bits_count 同语义）。"""
    c = 0
    for byte in bitmap:
        for k in range(8):
            c += (byte >> k) & 1
    # 尾部位不裁掉也无所谓？——必须裁，保持与 C 语义一致
    spare = len(bitmap) * 8 - nbits
    if spare:
        c -= sum((bitmap[-1] >> k) & 1 for k in range(8 - spare, 8))
    return c


def best_time(fn, repeat=3):
    best = None
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        dt = time.perf_counter() - t0
        best = dt if best is None else min(best, dt)
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--c-slow", action="store_true",
                    help="也跑一遍 C 侧旧逐位循环（p5_bits_count_slow）作对照")
    args = ap.parse_args()

    print("后端:", perf5.popcount_backend())
    print("%10s | %14s | %12s | %12s | %s" %
          ("位数", "旧:Python 逐位", "新:分组整批", "旧/新", "封送"))
    for n in TIERS:
        nbytes = (n + 7) // 8
        bm = bytearray((i * 37 + 11) & 0xFF for i in range(nbytes))
        bg = perf5.BitGroups(bm, n)

        t_ok = py_group_count(bm, n)
        assert bg.count() == t_ok, "快路径与旧路径结果不一致"

        t_old = best_time(lambda: py_group_count(bm, n), repeat=1)
        t_new = best_time(bg.count, repeat=5 if n <= 1_000_000 else 3)
        perf5.reset_call_counter()
        bg.count()
        crossings = perf5.FFI_CALLS
        print("%10d | %14s | %10.4f ms | %11.0fx | %d" %
              (n, ("%.3f s" % t_old) if t_old > 0.1 else ("%.2f ms" % (t_old * 1e3)),
               t_new * 1e3, t_old / t_new, crossings))

        if args.c_slow:
            t_c = best_time(bg.count_slow, repeat=1)
            print("           | C 旧逐位 %8.3f ms -> 新路径 %.0fx" % (t_c * 1e3, t_c / t_new))

    # 单组 128 位
    g = bytes((i * 37 + 11) & 0xFF for i in range(16))

    def py_one_group():
        c = 0
        for byte in g:
            for k in range(8):
                c += (byte >> k) & 1
        return c

    t_py_us = best_time(py_one_group, repeat=5) * 1e6
    one = perf5.BitGroups(g, 128)
    # 单组 ctypes 调用（一次 FFI）— 端到端口径
    t_ffi_ns = best_time(lambda: one.count_one(0), repeat=20) * 1e9
    print("\n单组 128 位：Python 旧路径 %.2f us/组；ctypes 单组调用 %.0f ns/次（含 ~100ns 边界）"
          % (t_py_us, t_ffi_ns))
    print("C 层单组成本见 ./build/plain/test_bitcount 的 R6 行（约 1 ns/组）。")


if __name__ == "__main__":
    main()
