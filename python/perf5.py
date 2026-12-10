# -*- coding: utf-8 -*-
"""ctypes 绑定。

位统计走**整批封送**：一段连续位图按地址传进 C，调用一次，C 内按 128 位
一组数完；需要每组明细时，再按地址把明细写回调用方准备好的连续缓冲。
一个批次（进去一次、回来一次）总共只过两次 ctypes 边界，与组数无关。

    bits = BitGroups.from_bytes(bitmap_bytes, nbits)
    total = bits.count()                  # 1 次 FFI：整批总数
    per   = bits.count_groups()           # 1 次 FFI：整批总数 + 每组明细
    one   = bits.count_one(0)             # 单组（128 位）

``count`` / ``count_groups`` 每次只进入 C 一次，计入 ``FFI_CALLS``。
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
# p5_bits_count 的原型是 (const p5_bits *)，不做指针解引用就无意义；
# 这里改用按位图直接统计的 p5_bits_count_fast（见下方绑定）。

_LIB.p5_bits_count_groups.argtypes = [_CP, _SZ, _CP, _SZ]
_LIB.p5_bits_count_groups.restype = _SZ
_LIB.p5_bits_count_fast.argtypes = [_CP, _SZ]
_LIB.p5_bits_count_fast.restype = _SZ
_LIB.p5_bits_count_slow.argtypes = [_CP, _SZ]
_LIB.p5_bits_count_slow.restype = _SZ
_LIB.p5_bits_count_one.argtypes = [_CP]
_LIB.p5_bits_count_one.restype = ctypes.c_uint
_LIB.p5_bits_popcount_backend.argtypes = []
_LIB.p5_bits_popcount_backend.restype = ctypes.c_char_p

# 边界计数：每个整批 API 进入 C 一次（连同返回共两次封送）。
FFI_CALLS = 0


def reset_call_counter():
    """清零 FFI 调用计数，返回清零前的值。"""
    global FFI_CALLS
    old = FFI_CALLS
    FFI_CALLS = 0
    return old


def popcount_backend():
    """当前选中的后端："avx512" / "popcnt" / "swar"。"""
    return _LIB.p5_bits_popcount_backend().decode("ascii")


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


# ================= 位统计：128 位一组的整批路径 =================

def _as_bytes_view(bitmap):
    """把位图变成可按地址零拷贝传入 ctypes 的缓冲。

    接受 bytes / bytearray / memoryview / ctypes 数组 / array('B')；
    返回 (对象, 地址)。bytes 用 ctypes.cast(c_char_p) 借地址，不复制；
    C 侧只读，不写输入。
    """
    if isinstance(bitmap, ctypes.Array) and bitmap._type_ is ctypes.c_char:
        return bitmap, ctypes.addressof(bitmap)
    if isinstance(bitmap, memoryview):
        mv = bitmap.cast("B") if bitmap.format != "B" else bitmap
        if mv.readonly:
            # 只读视图（如 memoryview(bytes)）：借给 C，C 侧只读
            raw = mv.tobytes()
            return raw, ctypes.cast(ctypes.c_char_p(raw), ctypes.c_void_p).value
        return mv, ctypes.addressof(ctypes.c_char.from_buffer(mv))
    if isinstance(bitmap, bytearray):
        # 可写缓冲：按地址直接传，零拷贝
        return bitmap, ctypes.addressof((ctypes.c_char * len(bitmap)).from_buffer(bitmap))
    if isinstance(bitmap, bytes):
        # bytes 不可直接 from_buffer，按地址借给 C（C 侧只读）
        return bitmap, ctypes.cast(ctypes.c_char_p(bitmap), ctypes.c_void_p).value
    if isinstance(bitmap, array.array):
        if bitmap.typecode != "B":
            bitmap = array.array("B", bitmap.tobytes())
        return bitmap, bitmap.buffer_info()[0]
    raise TypeError("位图需要 bytes / bytearray / memoryview / array('B')")


def _byte_len(bitmap):
    if isinstance(bitmap, ctypes.Array):
        return ctypes.sizeof(bitmap)
    if isinstance(bitmap, memoryview):
        return bitmap.nbytes
    if isinstance(bitmap, array.array):
        return bitmap.itemsize * len(bitmap)
    return len(bitmap)


class BitGroups:
    """一段连续位图的整批置位统计（每 128 位一组）。

    用法::

        bits = BitGroups(b"\\xff" * 1_250_000, 10_000_000)  # 一千万位
        n = bits.count()                  # 整批一次封送 -> 总置位数
        n, per = bits.count_groups()      # 整批一次封送 -> 总数 + 每组明细
        bits.count_one(3)                 # 单组（128 位）

    内部不复制位图；``count_groups`` 的明细缓冲按组数分配一次并复用。
    """

    def __init__(self, bitmap, nbits):
        self._buf, self._addr = _as_bytes_view(bitmap)
        self.nbits = int(nbits)
        if self.nbits < 0:
            raise ValueError("nbits 必须 >= 0")
        need = (self.nbits + 7) // 8
        have = _byte_len(self._buf)
        if have < need:
            raise ValueError("位图字节数不足：需要 %d，实际 %d" % (need, have))
        self.ngroups = (self.nbits + 127) // 128
        self._per = None      # 惰性分配：只要总数时为零额外内存
        self._per_addr = None
        self._keep = None
        self.ffi_calls = 0

    # ---- 属性 ----
    @property
    def bytes(self):
        return (self.nbits + 7) // 8

    # ---- 整批：一次 FFI ----
    def count(self):
        """整批总置位数；只进 C 一次（边界上发生一次封送）。"""
        global FFI_CALLS
        FFI_CALLS += 1
        self.ffi_calls += 1
        return int(_LIB.p5_bits_count_fast(self._addr, self.nbits))

    def count_groups(self):
        """整批总数 + 每组明细；只进 C 一次。返回 (total, array('I'))。"""
        global FFI_CALLS
        if self._per is None:
            # 明细缓冲一次性准备好：array('I') 用 4 n 字节的零块建，避免逐元素
            self._per = array.array("I", bytes(4 * self.ngroups))
            self._per_addr = self._per.buffer_info()[0]
        self._keep = self._per
        FFI_CALLS += 1
        self.ffi_calls += 1
        total = _LIB.p5_bits_count_groups(self._addr, self.nbits,
                                          self._per_addr, self.ngroups)
        return int(total), self._per

    def count_one(self, group):
        """单组（128 位）的置位数。走一次单组 FFI。"""
        global FFI_CALLS
        FFI_CALLS += 1
        self.ffi_calls += 1
        return int(_LIB.p5_bits_count_one(self._addr + group * 16))

    # ---- 对照：旧逐位实现（慢，仅用于基准/正确性 oracle） ----
    def count_slow(self):
        global FFI_CALLS
        FFI_CALLS += 1
        return int(_LIB.p5_bits_count_slow(self._addr, self.nbits))


def count_bits(bitmap, nbits):
    """便捷函数：整批数一段位图的总置位数。"""
    return BitGroups(bitmap, nbits).count()
