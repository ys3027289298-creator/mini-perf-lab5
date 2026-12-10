#ifndef P5IDX_H
#define P5IDX_H

/*
 * p5idx —— 服务端键查询索引：紧凑有序数组 + 二分查找
 *
 * 场景：一批键从数据库读入连续数组，构建一次索引；请求进来逐条查询，
 * 命中则回传结果，未命中返回假。旧路径是数组二叉搜索树（p5_tree 那类
 * 插入序节点），键按数据库顺序插入后容易退化成链，万键单次约 4 微秒，
 * 十万键耗时再涨约八倍。
 *
 * 本模块的设计取舍：
 *  - 构建 = 对调用方拥有的键数组原地排序（introsort，O(n log n)，零堆分配）；
 *    排序后数组就是索引本体，不复制、不建节点、不哈希，库侧堆峰值为 0；
 *  - 查询 = 有序数组上的下界二分，O(log n)，每步只读连续内存，缓存友好；
 *  - 精确相等语义：没有哈希冲突、没有布隆式假阳性，插过的键必命中，
 *    没插过的键必返回 0；
 *  - 键类型固定 int64_t（数据库 BIGINT、Python int 全范围；负数与
 *    INT64_MIN/INT64_MAX 均正确）；可选并行值数组随键一起重排，
 *    命中后按位置取回，值数据仍由调用方持有。
 *
 * 另有 p5_idx_* 自持有包装（库内复制一份键），供 ctypes/脚本等需要
 * 对象生命周期的场景使用；服务热路径推荐零分配的 p5_sidx_* / p5_sorted_*。
 */

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---------- 原地排序（构建索引） ---------- */

/* 对 keys[0..n) 按有符号 int64 升序原地排序；重复键保持相邻。零堆分配。 */
void p5_keys_sort(int64_t *keys, size_t n);

/*
 * 键值成对排序：keys 与 vals 是等长并行数组，排序键时把对应 vals 一起
 * 交换。vals 可为 NULL（等价于 p5_keys_sort）。排序后 vals[i] 属于 keys[i]。
 */
void p5_kv_sort(int64_t *keys, int64_t *vals, size_t n);

/* ---------- 已排序数组上的查询（扁平热路径） ---------- */

/*
 * 返回 key 在升序 keys[0..n) 中的下界位置 i（第一个 >= key 的位置）；
 * 若所有键都小于 key，返回 n。命中判定再比一次 keys[i] == key。
 */
size_t p5_sorted_lb(const int64_t *keys, size_t n, int64_t key);

/* 成员查询：插过的键返回 1，未插过返回 0。 */
int p5_sorted_has(const int64_t *keys, size_t n, int64_t key);

/*
 * 键值查询：vals 可为 NULL。命中时返回 1；若 out_val 非空且 vals 非空，
 * 把该位置的值写入 *out_val。未命中返回 0 且不改写 *out_val。
 */
int p5_sorted_get(const int64_t *keys, const int64_t *vals, size_t n,
                  int64_t key, int64_t *out_val);

/* ---------- 结构体包装（C 调用方） ---------- */

typedef struct {
    int64_t *keys;   /* 升序键数组（调用方所有；init 时原地排序） */
    int64_t *vals;   /* 可选并行值数组，可为 NULL */
    size_t n;
} p5_sidx;

/* 用调用方数组初始化索引：就地排序 keys（vals 非空则同步重排）。不持有内存。 */
void p5_sidx_init(p5_sidx *idx, int64_t *keys, size_t n, int64_t *vals);

int  p5_sidx_has(const p5_sidx *idx, int64_t key);
int  p5_sidx_get(const p5_sidx *idx, int64_t key, int64_t *out_val);

/* ---------- 自持有索引（库内复制，供绑定/脚本使用） ---------- */

typedef struct {
    int64_t *keys;   /* 库内 malloc 的升序键副本 */
    int64_t *vals;   /* 库内 malloc 的值副本；未提供值时为 NULL */
    size_t n;
} p5_idx;

/*
 * 从原始键（及可选值）构建自持有索引：复制后排序。
 * 成功返回 0；n==0 也合法（空索引，查询恒未命中）；分配失败返回 -1。
 * 用完必须 p5_idx_free。
 */
int   p5_idx_build(p5_idx *t, const int64_t *keys, const int64_t *vals, size_t n);
int   p5_idx_has(const p5_idx *t, int64_t key);
int   p5_idx_get(const p5_idx *t, int64_t key, int64_t *out_val);
void  p5_idx_free(p5_idx *t);

/*
 * C 热路径计时助手：对已排序键数组连续跑 rounds 轮、每轮 nq 次查询
 * （queries 长度至少 nq），返回每次查询平均纳秒数
 * （总耗时 / (rounds*nq)，CLOCK_MONOTONIC）。checksum 累加命中结果，
 * 防止编译器把查询优化掉；可为 NULL。供 ctypes/Python 侧取纯 C 耗时。
 */
double p5_sidx_bench_has(const int64_t *keys, size_t n,
                         const int64_t *queries, size_t nq,
                         int rounds, uint64_t *checksum);

/* 自持有索引版本，语义同 p5_sidx_bench_has。 */
double p5_idx_bench_has(const p5_idx *t, const int64_t *queries, size_t nq,
                        int rounds, uint64_t *checksum);

#ifdef __cplusplus
}
#endif

#endif /* P5IDX_H */
