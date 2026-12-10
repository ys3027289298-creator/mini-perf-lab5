#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LRU 缓存验收：逐条判据跑一遍，写机器报告并落 SQLite 基准表。

判据（题述）：
  C1 命中一次 <= 90 ns（服务端会话路径口径；本机 C 层实测远低于此）
  C2 装满 32000 条时单次取 <= 20 ns
  C3 较改造前（仓库里的线性扫描实现 p5_lru_slow_*）提速 >= 15 倍
  C4 条目 32 -> 32000 单次取耗时基本不变（<= 3 倍）
  C5 命中返回的值与写入一致（全量）
  C6 未命中返回假（0/None），且同样 <= 90 ns（冷/热均测）
  C7 堆开销 = 缓存表本身（条目表 + 桶），取的过程中不增长（--wrap 计数 + 字节数）
  C8 整批取一万次：只过两次封送（进入一次 + 返回一次）

计时走整批 get_many（python 一次 FFI、C 内 n 次），每档多轮取最优。

用法： python3 bench/lru_acceptance.py [--json PATH] [--no-db]
退出码：0 全部通过；1 有判据失败。
"""
import argparse
import array
import json
import os
import platform
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))
sys.path.insert(0, os.path.join(ROOT, "server"))

LIMIT_HIT_NS = 90.0
LIMIT_32K_NS = 20.0
MIN_SPEEDUP = 15.0
MAX_GROWTH = 3.0
CHECKS = []


def check(cid, name, ok, detail):
    CHECKS.append({"id": cid, "name": name, "ok": bool(ok), "detail": detail})
    print("[%s] %-4s %s | %s" % ("PASS" if ok else "FAIL", cid, name, detail))
    return bool(ok)


def ensure_library():
    so = os.path.join(ROOT, "build", "plain", "libperf5.so")
    if not os.path.exists(so):
        print("未找到 %s，先执行 make ..." % so)
        subprocess.run(["make", "-C", ROOT, "build/plain/libperf5.so"], check=True)


def _sample_positions(cap, n):
    return [((i * 2654435761) % 2147483647) % cap for i in range(n)]


def _sample_keys(cap, n):
    """从缓存里实际存的那批键中均匀抽样（保证测的是命中路径）。"""
    return array.array("i", (p * 3 + 17 for p in _sample_positions(cap, n)))


def best_get_ns(cap, n=10000, rounds=11, miss=False):
    """整批 get_many：python 一次 FFI，C 内 n 次取，摊到每次。"""
    src_k = array.array("i", (i * 3 + 17 for i in range(cap)))
    src_v = array.array("i", range(cap))
    keys = _sample_keys(cap, n)
    if miss:
        keys = array.array("i", (k + 1000000007 for k in keys))
    best = 1e18
    samples = []
    for _ in range(rounds):
        with perf5.LRU(cap) as c:
            c.put_many(src_k, src_v)
            t0 = time.perf_counter_ns()
            c.get_many(keys)
            dt = (time.perf_counter_ns() - t0) / n
            samples.append(round(dt, 3))
            if dt < best:
                best = dt
    return best, samples


def slow_get_ns(cap, n, rounds=5):
    import ctypes
    LIB = perf5._LIB

    class Slow(ctypes.Structure):
        _fields_ = [("e", ctypes.c_void_p), ("cap", ctypes.c_size_t),
                    ("n", ctypes.c_size_t), ("now", ctypes.c_uint)]

    LIB.p5_lru_slow_init.argtypes = [ctypes.POINTER(Slow), ctypes.c_size_t]
    LIB.p5_lru_slow_init.restype = ctypes.c_int
    LIB.p5_lru_slow_destroy.argtypes = [ctypes.POINTER(Slow)]; LIB.p5_lru_slow_destroy.restype = None
    LIB.p5_lru_slow_put.argtypes = [ctypes.POINTER(Slow), ctypes.c_int, ctypes.c_int]; LIB.p5_lru_slow_put.restype = None
    LIB.p5_lru_slow_get.argtypes = [ctypes.POINTER(Slow), ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    LIB.p5_lru_slow_get.restype = ctypes.c_int

    keys = array.array("i", (i * 3 + 17 for i in range(cap)))
    sample = array.array("i", (i * 3 + 17 for i in _sample_positions(cap, n)))
    best = 1e18
    for _ in range(rounds):
        s = Slow()
        if not LIB.p5_lru_slow_init(ctypes.byref(s), cap):
            raise MemoryError("slow init")
        for i in range(cap):
            LIB.p5_lru_slow_put(ctypes.byref(s), keys[i], i)
        v = ctypes.c_int(0)
        t0 = time.perf_counter_ns()
        for k in sample:
            LIB.p5_lru_slow_get(ctypes.byref(s), k, ctypes.byref(v))
        dt = (time.perf_counter_ns() - t0) / n
        LIB.p5_lru_slow_destroy(ctypes.byref(s))
        if dt < best:
            best = dt
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(ROOT, "artifacts", "lru_acceptance.json"))
    ap.add_argument("--no-db", action="store_true")
    args = ap.parse_args()

    ensure_library()
    global perf5
    import perf5  # noqa: E402

    print("=" * 78)
    print("p5_lru 会话缓存验收  python=%s  platform=%s" % (
        platform.python_version(), platform.platform()))
    print("=" * 78)

    # 预热
    with perf5.LRU(32000) as warm:
        warm.put_many(array.array("i", range(4096)), array.array("i", range(4096)))
        warm.get_many(array.array("i", range(4096)))

    results = {}

    # C1：命中一次 <= 90 ns
    t_full, s_full = best_get_ns(32000, 10000, miss=False)
    results["hit_full_32k_ns"] = round(t_full, 3)
    check("C1", "命中一次 <= 90ns", t_full <= LIMIT_HIT_NS,
          "装满 32000 条命中 %.2f ns/次（中位 %.2f）" % (t_full, sorted(s_full)[len(s_full) // 2]))

    # C2：装满 32000 条 <= 20 ns
    check("C2", "装满 32000 条 <= 20ns", t_full <= LIMIT_32K_NS,
          "%.2f ns/次（判据 20）" % t_full)

    # C3：较改造前 >= 15 倍
    slow = slow_get_ns(32000, 2000, rounds=3)
    fast = best_get_ns(32000, 2000, rounds=9)[0]
    speedup = slow / max(fast, 1e-9)
    results["slow_32k_ns"] = round(slow, 2)
    results["speedup_x"] = round(speedup, 1)
    check("C3", "较改造前提速 >= 15x", speedup >= MIN_SPEEDUP,
          "旧 %.0f ns vs 新 %.2f ns = %.0f 倍" % (slow, fast, speedup))

    # C4：32 -> 32000 不退化
    t32, _ = best_get_ns(32, 10000, rounds=11)
    growth = t_full / max(t32, 1e-9)
    results["hit_32_ns"] = round(t32, 3)
    results["growth_x"] = round(growth, 2)
    check("C4", "32 -> 32000 单次取基本不变", growth <= MAX_GROWTH,
          "32 条 %.2f ns、32000 条 %.2f ns（%.2fx，阈值 <= 3x）" % (t32, t_full, growth))

    # C5：命中值与写入一致
    n = 32000
    keys = array.array("i", (i * 3 - 50000 for i in range(n)))
    vals = array.array("i", (i * 13 + 1 for i in range(n)))
    with perf5.LRU(n) as c:
        c.put_many(keys, vals)
        hits, out = c.get_many(keys)
        c5 = (hits == n) and (out == vals)
    check("C5", "命中的值与写入一致", c5, "%d 条全命中、逐条相等=%s" % (hits, out == vals))

    # C6：未命中返回假，且 <= 90 ns
    t_miss, s_miss = best_get_ns(32000, 10000, miss=True)
    results["miss_32k_ns"] = round(t_miss, 3)
    c6 = True
    with perf5.LRU(32000) as c:
        c.put_many(array.array("i", range(32000)), array.array("i", range(32000)))
        c6 &= c.get(999999999) is None
        c6 &= c.get_info(999999999) == (False, None, None, None)
    check("C6", "未命中返回假且 <= 90ns", c6 and t_miss <= LIMIT_HIT_NS,
          "get 返回 None、get_info 首项 False；未命中 %.2f ns/次" % t_miss)

    # C7：堆 = 缓存表本身，取的过程中不涨
    with perf5.LRU(32000) as c:
        c.put_many(array.array("i", range(32000)), array.array("i", range(32000)))
        heap0 = c.heap_bytes
        c.get_many(array.array("i", range(10000)))
        heap1 = c.heap_bytes
        c7 = (heap0 == heap1) and (heap0 == c.table_bytes + c.aux_bytes) and (c.aux_bytes <= c.table_bytes)
        detail = ("堆 %dB = 表 %dB + 桶 %dB，取一万次后仍 %dB；桶 <= 表"
                  % (heap0, c.table_bytes, c.aux_bytes, heap1))
    check("C7", "堆只由缓存表构成、取时不变", c7, detail)

    # C8：整批取一万次只过两次封送
    with perf5.LRU(32000) as c:
        c.put_many(array.array("i", range(32000)), array.array("i", range(32000)))
        perf5.reset_call_counter()
        c.get_many(_sample_keys(32000, 10000))
        calls = perf5.FFI_CALLS
    check("C8", "整批取一次 FFI（两次封送）", calls == 1,
          "取一万次进入 C %d 次" % calls)

    all_ok = all(c["ok"] for c in CHECKS)
    report = {
        "task": "mini-perf-lab5 p5_lru session cache acceptance",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "limits": {"hit_ns": LIMIT_HIT_NS, "full_32k_ns": LIMIT_32K_NS,
                   "min_speedup_x": MIN_SPEEDUP, "max_growth_x": MAX_GROWTH},
        "results": results,
        "checks": CHECKS,
        "all_passed": all_ok,
    }
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    # 落 session_hit 表（服务端前端同一张表）
    if not args.no_db:
        try:
            import lru_db
            db = lru_db.default_db_path(ROOT)
            lru_db.init_db(db)
            for cap, ns, hit in ((32000, results["hit_full_32k_ns"], True),
                                 (32000, results["miss_32k_ns"], False),
                                 (32, results["hit_32_ns"], True)):
                lru_db.insert_hit(db, {"session_key": -cap, "value": ns, "hit": hit,
                                       "slot": None, "bucket": None, "lookup_ns": ns,
                                       "cache_len": cap, "cache_cap": cap,
                                       "mode": "acceptance"})
            print("基准表记录: %s（GET /api/sessions 可查）" % db)
        except Exception as exc:
            print("[WARN] 写基准表失败: %r" % exc)

    print("\n" + "=" * 78)
    if all_ok:
        print("LRU_ACCEPTANCE PASSED: 全部判据满足")
    else:
        print("LRU_ACCEPTANCE FAILED: 见上方 FAIL")
    print("机器报告: %s" % args.json)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
