#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
StudyCheck 每日备份脚本（M8 第 1 段：每日备份＋/health 告警）
=============================================================
目标安装位置：/opt/heimei-backup/sc_backup_daily.py（与和美备份脚本同目录，便于复用其清理口径）
建议运行身份：root（三个库文件为 0600，属 studycheck-deploy；需能读库、能写 /srv/studycheck/backups）
定时：每日 03:00（见配套 sc_backup_daily.timer，待上线，未安装）

备份对象（真实库，只读，不动生产数据库）：
  /srv/studycheck/runtime/data/accounts.sqlite3
  /srv/studycheck/runtime/data/review_results.sqlite3   （WAL 模式，带 -wal/-shm）
  /srv/studycheck/runtime/data/learning_sessions.db

方法：
  优先用 sqlite3 backup API 做一致性副本（WAL 库也能拿到一致快照，不直接拷文件）；
  若某文件不是 SQLite 库（文件头校验失败），退回普通文件复制并在清单里标注 method=file-copy。
  备份后对副本做 PRAGMA integrity_check，通过才算成功。

保留策略（与服务器清理口径一致：备份只留最新 = 最新 3 个 daily + 最新 1 个 versions 目录）：
  本脚本只管自己产出的 daily-YYYYMMDD 目录：保留最新 3 个，删更早的。
  /srv/studycheck/backups/ 里其他手工 .bak 与历史文件一律不动。
  清理只在目标父目录确为 /srv/studycheck/backups 时执行（试跑写 /tmp 时不删任何东西）。

磁盘守卫：
  开始前查余量：可用空间 < 2 GiB，或 < 本次预计备份量 + 1 GiB，立即中止并记日志，不写任何文件。

日志：/var/log/sc-backup-daily.log（可用环境变量 SC_LOG 覆盖）
环境变量覆盖（仅供试跑）：SC_SRC_DIR、SC_BACKUP_DIR、SC_LOG
退出码：0 成功；1 出错；2 磁盘守卫中止。

本脚本不重启任何服务、不改任何生产文件、不发任何外部请求。
"""

import hashlib
import fcntl
import json
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime

SRC_DIR = os.environ.get("SC_SRC_DIR", "/srv/studycheck/runtime/data")
BACKUP_PARENT = os.environ.get("SC_BACKUP_DIR", "/srv/studycheck/backups")
LOG_FILE = os.environ.get("SC_LOG", "/var/log/sc-backup-daily.log")
PROD_BACKUP_PARENT = "/srv/studycheck/backups"

DBS = ["accounts.sqlite3", "review_results.sqlite3", "learning_sessions.db"]
KEEP_DAILY = 3
MIN_FREE_BYTES = 2 * 1024 ** 3          # 磁盘守卫：余量低于 2 GiB 即中止
EXTRA_HEADROOM_BYTES = 1 * 1024 ** 3    # 另需预留预计备份量 + 1 GiB

SQLITE_HEADER = b"SQLite format 3\x00"


def log(msg):
    line = "%s %s" % (datetime.now().strftime("%F %T"), msg)
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as e:
        print("WARN 写日志失败 %s: %s" % (LOG_FILE, e), flush=True)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def is_sqlite(path):
    try:
        with open(path, "rb") as f:
            return f.read(16) == SQLITE_HEADER
    except OSError:
        return False


def backup_one(src, dst):
    """返回 (method, src_bytes)。用 backup API；非 SQLite 文件退回普通复制。"""
    src_bytes = os.path.getsize(src)
    if is_sqlite(src):
        src_conn = sqlite3.connect("file:%s?mode=ro" % src, uri=True, timeout=30)
        try:
            dst_conn = sqlite3.connect(dst, timeout=30)
            try:
                src_conn.backup(dst_conn)
                dst_conn.commit()
            finally:
                dst_conn.close()
        finally:
            src_conn.close()
        method = "sqlite-backup-api"
    else:
        shutil.copyfile(src, dst)
        method = "file-copy"
    # 落盘
    fd = os.open(dst, os.O_RDWR)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    # 副本完整性校验
    chk = sqlite3.connect("file:%s?mode=ro" % dst, uri=True, timeout=30)
    try:
        row = chk.execute("PRAGMA integrity_check").fetchone()
        if not row or row[0] != "ok":
            raise RuntimeError("integrity_check 未通过: %s" % (row,))
    finally:
        chk.close()
    return method, src_bytes


def prune_old_daily(parent):
    """只删本脚本产出的 daily-YYYYMMDD 目录，保留最新 KEEP_DAILY 个。返回 (删除数, 释放字节)。"""
    if os.path.realpath(parent) != os.path.realpath(PROD_BACKUP_PARENT):
        log("清理跳过：目标父目录不是生产备份目录（试跑模式，不删任何东西）")
        return 0, 0
    names = []
    for name in os.listdir(parent):
        full = os.path.join(parent, name)
        if name.startswith("daily-") and len(name) == len("daily-20261126") \
                and name[6:].isdigit() and os.path.isdir(full):
            names.append(name)
    names.sort()
    keep = set(names[-KEEP_DAILY:])
    deleted, freed = 0, 0
    for name in names:
        if name in keep:
            continue
        full = os.path.join(parent, name)
        size = sum(os.path.getsize(os.path.join(dp, f))
                   for dp, _, fs in os.walk(full) for f in fs)
        shutil.rmtree(full)
        deleted += 1
        freed += size
        log("清理删除旧备份目录 %s，释放 %d 字节" % (name, size))
    log("清理完成：保留 %s，删除 %d 个目录，释放 %d 字节（约 %.0f MB）"
        % (sorted(keep), deleted, freed, freed / 1024 / 1024))
    return deleted, freed


def main():
    date_str = datetime.now().strftime("%Y%m%d")
    day_dir = os.path.join(BACKUP_PARENT, "daily-%s" % date_str)
    log("=== StudyCheck 每日备份开始 %s ===" % date_str)

    # 0. 防重入锁（非阻塞；已有任务在跑则跳过）
    lock_path = os.environ.get("SC_LOCK", "/run/lock/sc-backup-daily.lock")
    try:
        lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, IOError):
        log("备份跳过：已有任务运行中（锁 %s）" % lock_path)
        return 0

    log("源目录：%s；目标目录：%s" % (SRC_DIR, day_dir))

    # 1. 源文件齐全性检查
    missing = [d for d in DBS if not os.path.isfile(os.path.join(SRC_DIR, d))]
    if missing:
        log("ERROR 源库缺失：%s，中止" % missing)
        return 1

    # 2. 磁盘守卫
    total_src = sum(os.path.getsize(os.path.join(SRC_DIR, d)) for d in DBS)
    wal_extra = 0
    for d in DBS:
        wal = os.path.join(SRC_DIR, d + "-wal")
        if os.path.isfile(wal):
            wal_extra += os.path.getsize(wal)
    need = total_src + wal_extra
    free = shutil.disk_usage(BACKUP_PARENT).free if os.path.isdir(BACKUP_PARENT) \
        else shutil.disk_usage("/").free
    log("源库合计 %d 字节（约 %.0f MB，含 WAL %d 字节），目标盘可用 %d 字节（约 %.2f GiB）"
        % (total_src, total_src / 1024 / 1024, wal_extra, free, free / 1024 ** 3))
    if free < MIN_FREE_BYTES:
        log("ABORT 磁盘守卫：可用空间 %.2f GiB < 2 GiB，中止备份并告警记录" % (free / 1024 ** 3))
        return 2
    if free < need + EXTRA_HEADROOM_BYTES:
        log("ABORT 磁盘守卫：可用空间不足以容纳本次备份（需 %d + 1 GiB 预留），中止" % need)
        return 2

    # 3. 写临时目录，全部成功后改名发布（避免半成品被当成当日备份）
    tmp_dir = day_dir + ".tmp-%d" % os.getpid()
    os.makedirs(tmp_dir, exist_ok=True)
    manifest = {"date": date_str, "started_at": datetime.now().isoformat(),
                "src_dir": SRC_DIR, "files": {}}
    try:
        for name in DBS:
            src = os.path.join(SRC_DIR, name)
            dst = os.path.join(tmp_dir, name)
            t0 = time.time()
            method, src_bytes = backup_one(src, dst)
            dst_bytes = os.path.getsize(dst)
            manifest["files"][name] = {
                "method": method,
                "src_bytes": src_bytes,
                "dst_bytes": dst_bytes,
                "sha256": sha256_of(dst),
                "seconds": round(time.time() - t0, 2),
            }
            log("备份 %s：%s，源 %d 字节 -> 副本 %d 字节，integrity_check ok，耗时 %.2fs"
                % (name, method, src_bytes, dst_bytes, time.time() - t0))
    except Exception as e:
        log("ERROR 备份失败：%s；清理临时目录 %s" % (e, tmp_dir))
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return 1

    manifest["finished_at"] = datetime.now().isoformat()
    with open(os.path.join(tmp_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    if os.path.isdir(day_dir):
        shutil.rmtree(day_dir)
    os.rename(tmp_dir, day_dir)
    log("发布当日备份目录：%s" % day_dir)

    # 4. 保留策略清理
    prune_old_daily(BACKUP_PARENT)
    log("=== StudyCheck 每日备份成功 %s ===" % date_str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
