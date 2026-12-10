/* 服务端任务端到端演示：任务结束 -> 批量弹空 -> 临时文件 -> SQLite 落库 -> 报告。
 * 用法：server_task [元素数，默认 1000000] */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sqlite3.h>
#include "perf5.h"
#include "perf5_server.h"

static int verify_db(const char *db_path, size_t expect_n, int *first_val, int *last_val) {
    sqlite3 *db = 0;
    if (sqlite3_open_v2(db_path, &db, SQLITE_OPEN_READONLY, 0) != SQLITE_OK) {
        sqlite3_close(db); return 0;
    }
    sqlite3_stmt *st = 0;
    if (sqlite3_prepare_v2(db, "SELECT count(*), MIN(seq), MAX(seq) FROM tasks;",
                           -1, &st, 0) != SQLITE_OK) { sqlite3_close(db); return 0; }
    int ok = 0;
    if (sqlite3_step(st) == SQLITE_ROW) {
        size_t cnt = (size_t)sqlite3_column_int64(st, 0);
        long mn = sqlite3_column_int64(st, 1), mx = sqlite3_column_int64(st, 2);
        ok = (cnt == expect_n) && (mn == 0) && (mx == (long)expect_n - 1);
    }
    sqlite3_finalize(st);

    /* seq=0 是第一个落库的元素，必须等于原栈顶 n-1（LIFO） */
    if (ok && sqlite3_prepare_v2(db,
            "SELECT val FROM tasks ORDER BY seq ASC LIMIT 1;", -1, &st, 0) == SQLITE_OK) {
        if (sqlite3_step(st) == SQLITE_ROW) *first_val = sqlite3_column_int(st, 0);
        sqlite3_finalize(st);
    }
    if (ok && sqlite3_prepare_v2(db,
            "SELECT val FROM tasks ORDER BY seq DESC LIMIT 1;", -1, &st, 0) == SQLITE_OK) {
        if (sqlite3_step(st) == SQLITE_ROW) *last_val = sqlite3_column_int(st, 0);
        sqlite3_finalize(st);
    }
    sqlite3_close(db);
    return ok;
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    size_t n = (argc > 1) ? strtoul(argv[1], 0, 10) : 1000000;

    int *buf = malloc(n * sizeof(int));
    if (!buf) { perror("malloc"); return 2; }
    for (size_t i = 0; i < n; i++) buf[i] = (int)i;
    p5_stack s; p5_stack_init(&s, buf, n); s.n = n;

    char tmp[300], dbp[300];
    snprintf(tmp, sizeof tmp, "/tmp/p5_task_%zu.tmp", n);
    snprintf(dbp, sizeof dbp, "/tmp/p5_task_%zu.db", n);

    p5_task_report r;
    p5_task_status st = p5_task_run(&s, tmp, dbp, &r);

    printf("== 服务端任务报告（%zu 个元素）==\n", n);
    printf("状态            : %s\n", p5_task_strstatus(st));
    printf("弹出/落库元素   : %zu（drain 次数 %zu）\n", r.elements, r.chunks);
    printf("LIFO 顺序正确   : %s\n", r.order_ok ? "是" : "否");
    printf("校验和          : %ld\n", r.checksum);
    printf("临时文件字节    : %ld（成功后已删除：%s）\n",
           r.tmp_bytes, r.status == P5_TASK_OK ? "是" : "否");
    printf("仅栈弹出耗时    : %.1f us\n", r.drain_s * 1e6);
    printf("临时文件写入    : %.1f us\n", r.tmp_write_s * 1e6);
    printf("数据库写入      : %.1f us\n", r.db_s * 1e6);
    printf("端到端总耗时    : %.1f us\n", r.total_s * 1e6);
    printf("额外内存        : %d 字节定长分块（占容量 %.4f%%）\n",
           P5_TASK_CHUNK * (int)sizeof(int),
           100.0 * (P5_TASK_CHUNK * sizeof(int)) / (n * sizeof(int)));

    int first = -1, last = -1;
    int db_ok = verify_db(dbp, n, &first, &last);
    printf("数据库回查      : %s（行数=%zu, 首元素=%d 应为 %zu, 末元素=%d 应为 0）\n",
           db_ok ? "PASS" : "FAIL", n, first, n - 1, last);

    int pass = (st == P5_TASK_OK) && r.order_ok && db_ok &&
               (first == (int)n - 1) && (last == 0) && (r.elements == n);
    printf("\n任务判定：%s\n", pass ? "PASS" : "FAIL");

    free(buf);
    char aux[300];
    unlink(dbp);
    snprintf(aux, sizeof aux, "/tmp/p5_task_%zu.db-wal", n); unlink(aux);
    snprintf(aux, sizeof aux, "/tmp/p5_task_%zu.db-shm", n); unlink(aux);
    return pass ? 0 : 1;
}
