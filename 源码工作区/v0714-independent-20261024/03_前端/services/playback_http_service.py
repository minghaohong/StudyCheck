from __future__ import annotations

from email.parser import BytesParser
from email.policy import default as email_policy
import json
from pathlib import Path
import threading
import urllib.parse
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from services import douyin_online, playback_service


@dataclass
class PlaybackCallbacks:
    record_for_token: Callable[[str], dict[str, Any] | None]
    expired_message: Callable[[], str]
    render_player: Callable[[str, dict[str, Any]], str]
    refresh_learning_list: Callable[[], None]
    log: Callable[[str], None]
    save_homework: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]
    upload_attachment: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]
    delete_attachment: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]
    record_progress: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]
    complete_video: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]
    request_resubmit: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]
    resubmit_status: Callable[[dict[str, Any]], dict[str, Any]]
    # 单卡删除 / 重新下载：默认 None，未绑定时路由返回 404「暂不可用」而非 500。
    # 绑定方（desktop/playback_controller.py）用 `callbacks.delete_video = ...` 动态赋值。
    delete_video: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    redownload_video: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    # 补时（"开始补时"）同样默认 None：9.21 的教训是「靠动态挂属性」会漏绑定，
    # 漏了以后表现成 500「暂不可用」，把"没接上线"伪装成"服务出错"。
    activate_resubmit: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    # P0-1：直链过期重解析后，把新直链写回会话记录并落盘；未绑定时只更新内存
    # （下次请求会再次校验，不会拿过期链接去播）。
    save_sessions: Callable[[], None] | None = None


def _send_json(handler: BaseHTTPRequestHandler, data: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    if str(getattr(handler, "command", "GET")).upper() == "HEAD":
        return
    handler.wfile.write(payload)


def _read_json_body(handler: BaseHTTPRequestHandler, max_bytes: int = 1024 * 1024) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or 0)
    body = handler.rfile.read(min(length, max_bytes)) if length > 0 else b"{}"
    content_type = (handler.headers.get("Content-Type") or "").lower()
    if "application/x-www-form-urlencoded" in content_type:
        form = urllib.parse.parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
        return {key: values[-1] if values else "" for key, values in form.items()}
    try:
        data = json.loads(body.decode("utf-8", errors="replace") or "{}")
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _read_multipart_body(handler: BaseHTTPRequestHandler, max_bytes: int = 21 * 1024 * 1024) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    if length > max_bytes:
        raise ValueError("附件太大，单个文件不能超过 20MB。")
    content_type = handler.headers.get("Content-Type") or ""
    body = handler.rfile.read(length)
    message = BytesParser(policy=email_policy).parsebytes(
        b"Content-Type: "
        + content_type.encode("utf-8", errors="replace")
        + b"\r\nMIME-Version: 1.0\r\n\r\n"
        + body
    )
    if not message.is_multipart():
        raise ValueError("附件上传格式错误。")
    payload: dict[str, Any] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        file_name = part.get_filename()
        data = part.get_payload(decode=True) or b""
        if file_name is None:
            payload[str(name)] = data.decode("utf-8", errors="replace")
            continue
        payload["file_name"] = file_name
        payload["content"] = data
        payload["content_type"] = part.get_content_type()
    return payload


def create_handler(callbacks: PlaybackCallbacks) -> type[BaseHTTPRequestHandler]:
    class PlaybackHandler(BaseHTTPRequestHandler):
        # 默认是 HTTP/1.0：每个 206 分段响应完就关连接，视频边播边重连，
        # 表现为"一卡一卡"。所有分支都已显式写 Content-Length，可安全升到 1.1。
        protocol_version = "HTTP/1.1"

        def log_message(self, _format: str, *_args: Any) -> None:
            return

        def do_HEAD(self) -> None:
            # 与 GET 共用同一套响应头（长度/Range/416 语义一致），只是不写 body。
            self.do_GET()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            token = urllib.parse.parse_qs(parsed.query).get("token", [""])[0]
            record = callbacks.record_for_token(token)
            if not record:
                if parsed.path == "/player":
                    self._send_expired_player()
                else:
                    _send_json(self, {"ok": False, "error": callbacks.expired_message()}, HTTPStatus.GONE)
                return
            if parsed.path == "/player":
                self._send_player(token, record)
                return
            if parsed.path == "/video":
                # 视频发送/在线转发同样必须兜底：/player 渲染已修，但 /video 一旦
                # 抛异常，handler 直接断连 → 浏览器又是「未发送任何数据」（PIT-016）。
                try:
                    online_url = str(record.get("online_stream_url") or "").strip()
                    if online_url:
                        # P0-1：播放前校验 dy_q 是否过期；过期强制重解析，禁止复用
                        # 缓存直链（2026-11-21 实证：195/199 会话创建时链接已过期）。
                        # 重解析成功则用新直链并写回记录；失败不拿过期链接去播。
                        if douyin_online.is_stream_url_expired(online_url):
                            fresh_url = douyin_online.resolve_fresh_stream_url(
                                str(record.get("source_url") or ""), online_url
                            )
                            if fresh_url:
                                online_url = fresh_url
                                record["online_stream_url"] = fresh_url
                                record["stream_source"] = "refreshed_stream"
                                try:
                                    if callbacks.save_sessions is not None:
                                        callbacks.save_sessions()
                                except Exception:
                                    pass
                                callbacks.log("在线直链已过期，已重新解析拿到新直链。")
                            else:
                                _send_json(
                                    self,
                                    {"ok": False, "error": "在线视频源已过期且重新解析失败，请重新打开播放页重试。"},
                                    HTTPStatus.BAD_GATEWAY,
                                )
                                return
                        # G 板块：抖音在线播放（套壳监控），本地壳远程代理，不落盘
                        douyin_online.stream_remote_video(self, online_url, source_url=str(record.get("source_url") or ""))
                        return
                    playback_service.send_video_file(self, Path(str(record.get("video_path", ""))))
                except (BrokenPipeError, ConnectionResetError):
                    # 学生关页面/切走导致写失败，属正常，不算故障。
                    self.close_connection = True
                except Exception as exc:  # noqa: BLE001
                    callbacks.log(f"播放视频发送失败：{type(exc).__name__}: {exc}")
                    try:
                        self._send_render_error(exc)
                    except Exception:  # noqa: BLE001 - 响应可能已部分发出，兜底关系
                        self.close_connection = True
                return
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path not in {"/progress", "/complete", "/homework-save", "/attachment-upload", "/attachment-delete", "/resubmit-request", "/resubmit-status", "/resubmit-activate", "/redownload", "/delete-video"}:
                # HTTP/1.1 长连接下，请求体没读完就回响应会把剩余字节当成下一个请求解析，
                # 这两条早退分支直接关连接最安全。
                self.close_connection = True
                self.send_error(HTTPStatus.NOT_FOUND, "Not found")
                return
            token = urllib.parse.parse_qs(parsed.query).get("token", [""])[0]
            record = callbacks.record_for_token(token)
            if not record:
                self.close_connection = True
                _send_json(self, {"ok": False, "error": callbacks.expired_message()}, HTTPStatus.GONE)
                return
            if parsed.path == "/attachment-upload":
                self._handle_attachment_upload(record)
                return
            if parsed.path in {"/redownload", "/delete-video"}:
                self._handle_video_file_action(record, parsed.path)
                return
            event_payload = _read_json_body(self)
            if parsed.path in {"/resubmit-request", "/resubmit-status", "/resubmit-activate"}:
                try:
                    if parsed.path == "/resubmit-request":
                        result = callbacks.request_resubmit(record, event_payload)
                    elif parsed.path == "/resubmit-activate":
                        if callbacks.activate_resubmit is None:
                            # 未绑定 = 这个版本还没上线该功能，用 404 明说，
                            # 不要伪装成 500「服务出错」（9.21：失败要能分辨原因）。
                            _send_json(
                                self,
                                {"ok": False, "error_code": "RESUBMIT_UNAVAILABLE", "error": "这个功能在当前版本还不可用。"},
                                HTTPStatus.NOT_FOUND,
                            )
                            return
                        result = callbacks.activate_resubmit(record)
                    else:
                        result = callbacks.resubmit_status(record)
                    _send_json(self, result)
                except ValueError as exc:
                    code = str(getattr(exc, "code", "RESUBMIT_REJECTED"))
                    _send_json(self, {"ok": False, "error_code": code, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
                except Exception:
                    _send_json(self, {"ok": False, "error_code": "RESUBMIT_UNAVAILABLE", "error": "补交申请暂不可用，请稍后重试。"}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            if parsed.path == "/homework-save":
                self._handle_homework_save(record, event_payload)
                return
            if parsed.path == "/attachment-delete":
                self._handle_attachment_delete(record, event_payload)
                return
            event_payload.setdefault("session_id", record.get("session_id", ""))
            if parsed.path == "/complete":
                self._handle_complete(record, event_payload)
                return
            if str(event_payload.get("event") or "") not in {"loaded", "play", "pause", "seek", "close", "progress"}:
                event_payload["event"] = "progress"
            self._handle_progress(record, event_payload)

        def _handle_homework_save(self, record: dict[str, Any], event_payload: dict[str, Any]) -> None:
            try:
                result = callbacks.save_homework(record, event_payload)
                callbacks.refresh_learning_list()
                saved_dir = str(result.get("saved_homework_dir") or "")
                saved_files = result.get("saved_homework_files") if isinstance(result, dict) else {}
                callbacks.log(f"播放页已保存作业：{saved_dir}")
                # 带上作答窗口状态：还没通过观看核验时窗口尚未开启，播放页要能
                # 明确告诉学生「已暂存，核验后才开 20 分钟窗口」，而不是报保存失败。
                _send_json(
                    self,
                    {
                        "ok": True,
                        "saved_homework_dir": saved_dir,
                        "saved_homework_files": saved_files,
                        "answer_window": result.get("answer_window") if isinstance(result, dict) else {},
                    },
                )
            except ValueError as exc:
                # 作答窗口已结束属于业务拒绝，不该报成 500「服务器出错」。
                _send_json(self, {"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                _send_json(self, {"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _handle_attachment_upload(self, record: dict[str, Any]) -> None:
            try:
                event_payload = _read_multipart_body(self)
                result = callbacks.upload_attachment(record, event_payload)
                callbacks.refresh_learning_list()
                callbacks.log(f"播放页已上传附件：{result.get('field_key', '')} / {result.get('attachment', {}).get('file_name', '')}")
                _send_json(self, {"ok": True, **result})
            except ValueError as exc:
                _send_json(self, {"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                _send_json(self, {"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _handle_attachment_delete(self, record: dict[str, Any], event_payload: dict[str, Any]) -> None:
            try:
                result = callbacks.delete_attachment(record, event_payload)
                callbacks.refresh_learning_list()
                callbacks.log(f"播放页已删除附件：{result.get('field_key', '')}")
                _send_json(self, {"ok": True, **result})
            except (ValueError, FileNotFoundError) as exc:
                _send_json(self, {"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                _send_json(self, {"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _handle_video_file_action(self, record: dict[str, Any], path: str) -> None:
            # 单卡「删除文件 / 重新下载」：回调未绑定时返回 404 语义（功能未上线），
            # 绑定后由 desktop/playback_controller 落到 video_service 的两个纯函数。
            # 删除/重下都是慢操作，但这里直接同步返回结果：删除已做了软删（秒级），
            # 重下由 controller 内部丢线程池后立刻返回 {"started": True}，不阻塞轮询。
            handler = callbacks.delete_video if path == "/delete-video" else callbacks.redownload_video
            if handler is None:
                _send_json(self, {"ok": False, "error": "这个功能在当前版本还不可用。"}, HTTPStatus.NOT_FOUND)
                return
            try:
                result = handler(record)
                if path == "/delete-video":
                    callbacks.refresh_learning_list()
                _send_json(self, {"ok": True, **result} if isinstance(result, dict) else {"ok": True, "result": result})
            except ValueError as exc:
                _send_json(self, {"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                _send_json(self, {"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _handle_complete(self, record: dict[str, Any], event_payload: dict[str, Any]) -> None:
            event_payload["event"] = "complete"
            try:
                result = callbacks.complete_video(record, event_payload)
                callbacks.refresh_learning_list()
            except Exception as exc:
                callbacks.log(f"自动标记完成失败：{exc}")
                _send_json(self, {"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            payload = dict(result) if isinstance(result, dict) else {}
            if payload.get("ok") is False:
                # 观看证据没达标时 complete_video 返回 ok=False（HTTP 仍会是 200），
                # 以前这种「服务端拒绝」被包装成 ok:True 发给播放页，页面显示
                # 「已自动标记完成」，实际视频根本没标记 —— 学生只会看到一直不达标。
                callbacks.log(f"自动标记完成被拒绝：{record.get('title', record.get('video_id', ''))} / {payload.get('error', '')}")
                payload["ok"] = False
                payload.setdefault("error", "当前观看证据尚未达到完成要求，不能标记完成。")
                _send_json(self, payload, HTTPStatus.CONFLICT)
                return
            callbacks.log(f"自动标记完成：{record.get('title', record['video_id'])}")
            _send_json(self, {"ok": True, **payload})

        def _handle_progress(self, record: dict[str, Any], event_payload: dict[str, Any]) -> None:
            try:
                result = callbacks.record_progress(record, event_payload)
            except Exception as exc:
                callbacks.log(f"学习证据记录失败：{exc}")
                _send_json(self, {"ok": False, "error": "学习记录暂时保存失败，请稍后重试。"}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            timer = None
            if isinstance(result, dict):
                timer = result.get("authoritative_timer")
            _send_json(self, {"ok": True, "authoritative_timer": timer})

        def _send_player(self, token: str, record: dict[str, Any]) -> None:
            try:
                payload = callbacks.render_player(token, record).encode("utf-8")
            except Exception as exc:
                # 播放页渲染失败不能让 handler 直接断开连接：浏览器拿到零字节会显示
                # 「127.0.0.1 未发送任何数据」，学生完全看不到原因也无法复制诊断。
                # 这里返回明确的 500 HTML 错误页，保留可复制的诊断文本。
                callbacks.log(f"播放页渲染失败：{type(exc).__name__}: {exc}")
                self._send_render_error(exc)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if str(getattr(self, "command", "GET")).upper() == "HEAD":
                return
            self.wfile.write(payload)

        def _send_render_error(self, exc: Exception) -> None:
            """渲染异常时返回可见错误页，避免浏览器出现空响应。"""
            import html
            from services import playback_page_service as _pps

            detail = html.escape(f"{type(exc).__name__}: {exc}")
            reason = getattr(_pps, "render_error_html", None)
            if callable(reason):
                payload = str(reason(detail)).encode("utf-8")
            else:
                payload = (
                    "<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
                    "<title>播放页暂时不可用</title>"
                    "<body style='font-family:system-ui,sans-serif;padding:32px'>"
                    "<h2>播放页暂时无法加载</h2>"
                    "<p>视频与学习记录没有改动。请回到软件重新打开该视频；若反复出现，复制下方诊断反馈。</p>"
                    f"<pre style='white-space:pre-wrap;background:#f5f5f5;padding:12px'>{detail}</pre>"
                    "</body></html>"
                ).encode("utf-8")
            self.send_response(HTTPStatus.INTERNAL_SERVER_ERROR)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if str(getattr(self, "command", "GET")).upper() == "HEAD":
                return
            self.wfile.write(payload)

        def _send_expired_player(self) -> None:
            try:
                payload = playback_service.expired_player_html(callbacks.expired_message()).encode("utf-8")
            except Exception as exc:  # noqa: BLE001
                callbacks.log(f"过期播放页渲染失败：{type(exc).__name__}: {exc}")
                try:
                    self._send_render_error(exc)
                except Exception:  # noqa: BLE001
                    self.close_connection = True
                return
            self.send_response(HTTPStatus.GONE)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if str(getattr(self, "command", "GET")).upper() == "HEAD":
                return
            self.wfile.write(payload)

    return PlaybackHandler


def start_server(callbacks: PlaybackCallbacks) -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), create_handler(callbacks))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, thread, f"http://{host}:{port}"
