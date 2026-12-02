# -*- coding: utf-8 -*-
"""只读取证脚本：核验「实际学了新内容但后端没计入进度」这一结论是否成立。

只读打开 studycheck-cloud-latest-20261102.sqlite3（mode=ro），不写任何文件。
输出 A/B/C/D 四组原始证据。
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB_PATH = HERE / "studycheck-cloud-latest-20261102.sqlite3"
XLSX_PATH = HERE / "源数据备份_20261101" / "课程选择.xlsx"

EPISODE_KEYWORD = "逐集个人作业"
EWR_MIN = 0.85
MPR_MIN = 0.90

BV_P_RE = re.compile(r"(BV[0-9A-Za-z]{10})")
P_RE = re.compile(r"[?&]p=(\d+)")


def parse_bvp(url: str):
    """url -> (bvid, p) 或 None。要求同时能解析出 BV 与 p。"""
    if not url:
        return None
    m = BV_P_RE.search(url)
    if not m:
        return None
    pm = P_RE.search(url)
    if not pm:
        return None
    return m.group(1), int(pm.group(1))


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def qualifies(watch_summary) -> bool:
    if not isinstance(watch_summary, dict) or not watch_summary:
        return False
    ewr = num(watch_summary.get("effective_watch_ratio"))
    mpr = num(watch_summary.get("max_position_ratio"))
    if ewr is None or mpr is None:
        return False
    return ewr >= EWR_MIN and mpr >= MPR_MIN


def iter_items(profiles):
    """yield (student_name, school_name, course_key, markdown_path, item_id, item)"""
    for student_name, school_name, snapshot_json in profiles:
        try:
            snap = json.loads(snapshot_json or "{}")
        except Exception:
            continue
        courses = ((snap.get("progress") or {}).get("courses") or {})
        if not isinstance(courses, dict):
            continue
        for course_key, course in courses.items():
            if not isinstance(course, dict):
                continue
            md = course.get("markdown_path") or ""
            items = course.get("items") or {}
            if not isinstance(items, dict):
                continue
            for item_id, item in items.items():
                if not isinstance(item, dict):
                    continue
                yield (student_name, school_name, course_key, md, item_id, item)


def main() -> int:
    if not DB_PATH.exists():
        print(f"[FATAL] 快照不存在: {DB_PATH}")
        return 2

    conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    cur = conn.cursor()
    cur.execute("SELECT student_name, school_name, snapshot_json FROM student_cloud_profiles")
    profiles = cur.fetchall()
    conn.close()

    print("=" * 100)
    print("[INFO] 快照:", DB_PATH.name)
    print("[INFO] profile 总数（全库，不限 79 人名单）:", len(profiles))
    print("[INFO] 达标阈值: effective_watch_ratio >= %.2f 且 max_position_ratio >= %.2f"
          % (EWR_MIN, MPR_MIN))
    print("=" * 100)

    a1 = a2 = a3 = a4 = 0
    item_total = 0
    a2_rows = []
    d_rows = []
    d_students = set()

    for student_name, school_name, course_key, md, item_id, item in iter_items(profiles):
        item_total += 1
        completed = item.get("completed")
        has_ws = "watch_summary" in item
        ws = item.get("watch_summary")

        if completed is True:
            a1 += 1
        if has_ws:
            a4 += 1
        if completed is not True and has_ws:
            a3 += 1
        if completed is not True and qualifies(ws):
            a2 += 1
            a2_rows.append({
                "student_name": student_name,
                "school_name": school_name,
                "course_key": course_key,
                "markdown_path": md,
                "url": item.get("url") or "",
                "completed": completed,
                "ewr": num(ws.get("effective_watch_ratio")),
                "mpr": num(ws.get("max_position_ratio")),
            })

        # D: course 不是逐集个人作业 MD，但 item url 可解析 BV:P
        if EPISODE_KEYWORD not in course_key:
            if parse_bvp(item.get("url") or ""):
                d_rows.append({
                    "student_name": student_name,
                    "school_name": school_name,
                    "course_key": course_key,
                    "markdown_path": md,
                    "url": item.get("url") or "",
                    "completed": completed,
                })
                d_students.add((student_name, school_name))

    # ---------------- A ----------------
    print("\n" + "=" * 100)
    print("[A] 全库扫描（所有 profile / 所有 course / 所有 item）")
    print("=" * 100)
    print(f"A0  item 总数（含无 watch_summary）      : {item_total}")
    print(f"A1  completed is True 的条目总数        : {a1}")
    print(f"A2  completed!=True 且 watch_summary 存在且达标 : {a2}   <-- 「学了但没计入」的候选")
    print(f"A3  completed!=True 且 watch_summary 存在（不论比例）: {a3}")
    print(f"A4  存在 watch_summary 字段的条目总数    : {a4}")

    # ---------------- B ----------------
    print("\n" + "=" * 100)
    print(f"[B] A2 明细（前 20 条，共 {len(a2_rows)} 条）")
    print("=" * 100)
    if not a2_rows:
        print("B: 空（0 条）——不存在「达标观看但 completed 不为 True」的条目")
    else:
        print("B 明细:")
        for i, r in enumerate(a2_rows[:20], 1):
            print(f"  {i:>2}. student={r['student_name']} / school={r['school_name']}")
            print(f"      course_key={r['course_key'][:60]}")
            print(f"      markdown_path={str(r['markdown_path'])[:70]}")
            print(f"      url={r['url']}  completed={r['completed']}")
            print(f"      effective_watch_ratio={r['ewr']}  max_position_ratio={r['mpr']}")

    # ---------------- C ----------------
    print("\n" + "=" * 100)
    print("[C] 79 人名单逐人核对")
    print("=" * 100)
    try:
        sys.path.insert(0, str(HERE))
        import build_continuation_md as B  # noqa: E402

        aliases = getattr(B, "SCHOOL_ALIASES", {}) or {}
        rows = B.load_xlsx_rows(XLSX_PATH, 0)
    except Exception as exc:  # pragma: no cover
        print(f"[ERROR] 无法加载名单: {exc}")
        return 3

    roster = [r for r in rows[1:] if r and str(r[0] or "").strip()]
    print(f"名单数据行数: {len(roster)}")

    # 按 (姓名, 学校) 聚合 profile
    by_person: dict[tuple[str, str], list[str]] = {}
    for student_name, school_name, snapshot_json in profiles:
        by_person.setdefault((student_name, school_name), []).append(snapshot_json)

    bad = []
    no_profile = []
    tot_items = tot_done = tot_ok = 0
    for row in roster:
        sid = str(row[0]).strip()
        raw_school = str(row[1]).strip()
        name = str(row[2]).strip()
        school = aliases.get(raw_school, raw_school)
        snaps = by_person.get((name, school))
        if not snaps:
            no_profile.append((sid, name, school))
            print(f"{sid} / {name} / {school} / 无profile")
            continue

        ep_items = 0
        ep_done = 0
        ep_ok = 0
        for s in snaps:
            try:
                snap = json.loads(s or "{}")
            except Exception:
                continue
            for ck, course in ((snap.get("progress") or {}).get("courses") or {}).items():
                if EPISODE_KEYWORD not in ck or not isinstance(course, dict):
                    continue
                for item in (course.get("items") or {}).values():
                    if not isinstance(item, dict):
                        continue
                    ep_items += 1
                    if item.get("completed") is True:
                        ep_done += 1
                    if qualifies(item.get("watch_summary")):
                        ep_ok += 1

        if ep_ok > ep_done:
            bad.append((sid, name, school, ep_items, ep_done, ep_ok))
            print(f"{sid} / {name} / {school} / profile=有 / 逐集课程项数={ep_items} / "
                  f"completed=True数={ep_done} / 达标观看数={ep_ok}")
        tot_items += ep_items
        tot_done += ep_done
        tot_ok += ep_ok

    if not bad:
        print("C: 差集为空（0 人）")
    else:
        print(f"C: 差集人数 = {len(bad)}")
    print(f"C 统计: 名单 {len(roster)} 人 / 无 profile {len(no_profile)} 人 / "
          f"达标观看数 > completed=True 数 的人数 = {len(bad)}")
    print(f"C 汇总（仅有 profile 的 {len(roster) - len(no_profile)} 人，其逐集课程项合计）: "
          f"逐集课程项数={tot_items} / completed=True数={tot_done} / 达标观看数={tot_ok}")

    # ---------------- D ----------------
    print("\n" + "=" * 100)
    print("[D] 「注册的不是逐集个人作业 MD」的证据")
    print("=" * 100)
    print(f"D1  course key 不含「{EPISODE_KEYWORD}」、但 item url 可解析 BV:P 的条目数: {len(d_rows)}")
    print(f"D2  涉及学生数（姓名+学校去重）: {len(d_students)}")
    if d_rows:
        # 按 (学生, course_key) 去重后打印，避免同一课程占满前 10
        seen = set()
        printed = 0
        print("D3  前 10 条（按 学生+course_key 去重）:")
        for r in d_rows:
            k = (r["student_name"], r["course_key"])
            if k in seen:
                continue
            seen.add(k)
            printed += 1
            print(f"  {printed:>2}. {r['student_name']} / {r['school_name']}")
            print(f"      course_key={r['course_key'][:80]}")
            print(f"      markdown_path={str(r['markdown_path'])[:90]}")
            print(f"      url={r['url']}")
            if printed >= 10:
                break

    print("\n[D-special] 26-GH-011 李炜豪（学校「广州航海学院」）建档明细")
    key = ("李炜豪", "广州航海学院")
    snaps = by_person.get(key)
    if not snaps:
        print("  该学生在此快照中无 profile")
    else:
        print(f"  profile 数: {len(snaps)}")
        for idx, s in enumerate(snaps, 1):
            try:
                snap = json.loads(s or "{}")
            except Exception:
                print(f"  [{idx}] snapshot_json 无法解析")
                continue
            courses = (snap.get("progress") or {}).get("courses") or {}
            print(f"  [{idx}] course 数: {len(courses)}")
            for ck, course in courses.items():
                md = (course or {}).get("markdown_path") or ""
                items = (course or {}).get("items") or {}
                n_done = sum(1 for it in items.values()
                             if isinstance(it, dict) and it.get("completed") is True)
                print(f"      - course_key={ck[:80]}")
                print(f"        markdown_path={str(md)[:90]}")
                print(f"        items={len(items)} completed=True={n_done}")

    print("\n" + "=" * 100)
    print("[DONE] 取证结束")
    print("=" * 100)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
