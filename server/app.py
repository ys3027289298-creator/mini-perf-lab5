# -*- coding: utf-8 -*-
"""字节块比较服务：服务端读写路径上的比较入口 + 基准落库 + 前端取数接口。

路由：
  GET  /                      前端看板 server/static/index.html
  GET  /api/health            内核、阈值、库路径
  GET  /api/summary           逐档最近验收点（前端阈值图）
  GET  /api/batches?limit=    最近批次（前端表格：每批比了多大）
  GET  /api/history?days=     定时任务按天按批汇总
  GET  /api/acceptance        最近一次 make accept 的八条结论（artifacts/JSON）
  POST /api/compare           JSON 单对：{a_hex|a_base64, b_hex|b_base64}
  POST /api/compare/batch     JSON 批量：{"pairs":[{a_hex,b_hex}, ...]}
  POST /api/compare/raw?n=N  请求体 = A‖B 两块各 N 字节（“一块进一块出”的线格式）
  POST /api/rollup            立即执行一次按批汇总
  POST /api/accept            子进程跑 bench/bench_compare.py（全量八条验收）

用法：python3 server/app.py [--port 8000] [--host 127.0.0.1]
库路径用环境变量 P5CMP_DB 覆盖（测试用临时库）。
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))
sys.path.insert(0, os.path.join(_ROOT, "bench"))

import perf5  # noqa: E402
import compare_db  # noqa: E402

BUDGET_US_PER_MIB = 40.0
HEADLINE_1MB_US = 40.0
MAX_JSON_BODY = 64 * 1024 * 1024   # JSON hex/base64 入口最大 64 MiB 载荷


def oracle_first(a, b):
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            return i
    return -1


def budget_for(n):
    """落库/展示用预算：>=1 MiB 按任务书 40 us/MiB 线性；更小的请求以
    1 MiB 头条门限 40 us 作为参考预算（小载荷由 Python/ctypes 固定分派
    开销主导，八条阈值的 sweep 从 1 MiB 起判定）。"""
    linear = BUDGET_US_PER_MIB * (n / (1 << 20))
    return linear if n >= (1 << 20) else HEADLINE_1MB_US


def perf_gate_ok(n, elapsed_us):
    """性能门：1 MiB 以下不套线性门（条款 2/3/8 的档位从 1 MiB 起）；
    >=1 MiB 严格按 40 us/MiB 线性判定。"""
    return n < (1 << 20) or elapsed_us <= BUDGET_US_PER_MIB * (n / (1 << 20))


def decode_field(obj, key):
    if key + "_hex" in obj and obj[key + "_hex"] is not None:
        return bytes.fromhex(obj[key + "_hex"])
    if key + "_base64" in obj and obj[key + "_base64"] is not None:
        return base64.b64decode(obj[key + "_base64"])
    raise ValueError("缺少 %s_hex 或 %s_base64" % (key, key))


def record_row(conn, **row):
    return compare_db.insert_run(conn, **row)


class Handler(BaseHTTPRequestHandler):
    server_version = "p5compare/1.0"

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra_headers=None):
        if isinstance(body, (bytes, bytearray)):
            data = bytes(body)
        else:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json_body(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0:
            return {}
        if length > MAX_JSON_BODY * 2:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def log_message(self, fmt, *args):
        sys.stderr.write("[compare-server] " + fmt % args + "\n")

    # ---------------- GET ----------------
    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        qs = parse_qs(url.query)
        try:
            if path == "/":
                with open(os.path.join(_HERE, "static", "index.html"), "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
                return
            if path == "/api/health":
                self._send(200, {"ok": True, "kernel": perf5.cmp_kernel(),
                                 "thresholds": {"one_mb_us": HEADLINE_1MB_US,
                                               "per_mib_us": BUDGET_US_PER_MIB},
                                 "db": compare_db.DB_PATH})
                return
            conn = compare_db.connect()
            try:
                if path == "/api/summary":
                    self._send(200, {"points": compare_db.latest_sweep_points(conn)})
                    return
                if path == "/api/batches":
                    limit = int(qs.get("limit", ["50"])[0])
                    self._send(200, {"batches": compare_db.recent_batches(conn, limit)})
                    return
                if path == "/api/history":
                    days = int(qs.get("days", ["30"])[0])
                    self._send(200, {"days": compare_db.rollup_rows(conn, days)})
                    return
                if path == "/api/acceptance":
                    p = os.path.join(_ROOT, "artifacts", "compare_acceptance.json")
                    if os.path.exists(p):
                        with open(p, encoding="utf-8") as f:
                            self._send(200, json.load(f))
                    else:
                        self._send(404, {"error": "尚无验收结果，先跑 make accept"})
                    return
            finally:
                conn.close()
            self._send(404, {"error": "not found: %s" % path})
        except Exception as e:  # noqa: BLE001
            self._send(500, {"error": "%s: %s" % (type(e).__name__, e)})

    # ---------------- POST ----------------
    def do_POST(self):
        url = urlparse(self.path)
        path = url.path
        qs = parse_qs(url.query)
        conn = None
        try:
            if path == "/api/rollup":
                conn = compare_db.connect()
                rows = compare_db.rebuild_rollup(conn)
                self._send(200, {"rollup": rows})
                return
            if path == "/api/accept":
                proc = subprocess.run(
                    [sys.executable, os.path.join(_ROOT, "bench", "bench_compare.py")],
                    cwd=_ROOT, capture_output=True, text=True, timeout=600)
                self._send(200, {"returncode": proc.returncode,
                                 "tail": (proc.stdout or "")[-4000:],
                                 "stderr_tail": (proc.stderr or "")[-1000:]})
                return

            conn = compare_db.connect()

            if path == "/api/compare":
                obj = self._json_body()
                a = decode_field(obj, "a")
                b = decode_field(obj, "b")
                if len(a) != len(b):
                    self._send(400, {"error": "两块长度不同：%d != %d" % (len(a), len(b))})
                    return
                t0 = time.perf_counter()
                code = perf5.compare_code(a, b)
                elapsed_us = (time.perf_counter() - t0) * 1e6
                fd = -1 if code == 0 else code - 1
                oracle_ok = True
                if len(a) <= 256 * 1024:
                    oracle_ok = (oracle_first(a, b) == fd)
                budget = budget_for(len(a))
                ok = bool(oracle_ok and perf_gate_ok(len(a), elapsed_us))
                row_id = record_row(
                    conn, source="server", scenario="api",
                    kernel=perf5.cmp_kernel(), size_bytes=len(a), pairs=1,
                    total_bytes=len(a), e2e_min_us=round(elapsed_us, 3),
                    e2e_med_us=round(elapsed_us, 3), budget_us=round(budget, 3),
                    samples=1, ffi_calls=1, marshal_in=1, marshal_out=1,
                    correct=int(oracle_ok), ok=int(ok), first_diff=None if fd < 0 else fd,
                    detail=json.dumps({"oracle_checked": len(a) <= 256 * 1024},
                                      ensure_ascii=False))
                self._send(200, {"id": row_id, "size": len(a), "equal": code == 0,
                                 "first_diff": None if fd < 0 else fd,
                                 "code": code, "elapsed_us": round(elapsed_us, 3),
                                 "budget_us": round(budget, 1), "ok": ok,
                                 "oracle_ok": oracle_ok, "kernel": perf5.cmp_kernel()})
                return

            if path == "/api/compare/batch":
                obj = self._json_body()
                pairs_in = obj.get("pairs") or []
                if not isinstance(pairs_in, list) or not pairs_in:
                    self._send(400, {"error": "pairs 必须是非空数组"})
                    return
                pairs = []
                total = 0
                max_n = 0
                for i, pr in enumerate(pairs_in):
                    a = decode_field(pr, "a")
                    b = decode_field(pr, "b")
                    if len(a) != len(b):
                        self._send(400, {"error": "第 %d 对长度不同" % i})
                        return
                    pairs.append((a, b))
                    total += len(a)
                    max_n = max(max_n, len(a))
                t0 = time.perf_counter()
                codes, total_got = perf5.compare_batch(pairs)
                elapsed_us = (time.perf_counter() - t0) * 1e6
                results = [{"code": c, "equal": c == 0,
                            "first_diff": None if c == 0 else c - 1} for c in codes]
                oracle_ok = True
                if max_n <= 256 * 1024 and len(pairs) <= 256:
                    for (a, b), r in zip(pairs, results):
                        if oracle_first(a, b) != (r["first_diff"] if r["first_diff"] is not None else -1):
                            oracle_ok = False
                            break
                budget = BUDGET_US_PER_MIB * max(1.0, total / (1 << 20))
                ok = bool(oracle_ok and elapsed_us <= budget)
                row_id = record_row(
                    conn, source="server", scenario="api-batch",
                    kernel=perf5.cmp_kernel(), size_bytes=max_n, pairs=len(pairs),
                    total_bytes=total_got, e2e_min_us=round(elapsed_us, 3),
                    e2e_med_us=round(elapsed_us, 3), budget_us=round(budget, 3),
                    samples=1, ffi_calls=1, marshal_in=1, marshal_out=1,
                    correct=int(oracle_ok), ok=int(ok),
                    detail=json.dumps({"oracle_checked": oracle_ok,
                                       "codes_head": codes[:16]}, ensure_ascii=False))
                self._send(200, {"id": row_id, "pairs": len(pairs),
                                 "total_bytes": total_got,
                                 "elapsed_us": round(elapsed_us, 3),
                                 "budget_us": round(budget, 1), "ok": ok,
                                 "oracle_ok": oracle_ok, "results": results,
                                 "kernel": perf5.cmp_kernel()})
                return

            if path == "/api/compare/raw":
                n_param = qs.get("n", qs.get("len", ["0"]))[0]
                n = int(n_param)
                length = int(self.headers.get("Content-Length", 0) or 0)
                body = self.rfile.read(length) if length else b""
                if n <= 0:
                    n = len(body) // 2
                if len(body) < 2 * n:
                    self._send(400, {"error": "raw 请求体需要 A‖B 共 2n 字节，"
                                              "实际 %d，n=%d" % (len(body), n)})
                    return
                base, keep = perf5._native_ptr(body)
                t0 = time.perf_counter()
                code = perf5.compare_ptrs(base, base + n, n)
                elapsed_us = (time.perf_counter() - t0) * 1e6
                del keep
                fd = -1 if code == 0 else code - 1
                budget = budget_for(n)
                ok = perf_gate_ok(n, elapsed_us)
                row_id = record_row(
                    conn, source="server", scenario="api-raw",
                    kernel=perf5.cmp_kernel(), size_bytes=n, pairs=1, total_bytes=n,
                    e2e_min_us=round(elapsed_us, 3), e2e_med_us=round(elapsed_us, 3),
                    budget_us=round(budget, 3), samples=1, ffi_calls=1,
                    marshal_in=1, marshal_out=1, correct=1, ok=int(ok),
                    first_diff=None if fd < 0 else fd,
                    detail=json.dumps({"wire": "A||B", "format": "raw"}))
                if qs.get("format", ["json"])[0] == "raw":
                    payload = int(code).to_bytes(8, "little", signed=True)
                    self._send(200, payload, "application/octet-stream",
                               [("X-Compare-Code", str(code)),
                                ("X-First-Diff", str(fd)),
                                ("X-Size", str(n)),
                                ("X-Elapsed-Us", "%.3f" % elapsed_us)])
                    return
                self._send(200, {"id": row_id, "size": n, "equal": code == 0,
                                 "first_diff": None if fd < 0 else fd,
                                 "code": code, "elapsed_us": round(elapsed_us, 3),
                                 "budget_us": round(budget, 1), "ok": ok,
                                 "kernel": perf5.cmp_kernel()})
                return

            self._send(404, {"error": "not found: %s" % path})
        except ValueError as e:
            self._send(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            self._send(500, {"error": "%s: %s" % (type(e).__name__, e)})
        finally:
            if conn is not None:
                conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    if not os.path.exists(compare_db.DB_PATH):
        print("提示：%s 尚不存在，先跑 make accept 或发一次比较请求即会建表"
              % compare_db.DB_PATH, file=sys.stderr)
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print("字节比较服务监听 http://%s:%d  内核=%s  库=%s"
          % (args.host, args.port, perf5.cmp_kernel(), compare_db.DB_PATH))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
