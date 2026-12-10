CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
CFLAGS := $(BASE)

MODE ?= plain
BUILD := build/$(MODE)

PERF5_OBJ := $(BUILD)/perf5.o
P5CMP_OBJ  := $(BUILD)/p5cmp.o
LIB := $(BUILD)/libperf5.so
SMOKE := $(BUILD)/test_perf5
CMP_TEST := $(BUILD)/test_p5cmp
CMP_ALLOC := $(BUILD)/test_p5cmp_alloc

all: $(LIB) $(SMOKE) $(CMP_TEST) $(CMP_ALLOC)

$(BUILD):
	mkdir -p $(BUILD)

$(PERF5_OBJ): src/perf5.c | $(BUILD)
	$(CC) $(CFLAGS) -c $< -o $@

$(P5CMP_OBJ): src/p5cmp.c | $(BUILD)
	$(CC) $(CFLAGS) -c $< -o $@

$(LIB): $(PERF5_OBJ) $(P5CMP_OBJ)
	$(CC) -shared $(PERF5_OBJ) $(P5CMP_OBJ) -o $@

$(SMOKE): tests/test_perf5.c $(PERF5_OBJ) | $(BUILD)
	$(CC) $(CFLAGS) $< $(PERF5_OBJ) -o $@

$(CMP_TEST): tests/test_p5cmp.c $(P5CMP_OBJ) | $(BUILD)
	$(CC) $(CFLAGS) $< $(P5CMP_OBJ) -o $@

$(CMP_ALLOC): tests/test_p5cmp_alloc.c $(P5CMP_OBJ) | $(BUILD)
	$(CC) $(CFLAGS) $< $(P5CMP_OBJ) -o $@

# C 层：原有冒烟 + 快比正确性/首差/guard-page + 零分配拦截
test: all
	./$(SMOKE)
	./$(CMP_TEST)
	./$(CMP_ALLOC)

# Python 层：绑定契约 / oracle / 封送计数 / DB / HTTP 接口
test-py: all
	python3 tests/test_compare_py.py
	python3 tests/test_server.py

# 原有实验室基线
bench: all
	python3 bench/bench.py

# 字节快比八条验收（阈值不达标退出码 1，结果落 bench/compare.db）
accept: all
	python3 bench/bench_compare.py

bench-cmp: accept

# 定时任务按批汇总：读基准表，写 compare_rollup
rollup:
	python3 bench/rollup.py

report:
	python3 bench/rollup.py --json

serve: all
	python3 server/app.py

# 一键验收：C 测试 + Python 契约/接口 + 八条阈值基准 + 按批汇总
check: test test-py accept rollup
	@echo ""
	@echo "================ make check 全部通过 ================"

clean:
	rm -rf build

.PHONY: all test test-py bench accept bench-cmp rollup report serve check clean
