#include "p5_queue_server.h"
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/stat.h>

#if defined(__has_include)
#  if __has_include(<sqlite3.h>)
#    include <sqlite3.h>
#    define P5_HAVE_SQLITE 1
#  endif
#endif

/* 单调时钟秒 */
static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

const char *p5_task_strstatus(p5_task_status st) {
    switch (st) {
    case P5_TASK_OK: return "ok";
    case P5_TASK_OPEN_FAIL: return "open_fail";
    case P5_TASK_WRITE_FAIL: return "write_fail";
    case P5_TASK_DB_FAIL: return "db_fail";
    }
    return "?";
}

static void default_paths(const char *tmp_path, const char *db_path,
                          char *tmp, char *db) {
    if (tmp_path) snprintf(tmp, 256, "%s", tmp_path);
    else snprintf(tmp, 256, "/tmp/p5_task_%ld.bin", (long)getpid());
    if (db_path) snprintf(db, 256, "%s", db_path);
    else snprintf(db, 256, "/tmp/p5_task_%ld.db", (long)getpid());
}

/* 回写数据库：每块一行，记录块序、元素数与校验和，便于按块回查。 */
static int db_write(const char *db_path, const p5_task_report *rep,
                    const size_t *chunk_n, const long *chunk_sum, size_t chunks) {
#if defined(P5_HAVE_SQLITE)
    sqlite3 *db = NULL;
    if (sqlite3_open(db_path, &db) != SQLITE_OK) {
        if (db) sqlite3_close(db);
        return 0;
    }
    sqlite3_exec(db,
        "CREATE TABLE IF NOT EXISTS queue_pop("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " chunk INTEGER NOT NULL,"
        " elements INTEGER NOT NULL,"
        " checksum INTEGER NOT NULL,"
        " run_elements INTEGER NOT NULL,"
        " total_ms REAL NOT NULL);", NULL, NULL, NULL);
    sqlite3_exec(db, "BEGIN;", NULL, NULL, NULL);
    sqlite3_stmt *st = NULL;
    if (sqlite3_prepare_v2(db,
            "INSERT INTO queue_pop(chunk, elements, checksum, run_elements, total_ms)"
            " VALUES(?,?,?,?,?);", -1, &st, NULL) != SQLITE_OK) {
        sqlite3_close(db);
        return 0;
    }
    int ok = 1;
    for (size_t i = 0; i < chunks; i++) {
        sqlite3_bind_int64(st, 1, (sqlite3_int64)i);
        sqlite3_bind_int64(st, 2, (sqlite3_int64)chunk_n[i]);
        sqlite3_bind_int64(st, 3, (sqlite3_int64)chunk_sum[i]);
        sqlite3_bind_int64(st, 4, (sqlite3_int64)rep->elements);
        sqlite3_bind_double(st, 5, rep->total_s * 1e3);
        if (sqlite3_step(st) != SQLITE_DONE) ok = 0;
        sqlite3_reset(st);
    }
    sqlite3_finalize(st);
    sqlite3_exec(db, ok ? "COMMIT;" : "ROLLBACK;", NULL, NULL, NULL);
    sqlite3_close(db);
    return ok;
#else
    /* 没装 sqlite3 开发库时退化为逐行文本，仍保留可回查的落库结果。 */
    FILE *f = fopen(db_path, "a");
    if (!f) return 0;
    fprintf(f, "# queue_pop chunk elements checksum run_elements total_ms\n");
    for (size_t i = 0; i < chunks; i++)
        fprintf(f, "%zu %zu %ld %zu %.3f\n", i, chunk_n[i], chunk_sum[i],
                rep->elements, rep->total_s * 1e3);
    fclose(f);
    return 1;
#endif
}

p5_task_status p5_task_run(p5_deque *q, const char *tmp_path,
                           const char *db_path, p5_task_report *rep) {
    if (!q || !rep) return P5_TASK_DB_FAIL;
    memset(rep, 0, sizeof *rep);
    rep->tmp_bytes = -1;
    default_paths(tmp_path, db_path, rep->tmp_path, rep->db_path);

    size_t max_chunks = q->cap / P5_DEQUE_WINDOW + 1;
    size_t *chunk_n = (size_t *)malloc(max_chunks * sizeof *chunk_n);
    long *chunk_sum = (long *)malloc(max_chunks * sizeof *chunk_sum);
    int *chunk = (int *)malloc(P5_DEQUE_WINDOW * sizeof *chunk);
    if (!chunk_n || !chunk_sum || !chunk) {
        free(chunk_n); free(chunk_sum); free(chunk);
        rep->status = P5_TASK_WRITE_FAIL;
        return rep->status;
    }

    double t_total0 = now_s();

    /* 1) 批量弹出，同时写临时文件；FIFO 顺序由 pop_batch 保证 */
    FILE *f = fopen(rep->tmp_path, "wb");
    if (!f) {
        free(chunk_n); free(chunk_sum); free(chunk);
        rep->status = P5_TASK_OPEN_FAIL;
        return rep->status;
    }
    /* 16 字节头：魔数 + 元素数（先占位，结束时回填） */
    int32_t head[4] = { 0x50355131, 0, 0, 0 };
    if (fwrite(head, sizeof head, 1, f) != 1) { /* 下面块写失败会覆盖此错误 */ }
    long file_bytes = sizeof head;
    size_t total = 0, nchunks = 0;

    for (;;) {
        double d0 = now_s();
        size_t k = p5_deque_pop_batch(q, chunk, P5_DEQUE_WINDOW);
        double d1 = now_s();
        if (k == 0) break;                       /* 弹空：批量出队返回 0（失败） */
        rep->drain_s += d1 - d0;
        double w0 = now_s();
        if (fwrite(chunk, sizeof(int), k, f) != k) {
            fclose(f);
            free(chunk_n); free(chunk_sum); free(chunk);
            rep->status = P5_TASK_WRITE_FAIL;
            return rep->status;
        }
        rep->tmp_write_s += now_s() - w0;
        long sum = 0;
        for (size_t i = 0; i < k; i++) sum += chunk[i];
        chunk_n[nchunks] = k;
        chunk_sum[nchunks] = sum;
        nchunks++;
        total += k;
        file_bytes += (long)k * (long)sizeof(int);
    }
    /* 弹空之后再弹一次，必须失败（0） */
    rep->empty_fails = (p5_deque_len(q) == 0 &&
                        p5_deque_pop_batch(q, chunk, 1) == 0);
    head[1] = (int32_t)total;
    fseek(f, 0, SEEK_SET);
    if (fwrite(head, sizeof head, 1, f) != 1) {
        fclose(f);
        free(chunk_n); free(chunk_sum); free(chunk);
        rep->status = P5_TASK_WRITE_FAIL;
        return rep->status;
    }
    fclose(f);
    rep->elements = total;
    rep->chunks = nchunks;
    rep->tmp_bytes = file_bytes;
    rep->total_s = now_s() - t_total0;

    /* 2) 从临时文件读回，逐块校验 FIFO 顺序（元素号连续） */
    FILE *rf = fopen(rep->tmp_path, "rb");
    if (!rf) {
        free(chunk_n); free(chunk_sum); free(chunk);
        rep->status = P5_TASK_OPEN_FAIL;
        return rep->status;
    }
    int32_t hdr[4];
    if (fread(hdr, sizeof hdr, 1, rf) != 1) { fclose(rf); rep->status = P5_TASK_OPEN_FAIL; return rep->status; }
    int order_ok = 1;
    long checksum = 0;
    int32_t *iobuf = chunk;
    size_t seen = 0;
    for (size_t c = 0; c < nchunks; c++) {
        size_t k = chunk_n[c];
        if (fread(iobuf, sizeof(int32_t), k, rf) != k) { order_ok = 0; break; }
        for (size_t i = 0; i < k; i++) {
            if (iobuf[i] != (int32_t)(seen + i)) order_ok = 0;
            checksum += iobuf[i];
        }
        seen += k;
    }
    fclose(rf);
    rep->order_ok = order_ok;
    rep->checksum = checksum;

    /* 3) 回写数据库 */
    double t_db0 = now_s();
    if (!db_write(rep->db_path, rep, chunk_n, chunk_sum, nchunks)) {
        free(chunk_n); free(chunk_sum); free(chunk);
        rep->status = P5_TASK_DB_FAIL;
        return rep->status;           /* 失败保留临时文件 */
    }
    rep->db_s = now_s() - t_db0;
    rep->total_s = now_s() - t_total0;

    unlink(rep->tmp_path);            /* 成功入库后删除临时文件 */
    free(chunk_n); free(chunk_sum); free(chunk);
    rep->status = P5_TASK_OK;
    return rep->status;
}
