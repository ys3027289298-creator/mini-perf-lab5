#!/usr/bin/env bash
# p5-stack 一键验收闸门（在仓库根目录执行 ./verify.sh）：
#   1) 干净构建 + C 契约（test_perf5 基线 / test_stack S1-S8 / test_stack_alloc 零分配）
#   2) Python ctypes 绑定契约（两次封送双账本 / LIFO / 边界 / 1M 计时冒烟）
#   3) 服务端任务路径 + SQLite 任务表 + 对象存储 + HTTP API + 前端页面契约
#   4) C 十档基准硬门限（1e6 <= 300us、1e7 <= 3ms、1e6 倍数 >= 10、十档 LIFO）
#      -> artifacts/stack_acceptance.json
#   5) Python S1-S9 全判据（8 万~800 万各档 + 1000 万）
#      -> artifacts/stack_c_bench.json / artifacts/stack_acceptance.md
# 任一步失败立即非零退出。计时取 best-of-N，共享机器上可重复运行。
set -euo pipefail
cd "$(dirname "$0")"

echo "======================================================================"
echo " p5-stack verify: clean build + C/Python/acceptance/server gates"
echo "======================================================================"

echo "==> [1/5] clean build + C 契约与零分配测试"
make clean
make ctest

echo "==> [2/5] Python ctypes 绑定契约 / 两次封送 / 1M 冒烟"
make pythontest

echo "==> [3/5] 服务端任务路径 + SQLite + 对象存储 + HTTP + 前端"
make servertest

echo "==> [4/5] C 十档基准与硬门限 -> artifacts/stack_acceptance.json"
make stack-bench

echo "==> [5/5] Python S1-S9 验收 -> artifacts/stack_c_bench.json / .md"
make accept

echo
echo "======================================================================"
echo " VERIFY OK：全部闸门通过"
echo " 人读报告: artifacts/stack_acceptance.md"
echo " C 门限报告: artifacts/stack_acceptance.json"
echo " S 检查报告: artifacts/stack_c_bench.json"
echo " 产品演示: make demo（写 server/data 与 artifacts/object_store）"
echo " 启动服务: make serve PORT=8000 -> http://127.0.0.1:8000/"
echo "======================================================================"
