CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
MODE_FLAGS_plain := -O2
MODE_FLAGS_asan  := -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer
MODE_FLAGS_tsan  := -O1 -g -fsanitize=thread -fno-omit-frame-pointer
LDFLAGS_plain :=
LDFLAGS_asan  := -fsanitize=address,undefined
LDFLAGS_tsan  := -fsanitize=thread
CFLAGS := $(BASE) $(MODE_FLAGS_$(MODE))
LDFLAGS := $(LDFLAGS_$(MODE))

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 build/$(MODE)/test_vecget

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o
	$(CC) -shared $(LDFLAGS) $< -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) -o $@

# 按下标取值的五条判据（C 原生计时 + 正确性 + 越界/整批差分）
build/$(MODE)/test_vecget: tests/test_vecget.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) -o $@

# WSL2 上 TSan 需要关闭 ASLR 才能初始化（与其它 lab 分支同款做法）
TSAN_RUN := $(if $(filter tsan,$(MODE)),setarch $(shell uname -m) -R,)

test: all
	$(TSAN_RUN) ./build/$(MODE)/test_perf5
	$(TSAN_RUN) ./build/$(MODE)/test_vecget

# 按下标取值验收：C 契约 + ctypes 端到端 + 四档计时 + JSON 报告
accept: all
	mkdir -p artifacts
	python3 -I bench/vecget_acceptance.py

bench: all
	python3 bench/bench.py

clean:
	rm -rf build

.PHONY: all test accept bench clean
