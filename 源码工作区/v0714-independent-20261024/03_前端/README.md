# StudyCheck Debug 版本

当前主流程是桌面端学生软件，不再使用旧网页端入口。

## 常用入口

- 开发运行：`.\start_desktop.ps1`
- 打包 release：`.\build_installer.ps1`
- 主界面源码：`desktop_app.py`
- 底层兼容能力：`app.py`，不是当前启动入口。
- 工作流说明：[`工作流结构说明.md`](工作流结构说明.md)

## 目录说明

- `learning/`：学习进度、观看记录、作业草稿入口。
- `services/`：Codex CLI、视频下载等外部服务入口。
- `workflows/`：导入 md、拉取视频、自查提交、检查更新等按钮工作流。

## 当前保留在根目录的文件

- `app.py`：仍包含底层兼容能力，后续会逐步拆分；直接运行只会提示使用桌面端。
- `desktop_app.py`：当前桌面端入口。
- `StudyCheck.spec`、`build_exe.ps1`：打包 release 使用。
- `start_desktop.ps1`：开发时直接启动桌面端。

## 2026-05-24 变更

> 本节原文在 2026-11-05 之前的一次编码转换里损坏了：正文的汉字全部变成 `?`，
> 用任何编码都还原不回来（原始字节已经丢了）。只留下下面两条命令/调用链还能辨认。
> 那天的完整改动请查仓库根的 `CHANGELOG.md` 和 `01_处理过程/` 里对应日期的记录。

- 调用链方向：`desktop_app.py -> workflows -> services/storage/learning`
- 冒烟测试命令：`py -3.14 -m pytest -c ..\smoke_tests\pytest.ini ..\smoke_tests`

---

> 本文件的编码是 UTF-8（无 BOM）。上一版因编码转换出错，全篇汉字显示为乱码，
> 已按可辨认的内容重写；如发现与代码实际行为不符，以代码为准并顺手改回来。
