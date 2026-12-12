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


# ---------------- 跳表（层数查询，800 万节点） ----------------
P5_SK_MAXLV = 24
P5_SK_BLK = 64
P5_SK_NMAX = 8_000_000


class P5Skip(ctypes.Structure):
    """与 include/perf5.h 中的 p5_skip 布局逐字段对应。"""
    _fields_ = [
        ("keys", ctypes.POINTER(ctypes.c_int)),
        ("top", ctypes.POINTER(ctypes.c_ubyte)),
        ("dir", ctypes.POINTER(ctypes.c_int)),
        ("dir_n", ctypes.c_size_t),
        ("layer", ctypes.POINTER(ctypes.c_int) * P5_SK_MAXLV),
        ("lsize", ctypes.c_size_t * P5_SK_MAXLV),
        ("n", ctypes.c_size_t),
        ("cap", ctypes.c_size_t),
        ("rng", ctypes.c_uint),
        ("built", ctypes.c_int),
    ]


_LIB.p5_skip_init.argtypes = [ctypes.POINTER(P5Skip)]
_LIB.p5_skip_init.restype = None
_LIB.p5_skip_free.argtypes = [ctypes.POINTER(P5Skip)]
_LIB.p5_skip_free.restype = None
_LIB.p5_skip_insert.argtypes = [ctypes.POINTER(P5Skip), ctypes.c_int]
_LIB.p5_skip_insert.restype = ctypes.c_int
_LIB.p5_skip_insert_many.argtypes = [
    ctypes.POINTER(P5Skip), ctypes.POINTER(ctypes.c_int), ctypes.c_size_t]
_LIB.p5_skip_insert_many.restype = ctypes.c_int
_LIB.p5_skip_build.argtypes = [ctypes.POINTER(P5Skip)]
_LIB.p5_skip_build.restype = ctypes.c_int
_LIB.p5_skip_level.argtypes = [ctypes.POINTER(P5Skip), ctypes.c_int]
_LIB.p5_skip_level.restype = ctypes.c_int
_LIB.p5_skip_find.argtypes = [ctypes.POINTER(P5Skip), ctypes.c_int]
_LIB.p5_skip_find.restype = ctypes.c_int
_LIB.p5_skip_size.argtypes = [ctypes.POINTER(P5Skip)]
_LIB.p5_skip_size.restype = ctypes.c_size_t
_LIB.p5_skip_key_at.argtypes = [
    ctypes.POINTER(P5Skip), ctypes.c_size_t, ctypes.POINTER(ctypes.c_int)]
_LIB.p5_skip_key_at.restype = ctypes.c_int
_LIB.p5_skip_top_at.argtypes = [ctypes.POINTER(P5Skip), ctypes.c_size_t]
_LIB.p5_skip_top_at.restype = ctypes.c_int
_LIB.p5_skip_layer_size.argtypes = [ctypes.POINTER(P5Skip), ctypes.c_int]
_LIB.p5_skip_layer_size.restype = ctypes.c_size_t
_LIB.p5_skip_layer_has.argtypes = [
    ctypes.POINTER(P5Skip), ctypes.c_int, ctypes.c_int]
_LIB.p5_skip_layer_has.restype = ctypes.c_int
_LIB.p5_skip_bench_levels.argtypes = [
    ctypes.POINTER(P5Skip), ctypes.POINTER(ctypes.c_int),
    ctypes.c_size_t, ctypes.POINTER(ctypes.c_int)]
_LIB.p5_skip_bench_levels.restype = ctypes.c_double
_LIB.p5_skip_bench_sweep.argtypes = [
    ctypes.POINTER(P5Skip), ctypes.c_int, ctypes.c_int,
    ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double)]
_LIB.p5_skip_bench_sweep.restype = ctypes.c_double


def int_array(values):
    """把可迭代的 int 序列变成连续的 c_int 数组（零拷贝视图优先用 array）。"""
    import array
    arr = array.array("i", values)
    return (ctypes.c_int * len(arr)).from_buffer(arr), arr


class SkipList:
    """p5_skip 的 Python 包装。level(key) 返回最高层下标，缺失返回 -1。"""

    def __init__(self):
        self._s = P5Skip()
        _LIB.p5_skip_init(ctypes.byref(self._s))
        self._freed = False

    def __del__(self):
        if not self._freed:
            try:
                _LIB.p5_skip_free(ctypes.byref(self._s))
            except Exception:
                pass
            self._freed = True

    def insert(self, key):
        return _LIB.p5_skip_insert(ctypes.byref(self._s), int(key))

    def insert_many(self, values):
        q, _keep = int_array(values)
        return _LIB.p5_skip_insert_many(ctypes.byref(self._s), q, len(q))

    def build(self):
        return _LIB.p5_skip_build(ctypes.byref(self._s))

    def level(self, key):
        return _LIB.p5_skip_level(ctypes.byref(self._s), int(key))

    def find(self, key):
        return _LIB.p5_skip_find(ctypes.byref(self._s), int(key))

    def size(self):
        return _LIB.p5_skip_size(ctypes.byref(self._s))

    def key_at(self, rank):
        v = ctypes.c_int(0)
        ok = _LIB.p5_skip_key_at(ctypes.byref(self._s), rank, ctypes.byref(v))
        return v.value if ok else None

    def top_at(self, rank):
        return _LIB.p5_skip_top_at(ctypes.byref(self._s), rank)

    def layer_size(self, level):
        return _LIB.p5_skip_layer_size(ctypes.byref(self._s), level)

    def layer_has(self, level, key):
        return bool(_LIB.p5_skip_layer_has(ctypes.byref(self._s), level, int(key)))

    def bench_levels_ns(self, keys):
        """在 C 内对 keys 连续查询一遍，返回整批耗时纳秒（不含 ctypes 封送）。"""
        q, _keep = int_array(keys)
        return _LIB.p5_skip_bench_levels(ctypes.byref(self._s), q, len(q), None)
