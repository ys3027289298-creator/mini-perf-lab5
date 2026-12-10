# -*- coding: utf-8 -*-
"""基准查询服务：前端按接口显示每批拷了多大。

只读路由：
  GET /                 前端页面
  GET /api/runs         历次基准运行
  GET /api/latest       最近一次运行的分档明细（每批大小、耗时、封送、正确性）
  GET /api/ab?run_id=   A/B 对照（整批 vs 逐块）
管理路由：
  POST /api/bench       触发一次全量基准（同步跑完返回新 run_id）

用法：python3 server/server.py [--port 8000]
"""
import argparse
import json
import os
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "bench"))
DB_PATH = os.path.join(_ROOT, "bench", "benchmarks.db")


def query(sql, args=()):
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute(sql, args).fetchall()]
    con.close()
    return rows


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(
            body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            with open(os.path.join(_HERE, "index.html"), "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
            return
        if url.path == "/api/runs":
            self._send(200, query("SELECT * FROM bench_run ORDER BY created_at DESC"))
            return
        if url.path == "/api/latest":
            runs = query("SELECT run_id FROM bench_run ORDER BY created_at DESC LIMIT 1")
            if not runs:
                self._send(404, {"error": "尚无基准数据，先跑 make bench"}); return
            rid = runs[0]["run_id"]
            self._send(200, {
                "run": query("SELECT * FROM bench_run WHERE run_id=?", (rid,))[0],
                "rows": query("SELECT * FROM bench_copy WHERE run_id=? "
                              "ORDER BY size_bytes, variant", (rid,)),
            })
            return
        if url.path == "/api/ab":
            qs = parse_qs(url.query)
            rid = qs.get("run_id", [None])[0]
            if rid is None:
                rid = query("SELECT run_id FROM bench_run "
                            "ORDER BY created_at DESC LIMIT 1")[0]["run_id"]
            self._send(200, query("SELECT * FROM bench_ab WHERE run_id=? "
                                  "ORDER BY path", (rid,)))
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if urlparse(self.path).path != "/api/bench":
            self._send(404, {"error": "not found"}); return
        # 延迟导入，避免只读场景也拉起基准依赖
        import bench
        run_id, rows, ab = bench.run_all()
        self._send(200, {"run_id": run_id, "rows": rows, "ab": ab})

    def log_message(self, fmt, *args):
        sys.stderr.write("[server] " + fmt % args + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    if not os.path.exists(DB_PATH):
        print("提示：bench/benchmarks.db 不存在，先 make bench 生成", file=sys.stderr)
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"基准服务监听 http://{args.host}:{args.port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
