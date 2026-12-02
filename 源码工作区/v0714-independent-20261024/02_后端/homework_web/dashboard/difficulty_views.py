"""Teacher MD library grouped by difficulty tier (SC-43).

教师后台按难度档位分组看 MD 库：A 基础巩固 / B 进阶提升 / C 挑战冲刺 /
未分档。分组只读 ``MarkdownLibraryItem`` 的 ``validation``（上传时已记档位汇总）
与 ``source_markdown``（老条目缺汇总时现算），不新增模型字段、不改库表、
不碰共享大文件。本模块是独立视图：路由须另行接入（见 plans/REQ-SC43-routes.md，
dashboard/urls.py 为红级文件，本任务不直接改）。

分组口径：
* 每条目先取档位汇总（A/B/C/ungraded 的卡数），再按“主档位”归入一组；
* 主档位 = 卡数最多的档位；并列时按 A > B > C；三档全为 0 时归“未分档”；
* 组内按标题排序；空组也列出（教师一眼看到哪档是空的）。
"""
from __future__ import annotations

from django.shortcuts import render

from accounts.models import Profile
from .access import roles_required
from .md_library import DIFFICULTY_LEVELS, difficulty_summary_from_text
from .models import MarkdownLibraryItem

DIFFICULTY_LABELS = {
    "A": "A 档（基础巩固）",
    "B": "B 档（进阶提升）",
    "C": "C 档（挑战冲刺）",
    "ungraded": "未分档",
}
DIFFICULTY_ORDER = ("A", "B", "C", "ungraded")
_TIER_KEYS = ("A", "B", "C", "ungraded")


def dominant_tier(difficulties: dict | None) -> str:
    """取主档位：卡数最多的档位；并列按 A > B > C；三档全 0 归未分档。"""
    counts = {key: int((difficulties or {}).get(key) or 0) for key in _TIER_KEYS}
    best = max(("A", "B", "C"), key=lambda key: counts[key])
    return best if counts[best] > 0 else "ungraded"


def summarize_item(item) -> dict:
    """把一条库条目折成看板用的摘要（纯数据，不碰数据库）。

    ``item`` 只需带 ``pk``/``title``/``validation``/``source_markdown``/
    ``source_filename``/``status``/``created_at``（模型实例或同名字典均可，
    便于单测不用建库）。档位汇总优先取上传时记进 validation 的那份；
    老条目没有时，按正文现算（与上传校验同一口径）。
    """
    if isinstance(item, dict):
        get = item.get
    else:
        get = lambda key, default=None: getattr(item, key, default)
    validation = dict(get("validation") or {})
    stored = validation.get("difficulties")
    if isinstance(stored, dict) and all(key in stored for key in _TIER_KEYS):
        difficulties = {key: int(stored.get(key) or 0) for key in _TIER_KEYS}
    else:
        total = int(validation.get("cards") or 0)
        difficulties = difficulty_summary_from_text(str(get("source_markdown") or ""), total)
    return {
        "id": get("pk") if get("pk") is not None else get("id"),
        "title": get("title") or "",
        "format": validation.get("format") or "",
        "status": get("status") or "",
        "cards": int(validation.get("cards") or 0),
        "difficulties": difficulties,
        "dominant": dominant_tier(difficulties),
        "source_filename": get("source_filename") or "",
        "source_sha256": get("source_sha256") or "",
        "created_at": get("created_at"),
    }


def group_entries(entries: list[dict]) -> dict[str, list[dict]]:
    """按主档位分组（组顺序固定 A/B/C/未分档；组内按标题排序；空组保留）。"""
    groups: dict[str, list[dict]] = {key: [] for key in DIFFICULTY_ORDER}
    for entry in entries:
        groups[dominant_tier(entry.get("difficulties"))].append(entry)
    for key in DIFFICULTY_ORDER:
        groups[key].sort(key=lambda entry: str(entry.get("title") or ""))
    return groups


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def difficulty_board(request):
    """教师后台难度看板：库条目按 A/B/C/未分档分组显示。"""
    items = MarkdownLibraryItem.objects.select_related("created_by")
    entries = [summarize_item(item) for item in items]
    groups = group_entries(entries)
    # 模板不做字典下标：直接传排好序的分组列表。
    group_list = [
        {
            "key": key,
            "label": DIFFICULTY_LABELS[key],
            "desc": DIFFICULTY_LEVELS[key]["desc"] if key in DIFFICULTY_LEVELS
                    else "这份资料里没有标档位的卡；补一行“- 难度：A/B/C”即可归档。",
            "items": groups[key],
        }
        for key in DIFFICULTY_ORDER
    ]
    return render(request, "dashboard/teacher_md_difficulty.html", {
        "groups": groups,
        "group_list": group_list,
        "total": len(entries),
    })
