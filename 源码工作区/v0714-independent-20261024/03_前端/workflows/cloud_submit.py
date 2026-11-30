from __future__ import annotations

import base64
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from storage import report_store, runtime_utils
from workflows import runtime_context
from services.http_compat import urlopen as compat_urlopen


ATTACHMENT_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
MAX_ATTACHMENT_COUNT = 20
MAX_ATTACHMENT_SIZE_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENTS_TOTAL_BYTES = 80 * 1024 * 1024


class AttachmentCollectionError(ValueError):
    pass


def collect_submission_attachments(source_path: Path, result_student_id: str) -> list[dict[str, Any]]:
    """Collect only supported images referenced by persisted homework JSON."""
    if not source_path.is_dir():
        return []

    source_root = source_path.resolve()
    image_paths: list[Path] = []
    seen_paths: set[Path] = set()
    for json_path in sorted(source_path.rglob("*.json")):
        try:
            homework = json.loads(json_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, TypeError):
            continue
        attachment_map = homework.get("attachments") if isinstance(homework, dict) else None
        if not isinstance(attachment_map, dict):
            continue
        homework_dir = json_path.parent.resolve()
        for entries in attachment_map.values():
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                saved_path = str(entry.get("saved_path") or "").strip()
                if not saved_path:
                    continue
                image_path = (homework_dir / saved_path).resolve(strict=False)
                try:
                    image_path.relative_to(homework_dir)
                    image_path.relative_to(source_root)
                except ValueError as exc:
                    raise AttachmentCollectionError(
                        f"附件“{entry.get('file_name') or Path(saved_path).name}”路径不在当前作业目录内。"
                    ) from exc
                if image_path.suffix.casefold() not in ATTACHMENT_CONTENT_TYPES:
                    continue
                if not image_path.is_file() or image_path.is_symlink():
                    raise AttachmentCollectionError(
                        f"附件“{entry.get('file_name') or image_path.name}”文件不存在，无法上传。"
                    )
                if image_path not in seen_paths:
                    seen_paths.add(image_path)
                    image_paths.append(image_path)
    image_paths.sort()
    if len(image_paths) > MAX_ATTACHMENT_COUNT:
        raise AttachmentCollectionError(f"作业照片不能超过 {MAX_ATTACHMENT_COUNT} 张。")

    attachments: list[dict[str, Any]] = []
    total_size = 0
    for image_path in image_paths:
        size = image_path.stat().st_size
        if size > MAX_ATTACHMENT_SIZE_BYTES:
            raise AttachmentCollectionError(f"照片“{image_path.name}”超过 20MB，无法上传。")
        total_size += size
        if total_size > MAX_ATTACHMENTS_TOTAL_BYTES:
            raise AttachmentCollectionError("本次作业照片总大小超过 80MB，无法上传。")

        content = image_path.read_bytes()
        attachments.append(
            {
                "result_student_id": result_student_id,
                "file_name": image_path.name,
                "content_type": ATTACHMENT_CONTENT_TYPES[image_path.suffix.casefold()],
                "size": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
                "content_base64": base64.b64encode(content).decode("ascii"),
            }
        )
    return attachments


def _result_student_id(payload: dict[str, Any], submission: dict[str, Any]) -> str:
    configured_student_id = str(submission.get("student_id") or "").strip()
    results = payload.get("results")
    if not isinstance(results, list):
        return configured_student_id
    result_ids = [
        str(result.get("student_id") or "").strip()
        for result in results
        if isinstance(result, dict)
    ]
    if configured_student_id and configured_student_id in result_ids:
        return configured_student_id
    if len(result_ids) == 1 and result_ids[0]:
        return result_ids[0]
    return configured_student_id


def cloud_error_message(status_code: int, response_body: str) -> str:
    try:
        data = json.loads(response_body) if response_body.strip() else {}
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}

    error_code = str(data.get("error_code") or "").strip()
    message = str(data.get("message") or "").strip()
    if error_code == "ASSIGNMENT_CLOSED":
        return message or "作业已截止，云端不再接收本作业提交。"
    if error_code == "LEGACY_TOKEN_READ_ONLY":
        return "云端已切换到设备令牌：旧共享凭证只读，请在客户端激活设备令牌后再提交。"
    if is_device_token_invalid(status_code, response_body):
        # M6(SC-05): 接收端对无效/已撤销设备令牌回 401 UNAUTHORIZED，
        # message 为 "device token invalid or revoked"。只有这一种 401
        # 才提示重新激活——共享令牌错仍走下面的通用文案，避免误导。
        return (
            "设备令牌已失效，请重新激活设备："
            "在本机客户端打开设备激活入口，用账号密码或一次性激活码重新领令牌后再提交。"
            "本地作业数据不会删除，也不会自动登录。"
        )
    if error_code == "UNAUTHORIZED":
        return "云端拒绝提交：提交凭证无效或已变更，请联系老师更新软件。"
    if error_code == "INVALID_PAYLOAD":
        return f"云端拒绝提交：提交数据格式不符合要求。{message}".strip()
    if error_code == "DATABASE_CONFLICT":
        return f"云端保存冲突：{message or '请联系老师或管理员处理。'}"
    if status_code == 502:
        return "云端提交接口临时异常，可能是服务器程序处理失败或正在重启，请稍后重试；如果持续出现，请联系老师。"
    if message:
        return f"云端返回 HTTP {status_code}：{message}"
    return f"云端返回 HTTP {status_code}"


def is_device_token_invalid(status_code: int, response_body: str) -> bool:
    """判断一次提交失败是否由设备令牌失效引起（重新激活可恢复）。

    接收端只在一种情况下回 401 UNAUTHORIZED 且 message 含 "device token"：
    客户端带了 X-Device-Token，但核验失败（未知、已撤销、核验接口未配置）。
    其余 401（如共享令牌错）返回 False，不触发重新激活提示。
    """
    try:
        data = json.loads(response_body) if response_body.strip() else {}
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        return False
    if status_code != 401:
        return False
    if str(data.get("error_code") or "").strip() != "UNAUTHORIZED":
        return False
    return "device token" in str(data.get("message") or "").lower()


# 网络层错误：自动重试，文案对用户友好
NETWORK_RETRY_COUNT = 3
NETWORK_RETRY_DELAY_SECONDS = 2.0


def _network_error_message(exc: Exception) -> str:
    reason = str(getattr(exc, "reason", "") or exc)
    lowered = reason.lower()
    if "10054" in lowered or "winerror 10054" in lowered or "connection reset" in lowered or "forced" in lowered or "强迫关闭" in reason or "远程主机" in reason:
        return "网络连接被服务器中断（连接被重置），请检查网络后点击“重试云端提交”。"
    if "timeout" in lowered or "timed out" in lowered:
        return "连接云端超时，请检查网络后点击“重试云端提交”。"
    if "refused" in lowered:
        return "无法连接云端服务器（连接被拒绝），请稍后重试或联系老师。"
    if "name or service" in lowered or "getaddrinfo" in lowered or "dns" in lowered:
        return "无法解析云端地址（DNS 异常），请检查网络后重试。"
    return f"无法连接云端：{reason}"


def fetch_submission_receipt(
    submission_id: str,
    timeout: float = 8.0,
    *,
    content_sha256: str = "",
) -> dict[str, Any]:
    """用本地提交号反查云端是否真的收到了这一份。

    「服务器没回 200」不等于「服务器没收到」：响应可能在路上丢了。这个查询让
    客户端可以事后确认，避免把已入库的提交报成失败、逼学生重交一遍。
    绝不抛异常——查不到就返回 ``found=False``，由调用方决定怎么提示。
    """
    sid = str(submission_id or "").strip()
    if not sid:
        return {"ok": False, "found": False, "error": "缺少本地提交号"}
    try:
        config = runtime_context.load_config()
    except Exception as exc:  # 配置读不出来时不影响主流程
        return {"ok": False, "found": False, "error": f"读取配置失败：{exc}"}
    if not config.backend_base_url.strip():
        return {"ok": False, "found": False, "skipped": True, "error": "未配置云端后端地址"}
    query = {"submission_id": sid}
    content_hash = str(content_sha256 or "").strip().casefold()
    if content_hash:
        query["content_sha256"] = content_hash
    url = config.backend_base_url.rstrip("/") + "/api/submission-receipt?" + urllib.parse.urlencode(query)
    headers = {}
    if config.backend_api_token.strip():
        headers["Authorization"] = f"Bearer {config.backend_api_token.strip()}"
        headers["X-Homework-Token"] = config.backend_api_token.strip()
    # M6(SC-05): 有设备令牌就带上，接收端按令牌归属改写提交身份。
    if config.device_token.strip():
        headers["X-Device-Token"] = config.device_token.strip()
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with compat_urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return {"ok": False, "found": False, "status_code": exc.code, "error": f"云端返回 HTTP {exc.code}"}
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return {"ok": False, "found": False, "retryable": True, "error": _network_error_message(exc)}
    try:
        data = json.loads(body) if body.strip() else {}
    except json.JSONDecodeError:
        return {"ok": False, "found": False, "error": "云端返回的不是合法 JSON"}
    if not isinstance(data, dict):
        return {"ok": False, "found": False, "error": "云端返回的不是 JSON 对象"}
    data.setdefault("found", bool(data.get("items")))
    return data


def receipt_from_lookup(lookup: dict[str, Any]) -> dict[str, Any]:
    """把反查结果整理成和提交成功时同构的回执，方便复用同一条写库路径。"""
    latest = lookup.get("latest") if isinstance(lookup, dict) else None
    if not isinstance(latest, dict):
        return {}
    submission_id = str(latest.get("submission_id") or "").strip()
    if not submission_id:
        return {}
    return {
        "submission_id": submission_id,
        "receipt_no": str(latest.get("receipt_no") or ""),
        "status": str(latest.get("submission_status") or "received") or "received",
        "version": int(latest.get("version") or 1),
        "content_sha256": str(latest.get("content_sha256") or ""),
        "received_at": str(latest.get("received_at") or ""),
        "parent_submission_id": "",
    }


def post_review_results_json(
    url: str, payload: dict[str, Any], token: str, device_token: str = ""
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
    }
    if token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"
    # M6(SC-05): 有设备令牌就带上，接收端按令牌归属改写提交身份。
    if str(device_token or "").strip():
        headers["X-Device-Token"] = str(device_token).strip()

    last_result: dict[str, Any] = {"ok": False, "error": "云端提交未完成（未知网络错误）。"}
    for attempt in range(1, NETWORK_RETRY_COUNT + 1):
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with compat_urlopen(request, timeout=90) as response:
                response_body = response.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(response_body) if response_body.strip() else {}
            except json.JSONDecodeError:
                return {"ok": False, "error": "云端返回的不是合法 JSON", "raw": response_body}
            if not isinstance(data, dict):
                return {"ok": False, "error": "云端返回的不是 JSON 对象", "raw": data}
            data.setdefault("ok", data.get("success") is True)
            return data
        except urllib.error.HTTPError as exc:
            response_body = exc.read().decode("utf-8", errors="replace")
            last_result = {
                "ok": False,
                "error": cloud_error_message(exc.code, response_body),
                "status_code": exc.code,
                "raw": response_body,
            }
            # M6(SC-05): 设备令牌失效时给调用方一个机器可读的标记，
            # 供 workflow 层写出 DEVICE_TOKEN_INVALID 并挂重新激活入口；
            # 文案本身已在 cloud_error_message 里给清。
            if is_device_token_invalid(exc.code, response_body):
                last_result["needs_reactivation"] = True
            # 401/400/403/404/409 为业务性拒绝，重试无意义；5xx/网络错误才重试
            if exc.code in (401, 400, 403, 404, 409):
                return last_result
            if attempt < NETWORK_RETRY_COUNT:
                time.sleep(NETWORK_RETRY_DELAY_SECONDS)
                continue
            return last_result
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_result = {
                "ok": False,
                "error": _network_error_message(exc),
                "raw": str(exc),
                "retryable": True,
            }
            if attempt < NETWORK_RETRY_COUNT:
                time.sleep(NETWORK_RETRY_DELAY_SECONDS)
                continue
            return last_result
        except Exception as exc:
            return {"ok": False, "error": f"云端提交未完成：{exc}"}

    return last_result


def submit_review_result(submission: dict[str, Any]) -> dict[str, Any]:
    """Submit the locally generated review-result JSON to the backend."""
    config = runtime_context.load_config()
    if not config.backend_base_url.strip():
        return {"ok": False, "skipped": True, "error": "未配置云端后端地址"}

    upload_json_path = Path(str(submission.get("review_upload_json_path") or "").strip())
    try:
        # 空路径或目录都视为“无独立上传 JSON”，走 self_check_json 构建 payload
        if upload_json_path.is_file():
            payload = json.loads(upload_json_path.read_text(encoding="utf-8-sig"))
        else:
            self_check = runtime_utils.json_or_empty(submission.get("self_check_json"))
            meta = {
                "student_name": str(submission.get("student_name") or ""),
                "student_id": str(submission.get("student_id") or ""),
                "class_name": str(submission.get("class_name") or ""),
                "school_name": str(submission.get("school_name") or ""),
                "assignment_name": str(submission.get("assignment_name") or ""),
                "submission_version": int(
                    submission.get("submission_version")
                    or self_check.get("submission_version")
                    or 1
                ),
            }
            payload = report_store.build_review_result_upload_payload(
                runtime_context.report_context(),
                str(submission.get("id") or uuid.uuid4().hex[:12]),
                meta,
                self_check,
                Path(str(submission.get("source_path") or "")),
            )
        student_id = _result_student_id(payload, submission)
        source_path_text = str(submission.get("source_path") or "").strip()
        attachments = (
            collect_submission_attachments(Path(source_path_text), student_id)
            if source_path_text
            else []
        )
        if attachments and not student_id:
            return {"ok": False, "error": "无法确定照片所属学生，本次提交未发送。"}
        payload["attachments"] = attachments
        return post_review_results_json(
            config.backend_base_url.rstrip("/") + "/api/review-results",
            payload,
            config.backend_api_token,
            config.device_token,
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
