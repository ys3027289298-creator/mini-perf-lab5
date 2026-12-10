# -*- coding: utf-8 -*-
"""服务端冒烟：起一个临时实例，走一遍接口，确认命中/未命中/槽位/落库。

运行： python3 -I tests/test_server_smoke.py
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


PORT = _free_port()
BASE = "http://127.0.0.1:%d" % PORT
# 直连本机，绕开环境里的 HTTP(S)_PROXY
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def req(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    r = urllib.request.Request(BASE + path, data=data,
                               headers={"Content-Type": "application/json"})
    with _OPENER.open(r, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    tmpdir = tempfile.mkdtemp(prefix="lru_smoke_")
    db = os.path.join(tmpdir, "sessions.db")
    proc = subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "server", "lru_server.py"),
         "--port", str(PORT), "--db", db, "--cap", "1000"])
    fails = []

    def check(cond, msg):
        print(("ok   " if cond else "FAIL ") + msg)
        if not cond:
            fails.append(msg)

    try:
        ready = False
        for _ in range(100):
            if proc.poll() is not None:
                print("FAIL 服务进程提前退出 rc=%s" % proc.returncode)
                fails.append("server exited")
                break
            try:
                req("/api/health")
                ready = True
                break
            except Exception:
                time.sleep(0.1)
        if not ready:
            if "server exited" not in fails:
                check(False, "服务未能就绪")
            return 1

        h = req("/api/health")
        check(h["ok"] and h["cap"] == 1000, "health 正常，容量 1000")

        hit = req("/api/lookup", {"key": 42})
        check(hit["hit"] is True and hit["value"] is not None, "会话 42 命中")
        check(isinstance(hit["slot"], int) and 0 <= hit["slot"] < 1000, "命中回报槽位")

        miss = req("/api/lookup", {"key": 999999})
        check(miss["hit"] is False and miss["value"] is None, "不存在的会话未命中")
        check(miss["slot"] is None, "未命中无槽位")

        batch = req("/api/lookup", {"keys": [1, 2, 3, 999999]})
        check(batch["n"] == 4 and batch["hits"] == 3 and batch["misses"] == 1,
              "整批取命中/未命中计数正确")

        slots = req("/api/slots")["rows"]
        keys = {r["session_key"] for r in slots}
        check({1, 2, 3, 42} <= keys, "槽位视图含各会话")
        check(all(r["hit"] for r in slots), "槽位视图只含命中记录")

        st = req("/api/stats")
        check(st["lookups"] >= 6 and st["sessions"] >= 4, "统计随取用增长")

        check(os.path.exists(db), "数据库文件已落盘")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    if fails:
        print("\nSERVER_SMOKE FAILED: %d 项失败" % len(fails))
        return 1
    print("\nSERVER_SMOKE PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
