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
_INT_P = ctypes.POINTER(ctypes.c_int)

_LIB.p5_copy.argtypes = [_CP, _CP, _SZ]; _LIB.p5_copy.restype = None
_LIB.p5_fill.argtypes = [_CP, ctypes.c_int, _SZ]; _LIB.p5_fill.restype = None
_LIB.p5_move.argtypes = [_CP, _CP, _SZ]; _LIB.p5_move.restype = None
_LIB.p5_compare.argtypes = [_CP, _CP, _SZ]; _LIB.p5_compare.restype = ctypes.c_int
_LIB.p5_scan.argtypes = [_CP, _SZ, ctypes.c_int]; _LIB.p5_scan.restype = ctypes.c_long
_LIB.p5_bits_count.argtypes = [_CP, _SZ]; _LIB.p5_bits_count.restype = _SZ


class Ring(ctypes.Structure):
    _fields_ = [("buf", _INT_P), ("cap", _SZ), ("head", _SZ),
                ("tail", _SZ), ("used", _SZ)]


_LIB.p5_ring_init.argtypes = [ctypes.POINTER(Ring), _INT_P, _SZ]
_LIB.p5_ring_init.restype = None
_LIB.p5_ring_push.argtypes = [ctypes.POINTER(Ring), ctypes.c_int]
_LIB.p5_ring_push.restype = ctypes.c_int
_LIB.p5_ring_pop.argtypes = [ctypes.POINTER(Ring), _INT_P]
_LIB.p5_ring_pop.restype = ctypes.c_int
_LIB.p5_ring_len.argtypes = [ctypes.POINTER(Ring)]
_LIB.p5_ring_len.restype = _SZ
_LIB.p5_ring_peek.argtypes = [ctypes.POINTER(Ring), _SZ, _INT_P]
_LIB.p5_ring_peek.restype = _SZ
_LIB.p5_ring_clear.argtypes = [ctypes.POINTER(Ring)]
_LIB.p5_ring_clear.restype = _SZ


class RingBuffer(object):
    """容量 cap 的覆盖式环。逐条 push/pop 走单次 FFI，用于判据复验。"""

    def __init__(self, cap):
        self.cap = int(cap)
        self._buf = (ctypes.c_int * max(self.cap, 1))()
        self.r = Ring()
        _LIB.p5_ring_init(ctypes.byref(self.r), self._buf, self.cap)
        self._v = ctypes.c_int(0)

    @property
    def len(self):
        return int(_LIB.p5_ring_len(ctypes.byref(self.r)))

    def push(self, v):
        return int(_LIB.p5_ring_push(ctypes.byref(self.r), int(v)))

    def pop(self):
        """成功返回整数，空环返回 None。"""
        if not _LIB.p5_ring_pop(ctypes.byref(self.r), ctypes.byref(self._v)):
            return None
        return int(self._v.value)

    def peek(self, back=0):
        if not _LIB.p5_ring_peek(ctypes.byref(self.r), back, ctypes.byref(self._v)):
            return None
        return int(self._v.value)

    def clear(self):
        return int(_LIB.p5_ring_clear(ctypes.byref(self.r)))

    def snapshot(self):
        """只读窗口，从最旧到最新。"""
        n = self.len
        back0 = n - 1 if n else 0
        out = []
        for i in range(n):
            out.append(self.peek(back0 - i))
        return out


def ring(cap):
    return RingBuffer(cap)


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
