# mini-perf-lab5

内存与容器，二十个慢实现 + ctypes 绑定 + 基线。本仓库在原 lab5 模板（字节
原语、环/向量/池/哈希/堆/位集/矩阵等 60 余模板）之上，完成了**服务端任务栈
（p5-stack）整批快路径与任务路径落地**，对应题面 S1–S9 全部闸门。

```bash
make test        # C 契约 + 零分配拦截 + Python 绑定 43 项 + 服务端契约 51 项
make accept     # Python S1–S9 十档验收 -> artifacts/stack_c_bench.json / .md
make stack-bench # C 十档硬门限 -> artifacts/stack_acceptance.json
./verify.sh      # 以上全部 + 干净构建，一键全量闸门（退出码 0 即通过）
make demo        # 用默认 SQLite + 对象存储跑一遍产品路径，留下可检查记录
make serve       # 起监控台 http://127.0.0.1:8000/ （PORT=18096 可改）
make bench       # 最初的字节拷贝基线对照
```

## 题面闸门与实测（本机 AMD Ryzen 7 9700X / WSL2 / gcc 13 -O2/-O3，best-of-N）

| 闸门 | 要求 | 实测（最终 verify） | 证据 |
|---|---|---|---|
| 一百万个整批只过两次封送 | 一次整批进 + 一次整批出 = 2 | 包装层 in=1/out=1，C 内核账本 total=2；AST 断言每方法恰 1 次批量 FFI | `stack_c_bench.json` S9 |
| 压 100 万 | ≤ 300 µs | Python/ctypes best **53.8–65 µs**；C 层 62 µs | S3 / G3 |
| 压 1000 万 | ≤ 3 ms | Python/ctypes best **1.98–2.35 ms**；C 层 1.99–2.06 ms | S4 / G4 |
| 倍数 | ≥ 10× | 1e6 档 Python 逐条封送 vs 整批 **~5400–6800×**；纯 C 批量 vs 逐条 13.3× | S5 / G5 |
| 压满后返回失败 | 返回值恒为 0 | 满栈 `push_batch`/`push_many` 返回 0、状态不变；服务层 409、`return_value=0`；空栈弹同样返回 0 | S1 / 服务契约 |
| 弹出顺序 | 与压入相反（LIFO） | 十档容量全量校验和 + 400/500 轮随机差分 0 mismatch | S2/S8 |
| 多申请部分 ≤ 容量两成 | 固定额外内存 | 服务分块窗口 8192 int = 32 KiB；最小档 8 万容量（320 KiB）占 **10.24%**；C 批量热路径 malloc 拦截计数为 0；Python 压入窗口 tracemalloc 增量 652 B | S6 / `test_stack_alloc` |
| 容量 8 万→800 万各档过关 | 逐档达标 | 10 档（8e4…1e7）顺序/封送/时限/满失败全过；单次压成本比值 ~1.00（386→390 ns） | S7/S8/C 报告 tiers |

## 实现结构

- `include/p5stack.h` / `src/p5stack.c`：定容栈的批量快路径。
  - `p5_stack_push_batch`：整段连续 int 一次有界搬移入栈，返回实际压入数，满/非法返回 0；
  - `p5_stack_pop_batch`：栈顶段一次搬出后原地反转，按 LIFO 写输出，返回弹出数；
  - `p5_stack_drain`：按固定窗口分块弹空（服务端 32 KiB 窗口口径）；
  - 大块（≥16 MiB）且目标 32B 对齐时走 AVX2 非临时存储 `copy_nt_avx2`，
    **目标不对齐（栈顶偏移/调用方缓冲只 16B 对齐）自动回退 memcpy**，杜绝
    VMOVNTDQ 对齐 #GP；
  - C 内核批量封送账本 `p5_stack_reset_marshal_counters / *_calls`。
  - 栈存储始终是调用方提供的定容缓冲（即容量本身），热路径零堆分配。
- `python/perf5.py`：ctypes 绑定。`TaskStack(cap)` 持有对齐的连续 int 数组与
  `p5_stack` 结构；`push_many` / `pop_many` 方法体各恰好 1 次批量 FFI，
  `pop_all` 只调一次 `pop_many`；实例账本 `bulk_in_calls/bulk_out_calls/crossings`
  与模块级 C 账本双账核对；保留原 copy/fill/move 基线 API。
- `bench/stack_acceptance.py`：S1–S9 验收（含 AST 结构断言、双封送账本、
  tracemalloc、十档 best-of-N 计时、S7 容量平坦性），产出 JSON + Markdown。
- `bench/bench_stack.c` / `tests/test_stack.c` / `tests/test_stack_alloc.c`：
  C 十档门限基准、C 语义/随机对拍/性能测试、链接期 malloc 拦截零分配证据。
- `tests/test_stack_py.py`（43 项）与 `tests/test_stack_server.py`（51 项，
  另有 `tests/test_server.py` 兼容入口）：绑定契约与服务端全路由契约。

## 服务端任务路径（题面最后一句）

```
HTTP -> StackService.push/pop/drain/clear
         -> TaskStack 整批 FFI（C 栈，LIFO）
         -> SQLite server/data/stack_tasks.db
              stack_interface  每个接口（命名栈）一行，depth 与 C 栈实时一致
              stack_task       每个压入负载一行，seq 单调；LIFO 按 seq 倒序匹配 done
              push_pop_record  压弹批次记录索引（对象 key/sha256/耗时/深度）
         -> 对象存储 artifacts/object_store/stack-records/<栈>/<日期>/<id>
              *.json 记录元数据；*.bin 该批 int32 原始载荷（弹为 LIFO 序）
         -> server/static/index.html 中文监控台：每接口深度 hero 数、
            容量利用率仪表条、压/弹/分块/清空操作、记录表、对象浏览器、
            2s 自动刷新与后台 32KiB 分块 worker（纯原生 HTML/CSS/JS，无 CDN）
```

- `server/stack_db.py`：SQLite 三张表 + 锁；重启按 `stack_task` pending 的
  seq 正序整批重建 C 栈，LIFO 顺序不变。
- `server/object_store.py`：S3 风格本地 key/value 后端（原子写、key 越界防护、
  list/get），可替换为 boto3 S3 实现而不动编排层。
- `server/stack_service.py`：每栈一把锁；压入按 room 整批全有/全无（放不下写
  reject 对象并返回 `ok=False`）；弹出按 LIFO 匹配最新 seq 任务；后台 worker
  以 8192 int/块分块消费，每块一次封送、一条对象记录。
- `server/stack_server.py` / `server/app.py` / `server/run.sh`：stdlib
  `http.server`，零第三方依赖。接口：`GET /api/stacks`、
  `GET /api/stacks/<name>`、`POST /api/stacks`、
  `POST /api/stacks/<name>/{push,pop,drain,clear}`、`GET /api/records`、
  `GET /api/objects[?prefix=]`、`GET /api/objects/<key>`、
  `POST /api/worker/{start,stop}`、`GET /api/health` 与 `/` 页面。

## 备注

- 计时口径统一为 best-of-N（预热后取最小），共享机器上可重复；`verify.sh`
  任一步失败即非零退出。
- `artifacts/` 下的 JSON/MD 是最近一次 `make accept` / `make stack-bench` 的
  机器报告；`artifacts/object_store/` 与 `server/data/` 是 `make demo` 留下的
  产品路径证据（`server/data/` 已 gitignore）。
