# StudyCheck v0.5.3 完整交付包说明

- **版本**：v0.5.3（`source/debug/VERSION` = 0.5.3）
- **打包日期**：2026-10-22
- **对应安装包**：`StudyCheckSetup-v0.5.3.exe`，SHA256 `5575515d27428efe67bdffc2db1e8923fe0f3bc5765a3782d941c391ed7878bf`，135,816,454 字节
- **云端版本**：`sc-20261022-001`（正式 `current` 已指向该 release）
- **上一版本**：`sc-20261020-001`（回滚链接 `previous_release` 已指向）

## 一、包内结构

| 目录/文件 | 内容 |
|---|---|
| `source/cloud_services/homework_web/` | 云端后端完整源码（Django，作业平台 + 教师后台） |
| `source/debug/` | 桌面端源码、构建入口 `build_installer.ps1` / `build_exe.ps1`、`VERSION`、`update_manifest.json` |
| `source/smoke_tests/` | 桌面端冒烟测试集 |
| `tests/` | 隔离测试副本（含答案脱敏/自查门槛/绝对计时 6 项专项测试） |
| `docs/` | 整合报告、V052 全量测试计划、最后一轮修复说明、零基础交接手册 |
| `server/` | 云端部署参考脚本与服务器状态说明 |
| `CHECKSUMS_SHA256.csv` | 原始交接文件校验值 |

## 二、本包相对原始交接包的差异（v0.5.2 → v0.5.3）

1. `source/debug/VERSION` 由 `0.5.2` 升为 `0.5.3`
2. `source/debug/update_manifest.json` 升为 v0.5.3，填入真实 SHA256、文件大小、GitHub 主下载地址与腾讯云备用地址
3. 新增本说明文件
4. 打包时排除内容（见下节）

## 三、打包时被排除的内容及恢复方式

出于安全与体积考虑，本包**不含**以下内容：

| 排除项 | 原因 | 恢复方式 |
|---|---|---|
| `source/release安装包/*.exe` | 129 MB 安装包已单独归档到 `01_安装包/` | 直接取归档目录中的 `StudyCheckSetup-v0.5.3.exe` |
| `source/debug/user_data/config/settings.json`<br>`source/debug/user_data/config/client_settings.json` | 含正式后端地址与客户端 API 令牌，不入包 | 见下方“种子配置恢复” |
| `__pycache__`、`*.pyc`、`build/`、`dist/` | 构建中间产物，可重新生成 | 重新执行构建脚本即可 |

### 种子配置恢复（构建安装包前必须补齐）

`build_exe.ps1` 打包前会校验 `debug/user_data/config/` 下的两个种子文件，缺失会直接失败。恢复方式二选一：

1. 从任意一台已安装 StudyCheck 的机器读取：
   - `system/config/settings.json`（后端 base_url、客户端 API 令牌）
   - `user_data/config/client_settings.json`（客户端默认设置）
2. 从服务器重建：
   - 后端地址：Caddy 站点域名 + 端口（见 `server/` 下部署脚本中 `BACKEND_BASE_URL`）
   - 客户端令牌：**必须与服务器 `/srv/studycheck/runtime/config/receiver.json` 中的 `api_token` 逐字一致**（receiver 用的是这个，不是 `staging.env` 里的 `RECEIVER_API_TOKEN`）

校验方法：两边各算 SHA256 前缀比对，不要落明文。

## 四、部署与回滚（服务器端）

正式环境路径约定：

```
/srv/studycheck/releases/<RELEASE_ID>/   代码
/srv/studycheck/current -> releases/<RELEASE_ID>    当前正式
/srv/studycheck/previous_release -> 上一版本        回滚目标
/srv/studycheck/runtime/data/             正式数据库与提交文件
/srv/studycheck/backups/                  切换前备份
/srv/studycheck/secrets/staging.env       正式环境变量
```

切换流程：备份正式库 → 用新 release 代码对正式库 `migrate` → `ln -sfn` 原子切 `current` → 重启 `studycheck-web` / `studycheck-receiver` / `studycheck-e-web` → 健康检查（`/health/`、`/api/health`）。

回滚：`sudo ln -sfn $(readlink -f /srv/studycheck/previous_release) /srv/studycheck/current && sudo systemctl restart studycheck-web.service studycheck-receiver.service studycheck-e-web.service`

## 五、本次测试结果

见 `03_版本说明与测试文档/StudyCheck_v0.5.3_测试报告_20261022.md`。摘要：

- 后端全量单元/集成测试：124/124
- 答案脱敏/自查门槛/绝对计时专项：6/6
- 候选环境真实 HTTP 前后端联动：33/33
- 教师原文与历史快照完整性：7/7
