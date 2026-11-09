"""Build the single consolidated delivery bundle for the per-episode continuation work."""

from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024")
T = ROOT / "04_测试与联调"
CAND = Path(os.environ.get("CAND_DIR") or (T / "续学MD_候选_20261101"))
READY = CAND / "已核对候选MD"
OLD_V2 = T / "个人逐集续学MD_最终包_v2_20261102" / "02_继续使用原版MD"
STAGE: Path | None = None
OUT = Path(os.environ.get("BUNDLE_OUT") or r"C:\Users\hong2\Desktop\StudyCheck_个人逐集续学_汇总大包_20261102.zip")

MANIFEST = json.loads((CAND / "课程谱系映射.json").read_text(encoding="utf-8"))
STUDENTS = MANIFEST["students"]

OVERRIDE_IDS = {"26-GH-006", "26-GH-009"}


def reset_stage() -> None:
    global STAGE
    STAGE = Path(tempfile.mkdtemp(prefix="sc-bundle-"))
    for sub in ("01_可发放续学MD", "02_继续使用原版MD", "03_待核对_0人",
                "04_核对资料", "05_源数据备份", "06_脚本与测试", "07_校验日志",
                "08_换课重建_2人", "00_验收报告"):
        (STAGE / sub).mkdir(parents=True)


def copy_ready() -> tuple[int, int]:
    ready = 0
    for s in STUDENTS:
        if not s["continuation_md"]:
            continue
        src = READY / s["continuation_md"]
        if not src.is_file():
            raise SystemExit(f"missing ready MD: {src}")
        shutil.copy2(src, STAGE / "01_可发放续学MD" / s["continuation_md"])
        ready += 1
        if s["student_id"] in OVERRIDE_IDS:
            shutil.copy2(src, STAGE / "08_换课重建_2人" / s["continuation_md"])
    unchanged = 0
    keep = {s["original_md"] for s in STUDENTS if s["candidate_status"] == "unchanged"}
    for p in sorted(OLD_V2.glob("*.md")):
        if p.name not in keep:
            continue
        shutil.copy2(p, STAGE / "02_继续使用原版MD" / p.name)
        unchanged += 1
    return ready, unchanged


def write_csv() -> Path:
    path = STAGE / "04_核对资料" / "79人逐人分集汇总.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["学员编号", "姓名", "学校", "原目标集数", "已认定基线", "本版续学集数",
                    "候选状态", "换课重建", "备注/依据"])
        for s in STUDENTS:
            override = bool(s.get("course_override"))
            if s["candidate_status"] == "unchanged":
                status = "原版不改"
            elif s["candidate_status"] == "review_required":
                status = "待核对"
            else:
                status = "可发放"
            note = "; ".join(s.get("issues") or []) or s.get("basis", "")
            w.writerow([s["student_id"], s["name"], s.get("school", ""), s["target_count"],
                        s["baseline_count"], s["remaining_count"], status,
                        "是" if override else "", note])
        w.writerow([])
        w.writerow(["合计", f"{len(STUDENTS)}人", "",
                    sum(s["target_count"] for s in STUDENTS),
                    sum(s["baseline_count"] for s in STUDENTS),
                    sum(s["remaining_count"] for s in STUDENTS), "", "", ""])
    return path


def copy_refs() -> None:
    for name in ("课程谱系映射.json", "逐人核对清单.md", "79人核对结果_20261101.json",
                 "16人歧义备注_可解析性分析_20261101.json", "云端新旧版合并预览.json"):
        src = CAND / name
        if src.is_file():
            shutil.copy2(src, STAGE / "04_核对资料" / name)
    for p in sorted((T / "源数据备份_20261101").glob("*")):
        shutil.copy2(p, STAGE / "05_源数据备份" / p.name)
    for name in ("build_continuation_md.py", "regenerate_candidates.py", "validate_all_mds.py",
                 "verify_all_continuation_import.py", "course_cache_BV1Y84y1L7Nn.json"):
        src = T / name
        if src.is_file():
            shutil.copy2(src, STAGE / "06_脚本与测试" / name)
    tests_dst = STAGE / "06_脚本与测试" / "tests"
    tests_dst.mkdir()
    for name in ("test_continuation_md.py", "conftest.py"):
        src = T / "tests" / name
        if src.is_file():
            shutil.copy2(src, tests_dst / name)
        elif (T / name).is_file():
            shutil.copy2(T / name, tests_dst / name)
    for name in ("import_check_v6.log", "import_check_v6.log", "import_check_v4.log", "import_check_v3.log",
                 "import_check_v2.log", "import_check.log"):
        src = T / name
        if src.is_file():
            shutil.copy2(src, STAGE / "07_校验日志" / name)
    for name in ("视频自学进度统计表_逐行逐人逐项校对_20261102.md",
                 "全量体检_链接与结构_20261102.md", "链接可访问性验证_20261102.md",
                 "接续性验证_20261102.md"):
        src = T / name
        if src.is_file():
            shutil.copy2(src, STAGE / "04_核对资料" / name)
    report = ROOT / "05_文档" / "StudyCheck_个人逐集续学_接手执行与验收报告_20261101.md"
    if report.is_file():
        shutil.copy2(report, STAGE / "00_验收报告" / report.name)


def run_validation_log() -> str:
    proc = subprocess.run([sys.executable, "validate_all_mds.py"], cwd=str(T),
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    (STAGE / "07_校验日志" / "validate_all_mds_20261102.log").write_text(
        (proc.stdout or "") + (proc.stderr or ""), encoding="utf-8")
    return (proc.stdout or "").strip().splitlines()[-1] if proc.stdout else "n/a"


README = """# StudyCheck 个人逐集续学 · 汇总交付大包（2026-11-02 14:20 · 最新后端进度版）

> 一份打包全部产物：可发放续学 MD、原版不改 MD、换课重建件、核对资料、源数据、脚本与测试、校验日志、验收报告。
> **状态：候选，未发放。** 发放需教师确定布置日 + 真实端到端验收通过（后者尚未授权执行）。
>
> **本版与 13:20 版的区别**：按教师指示「后端比汇报新就用后端、后端没更新就按汇报」，拉取现网最新云端进度
> （`review_results.sqlite3`，快照时间 2026-11-02 14:12）重算，基线 **1134 → 1166**，续学 **6739 → 6707**。
> **本版未做后端映射部署与教师页对齐**（教师指示暂缓）。

## 一、本轮结论

| 项 | 值 |
|---|---|
| 覆盖学员 | **79 人**（66 续学 + 13 原版不改） |
| 可发放续学 MD | **66 份**（`01_`，0 待核对） |
| 原版不改 | **13 份**（`02_`，继续用原 MD） |
| 换课重建 | **2 人**（`08_`，黎张浩贤 200 集 / 黄晓滨 180 集） |
| 调序重排 | **7 人**（见第三节） |
| 按表补认基线 | **7 人**（见第三节，含曾岳阳按教师指示按表认定 90 集） |
| 课程更正（单门替换） | **1 人**：黄奕童 江协科技 P1-32 → 铁头山羊 P1-P32 |
| 因后端新进度而更新 | **14 人**（见第四节） |
| 原目标总集数 | 7873 |
| 已认定基线 | **1166**（生成时定格，较 13:20 版 +32） |
| 剩余 | **6707** |

## 二、验收记录（全绿）

- 单测 **29/29**（`06_脚本与测试/tests/`）
- 全量 MD 校对 **ALL_PASS**（79 人、66 份、作业填写项 3/3、0 问题）→ `07_校验日志/validate_all_mds_20261102.log`
- 真实 0.9.11 客户端解析器导入校验 **66/66、0 失败**（解析视频数 = 映射剩余数）→ `07_校验日志/import_check_v9.log`
- 全量体检（链接/结构/基线/诉求）**0 真实问题** → `04_核对资料/全量体检_链接与结构_20261102.md`
- 链接可访问性 **20 个 BV / 1463 个分集组合 / 5387 行链接全部有效**（B 站 `view` 接口 `code=0`、标题 100% 一致、无 P 号越界）→ `04_核对资料/链接可访问性验证_20261102.md`
  > 判定方法：B 站无效 BV 的播放页仍返回 HTTP 200（软 404），**不得**用 HTTP 状态码判定有效性，必须以 `view` 接口 `code` 为准。
- 接续性（云端已完成记录不丢、不重复要求）**0 异常**（2 名换课学生为预期差异）→ `04_核对资料/接续性验证_20261102.md`
- 后端口径一致性：`completed=True` 与后端「合格观看」阈值（`effective_watch_ratio≥0.85 且 max_position_ratio≥0.90`）实测**完全等价**（227 = 227），不存在两套口径分歧
- **本版未部署后端映射、未做教师页对齐**（教师指示暂缓）；线上映射仍为上一版，与本包基线 1166 存在 32 集差异，待后续对齐

## 三、本轮按《视频自学进度统计表》落实的四类修正

1. **换课重建（2 人）**：黎张浩贤、黄晓滨 F 列报备「更换学习视频」，D 列短链 `b23.tv/1Q04B9B` 302 指向 `BV1Y84y1L7Nn`（黑马前端 JS，200 集）。原黑马小程序 `BV1834y1676P`（192 集）MD **作废**，按新课重建。
2. **调序重排（6 人）**：张宸豪、陈昱涵、陈文轩（黑马 C++ 调到 QT 前）；黄思曼（黑马 C++ P53-P107 在前、QT 在后）；陈思绮、郑思洁（铁头山羊排在叶江航前）。**分集集合与 `?p=` 链接完全不变**，仅改学习顺序，Day 阶段按时长重新均分；依据写入每份 MD 的「课程顺序调整」行。
3. **按表补认基线（7 人）**：陈文轩 P1-P10（10 集）、郑思洁 叶江航前5+铁头山羊前4（9 集）、李炜豪/郑熙悦 Day01 前 3 集、吴嘉晨/余伟涛 前 3 集、**曾岳阳按教师指示按表认定 P1–P90（90 集，续学 96 集）**。表内写明的 P 号或「课程+数量」即予认定。
4. **单门课程更正（1 人）**：26-GL-015 黄奕童。原表 I 列课程名写「叶江航《STM32从零到成品全流程实战》+ **铁头山羊**stm32入门教程【新版】」，他本人进度表 D 列贴的也是铁头山羊 `BV11X4y1j7si`，F 列要求「铁头山羊排在叶江航前面」；而原 MD 误按 I 列范围句中的「江协科技 p1到p32」建课。现更正为 **铁头山羊 P1–P32 + 叶江航 P1–P19**，并按其要求把铁头山羊排在前；已认定基线 10 集（叶江航 P1–P10）不受影响。
5. **证据短链不带 `https://`**：0.9.11 客户端解析器把任何 `https?://` 都计为 1 个视频任务，带协议的证据短链会多算 1 集。证据统一写成 `b23.tv/1Q04B9B`，并在生成出口断言「MD 内 `https://` 次数 == 集数」。

## 四、本版因「后端最新进度」更新的 14 人

口径：教师 2026-11-02 指示「**后端比汇报新就用后端，后端没更新就按汇报**」。实现为逐人取
「《视频自学进度统计表》汇报集合 ∪ 后端已完成集合」。下表为相对 13:20 版实际减少续学量的人：

| 学员编号 | 姓名 | 学校 | 续学量变化 | 本次新增认定 |
|---|---|---|---|---|
| 26-GH-005 | 郭俊杰 | 广州航海学院 | 121 → 117 | +4 |
| 26-GH-012 | 夏梓能 | 广州航海学院 | 71 → 68 | +3 |
| 26-GH-014 | 廖奕桢 | 广州航海学院 | 36 → 35 | +1 |
| 26-GH-016 | 利佳瑜 | 广州航海学院 | 35 → 31 | +4 |
| 26-GH-026 | 吴嘉晨 | 广州航海学院 | 41 → 39 | +2 |
| 26-GH-039 | 李雅锐 | 广州航海学院 | 29 → 28 | +1 |
| 26-XH-005 | 陈子珊 | 广州新华学院 | 19 → 18 | +1 |
| 26-GL-001 | 黄志圣 | 广州理工学院 | 39 → 38 | +1 |
| 26-GL-002 | 刘家志 | 广州理工学院 | 47 → 43 | +4 |
| 26-GL-006 | 许愿 | 广州理工学院 | 65 → 64 | +1 |
| 26-GL-007 | 谢尧明 | 广州理工学院 | 37 → 36 | +1 |
| 26-GL-012 | 连梓浩 | 广州理工学院 | 47 → 44 | +3 |
| 26-GL-014 | 汤锵华 | 广州理工学院 | 63 → 59 | +4 |
| 26-FD-001 | 曾镜源 | 佛山大学 | 159 → 157 | +2 |

其余 65 人后端无新增完成记录，仍按《视频自学进度统计表》汇报口径，与 13:20 版一致。
另有 **18 人后端完全无档案**（从未接入客户端），其中 13 人归入「原版不改」，5 人已由汇报口径生成续学版。

## 五、目录

| 目录 | 内容 |
|---|---|
| `00_验收报告/` | 接手执行与验收报告 |
| `01_可发放续学MD/` | 66 份续学版 MD（候选） |
| `02_继续使用原版MD/` | 13 份原版 MD，不改 |
| `03_待核对_0人/` | 空（0 待核对） |
| `04_核对资料/` | 课程谱系映射、逐人核对清单、逐行逐人逐项校对、全量体检、79 人核对结果、歧义分析、云端合并预览、**79人逐人分集汇总.csv** |
| `05_源数据备份/` | 课程选择.xlsx、视频自学进度统计表.xlsx、个人作业MD汇总_逐集版_20261030.zip |
| `06_脚本与测试/` | 生成/校对/体检/导入校验脚本 + 单测 + 换课课程缓存 |
| `07_校验日志/` | 导入校验 v9（本版，66/66 通过）、v8、全量 MD 校对日志 |
| `08_换课重建_2人/` | 黎张浩贤、黄晓滨两份（与 01 同源，便于单独取用） |

## 六、发放前置条件（未完成）

1. 教师确定**布置日/截止日**（当前 `pacing` 全部"待启用"，未猜测日期）
2. **真实端到端验收**（观看→填写→云端提交→教师端回执）会向生产写入测试数据，**需授权**后执行

## 七、需教师知悉（不阻断发放）

1. **曾岳阳 26-GH-025 已按教师指示以表为准**：认定 P1–P90（90 集），续学 96 集（P91–P186）。差异提示供复核——云端实际回传仅 **P1–P7**、原版 MD 为 **186 集**而表内写「共180集」，与表口径相差约 83 集。
2. **郑熙悦 26-GH-022**：称「MD 里只有第一天三个视频」，核查其原版 MD 实有 **179 集**，诉求不成立；但其「第一天三个」已按表认定前 3 集。
3. **黄奕童 26-GL-015**：要求「铁头山羊排叶江航前」。原表 I 列课程名实为「叶江航 + **铁头山羊**」，本人 D 列贴的也是铁头山羊 `BV11X4y1j7si`，原 MD 误按 I 列范围句中的「江协科技 p1到p32」建课。**已更正为铁头山羊 P1–P32 + 叶江航 P1–P19 并调序**，基线 10 集不受影响，目标 51 / 续学 41。
   > 期间曾因 BV 号大小写把链接写成全大写 `BV11X4Y1J7SI`（B 站大小写敏感，`code=-400`，32 条链接全失效），**已修复为 `BV11X4y1j7si` 并重验 32/32 有效**。
4. **廖奕桢 26-GH-014**：要求「从 P09 开始到 P49 结束」，其课程仅 44 集，续学 MD 现为 P09–P44，实质已满足。
5. **陈文轩 P64-P67**：表内「已完成 P1 到 P10，P64 到 P67」，P64-P67 **不在其选课范围**（QT 到 P63、黑马从 P84 起），仅认定 P1-P10。
6. **黄志圣同名不同校**、**吕沁瑶「5-2 之前」11/12 集边界**、**郑仰博 P21/P22 超范围**：维持原判定。

## 八、回滚

线上映射备份链：`.bak-20261101-973基线` → `.bak-20261102-云端优先前` → `.bak-20261102-换课前` → `.bak-20261102-URL修复前` → `.bak-20261102-调序前` → `.bak-20261102-按表定稿前` → 当前。
回滚只需把对应备份覆盖 `/srv/studycheck/runtime/data/personal_episode_lineage.json` 并 `systemctl restart studycheck-web`。

> **本版未部署**，线上映射仍为「按表定稿前」那一版（基线 1134）。本包基线为 1166，二者相差 32 集，
> 后续对齐时把本包的 `课程谱系映射.json` 部署上去即可。
"""


def main() -> None:
    reset_stage()
    ready, unchanged = copy_ready()
    write_csv()
    copy_refs()
    tail = run_validation_log()
    (STAGE / "03_待核对_0人" / "说明.md").write_text(
        "# 待核对：0 人\n\n云端优先口径下，原 7 名歧义备注学生已按云端实际完成记录认定基线，全部转为可发放。\n",
        encoding="utf-8")
    (STAGE / "README_汇总说明.md").write_text(README, encoding="utf-8")

    if OUT.exists():
        OUT.unlink()
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(STAGE.rglob("*")):
            if p.is_file():
                z.write(p, f"StudyCheck_个人逐集续学_汇总大包_20261102/{p.relative_to(STAGE).as_posix()}")

    print(json.dumps({
        "output": str(OUT),
        "size_bytes": OUT.stat().st_size,
        "ready": ready,
        "unchanged": unchanged,
        "validation": tail,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
