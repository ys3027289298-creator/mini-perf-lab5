# mini-perf-lab5

内存与容器，二十个慢实现 + ctypes 绑定 + 基线。本仓在基线之上修复并验收了
**动态数组按下标取值 `p5_vec_get`**：旧实现取到的是“上一个位置”的值
（下标 0 取到最后一个位置、最后一个下标取到倒数第二个）。修复后取的是下标
本身，并新增整批取值 `p5_vec_get_many`（一次 C 调用取一批下标，随机下标下
摊薄到约 3 ns/个）。

```
make test        # 原有冒烟 test_perf5 + test_vecget（五条判据的 C 硬断言）
make accept      # ctypes 端到端复验 + 四档计时，写 artifacts/vecget_acceptance.json
make bench       # 原有内存原语基线（copy/move/fill）
```

实测环境：WSL2 Ubuntu 24.04（内核 6.18，AMD Ryzen 7 9700X / Zen 5），
gcc 13.3.0，`-std=c11 -O2 -Wall -Wextra`。宿主机负载会波动，验收程序内部
多轮取最优（best-of-19），门限用题面原值硬断言，失败退出码为 1。

## 问题与改法

旧实现按下标 `i` 取值，却把下标退了一位再取：

```c
size_t j = (i + v->len - 1) % v->len;
if (i >= v->len) return 0;
*out = v->data[j];
```

于是 `i=0` 时 `j` 回绕到 `len-1`（最后一个位置，也就是第 0 个位置的
“上一个位置”），`i=len-1` 时取到 `len-2`（倒数第二个），其余位置整体错
一位；但越界判断用的仍是 `i`，越界与“回绕到末尾”混在一起，采样时看起来
就是题述的症状。动态数组在一千万元素这一档，任何一位的错位都能被值的差异
直接看到。

| 旧路径 | 新路径 |
|---|---|
| `j=(i+len-1)%len` 后取 `data[j]`，整体错一位 | 直接取 `data[i]`，不取模、不回绕 |
| 越界时 `*out` 可能已被写坏 | `i>=len` / 空数组 / 空指针一律返回 0，且**不写** `*out` |
| 每个下标一次 ctypes 调用（逐次约 0.6–1.8 µs 的边界开销） | 新增 `p5_vec_get_many`：一次调用取一批，入口一次边界校验 |
| 随机下标逐次访存、无重叠 | 整批第二遍带固定距离软件预取（128），40 MB 数组随机下标从 ~9 ns/个降到 ~3 ns/个 |

`p5_vec_get` 只读 `v->data` 与 `v->len`，不改任何字段，可重入；同一输入
连续调用结果相同。`p5_vec_get_many` 先对整批下标做边界校验，任一越界则
整批拒绝（返回该下标，`out` 不被写入），保证调用方看到一致状态。

## 五条判据 ↔ 验证结果

| # | 判据（题面） | 门限 | 实测（`make accept`） | 验证位置 |
|---|---|---|---|---|
| G1 | 取到的值 == 该下标位置上的值 | 零错位 | 1 万 / 10 万 / 100 万 / 1000 万四档共错 **0** 个下标 | `tests/test_vecget.c` G1 段；`bench/vecget_acceptance.py` G1 |
| G2 | 下标为零时取到第一个 | `v[0] == data[0]` | `v[0]=7`（若按旧公式会是 41） | 同上 |
| G3 | 下标为最后时取到最后一个 | `v[len-1] == data[len-1]` | `v[len-1]=41`（若按旧公式会是 37） | 同上 |
| G4 | 连续取两次值相同 | 逐下标两次一致 | 5000 个下标两次调用不一致数 **0**；取值不改 `data/len/cap`，不改内容；整批/逐个差分一致 | 同上 |
| G5 | 取一次不超过四纳秒 | ≤ 4 ns | 1000 万档 **~0.9–1.0 ns**（多次复测 0.6–1.4 ns，随负载波动）；四档全过 | `test_vecget` G5 段；`p5_vec_get_bench` |

C 原生程序的 G2/G3 段还带一条**反向对照**：同一份数据用旧的
`(i+len-1)%len` 公式再算一遍，确认那套公式给出的是“最后一个位置 / 倒数第
二个”，而正确实现给出的值与它们不同——判据因此不是自说自话，而是真的把
题述错误行为与正确行为区分开。

G5 口径说明：4 ns 指 **C 热路径**单次 `p5_vec_get` 的耗时（`make test` /
`make accept` 里由 C 程序在 `-O2` 下用 `p5_vec_get_bench` 计时，best-of-19，
每轮顺序走完整个数组、数据常驻缓存）。从 Python 逐次 `v[i]` 调用时每次仍有
约 0.6–1.8 µs 的 ctypes 边界开销，这是解释器的固定成本，不是取值成本；
热路径因此提供整批 API `v.get_many(indices)`，一批下标只跨一次边界。

| 规模 n | C 单次 get（ns） | ctypes 逐次（ns，参照） |
|---:|---:|---:|
| 10,000 | 0.92 | 688 |
| 100,000 | 0.92 | 602 |
| 1,000,000 | 0.92 | 624 |
| 10,000,000 | 0.98 | 791 |

同机多次复测 C 单次约 0.6–1.4 ns（宿主机负载高时偏向 1 ns 一侧），
ctypes 逐次 0.6–1.8 µs，随解释器与负载波动。表中为其中一次
`make accept` 的原样读数（`artifacts/vecget_acceptance.json`）。

## 变异测试（判据不是摆设）

把 `p5_vec_get` 改回旧的错误写法
`*out = v->data[(i + v->len - 1) % v->len]` 后重跑：

- `test_vecget`：G1 在 n=2/3/10/257/4096/100000 上所有下标全部报错，G2
  （`v[0]` 变成最后一个位置）、G3（`v[len-1]` 变成倒数第二个）、整批差分
  全部失败，退出码 1；
- `bench/vecget_acceptance.py`：G1/G2/G3/G4/C-native 全部 FAIL，退出码 1。

n=1 不报错是数学上的必然：单元素数组里“上一个位置”就是它自己，所以 G2、
G3 在小规模上退化为同一条，真正能抓住错位的是 n≥2 的档位与 G1 全量比对。

## 复现

```bash
make clean && make test            # C 五条判据 + 原有冒烟
make accept                        # C + ctypes 端到端 + 四档计时，JSON 报告
./build/plain/test_vecget artifacts/vecget_c_plain.json

# 内存/UB/线程复查：正确性判据照跑；G5 的 4 ns 硬门限在插桩构建里自动
# 跳过（只打印实测值），因为 ASan/TSan 会放大每次访存
make MODE=asan test
make MODE=tsan test                # Makefile 自动 setarch -R 关 ASLR
```

## 目录

```
src/perf5.c               # p5_vec_get 修复、p5_vec_get_many 整批预取、p5_vec_get_bench 计时
include/perf5.h           # 五条判据口径、整批与计时 API 声明
python/perf5.py           # Vec 绑定：v[i]、get_many、bench_ns_per_get、负下标/越界 IndexError
tests/test_vecget.c       # 五条判据的 C 硬断言 + 反向对照 + 越界/整批差分
bench/vecget_acceptance.py# ctypes 端到端复验 + 四档计时，写 artifacts/vecget_acceptance.json
```

其余六十余个模板（字节原语、环/池/哈希/堆/位集/矩阵/树/跳表/LRU 等）
保持基线行为，`make test` 中的 `test_perf5` 输出照旧。
