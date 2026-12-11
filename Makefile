CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
# 栈快路径热循环是单趟有界搬移，单独用 -O3（在 CFLAGS 的 -O2 之后，后者生效）
FAST_OPT ?= -O3
PORT ?= 8000
CFLAGS := $(BASE)

all: build/$(MODE)/libperf5.so build/$(MODE)/test_perf5 \
     build/$(MODE)/test_stack build/$(MODE)/test_stack_alloc \
     build/$(MODE)/bench_stack

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf5.o: src/perf5.c include/perf5.h | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/p5stack.o: src/p5stack.c include/p5stack.h include/perf5.h | build/$(MODE)
	$(CC) $(CFLAGS) $(FAST_OPT) -c $< -o $@

build/$(MODE)/libperf5.so: build/$(MODE)/perf5.o build/$(MODE)/p5stack.o
	$(CC) -shared $^ -o $@

build/$(MODE)/test_perf5: tests/test_perf5.c build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf5.o -o $@

build/$(MODE)/test_stack: tests/test_stack.c build/$(MODE)/p5stack.o build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/p5stack.o build/$(MODE)/perf5.o -o $@

build/$(MODE)/test_stack_alloc: tests/test_stack_alloc.c \
        build/$(MODE)/p5stack.o build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/p5stack.o build/$(MODE)/perf5.o -o $@

build/$(MODE)/bench_stack: bench/bench_stack.c \
        build/$(MODE)/p5stack.o build/$(MODE)/perf5.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/p5stack.o build/$(MODE)/perf5.o -o $@

# C 层全部契约：基线 30 余模板 + 栈 S1-S8 + 热路径零分配拦截
ctest: all
	./build/$(MODE)/test_perf5
	./build/$(MODE)/test_stack
	./build/$(MODE)/test_stack_alloc

# 全量测试：C 契约 + Python ctypes 绑定 + 服务端/数据库/对象存储/HTTP/前端
test: ctest pythontest servertest

pythontest: all
	python3 -I tests/test_stack_py.py

servertest: all
	python3 -I tests/test_stack_server.py

# C 十档基准与硬门限 -> artifacts/stack_acceptance.json（gates/tiers）
stack-bench: all
	mkdir -p artifacts
	./build/$(MODE)/bench_stack --json artifacts/stack_acceptance.json

# Python S1-S9 验收（两次封送/300us/3ms/10x/LIFO/两成/8万-8百万各档）
# -> artifacts/stack_c_bench.json（机器）+ artifacts/stack_acceptance.md（人读）
accept: all
	mkdir -p artifacts
	python3 -I bench/stack_acceptance.py \
		--json artifacts/stack_c_bench.json \
		--md artifacts/stack_acceptance.md

# 产品路径演示：默认 SQLite + artifacts/object_store 落一批真实压弹记录
demo: all
	python3 -I bench/stack_demo.py

# 启动任务栈服务与监控台：http://127.0.0.1:$(PORT)/
serve: all
	python3 -I server/stack_server.py --port $(PORT)

# 旧的字节拷贝基线（perf lab 5 初始基准，保留对照）
bench: all
	python3 bench/bench.py

verify:
	./verify.sh

clean:
	rm -rf build

.PHONY: all test ctest pythontest servertest stack-bench accept demo serve bench verify clean
