#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复前后对照：拒绝式环（题述病根）vs 覆盖式环（现在）。

legacy 一栏是按修复前 C 代码逐行等价模拟的纯 Python 环（满即 return 0，
head/tail 只增），只用于复现“推 100 万只成功 8 次、读出最初 8 条”的现场；
fixed 一栏走真实 ctypes 绑定。

用法：python3 -I bench/ring_baseline.py [--json PATH]
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))

CAP = 8
N = 1_000_000


class LegacyRejectRing(object):
    """修复前 p5_ring：tail-head>=cap 即拒绝，读出最初 cap 条。"""

    def __init__(self, cap):
        self.buf = [0] * cap
        self.cap = cap
        self.head = 0
        self.tail = 0

    def push(self, v):
        if self.tail - self.head >= self.cap:
            return 0
        self.buf[self.tail % self.cap] = v
        self.tail += 1
        return 1

    def pop(self):
        if self.head == self.tail:
            return None
        v = self.buf[self.head % self.cap]
        self.head += 1
        return v

    def len(self):
        return self.tail - self.head


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(ROOT, "artifacts",
                                                   "ring_baseline.json"))
    args = ap.parse_args()

    import perf5

    # legacy：复现病根
    t0 = time.perf_counter()
    r = LegacyRejectRing(CAP)
    ok = 0
    fail = 0
    first_fail = -1
    for i in range(N):
        if r.push(i):
            ok += 1
        else:
            fail += 1
            if first_fail < 0:
                first_fail = i
    legacy_ms = (time.perf_counter() - t0) * 1e3
    legacy_read = []
    while len(legacy_read) < CAP:
        v = r.pop()
        if v is None:
            break
        legacy_read.append(v)

    # fixed：真实 C 库
    t0 = time.perf_counter()
    fr = perf5.ring(CAP)
    fok = 0
    for i in range(N):
        fok += fr.push(i)
    fixed_ms = (time.perf_counter() - t0) * 1e3
    fixed_read = fr.snapshot()

    out = {
        "task": "p5_ring before/after baseline",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "cap": CAP,
        "n": N,
        "symptom_reproduced": ok == CAP and fail == N - CAP,
        "fixed_ok": fok == N and fixed_read == list(range(N - CAP, N)),
        "legacy": {
            "path": "legacy_reject_on_full（按修复前 C 逻辑等价模拟）",
            "cap": CAP, "n": N,
            "push_ok": ok, "push_failed": fail,
            "first_fail_index": first_fail,
            "len_after_push": r.len(),
            "read_back_is_first8": legacy_read == list(range(CAP)),
            "read_back_is_recent8": legacy_read == list(range(N - CAP, N)),
            "python_loop_ms": round(legacy_ms, 2),
            "read_back": legacy_read,
        },
        "fixed": {
            "path": "fixed_overwrite_oldest（ctypes -> p5_ring_push）",
            "cap": CAP, "n": N,
            "push_ok": fok, "push_failed": N - fok,
            "first_fail_index": -1,
            "len_after_push": fr.len,
            "read_back_is_first8": fixed_read == list(range(CAP)),
            "read_back_is_recent8": fixed_read == list(range(N - CAP, N)),
            "python_loop_ms": round(fixed_ms, 2),
            "read_back": fixed_read,
        },
        "note": "Python 计时含循环与 ctypes 封送；15 ns 门限以 tests/test_ring.c "
                "原生计时为准。",
    }
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("legacy : ok=%d fail=%d first_fail=%d read=%s"
          % (ok, fail, first_fail, legacy_read))
    print("fixed  : ok=%d fail=%d read=%s"
          % (fok, N - fok, fixed_read))
    print("symptom_reproduced=%s fixed_ok=%s -> %s"
          % (out["symptom_reproduced"], out["fixed_ok"], args.json))
    return 0 if out["symptom_reproduced"] and out["fixed_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
