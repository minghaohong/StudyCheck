# SC-07-3 · 交付说明（数字可一条命令复现）

- 日期：2026-12-01　分支：release/0.13.0（HEAD b423cca）　作者：SC-13 B 组实现 worker
- 结论：**PASS**（本文件即交付说明；关键数字由下面“一条命令”复现，已实跑）

## 本轮交付范围（SC-13 B 组 8 项）

| 项 | 内容 | 状态 |
|---|---|---|
| SC-05-3 | 旧令牌设备数统计页（设备数与提交量并列） | PASS（HEAD 已有，实跑验证，未改源码） |
| SC-07-3 | 本交付说明 | PASS（本文件） |
| SC-33-2 | 规则参数后台可配 + 修改有审计（管理命令入口） | PASS |
| SC-41-1 | `check_episode_md.py --verify-remote` | PASS（主干已有，补回归测试） |
| SC-41-2 | 逐卡比对标题时长容差 ±2 秒 | PASS（主干已有，补回归测试） |
| SC-41-3 | 结果缓存 24 小时 | PASS（主干已有，补回归测试） |
| SC-41-5 | 教师后台可下发要求远端核对通过 | PASS |
| SC-01-4 | 含现行 api_token 的历史 zip 包处置意见 | PASS（只写意见，未生成/停用令牌） |

## 关键数字

| 数字 | 值 | 来源 |
|---|---|---|
| Django 测试总数（本轮 3 个套件） | **51 个，全部通过** | 下述一条命令前半段 |
| 其中设备令牌 `accounts.test_device_tokens` | 19 个通过 | 同上 |
| 其中 SC-33 `dashboard.tests_sc33_config` | 17 个通过（HTTP 入口 11 + 管理命令 6） | 同上 |
| 其中 MD 库 `dashboard.tests_md_library` | 15 个通过（原 8 + 远端核验门 7） | 同上 |
| pytest 远端 + 反例 | **21 个，全部通过** | 下述一条命令后半段 |
| 其中六类反例 `test_check_episode_md_negative_cases.py` | 12 个通过 | 同上 |
| 其中新增远端 `test_check_episode_md_remote.py` | 9 个通过 | 同上 |
| 改动文件（git diff） | 4 个修改（+275/−5）、3 个新增代码/测试文件、5 份证据文档 | `git diff --stat` + `git status` |
| 一条命令总耗时 | 12.2 秒 | 下述实跑 |

## 一条可复现的命令（已实跑）

在 MING 的 `cmd` 里整行粘贴执行（环境变量只在本次命令内生效，不碰真实库；
`%TEMP%\sc13-test\` 为测试库目录）：

```
cd /d D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web && set DJANGO_DEBUG=true && set DJANGO_SECRET_KEY=ci-test-only-dummy-secret-key-not-for-production && set DJANGO_DATABASE_PATH=%TEMP%\sc13-test\db.sqlite3 && set REVIEW_DATABASE_PATH=%TEMP%\sc13-test\review_results.db && D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test accounts.test_device_tokens dashboard.tests_sc33_config dashboard.tests_md_library -v 1 && cd /d D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024 && D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest "04_测试与联调\tests\test_check_episode_md_negative_cases.py" "04_测试与联调\tests\test_check_episode_md_remote.py" -q
```

### 实跑原始输出（2026-12-01，MING）

```
Ran 51 tests in 8.788s
OK
21 passed in 1.52s
```

- 退出码：**0**；总耗时：**12.2 秒**。
- 改动前基线（同一命令，改动前）：Django `Ran 38 tests in 7.822s` / `OK`、
  pytest `12 passed in 1.10s`，退出码 0。38 → 51（+13 个新增用例）、
  12 → 21（+9 个新增用例），旧用例 0 回归失败。

## 各单项证据（都在 `docs/evidence/` 下）

- SC-05-3：`docs/evidence/SC-05/sc05-3-device-stats-20261201.md`
- SC-33-2：`docs/evidence/SC-33/sc33-params-command-20261201.md`
- SC-41-1/2/3/5：`docs/evidence/SC-41/sc41-remote-verify-20261201.md`
- SC-01-4：`docs/evidence/SC-01/zip-disposal-20261201.md`
- SC-07-3：本文件 `docs/evidence/SC-07/delivery-note-20261201.md`

## 改动文件清单

修改：`dashboard/sc33_config.py`、`dashboard/md_library.py`、
`dashboard/tests_sc33_config.py`、`dashboard/tests_md_library.py`。
新增：`dashboard/management/commands/sc33_params.py`、
`dashboard/management/commands/md_library_remote_verify.py`、
`04_测试与联调/tests/test_check_episode_md_remote.py`。

未碰：红级文件（`homework_web/urls.py`、`homework_web/settings.py`、`dashboard/urls.py`、
`migrations/**`、`.gitleaksignore`、`.git/**` 等）、`v06.js`/`app.js`/`index.html`、
`PDF_COVERAGE_20261201.json/.md`、`CHANGELOG.md`（改动行见 worker 回报）、
`docs/handover/*`。未提交 git，未动生产，未生成/停用令牌。
