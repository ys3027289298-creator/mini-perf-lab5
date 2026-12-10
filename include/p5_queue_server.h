#ifndef P5_QUEUE_SERVER_H
#define P5_QUEUE_SERVER_H
#include <stddef.h>
#include "p5deque.h"

/*
 * 服务端任务：任务从服务端进来先排队（p5_deque），任务结束时按 FIFO
 * 弹空，中间结果先落临时文件（16 字节头 + 原始 int32），再读回写入
 * SQLite，产出分段计时与校验报告。
 *
 * 弹出走 p5_deque_pop_batch 批量快路径，每块 P5_DEQUE_WINDOW 个 int
 * （8 KiB，常驻 L1），额外内存与队列容量无关、恒定一块。
 */

typedef enum {
    P5_TASK_OK = 0,
    P5_TASK_OPEN_FAIL = 1,
    P5_TASK_WRITE_FAIL = 2,
    P5_TASK_DB_FAIL = 3,
} p5_task_status;

typedef struct {
    size_t elements;        /* 弹出并落库的元素总数 */
    size_t chunks;          /* 批量出队次数 */
    double drain_s;         /* 仅队列弹出路径的累计耗时 */
    double tmp_write_s;     /* 临时文件写入累计耗时 */
    double db_s;            /* 数据库写入累计耗时 */
    double total_s;         /* 端到端总耗时 */
    long   tmp_bytes;       /* 临时文件字节数（含头），-1 表示未生成 */
    long   checksum;        /* 按 FIFO 消费顺序累加的校验和 */
    int    order_ok;        /* 消费顺序与逐个 pop 的 FIFO 完全一致 */
    int    empty_fails;     /* 弹空后再弹是否返回失败（0 元素） */
    p5_task_status status;
    char   tmp_path[256];
    char   db_path[256];
} p5_task_report;

/* tmp_path / db_path 传 NULL 时用 /tmp 下默认路径。
 * 成功入库后临时文件删除；失败时保留临时文件以便排查。 */
p5_task_status p5_task_run(p5_deque *q, const char *tmp_path,
                           const char *db_path, p5_task_report *rep);

const char *p5_task_strstatus(p5_task_status st);

#endif
