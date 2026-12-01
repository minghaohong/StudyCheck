# REQ-SC14-CONFIG（草稿，待总协调审批落盘）

> SC-14 学习记录器 · 配置草稿。实现方只写草稿、不改红级文件。
> 红级文件：`02_后端/homework_web/homework_web/settings.py`。

## 背景

代码侧已用 `getattr(settings, ..., 默认值)` 兜底，未落盘前按默认值运行；
本 REQ 把默认值写进 settings（环境变量可改），与现有
`TELEMETRY_*` 配置同一风格。

## 请求落盘

在 settings.py 的 M5 telemetry 配置段追加：

```python
# SC-14：学习事件限流单独桶（600 条/小时/机），与旧 30 条桶分开算。
LEARNING_MAX_EVENTS_PER_HOUR = int(os.getenv("LEARNING_MAX_EVENTS_PER_HOUR", "600"))
# SC-14：客户端本地单日事件文件上限（字节），默认 2MB。
LEARNING_DAILY_MAX_BYTES = int(os.getenv("LEARNING_DAILY_MAX_BYTES", str(2 * 1024 * 1024)))
# SC-14：同一视频心跳合并窗口（秒），默认 5 秒。
LEARNING_MERGE_WINDOW_SECONDS = float(os.getenv("LEARNING_MERGE_WINDOW_SECONDS", "5.0"))
```

## 说明

- `LEARNING_MAX_EVENTS_PER_HOUR` 已被服务端视图读取
  （`telemetry/views.py::_learning_limit`），settings 未落盘时默认 600。
- `LEARNING_DAILY_MAX_BYTES` / `LEARNING_MERGE_WINDOW_SECONDS` 当前由
  客户端 `services/learning_recorder.py` 的同名常量承载（2MB / 5 秒）；
  客户端是否改为读服务端下发配置，由主控另定，本 REQ 只定服务端默认值。
- `DJANGO_DEBUG` 等既有配置项不动；不新增令牌、不改保留期。
