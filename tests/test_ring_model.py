#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""随机差分测试：p5_ring（走 ctypes）对 Python list 参考模型。

每步随机 push/pop，容量 1..1000 多档，逐步核对：
  - push 恒成功（覆盖式语义下不存在拒绝）；
  - pop 的返回值与参考模型一致（空环为 None）；
  - p5_ring_len == 参考模型长度；
  - peek(back) 与参考模型尾部一致，越界返回 None；
结束时 snapshot 顺序一致、clear 返回长度并清空。

用法：python3 -I tests/test_ring_model.py [--steps N]
退出码：0 通过；1 失败。
"""
import argparse
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))

CAPS = [1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 64, 1000]


def run(perf5, cap, steps, rng):
    r = perf5.ring(cap)
    ref = []
    for step in range(steps):
        if rng.random() < 0.62:
            v = rng.randint(-2**31, 2**31 - 1)
            if r.push(v) != 1:
                raise AssertionError("cap=%d step=%d push 返回失败" % (cap, step))
            ref.append(v)
            if len(ref) > cap:
                ref.pop(0)
        else:
            got = r.pop()
            want = ref.pop(0) if ref else None
            if got != want:
                raise AssertionError("cap=%d step=%d pop 得 %r 期望 %r"
                                     % (cap, step, got, want))
        if r.len != len(ref):
            raise AssertionError("cap=%d step=%d len=%d 期望 %d"
                                 % (cap, step, r.len, len(ref)))
        if step % 97 == 0 and ref:
            for back in range(min(len(ref), 5)):
                if r.peek(back) != ref[-1 - back]:
                    raise AssertionError("cap=%d step=%d peek(%d) 不符"
                                         % (cap, step, back))
            if r.peek(len(ref)) is not None:
                raise AssertionError("cap=%d step=%d peek 越界应失败"
                                     % (cap, step))
    if r.snapshot() != ref:
        raise AssertionError("cap=%d 结束时窗口不符" % cap)
    if r.clear() != len(ref) or r.len != 0:
        raise AssertionError("cap=%d clear 不符" % cap)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=200000)
    ap.add_argument("--seed", type=int, default=1234)
    args = ap.parse_args()
    import perf5
    rng = random.Random(args.seed)
    for cap in CAPS:
        run(perf5, cap, args.steps, rng)
        print("cap %-4d OK over %d random ops" % (cap, args.steps))
    print("randomized differential: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
