# -*- coding: utf-8 -*-
"""ctypes 绑定：基础字节/数组对照 API + 高性能环形队列整批 API。

封送约定（对应验收判据 C1「一百万个整批只过两次封送」）：

    q.push_many(src)   # 整段连续 int 只发起 1 次 ctypes 调用 -> p5_queue_push_batch
    dst = q.pop_many(n)# 整段结果只发起 1 次 ctypes 调用 -> p5_queue_pop_batch

一次完整的「整批进 + 整批出」= 2 次数据封送，与元素个数（1 万 ~ 1000 万）
无关。``p5_queue_init/len/room`` 这类标量控制调用不在批量数据路径上。

封送次数有两本独立账本，验收会同时核对：
  * Python 包装层：``Queue.marshal_crossings``（本实例 push_many/pop_many 次数）；
  * C 内核全局计数器：``perf5.marshal_calls()``（每次进入批量 C 函数 +1），
    用 ``perf5.reset_marshal_counters()`` 在探针前清零。
"""
import array
import ctypes
import os
import sys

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


# ---------------------------------------------------------------- 队列 ABI
class _P5Queue(ctypes.Structure):
    """与 include/perf5.h 的 p5_queue 布局一致：{ int *a; size_t head,tail,cap; }。"""
    _fields_ = [("a", ctypes.POINTER(_INT)),
                ("head", _SZ), ("tail", _SZ), ("cap", _SZ)]


_LIB.p5_queue_init.argtypes = [ctypes.POINTER(_P5Queue), ctypes.POINTER(_INT), _SZ]
_LIB.p5_queue_init.restype = None
_LIB.p5_queue_push.argtypes = [ctypes.POINTER(_P5Queue), _INT]
_LIB.p5_queue_push.restype = ctypes.c_int
_LIB.p5_queue_pop.argtypes = [ctypes.POINTER(_P5Queue), ctypes.POINTER(_INT)]
_LIB.p5_queue_pop.restype = ctypes.c_int
_LIB.p5_queue_len.argtypes = [ctypes.POINTER(_P5Queue)]
_LIB.p5_queue_len.restype = _SZ
_LIB.p5_queue_room.argtypes = [ctypes.POINTER(_P5Queue)]
_LIB.p5_queue_room.restype = _SZ
_LIB.p5_queue_push_batch.argtypes = [
    ctypes.POINTER(_P5Queue), ctypes.POINTER(_INT), _SZ]
_LIB.p5_queue_push_batch.restype = _SZ
_LIB.p5_queue_pop_batch.argtypes = [
    ctypes.POINTER(_P5Queue), ctypes.POINTER(_INT), _SZ]
_LIB.p5_queue_pop_batch.restype = _SZ

for _name, _restype in (
        ("p5_queue_reset_marshal_counters", None),
        ("p5_queue_marshal_in_calls", _SZ),
        ("p5_queue_marshal_out_calls", _SZ),
        ("p5_queue_marshal_calls", _SZ)):
    _fn = getattr(_LIB, _name)
    _fn.argtypes = []
    _fn.restype = _restype

INT_ITEMSIZE = ctypes.sizeof(_INT)


def reset_marshal_counters():
    """清零 C 内核侧的批量封送计数（进程全局）。"""
    _LIB.p5_queue_reset_marshal_counters()


def marshal_in_calls():
    return int(_LIB.p5_queue_marshal_in_calls())


def marshal_out_calls():
    return int(_LIB.p5_queue_marshal_out_calls())


def marshal_calls():
    """C 内核观测到的批量边界调用总数（push_batch + pop_batch 进入次数）。"""
    return int(_LIB.p5_queue_marshal_calls())


def as_int_array(values):
    """把输入变成一块连续的、与 C ``int`` 等宽的 ``array('i')``。

    已经是等宽 ``array('i')`` 时零拷贝直接复用；bytes-like 走一次 frombytes；
    range / 其它可迭代对象一次性打包。绝不逐元素跨 FFI。
    """
    if isinstance(values, array.array):
        if values.typecode == "i" and values.itemsize == INT_ITEMSIZE:
            return values
        return array.array("i", values)
    if isinstance(values, (bytes, bytearray, memoryview)):
        a = array.array("i")
        a.frombytes(bytes(values))
        return a
    return array.array("i", values)


class Queue:
    """定容 FIFO 环形队列（环缓冲由本对象持有的 ctypes 数组承载，C 层不 malloc）。

    典型用法::

        q = Queue(1_000_000)
        q.push_many(array.array('i', range(1_000_000)))  # 1 次批量封送
        out = q.pop_many(1_000_000)                      # 1 次批量封送，FIFO
        assert out == src

    ``push_many`` 返回实际入队数；容量放不下整批时返回 ``0`` 且队列不变
    （全有或全无，对应“推满之后返回失败”，不抛异常）。
    """

    def __init__(self, cap, name=None):
        cap = int(cap)
        if cap <= 0:
            raise ValueError("cap 必须 >= 1")
        self.name = name
        self.cap = cap
        # 整块连续 C int；大分配由 glibc mmap 给出，THP=always 时页为大页。
        self._buf = (_INT * cap)()
        self._q = _P5Queue()
        _LIB.p5_queue_init(ctypes.byref(self._q), self._buf, cap)
        self._calls_in = 0
        self._calls_out = 0

    def __len__(self):
        return int(_LIB.p5_queue_len(ctypes.byref(self._q)))

    def __bool__(self):
        return len(self) != 0

    @property
    def room(self):
        return int(_LIB.p5_queue_room(ctypes.byref(self._q)))

    @property
    def marshal_crossings(self):
        """本实例迄今的批量数据封送次数（一次 push_many + 一次 pop_many = 2）。"""
        return self._calls_in + self._calls_out

    @property
    def batch_push_calls(self):
        return self._calls_in

    @property
    def batch_pop_calls(self):
        return self._calls_out

    def extra_bytes(self):
        """容量环（恰为 ``cap * 4`` 字节的连续 int 存储）之外的固定额外字节。

        全部是 O(1)、与 cap 无关的对象开销：ctypes 数组描述符、
        ``p5_queue`` 结构体对象、Python 包装实例字典。C 队列函数本身
        不做任何堆分配（环缓冲由 ctypes 数组持有，即容量本身）。
        """
        return int(sys.getsizeof(self._buf)
                   + sys.getsizeof(self._q)
                   + sys.getsizeof(self.__dict__))

    # ---- 单条路径（小规模 / 与改造前逐元素热路径 A/B 对照） ----
    def push(self, v):
        return bool(_LIB.p5_queue_push(ctypes.byref(self._q), _INT(int(v))))

    def pop(self, default=None):
        out = _INT()
        if _LIB.p5_queue_pop(ctypes.byref(self._q), ctypes.byref(out)):
            return out.value
        if default is None:
            raise IndexError("pop from empty queue")
        return default

    # ---- 整批路径：每条只过一次 ctypes 边界 ----
    def push_many(self, values):
        """整段推入；返回入队个数（放不下返回 0，队内元素不变）。

        计时窗口包含本包装层的数组视图构造；底层只有一次
        ``p5_queue_push_batch`` 调用。
        """
        arr = as_int_array(values)
        n = len(arr)
        if n == 0:
            return 0
        view = (_INT * n).from_buffer(arr)   # 与 arr 共享同一块连续内存
        pushed = int(_LIB.p5_queue_push_batch(
            ctypes.byref(self._q), view, n))
        self._calls_in += 1
        return pushed

    def pop_many(self, m, out=None):
        """整段弹出至多 ``m`` 个，按 FIFO 返回 ``array('i')``；空队返回空数组。

        传入预分配的 ``out``（长度 >= m 的 ``array('i')``）可复用缓冲，
        避免计时复位轮里反复分配；此时直接写进 ``out`` 并在恰好取满时原样返回。
        """
        m = int(m)
        if m <= 0:
            return array.array("i")
        if out is not None:
            if not (isinstance(out, array.array) and out.typecode == "i"
                    and out.itemsize == INT_ITEMSIZE):
                raise TypeError("out 必须是 array('i')")
            if len(out) < m:
                raise ValueError("out 长度 %d < m=%d" % (len(out), m))
            dst = out
        else:
            dst = array.array("i", bytes(m * INT_ITEMSIZE))
        view = (_INT * m).from_buffer(dst)
        k = int(_LIB.p5_queue_pop_batch(ctypes.byref(self._q), view, m))
        self._calls_out += 1
        if out is not None:
            return dst if k == len(dst) else dst[:k]
        return dst[:k]

    def drain(self, out=None):
        """弹空整个队列（FIFO），整批一条 C 调用。"""
        return self.pop_many(len(self), out=out)

    def close(self):
        # ctypes 数组由 self._buf 持有，随实例回收；这里清空引用便于及早释放。
        self._q = None
        self._buf = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def queue_push_batch(values, cap=None):
    """便捷函数：建队列、整批推满，返回 Queue（调用方负责 close）。"""
    arr = as_int_array(values)
    q = Queue(len(arr) if cap is None else cap)
    q.push_many(arr)
    return q
