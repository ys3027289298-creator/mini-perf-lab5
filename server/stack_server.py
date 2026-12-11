# -*- coding: utf-8 -*-
"""任务栈服务（stdlib http.server，零第三方依赖）。

前端按接口（命名栈）看每个栈压了多深：

    GET  /                              中文监控页面 server/static/index.html
    GET  /api/health                    健康检查（含 C 拷贝后端/窗口）
    GET  /api/stacks                    所有接口（栈）的实时深度 + 任务表一致性
    GET  /api/stacks/<name>             单个栈明细 + 最近任务 + 最近压弹记录
    POST /api/stacks                    新建栈（接口）{"name":"x","capacity":100000}
    POST /api/stacks/<name>/push        整批压入 {"values":[...]} 或 {"count":N,"start":0}
                                        满栈 -> 409 + ok=False（底层返回值 0）
    POST /api/stacks/<name>/pop         整批 LIFO 弹出 {"max":M}（默认全弹）
    POST /api/stacks/<name>/drain       32 KiB 窗口分块弹空（每块一条对象记录）
    POST /api/stacks/<name>/clear       清空栈与 pending 任务
    GET  /api/records?stack=<n>&limit=  压弹记录索引（SQLite，含对象 key）
    GET  /api/objects?prefix=<p>        对象存储 key 列表
    GET  /api/objects/<key...>          读取对象（.json 元数据 / .bin 载荷）
    GET  /api/worker                    后台分块消费线程状态
    POST /api/worker/start              {"interval":0.2,"batch":8192}
    POST /api/worker/stop

用法：python3 -I server/stack_server.py [--host 127.0.0.1] [--port 8000]
      [--db server/data/stack_tasks.db] [--object-dir artifacts/object_store]
      [--worker]
"""
import argparse
import json
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))

from stack_service import StackService, DEFAULT_DB, DEFAULT_OBJECT_DIR  # noqa: E402
import perf5  # noqa: E402

STATIC_INDEX = os.path.join(_HERE, "static", "index.html")


def make_handler(service):
    class StackHandler(BaseHTTPRequestHandler):
        server_version = "p5stack/1.0"

        def log_message(self, fmt, *args):
            sys.stderr.write("[stack-server] %s\n" % (fmt % args))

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
                self._send(404, {"ok": False, "error": "stack_not_found",
                                 "detail": str(e)})
            except ValueError as e:
                self._send(400, {"ok": False, "error": "bad_request", "detail": str(e)})
            except Exception as e:  # 服务端兜底，不把堆栈抛给前端
                self._send(500, {"ok": False, "error": "internal", "detail": repr(e)})

        def _query(self):
            return parse_qs(urlparse(self.path).query)

        # ------------------------------------------------------------ GET
        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            q = parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                try:
                    with open(STATIC_INDEX, "rb") as f:
                        self._send(200, f.read(), "text/html; charset=utf-8")
                except OSError as e:
                    self._send(500, {"error": "index missing: %r" % e})
                return

            if path == "/api/health":
                self._send(200, {"ok": True, "service": "p5-stack",
                                 "stacks": service.stack_names(),
                                 "worker_running": service.worker_running(),
                                 "copy_backend": perf5.COPY_BACKEND,
                                 "window_ints": perf5.STACK_WINDOW})
                return

            if path == "/api/stacks":
                self._send(200, {"ok": True, "stacks": service.stats(),
                                 "worker_running": service.worker_running()})
                return

            if path == "/api/records":
                name = (q.get("stack") or [None])[0]
                limit = int((q.get("limit") or ["30"])[0])
                self._send(200, {"ok": True,
                                 "records": service.all_records(name, min(limit, 200))})
                return

            if path == "/api/objects":
                prefix = (q.get("prefix") or [""])[0]
                keys = service.list_objects(prefix)
                self._send(200, {"ok": True, "prefix": prefix, "objects": keys})
                return

            if path.startswith("/api/objects/"):
                key = path[len("/api/objects/"):]
                try:
                    data = service.get_object(key)
                except (OSError, ValueError) as e:
                    self._send(404, {"ok": False, "error": "object_not_found",
                                     "key": key, "detail": str(e)})
                    return
                ctype = mimetypes.guess_type(key)[0] or "application/octet-stream"
                if key.endswith(".json"):
                    ctype = "application/json; charset=utf-8"
                self._send(200, data, ctype)
                return

            if path == "/api/worker":
                self._send(200, {"ok": True, "worker_running": service.worker_running()})
                return

            if path.startswith("/api/stacks/"):
                name = path[len("/api/stacks/"):]
                if "/" in name:
                    self._send(404, {"ok": False, "error": "not found"})
                    return
                try:
                    self._send(200, {"ok": True, "stack": service.detail(name)})
                except KeyError:
                    self._send(404, {"ok": False, "error": "stack_not_found",
                                     "stack": name})
                return

            self._send(404, {"ok": False, "error": "not found", "path": path})

        # ------------------------------------------------------------ POST
        def do_POST(self):
            path = urlparse(self.path).path.rstrip("/")

            if path == "/api/stacks":
                def create(data):
                    name = str(data.get("name") or "").strip()
                    cap = int(data.get("capacity", 100_000))
                    # rebuild=True：新名字在任务表无 pending 时是空操作；
                    # 若该接口在之前的进程里已落过库，POST 重建也能恢复深度。
                    service.open_stack(name, cap, rebuild=True)
                    return {"ok": True, "stack": service.detail(name)}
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

            prefix = "/api/stacks/"
            if path.startswith(prefix):
                rest = path[len(prefix):]
                if "/" not in rest:
                    self._send(404, {"ok": False, "error": "unknown action"})
                    return
                name, action = rest.split("/", 1)

                if action == "push":
                    try:
                        data = self._read_json()
                        if "values" in data:
                            values = data["values"]
                        elif "count" in data:
                            count = int(data["count"])
                            if count < 0 or count > 10_000_000:
                                raise ValueError("count 必须在 0..10000000")
                            start = int(data.get("start", 0))
                            values = range(start, start + count)
                        else:
                            raise ValueError("需要 values 或 count")
                        res = service.push(name, values)
                        self._send(200 if res.get("ok") else 409, res)
                    except KeyError:
                        self._send(404, {"ok": False, "error": "stack_not_found",
                                         "stack": name})
                    except (ValueError, TypeError) as e:
                        self._send(400, {"ok": False, "error": "bad_request",
                                         "detail": str(e)})
                    except Exception as e:
                        self._send(500, {"ok": False, "error": "internal",
                                         "detail": repr(e)})
                    return

                if action == "pop":
                    self._json_body(lambda d: service.pop(name, d.get("max")))
                    return
                if action == "drain":
                    self._json_body(lambda d: service.drain_windowed(
                        name, int(d.get("window", 8192))))
                    return
                if action == "clear":
                    self._json_body(lambda d: service.clear(name))
                    return

            self._send(404, {"ok": False, "error": "not found", "path": path})

    return StackHandler


def main(argv=None):
    ap = argparse.ArgumentParser(description="p5-stack 任务栈服务")
    ap.add_argument("--host", default=os.environ.get("STACK_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("STACK_PORT", "8000")))
    ap.add_argument("--db", default=os.environ.get("STACK_DB", DEFAULT_DB))
    ap.add_argument("--object-dir",
                    default=os.environ.get("STACK_OBJECT_DIR", DEFAULT_OBJECT_DIR))
    ap.add_argument("--worker", action="store_true", help="启动后台 32KiB 分块消费线程")
    ap.add_argument("--worker-interval", type=float, default=0.2)
    ap.add_argument("--worker-batch", type=int, default=8192)
    args = ap.parse_args(argv)

    service = StackService(db_path=args.db, object_dir=args.object_dir)
    if args.worker:
        service.start_worker(interval=args.worker_interval, batch=args.worker_batch)
    handler = make_handler(service)
    httpd = ThreadingHTTPServer((args.host, args.port), handler)
    actual_port = httpd.server_address[1]
    print("p5-stack 任务栈服务监听 http://%s:%d  (db=%s objects=%s worker=%s backend=%s)"
          % (args.host, actual_port, args.db, args.object_dir,
             service.worker_running(), perf5.COPY_BACKEND), flush=True)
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
