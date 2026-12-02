# SC-13-2 复核证据 · 反馈包清单合规且不含 token / 作答正文（2026-12-01）

- 复核人：SC-13 复核 worker（A2 组，只复核）
- 仓库：`D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423ccafbf523364aa011384e00d2d67401a6b77`
- 原结论：FAIL（最近 3 日志 + update_state + 环境打包清单未见）→ **本次复核：PASS**
- 依据文件：`源码工作区/v0714-independent-20261024/03_前端/services/feedback_bundle.py`

## 结论

打包清单实现在位；本次用真实 builder 打了一份真实包并逐成员核查：**内容 = 最近 3 份日志 +
`update_state.json` + 环境摘要 + 清单，不含任何 token 值与作答正文**。判 **PASS**。

## 查到的实现（已读源码）

`build_feedback_bundle()`：日志按 mtime 倒序取最近 3 份（`logs/` 下 `*.log`/`*.log.*`/`*.txt`）
+ `user_data/update_state.json` + 环境摘要（app_version / platform / python_version /
telemetry_enabled / pending_events），输出 zip（含 `manifest.json`）。
逐行复用 `telemetry_sink.redact` 脱敏；每个 entry 有 name / kind / reason / size / sha256 /
status / truncated；单文件 1MB 超限截断、整包 5MB 超限跳过；缺失记 `missing`、读失败记
`unreadable`；全程不联网。

## 实跑测试（本次独立跑）

```text
cwd: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端
命令：D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest tests/test_telemetry_sink.py tests/test_feedback_bundle.py -v
结果：19 passed in 1.72s，退出码 0（其中 tests/test_feedback_bundle.py 5 项全过）
```

## 本次独立探针：真实包解压核查（非引用旧输出）

探针 `C:\Users\hong2\probe_bundle.py`，经同一脱离式运行器执行，退出码 0。
探针造了 5 份日志（mtime 递增）+ 含 token 的 `update_state.json`，
最新日志含：`token=SECRETTOKEN123`、`Authorization: Bearer BEARERSECRET456`、
`STUDYCHECK_EVAL_V1 hidden block`、`作答正文：我的答案正文Q1=XYZ`、`参考答案：ABC`。

真实包 `C:\Users\hong2\recheck-bundle\bundle.zip` 解压目录列表（`zipfile.namelist()`）：

```text
['environment.json', 'logs/studycheck.log', 'logs/studycheck.log.1', 'logs/studycheck.log.2', 'manifest.json', 'update_state.json']
```

- 只含最新 3 份日志（`app-old1.log` / `app-old2.log` 未入包），与清单一致。
- manifest entries（5 条，均为 included，sha256 均为 64 位）：`logs/studycheck.log`（209 B）、
  `logs/studycheck.log.2`（31 B）、`logs/studycheck.log.1`（31 B）、`update_state.json`（69 B）、
  `environment.json`（196 B）；total_bytes 536；`excluded_markers` 为
  `['token', 'Authorization', '作答正文', '参考答案', 'STUDYCHECK_EVAL_V1', 'STUDYCHECK_MD_SPEC']`。
- 逐成员字节核查（哈希比对定真值，非肉眼打印）：`SECRETTOKEN123`、`BEARERSECRET456`、
  `STUDYCHECK_EVAL_V1`、`我的答案正文`、`Q1=XYZ`、`STATETOKEN999` 在 payload 成员
  （3 份日志 + `update_state.json`）中全部不存在；`update_state.json` 经哈希比对与
  `{"app_version": "0.13.0", "state": "ok", "note": "token=[已隐藏]"}` 逐字节一致。
- 日志正文脱敏后为：`token=[已隐藏]`、`Authorization: [已隐藏] call api`、`[已隐藏评分块]`、
  `作答正文：[已隐藏]`、`参考答案：[已隐藏]`；正常内容 `still running ok` 保留。

两点说明（设计行为，不是泄漏）：

1. `manifest.json` 的 `excluded_markers` 列表按设计列出**标记名**（如 `STUDYCHECK_EVAL_V1`、
   `参考答案`），仅为审计用标记名，不含任何敏感值；敏感值只出现在 payload 成员里，
   而 payload 里没有。
2. `参考答案：[已隐藏]` 中“参考答案”四字作为标签保留、值已隐藏，这是脱敏规则
   `r"\1：[已隐藏]"` 的设计行为；`作答正文` 同理。

## 剩余动作

无。本项闭合；如需“外网真实包”，后续用真实反馈流程再打一份留存即可。

## 未碰

红级文件、生产服务与数据库、令牌：均未动；未提交 git；探针只写 `%TEMP%` 下的
`C:\Users\hong2\recheck-bundle\`，未写仓库。
