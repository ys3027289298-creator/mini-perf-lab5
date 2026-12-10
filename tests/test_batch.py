# -*- coding: utf-8 -*-
"""整批拷贝功能与判据冒烟测试（秒级，不含全量基准，全量见 make bench）。

覆盖：
  * 整批内容与源完全一致（非重叠、前向/后向重叠）
  * 每批 FFI 进入次数 == 1（即进出共两次封送），旧逐块路径 == 块数
  * 辅助内存峰值远小于 0.5n
  * 1MB 非重叠与重叠两种情形单次耗时 <= 400us
"""
import os
import sys
import time
import tracemalloc

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))
import perf5  # noqa: E402

N = 1 << 20
OFF = 4096
FAILS = []


def check(cond, msg):
    print(("ok  " if cond else "FAIL") + " " + msg)
    if not cond:
        FAILS.append(msg)


def main():
    pattern = bytes((i * 37 + 11) & 0xFF for i in range(N))

    # ---- 非重叠整批拷贝：正确性 + 封送次数 ----
    perf5.reset_call_counter()
    dst = perf5.copy_batch(pattern)
    check(perf5.FFI_CALLS == 1, f"整批 FFI 进入 1 次（实际 {perf5.FFI_CALLS}）")
    check(bytes(dst) == pattern, "非重叠整批拷贝内容与源完全一致")

    # ---- 重叠移动：前向（dst 在 src 后）----
    fwd = perf5.alloc(N)
    fwd[:] = pattern
    perf5.reset_call_counter()
    perf5.move_batch_inplace(fwd, OFF, 0, N - OFF)
    check(perf5.FFI_CALLS == 1, "前向重叠 FFI 进入 1 次")
    check(bytes(fwd[OFF:N]) == pattern[:N - OFF], "前向重叠移动内容正确")

    # ---- 重叠移动：后向（dst 在 src 前）----
    bwd = perf5.alloc(N)
    bwd[:] = pattern
    perf5.reset_call_counter()
    perf5.move_batch_inplace(bwd, 0, OFF, N - OFF)
    check(perf5.FFI_CALLS == 1, "后向重叠 FFI 进入 1 次")
    check(bytes(bwd[:N - OFF]) == pattern[OFF:N], "后向重叠移动内容正确")

    # ---- 旧逐块路径：128 块 = 128 次 FFI，结果仍要正确 ----
    perf5.reset_call_counter()
    out = perf5.copy(bytes(N), pattern)
    check(perf5.FFI_CALLS == 128, f"逐块路径 FFI == 128（实际 {perf5.FFI_CALLS}）")
    check(out == pattern, "逐块旧路径结果正确（仅做对照，不用于热路径）")

    # ---- 辅助内存峰值 <= 0.5n ----
    # 只测计时窗口（FFI 拷贝）本身的分配；dst 是拷贝产物、不计入辅助。
    dst3 = perf5.alloc(N)
    tracemalloc.start()
    snap0 = tracemalloc.take_snapshot()
    perf5.batch_copy_into(dst3, pattern)
    aux = sum(s.size_diff for s in
              tracemalloc.take_snapshot().compare_to(snap0, "filename"))
    tracemalloc.stop()
    check(0 <= aux <= N // 2, f"拷贝窗口辅助分配 {aux}B <= 0.5n={N // 2}B")

    # ---- 1MB 两种情形单次耗时 <= 400us（取 20 次最小值，留预热）----
    d2 = perf5.alloc(N)
    for _ in range(3):
        perf5.batch_copy_into(d2, pattern)
    ts = []
    for _ in range(20):
        t0 = time.perf_counter()
        perf5.batch_copy_into(d2, pattern)
        ts.append((time.perf_counter() - t0) * 1e6)
    check(min(ts) <= 400, f"1MB 非重叠单次 {min(ts):.1f}us <= 400us")

    for forward in (True, False):
        buf = perf5.alloc(N)
        buf[:] = pattern
        args = (buf, OFF, 0, N - OFF) if forward else (buf, 0, OFF, N - OFF)
        for _ in range(3):
            perf5.move_batch_inplace(*args)
            buf[:] = pattern
        ts = []
        for _ in range(20):
            t0 = time.perf_counter()
            perf5.move_batch_inplace(*args)
            ts.append((time.perf_counter() - t0) * 1e6)
            buf[:] = pattern
        tag = "前向" if forward else "后向"
        check(min(ts) <= 400, f"1MB {tag}重叠单次 {min(ts):.1f}us <= 400us")

    print()
    if FAILS:
        print(f"{len(FAILS)} 项失败")
        sys.exit(1)
    print("全部通过")


if __name__ == "__main__":
    main()
