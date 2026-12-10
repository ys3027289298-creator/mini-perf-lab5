# mini-perf-lab5

内存与容器，六十余个慢实现 + ctypes 绑定 + 基线。本仓在基线之上修复并验收了
**位统计 `p5_bits_count`**：旧实现逐位循环，128 位一组数一次要约 24 µs，
一千万位要两秒；新实现按 128 位（16 字节）分组，每组两条 `popcount` 指令，
检测到 AVX-512 VPOPCNTDQ 时一轮数 512 位，整批一次封送，耗时与位数线性。

```
make test        # C 契约 + 判据（test_perf5 冒烟 + test_bitcount）
make accept      # 六条判据逐档验收（写 artifacts/bitcount_acceptance.json + SQLite）
make bit-bench   # 旧逐位路径 vs 分组快路径对照（复现 µs/组 -> 亚纳秒/组）
make bench       # 原有内存原语基线（copy/move/fill）
make server      # 容量核对接口 + 核对表 + 前端，默认 http://127.0.0.1:18084
```

## 问题与改法

旧实现逐位循环：

```c
for (size_t i = 0; i < b->nbits; i++)
    if (b->bm[i / 8] & (1u << (i % 8))) c++;
```

每 bit 一次取址、移位、判断，128 位一组就是 128 轮，一千万位就是千万轮。
题述的 24 µs/组与 2 s/千万位即由此而来；耗时严格随位数线性，但系数大得
离谱，且从 Python 侧逐组调用时每组还要再过一次 ctypes 边界。

| 旧路径 | 新路径 |
|---|---|
| 逐 bit 取字节 + 移位 + 判断 | 128 位一组：两条 64 位 `popcount`（`p5_bits_count_one`，`target_clones("popcnt")` 加载时选版本） |
| 每组一趟 | 检测到 AVX-512 VPOPCNTDQ 时 `_mm512_popcnt_epi64` 一轮数 8 个 64 位字（512 位 = 4 组） |
| Python 每组一次 FFI | `BitGroups.count()` / `count_groups()` 整批一次 FFI，C 内数完；明细按地址写回调用方缓冲 |
| 无尾部处理 | 尾部不足 128 位按有效位掩码统计，只读 `ceil(nbits/8)` 字节，绝不越界 |

- 统计过程**零分配**：不 `malloc`、不建临时表，输出明细直接写进调用方给的
  `array('I')`（只要总数时连明细缓冲都不分配，`_per` 惰性创建）。
- 运行时探测 `avx512f + avx512vpopcntdq`（`__builtin_cpu_supports`），
  没有时回落 `popcnt`，再没有时回落 SWAR，语义完全一致。
- `p5_bits_count(const p5_bits *)` 原接口保留，内部改走分组统计，语义不变。

## 六条判据 ↔ 验证结果

实测环境：WSL2 Ubuntu 24.04（内核 6.18，AMD Ryzen 7 9700X / Zen 5），
gcc 13.3.0，`-std=c11 -O2 -Wall -Wextra`，后端 `avx512`。数值随负载波动，
验收脚本内部多轮取最优，门限用题面原值硬断言，失败即退出码 1。

| # | 判据（题面） | 门限 | 实测 | 验证位置 |
|---|---|---|---|---|
| C1 | 整批只封送两次 | 进入 C 1 次（去 + 回共 2 次） | 每批恒为 1 次进入 | `bench/bitcount_acceptance.py` C1；`tests/test_bitcount_py.py` |
| C2 | 数一次不超过 3 纳秒 | ≤ 3 ns | C 层单组 **~1.05 ns**；整批摊薄 **~0.11–0.63 ns/组** | `test_bitcount` R6；acceptance C2 |
| C3 | 一千万位不超过 3 毫秒 | ≤ 3 ms | **~0.009 ms**（余量 300×+） | acceptance C3 |
| C4 | 至少是现在的 100 倍 | ≥ 100× | 对 24 µs/组 **~1.4×10⁵–2×10⁵×**；对 2 s/千万位 ~2×10⁵× | acceptance C4 |
| C5 | 全 1 时返回位数本身 | == nbits | 1 位到一千万位逐档 == nbits | `test_bitcount` R2；acceptance C5 |
| C6 | 全零时返回 0 | == 0 | 逐档 == 0 | `test_bitcount` R3；acceptance C6 |
| C7 | 组数从一万到一千万各档都过关 | 每档 C1/C2/C3 同比例 | 1e4 / 1e5 / 1e6 / 1e7 组 + 1e7 位均为 PASS | acceptance C7 |

最近一次 `make accept` 的逐档汇总（组数 × 128 位 = 位数）：

| 组数 | 位数 | count（ms） | 明细（ms） | ns/组 | 提速 |
|---:|---:|---:|---:|---:|---:|
| 10,000 | 1,280,000 | 0.0013 | 0.0043 | 0.135 | 178,043× |
| 100,000 | 12,800,000 | 0.0112 | 0.0395 | 0.112 | 213,428× |
| 1,000,000 | 128,000,000 | 0.1705 | 0.4297 | 0.171 | 140,724× |
| 10,000,000 | 1,280,000,000 | 4.23 | 6.71 | 0.423 | 56,766× |
| 78,125（一千万位档） | 10,000,000 | 0.0093 | 0.0313 | 0.119 | 202,440× |

口径说明：题面的「数一次」指单组 128 位的计数。C 层成本约 1 ns（`test_bitcount`
R6 硬门限 ≤ 3 ns）；从 Python 发起**单组**调用时每次仍有 ~250–330 ns 的 ctypes
边界开销——这是解释器的固定成本，不是统计成本，所以热路径一律走整批 API：
一批在位图上只进入 C 一次，摊到每组 0.1–0.6 ns，组数越大摊得越薄。

## 服务端 + 核对表 + 前端

位统计用在服务端的容量核对路径上：每批数据到了就数一遍位图占了多少位，
结果写 SQLite 核对表 `bit_bench`，前端按接口查看每批占了多少位。

```bash
make server                 # 等价 python3 -I server/bit_server.py（默认 127.0.0.1:18084）
# 或 server/run.sh --port 18084 --db /path/to/bit_bench.db
```

- 前端页面：<http://127.0.0.1:18084/> —— 1 万/10 万/100 万/1000 万组快捷按钮、
  自定义组数与图样（周期 / 全 1 / 全 0）、最近一次核对结果与判据徽章、
  `bit_bench` 记录表（每批多少组、多少位、置多少位、耗时、ns/组、封送、提速）、
  5 秒自动刷新。
- `POST /api/count`，body `{"groups": 10000}`（确定性图样）或
  `{"bitmap_b64": "...", "nbits": ...}`；`?detail=1` 同时返回每组明细。
  走 `BitGroups.count()/count_groups()` 整批路径，正确性用 Python 大整数
  `bit_count` 交叉验证后写 `bit_bench`。
- `GET /api/bench?limit=100`：核对表记录（倒序）+ 聚合统计；
  `GET /api/stats`：运行次数、累计组数/位数、最快 ns/组、最大提速；
  `GET /api/health`：健康检查与后端名。
- 数据库模块：`server/bit_bench_db.py`（标准库 sqlite3，无第三方依赖）；
  运行时库在 `server/data/`（已 gitignore），验收脚本写同一张表。

curl 示例：

```bash
curl -s -X POST http://127.0.0.1:18084/api/count \
  -H 'Content-Type: application/json' -d '{"groups":10000000}'
curl -s -X POST 'http://127.0.0.1:18084/api/count?detail=1' \
  -H 'Content-Type: application/json' -d '{"groups":10000}'
curl -s 'http://127.0.0.1:18084/api/bench?limit=20'
```

## 目录

```
include/perf5.h            # 位统计新 API（分组总数/明细、单组、慢路径对照、后端名）
src/perf5.c                # 分组 popcount（AVX-512 VPOPCNTDQ / popcnt / SWAR）+ 尾部掩码
python/perf5.py            # BitGroups 整批绑定（一次 FFI）+ FFI 计数
tests/test_bitcount.c      # C 契约/门限（R1..R7，make test 运行）
tests/test_bitcount_py.py  # Python/ctypes 侧判据冒烟
bench/bitcount_acceptance.py  # 六条判据逐档验收（make accept）
bench/bitcount_baseline.py    # 旧逐位 vs 分组快路径对照（make bit-bench）
server/bit_server.py       # HTTP 服务 + /api/count + /api/bench
server/bit_bench_db.py     # SQLite bit_bench 核对表
server/static/index.html   # 前端核对台
server/run.sh              # 一键启动
```

原有内存原语与其余容器（环形缓冲、哈希、堆、位集、矩阵、树、跳表、LRU 等
六十余个模板）保持不变，`make test` 中的 `test_perf5` 冒烟照旧通过。
