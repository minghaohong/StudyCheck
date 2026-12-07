# -*- coding: utf-8 -*-
"""摄像头监测教师端（0.15.0 C 轨，C3）：复核页 + 开关 + 豁免。

分工（与 SC-33 同一套口径）：
- 开关/节奏/留存的配置与审计在 receiver 侧（``watch_evidence.py`` 的
  ``watch_monitor_config.json`` + ``.audit.jsonl``）；本模块只补入口，
  校验/落盘/审计全部委托 receiver 模块，不自己实现判定逻辑。
- 照片索引行在 receiver 的 ``watch_evidence.db``；本模块只读复核，
  照片文件经本视图流出（教师/管理员可见，学生之间互相不可见），
  每次查看写一条 ``WatchEvidenceAuditLog``。
- 豁免通道在 Django 库（``WatchExemption``）；receiver 的门禁输入
  ``counted_watch_seconds`` 直接读这张表（只读，不 import Django）。

认证：与 ``sc33_config`` 一致用 ``roles_required("teacher", "admin")``。
配置路径：环境变量优先；默认与评审库同目录（receiver 现有目录）。
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

from django.conf import settings
from django.http import FileResponse, Http404, HttpRequest, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from .access import roles_required
from .models import WatchEvidenceAuditLog, WatchExemption

CONFIG_PATH_ENV = "WATCH_MONITOR_CONFIG_PATH"
DB_PATH_ENV = "WATCH_EVIDENCE_DB_PATH"
EVIDENCE_DIR_ENV = "WATCH_EVIDENCE_DIR"
RECEIVER_DIR_ENV = "WATCH_RECEIVER_DIR"
_WATCH_MODULE = "watch_evidence_server"


def data_dir() -> Path:
    """receiver 数据目录：评审库所在目录（与 SC-33 口径一致）。"""
    env = os.environ.get(CONFIG_PATH_ENV, "").strip()
    if env:
        return Path(env).parent
    return Path(settings.REVIEW_DATABASE_PATH).parent


def evidence_db_path() -> Path:
    env = os.environ.get(DB_PATH_ENV, "").strip()
    if env:
        return Path(env)
    return data_dir() / "watch_evidence.db"


def evidence_base_dir() -> Path:
    env = os.environ.get(EVIDENCE_DIR_ENV, "").strip()
    if env:
        return Path(env)
    return data_dir() / "watch_evidence"


def _receiver_dir() -> Path:
    env = os.environ.get(RECEIVER_DIR_ENV, "").strip()
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "receiver"


def _watch_module():
    """按文件路径装载 receiver/watch_evidence（纯标准库实现，无包依赖）。"""
    module = sys.modules.get(_WATCH_MODULE)
    if module is not None:
        return module
    module_path = _receiver_dir() / "watch_evidence.py"
    if not module_path.is_file():
        raise ImportError(f"找不到 watch_evidence：{module_path}")
    spec = importlib.util.spec_from_file_location(_WATCH_MODULE, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法装载 watch_evidence：{module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_WATCH_MODULE] = module
    spec.loader.exec_module(module)
    return module


def _json_body(request: HttpRequest) -> dict[str, Any]:
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        return {}
    return data if isinstance(data, dict) else {}


def _audit(request: HttpRequest, *, action: str, student_id: str,
           session_id: str = "", evidence_id: int | None = None, detail: str = "") -> None:
    WatchEvidenceAuditLog.objects.create(
        action=action, actor=request.user if request.user.is_authenticated else None,
        student_id=str(student_id or ""), session_id=str(session_id or ""),
        evidence_id=evidence_id, detail=str(detail or "")[:240])


@require_http_methods(["GET"])
@roles_required("teacher", "admin")
def watch_evidence_review(request: HttpRequest):
    """教师复核页：按学生/会话列照片缩略图（时间、播放位置、是否拍到人脸）。

    仅教师/管理员可见；学生之间互相不可见（本页根本不对学生开放）。
    照片是弱证据：页面顶部写明只能作辅助复核，不能当作“看了”的铁证。
    """
    we = _watch_module()
    student_id = (request.GET.get("student") or "").strip()
    session_id = (request.GET.get("session") or "").strip()
    rows = we.list_evidence(evidence_db_path(), student_id=student_id or None,
                            session_id=session_id or None, limit=200)
    config = we.load_config(data_dir())
    exemptions = list(WatchExemption.objects.filter(active=True).values(
        "student_id", "school_name", "reason", "updated_at"))
    return render(request, "dashboard/teacher_watch_evidence.html", {
        "rows": rows,
        "student_filter": student_id,
        "session_filter": session_id,
        "monitoring_enabled": bool(config.get("enabled")),
        "retention_days": int(config.get("retention_days") or 90),
        "capture_interval_seconds": int(config.get("capture_interval_seconds") or 600),
        "exemptions": exemptions,
    })


@require_http_methods(["GET"])
@roles_required("teacher", "admin")
def watch_evidence_photo(request: HttpRequest, evidence_id: int):
    """流出一张照片原图：教师/管理员可见；每次查看记审计日志。"""
    we = _watch_module()
    row = we.get_evidence(evidence_db_path(), evidence_id)
    if row is None:
        raise Http404("证据不存在")
    base = evidence_base_dir().resolve()
    try:
        target = (base / str(row["file_path"])).resolve()
    except (OSError, ValueError):
        raise Http404("证据文件路径无效")
    if base not in target.parents or not target.is_file():
        raise Http404("证据文件不存在")
    _audit(request, action=WatchEvidenceAuditLog.Action.VIEW,
           student_id=str(row["student_id"]), session_id=str(row["session_id"]),
           evidence_id=int(row["id"]),
           detail=f"查看照片 {row['captured_at']} 位置 {row['position_seconds']} 秒")
    return FileResponse(target.open("rb"), content_type="image/jpeg")


@require_http_methods(["GET", "POST"])
@roles_required("teacher", "admin")
def watch_monitor_settings(request: HttpRequest):
    """监测开关读（GET）与改（POST）；改动必留审计（receiver 侧 audit.jsonl）。

    POST 请求体：{"updates": {字段: 值}, "reason": "为什么改"}。
    校验/落盘/审计全部委托 receiver 的 save_config：非法字段/越界抛
    ValueError → 400，且不写配置、不写审计（校验先行）。
    """
    we = _watch_module()
    if request.method == "GET":
        config = we.load_config(data_dir())
        return JsonResponse({
            "config": config,
            "config_path": str(we.config_path(data_dir())),
            "last_audit": we.last_audit_record(data_dir()),
        })
    data = _json_body(request)
    try:
        after = we.save_config(data_dir(), data.get("updates") or {},
                               actor=request.user.get_username(),
                               reason=str(data.get("reason") or ""))
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    _audit(request, action=WatchEvidenceAuditLog.Action.SETTINGS, student_id="",
           detail=f"监测开关改为 enabled={after.get('enabled')}")
    return JsonResponse({"config": after})


@require_http_methods(["POST"])
@roles_required("teacher", "admin")
def watch_exemption_create(request: HttpRequest):
    """教师豁免通道：对单个学生关监测（记审计日志）。"""
    data = _json_body(request)
    student_id = str(data.get("student_id") or "").strip()
    reason = str(data.get("reason") or "").strip()
    if not student_id or not reason:
        return JsonResponse({"error": "student_id 与 reason 必填"}, status=400)
    obj, _ = WatchExemption.objects.update_or_create(
        student_id=student_id,
        defaults={"school_name": str(data.get("school_name") or ""),
                  "reason": reason, "active": True,
                  "created_by": request.user})
    _audit(request, action=WatchEvidenceAuditLog.Action.EXEMPT,
           student_id=student_id, detail=reason)
    return JsonResponse({"exemption": {"student_id": obj.student_id,
                                       "school_name": obj.school_name,
                                       "reason": obj.reason, "active": obj.active}})


@require_http_methods(["POST"])
@roles_required("teacher", "admin")
def watch_exemption_revoke(request: HttpRequest):
    """取消豁免：恢复对该学生的监测要求（记审计日志）。"""
    data = _json_body(request)
    student_id = str(data.get("student_id") or "").strip()
    if not student_id:
        return JsonResponse({"error": "student_id 必填"}, status=400)
    updated = WatchExemption.objects.filter(student_id=student_id, active=True).update(active=False)
    if not updated:
        return JsonResponse({"error": "该学生没有生效中的豁免"}, status=404)
    _audit(request, action=WatchEvidenceAuditLog.Action.UNEXEMPT, student_id=student_id)
    return JsonResponse({"revoked": student_id})
