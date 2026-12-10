# -*- coding: utf-8 -*-
"""ctypes 绑定。"""
import ctypes
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_LIB = None
for cand in (os.path.join(_ROOT, "build", "plain", "libperf5.so"),
             os.path.join(_ROOT, "build", "asan", "libperf5.so")):
    if os.path.exists(cand):
        _LIB = ctypes.CDLL(cand)
        break
if _LIB is None:
    raise RuntimeError("找不到 libperf5.so，先跑 make")

_SZ = ctypes.c_size_t
_CP = ctypes.c_void_p

_LIB.p5_copy.argtypes = [_CP, _CP, _SZ]; _LIB.p5_copy.restype = None
_LIB.p5_fill.argtypes = [_CP, ctypes.c_int, _SZ]; _LIB.p5_fill.restype = None
_LIB.p5_move.argtypes = [_CP, _CP, _SZ]; _LIB.p5_move.restype = None
_LIB.p5_compare.argtypes = [_CP, _CP, _SZ]; _LIB.p5_compare.restype = ctypes.c_int
_LIB.p5_scan.argtypes = [_CP, _SZ, ctypes.c_int]; _LIB.p5_scan.restype = ctypes.c_long
_LIB.p5_bits_count.argtypes = [_CP, _SZ]; _LIB.p5_bits_count.restype = _SZ


# ---- 链式哈希 ----
class _Hent(ctypes.Structure):
    _fields_ = [("key", ctypes.c_int),
                ("val", ctypes.c_int),
                ("next", ctypes.c_int)]


class _Hash(ctypes.Structure):
    _fields_ = [("pool", ctypes.POINTER(_Hent)),
                ("b", ctypes.POINTER(ctypes.c_int)),
                ("nbuckets", _SZ),
                ("cap", _SZ),
                ("used", _SZ),
                ("slots", _SZ),
                ("free_head", ctypes.c_int)]


_LIB.p5_hash_init.argtypes = [ctypes.POINTER(_Hash)]; _LIB.p5_hash_init.restype = ctypes.c_int
_LIB.p5_hash_init_cap.argtypes = [ctypes.POINTER(_Hash), _SZ]; _LIB.p5_hash_init_cap.restype = ctypes.c_int
_LIB.p5_hash_destroy.argtypes = [ctypes.POINTER(_Hash)]; _LIB.p5_hash_destroy.restype = None
_LIB.p5_hash_put.argtypes = [ctypes.POINTER(_Hash), ctypes.c_int, ctypes.c_int]; _LIB.p5_hash_put.restype = ctypes.c_int
_LIB.p5_hash_get.argtypes = [ctypes.POINTER(_Hash), ctypes.c_int, ctypes.POINTER(ctypes.c_int)]; _LIB.p5_hash_get.restype = ctypes.c_int
_LIB.p5_hash_remove.argtypes = [ctypes.POINTER(_Hash), ctypes.c_int]; _LIB.p5_hash_remove.restype = ctypes.c_int
_LIB.p5_hash_count.argtypes = [ctypes.POINTER(_Hash)]; _LIB.p5_hash_count.restype = _SZ


class Hash:
    """动态扩容的链式哈希表。定时重建时直接丢弃旧表、新建一张即可。"""

    def __init__(self, cap=64):
        self._h = _Hash()
        if _LIB.p5_hash_init_cap(ctypes.byref(self._h), cap) < 0:
            raise MemoryError("p5_hash 分配失败")

    def put(self, key, val):
        if not _LIB.p5_hash_put(ctypes.byref(self._h), int(key), int(val)):
            raise MemoryError("p5_hash 扩容失败")

    def get(self, key, default=None):
        out = ctypes.c_int(0)
        if _LIB.p5_hash_get(ctypes.byref(self._h), int(key), ctypes.byref(out)):
            return out.value
        return default

    def remove(self, key):
        return bool(_LIB.p5_hash_remove(ctypes.byref(self._h), int(key)))

    def __getitem__(self, key):
        out = ctypes.c_int(0)
        if not _LIB.p5_hash_get(ctypes.byref(self._h), int(key), ctypes.byref(out)):
            raise KeyError(key)
        return out.value

    def __setitem__(self, key, val):
        self.put(key, val)

    def __delitem__(self, key):
        if not self.remove(key):
            raise KeyError(key)

    def __contains__(self, key):
        out = ctypes.c_int(0)
        return bool(_LIB.p5_hash_get(ctypes.byref(self._h), int(key), ctypes.byref(out)))

    def __len__(self):
        return _LIB.p5_hash_count(ctypes.byref(self._h))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if getattr(self, "_h", None) is not None:
            _LIB.p5_hash_destroy(ctypes.byref(self._h))

    @property
    def nbuckets(self):
        return self._h.nbuckets

    def bucket_dist(self):
        n = self._h.nbuckets
        arr = (_SZ * n)()
        _LIB.p5_hash_bucket_dist.argtypes = [ctypes.POINTER(_Hash), ctypes.POINTER(_SZ)]
        _LIB.p5_hash_bucket_dist.restype = _SZ
        used = _LIB.p5_hash_bucket_dist(ctypes.byref(self._h), arr)
        return used, list(arr)


def copy(dst_bytes, src_bytes):
    n = len(src_bytes)
    a = ctypes.create_string_buffer(dst_bytes, n)
    b = ctypes.create_string_buffer(src_bytes, n)
    _LIB.p5_copy(a, b, n)
    return a.raw


def fill(n, v):
    a = ctypes.create_string_buffer(n)
    _LIB.p5_fill(a, v, n)
    return a.raw


def move(dst_bytes, src_bytes):
    n = len(src_bytes)
    a = ctypes.create_string_buffer(dst_bytes, n)
    b = ctypes.create_string_buffer(src_bytes, n)
    _LIB.p5_move(a, b, n)
    return a.raw
