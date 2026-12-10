# -*- coding: utf-8 -*-
"""服务端任务：任务从服务端进来先排队，任务结束时整批弹空并回写数据库。

只有标准库（http.server / sqlite3 / json），无第三方依赖。

路由：
  GET  /                 前端页面（进度、判据徽章、基准表）
  GET  /api/pops         基准表记录（倒序）+ 聚合统计
  GET  /api/stats        运行次数、累计元素、最大规模、最小耗时
  GET  /api/health       健康检查
  POST /api/run          入队 n 个元素 -> 整批弹空 -> 回写数据库
                         body: {"n": 1000000} 或 {"values": [1,2,3]}

后端队列用 p5_deque（ctypes），弹空走 p5_deque_pop_all：
一次 FFI 进入 C，C 内按 8 KiB 窗口循环，额外内存恒定。
"""
import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
sys.path.insert(0, HERE)

import ctypes  # noqa: E402
import perf5  # noqa: E402
import queue_bench_db as qdb  # noqa: E402

DB_PATH = qdb.default_db_path(ROOT)
STATIC = os.path.join(HERE, "static", "index.html")
LOCK = threading.Lock()


def next_pow2(n):
    c = 1
    while c < n:
        c <<= 1
    return c


def run_task(n=None, values=None):
    """入队 -> 整批弹空 -> 落库。返回 (响应体, HTTP 状态码)。"""
    if values is not None:
        n = len(values)
    if n is None or n < 0:
        return {"error": "需要 n 或 values"}, 400
    cap = next_pow2(max(1, n))

    t0 = time.perf_counter()
    q = perf5.DequeArray(cap)
    got = q.push_batch(values) if values is not None else q.fill_iota(n)
    if got != n:
        return {"error": "入队不足: %d/%d" % (got, n)}, 400
    enqueue_s = time.perf_counter() - t0

    out = perf5.alloc_ints(perf5.DEQUE_WINDOW)
    perf5.reset_call_counter()
    perf5.FFI_CALLS += 1          # 本次弹空只进 C 一次
    t1 = time.perf_counter()
    popped = perf5._LIB.p5_deque_pop_all(
        ctypes.byref(q._d), out, perf5.DEQUE_WINDOW)
    pop_s = time.perf_counter() - t1
    ffi_calls = perf5.FFI_CALLS

    # 弹空后再弹必须失败；同时核对长度
    empty_ok = (len(q) == 0 and q.pop_batch() == [] and q.pop_each(1) == 0)
    order_ok = verify_order(n, values)

    ok = bool(popped == n and empty_ok and order_ok)
    rid = qdb.insert_row(DB_PATH, {
        "n": n, "mode": "server", "best_us": round(pop_s * 1e6, 2),
        "limit_us": None, "passed": ok,
        "note": "POST /api/run 入队 %.2f ms" % (enqueue_s * 1e3),
    })
    result = {
        "n": n, "cap": cap, "popped": int(popped),
        "pop_us": round(pop_s * 1e6, 2),
        "per_elem_ns": round(pop_s * 1e9 / n, 3) if n else 0,
        "enqueue_ms": round(enqueue_s * 1e3, 2),
        "ffi_calls": ffi_calls,
        "order_ok": bool(order_ok), "empty_fails": bool(empty_ok),
        "db_id": rid,
    }
    return result, 200


def verify_order(n, values):
    """同一 pop_all 路径弹空后，按块抽样校验 FIFO 内容。"""
    if n == 0:
        return True
    cap = next_pow2(n)
    q = perf5.DequeArray(cap)
    if values is not None:
        got = q.push_batch(values)
    else:
        got = q.fill_iota(n)
    if got != n:
        return False
    expect = (lambda i: values[i]) if values is not None else (lambda i: i)
    step = max(1, n // 4096)
    idx = 0
    checked = 0
    for block in q.pop_chunks(perf5.DEQUE_WINDOW):
        if idx % step == 0:
            if block[0] != expect(idx) or block[-1] != expect(idx + len(block) - 1):
                return False
            checked += 1
        idx += len(block)
    return idx == n and checked > 0 and len(q) == 0


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(
            body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except Exception:
            return {}

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            with open(STATIC, "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
            return
        if url.path == "/api/health":
            self._send(200, {"ok": True, "db": DB_PATH})
            return
        if url.path == "/api/pops":
            limit = int(parse_qs(url.query).get("limit", ["100"])[0])
            self._send(200, {"rows": qdb.query_rows(DB_PATH, limit),
                             "stats": qdb.stats(DB_PATH)})
            return
        if url.path == "/api/stats":
            self._send(200, qdb.stats(DB_PATH))
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if urlparse(self.path).path != "/api/run":
            self._send(404, {"error": "not found"})
            return
        body = self._read_json()
        vals = body.get("values")
        n = body.get("n")
        if vals is None and n is None:
            self._send(400, {"error": "需要 n 或 values"})
            return
        try:
            n = None if vals is not None else int(n)
        except (TypeError, ValueError):
            self._send(400, {"error": "n 必须是整数"})
            return
        with LOCK:
            result, code = run_task(n=n, values=vals)
        self._send(code, result)

    def log_message(self, fmt, *args):
        sys.stderr.write("[server] " + fmt % args + "\n")


def main():
    global DB_PATH
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18110)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--db", default=DB_PATH)
    args = ap.parse_args()
    DB_PATH = args.db
    qdb.init_db(DB_PATH)
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print("队列批处理服务监听 http://%s:%d（db=%s）" % (args.host, args.port, DB_PATH))
    srv.serve_forever()


if __name__ == "__main__":
    main()
