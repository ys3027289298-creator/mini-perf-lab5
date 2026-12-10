# mini-perf-lab5

内存与容器，六十余个慢实现 + ctypes 绑定 + 基线。本仓在基线之上修复并验收了
**会话缓存 `p5_lru`**：旧实现是定长 32 条的数组，每次 `get` / `put` 都线性
扫描全表，条目一多单次取就退化几十倍；新实现是**哈希索引 + 侵入式双向链表**，
容量任意，取 / 放 / 淘汰均摊 O(1)。

```
make test        # C 契约与判据（test_perf5 冒烟 + test_lru）+ Python 判据 + 服务端冒烟
make accept      # 八条判据逐档验收，写 artifacts/lru_acceptance.json 并落基准表
make lru-bench   # 旧线性扫描 vs 新实现对照（复现 32 -> 32000 的退化）
make bench       # 原有内存原语基线
make serve       # 会话缓存接口 + 前端，默认 http://127.0.0.1:18083
```

## 问题与改法

| 慢路径 | 原来 | 现在 |
|---|---|---|
| `p5_lru_get` / `put` | 定长 32 条数组，线性扫描到命中；满了换掉“最后那个”而非最久未用 | 开放寻址哈希索引（桶数 ≥ 2·cap，斐波那契乘性散列取高位）+ 双向链表；命中移到 head，装满淘汰 tail，均摊 O(1) |
| 容量 | 编译期固定 `P5_LRU` 条 | `p5_lru_init_cap(&c, cap)` 任意容量，一次分配条目表与桶 |
| 命中位置 | 不可见 | `p5_lru_get_info` 回报命中的槽位(slot)与桶(bucket)，服务端据此落库 |
| Python 调用 | 逐条各过一次封送 | `LRU.put_many / get_many / get_many_info` 整批一段连续 int，一次 FFI（两次封送） |
| 额外内存 | — | 只有桶数组；桶数 < 4·cap、每桶 4 字节，≤ 16 字节/条目 < 条目表本身 20 字节/条目 |

旧线性扫描实现保留为 `p5_lru_slow_*`，只在 `bench/lru_baseline.py` 做前后对照，
服务读写路径不使用。

## 判据与实测（WSL2 / Ryzen 7 9700X）

判据：① 命中一次 ≤ 90 ns；② 装满 32000 条 ≤ 20 ns；③ 较改造前快 ≥ 15 倍；
④ 条目 32 → 32000 单次取基本不变（≤ 3 倍）；⑤ 命中的值与写入一致；
⑥ 未命中返回假（0/None）且同样 ≤ 90 ns；⑦ 堆开销 = 缓存表本身，取的过程中不涨；
⑧ 整批取一万次只过两次封送。

| 条目数 | 旧取 (ns) | 新取 (ns) | 取提速 | 旧放 (ns) | 新放 (ns) |
|---:|---:|---:|---:|---:|---:|
| 32 | ~4.5 | ~2.8 | 1.6× | ~40 | ~4.5 |
| 1,000 | ~186 | ~3.7 | 50× | ~1,139 | ~4.8 |
| 32,000 | ~3,700 | ~5–10 | 380×+ | ~35,000 | ~5 |
| 100,000 | ~12,500 | ~8 | 1500×+ | ~89,000 | ~7 |

* 旧实现 32 → 32000 单次取慢约 800 倍（题述为“涨到四十倍”，本机硬盘/缓存层次
  差异下更大）；新实现同区间 2.8 → 5 ns，基本不变。
* 装载 32000 条后 `init` 恰好两次分配（条目表 + 桶），之后 get/put 运行期
  **零分配**（`tests/test_lru.c` 用 `-Wl,--wrap=malloc/calloc/realloc` 直接计数）；
  取一万次后堆字节数不变。堆 = 条目表 640,000 B + 桶 262,144 B。
* 所有计时走整批 API（python 一次 FFI、C 内 n 次），测的是 C 层单次成本；
  单次接口的 ~1 µs 是 ctypes 封送，不是缓存本身。

数值随机器波动，以 `make accept` 落库的最新报告为准。

## 服务端会话路径 + SQLite + 前端

会话缓存用在服务端会话读取路径上；每次按 key 取会话，命中就把槽位/桶/耗时
写进 SQLite 的 `session_hit` 表，前端按接口看每个会话落在哪个槽：

```bash
make serve   # 等价 python3 server/lru_server.py --port 18083 --cap 32000
```

* `POST /api/lookup`，body `{"key": 42}` 或 `{"keys": [..]}`：走 `p5_lru` 取会话；
  整批走 `get_many_info`，一次封送进 C，命中回落库。
* `POST /api/preload`，body `{"n": 32000}`：预装一批会话。
* `GET /api/slots`：每个会话最近一次命中落在哪个槽/桶。
* `GET /api/sessions?limit=200`：最近取用记录（倒序）。
* `GET /api/stats`：取用次数、命中、会话数、整批/单次均耗时、容量。
* `GET /`：前端页面，5 秒自动刷新。

curl 示例：

```bash
curl -s -X POST http://127.0.0.1:18083/api/lookup \
  -H 'Content-Type: application/json' -d '{"key":42}'
curl -s 'http://127.0.0.1:18083/api/slots' | head -c 300
```

数据库模块 `server/lru_db.py`（标准库 sqlite3，WAL）；运行时库在 `server/data/`
（已 gitignore）。

## Sanitizer

```bash
make MODE=asan test   # AddressSanitizer + UndefinedBehaviorSanitizer
make MODE=tsan test   # ThreadSanitizer（WSL2 下自动 setarch -R）
```

## 目录

```
include/perf5.h           # p5_lru 新布局与 API
src/perf5.c               # 哈希+链表 LRU、批量、旧慢路径对照
python/perf5.py           # LRU ctypes 绑定（整批一次封送）
tests/test_lru.c          # 契约 / 零分配 / 时限 / 规模对照
tests/test_lru_py.py      # Python 判据（封送计数、堆、时限）
tests/test_server_smoke.py# 服务端接口冒烟
bench/lru_bench.c         # C 层慢/快对照基准
bench/lru_baseline.py     # 对照脚本
bench/lru_acceptance.py   # 八条判据验收
server/lru_server.py      # 会话读取服务 + 接口
server/lru_db.py          # SQLite session_hit 表
server/static/index.html  # 前端槽位视图
```

原有内存原语与其余容器（环形缓冲、哈希、堆、位集、矩阵、树、跳表等）保持不变，
`make test` 中的 `test_perf5` 冒烟照旧通过。
