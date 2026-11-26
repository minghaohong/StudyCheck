# COMMIT_MANIFEST_M7（M7 生产安全配置，SC-06）

> 执行员填写，协调员统一顺序提交。执行员本人未做任何 `git commit`。
> 状态：已做好、待上线；未应用到生产。

## 待提交文件（共 5 个）

### 修改（2 个）

- `源码工作区/v0714-independent-20261024/02_后端/homework_web/homework_web/settings.py`
  - DEBUG 默认值 True → False（第 18 行，只改默认值一行）
  - `DATABASES` 加 `OPTIONS: {"timeout": 30}`（busy_timeout）
  - 新增 `connection_created` 钩子：建连时执行 `PRAGMA journal_mode=WAL; PRAGMA busy_timeout = 30000;`
- `源码工作区/v0714-independent-20261024/02_后端/homework_web/deploy/deploy.sh`
  - `manage.py check` 之后加一行 `manage.py check --deploy`（只加检查调用）及注释

### 新增（3 个）

- `源码工作区/v0714-independent-20261024/05_文档/三进程写库梳理.md`（三进程写库梳理文档）
- `Muse改动/M7_生产安全配置_20261126.md`（本任务执行报告）
- `Muse改动/COMMIT_MANIFEST_M7.md`（本文件）

## 绝不碰、不提交的文件（铭浩未提交的改动，原样保留）

- `CHANGELOG.md`（已修改未提交）
- `源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/index.html`（已修改未提交）
- `源码工作区/v0714-independent-20261024/05_文档/20261123_论文学习板块合并与优化.md`（已修改未提交）
- `源码工作区/v0714-independent-20261024/03_前端/tests/test_thesis_module_contract.py`（未入库新文件）

## 验证摘要

- 无 env 启动：`ImproperlyConfigured: DJANGO_SECRET_KEY must be set in production`，exit=1
- `check --deploy`：4 警告（W004/W008/W012/W016），0 错误，exit=0；`check` 零问题
- Django 建连实测：`DEBUG=False`、`journal_mode=wal`、`busy_timeout=30000`
- 服务端 staging.env 布尔检查：`DJANGO_DEBUG_set: True`、`SECRET_KEY_non_default_safe: True`（只输出布尔值，未打印任何值）
- 50 并发压测（临时副本库）：基线 18/1000 笔 `database is locked`；WAL 组 0 锁错误、1000/1000 行
- 后端测试子集：`accounts grade_statistics dashboard.tests_v074_server_runtime`，30/30 OK
