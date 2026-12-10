# mini-perf-lab5

内存与容器集合；本仓把服务端读写路径上的环形缓冲 `p5_ring` 从
**满即拒绝**改为**覆盖最旧**，补齐 C/ctypes 判据、基准落库、环深看板与对象存储归档。

```
make test     # C 契约 + 八条判据 + 随机差分（plain/asan 均可）
make accept   # C + ctypes 复验 + SQLite 基准表 + 日志入对象存储
make serve    # 环深看板 + 接口，默认 http://127.0.0.1:8000
make bench    # copy/move/fill 基线（原有）
```

## 问题与改法

题述现场：容量 8 的环推 100 万个只有前 8 次成功，第 9 次起 `push` 恒返回 0，
读出只有最初 8 条。病根在 `p5_ring_push`：

| | 修复前 | 现在 |
|---|---|---|
| 满时行为 | `tail - head >= cap` 即 `return 0`，拒绝写入 | 写新值并前移 `head`，覆盖最旧一条，恒返回 1 |
| 下标 | `tail % cap`，`head/tail` 只增不回绕 | 槽位式：`head/tail` 在 `[0,cap)` 内就地回绕，热路径无取模 |
| 长度 | `tail - head`（拒绝式下永远 ≤ cap） | 显式 `used` 计数，O(1)，覆盖时不增长 |

`p5_ring_peek` / `p5_ring_clear` 同步改为基于 `used` 与槽位回绕。

## 八条判据与实测

判据：① 容量 8 推 100 万成功 100 万次；② 推满后覆盖最旧一条；
③ 读出顺序与推入顺序一致（最近 8 条 FIFO）；④ 读走一条长度减一；
⑤ 推与读各 ≤ 15 ns；⑥ 连续推 1000 万次零失败；⑦ 容量 8~100 万逐档放大都达标；
⑧ 读空环返回失败（且不改写 `*out`）。

`make test`（C 原生 + 随机差分）与 `make accept`（C + ctypes 双路径）都会逐条给出
PASS/FAIL；最新结论见 `artifacts/ring_baseline.md` 与 `artifacts/ring_acceptance.json`。
计时口径：C11 `-O2` 紧循环、`clock_gettime(CLOCK_MONOTONIC)`、每档三轮取最优，
结果汇入 `volatile` sink 防优化；Python 侧数字含封送，只作对照，不作门限。

## 服务端与数据去向

* **SQLite 基准表** `server/data/ring_bench.db`（`make accept` 写入）：
  * `ring_bench`：逐容量档的成功数、长度、顺序、延迟、门限通过
  * `ring_check`：八条判据逐条结论与证据
  * `ring_snapshot`：压测结束时环的窗口快照（最旧..最新）
* **环深看板**：`GET /api/rings` 按容量列出每个环当前多深；前端 `/` 画深度条。
* **对象存储**：`server/ring_objects.py` 把 C 运行日志、验收日志与 JSON 报告
  归档到 `server/data/objects`（S3 风格 key：`<日期>/<run_id>/logs/…`），
  每个对象旁写 `.meta.json`（sha256、字节数、写入时间）。根可用
  `P5_OBJECT_STORE` 指到真实对象存储网关目录。
* 接口：`/api/runs`、`/api/ring/<run_id>`、`/api/checks`、
  `/api/objects`、`/api/objects/<key>`；`POST /api/bench` 默认只读关闭，
  `--allow-bench` 才允许重跑验收。

## 修复前后对照

`python3 -I bench/ring_baseline.py` 同时跑修复前逻辑的等价模拟与真实 C 库：

```
legacy : ok=8 fail=999992 first_fail=8 read=[0..7]
fixed  : ok=1000000 fail=0 read=[999992..999999]
```

结果落 `artifacts/ring_baseline.json`。

## 目录

```
src/perf5.c              # 慢实现集合；p5_ring 已改为覆盖式
include/perf5.h
python/perf5.py          # ctypes 绑定，含 RingBuffer（push/pop/peek/clear/snapshot）
tests/test_ring.c        # 八条判据 + 16 档纳秒计时 + 1 亿次长稳，输出 JSON 报告
tests/test_ring_model.py # 随机差分：环 vs Python list 参考模型
bench/ring_acceptance.py # 全量验收：C + ctypes + SQLite + 对象存储
bench/ring_baseline.py   # 修复前拒绝式 vs 修复后覆盖式对照
server/ring_db.py        # SQLite 基准表
server/ring_server.py    # 环深看板接口
server/ring_index.html   # 前端
server/ring_objects.py   # 对象存储后端
```
