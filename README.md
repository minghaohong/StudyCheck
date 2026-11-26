# StudyCheck

[![CI](https://github.com/<ORG>/<REPO>/actions/workflows/ci.yml/badge.svg)](https://github.com/<ORG>/<REPO>/actions/workflows/ci.yml)
<!-- TODO(M3): <ORG>/<REPO> is a placeholder — replace with the private org repo address once created; online verification pending remote. -->

> ## 🤖 如果你是 AI，请先读 [`HANDOVER.md`](HANDOVER.md)
> 那份文件写了"上一个 AI 干到哪、你从哪接、有哪些坑"，读完直接能开工。
> 本项目属于 `D:\Dev` 统一开发项目本地库，库级协议见 [`D:\Dev\AI_HANDOVER_PROTOCOL.md`](../AI_HANDOVER_PROTOCOL.md)。
> 本 README 只是项目介绍，不含接手所需的状态信息。

学习/作业管理平台。学生端桌面客户端 + 教师后台 + 学生业务 API 三部分组成。

- 线上入口：<https://xn--0trse316ksta.top/>
- 教师后台：<https://xn--0trse316ksta.top/teacher/>
- 更新通道：<https://xn--0trse316ksta.top/updates/update_manifest.json>
- GitHub：<https://github.com/minghaohong/StudyCheck>

---

## 新接手？从这里开始

按顺序读这四份，20 分钟能搞清全部现状：

| 顺序 | 文件 | 看什么 |
|---|---|---|
| 1 | `AGENTS.md` | 铁律、目录职责、多个 AI 工具怎么分工不打架 |
| 2 | `PROJECT_STATE.md` | 当前版本、线上状态、未完成项、历史副本在哪 |
| 3 | `CHANGELOG.md` | 最近谁改了什么（防止撞车） |
| 4 | `CLAUDE.md` | 具体操作约定、常用命令 |

**然后**：`git status` 确认工作区干净，再动手。

---

## 目录结构

```
D:\Dev\StudyCheck\
├─ AGENTS.md / PROJECT_STATE.md / CHANGELOG.md / CLAUDE.md   交接体系
├─ .gitignore                                                  排除 24.6GB 产物 + _archive
├─ 文件库\                   ← 散落文件汇集区（安装包/课程/续学/历史版本/交接文档，不入库）
└─ 源码工作区\
   └─ v0714-independent-20261024\        ← 当前主工作区
      ├─ 01_处理过程\                     各版本说明、测试报告、根因分析
      ├─ 02_后端\                         Django 教师后台 + receiver（学生 API）
      ├─ 03_前端\                         学生端客户端源码 + 安装器
      ├─ 04_测试与联调\                   联调脚本与测试记录
      ├─ 05_产物清单\ 05_文档\
      ├─ 06_运维\                         上线、回滚、服务器运维
      ├─ 07_其它\
      └─ 00_*.md                          历次交接文档（START_HERE 系列）
```

> `源码工作区/` 下另有几个历史工作区（`audit-v26`、`incoming-theme-preview` 等），
> 都是旧快照，**已在 .gitignore 中排除，不要在那边改代码**。

---

## 技术栈

| 部分 | 技术 |
|---|---|
| 学生端 | Python + WebView（`03_前端/web_ui_probe`、`services`、`learning`、`storage`、`update`） |
| 教师后台 | Django（`02_后端/homework_web`） |
| 学生 API | Python HTTP 服务（`02_后端/receiver`） |
| 安装器 | Inno Setup（`03_前端/installer/StudyCheck.iss`） |
| 打包 | `03_前端/build_exe.ps1`、`build_installer.ps1` |

---

## 常用命令

```powershell
# 后端自检
cd 源码工作区\v0714-independent-20261024\02_后端\homework_web
python manage.py check

# 前端打包
cd 源码工作区\v0714-independent-20261024\03_前端
.\build_exe.ps1
.\build_installer.ps1

# 查看版本
Get-Content 源码工作区\v0714-independent-20261024\03_前端\VERSION
```

> 构建产物统一输出到 `05_产物清单/`，不要放桌面或用户目录。

---

## 提交规范

```
fix: 修复下载后视频定位失效
feat: 教师端增加分组筛选
refactor: 拆分 student_flow 模块
docs: 补充 v0.9.21 版本说明
chore: 更新构建脚本
```

**每次提交前必须更新 `CHANGELOG.md`**，否则视为未完成。

---

## 环境说明

- 本仓库根目录 `D:\Dev\StudyCheck` 通过目录联接（junction）挂在
  `C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\`，两条路径指向同一份数据。
- **改代码走 `D:\Dev\StudyCheck`**，不要从 C 盘联接路径进（避免 Git 认错工作区）。
- 存储架构详见 `D:\Archive\STORAGE_MAP.md`。
