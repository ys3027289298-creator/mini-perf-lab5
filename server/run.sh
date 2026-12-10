#!/usr/bin/env bash
# 启动容量核对服务（自动构建 C 库）。
# 用法: server/run.sh [--port 18084] [--db /path/to/bit_bench.db]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
make -C "$ROOT" all
exec python3 -I "$ROOT/server/bit_server.py" "$@"
