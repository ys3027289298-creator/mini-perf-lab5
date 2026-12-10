CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)
LDLIBS_SQLITE := -lsqlite3

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 build/$(MODE)/bench_stack build/$(MODE)/server_task

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/perf5_server.o: src/perf5_server.c include/perf5_server.h | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o
	$(CC) -shared $< -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o -o $@

build/$(MODE)/bench_stack: bench/bench_stack.c build/$(MODE)/perf5.o build/$(MODE)/perf5_server.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o build/$(MODE)/perf5_server.o -o $@ $(LDLIBS_SQLITE)

build/$(MODE)/server_task: bench/server_task.c build/$(MODE)/perf5.o build/$(MODE)/perf5_server.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o build/$(MODE)/perf5_server.o -o $@ $(LDLIBS_SQLITE)

test: all
	./build/$(MODE)/test_perf5
	./build/$(MODE)/bench_stack
	./build/$(MODE)/server_task 1000000

bench: all
	./build/$(MODE)/bench_stack
	./build/$(MODE)/server_task 1000000
	python3 bench/bench_stack.py
	python3 bench/bench.py

clean:
	rm -rf build

.PHONY: all test bench clean
