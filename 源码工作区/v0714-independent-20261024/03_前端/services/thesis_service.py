"""论文板块业务层：论文的增删改查、Rubric 配置、AI 论文分析、报告导出。

设计原则（与现有正式板块一致）：
* 数据落在 path_context.DATA_DIR（即 user_data/data/），可用
  STUDYCHECK_USER_DATA_DIR 环境变量覆盖以做隔离测试；界面不直接碰文件系统。
* AI 分析复用 services.codex_service 的 Codex CLI（find_codex_command +
  run_codex_process），不另起炉灶；Codex 未安装时优雅降级，不连累板块。
* 本模块只被 web_desktop_app.py 的 /api/thesis/* 路由调用，不改动任何现有模块。
"""

from __future__ import annotations

import base64
import io
import json
import re
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover - pypdf missing: PDF import errors out clearly
    PdfReader = None

from storage import path_context


def _codex_failure_hint(completed: Any, raw: str, action: str) -> tuple[str, str]:
    """把 Codex 调用失败翻译成学生能看懂的原因 + 下一步，避免笼统的"连接不上"。

    action 传 '分析论文' 或 '讲解'，用于组织句子。返回 (code, 人话提示)。
    只做文本判断，不联网、不臆断；识别不了就给通用提示并保留原始错误尾部。
    """
    stderr = str(getattr(completed, "stderr", "") or "")
    stdout = str(getattr(completed, "stdout", "") or "")
    returncode = getattr(completed, "returncode", None)
    combined = "\n".join(part for part in (stderr, stdout, raw) if part).lower()

    # 1) 需要登录 / 授权
    auth_markers = (
        "not logged in", "please log in", "login required", "unauthorized",
        "401", "auth", "sign in", "no api key", "missing api key",
        "需要登录", "请先登录", "未登录", "未授权", "授权失败",
    )
    if any(m in combined for m in auth_markers):
        return ("CODEX_AUTH", f"AI {action}需要先登录 Codex 账号：在电脑开始菜单搜索并打开“终端”，"
                "输入 codex login 回车，按提示在浏览器登录一次即可。登录后再回来重试。")

    # 2) 模型不可用 / 接口不支持
    try:
        from services import codex_service as _cs
        model_unavailable = _cs.is_model_unavailable_error(stderr, stdout, raw)
    except Exception:
        model_unavailable = ("is not available" in combined or "model not found" in combined
                             or "模型不可用" in combined or "模型不存在" in combined)
    if model_unavailable:
        return ("CODEX_MODEL", f"AI {action}失败：当前配置的模型不可用（可能是账号权限或接口临时调整）。"
                "这不是论文内容的问题。请稍后重试，或到「自查中心」点“检测 Codex CLI”查看环境状态。")

    # 3) 网络 / API 连接类
    net_markers = (
        "connection", "connect ", "econnreset", "econrefused", "etimedout",
        "dns", "network", "503", "502", "500", "rate limit", "429",
        "timed out", "timeout", "连接", "超时", "网络", "无法访问",
    )
    if any(m in combined for m in net_markers):
        return ("CODEX_NETWORK", f"AI {action}时连不上模型服务：多半是网络或服务端临时不可用。"
                "请检查电脑能正常上网，稍等一两分钟再点一次。若一直失败，到「自查中心」点“检测 Codex CLI”。")

    # 4) 进程非正常退出但没有明确原因
    if returncode not in (0, None):
        tail = (stderr or stdout or raw or "").strip()[-200:]
        extra = ("\n\n原始错误：" + tail) if tail else ""
        return ("CODEX_EXIT", f"AI {action}没能完成（Codex 进程异常退出，代码 {returncode}）。"
                "请重试一次；若反复失败，到「自查中心」点“检测 Codex CLI”查看环境。" + extra)

    # 5) 兜底
    return ("CODEX_EMPTY", f"AI {action}没有拿到有效结果。请重试一次；"
            "若连续几次都这样，到「自查中心」点“检测 Codex CLI”检查环境。")


# ---------------------------------------------------------------------------
# 存储路径
# ---------------------------------------------------------------------------
def _papers_path() -> Path:
    return path_context.DATA_DIR / "thesis_papers.json"


def _config_path() -> Path:
    return path_context.DATA_DIR / "thesis_config.json"


def _analysis_path() -> Path:
    return path_context.DATA_DIR / "thesis_analyses.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: Path, fallback: Any) -> Any:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return fallback
    return payload


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------------------
# 默认配置（不懂论文也能用：通用模板，以后按老师要求改）
# ---------------------------------------------------------------------------
DEFAULT_CONFIG: dict[str, Any] = {
    "rubric": [
        {"key": "topic", "name": "选题", "weight": 20, "hint": "题目有价值、范围合适"},
        {"key": "structure", "name": "结构", "weight": 20, "hint": "摘要/引言/正文/结论完整，逻辑顺"},
        {"key": "argument", "name": "论证", "weight": 25, "hint": "观点有证据、分析充分"},
        {"key": "citation", "name": "引用规范", "weight": 15, "hint": "标注正确、格式统一"},
        {"key": "language", "name": "语言表达", "weight": 20, "hint": "表述清晰、无语病"},
    ],
    "chapters": ["摘要", "引言", "正文", "结论", "参考文献"],
    "aiDeclarationRequired": True,
    "passScore": 60,
}

# 可借鉴方法分析的分类（用于 AI 输出结构）
ANALYSIS_KEYS = ("strengths", "weaknesses", "methods", "suggestions")


def normalize_config(raw: Any) -> dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # deep clone
    if not isinstance(raw, dict):
        return cfg
    if isinstance(raw.get("rubric"), list) and raw["rubric"]:
        dims = []
        for i, item in enumerate(raw["rubric"]):
            item = item if isinstance(item, dict) else {}
            w = item.get("weight", 0)
            try:
                w = int(w)
            except (TypeError, ValueError):
                w = 0
            w = max(0, min(100, w))
            dims.append({
                "key": str(item.get("key") or f"dim{i + 1}"),
                "name": str(item.get("name") or f"维度{i + 1}"),
                "weight": w,
                "hint": str(item.get("hint") or ""),
            })
        cfg["rubric"] = dims
    if isinstance(raw.get("chapters"), list) and raw["chapters"]:
        names = [str(x).strip() for x in raw["chapters"] if str(x or "").strip()]
        if names:
            cfg["chapters"] = names
    if isinstance(raw.get("aiDeclarationRequired"), bool):
        cfg["aiDeclarationRequired"] = raw["aiDeclarationRequired"]
    try:
        cfg["passScore"] = max(0, min(100, int(raw.get("passScore", 60))))
    except (TypeError, ValueError):
        pass
    return cfg


def get_config() -> dict[str, Any]:
    return normalize_config(_read_json(_config_path(), None))


def save_config(raw: Any) -> dict[str, Any]:
    cfg = normalize_config(raw)
    _write_json(_config_path(), cfg)
    return cfg


def reset_config() -> dict[str, Any]:
    _write_json(_config_path(), DEFAULT_CONFIG)
    return normalize_config(DEFAULT_CONFIG)


# ---------------------------------------------------------------------------
# 论文 CRUD
# ---------------------------------------------------------------------------
def _normalize_paper(paper: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(paper, dict):
        paper = {}
    if not isinstance(paper.get("chapters"), dict):
        paper["chapters"] = {}
    for name in cfg["chapters"]:
        paper["chapters"].setdefault(name, False)
    if not isinstance(paper.get("scores"), dict):
        paper["scores"] = {}
    for dim in cfg["rubric"]:
        paper["scores"].setdefault(dim["key"], None)
    decl = paper.get("aiDecl")
    if not isinstance(decl, dict):
        decl = {}
    paper["aiDecl"] = {
        "used": bool(decl.get("used", False)),
        "tool": str(decl.get("tool") or ""),
        "ownWork": str(decl.get("ownWork") or ""),
    }
    paper["title"] = str(paper.get("title") or "未命名论文")
    paper["course"] = str(paper.get("course") or "")
    paper["deadline"] = str(paper.get("deadline") or "")
    paper["body"] = str(paper.get("body") or "")
    paper["note"] = str(paper.get("note") or "")
    paper["createdAt"] = str(paper.get("createdAt") or _now_iso())
    paper.setdefault("id", "p" + uuid.uuid4().hex[:10])
    return paper


def list_papers() -> list[dict[str, Any]]:
    cfg = get_config()
    raw = _read_json(_papers_path(), [])
    if not isinstance(raw, list):
        raw = []
    return [_normalize_paper(p, cfg) for p in raw]


def _save_papers(papers: list[dict[str, Any]]) -> None:
    _write_json(_papers_path(), papers)


# ---------------------------------------------------------------------------
# 从文件导入论文（docx / txt / md / pdf）——纯解析，不碰现有数据
# ---------------------------------------------------------------------------
_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_to_text(raw: bytes) -> str:
    """用标准库读 docx 正文：解压 word/document.xml，按段落拼接文本。"""
    with zipfile.ZipFile(__import__("io").BytesIO(raw)) as zf:
        names = zf.namelist()
        target = None
        for candidate in ("word/document.xml", "document.xml"):
            if candidate in names:
                target = candidate
                break
        if target is None:
            xml_names = [n for n in names if n.endswith("document.xml")]
            if not xml_names:
                raise ValueError("这个 docx 里找不到正文（document.xml）。")
            target = xml_names[0]
        xml_bytes = zf.read(target)
    root = ET.fromstring(xml_bytes)
    lines: list[str] = []
    for para in root.iter(_W_NS + "p"):
        parts = [node.text or "" for node in para.iter(_W_NS + "t")]
        text = "".join(parts).strip()
        if text:
            lines.append(text)
    return "\n".join(lines).strip()


def _decode_text(raw: bytes) -> str:
    """txt/md：按 utf-8 优先、gbk 兜底解码。"""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")




_MAX_PDF_PAGES = 100  # 论文通常 < 50 页；12MB 上限 + 60 秒前端超时下，超长 PDF 只提前 100 页


def _pdf_to_text(raw: bytes) -> tuple[str, int, bool]:
    """PDF 提文本：返回 (body, 总页数, 是否截断)。

    用 pypdf（与 services/codex_input_index.extract_pdf_text 同一库、同一风格：
    可选 import、按页提文本、每页前加 [第 N 页] 标记）。失败一律抛中文
    ValueError，学生能照着做；扫描版提不到文字时明说要 OCR。
    """
    if PdfReader is None:
        raise ValueError("当前环境缺少 pypdf，PDF 导入暂不可用，请按 requirements.txt 安装依赖后重试。")
    try:
        reader = PdfReader(io.BytesIO(raw))
    except Exception as exc:
        raise ValueError("这个 PDF 打不开或格式不对，请重新导出一份再试。") from exc
    if getattr(reader, "is_encrypted", False):
        try:
            unlocked = reader.decrypt("")
        except Exception:
            unlocked = 0
        if not unlocked:
            raise ValueError("这个 PDF 设置了打开密码，请先在阅读器里取消密码保护再导入。")
    try:
        pages = list(reader.pages)
    except Exception as exc:
        raise ValueError("这个 PDF 打不开或格式不对，请重新导出一份再试。") from exc
    page_count = len(pages)
    truncated = page_count > _MAX_PDF_PAGES
    chunks: list[str] = []
    try:
        for page_index, page in enumerate(pages[:_MAX_PDF_PAGES], start=1):
            text = (page.extract_text() or "").strip()
            if text:
                chunks.append(f"\n[第 {page_index} 页]\n{text}")
    except Exception as exc:
        raise ValueError("这个 PDF 打不开或格式不对，请重新导出一份再试。") from exc
    body = "\n".join(chunks).strip()
    if not body:
        raise ValueError("没能从这个 PDF 里读出文字：如果是扫描版（图片型）PDF，需要先 OCR 转文字再导入。")
    return body, page_count, truncated

def _guess_title(body: str, filename: str) -> str:
    """从正文首行猜标题：md 的 # 标题 / 第一行非空文字 / 回退到文件名。"""
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(r"^\[第 \d+ 页\]$", stripped):
            continue  # PDF 提文本时每页前的 [第 N 页] 标记不是标题
        cleaned = re.sub(r"^#{1,6}\s*", "", stripped).strip()
        if cleaned and len(cleaned) <= 120:
            return cleaned
        break
    stem = re.sub(r"\.(docx|txt|md|markdown|pdf)$", "", filename, flags=re.I).strip()
    return stem or "导入的论文"


def import_from_file(filename: str, base64_data: str) -> dict[str, Any]:
    """解析导入的文件，返回 {title, body, course, filename, char_count}。

    只做解析、不写任何数据；前端拿到结果后再走现有 add/update 创建论文。
    """
    name = str(filename or "").strip()
    ext = Path(name).suffix.lower()
    allowed = {".docx", ".txt", ".md", ".markdown", ".pdf"}
    if ext not in allowed:
        raise ValueError("只支持 Word 文档（.docx）、文本（.txt / .md）和 PDF（.pdf），收到的是 " + (ext or "无扩展名"))
    if not base64_data:
        raise ValueError("文件内容为空，请重新选择文件。")
    try:
        raw = base64.b64decode(base64_data)
    except Exception as exc:
        raise ValueError("文件读取失败，可能已损坏：" + str(exc))
    if not raw:
        raise ValueError("文件内容为空。")
    if len(raw) > 12 * 1024 * 1024:
        raise ValueError("文件太大（超过 12MB），请先精简内容再导入。")

    page_count = 0
    truncated = False
    if ext == ".docx":
        try:
            body = _docx_to_text(raw)
        except (zipfile.BadZipFile, ET.ParseError, KeyError, OSError) as exc:
            # 损坏 / 旧版 .doc 改名 / 加密文档都会在这里炸。转成用户能照做的提示，
            # 否则 HTTP 层只会把原始异常抛给前端，学生看到一堆 zipfile 报错。
            raise ValueError("这个 Word 文档打不开或格式不对，请用 WPS / Word 重新另存为 .docx 后再试。") from exc
    elif ext == ".pdf":
        body, page_count, truncated = _pdf_to_text(raw)
    else:
        body = _decode_text(raw).strip()

    if not body:
        raise ValueError("没能从这个文件里读出文字，请确认文档里有正文内容。")
    title = _guess_title(body, name)
    return {
        "title": title,
        "body": body,
        "course": "",
        "filename": name,
        "char_count": len(body),
        "page_count": page_count,
        "source_format": "pdf" if ext == ".pdf" else "text",
        "truncated": truncated,
    }


def add_paper(title: str, course: str = "", deadline: str = "") -> dict[str, Any]:
    cfg = get_config()
    paper = {
        "id": "p" + uuid.uuid4().hex[:10],
        "title": str(title or "未命名论文").strip() or "未命名论文",
        "course": str(course or "").strip(),
        "deadline": str(deadline or "").strip(),
        "chapters": {name: False for name in cfg["chapters"]},
        "scores": {dim["key"]: None for dim in cfg["rubric"]},
        "aiDecl": {"used": False, "tool": "", "ownWork": ""},
        "body": "",
        "note": "",
        "createdAt": _now_iso(),
    }
    papers = list_papers()
    papers.append(paper)
    _save_papers(papers)
    return paper


def update_paper(paper_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """局部更新一篇论文；只接受已知字段，避免外部写入任意属性。"""
    papers = list_papers()
    cfg = get_config()
    target = None
    for p in papers:
        if p["id"] == paper_id:
            target = p
            break
    if target is None:
        raise ValueError("找不到这篇论文，可能已被删除。")
    if not isinstance(changes, dict):
        return target

    allowed_text = ("title", "course", "deadline", "body", "note")
    for key in allowed_text:
        if key in changes:
            target[key] = str(changes[key] or "")
    if "chapters" in changes and isinstance(changes["chapters"], dict):
        for name, value in changes["chapters"].items():
            if name in target["chapters"]:
                target["chapters"][name] = bool(value)
    if "scores" in changes and isinstance(changes["scores"], dict):
        for key, value in changes["scores"].items():
            if key in target["scores"]:
                target["scores"][key] = None if value in (None, "") else value
    if "aiDecl" in changes and isinstance(changes["aiDecl"], dict):
        inc = changes["aiDecl"]
        target["aiDecl"] = {
            "used": bool(inc.get("used", target["aiDecl"]["used"])),
            "tool": str(inc.get("tool", target["aiDecl"]["tool"]) or ""),
            "ownWork": str(inc.get("ownWork", target["aiDecl"]["ownWork"]) or ""),
        }
    # 配置改过之后补齐字段
    target = _normalize_paper(target, cfg)
    _save_papers(papers)
    return target


def delete_paper(paper_id: str) -> dict[str, Any]:
    papers = list_papers()
    kept = [p for p in papers if p["id"] != paper_id]
    if len(kept) == len(papers):
        raise ValueError("找不到这篇论文，可能已被删除。")
    _save_papers(kept)
    # 同时清掉该论文的分析历史
    analyses = _read_json(_analysis_path(), [])
    if isinstance(analyses, list):
        _write_json(_analysis_path(), [a for a in analyses if a.get("paper_id") != paper_id])
    return {"deleted": paper_id, "remaining": len(kept)}


def paper_stats() -> dict[str, Any]:
    """进度概览：总数/章节完成/达标/临近截止。"""
    cfg = get_config()
    papers = list_papers()
    total = len(papers)
    chapters_done = 0
    passed = 0
    due_soon = 0
    today = datetime.now().date()
    for p in papers:
        done = sum(1 for v in p["chapters"].values() if v)
        if done >= len(cfg["chapters"]) and cfg["chapters"]:
            chapters_done += 1
        got, full = 0, 0
        for dim in cfg["rubric"]:
            full += dim["weight"]
            val = p["scores"].get(dim["key"])
            if isinstance(val, (int, float)):
                got += min(dim["weight"], max(0, float(val)))
        percent = round(got / full * 100) if full else 0
        if percent >= cfg["passScore"]:
            passed += 1
        if p["deadline"]:
            try:
                d = datetime.strptime(p["deadline"][:10], "%Y-%m-%d").date()
                if 0 <= (d - today).days <= 7:
                    due_soon += 1
            except (ValueError, TypeError):
                pass
    return {
        "total": total,
        "chaptersDone": chapters_done,
        "passed": passed,
        "dueSoon": due_soon,
    }


# ---------------------------------------------------------------------------
# AI 论文分析（复用 Codex CLI；每次分析只处理粘贴的正文，不读目录其他文件）
# ---------------------------------------------------------------------------
def _analysis_guard(paper: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """本地可算的自查提示（不依赖 AI），AI 不可用时也能用。"""
    issues: list[str] = []
    done = sum(1 for v in paper["chapters"].values() if v)
    if done < len(cfg["chapters"]):
        issues.append(f"章节未完成（{done}/{len(cfg['chapters'])}）")
    got, full = 0, 0
    for dim in cfg["rubric"]:
        full += dim["weight"]
        val = paper["scores"].get(dim["key"])
        if isinstance(val, (int, float)):
            got += min(dim["weight"], max(0, float(val)))
    percent = round(got / full * 100) if full else 0
    if percent < cfg["passScore"]:
        issues.append(f"Rubric 评分未达标（{percent}%）")
    decl = paper["aiDecl"]
    if cfg["aiDeclarationRequired"] and not decl.get("ownWork", "").strip():
        issues.append("未填写 AI 使用声明")
    return {"ready": not issues, "issues": issues, "scorePercent": percent}


def analyze_status(paper_id: str) -> dict[str, Any]:
    """Codex 是否可用 + 本地自查提示，供界面在未分析时也能给建议。"""
    from services import codex_service

    cfg = get_config()
    papers = list_papers()
    paper = next((p for p in papers if p["id"] == paper_id), None)
    guard = _analysis_guard(paper, cfg) if paper else {"ready": False, "issues": ["论文不存在"], "scorePercent": 0}
    status = codex_service.check_available()
    return {
        "codexAvailable": bool(status.get("ok")),
        "codexMessage": str(status.get("message") or status.get("summary") or ""),
        "guard": guard,
    }


def analyze_paper(paper_id: str, progress: Any = None) -> dict[str, Any]:
    """调用 Codex 对论文正文做优缺点/方法分析，结果落盘并返回。

    耗时操作，供 web_desktop_app 的异步 job 线程调用；progress 是回调。
    """
    from services import codex_service

    def emit(msg: str) -> None:
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    cfg = get_config()
    papers = list_papers()
    paper = next((p for p in papers if p["id"] == paper_id), None)
    if paper is None:
        raise ValueError("找不到这篇论文，可能已被删除。")

    guard = _analysis_guard(paper, cfg)
    body = paper.get("body", "").strip()
    if len(body) < 30:
        return {
            "ok": False,
            "code": "NO_BODY",
            "summary": "请先在「论文正文」里粘贴至少 30 个字，AI 才有内容可分析。",
            "guard": guard,
        }

    emit("正在检查 AI 环境……")
    status = codex_service.check_available()
    if not status.get("ok"):
        return {
            "ok": False,
            "code": "CODEX_UNAVAILABLE",
            "summary": "AI 分析需要先启用 Codex：请到「自查中心」点“检测 Codex CLI”，按提示装好后重试。",
            "detail": str(status.get("message") or status.get("summary") or ""),
            "guard": guard,
        }

    command_list = status.get("command_list")
    command = [str(part) for part in command_list] if isinstance(command_list, list) else codex_service.find_codex_command()
    if not command:
        return {
            "ok": False,
            "code": "CODEX_NO_COMMAND",
            "summary": "找不到 Codex 命令，请在「自查中心」点“修复 Codex 环境”后重试。",
            "guard": guard,
        }

    # 截断超长正文，避免 prompt 过大；给出明确提示。
    max_chars = 12000
    truncated = len(body) > max_chars
    analyzed_text = body[:max_chars]

    rubric_desc = "、".join(
        f"{d['key']}（{d['name']}，满分 {d['weight']} 分）" for d in cfg["rubric"]
    )
    prompt = f"""你是论文学习助手，只做学习辅导，不代替学生写作。请分析下面这篇论文的正文，帮助学生读懂它：了解哪里写得好、哪里值得改进、有哪些方法值得借鉴。

评分维度（ai_scores 的键必须用这里的标识，分数不超过对应满分）：{rubric_desc}

只输出一个 JSON 对象，不要 Markdown，不要多余解释。字段必须包含：
content_summary: string —— 论文内容概要，3-5 句话讲清：研究/讨论了什么问题、用了什么方法或结构、得出什么主要结论，像摘要一样让人一眼看懂这篇论文讲了什么；
strengths: string[] —— 写得好的地方，每条具体指出优点，3-5 条；
weaknesses: string[] —— 需要改进的地方，每条具体指出问题，3-5 条；
methods: string[] —— 文中用到或可以借鉴的写作/研究方法，2-4 条；
suggestions: string[] —— 可操作的改进建议，3-5 条；
ai_scores: object —— 按上面每个评分维度打分，键是维度标识（如 topic），值是 0 到该维度满分之间的数字，可给小数；
score_reasons: object —— 与 ai_scores 相同的键，每个键用一句话说明为什么给这个分；
summary: string —— 一两句话的总体评价。

要求：
1. 只根据正文内容判断，不要臆造文中不存在的信息。
2. 打分要公允、有区分度，不要所有维度都给满分；理由要具体。
3. 语气友好、具体，像老师给学生的反馈，不要空话。
4. 所有文字用简体中文。
5. 不涉及政治敏感内容；如正文含此类内容，只评价写作层面并提示学生遵守学校规范。

论文正文：
{analyzed_text}
"""

    root = Path(__file__).resolve().parent.parent
    reports_dir = path_context.REPORTS_DIR
    reports_dir.mkdir(parents=True, exist_ok=True)
    output_file = reports_dir / f"thesis-analysis-{uuid.uuid4().hex}.json"
    exec_command = command + [
        "exec",
        "--cd", ".",
        "--sandbox", "read-only",
        "--skip-git-repo-check",
        "--ephemeral",
        "--output-last-message", str(output_file),
        "-",
    ]

    emit("正在让 AI 阅读并分析论文……（首次可能需要一两分钟）")
    started = time.time()
    try:
        completed = codex_service.run_codex_process(
            exec_command,
            cwd=root,
            timeout=600,
            input_text=prompt,
        )
    except FileNotFoundError:
        return {
            "ok": False,
            "code": "CODEX_NOT_FOUND",
            "summary": "找不到 Codex 命令。请到「自查中心」点“检测 Codex CLI”；若提示未安装，"
                       "先按提示安装并登录后再回来分析论文。",
            "guard": guard,
        }
    except __import__("subprocess").TimeoutExpired:
        return {
            "ok": False,
            "code": "CODEX_TIMEOUT",
            "summary": "AI 分析超时（等待超过 10 分钟）。多半是网络慢或模型服务暂时繁忙，"
                       "请检查电脑能上网，稍后再点一次。论文内容已保存，不会丢失。",
            "guard": guard,
        }
    except Exception as exc:  # noqa: BLE001 - 边界要给用户可读信息
        return {
            "ok": False,
            "code": "CODEX_ERROR",
            "summary": f"AI 分析没能启动：{exc}。请到「自查中心」点“检测 Codex CLI”查看环境。",
            "guard": guard,
        }

    raw = ""
    if output_file.exists():
        try:
            raw = output_file.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            raw = ""
    if not raw:
        raw = (getattr(completed, "stdout", "") or getattr(completed, "stderr", "") or "").strip()

    # Codex 进程没正常完成（returncode≠0）或没拿到任何输出时，给出可操作的具体提示，
    # 不再笼统报"AI 没有按格式返回结果"——那是用户看不懂的"连接不上"来源。
    if not raw.strip() or getattr(completed, "returncode", 0) not in (0, None):
        code, hint = _codex_failure_hint(completed, raw, "分析论文")
        return {"ok": False, "code": code, "summary": hint, "guard": guard}

    emit("正在整理分析结果……")
    parsed: dict[str, Any] = {}
    try:
        parsed = codex_service.parse_json_result(raw)
    except (ValueError, json.JSONDecodeError):
        pass
    # 兜底：从 raw 里抠出 JSON 对象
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

    def as_score_map(value: Any) -> dict[str, float]:
        """把 AI 给的评分整理成 {维度key: 分数}，限制在各维度满分内。"""
        out: dict[str, float] = {}
        if not isinstance(value, dict):
            return out
        for d in cfg["rubric"]:
            key = d["key"]
            if key not in value:
                continue
            try:
                score = float(value[key])
            except (TypeError, ValueError):
                continue
            if score < 0:
                score = 0.0
            if score > d["weight"]:
                score = float(d["weight"])
            out[key] = round(score, 1)
        return out

    result: dict[str, Any] = {
        "content_summary": str(parsed.get("content_summary") or "").strip(),
        "strengths": as_list(parsed.get("strengths")),
        "weaknesses": as_list(parsed.get("weaknesses")),
        "methods": as_list(parsed.get("methods")),
        "suggestions": as_list(parsed.get("suggestions")),
        "summary": str(parsed.get("summary") or "").strip(),
        "ai_scores": as_score_map(parsed.get("ai_scores")),
        "score_reasons": {
            str(k).strip(): str(v).strip()
            for k, v in (parsed.get("score_reasons") or {}).items()
            if isinstance(parsed.get("score_reasons"), dict) and str(v or "").strip()
        },
    }
    if (not any(result[k] for k in ANALYSIS_KEYS)
            and not result["summary"]
            and not result["content_summary"]
            and not result["ai_scores"]):
        diagnostic = (raw or "")[-500:]
        return {
            "ok": False,
            "code": "PARSE_FAILED",
            "summary": "AI 没有按格式返回结果，请重试一次；若反复失败，到「自查中心」检测 Codex。",
            "detail": diagnostic,
            "guard": guard,
        }

    ai_total = round(sum(result["ai_scores"].values()), 1)
    ai_full = sum(int(d["weight"]) for d in cfg["rubric"])
    ai_percent = round(ai_total / ai_full * 100) if ai_full else 0
    result.update({
        "ok": True,
        "code": "OK",
        "summary_text": result["summary"],
        "truncated": truncated,
        "duration_seconds": round(time.time() - started, 2),
        "guard": guard,
        "paper_title": paper["title"],
        "ai_total": ai_total,
        "ai_full": ai_full,
        "ai_percent": ai_percent,
        "ai_pass": ai_percent >= int(cfg["passScore"]),
        "rubric": [{"key": d["key"], "name": d["name"], "weight": d["weight"]} for d in cfg["rubric"]],
    })

    record = {
        "id": "a" + uuid.uuid4().hex[:10],
        "paper_id": paper_id,
        "paper_title": paper["title"],
        "createdAt": _now_iso(),
        "result": result,
    }
    analyses = _read_json(_analysis_path(), [])
    if not isinstance(analyses, list):
        analyses = []
    analyses.insert(0, record)
    _write_json(_analysis_path(), analyses[:50])  # 只留最近 50 条
    result["analysis_id"] = record["id"]
    return result


def list_analyses(paper_id: str = "") -> list[dict[str, Any]]:
    analyses = _read_json(_analysis_path(), [])
    if not isinstance(analyses, list):
        return []
    if paper_id:
        return [a for a in analyses if a.get("paper_id") == paper_id]
    return analyses


def delete_analysis(analysis_id: str) -> dict[str, Any]:
    analyses = _read_json(_analysis_path(), [])
    if not isinstance(analyses, list):
        analyses = []
    kept = [a for a in analyses if a.get("id") != analysis_id]
    _write_json(_analysis_path(), kept)
    return {"deleted": analysis_id, "remaining": len(kept)}


# ---------------------------------------------------------------------------
# 导出报告（纯文本，写到 user_data/reports/，给界面一个路径）
# ---------------------------------------------------------------------------
def export_report(paper_id: str) -> dict[str, Any]:
    cfg = get_config()
    papers = list_papers()
    paper = next((p for p in papers if p["id"] == paper_id), None)
    if paper is None:
        raise ValueError("找不到这篇论文，可能已被删除。")
    guard = _analysis_guard(paper, cfg)
    analyses = list_analyses(paper_id)

    lines = [
        "StudyCheck · 论文学习报告",
        "=" * 40,
        f"导出时间：{datetime.now().astimezone().isoformat(timespec='seconds')}",
        "",
        f"论文题目：{paper['title']}",
        f"课程：{paper['course'] or '未填'}",
        f"截止日期：{paper['deadline'] or '未填'}",
        "",
        "一、章节进度",
    ]
    for name, done in paper["chapters"].items():
        lines.append(f"  [{'x' if done else ' '}] {name}")
    lines += ["", "二、Rubric 评分"]
    got, full = 0, 0
    for dim in cfg["rubric"]:
        val = paper["scores"].get(dim["key"])
        full += dim["weight"]
        show = val if isinstance(val, (int, float)) else "未评分"
        lines.append(f"  {dim['name']}：{show} / {dim['weight']}（{dim['hint']}）")
        if isinstance(val, (int, float)):
            got += min(dim["weight"], max(0, float(val)))
    percent = round(got / full * 100) if full else 0
    lines.append(f"  合计：{got:g} / {full}（{percent}%）· 达标线 {cfg['passScore']}%")

    decl = paper["aiDecl"]
    lines += [
        "",
        "三、AI 使用声明",
        f"  是否使用 AI：{'是' if decl['used'] else '否'}",
        f"  使用的工具：{decl['tool'] or '未填'}",
        f"  本人完成的部分：{decl['ownWork'] or '未填'}",
    ]
    lines += ["", "四、AI 分析记录（仅供学习参考，结论以原文为准）"]
    if not analyses:
        lines.append("  （暂无 AI 分析记录）")
    for a in analyses:
        r = a.get("result", {})
        lines.append(f"  --- {a.get('createdAt', '')} ---")
        lines.append(f"  总体：{r.get('summary_text') or r.get('summary') or ''}")
        if r.get("content_summary"):
            lines.append(f"  【内容概要】{r['content_summary']}")
        ai_scores = r.get("ai_scores") or {}
        if ai_scores:
            reasons = r.get("score_reasons") or {}
            score_lines = []
            for dim in cfg["rubric"]:
                if dim["key"] in ai_scores:
                    reason = reasons.get(dim["key"], "")
                    score_lines.append(
                        f"    - {dim['name']}：{ai_scores[dim['key']]} / {dim['weight']}"
                        + (f"（{reason}）" if reason else "")
                    )
            lines.append(f"  【AI 参考评分】{r.get('ai_total')} / {r.get('ai_full')}（{r.get('ai_percent')}%）")
            lines.extend(score_lines)
        for key, label in (("strengths", "写得好的地方"), ("weaknesses", "需要改进"),
                           ("methods", "可借鉴方法"), ("suggestions", "改进建议")):
            vals = r.get(key) or []
            if vals:
                lines.append(f"  【{label}】")
                for v in vals:
                    lines.append(f"    - {v}")
    lines += ["", "五、备注", f"  {paper['note'] or '（无）'}"]

    reports_dir = path_context.REPORTS_DIR
    reports_dir.mkdir(parents=True, exist_ok=True)
    safe_title = re.sub(r"[\\/:*?\"<>|]", "_", paper["title"])[:40] or "论文"
    path = reports_dir / f"论文报告_{safe_title}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    path.write_text("\n".join(lines), encoding="utf-8")
    return {
        "ok": True,
        "path": str(path),
        "content": "\n".join(lines),  # 同时回传全文，前端可直接展示/复制，不必去找文件
        "summary": f"报告已导出到：{path}",
        "guard": guard,
    }


# ---------------------------------------------------------------------------
# AI 知识解释：选中一段公式/知识点，让 AI 解释，或给「找资料的线索」
# ---------------------------------------------------------------------------
def explain_status() -> dict[str, Any]:
    """解释功能是否可用（给界面在首次点击前提示）。"""
    from services import codex_service
    status = codex_service.check_available()
    return {
        "codexAvailable": bool(status.get("ok")),
        "codexMessage": str(status.get("message") or status.get("summary") or ""),
    }


def _explain_prompt(text: str, mode: str) -> str:
    """按模式生成提示词。不要求联网，AI 用自己的知识解释；不编造具体网址。"""
    common = """你是耐心的学习辅导老师，面向大学一年级学生。只根据下面这段内容讲解，不要臆造它没讲的东西。
语气友好、用大白话，像当面给学生讲。所有文字用简体中文。
不涉及政治敏感内容；若内容含此类信息，只讲知识层面并提醒学生遵守学校规范。

学生选中的内容：
\"\"\"
{text}
\"\"\"
""".format(text=text)

    if mode == "resources":
        return common + """
请帮学生找到「能解释这段内容的资料线索」。只输出一个 JSON 对象，不要 Markdown，不要解释。字段：
topic: string —— 这段内容讲的核心知识点名称（用什么名字能搜到）；
keywords: string[] —— 建议搜索的关键词，中英文各给一些，3-6 个；
where: string[] —— 建议去哪里找，每条写清"去哪 + 搜什么 + 大概是什么"，例如"B 站搜「.xxx」，找播放量高的入门讲解""教材看第 X 章 .xx 节""知乎搜 .xx 的高赞回答"；
prerequisites: string[] —— 看懂这段需要先懂的基础，2-4 条，没有就空数组；
summary: string —— 一句话总体建议。

重要：不要编造具体网址或链接，只给搜索关键词和去处建议，让学生自己搜。
"""
    # 默认 explain
    return common + """
请用大一新生能听懂的方式解释这段内容。只输出一个 JSON 对象，不要 Markdown，不要解释。字段：
plain: string —— 先用大白话讲这段在说什么，3-6 句；
breakdown: string[] —— 分步拆解，公式要逐步推导、概念要分点讲，3-6 条；
terms: object[] —— 关键术语，每项 {\"term\": string, \"meaning\": string}，2-5 个，没有就空数组；
example: string —— 一个贴近生活的例子或类比，帮学生理解；
summary: string —— 一两句话总结重点。

如果这段是数学公式，breakdown 里要写清每个符号代表什么、公式怎么来的、怎么用。
"""


def explain_text(text: str, mode: str = "explain", progress: Any = None) -> dict[str, Any]:
    """调用 Codex 解释选中内容。mode: explain（解释）/ resources（找资料线索）。

    耗时操作，供异步 job 调用。不联网、不编造网址，纯靠 AI 自身知识。
    """
    from services import codex_service

    def emit(msg: str) -> None:
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    body = str(text or "").strip()
    if len(body) < 4:
        return {"ok": False, "code": "NO_TEXT", "summary": "请先选中或粘贴要解释的内容（太短无法讲解）。"}
    if mode not in ("explain", "resources"):
        mode = "explain"
    max_chars = 6000
    truncated = len(body) > max_chars
    analyzed = body[:max_chars]

    emit("正在检查 AI 环境……")
    status = codex_service.check_available()
    if not status.get("ok"):
        return {
            "ok": False,
            "code": "CODEX_UNAVAILABLE",
            "summary": "解释功能需要先启用 Codex：请到「自查中心」点“检测 Codex CLI”，装好后重试。",
            "detail": str(status.get("message") or status.get("summary") or ""),
        }
    command_list = status.get("command_list")
    command = [str(part) for part in command_list] if isinstance(command_list, list) else codex_service.find_codex_command()
    if not command:
        return {"ok": False, "code": "CODEX_NO_COMMAND", "summary": "找不到 Codex 命令，请在「自查中心」点“修复 Codex 环境”。"}

    prompt = _explain_prompt(analyzed, mode)
    root = Path(__file__).resolve().parent.parent
    reports_dir = path_context.REPORTS_DIR
    reports_dir.mkdir(parents=True, exist_ok=True)
    output_file = reports_dir / f"thesis-explain-{uuid.uuid4().hex}.json"
    exec_command = command + [
        "exec", "--cd", ".", "--sandbox", "read-only",
        "--skip-git-repo-check", "--ephemeral",
        "--output-last-message", str(output_file), "-",
    ]

    emit("AI 正在准备讲解……")
    started = time.time()
    try:
        completed = codex_service.run_codex_process(
            exec_command, cwd=root, timeout=300, input_text=prompt,
        )
    except FileNotFoundError:
        return {"ok": False, "code": "CODEX_NOT_FOUND",
                "summary": "找不到 Codex 命令。请到「自查中心」点“检测 Codex CLI”，按提示装好并登录后重试。"}
    except __import__("subprocess").TimeoutExpired:
        return {"ok": False, "code": "CODEX_TIMEOUT",
                "summary": "AI 讲解超时（等待超过 5 分钟）。多半是网络慢或模型服务繁忙，请稍后再点一次。"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": "CODEX_ERROR",
                "summary": f"AI 讲解没能启动：{exc}。请到「自查中心」点“检测 Codex CLI”查看环境。"}

    raw = ""
    if output_file.exists():
        try:
            raw = output_file.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            raw = ""
    if not raw:
        raw = (getattr(completed, "stdout", "") or getattr(completed, "stderr", "") or "").strip()

    if not raw.strip() or getattr(completed, "returncode", 0) not in (0, None):
        code, hint = _codex_failure_hint(completed, raw, "讲解")
        return {"ok": False, "code": code, "summary": hint}

    emit("正在整理讲解内容……")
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

    result: dict[str, Any] = {"mode": mode, "question": body[:200]}
    if mode == "resources":
        result.update({
            "topic": str(parsed.get("topic") or "").strip(),
            "keywords": as_list(parsed.get("keywords")),
            "where": as_list(parsed.get("where")),
            "prerequisites": as_list(parsed.get("prerequisites")),
            "summary_text": str(parsed.get("summary") or "").strip(),
        })
        has_content = bool(result["topic"] or result["keywords"] or result["where"])
    else:
        terms = parsed.get("terms")
        term_list = []
        if isinstance(terms, list):
            for t in terms:
                if isinstance(t, dict):
                    term = str(t.get("term") or "").strip()
                    meaning = str(t.get("meaning") or "").strip()
                    if term:
                        term_list.append({"term": term, "meaning": meaning})
        result.update({
            "plain": str(parsed.get("plain") or "").strip(),
            "breakdown": as_list(parsed.get("breakdown")),
            "terms": term_list,
            "example": str(parsed.get("example") or "").strip(),
            "summary_text": str(parsed.get("summary") or "").strip(),
        })
        has_content = bool(result["plain"] or result["breakdown"] or result["terms"])

    if not has_content:
        return {
            "ok": False,
            "code": "PARSE_FAILED",
            "summary": "AI 没按格式返回结果，请再点一次；若反复失败去「自查中心」检测 Codex。",
            "detail": (raw or "")[-500:],
        }

    result.update({
        "ok": True,
        "code": "OK",
        "truncated": truncated,
        "duration_seconds": round(time.time() - started, 2),
    })
    return result


# ---------------------------------------------------------------------------
# 提交→回执：把实际观看程度/观看进度提交到后台，返回可查回执
# （SC-11 #3：论文板块原先没有“提交→回执”环节，此处补上。）
# ---------------------------------------------------------------------------
def _submissions_path() -> Path:
    return path_context.DATA_DIR / "thesis_submissions.json"


def _read_submissions() -> list[dict[str, Any]]:
    raw = _read_json(_submissions_path(), [])
    return raw if isinstance(raw, list) else []


def _save_submissions(items: list[dict[str, Any]]) -> None:
    _write_json(_submissions_path(), items)


def compute_viewing_progress(paper: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """算一遍一篇论文的实际观看程度/观看进度（纯函数，供 submit 与界面复用）。

    观看进度 = 已完成章节 / 全部章节；另附 Rubric 评分、AI 分析、AI 声明、正文字数，
    供回执展示与达标判定。
    """
    chapters = paper.get("chapters") or {}
    total_ch = len(cfg["chapters"])
    done_ch = sum(1 for name in cfg["chapters"] if chapters.get(name))
    progress_percent = round(done_ch / total_ch * 100) if total_ch else 0
    got, full = 0.0, 0.0
    scored = 0
    for dim in cfg["rubric"]:
        full += dim["weight"]
        val = paper.get("scores", {}).get(dim["key"])
        if isinstance(val, (int, float)):
            scored += 1
            got += min(dim["weight"], max(0, float(val)))
    score_percent = round(got / full * 100) if full else 0
    decl = paper.get("aiDecl") or {}
    return {
        "chapters_done": done_ch,
        "chapters_total": total_ch,
        "progress_percent": progress_percent,
        "scores_filled": scored,
        "scores_total": len(cfg["rubric"]),
        "score_got": got,
        "score_full": full,
        "score_percent": score_percent,
        "has_analysis": bool(list_analyses(paper["id"])),
        "ai_declared": bool(decl.get("used") or decl.get("tool") or decl.get("ownWork")),
        "body_chars": len(str(paper.get("body") or "")),
    }


def submit_progress(paper_id: str) -> dict[str, Any]:
    """提交一篇论文的学习进度到后台，记录并返回回执。

    回执含提交时间、观看进度（章节完成比）、是否达标（观看进度 >= 配置达标线）。
    找不到论文抛 ValueError。
    """
    cfg = get_config()
    papers = list_papers()
    paper = next((p for p in papers if p["id"] == paper_id), None)
    if paper is None:
        raise ValueError("找不到这篇论文，可能已被删除")
    prog = compute_viewing_progress(paper, cfg)
    pass_score = int(cfg.get("passScore", 60))
    meets = prog["progress_percent"] >= pass_score
    receipt = {
        "submission_id": "s" + uuid.uuid4().hex[:10],
        "paper_id": paper["id"],
        "paper_title": paper["title"],
        "submitted_at": _now_iso(),
        "chapters_done": prog["chapters_done"],
        "chapters_total": prog["chapters_total"],
        "progress_percent": prog["progress_percent"],
        "scores_filled": prog["scores_filled"],
        "scores_total": prog["scores_total"],
        "score_percent": prog["score_percent"],
        "has_analysis": prog["has_analysis"],
        "ai_declared": prog["ai_declared"],
        "body_chars": prog["body_chars"],
        "pass_score": pass_score,
        "meets_standard": meets,
        "status": "达标" if meets else "未达标",
    }
    items = _read_submissions()
    items.append(receipt)
    _save_submissions(items)
    return receipt


def get_receipt(submission_id: str) -> dict[str, Any]:
    """按回执号查一张回执；找不到抛 ValueError。"""
    for item in _read_submissions():
        if item.get("submission_id") == submission_id:
            return item
    raise ValueError("找不到这张回执，可能已被删除")


def list_receipts(paper_id: str | None = None) -> list[dict[str, Any]]:
    """列回执（最新在前），可按 paper_id 过滤。"""
    items = _read_submissions()
    if paper_id:
        items = [i for i in items if i.get("paper_id") == paper_id]
    return sorted(items, key=lambda i: str(i.get("submitted_at", "")), reverse=True)
