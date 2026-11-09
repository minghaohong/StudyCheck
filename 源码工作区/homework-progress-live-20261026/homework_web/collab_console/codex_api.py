"""受限 Codex 测试工具 API（E 主入口，P0）。

- 认证：Authorization: Bearer <token>，只存 SHA-256 哈希
- 工具：固定白名单，只读 + 触发（run_gate），无 shell/文件/密钥工具
- 安全：每次调用写审计、60 秒限流、统一 JSON envelope、CSRF 豁免（token 认证）
- 触发类工具复用 views.ALLOWED_ACTIONS 白名单，仅登记 TestTask（P1 runner 执行）
"""
import hashlib
import json
from datetime import timedelta

from django.http import JsonResponse
from django.utils import timezone as tz
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import (
    AuditEvent,
    CodexRunnerToken,
    ModuleVersionSummary,
    SubmissionRecord,
    TestReportLink,
    TestTask,
)
from .services import mech_state
from .services.task_runner import TaskExecutionError, enqueue_task
from .views import ALLOWED_ACTIONS


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _unauthorized(msg="无效或已停用的凭证"):
    return JsonResponse({"ok": False, "error": "unauthorized", "message": msg}, status=401)


def _authenticate(request):
    """校验 Bearer token，返回有效 token 记录或 None。"""
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    token = auth[len("Bearer "):].strip()
    if not token:
        return None
    record = CodexRunnerToken.objects.filter(token_hash=_hash_token(token), active=True).first()
    if record is None:
        return None
    record.last_used_at = tz.now()
    record.save(update_fields=["last_used_at"])
    return record


def _rate_limited(token_record) -> bool:
    """同凭证 60 秒内调用超过 30 次视为限流。"""
    since = tz.now() - timedelta(seconds=60)
    count = AuditEvent.objects.filter(
        actor=f"codex:{token_record.name}", request_time__gte=since
    ).count()
    return count >= 30


def _audit(token_record, tool, target="", result="", note=""):
    AuditEvent.objects.create(
        actor=f"codex:{token_record.name}",
        actor_role="codex_runner",
        action=f"tool:{tool}",
        target=target,
        request_time=tz.now(),
        result=result,
        ip="codex-api",
        note=note,
    )


# ---------- 工具实现（全部固定、无自由参数执行） ----------

def _list_submissions(params):
    module_id = str(params.get("module", "")).strip().upper()
    status = str(params.get("status", "")).strip().upper()
    limit = min(int(params.get("limit", 50)), 200)
    records = SubmissionRecord.objects.all()
    if module_id:
        records = records.filter(module_id=module_id)
    if status:
        records = records.filter(status=status)
    return [
        {
            "submission_id": r.submission_id,
            "module_id": r.module_id,
            "author": r.author,
            "archive_sha256": r.archive_sha256,
            "status": r.status,
            "received_at": r.received_at.isoformat() if r.received_at else "",
            "report_path": r.report_path,
        }
        for r in records[:limit]
    ]


def _get_submission_summary(params):
    submission_id = str(params.get("submission_id", "")).strip()
    if not submission_id:
        return {"error": "missing submission_id"}
    record = SubmissionRecord.objects.filter(submission_id=submission_id).first()
    if record is None:
        return {"error": "not found"}
    reports = [
        {
            "report_id": r.report_id,
            "gate_result": r.gate_result,
            "summary": r.summary,
            "report_path": r.report_path,
        }
        for r in record.reports.all()
    ]
    return {
        "submission_id": record.submission_id,
        "module_id": record.module_id,
        "author": record.author,
        "archive_sha256": record.archive_sha256,
        "original_filename": record.original_filename,
        "size_bytes": record.size_bytes,
        "status": record.status,
        "base_release": record.base_release,
        "changed_paths": record.changed_paths,
        "reports": reports,
    }


def _get_test_report(params):
    report_path = str(params.get("report_path", "")).strip()
    if not report_path:
        return {"error": "missing report_path"}
    report = mech_state.read_report(report_path)
    if report is None:
        return {"error": "not found or outside reports dir"}
    return report


def _get_module_versions(params):
    module_id = str(params.get("module", "")).strip().upper()
    versions = ModuleVersionSummary.objects.all()
    if module_id:
        versions = versions.filter(module_id=module_id)
    return [
        {
            "module_id": v.module_id,
            "version": v.version,
            "status": v.status,
            "published_at": v.published_at.isoformat() if v.published_at else "",
        }
        for v in versions[:100]
    ]


def _get_ops_state(_params):
    try:
        summary = mech_state.read_state_summary()
    except mech_state.MechStateError as exc:
        summary = {"available": False, "reason": str(exc)}
    return {
        "state": summary,
        "disk_usage": mech_state.disk_usage(),
        "events_tail": mech_state.list_events(20),
    }


def _run_gate(params):
    event_id = str(params.get("event_id", "")).strip()
    action = str(params.get("action", "run_gate")).strip()
    if action not in ALLOWED_ACTIONS:
        return {"error": f"action {action} 不在白名单"}
    if not event_id:
        return {"error": "missing event_id"}
    try:
        task, created = enqueue_task(
            action=action,
            event_id=event_id,
            requested_by="codex_runner",
            idempotency_key=str(params.get("idempotency_key", "")),
            payload={"action": action, "event_id": event_id},
        )
    except TaskExecutionError as exc:
        return {"error": str(exc)}
    return {"task_id": task.task_id, "action": action, "event_id": event_id, "status": task.status, "created": created}


def _get_gate_status(params):
    task_id = str(params.get("task_id", "")).strip()
    if not task_id:
        return {"error": "missing task_id"}
    task = TestTask.objects.filter(task_id=task_id).first()
    if task is None:
        return {"error": "not found"}
    return {
        "task_id": task.task_id,
        "action": task.action,
        "event_id": task.event_id,
        "status": task.status,
        "result_summary": task.result_summary,
        "created_at": task.created_at.isoformat() if task.created_at else "",
        "updated_at": task.updated_at.isoformat() if task.updated_at else "",
    }


TOOLS = {
    "list_submissions": (_list_submissions, False),
    "get_submission_summary": (_get_submission_summary, False),
    "get_test_report": (_get_test_report, False),
    "get_module_versions": (_get_module_versions, False),
    "get_ops_state": (_get_ops_state, False),
    "run_gate": (_run_gate, True),
    "get_gate_status": (_get_gate_status, False),
}


@csrf_exempt
@require_http_methods(["POST"])
def codex_api(request, tool):
    """单入口：POST /ops-test/api/v1/<tool>/"""
    if tool not in TOOLS:
        return JsonResponse(
            {"ok": False, "error": "unknown_tool", "message": f"未知工具 {tool}"},
            status=404,
        )
    token_record = _authenticate(request)
    if token_record is None:
        return _unauthorized()
    if _rate_limited(token_record):
        return JsonResponse(
            {"ok": False, "error": "rate_limited", "message": "调用过于频繁，请稍后再试"},
            status=429,
        )
    try:
        params = json.loads(request.body.decode("utf-8") or "{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        params = {}
    if not isinstance(params, dict):
        params = {}
    handler, _is_write = TOOLS[tool]
    try:
        result = handler(params)
    except Exception as exc:  # noqa: BLE001 工具级错误不泄露内部细节
        _audit(token_record, tool, result="error", note=f"{type(exc).__name__}")
        return JsonResponse(
            {"ok": False, "error": "tool_error", "message": "工具执行失败，请查看审计记录"},
            status=500,
        )
    _audit(token_record, tool, target=str(params.get("submission_id") or params.get("event_id") or params.get("task_id") or ""), result="ok")
    return JsonResponse({"ok": True, "tool": tool, "result": result})
