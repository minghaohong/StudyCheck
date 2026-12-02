# SC-09-5 改判核实：FAIL → 建议 BLOCKED（2026-12-01）

> 核实人：C 组改判 worker（Muse 子代理）｜分支 release/0.13.0，HEAD b423cca｜只读核实，未改业务代码
> 验收项：测试服与正式服的令牌、数据库、域名完全不同（核查人检查配置）（`plans/SC-09-verify.md` #5，原结论 FAIL）
> 结论先行：**建议 BLOCKED**——隔离设计在仓库侧已核实到位（端口/路径/令牌全部分离），但测试服从未安装、测试域名未定，无法做两侧配置对比。

## 1. 核实结果（隔离设计到位）

- `Muse改动/sc_test.env.example`（我拉回全文核实）：
  - `DJANGO_SECRET_KEY=<安装时现生成>`，并注明"生产 staging.env 的值绝不复制到这里"；
  - 两库均在 `/srv/studycheck/test/runtime/data/`（accounts.sqlite3、review_results.sqlite3）；
  - `DEVICE_TOKEN_VERIFY_SECRET=<安装时现生成>`；
  - 测试域名 `test.和美绣品.top` **只出现在注释里**："定下测试域名后追加，例如：DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost,test.和美绣品.top"，`DJANGO_CSRF_TRUSTED_ORIGINS=https://test.和美绣品.top` 一行也被注释掉——域名未定，DNS 未配。
  - 真实文件装在 `/srv/studycheck/test/secrets/test.env`（0600 root），绝不进仓库。
- `Muse改动/sc_test_web.service`、`sc_test_receiver.service` 在仓库存在（`dir` 实查）：均为未安装的 unit 文件（closeout 称 web 绑 127.0.0.1:**18880**、receiver **18791**，生产为 18800/18790；我未独立复核 service 文件内容，以 closeout 所述为准，见 §3 备注）。
- `docs/cloud.md` 为实体文档（closeout 称 2026-11-26 服务器只读实查端口 18880/18791 空闲——服务器端结论，我未独立复核，见 §3 备注）。

## 2. 阻塞条件原文

> 两侧配置对比做不了，因为测试服这一侧不存在：测试服未安装（sc-test-web/receiver service 待上线，未启用）、测试域名未定（DNS 未配），且 0.13.0 处于上线冻结期。
> 解锁路径：铭浩定下测试域名 → DNS 配好 → 冻结解除后安装测试服 → 两侧 env/nginx 配置逐项对比（令牌/数据库/域名）并留证据。解锁责任人：铭浩（定域名、解除冻结）、测试服安装负责人。

## 3. 备注：引用与自核的边界

- 本文件 §1 中"端口 18880/18791 已在服务器上实查为空闲"与 service 文件的端口细节引自 closeout（2026-12-01 SC-09 worker），我未登录服务器复核——按任务工作区限定（只读全仓库），服务器端状态不在本次核实范围内。BLOCKED 结论不依赖该细节：仅凭"测试域名未定 + 测试服未安装"（仓库侧已证实）即成立。

## 4. 核实命令与退出码（均 2026-12-01 实跑，ssh exit 0 除注明外）

| 命令 | 结果 |
|---|---|
| scp `Muse改动/sc_test.env.example` 回本机读全文 | 域名行均被注释；密钥均为"安装时现生成"占位 |
| `dir /B Muse改动\sc_test_web.service Muse改动\sc_test_receiver.service` | 两文件均存在（仓库内 unit 文件） |
| `grep -n test\.\|DOMAIN\|SECRET\|TOKEN\|18880\|18791 sc_test.env.example` | `:11-12` 域名注释行；`:9`、`:20` 安装时现生成 |
