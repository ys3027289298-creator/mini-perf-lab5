#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""动态数组服务端：在读写路径上使用 p5_vec（C/ctypes 几何扩容实现）。

接口：
  GET  /                     前端页面（每次推了多少、扩容次数、耗时的基准表视图）
  GET  /api/health           健康检查 / 库与数据库路径
  GET  /api/bench?limit=100  读取 vec_bench 基准表（按时间倒序）
  GET  /api/stats            基准表聚合统计
  POST /api/push             推一批元素并落基准表
       body: {"n": 100000}                确定性序列 0..n-1（验收逐档用）
       或:   {"values": [0, 1, 2, ...]}  推调用方给定的 int 批次

每次 POST 走与验收相同的两次批量封送：push_many（进）+ to_array（出），
全量比对顺序后把 batch_size / grows / 耗时 / 堆占比写入 SQLite vec_bench 表。

仅依赖 Python 标准库；启动： python3 server/vec_server.py --port 18080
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

MAX_TIER_N = 20_000_000      # n= 方式允许的最大批次（验收最大档 1000 万）
MAX_VALUES_N = 2_000_000     # values= 内联方式的保护上限
LIMIT_100K_MS = 10.0
LIMIT_10M_MS = 2000.0
MAX_GROWS = 30
MAX_HEAP_RATIO = 2.0


def ensure_native_lib():
    so = os.path.join(ROOT, "build", "plain", "libperf5.so")
    if not os.path.exists(so):
        print("[vec-server] 未找到 %s，执行 make 构建 ..." % so, flush=True)
        subprocess.run(["make", "-C", ROOT, "build/plain/libperf5.so"], check=True)
    import perf5  # noqa: E402
    return perf5


perf5 = ensure_native_lib()
import vec_bench_db as vdb  # noqa: E402

DB_PATH = vdb.default_db_path(ROOT)
STATIC_INDEX = os.path.join(HERE, "static", "index.html")


def build_source(payload):
    """从请求体构造连续 array('i')；返回 (src, batch_size, error)。"""
    if "n" in payload and payload["n"] is not None:
        try:
            n = int(payload["n"])
        except (TypeError, ValueError):
            return None, 0, {"error": "n 必须是整数"}
        if n < 1:
            return None, 0, {"error": "n 必须 >= 1"}
        if n > MAX_TIER_N:
            return None, 0, {"error": "n 超过上限 %d" % MAX_TIER_N}
        return array.array("i", range(n)), n, None
    values = payload.get("values")
    if values is None:
        return None, 0, {"error": "请求体需要 n 或 values"}
    if not isinstance(values, list):
        return None, 0, {"error": "values 必须是 JSON 数组"}
    if len(values) > MAX_VALUES_N:
        return None, 0, {"error": "values 长度超过上限 %d" % MAX_VALUES_N}
    try:
        src = array.array("i", values)
    except (OverflowError, TypeError) as exc:
        return None, 0, {"error": "values 必须全部是 32 位有符号整数: %s" % exc}
    return src, len(src), None


def run_push(payload, db_path):
    """执行一次整批推送 + 全量校验 + 落库，返回可 JSON 化的结果 dict。"""
    src, n, err = build_source(payload)
    if err:
        return 400, err

    v = perf5.VecArray()
    try:
        t0 = time.perf_counter()
        pushed = v.push_many(src)
        push_ms = (time.perf_counter() - t0) * 1e3

        t0 = time.perf_counter()
        dst = v.to_array()
        out_ms = (time.perf_counter() - t0) * 1e3

        t0 = time.perf_counter()
        order_ok = (dst == src)
        compare_ms = (time.perf_counter() - t0) * 1e3

        heap_bytes = v.heap_bytes
        input_bytes = n * 4
        ratio = heap_bytes / float(input_bytes) if input_bytes else 0.0
        crossings = v.marshal_crossings
        grows = v.grows
        cap = v.cap
        length = v.len
    finally:
        v.close()

    total_ms = push_ms + out_ms + compare_ms
    criteria = {
        "marshal_crossings_eq_2": crossings == 2,
        "order_ok": bool(order_ok),
        "grows_le_30": grows <= MAX_GROWS,
        "heap_ratio_le_2": ratio <= MAX_HEAP_RATIO + 1e-9,
        "push_100k_le_10ms": (n != 100_000) or (push_ms <= LIMIT_100K_MS),
        "push_10m_le_2s": (n != 10_000_000) or (push_ms <= LIMIT_10M_MS),
    }
    row = {
        "mode": "api_batch", "batch_size": n, "pushed": pushed,
        "len": length, "cap": cap, "grows": grows,
        "marshal_crossings": crossings,
        "push_ms": round(push_ms, 4),
        "verify_ms": round(out_ms + compare_ms, 4),
        "elapsed_ms": round(total_ms, 4),
        "order_ok": order_ok, "heap_bytes": heap_bytes,
        "input_bytes": input_bytes, "heap_ratio": round(ratio, 4),
        "note": "POST /api/push",
    }
    row_id = vdb.insert_row(db_path, row)
    row["id"] = row_id
    row["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    row["criteria"] = criteria
    row["all_criteria_met"] = all(criteria.values())
    return 200, row


class VecHandler(BaseHTTPRequestHandler):
    server_version = "p5vec-bench/1.0"
    db_path = DB_PATH

    def log_message(self, fmt, *args):
        sys.stderr.write("[vec-server] %s - %s\n" % (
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
                "ok": True, "service": "p5-vec-bench",
                "lib": os.path.join(ROOT, "build", "plain", "libperf5.so"),
                "db": self.db_path,
                "limits": {"n_100k_ms": LIMIT_100K_MS, "n_10m_ms": LIMIT_10M_MS,
                           "max_grows": MAX_GROWS, "max_heap_ratio": MAX_HEAP_RATIO},
            })
            return
        if path == "/api/bench":
            qs = parse_qs(parsed.query)
            limit = int(qs.get("limit", ["100"])[0])
            try:
                rows = vdb.list_rows(self.db_path, limit=limit)
                stats = vdb.stats(self.db_path)
            except Exception as exc:
                self._send_json({"error": "读取基准表失败: %r" % exc}, 500)
                return
            self._send_json({"rows": rows, "stats": stats})
            return
        if path == "/api/stats":
            try:
                self._send_json(vdb.stats(self.db_path))
            except Exception as exc:
                self._send_json({"error": "%r" % exc}, 500)
            return
        self._send_json({"error": "not found", "path": path}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/push":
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
            status, obj = run_push(payload, self.db_path)
        except MemoryError:
            self._send_json({"error": "内存不足，批次过大"}, 507)
            return
        except Exception as exc:
            self._send_json({"error": "推送失败: %r" % exc}, 500)
            raise
        self._send_json(obj, status)


def main():
    ap = argparse.ArgumentParser(description="p5_vec 动态数组基准服务")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18080)
    ap.add_argument("--db", default=DB_PATH, help="SQLite 基准表路径")
    args = ap.parse_args()

    VecHandler.db_path = args.db
    vdb.init_db(args.db)
    httpd = ThreadingHTTPServer((args.host, args.port), VecHandler)
    url = "http://%s:%d/" % ("127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host,
                             args.port)
    print("[vec-server] p5_vec 基准服务已启动", flush=True)
    print("[vec-server] 前端页面: %s" % url, flush=True)
    print("[vec-server] 接口:      GET  /api/bench?limit=100", flush=True)
    print("[vec-server] 推送:      POST /api/push  {\"n\": 100000}", flush=True)
    print("[vec-server] 基准表:    %s" % args.db, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[vec-server] 收到中断，退出", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
