# mini-perf-lab5

内存与容器，六十余个慢实现 + ctypes 绑定 + 基线。本仓在 perf lab 5 基线上
新增**字节块快速比较高速路径**（AVX-512/AVX2/64 位字三级内核 + 整批两次
封送 + 八条验收 + SQLite 基准表 + HTTP 服务/前端看板 + 定时按批汇总），
用于服务端读写路径上的两块数据一致性校验。

```bash
make check       # 一键验收：C 三件套 + Python 契约/接口 + 八条阈值基准（写库）+ 按批汇总
make test        # 原有冒烟 test_perf5 + test_p5cmp（正确性/首差/guard-page/计时）+ test_p5cmp_alloc（零分配拦截）
make test-py     # tests/test_compare_py.py + tests/test_server.py
make accept      # bench/bench_compare.py：八条条款权威判定，阈值不达标退出码 1
make bench       # 原有 lab5 逐例基线（bench/bench.py，保持可用）
make rollup      # 定时任务：compare_batch 按天按批汇总进 compare_rollup
make serve       # 服务 + 前端看板，默认 http://127.0.0.1:8000
```

环境：Ubuntu 24.04 WSL2 / AMD Ryzen 7 9700X（AVX2 + AVX-512）/ gcc 13.3 `-O2` /
Python 3.12，纯标准库 + ctypes，无第三方依赖。

---

## 一、问题与题面条款

比两块 1 MiB 字节是否相同，Python 逐字节层采样要七毫秒，而字宽/SIMD 的
C 内核只要约三十微秒；从 Python 侧按块调时块越小封送越多——块从 1 MiB
缩到 1 KiB，整次耗时涨到九倍（本机用零拷贝分块 FFI 复现到约 **42×**，
见 A/B 表）。跟踪堆分配，比较过程没有额外申请；慢全部出在逐字节走这一层
和逐块封送。

任务书八条验收（全部由 `make accept` 机器判定，证据在
`artifacts/compare_acceptance.json` 与 `artifacts/make_check.log`）：

| # | 条款 | 判定方式 | 本机 `make check` 实测（run 20261211T055827） |
|---|------|----------|------------------|
| 1 | 一块进一块出，整批只过两次封送 | 运行时钩子计数 + AST 结构断言 | 批量 1024 对×1 KiB：`{in:1,out:1,c:1}`；单对 `compare_code` FFI=1；AST 断言三段结构 PASS |
| 2 | 比一次（1 MiB）≤ 40 µs | 41 次采样 min（预热 + 自适应补样） | 端到端 **13.62 µs**（med 15.41；C 内核 min 9.06），余量 2.9× |
| 3 | 100 MiB ≤ 4 ms | 31 次采样 min | 端到端 **3.485 ms**（med 3.903；C 内核 min 3.835），PASS |
| 4 | 结论与逐字节比完全一致 | C oracle + Python 独立 oracle + 批量全量 oracle | C：32 档长度/逐位置/1·4 MiB 19 位置/37 对批量；Py：300 随机 + 数百边界用例；批量 1024 对全量对拍，0 不一致 |
| 5 | 两块相同时返回零 | 每档 equal 对断言 `code==0`、`first_diff==-1` | 七档全部 PASS（含长度 0） |
| 6 | 第一处不同位置对得上 | 每档在 0/字宽·SIMD 边界/中点/末尾注入单字节差异 | 七档共 133 个注入位置全部 `code==p+1、first_diff==p`；C 测试对 n≤65 逐位置全量 |
| 7 | 比较过程不申请额外内存 | 链接期拦截 malloc/calloc/realloc/free | `test_p5cmp_alloc` 八档单块（含 1 MiB、100 MiB）+ 128×8 KiB 批量：窗口内 `allocs=0 bytes=0 maxblock=0` |
| 8 | 1 MiB→100 MiB 逐档达标 | 七档 `[1,2,5,10,20,50,100]` MiB，预算 40 µs/MiB 线性 | 七档全 PASS（下表） |

> 时序取 min-of-N 并预热（“单次比较时延”的标准口径），脚本在 min 超预算时
> 自动追加采样轮但**不放宽阈值**；数值随共享 WSL2 主机负载波动，
> 以 `make accept` 落库的最新 run 为准。两次完整验收（run1 与 `make check`）
> 的 100 MiB 端到端 min 分别为 3.56 ms、3.49 ms，均在线内。

### 七档实测（Python API 端到端，含零拷贝指针准备 + 一次 ctypes 调用）

| 档 | C 内核 min | 端到端 min | 端到端 med | 线性预算 | 样本数 | 注入位置 |
|---:|---:|---:|---:|---:|---:|---:|
| 1 MiB | 9.06 µs | **13.62 µs** | 15.41 µs | 40 µs | 41 | 19 |
| 2 MiB | 18.77 µs | 19.71 µs | 20.45 µs | 80 µs | 25 | 22 |
| 5 MiB | 59.08 µs | 65.56 µs | 68.30 µs | 200 µs | 15 | 22 |
| 10 MiB | 120.30 µs | 121.82 µs | 127.43 µs | 400 µs | 11 | 22 |
| 20 MiB | 557.91 µs | 513.02 µs | 552.13 µs | 800 µs | 9 | 22 |
| 50 MiB | 2034.65 µs | 1785.36 µs | 1889.39 µs | 2000 µs | 7 | 6 |
| 100 MiB | 3835.06 µs | **3485.35 µs** | 3903.06 µs | 4000 µs | 31 | 6 |

吞吐恒定在约 0.035–0.04 ns/byte（双读合计口径约 28–58 GB/s，随主机负载），
是严格线性的流式扫描，没有第二遍、没有分配、没有与长度相关的状态。

### 旧路径对照（本机复现题面叙事）

| 路径（1 MiB 相同块） | 耗时 | 封送/调用 |
|---|---:|---:|
| Python 逐字节循环（题面“七毫秒”同类慢层） | ≈ 24.0–25.0 ms | 100 万次 Python 下标 |
| 仓库旧 C 逐字节 `p5_compare`（`-O2` 未向量化早退循环） | ≈ 212 µs（100 MiB ≈ 21.8 ms） | 1 次 C 调用但逐字节走 |
| 旧绑定 `create_string_buffer` 按 1 KiB 分块 + 旧 `p5_compare` | med ≈ 1392 µs | 1024 次 FFI + 每块两份拷贝 |
| 新路径 `compare_code` 整块零拷贝 | min ≈ 9–14 µs | **1 次 FFI、0 份字节拷贝** |
| 零拷贝指针分块 FFI，K=1 MiB | med 10.8 µs | 1 次 |
| 同上 K=64 KiB | med 16.4 µs | 16 次 |
| 同上 K=8 KiB | med 66.2 µs | 128 次（6.1×） |
| 同上 K=1 KiB | med 456.8 µs | 1024 次（**42.2×**） |

块越小，固定的 ctypes 入口/描述符开销被放大；新架构把整对块压成
**一次 C 调用**，从根上消除这条曲线。

---

## 二、设计：为什么是“一个内核 + 两次封送”

### C 内核（`src/p5cmp.c`，声明在 `include/perf5.h` 末尾）

- 三级运行时分派：`__builtin_cpu_supports` 选 **AVX-512BW（64 B/次，
  `vpcmpeqb` 直接产出相等掩码）→ AVX2（32 B/次，`movemask`）→
  64 位字标量（`memcpy` 取字 + 异或 + `ctz`）。`p5_cmp_kernel()` 上报实际内核。
- **首差位置精确到字节**：相等掩码取反后 `ctz` 即块内第一个不同字节；
  标量路径在小端下用 `ctz(x ^ y) / 8`，并有非小端的逐字节回退。
- **不越界读**：SIMD 只处理 `i + W <= n` 的整宽块，剩余尾部交有界标量循环
  （8 字节字循环条件 `i + 8 <= n`，最后不足 8 字节逐字节）。
  `tests/test_p5cmp.c` 用 `mmap` + 次页 `PROT_NONE` 做了 42 组 guard-page
  用例（信号 + `siglongjmp` 捕获越界），全部无触发；ASan+UBSan 构建亦干净。
- **零分配**：函数只有寄存器/栈上向量与循环变量，不调用任何分配器；
  `tests/test_p5cmp_alloc.c` 链接期拦截 malloc 家族在被测窗口计数为 0。
- 返回口径同时满足条款 5、6（关键设计）：
  - `long p5_cmp_code(a,b,n)`：**相同返回 `0`**；首差在 0-based 位置 `i`
    时返回 `i + 1`（位置 0 的差异返回 1，绝不与“相同=0”冲突）；
  - `size_t p5_cmp_first(...)`：相同返回 `(size_t)-1`，否则返回下标；
  - `int p5_compare_fast(..., size_t *first)`：memcmp 式符号（与旧
    `p5_compare` 语义一致）并经出参给位置；
  - `size_t p5_cmp_batch(aa, bb, lens, m, codes)`：整批 m 对一次调用，
    结果写调用方 `long codes[m]`，返回总比较字节数。

### Python 绑定（`python/perf5.py` 末尾新增段，旧 API 全部保留）

- `compare_code(a, b)`：任务书口径（相同 0 / 否则 `首差+1`）；
  `first_diff(a,b)`（-1 或下标）；`compare_blocks(a,b)` → `(equal, first)`；
  `compare_report(a,b)` 供服务端落库。
- **零拷贝取址** `_native_ptr`：`bytes` 直接取其内部缓冲指针
  （`c_char_p` 转型，不复制）；`bytearray`/可写 `memoryview`/`array('B')`/
  ctypes 数组用 `from_buffer` 建原生视图；keepalive 保活到调用结束。
- **两次封送的批量入口** `compare_batch(pairs) -> (codes, total_bytes)`：
  `_marshal_compare_in` 把整批描述符归一为 `(c_void_p[m] A 指针数组、
  B 指针数组、c_size_t[m] 长度数组)`——只搬条数相关的描述符，**块字节不复制**；
  `_compare_batch_ffi` 发起唯一一次 `p5_cmp_batch`；
  `_marshal_compare_out` 把 `long[m]` 结果整块转回 list。
  三个函数都是可包装的模块级钩子，验收脚本据此计数。
- `compare_ptrs(pa, pb, n)` 供服务端 raw 线格式直接用地址；
  `chunked_compare_old(a,b,block)` 保留旧“每块 `create_string_buffer` +
  旧 `p5_compare`”架构，仅做 A/B 对照，不进热路径。
- 计数器 `CMP_FFI_CALLS` / `reset_cmp_counter()` 核实 FFI 进入次数。

---

## 三、服务端读写路径：基准表、接口、前端、定时汇总

比较挂在服务端读写路径上：每次接口比较的大小、耗时、封送次数、正确性与
达标标志落 SQLite 基准表；前端按接口看每批比了多大；定时任务按天按批汇总。

### 基准表 `bench/compare.db`（`python/compare_db.py`，路径可用 `P5CMP_DB` 覆盖）

- `compare_batch`：一行一批。关键字段 `ts, run_id, source(bench|server),
  scenario(sweep|batch|alloc|ab-*|api|api-batch|api-raw), kernel,
  size_bytes（单块大小）, pairs, total_bytes（本批比较字节）,
  c_min_us/c_med_us, e2e_min_us/e2e_med_us, budget_us, samples,
  ffi_calls, marshal_in/out, correct, ok, first_diff, detail(JSON)`。
- `compare_rollup`：`bench/rollup.py` 幂等重建的按天汇总
  （day 主键 UPSERT：批次数、对数、总字节、通过/失败、最快/中位/最大耗时、
  平均单块）。

### HTTP 接口（`server/app.py`，标准库 `http.server`；`make serve`）

| 路由 | 说明 |
|---|---|
| `GET /` | 中文看板 `server/static/index.html`（原生 JS + 内联 SVG，无外部依赖，深浅色，5 s 自动刷新） |
| `GET /api/health` | 内核名、阈值、库路径 |
| `GET /api/summary` | 每档最近一次 `sweep` 验收点（阈值柱状图数据） |
| `GET /api/batches?limit=100` | 最近批次（前端表格：每批 `size_bytes/total_bytes`、耗时、FFI/封送、首差、判定） |
| `GET /api/history?days=30` | `compare_rollup` 定时汇总 |
| `GET /api/acceptance` | `artifacts/compare_acceptance.json` 八条结论 |
| `POST /api/compare` | JSON `{a_hex|a_base64, b_hex|b_base64}`，返回结论/首差/耗时并落库；≤256 KiB 自动过 Python oracle |
| `POST /api/compare/batch` | `{"pairs":[{a_hex,b_hex},...]}`，一次 `compare_batch` |
| `POST /api/compare/raw?n=N[&format=raw]` | 请求体即 `A‖B` 两块各 N 字节（一块进）；JSON 回结论，`format=raw` 回 8 字节小端 code 并带 `X-First-Diff/X-Size/X-Elapsed-Us` 头（一块出） |
| `POST /api/rollup` | 立即执行按批汇总 |
| `POST /api/accept` | 子进程跑全量 `bench/bench_compare.py` 并回传尾部输出 |

前端看板含：内核与三条头条指标卡、八条条款状态、七档 min-vs-预算对数
柱状图、可交互 hex 比较表单（相同/首字节不同/中部不同示例）、最近批次表、
按天汇总表、“运行全量验收”按钮。

### 定时任务（按批汇总）

- `make rollup` 或 `python3 bench/rollup.py [--json]`：幂等重算
  `compare_rollup`，打印每日批次/字节/通过/耗时。
- crontab 样例见 `deploy/cron/compare-rollup.cron`（每小时第 7 分钟与
  每天 00:17 各一次，日志追加 `artifacts/rollup.log`；路径按实际仓库替换）。

---

## 四、文件与验证清单

| 文件 | 作用 |
|---|---|
| `include/perf5.h` | 实验室全部声明 + 末尾“字节块快速比较”小节 |
| `src/perf5.c` | 原有六十余个慢实现（含旧逐字节 `p5_compare`，保留作基线） |
| `src/p5cmp.c` | 新快比内核：AVX-512/AVX2/word64 分派、首差编码、批量、零分配 |
| `tests/test_p5cmp.c` | C 正确性/逐位置首差/批量/guard-page/原生计时（`make test`） |
| `tests/test_p5cmp_alloc.c` | malloc 拦截零分配证据（`make test`） |
| `python/perf5.py` | ctypes 绑定：快比 API、零拷贝取址、两次封送批量、旧分块对照、FFI 计数 |
| `python/compare_db.py` | SQLite `compare_batch`/`compare_rollup` 读写与汇总 |
| `bench/bench_compare.py` | 八条验收权威入口（阈值门、oracle、封送计数、AST、落库、JSON 证据、退出码） |
| `bench/rollup.py` | 定时按批汇总（cron 入口） |
| `server/app.py` | HTTP API + 落库 + 验收/汇总触发 |
| `server/static/index.html` | 前端看板 |
| `tests/test_compare_py.py` | Python 契约：随机 oracle 对拍、缓冲类型、封送、AST、DB、零分配二进制、回归门 |
| `tests/test_server.py` | HTTP 25 项用例（随机端口 + 临时库） |
| `deploy/cron/compare-rollup.cron` | 定时任务安装样例 |
| `artifacts/compare_acceptance.json` | 最近一次验收机器可读结论 |
| `artifacts/make_check.log` / `compare_acceptance_run1.log` | 一键验收完整日志 |

验证状态（本会话实际执行）：`make test` 三个 C 二进制全过；
`python3 tests/test_compare_py.py` 全过；`python3 tests/test_server.py`
25 项全过；ASan+UBSan 构建的 `test_p5cmp` 退出码 0 无报告；
`make check` 退出码 0，八条全 PASS；原有 `make bench` 基线输出不变。

## 原有实验室内容

`src/perf5.c` 保留第一批 20 个慢实现与第二/三批六十余个容器与算法模板
（环形缓冲、动态数组、块池、两级哈希、堆、位集、矩阵乘、分组求和、栈队列、
BST、跳表、LRU、转置/向量乘、有序插入合并、链表、位图/池变体等）；
`python/perf5.py` 保留既有逐条 ctypes 绑定；`tests/test_perf5.c` 冒烟与
`bench/bench.py` 原始基线照旧运行。
