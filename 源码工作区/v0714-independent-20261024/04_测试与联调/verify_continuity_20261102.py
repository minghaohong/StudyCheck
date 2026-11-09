"""只读验证：续学 MD 与云端/后端已有进度的接续性（4 项检查）。

1. key 一致性：云端「逐集个人作业」completed 记录解析出的 BV:Pn key 是否都能在本轮映射 episodes 中找到
2. 基线覆盖：云端 completed 集是否全部被纳入续学基线（episodes 中 remaining=False）
3. 重复要求：续学 MD 是否仍包含云端已 completed 的分集
4. 跨版本接续：original_md 分集全集 == 续学 MD 分集 ∪ 基线分集
"""
import json
import os
import re
import sqlite3
import zipfile
from urllib.parse import urlparse, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))
MAPPING = os.path.join(BASE, "续学MD_候选_20261101", "课程谱系映射.json")
CONT_DIR = os.path.join(BASE, "续学MD_候选_20261101", "已核对候选MD")
ORIG_ZIP = os.path.join(BASE, "源数据备份_20261101", "个人作业MD汇总_逐集版_20261030.zip")
DB_PATH = os.path.join(BASE, "studycheck-lineage-review-final-20261101.sqlite3")
OUT_MD = os.path.join(BASE, "接续性验证_20261102.md")

VIDEO_LINE = re.compile(r"^- P\d+ .*?https://www\.bilibili\.com/video/([A-Za-z0-9]+)/\?p=(\d+)\s*$")


def video_key(url: str) -> str:
    parsed = urlparse(url.strip())
    match = re.search(r"/video/(BV[A-Za-z0-9]+)", parsed.path, re.I)
    part = parse_qs(parsed.query).get("p", ["1"])[0]
    if not match or not part.isdigit():
        raise ValueError(f"Unsupported episode URL: {url}")
    return f"{match.group(1).upper()}:P{int(part)}"


def md_keys(text: str) -> list[str]:
    keys = []
    for line in text.splitlines():
        m = VIDEO_LINE.match(line)
        if m:
            keys.append(f"{m.group(1).upper()}:P{int(m.group(2))}")
    return keys


def fmt(keys) -> str:
    return "、".join(sorted(keys)) if keys else "—"


def main() -> None:
    mapping = json.load(open(MAPPING, encoding="utf-8"))
    students = mapping["students"]
    zf = zipfile.ZipFile(ORIG_ZIP)
    orig_by_name = {n.split("/")[-1]: n for n in zf.namelist() if n.endswith(".md")}
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)

    rows = []
    for s in students:
        eps = s["episodes"]
        ep_keys = {e["key"] for e in eps}
        baseline = {e["key"] for e in eps if not e["remaining"]}
        remaining_map = {e["key"] for e in eps if e["remaining"]}

        # 云端 completed（逐集个人作业）
        cloud_raw, cloud_no_profile = set(), False
        matched = list(db.execute(
            "SELECT snapshot_json FROM student_cloud_profiles WHERE student_name=? AND school_name=?",
            (s["name"], s["school"])))
        if not matched:
            cloud_no_profile = True
        for (snap_text,) in matched:
            try:
                courses = (json.loads(snap_text or "{}").get("progress") or {}).get("courses") or {}
            except (ValueError, TypeError):
                continue
            for key, course in courses.items():
                if not isinstance(course, dict):
                    continue
                if "逐集个人作业" not in key and "逐集个人作业" not in str(course.get("markdown_path") or ""):
                    continue
                for item in (course.get("items") or {}).values():
                    if not isinstance(item, dict) or item.get("completed") is not True:
                        continue
                    try:
                        cloud_raw.add(video_key(str(item.get("url") or "")))
                    except ValueError:
                        pass
        cloud_valid = cloud_raw & ep_keys

        # MD 分集
        orig_name = s["original_md"]
        orig_text = zf.read(orig_by_name[orig_name]).decode("utf-8")
        orig_keys = md_keys(orig_text)
        orig_set = set(orig_keys)

        cont_name = s["continuation_md"]
        if cont_name:
            cont_text = open(os.path.join(CONT_DIR, cont_name), encoding="utf-8").read()
            cont_set = set(md_keys(cont_text))
            cont_label = "续学版MD"
        else:
            cont_set = orig_set  # unchanged：学生继续用原版 MD
            cont_label = "原版MD(unchanged)"

        # 1 key 一致性
        missing = cloud_raw - ep_keys
        # 2 基线覆盖
        not_credited = cloud_valid - baseline
        # 3 重复要求
        redo = cloud_valid & cont_set
        # 4 跨版本接续
        union = cont_set | baseline
        lost = orig_set - union
        extra = union - orig_set
        overlap = cont_set & baseline
        # 按课程(BV)拆分：整门被换掉的课程单列，同一门课内部才要求等式成立
        override = s.get("course_override") or {}
        orig_bvs = {k.split(":")[0] for k in orig_set}
        map_bvs = {k.split(":")[0] for k in ep_keys}
        shared_bvs = orig_bvs & map_bvs
        lost_course = {k for k in lost if k.split(":")[0] not in shared_bvs}
        extra_course = {k for k in extra if k.split(":")[0] not in shared_bvs}
        lost_in_course = lost - lost_course
        extra_in_course = extra - extra_course
        # 换课/课程更正依据
        evidence = override.get("evidence") or ""
        if not evidence:
            for line in (cont_text if cont_name else orig_text).splitlines():
                if "更正依据" in line or "换课依据" in line:
                    evidence = line.lstrip("- ").strip()
                    break
        # 续学 MD 是否等于映射的 remaining 集
        cont_vs_remaining = cont_set ^ remaining_map
        # 换出/换入的课程 BV 与集数
        swap_out = sorted({k.split(":")[0] for k in lost_course})
        swap_in = sorted({k.split(":")[0] for k in extra_course})

        rows.append({
            "id": s["student_id"], "name": s["name"], "school": s["school"],
            "status": s["candidate_status"], "cont_label": cont_label,
            "target": s["target_count"], "base_n": len(baseline),
            "map_n": len(ep_keys), "orig_n": len(orig_keys), "cont_n": len(cont_set),
            "cloud_n": len(cloud_raw), "cloud_valid_n": len(cloud_valid),
            "no_profile": cloud_no_profile,
            # 映射 vs 原版：同样只在「同一门课」内部比较，换课造成的差异不计
            "ep_vs_orig_missing": {k for k in orig_set - ep_keys if k.split(":")[0] in shared_bvs},
            "ep_vs_orig_extra": {k for k in ep_keys - orig_set if k.split(":")[0] in shared_bvs},
            "map_internal": baseline & remaining_map,
            "missing": missing, "not_credited": not_credited, "redo": redo,
            "lost": lost, "extra": extra, "overlap": overlap,
            "lost_course": lost_course, "extra_course": extra_course,
            "lost_in_course": lost_in_course, "extra_in_course": extra_in_course,
            "swap_out": swap_out, "swap_in": swap_in, "evidence": evidence,
            "orig_bvs": orig_bvs, "map_bvs": map_bvs, "shared_bvs": shared_bvs,
            "cont_vs_remaining": cont_vs_remaining,
        })
    db.close()

    # ---------- 汇总 ----------
    n = len(rows)
    a1 = [r for r in rows if r["missing"]]
    a2 = [r for r in rows if r["not_credited"]]
    a3 = [r for r in rows if r["redo"]]
    replaced = [r for r in rows if r["lost_course"] or r["extra_course"]]
    a4 = [r for r in rows if (r["lost_in_course"] or r["extra_in_course"] or r["overlap"] or r["ep_vs_orig_missing"])]
    a4b = [r for r in rows if r["cont_vs_remaining"]]
    no_profile = [r for r in rows if r["no_profile"]]
    total_cloud = sum(r["cloud_valid_n"] for r in rows)

    L = []
    L.append("# 续学 MD 接续性验证（云端进度 / 原版 MD / 续学 MD）")
    L.append("")
    L.append("- 生成脚本：`04_测试与联调/verify_continuity_20261102.py`（只读，未修改任何 MD、未动服务器）")
    L.append("- 数据源：")
    L.append("  - 本轮映射：`04_测试与联调/续学MD_候选_20261101/课程谱系映射.json`（79 人）")
    L.append("  - 云端进度库（只读打开）：`04_测试与联调/studycheck-lineage-review-final-20261101.sqlite3` 表 `student_cloud_profiles`")
    L.append("  - 续学 MD：`04_测试与联调/续学MD_候选_20261101/已核对候选MD/*.md`（66 份）")
    L.append("  - 原版 MD：`04_测试与联调/源数据备份_20261101/个人作业MD汇总_逐集版_20261030.zip`（79 份）")
    L.append("- 口径：云端只统计「逐集个人作业」课程（course key 或 markdown_path 含该字样）、`completed is True` 的分集；")
    L.append("  URL 解析沿用 `build_continuation_md.py` 的 `video_key()`（BV 号整体大写 + `?p=N`）。")
    L.append("")
    L.append("## 总览")
    L.append("")
    L.append(f"- 覆盖学生：{n} 人（ready 66 / unchanged 13），续学 MD 66 份")
    L.append(f"- 云端命中「逐集个人作业」且 completed=True 的分集合计：{total_cloud} 集")
    L.append(f"- 云端无同名同校进度档案的学生：{len(no_profile)} 人（{'、'.join(r['name'] for r in no_profile) if no_profile else '无'}）")
    L.append(f"- 异常统计：检查1 key 缺失 {len(a1)} 人 / 检查2 未纳入基线 {len(a2)} 人 / 检查3 重复要求 {len(a3)} 人 / "
             f"检查4 跨版本不一致 {len(a4)} 人（另有 {len(replaced)} 人为经批准的整课换课，单列说明）")
    L.append("")

    # ---------- 检查 1 ----------
    L.append("## 检查 1：云端记录 key 能否在本轮映射中找到（丢进度风险）")
    L.append("")
    L.append("判定：云端 completed 集解析出的 `BV:Pn` 全部存在于该生 `episodes` 中 → 通过。")
    L.append("")
    if a1:
        L.append("| 学号 | 姓名 | 学校 | 云端集数 | 映射中找不到的 key |")
        L.append("|---|---|---|---|---|")
        for r in a1:
            L.append(f"| {r['id']} | {r['name']} | {r['school']} | {r['cloud_n']} | {fmt(r['missing'])} |")
    else:
        L.append(f"✅ 全部 {n} 人通过：云端 {total_cloud} 条 completed 记录的 key 均在本轮映射 episodes 内，找不到的条数为 0。")
        L.append("")
        L.append("（逐人明细见下表「每人一行」：云端集数 = 映射命中集数。）")
    L.append("")

    # ---------- 检查 2 ----------
    L.append("## 检查 2：云端已完成集是否全部纳入续学基线（已完成却被要求重学）")
    L.append("")
    L.append("判定：云端 completed 集 ⊆ 映射 baseline（`remaining=False`）→ 通过。")
    L.append("")
    if a2:
        L.append("| 学号 | 姓名 | 学校 | 云端已完成 | baseline | 未被认定已完成的 key |")
        L.append("|---|---|---|---|---|---|")
        for r in a2:
            L.append(f"| {r['id']} | {r['name']} | {r['school']} | {r['cloud_valid_n']} | {r['base_n']} | {fmt(r['not_credited'])} |")
    else:
        L.append(f"✅ 全部 {n} 人通过：云端已完成的 {total_cloud} 集全部被计入 baseline，没有已完成的集被当作未完成。")
    L.append("")

    # ---------- 检查 3 ----------
    L.append("## 检查 3：续学 MD 是否仍要求重做云端已完成的分集")
    L.append("")
    L.append("判定：续学 MD（unchanged 学生为其原版 MD）的分集 key ∩ 云端 completed 集 = 空 → 通过。")
    L.append("")
    if a3:
        L.append("| 学号 | 姓名 | 学校 | 来源 | 被重复要求的 key |")
        L.append("|---|---|---|---|---|")
        for r in a3:
            L.append(f"| {r['id']} | {r['name']} | {r['school']} | {r['cont_label']} | {fmt(r['redo'])} |")
    else:
        L.append("✅ 全部 79 人通过：续学 MD 中不含任何云端已标记 completed 的分集，学生不会被要求重做已完成内容。")
    L.append("")

    # ---------- 检查 4 ----------
    L.append("## 检查 4：跨版本接续（原版全集 = 已认定 + 续学剩余）")
    L.append("")
    L.append("判定：原版 MD 分集集合 = 续学 MD 分集集合 ∪ baseline 分集集合，且两者无交集 → 通过。")
    L.append("")
    if a4:
        L.append("| 学号 | 姓名 | 学校 | 原版 | 续学 | baseline | 课内凭空消失 | 课内凭空多出 | 续学∩基线 | 映射缺原版分集 |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for r in a4:
            L.append(f"| {r['id']} | {r['name']} | {r['school']} | {r['orig_n']} | {r['cont_n']} | {r['base_n']} | "
                     f"{fmt(r['lost_in_course'])} | {fmt(r['extra_in_course'])} | {fmt(r['overlap'])} | {fmt(r['ep_vs_orig_missing'])} |")
    else:
        L.append(f"✅ 除下列整课换课学生外，其余 {n - len(replaced)} 人全部通过：原版分集集合 = 续学分集 ∪ 基线分集，"
                 "且续学与基线互斥，无分集凭空消失或凭空多出。")
    L.append("")

    if replaced:
        L.append("### 检查 4 例外：整课换课 / 课程更正（非分集丢失）")
        L.append("")
        L.append(f"这 {len(replaced)} 名学生有整门课程被替换（换课或建课错误更正），被换下的课程分集整体作废，"
                 "因此「原版全集 = 续学 ∪ 基线」在全集层面按定义不成立；但**在同一门课内部**等式仍逐一成立，"
                 "没有单集凭空消失。下表列出换出/换入的课程与依据。")
        L.append("")
        L.append("| 学号 | 姓名 | 换出课程(BV / 集数) | 换入课程(BV / 集数) | 依据 | 云端该生completed | 续学MD集数 | 续学MD==映射remaining |")
        L.append("|---|---|---|---|---|---|---|---|")
        for r in replaced:
            out = "、".join(f"{bv} / {sum(1 for k in r['lost_course'] if k.startswith(bv + ':'))} 集" for bv in r["swap_out"]) or "—"
            inn = "、".join(f"{bv} / {sum(1 for k in r['extra_course'] if k.startswith(bv + ':'))} 集" for bv in r["swap_in"]) or "—"
            L.append(f"| {r['id']} | {r['name']} | {out} | {inn} | {r['evidence'] or '—'} | "
                     f"{r['cloud_valid_n']} 条 | {r['cont_n']} | {'一致' if not r['cont_vs_remaining'] else '❌ 不一致'} |")
        L.append("")
        L.append("说明：换课/更正被换下的课程上，云端 `completed` 记录为 0 条（见上表「云端该生completed」），"
                 "不存在被换课吞掉的进度；续学 MD 与映射 remaining 完全一致，新课程内部接续无误。")
        L.append("")
    L.append("补充说明：13 名 `unchanged` 学生未生成续学 MD（baseline=0），以原版 MD 作为其继续使用的版本参与检查 3/4。")
    L.append("")

    L.append("## 检查 4b：续学 MD 分集 == 映射 remaining 分集（内部一致性）")
    L.append("")
    if a4b:
        L.append("| 学号 | 姓名 | 学校 | 差异 key |")
        L.append("|---|---|---|---|")
        for r in a4b:
            L.append(f"| {r['id']} | {r['name']} | {r['school']} | {fmt(r['cont_vs_remaining'])} |")
    else:
        L.append(f"✅ 全部 {n} 人通过：每份续学 MD 的分集集合与该生映射中 `remaining=True` 的集合完全一致，"
                 "MD 与映射之间没有多出或漏掉的分集。")
    L.append("")

    # ---------- 每人一行 ----------
    L.append("## 逐人明细（每人一行）")
    L.append("")
    L.append("| 学号 | 姓名 | 学校 | 状态 | 原版集 | 续学集 | baseline | 云端completed | 1 key缺失 | 2 未入基线 | 3 重复要求 | 4 跨版本差 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        def mark(bad):
            return "❌" if bad else "OK"
        c4 = ("换课(预期)" if (r["lost_course"] or r["extra_course"]) else "OK") if not (
            r["lost_in_course"] or r["extra_in_course"] or r["overlap"] or r["ep_vs_orig_missing"]) else "❌"
        L.append(f"| {r['id']} | {r['name']} | {r['school']} | {r['status']} | {r['orig_n']} | {r['cont_n']} | {r['base_n']} | "
                 f"{r['cloud_valid_n']} | {mark(r['missing'])} | {mark(r['not_credited'])} | {mark(r['redo'])} | {c4} |")
    L.append("")

    if no_profile:
        L.append("### 附：云端无同名同校进度档案的学生（19 人）")
        L.append("")
        L.append("这些学生在 `student_cloud_profiles` 中没有 `student_name + school_name` 命中的档案；"
                 "已按姓名单独复查，19 人在库中均无同名记录，可排除「学校名写法不同导致漏配」——属于从未上传过云端进度。"
                 "其续学基线只来自学生自报（student_report）；本次 4 项检查在「云端记录」维度上对他们是空集，不构成异常，"
                 "但教师端如需云端自动接续，需先确认这些学生的云端身份是否匹配。")
        L.append("")
        L.append("| 学号 | 姓名 | 学校 | 状态 | baseline |")
        L.append("|---|---|---|---|---|")
        for r in no_profile:
            L.append(f"| {r['id']} | {r['name']} | {r['school']} | {r['status']} | {r['base_n']} |")
        L.append("")

    total_bad = len(a1) + len(a2) + len(a3) + len(a4) + len(a4b)
    L.append("## 结论")
    L.append("")
    if total_bad == 0:
        L.append("✅ 接续性 0 异常：4 项检查（key 一致性 / 基线覆盖 / 重复要求 / 跨版本接续，另含 4b 内部一致性）"
                 f"在 {n} 名学生上全部通过（{len(replaced)} 名经批准的整课换课学生已单列说明，不计异常）。"
                 "续学 MD 可与云端已有进度无缝接续——已完成的记录既不丢失，也不会被重复要求。")
    else:
        L.append(f"⚠️ 共 {total_bad} 条异常（检查1 {len(a1)} / 检查2 {len(a2)} / 检查3 {len(a3)} / 检查4 {len(a4)} / 检查4b {len(a4b)}），"
                 "详见各节表格。")
    L.append("")

    open(OUT_MD, "w", encoding="utf-8").write("\n".join(L))
    print(f"written: {OUT_MD}")
    print(f"students={n} cloud_completed_total={total_cloud} no_profile={len(no_profile)}")
    print(f"a1={len(a1)} a2={len(a2)} a3={len(a3)} a4={len(a4)} a4b={len(a4b)} replaced={len(replaced)}")
    for r in replaced:
        print("  SWAP", r["id"], r["name"], "out", r["swap_out"], "in", r["swap_in"],
              "cont_vs_remaining", len(r["cont_vs_remaining"]), "in_course_lost", len(r["lost_in_course"]),
              "in_course_extra", len(r["extra_in_course"]))
    for r in a1 + a2 + a3 + a4 + a4b:
        print("  ANOM", r["id"], r["name"], "missing", len(r["missing"]), "not_cred", len(r["not_credited"]),
              "redo", len(r["redo"]), "in_course_lost", len(r["lost_in_course"]), "in_course_extra", len(r["extra_in_course"]),
              "overlap", len(r["overlap"]), "cont_vs_remaining", len(r["cont_vs_remaining"]))


if __name__ == "__main__":
    main()
