# -*- coding: utf-8 -*-
"""ctypes 绑定（perf lab 5 · 任务栈 S 系列）。

内存原语（copy/fill/move）沿用基线；栈部分提供：

* ``TaskStack(cap)``            —— 定容任务栈，``push_many`` 整批压入
* ``TaskStack.push_many(arr)``  —— 一段连续 int 只过一次 ctypes 边界
* ``TaskStack.pop_many(m)``     —— 一次批量弹出，按 LIFO 返回 list
* ``TaskStack.pop_all()``       —— 整栈一次封送弹空（内部只调一次 pop_many）
* ``TaskStack.drain_checked()`` —— 服务端分块弹空（32 KiB 窗口），逐块校验

封送约定（题面“一百万个整批只过两次封送”）：

    st.push_many(src)   # 第 1 次数据封送：整段 int 指针进 C（p5_stack_push_batch）
    st.pop_all()        # 第 2 次数据封送：整段结果出 C（p5_stack_pop_batch）

一次完整的“整批进 + 整批出”= 2 次数据封送，与元素个数（8 万 ~ 1000 万）
无关。``p5_stack_init`` / 读 ``_s.n`` 这类标量控制不在批量数据路径上。

封送次数有两本独立账本，验收同时核对：
  * Python 包装层：``TaskStack.crossings``（本实例 push_many/pop_many 次数）；
  * C 内核全局计数器：``perf5.marshal_calls()``（每次进入批量 C 函数 +1），
    用 ``perf5.reset_marshal_counters()`` 在探针前清零。

返回值约定：批量方法返回实际处理个数；满栈 / 空栈返回 0（失败信号，
不抛异常），与 C 层 ``p5_stack_push_batch`` / ``p5_stack_pop_batch`` 一致。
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
_INT_P = ctypes.POINTER(ctypes.c_int)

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


# ================= 任务栈 p5_stack =================

# 与 include/perf5.h 中的 p5_stack 布局一致：{ int *a; size_t n; size_t cap; }
class P5Stack(ctypes.Structure):
    _fields_ = [("a", _INT_P), ("n", _SZ), ("cap", _SZ)]


_LIB.p5_stack_init.argtypes = [ctypes.POINTER(P5Stack), _INT_P, _SZ]
_LIB.p5_stack_init.restype = None
_LIB.p5_stack_push.argtypes = [ctypes.POINTER(P5Stack), _INT]
_LIB.p5_stack_push.restype = ctypes.c_int
_LIB.p5_stack_pop.argtypes = [ctypes.POINTER(P5Stack), _INT_P]
_LIB.p5_stack_pop.restype = ctypes.c_int

_LIB.p5_stack_push_batch.argtypes = [ctypes.POINTER(P5Stack), _INT_P, _SZ]
_LIB.p5_stack_push_batch.restype = _SZ
_LIB.p5_stack_pop_batch.argtypes = [ctypes.POINTER(P5Stack), _INT_P, _SZ]
_LIB.p5_stack_pop_batch.restype = _SZ
_LIB.p5_stack_drain.argtypes = [ctypes.POINTER(P5Stack), _INT_P, _SZ]
_LIB.p5_stack_drain.restype = _SZ
_LIB.p5_stack_push_each.argtypes = [ctypes.POINTER(P5Stack), _INT_P, _SZ]
_LIB.p5_stack_push_each.restype = _SZ
_LIB.p5_stack_pop_each.argtypes = [ctypes.POINTER(P5Stack), _SZ]
_LIB.p5_stack_pop_each.restype = _SZ
_LIB.p5_stack_copy_backend.argtypes = []
_LIB.p5_stack_copy_backend.restype = ctypes.c_char_p

for _name, _restype in (
        ("p5_stack_reset_marshal_counters", None),
        ("p5_stack_marshal_in_calls", _SZ),
        ("p5_stack_marshal_out_calls", _SZ),
        ("p5_stack_marshal_calls", _SZ)):
    _fn = getattr(_LIB, _name)
    _fn.argtypes = []
    _fn.restype = _restype

COPY_BACKEND = _LIB.p5_stack_copy_backend().decode("utf-8")
STACK_WINDOW = 8192                       # 与 include/p5stack.h 的 P5_STACK_WINDOW 一致
INT_ITEMSIZE = ctypes.sizeof(_INT)


def reset_marshal_counters():
    """清零 C 内核侧的批量封送计数（进程全局）。"""
    _LIB.p5_stack_reset_marshal_counters()


def marshal_in_calls():
    return int(_LIB.p5_stack_marshal_in_calls())


def marshal_out_calls():
    return int(_LIB.p5_stack_marshal_out_calls())


def marshal_calls():
    """C 内核观测到的批量边界调用总数（push_batch + pop_batch 进入次数）。"""
    return int(_LIB.p5_stack_marshal_calls())


def as_int_array(values):
    """把输入归一为连续 4 字节 int 缓冲；已是等宽 array('i') 则原样复用（零拷贝）。"""
    if isinstance(values, array.array):
        if values.typecode == "i" and values.itemsize == INT_ITEMSIZE:
            return values
        return array.array("i", values)
    if isinstance(values, (bytes, bytearray, memoryview)) and len(values) % INT_ITEMSIZE == 0:
        a = array.array("i")
        a.frombytes(bytes(values))
        return a
    return array.array("i", values)


def int_view(buf):
    """给 array('i') 建零拷贝的 ctypes int 视图（不复制缓冲）。"""
    a = as_int_array(buf)
    if len(a) == 0:
        return (ctypes.c_int * 0)(), a
    view = (ctypes.c_int * len(a)).from_buffer(a)
    return view, a


class TaskStack:
    """定容服务端任务栈：整批压入 / 整批弹出，一次 ctypes 调用。

    栈存储是本对象持有的整块 ``ctypes.c_int`` 数组（即容量本身），
    C 层热路径不做任何堆分配。典型用法::

        st = TaskStack(1_000_000)
        st.push_many(array.array('i', range(1_000_000)))  # 单次封送进 C
        out = st.pop_all()                                 # 单次封送出 C，LIFO
        assert out == list(range(999_999, -1, -1))
    """

    def __init__(self, cap, name=None):
        cap = int(cap)
        if cap <= 0:
            raise ValueError("cap 必须 >= 1")
        self.cap = cap
        self.name = name
        # 整块连续 C int，多留 8 个 int 用于把栈首对齐到 32 字节
        # （AVX2 非临时 256 位存储要求目标 32B 对齐；不对齐时 C 层自动回退 memcpy）。
        self._buf = (_INT * (cap + 8))()
        _addr = ctypes.addressof(self._buf)
        _off = (32 - (_addr & 31)) & 31
        self._aligned = ctypes.cast(_addr + _off, _INT_P)
        self._s = P5Stack()
        _LIB.p5_stack_init(ctypes.byref(self._s), self._aligned, cap)
        # 跨边界批量调用的次数（一次批量进 / 一次批量出各记一次）
        self.bulk_in_calls = 0
        self.bulk_out_calls = 0

    def __len__(self):
        return int(self._s.n)

    def __bool__(self):
        return self._s.n != 0

    @property
    def depth(self):
        """当前栈深（C 结构体里的 n，读字段不过封送）。"""
        return int(self._s.n)

    @property
    def full(self):
        return self._s.n >= self.cap

    @property
    def room(self):
        return self.cap - int(self._s.n)

    @property
    def crossings(self):
        """本实例迄今的批量数据封送次数（一次 push_many + 一次 pop_many = 2）。"""
        return self.bulk_in_calls + self.bulk_out_calls

    def extra_bytes(self):
        """容量 int 数组（恰为 cap*4 字节，即容量本身）之外的固定额外字节。

        全部是 O(1)、与 cap 无关的对象开销：ctypes 数组描述符、
        ``p5_stack`` 结构体、Python 包装实例字典。C 栈函数热路径零 malloc。
        服务端分块输出窗口（32 KiB）由调用方/服务层持有，另计在 S6 口径里。
        """
        return int(sys.getsizeof(self._buf)
                   + sys.getsizeof(self._s)
                   + sys.getsizeof(self.__dict__))

    # ---- 整批压入：方法体内对 C 批量 ABI 恰好 1 次调用（AST 验收） ----
    def push_many(self, values):
        """把一段连续 int 一次压到栈顶，返回实际压入个数。

        满栈返回 0（失败）；空间不足时返回实际压入数（部分成功，底层
        C 语义）。服务端任务路径在调用前按 room 做整批全有/全无判断。
        """
        arr = as_int_array(values)
        n = len(arr)
        if n == 0:
            return 0
        view, _keep = int_view(arr)
        k = _LIB.p5_stack_push_batch(ctypes.byref(self._s), view, _SZ(n))
        self.bulk_in_calls += 1
        return int(k)

    # ---- 整批弹出（至多 m 个，LIFO 顺序）：恰好 1 次 C 批量 ABI ----
    def pop_many(self, m):
        """整批弹出至多 ``m`` 个，按 LIFO（out[0] 为最后压入者）返回 list；
        空栈 / m<=0 返回 ``[]``（失败信号为零，不抛异常）。"""
        n = int(m)
        if n <= 0 or self._s.n == 0:
            return []
        out = (_INT * n)()
        k = _LIB.p5_stack_pop_batch(ctypes.byref(self._s), out, _SZ(n))
        self.bulk_out_calls += 1
        return out[:k]

    def pop_all(self):
        """一次弹空整栈，按 LIFO 返回 list（内部只调用一次 pop_many）。"""
        n = int(self._s.n)
        if n == 0:
            return []
        return self.pop_many(n)

    def drain_checked(self, window=STACK_WINDOW):
        """服务端分块弹空路径：按固定窗口逐块 pop_many，返回
        ``(values_lifo, checksum, chunks)``。窗口默认 8192 int = 32 KiB，
        与栈容量无关；每块仍是一次封送。"""
        vals = []
        checksum = 0
        chunks = 0
        w = int(window)
        if w <= 0:
            w = STACK_WINDOW
        while True:
            chunk = self.pop_many(w)
            if not chunk:
                break
            vals.extend(chunk)
            checksum += sum(chunk)
            chunks += 1
        return vals, checksum, chunks

    # ---- 逐条对照路径（小规模 / A-B 基线，服务热路径不要用） ----
    def push_each(self, values):
        arr = as_int_array(values)
        view, _keep = int_view(arr)
        return int(_LIB.p5_stack_push_each(ctypes.byref(self._s), view, _SZ(len(arr))))

    def pop_each(self, m):
        return int(_LIB.p5_stack_pop_each(ctypes.byref(self._s), _SZ(int(m))))

    def push(self, v):
        """单条压入（旧路径）；满栈抛 OverflowError，与旧绑定习惯一致。"""
        if _LIB.p5_stack_push(ctypes.byref(self._s), _INT(int(v))) != 1:
            raise OverflowError("stack full")

    def pop(self):
        """单条弹出（旧路径）；空栈抛 IndexError。"""
        out = _INT()
        if _LIB.p5_stack_pop(ctypes.byref(self._s), ctypes.byref(out)) != 1:
            raise IndexError("pop from empty stack")
        return out.value

    def peek(self):
        out = _INT()
        if _LIB.p5_stack_peek(ctypes.byref(self._s), ctypes.byref(out)) != 1:
            raise IndexError("peek from empty stack")
        return out.value

    def clear(self):
        """逻辑清空（O(1)，只复位 n；旧内容随缓冲复用被覆盖）。"""
        self._s.n = 0

    def close(self):
        self._s = None
        self._aligned = None
        self._buf = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def push_batch(values, cap=None, name=None):
    """便捷入口：建栈 + 整批压入，返回 (TaskStack, 实际压入数)。"""
    arr = as_int_array(values)
    st = TaskStack(len(arr) if cap is None else cap, name=name)
    k = st.push_many(arr)
    return st, k
