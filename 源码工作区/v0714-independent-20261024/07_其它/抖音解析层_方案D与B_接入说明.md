# 抖音解析层：方案 D（第三方/自建解析 API）与方案 B（Cookie 直连）接入说明

> 版本：v0.7.14 ｜ 范围：只改解析/配置层（`services/douyin_dl/`），不改下载引擎、不改 VERSION/构建/后端。
> 关联设计：`outputs/StudyCheck_抖音下载性能优化方案_v0.7.14.md`（Stage 1 / Stage 3）。

---

## 1. 做了什么

| 能力 | 落点 | 默认状态 |
|---|---|---|
| 通用解析源抽象 `ParseSource`（方案 D） | `services/douyin_dl/engine/third_party.py` | **enabled=false、endpoint 空**（不发任何第三方请求） |
| 端点/密钥/字段路径/超时/缓存可配 | `services/douyin_dl/config.py`（`parse_api`） | 全默认值见 §3 |
| `aweme_id → play_addr` TTL 缓存 | `services/douyin_dl/engine/parse_cache.py` | 1800s（30 分钟） |
| 方案 B：Cookie 直连 detail API（X-Bogus） | `services/douyin_dl/engine/b_fast.py` | 无 Cookie 时自动跳过 |
| D→B→A 优先级链 + `source_trace` + 计时 | `services/douyin_dl/engine/parse_chain.py` | 顺序可配置，默认 D→B→A |
| 单测 | `04_测试与联调/tests/test_v0714_parse_layer.py` | 23 条（含本地 mock HTTP 5 类故障） |

统一返回契约（三条路径一致）：

```python
{
  "ok": bool, "play_addr": str, "aweme_id": str, "title": str, "duration": float,
  "headers": dict, "cookies": dict, "expires_at": str, "error_code": str,
  "error": str, "source": "parse_api|b_fast|a_plugin|cache",
  "cached": bool, "elapsed_ms": float, "source_trace": [...], "ui_hint": str,
}
```

---

## 2. 解析优先级链（D → B → A）

```
抖音链接
  └─① parse_api（方案 D：第三方/自建 API，无浏览器）      ← 可配置，默认关闭
       ├ 失败/超时/限流/未配置 → ② b_fast（方案 B：Cookie 直连 API，X-Bogus）
       │                            ├ Cookie 缺失/失效/空响应 → ③ a_plugin
       │                            └ 成功 → 返回（无浏览器窗口）
       └ VIDEO_GONE（删除/私密）→ 立即终止（换源无用）
  └─③ a_plugin（方案 A：headless Edge 插件，最后兜底，~2s/条）
```

- 每一步都写入 `source_trace`：`{source, ok, elapsed_ms, error_code, detail}`；
- 命中缓存时 `source="cache"`、`cached=True`，**不会再请求任何源**；
- 顺序可在配置里改：`parse_chain.order = ["b_fast","parse_api","a_plugin"]`（有 Cookie 时 B 优先）。

---

## 3. 配置项（`services/douyin_dl/config.py`）

### 3.1 `parse_api`（方案 D）

| 字段 | 默认 | 说明 |
|---|---|---|
| `enabled` | **false** | 关闭时不发任何请求（单测已验证） |
| `endpoint` | **""** | 解析接口地址，如 `https://your-parse.example/api/hybrid/video_data` |
| `api_key` | "" | 付费 API 的 key；自建实例可留空 |
| `api_key_header` | `X-API-Key` | key 走 Header 时使用 |
| `api_key_param` | "" | key 走 query 参数时填参数名（如 `token`） |
| `url_param` | `url` | 视频链接放在哪个 query 参数 |
| `field_path` | `[]` | 为空=自动嗅探常见结构；也可写 `["data","video","play_addr","url_list"]` |
| `timeout_seconds` | 8 | 单次解析超时 |
| `cache_ttl_seconds` | 1800 | `aweme_id→play_addr` 缓存 TTL |
| `health_probe_every` | 30 | 每 N 次调用 probe 一次；不可用自动降级 |
| `health_probe_url` | "" | 健康探测地址；空则用 `endpoint` |
| `cache_path` | "" | 空则用 `<user_data>/cache/douyin_parse.json` |

### 3.2 `parse_chain`

```json
{ "parse_chain": { "order": ["parse_api", "b_fast", "a_plugin"] } }
```

### 3.3 配置样例（默认关闭）

```json
{
  "parse_api": {
    "enabled": false,
    "endpoint": "",
    "api_key": "",
    "url_param": "url",
    "field_path": [],
    "timeout_seconds": 8,
    "cache_ttl_seconds": 1800
  },
  "parse_chain": { "order": ["parse_api", "b_fast", "a_plugin"] }
}
```

> **注意**：公开实例 `api.douyin.wtf` 当前返回 404，**不得**作为默认值。默认配置下客户端不会发出任何第三方解析请求。

---

## 4. 响应结构适配（方案 D）

`ParseSource` 支持三类常见返回（`field_path` 为空时自动嗅探）：

1. `data.video.play_addr.url_list[0]`
2. `data.video_url`（字符串，或 `{url/url_list}` 对象）
3. `aweme_detail.video.play_addr.url_list[0]`（含 `data.aweme_detail...` 嵌套）

找不到播放地址 → `PARSE_API_SCHEMA`；同时会尽量带上 `aweme_id/title/duration`。

错误码映射（HTTP / 业务码 / 异常）：

| 上游情况 | 对外 `error_code` |
|---|---|
| 404 / 作品不存在 | `VIDEO_GONE`（不降级） |
| 429 / 限流 | `RATE_LIMITED` |
| 401 / 403 | `AUTH_REQUIRED` |
| 超时 / 网络错误 / 5xx | `PARSE_FAILED` |
| 响应缺播放地址字段 | `PARSE_API_SCHEMA` |
| 未启用 / endpoint 空 | `PARSE_API_DISABLED` |
| probe 失败 | `PARSE_API_UNHEALTHY`（本会话降级） |

---

## 5. 方案 B：Cookie 直连（无浏览器）

- 契约要求 Cookie 含 `ttwid`、`odin_tt`、`passport_csrf_token`（缺任一 → `AUTH_REQUIRED`，不发请求）；
- 用 `system/vendor/douyin-downloader/utils/xbogus.py` 的 `XBogus` 对
  `GET https://www.douyin.com/aweme/v1/web/aweme/detail/?aweme_id=...` 签名；
- 只发往 `www.douyin.com`，Cookie 仅在内存拼接请求头，不落盘、不写日志；
- detail 返回 401/403 或**空 200**（风控常见）→ 标记 Cookie 失效（默认 300s），本会话自动降级到 A；
- 成功取 `aweme_detail.video.play_addr.url_list[0]` + `desc/duration`；
- 无浏览器、无 GUI 窗口；单次 HTTP 解析（实测见 `tmp/parse-layer/report.md`）。

Cookie 来源（按顺序）：显式传入 → `user_data/config/cookies.json` → Edge 默认/Profile 1（沿用 `douyin_service` 的加载器）→ 环境变量 `STUDYCHECK_DOUYIN_COOKIES_JSON`（仅测试用）。

---

## 6. 缓存

- 文件：`<user_data>/cache/douyin_parse.json`（可用 `parse_api.cache_path` 或环境变量 `STUDYCHECK_PARSE_CACHE` 覆盖）；
- 结构：`{"version":1,"entries":{aweme_id:{play_addr,title,duration,headers,cookies,source,cached_at_epoch,expires_at_epoch}}}`；
- 只缓存**成功**结果；读时过期即删；原子写（临时文件 + `os.replace`）；
- 命中时整条链只花读文件时间（典型 <2ms），不请求 D/B/A。

---

## 7. 接入方式（给下载引擎/UI）

```python
from services.douyin_dl.engine.parse_chain import resolve_video, build_default_chain

# 单条
result = resolve_video(url, cookies=cookies_dict)
if result["ok"]:
    play_addr, headers = result["play_addr"], result["headers"]
    # 交给下载层（本任务不改下载引擎）
else:
    print(result["error_code"], result["error"], result["ui_hint"])
```

- `ui_hint` 会在走方案 A（无登录公开模式）或 Cookie 失效时给出中文提示，UI 可直接显示；
- 建议批量场景复用同一个 `ParseChain` 实例（缓存命中率最高），并每批开始前探测一次 Cookie；
- 下载引擎改造（Range 并发/断点续传/校验）由对应负责人接入，不在本层范围。

---

## 8. 自建 Evil0ctal 实例（仅文档，不实际部署）

服务器资源紧张（约 3.6G 内存 / 7G 空闲盘），**本任务未部署任何 Docker 栈**。若后续授权部署，可用如下最小 compose（只暴露单作品解析）：

```yaml
# docker-compose.parse.yml（示例，勿直接用于生产）
services:
  douyin-api:
    image: evil0ctal/douyin_tiktok_download_api:latest
    container_name: sc-douyin-parse
    restart: unless-stopped
    ports:
      - "127.0.0.1:8080:80"      # 只绑本机；由反代加鉴权
    environment:
      - TZ=Asia/Shanghai
    # 官方镜像默认含 PostgreSQL/Redis 依赖；若资源不足，建议改用
    # “sqlite + 关闭缓存”的轻量分支或只取单作品解析接口实现。
```

接入时把 `parse_api.endpoint` 指向 `http://127.0.0.1:8080/api/hybrid/video_data`，
`url_param=url`，`field_path` 通常为 `["data","video","play_addr","url_list"]`；若实例需要
token，填 `api_key` 与 `api_key_header/api_key_param`。

> 资源评估：该镜像完整栈需 PostgreSQL + Redis + 浏览器容器，内存 ≥4G；当前服务器不满足，
> 需用户授权并单独评估，或改用付费 API。

---

## 9. 付费 API 对接样例（TikHub 等）

```json
{
  "parse_api": {
    "enabled": true,
    "endpoint": "https://api.tikhub.io/api/v1/douyin/web/fetch_one_video",
    "api_key": "REPLACE_WITH_TOKEN",
    "api_key_header": "Authorization",
    "url_param": "aweme_id",
    "field_path": ["data", "aweme_detail", "video", "play_addr", "url_list"],
    "timeout_seconds": 6,
    "cache_ttl_seconds": 1800
  }
}
```

注意：
- 不同服务商参数名不同（`url` / `share_url` / `aweme_id`），按文档调整 `url_param`；
- `Authorization: Bearer <token>` 场景可用 `api_key_header=Authorization`，或改用 query 参数（`api_key_param`）；
- 返回结构不同就用 `field_path` 精确指定，避免误判 `PARSE_API_SCHEMA`。

---

## 10. 验证与实测

- 单测：`pytest tests/test_v0714_parse_layer.py -q` → **23 passed**（默认关闭不发请求、三种响应形态、
  真实 HTTP mock 的成功/超时/404/429/401/字段缺失、缓存命中与过期、D→B→A 降级、VIDEO_GONE 短路、
  B 签名与 Cookie 失效降级）；
- 真实链接实测（5 条）：见 `tmp/parse-layer/report.md`（D 本地 mock 端点耗时、B 有/无 Cookie 行为、A 插件耗时、缓存命中示例）；
- 未部署 Docker/PostgreSQL/Redis：构建与验证均在 Windows 本机，未启动任何容器。

---

## 11. 已知边界

1. 第三方播放地址可能带时效/限速/水印，解析成功不等于可下载；下载层仍需校验（本层不越界）。
2. 无 Cookie 时 B 直接跳过（`AUTH_REQUIRED`），链降级到 A，速度较慢——UI 通过 `ui_hint` 明示。
3. 方案 D 端点默认关闭；未配置时链路行为与 v0.7.13 相同（B→A）。
4. 缓存命中不刷新 `play_addr` 的远端时效；过期（1800s）后重新解析。
5. 只解析课程授权链接，不用于批量抓取他人主页（合规章节见设计文档）。
