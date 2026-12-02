# SC-05 设备激活入口 + SC-08 快照恢复入口 · 红级落盘证据（2026-12-01）

- 执行：Muse（夏望，主控），2026-12-01 10:03–10:10（MING 本机）
- 授权：2026-12-01 09:44 铭浩亲口“缺的东西补”——SC-05 REQ-1 与 SC-08 设置页恢复入口属已批的缺失项，直接落盘红级文件 `web_desktop_app.py`。
- 范围：只改 `03_前端/web_desktop_app.py` 一个文件，纯新增 147 行、0 删除；未动 `index.html`、未动路由/接口既有行为、未动生产。

## 1. 落盘内容

| 入口 | 位置 | 说明 |
|---|---|---|
| 可靠性中心 `needs_reactivation` 标志 | `build_submission_center()` | 扫描 center items，任一条 `last_error_code == "DEVICE_TOKEN_INVALID"` 即置 `needs_reactivation=True`，并附 `reactivation{count, message, submission_ids}`；无失效条目时为 `False`，不附 reactivation 块 |
| `POST /api/v06/device/reactivate` | do_POST（SC-05 区） | 调已有 `services.device_activation.request_device_token`；成功后把新令牌写回 `client_settings.json` 的 `device_token`（同时写 `device_id`）；只提示、不删本地数据、不自动登录 |
| `GET /api/v06/snapshots` | do_GET（SC-08 区） | 列 `user_data/backups` 下有效快照（名、创建时间、文件数） |
| `POST /api/v06/snapshots/restore` | do_POST（SC-08 区） | 按名恢复指定快照，调已有 `services.user_data_snapshot.restore_snapshot`；名字须严格匹配 `user_data_snapshot_YYYYMMDD-HHMMSS` 且解析后仍在 backups 目录内，否则拒绝；返回恢复前后哈希对比 |

三个 helper：`build_device_reactivation(payload)`、`build_snapshot_list()`、`build_snapshot_restore(payload)`，均在 `build_device_state()` 之后定义。

## 2. 验证（2026-12-01 实测，`.venv-studycheck` Python 3.14.10，cwd=03_前端）

脚本：`C:\Users\hong2\verify_red_ui.py`（校验路径，不碰网络、不写真实 user_data）。

| # | 检查 | 结果 |
|---|---|---|
| 1 | `py_compile web_desktop_app.py` | OK |
| 2 | `build_submission_center()` 含 `needs_reactivation` 标志 | OK（当前无失效条目，`False`） |
| 3 | `build_snapshot_list()` | OK（0 快照，backups 目录正常） |
| 4 | `build_snapshot_restore` 校验：空名/路径穿越（`../evil`）/不存在的快照 | OK，全部拒绝（“请指定/不合法/不存在”） |
| 5 | `build_device_reactivation` 校验：缺 base_url/缺账号/缺密码与激活码 | OK，全部拒绝，未发任何 HTTP 请求 |
| 6 | 三条路由存在于文件 | OK |
| 7 | 前端全量 `pytest tests -q`（03_前端） | **357 passed in 10.11s**，0 失败 |

`git diff --stat`：`03_前端/web_desktop_app.py | 147 +++++++`（纯新增）。

## 3. 未做、待后续

- **前端可见按钮未接**：可靠性中心的“重新激活设备”按钮（v06.js `renderQueue`）与设置页“从快照恢复”按钮（index.html/app.js）尚未渲染——后端入口已就绪，前端接线是下一步，需改 `v06.js`（队列模型在 `window.StudyCheckCore`，定义位置待定位）与设置页。
- **SC-05 #2 结论不变（仍 PASS）**：入口落盘不改变该条 PASS；`plans/SC-05-verify.md` #2 证据格已更新为“已落盘”。
- **SC-08 #3 结论不变（仍 BLOCKED）**：恢复端点只是调用入口，真机真实 `user_data` 恢复演练（R4）仍未发生，仍等 0.13.0 候选包 + 真机（Gate 4 联动）。
- **Django 地址未定**：`request_device_token` 的 `base_url` 由调用方传入；登录界面接线（REQ-2）仍待办，本入口缺 base_url 时返回明确错误，不编地址。
- 恢复前请前端先请用户确认（恢复会覆盖同名本地文件）；恢复本身不删未跟踪文件，坏快照文件不写回。
