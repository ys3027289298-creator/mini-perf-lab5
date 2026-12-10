# -*- coding: utf-8 -*-
"""定时任务：把 compare_batch 原始批次按天、按批汇总进 compare_rollup。

部署（crontab 示例见 deploy/cron/compare-rollup.cron）：
    每小时跑一次：  7 * * * *  cd <repo> && python3 bench/rollup.py
    每天 00:17 跑：17 0 * * * cd <repo> && python3 bench/rollup.py

幂等：compare_rollup 以 day 为主键 ON CONFLICT 重算，重复执行结果不变。
也可手动：python3 bench/rollup.py [--json] [--db PATH]
server 的 GET /api/history 直接读 compare_rollup，前端“历史汇总”区展示。
"""
import argparse
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))
import compare_db  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None, help="覆盖基准库路径（默认 bench/compare.db 或 P5CMP_DB）")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出汇总结果")
    args = ap.parse_args()

    path = args.db or compare_db.DB_PATH
    if not os.path.exists(path):
        print("基准库不存在：%s（先跑 make accept 或通过 server 产生批次）" % path,
              file=sys.stderr)
        return 1
    conn = compare_db.connect(path)
    try:
        rows = compare_db.rebuild_rollup(conn)
        if args.json:
            print(json.dumps({"db": path, "days": rows}, ensure_ascii=False, indent=2))
        else:
            print("按批汇总完成：%s（%d 个时间桶）" % (path, len(rows)))
            print("%-12s %6s %8s %14s %6s %6s %12s %12s"
                  % ("day", "batches", "pairs", "total_bytes", "pass", "fail",
                     "best_us", "median_us"))
            for r in rows:
                print("%-12s %6d %8d %14d %6d %6d %12s %12s"
                      % (r["day"], r["batches"], r["pairs"], r["total_bytes"],
                         r["passed"], r["failed"],
                         ("%.2f" % r["e2e_min_us"]) if r["e2e_min_us"] is not None else "-",
                         ("%.2f" % r["e2e_med_us"]) if r["e2e_med_us"] is not None else "-"))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
