/*
 * p5cmp.c — 字节块快速比较内核（perf lab5 新增高速路径）。
 *
 * 背景：旧 p5_compare（src/perf5.c）是逐字节 for 循环，1 MiB 相同块在
 * gcc -O2 下约 0.21 ms（题面采样的 7 ms 是 Python 逐字节层）。本文件用
 * 64 位字 / AVX2 / AVX-512 流式比较，在找到第一处不同时用异或掩码的
 * ctz 直接还原字节下标；两块相同时扫完整块。
 *
 * 硬约束：
 *   1. 只读输入，不写任何缓冲区；
 *   2. 比较窗口内零 malloc/calloc/realloc/free（见 tests/test_p5cmp_alloc.c）；
 *   3. 不越界读：SIMD 整宽循环只在 i+W<=n 时执行，剩余尾部走有界标量循环；
 *   4. 结果与逐字节比较完全一致，首差位置精确到字节。
 *
 * 目标平台 x86_64（本机 WSL2 / AMD Ryzen 9700X，小端）；非 x86 或无
 * SIMD 支持时自动回退到 64 位字标量内核，语义不变。
 */
#include "perf5.h"

#include <stdint.h>
#include <string.h>

#if defined(__x86_64__) || defined(__i386__)
#include <immintrin.h>
#endif

/* 返回 [0,n) 内第一处不同的下标；完全相同返回 n（内部哨兵）。 */
static size_t cmp_scalar(const unsigned char *a, const unsigned char *b, size_t n) {
    size_t i = 0;
#if defined(__BYTE_ORDER__) && defined(__ORDER_LITTLE_ENDIAN__) && \
    (__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__)
    /* 8 字节一次：memcpy 到 uint64_t 在 x86 上就是一条非对齐加载。
     * 小端下异或值的最低置位比特对应最低地址的不同字节。 */
    for (; i + 8 <= n; i += 8) {
        uint64_t x, y;
        memcpy(&x, a + i, 8);
        memcpy(&y, b + i, 8);
        if (x != y) {
            return i + (size_t)__builtin_ctzll((unsigned long long)(x ^ y)) / 8u;
        }
    }
#else
    for (; i + 8 <= n; i += 8) {
        uint64_t x = 0, y = 0;
        for (unsigned k = 0; k < 8; k++) { x |= (uint64_t)a[i + k] << (8 * k);
                                                                 y |= (uint64_t)b[i + k] << (8 * k); }
        if (x != y) {
            for (unsigned k = 0; k < 8; k++)
                if (a[i + k] != b[i + k]) return i + k;
        }
    }
#endif
    for (; i < n; i++) {
        if (a[i] != b[i]) return i;
    }
    return n;
}

#if defined(__x86_64__) || defined(__i386__)

/* AVX2：每次 32 字节。cmpeq 产出每字节 0xFF（相等）/0x00（不同），
 * movemask 取每字节最高位，故掩码位=1 表示该字节相等；
 * 取反后 ctz 即块内第一处不同的字节序号。 */
__attribute__((target("avx2")))
static size_t cmp_avx2(const unsigned char *a, const unsigned char *b, size_t n) {
    size_t i = 0;
    for (; i + 32 <= n; i += 32) {
        __m256i x = _mm256_loadu_si256((const __m256i *)(const void *)(a + i));
        __m256i y = _mm256_loadu_si256((const __m256i *)(const void *)(b + i));
        int eqmask = _mm256_movemask_epi8(_mm256_cmpeq_epi8(x, y));
        if (eqmask != -1) {
            unsigned dm = (unsigned)(~eqmask);   /* 置位处即不同字节 */
            return i + (size_t)__builtin_ctz(dm);
        }
    }
    return i + cmp_scalar(a + i, b + i, n - i);
}

/* AVX-512BW：每次 64 字节，cmpeq 直接产出 64 位相等掩码，
 * 无需 movemask；ctz 同样给出块内首差字节。 */
__attribute__((target("avx512f,avx512bw")))
static size_t cmp_avx512(const unsigned char *a, const unsigned char *b, size_t n) {
    size_t i = 0;
    const uint64_t all_eq = UINT64_C(0xFFFFFFFFFFFFFFFF);
    for (; i + 64 <= n; i += 64) {
        __m512i x = _mm512_loadu_si512((const void *)(a + i));
        __m512i y = _mm512_loadu_si512((const void *)(b + i));
        uint64_t eq = (uint64_t)_mm512_cmpeq_epi8_mask(x, y);
        if (eq != all_eq) {
            return i + (size_t)__builtin_ctzll((unsigned long long)(~eq));
        }
    }
    return i + cmp_scalar(a + i, b + i, n - i);
}

#endif /* x86 */

enum { K_WORD64 = 0, K_AVX2 = 1, K_AVX512 = 2 };

static int p5c_select_kernel(void) {
    static int cached = -1;
    if (cached >= 0) return cached;
    int k = K_WORD64;
#if defined(__x86_64__) || defined(__i386__)
    if (__builtin_cpu_supports("avx512f") && __builtin_cpu_supports("avx512bw")) {
        k = K_AVX512;
    } else if (__builtin_cpu_supports("avx2")) {
        k = K_AVX2;
    }
#endif
    cached = k;
    return k;
}

const char *p5_cmp_kernel(void) {
    switch (p5c_select_kernel()) {
        case K_AVX512: return "avx512bw";
        case K_AVX2:   return "avx2";
        default:       return "word64";
    }
}

static size_t cmp_dispatch(const unsigned char *a, const unsigned char *b, size_t n) {
    switch (p5c_select_kernel()) {
#if defined(__x86_64__) || defined(__i386__)
        case K_AVX512: return cmp_avx512(a, b, n);
        case K_AVX2:   return cmp_avx2(a, b, n);
#endif
        default:       return cmp_scalar(a, b, n);
    }
}

size_t p5_cmp_first(const void *a, const void *b, size_t n) {
    const unsigned char *x = (const unsigned char *)a;
    const unsigned char *y = (const unsigned char *)b;
    size_t r = cmp_dispatch(x, y, n);
    return r == n ? (size_t)-1 : r;
}

long p5_cmp_code(const void *a, const void *b, size_t n) {
    const unsigned char *x = (const unsigned char *)a;
    const unsigned char *y = (const unsigned char *)b;
    size_t r = cmp_dispatch(x, y, n);
    /* 任务书口径：相同返回 0；首差位置 i 编码为 i+1。 */
    return r == n ? 0L : (long)r + 1L;
}

int p5_compare_fast(const void *a, const void *b, size_t n, size_t *first) {
    const unsigned char *x = (const unsigned char *)a;
    const unsigned char *y = (const unsigned char *)b;
    size_t r = cmp_dispatch(x, y, n);
    if (first) *first = (r == n) ? (size_t)-1 : r;
    if (r == n) return 0;
    return x[r] < y[r] ? -1 : 1;
}

size_t p5_cmp_batch(const void *const *aa, const void *const *bb,
                    const size_t *lens, size_t m, long *codes) {
    size_t total = 0;
    for (size_t i = 0; i < m; i++) {
        total += lens[i];
        codes[i] = p5_cmp_code(aa[i], bb[i], lens[i]);
    }
    return total;
}
