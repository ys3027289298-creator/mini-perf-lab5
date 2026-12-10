#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LRU 慢/快对照：复现题述“条目 32 -> 32000 单次取慢约 40 倍”，再给新实现数值。

对照全在 C 层原生循环（bench/lru_bench.c），不含 ctypes 封送，所以数值就是
题述“取一条”的单次成本：
  * 旧路径 p5_lru_slow_*：容量可指定的线性扫描缓存（每次取扫全表直到命中）。
  * 新路径 p5_lru_*：哈希索引 + 双向链表，取/放/淘汰均摊 O(1)。

运行： python3 bench/lru_baseline.py [--json PATH]
"""
import argparse
import json
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(ROOT, "artifacts", "lru_baseline.json"))
    args = ap.parse_args()

    bench_bin = os.path.join(ROOT, "build", "plain", "lru_bench")
    if not os.path.exists(bench_bin):
        subprocess.run(["make", "-C", ROOT, "build/plain/lru_bench"], check=True)
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    tmp = args.json + ".tmp"
    subprocess.run([bench_bin, tmp], check=True)
    with open(tmp, encoding="utf-8") as f:
        report = json.load(f)
    os.replace(tmp, args.json)

    tiers = {t["cap"]: t for t in report["tiers"]}
    print("\n条目数   旧取(ns)   新取(ns)   取提速   旧放(ns)   新放(ns)   放提速")
    for cap in (32, 1000, 32000, 100000):
        t = tiers.get(cap)
        if not t:
            continue
        print("%6d  %9.2f  %9.3f  %7.1fx  %9.2f  %9.3f  %7.1fx"
              % (cap, t["slow_get_ns"], t["fast_get_ns"], t["get_speedup_x"],
                 t["slow_put_ns"], t["fast_put_ns"], t["put_speedup_x"]))
    if 32 in tiers and 32000 in tiers:
        degrade = tiers[32000]["slow_get_ns"] / max(tiers[32]["slow_get_ns"], 1e-9)
        print("\n题述复现：旧实现 32 -> 32000 条单次取慢 %.0f 倍；新实现 32 -> 32000 条"
              "单次取 %.2f -> %.2f ns（基本不变）。"
              % (degrade, tiers[32]["fast_get_ns"], tiers[32000]["fast_get_ns"]))
    print("\n对照结果已写: %s" % args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
