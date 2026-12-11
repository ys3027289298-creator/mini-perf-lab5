# -*- coding: utf-8 -*-
"""SQLite 持久化层：栈接口深度表 + 任务表 + 压弹记录索引表（标准库，零依赖）。

题面落地：
  * ``stack_interface`` —— 每个服务端“接口”（命名栈）一行，``depth`` 与
    C 任务栈的实时长度一致（深度写进数据库的任务路径），并可用
    ``SELECT count(*) FROM stack_task WHERE stack_name=? AND status='pending'``
    交叉核对；
  * ``stack_task`` —— 任务表，每个压入的 int 负载一行，带栈内单调 seq；
    LIFO 弹出时按 seq 倒序匹配最新的 pending 任务并置 done；
  * ``push_pop_record`` —— 压/弹批次记录的索引（对象 key、字节数、sha256、
    深度前后、耗时、封送次数）；记录本体（元数据 JSON + int32 载荷 .bin）
    在对象存储里，见 ``object_store.py``。

单连接 + 可重入锁，供 ThreadingHTTPServer 并发使用。
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time


def now_ts():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


SCHEMA = """
CREATE TABLE IF NOT EXISTS stack_interface (
    stack_name TEXT PRIMARY KEY,
    capacity   INTEGER NOT NULL,
    depth      INTEGER NOT NULL DEFAULT 0,   -- 与 C 栈 n 同步的当前深度
    next_seq   INTEGER NOT NULL DEFAULT 0,    -- 该栈下一个单调序号
    pushed     INTEGER NOT NULL DEFAULT 0,
    popped     INTEGER NOT NULL DEFAULT 0,
    rejected   INTEGER NOT NULL DEFAULT 0,
    records    INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stack_task (
    task_id    TEXT PRIMARY KEY,
    stack_name TEXT NOT NULL,
    seq        INTEGER NOT NULL,             -- 栈内单调序号；seq 越大越靠近栈顶
    value      INTEGER NOT NULL,             -- 压入的 int 负载（即栈元素）
    status     TEXT NOT NULL,                -- pending | done | cleared
    created_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE(stack_name, seq)
);
CREATE INDEX IF NOT EXISTS idx_stack_task_pending
    ON stack_task(stack_name, status, seq DESC);
CREATE TABLE IF NOT EXISTS push_pop_record (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    stack_name    TEXT NOT NULL,
    op            TEXT NOT NULL,             -- push | pop | drain_chunk | reject | clear
    object_key    TEXT,                       -- 元数据 JSON 对象 key
    payload_key   TEXT,                       -- int32 载荷 .bin 对象 key（可空）
    count         INTEGER NOT NULL DEFAULT 0,
    payload_bytes INTEGER NOT NULL DEFAULT 0,
    checksum      INTEGER NOT NULL DEFAULT 0,
    sha256        TEXT,
    depth_before  INTEGER NOT NULL DEFAULT 0,
    depth_after   INTEGER NOT NULL DEFAULT 0,
    marshal_in    INTEGER NOT NULL DEFAULT 0,
    marshal_out   INTEGER NOT NULL DEFAULT 0,
    elapsed_us    REAL NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_push_pop_record_stack
    ON push_pop_record(stack_name, id DESC);
"""


class StackTaskDB:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        with self.lock:
            self.conn.close()

    # ------------------------------------------------------------ 栈接口
    def get_stack(self, name):
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM stack_interface WHERE stack_name=?", (name,)).fetchone()
            return dict(row) if row else None

    def list_stacks(self):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM stack_interface ORDER BY stack_name").fetchall()
            return [dict(r) for r in rows]

    def ensure_stack(self, name, cap):
        ts = now_ts()
        with self.lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO stack_interface"
                " (stack_name,capacity,depth,next_seq,pushed,popped,rejected,records,updated_at)"
                " VALUES (?,?,0,0,0,0,0,0,?)", (name, cap, ts))
            self.conn.execute(
                "UPDATE stack_interface SET capacity=?, updated_at=? WHERE stack_name=?",
                (cap, ts, name))
            self.conn.commit()

    def apply_push(self, name, n, depth, next_seq):
        with self.lock:
            self.conn.execute(
                "UPDATE stack_interface SET depth=?, next_seq=?, pushed=pushed+?,"
                " updated_at=? WHERE stack_name=?",
                (depth, next_seq, n, now_ts(), name))
            self.conn.commit()

    def apply_pop(self, name, k, depth):
        with self.lock:
            self.conn.execute(
                "UPDATE stack_interface SET depth=?, popped=popped+?, updated_at=?"
                " WHERE stack_name=?", (depth, k, now_ts(), name))
            self.conn.commit()

    def add_rejected(self, name, n):
        with self.lock:
            self.conn.execute(
                "UPDATE stack_interface SET rejected=rejected+?, updated_at=?"
                " WHERE stack_name=?", (n, now_ts(), name))
            self.conn.commit()

    def bump_records(self, name, n=1):
        with self.lock:
            self.conn.execute(
                "UPDATE stack_interface SET records=records+?, updated_at=?"
                " WHERE stack_name=?", (n, now_ts(), name))
            self.conn.commit()

    def mark_cleared(self, name):
        with self.lock:
            self.conn.execute(
                "UPDATE stack_task SET status='cleared' WHERE stack_name=? AND status='pending'",
                (name,))
            self.conn.execute(
                "UPDATE stack_interface SET depth=0, updated_at=? WHERE stack_name=?",
                (now_ts(), name))
            self.conn.commit()

    # ------------------------------------------------------------ 任务表
    def insert_tasks(self, name, rows):
        """rows: [(task_id, seq, value, created_at), ...]，一次事务批量插入。"""
        with self.lock:
            self.conn.executemany(
                "INSERT INTO stack_task(task_id,stack_name,seq,value,status,created_at)"
                " VALUES (?,?,?,?, 'pending', ?)",
                [(tid, name, seq, val, ts) for (tid, seq, val, ts) in rows])
            self.conn.commit()

    def newest_pending(self, name, limit):
        """LIFO 弹出对应最新的 pending 任务：seq 倒序取 limit 行。"""
        with self.lock:
            rows = self.conn.execute(
                "SELECT task_id,seq,value FROM stack_task"
                " WHERE stack_name=? AND status='pending' ORDER BY seq DESC LIMIT ?",
                (name, int(limit))).fetchall()
            return [dict(r) for r in rows]

    def oldest_pending(self, name, limit):
        """重启重建用：seq 正序（自底向上）取 pending。"""
        with self.lock:
            rows = self.conn.execute(
                "SELECT task_id,seq,value FROM stack_task"
                " WHERE stack_name=? AND status='pending' ORDER BY seq ASC LIMIT ?",
                (name, int(limit))).fetchall()
            return [dict(r) for r in rows]

    def count_status(self, name, status):
        with self.lock:
            return int(self.conn.execute(
                "SELECT COUNT(*) FROM stack_task WHERE stack_name=? AND status=?",
                (name, status)).fetchone()[0])

    def mark_done(self, task_ids):
        if not task_ids:
            return
        ts = now_ts()
        with self.lock:
            self.conn.executemany(
                "UPDATE stack_task SET status='done', finished_at=? WHERE task_id=?",
                [(ts, tid) for tid in task_ids])
            self.conn.commit()

    def recent_tasks(self, name, limit=20):
        with self.lock:
            rows = self.conn.execute(
                "SELECT task_id,seq,value,status,created_at,finished_at FROM stack_task"
                " WHERE stack_name=? ORDER BY seq DESC LIMIT ?",
                (name, int(limit))).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------ 记录索引
    def insert_record(self, rec):
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO push_pop_record"
                "(stack_name,op,object_key,payload_key,count,payload_bytes,checksum,"
                " sha256,depth_before,depth_after,marshal_in,marshal_out,elapsed_us,created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rec["stack_name"], rec["op"], rec.get("object_key"),
                 rec.get("payload_key"), int(rec["count"]), int(rec["payload_bytes"]),
                 int(rec["checksum"]), rec.get("sha256"), int(rec["depth_before"]),
                 int(rec["depth_after"]), int(rec.get("marshal_in", 0)),
                 int(rec.get("marshal_out", 0)), float(rec.get("elapsed_us", 0.0)),
                 now_ts()))
            self.conn.commit()
            return cur.lastrowid

    def list_records(self, name=None, limit=30):
        with self.lock:
            if name:
                rows = self.conn.execute(
                    "SELECT * FROM push_pop_record WHERE stack_name=?"
                    " ORDER BY id DESC LIMIT ?", (name, int(limit))).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM push_pop_record ORDER BY id DESC LIMIT ?",
                    (int(limit),)).fetchall()
            return [dict(r) for r in rows]
