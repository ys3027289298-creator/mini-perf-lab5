# -*- coding: utf-8 -*-
"""LRU 的 Python/ctypes 侧判据（对应 tests/test_lru.c）。

覆盖：
  * 放进能取出、值一致；没命中返回 None / False
  * 满了淘汰最久未用（LRU 顺序，含 get 提升的键）
  * 命中回报槽位/桶，同一键稳定
  * 堆开销只由缓存表（条目表 + 桶）构成，取的过程中不涨
  * 整批 get_many 每批只过两次封送（FFI_CALLS +1）
  * 装满 32000 条、取一万次：单次 <= 20 ns；条目 32 -> 32000 不显著退化

运行： python3 -I tests/test_lru_py.py
"""
import array
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf5  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def best_get_ns(cap, n, rounds=9, miss=False):
    """整批 get_many：C 内 n 次取，计时不含每次 ctypes 封送。

    抽样键取自缓存里实际存的那批（k = pos*3+17），保证测的是命中路径；
    miss=True 时统一加偏移，保证测的是未命中路径。
    """
    positions = [((i * 2654435761) % 2147483647) % cap for i in range(n)]
    src_keys = array.array("i", (i * 3 + 17 for i in range(cap)))
    src_vals = array.array("i", range(cap))
    keys = array.array("i", (p * 3 + 17 for p in positions))
    if miss:
        keys = array.array("i", (k + 10 ** 9 for k in keys))
    best = 1e18
    for _ in range(rounds):
        with perf5.LRU(cap) as c:
            c.put_many(src_keys, src_vals)
            t0 = time.perf_counter_ns()
            c.get_many(keys)
            dt = (time.perf_counter_ns() - t0) / n
            if dt < best:
                best = dt
    return best


def main():
    # ---- 放进能取出、值一致、未命中 ----
    with perf5.LRU(32000) as c:
        keys = array.array("i", (i * 3 - 40000 for i in range(32000)))
        vals = array.array("i", (i * 11 + 5 for i in range(32000)))
        check(c.put_many(keys, vals) == 32000, "put_many 写入 32000 条")
        hits, out = c.get_many(keys)
        check(hits == 32000, "get_many 全部命中 hits=%d" % hits)
        check(out == vals, "三万二千条值与写入一致")
        check(c.get(123456789) is None, "不存在的键返回 None")
        check(c.get_info(123456789)[0] is False, "get_info 未命中第一项为 False")
        c.put(5, -123)
        check(c.peek(5) == -123, "覆盖写后取到新值")
        hit, v, slot, bucket = c.get_info(5)
        check(hit and v == -123 and 0 <= slot < c.cap and 0 <= bucket < c.buckets,
              "命中回报值/槽位/桶 (slot=%s bucket=%s)" % (slot, bucket))
        _, _, slot2, bucket2 = c.get_info(5)
        check(slot == slot2 and bucket == bucket2, "同一键命中槽位稳定")

    # ---- LRU 淘汰顺序 ----
    with perf5.LRU(4) as c:
        for k, v in [(1, 10), (2, 20), (3, 30), (4, 40)]:
            c.put(k, v)
        check(c.get(1) == 10, "A 命中")
        c.put(5, 50)                     # 淘汰最久未用的 B(2)
        check(2 not in c, "最久未用的 B 被淘汰")
        check(all(k in c for k in (1, 3, 4, 5)), "其余条目仍在")
        c.put(3, 333)                    # C 变最近使用
        c.put(6, 60)                     # 淘汰 D(4)
        check(4 not in c, "更新 C 后淘汰 D")
        check(c.stats["evictions"] == 2, "淘汰计数 == 2")

    # ---- 堆开销只由缓存表构成 ----
    with perf5.LRU(32000) as c:
        c.put_many(array.array("i", range(32000)), array.array("i", range(32000)))
        heap0 = c.heap_bytes
        check(heap0 == c.table_bytes + c.aux_bytes,
              "堆 = 条目表 %dB + 桶 %dB" % (c.table_bytes, c.aux_bytes))
        check(c.aux_bytes <= c.table_bytes,
              "表外内存(桶) %dB <= 表本身 %dB" % (c.aux_bytes, c.table_bytes))
        c.get_many(array.array("i", range(10000)))
        check(c.heap_bytes == heap0, "取一万次后堆占用不涨")

    # ---- 整批封送计数 ----
    with perf5.LRU(1024) as c:
        perf5.reset_call_counter()
        c.put_many(array.array("i", range(1000)), array.array("i", range(1000)))
        check(perf5.FFI_CALLS == 1, "put_many 一批只进 C 一次（封送两次含返回）")
        perf5.reset_call_counter()
        c.get_many(array.array("i", range(1000)))
        check(perf5.FFI_CALLS == 1, "get_many 一批只进 C 一次（封送两次含返回）")

    # ---- 性能 ----
    t32 = best_get_ns(32, 10000)
    t32k = best_get_ns(32000, 10000)
    tmiss = best_get_ns(32000, 10000, miss=True)
    growth = t32k / t32
    print("latency: 32 条 %.2f ns/次；32000 条 %.2f ns/次；未命中 %.2f ns/次；规模比 %.2fx"
          % (t32, t32k, tmiss, growth))
    check(t32k <= 20.0, "装满 32000 条单次取 %.2f ns <= 20" % t32k)
    check(tmiss <= 20.0, "未命中单次取 %.2f ns <= 20" % tmiss)
    check(growth <= 2.5, "32 -> 32000 单次取 %.2fx（基本不变）" % growth)

    if FAILS:
        print("\nLRU_PY FAILED: %d 项失败" % len(FAILS))
        return 1
    print("\nLRU_PY PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
