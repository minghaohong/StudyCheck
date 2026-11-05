# douyin_dl —— StudyCheck F 板块：抖音下载（可插拔多源）

独立、自包含的抖音视频下载功能板块。**不修改 B 板块**（`douyin_service.py` 与 vendor `douyin-downloader` 均冻结），只调用 B 公开函数作为默认源。

## 架构

```
b_contract（B 契约，默认主源）
   ↓ 失败自动降级
yt_dlp（知名开源引擎，fallback-1）
   ↓ 失败自动降级
third_party_api（用户配置的第三方解析服务，只发 URL 不下发 Cookie）
```

## 模块

| 文件 | 职责 |
|---|---|
| `engine/base.py` | 数据模型 + 源适配器抽象 |
| `engine/b_contract.py` | B 契约源（只调 7 个公开函数） |
| `engine/yt_dlp_source.py` | yt-dlp 源（未安装自动跳过） |
| `engine/third_party.py` | 第三方解析 API 通用适配器 |
| `scheduler.py` | 降级链调度 |
| `errors.py` | 错误分级（11 种 failure_reason） |
| `tasks.py` | 任务队列（去重/超时/取消） |
| `cookie.py` | Cookie 三来源加载 |
| `io.py` | 流保存/清单/半成品清理 |
| `config.py` | 多源配置 |
| `cli.py` | CLI 入口 |
| `demo_verify.py` | 离线示例验证（5 场景） |
| `tests/` | 21 项离线测试 |

## 运行

```powershell
cd debug\services
python -m pytest douyin_dl\tests\test_douyin_dl.py -q     # 21 passed
python douyin_dl\demo_verify.py                           # 5/5 示例验证
python -m douyin_dl.cli --dry-run "https://www.douyin.com/video/123"
```

## 配置（config.example.json）

```json
{
  "sources": {
    "order": ["b_contract", "yt_dlp", "third_party_api"],
    "yt_dlp": { "enabled": true },
    "third_party_api": {
      "enabled": false,
      "endpoint": "",
      "timeout_seconds": 15,
      "url_param": "url",
      "field_path": ["data", "video_url"]
    }
  }
}
```

第三方解析源**由团队自行选型配置**，代码不内置任何具体服务；开启后只向第三方转发视频 URL，绝不携带 Cookie。

## 测试铁律

- 测试进程**零外网**（b_contract 注入 fake、第三方用本地假 HTTP 服务）
- mock 只对准公开函数本身，不穿透到 urllib 层（吸取 B 板块 mock 失效教训）
- 每轮迭代全量回归，红即阻塞交付

## 合规

仅用于自有/授权内容；不绕过验证码；不集成来源不明的第三方服务。
