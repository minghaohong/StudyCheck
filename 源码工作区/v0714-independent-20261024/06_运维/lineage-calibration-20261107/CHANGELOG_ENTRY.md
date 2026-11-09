### 2026-11-07 00:13 — 91人统计校准并补入产品经理个人链（Codex）
- 改动：以用户提供的《视频作业完成统计_2026-11-06(2).csv》作为91人、累计3244/目标9528的冻结校准下限；教师端个人逐集续学进度新增“统计表校准”口径和产品经理学习小组筛选。原79人的历史缺口被补齐但不会压低更高的实时证据；张智文、李洁梅、梁文铨、吕雨书、吴奕枫、李宇航、梁培杰、许炜昊、郭良玺、龙静怡、廖晓熙、樊浩轩共12人加入个人链。原“作业接续进度”按一批提交内不同作业卡数量累计的规则保持不变。
- 原因：铭浩要求补齐统计差异、将12名产品经理组学生纳入个人链，并配合该统计表汇报。
- 文件：发布 `/srv/studycheck/releases/sc-20261107-068-lineage-calibration`；更新运行数据 `/srv/studycheck/runtime/data/personal_episode_lineage.json`；修改 `dashboard/course_lineage.py`、`dashboard/personal_lineage.py`、`templates/dashboard/personal_lineage.html`。部署前数据、旧日志、旧版本指针及候选清单备份在 `/srv/studycheck/backups/deployments/20261107-lineage-calibration/`。
- 验证：候选和生产集成核验均通过：91人全部匹配、产品经理组12人、目标9528、统计校准3244；`manage.py check` 无问题；分组、进度及作业卡累计相关29项回归测试全部通过；`studycheck-web.service` active，`/health/` 返回 ok 且无降级。
- 回滚：将 `/srv/studycheck/current` 原子切回备份记录中的旧版本 `/srv/studycheck/releases/sc-20261106-067-homework-batch-count`，从备份目录恢复 `personal_episode_lineage.json`，然后重启 `studycheck-web.service`。

