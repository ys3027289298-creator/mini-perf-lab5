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

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 \
     build/$(MODE)/test_queue build/$(MODE)/bench_queue

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c include/perf5.h | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o
	$(CC) -shared $(LDFLAGS) $< -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) -o $@

build/$(MODE)/test_queue: tests/test_queue.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) -o $@

build/$(MODE)/bench_queue: bench/bench_queue.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o $(LDFLAGS) -o $@

# WSL2 上 TSan 需要关闭 ASLR 才能初始化
TSAN_RUN := $(if $(filter tsan,$(MODE)),setarch $(shell uname -m) -R,)

test: all
	$(TSAN_RUN) ./build/$(MODE)/test_perf5
	$(TSAN_RUN) ./build/$(MODE)/test_queue

pythontest: all
	python3 -I tests/test_queue_py.py

# 四档验收（1万/10万/100万/1000万），写 artifacts/queue_acceptance.{json,md}
accept: all
	python3 -I bench/queue_acceptance.py

# C 层独立基准与硬门限
queue-bench: all
	./build/$(MODE)/bench_queue

# 服务端任务路径 + SQLite 任务表 + 前端接口的契约测试
servertest: all
	python3 -I tests/test_queue_server.py

# 旧的字节拷贝基线（perf lab 5 初始基准，保留对照）
bench: all
	python3 bench/bench.py

# 队列验收 = 主基准入口（任务七条判据）
bench-queue: accept

serve: all
	python3 -I server/queue_server.py

verify:
	./verify.sh

clean:
	rm -rf build

.PHONY: all test pythontest accept queue-bench servertest bench bench-queue serve verify clean
