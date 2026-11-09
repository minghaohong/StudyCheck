"""Read-only confirmation of the four proposed episode mappings."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调")
sys.path.insert(0, str(ROOT))
from build_continuation_md import parse_old_md, course_labels, SOURCE_ZIP  # noqa: E402


def load(name):
    with zipfile.ZipFile(SOURCE_ZIP) as zf:
        path = next(p for p in zf.namelist() if name in p)
        text = zf.read(path).decode("utf-8-sig")
    items = parse_old_md(text)
    return items, course_labels(text, items)


def show(title, items, picked, note):
    print(f"\n### {title}  共{len(items)}集 -> 拟认定{len(picked)}集")
    print(f"    备注: {note!r}")
    for i, it in enumerate(items, 1):
        mark = "✓" if it["key"] in picked else " "
        print(f"  {mark} #{i:03d} {it['key']:22s} [{it['day']}] {it['title']}")


# 1. 黄晓滨: 前二十个视频, single BV
items, labels = load("黄晓滨")
assert len({i["key"].split(":")[0] for i in items}) == 1
picked = {i["key"] for i in items[:20]}
show("26-GH-009 黄晓滨  '已看完前二十个视频' -> 前20集(按MD顺序)", items, picked, "已看完前二十个视频")
print("    前20集 =", sorted(picked)[:3], "…", sorted(picked)[-1])

# 2. 吕沁瑶: 5-2之前的视频, single BV, section numbers in titles
items, labels = load("吕沁瑶")
idx = next(i for i, it in enumerate(items) if "[5-2]" in it["title"])
picked = {it["key"] for it in items[:idx]}
show("26-GH-017 吕沁瑶  '已完成江协科大5-2之前的视频' -> [5-2]之前的11集", items, picked, "已完成江协科大5-2之前的视频")
print(f"    [5-2] 位于第{idx + 1}集 {items[idx]['key']} {items[idx]['title']!r}; 之前{idx}集")

# 3. 龙浩: 第二天视频第五个, single BV
items, labels = load("龙浩")
day2 = [it for it in items if it["day"] == "day02"]
picked = {day2[4]["key"]}
show("26-GH-027 龙浩  '已完成第二天视频第五个' -> day02 第5个", items, picked, "已完成第二天视频第五个")
print(f"    day02 共{len(day2)}集, 第5个 = {day2[4]['key']} {day2[4]['title']!r}")

# 4. 肖静怡: 硬件光阴第一视频, single BV
items, labels = load("肖静怡")
assert len({i["key"].split(":")[0] for i in items}) == 1
picked = {items[0]["key"]}
show("26-XH-006 肖静怡  '已完成硬件光阴第一视频' -> 首集", items, picked, "已完成硬件光阴第一视频")

# Cross-check: 段东林 already resolved "即7-2之前的视频已完成" == P1..P22
items, labels = load("段东林")
idx = next((i for i, it in enumerate(items) if "[7-2]" in it["title"]), None)
p22 = {it["key"] for it in items if it["key"].endswith(":P22") or int(it["key"].split(":P")[1]) <= 22}
print(f"\n### 交叉验证 26-GH-033 段东林 '已完成P1到P22的学习，即7-2之前的视频已完成'")
print(f"    [7-2] 位置 = 第{idx + 1}集 {items[idx]['title']!r}" if idx is not None else "    未找到 [7-2]")
before = {it["key"] for it in items[:idx]} if idx is not None else set()
print(f"    [7-2]之前的集数 = {len(before)}, P1..P22 集数 = {len(p22)}, 二者一致 = {before == p22}")
