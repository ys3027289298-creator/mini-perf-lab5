# -*- coding: utf-8 -*-
"""兼容入口：服务端契约测试的规范实现是 tests/test_stack_server.py。

保留 ``tests/test_server.py`` 这个名字，方便按旧 Makefile / 外部脚本的
``python3 -I tests/test_server.py`` 习惯直接运行。
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from test_stack_server import main  # noqa: E402

if __name__ == "__main__":
    main()
