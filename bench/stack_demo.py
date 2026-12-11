#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""产品路径演示：用默认 SQLite（server/data/stack_tasks.db）与默认对象存储
（artifacts/object_store）跑一遍真实服务任务路径，留下可检查的深度与压弹记录。

不启动 HTTP（HTTP 契约由 tests/test_stack_server.py 覆盖）；直接驱动
StackService，便于 ``make demo`` 后人工查看：
  * sqlite3 server/data/stack_tasks.db 'select * from stack_interface;'
  * find artifacts/object_store -type f | head
  * 打开 server/static/index.html 并用 `make serve` 看实时页面

用法：python3 -I bench/stack_demo.py
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))
sys.path.insert(0, os.path.join(ROOT, "python"))

from stack_service import StackService, DEFAULT_DB, DEFAULT_OBJECT_DIR  # noqa: E402


def main():
    print("db        :", DEFAULT_DB)
    print("objectstore:", DEFAULT_OBJECT_DIR)
    svc = StackService()  # 默认三接口 ingest/parse/render；重启会按 pending 重建

    # 1) 三个接口各压一批（count 路径与 HTTP 一致，整批一次 FFI）
    for name, n, start in (("ingest", 120_000, 0),
                           ("parse", 37_000, 1_000_000),
                           ("render", 8_000, 2_000_000)):
        r = svc.push(name, range(start, start + n))
        print("push %-7s n=%-7d ok=%s depth=%-7d %.1f us record=%s"
              % (name, n, r["ok"], r["depth"], r.get("elapsed_us", 0),
                 os.path.basename(r["record_key"])))

    # 2) render 接口 LIFO 弹 3 个（应得到 2_007_999 / 2_007_998 / 2_007_997）
    r = svc.pop("render", 3)
    print("pop  render   k=3   order_match=%s head=%s record=%s"
          % (r["order_match"], [t["value"] for t in r["tasks"]],
             os.path.basename(r["record_key"])))

    # 3) parse 用 32KiB 窗口分块弹空（37000 / 8192 -> 5 块，5 条对象记录）
    r = svc.drain_windowed("parse", window=8192)
    print("drain parse   n=%-7d chunks=%d order_match=%s"
          % (r["popped"], r["chunks"], r["order_match"]))

    # 4) 一个小栈演示满栈拒绝（返回 0 / 409 语义）
    svc.open_stack("demo", 16, rebuild=False)
    r = svc.push("demo", range(20))
    print("push demo     n=20 cap=16 -> ok=%s accepted=%s rejected=%s depth=%d"
          % (r["ok"], r["accepted"], r["rejected"], r["depth"]))

    print("\n当前各接口深度：")
    for s in svc.stats():
        print("  %(stack)-7s depth=%(depth)-8d cap=%(capacity)-9d pending_db=%(pending_in_db)-8d "
              "consistent=%(consistent)s pushed=%(pushed)d popped=%(popped)d rejected=%(rejected)d "
              "records=%(records)d" % s)

    keys = svc.list_objects("stack-records")
    print("\n对象存储共 %d 个对象，示例：" % len(keys))
    for k in keys[:6]:
        print("  ", k)
    recs = svc.all_records(limit=8)
    print("\n最近记录索引：")
    for r in recs:
        print("  #%-4d %-7s %-12s count=%-7d key=%s"
              % (r["id"], r["stack_name"], r["op"], r["count"],
                 os.path.basename(r["object_key"] or "")))
    svc.close()
    print("\nDEMO OK：启动 `make serve` 后打开 http://127.0.0.1:8000/ 查看监控台。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
