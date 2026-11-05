# StudyCheck 微信备注统一 — 写入故障报告

生成时间：2026-11-01 17:50
执行器：`C:\Users\hong2\WorkBuddy\2026-10-29-17-21-34\wx_remark_runner.py`
环境：`.tools\wechat-mcp-eval\.venv`（pyweixin）
微信版本：4.1.15.56（Weixin.exe，PID 47484 / 主窗曾被收进托盘后已唤起）

## 一、结论

**读取正常，写入失败。** 按交接待办要求，已停止一切写入，只完成身份映射、修改预览与本报告；未改用坐标点击、未按 OCR 猜位置。

- 读取联系人：**正常**，一次成功读到 695 个联系人并已缓存（`04_测试与联调/wechat_remark_backup/contacts-cache.json`）。
- 读取资料页：**正常**，`get_friend_profile` 可返回昵称/备注/微信号/地区。
- 修改备注：**失败**，函数正常返回、无异常抛出，但数据库**没有任何变化**。

## 二、失败位置（精确到调用）

```
pyweixin.FriendSettings.change_remark(old, new, search_pages=0,
                                      is_maximize=False, close_weixin=False)
  └─ Navigator.open_friend_profile(friend=old)        ← 通过
  └─ 点「更多」→ press down → press enter             ← 通过
  └─ remarkAndtag_window = Windows.EditContactWindow  ← 通过（编辑窗确实打开）
  └─ remark_edit.set_text(remark)                     ← ★ 静默失效，无异常
  └─ confirm_button.click_input()                     ← 执行了，但保存的是原值
```

致命点在 `remark_edit.set_text(remark)`：目标控件是 `mmui::XLineEdit`（Qt 自绘），uiautomation 的 `set_text` 走 ValuePattern，对该控件不生效且不报错。

## 三、证据链

| 步骤 | 实测结果 |
|---|---|
| 调用 `change_remark('曼', '26级｜新华｜计科｜黄思曼｜【学习平台】')` | 无异常，耗时 5.3~9 秒 |
| 调用 `change_remark('新华26计科创卓 黄思曼/学习平台', 同目标)` | 无异常 |
| 数据库回读（`contact` 表） | `nick_name='曼'`，`remark='新华26计科创卓 黄思曼/学习平台'` — **旧值未变** |
| 全文搜索新格式 | `26级｜新华` 命中 **0 条** |
| `get_friend_profile(新备注)` | `NoSuchFriendError 查无此人` |
| 通讯录全量复查 | 标准格式（4 个「｜」+【学习平台】）计数 **0 个** |
| 现有 5 个错格式备注 | 全部保持原样，**未被破坏** |

## 四、已排除的写入方案（均已实测）

| 方案 | 结果 |
|---|---|
| ValuePattern.SetValue | 调用成功、值不变 |
| uiautomation SendKeys 中文 | 只进去 ASCII（`26`），中文丢弃 |
| Ctrl+V 粘贴（剪贴板已确认写入成功） | 无反应 |
| Shift+Insert | 无反应 |
| Ctrl+Shift+V | 无反应 |
| SendInput + KEYEVENTF_UNICODE 逐字符注入 | 无反应 |
| 真实鼠标点入输入框后再注入 | 无反应 |
| 右键菜单「粘贴」 | 微信备注框无该菜单项 |
| Ctrl+A / Delete 清空 | **有效**（说明键盘事件确实到达控件） |
| SendKeys("abc123") | **有效**（说明 ASCII 可输入） |

推论：控件接受键盘事件，但拒绝所有非真实键盘产生的文本（粘贴、Unicode 注入），且中文需经输入法提交。微信疑似对注入事件做了过滤。

## 五、Codex 当时的成功如何解释

从其会话 JSONL 提取到唯一一次成功记录（call_c9e0a05d…）：

```
pyweixin.FriendSettings.change_remark('黑少爷', '新华26人工创新 陈柱睿/学习平台',
                                      search_pages=0, is_maximize=False, close_weixin=False)
→ 9.7 秒，verified=true，profile 备注已变为新值
```

其后批量 4 人（call_079cf53c…）在 **30.2 秒被超时终止**，输出为空 —— 这就是交接文档里"脚本在读取联系人阶段报错并中止"的真实原因（不是读联系人失败，是批量超时被 kill）。

关于单次为何能成功、现在不能：**无定论**。可核实的客观差异是微信主窗状态——本次多次尝试期间微信主窗一度被收进托盘（`mmui` 窗口数 0），`pyweixin` 在无主窗时必然失败；恢复主窗后仍是原名未变。建议在微信**完全重启、主界面正常空闲**时再复测一次单条。

## 六、当前可用产出

| 产出 | 路径 |
|---|---|
| 身份映射与修改预览（JSON） | `04_测试与联调/wechat_remark_backup/preview-20261101.json` |
| 联系人缓存（695 个） | `04_测试与联调/wechat_remark_backup/contacts-cache.json` |
| 修改前备份（可回滚） | `04_测试与联调/wechat_remark_backup/apply-*.json` |
| 修订版分类报告 | `05_文档/StudyCheck_微信标准备注与分类_20261101_修订版.md` |
| 执行器（默认 dry-run） | `C:\Users\hong2\WorkBuddy\2026-10-29-17-21-34\wx_remark_runner.py` |

## 七、下一步建议（按风险从低到高）

1. **重启微信后单条复测**（成本最低）：完全退出微信再登录，等主界面稳定，用执行器只改 1 人并数据库回读。若通，再按每批 10 人推进。
2. **引导式半自动**：脚本负责稳定导航到每个人的「设置备注和标签」编辑窗并把目标文本放进剪贴板，由人按一次 Ctrl+V + 回车（真实按键微信接受）。21 人约 2 分钟，准确率最高。
3. **降低微信版本**：若确认新版拦截注入事件，回到旧版本可恢复 pyweixin 写入能力（需评估其它功能影响）。
4. 不建议直接改写本地数据库：加密库 + 服务端同步会覆盖或冲突，存在数据损坏风险。

## 八、明确未做的事

- 未修改任何联系人备注（数据库已逐条核实）。
- 未向任何微信群发送消息。
- 未修改「佛大曾亚光教授」。
- 未对缺专业、同名、名单外联系人做任何猜测性修改。
