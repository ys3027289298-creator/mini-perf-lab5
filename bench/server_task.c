#include "p5_queue_server.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* 端到端服务任务：入队 n 个 -> 批量弹空 -> 临时文件 -> 回写数据库。 */

static size_t next_pow2(size_t n) {
    size_t c = 1;
    while (c < n) c <<= 1;
    return c;
}

int main(int argc, char **argv) {
    size_t n = argc > 1 ? (size_t)strtoull(argv[1], NULL, 10) : 1000000;
    const char *db = argc > 2 ? argv[2] : NULL;
    size_t cap = next_pow2(n ? n : 1);
    int *buf = (int *)malloc(cap * sizeof(int));
    if (!buf) return 1;
    p5_deque q;
    p5_deque_init(&q, buf, cap);
    for (size_t i = 0; i < n; i++) p5_deque_push(&q, (int)i);

    p5_task_report rep;
    p5_task_status st = p5_task_run(&q, NULL, db, &rep);
    printf("任务 n=%zu 状态=%s\n", n, p5_task_strstatus(st));
    printf("  弹出并落库=%zu 块数=%zu 临时文件=%ld 字节\n",
           rep.elements, rep.chunks, rep.tmp_bytes);
    printf("  FIFO 顺序=%s 弹空失败=%s 校验和=%ld\n",
           rep.order_ok ? "是" : "否", rep.empty_fails ? "是" : "否", rep.checksum);
    printf("  耗时：弹出 %.2f us 临时写 %.2f ms 入库 %.2f ms 总计 %.2f ms\n",
           rep.drain_s * 1e6, rep.tmp_write_s * 1e3, rep.db_s * 1e3,
           rep.total_s * 1e3);
    printf("  数据库=%s\n", rep.db_path);
    int ok = st == P5_TASK_OK && rep.elements == n && rep.order_ok &&
             rep.empty_fails && p5_deque_len(&q) == 0;
    printf("%s\n", ok ? "SERVER TASK PASSED" : "SERVER TASK FAILED");
    free(buf);
    return ok ? 0 : 1;
}
