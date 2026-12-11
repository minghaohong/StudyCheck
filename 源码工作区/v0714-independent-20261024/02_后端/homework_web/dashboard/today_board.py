# -*- coding: utf-8 -*-
"""今日作业看板：应交多少人、实际交了多少人、谁迟交、谁请假。

为什么需要这一层
----------------
教师端原有的接口都是「按作业名查记录」——只有人能查得到，人数查不到：

- 应交多少人，取决于「谁该交」。提交台账只能证明谁交了，证明不了谁该交。
- 学生端上报的 ``assignment_key`` 是**每个人本地那份 Markdown 的指纹**，
  同一份作业 13 个人就有 13 个 key，按 key 分组会把一个班拆成 13 份作业。
- 测试数据（`测试`、`111`、`自检任务`）和正式作业混在同一张表里，
  用全表统计永远算不清。

所以看板按 **（作业名归并键，学习日）** 组织：

- 归并键复用 :mod:`dashboard.assignment_names`，13 个 key 归成 1 份作业；
- 名单（分母）来自 :class:`dashboard.models.BoardStudent`，教师可增删；
  没维护名单时退化为「领了这份作业的人（云端学习档案）」；
- 请假来自 :class:`dashboard.models.StudentLeave`，请假的人不算未交；
- 截止时间来自 :class:`dashboard.models.BoardDeadline`，没登记时按当天
  22:00 兜底并在页面上标明，避免「没设截止就永远没人迟交」的假象。

一切只读：本模块不写 ``review_results`` / ``submissions`` 任何一行，
只在 ``accounts`` 库里写名单、请假、截止时间、作业性质四张新表。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date as date_cls
from datetime import datetime, time, timedelta
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.models import Profile, role_for_user

from . import assignment_names, plan_store, school_identity
from .access import roles_required
from .deadlines import save_override
from .models import BoardDeadline, BoardSetting, BoardStudent, StudentDeadline, StudentLeave

# 往前看多少天。太短会让跨周作业从看板上消失。
LOOKBACK_DAYS = 60

# 没登记截止时间时的兜底时刻：当天 22:00。
DEFAULT_DUE_HOUR = 22

STATE_SUBMITTED = "submitted"
STATE_LATE = "late"
STATE_LEAVE = "leave"
STATE_MISSING = "missing"
STATE_OUT = "out_of_roster"

STATE_LABELS = {
    STATE_SUBMITTED: "已交",
    STATE_LATE: "迟交",
    STATE_LEAVE: "请假",
    STATE_MISSING: "未交",
    STATE_OUT: "名单外",
}

STATE_ORDER = {STATE_SUBMITTED: 0, STATE_LATE: 1, STATE_LEAVE: 2, STATE_MISSING: 3, STATE_OUT: 4}

REVIEW_STATUS_LABELS = {
    "passed": "通过",
    "warning": "需注意",
    "failed": "未通过",
    "error": "评审异常",
    "needs_manual_review": "待人工复核",
    "self_check_passed": "自查通过",
    "self_check_failed": "自查未通过",
    "self_check_warning": "自查需注意",
    "self_check_error": "自查异常",
    "teacher_approved": "教师确认",
    "returned_for_revision": "已退回",
}

# 明显是测试/联测/演示的作业名特征。命中的作业默认按「测试作业」归档，
# 不进今日看板；教师可以在看板页手动改回正式作业。
_TEST_HINTS = (
    "测试", "自检", "联测", "e2e", "test", "demo", "样例", "示例",
    "v0.3.", "v0.4.", "v0.5.", "0.5.0", "抖音全流程", "哈哈", "空作业",
)

# 真实课程作业特征：命中即视为正式作业，优先级高于测试特征
# （例如「免费课源核验…」里没有测试字样，但下面的名字里有）。
_FORMAL_HINTS = (
    "codex课程完整实施手册_v11", "v11_第1周", "v11_第2周", "v11_第3周", "v11_第4周",
)

# 形如「1」「111」「测试b」这种过短的作业名，也不进看板。
_MIN_TITLE_LEN = 4


# ---------------------------------------------------------------- 基础工具


def _parse_dt(text: object) -> datetime | None:
    """把两种来源的时间字符串统一成本地 naive datetime。

    ``review_results.checked_at`` 是 ``2026-10-28T18:56:02+08:00``，
    ``submissions.received_at`` 是 ``2026-10-28 21:51:23``。服务器时区就是
    Asia/Shanghai，所以直接去掉时区后缀即可，不做换算，避免把 21:51 算成
    13:51 导致「迟交」判断整体偏移 8 小时。
    """
    raw = str(text or "").strip().replace("T", " ")
    if not raw:
        return None
    raw = re.sub(r"(Z|[+-]\d{2}:?\d{2})$", "", raw).strip()
    for fmt, size in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(raw[:size], fmt)
        except ValueError:
            continue
    return None


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if timezone.is_naive(value):
        return timezone.make_aware(value)
    return value


def _clean_title(name: object) -> str:
    """去掉文件名末尾的内容 hash 与副本标记，得到教师看得懂的名字。"""
    text = str(name or "").strip()
    text = re.sub(r"-[0-9a-f]{10,16}$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*_\d{1,3}_$", "", text)
    text = re.sub(r"\s*[\(（]\d+[\)）]$", "", text)
    text = re.sub(r"\s*-\s*(副本|copy)$", "", text, flags=re.IGNORECASE)
    return text.strip() or str(name or "").strip()


_DAY_KEY_RE = re.compile(r"^day(\d+)$")


def display_day_label(day_key: object, raw_label: object = "") -> str:
    """学习日统一显示：第 N 天。

    同一个 day_key 在客户端上报里有 6 种写法（「第 1 天」「第1天」
    「第1周周一」「第 1 天（自动分配，共 8 天）」…），根子是同一天。
    day_key（day01…day35）才是规范键：有它就按它显示「第 N 天」，
    没有它才退回客户端原标签。只改显示，不写回评审库（原始上报是证据）。
    """
    text = str(day_key or "").strip().lower()
    matched = _DAY_KEY_RE.match(text)
    if matched:
        return f"第 {int(matched.group(1))} 天"
    return str(raw_label or "").strip()


def _hash_tokens(text: object) -> set[str]:
    return {token.lower() for token in re.findall(r"[0-9a-f]{10,16}", str(text or ""), re.IGNORECASE)}


def _default_kind(title: str) -> str:
    lowered = str(title or "").casefold()
    if any(hint in lowered for hint in _FORMAL_HINTS):
        return BoardSetting.Kind.FORMAL
    if len(lowered.strip()) < _MIN_TITLE_LEN:
        return BoardSetting.Kind.TEST
    if any(hint in lowered for hint in _TEST_HINTS):
        return BoardSetting.Kind.TEST
    return BoardSetting.Kind.FORMAL


def is_test_title(title: object) -> bool:
    """作业名是否应按测试作业处理（SC-26 命名校验共用口径）。

    与看板默认分类同一规则：正式特征优先，命中测试特征或过短即测试。
    MD 库下发与作业下拉都走这里，改规则只改一处。
    """
    return _default_kind(title) == BoardSetting.Kind.TEST


def board_id_for(board_key: str) -> str:
    """看板对外编号：稳定的短 hash，URL 里不出现中文作业名。"""
    return hashlib.sha1(board_key.encode("utf-8")).hexdigest()[:12]


def _due_default(day: date_cls) -> datetime:
    return timezone.make_aware(datetime.combine(day, time(hour=DEFAULT_DUE_HOUR)))


def _board_anchor(board: "Board", roster: dict[str, "BoardStudent"], reference: date_cls) -> date_cls:
    """这份作业属于哪一天——判定「迟交 / 请假」的唯一锚点。

    为什么不能直接用「今天」
    ------------------------
    没登记截止时间时，旧实现把截止时间算成 ``_due_default(today)``，于是截止线
    每天往后挪一天：同一批提交，10-28 看是 3 人迟交、1 人请假，10-29 再看就变成
    0 人迟交、0 人请假、未交多 1 人。同一份作业的判定结果**会随时间自己变**，
    教师没法据此催交，学生也没法据此解释。

    怎么定这一天
    ------------
    1. **有名单**：取名单建立那天。名单是老师亲手划的「这份作业要这些人交」，
       建立当天就是他心里的作业日；早于它的提交一律算按时（在截止之前）。
    2. **没名单**：取提交/评审最集中的那一天（同票取更晚的一天）。宁可把跨天补交
       算成迟交，也不能因为有个别人提前交就把全班都判成迟交。
    3. 两者都没有，才退回参考日期。

    学习档案的同步时间不参与——那是「最近一次同步」，课程认领之后可能被带到很早
    的日期上，会让整块看板的人凭空变迟交。
    """
    created_days = [
        timezone.localtime(entry.created_at).date()
        for entry in roster.values()
        if getattr(entry, "created_at", None)
    ]
    if created_days:
        return min(created_days)

    if board.evidence_dates:
        counts = Counter(board.evidence_dates)
        busiest = max(counts.values())
        return max(day for day, count in counts.items() if count == busiest)
    return reference


# ---------------------------------------------------------------- 数据结构


@dataclass
class StudentView:
    name: str
    school: str = ""
    submitted_at: datetime | None = None
    attempts: int = 0
    version: int = 0
    # ``row_id`` 是 submissions.id（台账行号），``record_id`` 是 review_results.id
    # （可访问的评审记录号）。两者是**两个不同的 id 空间**，看板里的「看提交」
    # 必须用 record_id，否则会用台账行号去查评审表 → 必然 404。
    row_id: int | None = None
    record_id: int | None = None
    score: float | None = None
    max_score: float | None = None
    review_status: str = ""
    checked_at: datetime | None = None
    done: int = 0
    total: int = 0
    last_sync: datetime | None = None
    late_delta: timedelta | None = None
    personal_due_at: datetime | None = None
    leave: StudentLeave | None = None
    in_roster: bool = True
    state: str = STATE_MISSING

    @property
    def state_label(self) -> str:
        return STATE_LABELS.get(self.state, self.state)

    @property
    def submitted_label(self) -> str:
        return self.submitted_at.strftime("%m-%d %H:%M") if self.submitted_at else "—"

    @property
    def submitted_date(self) -> date_cls | None:
        return self.submitted_at.date() if self.submitted_at else None

    @property
    def late_label(self) -> str:
        if self.state != STATE_LATE or not self.late_delta:
            return "—"
        minutes = int(self.late_delta.total_seconds() // 60)
        if minutes < 60:
            return f"迟 {minutes} 分钟"
        hours, rest = divmod(minutes, 60)
        if hours < 24:
            return f"迟 {hours} 小时{rest} 分" if rest else f"迟 {hours} 小时"
        return f"迟 {hours // 24} 天"

    @property
    def personal_due_label(self) -> str:
        if self.personal_due_at is None:
            return ""
        return timezone.localtime(self.personal_due_at).strftime("%m-%d %H:%M")

    @property
    def score_label(self) -> str:
        if self.score is None:
            return "—"
        if self.max_score:
            return f"{self.score:g}/{self.max_score:g}"
        return f"{self.score:g}"

    @property
    def score_percent(self) -> float | None:
        if self.score is None or not self.max_score:
            return None
        return round(self.score / self.max_score * 100, 1)

    @property
    def review_status_label(self) -> str:
        return REVIEW_STATUS_LABELS.get(self.review_status, self.review_status or "—")

    @property
    def progress_percent(self) -> int | None:
        if not self.total:
            return None
        return int(round(self.done / self.total * 100))

    @property
    def progress_label(self) -> str:
        if not self.total:
            return "无学习记录"
        return f"{self.done}/{self.total}（{self.progress_percent}%）"

    @property
    def leave_label(self) -> str:
        return self.leave.get_kind_display() if self.leave else ""

    @property
    def leave_reason(self) -> str:
        return (self.leave.reason if self.leave else "") or ""


@dataclass
class Board:
    key: str
    title: str
    day_key: str = ""
    day_label: str = ""
    setting: BoardSetting | None = None
    due_at: datetime | None = None
    due_is_default: bool = True
    roster_source: str = "cohort"
    students: dict[str, StudentView] = field(default_factory=dict)
    activity_dates: set[date_cls] = field(default_factory=set)
    # 只记「提交 / 评审」发生的日子，用来定判定锚点；学习档案同步日不算。
    # 必须是 list 而不是 set：锚点要取「提交最密集的一天」，set 会丢掉出现次数，
    # Counter 里每个日期都变成 1，众数退化成「取更晚那天」（v0.9.9 修正）。
    evidence_dates: list[date_cls] = field(default_factory=list)
    # 判定锚点：这份作业自己的那一天（见 _board_anchor）。
    anchor_date: date_cls | None = None
    raw_names: set[str] = field(default_factory=set)
    unmatched_submissions: int = 0

    # -- 组装期用 --
    def ensure(self, name: str, school: str = "") -> StudentView:
        key = str(name or "").strip()
        view = self.students.get(key)
        if view is None:
            view = StudentView(name=key, school=str(school or "").strip())
            self.students[key] = view
        elif not view.school and school:
            view.school = str(school or "").strip()
        return view

    # -- 只读派生 --
    @property
    def kind(self) -> str:
        if self.setting is not None:
            return self.setting.kind
        return _default_kind(self.title)

    @property
    def archived(self) -> bool:
        return bool(self.setting and self.setting.archived)

    @property
    def is_formal(self) -> bool:
        return self.kind == BoardSetting.Kind.FORMAL

    @property
    def board_id(self) -> str:
        return board_id_for(self.key)

    @property
    def roster(self) -> list[StudentView]:
        return [item for item in self.students.values() if item.in_roster]

    @property
    def out_of_roster(self) -> list[StudentView]:
        return [item for item in self.students.values() if not item.in_roster and item.submitted_at]

    @property
    def schools(self) -> list[str]:
        return sorted({item.school for item in self.students.values() if item.school})

    @property
    def total(self) -> int:
        return len(self.roster)

    @property
    def submitted(self) -> int:
        return len([item for item in self.roster if item.submitted_at])

    @property
    def late(self) -> int:
        return len([item for item in self.roster if item.state == STATE_LATE])

    @property
    def on_time(self) -> int:
        return self.submitted - self.late

    @property
    def leave(self) -> int:
        return len([item for item in self.roster if item.state == STATE_LEAVE])

    @property
    def missing(self) -> int:
        return self.total - self.submitted - self.leave

    @property
    def submit_rate(self) -> float:
        return round(self.submitted / self.total * 100, 1) if self.total else 0.0

    @property
    def due_label(self) -> str:
        if self.due_at is None:
            return "未设截止"
        text = timezone.localtime(self.due_at).strftime("%m-%d %H:%M")
        return f"{text}（默认）" if self.due_is_default else text

    @property
    def due_time_value(self) -> str:
        if self.due_at is None:
            return ""
        return timezone.localtime(self.due_at).strftime("%Y-%m-%dT%H:%M")

    @property
    def anchor_value(self) -> str:
        """判定锚点（这份作业自己的那一天）的 ISO 日期，给表单默认值用。"""
        return self.anchor_date.isoformat() if self.anchor_date else ""

    @property
    def anchor_label(self) -> str:
        return self.anchor_date.strftime("%m-%d") if self.anchor_date else "—"

    @property
    def bar_on(self) -> float:
        return round(self.on_time / self.total * 100, 2) if self.total else 0.0

    @property
    def bar_late(self) -> float:
        return round(self.late / self.total * 100, 2) if self.total else 0.0

    @property
    def missing_names(self) -> list[str]:
        return [item.name for item in self.by_state(STATE_MISSING)]

    @property
    def late_names(self) -> list[str]:
        return [item.name for item in self.by_state(STATE_LATE)]

    def by_state(self, state: str) -> list[StudentView]:
        rows = [item for item in self.roster if item.state == state]
        return sorted(rows, key=lambda item: (item.school, item.name))

    def to_dict(self) -> dict:
        return {
            "board_id": self.board_id,
            "board_key": self.key,
            "title": self.title,
            "day_key": self.day_key,
            "day_label": self.day_label,
            "kind": self.kind,
            "kind_label": "正式作业" if self.is_formal else "测试作业",
            "archived": self.archived,
            "roster_source": self.roster_source,
            "schools": self.schools,
            "due_at": self.due_label,
            "due_is_default": self.due_is_default,
            "anchor_date": self.anchor_value,
            "counts": {
                "total": self.total,
                "submitted": self.submitted,
                "on_time": self.on_time,
                "late": self.late,
                "leave": self.leave,
                "missing": self.missing,
                "out_of_roster": len(self.out_of_roster),
                "submit_rate": self.submit_rate,
            },
            "students": {
                "submitted": [self._student_dict(item) for item in self.by_state(STATE_SUBMITTED)],
                "late": [self._student_dict(item) for item in self.by_state(STATE_LATE)],
                "leave": [self._student_dict(item) for item in self.by_state(STATE_LEAVE)],
                "missing": [self._student_dict(item) for item in self.by_state(STATE_MISSING)],
                "out_of_roster": [self._student_dict(item) for item in self.out_of_roster],
            },
        }

    def _student_dict(self, item: StudentView) -> dict:
        return {
            "name": item.name,
            "school": item.school,
            "state": item.state,
            "state_label": item.state_label,
            "submitted_at": item.submitted_label,
            "submitted_date": item.submitted_date.isoformat() if item.submitted_date else "",
            "late_label": item.late_label,
            "personal_due_at": item.personal_due_at.isoformat() if item.personal_due_at else "",
            "personal_due_label": item.personal_due_label,
            "attempts": item.attempts,
            "version": item.version,
            "score": item.score,
            "max_score": item.max_score,
            "score_label": item.score_label,
            "score_percent": item.score_percent,
            "review_status": item.review_status,
            "review_status_label": item.review_status_label,
            "progress_done": item.done,
            "progress_total": item.total,
            "progress_percent": item.progress_percent,
            "leave_kind": item.leave_label,
            "leave_reason": item.leave_reason,
            "submission_row_id": item.row_id,
            "review_record_id": item.record_id,
        }


# ---------------------------------------------------------------- 读取数据


def _read(connection: sqlite3.Connection, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    try:
        return connection.execute(sql, params).fetchall()
    except sqlite3.DatabaseError:
        return []


def _course_progress(course: dict, day_key: str) -> tuple[int, int]:
    """一门课在某学习日看完了多少卡片。

    ``items`` 在旧档案里是 list、新档案里是 dict，两种都要认。
    """
    items = course.get("items")
    if isinstance(items, dict):
        values = list(items.values())
    elif isinstance(items, list):
        values = items
    else:
        return 0, 0
    done = total = 0
    for item in values:
        if not isinstance(item, dict):
            continue
        if day_key and item.get("day_key") not in (None, "", day_key):
            continue
        total += 1
        if item.get("completed"):
            done += 1
    return done, total


def _match_course(boards: dict[str, Board], course_key: str, course_title: str) -> Board | None:
    """把云端档案里的一门课挂到看板上。

    档案里的 ``content_key`` 形如
    ``…V11_第1周_自由安排_20261025-b0fb59c373_48c6e8b66e``：前半段是文件名 hash，
    后半段是**每个人不同**的本地指纹。所以不能整串比对，只能比对 hash 片段。
    """
    tokens = _hash_tokens(course_key) | _hash_tokens(course_title)
    for board in boards.values():
        board_tokens = _hash_tokens(board.key)
        if board_tokens and board_tokens & tokens:
            return board
    norm = assignment_names.normalize_assignment_name(course_title or course_key)
    for board in boards.values():
        if board.key.split("|")[0] == norm:
            return board
    return None


def collect_boards(reference: date_cls | None = None) -> tuple[list[Board], list[date_cls], bool]:
    """扫描最近 60 天的提交/评审/学习档案，组装成看板。

    返回 ``(boards, dates, fallback)``；``fallback=True`` 表示指定日期没有活动，
    退回最近一次有数据的日期（页面会明确提示，不假装今天有作业）。
    """
    today = reference or timezone.localdate()
    path = Path(settings.REVIEW_DATABASE_PATH)
    if not path.is_file():
        return [], [], False

    since = (today - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    boards: dict[str, Board] = {}
    review_board: dict[int, Board] = {}
    key_meta: dict[str, str] = {}

    def acquire(norm: str, day: str, raw_name: str, day_label: str = "") -> Board:
        board_key = f"{norm}|{day}"
        board = boards.get(board_key)
        if board is None:
            board = Board(key=board_key, title=_clean_title(raw_name), day_key=day,
                          day_label=display_day_label(day, day_label))
            boards[board_key] = board
        if raw_name:
            board.raw_names.add(str(raw_name))
        if not board.day_label and day_label:
            board.day_label = str(day_label)
        return board

    uri = f"{path.resolve().as_uri()}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=3.0)
    except sqlite3.DatabaseError:
        return [], [], False

    with closing(connection):
        connection.row_factory = sqlite3.Row
        reviews = _read(connection, (
            "SELECT id, school_name, student_name, assignment_name, assignment_key, "
            "learning_day_key, learning_day_label, score, max_score, status, checked_at "
            "FROM review_results WHERE checked_at >= ?"
        ), (since,))
        submissions = _read(connection, (
            "SELECT id, school_name, student_name, assignment_key, learning_day_key, "
            "received_at, version, review_result_id FROM submissions WHERE received_at >= ?"
        ), (since,))
        profiles = _read(connection, (
            "SELECT student_name, school_name, snapshot_json, updated_at FROM student_cloud_profiles"
        ))

    for row in reviews:
        norm = assignment_names.normalize_assignment_name(row["assignment_name"])
        if not norm:
            continue
        day = str(row["learning_day_key"] or "").strip()
        board = acquire(norm, day, row["assignment_name"], str(row["learning_day_label"] or ""))
        review_board[int(row["id"])] = board
        key_meta.setdefault(str(row["assignment_key"] or ""), board.key)
        student = board.ensure(row["student_name"], row["school_name"])
        checked = _parse_dt(row["checked_at"])
        if student.checked_at is None or (checked and checked >= student.checked_at):
            student.score = row["score"]
            student.max_score = row["max_score"]
            student.review_status = str(row["status"] or "")
            student.checked_at = checked
        if checked:
            board.activity_dates.add(checked.date())
            board.evidence_dates.append(checked.date())

    for row in submissions:
        board = review_board.get(int(row["review_result_id"] or 0))
        if board is None:
            board = boards.get(key_meta.get(str(row["assignment_key"] or ""), ""))
        if board is None:
            continue
        received = _parse_dt(row["received_at"])
        student = board.ensure(row["student_name"], row["school_name"])
        student.attempts += 1
        student.version = max(student.version, int(row["version"] or 0))
        if student.submitted_at is None or (received and received >= student.submitted_at):
            student.submitted_at = received
            student.row_id = int(row["id"])
            # 取同一行的评审记录号；最新一次提交还没生成评审记录时显式置空，
            # 避免沿用更早那版的 record_id 打开错的记录。
            student.record_id = int(row["review_result_id"]) if row["review_result_id"] else None
        if received:
            board.activity_dates.add(received.date())
            board.evidence_dates.append(received.date())

    for row in profiles:
        try:
            snapshot = json.loads(row["snapshot_json"] or "{}")
        except (TypeError, ValueError):
            continue
        courses = (snapshot.get("progress") or {}).get("courses") or {}
        if not isinstance(courses, dict):
            continue
        synced = _parse_dt(row["updated_at"])
        for course_key, course in courses.items():
            if not isinstance(course, dict):
                continue
            board = _match_course(boards, str(course_key), str(course.get("title") or ""))
            if board is None:
                continue
            # [exclusions] 被排除者的提交不建看板行（也不进 out_of_roster）。
            from dashboard.exclusions import is_excluded as _is_excluded

            if _is_excluded(row["school_name"], row["student_name"]):
                continue
            student = board.ensure(row["student_name"], row["school_name"])
            done, total = _course_progress(course, board.day_key)
            if total > student.total or (total == student.total and done > student.done):
                student.done, student.total = done, total
            if synced and (student.last_sync is None or synced > student.last_sync):
                student.last_sync = synced
                board.activity_dates.add(synced.date())

    if not boards:
        return [], [], False

    settings_map = {item.board_key: item for item in BoardSetting.objects.filter(board_key__in=list(boards))}
    deadlines = {item.board_key: item for item in BoardDeadline.objects.filter(board_key__in=list(boards))}
    roster_rows = BoardStudent.objects.filter(board_key__in=list(boards), is_active=True)
    roster_map: dict[str, dict[str, BoardStudent]] = {}
    for item in roster_rows:
        roster_map.setdefault(item.board_key, {})[item.student_name] = item

    dates: set[date_cls] = set()
    for board in boards.values():
        board.setting = settings_map.get(board.key)
        dates |= board.activity_dates

        roster = roster_map.get(board.key) or {}
        if roster:
            board.roster_source = "roster"
            for name, entry in roster.items():
                # [exclusions] 看板名单行先过滤（名单本身不动，只是不显示/不计入）。
                from dashboard.exclusions import is_excluded as _is_excluded

                if _is_excluded(entry.school_name, name):
                    continue
                student = board.ensure(name, entry.school_name)
                student.in_roster = True
                if entry.school_name:
                    student.school = entry.school_name
            for student in board.students.values():
                if student.name not in roster:
                    student.in_roster = False
        else:
            board.roster_source = "cohort"

        # 判定锚点是「作业自己的那一天」，不是「你打开页面的今天」。
        board.anchor_date = _board_anchor(board, roster, today)

        deadline = deadlines.get(board.key)
        if deadline is not None:
            board.due_at = _aware(deadline.due_at)
            board.due_is_default = False
        else:
            board.due_at = _due_default(board.anchor_date)
            board.due_is_default = True

    # 请假按「作业当天」匹配，而不是一律取今天：昨天登记的请假，今天不该
    # 既不算请假、又变成未交（旧实现的真实表现）。多取一个 today 是为了让
    # 今天新建的看板在还没产生提交时也能正确显示请假。
    anchor_days = {board.anchor_date for board in boards.values() if board.anchor_date} | {today}
    leave_rows = StudentLeave.objects.filter(leave_date__in=sorted(anchor_days))
    leave_by_key: dict[tuple[str, str, date_cls], StudentLeave] = {}
    leave_by_name: dict[tuple[str, date_cls], StudentLeave] = {}
    for item in leave_rows:
        leave_by_key[(school_identity.normalize_school(item.school_name), item.student_name, item.leave_date)] = item
        leave_by_name.setdefault((item.student_name, item.leave_date), item)

    # 看板级个人截止时间（kind='board'，target_key=board.key）：只改这一个学生。
    personal_due: dict[tuple[str, str, str], datetime] = {}
    personal_due_by_name: dict[tuple[str, str], datetime] = {}
    for item in StudentDeadline.objects.filter(
        kind="board", target_key__in=[board.key for board in boards.values()]
    ):
        personal_due[(item.target_key, (item.school_name or "").strip(), (item.student_name or "").strip())] = item.deadline_at
        personal_due_by_name.setdefault((item.target_key, (item.student_name or "").strip()), item.deadline_at)

    for board in boards.values():
        for student in board.students.values():
            day = board.anchor_date
            leave = leave_by_key.get((school_identity.normalize_school(student.school), student.name, day))
            if leave is None:
                leave = leave_by_name.get((student.name, day))
            student.leave = leave
            personal = personal_due.get(
                (board.key, (student.school or "").strip(), student.name)
            ) or personal_due_by_name.get((board.key, student.name))
            student.personal_due_at = _aware(personal) if personal else None
            if student.submitted_at:
                due = student.personal_due_at or board.due_at
                moment = _aware(student.submitted_at)
                if due and moment and moment > due:
                    student.state = STATE_LATE
                    student.late_delta = moment - due
                else:
                    student.state = STATE_SUBMITTED
            elif not student.in_roster:
                student.state = STATE_MISSING
            elif leave is not None:
                student.state = STATE_LEAVE
            else:
                student.state = STATE_MISSING

    ordered = sorted(boards.values(), key=lambda item: (not item.is_formal, -item.submitted, item.title))
    fallback = False
    if dates and today not in dates:
        fallback = True
        today = max(dates)
    return ordered, sorted(dates, reverse=True), fallback


def boards_for(reference: date_cls | None = None, include_test: bool = False) -> dict:
    """页面/接口共用的一步到位入口。"""
    boards, dates, fallback = collect_boards(reference)
    effective = reference or timezone.localdate()
    if fallback and dates:
        effective = dates[0]
    visible = [item for item in boards if effective in item.activity_dates]
    if not visible:
        visible = boards
    formal = [item for item in visible if item.is_formal and not item.archived]
    tests = [item for item in visible if not (item.is_formal and not item.archived)]
    return {
        "reference": effective,
        "effective_date": effective.isoformat(),
        "fallback": fallback,
        "dates": [item.isoformat() for item in dates[:30]],
        "boards": formal if not include_test else formal + tests,
        "formal_boards": formal,
        "test_boards": tests,
        "totals": {
            "total": sum(item.total for item in formal),
            "submitted": sum(item.submitted for item in formal),
            "late": sum(item.late for item in formal),
            "leave": sum(item.leave for item in formal),
            "missing": sum(item.missing for item in formal),
            "out_of_roster": sum(len(item.out_of_roster) for item in formal),
            "boards": len(formal),
        },
    }


def find_board(board_id: str, reference: date_cls | None = None) -> tuple[Board | None, date_cls, bool]:
    boards, dates, fallback = collect_boards(reference)
    effective = reference or timezone.localdate()
    if fallback and dates:
        effective = dates[0]
    for board in boards:
        if board.board_id == board_id:
            return board, effective, fallback
    return None, effective, fallback


# ---------------------------------------------------------------- Markdown


def _markdown_cell(text: object) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ").strip()


def render_board_markdown(board: Board, reference: date_cls) -> str:
    """把一块看板渲染成 AI 能直接读的 Markdown。"""
    lines: list[str] = []
    lines.append(f"## {board.title}")
    lines.append("")
    lines.append(f"- 学习日：{board.day_label or board.day_key or '未标注'}")
    lines.append(f"- 作业性质：{'正式作业' if board.is_formal else '测试作业'}")
    lines.append(f"- 截止时间：{board.due_label}")
    lines.append(
        f"- 判定日：{board.anchor_value or '—'}（迟交、请假都按这一天算，"
        "换一天打开结果也不会变）"
    )
    lines.append(f"- 名单口径：{'教师维护名单' if board.roster_source == 'roster' else '云端学习档案（谁领了这份作业）'}")
    lines.append(f"- 涉及学校：{'、'.join(board.schools) or '—'}")
    lines.append("")
    lines.append("| 指标 | 人数 |")
    lines.append("| --- | --- |")
    lines.append(f"| 应交 | {board.total} |")
    lines.append(f"| 已交 | {board.submitted} |")
    lines.append(f"| 按时交 | {board.on_time} |")
    lines.append(f"| 迟交 | {board.late} |")
    lines.append(f"| 请假 | {board.leave} |")
    lines.append(f"| 未交 | {board.missing} |")
    lines.append(f"| 提交率 | {board.submit_rate}% |")
    lines.append("")

    headers = ["学生", "学校", "状态", "提交时间", "次数", "评分", "评审结论", "学习进度"]
    for state, label in ((STATE_SUBMITTED, "已交"), (STATE_LATE, "迟交"), (STATE_LEAVE, "请假"), (STATE_MISSING, "未交")):
        rows = board.by_state(state)
        lines.append(f"### {label}（{len(rows)} 人）")
        lines.append("")
        if not rows:
            lines.append("_无_")
            lines.append("")
            continue
        lines.append("| " + " | ".join(headers) + " |")
        lines.append("| " + " | ".join("---" for _ in headers) + " |")
        for item in rows:
            cells = [
                item.name, item.school or "—", item.state_label, item.submitted_label,
                str(item.attempts) if item.attempts else "0", item.score_label,
                item.review_status_label, item.progress_label,
            ]
            if state == STATE_LEAVE:
                cells[3] = f"请假·{item.leave_label}" + (f"（{item.leave_reason}）" if item.leave_reason else "")
            lines.append("| " + " | ".join(_markdown_cell(cell) for cell in cells) + " |")
        lines.append("")

    if board.out_of_roster:
        lines.append(f"### 名单外提交（{len(board.out_of_roster)} 人）")
        lines.append("")
        lines.append("| 学生 | 学校 | 提交时间 | 评分 | 说明 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for item in board.out_of_roster:
            lines.append("| " + " | ".join(_markdown_cell(cell) for cell in (
                item.name, item.school or "—", item.submitted_label, item.score_label,
                "不在名单里，但服务端收到了提交",
            )) + " |")
        lines.append("")

    return "\n".join(lines)


def render_pack(reference: date_cls | None = None, include_test: bool = False) -> str:
    data = boards_for(reference, include_test=include_test)
    effective: date_cls = data["reference"]
    totals = data["totals"]
    lines: list[str] = []
    lines.append(f"# 今日作业评审包 · {effective.isoformat()}")
    lines.append("")
    if data["fallback"]:
        lines.append(f"> 注意：{reference.isoformat() if reference else '今天'} 没有任何作业活动，"
                     f"以下数据来自最近一次有记录的日期 **{effective.isoformat()}**。")
        lines.append("")
    lines.append("## 一、总览")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 正式作业数 | {totals['boards']} |")
    lines.append(f"| 应交人数（各作业合计） | {totals['total']} |")
    lines.append(f"| 已交人数 | {totals['submitted']} |")
    lines.append(f"| 迟交人数 | {totals['late']} |")
    lines.append(f"| 请假人数 | {totals['leave']} |")
    lines.append(f"| 未交人数 | {totals['missing']} |")
    lines.append(f"| 名单外提交 | {totals['out_of_roster']} |")
    lines.append("")
    lines.append("> 「应交」按名单算，不是按提交算：学生端的提交只能证明谁交了，证明不了谁该交。")
    lines.append("")

    if data["formal_boards"]:
        for board in data["formal_boards"]:
            lines.append(render_board_markdown(board, effective))
            lines.append("")
    else:
        lines.append("_当前没有正式作业看板。_")
        lines.append("")

    if include_test and data["test_boards"]:
        lines.append("## 三、已归档的测试作业（不计入统计）")
        lines.append("")
        lines.append("| 作业 | 学习日 | 记录提交人数 | 名单人数 |")
        lines.append("| --- | --- | --- | --- |")
        for board in data["test_boards"]:
            lines.append("| " + " | ".join(_markdown_cell(cell) for cell in (
                board.title, board.day_label or board.day_key or "—",
                str(board.submitted), str(board.total),
            )) + " |")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------- 视图


def _visible_schools(user, role) -> set[str] | None:
    if role == Profile.Role.ADMIN:
        return None
    schools = set(
        user.created_assignments.exclude(school_name="").values_list("school_name", flat=True)
    ) if hasattr(user, "created_assignments") else set()
    own = (getattr(getattr(user, "profile", None), "school_name", "") or "").strip()
    if own:
        schools.add(own)
    return schools


def _in_scope(school: str, visible: set[str] | None) -> bool:
    if visible is None:
        return True
    text = str(school or "").strip()
    if not text:
        return True
    if text in visible:
        return True
    return bool(school_identity.schools_for(text, visible))


def _scoped(board: Board, visible: set[str] | None) -> Board:
    """把不在教师可见范围内的学校从名单里摘掉，人数才对得上。"""
    if visible is None:
        return board
    for student in list(board.students.values()):
        if student.school and not _in_scope(student.school, visible):
            board.students.pop(student.name, None)
    return board


def _cached_boards_for(reference):
    """S4/A8 今日看板缓存：boards_for 的重算结果缓存 5 分钟。

    只缓存未按教师可见范围过滤的原始数据；每次取回后 deepcopy 再按
    人过滤（_scoped 会原地 pop 学生，直接缓存对象会被污染）。缓存
    未命中或后端不可用时直接重算，不让看板打不开。
    """
    from copy import deepcopy
    from django.core.cache import cache
    key = "today-board:%s" % (reference.isoformat() if reference else "today")
    try:
        cached = cache.get(key)
    except Exception:
        cached = None
    if cached is None:
        cached = boards_for(reference, include_test=False)
        try:
            cache.set(key, cached, 300)
        except Exception:
            pass
        return deepcopy(cached)
    return deepcopy(cached)


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def today_board_page(request):
    role = role_for_user(request.user)
    visible = _visible_schools(request.user, role)
    raw_date = (request.GET.get("date") or "").strip()
    reference = None
    if raw_date:
        try:
            reference = date_cls.fromisoformat(raw_date)
        except ValueError:
            reference = None
    include_test = request.GET.get("show_test") == "1"

    data = _cached_boards_for(reference)
    data["boards"] = [_scoped(board, visible) for board in data["boards"]]
    data["formal_boards"] = [_scoped(board, visible) for board in data["formal_boards"]]
    tests = [_scoped(board, visible) for board in data["test_boards"]] if include_test else []
    return render(request, "dashboard/today_board.html", {
        "data": data,
        "formal_boards": data["formal_boards"],
        "test_boards": tests,
        "include_test": include_test,
        "reference": data["reference"],
        "fallback": data["fallback"],
        "is_admin": role == Profile.Role.ADMIN,
    })


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def today_board_detail(request, board_id: str):
    role = role_for_user(request.user)
    visible = _visible_schools(request.user, role)
    raw_date = (request.GET.get("date") or "").strip()
    reference = None
    if raw_date:
        try:
            reference = date_cls.fromisoformat(raw_date)
        except ValueError:
            reference = None
    board, effective, fallback = find_board(board_id, reference)
    if board is None:
        raise Http404("看板不存在")
    _scoped(board, visible)
    return render(request, "dashboard/today_board_detail.html", {
        "board": board,
        "reference": effective,
        "fallback": fallback,
        "submitted_rows": board.by_state(STATE_SUBMITTED),
        "late_rows": board.by_state(STATE_LATE),
        "leave_rows": board.by_state(STATE_LEAVE),
        "missing_rows": board.by_state(STATE_MISSING),
        "out_rows": board.out_of_roster,
        "roster_size": board.total,
        "leave_kinds": StudentLeave.Kind.choices,
        "is_admin": role == Profile.Role.ADMIN,
    })


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def today_board_api(request):
    role = role_for_user(request.user)
    visible = _visible_schools(request.user, role)
    raw_date = (request.GET.get("date") or "").strip()
    reference = None
    if raw_date:
        try:
            reference = date_cls.fromisoformat(raw_date)
        except ValueError:
            reference = None
    data = boards_for(reference, include_test=request.GET.get("show_test") == "1")
    formal = [_scoped(board, visible) for board in data["formal_boards"]]
    tests = [_scoped(board, visible) for board in data["test_boards"]]
    totals = {
        "total": sum(board.total for board in formal),
        "submitted": sum(board.submitted for board in formal),
        "late": sum(board.late for board in formal),
        "leave": sum(board.leave for board in formal),
        "missing": sum(board.missing for board in formal),
        "out_of_roster": sum(len(board.out_of_roster) for board in formal),
        "boards": len(formal),
    }
    payload = {
        "ok": True,
        "date": data["reference"].isoformat(),
        "fallback": data["fallback"],
        "dates": data["dates"],
        "totals": totals,
        "boards": [board.to_dict() for board in formal],
        "test_boards": [board.to_dict() for board in tests],
    }
    return JsonResponse(payload, json_dumps_params={"ensure_ascii": False},
                        content_type="application/json; charset=utf-8")


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def today_board_pack(request, board_id: str):
    raw_date = (request.GET.get("date") or "").strip()
    reference = None
    if raw_date:
        try:
            reference = date_cls.fromisoformat(raw_date)
        except ValueError:
            reference = None
    board, effective, _ = find_board(board_id, reference)
    if board is None:
        raise Http404("看板不存在")
    text = render_board_markdown(board, effective)
    response = HttpResponse(text, content_type="text/markdown; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="board-{effective.isoformat()}.md"'
    return response


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def today_pack(request):
    raw_date = (request.GET.get("date") or "").strip()
    reference = None
    if raw_date:
        try:
            reference = date_cls.fromisoformat(raw_date)
        except ValueError:
            reference = None
    text = render_pack(reference, include_test=request.GET.get("show_test") == "1")
    if request.GET.get("download"):
        response = HttpResponse(text, content_type="text/markdown; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="review-pack.md"'
        return response
    return HttpResponse(text, content_type="text/markdown; charset=utf-8")


def _board_from_post(request):
    """POST 里带 board_id 与可选 date，统一解析成看板对象。"""
    board_id = (request.POST.get("board_id") or "").strip()
    raw_date = (request.POST.get("date") or "").strip()
    reference = None
    if raw_date:
        try:
            reference = date_cls.fromisoformat(raw_date)
        except ValueError:
            reference = None
    return find_board(board_id, reference)

def reschedule_after_leave(names, school_lookup, leave_date, *, days: int = 7):
    """请假登记后，把当天还没开始的计划项挪到之后有空的日子。

    返回 (moved, unscheduled)。任何异常都不向外抛：请假登记本身不能因此失败。
    """
    moved_total = 0
    unscheduled_total = 0
    for name in names:
        school = (school_lookup or {}).get(name, "")
        if not school:
            continue
        try:
            plan_store.init_tables(settings.REVIEW_DATABASE_PATH)
            result = plan_store.reschedule_leave(
                settings.REVIEW_DATABASE_PATH, student_name=name, school_name=school,
                leave_date=leave_date.isoformat(), days=days,
            )
            moved_total += int(result.get("moved") or 0)
            unscheduled_total += len(result.get("unscheduled") or [])
        except (plan_store.PlanError, OSError, sqlite3.Error):
            # 重排失败不能挡住请假登记本身，老师会从计划页再处理。
            continue
    return moved_total, unscheduled_total


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def today_leave_add(request):
    board_id = (request.POST.get("board_id") or "").strip()
    back = (request.POST.get("next") or "").strip()
    raw_name = (request.POST.get("student_name") or "").strip()
    raw_date = (request.POST.get("leave_date") or "").strip()
    kind = (request.POST.get("kind") or StudentLeave.Kind.PERSONAL).strip()
    reason = (request.POST.get("reason") or "").strip()[:240]

    board, effective, _ = _board_from_post(request) if board_id else (None, None, False)

    # 没填日期时按「这份作业自己的那一天」记，而不是按今天：否则在 10-28 的
    # 看板上点请假，会记成 10-29 的请假，学生反而显示成未交。
    if raw_date:
        try:
            leave_date = date_cls.fromisoformat(raw_date)
        except ValueError:
            messages.error(request, "请假日期格式不对。")
            return redirect(back or "teacher-today")
    elif board is not None and board.anchor_date:
        leave_date = board.anchor_date
    else:
        leave_date = timezone.localdate()

    names = [item.strip() for item in re.split(r"[,，、;；\s]+", raw_name) if item.strip()]
    if not names:
        messages.error(request, "请填学生姓名。")
        return redirect(back or "teacher-today")
    if kind not in dict(StudentLeave.Kind.choices):
        kind = StudentLeave.Kind.OTHER

    school_lookup: dict[str, str] = {}
    if board is not None:
        school_lookup = {item.name: item.school for item in board.students.values()}

    created = updated = 0
    for name in names:
        defaults = {
            "school_name": school_lookup.get(name, ""),
            "kind": kind,
            "reason": reason,
        }
        _, was_created = StudentLeave.objects.update_or_create(
            school_name=defaults["school_name"], student_name=name, leave_date=leave_date,
            defaults={"kind": kind, "reason": reason, "created_by": request.user},
        )
        created += 1 if was_created else 0
        updated += 0 if was_created else 1
    # 请假登记完顺手把当天还没开始的计划项挪到后面有空的日子：
    # 请假和「学习计划」是两件事，但老师登记请假时最希望的就是这一点自动发生。
    moved_total, unscheduled_total = reschedule_after_leave(names, school_lookup, leave_date)

    messages.success(
        request,
        f"{leave_date.isoformat()} 请假登记：新增 {created} 人，更新 {updated} 人（{'、'.join(names)}）。"
        + (f" 已把 {moved_total} 个学习时段挪到之后的空闲日。" if moved_total else "")
        + (f" 仍有 {unscheduled_total} 个任务排不下，需要手工调整。" if unscheduled_total else ""),
    )
    return redirect(back or "teacher-today")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def today_leave_remove(request):
    leave_id = (request.POST.get("leave_id") or "").strip()
    back = (request.POST.get("next") or "").strip()
    try:
        leave = StudentLeave.objects.get(pk=int(leave_id))
    except (StudentLeave.DoesNotExist, TypeError, ValueError):
        messages.error(request, "这条请假记录不存在或已被删除。")
        return redirect(back or "teacher-today")
    label = f"{leave.student_name} · {leave.leave_date.isoformat()}"
    leave.delete()
    messages.success(request, f"已取消请假：{label}。")
    return redirect(back or "teacher-today")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def today_deadline_set(request):
    board_id = (request.POST.get("board_id") or "").strip()
    back = (request.POST.get("next") or "").strip()
    raw_value = (request.POST.get("due_at") or "").strip()
    board, effective, _ = _board_from_post(request)
    if board is None:
        messages.error(request, "看板不存在。")
        return redirect(back or "teacher-today")

    student_name = (request.POST.get("student_name") or "").strip()
    action = (request.POST.get("action") or "").strip()
    if student_name:
        # 个人截止时间：只改这一个学生，不动整块看板的截止时间。
        student = board.students.get(student_name)
        if action == "reset_personal" or raw_value.lower() in ("", "none", "clear"):
            due_at = None
        else:
            due_at = _aware(_parse_dt(raw_value.replace("T", " ")))
        save_override(
            kind="board", target_key=board.key,
            school_name=(student.school if student else ""),
            student_name=student_name, deadline=due_at,
            reason=(request.POST.get("reason") or "").strip(), user=request.user,
        )
        if due_at is None:
            messages.success(request, f"已恢复 {student_name} 的统一截止时间。")
        else:
            messages.success(request, f"已更新 {student_name} 的个人截止时间：{timezone.localtime(due_at).strftime('%Y-%m-%d %H:%M')}。")
        return redirect(back or "teacher-today")

    if raw_value.lower() in ("", "none", "clear"):
        due_at = None
    else:
        parsed = _parse_dt(raw_value.replace("T", " "))
        due_at = _aware(parsed)
    BoardDeadline.objects.update_or_create(
        board_key=board.key,
        defaults={"due_at": due_at, "updated_by": request.user},
    )
    messages.success(
        request,
        "截止时间已更新为：" + (timezone.localtime(due_at).strftime("%Y-%m-%d %H:%M") if due_at else "未设截止（不计迟交）"),
    )
    return redirect(back or "teacher-today")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def today_board_kind(request):
    """把一块看板标成正式/测试作业，或归档/恢复。"""
    board_id = (request.POST.get("board_id") or "").strip()
    back = (request.POST.get("next") or "").strip()
    action = (request.POST.get("action") or "").strip()
    board, effective, _ = _board_from_post(request)
    if board is None:
        messages.error(request, "看板不存在。")
        return redirect(back or "teacher-today")

    setting, _ = BoardSetting.objects.get_or_create(
        board_key=board.key,
        defaults={"board_label": board.title, "kind": _default_kind(board.title)},
    )
    setting.board_label = board.title
    if action == "formal":
        setting.kind = BoardSetting.Kind.FORMAL
        setting.archived = False
    elif action == "test":
        setting.kind = BoardSetting.Kind.TEST
        setting.archived = True
    elif action == "archive":
        setting.archived = True
    elif action == "restore":
        setting.archived = False
    setting.updated_by = request.user
    setting.save()
    messages.success(request, f"{board.title} 已标记为「{setting.get_kind_display()}」"
                              f"{'，并归档' if setting.archived else ''}。")
    return redirect(back or "teacher-today")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def today_roster_add(request):
    board_id = (request.POST.get("board_id") or "").strip()
    back = (request.POST.get("next") or "").strip()
    raw_name = (request.POST.get("student_name") or "").strip()
    board, effective, _ = _board_from_post(request)
    if board is None:
        messages.error(request, "看板不存在。")
        return redirect(back or "teacher-today")
    names = [item.strip() for item in re.split(r"[,，、;；\s]+", raw_name) if item.strip()]
    if not names:
        messages.error(request, "请填学生姓名。")
        return redirect(back or "teacher-today")
    school_lookup = {item.name: item.school for item in board.students.values()}
    for name in names:
        BoardStudent.objects.update_or_create(
            board_key=board.key, student_name=name,
            defaults={"school_name": school_lookup.get(name, ""), "is_active": True},
        )
    messages.success(request, f"已加入名单：{'、'.join(names)}。")
    return redirect(back or "teacher-today")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def today_roster_remove(request):
    board_id = (request.POST.get("board_id") or "").strip()
    back = (request.POST.get("next") or "").strip()
    name = (request.POST.get("student_name") or "").strip()
    board, effective, _ = _board_from_post(request)
    if board is None or not name:
        messages.error(request, "参数不完整。")
        return redirect(back or "teacher-today")
    BoardStudent.objects.filter(board_key=board.key, student_name=name).update(is_active=False)
    messages.success(request, f"已从名单移除：{name}（记录保留，可再加回来）。")
    return redirect(back or "teacher-today")
