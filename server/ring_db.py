# -*- coding: utf-8 -*-
"""环形缓冲基准表（SQLite）。

表结构：
  ring_bench    —— 一次容量档的基准行（run_id, cap, ...）
  ring_check    —— 八条判据的逐条结论
  ring_snapshot —— 压测结束时的环窗口快照（最旧..最新）

前端与接口都只读这里；新数据由 bench/ring_acceptance.py 落库。
"""
import os
import sqlite3
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(_HERE, "data", "ring_bench.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS ring_bench (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    source       TEXT NOT NULL,
    cap          INTEGER NOT NULL,
    pushes       INTEGER NOT NULL,
    push_ok      INTEGER NOT NULL,
    push_failed  INTEGER NOT NULL,
    len_after    INTEGER NOT NULL,
    order_ok     INTEGER NOT NULL,
    push_ns      REAL,
    pop_ns       REAL,
    limit_ns     REAL NOT NULL,
    gate_ok      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ring_bench_run ON ring_bench(run_id);
CREATE INDEX IF NOT EXISTS idx_ring_bench_cap ON ring_bench(cap);

CREATE TABLE IF NOT EXISTS ring_check (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id   TEXT NOT NULL,
    cid      TEXT NOT NULL,
    name     TEXT NOT NULL,
    ok       INTEGER NOT NULL,
    detail   TEXT
);
CREATE INDEX IF NOT EXISTS idx_ring_check_run ON ring_check(run_id);

CREATE TABLE IF NOT EXISTS ring_snapshot (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id     TEXT NOT NULL,
    cap        INTEGER NOT NULL,
    seq        INTEGER NOT NULL,
    value      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ring_snapshot_run ON ring_snapshot(run_id);
"""


def connect(path=None):
    path = path or DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def new_run_id(prefix="ring"):
    return "%s-%s-%04d" % (prefix, time.strftime("%Y%m%dT%H%M%S"),
                           int((time.time() * 1000) % 1000))


def insert_bench(con, run_id, source, row):
    con.execute(
        "INSERT INTO ring_bench (run_id, created_at, source, cap, pushes,"
        " push_ok, push_failed, len_after, order_ok, push_ns, pop_ns,"
        " limit_ns, gate_ok) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, time.strftime("%Y-%m-%dT%H:%M:%S%z"), source, row["cap"],
         row["pushes"], row["push_ok"], row["push_failed"], row["len_after"],
         1 if row["order_ok"] else 0, row.get("push_ns"), row.get("pop_ns"),
         row["limit_ns"], 1 if row["gate_ok"] else 0))


def insert_check(con, run_id, check):
    con.execute("INSERT INTO ring_check (run_id, cid, name, ok, detail)"
                " VALUES (?,?,?,?,?)",
                (run_id, check["id"], check["name"], 1 if check["ok"] else 0,
                 check.get("detail", "")))


def insert_snapshot(con, run_id, cap, values):
    con.executemany(
        "INSERT INTO ring_snapshot (run_id, cap, seq, value) VALUES (?,?,?,?)",
        [(run_id, cap, i, int(v)) for i, v in enumerate(values)])


def latest_run(con):
    row = con.execute("SELECT run_id FROM ring_bench"
                      " ORDER BY id DESC LIMIT 1").fetchone()
    return row["run_id"] if row else None


def ring_depths(con, run_id=None):
    """每个环（按 run_id+cap 区分）当前有多深 —— 前端看板的主数据。"""
    run_id = run_id or latest_run(con)
    if not run_id:
        return run_id, []
    rows = con.execute(
        "SELECT cap, MAX(pushes) AS pushes, MAX(push_ok) AS push_ok,"
        " MAX(len_after) AS depth, MAX(order_ok) AS order_ok,"
        " MAX(push_ns) AS push_ns, MAX(pop_ns) AS pop_ns,"
        " MIN(gate_ok) AS gate_ok"
        " FROM ring_bench WHERE run_id=? GROUP BY cap ORDER BY cap", (run_id,))
    return run_id, [dict(r) for r in rows]
