#!/usr/bin/env bash
# 启动 p5-stack 任务栈服务（构建 C 库 -> 起 HTTP + 前端）。
# 默认 http://127.0.0.1:8000 ；可用 STACK_PORT / STACK_DB / STACK_OBJECT_DIR / --worker 调整。
set -euo pipefail
cd "$(dirname "$0")/.."
make all
exec python3 -I server/stack_server.py "$@"
