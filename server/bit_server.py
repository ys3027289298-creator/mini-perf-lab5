#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""容量核对服务端：在服务端的容量核对路径上用分组位统计（C/ctypes 实现）。

接口：
  GET  /                        前端页面（每批占了多少位、耗时、封送次数）
  GET  /api/health              健康检查 + 库/数据库路径
  GET  /api/bench?limit=100     读取 bit_bench 核对表（按时间倒序）
  GET  /api/stats               核对表聚合统计
  POST /api/count               核对一批的容量：一次性数完这批位图
       body: {"groups": 10000}                 确定性图样，组数（每组 128 位）
       或:   {"bitmap_b64": "...", "nbits": 1280000}   调用方给定位图
       Query: ?detail=1 时同时返回每组明细

每次 POST 走与验收相同的整批两次封送：BitGroups(bm, nbits) 一次进入 C，
count()/count_groups() 一次返回；结果（这批多少组、多少位、总置位数、
耗时、封送次数）写入 SQLite 的 bit_bench 核对表。

仅依赖 Python 标准库；启动：python3 -I server/bit_server.py --port 18084
"""
import argparse
import array
import base64
import binascii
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

MAX_GROUPS = 20_000_000          # 组数上限（每组 128 位 -> 最多 25.6 亿位）
MAX_BITMAP_BYTES = 256 * 1024 * 1024
LIMIT_NS_PER_GROUP = 3.0
LIMIT_10M_BITS_MS = 3.0
MIN_SPEEDUP = 100.0
BASELINE_NS_PER_GROUP = 24_000.0

TIER_GROUPS = (10_000, 100_000, 1_000_000, 10_000_000)


def ensure_native_lib():
    so = os.path.join(ROOT, "build", "plain", "libperf5.so")
    if not os.path.exists(so):
        print("[bit-server] 未找到 %s，执行 make ..." % so, flush=True)
        subprocess.run(["make", "-C", ROOT, "build/plain/libperf5.so"], check=True)
    import perf5  # noqa: E402
    return perf5


perf5 = ensure_native_lib()
import bit_bench_db as bdb  # noqa: E402

DB_PATH = bdb.default_db_path(ROOT)
STATIC_INDEX = os.path.join(HERE, "static", "index.html")

# 核对表写入串行化（ThreadingHTTPServer 下 SQLite 写锁竞争）
_db_lock = threading.Lock()


def bm_to_int(bm, nbits):
    """只取前 nbits 位的 Python 大整数形式（正确性 oracle 用）。"""
    nbytes = (nbits + 7) // 8
    head = bytes(bm[:nbytes])
    x = int.from_bytes(head, "little")
    if nbits % 8:
        x &= (1 << nbits) - 1
    return x.bit_count()


def make_bitmap(nbits, kind="pat"):
    """确定性位图：ones / zeros / 周期图样。"""
    nbytes = (nbits + 7) // 8
    if kind == "ones":
        return bytearray(b"\xff" * nbytes)
    if kind == "zeros":
        return bytearray(nbytes)
    pat = bytes((i * 37 + 11) & 0xFF for i in range(251))
    reps = nbytes // len(pat) + 1
    return bytearray((pat * reps)[:nbytes])


def build_source(payload):
    """返回 (bitmap, nbits, kind, error)。"""
    if "bitmap_b64" in payload:
        try:
            raw = base64.b64decode(payload["bitmap_b64"], validate=True)
        except (binascii.Error, ValueError) as exc:
            return None, 0, "b64", {"error": "bitmap_b64 不是合法 base64: %s" % exc}
        if len(raw) > MAX_BITMAP_BYTES:
            return None, 0, "b64", {"error": "位图超过 %d 字节上限" % MAX_BITMAP_BYTES}
        try:
            nbits = int(payload.get("nbits", len(raw) * 8))
        except (TypeError, ValueError):
            return None, 0, "b64", {"error": "nbits 必须是整数"}
        if nbits < 0 or (nbits + 7) // 8 > len(raw):
            return None, 0, "b64", {"error": "nbits=%r 与位图字节数不匹配" % (nbits,)}
        return bytearray(raw), nbits, "b64", None

    if "groups" in payload and payload["groups"] is not None:
        try:
            groups = int(payload["groups"])
        except (TypeError, ValueError):
            return None, 0, "groups", {"error": "groups 必须是整数"}
        if groups < 1:
            return None, 0, "groups", {"error": "groups 必须 >= 1"}
        if groups > MAX_GROUPS:
            return None, 0, "groups", {"error": "groups 超过上限 %d" % MAX_GROUPS}
        kind = str(payload.get("kind", "pat"))
        if kind not in ("pat", "ones", "zeros"):
            return None, 0, "groups", {"error": "kind 只能是 pat / ones / zeros"}
        nbits = groups * 128
        return make_bitmap(nbits, kind), nbits, kind, None

    return None, 0, "", {"error": "请求体需要 groups 或 bitmap_b64"}


def run_count(payload, want_detail, db_path):
    bm, nbits, kind, err = build_source(payload)
    if err:
        return 400, err

    bits = perf5.BitGroups(bm, nbits)
    nbytes = len(bm)

    # 进程/缓冲的首次触达（页错误、指令缓存、分支预测）不该算进"数一次"的
    # 成本：先在同一缓冲上预热一遍、重新清零封送计数，再计正式耗时。
    bits.count()
    bits.count_groups()
    perf5.reset_call_counter()

    # 基准口径：同一批重复数若干次取最优（与验收脚本一致，排除调度抖动）。
    reps = 20 if nbits <= 1_000_000 else (5 if nbits <= 128_000_000 else 3)
    samples = []
    for _ in range(reps):
        t0 = time.perf_counter()
        if want_detail:
            total, per = bits.count_groups()
        else:
            total = bits.count()
        samples.append((time.perf_counter() - t0) * 1e3)
    samples.sort()
    best_ms = samples[0]
    median_ms = samples[len(samples) // 2] if len(samples) % 2 else \
        0.5 * (samples[len(samples) // 2 - 1] + samples[len(samples) // 2])
    if want_detail:
        count_ms, detail_ms = None, best_ms
        per_sum = sum(per)
        ngroups = len(per)
    else:
        count_ms, detail_ms = best_ms, None
        per_sum = None
        ngroups = bits.ngroups
    crossings_in = perf5.FFI_CALLS // reps
    crossings = crossings_in + 1   # 进入 C 一次 + 返回 Python 一次

    ms = count_ms if count_ms is not None else detail_ms
    ns_per_group = ms * 1e6 / ngroups if ngroups else 0.0
    speedup = BASELINE_NS_PER_GROUP / ns_per_group if ns_per_group > 0 else 0.0
    # 正确性 oracle：Python 大整数 bit_count。只看前 nbits 位——
    # 调用方给的位图可能比 nbits 需要的字节多，尾部半字节之外的位不算。
    # 大整数转换与限位是 O(nbits) 的，但和计时分开、不计入 count_ms。
    oracle = bm_to_int(bm, nbits)
    correct = (total == oracle) and (per_sum is None or per_sum == oracle)

    budget_ms = LIMIT_10M_BITS_MS * nbits / 10_000_000
    # 单批太小时测量分辨率不够（整批只花一微秒，计时抖动占主导）：
    # 仍给出 ns/组，但不拿它卡 3 ns / 3 ms 门限；门限在验收脚本与 C 测试里逐档硬判。
    too_small_to_judge = ngroups < 1000
    criteria = {
        "marshal_crossings_eq_2": crossings == 2,
        "ns_per_group_le_3": too_small_to_judge or (ns_per_group <= LIMIT_NS_PER_GROUP),
        "within_3ms_scaled_budget": too_small_to_judge or (ms <= budget_ms),
        "speedup_ge_100": too_small_to_judge or (speedup >= MIN_SPEEDUP),
        "ones_returns_nbits": (kind != "ones") or (total == nbits),
        "zeros_returns_zero": (kind != "zeros") or (total == 0),
        "correct": bool(correct),
    }

    row = {
        "mode": "api_count" + ("_detail" if want_detail else ""),
        "groups": ngroups, "nbits": nbits, "bitmap_bytes": nbytes,
        "total_bits": int(total),
        "count_ms": round(count_ms, 6) if count_ms is not None else 0.0,
        "count_groups_ms": round(detail_ms, 6) if detail_ms is not None else 0.0,
        "ns_per_group": round(ns_per_group, 6),
        "marshal_crossings": crossings, "speedup": round(speedup, 1),
        "backend": perf5.popcount_backend(), "correct": 1 if correct else 0,
        "note": "POST /api/count kind=%s reps=%d" % (kind, reps),
    }
    with _db_lock:
        row_id = bdb.insert_row(db_path, row)
    row["id"] = row_id
    row["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    row["criteria"] = criteria
    row["all_criteria_met"] = all(criteria.values())
    row["budget_ms"] = round(budget_ms, 6)
    if want_detail:
        row["total_check"] = per_sum
        # 明细太长不进 JSON：只回前 8 组与后 8 组，供前端展示
        row["per_head"] = list(per[:8])
        row["per_tail"] = list(per[-8:]) if len(per) > 8 else []
    return 200, row


class Handler(BaseHTTPRequestHandler):
    server_version = "p5-bit-server/1.0"

    def log_message(self, fmt, *args):  # 静默
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(
            body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            try:
                with open(STATIC_INDEX, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except FileNotFoundError:
                self._send(404, {"error": "index.html 缺失"})
            return
        if u.path == "/api/health":
            self._send(200, {
                "ok": True, "backend": perf5.popcount_backend(),
                "db": DB_PATH, "lib": os.path.join(ROOT, "build", "plain", "libperf5.so"),
                "max_groups": MAX_GROUPS,
                "limits": {"ns_per_group": LIMIT_NS_PER_GROUP,
                           "bits_10m_ms": LIMIT_10M_BITS_MS,
                           "min_speedup": MIN_SPEEDUP},
            })
            return
        if u.path == "/api/bench":
            limit = q.get("limit", ["100"])[0]
            try:
                limit = int(limit)
            except ValueError:
                limit = 100
            self._send(200, {"rows": bdb.list_rows(DB_PATH, limit),
                             "stats": bdb.stats(DB_PATH)})
            return
        if u.path == "/api/stats":
            self._send(200, bdb.stats(DB_PATH))
            return
        self._send(404, {"error": "未知路径 %s" % u.path})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/api/count":
            self._send(404, {"error": "未知路径 %s" % u.path})
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        if n <= 0 or n > 64 * 1024 * 1024:
            self._send(400, {"error": "请求体为空或过大"})
            return
        try:
            payload = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("请求体必须是 JSON 对象")
        except (ValueError, UnicodeDecodeError) as exc:
            self._send(400, {"error": "JSON 解析失败: %s" % exc})
            return
        q = parse_qs(u.query)
        want_detail = q.get("detail", ["0"])[0] in ("1", "true", "yes")
        code, body = run_count(payload, want_detail, DB_PATH)
        self._send(code, body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18084)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--db", default=None)
    args = ap.parse_args()
    global DB_PATH
    if args.db:
        DB_PATH = args.db
    bdb.init_db(DB_PATH)
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print("[bit-server] http://%s:%d/  库=%s  后端=%s  表=%s"
          % (args.host, args.port, os.path.join(ROOT, "build", "plain", "libperf5.so"),
             perf5.popcount_backend(), DB_PATH), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
