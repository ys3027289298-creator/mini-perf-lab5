# -*- coding: utf-8 -*-
"""队列弹出基准表（SQLite，标准库 sqlite3，无第三方依赖）。

表 queue_pop：
  id      自增主键
  ts      ISO 时间戳
  n       本次弹出规模
  mode    路径（chunked / bulk / speedup / server）
  best_us 本次最优耗时（微秒）
  limit_us 对应判据门限（无门限为 NULL）
  passed  是否达标
  note    备注
"""
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS queue_pop(
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       TEXT    NOT NULL,
    n        INTEGER NOT NULL,
    mode     TEXT    NOT NULL,
    best_us  REAL    NOT NULL,
    limit_us REAL,
    passed   INTEGER NOT NULL,
    note     TEXT
);
CREATE INDEX IF NOT EXISTS idx_queue_pop_ts ON queue_pop(ts DESC);
"""


def default_db_path(root=None):
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "server", "data", "queue_bench.db")


def init_db(db_path):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)
    con.commit()
    con.close()
    return db_path


def insert_row(db_path, row):
    init_db(db_path)
    con = sqlite3.connect(db_path)
    cur = con.execute(
        "INSERT INTO queue_pop(ts, n, mode, best_us, limit_us, passed, note)"
        " VALUES(?,?,?,?,?,?,?)",
        (row.get("ts") or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
         int(row["n"]), row["mode"], float(row["best_us"]),
         None if row.get("limit_us") is None else float(row["limit_us"]),
         1 if row.get("passed") else 0, row.get("note")))
    con.commit()
    rid = cur.lastrowid
    con.close()
    return rid


def query_rows(db_path, limit=100):
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute(
        "SELECT * FROM queue_pop ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
    con.close()
    return rows


def stats(db_path):
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    row = con.execute(
        "SELECT COUNT(*) runs, COALESCE(SUM(n),0) total_elements,"
        " COALESCE(MAX(n),0) max_n, COALESCE(MIN(best_us),0) min_us"
        " FROM queue_pop").fetchone()
    con.close()
    return {"runs": row[0], "total_elements": row[1],
            "max_n": row[2], "min_us": row[3]}
