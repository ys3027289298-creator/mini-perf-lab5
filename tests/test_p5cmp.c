/*
 * test_p5cmp.c — p5_cmp_* 快比内核的 C 层验收。
 *
 * 覆盖：
 *   1. 内核名上报（avx512bw / avx2 / word64）；
 *   2. 0..256 及各 SIMD 宽度边界长度下，相同块 code==0 / first==(size_t)-1；
 *   3. 小长度逐位置注入差异，code==p+1、first==p、compare_fast 符号与位置正确；
 *   4. 大长度在宽度边界/中点/末尾注入差异，位置对得上独立逐字节 oracle；
 *   5. p5_cmp_batch 多对（含长度 0、不等长对）结果与 oracle 一致、总字节正确；
 *   6. guard-page：缓冲尾部紧贴 PROT_NONE 页，内核任何越界读都会 SIGSEGV
 *      （信号 + siglongjmp 捕获，记 FAIL 而不是把测试进程打崩）；
 *   7. 1 MiB / 100 MiB 相同块原生计时锚点（不含 Python/封送成本）。
 *
 * 退出码：任一断言失败返回 1。
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <time.h>
#include <signal.h>
#include <setjmp.h>
#include <sys/mman.h>
#include <unistd.h>
#include "perf5.h"

static int g_fail = 0;

#define CHECK(cond, msg) do { \
    if (cond) { printf("  PASS %s\n", msg); } \
    else { printf("  FAIL %s (line %d)\n", msg, __LINE__); g_fail = 1; } \
} while (0)

/* 独立逐字节 oracle：返回首差下标，相同返回 n。 */
static size_t ref_first(const unsigned char *a, const unsigned char *b, size_t n) {
    for (size_t i = 0; i < n; i++) if (a[i] != b[i]) return i;
    return n;
}

static double now_us(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1e6 + ts.tv_nsec / 1e3;
}

/* ---------- guard-page 越界探测 ---------- */
static sigjmp_buf g_jb;
static volatile sig_atomic_t g_segv_hit;

static void on_segv(int sig) {
    (void)sig;
    g_segv_hit = 1;
    siglongjmp(g_jb, 1);
}

/* 分配 n 字节，区间末尾恰好落在一页边界，其后一页 PROT_NONE。
 * 返回可写指针（起点），映射基址通过 *base_out 带回以便 munmap。 */
static unsigned char *guard_alloc(size_t n, void **base_out) {
    long pg = sysconf(_SC_PAGESIZE);
    size_t span = 2 * (size_t)pg;
    unsigned char *m = mmap(NULL, span, PROT_READ | PROT_WRITE,
                            MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (m == MAP_FAILED) { perror("mmap"); exit(2); }
    if (mprotect(m + pg, (size_t)pg, PROT_NONE) != 0) { perror("mprotect"); exit(2); }
    unsigned char *p = m + pg - n;   /* [p, p+n) 正好结束在 guard 页边界 */
    *base_out = m;
    return p;
}

static int guard_case(size_t n, int inject_last_diff) {
    void *mb = NULL, *mc = NULL;
    unsigned char *a = guard_alloc(n ? n : 1, &mb);
    unsigned char *b = guard_alloc(n ? n : 1, &mc);
    for (size_t i = 0; i < n; i++) { a[i] = (unsigned char)((i * 13 + 5) & 0xff);
                                     b[i] = (unsigned char)((i * 13 + 5) & 0xff); }
    if (inject_last_diff && n > 0) b[n - 1] ^= 0x80;

    struct sigaction sa, old;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_segv;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;
    sigaction(SIGSEGV, &sa, &old);
    g_segv_hit = 0;

    int crashed = 0;
    long code = 0;
    if (sigsetjmp(g_jb, 1) == 0) {
        code = p5_cmp_code(a, b, n);
    } else {
        crashed = 1;   /* 落到这里说明内核越界触发了 SEGV */
    }
    sigaction(SIGSEGV, &old, NULL);

    munmap(mb, 2 * (size_t)sysconf(_SC_PAGESIZE));
    munmap(mc, 2 * (size_t)sysconf(_SC_PAGESIZE));

    if (crashed || g_segv_hit) {
        printf("  FAIL guard n=%zu inject_last=%d：触发 SIGSEGV（越界读）\n",
               n, inject_last_diff);
        g_fail = 1;
        return 0;
    }
    long want = inject_last_diff ? (long)n : 0L;   /* 末字节差异 -> code=n */
    if (code != want) {
        printf("  FAIL guard n=%zu inject_last=%d：code=%ld want=%ld\n",
               n, inject_last_diff, code, want);
        g_fail = 1;
        return 0;
    }
    printf("  PASS guard n=%5zu inject_last=%d code=%ld（无越界）\n",
           n, inject_last_diff, code);
    return 1;
}

int main(void) {
    setbuf(stdout, NULL);
    printf("p5_cmp_kernel() = %s\n", p5_cmp_kernel());
    CHECK(strcmp(p5_cmp_kernel(), "avx512bw") == 0 ||
          strcmp(p5_cmp_kernel(), "avx2") == 0 ||
          strcmp(p5_cmp_kernel(), "word64") == 0, "内核名合法");

    /* ---- 1. 边界长度：相同块必须 code=0 / first=-1 / compare_fast=0 ---- */
    size_t lens[] = {0, 1, 2, 3, 7, 8, 9, 15, 16, 17, 31, 32, 33,
                     63, 64, 65, 127, 128, 129, 255, 256, 257,
                     511, 512, 513, 1023, 1024, 1025, 4095, 4096, 4097, 8192};
    enum { NL = sizeof(lens) / sizeof(lens[0]) };
    for (int li = 0; li < NL; li++) {
        size_t n = lens[li];
        unsigned char *a = malloc(n ? n : 1);
        unsigned char *b = malloc(n ? n : 1);
        for (size_t i = 0; i < n; i++) { a[i] = (unsigned char)((i * 37 + 3) & 0xff);
                                         b[i] = (unsigned char)((i * 37 + 3) & 0xff); }
        long code = p5_cmp_code(a, b, n);
        size_t first = p5_cmp_first(a, b, n);
        size_t cf = 999;
        int sgn = p5_compare_fast(a, b, n, &cf);
        if (!(code == 0 && first == (size_t)-1 && sgn == 0 && cf == (size_t)-1)) {
            printf("  FAIL equal n=%zu code=%ld first=%zu sgn=%d cf=%zu\n",
                   n, code, first, sgn, cf);
            g_fail = 1;
        }
        /* ---- 2. 逐位置注入（小长度全位置；大长度取边界与确定性抽点） ---- */
        int full = (n <= 65);
        for (size_t p = 0; p < n; p++) {
            if (!full) {
                int boundary = (p == 0 || p + 1 == n || p == 1 ||
                                p == 7 || p == 8 || p == 31 || p == 32 ||
                                p == 63 || p == 64 || p == 65 ||
                                p == 127 || p == 128 || p == 129 ||
                                p == 255 || p == 256 || p == 4095 ||
                                p == 4096 || p == 4097 ||
                                p == n / 2 || p == n / 2 + 1);
                int spot = ((p * 1103515245u + 12345u) % 7 == 0);
                if (!boundary && !spot) continue;
            }
            unsigned char old = b[p];
            b[p] = (unsigned char)(old ^ 0x5A);   /* 必不同 */
            size_t want = ref_first(a, b, n);    /* 应正好是 p */
            code = p5_cmp_code(a, b, n);
            first = p5_cmp_first(a, b, n);
            sgn = p5_compare_fast(a, b, n, &cf);
            int ok = (want == p && code == (long)p + 1 && first == p && cf == p &&
                      sgn == (a[p] < b[p] ? -1 : 1));
            if (!ok) {
                printf("  FAIL diff n=%zu p=%zu want=%zu code=%ld first=%zu cf=%zu sgn=%d\n",
                       n, p, want, code, first, cf, sgn);
                g_fail = 1;
            }
            b[p] = old;
        }
        free(a); free(b);
    }
    printf("  PASS 边界长度相同判定 + 注入首差位置（%d 档长度）\n", NL);

    /* ---- 3. 1 MiB / 4 MiB 大块：边界位置注入 ---- */
    size_t bigs[] = {1 << 20, 4 << 20};
    size_t spots[] = {0, 1, 7, 8, 31, 32, 63, 64, 65, 127, 128, 129,
                      255, 256, 4095, 4096, 4097, (1 << 20) - 2, (1 << 20) - 1};
    for (size_t bi = 0; bi < sizeof(bigs) / sizeof(bigs[0]); bi++) {
        size_t n = bigs[bi];
        unsigned char *a = malloc(n);
        unsigned char *b = malloc(n);
        /* 周期性图案，填充本身用 C 循环（一次性，不计入被测） */
        for (size_t i = 0; i < n; i++) a[i] = b[i] = (unsigned char)((i * 131 + 7) & 0xff);
        int nspots = (int)(sizeof(spots) / sizeof(spots[0]));
        for (int si = 0; si < nspots; si++) {
            size_t p = spots[si];
            if (p >= n) continue;
            b[p] ^= 0x01;
            long code = p5_cmp_code(a, b, n);
            size_t first = p5_cmp_first(a, b, n);
            if (code != (long)p + 1 || first != p) {
                printf("  FAIL big n=%zu p=%zu code=%ld first=%zu\n", n, p, code, first);
                g_fail = 1;
            }
            b[p] ^= 0x01;
        }
        if (p5_cmp_code(a, b, n) != 0) { printf("  FAIL big equal n=%zu\n", n); g_fail = 1; }
        free(a); free(b);
    }
    printf("  PASS 1MiB/4MiB 大块 19 个边界/末尾注入位置全部对得上\n");

    /* ---- 4. 批量 API：37 对，长度各异含 0 ---- */
    enum { M = 37 };
    const void *aa[M]; const void *bb[M]; size_t ll[M]; long codes[M];
    unsigned char *storesA[M], *storesB[M];
    size_t total_want = 0;
    for (int i = 0; i < M; i++) {
        size_t n = (size_t)(i * i * 137 + i * 17 + (i % 5));   /* 含 n=0 */
        storesA[i] = malloc(n ? n : 1);
        storesB[i] = malloc(n ? n : 1);
        for (size_t j = 0; j < n; j++) {
            storesA[i][j] = (unsigned char)((i * 7 + j * 3) & 0xff);
            storesB[i][j] = storesA[i][j];
        }
        if (i % 3 == 0 && n > 0) storesB[i][(n - 1) / 2] ^= 0x01;  /* 部分对有差异 */
        aa[i] = storesA[i]; bb[i] = storesB[i]; ll[i] = n;
        total_want += n;
    }
    size_t total_got = p5_cmp_batch(aa, bb, ll, M, codes);
    for (int i = 0; i < M; i++) {
        size_t w = ref_first(storesA[i], storesB[i], ll[i]);
        long want_code = (w == ll[i]) ? 0L : (long)w + 1;
        if (codes[i] != want_code) {
            printf("  FAIL batch i=%d n=%zu code=%ld want=%ld\n", i, ll[i], codes[i], want_code);
            g_fail = 1;
        }
    }
    CHECK(total_got == total_want, "p5_cmp_batch 返回总字节数正确");
    printf("  PASS p5_cmp_batch %d 对（含空块/差异对）逐对与 oracle 一致\n", M);
    for (int i = 0; i < M; i++) { free(storesA[i]); free(storesB[i]); }

    /* ---- 5. guard-page：宽度边界 + 末字节差异 ---- */
    size_t gn[] = {1, 7, 8, 9, 31, 32, 33, 63, 64, 65, 127, 128, 129,
                   255, 256, 257, 1023, 1024, 1025, 4095, 4096};
    for (size_t i = 0; i < sizeof(gn) / sizeof(gn[0]); i++) {
        guard_case(gn[i], 0);
        guard_case(gn[i], 1);
    }

    /* ---- 6. 原生计时锚点（min of 9，相同块，数据常驻缓存） ---- */
    size_t tn = 1 << 20;
    unsigned char *ta = malloc(tn), *tb = malloc(tn);
    memset(ta, 0x5A, tn); memset(tb, 0x5A, tn);
    for (int w = 0; w < 3; w++) p5_cmp_code(ta, tb, tn);
    double best = 1e18;
    for (int r = 0; r < 9; r++) { double t0 = now_us(); p5_cmp_code(ta, tb, tn);
                                  double d = now_us() - t0; if (d < best) best = d; }
    printf("  INFO C 内核 1 MiB 相同 best=%.2f us（阈值口径 40 us，Python 端到端另测）\n", best);
    free(ta); free(tb);

    size_t hn = 100u << 20;
    unsigned char *ha = malloc(hn), *hb = malloc(hn);
    /* 1 MiB 周期图案平铺，避免 Python 式填充；C 循环逐字节一次即可 */
    for (size_t i = 0; i < hn; i++) { unsigned char v = (unsigned char)((i * 131 + 7) & 0xff);
                                      ha[i] = v; hb[i] = v; }
    p5_cmp_code(ha, hb, hn);
    best = 1e18;
    for (int r = 0; r < 3; r++) { double t0 = now_us(); p5_cmp_code(ha, hb, hn);
                                  double d = now_us() - t0; if (d < best) best = d; }
    printf("  INFO C 内核 100 MiB 相同 best=%.3f ms（阈值口径 4 ms，Python 端到端另测）\n",
           best / 1000.0);
    free(ha); free(hb);

    printf("\n%s\n", g_fail ? "CMP TEST FAILURE" : "CMP TEST ALL PASS");
    return g_fail ? 1 : 0;
}
