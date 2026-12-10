# -*- coding: utf-8 -*-
"""ctypes 绑定。

内存原语（copy/fill/move）沿用基线；动态数组部分提供：

* ``VecArray.push(x)``            —— 逐条推（走 C 的几何扩容，O(log N) 次扩容）
* ``VecArray.push_many(values)``  —— 整批推：一段连续 int 只过一次 ctypes 边界
* ``VecArray.copy_into(dst)`` / ``to_array()`` —— 整批读出：第二次批量封送

十万个元素的完整批次只发生两次批量封送（一次进、一次出），
不存在逐条 Python->C 的调用。
"""
import array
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


# ================= 动态数组 p5_vec =================

class P5Vec(ctypes.Structure):
    """与 include/perf5.h 中的 p5_vec 布局一致（grows 在末尾）。"""
    _fields_ = [
        ("data", ctypes.POINTER(ctypes.c_int)),
        ("len", _SZ),
        ("cap", _SZ),
        ("grows", _SZ),
    ]


_LIB.p5_vec_init.argtypes = [ctypes.POINTER(P5Vec), _SZ]
_LIB.p5_vec_init.restype = None
_LIB.p5_vec_push.argtypes = [ctypes.POINTER(P5Vec), ctypes.c_int]
_LIB.p5_vec_push.restype = ctypes.c_int
_LIB.p5_vec_push_slow.argtypes = [ctypes.POINTER(P5Vec), ctypes.c_int]
_LIB.p5_vec_push_slow.restype = ctypes.c_int
_LIB.p5_vec_push_batch.argtypes = [
    ctypes.POINTER(P5Vec), ctypes.POINTER(ctypes.c_int), _SZ]
_LIB.p5_vec_push_batch.restype = _SZ
_LIB.p5_vec_copy_out.argtypes = [
    ctypes.POINTER(P5Vec), ctypes.POINTER(ctypes.c_int), _SZ]
_LIB.p5_vec_copy_out.restype = _SZ
_LIB.p5_vec_get.argtypes = [
    ctypes.POINTER(P5Vec), _SZ, ctypes.POINTER(ctypes.c_int)]
_LIB.p5_vec_get.restype = ctypes.c_int
_LIB.p5_vec_reserve.argtypes = [ctypes.POINTER(P5Vec), _SZ]
_LIB.p5_vec_reserve.restype = _SZ
_LIB.p5_vec_free.argtypes = [ctypes.POINTER(P5Vec)]
_LIB.p5_vec_free.restype = None
_LIB.p5_vec_grows.argtypes = [ctypes.POINTER(P5Vec)]
_LIB.p5_vec_grows.restype = _SZ
_LIB.p5_vec_heap_bytes.argtypes = [ctypes.POINTER(P5Vec)]
_LIB.p5_vec_heap_bytes.restype = _SZ

_INT_SIZE = ctypes.sizeof(ctypes.c_int)


def as_int_array(values):
    """把输入打包成连续的 array('i')；已经是 4 字节 int 数组时零拷贝复用。"""
    if isinstance(values, array.array):
        if values.typecode == "i" and values.itemsize == _INT_SIZE:
            return values
        return array.array("i", values)
    if isinstance(values, ctypes.Array) and values._type_ is ctypes.c_int:
        # ctypes int 数组：包一层 array 视图不可行，直接按字节拷出
        return array.array("i", bytes(values))
    return array.array("i", values)


class VecArray:
    """ctypes 绑定的几何扩容动态数组。

    用法::

        v = VecArray()                 # cap=0，首次推入才分配
        v.push_many(range(100_000))    # 整批一次封送
        out = v.to_array()             # 整批一次封送读回
        assert out == array('i', range(100_000))
        print(v.grows, v.cap)          # 扩容次数 / 容量
        v.close()
    """

    def __init__(self, cap=0):
        self._v = P5Vec()
        _LIB.p5_vec_init(ctypes.byref(self._v), cap)
        self._closed = False
        # 批量数据跨过 ctypes 边界的次数（整批进 + 整批出）
        self.bulk_in_calls = 0
        self.bulk_out_calls = 0

    # ---- 基本属性（直接读镜像结构体，无额外封送） ----
    @property
    def len(self):
        return self._v.len

    @property
    def cap(self):
        return self._v.cap

    @property
    def grows(self):
        return self._v.grows

    @property
    def heap_bytes(self):
        return _LIB.p5_vec_heap_bytes(ctypes.byref(self._v))

    @property
    def marshal_crossings(self):
        """本实例迄今的整批封送次数（一次 push_many + 一次 copy_out/to_array = 2）。"""
        return self.bulk_in_calls + self.bulk_out_calls

    # ---- 逐条路径（对照/小规模用） ----
    def push(self, x):
        ok = _LIB.p5_vec_push(ctypes.byref(self._v), int(x))
        if not ok:
            raise MemoryError("p5_vec_push 失败（扩容分配失败）")
        return True

    def push_slow(self, x):
        """旧的逐格扩容慢路径，仅用于基准对照。"""
        ok = _LIB.p5_vec_push_slow(ctypes.byref(self._v), int(x))
        if not ok:
            raise MemoryError("p5_vec_push_slow 失败")
        return True

    def get(self, i):
        x = ctypes.c_int()
        if not _LIB.p5_vec_get(ctypes.byref(self._v), i, ctypes.byref(x)):
            raise IndexError(i)
        return x.value

    def reserve(self, cap):
        return _LIB.p5_vec_reserve(ctypes.byref(self._v), cap)

    # ---- 整批路径：十万元素只过两次封送 ----
    def push_many(self, values):
        """把整段 values 一次性推入；返回推入元素数。只产生一次 C 调用。"""
        arr = as_int_array(values)
        n = len(arr)
        if n == 0:
            return 0
        view = (ctypes.c_int * n).from_buffer(arr)  # 与 arr 共享内存，零拷贝
        pushed = _LIB.p5_vec_push_batch(ctypes.byref(self._v), view, n)
        if pushed != n:
            raise MemoryError("p5_vec_push_batch 只推入 %s/%s" % (pushed, n))
        self.bulk_in_calls += 1
        self._source_arr = arr  # 保持缓冲区存活到调用结束（调用已同步完成，留引用更稳）
        return n

    def copy_into(self, dst):
        """把全部元素整批拷进调用方提供的 array('i')（长度需 >= len）。

        只产生一次 C 调用；返回实际拷贝个数。
        """
        n = self._v.len
        if n == 0:
            return 0
        if not isinstance(dst, array.array) or dst.typecode != "i" or dst.itemsize != _INT_SIZE:
            raise TypeError("dst 必须是 array('i')")
        if len(dst) < n:
            raise ValueError("dst 长度 %d < vec len %d" % (len(dst), n))
        view = (ctypes.c_int * n).from_buffer(dst)  # 只映射前 n 个
        m = _LIB.p5_vec_copy_out(ctypes.byref(self._v), view, n)
        self.bulk_out_calls += 1
        return m

    def to_array(self):
        """整批读出为一个新的 array('i')（第二次批量封送）。"""
        n = self._v.len
        dst = array.array("i", [0]) * n
        self.copy_into(dst)
        return dst

    def close(self):
        if not self._closed:
            _LIB.p5_vec_free(ctypes.byref(self._v))
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


def push_batch(values, cap=0):
    """便捷函数：建数组、整批推入，返回 VecArray（调用方负责 close）。"""
    v = VecArray(cap=cap)
    v.push_many(values)
    return v
