#!/usr/bin/env bash
# p5_queue 一键验收闸门（在仓库根目录执行 ./verify.sh）：
#   1) 干净构建 + C 契约测试（test_perf5 基线 + test_queue 31 万+ 检查）
#   2) Python ctypes 绑定契约 + 封送账本 + 100 万计时门限
#   3) 四档验收 1万/10万/100万/1000万（C1-C8，写 artifacts/queue_acceptance.{json,md}）
#   4) 服务端任务路径 + SQLite 任务表 + HTTP 接口 + 前端页面契约
# 任一步失败立即非零退出。计时门限取 best-of-N，共享机器上可重复运行。
set -euo pipefail
cd "$(dirname "$0")"

echo "======================================================================"
echo " p5_queue verify: clean build + C/Python/acceptance/server gates"
echo "======================================================================"

echo "==> [1/4] clean build + C 契约测试"
make clean
make test

echo "==> [2/4] Python 绑定契约 / 两次封送 / 内存 / 1M 计时"
make pythontest

echo "==> [3/4] 四档验收（含 100 万 <=320us、1000 万 <=3.2ms、C1-C8）"
make accept

echo "==> [4/4] 服务端任务路径 + SQLite 任务表 + HTTP API + 前端"
make servertest

echo
echo "======================================================================"
echo " VERIFY OK：全部闸门通过"
echo " 人读报告: artifacts/queue_acceptance.md"
echo " 机器报告: artifacts/queue_acceptance.json"
echo " 启动服务: make serve  ->  http://127.0.0.1:8000/"
echo "======================================================================"
