# -*- coding: utf-8 -*-
"""只读验证：B站公开API 校验 20 个 BV 的有效性与分集数，并核对抽样 (BV,p)。"""
import os
import re
import json
import time
import urllib.request
import urllib.error

BASE = os.path.dirname(os.path.abspath(__file__))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Referer": "https://www.bilibili.com/",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def get_json(url, retries=4, sleep=2.0):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
            time.sleep(sleep * (i + 1))
    return {"__error__": last}


def get_view(bvid):
    """视频元数据 + 分集列表"""
    return get_json(f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}")


def get_pagelist(bvid):
    """独立分集列表接口（交叉校验）"""
    return get_json(
        f"https://api.bilibili.com/x/player/pagelist?bvid={bvid}&jsonp=jsonp")


def get_page_http_status(bvid, p):
    """对真实播放页做一次 HTTP 状态探测（HEAD 不行则 GET 只读前若干字节）"""
    url = f"https://www.bilibili.com/video/{bvid}/?p={p}"
    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(url, headers=HEADERS, method=method)
            with urllib.request.urlopen(req, timeout=25) as r:
                if method == "GET":
                    r.read(4096)
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
        except Exception:
            continue
    return None


with open(os.path.join(BASE, "_bv_extract.json"), "r", encoding="utf-8") as f:
    bv_extract = json.load(f)

with open(os.path.join(BASE, "_link_samples.txt"), "r", encoding="utf-8") as f:
    samples = []
    for line in f:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        samples.append((parts[0], int(parts[1])))

out = {"bv": {}, "samples": [], "errors": []}

print("=" * 78)
print("第一部分：20 个 BV 逐个验证")
print("=" * 78)

for i, bv in enumerate(sorted(bv_extract), 1):
    md = bv_extract[bv]
    view = get_view(bv)
    time.sleep(1.2)

    rec = {
        "bvid": bv,
        "md_min_p": md["min_p"],
        "md_max_p": md["max_p"],
        "md_distinct_p": md["distinct_p"],
        "md_occurrences": md["occurrences"],
    }

    if view.get("__error__"):
        rec["api_ok"] = False
        rec["error"] = view["__error__"]
        rec["verdict"] = "无法验证(网络/接口异常)"
        out["errors"].append((bv, view["__error__"]))
        print(f"[{i:2d}/20] {bv}  请求失败: {view['__error__']}")
    else:
        code = view.get("code")
        rec["api_code"] = code
        if code == 0 and view.get("data"):
            d = view["data"]
            rec["api_ok"] = True
            rec["title"] = d.get("title")
            rec["up"] = (d.get("owner") or {}).get("name")
            rec["state"] = d.get("state")
            rec["pubdate"] = d.get("pubdate")
            pages = d.get("pages") or []
            rec["api_page_count"] = len(pages)
            rec["api_page_numbers"] = [pg.get("page") for pg in pages]
            # 交叉校验 pagelist
            pl = get_pagelist(bv)
            time.sleep(1.0)
            if not pl.get("__error__") and pl.get("code") == 0:
                rec["pagelist_count"] = len(pl.get("data") or [])
                rec["pagelist_numbers"] = [pg.get("page") for pg in (pl.get("data") or [])]
            else:
                rec["pagelist_count"] = None
                rec["pagelist_numbers"] = []
                rec["pagelist_note"] = pl.get("__error__") or pl.get("code")

            n = rec["api_page_count"]
            mx = md["max_p"]
            rec["p_in_range"] = mx <= n
            missing = sorted(set(range(1, mx + 1)) - set(rec["api_page_numbers"]))
            rec["md_p_missing_in_api"] = missing[:20]
            rec["md_p_missing_count"] = len(missing)

            if rec.get("pagelist_count") is not None and rec["pagelist_count"] != n:
                rec["count_mismatch"] = True

            ok = mx <= n and all(p in rec["api_page_numbers"] for p in md["pages"])
            rec["verdict"] = "通过" if ok else "异常"
            print(f"[{i:2d}/20] {bv}  code={code}  实际{n}集  MD最大P={mx}  "
                  f"{'OK' if ok else '!! 异常'}  {(d.get('title') or '')[:28]}")
        else:
            rec["api_ok"] = False
            rec["error"] = f"code={code} message={view.get('message')}"
            rec["verdict"] = "失效/不存在"
            out["errors"].append((bv, rec["error"]))
            print(f"[{i:2d}/20] {bv}  code={code} msg={view.get('message')}  !! 失效")

    out["bv"][bv] = rec

print()
print("=" * 78)
print("第二部分：60 个抽样 (BV,p) 分集存在性验证")
print("=" * 78)

for i, (bv, p) in enumerate(samples, 1):
    rec = out["bv"].get(bv, {})
    nums = rec.get("api_page_numbers")
    s = {"bvid": bv, "p": p, "url": f"https://www.bilibili.com/video/{bv}/?p={p}"}
    if nums:
        exists = p in nums
        s["exists_in_pagelist"] = exists
        s["api_page_count"] = rec.get("api_page_count")
        s["verdict"] = "存在" if exists else "不存在(P号越界)"
        print(f"[{i:2d}/60] {bv} p{p:<4d} -> {'存在' if exists else '!! 不存在'} "
              f"(共{rec.get('api_page_count')}集)")
    else:
        s["exists_in_pagelist"] = None
        s["verdict"] = "无法验证"
        print(f"[{i:2d}/60] {bv} p{p:<4d} -> 无法验证(BV未取到分集)")
    out["samples"].append(s)

print()
print("=" * 78)
print("第三部分：对 20 个 BV 各抽 1 集做真实播放页 HTTP 状态探测")
print("=" * 78)

for bv in sorted(out["bv"]):
    rec = out["bv"][bv]
    p = rec["md_min_p"]
    st = get_page_http_status(bv, p)
    rec["http_status"] = st
    rec["http_url"] = f"https://www.bilibili.com/video/{bv}/?p={p}"
    print(f"{bv} p{p:<4d} -> HTTP {st}")
    time.sleep(1.0)

with open(os.path.join(BASE, "_bili_verify_result.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)

print()
print("结果已写入 _bili_verify_result.json")
