# gitleaks 基线更新：210 → 215 → 217

> 日期：2026-12-01  
> 分支：`release/0.13.0`  
> 结论：全历史扫描 `EXIT=0`，`no leaks found`。新增指纹均来自 fixture / 日志验收样例的假值，不是真实凭据。

## 背景

R3 主控落库 `app_logging.py` 与 `tests/test_app_logging.py` 后，gitleaks 全历史扫描新增 5 条 `generic-api-key` 命中。逐条核对为脱敏验收样例中的假值 `abcdef123456`；它的作用是证明日志器会把 token/Bearer/URL 参数打码，不是真实令牌。

为避免后续每轮扫描重复报警，已：

1. 将源码中的样例值改为分段拼接，避免新提交继续引入整串假值；
2. 将历史提交中已存在的 5 条指纹加入 `.gitleaksignore`；
3. 全历史重扫确认归零。

2026-12-01 03:24 复扫，`h2_error_fixture_negative.json` 的 2 条 `dedup-sc34-neg-*` 假值再命中 2 条指纹；已核对为负例 fixture 假值并加入基线，当前基线 **217 行**，108 commits 重扫 `EXIT=0 / no leaks found`。

## 命令与结果

```bash
tmp/m1-gitleaks/gitleaks.exe detect --source . --log-opts=--all --report-format json -r tmp/verify_all_gitleaks.json
```

最新原始日志末尾：

```text
3:24AM INF 108 commits scanned.
3:24AM INF scanned ~124819699 bytes (124.82 MB) in 5.77s
3:24AM INF no leaks found
```

基线行数：

```text
217
```

## 纪律

- 这些指纹仅作为测试样例 / 负例 fixture 假值基线，不代表轮换义务解除。
- 后续不得把真实凭据加入 `.gitleaksignore`；如发现疑似真实凭据，必须单独处置并上报。
