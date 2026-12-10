#define _POSIX_C_SOURCE 200809L
#include "perf5_server.h"

#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sqlite3.h>

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

const char *p5_task_strstatus(p5_task_status st) {
    switch (st) {
        case P5_TASK_OK:         return "ok";
        case P5_TASK_OPEN_FAIL: return "open-fail";
        case P5_TASK_WRITE_FAIL:return "write-fail";
        case P5_TASK_DB_FAIL:   return "db-fail";
    }
    return "unknown";
}

/* 临时文件：16 字节头（magic + 元素数），其后为原始 little-endian int32 块 */
static const char TMP_MAGIC[8] = {'P','5','T','A','S','K','1','\0'};

static int write_all(int fd, const void *buf, size_t n) {
    const unsigned char *p = (const unsigned char *)buf;
    while (n) {
        ssize_t w = write(fd, p, n);
        if (w <= 0) return 0;
        p += (size_t)w; n -= (size_t)w;
    }
    return 1;
}
static int read_all(int fd, void *buf, size_t n) {
    unsigned char *p = (unsigned char *)buf;
    while (n) {
        ssize_t r = read(fd, p, n);
        if (r <= 0) return 0;
        p += (size_t)r; n -= (size_t)r;
    }
    return 1;
}

p5_task_status p5_task_run(p5_stack *s, const char *tmp_path,
                           const char *db_path, p5_task_report *rep) {
    memset(rep, 0, sizeof *rep);
    rep->tmp_bytes = -1;
    rep->status = P5_TASK_OK;
    if (!tmp_path) tmp_path = "/tmp/p5_task_tmp.bin";
    if (!db_path)  db_path  = "/tmp/p5_task.db";
    snprintf(rep->tmp_path, sizeof rep->tmp_path, "%s", tmp_path);
    snprintf(rep->db_path,  sizeof rep->db_path,  "%s", db_path);

    int chunk[P5_TASK_CHUNK];                 /* 唯一的大块额外内存：32 KiB */
    int first_top = 0, have_top = (s->n > 0) && p5_stack_peek(s, &first_top);
    double t_total = now_s();

    /* ---- 阶段 1：任务结束，弹空任务栈，中间结果落临时文件 ---- */
    int fd = open(tmp_path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) { rep->status = P5_TASK_OPEN_FAIL; return rep->status; }

    unsigned long long total = 0, nchunks = 0;
    long checksum = 0;
    int order_ok = 1, first_consumed = 1;
    long expect = (long)first_top;

    unsigned long long hdr_count = 0;
    if (!write_all(fd, TMP_MAGIC, 8) || !write_all(fd, &hdr_count, 8)) {
        close(fd); rep->status = P5_TASK_WRITE_FAIL; rep->total_s = now_s() - t_total; return rep->status;
    }

    for (;;) {
        double t0 = now_s();
        size_t k = p5_stack_drain(s, chunk, P5_TASK_CHUNK);   /* 批量弹出快路径 */
        rep->drain_s += now_s() - t0;
        if (!k) break;
        nchunks++;

        /* 块内按下标倒序消费 = 严格 LIFO，与逐个 p5_stack_pop 同序 */
        for (size_t i = k; i > 0; i--) {
            int v = chunk[i - 1];
            checksum += v;
            if (first_consumed) {                              /* 第一个消费的必须是原栈顶 */
                order_ok = have_top && (v == first_top);
                first_consumed = 0;
            }
            if (order_ok) { order_ok = (v == expect); expect = (long)v - 1; }
        }
        total += k;

        double tw = now_s();
        if (!write_all(fd, chunk, k * sizeof(int))) {
            close(fd); rep->status = P5_TASK_WRITE_FAIL; rep->total_s = now_s() - t_total; return rep->status;
        }
        rep->tmp_write_s += now_s() - tw;
    }
    /* 回填元素计数到头部并落盘 */
    if (lseek(fd, 8, SEEK_SET) == (off_t)-1 ||
        !write_all(fd, &total, 8) ||
        fsync(fd) != 0) {
        close(fd); rep->status = P5_TASK_WRITE_FAIL; rep->total_s = now_s() - t_total; return rep->status;
    }
    close(fd);
    rep->tmp_bytes = (long)(16 + total * sizeof(int));

    /* 空栈再弹必须失败（返回 0） */
    int dummy;
    order_ok = order_ok && (p5_stack_pop(s, &dummy) == 0) && (p5_stack_drain(s, chunk, 1) == 0);

    /* ---- 阶段 2：从临时文件读回，按 LIFO 顺序写数据库 ---- */
    sqlite3 *db = 0;
    char *err = 0;
    double td0 = now_s();
    int rc = sqlite3_open_v2(db_path, &db,
                 SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_FULLMUTEX, 0);
    if (rc != SQLITE_OK) { rep->status = P5_TASK_DB_FAIL; goto out_db; }
    sqlite3_exec(db, "PRAGMA journal_mode=WAL;", 0, 0, 0);
    sqlite3_exec(db, "PRAGMA synchronous=NORMAL;", 0, 0, 0);
    sqlite3_exec(db, "DROP TABLE IF EXISTS tasks;", 0, 0, 0);
    if (sqlite3_exec(db,
            "CREATE TABLE tasks(seq INTEGER PRIMARY KEY, val INTEGER, ord INTEGER);",
            0, 0, &err) != SQLITE_OK) { rep->status = P5_TASK_DB_FAIL; goto out_db; }

    sqlite3_stmt *stmt = 0;
    if (sqlite3_prepare_v2(db,
            "INSERT INTO tasks(seq,val,ord) VALUES(?1,?2,?3);", -1, &stmt, 0) != SQLITE_OK) {
        rep->status = P5_TASK_DB_FAIL; goto out_db;
    }
    sqlite3_exec(db, "BEGIN;", 0, 0, 0);

    int in = open(tmp_path, O_RDONLY);
    if (in < 0) { rep->status = P5_TASK_OPEN_FAIL; sqlite3_finalize(stmt); goto out_db; }
    char magic[8]; unsigned long long stored = 0;
    if (!read_all(in, magic, 8) || !read_all(in, &stored, 8) ||
        memcmp(magic, TMP_MAGIC, 8) != 0 || stored != total) {
        close(in); sqlite3_finalize(stmt); rep->status = P5_TASK_WRITE_FAIL; goto out_db;
    }

    long seq = 0;
    for (unsigned long long done = 0; done < total; ) {
        size_t want = (size_t)((total - done < P5_TASK_CHUNK) ? (total - done) : P5_TASK_CHUNK);
        if (!read_all(in, chunk, want * sizeof(int))) {
            close(in); sqlite3_finalize(stmt); rep->status = P5_TASK_WRITE_FAIL; goto out_db;
        }
        for (size_t i = want; i > 0; i--) {           /* 读回仍按 LIFO 顺序入库 */
            int v = chunk[i - 1];
            sqlite3_bind_int64(stmt, 1, seq++);
            sqlite3_bind_int(stmt, 2, v);
            sqlite3_bind_int64(stmt, 3, (long long)(total - (unsigned long long)seq));
            if (sqlite3_step(stmt) != SQLITE_DONE) {
                close(in); sqlite3_finalize(stmt); rep->status = P5_TASK_DB_FAIL; goto out_db;
            }
            sqlite3_reset(stmt);
        }
        done += want;
    }
    close(in);
    sqlite3_finalize(stmt);
    if (sqlite3_exec(db, "COMMIT;", 0, 0, &err) != SQLITE_OK) { rep->status = P5_TASK_DB_FAIL; goto out_db; }

out_db:
    if (db) sqlite3_close(db);
    rep->db_s = now_s() - td0;
    rep->elements = (size_t)total;
    rep->chunks = (size_t)nchunks;
    rep->checksum = checksum;
    rep->order_ok = order_ok;
    rep->total_s = now_s() - t_total;
    if (rep->status == P5_TASK_OK) unlink(tmp_path);   /* 成功后清理临时文件 */
    return rep->status;
}
