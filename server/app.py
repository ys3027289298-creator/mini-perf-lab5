#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容入口：等价于 ``python3 -I server/stack_server.py``。

部分验收/脚本按 ``server/app.py`` 约定启动服务；实际实现都在
``stack_server.py``（HTTP 路由）与 ``stack_service.py``（任务路径）。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from stack_server import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
