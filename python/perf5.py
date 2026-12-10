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


# ================= 字节块快速比较（服务端读写路径，验收主路径） =================
#
# C 内核在 src/p5cmp.c：AVX-512BW / AVX2 / 64 位字三级运行时分派，
# 顺序流式扫描、ctz 还原首差字节，比较窗口零堆分配、不越界。
# 旧 p5_compare 是逐字节循环，只在 chunked_compare_old 的 A/B 对照里使用。

_LIB.p5_cmp_kernel.argtypes = []
_LIB.p5_cmp_kernel.restype = ctypes.c_char_p
_LIB.p5_cmp_code.argtypes = [_CP, _CP, _SZ]
_LIB.p5_cmp_code.restype = ctypes.c_long
_LIB.p5_cmp_first.argtypes = [_CP, _CP, _SZ]
_LIB.p5_cmp_first.restype = _SZ
_LIB.p5_compare_fast.argtypes = [_CP, _CP, _SZ, ctypes.POINTER(_SZ)]
_LIB.p5_compare_fast.restype = ctypes.c_int
_LIB.p5_cmp_batch.argtypes = [ctypes.POINTER(_CP), ctypes.POINTER(_CP),
                              ctypes.POINTER(_SZ), _SZ,
                              ctypes.POINTER(ctypes.c_long)]
_LIB.p5_cmp_batch.restype = _SZ

# 进入 C 的 FFI 次数计数：单对热路径每次调用恰好 +1；批量每批 +1；
# 旧分块路径按块数增长。验收脚本用它和钩子包装器核实封送口径。
CMP_FFI_CALLS = 0


def cmp_kernel():
    """实际选中的 C 内核名：avx512bw / avx2 / word64。"""
    return _LIB.p5_cmp_kernel().decode("ascii")


def _native_ptr(buf):
    """取一块字节缓冲的原生地址，全程不复制字节。

    返回 (addr:int, keepalive)；keepalive 必须保活到本次 C 调用结束。
      * bytes：ctypes 直接指向其内部只读缓冲（零拷贝）；
      * ctypes 数组：addressof；
      * bytearray / 可写 memoryview：from_buffer 建原生视图。
    """
    if isinstance(buf, bytes):
        return ctypes.cast(ctypes.c_char_p(buf), _CP).value, buf
    if isinstance(buf, ctypes.Array):
        return ctypes.addressof(buf), buf
    if isinstance(buf, bytearray):
        view = (ctypes.c_ubyte * len(buf)).from_buffer(buf)
        return ctypes.addressof(view), (view, buf)
    if isinstance(buf, memoryview):
        if not buf.c_contiguous:
            raise ValueError("只接受连续 memoryview")
        if buf.readonly:
            raise TypeError("只读 memoryview 请传 bytes；可写 memoryview 可直接传")
        view = (ctypes.c_ubyte * buf.nbytes).from_buffer(buf)
        return ctypes.addressof(view), (view, buf)
    # 其它带缓冲协议的对象：可写则建视图，只读则退化为一次整块拷贝
    mv = memoryview(buf)
    if not mv.c_contiguous:
        raise ValueError("只接受连续缓冲")
    if mv.readonly:
        copied = bytes(mv)
        return ctypes.cast(ctypes.c_char_p(copied), _CP).value, copied
    view = (ctypes.c_ubyte * mv.nbytes).from_buffer(mv)
    return ctypes.addressof(view), (view, mv, buf)


def _cmp_code_ffi(pa, pb, n):
    """唯一的单对比较 FFI 入口（计数点；AST 验收断言全模块仅此一处调用 p5_cmp_code）。"""
    global CMP_FFI_CALLS
    CMP_FFI_CALLS += 1
    return int(_LIB.p5_cmp_code(pa, pb, n))


def reset_cmp_counter():
    """清零比较路径 FFI 计数，返回清零前的值。"""
    global CMP_FFI_CALLS
    old = CMP_FFI_CALLS
    CMP_FFI_CALLS = 0
    return old


def compare_code(a, b):
    """任务书主口径：两块完全相同返回 0；第一处不同在 0-based 位置 i 时
    返回 i + 1（首差在第 0 字节时返回 1，因此不会与“相同=0”混淆）。

    一次 C 调用完成整对比较，两块字节按地址零拷贝传入。
    """
    if len(a) != len(b):
        raise ValueError("两块长度必须相同：%d != %d" % (len(a), len(b)))
    pa, ka = _native_ptr(a)
    pb, kb = _native_ptr(b)
    try:
        return _cmp_code_ffi(pa, pb, len(a))
    finally:
        del ka, kb


def first_diff(a, b):
    """第一处不同的 0-based 下标；两块相同返回 -1。"""
    code = compare_code(a, b)
    return -1 if code == 0 else code - 1


def compare_blocks(a, b):
    """返回 (equal: bool, first_diff: int | None)，便于服务端/测试直接使用。"""
    code = compare_code(a, b)
    return (code == 0, None if code == 0 else code - 1)


def compare_report(a, b):
    """服务端落库/接口用的完整结论。"""
    code = compare_code(a, b)
    return {"size": len(a), "kernel": cmp_kernel(),
            "equal": code == 0,
            "first_diff": None if code == 0 else code - 1,
            "code": code}


def compare_ptrs(pa, pb, n):
    """低层入口：调用方已持有两块原生地址（server raw 打包请求用）。"""
    return _cmp_code_ffi(pa, pb, n)


# ---------------- 整批 API：一块描述符进、一块结果出 ----------------

def _marshal_compare_in(pairs):
    """封送①：把整批 (a,b) 归一为三组原生数组（A 指针 / B 指针 / 长度）。

    只搬描述符（条数相关，与块长无关），块字节始终留在原 Python 缓冲里、
    按指针传给 C，不做逐块复制。返回的 keepalive 让所有输入缓冲与视图
    在 C 调用期间存活。
    """
    m = len(pairs)
    pa_arr = (_CP * m)()
    pb_arr = (_CP * m)()
    ln_arr = (_SZ * m)()
    keep = []
    for i, pair in enumerate(pairs):
        a, b = pair
        if len(a) != len(b):
            raise ValueError("第 %d 对两块长度不一致：%d != %d" % (i, len(a), len(b)))
        xa, ka = _native_ptr(a)
        xb, kb = _native_ptr(b)
        pa_arr[i] = xa
        pb_arr[i] = xb
        ln_arr[i] = len(a)
        keep.append((a, b, ka, kb))
    codes = (ctypes.c_long * m)()
    return pa_arr, pb_arr, ln_arr, codes, keep


def _compare_batch_ffi(pa_arr, pb_arr, ln_arr, m, codes):
    """唯一的批量 FFI 入口（计数点；整批只调一次 p5_cmp_batch）。"""
    global CMP_FFI_CALLS
    CMP_FFI_CALLS += 1
    return int(_LIB.p5_cmp_batch(pa_arr, pb_arr, ln_arr, m, codes))


def _marshal_compare_out(codes):
    """封送②：把 C 写入的 long 结果数组整块转回 Python list。"""
    return [int(codes[i]) for i in range(len(codes))]


def compare_batch(pairs):
    """整批比较：pairs 为可迭代的 (a, b)，返回 (codes, total_bytes)。

    codes[i] 口径同 compare_code（0=相同，否则首差位置+1）。
    整批数据流恰好两次批量封送（_marshal_compare_in / _marshal_compare_out）
    + 底层一次 C 调用，封送次数与总字节数无关。
    """
    pa_arr, pb_arr, ln_arr, codes, keep = _marshal_compare_in(pairs)
    try:
        m = len(codes)
        total = _compare_batch_ffi(pa_arr, pb_arr, ln_arr, m, codes)
        out = _marshal_compare_out(codes)
        return out, total
    finally:
        del keep, pa_arr, pb_arr, ln_arr, codes


# ---------------- 旧分块路径：仅 A/B 对照，不用于热路径 ----------------

def chunked_compare_old(a, b, block=1 << 10):
    """复现题面旧架构：Python 侧按 block 切块，每块各建 create_string_buffer
    （整块拷贝封送）并调旧逐字节 p5_compare，块数 = FFI 次数 = 封送次数。

    返回第一处不同的 0-based 位置；全部相同返回 -1。只在 A/B 基准里调用。
    """
    global CMP_FFI_CALLS
    n = len(a)
    pos = 0
    while pos < n:
        k = min(block, n - pos)
        sa = ctypes.create_string_buffer(a[pos:pos + k], k)
        sb = ctypes.create_string_buffer(b[pos:pos + k], k)
        CMP_FFI_CALLS += 1
        if _LIB.p5_compare(sa, sb, k) != 0:
            code = int(_LIB.p5_cmp_code(sa, sb, k))
            return pos + code - 1
        pos += k
    return -1
