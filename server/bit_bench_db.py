# -*- coding: utf-8 -*-
"""容量核对表（SQLite）。

服务端每次核对一批的容量（数这批位图占了多少位）都把结果落进
``bit_bench`` 表：这一批多少组、多少位、总共置了多少位、单次耗时、
每批的封送次数、加速比。``bench/bitcount_acceptance.py`` 的逐档验收也
写同一张表，前端通过 ``GET /api/bench`` 按接口读取每批占了多少位。

只用 Python 标准库 sqlite3，无第三方依赖。
"""
import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS bit_bench (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at         TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    mode               TEXT NOT NULL,
    groups             INTEGER NOT NULL,
    nbits              INTEGER NOT NULL,
    bitmap_bytes       INTEGER NOT NULL DEFAULT 0,
    total_bits         INTEGER NOT NULL DEFAULT 0,
    count_ms           REAL NOT NULL DEFAULT 0,
    count_groups_ms    REAL NOT NULL DEFAULT 0,
    ns_per_group       REAL NOT NULL DEFAULT 0,
    marshal_crossings  INTEGER NOT NULL DEFAULT 0,
    speedup            REAL NOT NULL DEFAULT 0,
    backend            TEXT,
    correct            INTEGER NOT NULL DEFAULT 0,
    note               TEXT
);
CREATE INDEX IF NOT EXISTS idx_bit_bench_created ON bit_bench(created_at, id);
"""

_write_lock = threading.Lock()

COLUMNS = (
    "mode", "groups", "nbits", "bitmap_bytes", "total_bits",
    "count_ms", "count_groups_ms", "ns_per_group", "marshal_crossings",
    "speedup", "backend", "correct", "note",
)
_NUMERIC = set(COLUMNS) - {"mode", "backend", "note", "correct"}


def default_db_path(root=None):
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(root, "server", "data")
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "bit_bench.db")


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
    """插入一条核对记录，返回新行 id。缺省数值列补 0。"""
    values = []
    for col in COLUMNS:
        v = row.get(col)
        if col == "correct":
            v = 1 if v else 0
        elif v is None and col in _NUMERIC:
            v = 0
        values.append(v)
    placeholders = ",".join("?" for _ in COLUMNS)
    cols = ",".join(COLUMNS)
    with _write_lock:
        conn = connect(db_path)
        try:
            cur = conn.execute(
                "INSERT INTO bit_bench(%s) VALUES (%s)" % (cols, placeholders),
                values)
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()


def list_rows(db_path, limit=50):
    limit = max(1, min(int(limit), 500))
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM bit_bench ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def stats(db_path):
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS runs, "
            "COALESCE(SUM(groups),0) AS total_groups, "
            "COALESCE(SUM(nbits),0) AS total_bits, "
            "COALESCE(MAX(groups),0) AS max_groups, "
            "COALESCE(MIN(ns_per_group),0) AS min_ns_per_group, "
            "COALESCE(MAX(speedup),0) AS max_speedup, "
            "SUM(CASE WHEN correct=1 THEN 1 ELSE 0 END) AS ok_runs "
            "FROM bit_bench").fetchone()
        return dict(row)
    finally:
        conn.close()
