# -*- coding: utf-8 -*-
"""ctypes 绑定。

LRU 缓存走整批 API：``put_many`` / ``get_many`` 把一段连续 int 缓冲按地址
零拷贝传进 C（进入 + 返回共两次封送），C 内完成 n 次放/取；服务端与验收都
用这条路径计时，测的是 C 层的单次成本，而不是每次 ~数百 ns 的 ctypes 封送。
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


# ---- LRU 缓存 ----
class _LruEnt(ctypes.Structure):
    _fields_ = [("key", ctypes.c_int),
                ("val", ctypes.c_int),
                ("prev", ctypes.c_int),
                ("next", ctypes.c_int),
                ("bpos", ctypes.c_int)]


class P5Lru(ctypes.Structure):
    _fields_ = [("e", ctypes.POINTER(_LruEnt)),
                ("b", ctypes.POINTER(ctypes.c_int)),
                ("cap", _SZ),
                ("nb", _SZ),
                ("shift", ctypes.c_uint),
                ("n", _SZ),
                ("used", _SZ),
                ("free_head", ctypes.c_int),
                ("head", ctypes.c_int),
                ("tail", ctypes.c_int),
                ("puts", ctypes.c_ulonglong),
                ("hits", ctypes.c_ulonglong),
                ("misses", ctypes.c_ulonglong),
                ("evictions", ctypes.c_ulonglong)]


_LIB.p5_lru_init.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_init.restype = ctypes.c_int
_LIB.p5_lru_init_cap.argtypes = [ctypes.POINTER(P5Lru), _SZ]; _LIB.p5_lru_init_cap.restype = ctypes.c_int
_LIB.p5_lru_destroy.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_destroy.restype = None
_LIB.p5_lru_put.argtypes = [ctypes.POINTER(P5Lru), ctypes.c_int, ctypes.c_int]; _LIB.p5_lru_put.restype = ctypes.c_int
_LIB.p5_lru_get.argtypes = [ctypes.POINTER(P5Lru), ctypes.c_int, ctypes.POINTER(ctypes.c_int)]; _LIB.p5_lru_get.restype = ctypes.c_int
_LIB.p5_lru_get_info.argtypes = [ctypes.POINTER(P5Lru), ctypes.c_int, ctypes.POINTER(ctypes.c_int),
                                 ctypes.POINTER(_SZ), ctypes.POINTER(_SZ)]; _LIB.p5_lru_get_info.restype = ctypes.c_int
_LIB.p5_lru_peek.argtypes = [ctypes.POINTER(P5Lru), ctypes.c_int, ctypes.POINTER(ctypes.c_int)]; _LIB.p5_lru_peek.restype = ctypes.c_int
_LIB.p5_lru_contains.argtypes = [ctypes.POINTER(P5Lru), ctypes.c_int]; _LIB.p5_lru_contains.restype = ctypes.c_int
_LIB.p5_lru_remove.argtypes = [ctypes.POINTER(P5Lru), ctypes.c_int]; _LIB.p5_lru_remove.restype = ctypes.c_int
_LIB.p5_lru_clear.argtypes = [ctypes.POINTER(P5Lru)]; _LIB.p5_lru_clear.restype = None
_LIB.p5_lru_put_batch.argtypes = [ctypes.POINTER(P5Lru), _CP, _CP, _SZ]; _LIB.p5_lru_put_batch.restype = _SZ
_LIB.p5_lru_get_batch.argtypes = [ctypes.POINTER(P5Lru), _CP, _CP, _SZ]; _LIB.p5_lru_get_batch.restype = _SZ
_LIB.p5_lru_get_batch_info.argtypes = [ctypes.POINTER(P5Lru), _CP, _CP, _CP, _CP, _SZ]; _LIB.p5_lru_get_batch_info.restype = _SZ
for _fn in ("p5_lru_len", "p5_lru_capacity", "p5_lru_buckets",
            "p5_lru_table_bytes", "p5_lru_aux_bytes", "p5_lru_heap_bytes"):
    getattr(_LIB, _fn).argtypes = [ctypes.POINTER(P5Lru)]
    getattr(_LIB, _fn).restype = _SZ
for _fn in ("p5_lru_puts", "p5_lru_hits", "p5_lru_misses", "p5_lru_evictions"):
    getattr(_LIB, _fn).argtypes = [ctypes.POINTER(P5Lru)]
    getattr(_LIB, _fn).restype = ctypes.c_ulonglong


def _as_int_array(seq):
    if isinstance(seq, array.array) and seq.typecode == "i":
        return seq
    return array.array("i", seq)


# 统计进入 C 的次数：整批 API 每批只应 +1（连同返回共两次封送）。
FFI_CALLS = 0


def reset_call_counter():
    """清零 FFI 调用计数，返回清零前的值。"""
    global FFI_CALLS
    old = FFI_CALLS
    FFI_CALLS = 0
    return old


class LRU:
    """哈希索引 + 双向链表，get/put/淘汰均摊 O(1)，容量任意。

    用法::

        c = LRU(32000)
        c.put(42, 7)
        assert c.get(42) == 7
        assert c.get(43) is None
        c.put_many(keys, vals)      # 一段连续 int，一次封送
        hits, out = c.get_many(keys)
        info = c.get_info(42)       # (True, 7, slot, bucket)
        c.close()
    """

    def __init__(self, cap=32):
        self._c = P5Lru()
        if _LIB.p5_lru_init_cap(ctypes.byref(self._c), int(cap)) == 0:
            raise MemoryError("p5_lru 分配失败 cap=%r" % (cap,))
        self._keep = None

    # ---- 单条 ----
    def put(self, key, val):
        return bool(_LIB.p5_lru_put(ctypes.byref(self._c), int(key), int(val)))

    def get(self, key, default=None):
        """命中返回值并置为最近使用；未命中返回 default。"""
        out = ctypes.c_int(0)
        if _LIB.p5_lru_get(ctypes.byref(self._c), int(key), ctypes.byref(out)):
            return out.value
        return default

    def get_info(self, key):
        """返回 (hit, value, slot, bucket)；未命中 value 为 None、slot/bucket 为 None。"""
        out = ctypes.c_int(0)
        slot = _SZ(0)
        bucket = _SZ(0)
        hit = _LIB.p5_lru_get_info(ctypes.byref(self._c), int(key),
                                   ctypes.byref(out), ctypes.byref(slot),
                                   ctypes.byref(bucket))
        if not hit:
            return False, None, None, None
        return True, out.value, slot.value, bucket.value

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
        """返回写入条数；计时区间里只有 C 内的 n 次 put。"""
        karr = _as_int_array(keys)
        varr = _as_int_array(vals)
        n = len(karr)
        if n != len(varr):
            raise ValueError("keys 与 vals 长度不一致 %d vs %d" % (n, len(varr)))
        if n == 0:
            return 0
        kp = ctypes.addressof((ctypes.c_int * n).from_buffer(karr))
        vp = ctypes.addressof((ctypes.c_int * n).from_buffer(varr))
        self._keep = (karr, varr)
        global FFI_CALLS
        FFI_CALLS += 1
        return _LIB.p5_lru_put_batch(ctypes.byref(self._c), kp, vp, n)

    def get_many(self, keys):
        """返回 (命中数, values array('i'))；未命中位置保持 0。"""
        karr = _as_int_array(keys)
        n = len(karr)
        if n == 0:
            return 0, array.array("i")
        out = array.array("i", bytes(4 * n))
        kp = ctypes.addressof((ctypes.c_int * n).from_buffer(karr))
        op = ctypes.addressof((ctypes.c_int * n).from_buffer(out))
        self._keep = karr
        global FFI_CALLS
        FFI_CALLS += 1
        hits = _LIB.p5_lru_get_batch(ctypes.byref(self._c), kp, op, n)
        return hits, out

    def get_many_info(self, keys):
        """整批取并回报槽位/桶：返回 (hits, values, slots, buckets)。

        四个 array('i') 全部按地址整批传入/写回，一次 FFI。未命中位置
        values 为 0、slots/buckets 为 -1。
        """
        karr = _as_int_array(keys)
        n = len(karr)
        if n == 0:
            return 0, array.array("i"), array.array("i"), array.array("i")
        out = array.array("i", bytes(4 * n))
        slots = array.array("i", bytes(4 * n))
        buckets = array.array("i", bytes(4 * n))
        kp = ctypes.addressof((ctypes.c_int * n).from_buffer(karr))
        op = ctypes.addressof((ctypes.c_int * n).from_buffer(out))
        sp = ctypes.addressof((ctypes.c_int * n).from_buffer(slots))
        bp = ctypes.addressof((ctypes.c_int * n).from_buffer(buckets))
        self._keep = (karr, out, slots, buckets)
        global FFI_CALLS
        FFI_CALLS += 1
        hits = _LIB.p5_lru_get_batch_info(ctypes.byref(self._c), kp, op, sp, bp, n)
        return hits, out, slots, buckets

    # ---- 只读属性（直接读镜像结构体） ----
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
        p = ctypes.byref(self._c)
        return {"puts": _LIB.p5_lru_puts(p), "hits": _LIB.p5_lru_hits(p),
                "misses": _LIB.p5_lru_misses(p),
                "evictions": _LIB.p5_lru_evictions(p)}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if getattr(self, "_c", None) is not None:
            _LIB.p5_lru_destroy(ctypes.byref(self._c))
            self._c = None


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
