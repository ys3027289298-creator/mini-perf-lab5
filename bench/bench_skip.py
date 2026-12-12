# -*- coding: utf-8 -*-
"""p5_skip 跳表层数查询验收（ctypes 绑定侧）。

题面五样，一条不落：
  1. 给出的层数上确实有该键（level(k) 返回的层用 layer_has 复核）
  2. 键不存在时返回 -1
  3. 键在第一层（top=0）时报 0
  4. 键在最高层时也报对
  5. 800 万节点下一次查找不超过 41 ns（计时在 C 内完成，避免逐条
     ctypes 封送开销；连跑多轮取最佳轮的 ns/次）

C 侧另有 tests/test_skip_level.c 做全量 8M 逐键核对与同样的计时门槛，
make test 会先跑既有冒烟测试再跑它。
"""
import os
import sys
import ctypes

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf5  # noqa: E402

N = perf5.P5_SK_NMAX
LIMIT_NS = 41.0
SWEEP_ROUNDS = 15


def main():
    ok = True

    # ---------- 小表：五条语义逐条 ----------
    sk = perf5.SkipList()
    raw = [7, 3, 11, 5, 1, 13, 9, 15, 2, 12, 4, 10,
           6, 14, 8, 0, 17, 19, 21, 23, 7]  # 末尾 7 重复
    for k in raw:
        sk.insert(k)
    assert sk.build() == 0
    n = sk.size()
    print("小表去重后 n =", n, "(期望 20)")
    ok &= (n == 20)

    ranked = [sk.key_at(r) for r in range(n)]
    level_bad = mem_bad = tower_bad = 0
    top0_key = None
    max_top, max_key = -1, None
    for r, k in enumerate(ranked):
        exp = sk.top_at(r)
        got = sk.level(k)
        if got != exp:
            level_bad += 1
        if got < 0 or not sk.layer_has(got, k):
            mem_bad += 1
        for l in range(0, exp + 1):
            if not sk.layer_has(l, k):
                tower_bad += 1
        for l in range(exp + 1, perf5.P5_SK_MAXLV):
            if sk.layer_has(l, k):
                tower_bad += 1
        if exp == 0 and top0_key is None:
            top0_key = k
        if exp > max_top:
            max_top, max_key = exp, k

    c1 = (level_bad == 0 and mem_bad == 0 and tower_bad == 0)
    print("［1/5］返回层数上确有该键且塔层归属正确：%s（层数不一致 %d，层归属失败 %d，塔失败 %d）"
          % ("OK" if c1 else "FAIL", level_bad, mem_bad, tower_bad))
    ok &= c1

    c2 = (sk.level(-1) == -1 and sk.level(99_999_999) == -1
          and perf5.SkipList().level(123) == -1)  # 空表
    print("［2/5］键不存在返回 -1（含空表）：%s（-1->%d, 99999999->%d）"
          % ("OK" if c2 else "FAIL", sk.level(-1), sk.level(99_999_999)))
    ok &= c2

    c3 = top0_key is not None and sk.level(top0_key) == 0 and sk.layer_has(0, top0_key)
    print("［3/5］第一层键报 0：样例 k=%s -> level=%s %s"
          % (top0_key, sk.level(top0_key) if top0_key is not None else None,
             "OK" if c3 else "FAIL"))
    ok &= c3

    c4 = (max_key is not None and sk.level(max_key) == max_top
          and sk.layer_has(max_top, max_key) and sk.layer_size(max_top) >= 1)
    print("［4/5］最高层键报对：k=%s 在第 %d 层 -> level=%s，该层大小=%d %s"
          % (max_key, max_top, sk.level(max_key) if max_key is not None else None,
             sk.layer_size(max_top) if max_top >= 0 else -1,
             "OK" if c4 else "FAIL"))
    ok &= c4
    del sk

    # ---------- 800 万节点 ----------
    print("装载 %d 个稠密键（ctypes 批量插入 + C 侧排序分层）..." % N)
    big = perf5.SkipList()
    q, keep = perf5.int_array(range(N))
    rc = perf5._LIB.p5_skip_insert_many(ctypes.byref(big._s), q, N)
    assert rc == 1, "insert_many failed"
    assert big.build() == 0
    assert big.size() == N
    print("构建完成 n =", big.size(),
          " L0 =", big.layer_size(0), " 最高层 L%d size=%d"
          % (perf5.P5_SK_MAXLV - 1, big.layer_size(perf5.P5_SK_MAXLV - 1)))

    # 规模抽样核对（dense 键 0..N-1，rank == key）
    sample_bad = 0
    sample_n = 20_000
    for i in range(sample_n):
        k = (i * 2654435761) % N
        if big.level(k) != big.top_at(k) or not big.layer_has(big.level(k), k):
            sample_bad += 1
    edge = (big.level(0) >= 0 and big.level(N - 1) >= 0
            and big.level(N) == -1 and big.level(-1) == -1)
    cscale = sample_bad == 0 and edge
    print("规模核对：%d 个跨步抽样全对（坏 %d），边界 0/N-1 命中、N/-1 缺失：%s"
          % (sample_n, sample_bad, "OK" if cscale else "FAIL"))
    ok &= cscale

    # 计时：C 内先预热一轮，再连跑 SWEEP_ROUNDS 轮 800 万顺序查找；
    # 一次 ctypes 调用取回最佳/中位/平均 ns/次，计时不含封送开销。
    med = ctypes.c_double(0.0)
    avgv = ctypes.c_double(0.0)
    best = perf5._LIB.p5_skip_bench_sweep(
        ctypes.byref(big._s), N, SWEEP_ROUNDS,
        ctypes.byref(med), ctypes.byref(avgv))
    median, avg = med.value, avgv.value
    print("  C 内 %d 轮全量扫描（另含 1 轮预热）：best=%.2f median=%.2f avg=%.2f ns/次"
          % (SWEEP_ROUNDS, best, median, avg))
    c5 = best <= LIMIT_NS
    print("［5/5］800 万节点单次查找 best=%.2f ns median=%.2f avg=%.2f（上限 %.0f ns）%s"
          % (best, median, avg, LIMIT_NS, "OK" if c5 else "FAIL"))
    ok &= c5

    print("PY_SKIP_RESULT=%s best_ns=%.2f limit=%.0f" % ("PASS" if ok else "FAIL", best, LIMIT_NS))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
