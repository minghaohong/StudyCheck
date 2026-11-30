# SC-01 备份变体出库证据

> 日期：2026-12-01 05:05
> 目标：仓库索引不再跟踪 `.bak-*` / `.038` 备份变体；原件移入被忽略的归档目录，未删除。

## 移动清单
- git mv: `Muse改动/M4_backups_20261126/api.py.bak-20261126` → `文件库/归档备份/20261201_SC01_bak_variants/`
- git mv: `Muse改动/M4_backups_20261126/urls.py.bak-20261126` → `文件库/归档备份/20261201_SC01_bak_variants/`
- git mv: `Muse改动/M4_backups_20261126/views__init__.py.bak-20261126` → `文件库/归档备份/20261201_SC01_bak_variants/`
- git mv: `Muse改动/M4_backups_20261126/web_desktop_app.py.bak-20261126` → `文件库/归档备份/20261201_SC01_bak_variants/`
- git mv: `源码工作区/homework-progress-live-20261026/homework_web/dashboard/.bak-before-school-fix/progress.py.038` → `文件库/归档备份/20261201_SC01_bak_variants/`
- git mv: `源码工作区/homework-progress-live-20261026/homework_web/dashboard/.bak-before-school-fix/tests_progress.py.038` → `文件库/归档备份/20261201_SC01_bak_variants/`
- git mv: `源码工作区/homework-progress-live-20261026/homework_web/dashboard/resubmit_store.py.bak-20261025-2210` → `文件库/归档备份/20261201_SC01_bak_variants/`
- git mv: `源码工作区/homework-progress-live-20261026/homework_web/templates/dashboard/.bak-before-school-fix-homework_progress.html.038` → `文件库/归档备份/20261201_SC01_bak_variants/`

## 复核命令
```bash
git ls-files | grep -Ei "(^|/)([^/]*\.bak|[^/]*\.db|[^/]*\.sqlite3?|[^/]*\.log|build_log[^/]*)$"
```

## 结果
```text
(empty)
```
