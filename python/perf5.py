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
_INT = ctypes.c_int
_INT_P = ctypes.POINTER(ctypes.c_int)

_LIB.p5_copy.argtypes = [_CP, _CP, _SZ]; _LIB.p5_copy.restype = None
_LIB.p5_fill.argtypes = [_CP, ctypes.c_int, _SZ]; _LIB.p5_fill.restype = None
_LIB.p5_move.argtypes = [_CP, _CP, _SZ]; _LIB.p5_move.restype = None
_LIB.p5_compare.argtypes = [_CP, _CP, _SZ]; _LIB.p5_compare.restype = ctypes.c_int
_LIB.p5_scan.argtypes = [_CP, _SZ, ctypes.c_int]; _LIB.p5_scan.restype = ctypes.c_long
_LIB.p5_bits_count.argtypes = [_CP, _SZ]; _LIB.p5_bits_count.restype = _SZ

# 栈：结构体与 C 端 p5_stack 内存布局一致 { int *a; size_t n; size_t cap; }
class Stack(ctypes.Structure):
    _fields_ = [("a", _INT_P), ("n", _SZ), ("cap", _SZ)]


_LIB.p5_stack_init.argtypes = [ctypes.POINTER(Stack), _INT_P, _SZ]; _LIB.p5_stack_init.restype = None
_LIB.p5_stack_push.argtypes = [ctypes.POINTER(Stack), _INT]; _LIB.p5_stack_push.restype = ctypes.c_int
_LIB.p5_stack_pop.argtypes = [ctypes.POINTER(Stack), _INT_P]; _LIB.p5_stack_pop.restype = ctypes.c_int
_LIB.p5_stack_drain.argtypes = [ctypes.POINTER(Stack), _INT_P, _SZ]; _LIB.p5_stack_drain.restype = _SZ


class TaskStack:
    """定容任务栈。pop_all() 走批量 drain，单次封送弹全部元素。"""

    def __init__(self, cap):
        self._buf = (ctypes.c_int * cap)()
        self._s = Stack()
        _LIB.p5_stack_init(ctypes.byref(self._s), self._buf, cap)
        self.cap = cap

    def __len__(self):
        return self._s.n

    def push(self, v):
        if _LIB.p5_stack_push(ctypes.byref(self._s), ctypes.c_int(v)) != 1:
            raise OverflowError("stack full")

    def pop(self):
        out = ctypes.c_int()
        if _LIB.p5_stack_pop(ctypes.byref(self._s), ctypes.byref(out)) != 1:
            raise IndexError("pop from empty stack")
        return out.value

    def drain(self, m=None):
        """批量弹出至多 m 个，前向返回；按 reversed(...) 消费即 LIFO。"""
        m = self.cap if m is None else m
        out = (ctypes.c_int * min(m, self.cap))()
        k = _LIB.p5_stack_drain(ctypes.byref(self._s), out, _SZ(m))
        return out[:k]

    def pop_all(self):
        """一次性弹空并按 LIFO（与逐个 pop 相同）顺序返回。"""
        return list(reversed(self.drain()))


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
