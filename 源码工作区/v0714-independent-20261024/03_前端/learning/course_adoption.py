"""课程进度认领：换文件名、换课程册，也不让学生从零开始。

为什么需要这个模块
------------------
学习进度存在 ``progress.json`` 的 ``courses[course_key]`` 下，而 ``course_key`` 是
「文件名 + md 绝对路径」的哈希（见 ``runtime_utils.learning_course_key``）。也就是说：

- 把 md 改个名、挪个目录、"另存为一份新的"再导入，``course_key`` 就变了，
  界面直接显示 0/133，学生看到的是「更新完学了一半的东西全没了」；
- 课程册升版（第 1 周 → 第 2 周、V10 → V11）同样会换 key，旧的作答和观看记录
  全挂在旧 key 下面，新课程根本不去读它。

数据其实一直躺在磁盘上（progress.json + downloads/<课程名>/ 下的 task json），
丢的不是数据，是"认领关系"。本模块补的就是这一步。

认领依据
--------
只根据 md 正文的哈希认领。同一份 md 改名或挪位置仍可续接；
仅视频相同不能证明作业相同，不能因此复制旧答案。

命中后**不改动旧课程**，只把它的深拷贝挂到新课程下，并记下 ``adopted_from``。
这样即使认领错了，旧记录原样还在，能照 key 找回来。
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any
import re

from storage import runtime_utils, submission_store

# 视频 URL 指纹重合度门槛。低于这个值宁可当作新课程，也不要张冠李戴：
# 认领错了会把上一份作业的答案带进新作业，比"从零开始"更难解释。
MIN_VIDEO_OVERLAP = 0.6

# 判定「这条 item 里有学生真实劳动」的字段。只用来给候选课程排序，
# 不参与是否认领的判断。
_DATA_MARKERS = ("completed", "homework_status", "submission_status", "watch_summary")


def _items_of(course: dict[str, Any]) -> dict[str, Any]:
    items = course.get("items")
    return items if isinstance(items, dict) else {}


def _has_data(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    if item.get("completed") is True:
        return True
    if str(item.get("homework_status") or "").strip() not in ("", "empty", "none"):
        return True
    if str(item.get("submission_status") or "").strip():
        return True
    if item.get("watch_summary") or item.get("watch_sessions"):
        return True
    if isinstance(item.get("files"), list) and item["files"]:
        return True
    return False


def _data_score(course: dict[str, Any]) -> int:
    return sum(1 for item in _items_of(course).values() if _has_data(item))


def _overlap(video_ids: set[str], course: dict[str, Any]) -> float:
    if not video_ids:
        return 0.0
    donor_ids = {str(key) for key in _items_of(course)}
    if not donor_ids:
        return 0.0
    return len(video_ids & donor_ids) / len(video_ids)


def _download_dir_has_content(directory: str) -> bool:
    text = str(directory or "").strip()
    if not text:
        return False
    try:
        path = Path(text)
        return path.is_dir() and any(path.iterdir())
    except OSError:
        return False


def _same_markdown_content(left: str, right: str) -> bool:
    """旧版内容键含文件名；改名后仍用末尾的 SHA256 前缀核对正文。"""
    if left and left == right:
        return True
    left_digest = str(left or "").rsplit("_", 1)[-1]
    right_digest = str(right or "").rsplit("_", 1)[-1]
    return len(left_digest) == len(right_digest) == 12 and left_digest == right_digest


def content_digest_matches(left: str, right: str) -> bool:
    """两个 content_key 是否指向同一份正文（只比末段 sha256[:12]，与文件名/路径无关）。"""
    if not left or not right:
        return False
    return str(left).rsplit("_", 1)[-1] == str(right).rsplit("_", 1)[-1]


def reuse_course_key_by_content(
    courses: dict[str, Any],
    *,
    course_key: str,
    content_key: str,
) -> str:
    """同一份 md 改名/换路径后复用已有课程的 course_key。

    course_key 含 md 绝对路径哈希、content_key 含文件名，两者都会随「另存为一份」
    变化，直接按新 key 查 courses 会查不到 → 新建课程 → 学生看到进度清零。这里按
    只由正文决定的末段摘要认领未归档的已有课程，让导入 / 加载 / 同步走同一个 key。
    原 key 本身就命中时保持不变，避免无谓换 key；认不出就原样返回（走原新建逻辑）。
    """
    if not content_key or not isinstance(courses, dict):
        return course_key
    digest = str(content_key).rsplit("_", 1)[-1]
    if not digest:
        return course_key
    current = courses.get(course_key)
    if (
        isinstance(current, dict)
        and not current.get("archived_at")
        and content_digest_matches(str(current.get("content_key") or ""), content_key)
    ):
        return course_key
    for existing_key, existing in courses.items():
        if not isinstance(existing, dict) or existing.get("archived_at"):
            continue
        if content_digest_matches(str(existing.get("content_key") or ""), content_key):
            return str(existing_key)
    return course_key


def resolve_course_key(
    courses: dict[str, Any],
    markdown_path: Path | str,
    *,
    content_key: str | None = None,
) -> str:
    """**全项目唯一的 course_key 解析口径**：写入链路必须和读取链路拿到同一个 key。

    为什么必须收敛到一处
    --------------------
    ``learning_course_key`` 是「文件名 + md 绝对路径」的哈希。0.10.1 只在读取侧
    （``course_view._course_from_progress`` / ``_ensure_course_progress``、
    ``import_md``）加了「按正文摘要认领旧课程」，写入侧（``progress_store`` 的
    5 个保存入口、``video_service``、``day_submit_store``）仍然直接用裸键。
    结果就是现场那种「乱成一锅粥」：

    * 首页能正常列出 121 张卡（读取侧认领成功）；
    * 一播放就报「学习进度中没有找到当前视频记录」（写入侧裸键查不到）；
    * 自查永远抓不到刚看完的视频，学生要反复重导 md，而每重导一次又多一门课。

    解析顺序（越前面越精确，任何一步命中就返回）
    --------------------------------------------
    1. 裸键命中且未归档 —— 绝大多数情况，零成本；
    2. 课程记录的 ``markdown_path`` 与当前 md 解析后完全相同 —— 老数据没有
       ``content_key`` 时的兜底（此时裸键可能因历史哈希口径不同而查不到）；
    3. 按正文摘要（content_key 末段 sha256[:12]）认领 —— md 被改名/挪目录/从
       微信临时目录重新导入的情况，与读取侧复用同一个函数，保证两侧同键；
    4. 都认不出 —— 原样返回裸键，让调用方按「新课程」处理，不制造假记录。
    """
    path = markdown_path if isinstance(markdown_path, Path) else Path(str(markdown_path))
    try:
        path = path.resolve()
    except OSError:
        pass
    bare_key = runtime_utils.learning_course_key(path)
    if not isinstance(courses, dict) or not courses:
        return bare_key

    current = courses.get(bare_key)
    if isinstance(current, dict) and not current.get("archived_at"):
        return bare_key

    for existing_key, course in courses.items():
        if not isinstance(course, dict) or course.get("archived_at"):
            continue
        raw_path = str(course.get("markdown_path") or "").strip()
        if not raw_path:
            continue
        try:
            if Path(raw_path).resolve() == path:
                return str(existing_key)
        except OSError:
            continue

    if content_key is None:
        content_key = runtime_utils.learning_course_content_key(path, submission_store.file_sha256)
    return reuse_course_key_by_content(courses, course_key=bare_key, content_key=str(content_key or ""))


_STUDENT_COURSE_ID = re.compile(r"(?<![A-Za-z0-9])26-[A-Z]{2}-\d{3}(?![A-Za-z0-9])", re.IGNORECASE)
_WATCH_FIELDS = (
    "completed", "completed_at", "completion_state_updated_at",
    "watch_sessions", "watch_summary", "last_position_seconds",
    # index / video_number 必须一起接续：只接观看证据、不接位置编号时，
    # 首页按 index 排序会把接续来的卡片全排到 0 号，学生看到顺序整个乱掉。
    "index", "video_number",
)


def _course_owner_id(course: dict[str, Any]) -> str:
    match = _STUDENT_COURSE_ID.search(str(course.get("markdown_path") or ""))
    return match.group(0).upper() if match else ""


def _watch_only_items(course: dict[str, Any], video_ids: set[str]) -> dict[str, Any]:
    """新版题目可能不同；只续接相同视频的学习证据。"""
    return {
        video_id: {field: deepcopy(item[field]) for field in _WATCH_FIELDS if field in item}
        for video_id, item in _items_of(course).items()
        if video_id in video_ids and isinstance(item, dict)
    }


def archive_replaced_course(courses: dict[str, Any], course_key: str, content_key: str, now_text: str) -> bool:
    """同一路径换了正文时保留旧记录，同时让新正文使用干净的课程键。"""
    course = courses.get(course_key)
    if not isinstance(course, dict):
        return False
    existing = str(course.get("content_key") or "")
    # content_key 含文件名；改名导入同一份正文时完整串不同、但末尾正文摘要相同，
    # 这不是「换了正文」，不能把刚认领的课程归档掉（否则复用 course_key 又会新建）。
    if not existing or _same_markdown_content(existing, content_key):
        return False
    old_hash = runtime_utils.short_hash(str(course.get("content_key")))
    archive_key = f"{course_key}__archived__{old_hash}"
    suffix = 2
    while archive_key in courses:
        archive_key = f"{course_key}__archived__{old_hash}_{suffix}"
        suffix += 1
    course["archived_at"] = now_text
    courses[archive_key] = course
    del courses[course_key]
    return True


def archive_duplicate_content_courses(
    courses: dict[str, Any],
    *,
    keep_key: str,
    content_key: str,
    now_text: str,
) -> list[str]:
    """把「同一份内容、不同路径」的重复课程移出课程列表（只打标记，不删数据）。

    现场：学生把同一份 md 从微信临时目录、下载目录、桌面各导入一次，
    ``learning_course_key`` 含绝对路径哈希 → 3 个不同 key → 界面显示 3 门课，
    同一张 L001 有 3 份记录、时长口径还不一样。``adopt_previous_course`` 只把
    旧进度**复制**到新 key，旧课程本身仍在 ``courses`` 里，所以列表还是多门。

    这里按 ``content_key``（文件内容 sha256）判定「确实是同一份教材」，把除
    ``keep_key`` 外的重复项打上 ``archived_at``。``state._latest_course`` 会跳过
    它们，学生只看到一门；数据一行不删，随时可回滚。
    """
    if not content_key:
        return []
    archived: list[str] = []
    for key, course in list(courses.items()):
        if key == keep_key or not isinstance(course, dict) or course.get("archived_at"):
            continue
        existing = str(course.get("content_key") or "")
        # 只比末段正文摘要（sha256[:12]），改名导入也能命中；content_key 为空
        # 不参与匹配（noop），摘要不同即不同教材，不误伤。
        if not content_digest_matches(existing, content_key):
            continue
        course["archived_at"] = now_text
        course["archived_duplicate_of"] = keep_key
        archived.append(str(key))
    return archived


def adopt_previous_course(
    courses: dict[str, Any],
    *,
    new_key: str,
    content_key: str,
    video_ids: set[str],
    new_download_dir: str,
    now_text: str,
    new_markdown_path: str = "",
    new_title: str = "",
) -> dict[str, Any] | None:
    """从已有课程里挑一份"最像同一个人同一门课"的进度，返回可挂到新 key 下的数据。

    :param courses: ``progress["courses"]`` 原样传入（只读，不会修改）
    :param new_key: 新课程要用的 ``course_key``
    :param content_key: 新课程的内容指纹（md 文件哈希）
    :param video_ids: 新课程的全部视频指纹集合
    :param new_download_dir: 新课程默认的下载目录（认领不到旧目录时用它）
    :param now_text: 记录 ``adopted_at`` 用的时间文本
    :return: ``None`` 表示没有可认领的旧课程；否则返回 ``items`` / ``download_dir``
        等字段，调用方把这些字段并入新建的 course dict。
    """
    if not isinstance(courses, dict) or not courses:
        return None

    content_key = str(content_key or "").strip()
    new_owner = _course_owner_id({"markdown_path": new_markdown_path})
    new_title = str(new_title or "").strip()
    best: tuple[tuple[int, int, str], str, dict[str, Any], str] | None = None
    for key, course in courses.items():
        if key == new_key or not isinstance(course, dict):
            continue
        items = _items_of(course)
        if not items:
            continue
        same_content = _same_markdown_content(str(course.get("content_key") or ""), content_key)
        # 不同作业常复用同一批教学视频。视频重合不能证明是同一份作业，
        # 否则会把旧答案和观看记录认领给新 MD。
        donor_owner = _course_owner_id(course)
        same_title = bool(new_title) and str(course.get("title") or "").strip() == new_title
        # Older/student-authored MD files often do not contain the generated
        # ``26-XX-000`` owner id.  v0.9.18 previously required that id on both
        # revisions, so the old course stayed safely on disk but the new MD
        # displayed 0 progress.  This store already belongs to one signed-in
        # student: when either revision has no owner id, an exact title plus
        # strong video overlap is sufficient.  If both ids exist they must
        # still match.  Revision adoption remains watch-only, so old answers,
        # attachments and self-check results cannot leak into the new task.
        owner_compatible = not (new_owner and donor_owner) or donor_owner == new_owner
        same_course_revision = (
            not same_content and owner_compatible and same_title
            and _overlap(video_ids, course) >= MIN_VIDEO_OVERLAP
        )
        if not same_content and not same_course_revision:
            continue
        reason = "same_content" if same_content else "same_course_watch_only"
        # 排序：内容一致优先 > 有真实进度的条目多 > 更新时间新
        rank = (1 if same_content else 0, _data_score(course), str(course.get("updated_at") or ""))
        if best is None or rank > best[0]:
            best = (rank, key, course, reason)

    if best is None:
        return None

    _rank, donor_key, donor, reason = best
    donor_dir = str(donor.get("download_dir") or "").strip()
    # 旧目录里还有东西就继续用它：视频和每条卡的 task json 都在里面，
    # 换成新目录等于把学生下载好的视频和作答一起"藏起来"。
    download_dir = donor_dir if reason == "same_content" and _download_dir_has_content(donor_dir) else new_download_dir
    items = deepcopy(_items_of(donor)) if reason == "same_content" else _watch_only_items(donor, video_ids)
    excluded = {
        key: item for key, item in _items_of(donor).items()
        if key not in video_ids and isinstance(item, dict) and item.get("active") is not False
    } if reason == "same_course_watch_only" else {}
    return {
        "items": items,
        "download_dir": download_dir or new_download_dir,
        "adopted_from": donor_key,
        "adopted_at": now_text,
        "adoption_reason": reason,
        "adopted_item_count": len(items),
        "adopted_completed_count": sum(1 for item in items.values() if isinstance(item, dict) and item.get("completed")),
        "baseline_total_count": len(excluded),
        "baseline_completed_count": sum(1 for item in excluded.values() if item.get("completed") is True),
    }


def adoption_notice(course: dict[str, Any]) -> str:
    """给界面用的一句话说明；没有认领过就返回空串。"""
    source = str(course.get("adopted_from") or "").strip()
    if not source:
        return ""
    total = int(course.get("adopted_item_count") or 0)
    done = int(course.get("adopted_completed_count") or 0)
    if not total:
        return ""
    return f"已接续原有学习进度：{total} 个视频的记录（其中完成 {done} 个）"


def repair_existing_course(
    courses: dict[str, Any],
    *,
    course_key: str,
    content_key: str,
    video_ids: set[str],
    new_download_dir: str,
    now_text: str,
    new_markdown_path: str = "",
    new_title: str = "",
) -> bool:
    """Repair the empty course shell created by v0.9.18.

    v0.9.18 attempted adoption only while creating a course.  Once it had
    written a zero-progress shell, later fixed versions saw an existing course
    and never retried.  This function performs a watch-only, monotonic merge:
    completion can only move from false to true, watch evidence can only be
    added, and answers/attachments/self-check fields are never copied.
    """
    current = courses.get(course_key) if isinstance(courses, dict) else None
    if not isinstance(current, dict):
        return False
    adopted = adopt_previous_course(
        courses,
        new_key=course_key,
        content_key=content_key,
        video_ids=video_ids,
        new_download_dir=new_download_dir,
        now_text=now_text,
        new_markdown_path=new_markdown_path,
        new_title=new_title,
    )
    if not adopted:
        return False

    current_items = current.setdefault("items", {})
    if not isinstance(current_items, dict):
        current_items = {}
        current["items"] = current_items
    changed = False
    for video_id, donor_item in _watch_only_items({"items": adopted.get("items")}, video_ids).items():
        target = current_items.setdefault(video_id, {})
        if not isinstance(target, dict):
            target = {}
            current_items[video_id] = target
        if donor_item.get("completed") is True and target.get("completed") is not True:
            target["completed"] = True
            changed = True
        for field in _WATCH_FIELDS:
            if field == "completed" or field not in donor_item:
                continue
            if field not in target or target.get(field) in (None, "", {}, []):
                target[field] = deepcopy(donor_item[field])
                changed = True
    if not changed and current.get("adopted_from"):
        return False
    for field in (
        "adopted_from", "adopted_at", "adoption_reason",
        "adopted_item_count", "adopted_completed_count",
        "baseline_total_count", "baseline_completed_count",
    ):
        current[field] = adopted.get(field)
    current["updated_at"] = now_text
    return True
