# -*- coding: utf-8 -*-
"""会话表（SQLite）：服务端每次按 key 取会话，命中就记一条。

表 session_hit 记录：会话键、返回值、是否命中、落在缓存表的哪个槽 (slot)、
哪个桶 (bucket)、单次取耗时、当时缓存长度/容量。前端 /api/sessions 按接口
看每个会话落在哪个槽，/api/stats 看聚合。

只用 Python 标准库 sqlite3。
"""
import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS session_hit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    session_key INTEGER NOT NULL,
    value       INTEGER,
    hit         INTEGER NOT NULL DEFAULT 0,
    slot        INTEGER,
    bucket      INTEGER,
    lookup_ns   REAL NOT NULL DEFAULT 0,
    cache_len   INTEGER NOT NULL DEFAULT 0,
    cache_cap   INTEGER NOT NULL DEFAULT 0,
    mode        TEXT
);
CREATE INDEX IF NOT EXISTS idx_session_hit_created ON session_hit(created_at, id);
CREATE INDEX IF NOT EXISTS idx_session_hit_key ON session_hit(session_key, id);
"""

COLUMNS = ("session_key", "value", "hit", "slot", "bucket",
           "lookup_ns", "cache_len", "cache_cap", "mode")

_write_lock = threading.Lock()


def default_db_path(root=None):
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(root, "server", "data")
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "lru_sessions.db")


def connect(db_path):
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    return conn


def init_db(db_path):
    connect(db_path).close()
    return db_path


def insert_hit(db_path, row):
    """插入一条会话命中记录，返回新行 id。"""
    values = [row.get(c, 0) for c in COLUMNS]
    values[COLUMNS.index("hit")] = 1 if row.get("hit") else 0
    cols = ",".join(COLUMNS)
    ph = ",".join("?" for _ in COLUMNS)
    with _write_lock:
        conn = connect(db_path)
        try:
            cur = conn.execute("INSERT INTO session_hit(%s) VALUES (%s)" % (cols, ph), values)
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()


def insert_hits(db_path, rows):
    """一次事务批量插入多条，返回首行 id（rows 为空返回 None）。"""
    if not rows:
        return None
    cols = ",".join(COLUMNS)
    ph = ",".join("?" for _ in COLUMNS)
    params = []
    for row in rows:
        vals = [row.get(c, 0) for c in COLUMNS]
        vals[COLUMNS.index("hit")] = 1 if row.get("hit") else 0
        params.append(vals)
    with _write_lock:
        conn = connect(db_path)
        try:
            cur = conn.executemany("INSERT INTO session_hit(%s) VALUES (%s)" % (cols, ph), params)
            conn.commit()
            # executemany 不保证 lastrowid，用最大 id 反推首行 id
            last = conn.execute("SELECT MAX(id) FROM session_hit").fetchone()[0]
            return (last - len(rows) + 1) if last is not None else None
        finally:
            conn.close()


def list_sessions(db_path, limit=100):
    limit = max(1, min(int(limit), 1000))
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM session_hit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_session_lookups(db_path, limit=100, mode=None):
    """最近取用记录；mode 非空时只取该来源。"""
    limit = max(1, min(int(limit), 1000))
    conn = connect(db_path)
    try:
        if mode:
            rows = conn.execute(
                "SELECT * FROM session_hit WHERE mode IN (%s) ORDER BY id DESC LIMIT ?"
                % ",".join("?" for _ in mode), tuple(mode) + (limit,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM session_hit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def latest_slots(db_path, mode=None):
    """每个会话键最近一次命中落在哪个槽（按最近一次去重）。

    mode 非空时只统计该来源（前端会话视图只看 api_lookup/api_batch，
    避免验收运行写入的采样行混进来）。
    """
    conn = connect(db_path)
    try:
        if mode:
            rows = conn.execute(
                "SELECT h.* FROM session_hit h JOIN ("
                "  SELECT session_key, MAX(id) AS mid FROM session_hit"
                "  WHERE hit=1 AND mode IN (%s) GROUP BY session_key"
                ") m ON h.id = m.mid ORDER BY h.session_key" % ",".join("?" for _ in mode),
                tuple(mode)).fetchall()
        else:
            rows = conn.execute(
                "SELECT h.* FROM session_hit h JOIN ("
                "  SELECT session_key, MAX(id) AS mid FROM session_hit"
                "  WHERE hit=1 GROUP BY session_key"
                ") m ON h.id = m.mid ORDER BY h.session_key").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def stats(db_path, mode=None):
    conn = connect(db_path)
    where = ""
    params = ()
    if mode:
        where = " WHERE mode IN (%s)" % ",".join("?" for _ in mode)
        params = tuple(mode)
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS lookups, "
            "COALESCE(SUM(hit),0) AS hits, "
            "COALESCE(COUNT(DISTINCT session_key),0) AS sessions, "
            "COALESCE(AVG(CASE WHEN hit=1 THEN lookup_ns END),0) AS avg_hit_ns, "
            "COALESCE(AVG(CASE WHEN hit=1 AND mode='api_batch' THEN lookup_ns END),0) AS avg_batch_ns, "
            "COALESCE(AVG(CASE WHEN hit=1 AND mode='api_lookup' THEN lookup_ns END),0) AS avg_single_ns, "
            "COALESCE(MIN(CASE WHEN hit=1 THEN lookup_ns END),0) AS min_hit_ns, "
            "COALESCE(MAX(cache_cap),0) AS max_cap "
            "FROM session_hit" + where, params).fetchone()
        return dict(row)
    finally:
        conn.close()
