# SC-45-4 README 乱码修复（UTF-8）· 修复与回归证据

- 卡：SC-45 依赖锁定与新机一条命令启动，第 4 项
- 日期：2026-12-01
- 分支：release/0.13.0，HEAD b423cca（任务开始时核对）
- 验收原文：修复 README 乱码（统一 UTF-8）
- 结论：已修复并回归通过，建议改判 PASS（见末节）

## 1. 口径来源

- 任务书原文（2026-11-21 项目任务书第六部分 SC-45 第 4 项），实际出处为
  `文件库/板块交付/20261130_汇总/_分人验收/05_黄君御.md:175` 原文步骤。
  plans 文件注明的 `sc_split/05_黄君御.md:30-31` 在仓库内未找到该路径，
  以上为实际找到的原文出处。
- PDF 口径（`docs/evidence/PDF_COVERAGE_20261201.json`，本文件未改动）：
  SC-45-4 为 NOT_RUN，证据栏写“2026-12-01 无复核证据（11-30 实测 19 处乱码）”，
  待办为“核 U+FFFD 并修复”。

## 2. 11-30 的“19 处乱码”到底是什么

分人验收 `05_黄君御.md:183` 的实测：旧版
`源码工作区/v0714-independent-20261024/03_前端/README.md`（1490 字节）是
“典型双重编码乱码（UTF-8 里装着 GBK 解码后的字）”，命中 19 处，
行号 :3、:7、:10、:15-17、:19-24，
例 `:3` 的 `褰撳墠涓绘祦绋嬫槸妗岄潰绔鐢熻蒋浠讹紝涓嶅啀浣跨敤鏃х綉椤电鍏ュ彛銆?`。

该旧版已不在仓库中：提交 b70b0e8（R1 T-E1+T-F3）把它重写为干净中文 38 行。
现版文件自述：“上一版因编码转换出错，全篇汉字显示为乱码，已按可辨认的内容重写”；
其中 2026-05-24 一节的原始汉字已丢失、任何编码都还原不回来（文件内自述），
只保留了两条命令/调用链。本次不重构该节，只核编码。

## 3. 本次实查（修复前）

范围：仓根 `README.md` + `源码工作区/v0714-independent-20261024/` 下全部 README 类文件，
共 24 个（以 `git ls-files` 跟踪清单为准，排除 `.tools/`、`.venv` 等第三方目录）。
逐文件读字节：strict UTF-8 解码、U+FFFD 计数、BOM、双重编码 mojibake 特征
（`Ã`/`â€`/`æ`/`ðŸ` 残留、`锟斤拷`）、连续 3 个以上的 `?`（2026-11-05 损坏模式）。

结果：23 个文件全部干净；唯一问题 1 处：

| 文件 | 问题 |
|---|---|
| `源码工作区/v0714-independent-20261024/03_前端/README.md` | 带 UTF-8 BOM（1732B）。文件末尾自述“本文件的编码是 UTF-8（无 BOM）”，自述与实际不符 |

仓库 md 编码口径（同日实测）：421 个跟踪 md 文件，带 BOM 的仅 3 个，非 UTF-8 的 0 个，
即口径为 UTF-8 无 BOM。该 README 的 BOM 与口径不符。

其余 23 个文件：strict UTF-8 解码全部通过，U+FFFD 均为 0，零 mojibake 特征，
无连续 3 个 `?`。仓根 `README.md`（13815B、265 行、无 BOM、U+FFFD=0）编码干净，
工作树上它已有他人的 3 行未提交改动，原样未动。

注：此前已有的单文件复核 `docs/evidence/SC-45/readme-utf8-check-20261201.txt`
只查了 `03_前端/README.md` 的 U+FFFD（0 个），未查 BOM，故漏了这一处；
本证据覆盖全部 24 个文件并补上 BOM 项。

## 4. 修复

只改 1 个文件、只改编码：

- 文件：`源码工作区/v0714-independent-20261024/03_前端/README.md`
- 操作：去掉开头的 3 字节 UTF-8 BOM，1732B → 1729B；正文一字未动。
- 复核：去掉前后正文 SHA-256 一致，
  `329073e3c5bac07ababe005d1dc93b3987dc696b6380a6fe37d388f29c574da4`；
  修复后 strict UTF-8 解码通过，38 行不变，U+FFFD=0，无 BOM；
  文件自述“无 BOM”现为真。

## 5. 回归检查

新增 `scripts/check_readme_encoding.py`（Python 3，零依赖）：
范围与第 3 节一致（仓根 README.md + v0714 下全部 README*，以 git 跟踪清单为准）；
逐文件查 BOM、strict UTF-8 解码、U+FFFD=0、mojibake 特征、`???`；
通过返回 0，任一文件不通过返回 1。

运行（MING，Python 3.14）：

```text
python -X utf8 scripts\check_readme_encoding.py
```

输出（退出码 0）：

```text
scanned 24 README files under D:\Dev\StudyCheck
[OK ] README.md | 13815B 265 lines
[OK ] 源码工作区\v0714-independent-20261024\02_后端\homework_web\README.md | 3768B 108 lines
[OK ] 源码工作区\v0714-independent-20261024\02_后端\ops\staging\README.md | 1488B 30 lines
[OK ] 源码工作区\v0714-independent-20261024\02_后端\README.md | 7642B 258 lines
[OK ] 源码工作区\v0714-independent-20261024\02_后端\tools\README_微信群同步.md | 2188B 50 lines
[OK ] 源码工作区\v0714-independent-20261024\03_前端\README.md | 1729B 38 lines
[OK ] 源码工作区\v0714-independent-20261024\03_前端\README_RELEASE_STUDENT.md | 2288B 28 lines
[OK ] 源码工作区\v0714-independent-20261024\03_前端\services\douyin_dl\README.md | 2323B 70 lines
[OK ] 源码工作区\v0714-independent-20261024\03_前端\system\vendor\douyin-downloader\README.md | 18802B 580 lines
[OK ] 源码工作区\v0714-independent-20261024\03_前端\system\vendor\douyin-downloader\README.zh-CN.md | 17640B 590 lines
[OK ] 源码工作区\v0714-independent-20261024\04_测试与联调\个人逐集续学MD_最终包_20261102\03_待核对暂不发放\README_本目录已清空.md | 370B 6 lines
[OK ] 源码工作区\v0714-independent-20261024\04_测试与联调\个人逐集续学MD_最终包_20261102\_source_extract\README.md | 480B 5 lines
[OK ] 源码工作区\v0714-independent-20261024\04_测试与联调\个人逐集续学MD_最终包_20261102\README_发放与核对说明.md | 3850B 46 lines
[OK ] 源码工作区\v0714-independent-20261024\04_测试与联调\个人逐集续学MD_最终包_v2_20261102\03_待核对暂不发放\README_本目录已清空.md | 370B 6 lines
[OK ] 源码工作区\v0714-independent-20261024\04_测试与联调\个人逐集续学MD_最终包_v2_20261102\README_发放与核对说明.md | 925B 14 lines
[OK ] 源码工作区\v0714-independent-20261024\04_测试与联调\汇总大包逐人复核_20261102\StudyCheck_个人逐集续学_汇总大包_20261102\README_汇总说明.md | 4201B 61 lines
[OK ] 源码工作区\v0714-independent-20261024\06_运维\live-merge-20261104\test_backend\homework_web\README.md | 3768B 108 lines
[OK ] 源码工作区\v0714-independent-20261024\06_运维\live-merge-20261104\test_backend\ops\staging\README.md | 1488B 30 lines
[OK ] 源码工作区\v0714-independent-20261024\06_运维\live-merge-20261104\test_backend\README.md | 7642B 258 lines
[OK ] 源码工作区\v0714-independent-20261024\06_运维\live-merge-20261104\test_backend\tools\README_微信群同步.md | 2188B 50 lines
[OK ] 源码工作区\v0714-independent-20261024\07_其它\README_FIRST.md | 7515B 154 lines
[OK ] 源码工作区\v0714-independent-20261024\07_其它\README_V0.5.3.md | 4121B 75 lines
[OK ] 源码工作区\v0714-independent-20261024\07_其它\StudyCheck_独立进度查询站\README.md | 674B 14 lines
[OK ] 源码工作区\v0714-independent-20261024\StudyCheck_交接包_20261101\README_交接说明.md | 2298B 71 lines
TOTAL 24 BAD 0
PASS
```

## 6. 改判建议

SC-45-4 由 NOT_RUN 改 PASS，条件已满足：24 个 README 文件全文 strict UTF-8、
U+FFFD=0、零 mojibake，唯一编码偏差（03_前端 README 的 BOM）已去除且正文 SHA-256 不变，
回归检查 `scripts/check_readme_encoding.py` 全绿（TOTAL 24 BAD 0，退出码 0）。
`docs/evidence/PDF_COVERAGE_20261201.json/.md` 由总协调统一落盘，本文件未改动。

## 7. 范围外观察（未修，供后续）

- 同目录另 2 个带 BOM 的 md 文件不是 README 类文件，按本次任务范围未动：
  `03_前端/工作流结构说明.md`、`03_前端/回顾总结说明_UTF8.md`
  （前者还是 `03_前端/README.md` 里链接的“工作流说明”）。
  建议后续顺手去 BOM，与仓库无 BOM 口径一致。
- plans 文件顶部的“本卡当前通过率：0%”与表内 4 PASS 不一致，为既有问题，未动。

## 8. 本次改动清单

- 改：`源码工作区/v0714-independent-20261024/03_前端/README.md`（仅去 3 字节 BOM）
- 新：`scripts/check_readme_encoding.py`（回归检查）
- 新：`docs/evidence/SC-45/readme-utf8-fix-20261201.md`（本文件）
- 改：`plans/SC-45-verify.md`（仅 #4 行证据与小结修订语）
- 未动：git 未提交；未碰生产、令牌、红级文件、`docs/handover/*`、
  `docs/evidence/PDF_COVERAGE_20261201.json/.md`。
