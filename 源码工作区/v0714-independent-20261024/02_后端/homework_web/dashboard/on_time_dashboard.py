"""将交接包中的按时率规则接到学生端；证据不齐时不输出确定百分比。"""
from collections import defaultdict
from pathlib import Path
import sqlite3
import hashlib
from django.conf import settings
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
from accounts.models import Profile
from . import audience, deadlines, selectors
from .models import Assignment
from .on_time_readonly import load_lineage, required_episodes, _as_datetime, _positive_duration, _grant_from_rows


def rows(path, sql, params=()):
    file=Path(path)
    if not file.is_file():
        return None
    conn=None
    try:
        conn=sqlite3.connect(file.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)
        conn.row_factory=sqlite3.Row
        return [dict(item) for item in conn.execute(sql,params)]
    except sqlite3.Error:
        return None
    finally:
        if conn is not None: conn.close()


def server_receipts(review_db, name, school):
    # checked_at originates in an uploaded batch in this baseline. Use the
    # actual submission receipt, with server-created_at as legacy fallback.
    value=rows(review_db,
        "SELECT r.assignment_name, r.assignment_key, r.learning_day_key, s.received_at FROM submissions s "
        "JOIN review_results r ON r.id=s.review_result_id "
        "WHERE s.student_name=? AND s.school_name=?",(name,school))
    if value is not None:
        return value
    return rows(review_db,
        "SELECT assignment_name, assignment_key, learning_day_key, created_at AS received_at FROM review_results "
        "WHERE student_name=? AND school_name=?",(name,school))


def watch_at(learning_db, name, episodes, at, evidence=None):
    usable=[(str(item.get("key") or "").strip(),_positive_duration(item)) for item in episodes]
    if not usable or any(not key or duration is None for key,duration in usable):
        return None
    evidence=evidence if evidence is not None else rows(learning_db,
        "SELECT h.video_key,h.position_seconds,h.effective_delta,h.received_at "
        "FROM learning_heartbeats h JOIN learning_sessions s ON s.session_id=h.session_id "
        "WHERE s.student_id=? AND h.accepted=1",(name,))
    if evidence is None:
        return None
    effective=defaultdict(float); positions=defaultdict(float)
    for item in evidence:
        received=_as_datetime(item["received_at"])
        if received is None or received>at: continue
        key=str(item["video_key"] or "")
        try:
            delta=max(0,float(item["effective_delta"] or 0))
            position=max(0,float(item["position_seconds"] or 0))
        except (TypeError,ValueError): continue
        effective[key]+=delta; positions[key]=max(positions[key],position)
    # Current desktop heartbeats use sha1(original_url)[:10], while the
    # handoff lineage may use BV:P. Accept only a proven original URL alias;
    # never guess URL variants or join the two databases by assignment_key.
    aliases={key:{key} for key,_ in usable}
    for episode in episodes:
        key=str(episode.get("key") or "").strip()
        url=str(episode.get("url") or "").strip()
        if key in aliases and url:
            aliases[key].add(hashlib.sha1(url.encode("utf-8",errors="ignore")).hexdigest()[:10])
    known={value for values in aliases.values() for value in values}
    unknown=set(positions)-known
    if unknown and any(not (aliases[key]&set(positions)) for key,_ in usable):
        return None
    return {"effective_watch_ratio":min(min(1,sum(effective[a] for a in aliases[key])/duration) for key,duration in usable),
            "max_position_ratio":min(min(1,max(positions[a] for a in aliases[key])/duration) for key,duration in usable)}


def build_insights(profile):
    name,school=profile.student_name,profile.school_name
    review=settings.REVIEW_DATABASE_PATH
    learning=settings.ON_TIME_LEARNING_DATABASE_PATH
    lineage=load_lineage(settings.PERSONAL_LINEAGE_MANIFEST_PATH)
    required=required_episodes(lineage,student_name=name,school_name=school)
    collisions=Profile.objects.filter(role=Profile.Role.STUDENT,student_name=name).count()>1
    receipts=server_receipts(review,name,school)
    by_title=defaultdict(list)
    for receipt in receipts or []:
        raw=receipt.get("received_at")
        # Legacy receiver timestamps are server-local Asia/Shanghai strings.
        # Timer timestamps are already UTC ISO. Do not shift old receipts by 8h.
        from django.utils.dateparse import parse_datetime
        parsed=parse_datetime(str(raw or ""))
        moment=timezone.make_aware(parsed) if parsed and timezone.is_naive(parsed) else _as_datetime(raw)
        if moment: by_title[str(receipt.get("assignment_name") or "").strip()].append((moment,receipt))
    grant_rows=rows(review,"SELECT * FROM answer_window_requests WHERE student_name=? AND school_name=?",(name,school)) or []
    tasks=[]
    for assignment in Assignment.objects.filter(status__in=("published","closed")).order_by("-updated_at"):
        if audience.identity(profile) not in audience.identities_for_assignment(assignment): continue
        tasks.append({"id":assignment.assignment_id,"title":assignment.title,
                      "deadline":deadlines.effective_deadline(assignment,school,name),
                      "personal":bool(deadlines.override_for("assignment",assignment.assignment_id,school,name)),
                      "scope":"发布作业", "receipt_titles":{assignment.title}, "day_key":""})
    # Legacy personal MD work may exist only on the teacher's today board.
    from . import today_board
    boards=today_board.collect_boards()[0]
    titles={item["title"] for item in tasks}
    for board in boards:
        student=board.students.get(name)
        if not student or student.school!=school or not student.in_roster or board.title in titles: continue
        if not board.is_formal or board.archived: continue
        tasks.append({"id":board.board_id,
                      "title":board.title + (" · " + board.day_label if board.day_label else ""),
                      "deadline":student.effective_deadline,"personal":bool(student.personal_deadline),
                      "scope":"作业看板","receipt_titles":board.raw_names or {board.title},"day_key":board.day_key})
    learning_evidence=rows(learning,
        "SELECT h.video_key,h.position_seconds,h.effective_delta,h.received_at "
        "FROM learning_heartbeats h JOIN learning_sessions s ON s.session_id=h.session_id "
        "WHERE s.student_id=? AND h.accepted=1",(name,))
    result=[]; eligible=0; ontime=0; pending=0; completed=0
    now=timezone.now()
    for task in tasks:
        due=task["deadline"]
        # raw_names is the existing board's authoritative list of original
        # assignment titles. Match those strings exactly, never fuzzy-rename.
        sent=sorted([item for title in task["receipt_titles"] for item in by_title.get(title,[])
                     if not task["day_key"] or str(item[1].get("learning_day_key") or "")==task["day_key"]],key=lambda x:x[0])
        row={"assignment_id":task["id"],"title":task["title"],"scope":task["scope"],
             "deadline_at":due.isoformat() if due else None,"deadline_source":"personal" if task["personal"] else "default",
             "received_at":sent[0][0].isoformat() if sent else None,"status":"ongoing","video_completed":None}
        if not due:
            row.update(status="unset",detail="尚未设置截止时间，不计入按时率。")
        elif collisions or required["needs_manual_match"]:
            row.update(status="pending",detail="存在同名身份，等待教师核对。")
        elif receipts is None or not required["episodes"]:
            row.update(status="pending",detail="服务端提交证据或必看视频清单尚未就绪。")
        elif not sent and now<=due:
            row.update(detail="尚未截止，完成并提交后再判定。")
        elif not sent:
            row.update(status="missed",video_completed=False,detail="截止前未收到提交。")
            eligible+=1
        else:
            outcomes=[]; unknown=False
            for submitted,receipt in sent:
                watch=watch_at(learning,name,required["episodes"],submitted,evidence=learning_evidence) if learning_evidence is not None else None
                if watch is None:
                    unknown=True;continue
                # A grant must belong to this task; never borrow another task's extension.
                grant=_grant_from_rows([g for g in grant_rows if str(g.get("assignment_key") or "") in
                    {str(receipt.get("assignment_key") or ""),task["id"]}],submitted)["grant"]
                if grant and _as_datetime(grant.get("grant_expires_at"))<=due: grant=None
                valid=selectors.is_on_time(submitted,due,video_progress=watch,grant=grant)
                outcomes.append((bool(valid),selectors.is_video_completed(watch),submitted))
            if any(item[0] for item in outcomes):
                chosen=next(item for item in outcomes if item[0])
                row.update(status="on_time",video_completed=True,received_at=chosen[2].isoformat(),detail="视频完成，且服务端按时收到提交。")
                eligible+=1;ontime+=1;completed+=1
            elif unknown:
                row.update(status="pending",detail="观看证据或视频时长不完整，暂不判定。")
            else:
                video_done=any(item[1] for item in outcomes)
                row.update(status="late" if video_done else "incomplete",video_completed=video_done,
                           detail="服务端收到提交时已超期。" if video_done else "提交时尚未达到视频完成双门槛。")
                eligible+=1;completed+=int(video_done)
        if row["status"]=="pending": pending+=1
        result.append(row)
    rate=None if pending else selectors.on_time_rate(on_time=ontime,eligible=eligible,scope="student-tasks")
    return {"student_name":name,"generated_at":now.isoformat(),"rate":rate,"on_time_count":ontime,
            "eligible_count":eligible,"pending_count":pending,"task_count":len(result),"completed_count":completed,
            "tasks":result,"basis":"按已到期或已提交的任务计算；视频按个人谱系全部必看集核验，有效观看≥85%且位置≥90%。"}


@require_GET
def student_insights(request):
    name=str(request.GET.get("student_id") or "").strip()
    school=str(request.GET.get("school_name") or "").strip()
    if not name or not school:
        return JsonResponse({"error":{"code":"identity_required","message":"请先填写姓名和学校。"}},status=400)
    profile=Profile.objects.filter(role=Profile.Role.STUDENT,student_name=name,school_name=school,user__is_active=True).first()
    if profile is None:
        return JsonResponse({"error":{"code":"student_not_found","message":"未找到在用学生身份，请联系老师核对。"}},status=404)
    response=JsonResponse({"ok":True,"data":build_insights(profile)},json_dumps_params={"ensure_ascii":False})
    response["Cache-Control"]="no-store"
    return response
