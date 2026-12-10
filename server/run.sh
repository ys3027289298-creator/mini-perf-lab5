#!/usr/bin/env bash
# 启动 p5_vec 基准服务（自动构建 C 库）。
# 用法: server/run.sh [--port 18080] [--db /path/to/vec_bench.db]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
make -C "$ROOT" all
exec python3 "$ROOT/server/vec_server.py" "$@"
