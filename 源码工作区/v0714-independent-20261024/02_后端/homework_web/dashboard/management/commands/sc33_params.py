# -*- coding: utf-8 -*-
"""SC-33 #2：规则参数后台可配的命令行入口。

与 ``dashboard/sc33_config.py`` 的教师端 HTTP 入口（GET/POST
``/teacher/api/sc33-params``，路由待主控落在红级 ``dashboard/urls.py``，
见 plans/REQ-GATE33-sc33-config-routes.md）共用同一套读写与审计逻辑，
只是换一种进入方式：运维/教师在服务器上直接改参数，同样校验先行、
同样写 ``*.audit.jsonl`` 审计。

只做入口，不实现判定逻辑：参数校验、配置落盘、审计追加全部复用
``receiver/timer_store.py`` 的 ``load_decision_params`` /
``update_decision_params``（与 HTTP 入口同一委托）。

用法（在 ``02_后端/homework_web`` 下跑）：

    python manage.py sc33_params get
    python manage.py sc33_params set --set gap_seconds=25 --reason "调空档阈值" --actor 洪铭浩
    python manage.py sc33_params audit --last 5

配置路径与 HTTP 入口一致：环境变量 ``SC33_DECISION_PARAMS_PATH`` 优先，
默认与评审库同目录（``timer_decision_config.json``）；接收端目录默认
``SC33_RECEIVER_DIR``，否则按 ``homework_web/project_layout.py`` 定位。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from dashboard import sc33_config


def _parse_updates(raw_pairs) -> dict:
    """--set name=value 逐条解析；值先留字符串，交给 timer_store 的 caster 校验。"""
    updates = {}
    for raw in raw_pairs:
        if "=" not in raw:
            raise CommandError(f"--set 必须是 name=value 形式：{raw}")
        name, value = raw.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not name or not value:
            raise CommandError(f"--set 必须是 name=value 形式：{raw}")
        updates[name] = value
    return updates


def _read_audit_records(path: Path, last: int) -> list[dict]:
    audit_path = path.with_suffix(".audit.jsonl")
    try:
        lines = [ln for ln in audit_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return []
    records = []
    for line in lines[-last:]:
        try:
            record = json.loads(line)
        except ValueError:
            record = {"raw": line}
        records.append(record if isinstance(record, dict) else {"raw": line})
    return records


class Command(BaseCommand):
    help = "SC-33 规则参数后台可配（命令行入口）：读/改 DecisionParams，改动写审计。"

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)
        sub.add_parser("get", help="读当前参数、配置路径与最后一条审计")
        setter = sub.add_parser("set", help="改参数并写审计（校验先行，非法不写）")
        setter.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                            help="要改的参数，可重复，如 --set gap_seconds=25")
        setter.add_argument("--reason", default="", help="为什么改（写入审计）")
        setter.add_argument("--actor", default="", help="谁改的（写入审计，必填）")
        auditor = sub.add_parser("audit", help="读审计记录")
        auditor.add_argument("--last", type=int, default=10, help="读最后 N 条（默认 10）")

    def handle(self, *args, **options):
        try:
            timer_store = sc33_config._timer_store()
        except ImportError as exc:
            raise CommandError(f"SC-33 配置不可用：{exc}")
        path = sc33_config.decision_params_path()
        action = options["action"]

        if action == "get":
            params = timer_store.load_decision_params(path)
            self.stdout.write(json.dumps(
                {
                    "rule_version": timer_store.SC33_RULE_VERSION,
                    "params": {name: getattr(params, name) for name in timer_store.PARAM_FIELD_NAMES},
                    "config_path": str(path),
                    "audit_path": str(path.with_suffix(".audit.jsonl")),
                    "last_audit": sc33_config._last_audit_record(path),
                },
                ensure_ascii=False, indent=2,
            ))
            return

        if action == "set":
            actor = str(options["actor"] or "").strip()
            if not actor:
                raise CommandError("--actor 必填：审计必须记下是谁改的。")
            updates = _parse_updates(options["set"])
            if not updates:
                raise CommandError("至少给一个 --set name=value。")
            before = timer_store.load_decision_params(path)
            try:
                after = timer_store.update_decision_params(
                    path, updates, actor=actor, reason=str(options["reason"] or ""),
                )
            except ValueError as exc:
                raise CommandError(f"参数不合法，未写入：{exc}")
            self.stdout.write(json.dumps(
                {
                    "ok": True,
                    "before": {name: getattr(before, name) for name in timer_store.PARAM_FIELD_NAMES},
                    "after": {name: getattr(after, name) for name in timer_store.PARAM_FIELD_NAMES},
                    "config_path": str(path),
                    "audit_path": str(path.with_suffix(".audit.jsonl")),
                },
                ensure_ascii=False, indent=2,
            ))
            return

        if action == "audit":
            last = int(options["last"])
            if last < 1:
                raise CommandError("--last 至少为 1。")
            records = _read_audit_records(path, last)
            if not records:
                self.stdout.write(f"无审计记录（{path.with_suffix('.audit.jsonl')} 不存在或为空）。")
                return
            for record in records:
                self.stdout.write(json.dumps(record, ensure_ascii=False))
            return

        raise CommandError(f"未知动作：{action}")
