#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LRU 缓存服务端：在读写路径上使用 p5_lru（C/ctypes 哈希+链表实现）。

接口：
  GET  /                      前端页面（本地立刻跑一轮基准并展示，服务端按请求触发）
  GET  /api/health            健康检查 / 库与数据库路径
  GET  /api/bench?limit=100   读取 lru_bench 基准表（按时间倒序）
  GET  /api/stats             基准表聚合统计
  POST /api/put               放一批键值并落基准表
       body: {"n": 10000, "cap": 32000}    确定性序列（默认 n=10000，cap=32000）
       或:   {"keys": [...], "vals": [...], "cap": 32000}   调用方给定批次

每次 POST 走与验收相同的整批路径：put_many（进一次封送）+ get_many（出一次封送），
全量比对值后把批大小 / 单次放/取耗时 / 命中与淘汰数 / 额外内存比写入 SQLite。

仅依赖 Python 标准库；启动： python3 server/lru_server.py --port 18081
"""
import argparse
import array
import json
import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
sys.path.insert(0, HERE)

MAX_BATCH = 2_000_000
LIMIT_10K_NS = 8.0
LIMIT_32K_NS = 20.0
MAX_AUX_RATIO = 1.0


def ensure_native_lib():
    so = os.path.join(ROOT, "build", "plain", "libperf5.so")
    if not os.path.exists(so):
        print("[lru-server] 未找到 %s，执行 make 构建 ..." % so, flush=True)
        subprocess.run(["make", "-C", ROOT, "build/plain/libperf5.so"], check=True)
    import perf5  # noqa: E402
    return perf5


perf5 = ensure_native_lib()
import lru_bench_db as ldb  # noqa: E402

DB_PATH = ldb.default_db_path(ROOT)
STATIC_INDEX = os.path.join(HERE, "static", "index.html")


def build_batch(payload):
    """返回 (keys, vals, cap, error)。"""
    cap = payload.get("cap", 32000)
    try:
        cap = int(cap)
    except (TypeError, ValueError):
        return None, None, 0, {"error": "cap 必须是整数"}
    if cap < 1:
        return None, None, 0, {"error": "cap 必须 >= 1"}
    if "keys" in payload and payload["keys"] is not None:
        keys = payload["keys"]
        vals = payload.get("vals")
        if not isinstance(keys, list) or not isinstance(vals, list):
            return None, None, 0, {"error": "keys/vals 必须是 JSON 数组"}
        if len(keys) != len(vals):
            return None, None, 0, {"error": "keys 与 vals 长度不一致"}
        if len(keys) > MAX_BATCH:
            return None, None, 0, {"error": "批次超过上限 %d" % MAX_BATCH}
        try:
            ka = array.array("i", keys)
            va = array.array("i", vals)
        except (OverflowError, TypeError) as exc:
            return None, None, 0, {"error": "keys/vals 必须是 32 位有符号整数: %s" % exc}
        return ka, va, cap, None
    n = payload.get("n", 10000)
    try:
        n = int(n)
    except (TypeError, ValueError):
        return None, None, 0, {"error": "n 必须是整数"}
    if n < 1 or n > MAX_BATCH:
        return None, None, 0, {"error": "n 需在 [1, %d]" % MAX_BATCH}
    ka = array.array("i", (i * 3 + 17 for i in range(n)))
    va = array.array("i", (i * 7 + 1 for i in range(n)))
    return ka, va, cap, None


def _time_batch(keys, vals, cap):
    """新建一个缓存、整批放入、整批取回；返回 (put_ns, get_ns, hits, order_ok, stats, aux, table)。

    计时区间只有 C 层整批循环（python 侧一次 FFI、C 内 n 次）。首个批次的
    页错误 / 分配器冷启动成本用重复多轮取最优摊掉，与验收口径一致。

    一致性只校验“批次结束后仍应存活”的那一段：put 按顺序处理，容量 cap 的
    LRU 最后一定保留最后 min(n,cap) 个不同键，之前的已被淘汰、取不回是预期行为。
    同一批次内的键互不相同（n 模式）或由调用方保证，这里按位置取后缀校验。
    """
    n = max(len(keys), 1)
    keep = min(n, cap)
    best_put = best_get = 1e18
    hits = 0
    order_ok = False
    stats = {"evictions": 0}
    aux = table = 0
    for _ in range(3):
        c = perf5.LRU(cap)
        try:
            t0 = time.perf_counter_ns()
            c.put_many(keys, vals)
            put_ns = (time.perf_counter_ns() - t0) / n
            t0 = time.perf_counter_ns()
            h, out = c.get_many(keys)
            get_ns = (time.perf_counter_ns() - t0) / n
            best_put = min(best_put, put_ns)
            best_get = min(best_get, get_ns)
            hits = h
            order_ok = (out[n - keep:] == vals[n - keep:])
            stats = c.stats
            aux = c.aux_bytes
            table = c.table_bytes
        finally:
            c.close()
    return best_put, best_get, hits, order_ok, stats, aux, table


def run_put(payload, db_path, mode="api_batch"):
    keys, vals, cap, err = build_batch(payload)
    if err:
        return 400, err
    n = len(keys)

    put_ns, get_ns, hits, order_ok, stats, aux_bytes, table_bytes = \
        _time_batch(keys, vals, cap)
    ratio = aux_bytes / max(table_bytes, 1)
    limit_ns = LIMIT_32K_NS if cap >= 32000 else LIMIT_10K_NS
    passed = (put_ns <= limit_ns) and (ratio <= MAX_AUX_RATIO) and order_ok

    row = {
        "mode": mode, "cap": cap, "batch": n,
        "ns_per_put": round(put_ns, 3), "ns_per_get": round(get_ns, 3),
        "limit_ns": limit_ns,
        "hits": int(hits), "misses": int(n - hits),
        "evictions": int(stats["evictions"]),
        "aux_bytes": int(aux_bytes), "table_bytes": int(table_bytes),
        "aux_ratio": round(ratio, 4),
        "order_ok": bool(order_ok), "passed": bool(passed),
        "note": "POST /api/put",
    }
    row_id = ldb.insert_row(db_path, row)
    row["id"] = row_id
    row["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    row["criteria"] = {
        "put_within_limit": put_ns <= limit_ns,
        "aux_le_table": ratio <= MAX_AUX_RATIO,
        "values_consistent": bool(order_ok),
    }
    return 200, row


class LruHandler(BaseHTTPRequestHandler):
    server_version = "p5lru-bench/1.0"
    db_path = DB_PATH

    def log_message(self, fmt, *args):
        sys.stderr.write("[lru-server] %s - %s\n" % (
            time.strftime("%H:%M:%S"), fmt % args))

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path, content_type):
        try:
            with open(path, "rb") as f:
                body = f.read()
        except OSError:
            self._send_json({"error": "页面文件缺失: %s" % path}, 500)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            self._send_file(STATIC_INDEX, "text/html; charset=utf-8")
            return
        if path == "/api/health":
            self._send_json({
                "ok": True, "service": "p5-lru-bench",
                "lib": os.path.join(ROOT, "build", "plain", "libperf5.so"),
                "db": self.db_path,
                "limits": {"put_10k_ns": LIMIT_10K_NS, "put_32k_ns": LIMIT_32K_NS,
                           "max_aux_ratio": MAX_AUX_RATIO},
            })
            return
        if path == "/api/bench":
            qs = parse_qs(parsed.query)
            limit = int(qs.get("limit", ["100"])[0])
            try:
                rows = ldb.list_rows(self.db_path, limit=limit)
                stats = ldb.stats(self.db_path)
            except Exception as exc:
                self._send_json({"error": "读取基准表失败: %r" % exc}, 500)
                return
            self._send_json({"rows": rows, "stats": stats})
            return
        if path == "/api/stats":
            try:
                self._send_json(ldb.stats(self.db_path))
            except Exception as exc:
                self._send_json({"error": "%r" % exc}, 500)
            return
        self._send_json({"error": "not found", "path": path}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/put":
            self._send_json({"error": "not found", "path": parsed.path}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                raise ValueError("请求体必须是 JSON 对象")
        except (ValueError, UnicodeDecodeError) as exc:
            self._send_json({"error": "JSON 解析失败: %s" % exc}, 400)
            return
        try:
            status, obj = run_put(payload, self.db_path)
        except MemoryError:
            self._send_json({"error": "内存不足，批次过大"}, 507)
            return
        except Exception as exc:
            self._send_json({"error": "推送失败: %r" % exc}, 500)
            raise
        self._send_json(obj, status)


def main():
    ap = argparse.ArgumentParser(description="p5_lru 缓存基准服务")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18081)
    ap.add_argument("--db", default=DB_PATH, help="SQLite 基准表路径")
    args = ap.parse_args()

    LruHandler.db_path = args.db
    ldb.init_db(args.db)
    httpd = ThreadingHTTPServer((args.host, args.port), LruHandler)
    url = "http://%s:%d/" % ("127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host,
                             args.port)
    print("[lru-server] p5_lru 基准服务已启动", flush=True)
    print("[lru-server] 前端页面: %s" % url, flush=True)
    print("[lru-server] 接口:      GET  /api/bench?limit=100", flush=True)
    print("[lru-server] 放一批:    POST /api/put  {\"n\": 10000, \"cap\": 32000}", flush=True)
    print("[lru-server] 基准表:    %s" % args.db, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[lru-server] 收到中断，退出", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
