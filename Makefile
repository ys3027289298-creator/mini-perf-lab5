CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
PORT ?= 8765
CFLAGS := $(BASE)

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 build/$(MODE)/test_lookup

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/p5idx.o: src/p5idx.c include/p5idx.h | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o build/$(MODE)/p5idx.o
	$(CC) -shared $^ -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o -o $@

# 验收程序直接包含 src/p5idx.c（带 malloc 跟踪），不链接 p5idx.o
build/$(MODE)/test_lookup: tests/test_lookup.c src/p5idx.c include/p5idx.h | build/$(MODE)
	$(CC) $(CFLAGS) $< -o $@

test: all
	./build/$(MODE)/test_perf5
	mkdir -p artifacts
	./build/$(MODE)/test_lookup --json artifacts/lookup_acceptance.json
	python3 -I tests/test_lookup_py.py

# 完整验收：C 六条判据 + ctypes 服务路径证据
acceptance: all
	mkdir -p artifacts
	./build/$(MODE)/test_lookup --json artifacts/lookup_acceptance.json
	python3 -I bench/lookup_acceptance.py

bench: all
	python3 bench/bench.py

bench-lookup: acceptance

# 服务路径演示（常驻；端口可用 make serve PORT=xxxx 覆盖）
serve: all
	python3 -I server/lookup_server.py --port $(PORT)

clean:
	rm -rf build

.PHONY: all test acceptance bench bench-lookup serve clean
