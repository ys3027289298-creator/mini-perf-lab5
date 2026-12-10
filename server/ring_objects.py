# -*- coding: utf-8 -*-
"""极简对象存储（本地文件系统，S3 风格的 key 布局）。

键形如 ``2026/12/11/<sha>/logs/ring_c_run.log``；“对象存储”在这里落成
一个可替换的后端：默认目录 ``server/data/objects``，可用环境变量
``P5_OBJECT_STORE`` 指到别处（例如挂载的 S3 网关目录）。

每个对象旁写一个 ``.meta.json``，记录内容类型、字节数、sha256 与写入时间，
前端/接口据此列出对象而不必读回正文。
"""
import hashlib
import json
import os
import time

DEFAULT_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "data", "objects")


class ObjectStore(object):
    def __init__(self, root=None):
        self.root = os.path.abspath(root or os.environ.get("P5_OBJECT_STORE")
                                    or DEFAULT_ROOT)
        os.makedirs(self.root, exist_ok=True)

    def _path(self, key):
        key = key.strip("/").replace("\\", "/")
        if not key or ".." in key.split("/"):
            raise ValueError("非法对象键: %r" % key)
        return os.path.join(self.root, *key.split("/"))

    def put_bytes(self, key, data, content_type="application/octet-stream",
                  **meta):
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(data, str):
            data = data.encode("utf-8")
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
        info = {
            "key": key.strip("/"),
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "content_type": content_type,
            "written_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        info.update(meta)
        with open(path + ".meta.json", "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False, indent=2)
        return info

    def put_file(self, key, local_path, content_type=None, **meta):
        with open(local_path, "rb") as f:
            data = f.read()
        if content_type is None:
            content_type = "text/plain; charset=utf-8"
        return self.put_bytes(key, data, content_type=content_type, **meta)

    def put_json(self, key, obj, **meta):
        data = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
        return self.put_bytes(key, data, content_type="application/json", **meta)

    def get_bytes(self, key):
        with open(self._path(key), "rb") as f:
            return f.read()

    def get_json(self, key):
        return json.loads(self.get_bytes(key).decode("utf-8"))

    def exists(self, key):
        return os.path.exists(self._path(key))

    def list(self, prefix=""):
        prefix = prefix.strip("/")
        out = []
        base = self._path(prefix) if prefix else self.root
        if not os.path.isdir(base):
            return out
        for dirpath, _dirs, files in os.walk(base):
            for name in files:
                if name.endswith(".meta.json") or name.endswith(".tmp"):
                    continue
                full = os.path.join(dirpath, name)
                key = os.path.relpath(full, self.root).replace(os.sep, "/")
                meta = {"key": key}
                try:
                    with open(full + ".meta.json", encoding="utf-8") as f:
                        meta = json.load(f)
                except OSError:
                    pass
                out.append(meta)
        out.sort(key=lambda m: m.get("key", ""))
        return out
