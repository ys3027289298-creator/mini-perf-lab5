# -*- coding: utf-8 -*-
"""LRU 缓存的 Python/ctypes 侧判据验证（对应 tests/test_lru.c）。

覆盖：
  * 放进去能取出来，值一直一致
  * 装满之后淘汰最久未用的那条（LRU 顺序，含 get 提升的键）
  * 额外内存不超过表本身
  * 整批写入/读回一次封送（批量边界只过一次）
  * 放一万次、装满三万二千条时单次 put 的耗时判据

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


def best_put_ns(cap, fill, n, rounds=9):
    """重复多轮取最优，压低调度噪声。

    走整批 ``put_many``：一段连续 int 只过一次 ctypes 边界，
    计时区间里只有 C 层的 p5_lru_put，测的是题述“单次放”的耗时，
    不把每次调用 ~600ns 的 ctypes 封送算进去（那是 Python 侧调用成本）。
    """
    keys = array.array("i", (i * 3 + 17 for i in range(fill + n)))
    vals = array.array("i", range(fill + n))
    best = 1e18
    for _ in range(rounds):
        with perf5.LRU(cap) as c:
            if fill:
                c.put_many(keys[:fill], vals[:fill])
            batch = keys[fill:]
            bvals = vals[fill:]
            t0 = time.perf_counter()
            c.put_many(batch, bvals)
            dt = (time.perf_counter() - t0) / n * 1e9
            if dt < best:
                best = dt
    return best


def main():
    # ---- 放进去能取出来，值一直一致 ----
    with perf5.LRU(32000) as c:
        for i in range(32000):
            c.put(i, i * 3 + 7)
        check(len(c) == 32000, "放满 32000 条后 len == 32000")
        miss = sum(1 for i in range(32000) if c.get(i) != i * 3 + 7)
        check(miss == 0, "三万二千条全部取回且值一致（miss=%d）" % miss)
        check(c.get(-1) is None, "不存在的键返回 None")
        c.put(5, -123)
        check(c.peek(5) == -123, "覆盖写后取到新值")

    # ---- LRU 淘汰顺序 ----
    with perf5.LRU(4) as c:
        for k, v in [(1, 10), (2, 20), (3, 30), (4, 40)]:
            c.put(k, v)
        check(c.get(1) == 10, "A 命中")
        c.put(5, 50)                     # 淘汰最久未用的 B(2)
        check(2 not in c, "最久未用的 B 被淘汰")
        check(all(k in c for k in (1, 3, 4, 5)), "其余条目仍在")
        c.put(3, 333)                    # C 变成最近使用
        c.put(6, 60)                     # 淘汰 D(4)
        check(4 not in c, "更新 C 后淘汰 D")
        check(c.stats["evictions"] == 2, "淘汰计数 == 2")

    # 纯 FIFO（不 get）：预热后换掉最早放进去的
    with perf5.LRU(3) as c:
        for k in range(9):
            c.put(k, k * 10)
        check(all(k not in c for k in range(6)), "FIFO 预热淘汰最早六条")
        check(all(k in c for k in (6, 7, 8)), "最近三条仍在")
        check(c.get(8) == 80, "值一致")

    # ---- 额外内存不超过表本身 ----
    for cap in (1, 32, 1000, 32000):
        with perf5.LRU(cap) as c:
            check(c.aux_bytes <= c.table_bytes,
                  "cap=%d 额外内存 %dB <= 表 %dB（桶数 %d）"
                  % (cap, c.aux_bytes, c.table_bytes, c.buckets))

    # ---- 整批写入/读回 ----
    n = 100000
    keys = array.array("i", range(n))
    vals = array.array("i", (i * 5 for i in range(n)))
    with perf5.LRU(n) as c:
        pushed = c.put_many(keys, vals)
        check(pushed == n, "put_many 整批写入 %d 条" % n)
        hits, out = c.get_many(keys)
        check(hits == n, "get_many 整批命中 %d 条" % n)
        check(out == vals, "get_many 值与写入完全一致")

    # ---- 性能判据 ----
    warm = best_put_ns(32000, 0, 2000, rounds=2)
    t10k = best_put_ns(32000, 0, 10000)
    tfull = best_put_ns(32000, 32000, 10000)
    print("      C 层单次 put：空表放 1 万 %.2f ns；装满 32000 再放 1 万 %.2f ns"
          % (t10k, tfull))
    check(t10k <= 8.0, "空表放一万次 <= 8 ns/次（%.2f）" % t10k)
    check(tfull <= 20.0, "装满三万二千条 <= 20 ns/次（%.2f）" % tfull)

    if FAILS:
        print("\n%d 项失败" % len(FAILS))
        return 1
    print("\nLRU Python 绑定全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
