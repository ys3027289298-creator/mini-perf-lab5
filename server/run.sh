#!/usr/bin/env bash
# p5idx 服务路径演示启动脚本（零第三方依赖）。
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8765}"
exec python3 -I server/lookup_server.py --port "$PORT" "$@"
