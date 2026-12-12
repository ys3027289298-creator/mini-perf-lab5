# -*- coding: utf-8 -*-
"""ctypes 绑定。"""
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


# ================= 动态数组：按下标取值 =================
#
# 对应 C 侧 p5_vec_get / p5_vec_get_many。Vec 与 include/perf5.h 的
# p5_vec 布局一致；get(i) 返回第 i 个位置的值（错误实现返回的是上一个
# 位置，见 src/perf5.c 的注释），越界抛 IndexError，与 list 语义一致。

class P5Vec(ctypes.Structure):
    _fields_ = [("data", ctypes.POINTER(ctypes.c_int)),
                ("len", _SZ),
                ("cap", _SZ)]


_LIB.p5_vec_init.argtypes = [ctypes.POINTER(P5Vec), _SZ]
_LIB.p5_vec_init.restype = None
_LIB.p5_vec_push.argtypes = [ctypes.POINTER(P5Vec), ctypes.c_int]
_LIB.p5_vec_push.restype = ctypes.c_int
_LIB.p5_vec_get.argtypes = [ctypes.POINTER(P5Vec), _SZ, ctypes.POINTER(ctypes.c_int)]
_LIB.p5_vec_get.restype = ctypes.c_int
_LIB.p5_vec_get_many.argtypes = [ctypes.POINTER(P5Vec),
                                 ctypes.POINTER(_SZ), _SZ,
                                 ctypes.POINTER(ctypes.c_int)]
_LIB.p5_vec_get_many.restype = _SZ
_LIB.p5_vec_get_bench.argtypes = [ctypes.POINTER(P5Vec), ctypes.c_int,
                                  ctypes.POINTER(ctypes.c_uint64)]
_LIB.p5_vec_get_bench.restype = ctypes.c_double
_LIB.p5_vec_reserve.argtypes = [ctypes.POINTER(P5Vec), _SZ]
_LIB.p5_vec_reserve.restype = _SZ
_LIB.p5_vec_free.argtypes = [ctypes.POINTER(P5Vec)]
_LIB.p5_vec_free.restype = None


class Vec:
    """动态数组的薄封装：``v = Vec([1, 2, 3])``，``v[2] == 3``。

    取值语义与题面五条判据一致：``v[i]`` 是第 i 个位置本身的值，
    ``v[0]`` 是第一个，``v[len-1]`` 是最后一个，连续两次 ``v[i]``
    相同；越界抛 ``IndexError``。
    """

    def __init__(self, values=(), cap=0):
        self._v = P5Vec()
        _LIB.p5_vec_init(ctypes.byref(self._v), cap)
        self._closed = False
        for x in values:
            self.push(x)

    @classmethod
    def filled(cls, n, values=None):
        """一次建成长度 n 的数组（容量事先备足，绕开逐条 push 的扩容），
        内容默认是 0..n-1。十万/一千万档位用它准备数据。"""
        v = cls(cap=n) if n else cls()
        if not n:
            return v
        src = (array.array("i", range(n)) if values is None
               else array.array("i", values))
        if len(src) != n:
            v.close()
            raise ValueError("values 长度 %d != n %d" % (len(src), n))
        buf = (ctypes.c_int * n).from_buffer(src)   # 与 src 共享内存，零拷贝
        ctypes.memmove(v._v.data, buf, n * ctypes.sizeof(ctypes.c_int))
        v._v.len = n
        return v

    @property
    def len(self):
        return self._v.len

    def __len__(self):
        return self._v.len

    def push(self, x):
        if not _LIB.p5_vec_push(ctypes.byref(self._v), int(x)):
            raise MemoryError("p5_vec_push 失败")
        return self

    def get(self, i):
        if not isinstance(i, int):
            raise TypeError("下标必须是 int")
        if i < 0:
            i += self._v.len          # 与 list 一致的负下标语义
        if i < 0 or i >= self._v.len:
            raise IndexError(i)
        x = ctypes.c_int()
        if not _LIB.p5_vec_get(ctypes.byref(self._v), i, ctypes.byref(x)):
            raise IndexError(i)
        return x.value

    def __getitem__(self, i):
        return self.get(i)

    def get_many(self, indices):
        """整批取值：一次 ctypes 调用取一批下标，返回 list[int]。
        任一越界抛 IndexError（C 侧会整批拒绝，不写部分结果）。"""
        idx = list(indices)
        m = len(idx)
        if m == 0:
            return []
        for k, i in enumerate(idx):
            if not isinstance(i, int):
                raise TypeError("第 %d 个下标不是 int" % k)
            if i < 0:
                i += self._v.len
                idx[k] = i
            if i < 0 or i >= self._v.len:
                raise IndexError((k, indices[k]))
        arr = (_SZ * m)(*idx)
        out = (ctypes.c_int * m)()
        got = _LIB.p5_vec_get_many(ctypes.byref(self._v), arr, m, out)
        if got != m:
            raise IndexError("p5_vec_get_many 拒绝第 %d 个下标" % got)
        return list(out)

    def bench_ns_per_get(self, rounds=19):
        """C 热路径单次取值耗时（ns，best-of-rounds）。不含 ctypes 边界。"""
        cs = ctypes.c_uint64(0)
        return _LIB.p5_vec_get_bench(ctypes.byref(self._v), rounds, ctypes.byref(cs))

    def to_list(self):
        return [self._v.data[i] for i in range(self._v.len)]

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

