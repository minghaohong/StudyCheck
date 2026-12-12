# -*- coding: utf-8 -*-
"""L2 闯关 / 顺序解锁：只读判定服务（0.15.0 第一批新增）。

设计借鉴（只借思路、自己写实现，见 stage/l2-unlock/BORROW.md）：
- Moodle 条件访问：完成定义与访问规则分离；上一项完成后下一项才可见，
  未满足时灰显并写明条件；4.5 的“上一项已完成”快捷条件即线性链。
- Canvas 模块：单开关“按顺序完成”，默认关闭；中途改规则不追溯已完成者。
- Open edX 小节 gating：锁定时显示锁与原因；进度一到立即解锁；无评分
  的小节只按完成度判定（Minimum Score 为 0）。

完成判定（复用现有口径，不发明新规则）：
  recognized = baseline | watched | filled | submitted
  （dashboard/course_lineage.py 的 summarize_student_lineage 同款；
   SC-31 口径“看完算做完”）
- watched：客户端 item.completed 为真，且 watch_summary 的
  effective_watch_ratio >= 0.85 且 max_position_ratio >= 0.90
  （course_lineage._qualified_watch；客户端同阈值在
  learning/progress_store.py WATCH_COMPLETE_* = 0.85 / 0.90）。
- filled：该集 homework_status == "completed"（作业题全部填完）。
- submitted：review_results 里有一条提交通过 extra_json 关联到该集视频。
- baseline：谱系清单里该集有 baseline_source，或教师校准底数覆盖到该集。
“本集测验通过”在现有代码里没有逐集字段：自查分/通过是按提交（整份作业/
答案窗口）记的，不按集记；lineage 认提交不认分。所以不另设“测验通过”
门槛——没有测验的集，视频看完即解锁；有测验的集，填完作业或交了该集
同样算完成。真要按集设测验门槛，须先做 L1 逐题落库，另立项。

身份映射（沿用 lineage 的做法，只多一路 video_id）：
- bilibili 集用 episode_key(url) = "BV...:P<n>"（course_lineage 同款）。
- 抖音集没有 BV key，lineage 里本来也认不到它；这里用客户端自己的视频
  身份 video_id = sha1(url)[:10] 映射（course_lineage 里 review 匹配用的
  就是这个身份），证据类型不变（watched/filled/submitted/baseline），
  只是让抖音集也能被同一套证据认到；video_id 撞到多集时按 lineage 的
  规矩不认（须唯一）。
- 进度读不到（谱系清单缺失或评审库不可用）时 fail-open：全部不锁定，
  并在结果里写 progress_available=False，界面据此提示“进度暂不可用”，
  绝不在数据不明时把学生锁在课程外。
- 本模块只读：不写任何表、不写任何文件、不改任何进度。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from django.conf import settings

from .course_lineage import _personal_assignment, _qualified_watch, episode_key
from .md_library import (
    ARCHIVE_CARD_RE,
    ARCHIVE_INDEX_ROW_RE,
    ARCHIVE_MIN_CARDS,
    CARD_RE,
    _VIDEO_URL_RE,
)
from .review_repository import ReviewDataError, _readonly_connection

# 证据名：与 recognized 的四路来源一一对应，只作展示/排障用。
EVIDENCE_WATCHED = "watched"
EVIDENCE_FILLED = "filled"
EVIDENCE_SUBMITTED = "submitted"
EVIDENCE_BASELINE = "baseline"


def _video_id(url: str) -> str:
    """客户端的视频身份：sha1(url) 前 10 位（course_lineage 同款）。"""
    return hashlib.sha1(str(url or "").encode("utf-8", errors="ignore")).hexdigest()[:10]


def list_episodes(source_markdown: str) -> list[dict[str, Any]]:
    """按 MD 卡片顺序列出各集。

    single_card 形态（``- P001 标题｜HH:MM:SS｜url``）用 md_library.CARD_RE；
    课程册形态按卡片块解析（``L001 / 标题`` + 块内首个视频 URL，标题
    带回供验证/可选过滤）；两种形态都认不出时退而按文档里视频 URL
    出现的顺序枚举。解析不到任何视频时返回空列表。
    """
    text = str(source_markdown or "")
    episodes: list[dict[str, Any]] = []
    for match in CARD_RE.finditer(text):
        line = match.group(0)
        parts = line.split("｜")
        title = ""
        if parts:
            head = parts[0]
            title = head.split(None, 2)[-1] if len(head.split(None, 2)) == 3 else ""
            if title.startswith("P"):
                title = ""
        url = (match.group("url") or "").rstrip("/.,，。")
        episodes.append({
            "episode_number": len(episodes) + 1,
            "card_number": "P" + str(match.group("number")),
            "title": title,
            "url": url,
            "video_key": episode_key(url),
            "video_id": _video_id(url),
        })
    if episodes:
        return episodes
    # 课程册形态：按卡片块解析（卡号/标题 + 块内首个视频 URL）。
    # 不能按全文 URL 枚举：正文说明里混有合集入口、其他周次视频等
    # 非本册集数的链接（2026-12-13 实证：第 1 周册 121 卡，全文 URL
    # 枚举多出合集入口 + L180 共 2 条，分母误报 123）。卡片识别与
    # md_library._archive_card_ids 同规矩：跳过索引行、同卡号只算
    # 一次、纯数字尾巴不算卡。
    lines = text.splitlines()
    cards = []
    seen_card_ids = set()
    for line_no, line in enumerate(lines):
        if ARCHIVE_INDEX_ROW_RE.match(line):
            continue
        match = ARCHIVE_CARD_RE.match(line)
        if not match:
            continue
        title = match.group(3).strip()
        if not title or re.fullmatch(r"[0-9\s/]+", title):
            continue
        card_id = match.group(1) + match.group(2)
        if card_id in seen_card_ids:
            continue
        seen_card_ids.add(card_id)
        cards.append((line_no, card_id, title))
    if len(cards) >= ARCHIVE_MIN_CARDS:
        for index, (line_no, card_id, title) in enumerate(cards):
            end = cards[index + 1][0] if index + 1 < len(cards) else len(lines)
            url = ""
            for pos in range(line_no, end):
                found = _VIDEO_URL_RE.search(lines[pos])
                if found:
                    url = found.group(0).rstrip("/.,，。")
                    break
            if not url:
                continue
            episodes.append({
                "episode_number": len(episodes) + 1,
                "card_number": card_id,
                "title": title,
                "url": url,
                "video_key": episode_key(url),
                "video_id": _video_id(url),
            })
        if episodes:
            return episodes
    seen: set[str] = set()
    for match in _VIDEO_URL_RE.finditer(text):
        url = match.group(0).rstrip("/.,，。")
        if not url or url in seen:
            continue
        seen.add(url)
        episodes.append({
            "episode_number": len(episodes) + 1,
            "card_number": "",
            "title": "",
            "url": url,
            "video_key": episode_key(url),
            "video_id": _video_id(url),
        })
    return episodes


def _load_manifest() -> dict[str, Any] | None:
    """读谱系清单（personal_lineage._load_manifest 同款，不 import 视图模块）。"""
    path = Path(settings.PERSONAL_LINEAGE_MANIFEST_PATH)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("schema") != 1 or not isinstance(data.get("students"), list):
        return None
    return data


def _load_review_evidence(student_id: str, school_name: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """读评审库：云端快照（student_cloud_profiles）+ 提交记录（review_results）。

    返回 ``(profiles, reviews, available)``；库文件缺失/表结构不对时
    available 为 False，其余两项为空（调用方据此 fail-open）。
    extra_json / upload_id / created_at / submission_id / receipt_no 在
    老评审库里可能没有列：有列才查，没有就当无此证据，不报错。
    """
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(review_results)").fetchall()
            }
            wanted = ("id", "student_name", "school_name", "assignment_name",
                      "learning_day_key", "upload_id", "checked_at", "created_at",
                      "extra_json", "submission_id", "receipt_no")
            selected = [name for name in wanted if name in columns]
            reviews: list[dict[str, Any]] = []
            if selected:
                rows = connection.execute(
                    "SELECT " + ", ".join(selected) + " FROM review_results "
                    "WHERE student_name = ? AND school_name = ?",
                    (student_id, school_name),
                ).fetchall()
                reviews = [dict(row) for row in rows]
            profiles: list[dict[str, Any]] = []
            try:
                rows = connection.execute(
                    "SELECT snapshot_json FROM student_cloud_profiles "
                    "WHERE student_name = ? AND school_name = ?",
                    (student_id, school_name),
                ).fetchall()
                profiles = [dict(row) for row in rows]
            except sqlite3.Error:
                profiles = []
            return profiles, reviews, True
    except ReviewDataError:
        return [], [], False


def recognized_evidence(
    *,
    student_id: str,
    school_name: str,
    episodes: list[dict[str, Any]],
    manifest: dict[str, Any] | None = None,
    review_evidence: tuple[list[dict[str, Any]], list[dict[str, Any]], bool] | None = None,
) -> tuple[list[set[str]], bool]:
    """算每集的 recognized 证据（baseline | watched | filled | submitted）。

    ``student_id`` / ``school_name`` 是 library_api 的学生口径（姓名+学校）。
    返回 ``(evidence, progress_available)``：evidence[i] 是第 i 集的证据名
    集合；progress_available 为 False 表示谱系清单或评审库读不到，调用方
    应 fail-open（不锁定），不要把空证据当成“都没完成”。

    ``review_evidence``（2026-12-13 新增，可选）：调用方批量预读的
    ``(profiles, reviews, available)``，结构同 ``_load_review_evidence``
    的返回值；传入时不再逐人查评审库（教师端按作业进度页批量加载用）。
    不传时行为与从前完全一致。
    """
    evidence: list[set[str]] = [set() for _ in episodes]
    if not episodes:
        return evidence, False
    if manifest is None:
        manifest = _load_manifest()
    if manifest is None:
        return evidence, False
    key_to_idx: dict[str, int] = {}
    vid_to_idx: dict[str, set[int]] = {}
    for idx, episode in enumerate(episodes):
        key = episode.get("video_key")
        if key:
            key_to_idx.setdefault(str(key), idx)
        vid_to_idx.setdefault(str(episode.get("video_id") or ""), set()).add(idx)
    vid_to_idx.pop("", None)

    def _mark(idx: int, name: str) -> None:
        if 0 <= idx < len(evidence):
            evidence[idx].add(name)

    def _mark_by_key(key: str | None, name: str) -> None:
        if key and str(key) in key_to_idx:
            _mark(key_to_idx[str(key)], name)

    def _mark_by_video_id(video_id: str, name: str) -> None:
        # video_id 须唯一对应一集才认（course_lineage 里 review 匹配同款规矩）。
        candidates = vid_to_idx.get(str(video_id or ""), set())
        if len(candidates) == 1:
            _mark(next(iter(candidates)), name)

    # -- baseline：谱系清单里该学生的条目 -------------------------------
    lineage_entries = [
        entry for entry in manifest.get("students", [])
        if isinstance(entry, dict)
        and str(entry.get("school") or "").strip() == school_name
        and str(entry.get("name") or "").strip() == student_id
    ]
    lineage_student_id = ""
    for entry in lineage_entries:
        if str(entry.get("student_id") or "").strip():
            lineage_student_id = str(entry.get("student_id"))
            break
    for entry in lineage_entries:
        valid = {str(item["key"]) for item in entry.get("episodes", [])
                 if isinstance(item, dict) and str(item.get("key") or "")}
        proposed = {str(item["key"]) for item in entry.get("episodes", [])
                    if isinstance(item, dict) and item.get("baseline_source")}
        try:
            calibration = entry.get("sheet_baseline_credit") or {}
            calibration_count = max(0, min(len(valid), int(calibration.get("count") or 0)))
        except (AttributeError, TypeError, ValueError):
            calibration_count = 0
        baseline = proposed | set(sorted(valid)[:calibration_count])
        for key in baseline:
            _mark_by_key(key, EVIDENCE_BASELINE)
        # 抖音集在清单里没有 BV key：按 url 的 video_id 再认一次。
        for item in entry.get("episodes", []):
            if not isinstance(item, dict) or not item.get("baseline_source"):
                continue
            url = str(item.get("url") or "").strip()
            if url:
                _mark_by_video_id(_video_id(url), EVIDENCE_BASELINE)

    if review_evidence is None:
        profiles, reviews, available = _load_review_evidence(student_id, school_name)
    else:
        profiles, reviews, available = review_evidence
    if not available:
        return evidence, False

    # -- watched / filled：云端快照里的课程 items -----------------------
    for profile_row in profiles:
        try:
            snapshot = json.loads(profile_row.get("snapshot_json") or "{}")
        except (ValueError, TypeError):
            continue
        if not isinstance(snapshot, dict):
            continue
        courses = ((snapshot.get("progress") or {}).get("courses") or {})
        if not isinstance(courses, dict):
            continue
        for course in courses.values():
            if not isinstance(course, dict):
                continue
            for item_id, item in (course.get("items") or {}).items():
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "").strip()
                targets: set[int] = set()
                key = episode_key(url) if url else None
                if key and str(key) in key_to_idx:
                    targets.add(key_to_idx[str(key)])
                video_id = str(item.get("id") or item_id or "").strip()
                if not video_id and url:
                    video_id = _video_id(url)
                if video_id:
                    candidates = vid_to_idx.get(video_id, set())
                    if len(candidates) == 1:
                        targets.add(next(iter(candidates)))
                if not targets:
                    continue
                if _qualified_watch(item):
                    for idx in targets:
                        _mark(idx, EVIDENCE_WATCHED)
                if str(item.get("homework_status") or "") == "completed":
                    for idx in targets:
                        _mark(idx, EVIDENCE_FILLED)

    # -- submitted：评审提交通过 extra_json 关联到集 --------------------
    # 与 course_lineage.summarize_student_lineage 同款提取：direct_keys（
    # video_url 直出）+ video_ids（答案/证据里的视频身份，须唯一对应一集）；
    # 没有任何集身份的提交不认（named_personal 门：逐集个人作业名，或有
    # direct_keys/唯一 video_id 才算）。
    for row in reviews:
        if str(row.get("student_name") or "").strip() != student_id:
            continue
        if str(row.get("school_name") or "").strip() != school_name:
            continue
        try:
            extra = json.loads(str(row.get("extra_json") or "{}"))
        except (TypeError, ValueError):
            extra = {}
        if not isinstance(extra, dict):
            extra = {}
        video_ids: set[str] = set()
        direct_keys: set[str] = set()
        for item in (extra.get("answer_window_evidence") or []):
            if not isinstance(item, dict):
                continue
            video_url = str(item.get("video_url") or "").strip()
            item_video_id = str(item.get("video_id") or "").strip()
            if item_video_id:
                video_ids.add(item_video_id)
            if video_url and item_video_id == _video_id(video_url):
                key = episode_key(video_url)
                if key:
                    direct_keys.add(str(key))
        answers = extra.get("answers")
        if isinstance(answers, dict):
            video_ids.update(str(value).strip() for value in answers.values() if str(value).strip())
        marker = extra.get("progress_marker")
        if not video_ids and isinstance(marker, dict) and marker.get("video_id"):
            video_ids.add(str(marker["video_id"]).strip())
        name = str(row.get("assignment_name") or "")
        named_personal = (
            _personal_assignment(name, lineage_student_id, student_id)
            or "逐集" in name or "逐视频" in name
        )
        matched = False
        for key in direct_keys:
            if str(key) in key_to_idx:
                _mark(key_to_idx[str(key)], EVIDENCE_SUBMITTED)
                matched = True
        for video_id in video_ids:
            candidates = vid_to_idx.get(video_id, set())
            if len(candidates) == 1:
                _mark(next(iter(candidates)), EVIDENCE_SUBMITTED)
                matched = True
        if not matched and not named_personal:
            continue
    return evidence, True


def compute_unlocks(*, item, student_id: str, school_name: str) -> dict[str, Any]:
    """算一门课的解锁态（只读）。

    ``item`` 是 LibraryItem（须已 select_related("source_md")）。
    第 1 集永不锁定；第 N 集（N>1）当且仅当闯关开启、进度可读、且第 N-1 集
    未完成时锁定。开关关闭或进度不可读时全部解锁（后者同时报
    progress_available=False）。
    """
    sequential = bool(getattr(item, "sequential_unlock", False))
    episodes = list_episodes(item.source_md.source_markdown or "")
    evidence, progress_available = recognized_evidence(
        student_id=student_id, school_name=school_name, episodes=episodes,
    )
    result_episodes: list[dict[str, Any]] = []
    unlocked_count = 0
    for idx, episode in enumerate(episodes):
        completed = bool(evidence[idx])
        locked = False
        unlock_reason = ""
        if sequential and progress_available and idx > 0 and not evidence[idx - 1]:
            locked = True
            prev_number = episodes[idx - 1]["episode_number"]
            unlock_reason = "完成第 %s 集后解锁" % prev_number
        if not locked:
            unlocked_count += 1
        result_episodes.append({
            "episode_number": episode["episode_number"],
            "card_number": episode["card_number"],
            "title": episode["title"],
            "video_key": episode["video_key"],
            "video_id": episode["video_id"],
            "completed": completed,
            "evidence": sorted(evidence[idx]),
            "locked": locked,
            "unlock_reason": unlock_reason,
        })
    return {
        "library_item_id": item.library_item_id,
        "title": item.title,
        "course_key": item.course_key,
        "sequential_unlock": sequential,
        "progress_available": progress_available,
        "episode_count": len(result_episodes),
        "unlocked_count": unlocked_count,
        "episodes": result_episodes,
    }
