# -*- coding: utf-8 -*-
"""字节块比较的基准表与按批汇总表（SQLite，标准库 sqlite3）。

三个入口共用同一张库：
  * bench/bench_compare.py —— 八条验收逐档结果写 compare_batch；
  * server/app.py          —— 服务端 /api/compare 每批调用写 compare_batch；
  * bench/rollup.py        —— 定时任务把 compare_batch 按天按批汇总进 compare_rollup。

数据库路径可用环境变量 P5CMP_DB 覆盖（测试用临时库），默认 bench/compare.db。
表结构同时服务前端看板：GET /api/summary（逐档最近验收点）、
GET /api/batches（最近每批比了多大）、GET /api/history（定时汇总）。
"""
import os
import sqlite3
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("P5CMP_DB") or os.path.join(ROOT, "bench", "compare.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS compare_batch (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              TEXT    NOT NULL,
    run_id          TEXT,
    source          TEXT    NOT NULL DEFAULT 'bench',  -- bench | server
    scenario        TEXT    NOT NULL,                    -- sweep | batch | ab-chunk | ab-py | alloc | api
    kernel          TEXT,
    size_bytes      INTEGER NOT NULL,                    -- 单块字节数（本批每对块的大小）
    pairs           INTEGER NOT NULL DEFAULT 1,          -- 本批比较的块对数
    total_bytes     INTEGER NOT NULL DEFAULT 0,         -- 本批比较覆盖的字节 = size_bytes*pairs
    block_size      INTEGER,                            -- 分块对照路径的块大小
    c_min_us        REAL,                                -- C 原生入口最小耗时
    c_med_us        REAL,
    e2e_min_us      REAL,                                -- Python API 端到端最小耗时
    e2e_med_us      REAL,
    budget_us       REAL,                                -- 该档预算（线性 40 us/MiB）
    samples         INTEGER,
    ffi_calls       INTEGER,                             -- 本批 C 入口次数（整批=1）
    marshal_in      INTEGER,
    marshal_out     INTEGER,
    correct         INTEGER NOT NULL DEFAULT 0,
    ok              INTEGER NOT NULL DEFAULT 0,
    first_diff      INTEGER,
    detail          TEXT
);
CREATE INDEX IF NOT EXISTS idx_compare_batch_ts ON compare_batch(ts, id);
CREATE INDEX IF NOT EXISTS idx_compare_batch_run ON compare_batch(run_id);
CREATE INDEX IF NOT EXISTS idx_compare_batch_size ON compare_batch(size_bytes);

CREATE TABLE IF NOT EXISTS compare_rollup (
    day             TEXT PRIMARY KEY,                    -- YYYY-MM-DD（按批汇总的时间桶）
    updated_at      TEXT NOT NULL,
    batches         INTEGER NOT NULL,                    -- 当天批次数
    pairs           INTEGER NOT NULL,
    total_bytes     INTEGER NOT NULL,                    -- 当天比较总字节
    passed          INTEGER NOT NULL,
    failed          INTEGER NOT NULL,
    e2e_min_us      REAL,                                -- 当天所有批的最快单次
    e2e_med_us      REAL,                                -- 当天各批中位耗时的中位数
    e2e_max_us      REAL,
    avg_size_bytes  REAL,
    detail          TEXT
);
"""

COLUMNS = ["ts", "run_id", "source", "scenario", "kernel", "size_bytes", "pairs",
           "total_bytes", "block_size", "c_min_us", "c_med_us", "e2e_min_us",
           "e2e_med_us", "budget_us", "samples", "ffi_calls", "marshal_in",
           "marshal_out", "correct", "ok", "first_diff", "detail"]


def connect(path=None):
    """打开（必要时建表）基准库，返回 Row 工厂连接。"""
    path = path or DB_PATH
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.executescript(SCHEMA)
    return conn


def insert_run(conn, **r):
    """插入一批结果，返回新行 id。缺省 ts 取本地时间。"""
    r.setdefault("ts", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    cols = [c for c in COLUMNS if c in r or c == "ts"]
    placeholders = ",".join("?" for _ in cols)
    conn.execute(
        "INSERT INTO compare_batch (%s) VALUES (%s)"
        % (",".join(cols), placeholders),
        [r.get(c) for c in cols],
    )
    conn.commit()
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def latest_sweep_points(conn, source="bench", scenario="sweep"):
    """每个 size_bytes 取最近一次验收的 sweep 行，按 size 升序（前端阈值图）。"""
    rows = conn.execute(
        """SELECT b.* FROM compare_batch b
           WHERE b.source = ? AND b.scenario = ?
             AND b.id = (SELECT MAX(id) FROM compare_batch
                         WHERE source = b.source AND scenario = b.scenario
                           AND size_bytes = b.size_bytes)
           ORDER BY b.size_bytes""",
        (source, scenario),
    ).fetchall()
    return [dict(r) for r in rows]


def recent_batches(conn, limit=100, source=None):
    """最近若干批（服务端/验收都在），新的在前；前端表格用。"""
    limit = max(1, min(int(limit), 500))
    if source:
        rows = conn.execute(
            "SELECT * FROM compare_batch WHERE source=? ORDER BY id DESC LIMIT ?",
            (source, limit)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM compare_batch ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def rebuild_rollup(conn):
    """按天把 compare_batch 全量重算进 compare_rollup（定时任务每次跑幂等）。"""
    rows = conn.execute(
        """SELECT substr(ts,1,10) AS day,
                  COUNT(*) AS batches,
                  COALESCE(SUM(pairs),0) AS pairs,
                  COALESCE(SUM(total_bytes),0) AS total_bytes,
                  SUM(CASE WHEN ok=1 THEN 1 ELSE 0 END) AS passed,
                  SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS failed,
                  MIN(e2e_min_us) AS e2e_min_us,
                  MAX(e2e_med_us) AS e2e_max_us,
                  AVG(size_bytes) AS avg_size_bytes
           FROM compare_batch
           GROUP BY day ORDER BY day""").fetchall()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    out = []
    for r in rows:
        # 当天各批 e2e 中位耗时的中位数在 Python 侧算（SQLite 无 median）
        meds = [x[0] for x in conn.execute(
            "SELECT e2e_med_us FROM compare_batch WHERE substr(ts,1,10)=? "
            "AND e2e_med_us IS NOT NULL ORDER BY e2e_med_us", (r["day"],)).fetchall()]
        med = meds[len(meds) // 2] if meds else None
        conn.execute(
            """INSERT INTO compare_rollup(day, updated_at, batches, pairs,
                   total_bytes, passed, failed, e2e_min_us, e2e_med_us,
                   e2e_max_us, avg_size_bytes, detail)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(day) DO UPDATE SET
                   updated_at=excluded.updated_at, batches=excluded.batches,
                   pairs=excluded.pairs, total_bytes=excluded.total_bytes,
                   passed=excluded.passed, failed=excluded.failed,
                   e2e_min_us=excluded.e2e_min_us, e2e_med_us=excluded.e2e_med_us,
                   e2e_max_us=excluded.e2e_max_us, avg_size_bytes=excluded.avg_size_bytes,
                   detail=excluded.detail""",
            (r["day"], now, r["batches"], r["pairs"], r["total_bytes"],
             r["passed"], r["failed"], r["e2e_min_us"], med, r["e2e_max_us"],
             r["avg_size_bytes"],
             '{"aggregated_by":"cron/bench-rollup","metric":"per-day per-batch"}'))
        out.append({"day": r["day"], "batches": r["batches"], "pairs": r["pairs"],
                    "total_bytes": r["total_bytes"], "passed": r["passed"],
                    "failed": r["failed"], "e2e_min_us": r["e2e_min_us"],
                    "e2e_med_us": med, "e2e_max_us": r["e2e_max_us"]})
    conn.commit()
    return out


def rollup_rows(conn, days=30):
    """最近 days 天的汇总（前端历史区 / API）。"""
    rows = conn.execute(
        "SELECT * FROM compare_rollup ORDER BY day DESC LIMIT ?", (max(1, int(days)),)
    ).fetchall()
    return [dict(r) for r in rows]
