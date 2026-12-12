# mini-perf-lab5

内存与容器，二十个慢实现 + ctypes 绑定 + 基线。

```
make test
make bench
```

## 键分桶（p5_partition）

`p5_bucket_of` / `p5_partition` 用 Murmur3 收尾混合后再取模，把键均匀散到
`nbuckets` 个桶。验收（6M 键 / 1000 桶，见 `tests/test_partition.c`）：

```
make test                                  # C 侧五条验收 + 29ms 计时
python3 -I bench/bench_partition.py        # 三场景基准（计时只含 C 本体）
```
