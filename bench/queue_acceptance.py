#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""p5_queue 环形队列验收脚本 —— 对应任务的全部合格标准。

逐档规模：1 万 / 10 万 / 100 万 / 1000 万（--quick 跳过 1000 万）。
每一档都走与线上一致的 ctypes 整批路径：

    src = array.array('i', range(n))   # Python 侧一次打包成连续 C int
    q.push_many(src)                   # 第 1 次数据封送：整批进 C（一次拷贝进环）
    dst = q.pop_many(n)                # 第 2 次数据封送：整批出 C
    assert dst == src                  # 顺序与内容全量比对（FIFO）

关键：C1 的“两次封送”按【一次标准整批往返】在【全新队列】上探针测量，
不是把计时重复轮次的累计调用数算进去。两本账本互相独立核对：
  * Python 包装层 q.marshal_crossings（push_many/pop_many 调用次数）；
  * C 内核计数器 perf5.marshal_calls()（批量 C 函数实际进入次数，探针前清零）。

判据映射：
  C1 整批只过两次封送（每档探针都必须 == 2；点名 100 万档）
  C2 推 100 万 best <= 320 us
  C3 推 1000 万 best <= 3200 us
  C4 比改造前逐条推快 >= 10 倍
  C5 推满后返回失败（返回 0 且长度/内容不变）
  C6 弹出顺序与推入相同（array 全量相等）
  C7 额外内存 <= 容量的两成
  C8 10 万~1000 万逐档放大仍达标（同比例时限 + 顺序 + 封送 + 满失败）

产物：artifacts/queue_acceptance.json 与 artifacts/queue_acceptance.md。
退出码：0 全部通过；1 有判据失败。
用法：python3 bench/queue_acceptance.py [--quick] [--json P] [--md P]
"""
import argparse
import array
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

TIERS = [10_000, 100_000, 1_000_000, 10_000_000]
N_1M = 1_000_000
N_10M = 10_000_000
LIMIT_1M_US = 320.0        # C2
LIMIT_10M_US = 3200.0      # C3
SPEEDUP_MIN = 10.0         # C4
MAX_HEAP_RATIO = 0.20      # C7
MAX_MARSHAL = 2            # C1


def scaled_limit_us(n):
    """按 100 万 / 320us 的单位预算线性放大（C8）。"""
    return LIMIT_1M_US * n / N_1M


CHECKS = []
TIER_REPORTS = []


def check(cid, name, ok, detail):
    CHECKS.append({"id": cid, "name": name, "ok": bool(ok), "detail": detail})
    print("[%s] %s %s | %s" % ("PASS" if ok else "FAIL", cid, name, detail))
    return bool(ok)


def ensure_library():
    so = os.path.join(ROOT, "build", "plain", "libperf5.so")
    if not os.path.exists(so):
        print("未找到 %s，先执行 make ..." % so)
        subprocess.run(["make", "-C", ROOT, "build/plain/libperf5.so"], check=True)


def fresh_source(n):
    return array.array("i", range(n))


def time_push_best(q, src, repeats, warmup=2):
    """同一队列反复“整批推满 -> 整批弹空复位”，只计 push_many 墙钟；取最小。"""
    n = len(src)
    scratch = array.array("i", bytes(n * 4))   # 复位弹出复用的输出缓冲
    for _ in range(warmup):
        if q.push_many(src) != n:
            raise RuntimeError("warmup push 未全量入队")
        q.pop_many(n, out=scratch)
    samples_ms = []
    best_ms = None
    for _ in range(repeats):
        t0 = time.perf_counter()
        pushed = q.push_many(src)
        dt_ms = (time.perf_counter() - t0) * 1e3
        if pushed != n:
            raise RuntimeError("push_many 只入队 %d/%d（复位异常？）" % (pushed, n))
        samples_ms.append(round(dt_ms, 4))
        best_ms = dt_ms if best_ms is None else min(best_ms, dt_ms)
        q.pop_many(n, out=scratch)   # 弹空复位（FIFO，复用缓冲，无逐元素开销）
    return best_ms, samples_ms


def time_elementwise_baseline(q, n):
    """改造前热路径：Python 逐条 q.push(i)，每条一次 ctypes 边界 + 逐元素取模。"""
    t0 = time.perf_counter()
    for i in range(n):
        if not q.push(i):
            raise RuntimeError("逐条推在 %d 处失败" % i)
    return (time.perf_counter() - t0) * 1e3


def marshal_probe(n):
    """C1 专用：全新队列上做恰好一次整批进 + 一次整批出，核对两本封送账本。"""
    import perf5
    src = fresh_source(n)
    q = perf5.Queue(n)
    perf5.reset_marshal_counters()

    t0 = time.perf_counter()
    pushed = q.push_many(src)
    push_ms = (time.perf_counter() - t0) * 1e3

    t0 = time.perf_counter()
    dst = q.pop_many(n)
    out_ms = (time.perf_counter() - t0) * 1e3

    t0 = time.perf_counter()
    order_ok = (dst == src)
    compare_ms = (time.perf_counter() - t0) * 1e3

    wrap_crossings = q.marshal_crossings
    kernel_calls = perf5.marshal_calls()
    kernel_in = perf5.marshal_in_calls()
    kernel_out = perf5.marshal_out_calls()
    extra_bytes = q.extra_bytes()
    q.close()
    return {
        "src": src, "pushed": pushed, "push_ms": push_ms, "out_ms": out_ms,
        "compare_ms": compare_ms, "order_ok": order_ok,
        "wrap_crossings": wrap_crossings, "kernel_calls": kernel_calls,
        "kernel_in": kernel_in, "kernel_out": kernel_out,
        "extra_bytes": extra_bytes,
    }


def full_failure_check(n):
    """C5：全新队列整批推满 n，再整批推 1 个必须返回 0，长度保持 n；随后弹空。"""
    import perf5
    src = fresh_source(n)
    q = perf5.Queue(n)
    if q.push_many(src) != n:
        return False
    before = len(q)
    rejected = q.push_many(array.array("i", [123456]))
    after = len(q)
    ok = (rejected == 0) and (before == n) and (after == n)
    q.pop_many(n)
    q.close()
    return ok


def write_markdown(path, report):
    L = []
    L.append("# p5_queue 环形队列验收报告\n")
    L.append("- 任务：%s" % report["task"])
    L.append("- 生成时间：%s" % report["generated_at"])
    L.append("- Python：%s" % report["python"])
    L.append("- 平台：%s" % report["platform"])
    L.append("- 库：`%s`" % report["lib"])
    L.append("- 结论：**%s**\n" % ("全部判据通过 ✅" if report["all_passed"] else "存在失败 ❌"))
    L.append("## 判据结果\n")
    L.append("| 检查 | 名称 | 结果 | 实测明细 |")
    L.append("|---|---|---|---|")
    for c in report["checks"]:
        detail = c["detail"].replace("|", "\\|")
        L.append("| %s | %s | %s | %s |" % (
            c["id"], c["name"], "PASS" if c["ok"] else "FAIL", detail))
    L.append("\n## 分档实测（best-of-N，单位换算 1 ms = 1000 us）\n")
    L.append("| n | 整批推 best (us) | 线性时限 (us) | 1M/10M 硬门限 | 逐条基线 (ms) | 提速 | 封送(包装/C内核) | 顺序 | 额外/容量 | 推满失败 |")
    L.append("|---:|---:|---:|---:|---:|---:|---:|:---:|---:|:---:|")
    for t in report["tiers"]:
        hard = {"1000000": "≤320", "10000000": "≤3200"}.get(str(t["n"]), "-")
        pe = "—" if t["per_element_ms"] is None else "%.2f" % t["per_element_ms"]
        sp = "—" if t["speedup_x"] is None else "%.1fx" % t["speedup_x"]
        L.append("| %s | %.2f | %.2f | %s | %s | %s | %d / %d | %s | %.4f%% | %s |" % (
            format(t["n"], ","), t["batch_push_best_us"], t["scaled_limit_us"], hard,
            pe, sp, t["marshal_crossings"], t["kernel_calls"],
            "OK" if t["batch_order_ok"] else "BAD",
            100.0 * t["heap_ratio"], "OK" if t["full_rejected_ok"] else "BAD"))
    L.append("\n## 口径说明\n")
    L.append("""
- **两次封送**：一次标准整批往返 = `push_many` 一次 ctypes 批量调用（整段 int 指针入 C）
  + `pop_many` 一次（整段结果指针回 Python）；探针在全新队列上清零 C 计数器后测量，
  与计时重复轮次无关。封送次数不随 n 增长。
- **耗时**：只计 `push_many` 调用墙钟（含 Python 包装与 ctypes 边界），每档预热 2 轮、
  取样取最小值（≤100 万档 9 轮，1000 万档 15 轮）；共享机器上用 best-of-N 吸收调度抖动。
- **内存**：环缓冲 `cap*4` 字节由调用方 ctypes 数组持有（即容量本身）；C 队列路径零
  malloc，额外常驻仅 `p5_queue` 结构体（32B）+ 两个计数器与 Python 包装对象，
  占容量比例随 n 增大而趋于 0。
- **语义**：定容 FIFO；批量全有或全无，放不下返回 0 且状态不变；推满后再推 1 个同样
  返回 0、长度不变；弹出数组与推入数组全量相等。
""")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(ROOT, "artifacts", "queue_acceptance.json"))
    ap.add_argument("--md", default=os.path.join(ROOT, "artifacts", "queue_acceptance.md"))
    ap.add_argument("--quick", action="store_true", help="跳过 1000 万档（调试用）")
    args = ap.parse_args()

    ensure_library()
    global perf5
    import perf5  # noqa: E402

    tiers = [n for n in TIERS if not (args.quick and n >= N_10M)]
    print("=" * 92)
    print("p5_queue 环形队列验收  python=%s  platform=%s" % (
        platform.python_version(), platform.platform()))
    print("档位: %s" % " / ".join(format(n, ",") for n in tiers))
    print("=" * 92)

    # 全局预热：排除 ctypes/分配器冷启动
    warm = perf5.Queue(1024)
    warm.push_many(fresh_source(1024))
    warm.pop_many(1024)
    warm.close()

    c1 = c2 = c3 = c4 = c5 = c6 = c7 = c8 = True

    for n in tiers:
        print("\n--- 档位 n = %s ---" % format(n, ","))
        src = fresh_source(n)

        # 性能计时（独立计时队列，best-of-N；1000 万档多取几轮抗共享机调度抖动）
        qtime = perf5.Queue(n)
        repeats = 15 if n >= N_10M else 9
        best_ms, samples_ms = time_push_best(qtime, src, repeats)
        qtime.close()
        best_us = best_ms * 1e3
        limit_us = scaled_limit_us(n)

        # C1 + C6：全新队列上的标准整批往返探针（两本封送账本 + 全量顺序）
        probe = marshal_probe(n)
        order_ok = probe["order_ok"]
        wrap_cx = probe["wrap_crossings"]
        kernel_cx = probe["kernel_calls"]
        crossings_ok = (wrap_cx == MAX_MARSHAL and kernel_cx == MAX_MARSHAL
                        and probe["kernel_in"] == 1 and probe["kernel_out"] == 1)

        # C5：推满失败
        full_ok = full_failure_check(n)

        # C7：额外内存比例（包装层保守口径）
        extra_bytes = probe["extra_bytes"]
        capacity_bytes = n * 4
        heap_ratio = extra_bytes / capacity_bytes

        # C4：逐条基线（1000 万档逐条约 15s，跳过；C4 在 100 万档点名判定）
        per_elem_ms = None
        speedup = None
        if n <= N_1M:
            qbase = perf5.Queue(n)
            per_elem_ms = time_elementwise_baseline(qbase, n)
            qbase.pop_many(n)
            qbase.close()
            speedup = per_elem_ms / best_ms

        tier = {
            "n": n,
            "batch_push_best_ms": round(best_ms, 4),
            "batch_push_best_us": round(best_us, 2),
            "batch_push_samples_ms": samples_ms,
            "batch_push_verified_ms": round(probe["push_ms"], 4),
            "batch_out_ms": round(probe["out_ms"], 4),
            "batch_compare_ms": round(probe["compare_ms"], 4),
            "scaled_limit_us": round(limit_us, 2),
            "timing_repeats": repeats,
            "marshal_crossings": wrap_cx,
            "kernel_calls": kernel_cx,
            "kernel_in_calls": probe["kernel_in"],
            "kernel_out_calls": probe["kernel_out"],
            "batch_order_ok": order_ok,
            "extra_bytes": extra_bytes,
            "capacity_bytes": capacity_bytes,
            "heap_ratio": round(heap_ratio, 6),
            "per_element_ms": None if per_elem_ms is None else round(per_elem_ms, 4),
            "speedup_x": None if speedup is None else round(speedup, 2),
            "full_rejected_ok": full_ok,
        }
        TIER_REPORTS.append(tier)

        print("  整批推 best=%.2f us (samples_ms=%s)  比例限=%.2f us"
              % (best_us, samples_ms, limit_us))
        print("  探针: 整批进=%.3f ms 整批出=%.3f ms 全量比对=%.3f ms | "
              "封送 包装=%d C内核=%d(in=%d,out=%d)"
              % (probe["push_ms"], probe["out_ms"], probe["compare_ms"],
                 wrap_cx, kernel_cx, probe["kernel_in"], probe["kernel_out"]))
        print("  额外内存(保守口径)=%d B / 容量 %d B = %.4f%%；推满失败=%s；顺序=%s"
              % (extra_bytes, capacity_bytes, 100.0 * heap_ratio, full_ok, order_ok))
        if per_elem_ms is not None:
            print("  逐条基线=%.2f ms  提速=%.2f 倍" % (per_elem_ms, speedup))

        # C1
        c1 &= check("C1", "整批两次封送 n=%d" % n, crossings_ok,
                    "标准往返探针：包装层=%d（push_many 1 + pop_many 1），"
                    "C 内核计数=%d（in=%d out=%d）"
                    % (wrap_cx, kernel_cx, probe["kernel_in"], probe["kernel_out"]))

        # C2 / C3 点名绝对门限
        if n == N_1M:
            ok_c2 = best_us <= LIMIT_1M_US
            c2 &= check("C2", "推 100 万 <= 320us", ok_c2,
                        "best=%.2f us / 限 %.0f us（余量 %.2fx）"
                        % (best_us, LIMIT_1M_US, LIMIT_1M_US / max(best_us, 1e-9)))
        if n == N_10M:
            ok_c3 = best_us <= LIMIT_10M_US
            c3 &= check("C3", "推 1000 万 <= 3.2ms", ok_c3,
                        "best=%.2f us / 限 %.0f us（余量 %.2fx）"
                        % (best_us, LIMIT_10M_US, LIMIT_10M_US / max(best_us, 1e-9)))

        # C4
        if speedup is not None:
            ok_c4 = speedup >= SPEEDUP_MIN
            c4 &= check("C4", "比改造前快 >= %.0f 倍 n=%d" % (SPEEDUP_MIN, n), ok_c4,
                        "逐条 %.2f ms / 整批 best %.3f ms = %.2f 倍"
                        % (per_elem_ms, best_ms, speedup))

        # C5
        c5 &= check("C5", "推满后返回失败 n=%d" % n, full_ok,
                    "整批推满后再推 1 个返回 0 且长度不变：%s" % full_ok)

        # C6
        c6 &= check("C6", "弹出顺序与推入相同 n=%d" % n, order_ok,
                    "array 全量相等 dst==src：%s" % order_ok)

        # C7
        ok_c7 = heap_ratio <= MAX_HEAP_RATIO + 1e-12
        c7 &= check("C7", "额外内存 <= 容量两成 n=%d" % n, ok_c7,
                    "%d B / %d B = %.4f%%（C 库队列路径零 malloc）"
                    % (extra_bytes, capacity_bytes, 100.0 * heap_ratio))

        # C8
        ok_c8 = crossings_ok and order_ok and (best_us <= limit_us) and full_ok
        c8 &= check("C8", "逐档放大达标 n=%d" % n, ok_c8,
                    "marshal=%d/%d order=%s best=%.2f us <= 比例限 %.2f us full-fail=%s"
                    % (wrap_cx, kernel_cx, order_ok, best_us, limit_us, full_ok))

    all_ok = all(c["ok"] for c in CHECKS)
    report = {
        "task": "mini-perf-lab5 ring-queue (p5_queue) acceptance",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "lib": os.path.join(ROOT, "build", "plain", "libperf5.so"),
        "limits": {"n_1m_us": LIMIT_1M_US, "n_10m_us": LIMIT_10M_US,
                   "speedup_min_x": SPEEDUP_MIN, "max_heap_ratio": MAX_HEAP_RATIO,
                   "max_marshal": MAX_MARSHAL, "timing_repeats": repeats},
        "checks": CHECKS,
        "tiers": TIER_REPORTS,
        "all_passed": all_ok,
    }
    for p in (args.json, args.md):
        os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    write_markdown(args.md, report)
    print("\n机器可读报告: %s" % args.json)
    print("人读报告:     %s" % args.md)

    print("\n" + "=" * 92)
    print("档位汇总：")
    print("%10s | %12s | %12s | %11s | %9s | %6s | %s" % (
        "n", "整批推 us", "比例限 us", "逐条 ms", "提速", "封送", "顺序"))
    for t in TIER_REPORTS:
        pe = "n/a" if t["per_element_ms"] is None else "%.2f" % t["per_element_ms"]
        sp = "n/a" if t["speedup_x"] is None else "%.1fx" % t["speedup_x"]
        print("%10d | %12.2f | %12.2f | %11s | %9s | %2d/%-2d | %s" % (
            t["n"], t["batch_push_best_us"], t["scaled_limit_us"], pe, sp,
            t["marshal_crossings"], t["kernel_calls"],
            "OK" if t["batch_order_ok"] else "BAD"))
    print("=" * 92)
    if all_ok:
        print("QUEUE_ACCEPTANCE PASSED: 全部判据满足（C1-C8，实际 %d 档：%s）"
              % (len(TIER_REPORTS), " / ".join(format(t["n"], ",") for t in TIER_REPORTS)))
        return 0
    print("QUEUE_ACCEPTANCE FAILED: 存在未通过判据，见上方 FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
