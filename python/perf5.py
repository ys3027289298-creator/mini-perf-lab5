# -*- coding: utf-8 -*-
"""ctypes 绑定。

两条调用路径：

* 整批 API（copy_batch / move_batch / move_batch_inplace）：数据放在一块
  ctypes 缓冲里，整批只发起一次 FFI 调用。按"进入 C 一次、返回 Python 一次"
  计，每批恰好两次封送（FFI_CALLS 可验证进入次数为 1）。
* 旧逐块 API（copy / move）：每块各建一个 create_string_buffer、各过一次
  封送，1MB 分 128 块就是 128 次调用；保留下来只做 A/B 对照。
"""
import ctypes
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_LIB = None
for cand in (os.path.join(_ROOT, "build", "plain", "libperf5.so"),
             os.path.join(_ROOT, "asan", "libperf5.so")):
    if os.path.exists(cand):
        _LIB = ctypes.CDLL(cand)
        break
if _LIB is None:
    raise RuntimeError("找不到 libperf5.so，先跑 make")

_SZ = ctypes.c_size_t
_CP = ctypes.c_void_p

_LIB.p5_copy.argtypes = [_CP, _CP, _SZ]; _LIB.p5_copy.restype = None
_LIB.p5_fill.argtypes = [ctypes.c_int, _SZ]; _LIB.p5_fill.restype = None
_LIB.p5_move.argtypes = [_CP, _CP, _SZ]; _LIB.p5_move.restype = None
_LIB.p5_compare.argtypes = [_CP, _CP, _SZ]; _LIB.p5_compare.restype = ctypes.c_int
_LIB.p5_scan.argtypes = [_CP, _SZ, ctypes.c_int]; _LIB.p5_scan.restype = ctypes.c_long
_LIB.p5_bits_count.argtypes = [_CP, _SZ]; _LIB.p5_bits_count.restype = _SZ

# 统计进入 C 的 FFI 次数。整批路径每批只应 +1（连同返回共两次封送）；
# 逐块路径按块数增长。
FFI_CALLS = 0


def _copy(dst, src, n):
    global FFI_CALLS
    FFI_CALLS += 1
    _LIB.p5_copy(dst, src, n)


def _move(dst, src, n):
    global FFI_CALLS
    FFI_CALLS += 1
    _LIB.p5_move(dst, src, n)


def reset_call_counter():
    """清零 FFI 调用计数，返回清零前的值。"""
    global FFI_CALLS
    old = FFI_CALLS
    FFI_CALLS = 0
    return old


def alloc(n, init=0):
    """分配一块 n 字节的可写原生缓冲。"""
    return (ctypes.c_ubyte * n)(init)


def buffer_view(buf):
    """把原生缓冲转成可比较/可哈希的 bytes（验证用，不计入拷贝路径）。"""
    return bytes(buf)


# ================= 整批 API：每批一次 FFI =================

def batch_copy_into(dst, src):
    """整批拷贝到已分配好的 dst，一次 FFI，不产生新缓冲。"""
    _copy(dst, src, len(src))
    return dst


def copy_batch(src):
    """整批拷贝：src 为 bytes/bytearray/ctypes 数组，返回新分配缓冲中的副本。

    一次 FFI 调用完成全部 n 字节，进入 + 返回共两次封送，
    拷贝期间 C 侧无额外分配。
    """
    dst = alloc(len(src))
    # ctypes 数组传参时按地址零拷贝传入，不再逐块 create_string_buffer
    _copy(dst, src, len(src))
    return dst


def move_batch(dst, src):
    """整批移动到另一块缓冲（允许两块缓冲重叠语义由 C 侧保证）。

    dst、src 为同尺寸的 ctypes 数组或可写缓冲，一次 FFI 完成。
    """
    n = len(src)
    _move(dst, src, n)
    return dst


def move_batch_inplace(buf, dst_off, src_off, n):
    """同一块缓冲内的整批移动，覆盖重叠（前向/后向均正确）。

    一次 FFI 调用；p5_move 走 memmove，不需要临时缓冲。
    """
    base = ctypes.addressof(buf)
    _move(base + dst_off, base + src_off, n)
    return buf


# ================= 旧逐块 API：保留做 A/B 对照 =================
# 每块一次 create_string_buffer + 一次 FFI，块数即封送次数。

def _chunks(b, block):
    for i in range(0, len(b), block):
        yield b[i:i + block]


def copy(dst_bytes, src_bytes, block=1 << 13):
    """旧路径：按块封送。1MB / 8KB 块 = 128 次 FFI。"""
    n = len(src_bytes)
    out = bytearray(n)
    for i, ch in enumerate(_chunks(src_bytes, block)):
        a = ctypes.create_string_buffer(len(ch))
        b = ctypes.create_string_buffer(ch, len(ch))
        _copy(a, b, len(ch))
        out[i * block:i * block + len(ch)] = a.raw
    return bytes(out)


def fill(n, v):
    a = ctypes.create_string_buffer(n)
    global FFI_CALLS
    FFI_CALLS += 1
    _LIB.p5_fill(a, v, n)
    return a.raw


def move(dst_bytes, src_bytes, block=1 << 13):
    """旧路径：按块封送的 move。"""
    n = len(src_bytes)
    out = bytearray(n)
    for i, ch in enumerate(_chunks(src_bytes, block)):
        a = ctypes.create_string_buffer(len(ch))
        b = ctypes.create_string_buffer(ch, len(ch))
        _move(a, b, len(ch))
        out[i * block:i * block + len(ch)] = a.raw
    return bytes(out)
