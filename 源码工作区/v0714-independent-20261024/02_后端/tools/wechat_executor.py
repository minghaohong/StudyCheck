"""Run on the dedicated, logged-in Windows WeChat computer.

The server only returns a stable channel id. Exact WeChat group names stay in
the local config, which prevents server display-name changes from misrouting a
message.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def request_json(url: str, token: str, payload: dict) -> tuple[int, dict]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            body = json.loads(error.read().decode("utf-8"))
        except Exception:
            body = {"ok": False, "error": str(error)}
        return error.code, body


def send(skill_dir: Path, target: str, content: str) -> dict:
    command = [
        sys.executable,
        str(skill_dir / "scripts" / "skill_cli.py"),
        "--to", target,
        "--content", content,
        "--no-api",
        "--json",
    ]
    completed = subprocess.run(command, cwd=skill_dir, text=True, capture_output=True, timeout=120)
    output = (completed.stdout or "").strip()
    try:
        result = json.loads(output.splitlines()[-1])
    except (ValueError, IndexError):
        result = {"success": False, "code": "INVALID_RESULT", "message": output or completed.stderr[-500:]}
    result["exit_code"] = completed.returncode
    return result


def run_once(config: dict) -> bool:
    base = str(config["server_url"]).rstrip("/")
    token = str(config["token"])
    status, claimed = request_json(base + "/api/wechat-executor/claim", token, {})
    if status != 200 or not claimed.get("ok"):
        raise RuntimeError(f"领取失败: HTTP {status} {claimed}")
    task = claimed.get("task")
    if not task:
        return False
    channel_id = str(task["channel_id"])
    target = (config.get("channels") or {}).get(channel_id)
    if not target:
        outcome = "failed"
        result = {"success": False, "code": "CHANNEL_NOT_CONFIGURED", "message": channel_id}
    else:
        result = send(Path(config["wechat_skill_dir"]), str(target), str(task["content"]))
        outcome = "succeeded" if result.get("success") and result.get("exit_code") == 0 else "failed"
    completion = {
        "outcome": outcome,
        "error": "" if outcome == "succeeded" else str(result.get("message") or result.get("code") or "发送失败"),
        "evidence": {
            "code": result.get("code"),
            "message": result.get("message"),
            "target": target or "",
            "idempotency_key": task.get("idempotency_key"),
        },
    }
    status, body = request_json(base + f"/api/wechat-executor/tasks/{task['id']}/complete", token, completion)
    if status != 200 or not body.get("ok"):
        raise RuntimeError(f"结果回传失败，禁止继续领取: HTTP {status} {body}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=15)
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    while True:
        worked = run_once(config)
        if args.once:
            return 0
        if not worked:
            time.sleep(max(5, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
