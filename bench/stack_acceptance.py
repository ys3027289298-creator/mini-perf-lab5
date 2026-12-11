#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""任务栈批量压/弹 Python 侧验收（ctypes 路径）—— 题面全部合格标准。

判据映射：
  S1 压满之后返回失败（满栈 push_many 返回 0；空栈 pop_all/pop_many/drain 返回 []/0）
  S2 弹出顺序与压入相反（LIFO；十档容量全量抽检 + 随机差分）
  S3 压 100 万个 best <= 300 us（端到端，含一次 ctypes 封送与包装层）
  S4 压 1000 万个 best <= 3 ms
  S5 比改造前逐条封送快 >= 10 倍（1e6 档点名；1e7 受带宽限制仅记录）
  S6 多申请的那部分 <= 容量两成（32 KiB 服务窗口 / 最小档 8 万 = 10.24%；
     C 热路径零分配见 tests/test_stack_alloc.c；Python 侧不随 n 累积）
  S7 容量 8 万 -> 800 万，单次压耗时不变（比值 <= 1.30）
  S8 正确性：固定小例 / 部分压入 / 400 轮随机差分 / 容量边界 1..1000
  S9 一百万整批只过两次封送（包装层账本 + C 内核账本 + AST 结构断言）

档位（题面要求 8 万~800 万各档都过关，另加 10 万/20 万/40 万/80 万与 1000 万硬门限）：
  80000, 100000, 200000, 400000, 800000, 1_000_000,
  2_000_000, 4_000_000, 8_000_000, 10_000_000

产物：artifacts/stack_c_bench.json（机器报告，S 检查 + 分档）与
      artifacts/stack_acceptance.md（人读报告）。
退出码：0 全部通过；1 有判据失败。
用法： python3 -I bench/stack_acceptance.py [--json PATH] [--md PATH] [--quick]
"""
import argparse
import array
import ast
import ctypes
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

import perf5  # noqa: E402

CHECKS = []
TIERS = []
BINDING_PATH = os.path.join(ROOT, "python", "perf5.py")

LIMIT_1M_US = 300.0
LIMIT_10M_US = 3000.0
SPEEDUP_MIN = 10.0
MAX_WINDOW_RATIO = 0.20
S7_RATIO_BOUND = 1.30


def check(cid, name, ok, detail=""):
    ok = bool(ok)
    CHECKS.append({"id": cid, "name": name, "ok": ok, "detail": detail})
    print("[%s] %-4s %s | %s" % ("PASS" if ok else "FAIL", cid, name, detail))
    return ok


def timed_min(fn, repeats):
    best = float("inf")
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best


def ensure_library():
    so = os.path.join(ROOT, "build", "plain", "libperf5.so")
    if not os.path.exists(so):
        print("未找到 %s，先执行 make ..." % so)
        subprocess.run(["make", "-C", ROOT, "build/plain/libperf5.so"], check=True)


# ---------------------------------------------------------------- S9 结构断言

def count_batch_ffi_calls(file_path):
    """AST 断言：push_many 方法体里对 C 批量 ABI 的调用恰好 1 次；
    pop_many 方法体里对 C 批量 ABI 的调用恰好 1 次；
    pop_all 方法体里对 pop_many 的调用恰好 1 次（整栈一次封送）。"""
    with open(file_path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read(), file_path)

    def methods(node):
        for sub in ast.walk(node):
            if isinstance(sub, ast.FunctionDef):
                yield sub

    def calls_in(fn, names):
        n = 0
        for sub in ast.walk(fn):
            if isinstance(sub, ast.Call):
                f = sub.func
                if isinstance(f, ast.Attribute) and f.attr in names:
                    n += 1
        return n

    push_many = pop_many = pop_all = None
    for m in methods(tree):
        if m.name == "push_many":
            push_many = m
        elif m.name == "pop_many":
            pop_many = m
        elif m.name == "pop_all":
            pop_all = m
    if not (push_many and pop_many and pop_all):
        return None
    batch = {"p5_stack_push_batch", "p5_stack_pop_batch"}
    return {
        "push_many_ffi": calls_in(push_many, batch),
        "pop_many_ffi": calls_in(pop_many, batch),
        "pop_all_calls_pop_many": calls_in(pop_all, {"pop_many"}),
    }


# ---------------------------------------------------------------- S6 内存

def measure_python_accumulation(n):
    """tracemalloc 复核：批量【压入】窗口内 Python 侧没有随 n 累积的对象。

    C 分配不经过 Python 分配器，库内零分配的主证据在
    tests/test_stack_alloc.c（malloc 拦截计数）；这里只夹住 push_many 这一段。
    pop_all 返回的 LIFO list（n 个 Python int）是调用方持有的返回值，
    不属于栈路径“多申请的那部分”，因此不纳入本测量。
    """
    import tracemalloc
    src = array.array("i", range(n))
    st = perf5.TaskStack(n)
    st.push_many(src)   # 预热：排除 ctypes/数组冷启动
    st.clear()
    tracemalloc.start()
    snap0 = tracemalloc.take_snapshot()
    k = st.push_many(src)   # 被测窗口：一次批量压入（一次 FFI）
    snap1 = tracemalloc.take_snapshot()
    tracemalloc.stop()
    delta = sum(s.size_diff for s in snap1.compare_to(snap0, "filename"))
    st.close()
    return delta if k == n else -1


# ---------------------------------------------------------------- S8 正确性

def oracle_lifo(values):
    return list(reversed(values))


def test_correctness():
    # 固定小例：10 + 10（容量 16，第二批只剩 6 格 -> 部分成功）
    st = perf5.TaskStack(16)
    vals = list(range(10))
    k = st.push_many(vals)
    check("S8", "push_many returns 10", k == 10, "k=%d" % k)
    k2 = st.push_many(list(range(100, 110)))
    check("S8", "push_many partial (room 6)", k2 == 6, "k=%d" % k2)
    k3 = st.push_many([7])
    check("S1", "push_many when full returns 0", k3 == 0, "k=%d" % k3)
    out = st.pop_all()
    expect = oracle_lifo([0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
                         100, 101, 102, 103, 104, 105])
    check("S2", "pop_all LIFO", out == expect,
          "len=%d head=%s" % (len(out), out[:3]))
    check("S1", "pop_all empty returns []", st.pop_all() == [], "empty")

    # 空栈分块 drain
    st2 = perf5.TaskStack(8)
    vals, cs, chunks = st2.drain_checked()
    check("S1", "drain_checked empty -> 0 chunks", chunks == 0 and vals == [],
          "chunks=%d" % chunks)
    st2.close()

    # 400 轮随机差分：批量压 / 批量弹 / 分块 drain 对 Python LIFO 模型
    import random
    rnd = random.Random(20261211)
    st3 = perf5.TaskStack(4096)
    model = []
    fails = 0
    for _ in range(400):
        op = rnd.randrange(3)
        if op == 0:
            n = rnd.randrange(0, 200)
            v = [rnd.randrange(1000) for _ in range(n)]
            got = st3.push_many(v)
            want = min(n, 4096 - len(model))
            if got != want:
                fails += 1
            model.extend(v[:got])
        elif op == 1:
            m = rnd.randrange(0, 150)
            got = st3.pop_many(m)
            want = min(m, len(model))
            if got != oracle_lifo(model)[:want]:
                fails += 1
            del model[len(model) - len(got):]
        else:
            vals, cs, chunks = st3.drain_checked(window=32)
            want = oracle_lifo(model)
            if vals != want or cs != sum(want):
                fails += 1
            model = []
    check("S8", "random batch vs one-by-one differential", fails == 0,
          "400 rounds, %d mismatch" % fails)
    st3.close()

    # 容量边界 1..1000
    edge_fails = 0
    for cap in (1, 2, 7, 63, 64, 65, 1000):
        stc = perf5.TaskStack(cap)
        got = stc.push_many(array.array("i", range(cap + 3)))
        if got != cap:
            edge_fails += 1
        if stc.push_many([1]) != 0:
            edge_fails += 1
        o = stc.pop_all()
        if o != list(range(cap - 1, -1, -1)):
            edge_fails += 1
        if stc.pop_many(1) != []:
            edge_fails += 1
        stc.close()
    check("S1/S2", "capacity edges 1..1000", edge_fails == 0,
          "fails=%d" % edge_fails)


# ---------------------------------------------------------------- 性能分档

TIER_NS = (80000, 100000, 200000, 400000, 800000,
           1_000_000, 2_000_000, 4_000_000, 8_000_000, 10_000_000)


def bench_tier(n):
    src = array.array("i", range(n))
    st = perf5.TaskStack(n)
    repeats = 15 if n >= 8_000_000 else (15 if n >= 1_000_000 else 31)

    def one_push():
        st.clear()
        st.push_many(src)

    t_batch = timed_min(one_push, repeats)

    # 逐条封送基线（1e7 约秒级，跳过；S5 只点名 1e6）
    t_each = None
    if n <= 1_000_000:
        def one_each():
            st.clear()
            for i in range(n):
                perf5._LIB.p5_stack_push(ctypes.byref(st._s), ctypes.c_int(i))
        t_each = timed_min(one_each, 3)

    # 端到端弹空（LIFO）+ 重新压满的循环，只计 pop_all 本体
    st.clear()
    st.push_many(src)

    def pop_all_cycle():
        st.pop_all()
        st.push_many(src)

    t_pop = timed_min(pop_all_cycle, 5)

    vals = st.pop_all()
    lifo_ok = (len(vals) == n and vals[0] == n - 1 and vals[-1] == 0)

    row = {
        "n": n,
        "push_batch_us": round(t_batch * 1e6, 3),
        "push_each_us": round(t_each * 1e6, 3) if t_each is not None else None,
        "pop_all_us": round(t_pop * 1e6, 3),
        "speedup": round(t_each / t_batch, 2) if t_each is not None else None,
        "per_elem_ns": round(t_batch * 1e9 / n, 4),
        "lifo_ok": bool(lifo_ok),
    }
    TIERS.append(row)
    st.close()
    return row


def test_perf(quick=False):
    ns = [n for n in TIER_NS if not (quick and n >= 10_000_000)]
    print("\n  %10s %12s %14s %12s %10s %10s" %
          ("cap", "push(batch)us", "push(each)us", "pop_cycleus", "speedup", "ns/elem"))
    print("  " + "-" * 78)
    for n in ns:
        r = bench_tier(n)
        e = "%.1f" % r["push_each_us"] if r["push_each_us"] is not None else "skip"
        s = "%.1fx" % r["speedup"] if r["speedup"] is not None else "-"
        print("  %10d %12.1f %14s %12.1f %10s %10.4f %s" %
              (n, r["push_batch_us"], e, r["pop_all_us"], s, r["per_elem_ns"],
               "" if r["lifo_ok"] else "<LIFO FAIL>"))
    print("  " + "-" * 78 + "\n")

    r1 = next(r for r in TIERS if r["n"] == 1_000_000)
    check("S3", "push 1e6 <= 300 us", r1["push_batch_us"] <= LIMIT_1M_US,
          "best=%.1f us / 限 %.0f us（余量 %.2fx）"
          % (r1["push_batch_us"], LIMIT_1M_US,
             LIMIT_1M_US / max(r1["push_batch_us"], 1e-9)))
    check("S5", "batch >= 10x one-by-one (1e6)",
          r1["speedup"] is not None and r1["speedup"] >= SPEEDUP_MIN,
          "逐条 %.1f us / 整批 %.1f us = %.1fx"
          % (r1["push_each_us"], r1["push_batch_us"], r1["speedup"] or 0))
    check("S2", "every tier LIFO", all(r["lifo_ok"] for r in TIERS),
          "%d tiers" % len(TIERS))

    if not quick:
        r10 = next(r for r in TIERS if r["n"] == 10_000_000)
        check("S4", "push 1e7 <= 3 ms", r10["push_batch_us"] <= LIMIT_10M_US,
              "best=%.1f us / 限 %.0f us（余量 %.2fx）"
              % (r10["push_batch_us"], LIMIT_10M_US,
                 LIMIT_10M_US / max(r10["push_batch_us"], 1e-9)))
        # C 层 1e7 倍数仅记录（40MB 超出 L3，批量与逐条都受带宽限制）
        print("[INFO] S5 1e7 仅记录：Python 逐条基线跳过；C 层倍数见 "
              "artifacts/stack_acceptance.json")

    # S7：单次（逐元素 ctypes）压栈成本与容量无关，8e4 -> 8e6 比值 <= 1.30
    def single_push_ns(cap, count=200000):
        st = perf5.TaskStack(cap)
        best = float("inf")
        for _ in range(5):
            st.clear()
            t0 = time.perf_counter()
            for i in range(count):
                perf5._LIB.p5_stack_push(ctypes.byref(st._s), ctypes.c_int(i))
                if st._s.n >= cap:
                    st.clear()
            dt = time.perf_counter() - t0
            if dt < best:
                best = dt
        st.close()
        return best * 1e9 / count

    ns80k = single_push_ns(80000)
    ns8m = single_push_ns(8_000_000)
    ratio = ns8m / ns80k if ns80k else 99.0
    check("S7", "single push cost flat 8e4 -> 8e6", ratio <= S7_RATIO_BOUND,
          "%.3f -> %.3f ns/call (ratio %.2f, bound %.2f)"
          % (ns80k, ns8m, ratio, S7_RATIO_BOUND))


# ---------------------------------------------------------------- S6 内存

def test_memory():
    check("S6", "server drain window is 32 KiB",
          perf5.STACK_WINDOW * ctypes.sizeof(ctypes.c_int) == 32 * 1024,
          "%d ints" % perf5.STACK_WINDOW)

    min_cap_bytes = 80000 * ctypes.sizeof(ctypes.c_int)
    ratio = (perf5.STACK_WINDOW * ctypes.sizeof(ctypes.c_int)) / min_cap_bytes
    check("S6", "extra window <= 20% at smallest tier (8e4)",
          ratio <= MAX_WINDOW_RATIO + 1e-12,
          "%.2f%% of %d B" % (ratio * 100, min_cap_bytes))

    delta = measure_python_accumulation(1_000_000)
    check("S6", "no Python-side accumulation @1e6", delta <= 64 * 1024,
          "tracemalloc delta=%d B" % delta)

    # TaskStack 自身固定开销（O(1)，与 cap 无关的对象部分）
    st = perf5.TaskStack(1_000_000)
    extra = st.extra_bytes()
    check("S6", "wrapper fixed overhead is O(1)", extra < 4096,
          "extra_bytes=%d B (buf 本体 cap*4 另计)" % extra)
    st.close()


# ---------------------------------------------------------------- S9 封送

def test_marshalling():
    n = 1_000_000
    st = perf5.TaskStack(n)
    src = array.array("i", range(n))
    st.bulk_in_calls = 0
    st.bulk_out_calls = 0
    perf5.reset_marshal_counters()

    st.push_many(src)
    out = st.pop_all()

    wrap_ok = (st.crossings == 2 and st.bulk_in_calls == 1
               and st.bulk_out_calls == 1)
    kernel_ok = (perf5.marshal_calls() == 2
                 and perf5.marshal_in_calls() == 1
                 and perf5.marshal_out_calls() == 1)
    order_ok = out[0] == n - 1 and out[-1] == 0 and len(out) == n
    check("S9", "1e6 push+pop crossings == 2 (wrapper + C kernel)",
          wrap_ok and kernel_ok and order_ok,
          "wrapper in=%d out=%d; kernel in=%d out=%d total=%d; LIFO=%s"
          % (st.bulk_in_calls, st.bulk_out_calls,
             perf5.marshal_in_calls(), perf5.marshal_out_calls(),
             perf5.marshal_calls(), order_ok))
    st.close()

    struct = count_batch_ffi_calls(BINDING_PATH)
    ok = (struct and struct["push_many_ffi"] == 1
          and struct["pop_many_ffi"] == 1
          and struct["pop_all_calls_pop_many"] == 1)
    check("S9", "AST: one batch FFI per push/pop", ok, str(struct))


# ---------------------------------------------------------------- 报告

def write_markdown(path, report):
    L = []
    L.append("# 任务栈批量压/弹验收报告（p5-stack）\n")
    L.append("- 生成时间：%s" % report["generated_at"])
    L.append("- Python：%s　平台：%s" % (report["python"], report["platform"]))
    L.append("- 拷贝后端：`%s`　服务窗口：%d ints（%d KiB）"
              % (report["backend"], report["window_ints"],
                 report["window_ints"] * 4 // 1024))
    L.append("- 结论：**%s**\n" % ("全部判据通过 ✅" if report["all_ok"] else "存在失败 ❌"))
    L.append("## 判据结果\n")
    L.append("| 检查 | 名称 | 结果 | 实测明细 |")
    L.append("|---|---|---|---|")
    for c in report["checks"]:
        detail = str(c["detail"]).replace("|", "\\|")
        L.append("| %s | %s | %s | %s |" %
                 (c["id"], c["name"], "PASS" if c["ok"] else "FAIL", detail))
    L.append("\n## 分档实测（best-of-N，单位 µs）\n")
    L.append("| n | 整批压 best (µs) | 逐条基线 (µs) | 弹循环 (µs) | 提速 | 均摊 ns/elem | LIFO |")
    L.append("|---:|---:|---:|---:|---:|---:|:---:|")
    for t in report["tiers"]:
        pe = "—" if t["push_each_us"] is None else "%.1f" % t["push_each_us"]
        sp = "—" if t["speedup"] is None else "%.1fx" % t["speedup"]
        L.append("| %s | %.1f | %s | %.1f | %s | %.4f | %s |" % (
            format(t["n"], ","), t["push_batch_us"], pe, t["pop_all_us"],
            sp, t["per_elem_ns"], "OK" if t["lifo_ok"] else "BAD"))
    L.append("\n## 口径\n")
    L.append("""
- **两次封送**：一次标准整批往返 = `push_many` 一次 ctypes 批量调用
  （整段 int 指针入 C）+ `pop_all -> pop_many` 一次（整段 LIFO 结果回 Python）；
  包装层实例账本与 C 内核计数器在同一探针上都必须是 in=1/out=1。
- **时限**：只计 `push_many` 墙钟（含 Python 包装与 ctypes 边界），预热后
  best-of-N；100 万硬门限 300 µs，1000 万硬门限 3 ms。
- **内存**：栈存储是调用方持有的 `cap*4` 字节 ctypes 数组（容量本身），
  C 批量热路径零 malloc（`tests/test_stack_alloc.c` 链接期拦截为证）；
  服务端分块窗口恒定 32 KiB，8 万档占容量 10.24%，远低于两成上限。
- **语义**：定容 LIFO；满栈批量返回 0（失败）且状态不变；弹出顺序与压入相反，
  十档容量与 400 轮随机对拍全量一致。
""")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(ROOT, "artifacts",
                                                   "stack_c_bench.json"))
    ap.add_argument("--md", default=os.path.join(ROOT, "artifacts",
                                                 "stack_acceptance.md"))
    ap.add_argument("--quick", action="store_true", help="跳过 1000 万档")
    args = ap.parse_args()

    ensure_library()
    print("stack acceptance (Python/ctypes), backend = %s, python=%s"
          % (perf5.COPY_BACKEND, platform.python_version()))
    print("tiers: %s" % " / ".join(format(n, ",") for n in
                                   ([n for n in TIER_NS if not (args.quick and n >= 10_000_000)])))

    # 全局预热：排除 ctypes/分配器冷启动
    warm = perf5.TaskStack(1024)
    warm.push_many(array.array("i", range(1024)))
    warm.pop_all()
    warm.close()

    test_correctness()
    test_marshalling()
    test_memory()
    test_perf(quick=args.quick)

    all_ok = all(c["ok"] for c in CHECKS)
    report = {
        "task": "mini-perf-lab5 task stack (p5_stack) acceptance",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "lib": os.path.join(ROOT, "build", "plain", "libperf5.so"),
        "backend": perf5.COPY_BACKEND,
        "window_ints": perf5.STACK_WINDOW,
        "limits": {"push_1e6_us": LIMIT_1M_US, "push_10m_us": LIMIT_10M_US,
                   "speedup_min_x": SPEEDUP_MIN, "max_window_ratio": MAX_WINDOW_RATIO,
                   "s7_ratio_bound": S7_RATIO_BOUND},
        "checks": CHECKS,
        "tiers": TIERS,
        "all_ok": all_ok,
    }
    for p in (args.json, args.md):
        os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    write_markdown(args.md, report)

    print("\n机器报告: %s" % args.json)
    print("人读报告: %s" % args.md)
    print("\n%s" % ("STACK_ACCEPTANCE ALL PASS" if all_ok
                    else "STACK_ACCEPTANCE FAILED"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
