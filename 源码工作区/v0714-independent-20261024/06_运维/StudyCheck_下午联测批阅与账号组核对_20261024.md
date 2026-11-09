# StudyCheck 下午联测批阅与账号组核对（2026-10-24）

## 生产状态

- 当前后端 release：`/srv/studycheck/releases/sc-20261024-014`；`studycheck-web.service` active，`/health/` 返回 `ok=true`、`degraded=false`。
- 批量评分页取消底部悬浮遮挡；提交版本号由每条记录提供，批量评分不再统一写死版本 1。相关 14 项定向测试通过。
- 本次数据操作前已备份 `accounts.sqlite3` 与 `review_results.sqlite3`，备份后缀均为 `.bak-20261024-afternoon`。

## 已阅（不改分）

记录 ID `74、76、78、79、87、89、92、94、95、96` 已设为“仅备注/已阅”。逐条复核：每条恰好一条教师反馈，`teacher_score=NULL`、`final_score=NULL`；原 AI 自查记录和既有其他教师评分均未修改。备注为“已阅：核对本次云端自查记录；未调整教师评分。”

对应学生：肖杨煜、陈泓舟、梁文铨、张俊杰、樊浩轩、李洁梅、黄子芸、陈妍霏、雷诗涵、杨翔乐。部分自查状态为 `warning`，本次只标记已阅，不判定通过或提高成绩。

## 下午联测组（保留原有分组）

| 学校 | 学生（后台用户名） |
| --- | --- |
| 广东东软学院 | 张俊杰 `sc_afternoon_20261024_01`、肖杨煜 `sc_afternoon_20261024_02`、杨翔乐 `sc_afternoon_20261024_10` |
| 广州工商学院 | 李洁梅 `gzgs_lijiemei`、梁文铨 `gzgs_liangwenquan` |
| 广州新华学院 | 吕雨书 `xinhua_lvyushu`、陈泓舟 `xinhua_chenhongzhou` |
| 广州理工学院 | 樊浩轩 `sc_afternoon_20261024_03` |
| 广州航海学院 | 雷诗涵 `sc_afternoon_20261024_09`、黄子芸 `sc_afternoon_20261024_07` |

新增的 6 个档案仅用于绑定学校、姓名与分组，未设置可用密码；学生端仍按既有学校+姓名身份流程使用。既有 4 个档案的原账号和原分组未改变。

## 待核实

查涛、郭诺晴在当前学生档案及最新云端提交中均未找到，且交接资料未给出可核实的学校全称。暂未创建账号或入组，避免放错学校；需提供两人的学校全称后补录。

## 变更位置

- 后端：`02_后端/homework_web/dashboard/grading.py`
- 教师页：`02_后端/homework_web/templates/dashboard/teacher_grading.html`
- 回归测试：`02_后端/homework_web/dashboard/tests_p1_views.py`
- 执行与核对脚本：`06_运维/afternoon_review_groups_20261024.py`、`clear_read_only_final_scores_20261024.py`、`verify_afternoon_20261024.py`
