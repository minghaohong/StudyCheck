"""论文「AI 导读」服务：把又长又难的论文拆成学生能读懂的带读材料。

设计要点：
- 独立模块，只新增、不改 thesis_service / 其他板块。
- 复用 codex_service 的 Codex CLI 检测与调用链（本机 CLI，需登录）。
- 数据落 user_data/data/thesis_guides.json，与论文/其他板块数据隔离。
- 只做学习辅导，AI 结果仅供参考，不代替学生自己阅读与写作。
"""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from storage import path_context
from services import codex_service


GUIDE_FILE = path_context.DATA_DIR / "thesis_guides.json"
MAX_CHARS = 12000


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _load_all() -> dict[str, Any]:
    try:
        data = json.loads(GUIDE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_all(data: dict[str, Any]) -> None:
    GUIDE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = GUIDE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(GUIDE_FILE)


def guide_status(paper_id: str) -> dict[str, Any]:
    """供界面判断：是否已有导读、Codex 是否可用。"""
    status = codex_service.check_available()
    all_data = _load_all()
    has = paper_id in all_data and bool(all_data[paper_id].get("result", {}).get("ok"))
    return {
        "codexAvailable": bool(status.get("ok")),
        "codexMessage": str(status.get("message") or status.get("summary") or ""),
        "hasGuide": has,
    }


def get_guide(paper_id: str) -> dict[str, Any] | None:
    item = _load_all().get(paper_id)
    return item.get("result") if isinstance(item, dict) else None


def _failure_hint(completed: Any, raw: str) -> tuple[str, str]:
    """复用论文板块的错误分类口径，避免几处提示不一致。"""
    stderr = str(getattr(completed, "stderr", "") or "")
    stdout = str(getattr(completed, "stdout", "") or "")
    rc = getattr(completed, "returncode", None)
    combined = "\n".join(p for p in (stderr, stdout, raw) if p).lower()
    auth = ("not logged in", "please log in", "login required", "unauthorized",
            "401", "sign in", "no api key", "需要登录", "请先登录", "未登录", "未授权")
    if any(m in combined for m in auth):
        return ("CODEX_AUTH", "AI 导读需要先登录 Codex：打开“终端”输入 codex login 回车，"
                              "按提示在浏览器登录一次，再回来重试。")
    net = ("connection", "econnreset", "econrefused", "etimedout", "dns", "network",
           "503", "502", "500", "rate limit", "429", "timed out", "timeout",
           "连接", "超时", "网络", "无法访问")
    if any(m in combined for m in net):
        return ("CODEX_NETWORK", "AI 导读时连不上模型服务：多半是网络或服务端临时不可用。"
                                 "请检查电脑能上网，等一两分钟再点一次。")
    if rc not in (0, None):
        tail = (stderr or stdout or raw or "").strip()[-200:]
        return ("CODEX_EXIT", "AI 导读没能完成（进程异常退出，代码 "
                + str(rc) + "）。请重试一次。" + (("\n原始错误：" + tail) if tail else ""))
    return ("CODEX_EMPTY", "AI 导读没有拿到有效结果，请重试一次；"
                           "若反复失败，到「自查中心」检测 Codex。")


def guide_paper(paper_id: str, progress: Any = None) -> dict[str, Any]:
    """对指定论文正文生成带读式导读，结果落盘返回。供异步 job 线程调用。"""
    from services import thesis_service

    def emit(msg: str) -> None:
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    papers = thesis_service.list_papers()
    paper = next((p for p in papers if p["id"] == paper_id), None)
    if paper is None:
        raise ValueError("找不到这篇论文，可能已被删除。")
    body = str(paper.get("body", "") or "").strip()
    if len(body) < 30:
        return {"ok": False, "code": "NO_BODY",
                "summary": "请先确保「论文正文」里有至少 30 个字，AI 才能带你读。"}

    emit("正在检查 AI 环境……")
    status = codex_service.check_available()
    if not status.get("ok"):
        return {"ok": False, "code": "CODEX_UNAVAILABLE",
                "summary": "AI 导读需要先启用 Codex：到「自查中心」点“检测 Codex CLI”，按提示装好后再试。",
                "detail": str(status.get("message") or status.get("summary") or "")}
    command_list = status.get("command_list")
    command = [str(p) for p in command_list] if isinstance(command_list, list) else codex_service.find_codex_command()
    if not command:
        return {"ok": False, "code": "CODEX_NO_COMMAND",
                "summary": "找不到 Codex 命令，请在「自查中心」点“修复 Codex 环境”。"}

    truncated = len(body) > MAX_CHARS
    text = body[:MAX_CHARS]
    prompt = f"""你是一位耐心的学长，正在帮一位大一新生读懂一篇又长又难的课程论文。学生看不懂，需要你带着他读，用大白话把他讲明白。只做学习辅导，不代替学生写作。

请只输出一个 JSON 对象，不要 Markdown，不要多余解释。字段必须包含：
one_liner: string —— 用一句话（30 字以内）说清这篇论文到底在研究/讨论什么；
background: string —— 为什么要做这个研究，用两三句大白话说清背景和意义；
structure: object[] —— 结构地图，按论文实际章节/段落顺序，每项含 heading（这一部分标题或大致主题）和 meaning（这一部分在讲什么，一两句大白话）；
concepts: object[] —— 文中关键术语、公式或概念，每项含 term（术语/公式名）和 plain（用生活化类比讲清楚它是什么、干什么用，不懂数学也能看懂），挑 3-6 个最重要的；
reading_path: string[] —— 给学生的阅读顺序建议，比如“先看摘要和结论，知道结论再回头看推导”，3-5 条；
takeaways: string[] —— 这篇论文最该记住的核心结论/观点，3-5 条；
summary_text: string —— 两三句话告诉学生：这篇论文值不值得细读、重点该盯哪里、哪部分可以先跳过。

要求：
1. 只根据正文内容讲，不要臆造文中不存在的东西；看不清的地方就说“这一段信息不足”。
2. 全程大白话，像给完全没基础的人讲，遇到公式先说它想解决什么问题，再讲符号。
3. 所有文字用简体中文。
4. 不涉及政治敏感内容；如正文含此类内容，只从阅读方法角度引导并提示学生遵守学校规范。

论文正文：
{text}
"""

    root = Path(__file__).resolve().parent.parent
    reports_dir = path_context.REPORTS_DIR
    reports_dir.mkdir(parents=True, exist_ok=True)
    output_file = reports_dir / f"thesis-guide-{uuid.uuid4().hex}.json"
    exec_command = command + [
        "exec", "--cd", ".", "--sandbox", "read-only",
        "--skip-git-repo-check", "--ephemeral",
        "--output-last-message", str(output_file), "-",
    ]

    emit("正在让 AI 通读并拆解这篇论文……（首次可能要一两分钟）")
    started = time.time()
    try:
        completed = codex_service.run_codex_process(
            exec_command, cwd=root, timeout=600, input_text=prompt
        )
    except FileNotFoundError:
        return {"ok": False, "code": "CODEX_NOT_FOUND",
                "summary": "找不到 Codex 命令，请在「自查中心」点“检测 Codex CLI”，装好并登录后再来导读。"}
    except __import__("subprocess").TimeoutExpired:
        return {"ok": False, "code": "CODEX_TIMEOUT",
                "summary": "AI 导读超时（超过 10 分钟），多半是网络慢或服务繁忙，稍后再点一次。论文内容不会丢失。"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": "CODEX_ERROR",
                "summary": f"AI 导读没能启动：{exc}。请到「自查中心」检测 Codex CLI。"}

    raw = ""
    if output_file.exists():
        try:
            raw = output_file.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            raw = ""
    if not raw:
        raw = (getattr(completed, "stdout", "") or getattr(completed, "stderr", "") or "").strip()

    if not raw.strip() or getattr(completed, "returncode", 0) not in (0, None):
        code, hint = _failure_hint(completed, raw)
        return {"ok": False, "code": code, "summary": hint}

    emit("正在整理导读内容……")
    parsed: dict[str, Any] = {}
    try:
        parsed = codex_service.parse_json_result(raw)
    except (ValueError, json.JSONDecodeError):
        pass
    if not parsed:
        m = re.search(r"\{[\s\S]*\}", raw or "")
        if m:
            try:
                parsed = json.loads(m.group(0))
            except (ValueError, json.JSONDecodeError):
                parsed = {}

    def as_list(value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(x).strip() for x in value if str(x or "").strip()]

    def as_pairs(value: Any, a: str, b: str) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        if not isinstance(value, list):
            return out
        for item in value:
            if not isinstance(item, dict):
                continue
            x = str(item.get(a, "") or "").strip()
            y = str(item.get(b, "") or "").strip()
            if x or y:
                out.append({a: x, b: y})
        return out

    result: dict[str, Any] = {
        "one_liner": str(parsed.get("one_liner") or "").strip(),
        "background": str(parsed.get("background") or "").strip(),
        "structure": as_pairs(parsed.get("structure"), "heading", "meaning"),
        "concepts": as_pairs(parsed.get("concepts"), "term", "plain"),
        "reading_path": as_list(parsed.get("reading_path")),
        "takeaways": as_list(parsed.get("takeaways")),
        "summary_text": str(parsed.get("summary_text") or "").strip(),
    }
    if not (result["one_liner"] or result["structure"] or result["concepts"]
            or result["takeaways"] or result["summary_text"]):
        return {"ok": False, "code": "PARSE_FAILED",
                "summary": "AI 这次没按格式返回导读，请再点一次；反复失败就到「自查中心」检测 Codex。",
                "detail": (raw or "")[-500:]}

    result.update({
        "ok": True,
        "code": "OK",
        "truncated": truncated,
        "duration_seconds": round(time.time() - started, 2),
        "paper_title": paper["title"],
    })
    record = {
        "paper_id": paper_id,
        "paper_title": paper["title"],
        "createdAt": _now_iso(),
        "result": result,
    }
    all_data = _load_all()
    all_data[paper_id] = record
    _save_all(all_data)
    return result
