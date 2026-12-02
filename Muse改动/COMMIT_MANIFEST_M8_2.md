# COMMIT MANIFEST — M8 第 2 段（测试服）

本清单列出本次 M8 第 2 段提交包含的文件与提交信息，供核对。
提交分支：dev/muse-taskbook。提交前缀：M8:。

## 新增文件（9 个）

| 文件 | 说明 |
|---|---|
| docs/cloud.md | 云环境文档：域名、端口、目录、服务清单、环境变量名、隔离表 |
| Muse改动/sc_test_web.service | 测试 web systemd 单元（sc-test-web，端口 18880） |
| Muse改动/sc_test_receiver.service | 测试 receiver systemd 单元（sc-test-receiver，端口 18791） |
| Muse改动/sc_test.env.example | 测试 env 模板（占位，无真值） |
| Muse改动/sc_test_receiver.json.example | 测试 receiver.json 模板（占位，无真值） |
| Muse改动/sc_test_caddy_snippet | Caddy 反代模板（占位域名 test.和美绣品.top） |
| Muse改动/sc_test_preflight.sh | 安装前置检查（只读） |
| Muse改动/sc_test_install.sh | 测试服安装脚本（root；默认只装不启动） |
| Muse改动/sc_test_verify.sh | 装后校验脚本（只读） |
| Muse改动/M8_云环境第二段_20261126.md | 本段完成报告（侦察、设计、验证证据、待定项） |
| Muse改动/COMMIT_MANIFEST_M8_2.md | 本清单 |

## 不包含

- 铭浩未提交的 4 个文件：CHANGELOG.md、03_前端/web_ui_probe/index.html、05_文档/20261123_论文学习板块合并与优化.md、03_前端/tests/test_thesis_module_contract.py —— 未碰、未提交。
- 其他路（M5/M3/M9）的文件 —— 未碰。
- 生产服务、生产数据库、生产凭证 —— 未碰（只读侦察）。
- 桌面完成报告 —— 协调员统一更新，本路不动。

## 验证（见报告 §四）

- bash -n 三脚本全过；模板 JSON 有效；部署产物隔离 grep 零命中。
- 服务器 preflight 干跑 exit 0（只读）。
- systemd-analyze verify 两单元 exit 0（/tmp 同结构替身）。
- MING Django 测试 env：check 无问题，migrate 全应用，空库建成。
