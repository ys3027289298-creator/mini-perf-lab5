CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
MODE_FLAGS_plain := -O2
MODE_FLAGS_asan  := -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer
MODE_FLAGS_tsan  := -O1 -g -fsanitize=thread -fno-omit-frame-pointer
LDFLAGS_plain :=
LDFLAGS_asan  := -fsanitize=address,undefined
LDFLAGS_tsan  := -fsanitize=thread
CFLAGS := $(BASE) $(MODE_FLAGS_$(MODE)) $(EXTRA_CFLAGS)
LDFLAGS := $(LDFLAGS_$(MODE)) $(EXTRA_LDFLAGS)

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 build/$(MODE)/test_vec

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o
	$(CC) -shared $(LDFLAGS) $< -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) -o $@

build/$(MODE)/test_vec: tests/test_vec.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) -o $@

# WSL2 上 TSan 需要关闭 ASLR 才能初始化（与验收脚本同款做法）
TSAN_RUN := $(if $(filter tsan,$(MODE)),setarch $(shell uname -m) -R,)

test: all
	$(TSAN_RUN) ./build/$(MODE)/test_perf5
	$(TSAN_RUN) ./build/$(MODE)/test_vec

# 动态数组八条验收（ctypes 整批封送 + 逐档计时 + 扩容次数 + 顺序/不丢元素 + 堆占比）
accept: all
	python3 bench/vec_acceptance.py

# 旧的逐格扩容慢路径 vs 几何扩容快路径对照
vec-bench: all
	python3 bench/vec_baseline.py

bench: all
	python3 bench/bench.py

# 服务端：HTTP 接口 + SQLite 基准表 + 前端页面（python3 server/vec_server.py --port 18080）
server: all
	python3 server/vec_server.py

clean:
	rm -rf build

.PHONY: all test accept vec-bench bench server clean
