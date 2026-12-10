# mini-perf-lab5

内存与容器性能实验库（C11 + ctypes）。本仓库在基线的二十余个慢实现之上，
修复并验收了**动态数组 `p5_vec`**：旧实现每次 `push` 容量只 +1 并把整份
元素 `malloc`/逐格拷贝/`free` 一遍，推 10 万个元素触发 10 万次扩容、
累计 O(N²) 拷贝（本机复现：1 万 16.7 ms、10 万 3.8~4.4 s，与题述
60 ms→6.2 s、规模涨 10 倍耗时涨约 100 倍一致）。

## 修复要点（`src/perf5.c` / `include/perf5.h`）

- **几何扩容**：容量按 2 倍增长，目标容量取不小于需求的最小 2 的幂，
  一次 `realloc` + `memcpy` 完成搬迁；`p5_vec.grows` 如实记录扩容次数。
  逐条推 1000 万元素仅 **25 次**扩容（≤ 30）；整批推仅 1 次批备扩容。
- **整批 API**：`p5_vec_push_batch(v, xs, n)` 一次调用推入整段连续 `int`；
  `p5_vec_copy_out(v, out, max)` 一次整批读出。Python 侧
  `python/perf5.py::VecArray.push_many / to_array` 让十万个元素的完整批次
  **只过两次 ctypes 封送**（进一次、出一次），没有逐元素跨边界。
- **不丢元素**：`realloc` 保留旧内容，扩容失败时原块仍有效；分批追加、
  扩容搬迁后全量顺序比对通过（plain / ASan+UBSan / TSan 均绿）。
- **堆占比**：稳态容量是最小 2 的幂，`cap < 2*len`（10 万档 1.31×、
  1000 万档 1.68×、1 万档 1.64×），满足 ≤ 输入两倍。
- 旧的逐格扩容慢路径保留为 `p5_vec_push_slow`，仅供 `bench/vec_baseline.py`
  做前后对照，服务读写路径不使用。

## 一键验收

```bash
make test            # C 契约测试：test_perf5（原有冒烟）+ test_vec（八条判据的 C 版）
make accept          # Python/ctypes 逐档验收：1万 / 10万 / 100万 / 1000万
make vec-bench       # 旧慢路径 vs 几何快路径对照（复现秒级 -> 毫秒）
make bench           # 原有内存原语基线（copy/move/fill）
```

`make accept` 成功时最后一行打印 `VEC_ACCEPTANCE PASSED: 八条判据全部满足`，
机器报告在 `artifacts/vec_acceptance.json`，同时把每档结果写入 SQLite
基准表 `server/data/vec_bench.db`（表 `vec_bench`）。实测（WSL2 Ubuntu 24.04，
16 核，负载可能波动）：

| 规模 n | 整批 push 最优 | 时限 | 批扩容 | 逐条扩容 | 堆/输入 | 封送 | 顺序 |
|---:|---:|---:|---:|---:|---:|---:|:---:|
| 10,000 | ~0.003 ms | 1 ms（按 10 万/10ms 线性） | 1 | 15 | 1.64× | 2 | OK |
| 100,000 | ~0.006–0.3 ms | **10 ms** | 1 | 18 | 1.31× | 2 | OK |
| 1,000,000 | ~0.2–0.4 ms | 100 ms | 1 | 21 | 1.05× | 2 | OK |
| 10,000,000 | ~16–18 ms | **2000 ms** | 1 | 25 | 1.68× | 2 | OK |

判据与脚本检查项一一对应：C1 两次封送、C2 10 万 ≤10ms、C3 1000 万 ≤2s、
C4 扩容 ≤30、C5 扩容不丢元素（10×1 万分块专项）、C6 顺序全在、
C7 堆 ≤2×、C8 逐档放大达标。

Sanitizer 构建（WSL2 下 TSan 已由 Makefile 自动加 `setarch -R`）：

```bash
make MODE=asan test   # AddressSanitizer + UndefinedBehaviorSanitizer
make MODE=tsan test   # ThreadSanitizer
```

## 服务端 + 基准表 + 前端

动态数组用在服务端推送/读回路径上；每次推送的规模与扩容次数落 SQLite
基准表，前端按接口查看每次推了多少：

```bash
make server                 # 等价 python3 server/vec_server.py（默认 127.0.0.1:18080）
# 或 server/run.sh --port 18080 --db /path/to/vec_bench.db
```

- 前端页面：<http://127.0.0.1:18080/> —— 1 万/10 万/100 万/1000 万按钮、
  自定义 n、最近一次结果与判据徽章、`vec_bench` 记录表（每批推送量、
  扩容次数、耗时、堆比、顺序）、5 秒自动刷新。
- `POST /api/push`，body `{"n": 100000}` 或 `{"values": [1,2,3]}`：
  走 `VecArray.push_many` → `to_array` 全量比对 → 写 `vec_bench`，
  返回 `grows / cap / push_ms / marshal_crossings / order_ok / criteria`。
- `GET /api/bench?limit=100`：基准表记录（倒序）+ 聚合统计；
  `GET /api/stats`：运行次数、累计元素、最大扩容等；`GET /api/health`：健康检查。
- 数据库模块：`server/vec_bench_db.py`（标准库 sqlite3，无第三方依赖）；
  运行时数据库在 `server/data/`（已 gitignore），验收脚本默认写同一张表。

curl 示例：

```bash
curl -s -X POST http://127.0.0.1:18080/api/push \
  -H 'Content-Type: application/json' -d '{"n":100000}'
curl -s 'http://127.0.0.1:18080/api/bench?limit=20'
```

## 目录

```
include/perf5.h          # p5_vec 新布局（+grows）与批量/统计 API 声明
src/perf5.c               # 几何扩容 p5_vec、批量推/读、旧慢路径对照
python/perf5.py           # ctypes 绑定 + P5Vec 镜像结构 + VecArray
tests/test_vec.c          # 向量契约/性能/不丢元素 C 测试（make test 运行）
bench/vec_acceptance.py   # 八条判据逐档验收（make accept）
bench/vec_baseline.py     # 慢/快对照（make vec-bench）
server/vec_server.py      # HTTP 服务 + /api/push + /api/bench
server/vec_bench_db.py    # SQLite vec_bench 基准表
server/static/index.html  # 前端基准台
```

原有内存原语与其余容器（环形缓冲、哈希、堆、位集、矩阵、树、跳表、LRU 等
六十余个模板）保持不变，`make test` 中的 `test_perf5` 冒烟照旧通过。
