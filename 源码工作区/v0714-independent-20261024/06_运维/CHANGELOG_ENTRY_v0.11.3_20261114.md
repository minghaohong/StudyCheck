## 2026-11-14 23:05 — 发布 StudyCheck v0.11.3 双通道在线更新（Codex）

- 改前读取 `/srv/studycheck/CHANGELOG.md`；公网清单与 GitHub 最新版均为 v0.9.21。服务器根盘可用约 5.1 GB。
- 本地身份确认路由缺少 `actions.save_profile` 的问题已补齐；隔离 HTTP 路由测试覆盖正确恢复码成功、错误恢复码拒绝两条路径，2 项通过。安装包 v0.11.3 为 154316010 字节、SHA256 `5fdfe1832456cfc47985de608969505a1bc9bd6c1ee9dd6c4bc57f205495e9a6`；便携包为 166671581 字节、SHA256 `a5b6f9fcdc5a029173098139022a9092b23d0a22c53e22ea09fb948fc619af17`。
- GitHub Release `v0.11.3` 上传两份文件；GitHub API 核对了文件名与字节数。服务器 `/opt/studycheck-updates/` 上传同两份文件，服务器 `sha256sum` 与本地一致；公网文件 HEAD 为 200，便携包 Range 请求为 206。
- 切换前备份清单为 `/opt/studycheck-updates/update_manifest.json.bak-before-v0113-20261114`。公网清单已切 v0.11.3，GitHub 为主、服务器为备用。公网清单和客户端 `fetch_update_manifest` 读取成功；v0.11.2 与 v0.9.21 均判定 v0.11.3 为更新版。教师端 `/teacher/` 测得 HTTP 200。
- 按 2026-11-08 既有“更新文件保留近三版”规则，移除 v0.9.17 安装包与便携包，保留 v0.9.18、v0.9.21、v0.11.3。清理本次上传暂存副本；根盘可用回到约 5.1 GB。`/srv/studycheck/backups` 中数据库及业务回滚备份未动。
- 未修改教师后端服务或学生业务数据；未在真实学生设备上安装测试。GitHub 资源的公网下载可达性尚未从学生网络验证，客户端下载有服务器备用地址。

