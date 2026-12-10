#!/usr/bin/env bash
# 启动 p5_lru 基准服务（自动构建 C 库）。
# 用法: server/run.sh [--port 18081] [--db /path/to/lru_bench.db]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
make -C "$ROOT" all
exec python3 "$ROOT/server/lru_server.py" "$@"
