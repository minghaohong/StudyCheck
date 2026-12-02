"""受限测试任务 runner：固定动作、单实例锁、结果回写与审计。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from django.conf import settings
from django.db import transaction
from django.utils import timezone as tz

from ..models import AuditEvent, TestTask


EVENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
EXECUTABLE_ACTIONS = ("run_gate", "hermes_check", "approve_review")
CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


class RunnerBusy(RuntimeError):
    pass


class TaskExecutionError(RuntimeError):
    pass


def ops_root() -> Path:
    return Path(settings.OPS_STATUS_DIR).resolve()


def release_manager_path() -> Path:
    configured = getattr(settings, "OPS_RELEASE_MANAGER_PATH", "")
    if configured:
        return Path(configured).resolve()
    return Path("/home/ubuntu/studycheck-mech/StudyCheck-source/ops/release_manager/release_manager.py")


@contextmanager
def deployment_lock():
    """跨进程单实例锁；异常退出后由 finally 清理。"""
    lock_path = ops_root() / "state" / "e-task-runner.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise RunnerBusy("已有测试任务正在执行") from exc
    try:
        os.write(fd, f"pid={os.getpid()}\n".encode("ascii"))
        yield
    finally:
        os.close(fd)
        lock_path.unlink(missing_ok=True)


def _safe_event_manifest(event_id: str) -> tuple[Path, dict]:
    if not EVENT_ID_RE.fullmatch(event_id):
        raise TaskExecutionError("事件编号格式非法")
    root = ops_root()
    path = (root / "events" / event_id / "manifest.json").resolve()
    try:
        path.relative_to((root / "events").resolve())
    except ValueError as exc:
        raise TaskExecutionError("事件路径越界") from exc
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TaskExecutionError("事件不存在或清单损坏") from exc
    if data.get("event_id") != event_id:
        raise TaskExecutionError("事件清单编号不一致")
    return path, data


def _latest_report(event_id: str) -> dict | None:
    reports = ops_root() / "reports"
    matches: list[tuple[float, dict]] = []
    for path in reports.glob("run-*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("event_id") == event_id:
                matches.append((path.stat().st_mtime, data))
        except (OSError, json.JSONDecodeError):
            continue
    return max(matches, key=lambda item: item[0])[1] if matches else None


def _ensure_next_received(event_id: str) -> None:
    pending: list[str] = []
    for manifest_path in sorted((ops_root() / "events").glob("*/manifest.json")):
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("status") == "RECEIVED":
            pending.append(str(data.get("event_id") or manifest_path.parent.name))
    if not pending or pending[0] != event_id:
        raise TaskExecutionError("指定事件不是当前队首 RECEIVED 事件，拒绝执行其他事件")


def _execute_run_gate(event_id: str, command_runner: CommandRunner) -> dict:
    _path, manifest = _safe_event_manifest(event_id)
    status = str(manifest.get("status") or "")
    if status != "RECEIVED":
        report = _latest_report(event_id)
        if report is None:
            raise TaskExecutionError(f"事件状态为 {status}，且没有可读取的门禁报告")
        return {"mode": "existing_report", "event_status": status, "report": report}

    _ensure_next_received(event_id)
    script = release_manager_path()
    if not script.is_file():
        raise TaskExecutionError("固定发布执行器不存在")
    configured_python = getattr(settings, "OPS_RELEASE_MANAGER_PYTHON", "")
    mechanism_python = Path(configured_python).resolve() if configured_python else None
    if mechanism_python is None and len(script.parents) > 3:
        mechanism_python = script.parents[3] / "venv" / "bin" / "python"
    if mechanism_python is None or not mechanism_python.is_file():
        mechanism_python = Path(sys.executable)
    completed = command_runner(
        [str(mechanism_python), str(script), "--root", str(ops_root()), "process-next"],
        cwd=str(script.parent),
        text=True,
        capture_output=True,
        timeout=int(getattr(settings, "OPS_RUNNER_TIMEOUT", 900)),
        check=False,
    )
    report = _latest_report(event_id)
    if completed.returncode != 0:
        raise TaskExecutionError(
            f"门禁执行失败（exit={completed.returncode}）：{(completed.stderr or completed.stdout or '')[-500:]}"
        )
    if not report or report.get("result") != "PASS":
        raise TaskExecutionError("执行器退出成功，但未产生 PASS 报告")
    return {"mode": "executed", "event_status": "STABLE", "report": report}


def _execute_hermes_check(event_id: str) -> dict:
    _path, manifest = _safe_event_manifest(event_id)
    report = _latest_report(event_id)
    requests = sorted((ops_root() / "reports").glob("run-*-hermes-request.json"))
    hermes = None
    for path in reversed(requests):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("event_id") == event_id:
            hermes = data
            break
    return {"event_status": manifest.get("status"), "gate_report": report, "hermes_request": hermes}


def _execute_approve_review(event_id: str, requested_by: str) -> dict:
    from ..models import MemberProfile, Roles

    profile = MemberProfile.objects.filter(user__username=requested_by).first()
    if profile is None or not (
        profile.has_role(Roles.ADMIN) or profile.has_role(Roles.RELEASE_APPROVER)
    ):
        raise TaskExecutionError("只有管理员或发布审批人可以批准待确认变更")
    path, manifest = _safe_event_manifest(event_id)
    if manifest.get("status") != "NEEDS_REVIEW":
        raise TaskExecutionError(f"事件状态不是 NEEDS_REVIEW：{manifest.get('status')}")
    manifest.update({
        "status": "RECEIVED",
        "review_approved_by": requested_by,
        "review_approved_at": tz.now().isoformat(),
    })
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    metadata_path = ops_root() / "incoming" / "collaboration" / event_id / "metadata.json"
    if metadata_path.exists():
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata.update({"status": "RECEIVED", "reason": "管理员已批准风险评审，等待固定门禁"})
        metadata_path.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return {"event_status": "RECEIVED", "approved_by": requested_by}


def claim_next_task() -> TestTask | None:
    with transaction.atomic():
        task = (
            TestTask.objects.select_for_update()
            .filter(status=TestTask.Status.QUEUED, action__in=EXECUTABLE_ACTIONS)
            .order_by("created_at")
            .first()
        )
        if task is None:
            return None
        task.status = TestTask.Status.RUNNING
        task.locked_at = tz.now()
        task.save(update_fields=["status", "locked_at", "updated_at"])
        return task


def enqueue_task(*, action: str, event_id: str, requested_by: str, idempotency_key: str, payload: dict) -> tuple[TestTask, bool]:
    """按发起人和幂等键复用任务，避免重复触发同一次操作。"""
    if action not in EXECUTABLE_ACTIONS:
        raise TaskExecutionError("动作不在 runner 白名单")
    if not EVENT_ID_RE.fullmatch(event_id):
        raise TaskExecutionError("事件编号格式非法")
    key = idempotency_key.strip() or uuid.uuid4().hex
    with transaction.atomic():
        existing = TestTask.objects.filter(
            requested_by=requested_by,
            idempotency_key=key,
            action=action,
            event_id=event_id,
        ).first()
        if existing:
            return existing, False
        task = TestTask.objects.create(
            task_id=f"ops-{tz.now():%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}",
            action=action,
            event_id=event_id,
            requested_by=requested_by,
            idempotency_key=key,
            payload=json.dumps(payload, ensure_ascii=False),
            status=TestTask.Status.QUEUED,
        )
        return task, True


def execute_task(task: TestTask, command_runner: CommandRunner = subprocess.run) -> TestTask:
    try:
        if task.action == "run_gate":
            result = _execute_run_gate(task.event_id, command_runner)
        elif task.action == "hermes_check":
            result = _execute_hermes_check(task.event_id)
        elif task.action == "approve_review":
            result = _execute_approve_review(task.event_id, task.requested_by)
        else:
            raise TaskExecutionError("动作不在 runner 白名单")
        task.status = TestTask.Status.SUCCEEDED
        task.result_summary = json.dumps(result, ensure_ascii=False)
        audit_result = "succeeded"
    except Exception as exc:  # noqa: BLE001 - 状态必须回写，详细类型供审计
        task.status = TestTask.Status.FAILED
        task.result_summary = f"{type(exc).__name__}: {exc}"[:2000]
        audit_result = "failed"
    task.save(update_fields=["status", "result_summary", "updated_at"])
    AuditEvent.objects.create(
        actor="e-task-runner",
        actor_role="runner",
        action=f"execute:{task.action}",
        target=task.task_id,
        request_time=tz.now(),
        before_state="queued",
        after_state=task.status,
        result=audit_result,
        ip="local-runner",
        note=task.result_summary[:1000],
    )
    return task


def run_once(command_runner: CommandRunner = subprocess.run) -> TestTask | None:
    with deployment_lock():
        task = claim_next_task()
        return execute_task(task, command_runner) if task else None
