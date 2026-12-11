# -*- coding: utf-8 -*-
"""对象存储抽象 + 本地文件系统后端（S3 风格 key/value 语义）。

题面要求“压弹记录进对象存储”。评测环境无外部依赖/凭据，这里提供一个
put/get/exists/list 的本地实现，数据默认落在
``<repo>/artifacts/object_store``（可用 ``STACK_OBJECT_DIR`` 或构造参数覆盖）。
接口刻意保持简单，后续可加 boto3 的 S3ObjectStore 替换而不动编排层。

每个压/弹批次写两类对象：
  * ``stack-records/<栈名>/<日期>/<id>.json`` —— 记录元数据（操作、计数、
    深度前后、耗时、封送次数、校验和、载荷对象 key、sha256）；
  * ``stack-records/<栈名>/<日期>/<id>.bin``  —— 该批 int32 原始载荷
    （压入为推入顺序，弹出为 LIFO 顺序，与 C 内核输出一致）。
"""
from __future__ import annotations

import os
import tempfile


class ObjectMeta:
    __slots__ = ("key", "size")

    def __init__(self, key, size):
        self.key = key
        self.size = size

    def as_dict(self):
        return {"key": self.key, "size": self.size}


class FileObjectStore:
    """key -> 本地文件；原子替换写；key 禁止越界。"""

    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    def _path(self, key: str) -> str:
        if not key or key.startswith("/") or ".." in key.split("/"):
            raise ValueError("非法对象 key: %r" % key)
        path = os.path.abspath(os.path.join(self.root, key))
        if os.path.commonpath([path, self.root]) != self.root:
            raise ValueError("对象 key 越界: %r" % key)
        return path

    def put(self, key: str, data: bytes) -> ObjectMeta:
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("对象内容必须是 bytes")
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # 同目录临时文件 + 原子替换，避免读到写一半的对象。
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(bytes(data))
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return ObjectMeta(key, len(data))

    def get(self, key: str) -> bytes:
        with open(self._path(key), "rb") as f:
            return f.read()

    def exists(self, key: str) -> bool:
        return os.path.isfile(self._path(key))

    def stat_size(self, key: str) -> int:
        return os.path.getsize(self._path(key))

    def list(self, prefix: str = ""):
        """列出 prefix 下全部对象 key（正斜杠分隔，排序）。"""
        base = self._path(prefix) if prefix else self.root
        keys = []
        if not os.path.isdir(base):
            return keys
        for dirpath, _dirs, files in os.walk(base):
            for name in files:
                if name.startswith(".tmp-"):
                    continue
                full = os.path.join(dirpath, name)
                keys.append(os.path.relpath(full, self.root).replace(os.sep, "/"))
        return sorted(keys)
