# -*- coding: utf-8 -*-
"""重算历史最终成绩（v0.7.2 分数口径归一的配套修复）。

背景
----
v0.7.2 之前 ``grading._composite`` 直接拿 ``review_results.score``（原始分）
和教师分（百分制）加权，满分为 50 分的卷子会把 40 分当 40 而不是 80，
最终分被系统性压低。代码已修（``_composite`` 现在先折算百分制），但
``TeacherFeedback.final_score`` 是落库字段，修复只对**新评分**生效，
历史行仍是错的旧值。本命令用来把这些行按新口径重算一遍。

安全设计
--------
- **默认 dry-run**：只打印将要改的行，一个字节都不写；必须显式加
  ``--apply`` 才写库（整体包在一个事务里）。
- 只处理 ``final_score`` 非空、且满分不为 100 的行 —— 满分 100 的行
  重算结果与旧值必然相同，没有意义，直接跳过并计数。
- 满分为空 / 0 / 负数（脏数据，无法折算）的行跳过并计数，不猜。
- ``--school`` 可按学校精确过滤，避免误伤。
- 公式直接复用 ``grading._composite``，不在这里复制第二份。

用法
----
    # 1. 先看会改哪些行（不写库）
    python manage.py recompute_final_scores

    # 2. 只看某所学校
    python manage.py recompute_final_scores --school 示例学校

    # 3. 确认无误后落库
    python manage.py recompute_final_scores --apply

预期输出（每行一条待改记录 + 末尾汇总）::

    [预览] feedback #12 | 示例学校 / 张三 | 光学作业 | 旧 64.0 -> 新 80.0 | max_score 50.0
    扫描 3 行：待改 1 行，已一致 0 行，跳过 满分100 1 行 / 满分无效 1 行 / 找不到评审记录 0 行 / 无可用分数 0 行
    这是预览，未写任何数据；确认无误后加 --apply 落库。

加 ``--apply`` 后同一行前缀变成 ``[写入]``，末尾汇总变成 "已写入 N 行"。
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from dashboard import grading
from dashboard.models import TeacherFeedback
from dashboard.review_repository import ReviewDataError, get_record


class Command(BaseCommand):
    help = "按 v0.7.2 的百分制口径重算历史最终成绩（默认只预览，加 --apply 才写库）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="真正写库；不加时只打印将要修改的行（dry-run）",
        )
        parser.add_argument(
            "--school",
            default="",
            help="只处理指定学校（与 TeacherFeedback.school_name 精确匹配）",
        )

    def handle(self, *args, **options):
        apply_changes = bool(options.get("apply"))
        school_name = str(options.get("school") or "").strip()
        review_db = settings.REVIEW_DATABASE_PATH

        # 评审库读不到时整条命令没有意义，先探活，避免刷一屏"跳过"。
        try:
            get_record(review_db, 0)
        except ReviewDataError as error:
            raise CommandError(f"评审库不可读（{error.code}）：{review_db}") from error

        queryset = TeacherFeedback.objects.exclude(final_score=None).order_by("id")
        if school_name:
            queryset = queryset.filter(school_name=school_name)

        counters = {
            "scanned": 0,
            "planned": 0,
            "unchanged": 0,
            "skipped_full_credit": 0,
            "skipped_bad_max_score": 0,
            "skipped_no_record": 0,
            "skipped_no_score": 0,
        }
        pending: list[TeacherFeedback] = []
        prefix = "[写入]" if apply_changes else "[预览]"

        for feedback in queryset.iterator():
            counters["scanned"] += 1
            record = self._review_record_of(feedback, review_db)
            if record is None:
                counters["skipped_no_record"] += 1
                continue

            max_score = self._as_float(record.max_score)
            if max_score is None or max_score <= 0:
                counters["skipped_bad_max_score"] += 1
                continue
            if abs(max_score - 100.0) < 1e-9:
                # 满分 100 的行重算结果必然与旧值相同，跳过。
                counters["skipped_full_credit"] += 1
                continue

            new_score = grading._composite(
                record.score,
                feedback.teacher_score,
                feedback.ai_weight_percent,
                max_score=max_score,
            )
            if new_score is None:
                counters["skipped_no_score"] += 1
                continue
            if abs(float(new_score) - float(feedback.final_score)) < 1e-9:
                counters["unchanged"] += 1
                continue

            self.stdout.write(
                "%s feedback #%s | %s / %s | %s | 旧 %s -> 新 %s | max_score %s" % (
                    prefix,
                    feedback.pk,
                    feedback.school_name or "-",
                    feedback.student_name or "-",
                    feedback.assignment_name or "-",
                    feedback.final_score,
                    new_score,
                    max_score,
                )
            )
            feedback.final_score = float(new_score)
            pending.append(feedback)
            counters["planned"] += 1

        if apply_changes and pending:
            with transaction.atomic():
                TeacherFeedback.objects.bulk_update(pending, ["final_score"])

        self.stdout.write(
            "扫描 {scanned} 行：待改 {planned} 行，已一致 {unchanged} 行，"
            "跳过 满分100 {skipped_full_credit} 行 / 满分无效 {skipped_bad_max_score} 行 / "
            "找不到评审记录 {skipped_no_record} 行 / 无可用分数 {skipped_no_score} 行".format(**counters)
        )
        if apply_changes:
            self.stdout.write(f"已写入 {counters['planned']} 行。")
        elif counters["planned"]:
            self.stdout.write("这是预览，未写任何数据；确认无误后加 --apply 落库。")
        else:
            self.stdout.write("没有需要重算的行。")

    def _review_record_of(self, feedback, review_db):
        """按 review_record_id 取评审记录；取不到返回 None。"""
        if not feedback.review_record_id:
            return None
        try:
            return get_record(review_db, int(feedback.review_record_id))
        except (ReviewDataError, TypeError, ValueError):
            return None

    @staticmethod
    def _as_float(value):
        """满分可能是文本型的脏数据；统一转 float，非法返回 None。"""
        if value is None:
            return None
        try:
            return float(str(value).strip())
        except (TypeError, ValueError):
            return None
