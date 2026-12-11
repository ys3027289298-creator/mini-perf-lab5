# -*- coding: utf-8 -*-
"""p5_stack Python/ctypes 绑定契约 + 判据冒烟（秒级）。

全量十档计时门限见 bench/stack_acceptance.py；本文件只做：
  * ABI 布局 / 单条与整批语义 / LIFO / 满栈与空栈返回 0；
  * 部分压入、容量边界、随机模型对拍；
  * S9 两次封送：包装层账本与 C 内核账本在同一探针上都 == 2；
  * S6 窗口比例与包装层固定开销；
  * S3 100 万整批 best-of-5 <= 300us（本机余量很大，冒烟防回归）。

退出码 0 = 全部通过。用法：python3 -I tests/test_stack_py.py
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
    st = perf5.TaskStack(10)
    src = array.array("i", range(10))
    check(st.push_many(src) == 10, "整批压 10 返回 10")
    check(len(st) == 10 and st.depth == 10 and st.room == 0 and st.full,
          "推满 len/depth=10 room=0 full=True")
    check(st.push_many(array.array("i", [99])) == 0, "推满后整批推 1 个返回 0（失败）")
    check(len(st) == 10, "失败后深度不变")
    out = st.pop_all()
    check(out == list(range(9, -1, -1)), "pop_all 为 LIFO [9..0]")
    check(len(st) == 0 and st.pop_many(5) == [], "弹空后 pop_many 返回 []")
    st.push(7)
    check(st.peek() == 7 and st.pop() == 7, "单条 push/peek/pop 可用")
    try:
        st.pop()
        check(False, "空栈单条 pop 应抛 IndexError")
    except IndexError:
        check(True, "空栈单条 pop 抛 IndexError")
    st.close()


def test_partial_and_edges():
    st = perf5.TaskStack(16)
    check(st.push_many(list(range(10))) == 10, "先压 10")
    check(st.push_many(list(range(100, 110))) == 6, "再压 10 只剩 6 格 -> 部分入 6")
    check(st.depth == 16 and st.push_many([1]) == 0, "满栈再压返回 0")
    out = st.pop_all()
    expect = list(range(105, 99, -1)) + list(range(9, -1, -1))
    check(out == expect, "部分压入后 LIFO 全序正确（%d 个）" % len(out))
    for cap in (1, 2, 63, 64, 65, 1000):
        s = perf5.TaskStack(cap)
        check(s.push_many(array.array("i", range(cap + 5))) == cap,
              "cap=%d 超量整批只入 cap" % cap)
        check(s.push_many([1]) == 0, "cap=%d 满返回 0" % cap)
        check(s.pop_all() == list(range(cap - 1, -1, -1)), "cap=%d LIFO" % cap)
        s.close()


def test_random_diff():
    rnd = random.Random(424242)
    st = perf5.TaskStack(2048)
    model = []
    fails = 0
    for _ in range(300):
        op = rnd.randrange(3)
        if op == 0:
            n = rnd.randrange(0, 120)
            v = [rnd.randrange(-1000, 1000) for _ in range(n)]
            got = st.push_many(v)
            want = min(n, 2048 - len(model))
            fails += (got != want)
            model.extend(v[:got])
        elif op == 1:
            m = rnd.randrange(0, 120)
            got = st.pop_many(m)
            want = min(m, len(model))
            fails += (got != list(reversed(model))[:want])
            del model[len(model) - len(got):]
        else:
            vals, cs, chunks = st.drain_checked(window=rnd.choice([1, 2, 7, 64, 8192]))
            fails += (vals != list(reversed(model)) or cs != sum(model))
            model = []
    check(fails == 0, "300 轮随机差分（含负整数/块边界）0 mismatch（fails=%d）" % fails)
    st.close()


def test_marshal_two_crossings():
    for n in (1000, 1_000_000):
        src = array.array("i", range(n))
        st = perf5.TaskStack(n)
        perf5.reset_marshal_counters()
        check(st.push_many(src) == n, "n=%d 整批推入" % n)
        out = st.pop_all()
        check(out[0] == n - 1 and out[-1] == 0 and len(out) == n,
              "n=%d LIFO 全量正确" % n)
        check(st.crossings == 2 and st.bulk_in_calls == 1 and st.bulk_out_calls == 1,
              "n=%d 包装层账本 == 2（in=1 out=1，实际 %d/%d）"
              % (n, st.bulk_in_calls, st.bulk_out_calls))
        check(perf5.marshal_calls() == 2 and perf5.marshal_in_calls() == 1
              and perf5.marshal_out_calls() == 1,
              "n=%d C 内核账本 total=2 in=1 out=1（实际 %d/%d/%d）"
              % (n, perf5.marshal_calls(), perf5.marshal_in_calls(),
                 perf5.marshal_out_calls()))
        st.close()


def test_memory_ratio():
    check(perf5.STACK_WINDOW == 8192
          and perf5.STACK_WINDOW * perf5.INT_ITEMSIZE == 32768,
          "窗口常量 8192 int = 32 KiB（backend=%s）" % perf5.COPY_BACKEND)
    ratio = 32768 / (80000 * 4)
    check(ratio <= 0.20, "32KiB / 80000*4 = %.2f%% <= 20%%" % (ratio * 100))
    st = perf5.TaskStack(1_000_000)
    eb = st.extra_bytes()
    check(0 < eb < 8192, "包装层固定额外开销 O(1)：%d B" % eb)
    st.close()


def test_1m_timing_smoke():
    n = 1_000_000
    src = array.array("i", range(n))
    st = perf5.TaskStack(n)
    best = float("inf")
    for _ in range(5):
        st.clear()
        t0 = time.perf_counter()
        k = st.push_many(src)
        dt = time.perf_counter() - t0
        best = min(best, dt)
        assert k == n
    us = best * 1e6
    check(us <= 300.0, "1e6 整批压 best-of-5 = %.1f us <= 300 us" % us)
    st.close()


def main():
    print("perf5 stack py contract tests (backend=%s)" % perf5.COPY_BACKEND)
    test_basic_contract()
    test_partial_and_edges()
    test_random_diff()
    test_marshal_two_crossings()
    test_memory_ratio()
    test_1m_timing_smoke()
    print()
    if FAILS:
        print("%d 项失败（共 %d 项检查）" % (len(FAILS), CHECKS))
        for m in FAILS:
            print("  -", m)
        sys.exit(1)
    print("TEST_STACK_PY PASSED: %d 项检查全部通过" % CHECKS)


if __name__ == "__main__":
    main()
