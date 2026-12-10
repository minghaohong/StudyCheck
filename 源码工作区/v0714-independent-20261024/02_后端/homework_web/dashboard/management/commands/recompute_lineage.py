"""实测重算个人谱系（prof-batch2 第 3 项）。

读评审库（score 非 NULL 的已出分提交）+ 计时库（accepted 有效观看），
按（学校、姓名、课程）重算已完成集数，写新文件
``personal_episode_lineage_recomputed.json``，绝不覆盖 11-28 冻结快照。

「完成一集」= 该集有已出分提交（score 非 NULL）或该集有效观看 ≥ 要求时长。
manual_fill 的人保留 basis 原值，另设 measured_completed（实测完成数）。
对不上的集记入 unmapped 清单，不猜。

观看 join（I01-20261210 修）：计时库 learning_sessions.student_id 是
人名/杂码，与谱系 student_id 编码（26-XH-004 等）交集为 0，故按谱系
name 精确匹配计时 student_id；谱系人名无重名，映射无歧义；不是
谱系人名的计时 id 一律忽略，不猜。unmapped 只记已达要求时长却对
不上谱系的集（未达标的观看本来也不计完成，不列入）。

只手动跑（先 --dry-run），不自动进 pipeline。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


def _video_key_for_url(url: str) -> str:
    return hashlib.sha1(str(url or "").strip().encode("utf-8", errors="ignore")).hexdigest()[:10]


def _read_manifest(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CommandError(f"谱系文件读不到：{path}（{error}）") from error
    if data.get("schema") != 1 or not isinstance(data.get("students"), list):
        raise CommandError(f"谱系文件格式不对：{path}（schema 须为 1 且有 students 列表）")
    return data


def _review_rows(review_db: Path) -> list[dict]:
    if not review_db.exists():
        raise CommandError(f"评审库不存在：{review_db}")
    conn = sqlite3.connect(f"file:{review_db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT school_name, student_name, assignment_name, learning_day_key,"
            " extra_json FROM review_results WHERE score IS NOT NULL"
        ).fetchall()
    except sqlite3.Error as error:
        raise CommandError(f"评审库读失败：{error}") from error
    finally:
        conn.close()
    return [dict(row) for row in rows]


def _scored_episodes(student: dict, review_rows: list[dict]) -> set[str]:
    """已出分提交命中的集 key（沿用 course_lineage 的 video_id 映射逻辑）。"""
    episodes = student.get("episodes") or []
    valid = {str(item["key"]) for item in episodes if isinstance(item, dict)}
    video_to_episode: dict[str, set[str]] = defaultdict(set)
    for episode in episodes:
        if not isinstance(episode, dict):
            continue
        url = str(episode.get("url") or "").strip()
        key = str(episode.get("key") or "")
        if url and key in valid:
            video_to_episode[_video_key_for_url(url)].add(key)
    scored: set[str] = set()
    for row in review_rows:
        if str(row.get("student_name") or "").strip() != student.get("name"):
            continue
        if str(row.get("school_name") or "").strip() != student.get("school"):
            continue
        try:
            extra = json.loads(str(row.get("extra_json") or "{}"))
        except (TypeError, ValueError):
            extra = {}
        if not isinstance(extra, dict):
            extra = {}
        video_ids = {
            str(item.get("video_id") or "").strip()
            for item in (extra.get("answer_window_evidence") or [])
            if isinstance(item, dict) and item.get("video_id")
        }
        direct_keys = {
            str(item.get("video_url") or "").strip()
            and _video_key_for_url(str(item.get("video_url") or ""))
            for item in (extra.get("answer_window_evidence") or [])
            if isinstance(item, dict) and item.get("video_url")
        }
        direct_keys.discard("")
        answers = extra.get("answers")
        if isinstance(answers, dict):
            video_ids.update(str(value).strip() for value in answers if str(value).strip())
        marker = extra.get("progress_marker")
        if not video_ids and isinstance(marker, dict) and marker.get("video_id"):
            video_ids.add(str(marker["video_id"]).strip())
        for video_id in video_ids:
            candidates = video_to_episode.get(video_id, set())
            if len(candidates) == 1:
                scored.update(candidates)
        for key in direct_keys:
            if key in video_to_episode and len(video_to_episode[key]) == 1:
                scored.update(video_to_episode[key])
    return scored & valid


def _watched_seconds(learning_db: Path) -> dict[str, dict[str, float]]:
    """每学生每 video_key 的 accepted 有效观看秒数（心跳 effective_delta 之和）。"""
    result: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    if not learning_db.exists():
        return result
    conn = sqlite3.connect(f"file:{learning_db}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT s.student_id AS student_id, h.video_key AS video_key,"
            " SUM(h.effective_delta) AS total"
            " FROM learning_heartbeats h"
            " JOIN learning_sessions s ON s.session_id = h.session_id"
            " WHERE h.accepted = 1 AND h.video_key != ''"
            " GROUP BY s.student_id, h.video_key"
        ).fetchall()
    except sqlite3.Error:
        return result
    finally:
        conn.close()
    for student_id, video_key, total in rows:
        result[str(student_id or "")][str(video_key or "")] = float(total or 0)
    return result


def _required_seconds(learning_db: Path) -> dict[str, float]:
    """每 video_key 的要求时长：优先 video_key_map，缺了取会话 required 最大值。"""
    result: dict[str, float] = {}
    if not learning_db.exists():
        return result
    conn = sqlite3.connect(f"file:{learning_db}?mode=ro", uri=True)
    try:
        try:
            for video_key, required in conn.execute(
                "SELECT video_key, required_seconds FROM video_key_map"
                " WHERE required_seconds IS NOT NULL AND required_seconds > 0"
            ).fetchall():
                result[str(video_key)] = float(required)
        except sqlite3.Error:
            pass
        for video_key, required in conn.execute(
            "SELECT h.video_key, MAX(s.required_seconds) FROM learning_heartbeats h"
            " JOIN learning_sessions s ON s.session_id = h.session_id"
            " WHERE h.video_key != '' GROUP BY h.video_key"
        ).fetchall():
            result.setdefault(str(video_key), float(required or 0))
    except sqlite3.Error:
        return result
    finally:
        conn.close()
    return result


class Command(BaseCommand):
    help = "实测重算个人谱系，写新文件 personal_episode_lineage_recomputed.json（不覆盖 11-28 快照）。"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="只算不写文件")
        parser.add_argument("--output", default="", help="输出文件路径（默认评审库同目录 personal_episode_lineage_recomputed.json）")

    def handle(self, *args, **options):
        manifest_path = Path(settings.PERSONAL_LINEAGE_MANIFEST_PATH)
        manifest = _read_manifest(manifest_path)
        review_db = Path(settings.REVIEW_DATABASE_PATH)
        learning_db = review_db.parent / "learning_sessions.db"
        reviews = _review_rows(review_db)
        watched = _watched_seconds(learning_db)
        required = _required_seconds(learning_db)
        # [I01-20261210] 观看按姓名 join：计时 student_id 是人名/杂码，
        # 与谱系 student_id 编码交集为 0。精确相等才算同一人；谱系
        # 117 个人名无重名故无歧义；非谱系人名的计时 id 一律忽略，不猜。
        lineage_names = {
            str(s.get("name") or "") for s in manifest["students"] if s.get("name")
        }
        watched_by_name: dict[str, dict[str, float]] = {}
        for timing_id, per_video in watched.items():
            if timing_id in lineage_names:
                watched_by_name[timing_id] = per_video

        students_out = []
        unmapped: list[dict] = []
        for student in manifest["students"]:
            episodes = student.get("episodes") or []
            valid = {str(item["key"]) for item in episodes if isinstance(item, dict)}
            key_by_video: dict[str, str] = {}
            for episode in episodes:
                if not isinstance(episode, dict):
                    continue
                url = str(episode.get("url") or "").strip()
                key = str(episode.get("key") or "")
                if url and key in valid:
                    key_by_video.setdefault(_video_key_for_url(url), key)
            scored = _scored_episodes(student, reviews)
            student_id = str(student.get("student_id") or "")
            watched_keys: set[str] = set()
            for video_key, seconds in watched_by_name.get(str(student.get("name") or ""), {}).items():
                episode_key = key_by_video.get(video_key)
                if episode_key is None:
                    # 只记已达要求时长却对不上谱系的集：未达标的观看
                    # 本来也不计完成，列入 unmapped 只会淹没真缺口。
                    need = required.get(video_key, 0)
                    if need and seconds >= need:
                        unmapped.append({
                            "school": student.get("school"), "name": student.get("name"),
                            "video_key": video_key, "watched_seconds": round(seconds, 1),
                            "reason": "video_key 未在谱系里找到对应集",
                        })
                    continue
                need = required.get(video_key, 0)
                if need and seconds >= need:
                    watched_keys.add(episode_key)
            measured = scored | watched_keys
            basis = student.get("basis") or "none"
            try:
                target = max(1, int(student.get("target_count") or len(valid)))
            except (TypeError, ValueError):
                target = len(valid)
            students_out.append({
                "lineage_id": student.get("lineage_id"),
                "student_id": student_id,
                "school": student.get("school"),
                "name": student.get("name"),
                "group": student.get("group"),
                "target_video_count": target,
                "basis": basis,
                "measured_completed": len(measured),
                "measured_completed_keys": sorted(measured),
                "scored_completed": len(scored),
                "watch_completed": len(watched_keys),
                "remaining_video_count": max(0, target - len(measured)),
            })

        output = {
            "schema": 1,
            "generated_from": str(manifest_path),
            "note": "实测重算结果；11-28 冻结快照原样保留，不覆盖。",
            "students": students_out,
            "unmapped": unmapped,
        }
        if options["dry_run"]:
            self.stdout.write(
                f"干跑：{len(students_out)} 人，实测完成合计 "
                f"{sum(row['measured_completed'] for row in students_out)} 集，"
                f"未对上 {len(unmapped)} 条。"
            )
            return
        out_path = Path(options["output"]) if options["output"] else review_db.parent / "personal_episode_lineage_recomputed.json"
        out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        self.stdout.write(
            f"已写 {out_path}：{len(students_out)} 人，实测完成合计 "
            f"{sum(row['measured_completed'] for row in students_out)} 集，未对上 {len(unmapped)} 条。"
        )
