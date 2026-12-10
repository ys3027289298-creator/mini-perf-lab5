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

# 进入 C 的 FFI 次数（整批出队每批 +1；逐条路径按元素数增长）。
FFI_CALLS = 0

_LIB.p5_copy.argtypes = [_CP, _CP, _SZ]; _LIB.p5_copy.restype = None
_LIB.p5_fill.argtypes = [_CP, ctypes.c_int, _SZ]; _LIB.p5_fill.restype = None
_LIB.p5_move.argtypes = [_CP, _CP, _SZ]; _LIB.p5_move.restype = None
_LIB.p5_compare.argtypes = [_CP, _CP, _SZ]; _LIB.p5_compare.restype = ctypes.c_int
_LIB.p5_scan.argtypes = [_CP, _SZ, ctypes.c_int]; _LIB.p5_scan.restype = ctypes.c_long
_LIB.p5_bits_count.argtypes = [_CP, _SZ]; _LIB.p5_bits_count.restype = _SZ

# 队列：结构体与 C 端 p5_deque 布局一致 { int *buf; size_t cap; size_t head; size_t len; }
class Deque(ctypes.Structure):
    _fields_ = [("buf", _INT_P), ("cap", _SZ), ("head", _SZ), ("len", _SZ)]


_LIB.p5_deque_init.argtypes = [ctypes.POINTER(Deque), _INT_P, _SZ]; _LIB.p5_deque_init.restype = None
_LIB.p5_deque_len.argtypes = [ctypes.POINTER(Deque)]; _LIB.p5_deque_len.restype = _SZ
_LIB.p5_deque_push.argtypes = [ctypes.POINTER(Deque), _INT]; _LIB.p5_deque_push.restype = ctypes.c_int
_LIB.p5_deque_pop.argtypes = [ctypes.POINTER(Deque), _INT_P]; _LIB.p5_deque_pop.restype = ctypes.c_int
_LIB.p5_deque_push_batch.argtypes = [ctypes.POINTER(Deque), _INT_P, _SZ]; _LIB.p5_deque_push_batch.restype = _SZ
_LIB.p5_deque_pop_batch.argtypes = [ctypes.POINTER(Deque), _INT_P, _SZ]; _LIB.p5_deque_pop_batch.restype = _SZ
_LIB.p5_deque_pop_each.argtypes = [ctypes.POINTER(Deque), _SZ]; _LIB.p5_deque_pop_each.restype = _SZ
_LIB.p5_deque_pop_all.argtypes = [ctypes.POINTER(Deque), _INT_P, _SZ]; _LIB.p5_deque_pop_all.restype = _SZ
_LIB.p5_deque_fill_iota.argtypes = [ctypes.POINTER(Deque), _SZ]; _LIB.p5_deque_fill_iota.restype = _SZ
_LIB.p5_iota_ok.argtypes = [_INT_P, _SZ, ctypes.c_int]; _LIB.p5_iota_ok.restype = ctypes.c_int

# 服务路径固定输出窗口（8 KiB），与 C 侧 P5_DEQUE_WINDOW 一致。
DEQUE_WINDOW = 2048


def reset_call_counter():
    """清零 FFI 调用计数，返回清零前的值。"""
    global FFI_CALLS
    old = FFI_CALLS
    FFI_CALLS = 0
    return old


def alloc_ints(n, values=None):
    """分配一块 n 个 int 的原生数组；values 给定时一并写入。"""
    if values is None:
        return (_INT * n)()
    arr = (_INT * len(values))(*values)
    return arr


class DequeArray:
    """定容 FIFO 队列。

    整批路径：push_batch / pop_batch 每次只过一次 FFI；逐条路径
    push / pop 每次一次 FFI，保留下来只做 A/B 对照。弹空返回 0/空列表。
    """

    def __init__(self, cap):
        self.cap = cap
        self._buf = (_INT * cap)()
        self._d = Deque()
        _LIB.p5_deque_init(ctypes.byref(self._d), self._buf, cap)

    def __len__(self):
        return self._d.len

    def __bool__(self):
        return self._d.len != 0

    def push(self, v):
        global FFI_CALLS
        FFI_CALLS += 1
        if _LIB.p5_deque_push(ctypes.byref(self._d), ctypes.c_int(v)) != 1:
            raise OverflowError("deque full")
        return True

    def pop(self):
        global FFI_CALLS
        FFI_CALLS += 1
        out = ctypes.c_int()
        if _LIB.p5_deque_pop(ctypes.byref(self._d), ctypes.byref(out)) != 1:
            return None
        return out.value

    def push_batch(self, values):
        """整批入队，返回实际入队数（容量不足只放能放下的部分）。"""
        global FFI_CALLS
        arr = alloc_ints(0, values)
        n = len(values)
        if n == 0:
            return 0
        FFI_CALLS += 1
        return _LIB.p5_deque_push_batch(ctypes.byref(self._d), arr, _SZ(n))

    def pop_batch(self, m=None):
        """整批出队至多 m 个，按 FIFO 顺序返回列表；空队列返回 []。"""
        global FFI_CALLS
        if m is None:
            m = self._d.len
        m = min(m, self._d.len)
        if m == 0:
            return []
        out = (_INT * m)()
        FFI_CALLS += 1
        k = _LIB.p5_deque_pop_batch(ctypes.byref(self._d), out, _SZ(m))
        return out[:k]

    def fill_iota(self, n):
        """把 0..n-1 直接写进队列（验收/基准用来省构造封送开销）。"""
        return _LIB.p5_deque_fill_iota(ctypes.byref(self._d), _SZ(n))

    def pop_chunks(self, chunk):
        """按固定块依次弹出，生成器逐块产出；最后一块可能不足 chunk。"""
        while self._d.len:
            yield self.pop_batch(chunk)

    def pop_each(self, m=None):
        """逐条弹出 m 个（C 内循环，不进 Python），返回实际弹出数。仅对照用。"""
        global FFI_CALLS
        if m is None:
            m = self._d.len
        FFI_CALLS += 1
        return _LIB.p5_deque_pop_each(ctypes.byref(self._d), _SZ(m))

    def pop_all(self, chunk=DEQUE_WINDOW):
        """一次 FFI 弹空：C 内按 chunk 个一块循环，返回弹出总数。

        调用方只提供 chunk 大小的输出窗口，额外内存恒定，不随容量增长。
        """
        global FFI_CALLS
        out = alloc_ints(chunk)
        FFI_CALLS += 1
        return _LIB.p5_deque_pop_all(ctypes.byref(self._d), out, _SZ(chunk))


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
