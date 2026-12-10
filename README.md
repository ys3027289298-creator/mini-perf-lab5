# mini-perf-lab5

内存与容器，六十余个慢实现 + ctypes 绑定 + 基线；本仓把 LRU 缓存
`p5_lru` 从“定长数组 + 线性扫描”改成“哈希索引 + 双向链表”，
放 / 取 / 淘汰均摊 O(1)。

```
make test        # C 契约测试 + Python/ctypes 判据冒烟
make accept      # 八条判据逐档验收（写 artifacts/lru_acceptance.json + SQLite）
make lru-bench   # 旧慢路径 vs 新快路径对照（C 层计时）
make bench       # 原有内存原语基线（copy/move/fill）
make server      # HTTP 接口 + SQLite 基准表 + 前端页面
```

## 问题与改法

旧实现 `p5_lru` 是定长 32 条的数组：每次 `put`/`get` 都要线性扫全表，
满了以后换掉“最后那个”而不是最久未用的。题述里放一条要 110 ns，
条目 32 -> 32000 单次放慢 40 倍，就是扫描长度随条目数线性增长的结果。

| 旧路径 | 新路径 |
|---|---|
| 定长数组、线性扫描定位 | 开放寻址哈希索引（2 的幂桶，load <= 0.5），均摊 O(1) 定位 |
| 满了覆盖最后一条 | 侵入式双向链表维护使用顺序，淘汰链尾（最久未用） |
| 查询不改变顺序（也没有正确 LRU 语义） | 命中把条目移到链首，顺序正确 |
| 每次操作都扫全表 | 条目记录桶位，淘汰时后移删除，不扫链、不带墓碑 |
| 条目数与耗时线性相关 | 条目 32 -> 32000 单次 put 基本不变 |

关键实现（`src/perf5.c`）：

- **索引**：`(unsigned)key * 2654435761u >> shift` 取高位，低位相同的一批键
  也能均匀散开；桶数取不小于 `2*cap` 的最小 2 的幂，负载因子 <= 0.5。
- **顺序**：每个条目带 `prev/next` 槽位下标，`head` 最近使用、`tail` 最久未用；
  `get` 命中移到链首，`put` 新键在 `n == cap` 时淘汰 `tail`。
- **删除**：条目记录自己的桶位 `bpos`，淘汰时按桶位做后移删除（backward-shift），
  探测链保持连续，放 / 取 / 删都是均摊 O(1)，且没有墓碑堆积。
- **内存**：条目表 20 B/条 + 桶数组 4 B/桶（桶数 `< 4*cap`），
  额外内存 < 16 B/条，实际约为条目表的 0.4x，满足“额外内存不超过表本身”。
- 运行期 `put` 不再 `malloc/free`；`init` 时一次分配。

旧的线性扫描实现保留为 `p5_lru_slow_*`，仅供基准对照，服务读写路径不使用。

## 判据与实测（WSL2 / Ryzen 7 9700X）

计时都走 C 层整批循环（python 侧一次 FFI、C 内 N 次 put），每档多轮取最优。

| 判据 | 限额 | 实测 |
|---|---:|---:|
| 放一万次（单次 put） | ≤ 8 ns | ~3 ns |
| 装满 32000 条后再放一万次 | ≤ 20 ns | ~5–8 ns |
| 比改造前快 | ≥ 15× | 旧 ~30 µs/次（线性扫描），新 ~5 ns 内，数百到数千倍 |
| 放进去能取出来 | 全量一致 | 32000 条全量取回逐条相等 |
| 满了换掉最久未用 | LRU/FIFO | `get` 提升的键保留、链尾先淘汰 |
| 额外内存不超过表 | aux ≤ table | 0.40–0.41× |
| 32 -> 32000 不显著退化 | ≤ 3× | ~1.1× |

数值随机器波动，以 `make accept` / `make lru-bench` 的最新结果为准。

## 服务端 + 基准表 + 前端

缓存用在服务端“放一批 / 取回校验”的读写路径上；每次放进多少条、
单次放/取耗时、命中与淘汰数、额外内存比都落 SQLite 基准表，
前端按接口查看每次处理了多少：

```bash
make server                  # 等价 python3 server/lru_server.py（默认 127.0.0.1:18081）
# 或 server/run.sh --port 18081 --db /path/to/lru_bench.db
```

- 前端页面：<http://127.0.0.1:18081/> —— 按钮触发真实批次（放 1 万 / 装满 32000 /
  小表 32），展示单次放/取耗时、淘汰数、额外内存比与三条判据徽章，
  下方是 `lru_bench` 记录表，5 秒自动刷新。
- `POST /api/put`，body `{"n": 10000, "cap": 32000}` 或
  `{"keys": [...], "vals": [...], "cap": 32000}`：走整批
  `put_many` → `get_many` 全量比对 → 写 `lru_bench`。
- `GET /api/bench?limit=100`：基准表记录（倒序）+ 聚合统计；
  `GET /api/stats`：运行次数、累计放入、最好/平均单次放等；`GET /api/health`：健康检查。
- 数据库模块：`server/lru_bench_db.py`（标准库 sqlite3，无第三方依赖）；
  运行时数据库在 `server/data/`（已 gitignore）。

curl 示例：

```bash
curl -s -X POST http://127.0.0.1:18081/api/put \
  -H 'Content-Type: application/json' -d '{"n":10000,"cap":32000}'
curl -s 'http://127.0.0.1:18081/api/bench?limit=20'
```

## Python 绑定

```python
import perf5
c = perf5.LRU(32000)          # 装满后按最久未用淘汰
c.put(42, 7)
assert c.get(42) == 7
assert c.get(43) is None

keys = array.array("i", range(10000))
vals = array.array("i", range(10000))
c.put_many(keys, vals)         # 整批：一段连续 int 只过一次 ctypes 边界
hits, out = c.get_many(keys)   # 整批读回
print(c.stats, c.aux_bytes, c.table_bytes)
c.close()
```

## Sanitizer

```bash
make MODE=asan test   # AddressSanitizer + UndefinedBehaviorSanitizer
make MODE=tsan test   # ThreadSanitizer（WSL2 下 Makefile 自动加 setarch -R）
```

## 目录

```
include/perf5.h        # p5_lru 新布局与单条/批量/统计 API 声明
src/perf5.c            # 哈希+链表 p5_lru、旧慢路径对照
python/perf5.py        # ctypes 绑定 + P5Lru 镜像结构 + LRU 类
tests/test_lru.c       # 契约/逐档/内存占比/性能判据 C 测试（make test 运行）
tests/test_lru_py.py   # Python/ctypes 判据冒烟
bench/lru_acceptance.py # 八条判据逐档验收（make accept）
bench/lru_bench.c      # 旧/新路径 C 层对照基准
bench/lru_baseline.py  # 对照脚本，写 artifacts/lru_baseline.json
server/lru_server.py   # HTTP 服务 + /api/put + /api/bench
server/lru_bench_db.py # SQLite lru_bench 基准表
server/static/index.html # 前端基准台
```

原有内存原语与其余容器（环形缓冲、哈希、堆、位集、矩阵、树、跳表、向量、池等
六十余个模板）保持不变，`make test` 中的 `test_perf5` 冒烟照旧通过。
