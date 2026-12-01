# SC-01-4 · 含现行 api_token 的历史 zip 包处置意见

- 日期：2026-12-01　分支：release/0.13.0（HEAD b423cca）　作者：SC-13 B 组实现 worker
- 对应缺口：`docs/release/known-issues-0.13.0.md` KI-10（历史 zip 包现行 api_token，门禁之外，FAIL）
- **本文件只是处置意见。未生成新令牌、未停用/轮换旧令牌；“新令牌未生成”本身不动，留给总管裁定。**
  旧令牌轮换/停用按 OVERRIDE 决策永久冻结，本文件不碰。

## 结论先行

1. **KI-10 的“9 个”在本仓无法复现。** 其引用的出处 `05.md:89-101`（见
   `文件库/需交付/20261130_交付/20261130_按项目任务书_整体完成进度.md` §10.5）在本仓
   找不到：全仓搜不到名为 `05.md` 的文件，`git ls-files` 也无此文件。9 这个数
   拿不到按名枚举的清单，本文件不假装它能对上。
2. **可复现的筛查数（2026-12-01 实扫，方法见 §1）是另一组数：**
   全仓 263 个 zip 里，115 个文件名含 `api_token` 字符串；其中 **92 个文件名
   （106 处真实副本，见附录）的配置文件里有非空令牌值**（`backend_api_token` /
   `api_token` 键，值只记长度桶、不记内容）。92 ≠ 9，两者差 83 个。
3. **92 也不等于“现行”。** 非空值分两个长度代（11–32 字符 96 处、>32 字符 13 处，
   见 §2），至少说明令牌值换过代；哪一代是现行值，不读出值就断不出来。
   缩到“现行”那一步必须做哈希比对（值与服务端现行值只比哈希、不打印值），
   由总管/铭浩定（见 §4 时间表 D+3）。
4. **持有人（盘内）：全部在铭浩的小米笔记本 MING（`D:\Dev\StudyCheck`）上，**
   盘内持有人就是洪铭浩本人。**盘外有没有人持有副本，仓里没有任何分发记录可查，**
   未知——唯一能查到的相关分发是 `廖一涵_今晚汇总包_20261130.zip`（11-30 汇总 §10），
   而那个包本次筛查无 `api_token` 命中，不在处置表里。分发清单须铭浩/总管确认（§4 D+3）。
5. **立即能做、不需等裁定的只有一件事：停发。** 处置前不要把这些 zip 再分发
   （KI-10 规避原话）。删除/归档/重打包都要铭浩点头（主机铁律：删改先说一声），
   见 §4。

## 1. 筛查方法（可复现，不含令牌值）

- 范围：`D:\Dev\StudyCheck` 全仓递归（不含 `.git`），2026-12-01 10:47–10:52（CST）。
  263 个 zip。脚本（ASCII，脱离 SSH 会话跑，WMI 拉起）：
  `C:\Users\hong2\sc13-zipscan.ps1`（字符串筛查）与 `sc13-zipval2.ps1`（值级筛查）。
- 两级筛查：
  - L1 字符串级：解包每个条目（>20MB 条目跳过），记 `api_token` 出现次数。
    命中 115 个文件名、1633 处。**这一级只能说明“提到了这个键”，不能说明“有值”。**
    大量命中是源码里的键名（`config_store.py`、`cloud_flow.py` 等），与现行值无关。
  - L2 值级：只看配置文件（`settings.json` / `config.json` / `receiver.json` /
    `config.example.json` / `*.template.json`）里的 `"backend_api_token": "..."` 与
    `"api_token": "..."`，**只记值长度桶（empty / ≤10 / 11–32 / >32）与键名，不记值、
    不记值的前缀、不记哈希**。140 行命中里非空 109 行，对应 92 个文件名。
- 未做的事（有意不做）：没有读出、打印、比对任何令牌值原文；没有对服务端现行值做
  哈希比对（那一步留给总管，见 §4）；没有深挖嵌套 zip 的内容（只记了嵌套文件名，
  如 `20261008_开发全量归档.zip` 内含多份交接包副本——删外层即删内层，见 §3）；
  没有扫 `D:\Dev\StudyCheck` 以外的盘（E 盘、下载目录、网盘同步目录不在本次范围）。

## 2. 筛查结果

| 口径 | 数量 |
|---|---|
| 全仓 zip 总数 | 263 个 |
| L1：含 `api_token` 字符串 | 115 个文件名 |
| L2：配置文件里有非空令牌值 | **92 个文件名 / 106 处真实副本** |
| L2 中 `backend_api_token` 非空 | 106 行（11–32 字符 93 行、>32 字符 13 行） |
| L2 中 `api_token` 非空 | 3 行，全是测试令牌（见下） |
| L2 中空值（模板/占位） | 31 行（`config.example.json` 等，本来就是空的，不处置） |
| 同名多副本的文件名 | 15 个（见 §3） |
| 排除：`tmp/pt/` 下 283 字节测试固件 | 6 处（只含 `version.json` + 8 字节假 exe，已实查排除） |

- **长度代（假说，待哈希比对验证）：** `>32 字符` 的 13 行集中在 2026-10-22～10-24
  的包（`20261022_v0.7.12_portable.zip`、`20261024_v0.8.0～v0.8.5_portable.zip`、
  `StudyCheck-v0.8.1～v0.8.5-portable.zip`、`20261010_v0.3.3_全量交付.zip` 内
  `settings.json`）；其余 96 行是 11–32 字符。两代值不一样，至少换过一次。
  哪一代是现行值，本文件不断言。
- **测试令牌（不属现行值，单列）：** 3 行 `api_token` 非空全在
  `04_测试与联调/run_tests/_it_v060/config.json`（`20261029_源码_0.9.9.zip`、
  `20261029_源码_0.9.11.zip`、`StudyCheck_源码_0.9.9_20261029.zip`），值是测试用
  token，不参与现行值处置，但随包删除时一并处理。
- **脱敏失败单点：** `StudyCheck_完整归档_v0.11.3_20261118.zip`、
  `StudyCheck_归档_20261118_v0.11.3.zip`、`StudyCheck_归档_20261118_v0.11.3_无二进制版.zip`
  三份 11-18 归档的 `07_脱敏配置/student_settings.template.json` 与
  `student_system_settings.template.json` 里 `backend_api_token` 非空——
  名为“脱敏配置”的目录里还有真值，脱敏没做干净。这三份优先处置（§3 A 类）。
- **分布：** 106 处副本按顶层目录：`文件库/` 58 处、`源码工作区/` 42 处、
  `交付/` 4 处、`联调工作区/` 2 处。没有一份在 Git 跟踪文件里
  （`git ls-files` 无 `.zip`），与 KI-10“门禁之外”的定性一致。

## 3. 处置意见（按类）

### A 类 · 11-18 三份归档（最优先）

- `StudyCheck_完整归档_v0.11.3_20261118.zip`（330,217,893 字节，2026-11-18 19:23）
- `StudyCheck_归档_20261118_v0.11.3.zip`（330,056,162 字节，2026-11-18 19:23）
- `StudyCheck_归档_20261118_v0.11.3_无二进制版.zip`（9,182,036 字节，2026-11-18 19:24）
- 位置：`D:\Dev\StudyCheck\交付\`。三份内容基本相同（含同一份脱敏失败的模板）。
- 意见：三份只留一份作归档底本，其余两份删；留的那份把 `07_脱敏配置/` 两个模板的
  `backend_api_token` 置空后重打包（重打包前记原包 sha256 备查），或整包移入离线加密
  归档、不再放 `交付/` 目录下。**不要就地改 zip 里单个文件**（改完哈希对不上，反而
  说不清哪份是原件）。

### B 类 · 便携包（量最大，约 70 个文件名）

- `20260918_v0.9.18_便携包.zip`、`20261022_v0.7.12_portable.zip`、
  `20261024_v0.8.0～v0.8.6_portable.zip`、`20261025_v0.8.7～v0.9.1_portable.zip`、
  `20261026～20261105` 各日便携包、`StudyCheck-v0.8.1～v0.12.1-portable.zip` 等，
  分布在 `文件库/老版本备份/` 与 `源码工作区/.../release安装包/`（多处是同一包的两份
  拷贝，见多副本表）。
- 意见：便携包是发给学生跑的，扩散面最大。只留最新两个版本（v0.12.1 与 v0.12.0 各一
  份）作回归底本，其余全部删除（删前记 sha256 清单）。留下的两份同样要处理：
  要么重打包时把 `system/config/settings.json` 的 `backend_api_token` 置空，
  要么移入离线归档、不再分发。**删前确认：这些旧版有没有人还在用（学生手里有没有）？
  有则先通知、再删盘内副本——删盘内副本拦不住学生手里的旧包，这是轮换冻结下的固有
  残留，见 §5。**

### C 类 · 全量交接 / 归档大包（7 个文件名，含嵌套副本）

- `20261008_开发全量归档.zip`（869,443,842 字节，内含多份交接包嵌套副本）、
  `20261008_上交汇总.zip`、`20261008_全量交接_Codex.zip`、`20261010_v0.3.3_全量交付.zip`、
  `20261010_全量交接.zip`、`20261017/20261018_全量交接*.zip`、`20261022_全量接管包_零基础续作.zip`、
  `20261007_v2.1/v2.2/v2.3_hongminghao_integration_source_candidate.zip`、
  `20261017_v0.5.0_*独立开发包*.zip`（5 份）、`20261117_技术交接包`、
  `20261121_论文板块_工作副本_正式功能版.zip`。
- 意见：这些是交接/归档底本，持有人只有铭浩。整包移入离线加密归档（或删后只留
  sha256 + 目录清单），不要继续放在 `文件库/老版本备份/` 当热数据。
  `20261008_开发全量归档.zip` 一个包里嵌套了多份历史交接包，删外层即清内层，
  优先处理它一个顶多份。

### D 类 · 源码 / 开发记录包（其余）

- `20261029_源码_0.9.9.zip`、`20261029_源码_0.9.11.zip`、`StudyCheck_源码_0.9.9_20261029.zip`、
  `20261103_P1_自查与视频播放开发记录.zip`、`20261109_a710502.zip`、
  `20261012_backend.zip`、`20261012_backend_full.zip`、
  `20261007_前端交付包.zip`、`20261009_抖音官方在线播放套壳监控_交接.zip`、
  `20261010_v0.3.5/v0.3.6_全量交付.zip`、`StudyCheck_v0.11.3_播放修复源码_20261117.zip`、
  `studycheck-client-source-tencent-backend-v0.1.5-20261003.zip` 等。
- 意见：其中令牌值多为代码键名或测试 token，风险低于 B 类；随 C 类一并归档或删除。
  `_it_v060/config.json` 的测试 token 不属现行值，但包删时一并走。

### 多副本（同名 2 处，共 15 个文件名）

- `20261027_v0.9.3_虚拟机修复版_portable.zip`、`20261028_v0.9.4_虚拟机修复版_portable.zip`、
  `20261028_v0.9.6_portable.zip`、`20261029_v0.9.7/v0.9.9/v0.9.10/v0.9.11_portable.zip`、
  `20261030_v0.9.15_portable.zip`、`20261101_v0.9.11.1/v0.9.11.2_portable.zip`、
  `20261104_v0.9.17/v0.9.18_portable.zip`、`StudyCheck-v0.11.1-portable.zip`、
  `StudyCheck-v0.12.0-portable.zip`——每名 2 处（一处在 `20261024_v0.8-0.9_便携包/`，
  一处在 `20261022_历史版本汇总_来自C盘迁移/` 或 `20261104_v0.9.17_muse接力/` 等），
  删时两处一起删，只删一处等于没删。

## 4. 时间表

| 时间 | 动作 | 负责人 | 是否需批 |
|---|---|---|---|
| D+0（2026-12-01） | 停发：任何人不得再分发附录里的包 | 全员 | 不需（KI-10 已要求） |
| D+3 内 | ① 总管/铭浩确认分发清单（这些包发给过谁：微信/网盘/口头）；② 对 106 处副本做哈希比对（包内值哈希 vs 服务端现行值哈希，只比对、不打印值），把“现行值”集合从 92 缩到实数 | 总管 + 铭浩 | 需铭浩确认分发清单 |
| D+7 内 | 按 §3 执行删除 / 离线归档 / 重打包；删前记 sha256 清单，删后复核 | 铭浩点头后执行 | **需铭浩点头**（删他电脑上的文件） |
| D+14 内 | 复核重扫：同一方法再扫一遍，非空值应只剩“总管明确保留的底本”（并注明保留理由），其余为 0 | B 组 / 总管 | 不需 |

## 5. 说清楚的边界

- **轮换冻结下，删包 ≠ 令牌失效。** 旧令牌按 OVERRIDE 冻结不停用、不轮换，
  学生手里已有的旧便携包照样能调接口。删盘内副本只能收“再分发”的口子，
  收不了“已发出去的包”。彻底收口只能等总管裁定轮换——那一步不在本文件里，
  本文件也不替总管定时间。
- **“新令牌未生成”不动。** 本文件不生成新令牌、不提议生成时间，留给总管裁定。
- **KI-10 的“9 个”仍是 open 的数。** 本文件给出的可复现数是 92 个文件名 /
  106 处副本；9 这个数如果总管手里有 `05.md` 原件可对上，请把原件贴进 KI-10
  跟踪来源，本文件届时按哈希比对结果修订。
- 本文件不含任何令牌值原文、前缀、哈希；筛查日志（`sc13-zipscan.log` /
  `sc13-zipval2.log`，在 MING `C:\Users\hong2\` 下）同样只含长度桶，不含值。

## 附录 · 106 处副本清单（文件名 | 修改时间 | 字节 | 路径）

0.9.11.1.zip | 2026-11-01 01:28:38 | 149005238 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\04_测试与联调\patch_0911_stale_build\update_e2e\updates\staging\0.9.11.1.zip
20260918_v0.9.18_便携包.zip | 2026-11-04 13:00:32 | 166904499 | D:\Dev\StudyCheck\文件库\老版本备份\20260918_v0.9.18_便携包.zip
20261010_v0.3.3_全量交付.zip | 2026-10-10 01:58:29 | 273713362 | D:\Dev\StudyCheck\文件库\老版本备份\20261010_v0.3.3_全量交付.zip
20261017_v0.5.0_video_learning_dev.zip | 2026-10-17 14:35:42 | 47093912 | D:\Dev\StudyCheck\文件库\老版本备份\20261017_三板块开发包工作区\20261105_deliverables\20261017_v0.5.0_video_learning_dev.zip
20261017_v0.5.0_作业与自查板块_独立开发包.zip | 2026-10-17 14:40:07 | 47051366 | D:\Dev\StudyCheck\文件库\老版本备份\20261017_三板块独立开发包\20261017_v0.5.0_作业与自查板块_独立开发包.zip
20261017_v0.5.0_学习中心板块_独立开发包.zip | 2026-10-17 14:40:00 | 47046346 | D:\Dev\StudyCheck\文件库\老版本备份\20261017_三板块独立开发包\20261017_v0.5.0_学习中心板块_独立开发包.zip
20261017_v0.5.0_视频学习板块_独立开发包.zip | 2026-10-17 14:40:04 | 47097278 | D:\Dev\StudyCheck\文件库\老版本备份\20261017_三板块独立开发包\20261017_v0.5.0_视频学习板块_独立开发包.zip
20261017_视频学习板块_独立开发包_v0.5.0_20261017.zip | 2026-10-17 16:00:50 | 47097278 | D:\Dev\StudyCheck\文件库\老版本备份\20261017_视频学习板块_独立开发包_v0.5.0_20261017.zip
20261018_全量交接.zip | 2026-10-18 15:52:01 | 199980062 | D:\Dev\StudyCheck\文件库\老版本备份\20261016_E盘Installers历史包\20261018_全量交接.zip
20261018_全量交接_20261017_v2.zip | 2026-10-18 15:52:01 | 199980062 | D:\Dev\StudyCheck\文件库\老版本备份\20261018_全量交接_20261017_v2.zip
20261022_v0.7.12_portable.zip | 2026-10-22 22:08:51 | 148168432 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_v0.7.12_稳定版\20261022_v0.7.12_portable.zip
20261024_v0.8.0_portable.zip | 2026-10-24 12:25:51 | 148369098 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261024_v0.8.0_portable.zip
20261024_v0.8.1_portable.zip | 2026-10-24 13:40:37 | 148372981 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261024_v0.8.1_portable.zip
20261024_v0.8.2_portable.zip | 2026-10-24 14:17:04 | 148372691 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261024_v0.8.2_portable.zip
20261024_v0.8.3_portable.zip | 2026-10-24 15:18:36 | 148374661 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261024_v0.8.3_portable.zip
20261024_v0.8.4_portable.zip | 2026-10-24 16:07:07 | 148376606 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261024_v0.8.4_portable.zip
20261024_v0.8.5_portable.zip | 2026-10-24 20:33:58 | 149417132 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261024_v0.8.5_portable.zip
20261024_v0.8.6_portable.zip | 2026-10-24 20:45:15 | 149413998 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261024_v0.8.6_portable.zip
20261025_v0.8.7_portable.zip | 2026-10-25 15:15:58 | 148393597 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261025_v0.8.7_portable.zip
20261025_v0.9.0_portable.zip | 2026-10-25 16:45:40 | 148396957 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261025_v0.9.0_portable.zip
20261025_v0.9.1_portable.zip | 2026-10-25 18:10:29 | 148398591 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261025_v0.9.1_portable.zip
20261026_v0.9.2_portable.zip | 2026-10-26 23:17:28 | 149427648 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261026_v0.9.2_portable.zip
20261027_v0.9.3_虚拟机修复版_portable.zip | 2026-10-27 20:39:10 | 150568155 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261102_02_完整交付包与源码包\20261027_v0.9.3_虚拟机修复版_portable.zip
20261027_v0.9.3_虚拟机修复版_portable.zip | 2026-10-27 20:39:10 | 150568155 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261027_v0.9.3_虚拟机修复版_portable.zip
20261028_v0.9.4_虚拟机修复版_portable.zip | 2026-10-28 13:04:28 | 150567728 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261102_02_完整交付包与源码包\20261028_v0.9.4_虚拟机修复版_portable.zip
20261028_v0.9.4_虚拟机修复版_portable.zip | 2026-10-28 13:04:28 | 150567728 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261028_v0.9.4_虚拟机修复版_portable.zip
20261028_v0.9.5_portable.zip | 2026-10-28 20:56:29 | 149432020 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261028_v0.9.5_portable.zip
20261028_v0.9.6_portable.zip | 2026-10-28 21:53:32 | 149436633 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261101_01_安装包\20261028_v0.9.6_portable.zip
20261028_v0.9.6_portable.zip | 2026-10-28 21:53:32 | 149436633 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261028_v0.9.6_portable.zip
20261029_v0.9.10_portable.zip | 2026-10-29 09:19:41 | 149459592 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261101_01_安装包\20261029_v0.9.10_portable.zip
20261029_v0.9.10_portable.zip | 2026-10-29 09:19:41 | 149459592 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261029_v0.9.10_portable.zip
20261029_v0.9.11_portable.zip | 2026-10-29 11:29:22 | 148434268 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261101_01_安装包\20261029_v0.9.11_portable.zip
20261029_v0.9.11_portable.zip | 2026-10-29 11:27:50 | 148434268 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261029_v0.9.11_portable.zip
20261029_v0.9.12_portable.zip | 2026-10-29 23:48:09 | 148516854 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261029_v0.9.12_portable.zip
20261029_v0.9.7_portable.zip | 2026-10-29 00:02:46 | 148417889 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261101_01_安装包\20261029_v0.9.7_portable.zip
20261029_v0.9.7_portable.zip | 2026-10-29 00:01:40 | 148417889 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261029_v0.9.7_portable.zip
20261029_v0.9.8_portable.zip | 2026-10-29 00:21:46 | 148422956 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261029_v0.9.8_portable.zip
20261029_v0.9.9_portable.zip | 2026-10-29 02:38:40 | 148430433 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261101_01_安装包\20261029_v0.9.9_portable.zip
20261029_v0.9.9_portable.zip | 2026-10-29 02:35:50 | 148430433 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261029_v0.9.9_portable.zip
20261029_源码_0.9.11.zip | 2026-10-29 11:29:24 | 6492390 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261102_02_完整交付包与源码包\20261029_源码_0.9.11.zip
20261029_源码_0.9.9.zip | 2026-10-29 02:38:58 | 7694905 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261102_02_完整交付包与源码包\20261029_源码_0.9.9.zip
20261030_v0.9.13_portable.zip | 2026-10-30 03:56:56 | 148522707 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261030_v0.9.13_portable.zip
20261030_v0.9.14_portable.zip | 2026-10-30 11:27:40 | 154796975 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261030_v0.9.14_portable.zip
20261030_v0.9.15_portable.zip | 2026-10-30 13:12:28 | 155823795 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261101_01_安装包\20261030_v0.9.15_portable.zip
20261030_v0.9.15_portable.zip | 2026-10-30 13:12:28 | 155823795 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261030_v0.9.15_portable.zip
20261101_v0.9.11.1_portable.zip | 2026-11-01 01:27:54 | 149005238 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261101_01_安装包\20261101_v0.9.11.1_portable.zip
20261101_v0.9.11.1_portable.zip | 2026-11-01 01:27:54 | 149005238 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261101_v0.9.11.1_portable.zip
20261101_v0.9.11.2_portable.zip | 2026-11-01 02:01:58 | 149005785 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自C盘迁移\20261101_01_安装包\20261101_v0.9.11.2_portable.zip
20261101_v0.9.11.2_portable.zip | 2026-11-01 02:01:58 | 149005785 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261101_v0.9.11.2_portable.zip
20261104_v0.9.16_portable.zip | 2026-11-04 03:48:00 | 155152522 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261104_v0.9.16_portable.zip
20261104_v0.9.17_portable.zip | 2026-11-04 07:03:49 | 165850249 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261104_v0.9.17_portable.zip
20261104_v0.9.17_portable.zip | 2026-11-04 07:05:31 | 165850249 | D:\Dev\StudyCheck\文件库\老版本备份\20261104_v0.9.17_muse接力\20261104_v0.9.17_portable.zip
20261104_v0.9.18_portable.zip | 2026-11-04 11:57:02 | 166904499 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自E盘\20261105_02_完整交付包与源码包\20261104_v0.9.18_portable.zip
20261104_v0.9.18_portable.zip | 2026-11-04 11:57:02 | 166904499 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261104_v0.9.18_portable.zip
20261104_v0.9.19_portable.zip | 2026-11-04 22:34:52 | 166904437 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261104_v0.9.19_portable.zip
20261104_v0.9.19_进度恢复修复版_portable.zip | 2026-11-04 22:34:52 | 166904437 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自E盘\20261105_01_安装包\20261104_v0.9.19_进度恢复修复版_portable.zip
20261105_v0.9.20_portable.zip | 2026-11-05 00:43:37 | 166908042 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261105_v0.9.20_portable.zip
20261105_v0.9.21_portable.zip | 2026-11-05 00:48:02 | 166908225 | D:\Dev\StudyCheck\文件库\老版本备份\20261024_v0.8-0.9_便携包\20261105_v0.9.21_portable.zip
20261105_v0.9.21_进度接续与更新修复版_portable.zip | 2026-11-05 00:48:02 | 166908225 | D:\Dev\StudyCheck\文件库\老版本备份\20261022_历史版本汇总_来自E盘\20261105_01_安装包\20261105_v0.9.21_进度接续与更新修复版_portable.zip
StudyCheck-v0.10.1-portable.zip | 2026-11-11 03:30:44 | 164778547 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.10.1-portable.zip
StudyCheck-v0.11.1-portable.zip | 2026-11-13 00:56:35 | 165643073 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.11.1-portable.zip
StudyCheck-v0.11.1-portable.zip | 2026-11-13 01:15:54 | 167815600 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\review-20261113\StudyCheck-v0.11.1-portable.zip
StudyCheck-v0.11.2-portable.zip | 2026-11-13 01:18:35 | 167814557 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\review-20261113\StudyCheck-v0.11.2-portable.zip
StudyCheck-v0.11.3-portable.zip | 2026-11-14 22:31:21 | 166671581 | D:\Dev\StudyCheck\交付\StudyCheck_归档_20261118\09_二进制产物\StudyCheck-v0.11.3-portable.zip
StudyCheck-v0.11.4-portable.zip | 2026-11-18 11:30:23 | 180746275 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.11.4-portable.zip
StudyCheck-v0.12.0-portable.zip | 2026-11-20 23:04:30 | 178802559 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.12.0-portable.zip
StudyCheck-v0.12.0-portable.zip | 2026-11-20 15:47:18 | 178777226 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\_旧构建_20261120_1545\StudyCheck-v0.12.0-portable.zip
StudyCheck-v0.12.1-portable.zip | 2026-11-21 18:09:31 | 178806232 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.12.1-portable.zip
StudyCheck-v0.8.1-portable.zip | 2026-10-24 13:40:37 | 148372981 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.8.1-portable.zip
StudyCheck-v0.8.2-portable.zip | 2026-10-24 14:17:04 | 148372691 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.8.2-portable.zip
StudyCheck-v0.8.3-portable.zip | 2026-10-24 15:18:36 | 148374661 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.8.3-portable.zip
StudyCheck-v0.8.4-portable.zip | 2026-10-24 16:07:07 | 148376606 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.8.4-portable.zip
StudyCheck-v0.8.5-portable.zip | 2026-10-24 20:33:58 | 149417132 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.8.5-portable.zip
StudyCheck-v0.8.6-portable.zip | 2026-10-24 20:45:15 | 149413998 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.8.6-portable.zip
StudyCheck-v0.8.7-portable.zip | 2026-10-25 15:15:58 | 148393597 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.8.7-portable.zip
StudyCheck-v0.9.0-portable.zip | 2026-10-25 16:45:40 | 148396957 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.0-portable.zip
StudyCheck-v0.9.1-portable.zip | 2026-10-25 18:10:29 | 148398591 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.1-portable.zip
StudyCheck-v0.9.10-portable.zip | 2026-10-29 09:19:41 | 149459592 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.10-portable.zip
StudyCheck-v0.9.11-portable.zip | 2026-10-29 11:27:50 | 148434268 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.11-portable.zip
StudyCheck-v0.9.11.1-portable.zip | 2026-11-01 01:27:54 | 149005238 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.11.1-portable.zip
StudyCheck-v0.9.11.2-portable.zip | 2026-11-01 02:01:58 | 149005785 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.11.2-portable.zip
StudyCheck-v0.9.12-portable.zip | 2026-10-29 23:48:09 | 148516854 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.12-portable.zip
StudyCheck-v0.9.13-portable.zip | 2026-10-30 03:56:56 | 148522707 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.13-portable.zip
StudyCheck-v0.9.14-portable.zip | 2026-10-30 11:27:40 | 154796975 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.14-portable.zip
StudyCheck-v0.9.15-portable.zip | 2026-10-30 13:12:28 | 155823795 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.15-portable.zip
StudyCheck-v0.9.16-portable.zip | 2026-11-04 03:48:00 | 155152522 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.16-portable.zip
StudyCheck-v0.9.17-portable.zip | 2026-11-04 07:03:49 | 165850249 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.17-portable.zip
StudyCheck-v0.9.18-portable.zip | 2026-11-04 11:57:02 | 166904499 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.18-portable.zip
StudyCheck-v0.9.19-portable.zip | 2026-11-04 22:34:52 | 166904437 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.19-portable.zip
StudyCheck-v0.9.2-portable.zip | 2026-10-26 23:17:28 | 149427648 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.2-portable.zip
StudyCheck-v0.9.20-portable.zip | 2026-11-05 00:43:37 | 166908042 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.20-portable.zip
StudyCheck-v0.9.21-portable.zip | 2026-11-05 00:48:02 | 166908225 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.21-portable.zip
StudyCheck-v0.9.22-portable.zip | 2026-11-11 02:40:42 | 164777015 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.22-portable.zip
StudyCheck-v0.9.3-虚拟机修复版-portable.zip | 2026-10-27 20:39:10 | 150568155 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.3-虚拟机修复版-portable.zip
StudyCheck-v0.9.4-虚拟机修复版-portable.zip | 2026-10-28 13:04:28 | 150567728 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.4-虚拟机修复版-portable.zip
StudyCheck-v0.9.5-portable.zip | 2026-10-28 20:56:29 | 149432020 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.5-portable.zip
StudyCheck-v0.9.6-portable.zip | 2026-10-28 21:53:32 | 149436633 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.6-portable.zip
StudyCheck-v0.9.7-portable.zip | 2026-10-29 00:01:40 | 148417889 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.7-portable.zip
StudyCheck-v0.9.8-portable.zip | 2026-10-29 00:21:46 | 148422956 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.8-portable.zip
StudyCheck-v0.9.9-portable.zip | 2026-10-29 02:35:50 | 148430433 | D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.9.9-portable.zip
StudyCheck_全量交接_20261017.zip | 2026-10-17 21:22:10 | 95051858 | D:\Dev\StudyCheck\联调工作区\collected-20261020\full-handoff\StudyCheck_全量交接_20261017_v2\05_第一轮交接包\StudyCheck_全量交接_20261017.zip
StudyCheck_完整归档_v0.11.3_20261118.zip | 2026-11-18 19:23:56 | 330217893 | D:\Dev\StudyCheck\交付\StudyCheck_完整归档_v0.11.3_20261118.zip
StudyCheck_归档_20261118_v0.11.3.zip | 2026-11-18 19:23:49 | 330056162 | D:\Dev\StudyCheck\交付\StudyCheck_归档_20261118_v0.11.3.zip
StudyCheck_归档_20261118_v0.11.3_无二进制版.zip | 2026-11-18 19:24:02 | 9182036 | D:\Dev\StudyCheck\交付\StudyCheck_归档_20261118_v0.11.3_无二进制版.zip
StudyCheck_源码_0.9.9_20261029.zip | 2026-10-29 02:38:52 | 7694905 | D:\Dev\StudyCheck\源码工作区\StudyCheck_源码_0.9.9_20261029.zip
StudyCheck_视频学习板块_独立开发包_v0.5.0_20261017(1).zip | 2026-10-17 16:00:50 | 47097278 | D:\Dev\StudyCheck\联调工作区\collected-20261020\full-handoff\StudyCheck_全量交接_20261017_v2\02_当前项目数据\StudyCheck_交接包\01_原始开发包\StudyCheck_视频学习板块_独立开发包_v0.5.0_20261017(1).zip
