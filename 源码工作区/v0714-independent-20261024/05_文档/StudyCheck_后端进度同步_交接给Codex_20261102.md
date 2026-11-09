# 目的

本文件交给 **Codex** 执行「StudyCheck 后端学习进度自动同步」的后端开发任务。读完这一份就应该能直接动手，不需要再问背景。

要解决的具体问题只有一个：**学生实际看了新视频之后，后端的「最新进度」必须及时、可重复地落到库里，教师端与离线重算 MD 都读到同一套数字，而不是停在某一份旧快照上。**

本任务的交付边界：

- 只改 **代码** + **建表/迁移脚本**，不碰生产数据。
- 只读核对现状、本地跑测试；**不部署、不重启服务、不连生产库**。
- 交付物是：代码改动 + 新增测试 + 一份改动说明（见文末 DoD 的回报模板）。

---

# 背景与现状（含代码位置）

## 0. 仓库根与工程位置

工作副本根目录（本机）：

```
C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024
```

| 目录 | 作用 |
| --- | --- |
| `02_后端/homework_web` | Django 站点（教师页 / 学生页 / 报告），systemd 单元 `studycheck-web`，端口 18800 |
| `02_后端/receiver` | 独立的 Python HTTP 接收服务（无 Django），systemd 单元 `studycheck-receiver`，端口 18790 |
| `03_前端` | 桌面客户端源码，`VERSION` = `0.9.15` |
| `04_测试与联调` | 一次性脚本、离线 MD 重建流水线 |
| `05_文档` | 交接与分析文档 |
| `06_运维` | 运维脚本（多数硬编码生产路径） |

## 1. 生产运行形态

```
学生桌面客户端
   └─ HTTPS ──► /studycheck-api/* ──► Caddy
                                        ├─► studycheck-receiver (127.0.0.1:18790)  提交接收 / 学生档案同步
                                        └─► studycheck-web      (127.0.0.1:18800)  教师页 / 报告

/srv/studycheck/current -> /srv/studycheck/releases/<ver>
/srv/studycheck/runtime/data/
    ├── accounts.sqlite3                 Django 自己的库
    ├── review_results.sqlite3           submissions / review_results / review_uploads /
    │                                     answer_window_requests / student_cloud_profiles
    ├── learning_sessions.db             计时器会话（learning_sessions / learning_heartbeats）
    ├── personal_episode_lineage.json    ★ 逐集映射（Django 只读）
    └── personal_episode_schedule.sqlite3 ★ 两周计划（布置日/截止日，Django 可写）
```

## 2. 进度数据怎么写进库（写入侧）

**写入完全发生在 receiver，不在 Django。** Django 侧对 `student_cloud_profiles` 只读，唯一例外是 `dashboard/student_purge.py:263` 的删除。

| 位置 | 说明 |
| --- | --- |
| `02_后端/receiver/receiver_server.py:2556-2598` | `POST /api/student-profile`，按 `action` 分派：`bind` / `sync` / `sync-windows` |
| `02_后端/receiver/receiver_server.py:2576-2583` | `action == "sync"` → `save_snapshot(...)` |
| `02_后端/receiver/student_profile_store.py:98-140` | `save_snapshot()`：**整份覆盖**，`UPDATE student_cloud_profiles SET snapshot_json = ?, updated_at = ?`（136-139 行） |
| `02_后端/receiver/student_profile_store.py:30-32` | `_identity_key()` = `sha256(f"{school.casefold()}\n{name.casefold()}")`，生产表的主键 |
| `02_后端/receiver/student_profile_store.py:44-58` | `init_profile_tables()`：`student_cloud_profiles(identity_key PK, student_name, school_name, recovery_code_hash, snapshot_json, created_at, updated_at)` |
| `02_后端/receiver/receiver_server.py:3662-3667` | 服务启动时统一建表：`init_db / init_profile_tables / resubmit_store.init_tables / ...` |
| `02_后端/receiver/timer_store.py:88-104` | 已有的幂等先例：`learning_heartbeats` 上的 `UNIQUE(session_id, heartbeat_seq)` |
| `03_前端/workflows/cloud_profile.py:195-208` | 客户端 `push_current()`：把本地整份 `progress` 连同 `answer_windows` 一起 POST |

客户端本地写盘是**时间戳感知、非破坏性合并**（`learning/progress_io.py:276-280` `save_progress(..., preserve_completed=True)`），**但服务端没有对应的合并**。`06_运维/export_one_student_progress.py:75` 的恢复说明里那句「请先关闭其他设备上的软件，避免空进度回传」，就是这个缺口在现网留下的痕迹。

## 3. 进度数据怎么被读出来（读取侧）

| 页面 / 接口 | 代码 | 数据来源 |
| --- | --- | --- |
| `/teacher/personal-lineage/`（个人逐集续学进度） | `dashboard/personal_lineage.py:107-111` → `_build()` `34-97` | 映射文件 + `student_cloud_profiles` + `review_results` |
| `/teacher/api/personal-lineage` | `dashboard/personal_lineage.py:100-104` | 同上 |
| `/teacher/personal-lineage/schedule/`（设布置日/截止日） | `dashboard/personal_lineage.py:114-141` | 写 `personal_episode_schedule.sqlite3` |
| `/teacher/v11-group-progress/`（V11 第一周名单页） | `dashboard/roster_progress.py:76-201` | `student_cloud_profiles` + `review_results`，**与映射文件无关** |

路由定义在 `dashboard/urls.py:103-107`。

读取用的连接是 `dashboard/review_repository.py:246-266` 的 `_readonly_connection()`：`mode=ro` + `PRAGMA query_only = ON` + `timeout=1.0` + 校验 `review_results` 必需列。

## 4. 映射文件（口径的「目标集」来源）

生产路径 `/srv/studycheck/runtime/data/personal_episode_lineage.json`，由 `homework_web/settings.py:92-94` 的 `PERSONAL_LINEAGE_MANIFEST_PATH` 指定（默认值 `REVIEW_DATABASE_PATH.parent / "personal_episode_lineage.json"`）。

结构（`schema` 必须为 `1`，`personal_lineage.py:23-31` 强校验）：

```json
{
  "schema": 1,
  "students": [
    {
      "student_id": "26-GH-006",
      "name": "…", "school": "…", "group": "计算机学习小组",
      "lineage_id": "26-GH-006:ab12cd34ef56",
      "candidate_status": "ready | review_required | unchanged",
      "basis": "student_report | cloud_completed | student_report+cloud_completed | none",
      "target_count": 138, "baseline_count": 5, "remaining_count": 133,
      "review_required": false,
      "issues": [],
      "episodes": [
        { "key": "BV1G4411H78N:P1", "url": "https://www.bilibili.com/video/BV1G4411H78N/?p=1",
          "day": "day01", "baseline_source": "student_report", "remaining": false }
      ]
    }
  ],
  "unmatched_report_people": []
}
```

`episodes[*].key` 的构造（`02_后端/../04_测试与联调/build_continuation_md.py:198-204`）：

```python
def video_key(url):   # → f"{match.group(1).upper()}:P{int(part)}"
```

`episodes[*].url` 保留 MD 原文（大小写原样）。`episodes` 记录在 `build_continuation_md.py:803-806` 写入，映射文件在 `812` 行写为 `课程谱系映射.json`，再由运维 `cp` 成 `personal_episode_lineage.json`。

## 5. 现行口径定义（必须在改动后保持不变）

`dashboard/course_lineage.py:42-104`：

| 名称（返回字段） | 定义 | 代码位置 |
| --- | --- | --- |
| `target_video_count` | `len({episodes[*].key})` | 49、92 行 |
| `student_report_or_cloud_baseline_count`（baseline） | `{e.key for e in episodes if e["baseline_source"]}` | 50、53、93 行 |
| `measured_watch_count`（watched） | 云端 item 满足 `_qualified_watch` 且在 target 内 | 25-32、67-70、95 行 |
| `filled_count`（filled） | 云端 item `homework_status == "completed"` 且在 target 内 | 71-72、96 行 |
| `recognized_unique_count` | `baseline | watched | filled` | 88、97 行 |
| `remaining_video_count` | `target - recognized` | 98 行 |
| `receipt_count` / `submitted_day_keys` | 来自 `review_results`，**与上面 5 项无包含关系，是独立口径** | 73-87、101、100 行 |

`_qualified_watch`（`course_lineage.py:25-32`）要求同时满足：

```python
item["completed"] is True
and float(watch_summary["effective_watch_ratio"]) >= 0.85
and float(watch_summary["max_position_ratio"])  >= 0.90
```

`pacing()`（`dashboard/personal_schedule.py:56-77`）用实时 `recognized` 与计划里**冻结**的 `baseline_at_start` 求差：

```python
actual = max(recognized - plan["baseline_at_start"], 0)   # 72-73 行
```

`baseline_at_start` 在 `set_plan()` 首次写入时定格，之后不可改（`personal_schedule.py:42-46`）；`start_date` 也锁定，只有 `due_date` 可调。

---

## 6. 勘误（与任务下发时的口述不一致，**以代码为准**）

> 下列每一条都已用代码或实测确认。凡是与口述冲突的地方，请按本节执行。

| # | 口述 | 实际情况 |
| --- | --- | --- |
| E-1 | 关键模块含 `dashboard/roster_progress.py`，教师端展示的总目标/基线/剩余来自映射文件 | `roster_progress.py` 是 **V11 第一周名单页**（固定 121 集、按 `video_number` 计数、卡片号 `L%03d`），**完全不读映射文件**。教师逐集进度页是 `personal_lineage.py`。两页口径不同，**本来就不该相等**，不要合并、不要互相校验。 |
| E-2 | 后端 = Django `homework_web`，systemd `studycheck-web` | 还有一个 **`studycheck-receiver`（18790）**。学生进度**只由 receiver 写入**，Django 对 `student_cloud_profiles` 只读。改写入逻辑要改 `02_后端/receiver`，改展示要改 `02_后端/homework_web`，**两个服务两个发布单元**。 |
| E-3 | 「`completed is True` 表示这一集已完成」 | 不完整。教师页还要 `effective_watch_ratio >= 0.85` 且 `max_position_ratio >= 0.90`（`course_lineage.py:25-32`）。**更严重的是两处口径不一致**：离线重建脚本 `build_continuation_md.py:411` 的 `cloud_completed()` **只看 `completed is True`，不看阈值**。同一个人在两处的「已完成」会不同，这正是本次要统一的东西之一。 |
| E-4 | 幂等键建议用 `student_id + BV:P + 事件类型` | 上报链路里**没有可信的 student_id**。receiver 只拿到 `student_name` + `school_name`；`learning_sessions.student_id`（`timer_store.py:70`）是客户端自报、且该表连学校字段都没有。请用已有的 `identity_key = sha256(school.casefold()\nname.casefold())`（`student_profile_store.py:30-32`）当身份段。 |
| E-5 | 映射文件叫 `personal_episode_lineage.json` | 正确，但它是 `课程谱系映射.json` **改名部署**的。历史上被人工改过三次（`973 → 1023 → 云端优先版`，见 `StudyCheck_交接包_20261101/README_交接说明.md`）。所以**必须有自动校验脚本**（T5），手改一次就可能让全站数字漂。 |
| E-6 | 客户端当前版本 0.9.11 | 本工作副本 `03_前端/VERSION` = **0.9.15**。0.9.11 是 20261029 的线上版本。写兼容性判断时按「≤0.9.15 的旧客户端」措辞。 |
| E-7 | — | `personal_lineage.py:83` 用 `courses.update(...)` 合并同一学生的**多份**档案快照，**不看 `updated_at`**。生产表 `identity_key` 是主键（一人一行），但 `(student_name, school_name)` 没有 UNIQUE，同校不同写法（「广州工商学院」/「广州工商学院三水校区」）确实会产生两行。合并顺序因此是不确定的。 |
| E-8 | — | `_build()` 的 `summary`（`personal_lineage.py:91-97`）**没有** `recognized` 字段；`recognized_unique_count` 只出现在每个学生行里。模板 `templates/dashboard/personal_lineage.html:41-46` 也不显示它。 |
| E-9 | — | 全仓库**没有任何测试**引用 `course_lineage` / `personal_lineage`（`grep -rl` 结果为 0）。`dashboard/tests.py:20-57` 的 `create_review_database()` **不建 `student_cloud_profiles` 表**。所有用例都得自己搭夹具。 |
| E-10 | — | `summarize_student_lineage` 假设 `course["items"]` 是 **dict**（`course_lineage.py:63` 的 `.values()`）。传 list 直接 `AttributeError`（已实测）。同库另外两处读取（`progress.py:288-289`、`06_运维/export_one_student_progress.py:47-49`）**都容忍 list**。 |
| E-11 | — | `save_snapshot()` 用默认 5s sqlite 超时，**不重试**；超时抛的 `sqlite3.OperationalError` 在 `receiver_server.py:2591-2596` **没有被捕获**（只捕获 `UnicodeDecodeError` / `JSONDecodeError` / `ProfileSyncError`），会直接断连接。`bind_profile()` 与随后的 `UPDATE` 还分属两条连接，中间无事务。 |

---

# 需求清单（编号任务项）

- **T1** 进度回传可靠性：事件不丢、不重复计、同集多次上报幂等
- **T2** 口径统一：对外只暴露 baseline / watched / filled / recognized / target，且强制 `recognized ≤ target`
- **T3** BV 号大小写：内部大写匹配、对外保留原始大小写，并加回归测试
- **T4** 最新进度可查询：快照反映「截止当前」，提供只读导出（每位同学每门课已完成的 `BV:P`）
- **T5** 与教师页联动：页面/接口/映射文件/进度库四方一致，改任一方都能立刻发现

---

## T1 进度回传可靠性：不丢、不重、幂等

### 现状代码位置

| 位置 | 问题 |
| --- | --- |
| `02_后端/receiver/student_profile_store.py:98-140` `save_snapshot()` | 整份 `UPDATE ... snapshot_json = ?`（136-139）。后到的**旧**快照会覆盖先到的**新**进度。 |
| 同上 `104` → `61-95` `bind_profile()` | 先开一条连接读旧快照，再开另一条连接写；两条连接之间无事务，存在 TOCTOU。 |
| 同上 `101-103`、`130-132` | 只校验体积，不校验内容结构。 |
| `02_后端/receiver/receiver_server.py:2591-2596` | 只捕获 `UnicodeDecodeError` / `json.JSONDecodeError` / `ProfileSyncError`。`sqlite3.OperationalError`（database is locked / disk full）无人接，直接断连。 |
| `02_后端/receiver/timer_store.py:88-104` | **已有幂等先例**：`UNIQUE(session_id, heartbeat_seq)`。可照此模式设计。 |
| 每集完成事件 | **目前没有独立存储**，只作为快照 JSON 的一个字段存在，随快照被整份覆盖。 |

### 要改什么

1. **新增事件表**（receiver 侧，`CREATE TABLE IF NOT EXISTS`，不要动 Django migrations）：

```sql
CREATE TABLE IF NOT EXISTS student_progress_events (
    event_key     TEXT PRIMARY KEY,   -- sha256(identity_key|episode_key|event_type)
    identity_key  TEXT NOT NULL,      -- student_profile_store._identity_key()
    student_name  TEXT NOT NULL,
    school_name   TEXT NOT NULL,
    episode_key   TEXT NOT NULL,      -- 统一大写 BV...:P{n}
    event_type    TEXT NOT NULL,      -- 'watch_completed' | 'homework_filled'
    first_seen_at TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    payload_json  TEXT NOT NULL DEFAULT '{}',
    source        TEXT NOT NULL DEFAULT 'client_snapshot'
);
CREATE INDEX IF NOT EXISTS idx_progress_events_identity
    ON student_progress_events(identity_key, event_type);
```

- `identity_key` 必须复用 `student_profile_store._identity_key()`，**不要**用客户端自报的 `student_id`（见勘误 E-4）。
- `episode_key` 必须复用与 `course_lineage.episode_key()` **同一套规范化规则**（大写 BV + `:P{n}` 十进制去前导零）。建议把规范化函数放一个共用模块，两处 import 同一份实现，**不允许复制两个版本**。
- 新增 `init_progress_event_tables(database_path)`，在 `receiver_server.py:3662-3667` 的启动初始化链里调用。

2. **幂等写入**：`record_progress_events(conn, identity, events)`

```sql
INSERT INTO student_progress_events (...) VALUES (...)
ON CONFLICT(event_key) DO UPDATE SET
    last_seen_at = excluded.last_seen_at,
    payload_json = excluded.payload_json;
```

- 同一 `(identity, BV:P, event_type)` 重复上报 → 只有一行，`first_seen_at` 不变，`last_seen_at` 前进。
- 统计一律用 `COUNT(DISTINCT event_key)`，不要用 `COUNT(*)` 之外的口径。

3. **服务端单调合并** `merge_progress(previous, incoming) -> merged`，替换 `save_snapshot()` 里的整份覆盖：

| 字段 | 合并规则 |
| --- | --- |
| `courses[course_key].items[item_id]` | 逐集合并；item 用 `url` 解析出的 `episode_key` 优先，解析失败再退回 item 自身的 key |
| `completed` | **一次为 True 不可回退**（本次不实现 reset） |
| `watch_summary.effective_watch_ratio`、`max_position_ratio` | 取 `max` |
| `watch_summary.last_event_at` | 取较晚的 ISO 时间 |
| `homework_status` | `"completed"` 优先于其它值 |
| 其他字段（title / duration / part 等） | 新载荷有则覆盖，无则保留旧值 |
| `answer_windows` | **保持**现有 `student_profile_store.py:105-129` 的逻辑不动（按 `(markdown_sha256, video_id)` 取最早 `started_at`） |

4. **写路径事务化**：一次 `BEGIN IMMEDIATE` 内完成「读旧快照 → 合并 → 写快照 → 写事件」。显式 `PRAGMA busy_timeout=5000`；对 `sqlite3.OperationalError` 重试 3 次（50/150/400ms 退避），仍失败则返回 **503 + `error_code="PROFILE_WRITE_BUSY"`**，**不得静默丢事件**。

5. 结构校验（新）：`snapshot["progress"]["courses"]` 必须是 dict；每个 `course["items"]` 允许 **dict 或 list**，统一归一成 dict 再处理（见勘误 E-10）。非法结构返回 400 `INVALID_SNAPSHOT_SHAPE`，不要 500。

### 验收标准

新建 `02_后端/receiver/tests_progress_events.py`（`unittest`，只 import `student_profile_store` 等纯 stdlib 依赖，**不要** import `receiver_server`）：

```bash
cd "C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/work/v0714-independent-20261024/02_后端/receiver"
python -m unittest tests_progress_events -v
```

必须全部通过，且至少覆盖：

| 用例 | 断言 |
| --- | --- |
| `test_same_event_three_times_counts_once` | 同一 `(identity, BV11X4Y1J7SI:P3, watch_completed)` 连发 3 次 → `SELECT COUNT(*) FROM student_progress_events` **== 1**；`first_seen_at` 三次相同，`last_seen_at` 单调不减。 |
| `test_case_variants_are_one_event` | 依次上报 `BV11X4y1j7si` 与 `BV11X4Y1J7SI`（其余同）→ 事件表 **== 1** 行，`episode_key == "BV11X4Y1J7SI:P3"`。 |
| `test_older_snapshot_does_not_erase_progress` | 第 1 次同步含 A 集 `completed=true`；第 2 次同步只含 B 集 → 合并后 A、B 都在，A 的 `completed` 仍为 **True**，A 的 `effective_watch_ratio` 取两次的 **max**。 |
| `test_no_event_lost_when_snapshot_replaced` | 同步 10 集后，再同步一份只剩 1 集的快照 → `student_progress_events` 仍有 **10** 行。 |
| `test_concurrent_writes_no_loss` | 2 个线程各写 50 个不同事件 → 无异常抛出，`COUNT(*) == 100`。 |
| `test_write_failure_returns_503` | monkeypatch 底层 `execute` 抛 `sqlite3.OperationalError("database is locked")` 3 次 → `save_snapshot` 抛 `ProfileSyncError(code="PROFILE_WRITE_BUSY")`（不是裸异常）。 |
| `test_list_form_items_accepted` | `course["items"]` 传 **list** → 正常合并，不抛 `AttributeError`（对齐勘误 E-10）。 |

期望输出形如：

```
.....
----------------------------------------------------------------------
Ran 7 tests in X.XXXs

OK
```

---

## T2 口径统一 + 强制 `recognized ≤ target`

### 现状代码位置

| 位置 | 现状 |
| --- | --- |
| `02_后端/homework_web/dashboard/course_lineage.py:42-104` | 计算全套口径，`recognized = baseline | watched | filled`（88 行） |
| `course_lineage.py:67-68` | watched/filled 都过 `if key not in valid: continue`；baseline 本就取自 `valid`。因此**今天结构性成立** `recognized ⊆ target` |
| 同上 | **但没有任何断言**。将来任一重构（例如允许云端出现映射外的集、或 baseline 改成从别处取）都会静默失真 |
| `02_后端/homework_web/dashboard/personal_lineage.py:91-97` | `summary` 有 `people/target/baseline/pending_baseline/measured_watch/filled/remaining`，**缺 `recognized`** |
| `04_测试与联调/build_continuation_md.py:399-419` `cloud_completed()` | 统计「已完成」**只看 `completed is True`**，不套 0.85/0.90 阈值 → 与教师页口径不一致（勘误 E-3） |

### 要改什么

1. `course_lineage.py` 新增异常类型与不变式检查：

```python
class LineageInvariantError(RuntimeError):
    """recognized 超出 target 时抛出；绝不静默截断。"""

# summarize_student_lineage 内，return 之前：
if len(recognized) > len(valid):
    raise LineageInvariantError(
        f"student_id={student['student_id']} target={len(valid)} recognized={len(recognized)} "
        f"extra={sorted(recognized - valid)}"
    )
```

2. `personal_lineage._build()` 捕获该异常 → 返回 `{"ok": False, "error": "lineage_invariant_violation", "detail": {...}}`；`api()` 对应该错误返回 **HTTP 500**（不是 200，也不是静默截断）。

3. `_build()` 的 `summary` 补 `recognized`：

```python
"summary": {"people": ..., "target": ..., "baseline": ..., "pending_baseline": ...,
            "measured_watch": ..., "filled": ..., "recognized": sum(r["recognized_unique_count"] ...),
            "remaining": ...}
```

并保持恒等 `recognized + remaining == target`（逐学生与汇总两级都成立）。

4. **口径唯一化**：把「云端 item 是否算完成观看」抽成一个函数，`course_lineage._qualified_watch` 与 `build_continuation_md.cloud_completed` 用**同一实现**（或让后者明确以 `--mode page` 走阈值口径，并在输出里打印所用口径）。二者不一致必须在 T5 的校验脚本里被检测出来。

5. 字段命名冻结：对外只保留这 7 个键，不再新增同义字段 —— `target_video_count` / `student_report_or_cloud_baseline_count` / `measured_watch_count` / `filled_count` / `recognized_unique_count` / `remaining_video_count` / `receipt_count`。

### 验收标准

新建 `02_后端/homework_web/dashboard/tests_personal_lineage.py`。

> 夹具提示：`dashboard/tests.py:20-57` 的 `create_review_database()` **不建** `student_cloud_profiles`。照 `dashboard/tests_today_board.py:35-59` 的 `_create_review_db()` 自己建；注意生产表有 `identity_key` 主键，夹具至少要建 `(student_name, school_name, snapshot_json, updated_at)` 四列并允许同一 `(name, school)` 多行。映射文件写到 `TemporaryDirectory` 里，用 `self.settings(PERSONAL_LINEAGE_MANIFEST_PATH=..., REVIEW_DATABASE_PATH=...)` 覆盖。

```bash
cd "C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/work/v0714-independent-20261024/02_后端/homework_web"
PYTHONPATH="../../.testdeps" python manage.py test dashboard.tests_personal_lineage -v 2
```

| 用例 | 断言 |
| --- | --- |
| `test_target_baseline_watched_filled_recognized` | 构造 target=3、baseline=1、云端 watched=1、filled=1（三者互不重叠）→ `recognized == 3`，`remaining == 0` |
| `test_cloud_episode_outside_manifest_ignored` | 云端有 4 集，其中 1 集不在 manifest → `recognized == 3`，`remaining == 0`，**不报错**（这是"越界数据被挡在口径外"，不是不变式违规） |
| `test_recognized_never_exceeds_target` | 对每个学生断言 `recognized_unique_count <= target_video_count` |
| `test_summary_identity_holds` | 每个学生 `recognized + remaining == target`；summary 层同样成立 |
| `test_summary_exposes_recognized` | `payload["summary"]["recognized"]` 存在且等于各学生之和 |
| `test_invariant_violation_returns_500` | monkeypatch `summarize_student_lineage` 返回 `recognized=4, target=3` → `GET /teacher/api/personal-lineage` **status 500**，body `error == "lineage_invariant_violation"`，body 里带 `detail` |
| `test_qualified_watch_thresholds` | `completed=True` 但 `effective_watch_ratio=0.80` → **不计入 watched**；`0.85/0.90` 边界值 → 计入 |

期望输出：`OK`，且用例数 ≥ 7。

---

## T3 BV 号大小写：内部大写匹配、对外原样输出

### 现状代码位置

| 位置 | 现状 |
| --- | --- |
| `02_后端/homework_web/dashboard/course_lineage.py:14-22` | `episode_key()` 返回 `f"{match.group(1).upper()}:P{int(page)}"` —— **内部匹配键统一大写** |
| 同上 `18` | `re.search(r"/video/(BV[A-Za-z0-9]+)", parsed.path, re.I)` —— 匹配本身大小写不敏感 |
| `04_测试与联调/build_continuation_md.py:803-806` | manifest 的 `episodes[*].url` 写入 MD 原文 URL，**原始大小写被保留** |
| `04_测试与联调/build_continuation_md.py:143-155` | 已有显式约定：`SUBCOURSE_SWAPS[...]["new_bv_url"] = "BV11X4y1j7si"`，注释原文「Bilibili BV ids are case-sensitive: the link and the entry line must carry the catalogue's original casing, not the upper-cased match key.」 |
| 教师 API | 目前**不输出任何 BV 链接**（`_build` 只输出计数），所以现网没有"大写 BV 泄漏到外链"的故障；风险在下一步生成外链/重建 MD 时 |

**项目既有结论**（出自上述代码注释与 20261101 验收记录）：BV 号大小写敏感，`BV11X4Y1J7SI` 这种全大写形式 B 站判为无效，必须写成 `BV11X4y1j7si`。

**已实测确认**：

```
episode_key("https://www.bilibili.com/video/BV11X4y1j7si/?p=3") == "BV11X4Y1J7SI:P3"
episode_key("https://www.bilibili.com/video/BV11X4Y1J7SI/?p=3") == "BV11X4Y1J7SI:P3"
episode_key("https://b23.tv/1Q04B9B") is None          # 短链不解析，属预期
```

### 要改什么

1. **硬性规则写进代码**：凡对外输出 BV（URL、导出文件、MD 行），**一律取 `episodes[*].url` 或从 url 里按原样截取**；`episodes[*].key` **只作匹配键，禁止拼链接**。

2. `course_lineage.py` 增加只读取值函数，用 docstring 把规则钉死：

```python
def episode_url_map(student: dict) -> dict[str, str]:
    """key(大写) -> 原始 url(大小写原样)。对外输出只准用这个函数取链接。"""
```

3. T4 的导出命令、任何新增页面/接口，取链接必须走 `episode_url_map()`；CodeQL 式自查：`grep -rn "video/{.*key" dashboard/` 不应命中。

4. 若将来要从 key 反推链接（例如 key 在库里、url 丢了），必须**从 manifest 反查 url**，找不到就报错，**不得回退成大写拼接**。

### 验收标准

在 `dashboard/tests_personal_lineage.py` 里加：

| 用例 | 断言（逐条 assert） |
| --- | --- |
| `test_episode_key_case_insensitive_matching` | `episode_key(".../BV11X4y1j7si/?p=3") == episode_key(".../BV11X4Y1J7SI/?p=3") == "BV11X4Y1J7SI:P3"` |
| `test_bv_case_preserved_in_outbound_url` | manifest 里 `key="BV11X4Y1J7SI:P3"`、`url="https://www.bilibili.com/video/BV11X4y1j7si/?p=3"`；导出/外链输出 `assert "BV11X4y1j7si" in outbound` 且 `assert "video/BV11X4Y1J7SI" not in outbound` |
| `test_episode_url_map_prefers_manifest_url` | `episode_url_map(student)["BV11X4Y1J7SI:P3"]` 逐字等于 manifest 的 url（不是重新拼接的） |
| `test_outbound_never_uses_uppercase_bv` | 遍历整个导出结果的所有 URL，断言没有一个 URL 的 BV 段是全大写且与 manifest url 不同 |

再补一条**跨模块一致性**用例：

| 用例 | 断言 |
| --- | --- |
| `test_key_roundtrip` | 对 manifest 每集：`episode_key(episode["url"]) == episode["key"]`，同时 `episode["url"]` 里的 BV 字面量与 `episode["key"]` 的 BV 段**忽略大小写相等** |

跑法同 T2。期望：全部 `OK`。

---

## T4 最新进度落库与可查询

### 现状代码位置

| 位置 | 现状 |
| --- | --- |
| `02_后端/receiver/student_profile_store.py:134` | `updated_at` 是**服务端写入时刻**（`datetime.now().astimezone()`），不是学生设备时间 |
| `02_后端/homework_web/dashboard/personal_lineage.py:55-58` | 只 `SELECT student_name, school_name, snapshot_json`，**不取 `updated_at`** → 教师页看不到"这份进度有多新" |
| `personal_lineage.py:78-83` | 同一学生多份快照 `courses.update(...)`，**不看 `updated_at`**（勘误 E-7） |
| `06_运维/export_one_student_progress.py` | 单学生导出成**恢复包 ZIP**，硬编码 `/srv/studycheck/...`，**不是**「每位同学每门课已完成的 BV:P 列表」 |
| `04_测试与联调/diff_cloud_progress_20261102.py` | 一次性对比脚本，同样硬编码路径 |
| `dashboard/management/commands/` | 现有 6 个命令：`archive_test_data / create_wechat_executor / export_review_pack / recompute_final_scores / setup_pm_group / setup_v11_board`，**没有**任何进度导出 |

### 要改什么

1. **新增只读命令** `dashboard/management/commands/export_personal_progress.py`。

   > 形态选择：用 **Django management command** 而不是新增 HTTP 接口 —— 这个导出只给教师离线重算 MD 用，不需要给教师端再开一个可被爬取的接口，也就不新增鉴权面。**本次不新增任何 HTTP 路由。**

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--student-id` | 空（全部） | manifest 里的学员编号，如 `26-GH-006` |
| `--group` | 空（全部） | `计算机学习小组` / `电子学习小组` |
| `--format` | `json` | `json` 或 `csv` |
| `--out` | 空（stdout） | 输出文件路径 |
| `--manifest` | `settings.PERSONAL_LINEAGE_MANIFEST_PATH` | 映射文件 |
| `--db` | `settings.REVIEW_DATABASE_PATH` | 进度库 |

- 连接必须用 `dashboard.review_repository._readonly_connection()`（`mode=ro` + `query_only=ON`）。
- **口径必须复用** `course_lineage.summarize_student_lineage()`，**禁止**在命令里另写一套计数。
- JSON 顶层结构：

```json
{
  "generated_at": "2026-11-02T…",
  "manifest_path": "…", "database_path": "…",
  "students": [
    {
      "student_id": "26-GH-006", "name": "…", "school": "…", "group": "…",
      "target": 138, "baseline": 5, "watched": 3, "filled": 2,
      "recognized": 7, "remaining": 131,
      "cloud_snapshot_updated_at": "2026-11-02T10:11:12+08:00",
      "cloud_snapshot_age_hours": 2.4,
      "courses": [
        { "course_bv": "BV1G4411H78N",
          "episodes": [
            { "episode_key": "BV1G4411H78N:P1",
              "url": "https://www.bilibili.com/video/BV1G4411H78N/?p=1",
              "day": "day01", "baseline_source": "student_report",
              "completed": false, "filled": false,
              "watch_effective_ratio": null, "watch_max_position_ratio": null }
          ] }
      ]
    }
  ]
}
```

- CSV 为展平的一行一集，表头固定：

```
student_id,school,name,group,course_bv,episode_key,url,day,baseline_source,completed,filled,watch_effective_ratio,watch_max_position_ratio,cloud_snapshot_updated_at
```

2. `personal_lineage._build()`：
   - SQL 改为 `SELECT student_name, school_name, snapshot_json, updated_at`（`55-58` 行）。
   - 同一学生多份档案按 `updated_at` **升序**合并（后来的覆盖先来的），并记录 `max(updated_at)`。
   - 学生行新增 `cloud_snapshot_updated_at`、`cloud_snapshot_age_hours`（`now - updated_at`，保留 1 位小数；无档案时为 `null`）。

3. **"最新"的语义要写进注释和页面文案**：`updated_at` = 服务端收到并写入的时刻，可用来判断「客户端多久没来同步」，**不代表**学生设备上的最近学习时刻（后者在 `watch_summary.last_event_at`）。

### 验收标准

```bash
cd "C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/work/v0714-independent-20261024/02_后端/homework_web"
PYTHONPATH="../../.testdeps" python manage.py help export_personal_progress
```

期望：正常打印帮助，**不报错**，且列出上表 6 个参数（`--student-id / --group / --format / --out / --manifest / --db`）。

```bash
PYTHONPATH="../../.testdeps" python manage.py export_personal_progress \
    --db "<fixture.sqlite3>" --manifest "<fixture.json>" --format csv --out "<tmp>/out.csv"
echo "exit=$?"
head -1 "<tmp>/out.csv"
```

期望：`exit=0`；表头**逐字**等于上面固定表头；数据行数 = 该学生（或全部学生）manifest 里 `episodes` 条数之和。

测试用例（加进 `dashboard/tests_personal_lineage.py`）：

| 用例 | 断言 |
| --- | --- |
| `test_export_matches_api_counts` | 同一夹具下，导出的 `recognized` / `remaining` 与 `GET /teacher/api/personal-lineage` 对应学生行逐字段相等 |
| `test_export_is_read_only` | 导出前后 `student_cloud_profiles.updated_at` 不变；导出后对同一连接执行 `INSERT` 抛 `sqlite3.OperationalError`（`query_only` 生效） |
| `test_export_csv_header_frozen` | 首行逐字等于上面 14 个字段的表头 |
| `test_snapshot_age_exposed` | `updated_at` 设为 `now - 26h` → API 返回 `cloud_snapshot_age_hours >= 26.0` |
| `test_export_url_preserves_bv_case` | 导出 CSV 的 `url` 列含 `BV11X4y1j7si`，且不含 `video/BV11X4Y1J7SI` |
| `test_multi_profile_uses_latest` | 同一 `(name, school)` 两条快照，`updated_at` 早的那条 1 集、晚的那条 2 集 → 输出 2 集，`cloud_snapshot_updated_at` 取晚的那条 |

跑法：`PYTHONPATH="../../.testdeps" python manage.py test dashboard.tests_personal_lineage -v 2`，期望 `OK`。

---

## T5 与教师页联动：四方一致、可一键校验

### 现状代码位置

| 位置 | 现状 |
| --- | --- |
| `dashboard/personal_lineage.py:34-97` | 页面与 API **同源** `_build()`，这一点是好的，不要拆 |
| `templates/dashboard/personal_lineage.html:41-46` | 指标区只有 6 项（学生 / 原目标视频 / 已核对基线 / 实测观看 / 已填写 / 仍未认定），**不显示 `recognized`**，页面无法自证 `已认定 + 仍未认定 == 原目标` |
| `dashboard/roster_progress.py:52-73` | V11 名单页另一套口径（121 集固定）。**不要拿它和本页数字对比**（勘误 E-1） |
| 映射文件部署方式 | 人工 `cp`（历史手改三次：973 → 1023 → 云端优先版）。**零自动校验** |

### 要改什么

1. **新增校验命令** `dashboard/management/commands/check_lineage_consistency.py`：

| 代号 | 级别 | 检查内容 |
| --- | --- | --- |
| `E1` | ERROR | manifest 自洽：`len({e.key}) == target_count`；`baseline_count == len([e for e in episodes if e.baseline_source])`；`remaining_count == target_count - baseline_count` |
| `E2` | ERROR | key 格式：匹配 `^BV[0-9A-Za-z]+:P\d+$`，且 **BV 段必须已全大写**（`^BV[0-9A-Z]+$`）；不合法即 ERROR |
| `E3` | ERROR | key/url 一致：`episode_key(e.url) == e.key`，且 url 里 BV 段与 key 的 BV 段忽略大小写相等（允许字面不同） |
| `E4` | ERROR | 重复身份：同一 `(school, name)` 出现多条 manifest 学生记录 |
| `E5` | WARN | 云端越界：快照里出现 manifest 没有的 `BV:P`（列 key，不中断） |
| `E6` | ERROR | 口径恒等：逐学生 `recognized <= target` 且 `recognized + remaining == target`（直接调 `summarize_student_lineage`，不重算）；汇总层再校验 `summary.target == Σ 学生 target`、`summary.recognized == Σ 学生 recognized`、`summary.remaining == Σ 学生 remaining` |
| `E7` | WARN | 进度过期：`cloud_snapshot_age_hours > 72`（默认阈值，可用 `--stale-hours` 调） |

- 参数：`--manifest`、`--db`、`--stale-hours`（默认 72）、`--strict`（WARN 也算失败）、`--out`（把报告写到文件）。
- 输出格式（每行一条，便于 grep）：

```
E2 ERROR 26-GH-006 bv11x4y1j7si:P3  BV 段未大写
E7 WARN  26-XH-007 张某某  cloud_snapshot_age_hours=96.5
OK: 0 errors, 1 warnings
```

- 退出码：有 ERROR → `1`；只有 WARN → `0`；`--strict` 时 WARN → `1`；全绿 → `0`。

2. **页面补一项**：`templates/dashboard/personal_lineage.html:41-46` 的指标区加 `<article><span>已认定（并集）</span><strong>{{ summary.recognized }}</strong></article>`，紧邻「仍未认定」。

3. **页面口径文案**：在模板顶部说明里补一句「已认定 = 自报/云端基线 ∪ 实测观看 ∪ 已填写；已认定 + 仍未认定 恒等于 原目标视频」。

### 验收标准

```bash
cd "C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/work/v0714-independent-20261024/02_后端/homework_web"
# 1) 干净夹具
PYTHONPATH="../../.testdeps" python manage.py check_lineage_consistency \
    --manifest "<good.json>" --db "<fixture.sqlite3>"
echo "exit=$?"
```

期望：`exit=0`，末行 `OK: 0 errors, 0 warnings`。

```bash
# 2) 把某个 episode key 改成小写 bv11x4y1j7si:P3 再跑
```

期望：`exit=1`，输出含 `E2` 且该行带出问题 key。

```bash
# 3) 把某学生的 remaining_count 改错
```

期望：`exit=1`，输出含 `E1`。

```bash
# 4) 语法/配置自检
PYTHONPATH="../../.testdeps" python manage.py check
```

期望：`System check identified no issues (0 silenced).`

测试用例（加进 `dashboard/tests_personal_lineage.py`）：

| 用例 | 断言 |
| --- | --- |
| `test_consistency_clean_fixture_passes` | `call_command("check_lineage_consistency", ...)` 返回 0，输出含 `OK: 0 errors` |
| `test_consistency_detects_lowercase_bv` | 篡改 key 大小写 → `SystemExit(1)`，输出含 `E2` |
| `test_consistency_detects_baseline_miscount` | 篡改 `remaining_count` → `SystemExit(1)`，输出含 `E1` |
| `test_consistency_detects_duplicate_identity` | manifest 加一条同名同校 → `SystemExit(1)`，输出含 `E4` |
| `test_page_shows_recognized` | `GET /teacher/personal-lineage/` → `assertContains(response, "已认定")`；用正则取出「已认定」「仍未认定」「原目标视频」三个数字，断言 `已认定 + 仍未认定 == 原目标视频` |

---

# 禁止事项

1. **不得改写学生真实成绩。** `review_results` 的 `score / max_score / status / summary / issues_json` 一律只读；`submissions / review_uploads` 不得改动。本次改动不得触碰评分链路（`dashboard/grading.py`、`dashboard/reports.py`）。
2. **不得虚构布置日 / 截止日。** `start_date` / `due_date` 只能来自教师页面 POST（`personal_lineage.set_schedule`）。禁止在代码、接口、MD、测试夹具里写死任何具体日期；禁止代码自动推断"应该什么时候布置"。`due_date` 必须落在 `start_date` 起 14 天内（沿用 `personal_schedule.py:35-36` 现有校验）。
3. **不得声称已端到端联调通过。** 本任务只交付代码 + 本地测试。禁止在提交说明、注释、文档里出现「已联调通过」「已上线」「已在生产验证」「线上数字已确认」等表述。线上验证由教师侧执行。
4. **不得直接改生产数据库。** 禁止对 `/srv/studycheck/runtime/data/*.sqlite3` 执行任何 `UPDATE / INSERT / DELETE / ALTER / DROP`。新增表只能用 `CREATE TABLE IF NOT EXISTS`（receiver 启动时建），或提供**独立**的迁移脚本由教师手动执行。禁止修改已有表的列定义。
5. **改动必须先在本地 / 测试环境验证。** 下文自测命令必须全部跑过、输出留档，才允许提交。跑不过就是没做完。
6. **不得重启服务、不得部署。** 禁止 `systemctl restart/stop/start`、禁止 `ssh cloud-prod` 执行任何写操作、禁止 `rsync/scp` 到 `/srv/studycheck/`、禁止改 `current` 符号链接。
7. **不得改动客户端协议语义。** 新增字段一律可选；旧客户端（≤ 0.9.15）不传新字段时行为与现在**完全一致**。不得改 `/api/student-profile` 的既有 `action` 取值（`bind / sync / sync-windows`）。
8. **不得把两套口径合并。** `roster_progress`（V11 名单页，121 集固定）与 `personal_lineage`（逐集续学页，按映射文件）是不同口径，不得互相替代、不得互相校验、不得让一个读另一个的数据。
9. **不得静默截断。** `recognized > target` 必须抛错 + 返回 500，禁止 `recognized = min(recognized, target)` 这类写法。
10. **不得新增 Django migration 去动 `review_results.sqlite3`。** 它不是 Django 管理的库（`DATABASES` 只有 `accounts.sqlite3`）。新表/新列只能在 receiver 侧或独立脚本里建。
11. **不得修改 `answer_windows` 的现有合并语义**（取最早 `started_at`，`student_profile_store.py:105-129`）。它是作答窗口的绝对时间证据，改动等于改成绩证据。

---

# 自测命令

全部在本地跑，不连生产。Windows Git Bash 下已验证可用。

## 1. Django 侧（`02_后端/homework_web`）

```bash
cd "C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/work/v0714-independent-20261024/02_后端/homework_web"

# 配置自检（必须 0 issues）
PYTHONPATH="../../.testdeps" python manage.py check

# 本次新增的用例（必须全绿）
PYTHONPATH="../../.testdeps" python manage.py test dashboard.tests_personal_lineage -v 2

# 回归：现有进度/看板测试不能被你改坏
PYTHONPATH="../../.testdeps" python manage.py test dashboard.tests_progress dashboard.tests_today_board -v 1

# 新增命令的 CLI 形状
PYTHONPATH="../../.testdeps" python manage.py help export_personal_progress
PYTHONPATH="../../.testdeps" python manage.py help check_lineage_consistency
```

> `PYTHONPATH="../../.testdeps"` 是为了用仓库锁定的 `Django==5.2.17`（`.testdeps/` 里已就位），不要依赖本机全局 Django 版本。

## 2. receiver 侧（`02_后端/receiver`）

```bash
cd "C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/work/v0714-independent-20261024/02_后端/receiver"

# 纯 stdlib 依赖，不需要 Django
python -m unittest tests_progress_events -v
```

## 3. 只读一致性抽查（用夹具，不碰生产）

```bash
cd "C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/work/v0714-independent-20261024/02_后端/homework_web"

PYTHONPATH="../../.testdeps" python manage.py check_lineage_consistency \
    --manifest "<你的夹具>.json" --db "<你的夹具>.sqlite3"
echo "exit=$?"        # 干净夹具应为 0

PYTHONPATH="../../.testdeps" python manage.py export_personal_progress \
    --manifest "<你的夹具>.json" --db "<你的夹具>.sqlite3" \
    --student-id 26-GH-006 --format json --out "<tmp>/one.json"
echo "exit=$?"        # 应为 0
```

## 4. 代码卫生自查

```bash
cd "C:/Users/hong2/Documents/ChatGPT/学习实验平台开发/work/v0714-independent-20261024"

# 不应出现「用大写 key 拼外链」的写法
grep -rn "video/{\|video/\" + \|f\"https://www.bilibili.com/video/{" 02_后端/homework_web/dashboard/ || echo "clean"

# 不应引入对生产路径的硬编码
grep -rn "/srv/studycheck" 02_后端/homework_web/dashboard/ 02_后端/receiver/ || echo "clean"

# 不应新增 Django migration
git status --short 2>/dev/null | grep "migrations/" || echo "no new migration"
```

---

# 完成定义 DoD

## 必须全部满足（逐条可验证）

- [ ] `python manage.py check` → `System check identified no issues (0 silenced).`
- [ ] `python manage.py test dashboard.tests_personal_lineage -v 2` → `OK`，用例数 ≥ 20（本文 T2 列 7 条 + T3 列 5 条 + T4 列 6 条 + T5 列 5 条，共 23 条；允许把同类断言合并进同一用例，但不允许漏掉任何一个断言点）
- [ ] `python manage.py test dashboard.tests_progress dashboard.tests_today_board -v 1` → `OK`（**没有把旧测试改坏**；若确需改旧测试，必须在说明里写出原因）
- [ ] `cd 02_后端/receiver && python -m unittest tests_progress_events -v` → `OK`，用例数 ≥ 7
- [ ] `manage.py help export_personal_progress` 与 `help check_lineage_consistency` 均正常输出 6 个参数
- [ ] 干净夹具跑 `check_lineage_consistency` → `exit=0` 且末行 `OK: 0 errors, 0 warnings`
- [ ] 三类故意破坏（小写 BV / `remaining_count` 错 / 重复身份）分别触发 `E2` / `E1` / `E4` 且 `exit=1`
- [ ] `test_export_is_read_only` 通过（`query_only` 生效，导出不写库）
- [ ] BV 大小写回归用例通过：导出/外链含 `video/BV11X4y1j7si`、不含 `video/BV11X4Y1J7SI`（逐字母核对）
- [ ] `recognized > target` 场景返回 HTTP 500 + `error="lineage_invariant_violation"`，**不是** 200、**不是**截断
- [ ] `student_progress_events` 幂等用例通过：同事件 3 次 → 1 行；大小写变体 → 1 行；并发 2×50 → 100 行
- [ ] 旧快照不覆盖新进度：先 A 后（只含 B）→ A、B 都在，A 的 `completed` 仍为 `True`
- [ ] `git status --short` 里**没有** `dashboard/migrations/` 下的新文件
- [ ] 全仓库 `grep -rn "/srv/studycheck" 02_后端/homework_web/dashboard 02_后端/receiver` 无新增命中
- [ ] 未执行任何部署/重启/生产库写操作（自述 + 命令历史可核对）

## 交付物清单

| 交付物 | 路径 |
| --- | --- |
| 事件表 + 幂等写入 + 单调合并 | `02_后端/receiver/student_profile_store.py`（扩充） |
| 事件表初始化接线 | `02_后端/receiver/receiver_server.py:3662-3667`（加一行） |
| 幂等/合并用例 | `02_后端/receiver/tests_progress_events.py`（新建） |
| 口径不变式 + `episode_url_map` | `02_后端/homework_web/dashboard/course_lineage.py`（扩充） |
| 口径汇总 + `updated_at` + 新鲜度 | `02_后端/homework_web/dashboard/personal_lineage.py`（改） |
| 只读导出命令 | `02_后端/homework_web/dashboard/management/commands/export_personal_progress.py`（新建） |
| 一致性校验命令 | `02_后端/homework_web/dashboard/management/commands/check_lineage_consistency.py`（新建） |
| 页面「已认定」指标 + 口径文案 | `02_后端/homework_web/templates/dashboard/personal_lineage.html:41-46`（改） |
| 全部新用例 | `02_后端/homework_web/dashboard/tests_personal_lineage.py`（新建） |
| 建表/迁移脚本（若需要手工执行） | `02_后端/receiver/scripts/migrate_progress_events.py`（新建，幂等 `IF NOT EXISTS`） |

## 回报模板（提交说明必须按此写）

```markdown
## 改了什么
- <文件>:<行区间> —— <一句话>
- ...

## 跑过什么（贴真实输出，不要复述预期）
- `python manage.py check` → <粘贴末行>
- `python manage.py test dashboard.tests_personal_lineage -v 2` → <粘贴 "Ran N tests / OK">
- `python -m unittest tests_progress_events -v` → <粘贴 "Ran N tests / OK">
- `check_lineage_consistency`（干净夹具）→ <粘贴 "OK: 0 errors, 0 warnings" / exit=0>
- `check_lineage_consistency`（三处破坏）→ <粘贴 E2/E1/E4 行 / exit=1>

## 口径定义（必须与本文 §5 逐字对齐）
target / baseline / watched / filled / recognized / remaining / receipt —— 各自取值来源一句话

## 明确没做的事
- 未部署、未重启、未连生产库
- 未改客户端
- 未做端到端联调（本任务不做，交由教师侧执行）
- <其它任何打了折扣的地方，如实写>

## 已知风险 / 需要教师决策
- ...
```

## 交付后的验收由谁做

Codex **不做**线上验证。交付后由教师侧在云主机 `cloud-prod` 上按以下顺序执行（**不由 Codex 执行**）：

```
备份 → 部署到新的 releases/<ver> → 切 current → 重启 studycheck-web studycheck-receiver
→ 跑 check_lineage_consistency --manifest /srv/studycheck/runtime/data/personal_episode_lineage.json
            --db /srv/studycheck/runtime/data/review_results.sqlite3
→ 对照页面 /teacher/personal-lineage/ 的「已认定 + 仍未认定 == 原目标视频」
```

只读校验命令可以对着生产库跑（它自带 `mode=ro` + `query_only`）；**导出命令同理**。除此之外的任何写操作都不在 Codex 的授权范围内。
