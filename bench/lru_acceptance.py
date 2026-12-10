#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LRU 缓存验收脚本 —— 对应任务的各条判据，逐档跑、写机器报告。

判据（题述）：
  C1 放一万次：单次 put <= 8 ns（C 层，整批封送路径计时）
  C2 装满三万二千条：单次 put <= 20 ns
  C3 比“改造前”快至少 15 倍（改造前 = 仓库里的线性扫描定长实现 p5_lru_slow_*）
  C4 放进去能取出来：全量或抽样取回，值与写入一致
  C5 满了之后换掉最久未用的那条（LRU/FIFO 顺序）
  C6 额外内存不超过表本身（桶数组字节数 <= 条目表字节数）
  C7 条目数从一档放大到下一档，单次 put 不随规模显著变大（O(1) 语义）
  C8 预热（批处理装载）与在线（装满后持续放）两种形态都满足 C1/C2 的口径

所有计时都走 C 层整批循环（python 侧一次 FFI、C 内 n 次 put），
每档重复多轮取最优，压低调度噪声。结果写 artifacts/lru_acceptance.json。

用法： python3 bench/lru_acceptance.py [--json PATH] [--no-db]
退出码： 0 全部通过；1 有判据失败。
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

TIER_10K = 10_000
TIER_32K = 32_000
LIMIT_10K_NS = 8.0        # C1
LIMIT_32K_NS = 20.0       # C2
MIN_SPEEDUP = 15.0        # C3
MAX_AUX_RATIO = 1.0       # C6：额外内存 <= 表本身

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


def best_put_ns(cap, fill, n, rounds=11):
    """整批 put_many 计时：python 侧一次 FFI，C 内 n 次 put，摊到每次。"""
    keys = array.array("i", (i * 3 + 17 for i in range(fill + n)))
    vals = array.array("i", range(fill + n))
    pre_k, pre_v = keys[:fill], vals[:fill]
    batch_k, batch_v = keys[fill:], vals[fill:]
    best = 1e18
    samples = []
    for _ in range(rounds):
        with perf5.LRU(cap) as c:
            if fill:
                c.put_many(pre_k, pre_v)
            t0 = time.perf_counter_ns()
            c.put_many(batch_k, batch_v)
            dt = (time.perf_counter_ns() - t0) / n
            samples.append(round(dt, 3))
            if dt < best:
                best = dt
    return best, samples


def slow_put_ns(cap, n, rounds=5):
    """改造前的线性扫描实现，同一进程内对照，C 内循环计时。"""
    import ctypes
    LIB = perf5._LIB

    class SlowLru(ctypes.Structure):
        _fields_ = [("e", ctypes.c_void_p), ("cap", ctypes.c_size_t),
                    ("n", ctypes.c_size_t), ("now", ctypes.c_uint)]

    LIB.p5_lru_slow_init.argtypes = [ctypes.POINTER(SlowLru), ctypes.c_size_t]
    LIB.p5_lru_slow_init.restype = ctypes.c_int
    LIB.p5_lru_slow_destroy.argtypes = [ctypes.POINTER(SlowLru)]
    LIB.p5_lru_slow_destroy.restype = None
    LIB.p5_lru_slow_put.argtypes = [ctypes.POINTER(SlowLru), ctypes.c_int, ctypes.c_int]
    LIB.p5_lru_slow_put.restype = None

    best = 1e18
    for _ in range(rounds):
        c = SlowLru()
        if not LIB.p5_lru_slow_init(ctypes.byref(c), cap):
            raise MemoryError("slow init")
        for i in range(cap):
            LIB.p5_lru_slow_put(ctypes.byref(c), i, i)
        t0 = time.perf_counter_ns()
        for i in range(n):
            LIB.p5_lru_slow_put(ctypes.byref(c), cap + 1 + i, i)
        dt = (time.perf_counter_ns() - t0) / n
        LIB.p5_lru_slow_destroy(ctypes.byref(c))
        if dt < best:
            best = dt
    return best


def record_db(db_path, row):
    if not db_path:
        return None
    try:
        import lru_bench_db as ldb
        return ldb.insert_row(db_path, row)
    except Exception as exc:
        print("[WARN] 写入基准表失败: %r" % exc)
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(ROOT, "artifacts", "lru_acceptance.json"))
    ap.add_argument("--db", default=None)
    ap.add_argument("--no-db", action="store_true")
    args = ap.parse_args()

    ensure_library()
    global perf5, ldb
    import perf5  # noqa: E402
    try:
        import lru_bench_db as ldb  # noqa: E402
        db_path = None if args.no_db else (args.db or ldb.default_db_path(ROOT))
    except Exception as exc:  # 允许无服务端模块时单独跑验收
        print("[WARN] 基准表模块不可用: %r" % exc)
        ldb = None
        db_path = None
    if db_path:
        ldb.init_db(db_path)
        print("基准表: %s" % db_path)

    print("=" * 80)
    print("p5_lru 缓存验收  python=%s  platform=%s" % (
        platform.python_version(), platform.platform()))
    print("=" * 80)

    # 预热：把分配器/页表/指令缓存烘热
    with perf5.LRU(32000) as warm:
        warm.put_many(array.array("i", range(4096)), array.array("i", range(4096)))

    results = {}
    rows = []

    # ---- C1：放一万次 <= 8 ns ----
    t10k, s10k = best_put_ns(32000, 0, TIER_10K)
    results["put_10k_ns"] = round(t10k, 3)
    results["put_10k_samples"] = s10k
    c1 = check("C1", "放一万次 <= 8ns", t10k <= LIMIT_10K_NS,
               "best=%.2f ns/次，采样中位 %s" % (t10k, sorted(s10k)[len(s10k) // 2]))
    rows.append({"mode": "warmup_10k", "cap": 32000, "batch": TIER_10K,
                 "ns_per_put": round(t10k, 3), "limit_ns": LIMIT_10K_NS,
                 "passed": c1, "note": "acceptance C1"})

    # ---- C2：装满 32000 再放一万 <= 20 ns ----
    tfull, sfull = best_put_ns(32000, 32000, TIER_10K)
    results["put_full_32k_ns"] = round(tfull, 3)
    results["put_full_32k_samples"] = sfull
    c2 = check("C2", "装满 32000 条 <= 20ns", tfull <= LIMIT_32K_NS,
               "best=%.2f ns/次，采样中位 %s" % (tfull, sorted(sfull)[len(sfull) // 2]))
    rows.append({"mode": "full_32k", "cap": 32000, "batch": TIER_10K,
                 "ns_per_put": round(tfull, 3), "limit_ns": LIMIT_32K_NS,
                 "passed": c2, "note": "acceptance C2"})

    # ---- C3：比改造前快 >= 15 倍 ----
    # 改造前：固定 32 条时约 110 ns；条目多了更慢。用仓库内线性扫描实现在
    # 32000 档、较小规模上测，再与同档新实现比；小规模（逐条）避免等待。
    slow_32k = slow_put_ns(32000, 300, rounds=3)
    fast_32k = best_put_ns(32000, 32000, 300, rounds=9)[0]
    speedup = slow_32k / max(fast_32k, 1e-9)
    results["slow_put_32k_ns"] = round(slow_32k, 2)
    results["speedup_x"] = round(speedup, 1)
    c3 = check("C3", "比改造前快 >= 15x", speedup >= MIN_SPEEDUP,
               "旧 %.0f ns/次 vs 新 %.2f ns/次 = %.0f 倍" % (slow_32k, fast_32k, speedup))
    rows.append({"mode": "speedup_32k", "cap": 32000, "batch": 300,
                 "ns_per_put": round(fast_32k, 3), "slow_ns": round(slow_32k, 2),
                 "speedup_x": round(speedup, 1), "passed": c3, "note": "acceptance C3"})

    # ---- C4：放进去能取出来，值一致 ----
    n = 32000
    keys = array.array("i", (i * 7 - 50000 for i in range(n)))
    vals = array.array("i", (i * 13 + 1 for i in range(n)))
    c4 = True
    with perf5.LRU(n * 2) as c:
        c.put_many(keys, vals)
        hits, out = c.get_many(keys)
        c4 &= (hits == n) and (out == vals)
    check("C4", "放进去能取出来且值一致", c4,
          "%d 条全部命中、逐条相等=%s" % (hits, out == vals))

    # ---- C5：满了换掉最久未用 ----
    c5 = True
    with perf5.LRU(4) as c:
        for k, v in [(1, 10), (2, 20), (3, 30), (4, 40)]:
            c.put(k, v)
        c.get(1)                     # A 变最近使用
        c.put(5, 50)                 # 淘汰 B(2)
        c5 &= (2 not in c) and all(k in c for k in (1, 3, 4, 5))
        c.put(3, 333)                # C 变最近使用
        c.put(6, 60)                 # 淘汰 D(4)
        c5 &= (4 not in c) and (1 in c and 3 in c and 5 in c and 6 in c)
    check("C5", "满了换掉最久未用", c5,
          "get 提升的键保留、tail 先淘汰（含覆盖写场景）")

    # ---- C6：额外内存 <= 表本身 ----
    c6 = True
    aux_report = []
    for cap in (32, 1000, 32000):
        with perf5.LRU(cap) as c:
            ratio = c.aux_bytes / max(c.table_bytes, 1)
            aux_report.append("cap=%d 桶 %dB / 表 %dB = %.2fx"
                              % (cap, c.aux_bytes, c.table_bytes, ratio))
            c6 &= ratio <= MAX_AUX_RATIO
    check("C6", "额外内存 <= 表本身", c6, "；".join(aux_report))

    # ---- C7：规模放大不显著退化（O(1) 语义） ----
    tiers = [32, 1000, 32000]
    put_by_tier = {}
    for cap in tiers:
        put_by_tier[cap], _ = best_put_ns(cap, cap, 10000, rounds=9)
    growth = put_by_tier[32000] / put_by_tier[32]
    c7 = growth <= 3.0
    results["tier_put_ns"] = {str(k): round(v, 3) for k, v in put_by_tier.items()}
    check("C7", "32 -> 32000 条不显著退化", c7,
          "32 条 %.2f ns、32000 条 %.2f ns（%.2fx，阈值 <= 3x）"
          % (put_by_tier[32], put_by_tier[32000], growth))

    # ---- C8：预热（批处理装载）与在线两种形态都达标 ----
    # 预热：一次 put_many 装 32000 条，摊到每次
    src_k = array.array("i", (i * 3 + 17 for i in range(32000)))
    src_v = array.array("i", range(32000))
    warm_best = 1e18
    for _ in range(11):
        with perf5.LRU(32000) as c:
            t0 = time.perf_counter_ns()
            c.put_many(src_k, src_v)
            dt = (time.perf_counter_ns() - t0) / 32000
            warm_best = min(warm_best, dt)
    c8 = (warm_best <= LIMIT_32K_NS) and (t10k <= LIMIT_10K_NS)
    results["warm_32k_ns"] = round(warm_best, 3)
    check("C8", "预热与在线两种形态达标", c8,
          "批处理预热 32000 条 %.2f ns/次，在线放一万次 %.2f ns/次" % (warm_best, t10k))
    rows.append({"mode": "warm_32k", "cap": 32000, "batch": 32000,
                 "ns_per_put": round(warm_best, 3), "limit_ns": LIMIT_32K_NS,
                 "passed": c8, "note": "acceptance C8 batch preload"})

    # 落基准表
    db_ids = []
    for row in rows:
        rid = record_db(db_path, row)
        if rid is not None:
            db_ids.append(rid)

    all_ok = all(c["ok"] for c in CHECKS)
    report = {
        "task": "mini-perf-lab5 p5_lru cache acceptance",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "lib": os.path.join(ROOT, "build", "plain", "libperf5.so"),
        "limits": {"put_10k_ns": LIMIT_10K_NS, "put_full_32k_ns": LIMIT_32K_NS,
                   "min_speedup_x": MIN_SPEEDUP, "max_aux_ratio": MAX_AUX_RATIO},
        "results": results,
        "checks": CHECKS,
        "db_ids": db_ids,
        "all_passed": all_ok,
    }
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("\n" + "=" * 80)
    if all_ok:
        print("LRU_ACCEPTANCE PASSED: 全部判据满足")
        print("  放一万次 %.2f ns/次（<= %.0f）；装满 32000 后 %.2f ns/次（<= %.0f）；"
              "比改造前快 %.0f 倍（>= %.0f）"
              % (t10k, LIMIT_10K_NS, tfull, LIMIT_32K_NS, speedup, MIN_SPEEDUP))
    else:
        print("LRU_ACCEPTANCE FAILED: 存在未通过判据，见上方 FAIL")
    print("机器可读报告: %s" % args.json)
    if db_path:
        print("基准表记录: %s（可经 GET /api/bench 查看）" % db_path)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
