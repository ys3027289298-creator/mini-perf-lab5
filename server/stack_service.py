# -*- coding: utf-8 -*-
"""服务端任务路径：p5-stack 高性能 LIFO 栈 + SQLite 任务表 + 对象存储记录。

架构（零第三方依赖，仅标准库 sqlite3/threading/hashlib + 本仓 ctypes 内核）：

    HTTP 请求
      -> StackService.push(name, values)
           -> TaskStack.push_many(values)     # 整批一次 ctypes 封送进 C 栈
           -> StackTaskDB.insert_tasks(...)   # 每个负载一行任务，status=pending
           -> stack_interface.depth = len(C栈) # 栈深写进数据库任务路径
           -> ObjectStore.put(...)            # 压批记录：JSON 元数据 + int32 载荷
      -> StackService.pop(name, max)
           -> TaskStack.pop_many(k)           # 整批一次 ctypes 封送出 C 栈（LIFO）
           -> 按 seq 倒序匹配最新 pending 任务 -> status=done
           -> 对象存储写弹批记录（LIFO 载荷 + 校验和 + sha256）

命名栈对应前端“按接口看每个栈压了多深”的每个服务接口（默认 ingest/parse/render，
也可 POST 新建）。服务重启时按 stack_task 表中 pending 行的 seq 正序整批重建
C 栈（seq 越大越靠近栈顶，重建后 LIFO 顺序不变）。

后台 worker 以固定窗口 ``P5_STACK_WINDOW=8192``（32 KiB）分块弹空，每块一次
封送、一条对象记录、一批任务转 done——与 C 层 ``p5_stack_drain`` 的窗口口径一致。
"""
from __future__ import annotations

import array
import hashlib
import json
import os
import re
import sys
import threading
import time
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))

import perf5  # noqa: E402
from object_store import FileObjectStore  # noqa: E402
from stack_db import StackTaskDB, now_ts  # noqa: E402

DEFAULT_DB = os.path.join(_HERE, "data", "stack_tasks.db")
DEFAULT_OBJECT_DIR = os.path.join(_ROOT, "artifacts", "object_store")
DEFAULT_STACKS = (("ingest", 1_000_000), ("parse", 500_000), ("render", 200_000))
MAX_CAP = 10_000_000
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class StackService:
    """拥有若干命名 TaskStack + 任务库 + 对象存储；每栈一把锁串行化任务路径。"""

    def __init__(self, db_path=None, object_dir=None, stacks=None):
        self.db_path = db_path or os.environ.get("STACK_DB") or DEFAULT_DB
        self.object_dir = object_dir or os.environ.get("STACK_OBJECT_DIR") or DEFAULT_OBJECT_DIR
        self.db = StackTaskDB(self.db_path)
        self.store = FileObjectStore(self.object_dir)
        self._locks_guard = threading.Lock()
        self._locks = {}
        self.stacks = {}
        self._worker_thread = None
        self._worker_stop = threading.Event()
        for name, cap in (stacks if stacks is not None else DEFAULT_STACKS):
            self.open_stack(name, cap, rebuild=True)

    def close(self):
        self.stop_worker()
        for st in self.stacks.values():
            st.close()
        self.db.close()

    # ------------------------------------------------------------ 栈管理
    def _lock(self, name):
        with self._locks_guard:
            lk = self._locks.get(name)
            if lk is None:
                lk = threading.RLock()
                self._locks[name] = lk
            return lk

    @staticmethod
    def valid_name(name):
        return bool(NAME_RE.match(str(name)))

    def open_stack(self, name, cap, rebuild=True):
        name = str(name)
        cap = int(cap)
        if not self.valid_name(name):
            raise ValueError("栈名非法（允许 1..64 位字母/数字/_/-）：%r" % name)
        if not (1 <= cap <= MAX_CAP):
            raise ValueError("capacity 必须在 1..%d" % MAX_CAP)
        if name in self.stacks:
            raise ValueError("栈 %r 已存在" % name)
        st = perf5.TaskStack(cap, name=name)
        self.stacks[name] = st
        self.db.ensure_stack(name, cap)
        if rebuild:
            # 重启恢复：pending 任务按 seq 正序（自底向上）整批重建进 C 栈。
            pending = self.db.oldest_pending(name, cap)
            if pending:
                vals = array.array("i", [r["value"] for r in pending])
                got = st.push_many(vals)
                if got != len(pending):
                    # 容量变更等极端情况：以 C 栈为准，多余 pending 仍在库中可查。
                    pass
                row = self.db.get_stack(name)
                self.db.apply_push(name, 0, st.depth, int(row["next_seq"]))
        return st

    def stack_names(self):
        return sorted(self.stacks.keys())

    # ------------------------------------------------------------ 对象记录
    def _write_record_object(self, name, op, payload, meta_extra, depth_before,
                              depth_after, elapsed_us, marshal_in=0, marshal_out=0):
        """把一批压/弹写成 对象存储里的 JSON 元数据 + 可选 int32 载荷。

        payload 为 array('i') 或 None；返回 (meta_key, payload_key, record_id, sha)。
        """
        rid = uuid.uuid4().hex[:16]
        date = time.strftime("%Y%m%d")
        prefix = "stack-records/%s/%s/%s" % (name, date, rid)
        payload_key = None
        payload_bytes = 0
        sha = None
        checksum = 0
        if payload is not None:
            if payload.typecode != "i" or payload.itemsize != perf5.INT_ITEMSIZE:
                payload = array.array("i", payload)
            raw = payload.tobytes()
            payload_bytes = len(raw)
            sha = hashlib.sha256(raw).hexdigest()
            checksum = sum(payload)
            payload_key = prefix + ".bin"
            self.store.put(payload_key, raw)
        meta = {
            "record_id": rid,
            "stack": name,
            "op": op,
            "created_at": now_ts(),
            "count": int(meta_extra.get("count", 0)),
            "depth_before": int(depth_before),
            "depth_after": int(depth_after),
            "capacity": int(meta_extra.get("capacity", 0)),
            "checksum": int(checksum if "checksum" not in meta_extra
                            else meta_extra["checksum"]),
            "sha256": sha,
            "payload_key": payload_key,
            "payload_bytes": payload_bytes,
            "marshal": {"in": int(marshal_in), "out": int(marshal_out)},
            "elapsed_us": round(float(elapsed_us) * 1e6, 3),
        }
        meta.update({k: v for k, v in meta_extra.items()
                     if k not in ("count", "capacity", "checksum")})
        meta_key = prefix + ".json"
        self.store.put(meta_key, json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"))
        self.db.insert_record({
            "stack_name": name, "op": op, "object_key": meta_key,
            "payload_key": payload_key, "count": meta["count"],
            "payload_bytes": payload_bytes, "checksum": meta["checksum"],
            "sha256": sha, "depth_before": depth_before, "depth_after": depth_after,
            "marshal_in": marshal_in, "marshal_out": marshal_out,
            "elapsed_us": meta["elapsed_us"],
        })
        self.db.bump_records(name, 1)
        return meta_key, payload_key, rid, sha

    # ------------------------------------------------------------ 任务路径：压
    def push(self, name, values):
        """整批压入（服务端任务入口）。返回可直接 JSON 化的报告。

        服务层在锁内按 room 做整批全有/全无判断：放不下整批时不改动 C 栈
        与任务表，写一条 reject 对象记录，返回 ok=False（HTTP 映射 409，
        底层批量函数的失败返回值恒为 0）。
        """
        if name not in self.stacks:
            raise KeyError(name)
        try:
            vals = array.array("i", [int(v) for v in values])
        except (OverflowError, TypeError, ValueError) as e:
            raise ValueError("任务负载必须是 32 位整数数组：%s" % e)
        n = len(vals)
        st = self.stacks[name]
        if n == 0:
            return {"ok": True, "accepted": 0, "rejected": 0,
                    "depth": st.depth, "capacity": st.cap}
        with self._lock(name):
            depth_before = st.depth
            if n > st.room:
                self.db.add_rejected(name, n)
                meta_key, _, rid, _ = self._write_record_object(
                    name, "reject", None,
                    {"count": n, "capacity": st.cap, "reason": "stack_full",
                     "requested": n, "room": st.room},
                    depth_before, depth_before, 0.0)
                return {"ok": False, "reason": "stack_full",
                        "accepted": 0, "rejected": n,
                        "depth": depth_before, "capacity": st.cap,
                        "record_key": meta_key, "record_id": rid,
                        "return_value": 0}
            in_before = st.bulk_in_calls
            t0 = time.perf_counter()
            got = st.push_many(vals)          # 唯一一次批量 FFI（room 已保证全入）
            elapsed = time.perf_counter() - t0
            marshal_in = st.bulk_in_calls - in_before
            if got != n:  # 理论不可达（上面已判 room）；保守按失败处理
                self.db.add_rejected(name, n)
                return {"ok": False, "reason": "partial_unexpected",
                        "accepted": got, "rejected": n - got,
                        "depth": st.depth, "capacity": st.cap}

            row = self.db.get_stack(name)
            seq0 = int(row["next_seq"])
            ts = now_ts()
            task_rows = []
            for i in range(n):
                seq = seq0 + i + 1
                tid = "%s-%d-%s" % (name, seq, uuid.uuid4().hex[:10])
                task_rows.append((tid, seq, int(vals[i]), ts))
            self.db.insert_tasks(name, task_rows)
            self.db.apply_push(name, n, st.depth, seq0 + n)

            meta_key, payload_key, rid, sha = self._write_record_object(
                name, "push", vals,
                {"count": n, "capacity": st.cap,
                 "seq_start": seq0 + 1, "seq_end": seq0 + n,
                 "wrapper_crossings": st.crossings},
                depth_before, st.depth, elapsed, marshal_in=marshal_in)
            return {"ok": True, "accepted": n, "rejected": 0,
                    "depth": st.depth, "capacity": st.cap,
                    "next_seq": seq0 + n,
                    "elapsed_us": round(elapsed * 1e6, 3),
                    "marshal_in": marshal_in,
                    "record_id": rid, "record_key": meta_key,
                    "payload_key": payload_key, "sha256": sha,
                    "object_bytes": len(vals.tobytes())}

    # ------------------------------------------------------------ 任务路径：弹
    def _pop_chunk_locked(self, name, st, k, op):
        """锁内弹出 k 个（一次批量 FFI），匹配任务、落库、写对象记录。"""
        depth_before = st.depth
        out = st.pop_many(k)                 # 唯一一次批量 FFI；LIFO list
        vals = array.array("i", out)
        pending = self.db.newest_pending(name, len(out))
        order_match = [r["value"] for r in pending] == list(out)
        if len(pending) != len(out):
            order_match = False
        self.db.mark_done([r["task_id"] for r in pending])
        self.db.apply_pop(name, len(out), st.depth)
        # 任务级明细在 SQLite stack_task；对象元数据只留 seq 范围与顺序标志，
        # 避免大块分块记录把成千上万条 task 重复写进 JSON。
        meta_extra = {
            "count": len(out), "capacity": st.cap, "order_match": order_match,
            "seq_top": pending[0]["seq"] if pending else None,
            "seq_bottom": pending[-1]["seq"] if pending else None,
        }
        meta_key, payload_key, rid, sha = self._write_record_object(
            name, op, vals, meta_extra, depth_before, st.depth, 0.0,
            marshal_out=1)
        tasks = [{"task_id": r["task_id"], "seq": r["seq"], "value": r["value"]}
                 for r in pending]
        return {"popped": len(out), "tasks": tasks, "order_match": order_match,
                "depth": st.depth, "record_id": rid, "record_key": meta_key,
                "payload_key": payload_key, "sha256": sha}

    def pop(self, name, max_n=None):
        """整批弹出至多 max_n 个（默认全弹），LIFO；对应任务转 done。"""
        if name not in self.stacks:
            raise KeyError(name)
        st = self.stacks[name]
        with self._lock(name):
            want = st.depth if max_n is None else min(int(max_n), st.depth)
            if want <= 0:
                return {"ok": True, "popped": 0, "tasks": [], "depth": 0,
                        "order_match": True, "chunks": 0}
            t0 = time.perf_counter()
            # 计时包住真实 FFI（pop_many 内一次边界调用）
            depth_before = st.depth
            out = st.pop_many(want)
            elapsed = time.perf_counter() - t0
            vals = array.array("i", out)
            pending = self.db.newest_pending(name, len(out))
            order_match = [r["value"] for r in pending] == list(out)
            if len(pending) != len(out):
                order_match = False
            self.db.mark_done([r["task_id"] for r in pending])
            self.db.apply_pop(name, len(out), st.depth)
            meta_key, payload_key, rid, sha = self._write_record_object(
                name, "pop", vals,
                {"count": len(out), "capacity": st.cap, "order_match": order_match,
                 "seq_top": pending[0]["seq"] if pending else None,
                 "seq_bottom": pending[-1]["seq"] if pending else None,
                 "elapsed_us_ffi": round(elapsed * 1e6, 3)},
                depth_before, st.depth, elapsed, marshal_out=1)
            tasks = [{"task_id": r["task_id"], "seq": r["seq"], "value": r["value"]}
                     for r in pending]
            return {"ok": True, "popped": len(out), "tasks": tasks,
                    "order_match": order_match, "depth": st.depth,
                    "elapsed_us": round(elapsed * 1e6, 3),
                    "record_id": rid, "record_key": meta_key,
                    "payload_key": payload_key, "sha256": sha, "chunks": 1}

    def drain_windowed(self, name, window=perf5.STACK_WINDOW):
        """服务端分块弹空：每块至多 window 个（默认 8192 = 32 KiB），
        每块一次封送 + 一条对象记录 + 一批任务 done。返回聚合报告。"""
        if name not in self.stacks:
            raise KeyError(name)
        window = int(window or perf5.STACK_WINDOW)
        if window <= 0:
            window = perf5.STACK_WINDOW
        st = self.stacks[name]
        all_tasks = []
        records = []
        chunks = 0
        order_ok = True
        with self._lock(name):
            while st.depth > 0:
                k = min(window, st.depth)
                r = self._pop_chunk_locked(name, st, k, "drain_chunk")
                chunks += 1
                all_tasks.extend(r["tasks"])
                records.append({"record_key": r["record_key"],
                                "payload_key": r["payload_key"],
                                "popped": r["popped"], "sha256": r["sha256"]})
                order_ok = order_ok and r["order_match"]
            return {"ok": True, "popped": len(all_tasks), "tasks": all_tasks,
                    "order_match": order_ok, "depth": 0, "chunks": chunks,
                    "window": window, "records": records}

    def clear(self, name):
        if name not in self.stacks:
            raise KeyError(name)
        st = self.stacks[name]
        with self._lock(name):
            total = st.depth
            depth_before = total
            st.clear()
            self.db.mark_cleared(name)
            meta_key, _, rid, _ = self._write_record_object(
                name, "clear", None,
                {"count": total, "capacity": st.cap},
                depth_before, 0, 0.0)
            return {"ok": True, "cleared": total, "depth": 0,
                    "record_key": meta_key, "record_id": rid}

    # ------------------------------------------------------------ 观测
    def stats(self):
        out = []
        for name in self.stack_names():
            st = self.stacks[name]
            row = self.db.get_stack(name)
            with self._lock(name):
                depth = st.depth
            pending_db = self.db.count_status(name, "pending")
            out.append({
                "stack": name,
                "capacity": st.cap,
                "depth": depth,                        # C 栈实时深度
                "pending_in_db": pending_db,           # 任务表 pending 行数
                "consistent": depth == pending_db,
                "pushed": int(row["pushed"]),
                "popped": int(row["popped"]),
                "rejected": int(row["rejected"]),
                "records": int(row["records"]),
                "utilization": round(depth / st.cap, 4),
                "window_ints": perf5.STACK_WINDOW,
                "copy_backend": perf5.COPY_BACKEND,
                "updated_at": row["updated_at"],
            })
        return out

    def detail(self, name, limit=20):
        st = next((s for s in self.stats() if s["stack"] == name), None)
        if st is None:
            raise KeyError(name)
        st["recent_tasks"] = self.db.recent_tasks(name, limit)
        st["recent_records"] = self.db.list_records(name, limit)
        return st

    def all_records(self, name=None, limit=30):
        return self.db.list_records(name, limit)

    def list_objects(self, prefix=""):
        return self.store.list(prefix or "")

    def get_object(self, key):
        return self.store.get(key)

    def object_size(self, key):
        return self.store.stat_size(key)

    # ------------------------------------------------------------ 后台消费
    def start_worker(self, interval=0.2, batch=perf5.STACK_WINDOW):
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return False
        self._worker_stop.clear()

        def loop():
            while not self._worker_stop.wait(max(0.02, float(interval))):
                for name in list(self.stacks.keys()):
                    try:
                        if self.stacks[name].depth > 0:
                            self.drain_windowed(name, batch)
                    except Exception as e:  # 后台线程不能因单个栈异常退出
                        sys.stderr.write("[stack-worker] %s: %r\n" % (name, e))

        self._worker_thread = threading.Thread(
            target=loop, name="p5-stack-worker", daemon=True)
        self._worker_thread.start()
        return True

    def stop_worker(self):
        self._worker_stop.set()
        t = self._worker_thread
        if t is not None:
            t.join(timeout=2.0)
        self._worker_thread = None

    def worker_running(self):
        return self._worker_thread is not None and self._worker_thread.is_alive()
