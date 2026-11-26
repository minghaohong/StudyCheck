# COMMIT_MANIFEST_M8（M8 第 1 段，待协调员统一顺序提交）

本清单只列本段新增文件。提交者：协调员统一提交，本执行员不自行 git commit。
分支：dev/muse-taskbook。以下文件均在 `D:\Dev\StudyCheck\Muse改动\` 下。

## 新增（本段交付，7 个脚本/单元文件 + 1 份报告 + 本清单）

| 文件 | 说明 | 状态 |
|---|---|---|
| `sc_backup_daily.py` | 每日 03:00 备份脚本（sqlite3 backup API，三库全备，磁盘守卫 <2G 中止，保留最新 3 个 daily） | 已做好、待上线（目标安装位置 /opt/heimei-backup/） |
| `sc_verify_backup.py` | 备份试跑验证脚本（表清单＋逐表行数＋page_count＋integrity_check，只读） | 已做好（试跑工具，随报告留存） |
| `sc_health_alert.sh` | /health 告警检查脚本（每 5 分钟查三项，任一不通记日志；webhook 未配时只记日志） | 已做好、待上线（目标安装位置 /opt/heimei-backup/） |
| `sc_backup_daily.service` | systemd service（每日备份） | 待上线（未安装、未启用） |
| `sc_backup_daily.timer` | systemd timer（每日 03:00） | 待上线（未安装、未启用） |
| `sc_health_alert.service` | systemd service（健康检查） | 待上线（未安装、未启用） |
| `sc_health_alert.timer` | systemd timer（每 5 分钟） | 待上线（未安装、未启用） |
| `M8_云环境第一段_20261126.md` | 本段交付报告（实查、试跑验证、待上线说明、告警通道现状、恢复演练流程、回滚方法） | 已做好 |
| `COMMIT_MANIFEST_M8.md` | 本清单 | 已做好 |

## 明确不提交、不碰

- 铭浩未提交的改动（绝不碰、不提交、不覆盖）：
  - `CHANGELOG.md`
  - `源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/index.html`
  - `源码工作区/v0714-independent-20261024/05_文档/20261123_论文学习板块合并与优化.md`
  - 未入库文件 `源码工作区/v0714-independent-20261024/03_前端/tests/test_thesis_module_contract.py`
- `RUNLOG.md`：按任务要求不改。
- M8 第 2 段（测试服）：本期不做，无文件。
- 服务器端未安装任何东西：定时任务未装、未启用；试跑文件已从服务器 /tmp 删干净；
  生产备份目录 `/srv/studycheck/backups/` 无新增；生产数据库未动。
