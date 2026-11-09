## 2026-11-07

### 2026-11-07 23:48 — 补入艾昱学生账号并复核SSL兼容入口（Codex）
- 改动：为广州理工学院学生艾昱建立并启用学生账号，按现行统一规则设置登录凭据；保留其首次成功同步时自动建立云端档案的流程。未伪造学习进度、提交或云端快照。
- 原因：铭浩提供的23:31聊天记录截图显示艾昱在20:54同步时出现 `SSL CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate`；核查发现她此前确实没有账号、云端档案和提交记录。截图早于21:37服务器切换RSA兼容证书及23:10旧版API兼容修复。
- 文件：修改 `/srv/studycheck/runtime/data/accounts.sqlite3`；修改前一致性备份 `/srv/studycheck/backups/accounts-before-aiyu-20261107-2348.sqlite3`。
- 验证：账号、学生角色、学校姓名、启用状态及密码校验全部通过；公网 `/api/health` 以TLS 1.2验证通过并返回Receiver 200；Caddy、StudyCheck Web、Receiver均active。云端档案仍为空，需艾昱客户端重新同步后生成。
- 回滚：停用或删除本次新增账号并恢复上述SQLite备份；不要删除她后续真实同步产生的档案或提交。

