# -*- coding: utf-8 -*-
"""
lookup_acceptance.py —— p5idx 服务路径端到端验收（ctypes）。

模拟题面链路：键从数据库读入连续缓冲 -> 构建排序索引 -> 请求进来逐条查
-> 命中回前端。正确性以 Python set 为独立 oracle；耗时同时给两个口径：
  1) 逐次 ctypes 调用的端到端 ns/次（含封送，是“服务每次请求”的真实上界）；
  2) C 层批量热路径 ns/次（索引算法本身的成本，对应题面 100ns/800ns 门限，
     硬门限由 tests/test_lookup.c 在 -O2 下强制）。

输出 artifacts/lookup_py_evidence.json；任何正确性不符以退出码 1 失败。
用法：python3 -I bench/lookup_acceptance.py（需先 make 构建 libperf5.so）。
"""
import json
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
import perf5  # noqa: E402

ART = os.path.join(ROOT, "artifacts")
os.makedirs(ART, exist_ok=True)


def gen_keys(n, seed, mode):
    rnd = random.Random(seed)
    if mode == "grid":
        # 稀疏等差：模拟数据库整型主键
        return [i * 1_000_003 - 5_000_000_000 for i in range(n)]
    if mode == "multi64":
        return [i * 64 for i in range(n)]
    # 随机 64 位（含负数），模拟 BIGINT 主键
    return [rnd.getrandbits(63) - (1 << 62) for _ in range(n)]


def run_scale(n, seed, mode):
    keys = gen_keys(n, seed, mode)
    oracle = set(keys)

    t_build0 = time.perf_counter()
    idx = perf5.LookupIndex(keys)
    build_s = time.perf_counter() - t_build0

    rnd = random.Random(seed + 1)
    nq = min(n, 100000)
    queries = []
    labels = []  # 1=应命中 0=应缺失
    for i in range(nq):
        if i % 2 == 0:
            queries.append(keys[rnd.randrange(n)])
            labels.append(1)
        else:
            queries.append(rnd.randrange(-(1 << 63), 1 << 63))
            labels.append(0)

    # 逐请求路径：一次一个 ctypes 调用（服务真实形态）
    bad = 0
    t0 = time.perf_counter()
    for q, want in zip(queries, labels):
        got = 1 if q in idx else 0
        if got != want and got != (1 if q in oracle else 0):
            bad += 1
    per_call_ns = (time.perf_counter() - t0) / nq * 1e9

    # 全量插入键逐一再验一遍（C 绑定）
    miss_inserted = 0
    for k in keys:
        if k not in idx:
            miss_inserted += 1

    # C 热路径计时（多轮最优由 C 侧统计；这里取 11 轮平均口径）
    c_ns = idx.bench_ns_per_op(queries, rounds=11)

    result = {
        "n": n,
        "mode": mode,
        "build_seconds": round(build_s, 6),
        "queries": nq,
        "per_call_ctypes_ns": round(per_call_ns, 2),
        "c_hotpath_ns": round(c_ns, 2),
        "wrong_vs_oracle": bad,
        "inserted_missing": miss_inserted,
        "pass": bad == 0 and miss_inserted == 0,
    }
    print(f"  n={n:6d} mode={mode:8s} build={build_s*1e3:8.2f}ms  "
          f"逐次ctypes={per_call_ns:8.1f} ns/次  C热路径={c_ns:6.1f} ns/次  "
          f"错误={bad} 插漏={miss_inserted}  {'PASS' if result['pass'] else 'FAIL'}")
    return result


def main():
    print("p5idx 服务路径 ctypes 端到端验收")
    results = []
    for n, mode in ((10000, "grid"), (10000, "multi64"), (100000, "random64")):
        results.append(run_scale(n, seed=20261211 + n, mode=mode))

    # 键值服务路径：查到的结果与插入一致
    kv_keys = [100, 200, 300, 400]
    kv_vals = [1001, 2002, 3003, 4004]
    kv = perf5.LookupIndex(kv_keys, kv_vals)
    kv_ok = all(kv.get(k) == v for k, v in zip(kv_keys, kv_vals)) and kv.get(999) is None
    print(f"  键值一致性路径: {'PASS' if kv_ok else 'FAIL'}")

    overall = all(r["pass"] for r in results) and kv_ok
    evidence = {"overall_pass": overall, "scales": results, "kv_consistency": kv_ok,
                "note": "100ns/800ns 硬门限见 tests/test_lookup.c 的 JSON 证据；"
                        "per_call_ctypes 含每次 ctypes 封送，不等于索引算法耗时。"}
    out = os.path.join(ART, "lookup_py_evidence.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(evidence, f, ensure_ascii=False, indent=2)
    print(f"证据写入 {out}")
    print("PY ACCEPTANCE:", "PASS" if overall else "FAIL")
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
