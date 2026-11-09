# StudyCheck 服务器只读检查记录

检查日期：2026-10-22  
连接：`ssh cloud-prod`

- 主机：`VM-0-13-ubuntu`
- `/srv/studycheck/current`：`/srv/studycheck/releases/sc-20261020-001`
- `/srv/studycheck/previous_release`：`/srv/studycheck/releases/sc-20261011-005`
- `/srv/studycheck/candidate`：`/srv/studycheck/releases/sc-20261003-001`（陈旧候选）
- `studycheck-e-web.service`：active
- `studycheck-e-task-runner.service`：active
- `studycheck-collaboration-watcher.service`：active
- `127.0.0.1:18800/health/`：`{"ok": true, "service": "homework_web"}`
- 监听：18790、18800、18820 均存在。

本次只读检查没有修改服务器。最后一轮答案脱敏、自查门槛和绝对计时修复尚未部署。
