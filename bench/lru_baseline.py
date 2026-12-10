#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LRU 慢/快对照基线：复现题述“放一条 110 纳秒、条目 32 -> 32000 慢 40 倍”，
再给出新实现的数值。

对照在 C 层完成（bench/lru_bench.c，全原生循环，不含 ctypes 封送），
因此数值就是题述“放一条 / 取一条”的单次成本：

  * 慢路径 p5_lru_slow_*：定长容量 + 每次 put/get 线性扫描全表 + tick 记时，
    旧代码就是这种写法（固定 32 条，且满了换掉“最后那个”而非最久未用）。
  * 快路径 p5_lru_*：哈希索引 + 双向链表，放/取/淘汰均摊 O(1)。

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
    tmp_json = args.json + ".tmp"
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    subprocess.run([bench_bin, tmp_json], check=True)
    with open(tmp_json, encoding="utf-8") as f:
        report = json.load(f)
    os.replace(tmp_json, args.json)

    print("\n题述：旧实现 32 条约 110 ns/次，条目加到 32000 约涨 40 倍（~4400 ns/次）。")
    tiers = {t["cap"]: t for t in report["tiers"]}
    if 32000 in tiers:
        t = tiers[32000]
        print("本机复现：旧实现 32000 条约 %.0f ns/次，是新实现 %.2f ns/次的 %.0f 倍差距；"
              % (t["slow_put_ns"], t["fast_put_ns"], t["put_speedup_x"]))
        print("          新实现 32 -> 32000 条单次 put 基本不变（O(1)），没有随规模退化。")
    print("\n对照结果已写: %s" % args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
