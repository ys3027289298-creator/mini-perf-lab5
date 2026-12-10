CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
ifeq ($(MODE),asan)
CFLAGS := $(BASE) -fsanitize=address,undefined -fno-omit-frame-pointer
LDFLAGS := -fsanitize=address,undefined
# ctypes 把带 ASan 的 .so 装进非 ASan 的 python，需要预加载运行时；
# 解释器自身退出不释放的分配与本库无关，关掉它的泄漏检测
ASAN_RT := $(shell $(CC) -print-file-name=libasan.so)
PY_ENV := ASAN_OPTIONS=detect_leaks=0 LD_PRELOAD=$(ASAN_RT)
else
CFLAGS := $(BASE)
LDFLAGS :=
PY_ENV :=
endif

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 build/$(MODE)/test_ring

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o
	$(CC) -shared $(LDFLAGS) $< -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o -o $@ $(LDFLAGS)

build/$(MODE)/test_ring: tests/test_ring.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o -o $@ $(LDFLAGS)

test: all
	./build/$(MODE)/test_perf5
	./build/$(MODE)/test_ring
	$(PY_ENV) python3 -I tests/test_ring_model.py

# 全量验收：C 八条判据 + ctypes 对照 + SQLite 基准表 + 环快照入对象存储
accept: all
	$(PY_ENV) python3 -I bench/ring_acceptance.py --lib build/$(MODE)/libperf5.so

bench: all
	python3 bench/bench.py

serve: all
	python3 server/ring_server.py

clean:
	rm -rf build

.PHONY: all test accept bench serve clean
