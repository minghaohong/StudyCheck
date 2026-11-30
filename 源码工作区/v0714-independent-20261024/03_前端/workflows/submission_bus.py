"""v0.6.0 提交可靠性的唯一门面（submission bus）。

所有「把提交送到云端」的代码都必须经过这里，保证：

* 先落库再上传——断网也不会丢；
* 只有拿到服务器回执（``receipt_no`` / ``submission_id``）才返回 ``ok=True``；
* 失败按指数退避排队，进程重启后仍能补传；
* 每一笔都能在「提交可靠性中心」按提交编号查回来。

调用方（桌面提交、Web 提交、手动重试、后台补传）不需要再各自处理重试。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from storage import submission_outbox, submission_store
from workflows import cloud_submit, runtime_context, submit_review


def _content_hash(submission: dict[str, Any]) -> str:
    existing = str(submission.get("content_sha256") or "").strip()
    if existing:
        return existing
    upload_path = Path(str(submission.get("review_upload_json_path") or "").strip())
    if upload_path.is_file():
        digest = hashlib.sha256()
        with upload_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    return ""


def _assignment_key(submission: dict[str, Any]) -> str:
    for key in ("assignment_key", "assignment_id", "assignment_name"):
        value = str(submission.get(key) or "").strip()
        if value:
            return value
    payload = _payload(submission)
    for key in ("assignment_key", "assignment_id", "assignment_name"):
        value = str(payload.get(key) or "").strip()
        if value:
            return value
    return ""


def _learning_day_key(submission: dict[str, Any]) -> str:
    value = str(submission.get("learning_day_key") or "").strip()
    if value:
        return value
    payload = _payload(submission)
    return str(payload.get("learning_day_key") or "").strip()


def _payload(submission: dict[str, Any]) -> dict[str, Any]:
    try:
        raw = submission.get("self_check_json")
        data = json.loads(str(raw or "{}"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def receipt_number(remote: dict[str, Any]) -> str:
    """从服务器响应里取可读提交编号；没有回执就返回空串。"""
    if not isinstance(remote, dict) or remote.get("ok") is not True:
        return ""
    direct = str(remote.get("receipt_no") or "").strip()
    if direct:
        return direct
    receipts = remote.get("receipts")
    if isinstance(receipts, list):
        for item in receipts:
            if isinstance(item, dict):
                value = str(item.get("receipt_no") or item.get("submission_id") or "").strip()
                if value:
                    return value
    return ""


def _enqueue(submission: dict[str, Any]) -> dict[str, Any] | None:
    """落库排队。本地库不可写时返回 None，调用方降级为直传，不挡住用户提交。"""
    try:
        return submission_outbox.enqueue(
            runtime_context.DB_PATH,
            submission_id=str(submission.get("id") or ""),
            student_id=str(submission.get("student_id") or ""),
            assignment_key=_assignment_key(submission),
            learning_day_key=_learning_day_key(submission),
            content_sha256=_content_hash(submission),
        )
    except Exception:
        return None


# 这些状态码是「服务器明确拒绝」，不是「没确认」，反查没有意义。
_DEFINITIVE_REJECTIONS = {400, 401, 403, 404, 409, 410, 413, 422}


def _confirm_landed(submission: dict[str, Any], remote: dict[str, Any]) -> dict[str, Any] | None:
    """提交结果不确定时，用本地提交号问一次云端「这条在不在」。

    返回带回执的成功结果；确认不到（或不该确认）返回 ``None``，让调用方按失败处理。
    只做「失败→成功」的纠正，永远不会把失败说成成功。
    """
    status_code = remote.get("status_code")
    if isinstance(status_code, int) and status_code in _DEFINITIVE_REJECTIONS:
        return None
    submission_id = str(submission.get("id") or "").strip()
    if not submission_id:
        return None
    try:
        content_hash = _content_hash(submission)
        if content_hash:
            lookup = cloud_submit.fetch_submission_receipt(
                submission_id,
                content_sha256=content_hash,
            )
        else:
            # 0.9.0 等旧记录没有本地内容哈希，继续保持仅按提交号恢复。
            lookup = cloud_submit.fetch_submission_receipt(submission_id)
    except Exception:
        return None
    if lookup.get("found") is not True:
        return None
    # v0.9.9：只认「严格命中」。服务端的宽查询（学校写法放宽、作业名前缀互含）
    # 是给运维排查用的，不能拿来确认这次提交成功 —— 否则一条相似的历史记录
    # 就会被当成「你交了」，直接制造假成功。
    if lookup.get("strict") is not True:
        return None
    latest = lookup.get("latest") if isinstance(lookup.get("latest"), dict) else {}
    if str(latest.get("submission_id") or "").strip() != submission_id:
        return None
    if (latest.get("match") or {}).get("submission_id") != "exact":
        return None
    # 新提交同时按提交号和内容确认，不能把同号但不同内容的记录当成已落云端。
    # 老版本没有内容哈希时保留仅按提交号确认，避免破坏在校旧客户端的补传兼容。
    if content_hash:
        if str(latest.get("content_sha256") or "").strip().casefold() != content_hash.casefold():
            return None
        if (latest.get("match") or {}).get("content_sha256") != "exact":
            return None
    receipt = cloud_submit.receipt_from_lookup(lookup)
    if not receipt.get("receipt_no"):
        return None
    receipt["recovered_by_lookup"] = True
    return {
        "ok": True,
        "queued": False,
        "state": submission_outbox.STATE_SENT,
        "receipt_no": receipt["receipt_no"],
        "error": "",
        "retryable": False,
        "submission_id": submission_id,
        "receipts": [receipt],
        "recovered_by_lookup": True,
    }


def _send_one(submission: dict[str, Any], outbox_row: dict[str, Any] | None) -> dict[str, Any]:
    """真正发一次 HTTP；结果写回 outbox 与本地 submissions。"""
    submission_id = str(submission.get("id") or "")
    outbox_id = str((outbox_row or {}).get("id") or "")

    remote = cloud_submit.submit_review_result(submission)

    if remote.get("skipped") is True:
        # 未配置云端地址：不算失败，保持排队，等配置好后补传。
        if outbox_id:
            submission_outbox.mark_failed(
                runtime_context.DB_PATH,
                outbox_id,
                error=str(remote.get("error") or "未配置云端后端地址"),
                error_code="CLOUD_NOT_CONFIGURED",
                retryable=True,
            )
        submit_review.update_local_submission_status(submission_id, "cloud_submit_skipped")
        return {
            "ok": False,
            "skipped": True,
            "queued": True,
            "state": submission_outbox.STATE_FAILED,
            "receipt_no": "",
            "error": str(remote.get("error") or "未配置云端后端地址"),
            "error_code": "CLOUD_NOT_CONFIGURED",
            "retryable": True,
            "submission_id": submission_id,
        }

    receipt_no = receipt_number(remote)
    confirmed = remote.get("ok") is True
    if confirmed and not receipt_no:
        # 服务器已确认收到但没给可读编号（老版本服务端）：用本地提交号兜底，
        # 保证既不会误报成功，也不会因为缺编号而永远卡在队列里。
        receipt_no = str(submission.get("id") or "")
        if not receipt_no:
            confirmed = False
    if confirmed:
        if outbox_id:
            submission_outbox.mark_sent(
                runtime_context.DB_PATH,
                outbox_id,
                receipt_no=receipt_no,
                receipt=remote,
            )
        submit_review.update_local_submission_with_receipt(submission_id, remote)
        if not (isinstance(remote.get("receipts"), list) and remote.get("receipts")):
            submit_review.update_local_submission_status(submission_id, "submitted")
        # 状态写入之后再读一次，避免把旧状态当成提交结果。
        latest = submission_store.get_submission(runtime_context.DB_PATH, submission_id) or {}
        return {
            "ok": True,
            "queued": False,
            "state": submission_outbox.STATE_SENT,
            "receipt_no": receipt_no,
            "error": "",
            "retryable": False,
            "submission_id": submission_id,
            "local_status": str(latest.get("status") or "submitted"),
            "receipts": remote.get("receipts") if isinstance(remote.get("receipts"), list) else [],
        }

    # 到这里说明服务器没有给出回执。但「没回执」分两种：真的没到，和
    # 「到了、响应在路上丢了」。后者若按失败处理，学生会收到「提交失败」并重交，
    # 老师那边则是同一份作业两条记录——这正是「显示已交、后台对不上」的来源之一。
    recovered = _confirm_landed(submission, remote)
    if recovered:
        if outbox_id:
            submission_outbox.mark_sent(
                runtime_context.DB_PATH,
                outbox_id,
                receipt_no=str(recovered.get("receipt_no") or ""),
                receipt={"receipts": recovered.get("receipts"), "recovered_by_lookup": True},
            )
        submit_review.update_local_submission_with_receipt(
            submission_id, {"receipts": recovered.get("receipts")}
        )
        latest = submission_store.get_submission(runtime_context.DB_PATH, submission_id) or {}
        recovered["local_status"] = str(latest.get("status") or "submitted")
        return recovered

    error_code = "NO_RECEIPT"
    retryable = bool(remote.get("retryable")) or not remote.get("status_code")
    if remote.get("ok") is True and not receipt_no:
        error_code = "RECEIPT_MISSING"
        retryable = True
    needs_reactivation = remote.get("needs_reactivation") is True
    if needs_reactivation:
        # M6(SC-05): 设备令牌失效不是网络抖动，重试无意义；给红级 UI 一个
        # 可识别的错误码（DEVICE_TOKEN_INVALID），由它在可靠性中心挂激活入口。
        # 人话提示已在 remote["error"] 里（cloud_error_message 给的）。
        error_code = "DEVICE_TOKEN_INVALID"
        retryable = False
    if outbox_id:
        submission_outbox.mark_failed(
            runtime_context.DB_PATH,
            outbox_id,
            error=str(remote.get("error") or "服务器未返回提交回执"),
            error_code=error_code,
            retryable=retryable,
        )
    submit_review.update_local_submission_status(submission_id, "cloud_submit_failed")
    return {
        "ok": False,
        "queued": retryable,
        "state": submission_outbox.STATE_FAILED if retryable else submission_outbox.STATE_DEAD,
        "receipt_no": "",
        "error": str(remote.get("error") or "服务器未返回提交回执"),
        "error_code": error_code,
        "retryable": retryable,
        "needs_reactivation": needs_reactivation,
        "submission_id": submission_id,
    }


def deliver(submission: dict[str, Any]) -> dict[str, Any]:
    """提交一次：入队 → 立即尝试 → 回执落库。"""
    if not isinstance(submission, dict) or not str(submission.get("id") or "").strip():
        return {"ok": False, "error": "提交记录无效。", "receipt_no": "", "queued": False}

    row = _enqueue(submission)
    if row is None:
        # 本地库不可写：直接发一次，最多丢队列能力，但不能挡住提交。
        return _send_one(submission, None)
    if str(row.get("state") or "") == submission_outbox.STATE_SENT:
        # 同内容已经成功送过，直接复用回执，不重复上传。
        return {
            "ok": True,
            "queued": False,
            "state": submission_outbox.STATE_SENT,
            "receipt_no": str(row.get("receipt_no") or ""),
            "error": "",
            "retryable": False,
            "submission_id": str(submission.get("id") or ""),
            "deduplicated": True,
        }

    outbox_id = str(row.get("id") or "")
    try:
        claimed = [
            item
            for item in submission_outbox.claim(runtime_context.DB_PATH, 1)
            if str(item.get("id") or "") == outbox_id
        ]
    except Exception:
        # 领取失败（库锁住等）就别排队了，直接发一次。
        return _send_one(submission, row)
    if not claimed:
        # 被别的 worker 抢先领取，交给后台补传。
        return {
            "ok": False,
            "queued": True,
            "state": submission_outbox.STATE_UPLOADING,
            "receipt_no": "",
            "error": "提交已进入补传队列，正在等待其它上传任务完成。",
            "retryable": True,
            "submission_id": str(submission.get("id") or ""),
        }
    return _send_one(submission, claimed[0])


def flush(limit: int = 5) -> dict[str, Any]:
    """补传一批到期的排队任务。

    P2：本轮只发 limit 条、失败即停，剩下的不会自动补传；调用方（弹窗）
    原来只看到 processed/sent，不知道还剩多少。返回里加 ``remaining``：
    本轮结束后 outbox 里仍待补传的条数（含退避中的失败项），让前端一次
    说清「本次补传 N 条，还剩 M 条待补传」。不改成分批多跑几轮：失败项
    已进阶梯退避（next_attempt_at 在未来），同一轮再 claim 也取不到它；
    只能取到别的到期项，而失败多半是断网/服务端异常，再发也只会白等
    超时；客户端已有 2 分钟轮询 + 恢复联网时自动补传，退避到期会再跑。
    """
    claimed = submission_outbox.claim(runtime_context.DB_PATH, max(1, min(int(limit or 5), 20)))
    results: list[dict[str, Any]] = []
    for row in claimed:
        submission = submission_store.get_submission(
            runtime_context.DB_PATH, str(row.get("submission_id") or "")
        )
        if not submission:
            submission_outbox.mark_failed(
                runtime_context.DB_PATH,
                str(row.get("id") or ""),
                error="本地提交记录已被删除。",
                error_code="LOCAL_RECORD_MISSING",
                retryable=False,
            )
            results.append({
                "submission_id": str(row.get("submission_id") or ""),
                "ok": False,
                "error": "本地提交记录已被删除。",
            })
            continue
        outcome = _send_one(submission, row)
        results.append({
            "submission_id": str(row.get("submission_id") or ""),
            "ok": bool(outcome.get("ok")),
            "receipt_no": str(outcome.get("receipt_no") or ""),
            "error": str(outcome.get("error") or ""),
        })
        # 断网或服务器异常时同一轮继续发只会白等超时：失败即停，交给下一轮退避。
        if not outcome.get("ok"):
            break
    try:
        remaining = int(submission_outbox.stats(runtime_context.DB_PATH).get("pending") or 0)
    except Exception:
        # 统计读不到也不影响本轮结果：调用方按「无剩余」处理。
        remaining = 0
    return {
        "ok": all(item["ok"] for item in results) if results else True,
        "processed": len(results),
        "sent": sum(1 for item in results if item["ok"]),
        "remaining": remaining,
        "results": results,
    }


def retry(submission_id: str) -> dict[str, Any]:
    """对单条提交手动重试（含死信复活）。"""
    submission = submission_store.get_submission(runtime_context.DB_PATH, submission_id)
    if not submission:
        raise ValueError("找不到这条本地提交记录。")
    row = submission_outbox.find_by_submission(runtime_context.DB_PATH, submission_id)
    if row:
        if str(row.get("state") or "") == submission_outbox.STATE_DEAD:
            submission_outbox.reset_dead(runtime_context.DB_PATH, str(row.get("id") or ""))
        # submissions 表没有 learning_day_key 列，直接用库里的行重建会丢掉这个字段，
        # _enqueue 的幂等键随之改变 → 同一次提交多出一行影子记录：旧行永远滞留在
        # 重试循环里直至死信。把出队行携带的字段盖回重建的 submission，保证幂等键
        # 与首次入队完全一致（同一行被复用，而不是再开一行）。
        for field in ("learning_day_key", "content_sha256", "assignment_key"):
            value = str(row.get(field) or "").strip()
            if value and not str(submission.get(field) or "").strip():
                submission[field] = value
    return deliver(submission)


def center(limit: int = 50) -> dict[str, Any]:
    """提交可靠性中心快照：统计 + 明细 + 提交编号。"""
    items = submission_outbox.list_items(runtime_context.DB_PATH, limit=limit)
    decorated: list[dict[str, Any]] = []
    for item in items:
        submission = submission_store.get_submission(
            runtime_context.DB_PATH, str(item.get("submission_id") or "")
        ) or {}
        receipt: dict[str, Any] = {}
        try:
            raw = json.loads(str(item.get("receipt_json") or "{}"))
            receipt = raw if isinstance(raw, dict) else {}
        except (TypeError, ValueError, json.JSONDecodeError):
            receipt = {}
        decorated.append({
            "outbox_id": str(item.get("id") or ""),
            "submission_id": str(item.get("submission_id") or ""),
            "receipt_no": str(item.get("receipt_no") or ""),
            "state": str(item.get("state") or ""),
            "state_label": str(item.get("state_label") or ""),
            "retryable": bool(item.get("retryable")),
            "attempt_count": int(item.get("attempt_count") or 0),
            "max_attempts": int(item.get("max_attempts") or 0),
            "next_attempt_at": str(item.get("next_attempt_at") or ""),
            "last_error": str(item.get("last_error") or ""),
            "last_error_code": str(item.get("last_error_code") or ""),
            "sent_at": str(item.get("sent_at") or ""),
            "created_at": str(item.get("created_at") or ""),
            "assignment_key": str(item.get("assignment_key") or ""),
            "learning_day_key": str(item.get("learning_day_key") or ""),
            "assignment_name": str(submission.get("assignment_name") or ""),
            "cloud_status": str(receipt.get("status") or ""),
            "received_at": str(receipt.get("received_at") or ""),
            "version": receipt.get("version"),
        })
    return {
        "ok": True,
        "stats": submission_outbox.stats(runtime_context.DB_PATH),
        "items": decorated,
    }
