# -*- coding: utf-8 -*-
"""队列任务服务（stdlib http.server，零第三方依赖）。

前端按接口看每个队列积了多少：

    GET  /                         中文监控页面 server/static/index.html
    GET  /api/health               健康检查
    GET  /api/queues               所有队列的积压深度（C 环 len + 任务表 pending 计数）
    GET  /api/queues/<name>         单个队列明细 + 最近任务
    POST /api/queues               新建队列 {"name":"x","capacity":100000}
    POST /api/queues/<name>/enqueue  整批入队 {"values":[...]} 或 {"count":N}
    POST /api/queues/<name>/drain    整批弹出并消费 {"max":M}
    POST /api/queues/<name>/clear    清空队列与 pending 任务
    GET  /api/worker               后台消费线程状态
    POST /api/worker/start         {"interval":0.2,"batch":8192}
    POST /api/worker/stop

用法：python3 -I server/queue_server.py [--host 127.0.0.1] [--port 8000]
      [--db server/data/queue_tasks.db] [--worker]
"""
import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))

from queue_service import QueueService, DEFAULT_DB  # noqa: E402

STATIC_INDEX = os.path.join(_HERE, "static", "index.html")


def make_handler(service):
    class QueueHandler(BaseHTTPRequestHandler):
        server_version = "p5queue/1.0"

        def log_message(self, fmt, *args):
            sys.stderr.write("[queue-server] %s\n" % (fmt % args))

        # ------------------------------------------------------------ helpers
        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            if isinstance(body, (bytes, bytearray)):
                data = bytes(body)
            else:
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError as e:
                raise ValueError("请求体不是合法 JSON：%s" % e)
            if not isinstance(data, dict):
                raise ValueError("请求体必须是 JSON 对象")
            return data

        def _json_body(self, fn):
            try:
                data = self._read_json()
                self._send(200, fn(data))
            except KeyError as e:
                self._send(404, {"ok": False, "error": "queue_not_found",
                                 "detail": str(e)})
            except ValueError as e:
                self._send(400, {"ok": False, "error": "bad_request", "detail": str(e)})
            except Exception as e:  # 服务端兜底，不把堆栈抛给前端
                self._send(500, {"ok": False, "error": "internal", "detail": repr(e)})

        # ------------------------------------------------------------ GET
        def do_GET(self):
            path = urlparse(self.path).path.rstrip("/") or "/"
            if path == "/" or path == "/index.html":
                try:
                    with open(STATIC_INDEX, "rb") as f:
                        self._send(200, f.read(), "text/html; charset=utf-8")
                except OSError as e:
                    self._send(500, {"error": "index missing: %r" % e})
                return
            if path == "/api/health":
                self._send(200, {"ok": True, "service": "p5-queue",
                                 "queues": service.queue_names(),
                                 "worker_running": service.worker_running()})
                return
            if path == "/api/queues":
                self._send(200, {"ok": True, "queues": service.stats(),
                                 "worker_running": service.worker_running()})
                return
            if path.startswith("/api/queues/"):
                name = path[len("/api/queues/"):]
                if "/" in name:
                    self._send(404, {"ok": False, "error": "not found"})
                    return
                try:
                    self._send(200, {"ok": True, "queue": service.detail(name)})
                except KeyError:
                    self._send(404, {"ok": False, "error": "queue_not_found",
                                     "queue": name})
                return
            if path == "/api/worker":
                self._send(200, {"ok": True, "worker_running": service.worker_running()})
                return
            self._send(404, {"ok": False, "error": "not found", "path": path})

        # ------------------------------------------------------------ POST
        def do_POST(self):
            path = urlparse(self.path).path.rstrip("/")
            if path == "/api/queues":
                def create(data):
                    name = str(data.get("name") or "").strip()
                    cap = int(data.get("capacity", 100_000))
                    if not name:
                        raise ValueError("name 不能为空")
                    if name in service.queues:
                        raise ValueError("队列 %r 已存在" % name)
                    service.open_queue(name, cap, rebuild=False)
                    return {"ok": True, "queue": service.detail(name)}
                self._json_body(create)
                return

            if path == "/api/worker/start":
                def start(data):
                    interval = float(data.get("interval", 0.2))
                    batch = int(data.get("batch", 8192))
                    started = service.start_worker(interval=interval, batch=batch)
                    return {"ok": True, "worker_running": service.worker_running(),
                            "started_now": started, "interval": interval, "batch": batch}
                self._json_body(start)
                return

            if path == "/api/worker/stop":
                service.stop_worker()
                self._send(200, {"ok": True, "worker_running": False})
                return

            prefix = "/api/queues/"
            if path.startswith(prefix):
                rest = path[len(prefix):]
                if "/" not in rest:
                    self._send(404, {"ok": False, "error": "unknown action"})
                    return
                name, action = rest.split("/", 1)
                if action == "enqueue":
                    # enqueue 的成功/失败状态码不同（满队列映射 409），单独处理
                    try:
                        data = self._read_json()
                        if "values" in data:
                            values = data["values"]
                        elif "count" in data:
                            count = int(data["count"])
                            if count < 0 or count > 10_000_000:
                                raise ValueError("count 必须在 0..10000000")
                            values = range(int(data.get("start", 0)),
                                            int(data.get("start", 0)) + count)
                        else:
                            raise ValueError("需要 values 或 count")
                        res = service.enqueue(name, values)
                        self._send(200 if res.get("ok") else 409, res)
                    except KeyError:
                        self._send(404, {"ok": False, "error": "queue_not_found",
                                         "queue": name})
                    except (ValueError, TypeError) as e:
                        self._send(400, {"ok": False, "error": "bad_request",
                                         "detail": str(e)})
                    except Exception as e:
                        self._send(500, {"ok": False, "error": "internal",
                                         "detail": repr(e)})
                    return
                if action == "drain":
                    self._json_body(lambda d: service.drain(
                        name, d.get("max")))
                    return
                if action == "clear":
                    self._json_body(lambda d: service.clear(name))
                    return
            self._send(404, {"ok": False, "error": "not found", "path": path})

    return QueueHandler


def main(argv=None):
    ap = argparse.ArgumentParser(description="p5_queue 任务队列服务")
    ap.add_argument("--host", default=os.environ.get("QUEUE_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("QUEUE_PORT", "8000")))
    ap.add_argument("--db", default=os.environ.get("QUEUE_DB", DEFAULT_DB))
    ap.add_argument("--worker", action="store_true", help="启动后台消费线程")
    ap.add_argument("--worker-interval", type=float, default=0.2)
    ap.add_argument("--worker-batch", type=int, default=8192)
    args = ap.parse_args(argv)

    service = QueueService(db_path=args.db)
    if args.worker:
        service.start_worker(interval=args.worker_interval, batch=args.worker_batch)
    handler = make_handler(service)
    httpd = ThreadingHTTPServer((args.host, args.port), handler)
    actual_port = httpd.server_address[1]
    print("p5_queue 任务服务监听 http://%s:%d  (db=%s, worker=%s)"
          % (args.host, actual_port, args.db, service.worker_running()), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
        service.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
