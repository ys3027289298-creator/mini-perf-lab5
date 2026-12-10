# -*- coding: utf-8 -*-
"""动态数组基准表（SQLite）。

服务端每次 /api/push 把“这一批推了多少个元素、触发多少次扩容、耗时、
顺序校验、堆占用比”落进 vec_bench 表；bench/vec_acceptance.py 的逐档
验收结果也写同一张表，前端通过 /api/bench 按接口读取每次推送记录。

只用 Python 标准库 sqlite3，无需额外依赖。
"""
import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS vec_bench (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at         TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    mode               TEXT NOT NULL,
    batch_size         INTEGER NOT NULL,
    pushed             INTEGER NOT NULL DEFAULT 0,
    len                INTEGER NOT NULL DEFAULT 0,
    cap                INTEGER NOT NULL DEFAULT 0,
    grows              INTEGER NOT NULL DEFAULT 0,
    marshal_crossings  INTEGER NOT NULL DEFAULT 0,
    push_ms            REAL NOT NULL DEFAULT 0,
    verify_ms          REAL NOT NULL DEFAULT 0,
    elapsed_ms         REAL NOT NULL DEFAULT 0,
    order_ok           INTEGER NOT NULL DEFAULT 0,
    heap_bytes         INTEGER NOT NULL DEFAULT 0,
    input_bytes        INTEGER NOT NULL DEFAULT 0,
    heap_ratio         REAL NOT NULL DEFAULT 0,
    note               TEXT
);
CREATE INDEX IF NOT EXISTS idx_vec_bench_created ON vec_bench(created_at, id);
"""

# 写入串行化，避免 ThreadingHTTPServer 并发下 SQLite 写锁竞争
_write_lock = threading.Lock()

COLUMNS = (
    "mode", "batch_size", "pushed", "len", "cap", "grows",
    "marshal_crossings", "push_ms", "verify_ms", "elapsed_ms",
    "order_ok", "heap_bytes", "input_bytes", "heap_ratio", "note",
)


def default_db_path(root=None):
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(root, "server", "data")
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "vec_bench.db")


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
    """插入一条基准记录，返回新行 id。row 的键见 COLUMNS；缺省的数值列补 0。"""
    values = []
    for col in COLUMNS:
        v = row.get(col)
        if col == "order_ok":
            v = 1 if v else 0
        elif v is None and col != "note":
            v = 0  # 所有数值列都是 NOT NULL，显式 None 不会触发列默认值
        values.append(v)
    placeholders = ",".join("?" for _ in COLUMNS)
    cols = ",".join(COLUMNS)
    with _write_lock:
        conn = connect(db_path)
        try:
            cur = conn.execute(
                "INSERT INTO vec_bench(%s) VALUES (%s)" % (cols, placeholders),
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
            "SELECT * FROM vec_bench ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def stats(db_path):
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS runs, "
            "COALESCE(SUM(batch_size),0) AS total_elements, "
            "COALESCE(MAX(grows),0) AS max_grows, "
            "COALESCE(MAX(batch_size),0) AS max_batch, "
            "COALESCE(AVG(push_ms),0) AS avg_push_ms, "
            "SUM(CASE WHEN order_ok=1 THEN 1 ELSE 0 END) AS ok_runs "
            "FROM vec_bench").fetchone()
        return dict(row)
    finally:
        conn.close()
