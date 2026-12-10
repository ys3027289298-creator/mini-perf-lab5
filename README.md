# mini-perf-lab5

内存与容器，慢实现 + ctypes 绑定 + 基线。本次新增**队列批量弹出**：
`p5_deque` 定容 FIFO 环形队列 + 一次 FFI 的整批弹空，服务端任务从队列
进来先排队、弹空后回写 SQLite，前端按页显示进度。

```
make test      # 原有冒烟 + 队列契约/性能 C 测试 + ctypes 绑定冒烟
make accept    # 题面八条判据逐档验收（artifacts/queue_acceptance.json）
make bench     # C 基准 + 服务端任务 100 万 + Python 封送对照 + 原基线
make serve     # 队列批处理服务（默认 127.0.0.1:18110）
```

## 题面判据 ↔ 验证结果

最近一次干净构建（WSL2 Ubuntu 24.04，AMD Ryzen 7 9700X；机器上并行运行
其他任务，取多轮最优，数值随负载波动但门限稳定满足）：

| # | 判据 | 门限 | 实测 | 验证位置 |
|---|---|---|---:|---|
| C1 | 弹 100 万 | ≤ 320 µs | **37.7 µs**（中位 46.2） | `bench/queue_acceptance.py`、`tests/test_queue.c` |
| C2 | 弹 1000 万 | ≤ 3.2 ms | **1345 µs**（中位 1588） | 同上 |
| C3 | 比逐条快 | ≥ 10× | **9202×**（37.7 µs vs 逐条封送 347 ms 外推） | 同上 |
| C4 | 弹空返回失败 | 返回 0 | 弹空后 `pop_batch` 返回 0 / `[]`，`pop` 返回 0/None | 同上，四档全验 |
| C5 | 顺序与推入一致 | 严格 FIFO | 整批与分块两条路径，四档全验 | 同上 |
| C6 | 额外内存 ≤ 容量 20% | ≤ 20% | 输出窗口恒定 8 KiB：1 万档 12.5%，10 万档 1.56%，100 万档 0.20%，1000 万档 0.01% | 同上 |
| C7 | 容量放大耗时不变 | ≤ 1.3× | 容量 1M → 16M：**0.69×**（另两次运行 0.63× / 0.90×） | 同上 |
| C8 | 逐档放大达标 | 线性门限 | 1 万 0.74 / 10 万 2.83 / 100 万 37.7 / 1000 万 1345 µs | 同上 |

`make accept` 最后打印 `QUEUE_ACCEPTANCE PASSED: 全部判据满足`，机器报告
写入 `artifacts/queue_acceptance.json`，同时落基准表
`server/data/queue_bench.db`。

## 实现要点

- **`p5_deque`（`include/p5deque.h` / `src/p5deque.c`）**：调用方提供定容
  `int` 缓冲，`head`/`len` 推进不取模，队列自身零堆分配。
  `p5_deque_pop_batch` 一次边界判断 + 最多两次 `memcpy`（跨环尾时），
  按 FIFO 顺序写满调用方缓冲，返回实际弹出数；空队列返回 0。
  `p5_deque_pop_all` 在一个 C 调用里按固定窗口反复弹到空，服务路径的
  封送次数因此是 1 而不是块数。
- **窗口 8 KiB（2048 个 int）**：`P5_DEQUE_WINDOW`，常驻 L1。输出窗口
  恒定，额外内存与队列容量无关；实测 8 KiB 也比 16–64 KiB 更快
  （大窗口在 Zen 上触发 store/load 别名退化）。
- **为什么计时包含数据搬移**：从队列取出一百万个元素，本身就要把 4 MB
  从环形缓冲搬到调用方可见的位置，无法只改两个下标就“弹出来”。实现把
  这次搬移压到单条 `memcpy` 的带宽上（10M 档约 1.2 ms ≈ 33 GB/s 读+写，
  与同机纯 `memcpy` 基线同量级），判据因此有真实含义。
- **Python 绑定（`python/perf5.py`）**：`DequeArray` 提供 `push_batch` /
  `pop_batch` / `pop_all` / `pop_chunks` / `pop_each`；`FFI_CALLS` 计数器
  验证整批路径每批只进 C 一次。逐条 `push`/`pop` 保留做 A/B 对照。
  每次 `pop_batch` 返回的列表与队列内容同序。
- **服务端任务（`src/p5_queue_server.c`）**：任务结束批量弹空，中间结果
  先写临时文件（16 字节头 + 原始 int32），读回逐块校验 FIFO（元素号连续）
  后写 SQLite（表 `queue_pop`，每块一行）；成功删除临时文件、失败保留。
  实测 100 万：弹出约 0.3–0.5 ms，临时写 3–6 ms，入库 10–15 ms（随负载波动）。

## 服务端 + 前端

```bash
make serve
# 等价 python3 server/queue_server.py [--port 18110] [--db PATH]
```

- 页面 <http://127.0.0.1:18110/>：1 万 / 10 万 / 100 万 / 1000 万按钮、
  自定义 n、进度条、最近一次结果与判据徽章（时限、顺序、弹空失败、
  额外内存），以及 `queue_pop` 基准表最近 20 条，5 秒自动刷新。
- `POST /api/run`，body `{"n": 1000000}` 或 `{"values": [1,2,3]}`：
  入队 → `p5_deque_pop_all` 一次 FFI 弹空 → 抽样校验顺序与弹空失败 →
  写 `queue_pop`；返回 `pop_us / per_elem_ns / ffi_calls / order_ok /
  empty_fails / db_id`。
- `GET /api/pops?limit=100`：基准表记录（倒序）+ 聚合统计；
  `GET /api/stats`、`GET /api/health` 为辅。
- 数据库模块 `server/queue_bench_db.py`（标准库 `sqlite3`，无第三方依赖）。

```bash
curl -s -X POST http://127.0.0.1:18110/api/run \
  -H 'Content-Type: application/json' -d '{"n":1000000}'
curl -s 'http://127.0.0.1:18110/api/pops?limit=5'
```

## 测试与构建

```bash
make test                                   # 全部 C/ctypes 冒烟与硬门限
make MODE=asan BASE='-D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra \
  -Iinclude -g -O1 -fPIC -fsanitize=address,undefined' test
```

ASan+UBSan 下全部通过、0 报错。

## 目录

```
include/p5deque.h         # p5_deque 布局、批量推/弹、P5_DEQUE_WINDOW
src/p5deque.c             # 环形队列 + 批量弹空
include/p5_queue_server.h # 服务端任务报告结构
src/p5_queue_server.c     # 弹空 -> 临时文件 -> SQLite 回写
python/perf5.py           # ctypes 绑定 + DequeArray + FFI 计数
tests/test_queue.c        # 契约 + 四档性能 + C7 硬门限
tests/test_queue_py.py    # ctypes 绑定冒烟
bench/queue_acceptance.py # 八条判据逐档验收（make accept）
bench/bench_queue.c       # 整批 vs 逐条、逐档放大、服务端任务
bench/bench_queue.py      # 封送对照
bench/server_task.c       # 端到端服务任务一次运行
server/queue_server.py    # HTTP 服务
server/queue_bench_db.py  # SQLite 基准表
server/static/index.html  # 前端基准台
```

原有内存原语与其余六十余个容器模板保持不变，`test_perf5` 冒烟照旧通过。
