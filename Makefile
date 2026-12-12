CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 build/$(MODE)/test_skip_level

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o
	$(CC) -shared $< -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o -o $@

build/$(MODE)/test_skip_level: tests/test_skip_level.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o -o $@

test: all
	./build/$(MODE)/test_perf5
	./build/$(MODE)/test_skip_level

skip-test: all
	./build/$(MODE)/test_skip_level

bench: all
	python3 bench/bench.py

bench-skip: all
	python3 bench/bench_skip.py

clean:
	rm -rf build

.PHONY: all test skip-test bench bench-skip clean
