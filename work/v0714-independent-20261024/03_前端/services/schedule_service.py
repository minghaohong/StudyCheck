"""课表的上层服务：预览/确认、文本兜底解析、云端上传与拉取。

只有这里会碰网络；纯规则都在 ``services.schedule_model``，本地持久化在
``storage.schedule_store``。这样换 UI 或写测试时不需要起 HTTP。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from services import schedule_model
from services.http_compat import urlopen as compat_urlopen
from storage import schedule_store
from workflows import runtime_context


class ScheduleSyncError(ValueError):
    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.detail = detail or {}


def preview(payload: Any) -> dict[str, Any]:
    """给学生看的预览：规范化结果 + 问题列表 + 汇总；error 级问题阻止确认。"""
    normalized = schedule_model.normalize(payload)
    issues = schedule_model.issues_for(normalized)
    return {
        "schedule": normalized,
        "issues": issues,
        "blocking": [item for item in issues if item["level"] == "error"],
        "conflicts": len([item for item in issues if item["code"] == "TIME_CONFLICT"]),
        "summary": schedule_model.summarize(normalized),
        "fingerprint": schedule_model.fingerprint(normalized),
    }


def save_draft(payload: Any) -> dict[str, Any]:
    return schedule_store.save_draft(payload)


def confirm(payload: Any) -> dict[str, Any]:
    return schedule_store.confirm(payload)


def status() -> dict[str, Any]:
    return schedule_store.status()


def parse_text(text: str, image: str = "") -> dict[str, Any]:
    """解析学生粘贴的课表文本，或从图片提取后解析。

    - 纯文本：先 `schedule_codex`，不行退回逐行规则。
    - 带图片（base64 data URL）：Codex 读图提取 → 失败退 Windows OCR 离线兜底。
      识别出的文字放进 extracted_text，界面在解析不出条目时回填文本框，
      让学生手工修，而不是干瞪眼一个条目都没有。
    两条路都解析不了就如实返回空 + 原文，界面把「没读懂」的行显示出来。
    """
    raw = str(text or "")
    extracted_text = ""
    engine_hint = "text"

    # 图片输入：先提取文字
    if image and image.startswith("data:image"):
        extracted_text, image_engine = _extract_text_from_image(image)
        engine_hint = image_engine
        if extracted_text:
            raw = extracted_text + ("\n" + raw if raw.strip() else "")
        else:
            # 什么都没认出来：明确告知，不能静默给 0 条。
            return {
                "entries": [],
                "unparsed": [
                    "照片没有识别成功（可能是网络不通或图片太模糊）。"
                    "可以直接把课表内容打在下面文本框，格式：周一 08:00-09:40 高等数学 A101"
                ],
                "engine": "image-failed",
                "confidence": 0,
                "extracted_text": "",
            }

    try:
        from services import schedule_codex

        result = schedule_codex.parse_course_text(raw)
        if result.get("ok") and result.get("entries"):
            return {
                "entries": result["entries"],
                "unparsed": result.get("unparsed") or [],
                "engine": result.get("engine") or engine_hint,
                "confidence": result.get("confidence") or 0,
                "extracted_text": extracted_text,
            }
    except Exception:
        pass
    entries = schedule_model.parse_simple_lines(raw)
    parsed = {entry["evidence"] for entry in entries}
    unparsed = [
        line.strip() for line in raw.splitlines()
        if line.strip() and line.strip() not in parsed
    ]
    if image and not entries and extracted_text:
        unparsed.append(
            "已从照片认出文字但没自动整理成课表，文字已填入文本框，请核对后点「解析并预览」。"
        )
    return {
        "entries": entries,
        "unparsed": unparsed,
        "engine": engine_hint,
        "confidence": 0.6 if entries else 0,
        "extracted_text": extracted_text,
    }


def _extract_text_from_image(data_url: str) -> tuple[str, str]:
    """从 base64 图片提取课表文字。返回 (文字, 引擎名)。

    顺序：Codex 读图（效果最好）→ Windows OCR 离线兜底 → 空串。
    图片原图留在本机临时目录，解析完立即删除，不上传。
    """
    import base64
    import re
    import tempfile
    from pathlib import Path

    # 解析 data URL
    match = re.match(r"data:image/(\w+);base64,(.+)", data_url, re.DOTALL)
    if not match:
        return "", "image-failed"
    ext = match.group(1) or "png"
    try:
        image_bytes = base64.b64decode(match.group(2))
    except Exception:
        return "", "image-failed"

    tmp_dir = None
    try:
        tmp_dir = tempfile.mkdtemp(prefix="schedule_photo_")
        img_path = Path(tmp_dir) / f"kb.{ext}"
        img_path.write_bytes(image_bytes)

        text = _ocr_via_codex(img_path, tmp_dir)
        if text:
            return text, "image-codex"
        text = _ocr_via_windows(img_path)
        if text:
            return text, "image-ocr"
        return "", "image-failed"
    except Exception:
        return "", "image-failed"
    finally:
        if tmp_dir:
            import shutil
            try:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            except OSError:
                pass


def _ocr_via_codex(img_path, workdir) -> str:
    """调本地 Codex 读图提取课表文字。

    用日志里验证过的调用方式：提示词从 stdin 进，`--output-last-message`
    把最终答案写文件——stdout 里混着转录噪音，不能直接当答案。
    """
    from pathlib import Path

    from services import schedule_codex

    codex_path = schedule_codex.find_codex_executable()
    if not codex_path:
        return ""

    from services import codex_cli_runtime

    out_file = Path(workdir) / "answer.txt"
    prompt = (
        "请读取当前目录下的图片 " + img_path.name + "（一张课表截图，可能是彩色格子布局"
        "（行=时间段、列=星期），也可能是文字列表）。\n"
        "把课表提取为纯文本，每节课一行，严格用这个格式：\n"
        "星期几 HH:MM-HH:MM 课程名 教室\n"
        "（例如：周一 08:00-09:40 高等数学 A101）\n"
        "星期用周一/周二/周三/周四/周五/周六/周日。教室没有可以省略。\n"
        "只输出课表行，不要解释、不要 markdown、不要代码块。"
    )
    try:
        result = codex_cli_runtime.run_codex_process(
            [
                codex_path, "exec",
                "--cd", str(workdir),
                "--sandbox", "read-only",
                "--skip-git-repo-check",
                "--ephemeral",
                "--output-last-message", str(out_file),
                "-",
            ],
            cwd=Path(workdir),
            timeout=150,
            input_text=prompt,
        )
    except Exception:
        return ""
    # 优先读最终答案文件；没有再从 stdout 尾部找课表行。
    answer = ""
    try:
        if out_file.exists():
            answer = out_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        answer = ""
    if not answer:
        answer = (result.stdout or "").strip()
    return _clean_ocr_output(answer)


def _ocr_via_windows(img_path) -> str:
    """Windows 系统 OCR 离线兜底（winocr，不走网络，梯子坏了也能用）。

    先试网格重建（彩色格子课表按坐标还原成星期×时间段）；
    重建不出网格再退回纯文字，至少把文字捞出来给学生手工整理。
    """
    try:
        from PIL import Image
        from winocr import recognize_pil
    except Exception:
        return ""
    try:
        img = Image.open(img_path)
        op = recognize_pil(img, lang="zh-Hans")
        result = op.get() if hasattr(op, "get") else None
        if result is None:
            import asyncio

            async def _await_op():
                return await op

            result = asyncio.run(_await_op())
        # 1) 网格重建：彩色格子课表 → 规范行
        try:
            from services import schedule_ocr_grid

            entries = schedule_ocr_grid.parse_grid_result(result)
            if entries:
                weekday_names = {1: "周一", 2: "周二", 3: "周三", 4: "周四",
                                 5: "周五", 6: "周六", 7: "周日"}
                lines = []
                for e in entries:
                    line = f"{weekday_names.get(e['weekday'], '')} {e['start']}-{e['end']} {e['course']}"
                    if e.get("location"):
                        line += f" {e['location']}"
                    lines.append(line)
                return "\n".join(lines)
        except Exception:
            pass
        # 2) 退回纯文字
        lines = [str(getattr(line, "text", "")).strip() for line in (result.lines or [])]
        text = "\n".join(line for line in lines if line)
        # 系统 OCR 会把中文字拆成 "高 等 数 学"，压缩单字间空格。
        import re

        text = re.sub(r"(?<=[一-鿿]) (?=[一-鿿])", "", text)
        return _clean_ocr_output(text)
    except Exception:
        return ""


def _clean_ocr_output(text: str) -> str:
    """去掉代码围栏和前后噪音，只留像课表的内容。"""
    import re

    text = str(text or "").strip()
    if not text:
        return ""
    # 剥 markdown 代码块
    fence = re.search(r"```(?:\w+)?\n(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    # 只保留含「星期/周X + 时间」或看起来像课程行的行；其余丢弃。
    kept = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.search(r"(周[一二三四五六日]|星期[一二三四五六日])", s) or re.search(
            r"\d{1,2}[:：]\d{2}", s
        ):
            kept.append(s)
    return "\n".join(kept) if kept else text


def _context() -> dict[str, Any]:
    from services import resubmit_gate

    return resubmit_gate.current_context()


def _post(
    payload: dict[str, Any],
    *,
    allow_missing_code: bool = False,
    self_heal_attempted: bool = False,
) -> dict[str, Any]:
    config = runtime_context.load_config()
    if not config.backend_base_url.strip():
        raise ScheduleSyncError("CLOUD_NOT_CONFIGURED", "尚未配置学习平台云端地址。")
    token = config.backend_api_token.strip()
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers.update({"Authorization": f"Bearer {token}", "X-Homework-Token": token})
    request = urllib.request.Request(
        config.backend_base_url.rstrip("/") + "/api/student-schedule",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST",
    )
    try:
        with compat_urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            error = json.loads(exc.read().decode("utf-8"))
        except (ValueError, OSError):
            error = {}
        # 身份自愈：云端说「没有这个姓名+学校的档案」时清码重建并重试一次。
        # 云端对这个错误返回的是 400（不是 403），所以必须按 error_code 判断。
        if (
            not self_heal_attempted
            and cloud_identity.is_identity_not_found(cloud_identity.error_code_of(error))
        ):
            # 只自愈一次：云端若在「无码建档」时仍回同一个错误码，再递归下去会死循环。
            cloud_identity.forget_recovery_code()
            return _post(
                cloud_identity.without_recovery_code(payload),
                allow_missing_code=True,
                self_heal_attempted=True,
            )
        if exc.code in (404, 501):
            raise ScheduleSyncError("CLOUD_UNSUPPORTED", "老师的后台还没开通课表同步，请联系老师。") from exc
        if exc.code in (401, 403):
            # 云端说「没有这个人的档案」→ 清掉本地恢复码按首次建档重试一次
            # （否则学生会卡在「重同步也是同一个被拒的码」的死循环里）。
            raise ScheduleSyncError(
                "CLOUD_AUTH_REQUIRED",
                cloud_identity.guidance_for(cloud_identity.error_code_of(error)),
            ) from exc
        raise ScheduleSyncError(
            str(error.get("error_code") or "CLOUD_ERROR"),
            str(error.get("message") or f"课表同步失败（HTTP {exc.code}）。"),
            {key: value for key, value in error.items() if key in {"server_revision"}},
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ScheduleSyncError("CLOUD_OFFLINE", "暂时连不上云端，课表已保存在本地，稍后可再上传。") from exc
    if not isinstance(result, dict) or not result.get("ok"):
        raise ScheduleSyncError("CLOUD_RESPONSE_INVALID", "云端课表返回格式无效。")
    # 首次建档时云端会把恢复码随响应带回，立刻存好，否则下一次请求就被 403 挡住。
    if result.get("recovery_code"):
        try:
            from services import resubmit_gate
            resubmit_gate.remember_recovery_code(str(result.get("recovery_code")))
        except Exception:
            pass
    return result


def _identity(payload: dict[str, Any], *, allow_missing_code: bool = False) -> dict[str, Any]:
    context = _context()
    name = str(context.get("student_name") or "").strip()
    school = str(context.get("school_name") or "").strip()
    code = str(context.get("recovery_code") or "").strip()
    # allow_missing_code 只用于身份自愈重建（那次请求就是首次建档，不该带码）。
    if not name or not school or (not code and not allow_missing_code):
        raise ScheduleSyncError("IDENTITY_REQUIRED", "请先在首页完成学校、姓名和云端身份同步。")
    return {**payload, "student_name": name, "school_name": school, "recovery_code": code}


def push() -> dict[str, Any]:
    """上传已确认的课表 + 课表照片凭证；内容没变时服务端不产生新修订。"""
    state = schedule_store.load()
    confirmed = state.get("confirmed")
    if not confirmed:
        raise ScheduleSyncError("NOT_CONFIRMED", "课表还没确认，确认后才能上传。")
    cloud = state.get("cloud") or {}
    remote = _post(_identity({
        "action": "push",
        "schedule": confirmed,
        "base_revision": int(cloud.get("revision") or 0),
        "source": "confirmed",
        # 照片凭证随课表一起上传：教师端核对真实性 + AI 交叉筛查。
        "evidence": state.get("evidence") or [],
    }))
    schedule = remote.get("schedule") or {}
    schedule_store.mark_synced(int(schedule.get("revision") or 0), str(schedule.get("payload_sha256") or ""))
    return {"ok": True, "schedule": schedule, "unchanged": bool(schedule.get("unchanged"))}


def pull(adopt: bool = False) -> dict[str, Any]:
    """拉取云端课表；本地有未上传改动时默认不覆盖，返回冲突让学生决定。"""
    state = schedule_store.load()
    remote = _post(_identity({"action": "fetch"})).get("schedule")
    local_state = schedule_store.status()
    if not remote:
        return {"ok": True, "schedule": None, "adopted": False}
    cloud = state.get("cloud") or {}
    remote_revision = int(remote.get("revision") or 0)
    if local_state["needs_upload"] and remote_revision != int(cloud.get("revision") or 0) and not adopt:
        return {
            "ok": True,
            "schedule": remote,
            "adopted": False,
            "conflict": True,
            "message": "云端已有更新的课表，本地还有未上传的修改，请选择保留哪一版。",
        }
    if adopt or not state.get("confirmed") or remote_revision != int(cloud.get("revision") or 0):
        schedule_store.adopt_remote(remote.get("payload") or {}, remote_revision,
                                    str(remote.get("payload_sha256") or ""))
        return {"ok": True, "schedule": remote, "adopted": True, "conflict": False}
    return {"ok": True, "schedule": remote, "adopted": False, "conflict": False}


def export_csv() -> str:
    state = schedule_store.load()
    confirmed = state.get("confirmed")
    if not confirmed:
        raise ScheduleSyncError("NOT_CONFIRMED", "课表还没确认，没有可导出的内容。")
    return schedule_model.course_table_csv(confirmed)
