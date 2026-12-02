"""E 测试后台 + 受限 Codex 工具测试套件（P0，云端旁路运行）。

覆盖：登录/改密、角色权限、越权403、白名单动作、审计只追加、
Codex 凭证认证/撤销/限流/未知工具/方法限制。
"""
import hashlib
import json
import subprocess
import tempfile
from io import StringIO
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.utils import timezone as tz

from .models import (
    AuditEvent,
    CodexRunnerToken,
    MemberProfile,
    ModuleVersionSummary,
    SubmissionRecord,
    TestTask,
)
from .services import task_runner
from .services.state_sync import sync_mechanism_records
from .management.commands.run_ops_tasks import Command as RunOpsTasksCommand

User = get_user_model()


def _mk_user(username, roles="member", is_active=True):
    user, _ = User.objects.get_or_create(username=username)
    user.set_password(f"pw-{username}-2026")
    user.is_active = is_active
    user.save()
    profile, _ = MemberProfile.objects.get_or_create(user=user)
    profile.roles = roles
    profile.status = "active"
    profile.must_change_password = True
    profile.save()
    return user, profile


class BaseTestCase(TestCase):
    def setUp(self):
        self.e_owner, _ = _mk_user("e_owner", "member,tester,release_manager")
        self.admin, _ = _mk_user("admin", "admin,release_approver,release_manager")
        self.plain, _ = _mk_user("plain_member", "member")

    def _login(self, user, new_password="NewPass2026ok"):
        c = Client()
        assert c.login(username=user.username, password=f"pw-{user.username}-2026")
        c.post(
            "/ops-test/change-password/",
            {
                "old_password": f"pw-{user.username}-2026",
                "new_password": new_password,
                "confirm_password": new_password,
            },
        )
        return c


class LoginAndPasswordTests(BaseTestCase):
    def test_unauthenticated_redirect_to_login(self):
        resp = Client().get("/ops-test/dashboard/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/ops-test/login/", resp["Location"])

    def test_wrong_password_rejected(self):
        c = Client()
        self.assertFalse(c.login(username="e_owner", password="wrong-password"))

    def test_login_redirect_stays_inside_ops_test_console(self):
        response = Client().post(
            "/ops-test/login/",
            {"username": "e_owner", "password": "pw-e_owner-2026"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/ops-test/dashboard/")

    def test_first_login_must_change_password(self):
        c = Client()
        c.login(username="e_owner", password="pw-e_owner-2026")
        # 未改密访问其他页面 -> 302 到改密页
        resp = c.get("/ops-test/dashboard/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/ops-test/change-password/", resp["Location"])
        # 改密页可访问
        resp = c.get("/ops-test/change-password/")
        self.assertEqual(resp.status_code, 200)

    def test_after_change_password_pages_open(self):
        c = self._login(self.e_owner)
        for path in [
            "/ops-test/dashboard/",
            "/ops-test/submissions/",
            "/ops-test/tasks/",
            "/ops-test/audit/",
        ]:
            self.assertEqual(c.get(path).status_code, 200, path)


class RolePermissionTests(BaseTestCase):
    def test_plain_member_forbidden(self):
        c = Client()
        c.login(username="plain_member", password="pw-plain_member-2026")
        self.assertEqual(c.get("/ops-test/dashboard/").status_code, 403)

    def test_e_owner_can_view_submissions(self):
        c = self._login(self.e_owner)
        self.assertEqual(c.get("/ops-test/submissions/").status_code, 200)

    def test_admin_only_accounts_page(self):
        e = self._login(self.e_owner)
        self.assertEqual(e.get("/ops-test/accounts/").status_code, 403)
        a = self._login(self.admin)
        self.assertEqual(a.get("/ops-test/accounts/").status_code, 200)

    def test_whitelist_action_only(self):
        c = self._login(self.e_owner)
        resp = c.post(
            "/ops-test/tasks/",
            {"action": "run_gate", "event_id": "SC-TEST-0001", "idempotency_key": "k1"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(TestTask.objects.filter(event_id="SC-TEST-0001").exists())
        resp = c.post("/ops-test/tasks/", {"action": "exec_shell", "event_id": "x"})
        self.assertEqual(resp.status_code, 200)  # 页面渲染错误提示，不创建
        self.assertFalse(TestTask.objects.filter(action="exec_shell").exists())

    def test_audit_events_recorded(self):
        c = self._login(self.e_owner)
        c.post(
            "/ops-test/tasks/",
            {"action": "run_gate", "event_id": "SC-TEST-0002", "idempotency_key": "k2"},
        )
        self.assertTrue(
            AuditEvent.objects.filter(action="create_test_task", target__startswith="ops-").exists()
        )


class CodexApiTests(BaseTestCase):
    TOKEN_RAW = "sc-test-token-0123456789abcdef"

    def setUp(self):
        super().setUp()
        self.token = CodexRunnerToken.objects.create(
            name="test_runner",
            token_hash=hashlib.sha256(self.TOKEN_RAW.encode()).hexdigest(),
            active=True,
        )

    def _post(self, tool, payload=None, token=None):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token or self.TOKEN_RAW}"}
        return self.client.post(
            f"/ops-test/api/v1/{tool}/",
            data=json.dumps(payload or {}),
            content_type="application/json",
            **headers,
        )

    def test_valid_token_list_submissions(self):
        resp = self._post("list_submissions", {"module": "D"})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["tool"], "list_submissions")

    def test_missing_token_401(self):
        resp = self.client.post(
            "/ops-test/api/v1/list_submissions/",
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 401)

    def test_bad_token_401(self):
        resp = self._post("list_submissions", token="wrong-token")
        self.assertEqual(resp.status_code, 401)

    def test_unknown_tool_404(self):
        resp = self._post("read_file")
        self.assertEqual(resp.status_code, 404)

    def test_get_method_405(self):
        resp = self.client.get(
            "/ops-test/api/v1/list_submissions/",
            HTTP_AUTHORIZATION=f"Bearer {self.TOKEN_RAW}",
        )
        self.assertEqual(resp.status_code, 405)

    def test_run_gate_creates_task(self):
        resp = self._post("run_gate", {"action": "run_gate", "event_id": "SC-CODEX-0001"})
        self.assertEqual(resp.status_code, 200)
        result = resp.json()["result"]
        self.assertEqual(result["status"], "queued")
        task = TestTask.objects.get(task_id=result["task_id"])
        self.assertEqual(task.action, "run_gate")
        self.assertEqual(task.event_id, "SC-CODEX-0001")

    def test_run_gate_idempotency_reuses_task(self):
        payload = {"action": "run_gate", "event_id": "SC-CODEX-IDEM", "idempotency_key": "same-key"}
        first = self._post("run_gate", payload).json()["result"]
        second = self._post("run_gate", payload).json()["result"]
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["task_id"], second["task_id"])
        self.assertEqual(TestTask.objects.filter(event_id="SC-CODEX-IDEM").count(), 1)

    def test_run_gate_rejects_non_whitelist(self):
        resp = self._post("run_gate", {"action": "exec_shell", "event_id": "x"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("error", resp.json()["result"])
        self.assertFalse(TestTask.objects.filter(action="exec_shell").exists())

    def test_deactivated_token_401(self):
        self.token.active = False
        self.token.save()
        resp = self._post("list_submissions")
        self.assertEqual(resp.status_code, 401)

    def test_token_use_audited(self):
        self._post("get_ops_state")
        self.assertTrue(
            AuditEvent.objects.filter(actor="codex:test_runner", action="tool:get_ops_state").exists()
        )

    def test_rate_limit_429(self):
        for _ in range(30):
            self._post("list_submissions")
        resp = self._post("list_submissions")
        self.assertEqual(resp.status_code, 429)


class TaskRunnerTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for name in ("events", "reports", "state"):
            (self.root / name).mkdir()
        self.script = self.root / "release_manager.py"
        self.script.write_text("# fixed test runner", encoding="utf-8")
        self.settings = override_settings(
            OPS_STATUS_DIR=self.root,
            OPS_RELEASE_MANAGER_PATH=str(self.script),
            OPS_RUNNER_TIMEOUT=10,
        )
        self.settings.enable()

    def tearDown(self):
        self.settings.disable()
        self.temp.cleanup()
        super().tearDown()

    def _event(self, event_id, status="RECEIVED"):
        event_dir = self.root / "events" / event_id
        event_dir.mkdir()
        (event_dir / "manifest.json").write_text(
            json.dumps({"event_id": event_id, "release_id": "sc-test", "status": status}),
            encoding="utf-8",
        )

    def _task(self, event_id, action="run_gate"):
        return TestTask.objects.create(
            task_id=f"task-{event_id}", action=action, event_id=event_id,
            requested_by="tester", idempotency_key=f"key-{event_id}", status="queued",
        )

    def test_runner_executes_fixed_gate_and_writes_audit(self):
        self._event("EVT-001")
        task = self._task("EVT-001")

        def fake_command(argv, **kwargs):
            self.assertEqual(argv[-1], "process-next")
            self.assertNotIn("EVT-001", argv)  # 事件仅由受控队首校验选择，不拼接进命令
            (self.root / "reports" / "run-1-EVT-001.json").write_text(
                json.dumps({"event_id": "EVT-001", "result": "PASS"}), encoding="utf-8"
            )
            return subprocess.CompletedProcess(argv, 0, "PROCESSED", "")

        result = task_runner.run_once(command_runner=fake_command)
        self.assertEqual(result.task_id, task.task_id)
        self.assertEqual(result.status, TestTask.Status.SUCCEEDED)
        self.assertTrue(AuditEvent.objects.filter(action="execute:run_gate", result="succeeded").exists())
        self.assertFalse((self.root / "state" / "e-task-runner.lock").exists())

    def test_runner_reads_completed_event_without_reexecuting(self):
        self._event("EVT-002", status="STABLE")
        (self.root / "reports" / "run-2-EVT-002.json").write_text(
            json.dumps({"event_id": "EVT-002", "result": "PASS"}), encoding="utf-8"
        )
        self._task("EVT-002")

        def forbidden(*args, **kwargs):
            raise AssertionError("completed event must not execute process-next")

        result = task_runner.run_once(command_runner=forbidden)
        self.assertEqual(result.status, TestTask.Status.SUCCEEDED)
        self.assertIn("existing_report", result.result_summary)

    def test_runner_rejects_non_head_event(self):
        self._event("EVT-001")
        self._event("EVT-002")
        self._task("EVT-002")
        result = task_runner.run_once(command_runner=lambda *a, **k: None)
        self.assertEqual(result.status, TestTask.Status.FAILED)
        self.assertIn("队首", result.result_summary)

    def test_idle_runner_can_poll_without_repeating_idle_log(self):
        command = RunOpsTasksCommand()
        command.stdout = StringIO()
        with patch(
            "collab_console.management.commands.run_ops_tasks.sync_mechanism_records",
            return_value={"events": 0, "reports": 0, "versions": 0},
        ), patch(
            "collab_console.management.commands.run_ops_tasks.run_once",
            return_value=None,
        ):
            self.assertEqual(command._run_one(emit_idle=True), "idle")
            first_output = command.stdout.getvalue()
            self.assertIn("NO_QUEUED_TASK", first_output)
            command.stdout.seek(0)
            command.stdout.truncate(0)
            self.assertEqual(command._run_one(emit_idle=False), "idle")
            self.assertEqual(command.stdout.getvalue(), "")

    def test_state_sync_populates_submissions_reports_and_versions(self):
        self._event("EVT-SYNC", status="STABLE")
        event_manifest = self.root / "events" / "EVT-SYNC" / "manifest.json"
        event_manifest.write_text(
            json.dumps({
                "event_id": "EVT-SYNC", "release_id": "sc-sync", "status": "STABLE",
                "module_id": "D", "author": "测试者", "archive_sha256": "a" * 64,
                "base_release": "sc-base", "changed_paths": ["debug/services/codex_service.py"],
                "created_at": "2026-10-04T20:00:00+08:00",
            }, ensure_ascii=False), encoding="utf-8"
        )
        (self.root / "reports" / "run-9-EVT-SYNC.json").write_text(
            json.dumps({"run_id": "run-9-EVT-SYNC", "event_id": "EVT-SYNC", "result": "PASS"}),
            encoding="utf-8",
        )
        (self.root / "state" / "state.json").write_text(
            json.dumps({"current": "sc-sync", "previous": "sc-base", "usable": {"D": ["sc-base", "sc-sync"]}}),
            encoding="utf-8",
        )
        result = sync_mechanism_records()
        self.assertEqual(result, {"events": 1, "reports": 1, "versions": 2})
        record = SubmissionRecord.objects.get(submission_id="EVT-SYNC")
        self.assertEqual(record.status, "STABLE")
        self.assertEqual(record.reports.get().gate_result, "PASS")
        self.assertEqual(ModuleVersionSummary.objects.get(module_id="D", version="sc-sync").status, "STABLE")

    def test_state_sync_includes_early_rejected_collaboration_upload(self):
        incoming = self.root / "incoming" / "collaboration" / "SC-REJECTED-001"
        incoming.mkdir(parents=True)
        (incoming / "metadata.json").write_text(
            json.dumps({
                "submission_id": "SC-REJECTED-001",
                "uploader_name": "黄恩琪",
                "module_id": "C",
                "original_filename": "studycheck-module-c-source-submit-v1.0-20261005.zip",
                "size_bytes": 55209,
                "sha256": "b" * 64,
                "received_at": "2026-10-05T02:30:00+08:00",
                "status": "REJECTED",
                "reason": "changed_paths 与 ZIP 内文件不一致",
            }, ensure_ascii=False),
            encoding="utf-8",
        )

        result = sync_mechanism_records()

        self.assertEqual(result, {"events": 1, "reports": 1, "versions": 0})
        record = SubmissionRecord.objects.get(submission_id="SC-REJECTED-001")
        self.assertEqual(record.status, "REJECTED")
        self.assertEqual(record.original_filename, "studycheck-module-c-source-submit-v1.0-20261005.zip")
        self.assertEqual(record.reports.get().gate_result, "REJECTED")
        self.assertIn("changed_paths", record.reports.get().summary)
