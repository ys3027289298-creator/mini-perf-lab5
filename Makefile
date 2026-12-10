CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
MODE_FLAGS_plain :=
MODE_FLAGS_asan  := -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer
MODE_FLAGS_tsan  := -O1 -g -fsanitize=thread -fno-omit-frame-pointer
LDFLAGS_plain :=
LDFLAGS_asan  := -fsanitize=address,undefined
LDFLAGS_tsan  := -fsanitize=thread
CFLAGS := $(BASE) $(MODE_FLAGS_$(MODE))
LDFLAGS := $(LDFLAGS_$(MODE))

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 build/$(MODE)/test_lru build/$(MODE)/lru_bench

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o
	$(CC) -shared $(LDFLAGS) $< -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) -o $@

# 链接 --wrap 统计分配次数：验证 get/put 运行期不分配。
build/$(MODE)/test_lru: tests/test_lru.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) \
	  -Wl,--wrap=malloc,--wrap=calloc,--wrap=realloc -o $@

build/$(MODE)/lru_bench: bench/lru_bench.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) -o $@

# WSL2 上 TSan 需要关闭 ASLR 才能初始化
TSAN_RUN := $(if $(filter tsan,$(MODE)),setarch $(shell uname -m) -R,)

test: all
	$(TSAN_RUN) ./build/$(MODE)/test_perf5
	$(TSAN_RUN) ./build/$(MODE)/test_lru
	python3 -I tests/test_lru_py.py
	python3 -I tests/test_server_smoke.py

# LRU 验收：逐条判据 + 前后对照 + 机器报告，并落基准表
accept: all
	python3 bench/lru_acceptance.py

# 旧线性扫描 vs 新哈希 + 链表 对照（含 32 -> 32000 的 40 倍退化复现）
lru-bench: all
	python3 bench/lru_baseline.py

bench: all
	python3 bench/bench.py

# 服务端：会话读取路径 + SQLite 会话表 + 前端
serve: all
	python3 server/lru_server.py

clean:
	rm -rf build

.PHONY: all test accept lru-bench bench serve clean
