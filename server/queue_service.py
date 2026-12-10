# -*- coding: utf-8 -*-
"""服务端任务路径：p5_queue 高性能环形队列 + SQLite 任务表。

架构（零第三方依赖，仅标准库 sqlite3/threading + 本仓 ctypes 内核）：

    HTTP 请求
      -> QueueService.enqueue(name, values)
           -> perf5.Queue.push_many(values)   # 整批一次 ctypes 封送进 C 环
           -> QueueTaskDB.insert_tasks(...)   # 每个任务一行，status=pending
           -> task_queue.depth = len(C 环)     # 队列长度进数据库任务表
      -> QueueService.drain(name, max)
           -> perf5.Queue.pop_many(max)       # 整批一次 ctypes 封送出 C 环（FIFO）
           -> task.status=pending -> done     # 按 seq 与环内顺序一一对应

``task_queue`` 是每个队列一行的积压长度表（depth 与 C 环 len 实时一致，
并可用 ``SELECT count(*) FROM task WHERE queue=? AND status='pending'``
交叉核对）；``task`` 是任务表，每行一个入队的 int 负载及其 FIFO 序号。
服务重启时按 task 表中 pending 行的 value 顺序整批重建 C 环。
"""
import array
import os
import sqlite3
import threading
import time
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
import sys  # noqa: E402
sys.path.insert(0, os.path.join(_ROOT, "python"))
import perf5  # noqa: E402

DEFAULT_DB = os.path.join(_HERE, "data", "queue_tasks.db")
DEFAULT_QUEUES = (("default", 100_000), ("image", 100_000), ("email", 100_000))
MAX_CAP = 10_000_000


def now_ts():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class QueueTaskDB:
    """SQLite 任务表 + 队列长度表；单连接 + 可重入锁串行化所有访问。"""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS task_queue (
        queue_name TEXT PRIMARY KEY,
        capacity   INTEGER NOT NULL,
        depth      INTEGER NOT NULL DEFAULT 0,   -- 与 C 环 len 同步的积压长度
        next_seq   INTEGER NOT NULL DEFAULT 0,    -- 该队列下一个 FIFO 序号
        enqueued   INTEGER NOT NULL DEFAULT 0,
        dequeued   INTEGER NOT NULL DEFAULT 0,
        rejected   INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS task (
        task_id    TEXT PRIMARY KEY,
        queue_name TEXT NOT NULL,
        seq        INTEGER NOT NULL,             -- 队列内单调序号，决定 FIFO
        value      INTEGER NOT NULL,             -- 入队的 int 负载（即环元素）
        status     TEXT NOT NULL,                -- pending | done | cleared
        created_at TEXT NOT NULL,
        finished_at TEXT,
        UNIQUE(queue_name, seq)
    );
    CREATE INDEX IF NOT EXISTS idx_task_queue_status
        ON task(queue_name, status, seq);
    """

    def __init__(self, path):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(self.SCHEMA)
        self.conn.commit()

    def close(self):
        with self.lock:
            self.conn.close()

    def get_queue(self, name):
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM task_queue WHERE queue_name=?", (name,)).fetchone()
            return dict(row) if row else None

    def list_queues(self):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM task_queue ORDER BY queue_name").fetchall()
            return [dict(r) for r in rows]

    def ensure_queue(self, name, cap):
        ts = now_ts()
        with self.lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO task_queue"
                " (queue_name,capacity,depth,next_seq,enqueued,dequeued,rejected,updated_at)"
                " VALUES (?,?,0,0,0,0,0,?)", (name, cap, ts))
            self.conn.execute(
                "UPDATE task_queue SET capacity=?, updated_at=? WHERE queue_name=?",
                (cap, ts, name))
            self.conn.commit()

    def apply_enqueue(self, name, n, depth, next_seq):
        with self.lock:
            self.conn.execute(
                "UPDATE task_queue SET depth=?, next_seq=?, enqueued=enqueued+?,"
                " updated_at=? WHERE queue_name=?",
                (depth, next_seq, n, now_ts(), name))
            self.conn.commit()

    def add_rejected(self, name, n):
        with self.lock:
            self.conn.execute(
                "UPDATE task_queue SET rejected=rejected+?, updated_at=? WHERE queue_name=?",
                (n, now_ts(), name))
            self.conn.commit()

    def insert_tasks(self, name, rows):
        """rows: [(task_id, seq, value, created_at), ...]，一次事务批量插入。"""
        with self.lock:
            self.conn.executemany(
                "INSERT INTO task(task_id,queue_name,seq,value,status,created_at)"
                " VALUES (?,?,?,?, 'pending', ?)",
                [(tid, name, seq, val, ts) for (tid, seq, val, ts) in rows])
            self.conn.commit()

    def oldest_pending(self, name, limit):
        with self.lock:
            rows = self.conn.execute(
                "SELECT task_id,seq,value FROM task WHERE queue_name=? AND status='pending'"
                " ORDER BY seq ASC LIMIT ?", (name, int(limit))).fetchall()
            return [dict(r) for r in rows]

    def count_status(self, name, status):
        with self.lock:
            return int(self.conn.execute(
                "SELECT COUNT(*) FROM task WHERE queue_name=? AND status=?",
                (name, status)).fetchone()[0])

    def mark_done(self, task_ids):
        if not task_ids:
            return
        ts = now_ts()
        with self.lock:
            self.conn.executemany(
                "UPDATE task SET status='done', finished_at=? WHERE task_id=?",
                [(ts, tid) for tid in task_ids])
            self.conn.commit()

    def apply_drain(self, name, k, depth):
        with self.lock:
            self.conn.execute(
                "UPDATE task_queue SET depth=?, dequeued=dequeued+?, updated_at=?"
                " WHERE queue_name=?", (depth, k, now_ts(), name))
            self.conn.commit()

    def mark_cleared(self, name):
        with self.lock:
            self.conn.execute(
                "UPDATE task SET status='cleared' WHERE queue_name=? AND status='pending'",
                (name,))
            self.conn.execute(
                "UPDATE task_queue SET depth=0, updated_at=? WHERE queue_name=?",
                (now_ts(), name))
            self.conn.commit()

    def recent_tasks(self, name, limit=20):
        with self.lock:
            rows = self.conn.execute(
                "SELECT task_id,seq,value,status,created_at,finished_at FROM task"
                " WHERE queue_name=? ORDER BY seq DESC LIMIT ?", (name, int(limit))).fetchall()
            return [dict(r) for r in rows]


class QueueService:
    """拥有若干命名 p5_queue 环 + 一个任务库；每队列一把锁串行化任务路径。"""

    def __init__(self, db_path=None, queues=None):
        self.db_path = db_path or os.environ.get("QUEUE_DB") or DEFAULT_DB
        self.db = QueueTaskDB(self.db_path)
        self._locks_guard = threading.Lock()
        self._locks = {}
        self.queues = {}
        self._worker_thread = None
        self._worker_stop = threading.Event()
        for name, cap in (queues if queues is not None else DEFAULT_QUEUES):
            self.open_queue(name, cap, rebuild=True)

    # ------------------------------------------------------------ 队列管理
    def _lock(self, name):
        with self._locks_guard:
            lk = self._locks.get(name)
            if lk is None:
                lk = threading.RLock()
                self._locks[name] = lk
            return lk

    def open_queue(self, name, cap, rebuild=True):
        name = str(name)
        cap = int(cap)
        if not name or len(name) > 64:
            raise ValueError("队列名非法")
        if not (1 <= cap <= MAX_CAP):
            raise ValueError("capacity 必须在 1..%d" % MAX_CAP)
        q = perf5.Queue(cap, name=name)
        self.queues[name] = q
        self.db.ensure_queue(name, cap)
        if rebuild:
            # 重启恢复：把任务表里仍 pending 的任务按 FIFO 顺序整批重建进 C 环。
            pending = self.db.oldest_pending(name, cap)
            if pending:
                vals = array.array("i", [r["value"] for r in pending])
                got = q.push_many(vals)
                if got != len(pending):
                    # 容量变更等极端情况：以 C 环为准，多余 pending 保持在库中可查。
                    pass
                self.db.apply_enqueue(name, 0, len(q), self.db.get_queue(name)["next_seq"])
        return q

    def queue_names(self):
        return sorted(self.queues.keys())

    # ------------------------------------------------------------ 任务路径
    def enqueue(self, name, values):
        """整批入队（服务端任务入口）。返回可直接 JSON 化的报告。

        整批只过一次 ctypes 边界；放不下时 C 层全有或全无返回 0，
        服务层记 rejected 并返回 ok=False（HTTP 层映射为 409）。
        """
        if name not in self.queues:
            raise KeyError(name)
        try:
            vals = array.array("i", [int(v) for v in values])
        except (OverflowError, TypeError, ValueError) as e:
            raise ValueError("任务负载必须是 32 位整数数组：%s" % e)
        n = len(vals)
        if n == 0:
            return {"ok": True, "accepted": 0, "rejected": 0,
                    "depth": len(self.queues[name]), "capacity": self.queues[name].cap}
        with self._lock(name):
            q = self.queues[name]
            got = q.push_many(vals)           # 唯一一次批量 FFI
            if got != n:
                self.db.add_rejected(name, n)
                return {"ok": False, "reason": "queue_full",
                        "accepted": 0, "rejected": n,
                        "depth": len(q), "capacity": q.cap}
            row = self.db.get_queue(name)
            seq0 = int(row["next_seq"])
            ts = now_ts()
            rows = []
            for i in range(n):
                seq = seq0 + i + 1
                tid = "%s-%d-%s" % (name, seq, uuid.uuid4().hex[:10])
                rows.append((tid, seq, int(vals[i]), ts))
            self.db.insert_tasks(name, rows)
            self.db.apply_enqueue(name, n, len(q), seq0 + n)
            return {"ok": True, "accepted": n, "rejected": 0,
                    "depth": len(q), "capacity": q.cap,
                    "next_seq": seq0 + n,
                    "marshal_crossings_instance": q.marshal_crossings}

    def drain(self, name, max_n=None):
        """整批弹出并把对应任务标记 done；环顺序与库内 seq 顺序一一对应。"""
        if name not in self.queues:
            raise KeyError(name)
        with self._lock(name):
            q = self.queues[name]
            want = len(q) if max_n is None else min(int(max_n), len(q))
            if want <= 0:
                return {"ok": True, "popped": 0, "tasks": [], "depth": len(q),
                        "order_match": True}
            out = q.pop_many(want)            # 唯一一次批量 FFI
            vals = list(out)
            pending = self.db.oldest_pending(name, len(vals))
            order_match = [r["value"] for r in pending] == vals
            if len(pending) != len(vals):
                # 正常不会发生（入队与落库同锁同序）；保守起见仍按实际弹出处理。
                order_match = False
            self.db.mark_done([r["task_id"] for r in pending])
            self.db.apply_drain(name, len(vals), len(q))
            tasks = [{"task_id": r["task_id"], "seq": r["seq"], "value": r["value"]}
                     for r in pending]
            return {"ok": True, "popped": len(vals), "tasks": tasks,
                    "depth": len(q), "order_match": order_match}

    def clear(self, name):
        if name not in self.queues:
            raise KeyError(name)
        with self._lock(name):
            q = self.queues[name]
            q.pop_many(len(q))
            self.db.mark_cleared(name)
            return {"ok": True, "depth": 0}

    # ------------------------------------------------------------ 观测
    def stats(self):
        out = []
        for name in self.queue_names():
            q = self.queues[name]
            row = self.db.get_queue(name)
            with self._lock(name):
                depth = len(q)   # 与 drain/enqueue 同一把锁，避免读到半边更新
            pending_db = self.db.count_status(name, "pending")
            out.append({
                "queue": name,
                "capacity": q.cap,
                "depth": depth,                       # C 环实时长度
                "pending_in_db": pending_db,          # 任务表 pending 行数
                "consistent": depth == pending_db,
                "enqueued": int(row["enqueued"]),
                "dequeued": int(row["dequeued"]),
                "rejected": int(row["rejected"]),
                "utilization": round(depth / q.cap, 4),
                "updated_at": row["updated_at"],
            })
        return out

    def detail(self, name, limit=20):
        st = next((s for s in self.stats() if s["queue"] == name), None)
        if st is None:
            raise KeyError(name)
        st["recent_tasks"] = self.db.recent_tasks(name, limit)
        return st

    # ------------------------------------------------------------ 后台消费
    def start_worker(self, interval=0.2, batch=8192):
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return False
        self._worker_stop.clear()

        def loop():
            while not self._worker_stop.wait(max(0.02, float(interval))):
                for name in list(self.queues.keys()):
                    try:
                        if len(self.queues[name]) > 0:
                            self.drain(name, batch)
                    except Exception as e:  # 后台线程不能因单个队列异常退出
                        sys.stderr.write("[queue-worker] %s: %r\n" % (name, e))

        self._worker_thread = threading.Thread(
            target=loop, name="p5-queue-worker", daemon=True)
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

    def close(self):
        self.stop_worker()
        self.db.close()
