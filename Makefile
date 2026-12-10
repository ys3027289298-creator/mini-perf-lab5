CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
ifeq ($(MODE),asan)
CFLAGS := $(BASE) -fsanitize=address,undefined -fno-omit-frame-pointer
LDFLAGS := -fsanitize=address,undefined
# ctypes 把带 ASan 的 .so 装进非 ASan 的 python，需要预加载运行时；
# 解释器自身退出不释放的分配与本库无关，关掉它的泄漏检测
ASAN_RT := $(shell $(CC) -print-file-name=libasan.so)
PY_TEST := ASAN_OPTIONS=detect_leaks=0 LD_PRELOAD=$(ASAN_RT) python3 -I tests/test_pool.py
else
CFLAGS := $(BASE)
LDFLAGS :=
PY_TEST := python3 -I tests/test_pool.py
endif

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 build/$(MODE)/test_pool

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o
	$(CC) -shared $(LDFLAGS) $< -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o -o $@ $(LDFLAGS)

build/$(MODE)/test_pool: tests/test_pool.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o -o $@ $(LDFLAGS)

test: all
	./build/$(MODE)/test_perf5
	./build/$(MODE)/test_pool
	$(PY_TEST)

bench: all
	python3 bench/bench.py

clean:
	rm -rf build

.PHONY: all test bench clean
