# StudyCheck 微信群同步执行器

## 工作方式

服务器保存通报和发送任务；登录微信的 Windows 专用电脑主动领取自己被授权的任务，调用现有 `wechat-automation` 发送，再把真实结果回传服务器。服务器不保存微信登录信息，也不会把结果不明确的任务自动重新发送。

## 服务器配置

部署代码并执行 Django 增量迁移后，为测试群创建稳定渠道编号，例如 `studycheck-test-group`。群显示名称可以修改，渠道编号启用后不要复用给其他群。

为专用电脑创建或轮换受限凭证：

```powershell
python manage.py create_wechat_executor "StudyCheck微信专用电脑" --channel studycheck-test-group
```

命令只显示一次原始凭证；数据库仅保存 SHA-256 哈希。不要把凭证写入源码或交接文档。

## 专用电脑配置

复制 `wechat_executor.config.example.json` 为电脑本地私有配置，填写：

- `server_url`：StudyCheck 教师后台 HTTPS 根地址。
- `token`：服务器命令显示的一次性凭证。
- `wechat_skill_dir`：本机 `wechat-automation` 技能目录。
- `channels`：稳定渠道编号到微信中精确群名的映射。

单次领取测试：

```powershell
python wechat_executor.py --config C:\StudyCheck-WeChat\config.json --once
```

持续领取：

```powershell
python wechat_executor.py --config C:\StudyCheck-WeChat\config.json --interval 15
```

## 结果判定

- `成功`：微信自动化同步模式明确返回成功，并已回传服务器。
- `失败`：明确未找到微信群、微信窗口或输入框等；后台保留错误，人工决定是否重试。
- `待人工核查`：执行器领取后失联或回传失败，无法判断是否已经发出。系统不会自动重发。

教师可在 `/teacher/wechat-delivery/` 查看消息群、发送任务、失败原因和专用电脑最后在线时间。

## 首次正式发送限制

先使用渠道编号独立的测试群，消息开头写“【系统测试】”。正式群首次启用前，需核对通报预览、群的精确名称、稳定渠道编号、发送时间和提醒范围，并取得用户明确授权。
