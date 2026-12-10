# -*- coding: utf-8 -*-
"""p5_deque ctypes 绑定冒烟测试（秒级，不含全量验收，全量见 make accept）。

覆盖：
  * 整批 / 逐条出队内容与推入顺序一致（FIFO）
  * 弹空后返回失败：pop_batch 返回 []、pop 返回 None
  * 整批路径每批只过一次 FFI，逐条路径每次一次
  * 环形回绕后顺序仍正确
  * 容量放大不改变行为
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
import perf5  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("ok  " if cond else "FAIL") + " " + msg)
    if not cond:
        FAILS.append(msg)


def main():
    # ---- 整批：顺序 + FFI 次数 ----
    q = perf5.DequeArray(16)
    check(q.push_batch(list(range(10))) == 10, "批量入队 10 个")
    perf5.reset_call_counter()
    out = q.pop_batch()
    check(perf5.FFI_CALLS == 1, "整批弹出只过一次 FFI（实际 %d）" % perf5.FFI_CALLS)
    check(out == list(range(10)), "整批弹出顺序与推入一致")
    check(q.pop_batch() == [], "弹空后 pop_batch 返回空列表")
    check(q.pop() is None, "弹空后 pop 返回 None")
    check(q.pop_each(1) == 0, "弹空后 pop_each 返回 0")

    # ---- 满队列 ----
    q = perf5.DequeArray(4)
    q.push_batch([1, 2, 3, 4])
    try:
        q.push(5)
        check(False, "满队列 push 应抛 OverflowError")
    except OverflowError:
        check(True, "满队列 push 抛 OverflowError")
    check(q.push_batch([9, 9]) == 0, "满队列批量入队返回 0")

    # ---- 环形回绕 ----
    q = perf5.DequeArray(8)
    q.push_batch(list(range(5)))
    check(q.pop() == 0 and q.pop() == 1, "先弹两个让 head 前移")
    q.push_batch(list(range(5, 10)))
    check(q.pop_batch() == list(range(2, 10)), "回绕后整批弹出顺序正确")

    # ---- 逐条：顺序 + 弹空失败 ----
    q = perf5.DequeArray(8)
    q.push_batch(list(range(8)))
    perf5.reset_call_counter()
    got = [q.pop() for _ in range(8)]
    check(perf5.FFI_CALLS == 8, "逐条弹出 8 次 = 8 次 FFI（实际 %d）" % perf5.FFI_CALLS)
    check(got == list(range(8)), "逐条弹出顺序与推入一致")
    check(q.pop() is None and q.pop_batch() == [], "逐条弹空后同样返回失败")

    # ---- 分块弹出与整批同序 ----
    n = 100_000
    q = perf5.DequeArray(n)
    q.fill_iota(n)
    seen = 0
    ok = True
    for block in q.pop_chunks(8192):
        if block[0] != seen or block[-1] != seen + len(block) - 1:
            ok = False
        if block[:4] != list(range(seen, seen + 4)):
            ok = False
        seen += len(block)
    check(ok and seen == n, "分块弹出 %d 个顺序正确" % n)

    # ---- 大容量不改变行为 ----
    q = perf5.DequeArray(1 << 24)
    q.fill_iota(1_000_000)
    check(len(q) == 1_000_000, "大容量队列长度正确")
    check(q.pop() == 0, "大容量队列队首正确")
    check(q.pop_batch(3) == [1, 2, 3], "大容量队列批量弹出正确")

    print()
    if FAILS:
        print("QUEUE PY TEST FAILED: %d 项" % len(FAILS))
        return 1
    print("QUEUE PY TEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
