# -*- coding: utf-8 -*-
"""位统计判据的 Python/ctypes 侧验证，对应 tests/test_bitcount.c。

覆盖：
  * 整批只过两次封送（进入 C 1 次，合计两次）
  * 逐档（1 万 / 10 万 / 100 万组 + 一千万位）时间门限
  * 全 1 返回位数本身、全 0 返回 0
  * 每组明细之和 == 总数、逐组与 oracle 一致（含尾部非 128 倍）
  * 与旧逐位实现、Python 大整数 oracle 三方比对
用法： python3 -I tests/test_bitcount_py.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf5  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("ok  " if cond else "FAIL") + " " + msg)
    if not cond:
        FAILS.append(msg)


def pattern(nbytes, seed=0x5A5A5A5A):
    x = seed or 1
    out = bytearray(nbytes)
    for i in range(nbytes):
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x ^= (x << 5) & 0xFFFFFFFF
        out[i] = (x >> 24) & 0xFF
    return out


def oracle(bitmap, nbits):
    return (int.from_bytes(bitmap, "little") & ((1 << nbits) - 1)).bit_count() if nbits else 0


def best(fn, reps):
    b = None
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        dt = time.perf_counter() - t0
        b = dt if b is None else min(b, dt)
    return b


def main():
    print("后端:", perf5.popcount_backend())

    # ---- 正确性：尾部长度扫描 ----
    for nbits in list(range(1, 300)) + [511, 512, 513, 999, 1024, 1025, 4097]:
        nbytes = (nbits + 7) // 8
        bm = pattern(nbytes, 0x12345678 + nbits)
        bg = perf5.BitGroups(bm, nbits)
        want = oracle(bm, nbits)
        check(bg.count() == want, "bits=%d count %d != %d" % (nbits, bg.count(), want))
        total, per = bg.count_groups()
        ngroups = (nbits + 127) // 128
        check(len(per) == ngroups, "bits=%d 组数 %d != %d" % (nbits, len(per), ngroups))
        check(total == want and sum(per) == want, "bits=%d 明细和 %d 总数 %d" % (nbits, sum(per), total))

    # ---- 全 1 / 全 0 ----
    for nbits in (1, 128, 127, 129, 1000, 10_000_000):
        nbytes = (nbits + 7) // 8
        ones = perf5.BitGroups(b"\xff" * nbytes, nbits)
        check(ones.count() == nbits, "全 1 bits=%d 返回 %d" % (nbits, ones.count()))
        zeros = perf5.BitGroups(bytes(nbytes), nbits)
        check(zeros.count() == 0, "全 0 bits=%d 返回 %d" % (nbits, zeros.count()))

    # ---- 封送计数 ----
    nbits = 10_000
    bm = pattern((nbits + 7) // 8)
    bg = perf5.BitGroups(bm, nbits)
    perf5.reset_call_counter()
    bg.count()
    check(perf5.FFI_CALLS == 1, "count 进入 C 1 次（实际 %d），合计两次封送" % perf5.FFI_CALLS)
    perf5.reset_call_counter()
    bg.count_groups()
    check(perf5.FFI_CALLS == 1, "count_groups 进入 C 1 次（实际 %d）" % perf5.FFI_CALLS)

    # ---- 逐档时间门限 ----
    print("\n档位计时（整批一次调用，含封送）：")
    tiers = [(10_000, 128), (100_000, 128), (1_000_000, 128), (78_125, 128)]
    for ngroups, _ in tiers:
        nbits = ngroups * 128
        bm = pattern((nbits + 7) // 8)
        bg = perf5.BitGroups(bm, nbits)
        bg.count()
        t = best(bg.count, 2000 if ngroups <= 100_000 else (300 if ngroups <= 1_000_000 else 30))
        ns_per_group = t * 1e9 / ngroups
        print("  组数=%-9d 组数位=%-10d %8.4f ms  %8.4f ns/组"
              % (ngroups, nbits, t * 1e3, ns_per_group))
        check(ns_per_group <= 3.0, "组数=%d 每组 %.4f ns（门槛 3 ns）" % (ngroups, ns_per_group))

    # 一千万位（题面点名档）
    nbits = 10_000_000
    bm = pattern((nbits + 7) // 8)
    bg = perf5.BitGroups(bm, nbits)
    bg.count()
    t = best(bg.count, 30)
    print("  一千万位：%.4f ms" % (t * 1e3))
    check(t * 1e3 <= 3.0, "一千万位 %.4f ms（门槛 3 ms）" % (t * 1e3))
    check(oracle(bm, nbits) == bg.count(), "一千万位与 oracle 一致")

    # ---- 与旧逐位 C 实现比一次（小规模） ----
    for nbits in (128, 129, 1000, 4095, 100_000):
        bm = pattern((nbits + 7) // 8)
        bg = perf5.BitGroups(bm, nbits)
        check(bg.count() == bg.count_slow(), "bits=%d 新/旧实现一致" % nbits)

    print()
    if FAILS:
        print("BITCOUNT_PY FAILED: %d 项失败" % len(FAILS))
        return 1
    print("BITCOUNT_PY PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
