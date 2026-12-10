#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""环形缓冲看板服务（stdlib，无第三方依赖）。

路由：
  GET  /                     前端看板
  GET  /api/rings            每个环当前多深（按 cap 分组的最新一次基准）
  GET  /api/runs             历次验收运行
  GET  /api/ring/<run_id>    某次运行的分档明细 + 八条判据 + 窗口快照
  GET  /api/checks           最近一次运行的八条判据
  GET  /api/objects          对象存储里的日志/报告清单
  GET  /api/objects/<key>    取回一个对象正文
  POST /api/bench            同步触发一次验收（--allow-bench 时启用）

DB 默认 server/data/ring_bench.db，对象存储默认 server/data/objects，
均可用环境变量 P5_RING_DB / P5_OBJECT_STORE 覆盖。

用法：python3 server/ring_server.py [--port 8000] [--allow-bench]
"""
import argparse
import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_ROOT, "bench"))

import ring_db
from ring_objects import ObjectStore

DB_PATH = os.environ.get("P5_RING_DB", ring_db.DB_PATH)
INDEX = os.path.join(_HERE, "ring_index.html")
ALLOW_BENCH = False


def q(sql, args=()):
    import sqlite3
    con = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()


def runs():
    return q("SELECT run_id, MIN(created_at) AS created_at,"
             " COUNT(*) AS tiers, MIN(gate_ok) AS all_gate_ok"
             " FROM ring_bench GROUP BY run_id ORDER BY run_id DESC")


def latest_run():
    r = runs()
    return r[0]["run_id"] if r else None


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(
            body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        if path == "/":
            try:
                with open(INDEX, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                self._send(404, {"error": "前端页面缺失"})
            return
        if path == "/api/rings":
            run_id, depths = ring_db.ring_depths(_ro_conn())
            self._send(200, {"run_id": run_id, "rings": depths})
            return
        if path == "/api/runs":
            self._send(200, runs())
            return
        if path == "/api/checks":
            rid = url.query
            if not rid:
                rid = latest_run()
            self._send(200, q("SELECT cid, name, ok, detail FROM ring_check"
                              " WHERE run_id=? ORDER BY cid", (rid,)))
            return
        if path.startswith("/api/ring/"):
            rid = path.rsplit("/", 1)[-1]
            self._send(200, {
                "run_id": rid,
                "tiers": q("SELECT * FROM ring_bench WHERE run_id=? ORDER BY source, cap",
                           (rid,)),
                "checks": q("SELECT cid, name, ok, detail FROM ring_check"
                            " WHERE run_id=? ORDER BY cid", (rid,)),
                "snapshot": q("SELECT cap, seq, value FROM ring_snapshot"
                              " WHERE run_id=? ORDER BY cap, seq", (rid,)),
            })
            return
        if path == "/api/objects":
            store = ObjectStore()
            self._send(200, {"root": store.root, "objects": store.list()})
            return
        if path.startswith("/api/objects/"):
            key = path[len("/api/objects/"):]
            store = ObjectStore()
            try:
                data = store.get_bytes(key)
            except (OSError, ValueError):
                self._send(404, {"error": "对象不存在"}); return
            ctype = "application/octet-stream"
            try:
                ctype = store.get_json(key + ".meta.json").get("content_type", ctype)
            except Exception:
                pass
            self._send(200, data, ctype)
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if urlparse(self.path).path != "/api/bench":
            self._send(404, {"error": "not found"}); return
        if not ALLOW_BENCH:
            self._send(403, {"error": "服务以只读模式启动；用 --allow-bench 开启"}); return
        proc = subprocess.run(
            [sys.executable, "-I", os.path.join(_ROOT, "bench", "ring_acceptance.py")],
            cwd=_ROOT, capture_output=True, text=True)
        self._send(200 if proc.returncode == 0 else 500,
                   {"rc": proc.returncode, "stdout": proc.stdout[-4000:],
                    "stderr": proc.stderr[-2000:]})

    def log_message(self, fmt, *args):
        sys.stderr.write("[ring-server] " + fmt % args + "\n")


_CONN = None


def _ro_conn():
    """ring_db.ring_depths 需要连接；这里复用只读连接。"""
    global _CONN
    if _CONN is None:
        import sqlite3
        if not os.path.exists(DB_PATH):
            _CONN = ring_db.connect(DB_PATH)
        else:
            _CONN = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True)
            _CONN.row_factory = sqlite3.Row
    return _CONN


def main():
    global ALLOW_BENCH
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--allow-bench", action="store_true")
    args = ap.parse_args()
    ALLOW_BENCH = args.allow_bench
    if not os.path.exists(DB_PATH):
        print("提示：%s 不存在，先跑 make accept" % DB_PATH, file=sys.stderr)
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print("环深看板 http://%s:%d  (只读%s)" %
          (args.host, args.port, "" if ALLOW_BENCH else "，POST /api/bench 关闭"))
    srv.serve_forever()


if __name__ == "__main__":
    main()
