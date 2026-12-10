# -*- coding: utf-8 -*-
"""ctypes 绑定。

内存原语（copy/fill/move）沿用基线；LRU 缓存 ``perf5.LRU`` 提供
放/取/删除与整批读写（一段连续 int 只过一次 ctypes 边界）。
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


_INT_SIZE = ctypes.sizeof(ctypes.c_int)


def as_int_array(values):
    """把入参打包成连续的 array('i')；已经是 4 字节 int 数组时零拷贝复用。"""
    if isinstance(values, array.array):
        if values.typecode == "i" and values.itemsize == _INT_SIZE:
            return values
        return array.array("i", values)
    return array.array("i", values)


# ================= LRU 缓存 p5_lru =================

class P5LruEnt(ctypes.Structure):
    _fields_ = [("key", ctypes.c_int),
                ("val", ctypes.c_int),
                ("prev", ctypes.c_int),
                ("next", ctypes.c_int),
                ("bpos", ctypes.c_int)]


class P5Lru(ctypes.Structure):
    """与 include/perf5.h 中的 p5_lru 布局一致。"""
    _fields_ = [("e", ctypes.POINTER(P5LruEnt)),
                ("b", ctypes.POINTER(ctypes.c_int)),
                ("cap", _SZ),
                ("nb", _SZ),
                ("shift", ctypes.c_uint),
                ("n", _SZ),
                ("used", _SZ),
                ("free_head", ctypes.c_int),
                ("head", ctypes.c_int),
                ("tail", ctypes.c_int),
                ("puts_count", ctypes.c_ulonglong),
                ("hits_count", ctypes.c_ulonglong),
                ("misses_count", ctypes.c_ulonglong),
                ("evictions_count", ctypes.c_ulonglong)]


_LIB.p5_lru_init.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_init.restype = ctypes.c_int
_LIB.p5_lru_init_cap.argtypes = [ctypes.POINTER(P5Lru), _SZ]; _LIB.p5_lru_init_cap.restype = ctypes.c_int
_LIB.p5_lru_destroy.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_destroy.restype = None
_LIB.p5_lru_put.argtypes = [ctypes.POINTER(P5Lru), ctypes.c_int, ctypes.c_int]; _LIB.p5_lru_put.restype = ctypes.c_int
_LIB.p5_lru_get.argtypes = [ctypes.POINTER(P5Lru), ctypes.c_int, ctypes.POINTER(ctypes.c_int)]; _LIB.p5_lru_get.restype = ctypes.c_int
_LIB.p5_lru_peek.argtypes = [ctypes.POINTER(P5Lru), ctypes.c_int, ctypes.POINTER(ctypes.c_int)]; _LIB.p5_lru_peek.restype = ctypes.c_int
_LIB.p5_lru_contains.argtypes = [ctypes.POINTER(P5Lru), ctypes.c_int]; _LIB.p5_lru_contains.restype = ctypes.c_int
_LIB.p5_lru_remove.argtypes = [ctypes.POINTER(P5Lru), ctypes.c_int]; _LIB.p5_lru_remove.restype = ctypes.c_int
_LIB.p5_lru_clear.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_clear.restype = None
_LIB.p5_lru_put_batch.argtypes = [
    ctypes.POINTER(P5Lru), ctypes.POINTER(ctypes.c_int),
    ctypes.POINTER(ctypes.c_int), _SZ]
_LIB.p5_lru_put_batch.restype = _SZ
_LIB.p5_lru_get_batch.argtypes = [
    ctypes.POINTER(P5Lru), ctypes.POINTER(ctypes.c_int),
    ctypes.POINTER(ctypes.c_int), _SZ]
_LIB.p5_lru_get_batch.restype = _SZ
_LIB.p5_lru_len.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_len.restype = _SZ
_LIB.p5_lru_capacity.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_capacity.restype = _SZ
_LIB.p5_lru_buckets.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_buckets.restype = _SZ
_LIB.p5_lru_table_bytes.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_table_bytes.restype = _SZ
_LIB.p5_lru_aux_bytes.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_aux_bytes.restype = _SZ
_LIB.p5_lru_heap_bytes.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_heap_bytes.restype = _SZ
_LIB.p5_lru_puts.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_puts.restype = ctypes.c_ulonglong
_LIB.p5_lru_hits.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_hits.restype = ctypes.c_ulonglong
_LIB.p5_lru_misses.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_misses.restype = ctypes.c_ulonglong
_LIB.p5_lru_evictions.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_evictions.restype = ctypes.c_ulonglong


class LRU:
    """哈希索引 + 双向链表的 LRU 缓存，放/取/淘汰均摊 O(1)。

    用法::

        c = LRU(32000)                 # 装满后按最久未用淘汰
        c.put(42, 7)
        assert c.get(42) == 7
        assert c.get(43) is None
        c.put_many(keys, vals)         # 整段连续 int，一次封送
        out = c.get_many(keys)         # 返回 (hits, values)，未命中位置为 None
        c.close()
    """

    def __init__(self, cap=32):
        self._c = P5Lru()
        if _LIB.p5_lru_init_cap(ctypes.byref(self._c), int(cap)) == 0:
            raise MemoryError("p5_lru 分配失败 cap=%r" % (cap,))

    # ---- 单条 ----
    def put(self, key, val):
        return bool(_LIB.p5_lru_put(ctypes.byref(self._c), int(key), int(val)))

    def get(self, key, default=None):
        """命中返回值并把该条置为最近使用；未命中返回 default。"""
        out = ctypes.c_int(0)
        if _LIB.p5_lru_get(ctypes.byref(self._c), int(key), ctypes.byref(out)):
            return out.value
        return default

    def peek(self, key, default=None):
        """只查不改使用顺序。"""
        out = ctypes.c_int(0)
        if _LIB.p5_lru_peek(ctypes.byref(self._c), int(key), ctypes.byref(out)):
            return out.value
        return default

    def __contains__(self, key):
        return bool(_LIB.p5_lru_contains(ctypes.byref(self._c), int(key)))

    def remove(self, key):
        return bool(_LIB.p5_lru_remove(ctypes.byref(self._c), int(key)))

    def clear(self):
        _LIB.p5_lru_clear(ctypes.byref(self._c))

    def __getitem__(self, key):
        v = self.peek(key)
        if v is None:
            raise KeyError(key)
        return v

    def __setitem__(self, key, val):
        self.put(key, val)

    def __delitem__(self, key):
        if not self.remove(key):
            raise KeyError(key)

    def __len__(self):
        return self._c.n

    # ---- 整批：一段连续 int 只过一次 ctypes 边界 ----
    def put_many(self, keys, vals):
        karr = as_int_array(keys)
        varr = as_int_array(vals)
        n = len(karr)
        if n != len(varr):
            raise ValueError("keys 与 vals 长度不一致 %d vs %d" % (n, len(varr)))
        if n == 0:
            return 0
        kv = (ctypes.c_int * n).from_buffer(karr)
        vv = (ctypes.c_int * n).from_buffer(varr)
        done = _LIB.p5_lru_put_batch(ctypes.byref(self._c), kv, vv, n)
        self._keep = (karr, varr)
        return done

    def get_many(self, keys):
        """返回 (命中数, values)；values 是 array('i')，未命中位置保持调用方给的哨兵。"""
        karr = as_int_array(keys)
        n = len(karr)
        if n == 0:
            return 0, array.array("i")
        kv = (ctypes.c_int * n).from_buffer(karr)
        out = array.array("i", [0]) * n
        ov = (ctypes.c_int * n).from_buffer(out)
        hits = _LIB.p5_lru_get_batch(ctypes.byref(self._c), kv, ov, n)
        self._keep = karr
        return hits, out

    # ---- 只读属性（直接读镜像结构体，无额外封送） ----
    @property
    def len(self):
        return self._c.n

    @property
    def cap(self):
        return self._c.cap

    @property
    def buckets(self):
        return self._c.nb

    @property
    def table_bytes(self):
        return _LIB.p5_lru_table_bytes(ctypes.byref(self._c))

    @property
    def aux_bytes(self):
        return _LIB.p5_lru_aux_bytes(ctypes.byref(self._c))

    @property
    def heap_bytes(self):
        return _LIB.p5_lru_heap_bytes(ctypes.byref(self._c))

    @property
    def stats(self):
        c = self._c
        return {"puts": c.puts_count, "hits": c.hits_count,
                "misses": c.misses_count, "evictions": c.evictions_count}

    def close(self):
        if getattr(self, "_c", None) is not None:
            _LIB.p5_lru_destroy(ctypes.byref(self._c))
            self._c = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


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
