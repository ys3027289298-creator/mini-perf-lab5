#ifndef PERF5_SERVER_H
#define PERF5_SERVER_H
#include <stddef.h>
#include "perf5.h"

/*
 * 服务端任务：任务结束时把任务栈弹空，中间结果先落临时文件，
 * 再从临时文件读回、按 LIFO 顺序写入数据库，最后产出统计报告。
 *
 * 弹出走 p5_stack_drain 批量快路径，每块 P5_TASK_CHUNK 个 int
 * （32 KiB，常驻 L1/L2），整个任务额外内存与栈容量无关、恒定一块。
 */
#define P5_TASK_CHUNK 8192

typedef enum {
    P5_TASK_OK = 0,
    P5_TASK_OPEN_FAIL = 1,
    P5_TASK_WRITE_FAIL = 2,
    P5_TASK_DB_FAIL = 3,
} p5_task_status;

typedef struct {
    size_t elements;        /* 弹出并落库的元素总数 */
    size_t chunks;          /* drain（批量弹出）次数 */
    double drain_s;         /* 仅栈弹出路径的累计耗时 */
    double tmp_write_s;     /* 临时文件写入累计耗时 */
    double db_s;            /* 数据库写入累计耗时 */
    double total_s;         /* 端到端总耗时 */
    long   tmp_bytes;       /* 临时文件字节数（含头），-1 表示未生成 */
    long   checksum;        /* 按 LIFO 消费顺序累加的校验和 */
    int    order_ok;        /* 消费顺序与逐个 pop 的 LIFO 完全一致 */
    p5_task_status status;
    char   tmp_path[256];
    char   db_path[256];
} p5_task_report;

/* tmp_path / db_path 传 NULL 时用 /tmp 下默认路径。
 * 成功入库后临时文件删除；失败时保留临时文件以便排查。 */
p5_task_status p5_task_run(p5_stack *s, const char *tmp_path,
                           const char *db_path, p5_task_report *rep);

const char *p5_task_strstatus(p5_task_status st);

#endif
