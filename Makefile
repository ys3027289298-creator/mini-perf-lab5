CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
MODE_FLAGS_plain := -O2
MODE_FLAGS_asan  := -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer
LDFLAGS_plain :=
LDFLAGS_asan  := -fsanitize=address,undefined
CFLAGS := $(BASE) $(MODE_FLAGS_$(MODE))
LDFLAGS := $(LDFLAGS_$(MODE))

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 build/$(MODE)/test_bitcount

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o
	$(CC) -shared $(LDFLAGS) $< -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) -o $@

build/$(MODE)/test_bitcount: tests/test_bitcount.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) -o $@

test: all
	./build/$(MODE)/test_perf5
	./build/$(MODE)/test_bitcount

# 位统计验收：C 契约 + ctypes 整批封送 + 逐档放大 + 落基准表
accept: all
	mkdir -p artifacts
	python3 -I bench/bitcount_acceptance.py

# 旧慢路径（逐位）vs 分组快路径：复现 24us/组 -> 单组纳秒级
bit-bench: all
	python3 -I bench/bitcount_baseline.py

bench: all
	python3 bench/bench.py

# HTTP 接口 + SQLite 核对表 + 前端（默认 127.0.0.1:18084）
server: all
	python3 -I server/bit_server.py --port 18084

clean:
	rm -rf build

.PHONY: all test accept bit-bench bench server clean
