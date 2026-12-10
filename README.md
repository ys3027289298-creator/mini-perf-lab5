# mini-perf-lab5

内存与容器，二十个慢实现 + ctypes 绑定 + 基线。

```
make test
make bench
```

## 链式哈希（p5_hash）

动态扩容的两级链式哈希，供服务端索引路径使用：

- fmix32 雪崩混合 + 2 的幂桶掩码，键均匀分布（64 的倍数、负数键均不塌缩）
- 负载因子到 1.0 桶数翻倍重挂；节点池几何扩容，节点以整数下标串联，`realloc` 移动后引用不失效
- 同键重复插入只占一条（命中即更新值）；删除摘链并回收槽位供复用
- `p5_hash_init_cap` 指定初始容量（向上取 2 的幂，最小 64）；`p5_hash_destroy` 释放，定时重建直接弃旧表建新表

测试：

```
make test                       # C 全量 + Python 绑定冒烟
make test MODE=asan \
  CFLAGS="... -fsanitize=address,undefined"   # 内存与 UB 检查
./build/plain/test_hash         # 验收项：万键不丢 / 去重 / 删除 / 负数键 /
                                # 50ns 查询 / 十万键 / 64..1M 逐档容量 / 重建
```
