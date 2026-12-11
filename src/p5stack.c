#include "p5stack.h"
#include <string.h>
#include <stdint.h>

#if defined(__x86_64__) || defined(__i386__)
#include <immintrin.h>
#define P5_X86 1
#else
#define P5_X86 0
#endif

/* 大块搬移阈值：低于它 memcpy 的 store/load 缓存路径最快；
 * 高于它（工作集已超出 L2/L3 有效写回带宽）改走非临时存储，
 * 避免把目标缓冲的缓存行先读进来再写（写分配）。 */
static size_t g_nt_threshold = 16u * 1024u * 1024u;

void p5_stack_set_nt_threshold(size_t bytes) { g_nt_threshold = bytes; }

/* ---- 批量封送账本 ---- */
static size_t g_marshal_in = 0;
static size_t g_marshal_out = 0;

void p5_stack_reset_marshal_counters(void) { g_marshal_in = 0; g_marshal_out = 0; }
size_t p5_stack_marshal_in_calls(void)  { return g_marshal_in; }
size_t p5_stack_marshal_out_calls(void) { return g_marshal_out; }
size_t p5_stack_marshal_calls(void)     { return g_marshal_in + g_marshal_out; }

/* ---- 拷贝后端 ---- */

static void copy_memcpy(int *dst, const int *src, size_t n) {
    memcpy(dst, src, n * sizeof(int));
}

#if P5_X86
__attribute__((target("avx2")))
static void copy_nt_avx2(int *dst, const int *src, size_t n) {
    size_t i = 0;
    for (; i + 32 <= n; i += 32) {
        __m256i a = _mm256_loadu_si256((const __m256i *)(src + i));
        __m256i b = _mm256_loadu_si256((const __m256i *)(src + i + 8));
        __m256i c = _mm256_loadu_si256((const __m256i *)(src + i + 16));
        __m256i d = _mm256_loadu_si256((const __m256i *)(src + i + 24));
        _mm256_stream_si256((__m256i *)(dst + i), a);
        _mm256_stream_si256((__m256i *)(dst + i + 8), b);
        _mm256_stream_si256((__m256i *)(dst + i + 16), c);
        _mm256_stream_si256((__m256i *)(dst + i + 24), d);
    }
    for (; i < n; i++) dst[i] = src[i];
    _mm_sfence();
}

static int g_have_avx2 = -1; /* 惰性探测 */

static int cpu_has_avx2(void) {
    if (g_have_avx2 < 0) g_have_avx2 = __builtin_cpu_supports("avx2") ? 1 : 0;
    return g_have_avx2;
}
#endif

static void copy_block(int *dst, const int *src, size_t n) {
#if P5_X86
    /* VMOVNTDQ ymm（非临时 256 位存储）要求目标地址 32 字节对齐；
     * 栈顶 dst = a + n 时 n 未必是 8 的倍数，调用方缓冲也可能只有
     * 16 字节对齐（malloc/ctypes 均不保证 32）。不对齐就走 memcpy
     * （glibc 的 AVX2/ERMS 实现对这批尺寸同样很快且完全安全）。 */
    if (n * sizeof(int) >= g_nt_threshold && cpu_has_avx2()
        && (((uintptr_t)dst) & 31u) == 0) {
        copy_nt_avx2(dst, src, n);
        return;
    }
#endif
    copy_memcpy(dst, src, n);
}

const char *p5_stack_copy_backend(void) {
#if P5_X86
    if (cpu_has_avx2() && g_nt_threshold <= 40u * 1024u * 1024u) return "nt-avx2";
#endif
    return "memcpy";
}

/* ---- 栈本身 ---- */

size_t p5_stack_push_batch(p5_stack *s, const int *xs, size_t n) {
    g_marshal_in++;
    if (!s || !xs || n == 0) return 0;
    size_t room = s->cap - s->n;
    size_t k = n < room ? n : room;
    if (k == 0) return 0;          /* 已满：失败（返回 0） */
    copy_block(s->a + s->n, xs, k);
    s->n += k;
    return k;
}

size_t p5_stack_pop_batch(p5_stack *s, int *out, size_t m) {
    g_marshal_out++;
    if (!s || !out || m == 0 || s->n == 0) return 0;  /* 空栈：失败（返回 0） */
    size_t k = s->n < m ? s->n : m;
    s->n -= k;
    /* 栈顶段是 a[n-k .. n)，按 LIFO 输出就是这一段倒序。
     * 先用一次有界拷贝把连续段搬出来，再在输出窗口内原地反转。 */
    copy_block(out, s->a + s->n, k);
    for (size_t i = 0; i < k / 2; i++) {
        int t = out[i];
        out[i] = out[k - 1 - i];
        out[k - 1 - i] = t;
    }
    return k;
}

size_t p5_stack_drain(p5_stack *s, int *out, size_t m) {
    if (!s || !out || m == 0) return 0;
    size_t total = 0;
    while (s->n > 0) {
        size_t k = p5_stack_pop_batch(s, out, m);
        if (!k) break;
        total += k;
    }
    return total;
}

size_t p5_stack_push_each(p5_stack *s, const int *xs, size_t n) {
    if (!s || !xs) return 0;
    size_t k = 0;
    for (; k < n; k++) {
        if (!p5_stack_push(s, xs[k])) break;
    }
    return k;
}

size_t p5_stack_pop_each(p5_stack *s, size_t m) {
    if (!s) return 0;
    size_t k = 0;
    int v;
    while (k < m && p5_stack_pop(s, &v)) k++;
    return k;
}
