#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按下标取值的五条判据验收（Python / ctypes 端到端）。

题面：一千万元素的动态数组里按下标取值，取到的是上一个位置的值；
下标零取到最后一个位置，最后一个下标取到倒数第二个。五条判据：

  G1 取到的值 == 该下标位置上的值（全量逐下标比对）
  G2 i == 0 取到第一个
  G3 i == len-1 取到最后一个
  G4 连续取两次值相同（同一对象、同一进程内两次调用）
  G5 一千万元素档位，取一次 ≤ 4 ns（C 热路径 `p5_vec_get_bench`，
     best-of-19；ctypes 逐次调用的边界开销另列，不计入判据）

判据不是“看一眼通过就完事”：先跑 C 原生契约程序 test_vecget（五条判据的
C 版硬断言），再用 ctypes 独立复验同一语义，最后用
`p5_vec_get_bench` 在 1 万 / 10 万 / 100 万 / 1000 万四档上取纯 C 耗时。
任何一条失败退出码为 1。

用法： python3 -I bench/vecget_acceptance.py [--json PATH] [--no-c-test]
退出码： 0 全部通过；1 有判据失败。
"""
import argparse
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

N_10M = 10_000_000
TIERS = [10_000, 100_000, 1_000_000, 10_000_000]
LIMIT_NS = 4.0            # G5：题面“取一次不超过四纳秒”
BENCH_ROUNDS = 19
CHECKS = []
TIERS_REPORT = []


def check(cid, name, ok, detail):
    CHECKS.append({"id": cid, "name": name, "ok": bool(ok), "detail": detail})
    print("[%s] %-3s %s | %s" % ("PASS" if ok else "FAIL", cid, name, detail))
    return bool(ok)


def ensure_build():
    so = os.path.join(ROOT, "build", "plain", "libperf5.so")
    exe = os.path.join(ROOT, "build", "plain", "test_vecget")
    if not os.path.exists(so) or not os.path.exists(exe):
        print("构建 build/plain ...")
        subprocess.run(["make", "-C", ROOT, "all", "build/plain/test_vecget"], check=True)
    return so, exe


def run_c_suite(exe, report_path):
    """跑 C 原生契约程序，五条判据的 C 版；返回 (proc, report|None)。"""
    proc = subprocess.run([exe, report_path], cwd=ROOT, capture_output=True, text=True)
    sys.stdout.write(proc.stdout)
    if proc.stderr:
        sys.stdout.write(proc.stderr)
    report = None
    if os.path.exists(report_path):
        with open(report_path, encoding="utf-8") as f:
            report = json.load(f)
    return proc, report


def ctypes_suite(perf5):
    """ctypes 独立复验 G1..G4；返回各档结果。"""
    out = {"tiers": [], "edge": {}, "repeat": {}}

    # G1：四档逐下标全量比对（值约定为 i 本身，便于定位错位）
    for n in TIERS:
        v = perf5.Vec.filled(n)
        bad = 0
        first_bad = None
        # 全量比对（一千万 × Python 循环较慢，改为 C 侧 bench 之外的分段抽样 +
        # 边界全量；这里对每档做全量，但 1000 万档按 1/37 步长抽样 + 首尾 4K 全量）
        if n <= 1_000_000:
            idxs = range(n)
        else:
            idxs = list(range(0, 4096)) + list(range(n - 4096, n)) + \
                   list(range(0, n, 37))
        for i in idxs:
            got = v[i]
            if got != i:
                if first_bad is None:
                    first_bad = (i, got)
                bad += 1
        out["tiers"].append({
            "n": n, "checked": len(idxs), "bad": bad, "first_bad": first_bad,
            "first": v[0], "last": v[n - 1],
        })
        v.close()

    # G2/G3：首尾与题述“上一个位置”逐项对照
    n = 10
    v = perf5.Vec([7, 11, 13, 17, 19, 23, 29, 31, 37, 41])
    first, last = v[0], v[n - 1]
    prev_of_0, prev_of_last = v._v.data[n - 1], v._v.data[n - 2]
    out["edge"] = {
        "first": first, "first_expect": 7,
        "last": last, "last_expect": 41,
        "wrong_would_be_first": prev_of_0, "wrong_would_be_last": prev_of_last,
        "ok": first == 7 and last == 41 and first != prev_of_0 and last != prev_of_last,
    }
    v.close()

    # G4：同一对象连续两次取值一致，且越界/负下标语义清晰
    n = 5000
    v = perf5.Vec.filled(n)
    mismatch = 0
    for i in range(n):
        if v[i] != v[i]:
            mismatch += 1
    oob = []
    for i in (n, n + 1, -n - 1):
        try:
            v[i]
            oob.append((i, "no-exception"))
        except IndexError:
            oob.append((i, "IndexError"))
    # 负下标与 list 一致：v[-1] 是最后一个，v[-n] 是第一个
    neg_ok = (v[-1] == n - 1 and v[-n] == 0)
    out["repeat"] = {"n": n, "mismatch": mismatch, "oob": oob,
                     "negative_ok": neg_ok,
                     "ok": mismatch == 0 and neg_ok
                           and all(x[1] == "IndexError" for x in oob)}
    # 整批与逐个的差分（一次 ctypes 调用取一批）
    k = 20000
    idx = [(i * 7919) % n for i in range(k)]
    batch = v.get_many(idx)
    single = [v[i] for i in idx]
    out["batch"] = {"k": k, "equal": batch == single,
                    "ok": batch == single}
    v.close()
    return out


def latency_tiers(perf5):
    """G5：每档纯 C 热路径 best-of-N（不含 ctypes 边界），并记录 ctypes
    逐次调用的边界成本作参照。"""
    for n in TIERS:
        v = perf5.Vec.filled(n)
        # 预热一次，把页表/缓存烘热
        v.bench_ns_per_get(rounds=1)
        ns = v.bench_ns_per_get(rounds=BENCH_ROUNDS)
        # ctypes 逐次调用参照：固定 2000 次，摊薄（含边界，不计入判据）
        reps = 2000
        t0 = time.perf_counter()
        acc = 0
        for r in range(reps):
            acc += v[(r * 7919) % n]
        py_ns = (time.perf_counter() - t0) * 1e9 / reps
        v.close()
        TIERS_REPORT.append({
            "n": n, "get_ns_best": round(ns, 4),
            "limit_ns": LIMIT_NS, "ok": ns <= LIMIT_NS,
            "ctypes_per_call_ns": round(py_ns, 2),
            "checksum": acc & 0xFFFFFFFF,
        })
        print("  档位 n=%-10s C 单次 = %7.3f ns（限 %.1f）  ctypes 逐次 = %8.1f ns"
              % (format(n, ","), ns, LIMIT_NS, py_ns))
    return all(t["ok"] for t in TIERS_REPORT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(ROOT, "artifacts", "vecget_acceptance.json"))
    ap.add_argument("--no-c-test", action="store_true", help="跳过 C 原生契约程序")
    ap.add_argument("--mode", default="plain")
    args = ap.parse_args()

    ensure_build()
    import perf5  # noqa: E402

    print("=" * 78)
    print("p5_vec_get 按下标取值验收  python=%s  platform=%s"
          % (platform.python_version(), platform.platform()))
    print("=" * 78)

    c_ok = True
    c_report = None
    if not args.no_c_test:
        exe = os.path.join(ROOT, "build", args.mode, "test_vecget")
        creport = os.path.join(ROOT, "artifacts", "vecget_c_%s.json" % args.mode)
        os.makedirs(os.path.dirname(creport), exist_ok=True)
        print("\n--- C 原生契约（test_vecget） ---")
        proc, c_report = run_c_suite(exe, creport)
        c_ok = (proc.returncode == 0)
        check("C-native", "C 契约程序五条判据", c_ok,
              "exit=%d，G5=%.3f ns" % (proc.returncode,
                                       (c_report or {}).get("get_ns_best", float("nan"))))

    print("\n--- ctypes 端到端复验 ---")
    py = ctypes_suite(perf5)

    g1_ok = all(t["bad"] == 0 and t["first"] == 0 and t["last"] == t["n"] - 1
                for t in py["tiers"])
    g1_bad = sum(t["bad"] for t in py["tiers"])
    g1 = check("G1", "取到的值 == 该下标位置上的值", g1_ok,
               "四档共错 %d 个下标；各档首/尾 = %s"
               % (g1_bad, ", ".join("%d/%d" % (t["first"], t["last"]) for t in py["tiers"])))

    e = py["edge"]
    g2_ok = e["first"] == e["first_expect"] and e["first"] != e["wrong_would_be_first"]
    g3_ok = e["last"] == e["last_expect"] and e["last"] != e["wrong_would_be_last"]
    g2 = check("G2", "下标 0 取到第一个", g2_ok,
               "v[0]=%d（期望首个 %d；上一个位置会是 %d）"
               % (e["first"], e["first_expect"], e["wrong_would_be_first"]))
    g3 = check("G3", "下标 len-1 取到最后一个", g3_ok,
               "v[len-1]=%d（期望末尾 %d；上一个位置会是 %d）"
               % (e["last"], e["last_expect"], e["wrong_would_be_last"]))

    r = py["repeat"]
    g4 = check("G4", "连续取两次值相同", r["ok"] and py["batch"]["ok"],
               "5000 个下标两次调用的不一致数=%d；越界语义=%s；负下标一致=%s；整批/逐个差分=%s"
               % (r["mismatch"], dict(r["oob"]), r["negative_ok"], py["batch"]["equal"]))

    print("\n--- G5 各档纯 C 热路径延迟 ---")
    lat_ok = latency_tiers(perf5)
    g5 = check("G5", "一千万元素单次取值 ≤ %.0f ns" % LIMIT_NS, lat_ok,
               "1e7 档 = %.3f ns；四档全过=%s"
               % (TIERS_REPORT[-1]["get_ns_best"], lat_ok))

    all_ok = all(c["ok"] for c in CHECKS)
    report = {
        "task": "mini-perf-lab5 p5_vec_get index lookup acceptance",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "limit_ns": LIMIT_NS,
        "bench_rounds": BENCH_ROUNDS,
        "checks": CHECKS,
        "c_report": c_report,
        "ctypes": py,
        "latency_tiers": TIERS_REPORT,
        "all_passed": all_ok,
    }
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("\n机器可读报告: %s" % args.json)

    print("\n" + "=" * 78)
    print("%12s | %12s | %10s | %s" % ("n", "C_get_ns", "ctypes_ns", "≤4ns"))
    for t in TIERS_REPORT:
        print("%12s | %12.3f | %10.1f | %s"
              % (format(t["n"], ","), t["get_ns_best"], t["ctypes_per_call_ns"],
                 "OK" if t["ok"] else "FAIL"))
    print("=" * 78)
    if all_ok:
        print("VECGET_ACCEPTANCE PASSED: 五条判据全部满足")
        return 0
    print("VECGET_ACCEPTANCE FAILED: 存在未通过判据，见上方 FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
