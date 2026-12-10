# -*- coding: utf-8 -*-
"""p5_queue Python 绑定契约 + 判据冒烟（秒级；四档全量门限见 bench/queue_acceptance.py）。

覆盖：
  * 整批/单条语义、推满返回失败、FIFO、跨环尾、全有或全无、随机模型对照；
  * C1 两次封送：包装层计数与 C 内核计数器在同一探针上都 == 2（100 万档同样）；
  * C7 额外内存比例 <= 两成（含最小档）；
  * C2 100 万整批推 best-of-9 <= 320us（预热后取最小，共享机容忍抖动）。

退出码 0 = 全部通过。用法：python3 -I tests/test_queue_py.py
"""
import array
import os
import random
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))

import perf5  # noqa: E402

FAILS = []
CHECKS = 0


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def test_basic_contract():
    q = perf5.Queue(10)
    src = array.array("i", range(10))
    check(q.push_many(src) == 10, "整批推 10 个返回 10")
    check(len(q) == 10 and q.room == 0, "推满 len=10 room=0")
    check(q.push_many(array.array("i", [99])) == 0, "推满后整批推 1 个返回 0（失败）")
    check(len(q) == 10, "失败后长度不变")
    out = q.pop_many(10)
    check(out == array.array("i", range(10)), "整批弹出与推入同序全等")
    check(len(q) == 0, "弹空 len=0")
    check(q.pop_many(5) == array.array("i"), "空队 pop_many 返回空数组")
    check(q.push(7) is True and q.pop() == 7, "单条 push/pop 可用")
    q.close()


def test_wrap_and_all_or_nothing():
    q = perf5.Queue(8)
    check(q.push_many(array.array("i", range(6))) == 6, "先占 6")
    check(list(q.pop_many(2)) == [0, 1], "弹出前缀 2 制造 head 偏移")
    # 剩 4 格；整批 4 个恰好跨环尾（tail=6 起点 6：尾段 2 + 头段 2）
    check(q.push_many(array.array("i", [6, 7, 8, 9])) == 4, "跨环尾整批 4 成功")
    check(list(q.pop_many(10)) == [2, 3, 4, 5, 6, 7, 8, 9], "跨环尾后 FIFO 全量正确")
    # 剩 2 格时整批 3 个 -> 全失败
    q2 = perf5.Queue(4)
    q2.push_many(array.array("i", [1, 2, 3]))
    check(q2.push_many(array.array("i", [4, 5])) == 0, "余量不足整批全拒绝")
    check(list(q2.pop_many(10)) == [1, 2, 3], "全拒绝后原内容不变")
    q.close(); q2.close()


def test_marshal_two_crossings():
    for n in (1000, 1_000_000):
        src = array.array("i", range(n))
        q = perf5.Queue(n)
        perf5.reset_marshal_counters()
        check(q.push_many(src) == n, "n=%d 整批推入" % n)
        dst = q.pop_many(n)
        check(dst == src, "n=%d 往返内容相等" % n)
        check(q.marshal_crossings == 2,
              "n=%d 包装层封送计数 == 2（实际 %d）" % (n, q.marshal_crossings))
        check(perf5.marshal_calls() == 2 and perf5.marshal_in_calls() == 1
              and perf5.marshal_out_calls() == 1,
              "n=%d C 内核计数 in=1 out=1 total=2（实际 %d/%d/%d）"
              % (n, perf5.marshal_in_calls(), perf5.marshal_out_calls(),
                 perf5.marshal_calls()))
        q.close()
    # 计时重复轮次不得污染“标准往返”账本：新探针仍从清零开始
    q = perf5.Queue(100)
    for _ in range(5):
        q.push_many(array.array("i", range(100)))
        q.pop_many(100)
    perf5.reset_marshal_counters()
    q.push_many(array.array("i", range(100)))
    q.pop_many(100)
    check(q.marshal_crossings == 12, "累计计数随轮次增长（5 轮+探针=12，实际 %d）"
          % q.marshal_crossings)
    check(perf5.marshal_calls() == 2, "C 计数器清零后探针仍为 2")
    q.close()


def test_memory_ratio():
    # 判据的放大区间是 10 万 ~ 1000 万；最小档也取 1 万（固定开销/容量才有意义）
    extras = {}
    for cap in (10_000, 100_000, 1_000_000, 10_000_000):
        q = perf5.Queue(cap)
        extra = q.extra_bytes()
        extras[cap] = extra
        ratio = extra / (cap * 4)
        check(ratio <= 0.20, "cap=%d 额外固定开销 %dB / 容量 %dB = %.4f%% <= 20%%"
              % (cap, extra, cap * 4, 100 * ratio))
        q.close()
    # 额外开销 O(1)：容量放大 1000 倍，固定开销基本不变
    check(abs(extras[10_000] - extras[10_000_000]) <= 4096,
          "额外内存与容量无关（1万档 %dB vs 1000万档 %dB）"
          % (extras[10_000], extras[10_000_000]))


def test_random_model():
    global CHECKS
    rnd = random.Random(20261211)
    for trial in range(200):
        cap = rnd.randint(1, 50)
        q = perf5.Queue(cap)
        model = []
        for _ in range(300):
            op = rnd.random()
            if op < 0.5:
                k = rnd.randint(1, cap + 5)
                vals = [rnd.randint(-2 ** 31, 2 ** 31 - 1) for _ in range(k)]
                got = q.push_many(array.array("i", vals))
                if len(model) + k <= cap:
                    assert got == k, (trial, k, cap, len(model), got)
                    model.extend(vals)
                else:
                    assert got == 0, (trial, k, cap, len(model), got)
            elif op < 0.75:
                v = rnd.randint(-2 ** 31, 2 ** 31 - 1)
                ok = q.push(v)
                if len(model) < cap:
                    assert ok is True
                    model.append(v)
                else:
                    assert ok is False
            else:
                m = rnd.randint(1, cap + 2)
                out = q.pop_many(m)
                expect = model[:m]
                assert list(out) == expect, (trial, m, model, list(out))
                del model[:min(m, len(model))]
        assert list(q.pop_many(cap + 10)) == model
        q.close()
    check(True, "200 组随机模型对照（混合整批/单条/跨尾/满拒）全部一致")


def test_1m_timing_gate():
    n = 1_000_000
    src = array.array("i", range(n))
    q = perf5.Queue(n)
    scratch = array.array("i", bytes(n * 4))
    for _ in range(3):
        q.push_many(src)
        q.pop_many(n, out=scratch)
    best = 1e9
    samples = []
    for _ in range(9):
        t0 = time.perf_counter()
        q.push_many(src)
        dt = (time.perf_counter() - t0) * 1e6
        samples.append(dt)
        best = min(best, dt)
        q.pop_many(n, out=scratch)
    q.close()
    check(best <= 320.0, "100 万整批推 best=%.2f us（samples=%s）<= 320us"
          % (best, ["%.1f" % s for s in samples]))


def main():
    test_basic_contract()
    test_wrap_and_all_or_nothing()
    test_marshal_two_crossings()
    test_memory_ratio()
    test_random_model()
    test_1m_timing_gate()
    print()
    if FAILS:
        print("%d 项失败（共 %d 项检查）" % (len(FAILS), CHECKS))
        for m in FAILS[:20]:
            print("  -", m)
        sys.exit(1)
    print("PYTHON_QUEUE_TEST PASSED: %d 项检查全部通过" % CHECKS)


if __name__ == "__main__":
    main()
