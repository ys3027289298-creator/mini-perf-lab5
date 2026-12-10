# -*- coding: utf-8 -*-
"""server/app.py 的 HTTP 接口测试：随机端口 + 临时 P5CMP_DB，不起外部依赖。

覆盖：health / 首页 / JSON 单对（hex+base64、相同返零、位置 0 与中间差异）/
长度不符与坏 hex 400 / 批量 / raw A‖B 线格式（JSON 与 raw 8 字节两种回法）/
批次列表 / 按天汇总 / summary / 404。
"""
import base64
import importlib.util
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

_TMP_DIR = tempfile.mkdtemp(prefix="p5cmp_server_")
os.environ["P5CMP_DB"] = os.path.join(_TMP_DIR, "server_test.db")

sys.path.insert(0, os.path.join(_ROOT, "python"))
spec = importlib.util.spec_from_file_location(
    "p5cmp_server_app", os.path.join(_ROOT, "server", "app.py"))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
PORT = httpd.server_address[1]
threading.Thread(target=httpd.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % PORT


def call(method, path, body=None, raw=None, headers=None):
    url = BASE + path
    data = None
    hdrs = dict(headers or {})
    if raw is not None:
        data = raw
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def jcall(method, path, body=None):
    st, _h, raw = call(method, path, body=body)
    try:
        return st, json.loads(raw.decode("utf-8"))
    except Exception:
        return st, {"_raw": raw[:200].decode("utf-8", "replace")}


def hx(b):
    return b.hex()


def main():
    try:
        st, h, raw = call("GET", "/api/health")
        health = json.loads(raw)
        check(st == 200 and health["ok"] is True, "GET /api/health 200")
        check(health["kernel"] in ("avx512bw", "avx2", "word64"),
              "health 上报内核=%s" % health.get("kernel"))
        check(health["thresholds"]["one_mb_us"] == 40.0, "阈值 40us 正确")
        check(health["db"].endswith("server_test.db"), "使用临时库：%s" % health["db"])

        st, _h, raw = call("GET", "/")
        check(st == 200 and "字节块快比看板".encode("utf-8") in raw, "GET / 返回中文看板")

        a = bytes((i * 37 + 11) & 0xFF for i in range(256))
        b_equal = bytes(a)

        st, r = jcall("POST", "/api/compare",
                      {"a_hex": hx(a), "b_hex": hx(b_equal)})
        check(st == 200 and r["equal"] is True and r["code"] == 0
              and r["first_diff"] is None, "相同块接口返回 equal/code=0")
        check(r["size"] == 256 and r["id"] > 0 and "elapsed_us" in r,
              "响应含 size/id/耗时并落库")

        b0 = bytearray(a); b0[0] ^= 1
        st, r = jcall("POST", "/api/compare",
                      {"a_hex": hx(a), "b_hex": hx(bytes(b0))})
        check(st == 200 and r["equal"] is False and r["first_diff"] == 0
              and r["code"] == 1, "首差在位置 0 -> first_diff=0, code=1")

        b100 = bytearray(a); b100[100] ^= 0x5A
        st, r = jcall("POST", "/api/compare",
                      {"a_hex": hx(a), "b_hex": hx(bytes(b100))})
        check(st == 200 and r["first_diff"] == 100 and r["code"] == 101,
              "首差在位置 100 -> code=101")
        check(r["oracle_ok"] is True, "小载荷服务端过逐字节 oracle")

        st, r = jcall("POST", "/api/compare",
                      {"a_base64": base64.b64encode(a).decode(),
                       "b_base64": base64.b64encode(bytes(b100)).decode()})
        check(st == 200 and r["first_diff"] == 100, "base64 编解码入口正确")

        st, r = jcall("POST", "/api/compare",
                      {"a_hex": hx(a[:10]), "b_hex": hx(a[:11])})
        check(st == 400 and "长度不同" in r.get("error", ""), "长度不一致 -> 400")

        st, r = jcall("POST", "/api/compare",
                      {"a_hex": "zzzz", "b_hex": hx(a)})
        check(st == 400, "坏 hex -> 400（实际 %d %s）" % (st, r))

        # 批量
        pairs = [
            {"a_hex": hx(a), "b_hex": hx(a)},
            {"a_hex": hx(a), "b_hex": hx(bytes(b0))},
            {"a_hex": hx(a), "b_hex": hx(bytes(b100))},
        ]
        st, r = jcall("POST", "/api/compare/batch", {"pairs": pairs})
        check(st == 200 and r["pairs"] == 3 and r["total_bytes"] == 768,
              "批量接口 3 对总字节 768")
        res = r.get("results", [])
        check([x["code"] for x in res] == [0, 1, 101],
              "批量 codes=[0,1,101]（实际 %s）" % [x["code"] for x in res])
        check(r.get("oracle_ok") is True, "批量小载荷 oracle 通过")

        # raw A‖B
        n = 8
        ra = bytes(range(n))
        rb = bytearray(range(n)); rb[7] ^= 0xFF
        wire = ra + bytes(rb)
        st, h, raw = call("POST", "/api/compare/raw?n=8", raw=wire,
                          headers={"Content-Type": "application/octet-stream"})
        rj = json.loads(raw)
        check(st == 200 and rj["first_diff"] == 7 and rj["code"] == 8,
              "raw A‖B JSON 回法首差位置 7")

        st, h, raw = call("POST", "/api/compare/raw?n=8&format=raw", raw=wire,
                          headers={"Content-Type": "application/octet-stream"})
        check(st == 200 and len(raw) == 8
              and int.from_bytes(raw, "little", signed=True) == 8
              and h.get("X-First-Diff") == "7" and h.get("X-Size") == "8",
              "raw 二进制回法：8 字节 code + 响应头")

        # 批次列表
        st, r = jcall("GET", "/api/batches?limit=20")
        batches = r.get("batches", [])
        check(st == 200 and len(batches) >= 6, "批次列表至少 6 行（实际 %d）"
              % len(batches))
        check(any(b["scenario"] == "api-raw" and b["total_bytes"] == 8
                  for b in batches), "批次表含 raw 批次且字节数正确")
        check(all("size_bytes" in b and "total_bytes" in b for b in batches),
              "前端表格字段齐全（每批多大）")

        # summary（临时库无 sweep）
        st, r = jcall("GET", "/api/summary")
        check(st == 200 and isinstance(r.get("points"), list), "summary 200 列表")

        # 汇总
        st, r = jcall("POST", "/api/rollup")
        check(st == 200 and len(r.get("rollup", [])) >= 1, "POST /api/rollup 生成汇总")
        st, r = jcall("GET", "/api/history?days=7")
        check(st == 200 and len(r.get("days", [])) >= 1
              and r["days"][0]["total_bytes"] > 0, "GET /api/history 有按天汇总")

        st, _h, _raw = call("GET", "/api/nope")
        check(st == 404, "未知路由 404")

    finally:
        httpd.shutdown()

    print()
    if FAILS:
        print("test_server: %d 项失败" % len(FAILS))
        sys.exit(1)
    print("test_server 全部通过")


if __name__ == "__main__":
    main()
