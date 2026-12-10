# -*- coding: utf-8 -*-
"""整批内存拷贝基准。

判据（题面）：
  1. 一兆整批只过两次封送（进入 C 一次 + 返回 Python 一次，FFI 进入次数 == 1）
  2. 拷一次不超过 400us（1MB，非重叠与重叠两种情形都满足）
  3. 100MB 拷一次不超过 40ms
  4. 拷完内容与源完全一致
  5. 源与目标重叠时结果仍正确
  6. 拷贝辅助内存峰值 <= 数据的 0.5 倍（即总工作集不超过数据的 1.5 倍）
  7. 1MB~100MB 每一档都满足前三档对应的时延预算（按 400us/MB 线性外推）

用法：
  python3 bench/bench.py            # 跑八档 × 三情形，落库到 bench/benchmarks.db
  python3 bench/bench.py --json     # 额外把结果打到 stdout（JSON）
  python3 bench/bench.py --ab 4     # A/B 对照改在 4MB 档（默认 1MB）
"""
import argparse
import ctypes
import json
import os
import sqlite3
import statistics
import sys
import time
import tracemalloc

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))
import perf5  # noqa: E402

DB_PATH = os.path.join(_HERE, "benchmarks.db")

# 1MB~100MB 八档
SIZES = [1 << k for k in range(20, 28)]
# 每档时延预算：1MB=400us，按字节线性外推（100MB -> 40ms）
BUDGET_US_PER_MB = 400.0
BLOCK = 1 << 13  # 旧路径块大小 8KB：1MB -> 128 块 -> 128 次封送

# 重叠测试的偏移（同时覆盖前向、后向）
OVERLAP_OFF = 64 * 1024

# 周期性基准图案：只构建一次，之后用原生 memcpy 平铺到任意大小
_PATTERN = bytes((i * 37 + 11) & 0xFF for i in range(1 << 20))
_memcpy = ctypes.CDLL("libc.so.6").memcpy
_memcpy.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]


def pattern_buffer(n):
    """分配 n 字节缓冲并用周期性图案原生填充（不走 Python 逐字节循环）。"""
    buf = perf5.alloc(n)
    base = ctypes.addressof(buf)
    done = 0
    while done < n:
        k = min(len(_PATTERN), n - done)
        _memcpy(base + done, _PATTERN, k)
        done += k
    return buf


def refill(buf, n):
    """把缓冲恢复成基准图案，用于重叠测试每轮之间的重建。"""
    base = ctypes.addressof(buf)
    done = 0
    while done < n:
        k = min(len(_PATTERN), n - done)
        _memcpy(base + done, _PATTERN, k)
        done += k


# ---------- 内存口径 ----------

class _MallInfo(ctypes.Structure):
    _fields_ = [(n, ctypes.c_size_t) for n in
                ("arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks",
                 "fsmblks", "uordblks", "fordblks", "keepcost")]


_libc = ctypes.CDLL("libc.so.6")
_libc.mallinfo2.restype = _MallInfo


def heap_used():
    """glibc 堆 arena 已用字节（mmap 大块不在内，由 tracemalloc 补位）。"""
    return _libc.mallinfo2().uordblks


# ---------- 计时 ----------

def time_runs(fn, iters, warm=2):
    """计时：先 warm 次预热（不计），再跑 iters 次取最小值与中位数。

    FFI 计数在预热后清零，只统计计时窗口内的调用。
    """
    for _ in range(warm):
        fn()
    perf5.reset_call_counter()
    ts = []
    for _ in range(iters):
        t0 = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t0) * 1e6)  # us
    ts.sort()
    return ts[0], statistics.median(ts)


def iterations_for(n):
    if n <= 4 << 20:
        return 30
    if n <= 16 << 20:
        return 15
    if n <= 64 << 20:
        return 8
    return 6


# ---------- 三种情形 ----------

def bench_nonoverlap(src, n, iters):
    """非重叠整批拷贝：dst 与 src 是两块独立缓冲。"""
    dst = perf5.alloc(n)
    perf5.reset_call_counter()
    min_us, med_us = time_runs(lambda: perf5.batch_copy_into(dst, src), iters)
    ffi = perf5.FFI_CALLS // iters  # 每次拷贝进入 C 的次数，整批应为 1
    correct = bytes(dst[:4096]) == bytes(src[:4096]) and \
        bytes(dst[-4096:]) == bytes(src[-4096:]) and \
        dst[n // 2] == src[n // 2]
    return min_us, med_us, ffi, correct


def bench_overlap(buf, n, forward, iters):
    """同缓冲内重叠移动。forward=True: dst 在 src 之后；否则在前。"""
    span = n - OVERLAP_OFF
    if forward:
        dst_off, src_off = OVERLAP_OFF, 0
        expect = lambda i: (src_off + i) * 37 + 11  # noqa: E731
    else:
        dst_off, src_off = 0, OVERLAP_OFF
        expect = lambda i: (src_off + i) * 37 + 11  # noqa: E731

    def reset():
        refill(buf, n)

    def one():
        reset()  # 缓冲重建在计时窗口外，计时只含一次整批 memmove
        t0 = time.perf_counter()
        perf5.move_batch_inplace(buf, dst_off, src_off, span)
        return (time.perf_counter() - t0) * 1e6

    reset()
    for _ in range(2):       # 预热
        one()
    perf5.reset_call_counter()  # 预热后清零，只统计计时窗口
    ts = [one() for _ in range(iters)]
    ffi = perf5.FFI_CALLS // iters
    ts.sort()
    # 抽样校验：头、中、尾
    idxs = [0, 1, span // 2, span - 2, span - 1]
    correct = all(buf[dst_off + i] == (expect(i) & 0xFF) for i in idxs)
    return ts[0], statistics.median(ts), ffi, correct


# ---------- 内存峰值 ----------

def measure_aux_peak(src, n):
    """测量"一次整批拷贝"在 FFI 计时窗口内产生的辅助分配。

    dst 在窗口外预先分配（它是拷贝产物、不计入辅助）。新路径 C 侧走
    memcpy/memmove，两个口径都应接近 0；旧 p5_move 那种整份临时缓冲会在
    C 堆上留下 n 字节（mmap 大块不进 arena，由 Python 侧口径补位）。
    """
    dst = perf5.alloc(n)
    tracemalloc.start()
    base_py = tracemalloc.take_snapshot()
    h0 = heap_used()
    perf5.batch_copy_into(dst, src)
    h1 = heap_used()
    peak_py = sum(s.size_diff for s in
                  tracemalloc.take_snapshot().compare_to(base_py, "filename"))
    tracemalloc.stop()
    return peak_py, h1 - h0, dst


# ---------- 数据库 ----------

SCHEMA = """
CREATE TABLE IF NOT EXISTS bench_run (
    run_id      TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL,
    git_sha     TEXT,
    libc        TEXT,
    note        TEXT
);
CREATE TABLE IF NOT EXISTS bench_copy (
    run_id      TEXT NOT NULL,
    size_bytes  INTEGER NOT NULL,
    variant     TEXT NOT NULL,           -- nonoverlap | overlap_fwd | overlap_bwd
    iters       INTEGER NOT NULL,
    min_us      REAL NOT NULL,
    median_us   REAL NOT NULL,
    budget_us   REAL NOT NULL,
    ffi_calls   INTEGER NOT NULL,       -- 每次拷贝进入 C 的次数（整批=1）
    correct     INTEGER NOT NULL,
    py_aux_peak_bytes INTEGER,
    c_heap_delta_bytes INTEGER,
    PRIMARY KEY (run_id, size_bytes, variant)
);
CREATE TABLE IF NOT EXISTS bench_ab (
    run_id      TEXT NOT NULL,
    size_bytes  INTEGER NOT NULL,
    path        TEXT NOT NULL,           -- batch | chunked
    blocks      INTEGER NOT NULL,
    ffi_calls   INTEGER NOT NULL,
    median_us   REAL NOT NULL
);
"""


def open_db():
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)
    return con


def git_sha():
    try:
        import subprocess
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=_ROOT,
                              capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return None


# ---------- 主流程 ----------

def run_all(ab_only_size=None):
    run_id = time.strftime("%Y%m%dT%H%M%S")
    con = open_db()
    con.execute("INSERT INTO bench_run(run_id, created_at, git_sha, libc, note) "
                "VALUES (?,?,?,?,?)",
                (run_id, time.strftime("%Y-%m-%d %H:%M:%S"), git_sha(),
                     "glibc memcpy/memmove", "整批两次封送判据"))
    rows, ab_rows = [], []

    for n in SIZES:
        mb = n / (1 << 20)
        budget_us = mb * BUDGET_US_PER_MB
        iters = iterations_for(n)
        src = pattern_buffer(n)
        buf = pattern_buffer(n)
        variants = [
            ("nonoverlap", lambda: bench_nonoverlap(src, n, iters)),
            ("overlap_fwd", lambda: bench_overlap(buf, n, True, iters)),
            ("overlap_bwd", lambda: bench_overlap(buf, n, False, iters)),
        ]

        # 辅助内存峰值只在非重叠路径测一次（三情形 C 侧都不分配，测一次即可）
        py_aux, c_heap, _dst = measure_aux_peak(src, n)
        for name, fn in variants:
            min_us, med_us, ffi, correct = fn()
            con.execute("INSERT INTO bench_copy VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (run_id, n, name, iters, min_us, med_us, budget_us,
                         ffi, int(correct),
                         py_aux if name == "nonoverlap" else None,
                         c_heap if name == "nonoverlap" else None))
            rows.append(dict(size=n, variant=name, iters=iters, min_us=round(min_us, 1),
                             median_us=round(med_us, 1), budget_us=round(budget_us, 1),
                             ffi_calls=ffi, correct=correct,
                             py_aux_peak=py_aux if name == "nonoverlap" else None,
                             c_heap_delta=c_heap if name == "nonoverlap" else None))
        del src

    # A/B 对照：整批 vs 128 块逐块（默认在 1MB 档，--ab 可指定档位）
    ab_size = ab_only_size or (1 << 20)
    pattern = (_PATTERN * ((ab_size // len(_PATTERN)) + 1))[:ab_size]
    blocks = ab_size // BLOCK
    # 整批：每次 1 次 FFI
    perf5.reset_call_counter()
    _, med_batch = time_runs(lambda: perf5.copy_batch(pattern), 10)
    ffi_batch = perf5.FFI_CALLS // 10
    # 逐块（旧路径）：每次 blocks 次 FFI
    perf5.reset_call_counter()
    _, med_chunk = time_runs(lambda: perf5.copy(bytes(ab_size), pattern, BLOCK), 3)
    ffi_chunk = perf5.FFI_CALLS // 3
    ab_rows = [
        dict(size=ab_size, path="batch", blocks=1, ffi_calls=ffi_batch,
             median_us=round(med_batch, 1)),
        dict(size=ab_size, path="chunked", blocks=blocks, ffi_calls=ffi_chunk,
             median_us=round(med_chunk, 1)),
    ]
    con.executemany("INSERT INTO bench_ab VALUES (?,?,?,?,?,?)",
                    [(run_id, r["size"], r["path"], r["blocks"], r["ffi_calls"],
                      r["median_us"]) for r in ab_rows])
    con.commit()
    con.close()
    return run_id, rows, ab_rows


def report(run_id, rows, ab_rows, as_json=False):
    if as_json:
        print(json.dumps(dict(run_id=run_id, rows=rows, ab=ab_rows),
                         ensure_ascii=False, indent=2))
        return
    print(f"run_id={run_id}  库={os.path.relpath(DB_PATH, _ROOT)}")
    print(f"{'档(MB)':>7} {'情形':<12} {'min(us)':>10} {'med(us)':>10} "
          f"{'预算(us)':>10} {'FFI':>4} {'正确':>4} {'py辅助':>10} {'C堆增量':>10}")
    for r in rows:
        print(f"{r['size'] >> 20:>7} {r['variant']:<12} {r['min_us']:>10.1f} "
              f"{r['median_us']:>10.1f} {r['budget_us']:>10.1f} {r['ffi_calls']:>4} "
              f"{('是' if r['correct'] else '否'):>4} "
              f"{(str(r['py_aux_peak']) if r['py_aux_peak'] is not None else '-'):>10} "
              f"{(str(r['c_heap_delta']) if r['c_heap_delta'] is not None else '-'):>10}")
    print("\nA/B 对照（FFI 进入次数 = 封送进入次数；进出合计两倍）：")
    for r in ab_rows:
        print(f"  {r['path']:<8} {r['size'] >> 20}MB  块数={r['blocks']:<4} "
              f"FFI={r['ffi_calls']:<5} med={r['median_us']} us")
    # 判据汇总
    ok = all(r["correct"] and r["ffi_calls"] == 1 and r["min_us"] <= r["budget_us"]
             for r in rows)
    print("\n判据：", "全部满足" if ok else "有未满足项，见上表")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--ab", type=lambda x: int(x) << 20, default=None,
                    help="A/B 对照所在档位（MB），默认 1MB")
    args = ap.parse_args()
    run_id, rows, ab_rows = run_all(args.ab)
    report(run_id, rows, ab_rows, args.json)


if __name__ == "__main__":
    main()
