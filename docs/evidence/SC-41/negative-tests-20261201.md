# SC-41 · 六类反例测试补齐（2026-12-01）

任务：20261201-0460-sc41-negative-tests　日期：2026-12-01
对象：`源码工作区\v0714-independent-20261024\tools\verify\check_episode_md.py`

## 结论

- 六类反例**全部被体检拦截**（ERROR，CLI EXIT=1）；控样（合规 2 集）仍为 ERROR 0。
- 新测试 12/12 通过；既有契约测试 7/7 通过；SC-42 正向样本仍为 ERROR 0、EXIT=0。
- 修复只动体检工具 `check_episode_md.py`；`md_spec.reconcile()` 与 `03_前端` 业务代码未动；
  单集缺题面仍只 WARN（既有口径未变）。

## 修复前实测：5 类真漏判（探针，临时 fixture，不依赖真实学生 MD）

| # | 反例 | 修复前 |
|---|------|--------|
| 1a | 时长段为空（`- P001 标题｜｜url`） | ERROR 0：P001 行被解析器静默丢弃，只剩 1 集 |
| 1b | 整段时长缺失（`- P001 标题｜url`） | ERROR 0：同上 |
| 2 | 写“约 20 分钟” | ERROR 1：原有逻辑已拦（解析不出真实时长） |
| 3 | 半角分隔（`P5:标题|19:59|url`，整份） | ERROR 0：0 集，仅 WARN，EXIT=0 |
| 4 | 章节题面（两集共用同一题面） | ERROR 0 |
| 5 | 规格块未同步（表头集数 3 / 总时长 9999s / P001 sec 改 12345s） | ERROR 0：`reconcile()` 只比列表长度、URL、题面摘要，不看表头与逐集 sec |
| 6a | 逐集卡与课程册卡混用（+ L001 卡） | ERROR 0 |
| 6b | 逐集行与章节标题混排（`## 第一章/第二章`） | ERROR 0 |

## 修复（check_episode_md.py，最小改动）

- 新增 `_malformed_episode_rows()` / `_report_malformed_rows()`：疑似分集行
  （以 `P` + 集号开头、带视频链接，但没过 `EPISODE_PLAIN_LINE_RE` 严格形态）
  → ERROR「分集行格式不合规」，附行号与原行文本。覆盖 1a / 1b / 3。
  无卡时有疑似行则报 ERROR、无疑似行才报旧 WARN；逐集形态下有卡也补报丢弃的行；
  课程册形态不跑（另有自己的形态）。
- 新增 `_spec_extra_problems()`：表头 `episode_count` / `total_seconds`、
  逐集 `sec` 对分集行时长 → ERROR「规格块对账失败」。覆盖 5。
  报错口径与 `reconcile()` 一致；`md_spec.reconcile()` 本体未动，
  导入路径（`analyze_markdown_structure`）行为保持原样。
- 多集共用同一题面 → ERROR「题面疑似章节题面」。覆盖 4。
- 混合形态 → ERROR「混合形态」：逐集卡与课程册卡并存（6a）；
  逐集行与 `第 X 章/节` 标题混排（6b）。

## 测试文件

`源码工作区\v0714-independent-20261024\04_测试与联调\tests\test_check_episode_md_negative_cases.py`
（12 个测试；每类至少一个；临时 fixture；每个测试断言 `check_file()` 产生 ERROR
且错误信息含可定位关键词，部分另断言 CLI EXIT=1）

- 控样：`test_valid_control_passes`（合规 2 集，ERROR 0，防误报）
- 回归防护：`test_unrecognized_file_still_only_warns`（无卡无疑似行，仍只 WARN）
- 1a `test_missing_duration_empty_segment`、1b `test_missing_duration_segment`
- 2 `test_approximate_duration`
- 3 `test_half_width_separators`（另断言 episode_count == 0）
- 4 `test_chapter_level_question_shared`
- 5a `test_spec_episode_count_mismatch`、5b `test_spec_total_seconds_mismatch`、
  5c `test_spec_episode_seconds_mismatch`
- 6a `test_mixed_episode_and_archive_cards`、6b `test_mixed_episode_rows_and_chapter_headings`

## 运行命令与结果

```powershell
cd D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024
python -m pytest "04_测试与联调\tests\test_check_episode_md_negative_cases.py" -q
# 12 passed in 1.95s

python -m pytest "04_测试与联调\tests\test_v20261109_md_spec_contract.py" -q
# 7 passed in 0.32s（回归：缺题面/缺评分块/缺规格块口径、规格 round-trip 均未破）

# 正向样本（SC-42，10 集）+ fixture --strict
python tools\verify\check_episode_md.py "D:\Dev\StudyCheck\docs\evidence\SC-42\generated_10ep\26-E2E-001_SC42正向样例_逐集个人作业.md" --verify-remote --remote-fixture "D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json" --strict
# [通过] 10 集，ERROR 0，WARN 0；EXIT=0

# 负向样本 negative_wrong_link.md + fixture
python tools\verify\check_episode_md.py "D:\Dev\StudyCheck\docs\evidence\SC-41\negative_wrong_link.md" --verify-remote --remote-fixture "D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json"
# [失败] 11 集，ERROR 2，WARN 1；EXIT=1
#   P008 远端时长偏差超过 ±2s：本地 953s vs 远端 732s（fixture）
#   P035 远端时长偏差超过 ±2s：本地 732s vs 远端 262s（fixture）
```

## REQ-3 裁决：SC-41 验收目标更正

- 更正后目标：**原件实测 P008 / P035 共 2 张错配**（详见同目录 `correction.md`）。
  旧口径「11 张错配」出自自制模拟样本（`K1_模拟11张卡错链.md`），不写进原件验收口径。
- 本次复核：`negative_wrong_link.md`（11 卡聚焦样本，P008 改 `?p=35`、P035 改 `?p=36`）
  远端校验恰好 2 条 ERROR（见上），与原件实测 2 张一致；fixture 真值
  （p=8=953s、p=35=732s、p=36=262s）取自 `BV1tDsgzxECr` 的真实 view 接口。
- **NOT RUN**：原文「39 集指 31P」的整本原件未在本仓留存，整本原件复核未跑，不编造。

## 改动文件

- 改：`源码工作区\v0714-independent-20261024\tools\verify\check_episode_md.py`
  （新检查 + docstring 一段；已落盘，见提交 `ad15eda`）
- 增：`源码工作区\v0714-independent-20261024\04_测试与联调\tests\test_check_episode_md_negative_cases.py`
  （已落盘，见提交 `31a4516`）
- 增：本证据文件 `docs\evidence\SC-41\negative-tests-20261201.md`
- 未改：红级文件、`.gitleaksignore`、契约正文、`md_spec.py` / `md_parser.py`、
  生产服务与数据库（上线冻结：未发版、未部署）。
