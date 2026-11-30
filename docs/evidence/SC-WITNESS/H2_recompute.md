# H2 · 金标准独立复算见证（隔离 agent）

> **复核人**：隔离 agent（全新会话、只读、无任何开发上下文）
> **日期**：2026-12-01
> **分支/提交**：`release/0.13.0` @ `22a0191`（工作区干净）
> **工作目录**：`D:/Dev/StudyCheck`（Git Bash）

## 0. 硬纪律执行声明

1. **未读取** `dashboard/selectors.py`、`dashboard/analytics.py`、`dashboard/reports.py`、`dashboard/on_time_readonly.py` 的实现源码；本文所有计算不 import 任何 `dashboard.*` 模块，只从原始 fixture 重算。
2. **未复用**任何他人给出的结论数字。脚本先写、后跑，`15 / 27 / 7` 三个数字是当场执行输出，不是抄来的目标值。
3. **只读**：未改任何业务文件；只在 `docs/evidence/SC-WITNESS/` 下写本文与 `H1_smoke.md`。
4. 为做 diff，另在**内存中**运行了系统自带聚合器取得「系统值」（见 §4），运行过程不写任何输出文件。

---

## 1. 输入（唯一事实源）

| 项 | 值 |
|---|---|
| fixture | `源码工作区/v0714-independent-20261024/02_后端/homework_web/fixtures/h2_error_fixture.json` |
| 顶层键 | `schema_version` / `generated_at` / `note` / `active_students_by_version` / `events` |
| `schema_version` | `h2-clientevent-fixture/v1` |
| `generated_at` | `2026-12-01T00:00:00+08:00` |
| `events` 长度 | 234（造数据，无真实学生信息） |
| 单事件键 | `event_type` / `student_id` / `assignment_id` / `app_version` / `payload` / `created_at` / `dedup_key` |

**口径来源**（只读规范，不读禁用实现）：`docs/h2_repair_queue_contract.md` §3（15 字段 = 必填 14 + 可选 `other_bvids`，`confidence` 不计数）、§3.7/§5.1（三元定位唯一）、§5.2（主因优先级 `video_unavailable > non_video_direct_link > invalid_video_link`）、§3.8（时间固定 `+08:00`）、§2.4 示例（字段取值形态）。

**复算定义**（隔离 agent 自行从规范推出，未看实现）：

- **15 字段**：每条 `items[]` 对象恰有 14 个必填键 + `other_bvids`，共 15；不多不少。
- **27 组**：`event_type == "video_error"` 且三元定位 `(assignment_id, bvid, p)` 合法（`assignment_id` 非空、`bvid` 匹配 `BV`+10 位、`p` 为 int 且 ≥1、bool 不算 int）、`failure_reason`/`reason_code`/`reason` 命中三值白名单、时间戳可解析的事件，按三元组去重后的组数。
- **7 个整组消失**：三元定位非法（`invalid_key`）的事件，其 `(assignment_id, bvid, p)` 三元组集合，减去有效组三元组集合，差集大小；即该组所有上报都坏了、没有任何一条有效上报能把它救回来。

---

## 2. 独立脚本全文（未 import 任何 dashboard 模块）

```python
import json, re
from datetime import datetime, timedelta, timezone
from collections import defaultdict

FIX = r"源码工作区/v0714-independent-20261024/02_后端/homework_web/fixtures/h2_error_fixture.json"
d = json.load(open(FIX, encoding="utf-8-sig"))
events = d["events"]

BVID_RE = re.compile(r"^BV[0-9A-Za-z]{10}$")
REASON_PRIORITY = ("video_unavailable", "non_video_direct_link", "invalid_video_link")
REASON_SET = set(REASON_PRIORITY)
TZ_CN = timezone(timedelta(hours=8))

def as_int(v):
    if isinstance(v, bool): return None
    if isinstance(v, int): return v
    if isinstance(v, str) and v.strip().isdigit(): return int(v.strip())
    return None

def as_text(v):
    return v.strip() if isinstance(v, str) else ""

def payload(e):
    p = e.get("payload")
    return p if isinstance(p, dict) else {}

def key_of(e):
    a = as_text(e.get("assignment_id")); pl = payload(e)
    b = as_text(pl.get("bvid")); p = as_int(pl.get("p"))
    if not a or not BVID_RE.match(b) or p is None or p < 1:
        return None
    return (a, b, p)

def reason_of(e):
    pl = payload(e)
    for k in ("failure_reason", "reason_code", "reason"):
        raw = as_text(pl.get(k))
        if raw:
            return (raw if raw in REASON_SET else None), k
    return None, None

def to_cn(v):
    if not v: return None
    if isinstance(v, str):
        try: m = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        except ValueError: return None
        if m.tzinfo is None: m = m.replace(tzinfo=TZ_CN)
        return m.astimezone(TZ_CN).replace(microsecond=0).isoformat()
    return None

buckets = {}
invalid_key_groups = set()
stats = defaultdict(int)
fallback = defaultdict(int)
for e in events:
    if as_text(e.get("event_type")) != "video_error":
        stats["non_video"] += 1; continue
    stats["video_events"] += 1
    r, src = reason_of(e)
    if src and src != "failure_reason": fallback[src] += 1
    k = key_of(e)
    if k is None:
        stats["invalid_key"] += 1
        a = as_text(e.get("assignment_id")); pl = payload(e)
        b = as_text(pl.get("bvid")); p = as_int(pl.get("p"))
        if a and b and p is not None: invalid_key_groups.add((a, b, p))
        continue
    if r is None:
        stats["invalid_reason"] += 1; continue
    ts = to_cn(e.get("client_event_at") or e.get("created_at"))
    if ts is None:
        stats["no_timestamp"] += 1; continue
    b = buckets.setdefault(k, {"reasons": [], "students": set(), "ts": [], "samples": [], "occ": 0})
    b["occ"] += 1
    if r not in b["reasons"]: b["reasons"].append(r)
    sid = as_text(e.get("student_id"))
    if sid: b["students"].add(sid)
    b["ts"].append(ts)
    de = as_text(e.get("dedup_key")) or as_text(e.get("fingerprint"))
    if de and de not in b["samples"] and len(b["samples"]) < 20: b["samples"].append(de)

items = []
for k, b in buckets.items():
    ordered = sorted(b["reasons"], key=REASON_PRIORITY.index)
    reason = ordered[0]; ts = sorted(b["ts"]); a, bv, p = k
    items.append({
        "assignment_id": a,
        "group_id": f"VID-{a}-{bv}-p{p}",
        "course": "",
        "bvid": bv,
        "p": p,
        "reason_code": reason,
        "reason_codes_extra": ordered[1:],
        "uploader": "",
        "affected_students": len(b["students"]),
        "first_seen": ts[0],
        "last_seen": ts[-1],
        "sample_event_ids": b["samples"][:20],
        "old_url": "" if reason == "non_video_direct_link" else f"https://www.bilibili.com/video/{bv}/?p={p}",
        "duration_seconds": 0,
        "other_bvids": [],
    })

lost = invalid_key_groups - set(buckets.keys())
print("=== H2 独立复算（只读原始 fixture，0 个 dashboard import）===")
print("fixture 文件:", FIX)
print("事件总数:", len(events))
print("video_error 事件数:", stats["video_events"])
print("分组数(唯一三元组):", len(items))
print("条目数:", len(items))
print("每条字段数:", len(items[0]))
print("字段名:", sorted(items[0].keys()))
print("整组消失(invalid_key 坏键组 - 有效组):", len(lost))
print("整组消失三元组:", sorted(lost))
print("invalid_key 事件数:", stats["invalid_key"], "去重坏键组:", len(invalid_key_groups))
print("非视频事件:", stats["non_video"], "无效原因:", stats["invalid_reason"], "无时间戳:", stats["no_timestamp"])
print("KEY_FALLBACK:", dict(fallback))
print("reason_code 分布(条目):", {r: sum(1 for i in items if i["reason_code"] == r) for r in REASON_PRIORITY})
```

运行方式（工作目录 `D:/Dev/StudyCheck`）：`py -3.14 - <<'PY' ... PY`（stdin 喂入，不落盘任何脚本/输出文件）。

---

## 3. 独立脚本原始输出（未改写）

```text
=== H2 独立复算（只读原始 fixture，0 个 dashboard import）===
fixture 文件: 源码工作区/v0714-independent-20261024/02_后端/homework_web/fixtures/h2_error_fixture.json
事件总数: 234
video_error 事件数: 64
分组数(唯一三元组): 27
条目数: 27
每条字段数: 15
字段名: ['affected_students', 'assignment_id', 'bvid', 'course', 'duration_seconds', 'first_seen', 'group_id', 'last_seen', 'old_url', 'other_bvids', 'p', 'reason_code', 'reason_codes_extra', 'sample_event_ids', 'uploader']
整组消失(invalid_key 坏键组 - 有效组): 7
整组消失三元组: [('ASSIGN-DEMO-001', 'BV1XXXXXXXX', 8), ('ASSIGN-DEMO-001', 'BV1XXXXXXXX', 12), ('ASSIGN-DEMO-001', 'BV1XXXXXXXX', 26), ('ASSIGN-DEMO-002', 'BV1XXXXXXXX', 1), ('ASSIGN-DEMO-002', 'BV1XXXXXXXX', 3), ('ASSIGN-DEMO-003', 'BV1XXXXXXXX', 8), ('ASSIGN-DEMO-003', 'BV1XXXXXXXX', 10)]
invalid_key 事件数: 12 去重坏键组: 7
非视频事件: 170 无效原因: 1 无时间戳: 0
KEY_FALLBACK: {'reason_code': 64}
reason_code 分布(条目): {'video_unavailable': 9, 'non_video_direct_link': 10, 'invalid_video_link': 8}
```

**三个关键数字**：`15` 字段、`27` 组、`7` 个整组消失。

字段数逐项核对（15 = 必填 14 + 可选 1）：`assignment_id`、`group_id`、`course`、`bvid`、`p`、`reason_code`、`reason_codes_extra`、`uploader`、`affected_students`、`first_seen`、`last_seen`、`sample_event_ids`、`old_url`、`duration_seconds`（以上 14 必填）+ `other_bvids`（可选）。无 `confidence`、无 `status`、无 `first_seen_at`，与契约 §3.2/§3.3/§3.4 一致。

---

## 4. 系统值（内存中运行系统聚合器取得，仅用于 diff）

**命令**（工作目录 `D:/Dev/StudyCheck/源码工作区/v0714-independent-20261024/02_后端/homework_web`）
```bash
py -3.14 - <<'PY'
import sys, json, logging
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
sys.path.insert(0, ".")
from dashboard import repair_queue as rq
p = r"fixtures/h2_error_fixture.json"
evs = json.load(open(p, encoding="utf-8-sig"))["events"]
items = rq.build_repair_queue(evs)
print("SYSTEM items:", len(items))
print("SYSTEM fields per item:", len(items[0]))
print("SYSTEM count_groups:", rq.count_groups(evs))
print("SYSTEM unique triples:", len({(i['assignment_id'], i['bvid'], i['p']) for i in items}))
PY
```

**原始输出（stdout）**
```text
SYSTEM items: 27
SYSTEM fields per item: 15
SYSTEM count_groups: 27
SYSTEM unique triples: 27
```

**原始输出（stderr）**
```text
WARNING OLD_URL_SYNTHESIZED: 17 of 27 items 的 old_url 为合成值（契约 §3.6.1 只允许合成，禁止反查工程文件）: VID-ASSIGN-DEMO-001-BV1ZZZZZZZZZ-p17, VID-ASSIGN-DEMO-001-BV1WWWWWWWWW-p5, VID-ASSIGN-DEMO-002-BV1YYYYYYYYY-p23, VID-ASSIGN-DEMO-001-BV1WWWWWWWWW-p16, VID-ASSIGN-DEMO-001-BV1WWWWWWWWW-p23 ... — 若工程侧写法非标准形态（`?p=` 前无斜杠、带 t/vd_source、http 等），K3 规范化后仍不相等会被判 url_mismatch
WARNING KEY_FALLBACK: 64/64 条视频事件使用 payload.reason_code（契约键为 failure_reason），请上游修正
WARNING SKIPPED_EVENTS: 183 条事件未进入清单 {'non_video': 170, 'invalid_key': 12, 'invalid_reason': 1, 'no_timestamp': 0}；其中 invalid_key 涉及 7 个组整组消失（该组无其他有效上报）
```

---

## 5. 与 `docs/evidence/R1_R2_verify_matrix.md` 的 diff

矩阵原文相关行（只读引用，未改）：

```text
| R1-F3 契约三份 | PASS | repair_queue fields=15 |
| R1-B1 H2 清单导出 | PASS | 24 passed in 0.77s |
| R2-B4 SC-31 指标 | PASS | 6 指标 / 30 字段 |
```

| 指标 | 隔离 agent 独立复算 | 系统值（§4 实跑） | 矩阵记载 | diff |
|---|---|---|---|---|
| 字段数 | **15**（字段名逐项见 §3） | 15（`SYSTEM fields per item`） | `R1-F3`：`repair_queue fields=15` | **空** |
| 组数 | **27**（唯一三元组 = 条目数） | 27（`items` / `count_groups` / `unique triples` 三处一致） | 矩阵无「组数」行；`R1-B1` 的 `24 passed` 是 pytest 用例数，不是视频组数 | **空** |
| 整组消失 | **7**（7 个三元组见 §3） | 7（`SKIPPED_EVENTS` 日志「invalid_key 涉及 7 个组整组消失」） | 矩阵无该数字行 | **空** |

**旁证交叉核对**（隔离脚本输出 vs 系统 stderr 原值）：

| 项 | 隔离复算 | 系统值 | diff |
|---|---|---|---|
| 事件总数 / video_error 数 | 234 / 64 | — / 64（`KEY_FALLBACK 64/64`） | 空 |
| 非视频 / invalid_key / 无效原因 / 无时间戳 | 170 / 12 / 1 / 0 | 170 / 12 / 1 / 0（`SKIPPED_EVENTS`） | 空 |
| key 兜底 | `{'reason_code': 64}` | `KEY_FALLBACK: 64/64 ... payload.reason_code` | 空 |
| 被跳过事件总数 | 170+12+1+0 = 183 | 183（`SKIPPED_EVENTS`） | 空 |

**diff 结论**：三个关键数字 `15 / 27 / 7` 与系统值、矩阵记载逐项一致，**diff 为空**。矩阵里的 `24 passed` 与 `6 指标 / 30 字段` 分别属于测试计数与 SC-31 指标文档，与本 H2 清单的 27 组/7 组不是同一计量对象，不构成冲突，也未拿来反推本文数字。

---

## 6. 结论

- H2 三个关键数字独立复算成立：**15 个字段、27 个组、7 个整组消失**。
- 与系统值 diff 为空；与 `R1_R2_verify_matrix.md` 可对照项 diff 为空。
- 本项**无红灯**。
- 观察项（不改变上述判定）：7 个整组消失的三元组均含 `BV1XXXXXXXX`（非法 BV 形态的造数据），符合 fixture `note` 所述「全部为造数据」；系统 stderr 的 `OLD_URL_SYNTHESIZED 17/27` 与 `KEY_FALLBACK 64/64` 属契约告警，非本复算的指标差异。

**复核人**：隔离 agent
**日期**：2026-12-01
