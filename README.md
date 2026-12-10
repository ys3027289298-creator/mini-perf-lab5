# mini-perf-lab5

内存与容器，六十余个慢实现 + ctypes 绑定 + 基线；本仓在其之上把服务端读写路径上的
**整批内存拷贝**从逐块封送改为单次原生拷贝，并补齐基准落库与查询接口。

```
make test         # C 单元测试（含 1MB 正确性、前向/后向重叠）
make pythontest   # Python 判据冒烟（封送次数、重叠正确性、内存、400us 门限）
make bench        # 八档 × 三情形基准，落 SQLite（bench/benchmarks.db）
make serve        # 查询服务 + 前端，默认 http://127.0.0.1:8000
```

## 问题与改法

| 慢路径 | 原来 | 现在 |
|---|---|---|
| `p5_copy` | C 侧逐字节 `for` 循环 | `memcpy`（字宽/SIMD 搬运） |
| `p5_move` | 逐字节循环 + 每次 `malloc(n)` 整份临时缓冲 | `memmove`，零临时分配，重叠方向由 libc 保证 |
| Python 调用 | 每块一个 `create_string_buffer`、一次 FFI；1MB/8KB = 128 块 = 128 次封送 | 整批一次 FFI（进入 C + 返回 Python 共两次封送），缓冲按地址零拷贝传入 |

旧的逐块 API（`perf5.copy/move`）保留，仅供 A/B 对照，不用于热路径。

## 判据与实测（WSL2 / glibc memcpy·memmove）

判据：① 1MB 整批两次封送；② 单次 ≤ 400us（非重叠与重叠都要满足）；
③ 100MB 单次 ≤ 40ms；④ 内容与源完全一致；⑤ 源目重叠结果正确；
⑥ 辅助内存峰值 ≤ 数据的 0.5 倍；⑦ 1MB~100MB 每档满足按 400us/MB 线性外推的预算。

| 档 | 非重叠最快 | 前向重叠最快 | 后向重叠最快 | 预算 | FFI/批 |
|---:|---:|---:|---:|---:|---:|
| 1 MB | 17 us | 11 us | 14 us | 400 us | 1 |
| 10 MB | ~190 us | ~130 us | ~130 us | 4.0 ms | 1 |
| 100 MB | ~11 ms | ~11 ms | ~9–13 ms | 40 ms | 1 |

* FFI 进入次数恒为 1（进出合计两次封送），正确性抽样逐档通过。
* 拷贝窗口内辅助分配恒为 ~0.6–0.8KB，与尺寸无关；旧 `p5_move` 的整份临时缓冲已消除。
* A/B（1MB）：整批 med ~25us / 1 次 FFI，逐块 med ~240–400us / 128 次 FFI。

数值随机器波动，以 `make bench` 落库的最新 run 为准。

## 基准表（SQLite）

`bench/benchmarks.db` 三张表：

* `bench_run`：一次基准运行（run_id、时间、git sha、libc）
* `bench_copy`：每档 × 三情形的迭代数、最小/中位耗时、预算、FFI 次数、正确性、内存口径
* `bench_ab`：整批 vs 逐块的块数、FFI 次数与中位耗时

## 查询接口与前端

`make serve` 后：

* `GET /api/runs` — 历次运行
* `GET /api/latest` — 最近一次分档明细（前端按此显示**每批拷了多大**、耗时、封送与判定）
* `GET /api/ab?run_id=` — A/B 对照
* `POST /api/bench` — 同步触发一次全量基准并返回新 run_id
* `GET /` — 前端页面

## 目录

```
src/perf5.c          # 慢实现集合；copy/fill/move 已换原生实现
include/perf5.h
python/perf5.py      # 整批零拷贝 API + 封送计数；旧逐块 API 保留对照
bench/bench.py       # 八档基准 + SQLite 落库
server/server.py     # stdlib HTTP 接口
server/index.html    # 前端
tests/test_perf5.c   # C 单元测试
tests/test_batch.py  # Python 判据冒烟
```
