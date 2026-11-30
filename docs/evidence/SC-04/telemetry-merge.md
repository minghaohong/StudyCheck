# SC-04 / T-A1A2 telemetry 合一证据（洪底座 + 廖增量）

> 分支：`release/0.13.0`；底座：洪版 `telemetry/`（`f361d83` 现状）；增量来源：
> `廖一涵_今晚汇总包_20261130.zip` 嵌套包 `04_新增文件/.../telemetry/{models,views,urls,tests}.py`
> 与 `dashboard/feedback.py`。
> 契约：`docs/contracts/client_event.md` §3/§5/§6/§9。
> **不并**廖版 `migrations/0001`；迁移由主控合并后执行 `makemigrations telemetry`。

---

## 1. 改动文件清单

| 文件 | 性质 | 说明 |
|---|---|---|
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/telemetry/models.py` | 改 | `ClientEvent` 增 `correlation_id`；新增 `FeedbackStatus`、`FEEDBACK_CATEGORIES`、`CATEGORY_CHOICES`、`FeedbackTicket`、`FeedbackStatusLog` |
| `.../telemetry/views.py` | 改 | `_parse_event` 接收并校验 `correlation_id`；`post_events` 落库 `correlation_id`；新增 `post_feedback`、`my_feedback`；保持 `{accepted,deduped,received}` |
| `.../telemetry/feedback_views.py` | 新增 | 教师后台列表 + 状态流转逻辑（含 `transition_status` 可直测全链）；**不挂路由**，不碰 `dashboard/urls.py` |
| `.../telemetry/urls.py` | 改 | 只新增两条：`/api/feedback/`、`/api/feedback/mine/` |
| `.../telemetry/admin.py` | 改 | 注册 `FeedbackTicket`、`FeedbackStatusLog` |
| `.../telemetry/tests_merge.py` | 新增 | 11 例（≥8），含自举逻辑，兼容 `pytest` 与 `manage.py test` |
| `docs/evidence/SC-04/telemetry-merge.md` | 新增 | 本证据 |

红级文件零改动：`homework_web/urls.py`、`dashboard/urls.py`、`settings.py`、`web_desktop_app.py`、`index.html`、`migrations/**`、`.git/**`、`.gitleaksignore`。

---

## 2. 两套字段并集表（契约 §2 / §5 / §6 对照）

### 2.1 `ClientEvent`

| 字段 | 洪版（底座） | 廖版 | 合并裁决 | 落地 |
|---|---|---|---|---|
| `event_type` | CharField(16), choices | CharField(16), choices | 一致，保留 | 洪 |
| `student_id` | CharField(64), blank, default="" | CharField(64), **必填** | **可空**（契约 §6-1） | 洪 |
| `machine_id` | CharField(128), blank, db_index | CharField(64) | 取 128（契约 §6-7） | 洪 |
| `assignment_id` | CharField(128), blank | CharField(64) | 取 128（契约 §6-6） | 洪 |
| `app_version` | CharField(32), blank | CharField(32), blank | 一致 | 洪 |
| `payload` | JSONField(default=dict) | JSONField(default=dict) | 一致 | 洪 |
| `dedup_key` | CharField(128), unique, null/blank | CharField(128), unique, **必填** | 可缺省（契约 §6-2） | 洪 |
| `fingerprint` | CharField(40), db_index, 服务端 sha1 | 无 | 保留；**不得当幂等键**（契约 §6-4） | 洪 |
| `client_event_at` | DateTimeField(null) | 无 | 保留（契约 §6-5） | 洪 |
| `created_at` | auto_now_add, db_index | auto_now_add | 保留 | 洪 |
| `correlation_id` | 无 | CharField(64), blank, default="", db_index | **并集保留**（契约 §6-3、§10-1） | **廖并入**：`CharField(64), blank=True, default="", db_index=True` |

### 2.2 `FeedbackTicket` / `FeedbackStatusLog`（廖版独有，整体并入)

| 字段 | 廖版 | 合并裁决 | 落地 |
|---|---|---|---|
| `student_id` | CharField(64), db_index, **必填** | **可空**（任务卡裁决 + 契约 §5「允许空串」） | `blank=True, default=""` |
| `category` | 8 类封闭枚举；代码静默 fallback 到 `other` | **非法返回 400，不 fallback**（契约优先） | 8 类 closed enum + 视图 400 |
| `content` | TextField, blank | 保留 | 同 |
| `context` | JSONField(default=dict) | 保留（姓名/学校/作答正文禁入，定位信息写这里） | 同 |
| `correlation_id` | CharField(64), blank, db_index | 保留 | 同 |
| `status` | `pending→accepted→fixed→replied→closed`，`closed` 终态 | **原样保留**（旁支不改） | `FeedbackStatus` TextChoices |
| `created_at` / `updated_at` | auto_now_add / auto_now | 保留 | 同 |
| `FeedbackStatusLog` | ticket FK + from/to + operator + changed_at | 保留 | 同 |

8 类 category 定稿：`video_playback` / `download` / `ai_check` / `submission` / `login_sync` / `ui_display` / `performance` / `other`。

### 2.3 接口与错误（廖版未采纳项）

| 项 | 廖版 | 裁决（落地） |
|---|---|---|
| 响应体 | `{"ok":true,"accepted","duplicates","rejected"}` | **洪版扁平** `{"accepted","deduped","received"}`；错误 `{"error":code}` |
| 批量上限 | 50 | 50（契约 §6-12） |
| 整批原子 | 逐条 `rejected`、部分入库 | **任一条非法整批 400**（契约 §6 最易错条） |
| 限流 | 进程内 500/h，仅 `student_id` | **洪版 DB 级 30/h**，三级键 `machine:>student:>ip:`（契约 §6-9/10） |
| 认证 | 无令牌要求 | 无令牌 401 / 未配置 503（契约 §7） |
| 反馈端点认证 | 无 | 未登录可提交，不强制令牌（契约 §7 未列 401） |

---

## 3. 已拍板裁决记录

1. 8 类 category 封闭枚举，`v1` 不新增；非法值（含缺失）一律 `400 {"error":"invalid_category"}`，**不静默 fallback 到 `other`**。
2. 状态 `pending→accepted→fixed→replied→closed` 只许前进，`closed` 为终态；旁支（任意态→closed）保留廖版口径。
3. `student_id` **可空**：崩溃/未登录场景允许空串；字段名保持 `student_id`，**不在 telemetry 新增姓名/学校字段**；定位信息由客户端写进 `context`/`payload`，禁敏感字段与作答正文。
4. `fingerprint` **不得当幂等键**：同一异常 10 次 → 10 条 `ClientEvent`、1 条 `EventFingerprint`、`count=10`。
5. 批量 50 条原子校验：第 51 条 → `400 batch_too_large`，整批不写库。
6. 响应体保持 `{accepted,deduped,received}`（事件端点）。
7. `insights` 仍归洪的 `dashboard/on_time_readonly.py`；冯的 `on_time_dashboard.py` **不并入**。
8. 教师后台路由 **不塞进** `dashboard/urls.py`；逻辑落在 `telemetry/feedback_views.py`，路由由主控按第 5 节 REQ 补。

---

## 4. 机器判据原始输出

### V1 `grep -c "correlation_id" telemetry/{models,views}.py`
```
models.py: 3
views.py:  5
```
判据：各 ≥1 → **PASS**。

### V2 `grep -c "class FeedbackTicket\|class FeedbackStatusLog" telemetry/models.py`
```
2
```
判据：=2 → **PASS**。

### V3 `python -m pytest telemetry/tests_merge.py -q`
```
...........                                                              [100%]
11 passed in 3.38s
```
判据：全过 → **PASS**（无需 pytest-django：测试文件自举并建立内存库）。

### V4 `post_events` 10 次同异常
见 5.1 用例 1：`EventFingerprint.objects.first().count == 10` 且 `ClientEvent.objects.count() == 10` → **PASS**。

### V5 非法 category
见 5.2 用例 3：状态码 `400`，`FeedbackTicket.count == 0` → **PASS**。

### V6 `git diff --name-only` / `git status --short`
```
 M .../telemetry/admin.py
 M .../telemetry/models.py
 M .../telemetry/urls.py
 M .../telemetry/views.py
?? .../telemetry/feedback_views.py
?? .../telemetry/tests_merge.py
?? .../skills/            <- 非本卡（E2E3E4 agent 并行产出），本卡未触碰
```
红级文件（urls.py / dashboard/urls.py / settings.py / migrations/** / .git/** / .gitleaksignore）零改动 → **PASS**。

---

## 5. 逐项测试原始输出（pytest `-v`）

```
platform win32 -- Python 3.14.10, pytest-9.2.0, pluggy-1.7.0
rootdir: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web
plugins: anyio-4.15.1
collected 11 items

telemetry/tests_merge.py::EventsMergeTests::test_01_same_anomaly_10_times_one_fingerprint_count_10 PASSED [  9%]
telemetry/tests_merge.py::EventsMergeTests::test_02_same_dedup_key_replay_deduped_1 PASSED [ 18%]
telemetry/tests_merge.py::EventsMergeTests::test_06_batch_51_returns_400_atomic PASSED [ 27%]
telemetry/tests_merge.py::EventsMergeTests::test_07_no_token_401_unconfigured_503 PASSED [ 36%]
telemetry/tests_merge.py::EventsMergeTests::test_09_correlation_id_parsed_into_event PASSED [ 45%]
telemetry/tests_merge.py::FeedbackMergeTests::test_03_invalid_category_returns_400_no_fallback PASSED [ 54%]
telemetry/tests_merge.py::FeedbackMergeTests::test_04_ticket_queryable_by_correlation_id PASSED [ 63%]
telemetry/tests_merge.py::FeedbackMergeTests::test_05_empty_student_id_can_submit_feedback PASSED [ 72%]
telemetry/tests_merge.py::FeedbackMergeTests::test_08_feedback_status_full_transition_chain PASSED [ 81%]
telemetry/tests_merge.py::FeedbackMergeTests::test_08b_side_branch_pending_to_closed_allowed PASSED [ 90%]
telemetry/tests_merge.py::FeedbackMergeTests::test_09_my_feedback_filters_by_student_id PASSED [100%]

============================= 11 passed in 4.14s ==============================
```

8 个必测项映射：

| # | 任务卡要求 | 用例 | 结果 |
|---|---|---|---|
| 1 | 同异常 10 次 → 1 指纹 count=10 | `test_01_...` | PASSED |
| 2 | 同 `dedup_key` 重发 → deduped=1 | `test_02_...` | PASSED |
| 3 | 非法 category → 400 | `test_03_...` | PASSED |
| 4 | 工单按 `correlation_id` 可查 | `test_04_...` | PASSED |
| 5 | `student_id` 空可报 | `test_05_...` | PASSED |
| 6 | 批量 51 → 400 | `test_06_...` | PASSED |
| 7 | 无令牌 → 401/503 | `test_07_...` | PASSED |
| 8 | 反馈状态流转全链 | `test_08_...` + `test_08b_...` | PASSED |

补充：`test_09_correlation_id_parsed_into_event`（事件落库 correlation_id）、
`test_09_my_feedback_filters_by_student_id`（我的反馈过滤）亦 PASSED。

全量回归（`manage.py test telemetry`，模型直建表）：
```
Ran 29 tests in 1.011s
OK
```

---

## 6. REQ（需主控执行，本卡不改红级文件）

### REQ-dashboard_urls-teacher-feedback：教师后台路由

任务卡禁止改 `dashboard/urls.py`，但廖版 M1a 教师列表/流转原挂在 `dashboard/feedback.py`，
需要 web 入口才能被教师使用。逻辑已落在 `telemetry/feedback_views.py`，
请主控在 `homework_web/urls.py` 或 `dashboard/urls.py` 补两条路由（择一）：

```python
# 建议放 homework_web/urls.py（telemetry.urls 已根路径 include，也可直接加在 telemetry/urls.py）
from telemetry import feedback_views
path("teacher/feedback/", feedback_views.feedback_list, name="feedback-list"),
path("teacher/feedback/<int:ticket_id>/transition/", feedback_views.feedback_transition,
     name="feedback-transition"),
```

- `feedback_list` / `feedback_transition` 均带 `@login_required`，流转额外 `@require_POST`；
- 列表支持 `?correlation_id=&status=&student_id=` 过滤；
- 若主控决定不挂教师后台，则本卡交付的 `transition_status()` 仍是完整可用的状态机，
  可由任意后台视图复用；学生端两条路由（`/api/feedback/`、`/api/feedback/mine/`）不依赖此 REQ。

### REQ-makemigrations-telemetry

```bash
python manage.py makemigrations telemetry
python manage.py test telemetry dashboard -v 1
```
本卡未生成迁移（禁改 `migrations/**`）。未执行前，用真实迁移的 `manage.py test` 会因缺表失败
（`no such table: telemetry_feedbackticket` / `no such column: correlation_id`），属预期状态；
测试文件自举路径与模型直建表路径均已验证 11/11、29/29 通过。

---

## 7. 红灯与未达成项

- **无未达成红灯**（V1–V6 全 PASS，11/11 + 29/29 全绿）。
- 唯一待主控动作：生成 `telemetry` 迁移并补教师后台路由（第 6 节 REQ）；本卡受红线约束不能自行完成。
