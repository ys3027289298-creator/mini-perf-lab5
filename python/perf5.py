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


class Pool(ctypes.Structure):
    _fields_ = [("mem", ctypes.POINTER(ctypes.c_ubyte)),
                ("cap", _SZ), ("obj", _SZ), ("used", _SZ),
                ("nblocks", _SZ), ("left", _SZ), ("hint", _SZ),
                ("free_head", _CP), ("live", ctypes.POINTER(ctypes.c_ubyte))]


_LIB.p5_pool_init.argtypes = [ctypes.POINTER(Pool), _CP, _SZ, _SZ]
_LIB.p5_pool_init.restype = None
_LIB.p5_pool_destroy.argtypes = [ctypes.POINTER(Pool)]
_LIB.p5_pool_destroy.restype = None
_LIB.p5_pool_get.argtypes = [ctypes.POINTER(Pool)]
_LIB.p5_pool_get.restype = _CP
_LIB.p5_pool_put.argtypes = [ctypes.POINTER(Pool), _CP]
_LIB.p5_pool_put.restype = ctypes.c_int
_LIB.p5_pool_return.argtypes = [ctypes.POINTER(Pool), _CP]
_LIB.p5_pool_return.restype = ctypes.c_int
_LIB.p5_pool_free.argtypes = [ctypes.POINTER(Pool), _CP]
_LIB.p5_pool_free.restype = ctypes.c_int
_LIB.p5_pool_left.argtypes = [ctypes.POINTER(Pool)]
_LIB.p5_pool_left.restype = _SZ
_LIB.p5_pool_reset.argtypes = [ctypes.POINTER(Pool)]
_LIB.p5_pool_reset.restype = None


def pool(cap, obj):
    """建一个 cap 字节、每块 obj 字节的块池，返回 (Pool, 后备缓冲)。

    后备缓冲多分配 obj 字节并把起点上抬到 obj 的整数倍，保证 cap 字节内
    能整除出 cap // obj 块；缓冲随返回值一起存活，用完调用 pool_destroy。
    """
    obj = obj or 1
    buf = (ctypes.c_ubyte * (cap + obj))()
    addr = ctypes.addressof(buf)
    rem = addr % obj
    start = addr + ((obj - rem) % obj)
    p = Pool()
    _LIB.p5_pool_init(ctypes.byref(p), ctypes.c_void_p(start), cap, obj)
    return p, buf


def pool_get(p):
    return _LIB.p5_pool_get(ctypes.byref(p))


def pool_put(p, blk):
    return bool(_LIB.p5_pool_put(ctypes.byref(p), blk))


def pool_left(p):
    return _LIB.p5_pool_left(ctypes.byref(p))


def pool_reset(p):
    _LIB.p5_pool_reset(ctypes.byref(p))


def pool_destroy(p):
    _LIB.p5_pool_destroy(ctypes.byref(p))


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
