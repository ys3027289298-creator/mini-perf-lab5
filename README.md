# mini-perf-lab5

内存与容器，二十个慢实现 + ctypes 绑定 + 基线。

```
make test
make bench
```

`make test` 先跑 `tests/test_perf5.c` 冒烟，再跑 `tests/test_skip_level.c`
跳表层数验收（链接同一份 `src/perf5.c`）。

## 跳表层数查询（p5_skip）

数组化多层跳表，容量按 800 万节点设计：第 0 层是全量升序数组，每个键按
p=1/2 随机抽到最高层 `top`（0 基，第一层为 0），并生成各层视图与块目录
（块长 64，两级查找）。`p5_skip_level(s, key)` 返回键所在的最高层下标，
键不存在返回 `-1`。

五条验收（`tests/test_skip_level.c` 与 `bench/bench_skip.py` 同口径）：

1. 返回的层数上确实有该键（小表逐键核对整座塔的层归属，8M 抽样复核）；
2. 键不存在返回 `-1`（小表、空表、8M 表越界键）；
3. 键只在第一层（top=0）时返回 `0`；
4. 键在表内最高层时返回正确的最高层下标（8M 表实测最高 L23 节点）；
5. 800 万节点全量顺序查找，最佳一轮均值不超过 `41 ns/次`（15 轮，
   `clock_gettime` 整批计时除以键数；另打印 median/avg）。

```
make skip-test          # 只跑 C 五条验收（含 8M 计时硬断言）
make bench-skip         # ctypes 绑定侧五条验收，计时在 C 内完成
python3 bench/bench_skip.py
```

C 侧全量核对 800 万键的返回层数与节点层数表逐一相等；层数直方图符合
p=1/2 几何分布（L0≈400 万、L1≈200 万……）。
