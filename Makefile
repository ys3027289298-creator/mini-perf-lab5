CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)
# 有 sqlite3 开发库就链它（服务任务回写数据库），没有则退化到文本落库
HAVE_SQLITE3 := $(shell echo '\#include <sqlite3.h>' | $(CC) -E -x c - >/dev/null 2>&1 && echo 1)
ifeq ($(HAVE_SQLITE3),1)
LDLIBS_SQLITE := -lsqlite3
endif

OBJS := build/$(MODE)/perf5.o build/$(MODE)/p5deque.o build/$(MODE)/p5_queue_server.o

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 build/$(MODE)/test_queue \
     build/$(MODE)/bench_queue build/$(MODE)/server_task

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/p5deque.o: src/p5deque.c include/p5deque.h | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/p5_queue_server.o: src/p5_queue_server.c include/p5_queue_server.h include/p5deque.h | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o build/$(MODE)/p5deque.o
	$(CC) -shared $^ -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o -o $@

build/$(MODE)/test_queue: tests/test_queue.c build/$(MODE)/p5deque.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/p5deque.o -o $@

build/$(MODE)/bench_queue: bench/bench_queue.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@ $(LDLIBS_SQLITE)

build/$(MODE)/server_task: bench/server_task.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@ $(LDLIBS_SQLITE)

test: all
	./build/$(MODE)/test_perf5
	./build/$(MODE)/test_queue
	python3 tests/test_queue_py.py

accept: all
	python3 bench/queue_acceptance.py

bench: all
	./build/$(MODE)/bench_queue
	./build/$(MODE)/server_task 1000000
	python3 bench/bench.py
	python3 bench/bench_queue.py

serve: all
	python3 server/queue_server.py

clean:
	rm -rf build

.PHONY: all test accept bench serve clean
