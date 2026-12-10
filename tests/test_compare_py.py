# -*- coding: utf-8 -*-
"""字节块快比的 Python 契约测试（make test-py 运行；全量阈值基准见 bench/bench_compare.py）。

覆盖：
  * 与独立 Python 逐字节 oracle 的大量随机/边界对拍（含长度 0、首差在位置 0）；
  * 任务书返回口径：相同 code==0；首差位置 p -> code==p+1、first_diff==p；
  * bytes / bytearray / 可写 memoryview / ctypes 数组四种缓冲入口；
  * 长度不一致报错；
  * 单对 compare_code 恰好 1 次 FFI；compare_batch 钩子计数 {in:1,out:1,c:1}
    且批量结果全量对 oracle；
  * AST 结构契约（bench_compare.ast_marshal_contract）；
  * compare_db 落库 + 按天汇总；
  * C 零分配测试二进制（test_p5cmp_alloc）退出码 0 且 allocs=0；
  * 1 MiB 冒烟时延的宽松回归门（严格 40 us 门在 bench_compare，min-of-N）。
"""
import array
import ctypes
import os
import random
import subprocess
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))
sys.path.insert(0, os.path.join(_ROOT, "bench"))

# 测试用临时库，必须在 import compare_db 前设置
_TMP_DB = os.path.join(tempfile.mkdtemp(prefix="p5cmp_test_"), "test.db")
os.environ["P5CMP_DB"] = _TMP_DB

import perf5  # noqa: E402
import compare_db  # noqa: E402
import bench_compare as bc  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def oracle(a, b):
    n = min(len(a), len(b))
    for i in range(n):
        if a[i] != b[i]:
            return i
    return -1


def main():
    print("内核：", perf5.cmp_kernel())
    rng = random.Random(20261211)

    # ---- 1. 随机 + 边界长度对拍（小块全量 oracle） ----
    edge_lens = [0, 1, 2, 7, 8, 9, 15, 16, 17, 31, 32, 33, 63, 64, 65,
                 127, 128, 129, 255, 256, 257, 4095, 4096, 4097, 5000]
    cases = 0
    for n in edge_lens:
        a = bytes(rng.randrange(256) for _ in range(n))
        # 相同
        check(perf5.compare_code(a, a) == 0, "n=%d 同对象 code=0" % n)
        b = bytearray(a)
        check(perf5.compare_code(a, bytes(b)) == 0, "n=%d 独立相同块 code=0" % n)
        # 在每个关键位置注入（小长度全位置；大长度抽边界，按 n 过滤）
        if n <= 65:
            positions = list(range(n))
        else:
            cand = [0, 1, 7, 8, 31, 32, 63, 64, 127, 128, 255, 256,
                    4095, 4096, n - 1]
            positions = [p for p in cand if p < n]
        for p in positions:
            bb = bytearray(a)
            bb[p] ^= 0x5A
            bb = bytes(bb)
            want = oracle(a, bb)
            code = perf5.compare_code(a, bb)
            fd = perf5.first_diff(a, bb)
            eq, first = perf5.compare_blocks(a, bb)
            ok = (want == p and code == p + 1 and fd == p
                  and eq is False and first == p)
            if not ok:
                check(False, "n=%d p=%d 对拍失败 want=%d code=%d fd=%d"
                      % (n, p, want, code, fd))
            cases += 1
    print("  边界/注入用例执行 %d 个" % cases)

    # 300 个纯随机用例（随机长度 0..3000、随机差异位置或相同）
    for t in range(300):
        n = rng.randrange(0, 3001)
        a = bytes(rng.randrange(256) for _ in range(n))
        if n and rng.random() < 0.85:
            p = rng.randrange(n)
            b = bytearray(a)
            b[p] = (b[p] + rng.randrange(1, 256)) & 0xFF
            b = bytes(b)
        else:
            b = a
        want = oracle(a, b)
        code = perf5.compare_code(a, b)
        fd = perf5.first_diff(a, b)
        if want < 0:
            ok = code == 0 and fd == -1
        else:
            ok = code == want + 1 and fd == want
        if not ok:
            check(False, "随机用例 #%d n=%d want=%d code=%d fd=%d"
                  % (t, n, want, code, fd))
    check(True, "300 个随机用例对拍完成（无失败即通过）")

    # ---- 2. 1 MiB 大块关键位置 ----
    n = 1 << 20
    pat = bc.tile(n)
    check(perf5.compare_code(pat, bytes(pat)) == 0, "1 MiB 相同返回 0")
    for p in (0, 1, 8, 64, 4096, n // 2, n - 2, n - 1):
        m = bytearray(pat)
        m[p] ^= 0x01
        got = perf5.first_diff(pat, bytes(m))
        check(got == p, "1 MiB 首差位置 p=%d -> %s" % (p, got))

    # ---- 3. 四种缓冲入口 ----
    small = bytes((i * 17 + 3) & 0xFF for i in range(4096))
    mut = bytearray(small); mut[1000] ^= 0x01
    check(perf5.first_diff(small, bytearray(mut)) == 1000, "bytearray 入口")
    check(perf5.first_diff(small, memoryview(bytearray(mut))) == 1000,
          "可写 memoryview 入口")
    arr_a = array.array("B", small)
    arr_b = array.array("B", mut)
    check(perf5.first_diff(arr_a, arr_b) == 1000, "array('B') ctypes 数组入口")
    cbuf_a = (ctypes.c_ubyte * len(small)).from_buffer_copy(small)
    cbuf_b = (ctypes.c_ubyte * len(mut)).from_buffer_copy(bytes(mut))
    check(perf5.first_diff(cbuf_a, cbuf_b) == 1000, "ctypes 数组入口")
    try:
        perf5.compare_code(small[:10], small[:11])
        check(False, "长度不一致应抛 ValueError")
    except ValueError:
        check(True, "长度不一致抛 ValueError")

    # ---- 4. 单对 FFI 计数 ----
    perf5.reset_cmp_counter()
    perf5.compare_code(small, small)
    check(perf5.CMP_FFI_CALLS == 1, "单对 compare_code FFI=1（实际 %d）"
          % perf5.CMP_FFI_CALLS)

    # ---- 5. 批量封送计数 + 全量 oracle ----
    pairs = []
    for i in range(64):
        a = bytes((i * 13 + j * 7) & 0xFF for j in range(256))
        b = bytearray(a)
        if i % 5 == 0:
            b[(i * 37) % 256] ^= 0x01
        pairs.append((a, bytes(b)))
    stat = {"in": 0, "out": 0, "c": 0}
    oi, oo, oc = (perf5._marshal_compare_in, perf5._marshal_compare_out,
                  perf5._compare_batch_ffi)

    def cin(p):
        stat["in"] += 1
        return oi(p)

    def cout(c):
        stat["out"] += 1
        return oo(c)

    def ccall(*a, **k):
        stat["c"] += 1
        return oc(*a, **k)

    perf5._marshal_compare_in = cin
    perf5._marshal_compare_out = cout
    perf5._compare_batch_ffi = ccall
    try:
        codes, total = perf5.compare_batch(pairs)
    finally:
        perf5._marshal_compare_in = oi
        perf5._marshal_compare_out = oo
        perf5._compare_batch_ffi = oc
    check(stat == {"in": 1, "out": 1, "c": 1},
          "批量封送计数 %s == {in:1,out:1,c:1}" % stat)
    check(total == 64 * 256, "批量总字节 %d" % total)
    batch_bad = 0
    for (a, b), code in zip(pairs, codes):
        w = oracle(a, b)
        want = 0 if w < 0 else w + 1
        if code != want:
            batch_bad += 1
    check(batch_bad == 0, "64 对批量结果全量对 oracle（bad=%d）" % batch_bad)

    # ---- 6. AST 结构契约 ----
    ast_ok, problems = bc.ast_marshal_contract()
    check(ast_ok, "AST 封送结构契约 %s" % ("；".join(problems) if problems else "通过"))

    # ---- 7. DB 落库 + 汇总 ----
    conn = compare_db.connect(_TMP_DB)
    rid = compare_db.insert_run(conn, source="test", scenario="api",
                               kernel=perf5.cmp_kernel(), size_bytes=1024,
                               pairs=2, total_bytes=2048, e2e_min_us=12.5,
                               e2e_med_us=13.0, budget_us=40.0, correct=1, ok=1)
    check(rid > 0, "compare_db.insert_run 返回 id=%s" % rid)
    roll = compare_db.rebuild_rollup(conn)
    check(len(roll) >= 1 and roll[0]["batches"] >= 1, "按天汇总生成 %d 桶" % len(roll))
    hist = compare_db.rollup_rows(conn, 7)
    check(any(r["total_bytes"] == 2048 for r in hist), "history 含本批 2048 字节")
    conn.close()

    # ---- 8. C 零分配二进制 ----
    alloc_bin = os.path.join(_ROOT, "build", "plain", "test_p5cmp_alloc")
    if os.path.exists(alloc_bin):
        p = subprocess.run([alloc_bin], capture_output=True, text=True, timeout=180)
        check(p.returncode == 0 and "ALLOC TEST ALL PASS" in p.stdout
              and "allocs=0" in p.stdout,
              "test_p5cmp_alloc 全档 allocs=0（rc=%d）" % p.returncode)
    else:
        check(False, "缺少 %s（先 make all）" % alloc_bin)

    # ---- 9. 1 MiB 宽松回归门（min-of-10 <= 100 us；严格 40us 由 bench 判定） ----
    for _ in range(3):
        perf5.compare_code(pat, pat)
    ts = []
    for _ in range(10):
        t0 = time.perf_counter()
        perf5.compare_code(pat, pat)
        ts.append((time.perf_counter() - t0) * 1e6)
    check(min(ts) <= 100.0, "1 MiB min=%.1f us <= 100 us 回归门" % min(ts))

    print()
    if FAILS:
        print("test_compare_py: %d 项失败" % len(FAILS))
        sys.exit(1)
    print("test_compare_py 全部通过")


if __name__ == "__main__":
    main()
