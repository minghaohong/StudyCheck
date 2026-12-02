# REQ-SC14-DESIGN（草稿，待总协调审批落盘）

> SC-14 学习记录器 · 设计决策草稿。对应评估计划 `docs/evidence/SC-14/scope-plan-20261201.md` §六开放决策 1–3、5。
> 总协调已定口径（本实现照此做）：事件服务端存 `ClientEvent`（新增 `learning_*` 类型），
> 同时客户端本地留 jsonl 审计副本带 prev_hash 链。

## 决策 1：事件落点——服务端入库 + 客户端 jsonl 审计副本（双路）

- 服务端：复用 `ClientEvent`，`EventType` 新增 6 个学习类型
  （`telemetry/models.py` 已改，`event_type` 字段长度 16 → 32，
  **迁移文件由总协调执行 `makemigrations telemetry` 生成，实现方未建迁移**）。
- 客户端：`03_前端/services/learning_recorder.py` 写
  `user_data/data/records/{student_id}/{日期}.jsonl`（`path_context.DATA_DIR` 下，
  与 telemetry_sink 的数据目录口径一致），每行带 `prev_hash` 链式哈希。
- 两路关系：jsonl 是合并后的审计副本（5 秒合并窗口），服务端是完整事件流；
  MD 统计以服务端事件为准，两者计数可以不同，已写进用户说明。

## 决策 2：事件类型清单（6 种，与 SC-33 有效时长口径对齐）

`learning_heartbeat` / `video_start` / `video_end` / `submit` / `page_stay` / `paste`。
心跳有效时长沿用 SC-33 口径：空档阈值 30.0 秒、服务端 `server_epoch` 基准；
MD 生成器里单条心跳贡献封顶 30.0 × merged_count 秒。
`paste` 只记发生（`{"occurred": true}`），不记内容；与 SC-32 信任分信号共用
同一事件源，不另采一套（SC-32 实现时直接读 `ClientEvent` 的 paste 事件）。

## 决策 3：限流与采样口径

- 服务端：学习事件单独桶 600 条/小时/机（`LEARNING_MAX_EVENTS_PER_HOUR`，
  默认 600）；旧三类仍 30 条/小时/机，两桶分开计数（`telemetry/views.py` 已实现）。
- 客户端：同一视频 5 秒合并窗口（只合 jsonl 尾行，链不断）；单日 2MB 封顶，
  写满停写并留 `{日期}.capped` 标记，次日新文件链重新起头；不做随机采样
  （采样会让 MD 统计值对不上原始事件，SC-14-2 要求两者一致）。

## 决策 4：MD 统计口径（metrics.md 六指标，窗口按日）

见 `02_后端/docs/learning-record.md` §3：完成率按当日 video_end 视频数；
按时率、正确率记"未设置"（无截止时间、无逐题判分落库，不编数）；
有效时长为心跳秒数和；剩余视频数需目标视频数才出；风险沿用 metrics.md §6
（当日无提交记 `not_submitted`）。周 zip 包内恒为 7 个 MD，缺失日为
"当日无学习事件"MD。

## 决策 5：用户说明落点

`02_后端/docs/learning-record.md`（新建，已落盘），含隐私章节
（不记录作答正文、不截屏、不记录按键内容，三项逐条在场）。
