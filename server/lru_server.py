#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""会话缓存服务端：在服务端会话读取路径上用 p5_lru（C/ctypes 哈希+链表实现）。

接口：
  GET  /                        前端页面（每个会话落在哪个槽、命中耗时、堆开销）
  GET  /api/health              健康检查 + 库/数据库路径
  GET  /api/sessions?limit=200  会话命中记录（倒序）
  GET  /api/slots               每个会话键最近一次命中落在哪个槽/桶
  GET  /api/stats               聚合统计
  POST /api/lookup              按 key 取一次会话，命中/未命中都落 session_hit 表
       body: {"key": 42}        单次取
       body: {"keys": [..]}     整批取（一次封送，C 内 n 次取）
  POST /api/preload             预装一批会话 {"n": 32000} 或 {"pairs": [[k,v],..]}

服务端启动时按容量 CACHE_CAP（默认 32000）建一张 p5_lru；每个会话的「值」
存在缓存里。每次 /api/lookup 走 p5_lru_get_info，命中就把槽位/桶/耗时写进
SQLite 的 session_hit 表，前端按接口查看每个会话落在哪个槽。
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
sys.path.insert(0, HERE)

MAX_BATCH = 1_000_000


def ensure_native_lib():
    so = os.path.join(ROOT, "build", "plain", "libperf5.so")
    if not os.path.exists(so):
        print("[lru-server] 未找到 %s，执行 make ..." % so, flush=True)
        subprocess.run(["make", "-C", ROOT, "build/plain/libperf5.so"], check=True)
    import perf5  # noqa: E402
    return perf5


perf5 = ensure_native_lib()
import lru_db  # noqa: E402

DB_PATH = lru_db.default_db_path(ROOT)
STATIC_INDEX = os.path.join(HERE, "static", "index.html")

# 服务端共享的一张会话缓存 + 一把锁。ThreadingHTTPServer 下串行化缓存读写。
_cache = None
_cache_lock = threading.Lock()
_cache_cap = 0


def init_cache(cap):
    global _cache, _cache_cap
    _cache = perf5.LRU(cap)
    _cache_cap = cap


def session_value(key):
    """会话值（确定性派生，便于前端与校验对照）。"""
    return (int(key) * 2654435761) % 2147483647


def do_lookup_one(db_path, key):
    """按 key 取一次会话，命中记进 session_hit 表，返回结果 dict。"""
    with _cache_lock:
        t0 = time.perf_counter_ns()
        hit, val, slot, bucket = _cache.get_info(key)
        dt = time.perf_counter_ns() - t0
        clen = len(_cache)
        ccap = _cache.cap
    row = {"session_key": int(key), "value": val if hit else None, "hit": bool(hit),
           "slot": slot, "bucket": bucket, "lookup_ns": float(dt),
           "cache_len": clen, "cache_cap": ccap, "mode": "api_lookup"}
    rid = lru_db.insert_hit(db_path, row)
    row["id"] = rid
    return row


def do_lookup_batch(db_path, keys):
    """整批取：一次封送进 C（get_many_info 一次 FFI），C 内 n 次取并回报槽位。"""
    import array
    karr = array.array("i", (int(k) for k in keys))
    n = len(karr)
    with _cache_lock:
        t0 = time.perf_counter_ns()
        hits, vals, slots, buckets = _cache.get_many_info(karr)
        elapsed_ns = time.perf_counter_ns() - t0
        clen, ccap = len(_cache), _cache.cap
    per_ns = elapsed_ns / float(n) if n else 0.0
    rows = []
    for i in range(n):
        hit = slots[i] >= 0
        rows.append({
            "session_key": karr[i], "value": vals[i] if hit else None, "hit": hit,
            "slot": slots[i] if hit else None, "bucket": buckets[i] if hit else None,
            "lookup_ns": per_ns, "cache_len": clen, "cache_cap": ccap,
            "mode": "api_batch"})
    lru_db.insert_hits(db_path, rows)
    return {"n": n, "hits": hits, "misses": n - hits,
            "elapsed_ns": elapsed_ns, "per_ns": per_ns}


def do_preload(payload):
    pairs = payload.get("pairs")
    if pairs is None:
        n = int(payload.get("n", 32000))
        keys = [i for i in range(n)]
        vals = [session_value(i) for i in range(n)]
    else:
        keys = [int(p[0]) for p in pairs]
        vals = [int(p[1]) for p in pairs]
    with _cache_lock:
        done = _cache.put_many(keys, vals)
        clen, ccap = len(_cache), _cache.cap
        heap = _cache.heap_bytes
    return {"preloaded": done, "len": clen, "cap": ccap,
            "heap_bytes": heap, "table_bytes": _cache.table_bytes,
            "aux_bytes": _cache.aux_bytes}


class Handler(BaseHTTPRequestHandler):
    server_version = "p5lru-sessions/1.0"
    db_path = DB_PATH

    def log_message(self, fmt, *args):
        sys.stderr.write("[lru-server] %s - %s\n" %
                         (time.strftime("%H:%M:%S"), fmt % args))

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                body = f.read()
        except OSError:
            self._json({"error": "页面缺失: %s" % path}, 500)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        raw = self.rfile.read(n)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return obj if isinstance(obj, dict) else None

    def do_GET(self):
        parsed = urlparse(self.path)
        path, q = parsed.path, parse_qs(parsed.query)
        if path in ("/", "/index.html"):
            return self._file(STATIC_INDEX, "text/html; charset=utf-8")
        if path == "/api/health":
            return self._json({"ok": True, "lib": perf5._LIB._name,
                               "db": self.db_path, "cap": _cache_cap,
                               "len": len(_cache)})
        if path == "/api/sessions":
            limit = int(q.get("limit", ["200"])[0])
            rows = lru_db.list_session_lookups(
                self.db_path, limit, mode=("api_lookup", "api_batch"))
            return self._json({"rows": rows})
        if path == "/api/slots":
            return self._json({"rows": lru_db.latest_slots(
                self.db_path, mode=("api_lookup", "api_batch"))})
        if path == "/api/stats":
            return self._json(lru_db.stats(self.db_path, mode=("api_lookup", "api_batch")))
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        payload = self._body()
        if payload is None:
            return self._json({"error": "请求体必须是 JSON 对象"}, 400)
        if parsed.path == "/api/lookup":
            if "keys" in payload:
                keys = payload["keys"]
                if not isinstance(keys, list):
                    return self._json({"error": "keys 必须是数组"}, 400)
                if len(keys) > MAX_BATCH:
                    return self._json({"error": "keys 超过上限 %d" % MAX_BATCH}, 400)
                return self._json(do_lookup_batch(self.db_path, keys))
            if "key" not in payload:
                return self._json({"error": "请求体需要 key 或 keys"}, 400)
            try:
                key = int(payload["key"])
            except (TypeError, ValueError):
                return self._json({"error": "key 必须是整数"}, 400)
            return self._json(do_lookup_one(self.db_path, key))
        if parsed.path == "/api/preload":
            try:
                return self._json(do_preload(payload))
            except (TypeError, ValueError) as exc:
                return self._json({"error": "参数错误: %s" % exc}, 400)
        return self._json({"error": "not found"}, 404)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18083)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--cap", type=int, default=32000)
    args = ap.parse_args()

    lru_db.init_db(args.db)
    Handler.db_path = args.db
    init_cache(args.cap)
    # 预热：装一批默认会话，便于前端一打开就有数据
    do_preload({"n": min(args.cap, 32000)})

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print("[lru-server] http://%s:%d/  缓存容量 %d  数据库 %s"
          % (args.host, args.port, args.cap, args.db), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[lru-server] 停止", flush=True)
    finally:
        with _cache_lock:
            _cache.close()
        srv.server_close()


if __name__ == "__main__":
    main()
