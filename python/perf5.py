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


# ================= p5idx：有序键索引（排序数组 + 二分） =================

_I64 = ctypes.c_int64
_U64 = ctypes.c_uint64

_LIB.p5_keys_sort.argtypes = [_CP, _SZ]
_LIB.p5_keys_sort.restype = None
_LIB.p5_kv_sort.argtypes = [_CP, _CP, _SZ]
_LIB.p5_kv_sort.restype = None
_LIB.p5_sorted_lb.argtypes = [_CP, _SZ, _I64]
_LIB.p5_sorted_lb.restype = _SZ
_LIB.p5_sorted_has.argtypes = [_CP, _SZ, _I64]
_LIB.p5_sorted_has.restype = ctypes.c_int
_LIB.p5_sorted_get.argtypes = [_CP, _CP, _SZ, _I64, ctypes.POINTER(_I64)]
_LIB.p5_sorted_get.restype = ctypes.c_int
_LIB.p5_sidx_bench_has.argtypes = [_CP, _SZ, _CP, _SZ, ctypes.c_int,
                                    ctypes.POINTER(_U64)]
_LIB.p5_sidx_bench_has.restype = ctypes.c_double
_LIB.p5_idx_build.argtypes = [ctypes.c_void_p, _CP, _CP, _SZ]
_LIB.p5_idx_build.restype = ctypes.c_int
_LIB.p5_idx_has.argtypes = [ctypes.c_void_p, _I64]
_LIB.p5_idx_has.restype = ctypes.c_int
_LIB.p5_idx_get.argtypes = [ctypes.c_void_p, _I64, ctypes.POINTER(_I64)]
_LIB.p5_idx_get.restype = ctypes.c_int
_LIB.p5_idx_free.argtypes = [ctypes.c_void_p]
_LIB.p5_idx_free.restype = None


class P5IdxStruct(ctypes.Structure):
    _fields_ = [
        ("keys", ctypes.POINTER(_I64)),
        ("vals", ctypes.POINTER(_I64)),
        ("n", _SZ),
    ]


def _i64_array(values):
    """把 Python 可迭代键/值填进连续 c_int64 数组（等价数据库读出的缓冲）。"""
    values = list(values)
    arr = (_I64 * len(values))()
    for i, v in enumerate(values):
        iv = int(v)
        if not -(1 << 63) <= iv < (1 << 63):
            raise OverflowError(f"p5idx 键/值必须在 int64 范围内，收到 {iv}")
        arr[i] = iv
    return arr


def _check_i64(key):
    k = int(key)
    if not -(1 << 63) <= k < (1 << 63):
        raise OverflowError(f"p5idx 键必须在 int64 范围内，收到 {k}")
    return k


class LookupIndex:
    """
    排序数组二分索引（推荐的服务路径）。

    键数组由本对象持有并在构造时原地排序——对应“键从数据库读入缓冲后
    建索引”；C 库本身不做任何堆分配，库侧堆峰值为 0。
    支持任意 Python int（int64 范围内；超出会抛 OverflowError），
    负数与 INT64 边界均可。

    用法：
        idx = LookupIndex(keys)
        assert key in idx
        idx.get(key, default=False)
    可选 values 为并行值数组，构造时随键一起排序，get 命中返回值。
    """

    def __init__(self, keys, values=None):
        self._keys = _i64_array(keys)
        self.n = len(self._keys)
        if values is not None:
            self._vals = _i64_array(values)
            if len(self._vals) != self.n:
                raise ValueError("keys 与 values 长度必须一致")
            _LIB.p5_kv_sort(self._keys, self._vals, self.n)
        else:
            self._vals = None
            _LIB.p5_keys_sort(self._keys, self.n)

    def __len__(self):
        return self.n

    def __contains__(self, key):
        return bool(_LIB.p5_sorted_has(self._keys, self.n, _I64(_check_i64(key))))

    def has(self, key):
        return self.__contains__(key)

    def get(self, key, default=None):
        k = _check_i64(key)
        out = _I64()
        vals_ptr = self._vals if self._vals is not None else None
        if _LIB.p5_sorted_get(self._keys, vals_ptr, self.n, _I64(k),
                              ctypes.byref(out)):
            return out.value if self._vals is not None else k
        return default

    def lower_bound(self, key):
        return int(_LIB.p5_sorted_lb(self._keys, self.n, _I64(_check_i64(key))))

    def bench_ns_per_op(self, queries, rounds=31):
        """纯 C 热路径耗时（ns/次，已摊薄循环与计时开销；不含 ctypes 逐次封送）。"""
        q = _i64_array(queries)
        checksum = _U64(0)
        return float(_LIB.p5_sidx_bench_has(
            self._keys, self.n, q, len(q), int(rounds), ctypes.byref(checksum)))


class OwnedIndex:
    """
    库内自持有索引（p5_idx_*）：C 层复制一份紧凑键数组并排序，
    适合需要明确 C 对象生命周期的绑定/脚本场景。支持 with 语法。
    """

    def __init__(self, keys, values=None):
        self._st = P5IdxStruct()
        ks = _i64_array(keys)
        vs = _i64_array(values) if values is not None else None
        rc = _LIB.p5_idx_build(ctypes.byref(self._st), ks, vs, len(ks))
        if rc != 0:
            raise MemoryError("p5_idx_build 失败")
        self.n = int(self._st.n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if getattr(self, "_st", None) is not None and self._st.keys:
            _LIB.p5_idx_free(ctypes.byref(self._st))
            self._st.keys = None
            self._st.vals = None
            self._st.n = 0

    def __contains__(self, key):
        return bool(_LIB.p5_idx_has(ctypes.byref(self._st), _I64(_check_i64(key))))

    def get(self, key, default=None):
        k = _check_i64(key)
        out = _I64()
        if _LIB.p5_idx_get(ctypes.byref(self._st), _I64(k), ctypes.byref(out)):
            return out.value if self._st.vals else k
        return default

    def bench_ns_per_op(self, queries, rounds=31):
        q = _i64_array(queries)
        checksum = _U64(0)
        return float(_LIB.p5_idx_bench_has(
            ctypes.byref(self._st), q, len(q), int(rounds), ctypes.byref(checksum)))
