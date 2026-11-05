"""排期 + 计划 + 补时 + 批改的视图模块。

从 views.py 拆出（054-059 的排期/计划/补时/批改代码），降低主文件体积。
URL 路由保持 `views.xxx` 不变，本模块通过 views.py 的 `from .views_schedule import *` 导出。

⚠️ 兼容纪律：本模块所有接口的请求/响应格式与拆分前完全一致，
   旧客户端（0.8.x / 0.9.0）上传路径不受影响。
"""
import csv
import json
import logging
import sqlite3
from datetime import date as _date
from datetime import datetime, time, timedelta, timezone

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone as tz
from django.views.decorators.http import require_GET, require_POST

from accounts.models import Profile
from dashboard.models import (
    Assignment,
    BoardStudent,
    BoardSetting,
    StudentNotification,
    TeacherFeedback,
)
from dashboard import (
    audience,
    grading,
    notifications,
    plan_store,
    resubmit_store,
    schedule_ai,
    schedule_board,
    schedule_planner,
    schedule_store,
)
from dashboard import notifications as notification_center  # noqa: E402
from dashboard.access import roles_required
from dashboard.api_response import json_body as _json_body  # noqa: E402

# 拆分后本模块独立使用 _json_body（定义已移到 api_response，避免循环导入）。

logger = logging.getLogger("dashboard")
def _schedule_roster() -> list[dict]:
    """名单 = 所有在册看板学生，按（学校，姓名）去重；同一人在多个看板只算一次。"""
    rows = BoardStudent.objects.filter(is_active=True).values("student_name", "school_name")
    roster: dict[tuple[str, str], dict] = {}
    for row in rows:
        name = str(row["student_name"] or "").strip()
        school = str(row["school_name"] or "").strip()
        if not name:
            continue
        key = schedule_board.roster_key(school, name)
        item = roster.setdefault(key, {"student_name": name, "school_name": school, "board_count": 0})
        item["board_count"] += 1
    return list(roster.values())


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_schedules(request):
    """课表汇总：上传率、未确认名单、空闲时间矩阵、导出。"""
    database = settings.REVIEW_DATABASE_PATH
    try:
        schedule_store.init_tables(database)
        schedules = schedule_store.list_schedules(database)
    except (OSError, sqlite3.Error) as exc:
        schedules = []
        messages.error(request, f"课表数据暂不可用：{exc}")

    if request.GET.get("format") == "csv":
        rows = schedule_board.export_rows(schedules)
        body = "\ufeff" + schedule_board.to_csv(rows)
        response = HttpResponse(body, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="schedules.csv"'
        return response

    try:
        week = max(1, min(60, int(request.GET.get("week") or 1)))
    except (TypeError, ValueError):
        week = 1
    roster = _schedule_roster()
    overview = schedule_board.build_overview(roster, schedules, week=week)

    # 报备是学生自己做的、不需要审批，老师不会收到任何通知；
    # 所以课表页必须主动显示「谁这几天不在」，否则请假在老师那边等于没发生。
    absences_by_student: dict[tuple[str, str], list[dict]] = {}
    try:
        plan_store.init_absence_tables(database)
        for record in plan_store.recent_absences(database):
            key = (str(record.get("school_name") or ""), str(record.get("student_name") or ""))
            absences_by_student.setdefault(key, []).append(record)
    except (OSError, sqlite3.Error):
        absences_by_student = {}
    for row in list(overview.get("confirmed") or []) + list(overview.get("unconfirmed") or []):
        row["absences"] = absences_by_student.get(
            (str(row.get("school_name") or ""), str(row.get("student_name") or "")), []
        )

    selected = str(request.GET.get("student") or "").strip()
    detail = None
    if selected:
        for item in schedules:
            if item["student_name"] == selected or f"{item['school_name']}·{item['student_name']}" == selected:
                payload = item.get("payload") or {}
                detail = {
                    "student_name": item["student_name"],
                    "school_name": item["school_name"],
                    "revision": item["revision"],
                    "confirmed_at": item["confirmed_at"],
                    "semester": payload.get("semester") or {},
                    "preferences": payload.get("preferences") or {},
                    "entry_count": len(payload.get("entries") or []),
                    "entries": [
                        {
                            **entry,
                            "weekday_label": schedule_board.WEEKDAY_LABELS.get(int(entry.get("weekday") or 0), "?"),
                        }
                        for entry in (payload.get("entries") or []) if isinstance(entry, dict)
                    ],
                    "unavailable": payload.get("unavailable") or [],
                    # 课表照片凭证：教师核对真实性用。
                    "evidence": schedule_store.list_evidence(
                        database, student_name=item["student_name"], school_name=item["school_name"],
                    ),
                }
                # 申报 vs 照片凭证 交叉核对（启发式为主，AI 升级；失败不挡页面）
                try:
                    from dashboard import schedule_verify
                    texts = [ev.get("extracted_text") or "" for ev in detail["evidence"]]
                    detail["verify"] = schedule_verify.verify(detail["entries"], texts)
                except Exception:
                    detail["verify"] = {"verdict": "无法核对", "mismatches": [], "source": "none"}
                break
        if detail is None:
            messages.warning(request, "没有找到这位学生的已确认课表。")

    return render(request, "dashboard/teacher_schedules.html", {
        "overview": overview,
        "detail": detail,
        "week": week,
        "state": "schedules",
    })


def _parse_task_lines(text: str) -> list[dict]:
    """一行一个任务：「标题 | 分钟 | 截止日(可空) | 优先级(可空)」。

    用竖线而不是逗号，是因为标题里经常有逗号；教师也从 Excel 复制得来。
    """
    tasks: list[dict] = []
    for index, line in enumerate(str(text or "").splitlines(), start=1):
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        parts = [part.strip() for part in raw.replace("｜", "|").split("|")]
        title = parts[0]
        if not title:
            continue
        try:
            minutes = int(parts[1]) if len(parts) > 1 and parts[1] else 30
        except ValueError:
            minutes = 30
        deadline = parts[2] if len(parts) > 2 else ""
        try:
            priority = int(parts[3]) if len(parts) > 3 and parts[3] else 50
        except ValueError:
            priority = 50
        tasks.append({
            "task_id": f"t{index}",
            "title": title[:80],
            "minutes": max(5, min(600, minutes)),
            "deadline": deadline if len(deadline) == 10 else "",
            "priority": priority,
        })
    return tasks


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_plan_preview(request):
    """统一定量排期预览：任务量相同，排到各自的空闲时段。

    这一页只算、不发布：结果不写库、不下发学生，教师确认方案后才进下一步。
    """
    database = settings.REVIEW_DATABASE_PATH
    try:
        schedule_store.init_tables(database)
        schedules = schedule_store.list_schedules(database)
    except (OSError, sqlite3.Error) as exc:
        schedules = []
        messages.error(request, f"课表数据暂不可用：{exc}")

    form = {
        "tasks_text": "视频一 | 60 | \n视频二 | 90 | ",
        "start_date": "",
        "days": "7",
        "daily_max_minutes": "90",
        "max_chunk": "60",
        "split": "1",
        "week": "1",
        "scope_school": "",
        "plan_title": "",
        "engine": "rule",
    }
    # 可选的分配对象：已经确认过课表的学生（含学校），教师勾选后才参与分配。
    candidates = [
        {
            "student_name": str(item.get("student_name") or ""),
            "school_name": str(item.get("school_name") or ""),
            "revision": int(item.get("revision") or 0),
            "entry_count": len((item.get("payload") or {}).get("entries") or []),
            # 教师在勾人之前就要看到「这个学生晚上效率高 / 周三下午有社团」，
            # 否则只能先排一遍再从结果里猜为什么这么排。
            "preference": schedule_board.preference_summary(item.get("payload") or {}),
        }
        for item in schedules
    ]
    schools = sorted({item["school_name"] for item in candidates if item["school_name"]})
    selected_keys: list[str] = [
        f"{item['school_name']}||{item['student_name']}" for item in candidates
    ]
    source_assignment = None
    missing_schedule_names: list[str] = []
    recipient_keys: set[str] = set()
    def identity_for(school: str, name: str) -> str:
        return schedule_store.identity_key(name, school)
    assignment_id = str(request.GET.get("assignment") or request.POST.get("assignment") or "").strip()
    if assignment_id:
        source_assignment = Assignment.objects.filter(pk=assignment_id).first() if assignment_id.isdigit() else None
        if source_assignment is None:
            messages.error(request, "来源作业不存在，请从发布向导重新进入排期。")
        else:
            recipients = audience.resolve_for_assignment(source_assignment)["students"]
            recipient_keys = {
                identity_for(str(item.school_name or ""), str(item.student_name or ""))
                for item in recipients
            }
            selected_keys = [
                f"{item['school_name']}||{item['student_name']}" for item in candidates
                if identity_for(item["school_name"], item["student_name"]) in recipient_keys
            ]
            available = {
                identity_for(item["school_name"], item["student_name"]) for item in candidates
            }
            missing_schedule_names = [
                str(item.student_name or item.user.get_username()) for item in recipients
                if identity_for(str(item.school_name or ""), str(item.student_name or "")) not in available
            ]
            if request.method == "GET":
                estimated_minutes = max(15, min(600,
                    (int(source_assignment.min_learning_seconds or 0) + 59) // 60
                    + 20))  # 作答窗口默认 20 分钟；教师仍可在预览页调整任务时长。
                deadline = tz.localtime(source_assignment.deadline_at).date().isoformat() if source_assignment.deadline_at else ""
                opens_date = tz.localtime(source_assignment.opens_at).date() if source_assignment.opens_at else tz.localdate()
                start_date = max(tz.localdate(), opens_date).isoformat()
                form.update({
                    "tasks_text": f"{source_assignment.title} | {estimated_minutes} | {deadline}",
                    "scope_school": str(source_assignment.school_name or ""),
                    "plan_title": str(source_assignment.title or ""),
                    "start_date": start_date,
                })
    plans: list[dict] = []
    skipped: list[dict] = []
    errors: list[str] = []
    if assignment_id and source_assignment is None:
        errors.append("来源作业不存在，不能按该作业排期。")
    engine_used = "rule"
    ai_model = ""
    engine_note = ""

    if request.method == "POST":
        form.update({key: str(request.POST.get(key) or "").strip() for key in form})
        raw_keys = request.POST.getlist("scope_student")
        if raw_keys:
            selected_keys = [str(key) for key in raw_keys]
        else:
            selected_keys = []
        scope_school = form["scope_school"]
        chosen = {
            (school, name) for school, name in
            (key.split("||", 1) if "||" in key else ("", key) for key in selected_keys)
        }
        if source_assignment and not {identity_for(school, name) for school, name in chosen}.issubset(recipient_keys):
            errors.append("所选学生超出来源作业的目标名单，请重新核对。")
        scoped = [
            item for item in candidates
            if (item["school_name"], item["student_name"]) in chosen
            and (not scope_school or item["school_name"] == scope_school)
            and (not source_assignment or identity_for(item["school_name"], item["student_name"]) in recipient_keys)
        ]
        tasks = _parse_task_lines(form["tasks_text"])
        if not tasks:
            errors.append("至少写一个任务，格式：标题 | 分钟 | 截止日。")
        try:
            days = max(1, min(14, int(form["days"] or 7)))
            daily_max = max(15, min(600, int(form["daily_max_minutes"] or 90)))
            max_chunk = max(15, min(240, int(form["max_chunk"] or 60)))
            week = max(1, min(60, int(form["week"] or 1)))
        except ValueError:
            errors.append("天数、每日上限、单段上限、周次必须是数字。")
            days, daily_max, max_chunk, week = 7, 90, 60, 1
        if not scoped:
            errors.append("请先勾选要分配的学生（可先按学校筛选再全选）。")
        if not errors:
            schedule_by_key = {
                (str(item.get("school_name") or ""), str(item.get("student_name") or "")): item
                for item in schedules
            }
            window = {
                "start_date": form["start_date"] or "2026-11-02",
                "days": days, "week": week,
                "daily_max_minutes": daily_max, "max_chunk": max_chunk,
            }
            eligible: list[dict] = []
            for candidate in scoped:
                item = schedule_by_key.get((candidate["school_name"], candidate["student_name"]))
                if not item:
                    continue
                payload = item.get("payload") or {}
                if not payload.get("entries"):
                    skipped.append({"student_name": candidate["student_name"],
                                    "reason": "课表里没有课程，无法排期"})
                    continue
                eligible.append({
                    "school_name": str(item.get("school_name") or ""),
                    "student_name": str(item.get("student_name") or ""),
                    "revision": int(item.get("revision") or 0),
                    "schedule": payload,
                })
            if window["start_date"] == "2026-11-02" and not form["start_date"]:
                # 没填开始日期就取第一个学生的学期起点，避免硬编码的日期混进方案。
                window["start_date"] = str(
                    (eligible[0]["schedule"].get("semester") or {}).get("start_date") or ""
                ) or window["start_date"]

            # 智能模式：模型只决定「谁在哪天做哪个任务」，具体时段仍由规则引擎落。
            if form.get("engine") == "ai":
                try:
                    ai_result = schedule_ai.propose(
                        students=eligible, tasks=tasks, window=window,
                    )
                except schedule_ai.AiUnavailable as exc:
                    engine_note = f"云端模型没有给出可用方案（{exc}），已改用规则引擎。"
                else:
                    plans = ai_result["plans"]
                    engine_used = "ai"
                    ai_model = ai_result.get("model") or ""

            if not plans:
                for student in eligible:
                    plan = schedule_planner.build_plan(
                        schedule=student["schedule"], tasks=tasks, week=week,
                        options={
                            "start_date": window["start_date"], "days": days,
                            "daily_max_minutes": daily_max, "max_chunk": max_chunk,
                            "split": form["split"] == "1",
                        },
                    )
                    plans.append({
                        "student_name": student["student_name"],
                        "school_name": student["school_name"],
                        "revision": student["revision"],
                        "plan": plan,
                    })
            if not schedules:
                errors.append("还没有学生上传确认课表，无法排期。")
            if plans and request.POST.get("action") == "save":
                # 保存的是「方案」，不是「发布」：学生此时还看不到。
                try:
                    plan_store.init_tables(database)
                    batch = plan_store.create_batch(
                        database,
                        title=form.get("plan_title") or f"第 {week} 周任务",
                        week=week,
                        start_date=form["start_date"] or "",
                        options={
                            "days": days, "daily_max_minutes": daily_max,
                            "max_chunk": max_chunk, "split": form["split"] == "1",
                            # 记录这次分配覆盖了谁：发布后通知与追责都以这份名单为准。
                            "scope": {
                                "type": "selected",
                                "students": [
                                    {"school_name": entry["school_name"],
                                     "student_name": entry["student_name"]}
                                    for entry in plans
                                ],
                                "requested": len(scoped),
                            },
                            "source_assignment_id": source_assignment.pk if source_assignment else None,
                            "source_assignment_key": source_assignment.assignment_id if source_assignment else "",
                        },
                        created_by=request.user.get_username(),
                        plans=plans,
                    )
                except (plan_store.PlanError, OSError, sqlite3.Error) as exc:
                    errors.append(f"保存方案失败：{exc}")
                else:
                    messages.success(request, "方案已保存为草稿，确认无误后到「排期方案」里发布。")
                    return redirect("teacher-plans")

    return render(request, "dashboard/teacher_plan_preview.html", {
        "schedules": schedules,
        "candidates": candidates,
        "schools": schools,
        "selected_keys": selected_keys,
        "plans": plans,
        "skipped": skipped,
        "errors": errors,
        "form": form,
        "engine_used": engine_used,
        "ai_model": ai_model,
        "engine_note": engine_note,
        "ai_configured": schedule_ai.is_configured(),
        "state": "plan",
        "source_assignment": source_assignment,
        "missing_schedule_names": missing_schedule_names,
    })


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_plans(request):
    """排期方案列表：草稿可发布，发布后学生端可见。"""
    database = settings.REVIEW_DATABASE_PATH
    try:
        plan_store.init_tables(database)
        # 打开方案页时顺手把过了时间还没做的项标成「未完成」，教师看到的进度才是真的。
        plan_store.sweep_overdue(database)
        batches = plan_store.list_batches(database)
    except (OSError, sqlite3.Error) as exc:
        batches = []
        messages.error(request, f"方案数据暂不可用：{exc}")
    selected = str(request.GET.get("batch") or "").strip()
    detail = None
    if selected:
        try:
            detail = plan_store.get_batch(database, selected)
            if detail:
                grouped: dict[tuple[str, str], dict] = {}
                for item in plan_store.items_for_batch(database, selected):
                    key = (item["school_name"], item["student_name"])
                    bucket = grouped.setdefault(key, {
                        "student_name": item["student_name"],
                        "school_name": item["school_name"],
                        "items": [],
                    })
                    bucket["items"].append(item)
                detail["groups"] = list(grouped.values())
        except (OSError, sqlite3.Error) as exc:
            messages.error(request, f"读取方案失败：{exc}")
    return render(request, "dashboard/teacher_plans.html", {
        "batches": batches,
        "detail": detail,
        "state": "plans",
    })


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_plan_item_update(request, batch_id, item_id):
    """教师微调单条计划项的时间：要同时过「同批次不重叠」和「不撞课表」两关。"""
    database = settings.REVIEW_DATABASE_PATH
    plan_date = str(request.POST.get("plan_date") or "").strip()
    start = str(request.POST.get("start") or "").strip()
    end = str(request.POST.get("end") or "").strip()
    try:
        plan_store.init_tables(database)
        detail = plan_store.get_batch(database, batch_id)
        if not detail:
            raise plan_store.PlanError("NOT_FOUND", "方案不存在。")
        items = [item for item in plan_store.items_for_batch(database, batch_id) if item["item_id"] == item_id]
        if not items:
            raise plan_store.PlanError("NOT_FOUND", "这条计划不属于该方案。")
        target = items[0]
        # 课表冲突检查：教师手改时间最容易排到学生上课时段。
        schedule = schedule_store.get_schedule(
            database, student_name=target["student_name"], school_name=target["school_name"],
        )
        if schedule:
            from datetime import date as _date

            weekday = _date.fromisoformat(plan_date).isoweekday()
            busy = schedule_board.busy_blocks(schedule.get("payload") or {}, weekday, week=int(detail["week"]))
            begin = plan_store.clock_minutes(start)
            finish = plan_store.clock_minutes(end)
            if begin is not None and finish is not None:
                for busy_start, busy_end in busy:
                    if begin < busy_end and busy_start < finish:
                        raise plan_store.PlanError(
                            "SCHEDULE_CONFLICT",
                            f"这个时段学生有课（{busy_start // 60:02d}:{busy_start % 60:02d}"
                            f"–{busy_end // 60:02d}:{busy_end % 60:02d}），换一个时间。",
                        )
        plan_store.update_item(database, item_id=item_id, plan_date=plan_date, start=start, end=end)
        messages.success(request, "已调整这条计划的时间。")
    except plan_store.PlanError as exc:
        messages.error(request, f"调整失败：{exc}")
    except (ValueError, OSError, sqlite3.Error) as exc:
        messages.error(request, f"调整失败：{exc}")
    return redirect(f"{reverse('teacher-plans')}?batch={batch_id}")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_plan_set_status(request, batch_id):
    status = str(request.POST.get("status") or "").strip()
    try:
        detail = plan_store.get_batch(settings.REVIEW_DATABASE_PATH, batch_id) or {}
        source_id = (detail.get("options") or {}).get("source_assignment_id")
        if status == "published" and source_id:
            source = Assignment.objects.filter(pk=source_id).first()
            if source is None or source.status != Assignment.Status.PUBLISHED:
                raise plan_store.PlanError("ASSIGNMENT_NOT_PUBLISHED", "请先发布来源作业，再发布对应的个性化计划。")
        updated = plan_store.set_status(settings.REVIEW_DATABASE_PATH, batch_id=batch_id, status=status)
        messages.success(request, "方案已发布，学生端可以看到自己的计划。" if status == "published" else "方案状态已更新。")
        if status == "published":
            # 发布后记一条通知：教师能在通知中心看到「这次发给了谁」，学生端靠方案本身。
            detail = plan_store.get_batch(settings.REVIEW_DATABASE_PATH, batch_id) or {}
            recipients = [
                {"student_name": item["student_name"], "school_name": item["school_name"]}
                for item in detail.get("students", [])
            ]
            result = notification_center.notify_plan_published(
                batch={**updated, "item_count": detail.get("item_count", updated.get("item_count", 0))},
                recipients=recipients,
                user=request.user,
            )
            if result.get("created"):
                messages.info(request, f"已生成 {result['created']} 条发布通知。")
    except (plan_store.PlanError, OSError, sqlite3.Error) as exc:
        messages.error(request, f"更新失败：{exc}")
    return redirect(f"{reverse('teacher-plans')}?batch={batch_id}")


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_grading_queue(request):
    data = grading.build_queue(
        assignment_key=str(request.GET.get("assignment") or "").strip(),
        school_name=str(request.GET.get("school") or "").strip(),
        student=str(request.GET.get("student") or "").strip(),
        state=str(request.GET.get("state") or "pending").strip(),
        group_id=str(request.GET.get("group") or "").strip(),
        page=request.GET.get("page", 1),
        page_size=request.GET.get("page_size", 50),
    )
    return JsonResponse(data)


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_grading_batch(request):
    payload = _json_body(request)
    ids = payload.get("submission_ids") or []
    if isinstance(ids, str):
        ids = [item for item in ids.split(",") if item.strip()]
    result = grading.batch_decide(submission_ids=ids, payload=payload, user=request.user)
    status = 200 if result.get("ok") else 400
    return JsonResponse(result, status=status)


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_api_grading_remind(request):
    payload = _json_body(request)
    ids = payload.get("submission_ids") or []
    if isinstance(ids, str):
        ids = [item for item in ids.split(",") if item.strip()]
    result = grading.bulk_reminder(
        submission_ids=ids,
        message=str(payload.get("message") or "").strip(),
        user=request.user,
    )
    status = 200 if result.get("ok") else 400
    return JsonResponse(result, status=status)
# ==== v0.7.0 P1 end ====


# ==== 课表照片凭证（0.9.14）====
@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_schedule_evidence_image(request, evidence_id: int):
    """返回学生上传的课表照片原图，供教师端 <img> 核对真实性。"""
    database = settings.REVIEW_DATABASE_PATH
    try:
        row = schedule_store.get_evidence_image(database, evidence_id=int(evidence_id))
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise Http404(str(exc))
    if not row or not row.get("data"):
        raise Http404("凭证不存在")
    response = HttpResponse(bytes(row["data"]), content_type=row.get("mime") or "image/png")
    response["Cache-Control"] = "private, max-age=3600"
    return response
