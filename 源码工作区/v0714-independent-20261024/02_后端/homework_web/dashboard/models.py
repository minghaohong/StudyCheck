import uuid

from django.conf import settings
from django.db import models


# ==== doubao assignment_delivery begin ====
def _new_assignment_public_id() -> str:
    """Generate a stable, student-facing assignment id (never exposes internal PK)."""
    return "A-" + uuid.uuid4().hex[:12]
# ==== doubao assignment_delivery end ====


class StudentGroup(models.Model):
    """教师可管理的学习分组。成员与分组是多对多关系。"""

    name = models.CharField("分组名称", max_length=80)
    school_name = models.CharField("学校", max_length=120)
    description = models.CharField("分组说明", max_length=240, blank=True)
    members = models.ManyToManyField("accounts.Profile", related_name="student_groups", blank=True, verbose_name="学生")
    is_active = models.BooleanField("启用", default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_student_groups")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("school_name", "name")
        constraints = [models.UniqueConstraint(fields=("school_name", "name"), name="unique_student_group_in_school")]

    def __str__(self):
        return f"{self.school_name} · {self.name}"


class MessageGroup(models.Model):
    """An actual delivery destination, independent of schools and learning groups."""

    name = models.CharField("消息群名称", max_length=120)
    channel_id = models.CharField("稳定渠道标识", max_length=160, unique=True)
    learning_groups = models.ManyToManyField(StudentGroup, related_name="message_groups", blank=True)
    assignments = models.ManyToManyField("Assignment", related_name="message_groups", blank=True)
    timezone_name = models.CharField("时区", max_length=64, default="Asia/Shanghai")
    report_hour = models.PositiveSmallIntegerField("通报小时", default=19)
    report_minute = models.PositiveSmallIntegerField("通报分钟", default=0)
    is_active = models.BooleanField("启用", default=False)
    effective_at = models.DateTimeField("生效时间", null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_message_groups")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class MessageGroupChange(models.Model):
    group = models.ForeignKey(MessageGroup, on_delete=models.PROTECT, related_name="changes")
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    changed_at = models.DateTimeField(auto_now_add=True)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)


class DailyReport(models.Model):
    """Immutable report revision for a fixed group/date/cutoff."""

    group = models.ForeignKey(MessageGroup, on_delete=models.PROTECT, related_name="reports")
    report_date = models.DateField()
    revision = models.PositiveIntegerField(default=1)
    timezone_name = models.CharField(max_length=64, default="Asia/Shanghai")
    cutoff_at = models.DateTimeField()
    generated_at = models.DateTimeField(auto_now_add=True)
    data_updated_at = models.DateTimeField(null=True, blank=True)
    rules_version = models.CharField(max_length=32)
    snapshot = models.JSONField(default=dict)
    unresolved = models.JSONField(default=list)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("group", "report_date", "revision"), name="unique_daily_report_revision")]


class WeChatExecutor(models.Model):
    """A least-privilege Windows sender. Raw access tokens are never stored."""

    name = models.CharField("执行器名称", max_length=120, unique=True)
    token_hash = models.CharField("凭证哈希", max_length=64, unique=True)
    allowed_channel_ids = models.JSONField("允许领取的渠道", default=list, blank=True)
    is_active = models.BooleanField("启用", default=True)
    last_seen_at = models.DateTimeField("最后在线", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class ReportDelivery(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "待执行"
        RUNNING = "running", "执行中"
        SUCCEEDED = "succeeded", "成功"
        FAILED = "failed", "失败"
        NEEDS_REVIEW = "needs_review", "待人工核查"
        CANCELLED = "cancelled", "取消"

    report = models.ForeignKey(DailyReport, on_delete=models.PROTECT, related_name="deliveries")
    channel_id = models.CharField("渠道标识快照", max_length=160)
    content = models.TextField("发送内容")
    idempotency_key = models.CharField("防重复键", max_length=96, unique=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    executor = models.ForeignKey(WeChatExecutor, on_delete=models.SET_NULL, null=True, blank=True, related_name="deliveries")
    attempts = models.PositiveSmallIntegerField(default=0)
    claimed_at = models.DateTimeField(null=True, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    result = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at", "id")


class MarkdownLibraryItem(models.Model):
    """A vetted, reusable source document; publishing copies one frozen version."""

    class Status(models.TextChoices):
        VALIDATED = "validated", "结构已验证"
        APPROVED = "approved", "可下发"

    title = models.CharField("资料名称", max_length=160)
    source_filename = models.CharField("原文件名", max_length=255)
    source_sha256 = models.CharField("内容摘要", max_length=64, unique=True)
    source_markdown = models.TextField("Markdown 原文")
    validation = models.JSONField("标准校验结果", default=dict)
    status = models.CharField("验收状态", max_length=12, choices=Status.choices, default=Status.VALIDATED)
    review_note = models.TextField("内容复核备注", blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")


class Assignment(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "草稿"
        PUBLISHED = "published", "已发布"
        CLOSED = "closed", "已关闭"

    class Priority(models.IntegerChoices):
        LOW = 20, "低"
        NORMAL = 50, "普通"
        HIGH = 80, "高"
        URGENT = 100, "紧急"

    title = models.CharField("作业名称", max_length=160)
    school_name = models.CharField("学校", max_length=120)
    audience = models.CharField("适用班级/对象", max_length=160, blank=True)
    task_version = models.PositiveIntegerField("任务版本", default=1)
    rubric_version = models.CharField("量表版本", max_length=40, default="v1")
    instructions = models.TextField("学习目标与要求", blank=True)
    opens_at = models.DateTimeField("开放时间", null=True, blank=True)
    deadline_at = models.DateTimeField("截止时间", null=True, blank=True)
    status = models.CharField("状态", max_length=16, choices=Status.choices, default=Status.DRAFT)
    priority = models.PositiveSmallIntegerField("优先级", choices=Priority.choices, default=Priority.NORMAL)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_assignments")
    target_groups = models.ManyToManyField(StudentGroup, related_name="assignments", blank=True, verbose_name="目标分组")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # ==== doubao assignment_delivery begin ====
    # Stable public identifier handed to the student client; backfilled for legacy rows in migration 0003.
    assignment_id = models.CharField("公开编号", max_length=40, unique=True, blank=True, default="")
    required_videos = models.JSONField("必看视频", default=list, blank=True)
    min_learning_seconds = models.PositiveIntegerField("最低学习时长(秒)", default=0)
    self_check_pass_score = models.PositiveSmallIntegerField("自查通过分数", default=70)
    fields_schema = models.JSONField("作业字段定义", default=dict, blank=True)
    rubric = models.JSONField("评分量表", default=dict, blank=True)
    source_markdown = models.TextField("作业 Markdown 原文", blank=True)
    source_filename = models.CharField("Markdown 文件名", max_length=255, blank=True)
    source_sha256 = models.CharField("Markdown SHA-256", max_length=64, blank=True)
    # ==== doubao assignment_delivery end ====

    # ==== v0.7.0 发布范围细化 begin ====
    # 发布对象的三层表达：分组 / 个别学生 / 排除名单。
    # 优先级：排除名单 > 指定学生 > 目标分组 > 学校全体。
    target_students = models.ManyToManyField(
        "accounts.Profile",
        related_name="targeted_assignments",
        blank=True,
        verbose_name="指定学生",
    )
    excluded_students = models.ManyToManyField(
        "accounts.Profile",
        related_name="excluded_assignments",
        blank=True,
        verbose_name="排除学生",
    )
    # 发布时冻结一次覆盖范围（人数、名单摘要、计算口径），
    # 之后分组增减成员也不会改变当时"发给了多少人"的历史事实。
    publish_scope = models.JSONField("发布范围快照", default=dict, blank=True)
    # ==== v0.7.0 发布范围细化 end ====

    class Meta:
        ordering = ("-updated_at", "-id")

    # ==== doubao assignment_delivery begin ====
    def save(self, *args, **kwargs):
        if not self.assignment_id:
            self.assignment_id = _new_assignment_public_id()
        super().save(*args, **kwargs)
    # ==== doubao assignment_delivery end ====


class TeacherFeedback(models.Model):
    class Decision(models.TextChoices):
        APPROVED = "approved", "确认通过"
        RETURNED = "returned", "退回修改"
        NOTE = "note", "仅备注"

    review_record_id = models.PositiveBigIntegerField("评审记录 ID", db_index=True)
    submission_id = models.CharField("云端提交编号", max_length=128, blank=True, db_index=True)
    student_id = models.CharField("学生标识", max_length=128, blank=True)
    assignment_key = models.CharField("作业标识", max_length=256, blank=True)
    school_name = models.CharField("学校", max_length=120)
    student_name = models.CharField("学生", max_length=80)
    assignment_name = models.CharField("作业", max_length=160)
    decision = models.CharField("教师结论", max_length=16, choices=Decision.choices)
    override_status = models.CharField("覆盖 AI 结论", max_length=32, blank=True)
    override_reason = models.TextField("覆盖理由", blank=True)
    comment = models.TextField("教师反馈", blank=True)
    teacher_score = models.FloatField("教师评分", null=True, blank=True)
    # 分项得分：[{"name": "准确性", "score": 32, "max_score": 40}, ...]
    # 有量表时 teacher_score 由它自动汇总（后端计算，不信任前端提交的总分）。
    rubric_scores = models.JSONField("分项得分", default=list, blank=True)
    ai_weight_percent = models.PositiveSmallIntegerField("AI成绩权重(%)", default=40)
    final_score = models.FloatField("复合最终成绩", null=True, blank=True)
    # ==== v0.6.0 退回补做 begin ====
    redo_allowed = models.BooleanField("允许补做", default=False)
    redo_deadline_at = models.DateTimeField("补做截止", null=True, blank=True)
    redo_max_attempts = models.PositiveSmallIntegerField("允许补做次数", default=1)
    redo_note = models.TextField("补做要求", blank=True)
    answer_window_extra_minutes = models.PositiveSmallIntegerField("补做答题时长(分钟)", default=0)
    # ==== v0.6.0 退回补做 end ====

    @property
    def teacher_weight_percent(self):
        return 100 - int(self.ai_weight_percent or 0)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="teacher_feedback")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")


class StudentNotification(models.Model):
    """Teacher-created notification delivered to one named student client."""

    notification_id = models.CharField("通知编号", max_length=48, unique=True)
    dedupe_key = models.CharField("防重复标识", max_length=64, unique=True)
    target_school_name = models.CharField("目标学校", max_length=120)
    target_student_name = models.CharField("目标学生", max_length=80)
    assignment_key = models.CharField("作业标识", max_length=256)
    assignment_name = models.CharField("作业名称", max_length=160)
    message = models.TextField("提醒内容")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="student_notifications",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)

    # ==== v0.7.0 通知中心 begin ====
    class Audience(models.TextChoices):
        SINGLE = "single", "单个学生"
        SELECTED = "selected", "勾选学生"
        GROUP = "group", "按分组"
        SCHOOL = "school", "全校"
        ALL = "all", "全体"
        MISSING = "missing", "未完成学生"

    audience = models.CharField("发送范围", max_length=16, choices=Audience.choices, default=Audience.SINGLE)
    group_ids = models.JSONField("目标分组", default=list, blank=True)
    # ==== v0.7.0 通知中心 end ====

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [
            models.Index(
                fields=("target_school_name", "target_student_name", "read_at"),
                name="student_notice_target_idx",
            )
        ]

    @property
    def delivery_state(self) -> str:
        if self.read_at:
            return "已读"
        if self.delivered_at:
            return "已送达"
        return "待送达"


# ==== doubao assignment_delivery begin ====
class AssignmentVersion(models.Model):
    """Immutable full-rule snapshot for one task_version of an Assignment.

    Submissions made under a given task_version can always be reviewed against the
    exact rule set that was live at that time, even after the teacher later revises
    the assignment and bumps task_version.
    """

    assignment = models.ForeignKey(
        Assignment,
        on_delete=models.CASCADE,
        related_name="versions",
        verbose_name="作业",
    )
    task_version = models.PositiveIntegerField("任务版本")
    rubric_version = models.CharField("量表版本", max_length=40, default="v1")
    snapshot = models.JSONField("规则快照", default=dict)
    # ==== v0.7.0 版本历史 begin ====
    # 相对上一版本的人工可读差异，例如 [{"field": "截止时间", "before": "...", "after": "..."}]
    change_summary = models.JSONField("变更摘要", default=list, blank=True)
    change_reason = models.CharField("修订说明", max_length=240, blank=True)
    # ==== v0.7.0 版本历史 end ====
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="assignment_versions",
        null=True,
        blank=True,
        verbose_name="操作人",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-task_version", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("assignment", "task_version"),
                name="unique_assignment_task_version",
            )
        ]
# ==== doubao assignment_delivery end ====


# ==== 0.14.0 学习库 begin ====
class LibraryItem(models.Model):
    """学习库条目：一个条目 = 一个可认领的课程包（0.14.0 Phase 1 新增）。

    字段按设计 §4.1 一字不改；Django 字段名不带 _id 后缀，落库列名
    即设计里的 source_md_id。course_key 唯一：同一包禁重复建条目。
    default_days 只接受 7/14/21/28（save() 里校验，非法直接拒掉）。
    status 默认下架（fail closed：必须显式上架才可认领）。
    start_at（prof-20261208 I08）：课程开始时间；fixed_deadline 是课程截止。
    个人截止在认领记录 ClaimRecord.deadline_at 上，不在这里。
    sequential_unlock（0.15.0 L2）：闯关模式开关，默认关闭；教师上架时勾选开启。
    """

    class Status(models.TextChoices):
        LISTED = "listed", "上架"
        DELISTED = "delisted", "下架"

    class Difficulty(models.TextChoices):
        A = "A", "A 档"
        B = "B", "B 档"
        C = "C", "C 档"
        UNGRADED = "未分档", "未分档"

    DAY_CHOICES = ((7, "7 天"), (14, "14 天"), (21, "21 天"), (28, "28 天"))

    library_item_id = models.CharField("条目编码", max_length=32, unique=True)
    source_md = models.ForeignKey(MarkdownLibraryItem, on_delete=models.PROTECT, related_name="library_items", verbose_name="来源 MD")
    title = models.CharField("展示标题", max_length=160)
    course_key = models.CharField("课程包标识", max_length=120, unique=True)
    episode_count = models.PositiveIntegerField("集数/卡数", default=0)
    estimated_hours = models.FloatField("预计时长（小时）", default=0)
    difficulty = models.CharField("难度", max_length=8, choices=Difficulty.choices, default=Difficulty.UNGRADED)
    audience_text = models.TextField("适用人群", blank=True)
    defense_note = models.TextField("答辩说明", blank=True)
    default_days = models.PositiveSmallIntegerField("默认期限（天）", choices=DAY_CHOICES, default=14)
    start_at = models.DateTimeField("课程开始时间", null=True, blank=True)
    fixed_deadline = models.DateTimeField("固定截止", null=True, blank=True)
    max_active_claims = models.PositiveSmallIntegerField("同时可领上限", default=3)
    visibility_school = models.CharField("可见学校", max_length=120, blank=True)
    visibility_groups = models.CharField("可见分组", max_length=240, blank=True)
    status = models.CharField("状态", max_length=16, choices=Status.choices, default=Status.DELISTED)
    sequential_unlock = models.BooleanField("闯关模式", default=False)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="published_library_items", null=True, blank=True, verbose_name="上架人")
    published_at = models.DateTimeField("上架时间", null=True, blank=True)

    class Meta:
        ordering = ("course_key",)
        verbose_name = "学习库条目"
        verbose_name_plural = "学习库条目"

    def save(self, *args, **kwargs):
        if self.default_days not in {7, 14, 21, 28}:
            raise ValueError("default_days 只接受 7/14/21/28 天。")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.library_item_id} · {self.title}"


class ClaimRecord(models.Model):
    """认领记录：一条记录 = 一个学生领了一门课（0.14.0 Phase 1 新增）。

    字段按设计 §4.2 一字不改；Django 字段名不带 _id 后缀，落库列名
    即设计里的 library_item_id / assignment_id。
    状态说明：extended（已延期）= 已获得延期、仍在进行中，同样占
    3 门上限名额、同样参与逾期扫描；active + extended 一起算“进行中”。
    二次延期申请存在 progress_snapshot 的 pending_extend_request 键里
    （不另建表、不改字段）；审批通过后记 extend_history。
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "进行中"
        COMPLETED = "completed", "已完成"
        OVERDUE = "overdue", "已逾期"
        WITHDRAWN = "withdrawn", "已退回"
        ABANDONED = "abandoned", "已放弃"
        EXTENDED = "extended", "已延期"

    claim_id = models.CharField("认领编码", max_length=32, unique=True)
    student_id = models.CharField("学生标识", max_length=128)
    school_name = models.CharField("学校", max_length=120)
    library_item = models.ForeignKey(LibraryItem, on_delete=models.PROTECT, related_name="claims", verbose_name="认领条目")
    assignment = models.ForeignKey(Assignment, on_delete=models.SET_NULL, null=True, blank=True, related_name="claims", verbose_name="认领建的作业")
    status = models.CharField("状态", max_length=16, choices=Status.choices, default=Status.ACTIVE)
    start_at = models.DateTimeField("开始时间")
    deadline_at = models.DateTimeField("截止时间")
    claimed_at = models.DateTimeField("认领时刻", auto_now_add=True)
    defense_partner = models.CharField("答辩同学", max_length=80, blank=True)
    withdrawn_at = models.DateTimeField("退回时刻", null=True, blank=True)
    withdraw_reason = models.TextField("退回原因", blank=True)
    extended_times = models.PositiveSmallIntegerField("延期次数", default=0)
    progress_snapshot = models.JSONField("进度快照", null=True, blank=True)

    class Meta:
        ordering = ("-claimed_at", "-id")
        verbose_name = "认领记录"
        verbose_name_plural = "认领记录"
        constraints = [
            models.UniqueConstraint(
                fields=("student_id", "school_name", "library_item"),
                condition=models.Q(status__in=["active", "extended"]),
                name="unique_active_claim_per_student_item",
            )
        ]

    def __str__(self):
        return f"{self.claim_id} · {self.student_id} · {self.get_status_display()}"
# ==== 0.14.0 学习库 end ====
# ==== 0.15.0 L4 逐集笔记 begin ====
class EpisodeNote(models.Model):
    """逐集课堂笔记：一条记录 = 一个学生在某一集某一时间点记的一条笔记（0.15.0 L4 新增）。

    纯个人功能：只按 (student_id, school_name) 归属学生，不牵扯教师批改、
    不碰评分口径；course_key 只是一个字符串锚点（学习库条目的 course_key，
    本地导入课程则为课程标题），不设外键——笔记不依赖认领关系存在，
    下架/删课不影响已记的笔记。
    position_seconds 是集内时间点（秒）；展示为 MM:SS（总分钟数:秒）。
    """

    student_id = models.CharField("学生标识", max_length=128)
    school_name = models.CharField("学校", max_length=120)
    course_key = models.CharField("课程包标识", max_length=120)
    course_title = models.CharField("课程标题", max_length=160, blank=True)
    episode_number = models.PositiveIntegerField("集号")
    position_seconds = models.PositiveIntegerField("集内时间点（秒）", default=0)
    content = models.TextField("笔记内容")
    created_at = models.DateTimeField("记笔记时间", auto_now_add=True)
    updated_at = models.DateTimeField("最后修改时间", auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = "逐集笔记"
        verbose_name_plural = "逐集笔记"
        indexes = [
            models.Index(fields=("student_id", "school_name"), name="note_owner_idx"),
            models.Index(fields=("student_id", "school_name", "course_key"), name="note_owner_course_idx"),
        ]

    @property
    def position_label(self) -> str:
        total = int(self.position_seconds or 0)
        return f"{total // 60:02d}:{total % 60:02d}"

    def __str__(self):
        return f"{self.student_id} · {self.course_key}#{self.episode_number} @{self.position_label}"
# ==== 0.15.0 L4 逐集笔记 end ====

# ==== 0.15.0 L7 逐集问答 begin ====
class EpisodeDiscussion(models.Model):
    """逐集问答：一条记录 = 一个问题或一条回复（0.15.0 L7 新增）。

    只做“锚定到集号的问答”这个窄形态，绝不做全站通用论坛（通用交流在微
    信群里）：问题挂在 (course_key, episode_number) 下，教师/同学可回，
    好问题可被教师置顶；讨论得分不计入成绩、不碰任何成绩口径。
    parent 为空 = 问题，非空 = 回复（只允许回复问题，不允许回复的回复，
    一层结构）；course_key 是字符串锚点（与 L4 笔记同口径），不设外键，
    问答不依赖认领关系存在；点赞数是去重后的计数（见 EpisodeDiscussionLike），
    每次点赞 / 取消在事务里与 like_count 一起改。
    """

    class AuthorKind(models.TextChoices):
        STUDENT = "student", "学生"
        TEACHER = "teacher", "教师"

    course_key = models.CharField("课程包标识", max_length=120)
    course_title = models.CharField("课程标题", max_length=160, blank=True)
    episode_number = models.PositiveIntegerField("集号")
    parent = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True, related_name="replies", verbose_name="父贴（空=问题）")
    author_kind = models.CharField("作者身份", max_length=16, choices=AuthorKind.choices, default=AuthorKind.STUDENT)
    author_name = models.CharField("作者显示名", max_length=128)
    school_name = models.CharField("学校", max_length=120, blank=True)
    content = models.TextField("内容")
    like_count = models.PositiveIntegerField("点赞数", default=0)
    is_pinned = models.BooleanField("教师置顶", default=False)
    pinned_at = models.DateTimeField("置顶时间", null=True, blank=True)
    created_at = models.DateTimeField("提问/回复时间", auto_now_add=True)
    updated_at = models.DateTimeField("最后修改时间", auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = "逐集问答"
        verbose_name_plural = "逐集问答"
        indexes = [
            models.Index(fields=("course_key", "episode_number"), name="discuss_episode_idx"),
            models.Index(fields=("is_pinned", "-created_at"), name="discuss_pinned_idx"),
        ]

    @property
    def is_question(self) -> bool:
        return self.parent_id is None

    def __str__(self):
        kind = "问" if self.parent_id is None else "答"
        return f"{kind} · {self.course_key}#{self.episode_number} · {self.author_name}"


class EpisodeDiscussionLike(models.Model):
    """问答点赞：一条记录 = 一个学生给一条问答点了一次赞（0.15.0 L7 新增）。

    唯一约束 (discussion, student_id, school_name) 保证一人一条只计一次；
    点赞只对学生开放（教师的认可是置顶，不是点赞）；取消点赞即删行，
    like_count 在同一事务里同步增减。
    """

    discussion = models.ForeignKey(EpisodeDiscussion, on_delete=models.CASCADE, related_name="likes", verbose_name="问答")
    student_id = models.CharField("点赞学生", max_length=128)
    school_name = models.CharField("学校", max_length=120)
    created_at = models.DateTimeField("点赞时间", auto_now_add=True)

    class Meta:
        verbose_name = "问答点赞"
        verbose_name_plural = "问答点赞"
        constraints = [
            models.UniqueConstraint(
                fields=("discussion", "student_id", "school_name"),
                name="unique_discussion_like",
            )
        ]

    def __str__(self):
        return f"{self.student_id} 赞 {self.discussion_id}"
# ==== 0.15.0 L7 逐集问答 end ====


# ==== 0.15.0 O2 徽章 begin ====
class BadgeDefinition(models.Model):
    """徽章定义：一枚徽章 = 一个名字 + 一条颁发条件（0.15.0 第一批 O2 新增）。

    只有展示与激励作用，不挂钩成绩、不发证。定义本身不含颁发逻辑；
    条件写在 ``dashboard/badges.py``（课程完成复用 SC-31 口径，
    满分里程碑读评审库）。借鉴来源见 BORROW.md：Moodle 徽章与 Chamilo
    技能徽章都只借了“定义表 + 获奖记录表 + 按条件自动颁发”的设计，
    实现是自己写的，没有抄 GPL 代码。
    """

    class Kind(models.TextChoices):
        COURSE = "course", "课程完成"
        MILESTONE = "milestone", "里程碑"

    code = models.CharField("徽章编码", max_length=40, unique=True)
    name = models.CharField("徽章名", max_length=40)
    description = models.CharField("徽章文案", max_length=200, blank=True)
    icon = models.CharField("图标", max_length=16, blank=True)
    kind = models.CharField("类型", max_length=16, choices=Kind.choices, default=Kind.COURSE)
    is_active = models.BooleanField("启用", default=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        ordering = ("code",)
        verbose_name = "徽章定义"
        verbose_name_plural = "徽章定义"

    def __str__(self):
        return f"{self.code} · {self.name}"


class StudentBadge(models.Model):
    """学生获奖记录：一条记录 = 一个学生得了一枚徽章（0.15.0 第一批 O2 新增）。

    ``scope_key`` 是颁发幂等键：课程徽章取 ``library_item.course_key``，
    满分里程碑取固定值 ``perfect-score``（每人最多一枚，详情里记最早的
    那次满分作业）。``library_item`` 为空表示不关联课程（里程碑）。
    ``source`` 只有两种值：``sweep``（日常颁发）与 ``backfill``（历史补发）；
    补发只插记录，不改任何旧数据。
    """

    badge = models.ForeignKey(BadgeDefinition, on_delete=models.PROTECT, related_name="awards", verbose_name="徽章")
    student_id = models.CharField("学生标识", max_length=128)
    school_name = models.CharField("学校", max_length=120)
    library_item = models.ForeignKey(LibraryItem, on_delete=models.SET_NULL, null=True, blank=True, related_name="badge_awards", verbose_name="关联课程")
    scope_key = models.CharField("颁发范围键", max_length=120)
    detail = models.JSONField("获奖详情", default=dict, blank=True)
    awarded_at = models.DateTimeField("获得时间", auto_now_add=True)
    source = models.CharField("来源", max_length=16, default="sweep")

    class Meta:
        ordering = ("-awarded_at", "-id")
        verbose_name = "学生获奖记录"
        verbose_name_plural = "学生获奖记录"
        constraints = [
            models.UniqueConstraint(
                fields=("student_id", "school_name", "badge", "scope_key"),
                name="unique_student_badge_scope",
            )
        ]

    def __str__(self):
        return f"{self.student_id} · {self.badge.code} · {self.scope_key}"
# ==== 0.15.0 O2 徽章 end ====


# ==== v0.7.0 退回与补交流程 begin ====
class RedoAttempt(models.Model):
    """一次补做占用记录。

    TeacherFeedback 上的 redo_* 字段描述"老师允许补做几次"，
    本表记录"学生实际已经用掉第几次"。两者相减就是剩余次数。
    这样补做次数不会因为学生换机、清缓存或重复上传而被刷回来。
    """

    feedback = models.ForeignKey(
        TeacherFeedback,
        on_delete=models.CASCADE,
        related_name="redo_attempts",
        verbose_name="退回记录",
    )
    student = models.ForeignKey(
        "accounts.Profile",
        on_delete=models.SET_NULL,
        related_name="redo_attempts",
        null=True,
        blank=True,
        verbose_name="学生",
    )
    student_ref = models.CharField("学生标识", max_length=128, blank=True)
    school_name = models.CharField("学校", max_length=120, blank=True)
    student_name = models.CharField("学生", max_length=80, blank=True)
    assignment_key = models.CharField("作业标识", max_length=256, blank=True)
    learning_day_key = models.CharField("学习日", max_length=64, blank=True)
    attempt_no = models.PositiveSmallIntegerField("第几次补做")
    submission_id = models.CharField("补做提交编号", max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("feedback", "attempt_no"),
                name="unique_redo_attempt_no",
            )
        ]

    def __str__(self):
        return f"{self.student_name or self.student_ref} · 补做 #{self.attempt_no}"
# ==== v0.7.0 退回与补交流程 end ====


# ==== v0.7.2 错题已掌握 begin ====
class MasteredIssue(models.Model):
    """学生把错题本里的某一条标记成「已掌握」。

    v0.7.1 的这个标记只存在浏览器 localStorage 里，换机、清缓存、重装就全丢，
    学习档案也带不走。这里把它落到服务端，键与学生端错题本同一套算法：

    ``(student_ref, assignment_key, issue_key)`` 三件套唯一，
    ``issue_key`` 就是 receiver ``review_hub._topic_key()`` 的归一结果。

    安全边界：本表是「服务端只读原则」的唯一例外，只记录学生自己的标记，
    不反过来影响成绩、评审、提交等任何既有数据。
    """

    student_ref = models.CharField("学生标识", max_length=128, blank=True)
    school_name = models.CharField("学校", max_length=120, blank=True)
    student_name = models.CharField("学生", max_length=80, blank=True)
    assignment_key = models.CharField("作业标识", max_length=256)
    issue_key = models.CharField("错题键", max_length=256)
    issue_message = models.TextField("错题原文", blank=True)
    mastered_at = models.DateTimeField("标记时间")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-mastered_at", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("student_ref", "assignment_key", "issue_key"),
                name="unique_mastered_issue",
            )
        ]
        indexes = [
            models.Index(
                fields=("student_ref", "assignment_key"),
                name="mastered_issue_student_idx",
            )
        ]

    def __str__(self):
        return f"{self.student_name or self.student_ref} · {self.issue_key}"
# ==== v0.7.2 错题已掌握 end ====


# ==== v0.7.3 今日作业看板 begin ====
class BoardSetting(models.Model):
    """一份「作业 × 学习日」的看板属性：正式作业还是测试作业。

    为什么单独一张表
    ----------------
    看板的键不是 ``dashboard_assignment.id``——学生在客户端上报的是
    ``assignment_key``（他们本地那份 Markdown 的指纹），同一份作业每人一个，
    教师端没法靠主键把它们认成一份。看板因此按
    ``(作业名归并键, 学习日)`` 组织，键存在本表里。

    线上历史数据里混着大量测试提交（`测试`、`111`、`自检任务`、`E2E` 等），
    这些不能被当成正式作业去算应交人数，否则教师看到的永远是「几十人未交」。
    本表只记录分类与归档状态，**不改写任何提交、评审记录**：

    - ``kind=test`` 的看板默认不在看板页展示（可开关查看）；
    - ``archived=True`` 表示教师已确认归档，随时可恢复。
    """

    class Kind(models.TextChoices):
        FORMAL = "formal", "正式作业"
        TEST = "test", "测试作业"

    board_key = models.CharField("看板键", max_length=160, unique=True)
    board_label = models.CharField("看板名称", max_length=200, blank=True)
    kind = models.CharField("性质", max_length=8, choices=Kind.choices, default=Kind.TEST)
    archived = models.BooleanField("已归档", default=False)
    note = models.CharField("备注", max_length=240, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="board_settings", verbose_name="最后修改人",
    )
    updated_at = models.DateTimeField("最后修改时间", auto_now=True)

    class Meta:
        ordering = ("-updated_at",)
        verbose_name = "看板设置"
        verbose_name_plural = "看板设置"

    def __str__(self):
        return f"{self.board_label or self.board_key} · {self.get_kind_display()}"


class BoardStudent(models.Model):
    """看板名单上的一个人（即「应交」的分母）。

    名单必须能人工定死：学生端的提交只证明「交了」，证明不了「谁该交」。
    名单默认来自云端学习档案（谁领了这份作业），教师可以增删。
    """

    board_key = models.CharField("看板键", max_length=160, db_index=True)
    student_name = models.CharField("学生", max_length=80)
    school_name = models.CharField("学校", max_length=120, blank=True)
    is_active = models.BooleanField("在册", default=True)
    note = models.CharField("备注", max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("school_name", "student_name")
        constraints = [
            models.UniqueConstraint(fields=("board_key", "student_name"), name="unique_board_student")
        ]
        verbose_name = "看板名单"
        verbose_name_plural = "看板名单"

    def __str__(self):
        return f"{self.student_name}（{self.school_name or '未填学校'}）"


class StudentLeave(models.Model):
    """某天某人请假。请假的人不算「未交」。"""

    class Kind(models.TextChoices):
        PERSONAL = "personal", "事假"
        SICK = "sick", "病假"
        GUARD = "guard", "国护/公假"
        OTHER = "other", "其他"

    school_name = models.CharField("学校", max_length=120, blank=True)
    student_name = models.CharField("学生", max_length=80)
    leave_date = models.DateField("请假日期", db_index=True)
    kind = models.CharField("类型", max_length=16, choices=Kind.choices, default=Kind.PERSONAL)
    reason = models.CharField("说明", max_length=240, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="student_leaves", verbose_name="登记人",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-leave_date", "school_name", "student_name")
        constraints = [
            models.UniqueConstraint(
                fields=("school_name", "student_name", "leave_date"), name="unique_student_leave_day"
            )
        ]
        verbose_name = "请假登记"
        verbose_name_plural = "请假登记"

    def __str__(self):
        return f"{self.student_name} · {self.leave_date} · {self.get_kind_display()}"


class BoardDeadline(models.Model):
    """看板的截止时间。没登记时按当天 22:00 兜底，并在页面上标明是默认值。"""

    board_key = models.CharField("看板键", max_length=160, unique=True)
    due_at = models.DateTimeField("截止时间", null=True, blank=True)
    note = models.CharField("备注", max_length=240, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="board_deadlines", verbose_name="最后修改人",
    )
    updated_at = models.DateTimeField("最后修改时间", auto_now=True)

    class Meta:
        ordering = ("-updated_at",)
        verbose_name = "看板截止时间"
        verbose_name_plural = "看板截止时间"

    def __str__(self):
        return f"{self.board_key} · {self.due_at or '未设截止'}"


# ==== X12 个人截止时间 begin ====
# 冯思语交接包 04_新增文件（X12 补传 16 文件）里的两张表；字段定义与迁移
# 0020_student_deadlines 逐字段一致，makemigrations --check 应无漂移。


class StudentDeadlineChange(models.Model):
    """一次个人截止时间修改的审计记录。"""

    class Kind(models.TextChoices):
        ASSIGNMENT = "assignment", "发布作业"
        BOARD = "board", "今日看板"

    kind = models.CharField(max_length=16, choices=Kind.choices)
    target_key = models.CharField(max_length=255)
    school_name = models.CharField(max_length=120)
    student_name = models.CharField(max_length=120)
    old_deadline_at = models.DateTimeField(null=True)
    new_deadline_at = models.DateTimeField(null=True)
    reason = models.CharField(blank=True, max_length=240)
    created_at = models.DateTimeField(auto_now_add=True)
    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        ordering = ("-created_at", "-id")

    def __str__(self):
        return f"{self.school_name} · {self.student_name} · {self.kind} · {self.target_key}"


class StudentDeadline(models.Model):
    """一名学生在一份作业/看板上的个人截止时间。"""

    class Kind(models.TextChoices):
        ASSIGNMENT = "assignment", "发布作业"
        BOARD = "board", "今日看板"

    kind = models.CharField(max_length=16, choices=Kind.choices)
    target_key = models.CharField(max_length=255)
    school_name = models.CharField(max_length=120)
    student_name = models.CharField(max_length=120)
    deadline_at = models.DateTimeField("个人截止时间")
    reason = models.CharField(blank=True, max_length=240, verbose_name="修改原因")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("kind", "target_key", "school_name", "student_name"),
                name="unique_student_deadline",
            )
        ]

    def __str__(self):
        return f"{self.school_name} · {self.student_name} · {self.kind} · {self.target_key}"
# ==== X12 个人截止时间 end ====
# ==== v0.7.3 今日作业看板 end ====


class StudentPurgeLog(models.Model):
    """一次「开除并清除个人数据」的审计记录。

    删除本身不可撤销，所以必须留下：删了谁、删了多少行、谁删的、为什么、
    备份文件在哪。备份是一份 JSON，按表存了被删的原始行，误删时可以照着补回去。
    """

    student_name = models.CharField("学生", max_length=80, db_index=True)
    school_name = models.CharField("学校", max_length=120, blank=True)
    counts = models.JSONField("清除行数", default=dict, blank=True)
    backup_path = models.CharField("备份文件", max_length=400, blank=True)
    reason = models.CharField("原因", max_length=240, blank=True)
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="student_purges", verbose_name="操作人",
    )
    created_at = models.DateTimeField("操作时间", auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = "开除记录"
        verbose_name_plural = "开除记录"

    def __str__(self):
        return f"{self.student_name} · {self.created_at:%Y-%m-%d %H:%M}"


class AdminActionLog(models.Model):
    """管理员高危操作统一日志（SC-01b）。

    开除、账号修改、批量评分、发通知/发提醒成功执行后各记一条；
    只读账号的写拦截也记一条。只追加、不修改、不删除。
    """

    class Action(models.TextChoices):
        PURGE_STUDENT = "purge_student", "开除学生"
        ACCOUNT_CHANGE = "account_change", "账号修改"
        BATCH_GRADING = "batch_grading", "批量评分"
        SEND_NOTIFICATION = "send_notification", "发通知"
        REMINDER_SEND = "reminder_send", "发提醒"
        READONLY_WRITE_DENIED = "readonly_write_denied", "只读写拦截"

    action = models.CharField("操作", max_length=32, choices=Action.choices, db_index=True)
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="admin_action_logs", verbose_name="操作人",
    )
    target_label = models.CharField("对象", max_length=240, blank=True)
    reason = models.CharField("原因", max_length=240, blank=True)
    detail = models.JSONField("明细", default=dict, blank=True)
    ip_address = models.GenericIPAddressField("来源 IP", null=True, blank=True)
    created_at = models.DateTimeField("操作时间", auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = "管理员操作日志"
        verbose_name_plural = "管理员操作日志"
        indexes = [
            models.Index(fields=("action", "created_at"), name="admin_log_action_idx"),
        ]

    def __str__(self):
        return f"{self.get_action_display()} · {self.target_label} · {self.created_at:%Y-%m-%d %H:%M}"


class GroupRoster(models.Model):
    """微信群成员名单（prof-batch2 第 7 项·离群比对）。

    只列候选、不删人：这张表是比对的输入（群里都有谁），离群/未登记/
    提醒候选由 compare_group_roster 命令现算。同一名字在不同学校算两个人。
    status（prof-20261208 I06）：在学 active / 暂停 paused / 已退出 exited。
    exited 的行不参与比对（比对命令直接跳过），30 天无动态的只进移出候选表、
    报老师逐人确认，永不自动删。
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "在学"
        PAUSED = "paused", "暂停"
        EXITED = "exited", "已退出"

    group_name = models.CharField("群名", max_length=120, db_index=True)
    school_name = models.CharField("学校", max_length=120, db_index=True)
    student_name = models.CharField("姓名", max_length=80, db_index=True)
    source = models.CharField("来源", max_length=120, blank=True)
    spoken_evidence = models.CharField("群发言证据", max_length=240, blank=True)
    status = models.CharField("在学状态", max_length=16, choices=Status.choices,
                              default=Status.ACTIVE, db_index=True)
    imported_at = models.DateTimeField("导入时间", auto_now_add=True)

    class Meta:
        ordering = ("group_name", "school_name", "student_name")
        verbose_name = "群成员名单"
        verbose_name_plural = "群成员名单"
        unique_together = (("group_name", "school_name", "student_name"),)
        indexes = [
            models.Index(fields=("school_name", "student_name"), name="roster_identity_idx"),
        ]

    def __str__(self):
        return f"{self.group_name} · {self.school_name} · {self.student_name}"


class ReminderDismissal(models.Model):
    """提醒关闭记录（prof-batch2 第 6 项）。

    同一提醒 24 小时内不重复弹：关闭时记一条，提醒接口按
    （学校、姓名、提醒类型）查最近 24 小时有没有关闭记录。
    """

    school_name = models.CharField("学校", max_length=120, db_index=True)
    student_name = models.CharField("姓名", max_length=80, db_index=True)
    reminder_kind = models.CharField("提醒类型", max_length=40, db_index=True)
    dismissed_at = models.DateTimeField("关闭时间", auto_now_add=True)

    class Meta:
        ordering = ("-dismissed_at", "-id")
        verbose_name = "提醒关闭记录"
        verbose_name_plural = "提醒关闭记录"
        indexes = [
            models.Index(fields=("school_name", "student_name", "reminder_kind"), name="dismissal_owner_idx"),
        ]

    def __str__(self):
        return f"{self.school_name} · {self.student_name} · {self.reminder_kind}"


class ReminderSendLog(models.Model):
    """提醒发送记录（prof-20261208 I09：发送结果入库 + 日报统计）。

    每天 21:30 前 record_daily_reminders 为每人写一条 due 行（应发）；
    学生打开横幅时 student_reminders 写 shown 行，被 24h 抑制时写
    suppressed 行；微信版发送失败写 failed 行。每个 (学生、类型、
    数据日期、状态）只一行：只插不改，命令与接口没有先后依赖。
    日报 reminders_today 从这张表按日统计；表不存在时 digest 降级
    为 0 + 说明，不报错。
    """

    class Status(models.TextChoices):
        DUE = "due", "应发"
        SHOWN = "shown", "已展示"
        SUPPRESSED = "suppressed", "被抑制"
        FAILED = "failed", "发送失败"

    school_name = models.CharField("学校", max_length=120, db_index=True)
    student_name = models.CharField("姓名", max_length=80, db_index=True)
    reminder_kind = models.CharField("提醒类型", max_length=40, db_index=True)
    status = models.CharField("状态", max_length=16, choices=Status.choices,
                              default=Status.DUE, db_index=True)
    data_date = models.DateField("数据日期", db_index=True)
    message = models.TextField("提醒文案", blank=True)
    created_at = models.DateTimeField("记录时间", auto_now_add=True)

    class Meta:
        ordering = ("-data_date", "-created_at", "-id")
        verbose_name = "提醒发送记录"
        verbose_name_plural = "提醒发送记录"
        indexes = [
            models.Index(fields=("school_name", "student_name", "reminder_kind", "data_date"),
                         name="reminder_send_owner_idx"),
        ]

    def __str__(self):
        return f"{self.school_name} · {self.student_name} · {self.reminder_kind} · {self.status}"

# ==== 0.15.0 摄像头监测（C 轨） begin ====
# 证据照片本身不在 Django 库里：索引行与照片文件由 receiver 的
# watch_evidence.db + watch_evidence/ 目录持有，Django 只读复核。
# 本节两张表只记“谁看了谁的照片”（审计）与“谁被豁免”（教师豁免通道）。


class WatchEvidenceAuditLog(models.Model):
    """一次监测相关的审计记录：看照片 / 豁免 / 取消豁免 / 改开关。"""

    class Action(models.TextChoices):
        VIEW = "view", "查看照片"
        EXEMPT = "exempt", "豁免学生"
        UNEXEMPT = "unexempt", "取消豁免"
        SETTINGS = "settings", "修改监测开关"

    action = models.CharField("动作", max_length=16, choices=Action.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="watch_audit_logs", verbose_name="操作人",
    )
    student_id = models.CharField("被查看/被豁免的学生标识", max_length=128, db_index=True)
    session_id = models.CharField("学习会话", max_length=128, blank=True)
    evidence_id = models.IntegerField("证据行 id", null=True, blank=True)
    detail = models.CharField("说明", max_length=240, blank=True)
    created_at = models.DateTimeField("操作时间", auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = "摄像头监测审计记录"
        verbose_name_plural = "摄像头监测审计记录"

    def __str__(self):
        return f"{self.actor} · {self.get_action_display()} · {self.student_id}"


class WatchExemption(models.Model):
    """教师豁免通道：对单个学生关监测（无摄像头 / 权限被拒等情况）。

    豁免后该学生的观看时长按原有心跳规则计入门禁，不再要求监测证据。
    豁免本身记审计日志；停用（active=False）即恢复监测要求。
    """

    student_id = models.CharField("学生标识", max_length=128, db_index=True)
    school_name = models.CharField("学校", max_length=120, blank=True)
    reason = models.CharField("豁免原因", max_length=240)
    active = models.BooleanField("生效中", default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="watch_exemptions", verbose_name="操作人",
    )
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("最后修改时间", auto_now=True)

    class Meta:
        ordering = ("-updated_at", "-id")
        constraints = [
            models.UniqueConstraint(fields=("student_id",), name="unique_watch_exemption_student")
        ]
        verbose_name = "摄像头监测豁免"
        verbose_name_plural = "摄像头监测豁免"

    def __str__(self):
        return f"{self.student_id}（{self.school_name or '未填学校'}）· {'生效' if self.active else '已停用'}"
# ==== 0.15.0 摄像头监测（C 轨） end ====

# ==== 0.15.0 L5 生生互评 begin ====
class PeerReviewConfig(models.Model):
    """一份作业的互评开关与规则（0.15.0 L5 新增）。

    只新增：OneToOne 挂在 Assignment 上，不改 Assignment 任何字段。
    教师发布作业时通过互评配置接口新建/更新本行，才算把这份作业设为
    互评作业；没有本行的作业（全部历史作业）终审流程一点不动。
    reviews_per_student：每人评几份（默认 2，分配时按同组循环取）。
    flag_threshold：互评分与教师终审分的百分制绝对分差达到该值即标 flag
    （默认 30，staging 暂定规则，落盘/产品方可调，见 DESIGN.md）。
    """

    assignment = models.OneToOneField(Assignment, on_delete=models.CASCADE, related_name="peer_review_config", verbose_name="作业")
    enabled = models.BooleanField("启用互评", default=True)
    reviews_per_student = models.PositiveSmallIntegerField("每人评几份", default=2)
    flag_threshold = models.PositiveSmallIntegerField("放水标旗阈值（百分制分差）", default=30)
    allocated_at = models.DateTimeField("最近一次分配时间", null=True, blank=True)
    allocated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="peer_review_allocations", verbose_name="分配人")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = "互评配置"
        verbose_name_plural = "互评配置"

    def __str__(self):
        return f"{self.assignment.assignment_id} · 互评{'开' if self.enabled else '关'}"


class PeerReviewAssignment(models.Model):
    """一条互评分配：谁评谁的哪份提交（0.15.0 L5 新增）。

    匿名性：被评人只以 target_review_record_id 锚定评审库里的那行提交；
    学生侧接口一律不返回被评人姓名/标识，教师侧参考视图才展示真名。
    target_student_id / target_school_name 只存库内、不下发给互评人。
    peer_score_percent：互评百分制分（按 rubric 分项合计折算，无量表时
    直接取学生交的总分）；rubric_scores 存分项原样。
    flagged：提交时若已有教师终审分且分差达阈值即标 True；教师终审在
    互评之后才出时，教师参考视图读取时按同一规则刷新本字段（只写本表，
    不碰 SubmissionFeedback 的任何流程与字段）。
    """

    class Status(models.TextChoices):
        PENDING = "pending", "待批改"
        SUBMITTED = "submitted", "已提交"

    config = models.ForeignKey(PeerReviewConfig, on_delete=models.CASCADE, related_name="review_assignments", verbose_name="互评配置")
    reviewer_student_id = models.CharField("互评人", max_length=128)
    reviewer_school_name = models.CharField("互评人学校", max_length=120)
    target_review_record_id = models.PositiveBigIntegerField("被评提交评审记录 ID", db_index=True)
    target_student_id = models.CharField("被评学生", max_length=128)
    target_school_name = models.CharField("被评学生学校", max_length=120)
    target_submission_id = models.CharField("被评提交编号", max_length=128, blank=True)
    status = models.CharField("状态", max_length=16, choices=Status.choices, default=Status.PENDING)
    rubric_scores = models.JSONField("互评分项得分", default=list, blank=True)
    peer_score_percent = models.FloatField("互评百分制分", null=True, blank=True)
    comment = models.TextField("互评评语", blank=True)
    flagged = models.BooleanField("分差过大标旗", default=False)
    flag_reason = models.CharField("标旗原因", max_length=240, blank=True)
    submitted_at = models.DateTimeField("提交时间", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = "互评分配"
        verbose_name_plural = "互评分配"
        constraints = [
            models.UniqueConstraint(
                fields=("config", "reviewer_student_id", "reviewer_school_name", "target_review_record_id"),
                name="unique_peer_review_target",
            )
        ]
        indexes = [
            models.Index(fields=("reviewer_student_id", "reviewer_school_name"), name="peer_review_reviewer_idx"),
            models.Index(fields=("config", "status"), name="peer_review_config_status_idx"),
        ]

    def __str__(self):
        return f"{self.reviewer_student_id} 评 #{self.target_review_record_id} · {self.get_status_display()}"
# ==== 0.15.0 L5 生生互评 end ====
# ==== 0.15.0 L6 成绩构成公示 begin ====
class GradeWeight(models.Model):
    """一门课的成绩构成权重（0.15.0 L6 新增）。

    一行 = 一个 LibraryItem 课程包的三项权重（视频完成 / 作业提交 /
    教师终审）。权重数字是教师 / 管理员填的数据，代码里绝不硬编码任何
    一门课的权重；权重未配置的课，学生端只显示单项分、不显示总分。
    三项每项 0~100 的整数、和必须为 100（clean() 与 save() 共用
    ``grade_composition.validate_weights`` 校验，口径唯一）。
    调整留痕：每次写入把新权重追加进 change_history（时间 / 操作人 /
    三项权重 / create 或 update），updated_by / updated_at 同步更新。
    library_item 一对一：一门课最多一行权重；删课时 PROTECT 拦住，
    权重配置不会因删课悄悄消失。
    """

    library_item = models.OneToOneField(LibraryItem, on_delete=models.PROTECT, related_name="grade_weight", verbose_name="课程包")
    video_weight = models.PositiveSmallIntegerField("视频完成权重(%)", default=0)
    submission_weight = models.PositiveSmallIntegerField("作业提交权重(%)", default=0)
    teacher_weight = models.PositiveSmallIntegerField("教师终审权重(%)", default=0)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="grade_weight_updates", verbose_name="最后修改人")
    change_history = models.JSONField("权重调整记录", default=list, blank=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("最后修改时间", auto_now=True)

    class Meta:
        ordering = ("library_item__course_key",)
        verbose_name = "成绩构成权重"
        verbose_name_plural = "成绩构成权重"

    def clean(self):
        from django.core.exceptions import ValidationError as DjangoValidationError

        from .grade_composition import WeightValidationError, validate_weights

        try:
            validate_weights(self.video_weight, self.submission_weight, self.teacher_weight)
        except WeightValidationError as exc:
            raise DjangoValidationError(str(exc)) from exc

    def save(self, *args, **kwargs):
        self.full_clean(exclude=("library_item",), validate_unique=False)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.library_item.course_key} · {self.video_weight}/{self.submission_weight}/{self.teacher_weight}"
# ==== 0.15.0 L6 成绩构成公示 end ====
