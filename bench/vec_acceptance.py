#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""动态数组（p5_vec）验收脚本 —— 对应任务的八条判据。

逐档规模：1 万 / 10 万 / 100 万 / 1000 万。
每一档都走与线上一致的 ctypes 整批路径：

    src = array('i', range(n))      # Python 侧打包成连续 C int（不是逐元素封送）
    v.push_many(src)                # 第 1 次批量封送：整批进 C
    dst = v.to_array()              # 第 2 次批量封送：整批出 Python
    assert dst == src               # 逐元素顺序与内容全量比对（C 层 array 比较）

判据映射：
  C1 十万个元素整批只过两次封送（所有档位同一架构，计数 == 2）
  C2 推 10 万个 <= 10 ms
  C3 推 1000 万个 <= 2 s
  C4 扩容次数 <= 30（整批路径与逐条几何路径都查）
  C5 扩容期间不丢元素（分批追加触发多次扩容后全量比对）
  C6 推完之后每个元素按顺序都在（array 全量相等）
  C7 堆占用 <= 输入的两倍（cap*sizeof(int) <= 2*n*sizeof(int)）
  C8 一万到一千万逐档放大都满足 C1/C2/C3 的同比例时限

结果同时写入 SQLite 基准表 server/data/vec_bench.db（vec_bench），
并把机器可读报告写到 artifacts/vec_acceptance.json。

用法： python3 bench/vec_acceptance.py [--db PATH] [--no-db] [--json PATH]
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

TIERS = [10_000, 100_000, 1_000_000, 10_000_000]
N_100K = 100_000
N_10M = 10_000_000
LIMIT_100K_MS = 10.0      # C2：10 万 <= 10 ms
LIMIT_10M_MS = 2000.0     # C3：1000 万 <= 2 s
MAX_GROWS = 30            # C4
MAX_HEAP_RATIO = 2.0      # C7
# C8：按 10 万/10ms 的单位预算线性放大（10 万档就是 C2 原值）
def scaled_limit_ms(n):
    return LIMIT_100K_MS * n / N_100K

CHECKS = []
TIER_REPORTS = []


def check(cid, name, ok, detail):
    CHECKS.append({"id": cid, "name": name, "ok": bool(ok), "detail": detail})
    print("[%s] %s %s | %s" % ("PASS" if ok else "FAIL", cid, name, detail))
    return bool(ok)


def ensure_library():
    so = os.path.join(ROOT, "build", "plain", "libperf5.so")
    if not os.path.exists(so):
        print("未找到 %s，先执行 make ..." % so)
        subprocess.run(["make", "-C", ROOT, "build/plain/libperf5.so"], check=True)


def fresh_source(n):
    return array.array("i", range(n))


def time_batch_best(n, src, repeats):
    """同一源缓冲反复整批推入全新数组，取最优耗时（ms）。"""
    samples = []
    best = None
    for _ in range(repeats):
        v = perf5.VecArray()
        t0 = time.perf_counter()
        v.push_many(src)
        dt = (time.perf_counter() - t0) * 1e3
        v.close()
        samples.append(round(dt, 4))
        best = dt if best is None else min(best, dt)
    return best, samples


def verified_batch(n, src):
    """标准验收流程：整批进 -> 整批出 -> 全量顺序比对。"""
    v = perf5.VecArray()
    t0 = time.perf_counter()
    pushed = v.push_many(src)
    push_ms = (time.perf_counter() - t0) * 1e3

    t0 = time.perf_counter()
    dst = v.to_array()
    out_ms = (time.perf_counter() - t0) * 1e3

    t0 = time.perf_counter()
    order_ok = (dst == src)
    compare_ms = (time.perf_counter() - t0) * 1e3
    return v, {
        "pushed": pushed, "push_ms": push_ms, "out_ms": out_ms,
        "compare_ms": compare_ms, "order_ok": order_ok,
        "crossings": v.marshal_crossings,
    }


def per_element_path(n, src):
    """逐条 push 的几何扩容路径（对照 C4/C5/C6 在逐条语义下也成立）。"""
    v = perf5.VecArray()
    t0 = time.perf_counter()
    for i in range(n):
        v.push(i)
    push_ms = (time.perf_counter() - t0) * 1e3
    dst = v.to_array()
    order_ok = (dst == src)
    report = {"grows": v.grows, "cap": v.cap, "len": v.len,
              "push_ms": push_ms, "order_ok": order_ok,
              "crossings": n + 1}  # n 次逐条封送 + 1 次整批读出
    v.close()
    return report


def chunked_growth_check(n):
    """把 10 万块按 10 个 1 万的分块依次整批推入，制造多次扩容后全量校验。"""
    src = fresh_source(n)
    chunk = n // 10
    v = perf5.VecArray()
    grows_before = v.grows
    for k in range(10):
        part = src[k * chunk:(k + 1) * chunk]
        v.push_many(part)
    dst = v.to_array()
    order_ok = (dst == src)
    report = {"grows": v.grows - grows_before, "cap": v.cap, "len": v.len,
              "order_ok": order_ok, "crossings": v.marshal_crossings}
    v.close()
    return report


def record_db(db_path, row):
    if not db_path:
        return None
    try:
        import vec_bench_db as vdb
        return vdb.insert_row(db_path, row)
    except Exception as exc:  # 落库失败不应让验收本身失真
        print("[WARN] 写入基准表失败: %r" % exc)
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None, help="SQLite 基准表路径（默认 server/data/vec_bench.db）")
    ap.add_argument("--no-db", action="store_true", help="不写基准表")
    ap.add_argument("--json", default=os.path.join(ROOT, "artifacts", "vec_acceptance.json"))
    args = ap.parse_args()

    ensure_library()
    global perf5, vdb
    import perf5  # noqa: E402  （ensure_library 后再导入）
    import vec_bench_db as vdb  # noqa: E402

    db_path = None if args.no_db else (args.db or vdb.default_db_path(ROOT))
    if db_path:
        vdb.init_db(db_path)
        print("基准表: %s" % db_path)

    print("=" * 78)
    print("p5_vec 动态数组验收  python=%s  platform=%s" % (
        platform.python_version(), platform.platform()))
    print("档位: %s" % " / ".join(format(n, ",") for n in TIERS))
    print("=" * 78)

    # 全局预热：把 ctypes/分配器/绑定的冷启动成本排除在计时之外
    warm = perf5.VecArray()
    warm.push_many(fresh_source(1024))
    warm.to_array()
    warm.close()

    c1 = c2 = c3 = c4 = c5 = c6 = c7 = c8 = True

    for n in TIERS:
        print("\n--- 档位 n = %s ---" % format(n, ","))
        src = fresh_source(n)
        repeats = 5 if n <= N_100K else (3 if n <= 1_000_000 else 2)
        best_ms, samples = time_batch_best(n, src, repeats)

        v, rep = verified_batch(n, src)
        ratio = v.heap_bytes / float(n * 4)
        limit_ms = scaled_limit_ms(n)

        pe = per_element_path(n, src)

        tier = {
            "n": n,
            "batch_push_best_ms": round(best_ms, 4),
            "batch_push_samples_ms": samples,
            "batch_push_verified_ms": round(rep["push_ms"], 4),
            "batch_out_ms": round(rep["out_ms"], 4),
            "batch_compare_ms": round(rep["compare_ms"], 4),
            "scaled_limit_ms": round(limit_ms, 4),
            "batch_grows": v.grows,
            "batch_cap": v.cap,
            "heap_bytes": v.heap_bytes,
            "input_bytes": n * 4,
            "heap_ratio": round(ratio, 4),
            "marshal_crossings": rep["crossings"],
            "batch_order_ok": rep["order_ok"],
            "per_element": pe,
        }
        TIER_REPORTS.append(tier)

        print("  batch push best=%.4f ms (samples=%s)  同比例时限=%.2f ms"
              % (best_ms, samples, limit_ms))
        print("  verified push=%.4f ms out=%.4f ms compare=%.4f ms"
              % (rep["push_ms"], rep["out_ms"], rep["compare_ms"]))
        print("  batch: len=%d cap=%d grows=%d crossings=%d heap=%.2fx input"
              % (v.len, v.cap, v.grows, rep["crossings"], ratio))
        print("  per-element 路径: push=%.2f ms grows=%d cap=%d order=%s"
              % (pe["push_ms"], pe["grows"], pe["cap"], pe["order_ok"]))

        # C1：整批只过两次封送（每一档架构都一样；10 万档是题目点名档）
        ok_c1 = (rep["crossings"] == 2)
        c1 &= check("C1", "整批两次封送 n=%d" % n, ok_c1,
                    "批量边界调用=%d（push_batch 1 次 + copy_out 1 次）" % rep["crossings"])

        # C2 / C3：绝对时限（只在点名档位判定，其余档位走 C8 比例时限）
        if n == N_100K:
            ok_c2 = best_ms <= LIMIT_100K_MS
            c2 &= check("C2", "推 10 万 <= 10ms", ok_c2,
                       "best=%.4f ms / 限 %.1f ms（余量 %.1fx）"
                       % (best_ms, LIMIT_100K_MS, LIMIT_100K_MS / max(best_ms, 1e-9)))
        if n == N_10M:
            ok_c3 = best_ms <= LIMIT_10M_MS
            c3 &= check("C3", "推 1000 万 <= 2s", ok_c3,
                       "best=%.2f ms / 限 %.0f ms（余量 %.1fx）"
                       % (best_ms, LIMIT_10M_MS, LIMIT_10M_MS / max(best_ms, 1e-9)))

        # C4：扩容次数 <= 30（整批 + 逐条两条路径）
        ok_c4 = (v.grows <= MAX_GROWS) and (pe["grows"] <= MAX_GROWS)
        c4 &= check("C4", "扩容次数 <= %d n=%d" % (MAX_GROWS, n), ok_c4,
                    "整批 grows=%d；逐条 grows=%d（1000 万逐条最多 25 次）"
                    % (v.grows, pe["grows"]))

        # C6：顺序完整（整批路径全量比对）
        c6 &= check("C6", "元素按顺序全在 n=%d" % n, rep["order_ok"],
                    "array 全量相等 dst==src：%s" % rep["order_ok"])

        # C7：堆占用 <= 输入两倍
        ok_c7 = ratio <= MAX_HEAP_RATIO + 1e-9
        c7 &= check("C7", "堆占用 <= 2x 输入 n=%d" % n, ok_c7,
                    "cap*4=%d B / n*4=%d B = %.3fx" % (v.heap_bytes, n * 4, ratio))

        # C8：逐档满足 C1 + 同比例时限（并要求该档顺序正确）
        ok_c8 = ok_c1 and rep["order_ok"] and best_ms <= limit_ms
        c8 &= check("C8", "逐档放大达标 n=%d" % n, ok_c8,
                    "crossings=2 order=%s best=%.4f ms <= 比例限 %.2f ms"
                    % (rep["order_ok"], best_ms, limit_ms))

        # 落基准表：整批快路径一行 + 逐条几何路径一行
        rid1 = record_db(db_path, {
            "mode": "batch_fast", "batch_size": n, "pushed": rep["pushed"],
            "len": v.len, "cap": v.cap, "grows": v.grows,
            "marshal_crossings": rep["crossings"],
            "push_ms": round(rep["push_ms"], 4), "verify_ms": round(rep["out_ms"] + rep["compare_ms"], 4),
            "elapsed_ms": round(rep["push_ms"] + rep["out_ms"] + rep["compare_ms"], 4),
            "order_ok": rep["order_ok"], "heap_bytes": v.heap_bytes,
            "input_bytes": n * 4, "heap_ratio": round(ratio, 4),
            "note": "acceptance tier best=%.4fms" % best_ms,
        })
        rid2 = record_db(db_path, {
            "mode": "push_fast", "batch_size": n, "pushed": n,
            "len": pe["len"], "cap": pe["cap"], "grows": pe["grows"],
            "marshal_crossings": pe["crossings"],
            "push_ms": round(pe["push_ms"], 4), "verify_ms": 0.0,
            "elapsed_ms": round(pe["push_ms"], 4),
            "order_ok": pe["order_ok"], "heap_bytes": pe["cap"] * 4,
            "input_bytes": n * 4, "heap_ratio": round(pe["cap"] / n, 4),
            "note": "per-element geometric path",
        })
        tier["db_ids"] = [rid1, rid2]
        v.close()

    # C5：专项——分块追加制造多次扩容，扩容期间不丢元素、不乱序
    print("\n--- C5 专项：10 个 1 万分块追加（多次扩容搬迁） ---")
    chunk = chunked_growth_check(N_100K)
    c5 = check("C5", "扩容期间不丢元素（分块追加 n=%d）" % N_100K,
               chunk["order_ok"] and chunk["grows"] <= MAX_GROWS,
               "grows=%d cap=%d crossings=%d order=%s"
               % (chunk["grows"], chunk["cap"], chunk["crossings"], chunk["order_ok"]))
    record_db(db_path, {
        "mode": "chunked_batch", "batch_size": N_100K, "pushed": N_100K,
        "len": chunk["len"], "cap": chunk["cap"], "grows": chunk["grows"],
        "marshal_crossings": chunk["crossings"], "order_ok": chunk["order_ok"],
        "heap_bytes": chunk["cap"] * 4, "input_bytes": N_100K * 4,
        "heap_ratio": round(chunk["cap"] / N_100K, 4),
        "note": "10x10000 chunks across growths",
    })

    # C2/C3 汇总再判定一次（使用官方 verified 与 best 双口径）
    t100k = next(t for t in TIER_REPORTS if t["n"] == N_100K)
    t10m = next(t for t in TIER_REPORTS if t["n"] == N_10M)
    c2 = check("C2", "汇总：10 万整批 <= 10ms", t100k["batch_push_best_ms"] <= LIMIT_100K_MS,
               "best=%.4f ms verified=%.4f ms" % (t100k["batch_push_best_ms"], t100k["batch_push_verified_ms"]))
    c3 = check("C3", "汇总：1000 万整批 <= 2s", t10m["batch_push_best_ms"] <= LIMIT_10M_MS,
               "best=%.2f ms verified=%.2f ms" % (t10m["batch_push_best_ms"], t10m["batch_push_verified_ms"]))

    all_ok = all(c["ok"] for c in CHECKS)
    report = {
        "task": "mini-perf-lab5 p5_vec dynamic array acceptance",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "lib": os.path.join(ROOT, "build", "plain", "libperf5.so"),
        "limits": {"n_100k_ms": LIMIT_100K_MS, "n_10m_ms": LIMIT_10M_MS,
                   "max_grows": MAX_GROWS, "max_heap_ratio": MAX_HEAP_RATIO},
        "checks": CHECKS,
        "tiers": TIER_REPORTS,
        "chunked_100k": chunk,
        "all_passed": all_ok,
    }
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("\n机器可读报告: %s" % args.json)
    if db_path:
        print("基准表记录: %s（可经 GET /api/bench 查看）" % db_path)

    print("\n" + "=" * 78)
    print("档位汇总：")
    print("%10s | %12s | %10s | %6s | %6s | %7s | %9s | %s" % (
        "n", "push_best_ms", "比例限ms", "批grows", "逐条g", "堆比x", "封送", "顺序"))
    for t in TIER_REPORTS:
        print("%10d | %12.4f | %10.2f | %6d | %6d | %7.3f | %9d | %s" % (
            t["n"], t["batch_push_best_ms"], t["scaled_limit_ms"],
            t["batch_grows"], t["per_element"]["grows"], t["heap_ratio"],
            t["marshal_crossings"], "OK" if t["batch_order_ok"] else "BAD"))
    print("=" * 78)
    if all_ok:
        print("VEC_ACCEPTANCE PASSED: 八条判据全部满足")
        return 0
    print("VEC_ACCEPTANCE FAILED: 存在未通过判据，见上方 FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
