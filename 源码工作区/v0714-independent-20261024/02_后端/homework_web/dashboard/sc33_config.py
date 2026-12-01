# -*- coding: utf-8 -*-
"""SC-33 #2：规则参数后台可配入口（教师/管理员）。

PDF 任务书 SC-33 #2 的"后台"此前不存在（verify 表判 FAIL）：参数
``DecisionParams`` 与 ``*.audit.jsonl`` 审计在 receiver 侧已实现，但没有任何
管理入口。本模块只补"入口"这一层：

- GET  /teacher/api/sc33-params：教师/管理员可见当前参数、配置路径、最后一条审计。
- POST /teacher/api/sc33-params：教师/管理员可改；仅接受 receiver 的
  ``PARAM_FIELD_NAMES``；非法字段/越界由 ``_validate_param_updates`` 抛
  ``ValueError`` → 400，且不写配置、不写审计（校验先行）。

边界（与 SC-33 核查表口径一致）：

- **不改判定算法**：参数校验、配置落盘、审计追加全部复用
  ``receiver/timer_store.py`` 的 ``load_decision_params`` /
  ``update_decision_params``；本模块不实现任何判定逻辑，只转发读写。
- 配置路径：环境变量 ``SC33_DECISION_PARAMS_PATH`` 优先；默认与评审库同目录
  （receiver 的 learning_sessions.db 与审计文件都在该目录）。不新增 settings
  项，不改 settings.py（红级文件）。
- 认证：与 ``telemetry_visibility`` 一致用 ``roles_required("teacher", "admin")``；
  不豁免 CSRF，真实浏览器走标准 CSRF token。
- timer_store 的加载用 importlib 按文件路径装载，不污染 ``sys.path``
  （receiver 目录里有 device_auth 等易撞名的顶层模块）。
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

from django.conf import settings
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_http_methods

from .access import roles_required

CONFIG_PATH_ENV = "SC33_DECISION_PARAMS_PATH"
RECEIVER_DIR_ENV = "SC33_RECEIVER_DIR"
_TIMER_STORE_MODULE = "sc33_timer_store"


def decision_params_path() -> Path:
    """参数配置文件路径：env 优先；默认与评审库同目录（receiver 现有目录）。"""
    env = os.environ.get(CONFIG_PATH_ENV, "").strip()
    if env:
        return Path(env)
    return Path(settings.REVIEW_DATABASE_PATH).parent / "timer_decision_config.json"


def _receiver_dir() -> Path:
    env = os.environ.get(RECEIVER_DIR_ENV, "").strip()
    if env:
        return Path(env)
    # 不用 import 定位：dashboard/project_layout.py 不存在（2026-12-01 实查），
    # 而 sys.path 上的 `homework_web` 是内层 settings 包（…/homework_web/homework_web/），
    # 同样没有 project_layout。接收端就在源码树固定位置，直接按本文件相对路径算。
    return Path(__file__).resolve().parents[2] / "receiver"


def _timer_store():
    """按文件路径装载 receiver/timer_store（纯标准库实现，无包依赖）。"""
    module = sys.modules.get(_TIMER_STORE_MODULE)
    if module is not None:
        return module
    module_path = _receiver_dir() / "timer_store.py"
    if not module_path.is_file():
        raise ImportError(f"找不到 timer_store：{module_path}")
    spec = importlib.util.spec_from_file_location(_TIMER_STORE_MODULE, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法装载 timer_store：{module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_TIMER_STORE_MODULE] = module
    spec.loader.exec_module(module)
    return module


def _json_body(request: HttpRequest) -> dict[str, Any]:
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        return {}
    return data if isinstance(data, dict) else {}


def _last_audit_record(path: Path) -> dict[str, Any] | None:
    """读审计文件最后一条；文件不存在/损坏时返回 None，绝不阻塞读取。"""
    audit_path = path.with_suffix(".audit.jsonl")
    try:
        lines = [line for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return None
    if not lines:
        return None
    try:
        record = json.loads(lines[-1])
    except ValueError:
        return {"raw": lines[-1]}
    return record if isinstance(record, dict) else {"raw": lines[-1]}


def _params_view(ts, params) -> dict[str, Any]:
    return {name: getattr(params, name) for name in ts.PARAM_FIELD_NAMES}


@require_http_methods(["GET", "POST"])
@roles_required("teacher", "admin")
def sc33_params(request):
    """SC-33 规则参数的读（GET）与改（POST）；改动必留审计。

    POST 请求体：{"updates": {字段: 值}, "reason": "为什么改"}。
    校验/落盘/审计全部委托 receiver 的 update_decision_params：它在写任何
    文件前先校验，非法字段/越界抛 ValueError → 400（此路不产生审计记录）。
    """
    try:
        ts = _timer_store()
    except ImportError as exc:
        return JsonResponse(
            {"ok": False, "error": "sc33_unavailable", "detail": str(exc)}, status=503
        )
    path = decision_params_path()

    if request.method == "GET":
        params = ts.load_decision_params(path)
        return JsonResponse(
            {
                "ok": True,
                "rule_version": ts.SC33_RULE_VERSION,
                "params": _params_view(ts, params),
                "config_path": str(path),
                "audit_path": str(path.with_suffix(".audit.jsonl")),
                "last_audit": _last_audit_record(path),
            }
        )

    data = _json_body(request)
    updates = data.get("updates")
    if not isinstance(updates, dict) or not updates:
        return JsonResponse({"ok": False, "error": "invalid_request"}, status=400)
    before = ts.load_decision_params(path)
    try:
        after = ts.update_decision_params(
            path,
            updates,
            actor=request.user.get_username(),
            reason=str(data.get("reason") or ""),
        )
    except ValueError as exc:
        return JsonResponse({"ok": False, "error": "invalid_params", "detail": str(exc)}, status=400)
    return JsonResponse(
        {
            "ok": True,
            "before": _params_view(ts, before),
            "after": _params_view(ts, after),
            "config_path": str(path),
            "audit_path": str(path.with_suffix(".audit.jsonl")),
        }
    )
