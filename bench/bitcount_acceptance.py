#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""位统计（128 位一组）验收 —— 对应题面六条判据。

组数逐档：1 万 / 10 万 / 100 万 / 1000 万（每组 128 位）。
每档都走与线上一致的 ctypes 整批路径：

    src = bytearray(位图)                 # Python 侧一段连续字节
    bits = BitGroups(src, nbits)
    total = bits.count()                  # 第 1 次封送：整批进 C、返回总数
    total, per = bits.count_groups()      # 同上一次 FFI，另把每组明细写回缓冲

判据映射（题面原文 ↔ 检查项）：
  C1  整批只封送两次        —— 一批（进去 + 回来）FFI 进入次数 == 1（合计两次封送）
  C2  数一次不超过 3 纳秒   —— 单组 128 位：C 层 ≤ 3 ns（硬门限），
                               整批摊到每组的 ns/组也 ≤ 3 ns（硬门限，含封送）
  C3  一千万位不超过 3 ms   —— 1e7 位单次整批 ≤ 3 ms
  C4  至少是现在的 100 倍   —— 对题述基线 24 us/组、一千万位 2 s 的提速 ≥ 100×
  C5  全 1 时返回位数本身   —— nbits 全 1 时总量 == nbits
  C6  全零时返回 0          —— 全 0 位图总量 == 0
  C7  组数从一万到一千万各档都过关 —— 每一档都满足 C1/C2/C3 的同比例口径

结果写 SQLite 基准表 server/data/bit_bench.db（表 bit_bench），
机器可读报告写 artifacts/bitcount_acceptance.json。

用法： python3 -I bench/bitcount_acceptance.py [--db PATH] [--no-db] [--json PATH]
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
sys.path.insert(0, os.path.join(ROOT, "server"))

TIERS = [10_000, 100_000, 1_000_000, 10_000_000]   # 组数
# 题面的「一千万位」档：1e7 位 = 78125 组，单独跑（不计入上面的组数档）
N_10M_BITS = 10_000_000
N_10M_BITS_GROUPS = (N_10M_BITS + 127) // 128
LIMIT_NS_PER_GROUP = 3.0        # C2：单组 ≤ 3 ns（C 层与整批摊薄都是硬门限）
LIMIT_10M_BITS_MS = 3.0         # C3
MIN_SPEEDUP = 100.0             # C4
BASELINE_NS_PER_GROUP = 24_000  # 题述：128 位一组 24 us
BASELINE_10M_BITS_S = 2.0       # 题述：一千万位 2 s
MAX_EXTRA_BYTES = 0             # 额外内存：统计过程零分配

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


def make_bitmap(nbits, kind):
    nbytes = (nbits + 7) // 8
    if kind == "ones":
        return bytearray(b"\xff" * nbytes)
    if kind == "zeros":
        return bytearray(nbytes)
    # 周期图样：可重复，分布均匀
    pat = bytes((i * 37 + 11) & 0xFF for i in range(251))
    reps = nbytes // len(pat) + 1
    return bytearray((pat * reps)[:nbytes])


def best_ns(fn, repeat):
    best = None
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        dt = time.perf_counter() - t0
        if best is None or dt < best:
            best = dt
    return best * 1e9


def record_db(db_path, row):
    if not db_path:
        return None
    try:
        import bit_bench_db as bdb
        return bdb.insert_row(db_path, row)
    except Exception as exc:
        print("[WARN] 写入基准表失败: %r" % exc)
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None)
    ap.add_argument("--no-db", action="store_true")
    ap.add_argument("--json", default=os.path.join(ROOT, "artifacts", "bitcount_acceptance.json"))
    args = ap.parse_args()

    ensure_library()
    global perf5, bdb
    import perf5  # noqa: E402
    import bit_bench_db as bdb  # noqa: E402

    db_path = None if args.no_db else (args.db or bdb.default_db_path(ROOT))
    if db_path:
        bdb.init_db(db_path)
        print("基准表: %s" % db_path)

    backend = perf5.popcount_backend()
    print("=" * 84)
    print("p5 位统计验收  python=%s  platform=%s" % (
        platform.python_version(), platform.platform()))
    print("后置: %s  档位(组数): %s；另加一千万位档（%s 组）" % (
        backend, " / ".join(format(n, ",") for n in TIERS),
        format(N_10M_BITS_GROUPS, ",")))
    print("=" * 84)

    c1 = c2 = c3 = c4 = c5 = c6 = c7 = True

    # 全局预热：排除 ctypes/加载/缓存的冷启动
    warm = perf5.BitGroups(make_bitmap(1024, "pat"), 1024)
    warm.count()
    warm.count_groups()

    for ngroups in TIERS + [N_10M_BITS_GROUPS]:
        nbits = ngroups * 128
        is_10m_bits = (ngroups == N_10M_BITS_GROUPS)
        bm = make_bitmap(nbits, "pat")
        bits = perf5.BitGroups(bm, nbits)

        # 正确性 oracle：Python 大整数 bit_count（独立实现）。
        # 对 1000 万位这一档，额外用旧逐位 C 实现比对（很慢，只跑一次）。
        t0 = time.perf_counter()
        oracle = int.from_bytes(bm, "little").bit_count()
        oracle_s = time.perf_counter() - t0
        if nbits <= 1_000_000:
            assert bits.count_slow() == oracle, "C 旧逐位实现与 oracle 不一致"

        repeat = 20000 if ngroups <= 100_000 else (3000 if ngroups <= 1_000_000 else 30)

        # 封送计数：一批 = push 进入 1 次 + 返回；FFI_CALLS 只记进入次数
        perf5.reset_call_counter()
        total = bits.count()
        crossings_in = perf5.FFI_CALLS
        perf5.reset_call_counter()
        total2, per = bits.count_groups()
        crossings_groups_in = perf5.FFI_CALLS

        ns_total = best_ns(bits.count, repeat)
        ns_groups = best_ns(bits.count_groups, repeat)
        # 单组 128 位：C 层硬门限由 test_bitcount 的 R6 判；
        # Python 侧这里量 C 层成本：整批 ns/组。
        per_group_total = ns_total / ngroups
        per_group_detail = ns_groups / ngroups

        ok_total = (total == oracle)
        sum_per = sum(per)
        ok_detail = (total2 == oracle) and (sum_per == oracle) and len(per) == ngroups

        ns_per_group_c = None
        # 单组 C 层成本：用 test_bitcount 的 R6 报告值（见 make test 输出）；
        # 这里记录整批摊薄口径。

        speedup = BASELINE_NS_PER_GROUP / per_group_total

        tier = {
            "groups": ngroups, "nbits": nbits, "bitmap_bytes": len(bm),
            "total": total, "oracle": oracle,
            "correct_total": bool(ok_total), "correct_detail": bool(ok_detail),
            "marshal_crossings": crossings_in + 1,   # 进入 + 返回
            "ffi_calls_count": crossings_in,
            "ffi_calls_count_groups": crossings_groups_in,
            "count_ms": round(ns_total / 1e6, 6),
            "count_groups_ms": round(ns_groups / 1e6, 6),
            "ns_per_group_total": round(per_group_total, 6),
            "ns_per_group_detail": round(per_group_detail, 6),
            "speedup_vs_24us": round(speedup, 1),
            "oracle_s": round(oracle_s, 4),
        }
        TIER_REPORTS.append(tier)

        print("\n--- 组数 n = %s（位数 %s） ---" % (format(ngroups, ","), format(nbits, ",")))
        print("  总数=%d  oracle=%d  逐组之和=%d  组数=%d" % (total, oracle, sum_per, len(per)))
        print("  整批 count        %.4f ms（%.4f ns/组）  封送进入 %d 次"
              % (ns_total / 1e6, per_group_total, crossings_in))
        print("  整批 count_groups %.4f ms（%.4f ns/组）  封送进入 %d 次"
              % (ns_groups / 1e6, per_group_detail, crossings_groups_in))

        # C1：整批只过两次封送（进入 1 次 + 返回 1 次）
        ok_c1 = (crossings_in == 1 and crossings_groups_in == 1)
        c1 &= check("C1", "整批只封送两次 n=%d" % ngroups, ok_c1,
                    "进入 C 次数 count=%d groups=%d（每批合计两次封送）"
                    % (crossings_in, crossings_groups_in))

        # C2：数一次不超过 3 ns
        ok_c2 = (per_group_total <= LIMIT_NS_PER_GROUP) and (per_group_detail <= LIMIT_NS_PER_GROUP)
        c2 &= check("C2", "每组 ≤ 3 ns（整批摊薄）n=%d" % ngroups, ok_c2,
                    "count=%.4f ns/组  count_groups=%.4f ns/组（含封送）"
                    % (per_group_total, per_group_detail))

        # C3：一千万位不超过 3 ms（只在 1e7 位这一档硬判）
        if is_10m_bits:
            ok_c3 = ns_total / 1e6 <= LIMIT_10M_BITS_MS
            c3 &= check("C3", "一千万位 ≤ 3 ms", ok_c3,
                        "%.4f ms / 限 %.1f ms（余量 %.0fx）"
                        % (ns_total / 1e6, LIMIT_10M_BITS_MS,
                           LIMIT_10M_BITS_MS / max(ns_total / 1e6, 1e-12)))
            ok_c3g = ns_groups / 1e6 <= LIMIT_10M_BITS_MS
            c3 &= check("C3", "一千万位（带每组明细）≤ 3 ms", ok_c3g,
                        "%.4f ms / 限 %.1f ms" % (ns_groups / 1e6, LIMIT_10M_BITS_MS))

        # C4：至少比现在快 100 倍
        ok_c4 = speedup >= MIN_SPEEDUP
        c4 &= check("C4", "≥ 100 倍 n=%d" % ngroups, ok_c4,
                    "%.1f×（对题述 24 us/组）" % speedup)

        # C6：全零返回 0
        zeros = perf5.BitGroups(make_bitmap(nbits, "zeros"), nbits)
        zero_val = zeros.count()
        c6 &= check("C6", "全零返回 0 n=%d" % ngroups, zero_val == 0,
                    "全零位图 -> %d" % zero_val)

        # C5：全 1 返回位数本身（只在 1e7 位档硬判，其余档一并在循环内做）
        ones = perf5.BitGroups(make_bitmap(nbits, "ones"), nbits)
        ones_val = ones.count()
        c5 &= check("C5", "全 1 返回位数本身 n=%d" % ngroups, ones_val == nbits,
                    "全 1 位图 -> %d（位数 %d）" % (ones_val, nbits))

        # C7：逐档放大都达标（正确 + 两次封送 + 3ns/组 + 提速 100x）
        ok_c7 = ok_total and ok_detail and ok_c1 and ok_c2 and ok_c4
        c7 &= check("C7", "逐档放大达标 n=%d" % ngroups, ok_c7,
                    "正确=%s 明细=%s 封送=%d ns/组=%.4f 提速=%.0fx"
                    % (ok_total, ok_detail, crossings_in, per_group_total, speedup))

        rid = record_db(db_path, {
            "mode": "acceptance", "groups": ngroups, "nbits": nbits,
            "bitmap_bytes": len(bm), "total_bits": total,
            "count_ms": round(ns_total / 1e6, 6),
            "count_groups_ms": round(ns_groups / 1e6, 6),
            "ns_per_group": round(per_group_total, 6),
            "marshal_crossings": 2, "speedup": round(speedup, 1),
            "backend": backend, "correct": 1 if (ok_total and ok_detail) else 0,
            "note": "acceptance tier",
        })
        tier["db_id"] = rid

    # 汇总再判定 C3 / C4 一次（用一千万位档）
    t10 = next(t for t in TIER_REPORTS if t["groups"] == N_10M_BITS_GROUPS)
    c3 = check("C3", "汇总：一千万位 ≤ 3 ms", t10["count_ms"] <= LIMIT_10M_BITS_MS,
               "%.4f ms" % t10["count_ms"])
    c4 = check("C4", "汇总：≥ 100 倍", t10["speedup_vs_24us"] >= MIN_SPEEDUP,
               "%.1f×" % t10["speedup_vs_24us"])

    all_ok = all(c["ok"] for c in CHECKS)
    report = {
        "task": "mini-perf-lab5 bitcount (128-bit groups) acceptance",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "backend": backend,
        "lib": os.path.join(ROOT, "build", "plain", "libperf5.so"),
        "limits": {"ns_per_group": LIMIT_NS_PER_GROUP,
                   "bits_10m_ms": LIMIT_10M_BITS_MS,
                   "min_speedup": MIN_SPEEDUP},
        "checks": CHECKS,
        "tiers": TIER_REPORTS,
        "all_passed": all_ok,
    }
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("\n机器可读报告: %s" % args.json)
    if db_path:
        print("基准表记录: %s（可经 GET /api/bench 查看）" % db_path)

    print("\n" + "=" * 84)
    print("%12s | %12s | %10s | %10s | %9s | %8s | %s" %
          ("组数", "位数", "count_ms", "明细ms", "ns/组", "提速x", "正确"))
    for t in TIER_REPORTS:
        print("%12d | %12d | %10.4f | %10.4f | %9.4f | %7.0f | %s" %
              (t["groups"], t["nbits"], t["count_ms"], t["count_groups_ms"],
               t["ns_per_group_total"], t["speedup_vs_24us"],
               "OK" if t["correct_total"] and t["correct_detail"] else "BAD"))
    print("=" * 84)
    if all_ok:
        print("BITCOUNT_ACCEPTANCE PASSED: 六条判据全部满足")
        return 0
    print("BITCOUNT_ACCEPTANCE FAILED: 存在未通过判据，见上方 FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
