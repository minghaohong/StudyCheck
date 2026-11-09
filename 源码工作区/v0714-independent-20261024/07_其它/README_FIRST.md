# StudyCheck 全量接管手册（零基础续作版）

日期：2026-10-22（Asia/Hong_Kong）  
当前目标版本：建议改为 **v0.5.3**（已有 v0.5.2 安装包不含最后一轮修复，禁止发布）

## 1. 接管人先看这里

本包是当前开发主线的完整快照。请按以下顺序继续，不要直接上传 GitHub Release：

1. 阅读本文件、`docs/V052_FULL_TEST_PLAN.md`、`docs/V052_答案脱敏_自查门槛_绝对计时修复说明_20261022.md`。
2. 在本机运行后端 124 项测试和 `tests/test_v052_answer_gate_and_timer.py` 的 6 项专项测试。
3. 把后端部署到云服务器候选目录，用候选数据库副本执行迁移和联调。
4. 候选通过后备份正式数据库，再切换正式后端。
5. 将桌面端版本升为 v0.5.3，使用唯一构建入口 `debug/build_installer.ps1`。
6. 先上传腾讯云备用安装包和更新清单，最后创建 GitHub Release；GitHub 是主下载，腾讯云是回退。

严禁把包内代码直接覆盖正式数据库、`user_data`、服务器 `runtime/data`、密钥或学生附件。

## 2. 包内目录

- `source/`：当前完整前端、桌面端与云端后端源码。
- `docs/`：整合报告、测试计划、最后一轮修复说明。
- `tests/`：隔离自动测试副本。
- `server/`：旧部署脚本参考和服务器只读状态说明。
- `CHECKSUMS_SHA256.txt`：关键交接文件校验值。

## 3. 已完成能力

### 学生端

- 学校与姓名身份绑定、云端任务同步、分组任务、多组任务。
- Markdown 导入、分学习日学习、视频下载/本地播放/在线播放降级。
- 防跳播与学习时长记录、作业保存、Codex 自查、云端提交。
- 教师反馈、教师评分与复合最终成绩回流。
- 多主题、自定义主题预览、番茄钟、学习中心和任务中心。
- GitHub Releases 主更新、腾讯云备用更新接口已按方案配置。

### 教师端

- 学生档案和学习分组，一名学生可属于多个组。
- 上传 Markdown、设置开放/截止时间、优先级、目标组和任务版本。
- 已完成/未完成名单、排名、提醒、教师评分、AI 权重和教师绝对评分。
- 每项作业可设置自查通过分数，默认 70 分。

### 最后一轮关键修复（已在源码，尚未部署/打包）

- 学生 API 返回脱敏 Markdown，隐藏标准答案、参考答案、答案解析和教师参考章节。
- 学生副本重新计算 SHA-256；教师原文和历史快照保持完整。
- 学生 API 不返回完整评分量表，避免结构化答案泄露。
- 自查按教师门槛判断，不再要求满分或与标准答案逐字一致。
- `error`、`needs_manual_review`、`cancelled` 不允许靠高分绕过。
- 默认绝对作答窗口 20 分钟；重做、自查、重复打开和重启不重置。
- MD 可写 `作答时限：40分钟` 等字段调整至 5–180 分钟。
- 多日文档按学习日独立提交；同一学习日始终共用首次计时窗口。

## 4. 最近测试证据

- `manage.py check`：通过。
- Django 全量测试：**124/124 通过**。
- 答案脱敏、自查门槛和绝对计时专项：**6/6 通过**。
- `makemigrations --check --dry-run`：无遗漏迁移。
- 本轮没有访问或写入正式业务数据，没有部署最后一轮代码，没有构建最终安装包。

测试命令：

```powershell
cd source\cloud_services\homework_web
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py test -v 1

cd ..\..\..
py -3.14 -m pytest -q tests\test_v052_answer_gate_and_timer.py
```

如包内没有 `.venv`（本交接包已主动排除），按 `source/cloud_services/homework_web/requirements.txt` 新建隔离环境。

## 5. 服务器当前只读状态

- SSH 别名：`cloud-prod`（密钥不在交接包内）。
- 正式版本链接：`/srv/studycheck/current -> /srv/studycheck/releases/sc-20261020-001`。
- 上一回滚链接：`/srv/studycheck/previous_release -> /srv/studycheck/releases/sc-20261011-005`。
- `studycheck-web.service`：正式教师/学生 Web，监听 `127.0.0.1:18800`。
- `studycheck-receiver.service`：提交接收器，监听 `127.0.0.1:18790`。
- `studycheck-e-web.service`：E 测试平台，监听 `127.0.0.1:18820`。
- 健康检查 `http://127.0.0.1:18800/health/` 返回正常。
- 正式账号数据库：`/srv/studycheck/runtime/data/accounts.sqlite3`。
- 正式评审数据库：`/srv/studycheck/runtime/data/review_results.sqlite3`。
- 正式附件：`/srv/studycheck/runtime/data/submission_files/`。

注意：`/srv/studycheck/candidate` 仍是很早的 `sc-20261003-001`，不能把它误认为本轮候选。

## 6. 后端候选部署建议

新 release 建议使用 `/srv/studycheck/releases/sc-20261022-001`。不要覆盖现有 release。

1. 复制当前 release 到新 release。
2. 只覆盖源码文件，不复制任何本地数据库、`.env`、日志、附件、缓存或虚拟环境。
3. 把正式数据库复制到 `runtime-candidate/data`，候选环境只连接副本。
4. 在候选环境执行：

```bash
python manage.py check
python manage.py migrate --noinput
python manage.py test -v 1
python manage.py collectstatic --noinput
```

5. 使用临时本地端口启动候选 Gunicorn，验证：
   - 教师创建作业时可设置自查通过分数；
   - 教师快照含完整答案；
   - 学生列表、详情和历史版本 API 均不含标准答案正文；
   - 学生副本 SHA-256 与实际文本一致；
   - 70 分/70 门槛允许提交，69 分阻止；人工复核状态始终阻止；
   - MD 40 分钟配置下窗口确为 40 分钟，重启不会刷新。
6. 通过后备份正式数据库，再对正式库执行迁移 `dashboard.0009_assignment_self_check_pass_score`。
7. 原子切换 `current`，重启服务，跑健康检查；失败立即切回旧链接并重启。

参考脚本在 `server/deploy-v051-cloud.sh`，其中 release ID 和包名是旧值，只能参考，不能原样执行。

## 7. 安装包构建与更新发布

唯一构建入口：

```powershell
cd source\debug
.\build_installer.ps1
```

构建前把版本统一升为 v0.5.3，并把更新清单设置为：

- 主下载：`https://github.com/minghaohong/StudyCheck/releases/download/v0.5.3/StudyCheckSetup-v0.5.3.exe`
- 备用下载：`https://xn--0trse316ksta.top/updates/StudyCheckSetup-v0.5.3.exe`
- 清单：`https://xn--0trse316ksta.top/updates/update_manifest.json`

不要运行或安装构建产物，除非用户另行授权。先验证服务器备用文件和清单，再发布 GitHub Release。

## 8. 必须遵守的边界

- 修改前阅读 `source/debug/AGENTS.md` 与 `source/cloud_services/AGENTS.md`。
- 测试必须使用临时数据库、临时 `user_data` 和测试账号，不写正式数据。
- 不覆盖服务器 `runtime/data`、`secrets`、附件和日志。
- 不把 Token、Cookie、SSH 私钥、`.env` 或真实学生数据加入源码包。
- 不擅自执行 Git commit、push、创建 Release 或安装新安装包。
- 服务器切换必须先备份，并保留明确回滚目标。

## 9. 当前最重要的未完成事项

1. 最后一轮后端迁移尚未部署到候选/正式服务器。
2. 最后一轮学生端自查门槛逻辑尚未构建成安装包。
3. 候选环境真实 HTTP 联调尚未执行。
4. v0.5.3 安装包尚未生成。
5. 腾讯云备用文件、清单和 GitHub v0.5.3 Release 尚未发布。

以上五项完成前，不要宣称 v0.5.3 已正式上线。
