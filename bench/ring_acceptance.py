#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""环形缓冲全量验收 —— 八条判据，C 原生 + ctypes 双路径。

流程：
  1. 跑 build/<mode>/test_ring（C 原生计时与功能），读 JSON 报告；
  2. 用 ctypes 独立复验头部判据（cap8 推 100 万、1000 万、逐档 FIFO、读空失败）；
  3. 逐档基准行落 SQLite（server/data/ring_bench.db）：ring_bench / ring_check /
     ring_snapshot；
  4. 日志与 JSON 报告归档到对象存储（server/ring_objects.py，默认
     server/data/objects，可用 P5_OBJECT_STORE 改根）；
  5. 写 artifacts/ring_acceptance.json 与 artifacts/ring_baseline.md。

用法： python3 -I bench/ring_acceptance.py [--no-db] [--no-obj]
退出码：0 全部通过；1 有判据失败。
"""
import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))
sys.path.insert(0, os.path.join(ROOT, "server"))

LIMIT_NS = 15.0
HEADLINE_N = 1_000_000
TEN_MILLION = 10_000_000
LADDER = [8, 9, 10, 16, 31, 32, 63, 64, 127, 128,
          256, 1024, 4096, 65536, 262144, 1000000]

ART = os.path.join(ROOT, "artifacts")


def log(msg):
    print(msg, flush=True)


def ensure_build(lib_override):
    if lib_override and os.path.exists(lib_override):
        return lib_override
    so = os.path.join(ROOT, "build", "plain", "libperf5.so")
    if not os.path.exists(so):
        subprocess.run(["make", "-C", ROOT, "all"], check=True)
    return so


def run_c_suite(exe, report_path):
    t0 = time.perf_counter()
    proc = subprocess.run([exe, report_path], cwd=ROOT,
                          capture_output=True, text=True)
    wall_ms = (time.perf_counter() - t0) * 1e3
    with open(report_path, encoding="utf-8") as f:
        report = json.load(f)
    return proc, report, wall_ms


def ctypes_checks(perf5):
    """头部判据用 ctypes 独立复验（逐条 FFI，语义与线上读写路径一致）。"""
    out = {}

    # cap8 推 100 万：全成功、长度 8、窗口为最近 8 条
    r = perf5.ring(8)
    ok = 0
    for i in range(HEADLINE_N):
        ok += r.push(i)
    window = r.snapshot()
    out["headline"] = {
        "pushed": HEADLINE_N, "ok": ok, "failed": HEADLINE_N - ok,
        "len": r.len, "window": window,
        "order_ok": window == list(range(HEADLINE_N - 8, HEADLINE_N)),
    }

    # cap8 推 1000 万：零失败、尾部正确
    r = perf5.ring(8)
    fails = 0
    for i in range(TEN_MILLION):
        if not r.push(i):
            fails += 1
    tail = r.snapshot()
    out["ten_million"] = {
        "pushed": TEN_MILLION, "failures": fails, "len": r.len,
        "tail": tail, "tail_ok": tail == list(range(TEN_MILLION - 8, TEN_MILLION)),
    }

    # 推满覆盖最旧：cap4 推 10 条 -> 6..9
    r = perf5.ring(4)
    for i in range(10):
        r.push(i)
    out["overwrite"] = {"window": r.snapshot(), "ok": r.snapshot() == [6, 7, 8, 9]}

    # 读走一条长度减一
    r = perf5.ring(8)
    for i in range(5):
        r.push(i)
    steps = {"len_initial": r.len}
    steps["pop1"] = r.pop()
    steps["len_after_pop1"] = r.len
    steps["pop2"] = r.pop()
    steps["len_after_pop2"] = r.len
    steps["ok"] = (steps["len_initial"] == 5 and steps["pop1"] == 0 and
                   steps["len_after_pop1"] == 4 and steps["pop2"] == 1 and
                   steps["len_after_pop2"] == 3)
    out["len_after_pop"] = steps

    # 读空环返回失败
    r = perf5.ring(8)
    empty = r.pop()
    out["empty_pop"] = {"pop": empty, "ok": empty is None and r.len == 0}

    # 逐档放大：每档推 100 万，窗口应正好是最近 cap 条，顺序为升序
    ladder = []
    bad = []
    for cap in LADDER:
        r = perf5.ring(cap)
        ok = 0
        for i in range(HEADLINE_N):
            ok += r.push(i)
        want = list(range(HEADLINE_N - min(cap, HEADLINE_N), HEADLINE_N))
        win = r.snapshot()
        good = (ok == HEADLINE_N and r.len == min(cap, HEADLINE_N) and win == want)
        ladder.append({"cap": cap, "pushed": HEADLINE_N, "len": r.len,
                       "order_ok": good})
        if not good:
            bad.append(cap)
    out["ladder"] = {"tiers": ladder, "bad_caps": bad, "ok": not bad}
    return out


def build_markdown(report, ctypes_out, encode_meta, checks):
    lines = []
    lines.append("# p5_ring 环形缓冲 · 验收基准表")
    lines.append("")
    lines.append("生成时间：%s  " % report["generated_at"])
    lines.append("环境：%s / Python %s  " % (platform.platform(), platform.python_version()))
    lines.append("时限：单次 push/pop ≤ **%.0f ns**（C11 -O2 紧循环，"
                 "clock_gettime CLOCK_MONOTONIC，三轮取最优）。" % LIMIT_NS)
    lines.append("")
    lines.append("## 八条判据")
    lines.append("")
    lines.append("| 判据 | 结果 | 证据 |")
    lines.append("|---|:---:|---|")
    for c in checks:
        lines.append("| %s %s | %s | %s |" % (
            c["id"], c["name"], "✅ PASS" if c["ok"] else "❌ FAIL",
            c.get("detail", "").replace("|", "\\|")))
    lines.append("")
    lines.append("## 容量逐档基准（C 原生）")
    lines.append("")
    lines.append("| cap | 推入 | 成功 | 顺序 | push ns | pop ns | ≤%.0fns |"
                 % LIMIT_NS)
    lines.append("|---:|---:|---:|:---:|---:|---:|:---:|")
    for t in report["tiers"]:
        lines.append("| %d | %d | %d | %s | %.3f | %.3f | %s |" % (
            t["cap"], t["pushes"], t["push_ok"], "OK" if t["order_ok"] else "BAD",
            t["push_ns"], t["pop_ns"], "✅" if t["gate"] else "❌"))
    lines.append("")
    lines.append("最坏值：push %.3f ns、pop %.3f ns，相对 %.0f ns 门限余量 %.1f× / %.1f×。"
                 % (report["worst_push_ns"], report["worst_pop_ns"], LIMIT_NS,
                    LIMIT_NS / max(report["worst_push_ns"], 1e-9),
                    LIMIT_NS / max(report["worst_pop_ns"], 1e-9)))
    lines.append("")
    h = ctypes_out["headline"]
    lines.append("## ctypes 复验")
    lines.append("")
    lines.append("- cap=8 逐条推 100 万：成功 **%d**、失败 %d、推后长度 %d，"
                 "窗口 `%d..%d` 顺序正确=%s，空 pop=None。"
                 % (h["ok"], h["failed"], h["len"], h["window"][0],
                    h["window"][-1], h["order_ok"]))
    t = ctypes_out["ten_million"]
    lines.append("- cap=8 逐条推 1000 万：失败 %d、尾部 `%d..%d` 正确=%s。"
                 % (t["failures"], t["tail"][0], t["tail"][-1], t["tail_ok"]))
    lines.append("- cap4 推 10：窗口 %s。" % ctypes_out["overwrite"]["window"])
    lines.append("")
    lines.append("## 归档")
    lines.append("")
    lines.append("- 基准表：`server/data/ring_bench.db`（ring_bench / ring_check / "
                 "ring_snapshot）")
    if encode_meta:
        lines.append("- 对象存储：`%s`" % encode_meta["store"])
        for o in encode_meta["objects"]:
            lines.append("  - `%s`（%d B，sha256 %s…）"
                         % (o["key"], o["bytes"], o["sha256"][:12]))
    lines.append("")
    lines.append("## 复现")
    lines.append("")
    lines.append("```bash")
    lines.append("make test     # C 契约 + 八条判据（plain/asan 均可）")
    lines.append("make accept   # 本脚本：C + ctypes + SQLite 基准表 + 对象存储")
    lines.append("make serve    # 环深看板 + /api/rings /api/bench + 日志对象列表")
    lines.append("```")
    lines.append("")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lib", help="libperf5.so 路径（默认 build/plain）")
    ap.add_argument("--mode", default="plain")
    ap.add_argument("--no-db", action="store_true")
    ap.add_argument("--no-obj", action="store_true")
    args = ap.parse_args()

    so = ensure_build(args.lib)
    os.makedirs(ART, exist_ok=True)
    exe = os.path.join(ROOT, "build", args.mode, "test_ring")
    if not os.path.exists(exe):
        subprocess.run(["make", "-C", ROOT, "all"], check=True)

    import perf5
    import ring_db
    from ring_objects import ObjectStore

    run_id = ring_db.new_run_id()
    c_report = os.path.join(ART, "ring_c_report.json")
    log("[accept] run_id=%s  C 套件 ..." % run_id)
    proc, report, wall_ms = run_c_suite(exe, c_report)
    log(proc.stdout.rstrip())
    log("[accept] C 套件 rc=%d wall=%.0f ms" % (proc.returncode, wall_ms))

    log("[accept] ctypes 独立复验 ...")
    t0 = time.perf_counter()
    ctypes_out = ctypes_checks(perf5)
    ctypes_ms = (time.perf_counter() - t0) * 1e3
    h = ctypes_out["headline"]
    log("[accept] ctypes cap8 1M ok=%d window=%s" % (h["ok"], h["window"]))
    log("[accept] ctypes 10M failures=%d" % ctypes_out["ten_million"]["failures"])

    # 合并判据：C 报告为主，ctypes 复验作为独立确认
    checks = []
    def add(cid, name, ok, detail):
        checks.append({"id": cid, "name": name, "ok": bool(ok), "detail": detail})

    c_ok = {c["id"]: c["ok"] for c in report["checks"]}
    add("R0", "C 原生套件 rc==0 且报告 all_passed", proc.returncode == 0 and
        report["all_passed"], "rc=%d all_passed=%s wall=%.0fms" %
        (proc.returncode, report["all_passed"], wall_ms))
    add("R1", "cap8 推 100 万全部成功", c_ok["R1"] and
        h["ok"] == HEADLINE_N and h["failed"] == 0 and h["len"] == 8,
        "C=%s；ctypes ok=%d fail=%d len=%d" % (c_ok["R1"], h["ok"],
                                              h["failed"], h["len"]))
    ov = ctypes_out["overwrite"]
    add("R2", "推满后覆盖最旧一条", c_ok["R2"] and ov["ok"],
        "cap4 推10 窗口=%s" % ov["window"])
    add("R3", "读出顺序与推入顺序一致（最近 8 条 FIFO）", c_ok["R3"] and
        h["order_ok"] and ctypes_out["ten_million"]["tail_ok"],
        "窗口=%d..%d order=%s" % (h["window"][0], h["window"][-1], h["order_ok"]))
    lp = ctypes_out["len_after_pop"]
    add("R4", "读走一条长度减一", c_ok["R4"] and lp["ok"], str(lp))
    add("R5", "push/pop 单次各 ≤ 15 ns", c_ok["R5"],
        "C 最坏 push=%.3f pop=%.3f ns（限 %.0f）" %
        (report["worst_push_ns"], report["worst_pop_ns"], LIMIT_NS))
    t = ctypes_out["ten_million"]
    add("R6", "连续推 1000 万次零失败", c_ok["R6"] and t["failures"] == 0
        and t["tail_ok"], "C=%s；ctypes failures=%d" % (c_ok["R6"], t["failures"]))
    add("R7", "容量 8..100 万逐档放大都达标", c_ok["R7"] and
        ctypes_out["ladder"]["ok"], "C 16 档；ctypes 坏档=%s" %
        (ctypes_out["ladder"]["bad_caps"] or "无"))
    ep = ctypes_out["empty_pop"]
    add("R8", "读空环返回失败", c_ok["R8"] and ep["ok"], "空 pop=%r" % ep["pop"])

    all_ok = all(c["ok"] for c in checks)

    # 落 SQLite
    db_path = None
    if not args.no_db:
        con = ring_db.connect()
        for tier in report["tiers"]:
            ring_db.insert_bench(con, run_id, "c", {
                "cap": tier["cap"], "pushes": tier["pushes"],
                "push_ok": tier["push_ok"],
                "push_failed": tier["pushes"] - tier["push_ok"],
                "len_after": min(tier["cap"], tier["pushes"]),
                "order_ok": tier["order_ok"], "push_ns": tier["push_ns"],
                "pop_ns": tier["pop_ns"], "limit_ns": LIMIT_NS,
                "gate_ok": tier["gate"]})
        for tier in ctypes_out["ladder"]["tiers"]:
            ring_db.insert_bench(con, run_id, "ctypes", {
                "cap": tier["cap"], "pushes": tier["pushed"],
                "push_ok": tier["pushed"], "push_failed": 0,
                "len_after": tier["len"], "order_ok": tier["order_ok"],
                "push_ns": None, "pop_ns": None, "limit_ns": LIMIT_NS,
                "gate_ok": tier["order_ok"]})
        for c in checks:
            ring_db.insert_check(con, run_id, c)
        ring_db.insert_snapshot(con, run_id, 8, h["window"])
        con.commit()
        nrows = con.execute("SELECT COUNT(*) FROM ring_bench WHERE run_id=?",
                            (run_id,)).fetchone()[0]
        con.close()
        db_path = ring_db.DB_PATH
        log("[accept] SQLite 落库 %s run_id=%s 行数=%d" % (db_path, run_id, nrows))

    # 对象存储归档
    obj_meta = None
    if not args.no_obj:
        store = ObjectStore()
        day = time.strftime("%Y/%m/%d")
        prefix = "%s/%s/%s" % (day, run_id, "logs")
        log_path = os.path.join(ART, "ring_c_run.log")
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(proc.stdout)
        acc_log = os.path.join(ART, "ring_accept_run.log")
        with open(acc_log, "w", encoding="utf-8") as f:
            f.write("run_id=%s rc=%d wall_ms=%.1f ctypes_ms=%.1f all_passed=%s\n"
                    % (run_id, proc.returncode, wall_ms, ctypes_ms, all_ok))
        objs = [
            store.put_json("%s/%s/ring_c_report.json" % (day, run_id), report,
                           run_id=run_id, kind="c-report"),
            store.put_file("%s/ring_c_run.log" % prefix, log_path,
                           run_id=run_id, kind="c-log"),
            store.put_file("%s/ring_accept_run.log" % prefix, acc_log,
                           run_id=run_id, kind="accept-log"),
        ]
        obj_meta = {"store": store.root, "objects": objs}
        log("[accept] 对象存储归档 %d 个对象 -> %s" % (len(objs), store.root))

    # 结果文件
    result = {
        "task": "p5_ring overwrite-oldest acceptance",
        "run_id": run_id,
        "generated_at": report["generated_at"],
        "python": platform.python_version(),
        "platform": platform.platform(),
        "lib": so,
        "limit_ns": LIMIT_NS,
        "checks": checks,
        "c_tiers": report["tiers"],
        "c_worst": {"push_ns": report["worst_push_ns"],
                    "pop_ns": report["worst_pop_ns"]},
        "ctypes": ctypes_out,
        "db_path": db_path,
        "object_store": obj_meta,
        "all_passed": all_ok,
    }
    with open(os.path.join(ART, "ring_acceptance.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(os.path.join(ART, "ring_baseline.md"), "w", encoding="utf-8") as f:
        f.write(build_markdown(report, ctypes_out, obj_meta, checks))

    for c in checks:
        log("[%s] %s %s | %s" % ("PASS" if c["ok"] else "FAIL",
                                 c["id"], c["name"], c["detail"]))
    log("[accept] all_passed=%s" % all_ok)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
