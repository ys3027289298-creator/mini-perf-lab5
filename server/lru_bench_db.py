# -*- coding: utf-8 -*-
"""LRU 缓存基准表（SQLite）。

服务端每次 /api/put 把“这一批放了多少条、放/取单次耗时、命中与淘汰数、
额外内存占表比、顺序校验”落进 lru_bench 表；bench/lru_acceptance.py 的
逐档验收结果也写同一张表，前端通过 /api/bench 读取每次记录。

只用 Python 标准库 sqlite3，无需额外依赖。
"""
import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS lru_bench (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    mode          TEXT NOT NULL,
    cap           INTEGER NOT NULL,
    batch         INTEGER NOT NULL DEFAULT 0,
    ns_per_put    REAL NOT NULL DEFAULT 0,
    ns_per_get    REAL NOT NULL DEFAULT 0,
    slow_ns       REAL NOT NULL DEFAULT 0,
    speedup_x     REAL NOT NULL DEFAULT 0,
    limit_ns      REAL NOT NULL DEFAULT 0,
    hits          INTEGER NOT NULL DEFAULT 0,
    misses        INTEGER NOT NULL DEFAULT 0,
    evictions     INTEGER NOT NULL DEFAULT 0,
    aux_bytes     INTEGER NOT NULL DEFAULT 0,
    table_bytes   INTEGER NOT NULL DEFAULT 0,
    aux_ratio     REAL NOT NULL DEFAULT 0,
    order_ok      INTEGER NOT NULL DEFAULT 0,
    passed        INTEGER NOT NULL DEFAULT 0,
    note          TEXT
);
CREATE INDEX IF NOT EXISTS idx_lru_bench_created ON lru_bench(created_at, id);
"""

_write_lock = threading.Lock()

COLUMNS = (
    "mode", "cap", "batch", "ns_per_put", "ns_per_get", "slow_ns", "speedup_x",
    "limit_ns", "hits", "misses", "evictions", "aux_bytes", "table_bytes",
    "aux_ratio", "order_ok", "passed", "note",
)


def default_db_path(root=None):
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(root, "server", "data")
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "lru_bench.db")


def connect(db_path):
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.executescript(SCHEMA)
    return conn


def init_db(db_path):
    conn = connect(db_path)
    conn.close()
    return db_path


def insert_row(db_path, row):
    values = []
    for col in COLUMNS:
        v = row.get(col)
        if col in ("order_ok", "passed"):
            v = 1 if v else 0
        elif v is None and col != "note":
            v = 0
        values.append(v)
    placeholders = ",".join("?" for _ in COLUMNS)
    cols = ",".join(COLUMNS)
    with _write_lock:
        conn = connect(db_path)
        try:
            cur = conn.execute(
                "INSERT INTO lru_bench(%s) VALUES (%s)" % (cols, placeholders), values)
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()


def list_rows(db_path, limit=50):
    limit = max(1, min(int(limit), 500))
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM lru_bench ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def stats(db_path):
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS runs, "
            "COALESCE(SUM(batch),0) AS total_puts, "
            "COALESCE(AVG(ns_per_put),0) AS avg_ns_per_put, "
            "COALESCE(MIN(ns_per_put),0) AS best_ns_per_put, "
            "COALESCE(SUM(evictions),0) AS total_evictions, "
            "COALESCE(MAX(cap),0) AS max_cap, "
            "SUM(CASE WHEN passed=1 THEN 1 ELSE 0 END) AS passed_runs "
            "FROM lru_bench").fetchone()
        return dict(row)
    finally:
        conn.close()
