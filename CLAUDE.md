# CLAUDE.md

本仓库的通用约定全部写在 `AGENTS.md`，请先读它。这里只补 Claude / Codex 相关的补充事项。

## 快速上手

1. 读 `AGENTS.md`（铁律与分工）
2. 读 `PROJECT_STATE.md`（当前版本、线上状态、未完成项）
3. 看 `CHANGELOG.md` 最近 5 条，确认没人正在改你要改的文件
4. `git status` 确认工作区干净

## 本项目的特殊之处

- **中文路径很多**：`02_后端`、`03_前端`、`01_处理过程` 都是中文目录名。
  Windows 下用 PowerShell 时注意编码，Bash 下路径要加引号。
- **存在 junction**：`源码工作区/v074-full-audit-20261022` 和
  `源码工作区/ui-integration-v020-20261008` 是目录联接，指向 `D:\C盘迁移归档\`。
  它们**只读**。`git` 对 junction 内文件可能报错，`.gitignore` 已排除。
- **不要把根目录那堆 `wx_*.py` / `pairs_*.json` 当源码**：那些是历史调试脚本，
  后续应移入 `07_其它/scratch/`。改动核心逻辑时不要碰它们。

## 常用命令

```powershell
# 后端自检
cd 02_后端\homework_web
python manage.py check

# 前端构建
cd 03_前端
.\build_exe.ps1
.\build_installer.ps1
```

## 提交规范

```
fix: 修复下载后视频定位失效
feat: 教师端增加分组筛选
refactor: 拆分 student_flow 模块
docs: 补充 v0.9.21 版本说明
```

提交前必须更新 `CHANGELOG.md`，否则视为未完成。
