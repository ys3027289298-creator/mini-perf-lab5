# -*- coding: utf-8 -*-
"""服务端任务路径契约测试：p5_queue 队列 + SQLite 任务表 + HTTP 接口 + 前端页面。

在进程内起 ThreadingHTTPServer（端口 0），用临时 SQLite，不依赖外部服务。
覆盖：
  * 整批入队后 C 环 depth 与任务表 pending 计数一致（长度进数据库任务表）；
  * 推满返回失败（服务层 ok=False / HTTP 409）且长度不变；
  * 整批弹出 FIFO 与库内 seq 顺序一致，任务转 done；
  * 重启服务后按任务表 pending 重建 C 环；
  * /api/queues、/api/queues/<name>、enqueue/drain/clear、worker、/ 页面。

退出码 0 = 全部通过。用法：python3 -I tests/test_queue_server.py
"""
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
sys.path.insert(0, os.path.join(_ROOT, "server"))
sys.path.insert(0, os.path.join(_ROOT, "python"))

from queue_service import QueueService  # noqa: E402
from queue_server import make_handler, STATIC_INDEX  # noqa: E402

FAILS = []
CHECKS = 0


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def http(base, method, path, body=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read().decode("utf-8")
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


def main():
    tmp = tempfile.mkdtemp(prefix="p5q_server_")
    db_path = os.path.join(tmp, "tasks.db")

    # ---------- 服务层直测 ----------
    svc = QueueService(db_path=db_path, queues=[("tq", 16)])
    res = svc.enqueue("tq", list(range(10)))
    check(res["ok"] and res["accepted"] == 10 and res["depth"] == 10,
          "服务层整批入队 10：%s" % res)
    st = next(s for s in svc.stats() if s["queue"] == "tq")
    check(st["depth"] == 10 and st["pending_in_db"] == 10 and st["consistent"],
          "C 环深度 == 任务表 pending 计数（%s）" % st)

    full = svc.enqueue("tq", [100, 101, 102, 103, 104, 105, 106])  # 只剩 6 格，7 个整批拒
    check((not full["ok"]) and full["accepted"] == 0 and full["rejected"] == 7
          and full["depth"] == 10, "超容量整批全拒绝且深度不变：%s" % full)
    st = next(s for s in svc.stats() if s["queue"] == "tq")
    check(st["rejected"] == 7 and st["depth"] == 10, "rejected 计数落库")

    dr = svc.drain("tq", 4)
    check(dr["popped"] == 4 and [t["value"] for t in dr["tasks"]] == [0, 1, 2, 3]
          and dr["order_match"] and dr["depth"] == 6, "整批弹出 4 个 FIFO 且与 seq 一致")
    st = next(s for s in svc.stats() if s["queue"] == "tq")
    check(st["depth"] == 6 and st["pending_in_db"] == 6 and st["dequeued"] == 4,
          "弹出后深度/待处理/已消费一致")
    svc.close()

    # ---------- 重启重建 ----------
    svc2 = QueueService(db_path=db_path, queues=[("tq", 16)])
    q = svc2.queues["tq"]
    check(len(q) == 6, "重启后按任务表 pending 重建 C 环长度=6（实际 %d）" % len(q))
    dr = svc2.drain("tq", 100)
    check([t["value"] for t in dr["tasks"]] == [4, 5, 6, 7, 8, 9],
          "重建后弹出顺序仍为 [4..9]")
    svc2.close()

    # ---------- HTTP 层 ----------
    svc = QueueService(db_path=os.path.join(tmp, "http.db"),
                       queues=[("web", 8), ("alpha", 64)])
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(svc))
    port = httpd.server_address[1]
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    base = "http://127.0.0.1:%d" % port
    try:
        status, health = http(base, "GET", "/api/health")
        check(status == 200 and health["ok"] and set(health["queues"]) == {"web", "alpha"},
              "GET /api/health：%s" % health)

        # / 返回 HTML（不是 JSON，直接读原始字节并检查 Content-Type）
        with urllib.request.urlopen(base + "/", timeout=10) as r:
            html = r.read().decode("utf-8")
            ctype = r.headers.get("Content-Type", "")
            page_status = r.status
        check(page_status == 200 and "text/html" in ctype and "队列" in html
              and "/api/queues" in html, "GET / 返回中文监控页面（含接口地址）")
        check(os.path.exists(STATIC_INDEX), "前端文件存在：server/static/index.html")

        status, qs = http(base, "GET", "/api/queues")
        check(status == 200 and len(qs["queues"]) == 2
              and all(s["depth"] == 0 and s["consistent"] for s in qs["queues"]),
              "GET /api/queues 列出每个队列积压：%s" % qs)

        status, r1 = http(base, "POST", "/api/queues/web/enqueue", {"count": 5, "start": 10})
        check(status == 200 and r1["accepted"] == 5 and r1["depth"] == 5,
              "POST enqueue count=5：%s" % r1)
        status, detail = http(base, "GET", "/api/queues/web")
        check(status == 200 and detail["queue"]["depth"] == 5
              and detail["queue"]["pending_in_db"] == 5
              and len(detail["queue"]["recent_tasks"]) == 5,
              "GET /api/queues/web 明细 + 最近任务")

        status, r2 = http(base, "POST", "/api/queues/web/enqueue",
                          {"values": [1, 2, 3, 4]})  # 只剩 3 格 -> 409 全拒
        check(status == 409 and r2["ok"] is False and r2["rejected"] == 4
              and r2["depth"] == 5, "HTTP 推满返回 409 失败且长度不变：%s %s" % (status, r2))

        status, d = http(base, "POST", "/api/queues/web/drain", {"max": 2})
        check(status == 200 and d["popped"] == 2
              and [t["value"] for t in d["tasks"]] == [10, 11] and d["order_match"],
              "HTTP drain 前两个为 FIFO [10,11]：%s" % d)

        status, c = http(base, "POST", "/api/queues/web/clear", {})
        check(status == 200 and c["depth"] == 0, "HTTP clear 清空：%s" % c)
        status, qs = http(base, "GET", "/api/queues")
        web = next(s for s in qs["queues"] if s["queue"] == "web")
        check(web["depth"] == 0 and web["pending_in_db"] == 0
              and web["rejected"] == 4 and web["dequeued"] == 2,
              "清空后统计一致（rejected=4 dequeued=2）：%s" % web)

        status, cr = http(base, "POST", "/api/queues", {"name": "beta", "capacity": 32})
        check(status == 200 and cr["queue"]["capacity"] == 32, "POST 新建队列 beta")
        status, _ = http(base, "POST", "/api/queues", {"name": "beta", "capacity": 1})
        check(status == 400, "重名建队返回 400")

        status, w = http(base, "POST", "/api/worker/start", {"interval": 0.05, "batch": 4})
        check(status == 200 and w["worker_running"], "后台消费线程启动")
        http(base, "POST", "/api/queues/alpha/enqueue", {"count": 9})
        import time as _t
        deadline = _t.time() + 5
        drained = False
        while _t.time() < deadline:
            _, qs = http(base, "GET", "/api/queues")
            alpha = next(s for s in qs["queues"] if s["queue"] == "alpha")
            if alpha["depth"] == 0 and alpha["dequeued"] == 9:
                drained = True
                break
            _t.sleep(0.1)
        check(drained, "后台 worker 自动消费 alpha 的 9 个任务")
        status, w = http(base, "POST", "/api/worker/stop", {})
        check(status == 200 and not w["worker_running"], "后台消费线程停止")

        status, nf = http(base, "GET", "/api/queues/nope")
        check(status == 404 and nf["error"] == "queue_not_found", "未知队列 404")
    finally:
        httpd.shutdown()
        httpd.server_close()
        svc.close()

    print()
    if FAILS:
        print("%d 项失败（共 %d 项检查）" % (len(FAILS), CHECKS))
        for m in FAILS:
            print("  -", m)
        sys.exit(1)
    print("SERVER_QUEUE_TEST PASSED: %d 项检查全部通过" % CHECKS)


if __name__ == "__main__":
    main()
