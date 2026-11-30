# H2 待修复视频清单 · 接口契约 v1

> **契约版本**：`contract_version: "studycheck.video_repair_queue.v1"`
> **状态**：**已由负责人拍板定稿，2026-11-30**。本文档为唯一有效版本，此前口头约定、各侧自拟字段表、`draft_H2清单契约_v1.md` 一律失效。
> **生效范围**：H2 → K3 的**单向输入**（"哪里坏了"的清单）。不含修复结果与下发状态回写；回写是反方向、由 K6 独占（见 §6）。
> **生产方**：黄恩琪 H2（聚合产出）　**消费方**：黄君御 K3（`md_repair.py`）、K6（精确下发）
> **事实基准**：`mds_1130/02_相关源码/md_studio/md_repair.py`（2026-11-30 版本，逐键核对）
> **配套**：K3 侧待改代码见 §11；与现有实现的差异见附录 A；与 H2 官方 11 字段原文（`H2_归纳维度与清单格式定义.md` 第 4.2 节，2026-11-23 定稿）的逐字段对账与四条裁决见**附录 B**。
> **修订 2026-12-01**：§3.1 #12 / §3.6 / §8.4 / §11 #1 —— `old_url` 由「逐字节一致」改为「规范化后等值」，`non_video_direct_link` 豁免（见 `contracts/OPEN-ISSUES.md` OI-01）。投产前修正，§10.4 允许原地改，不升 v2。

---

## 1. 契约版本与适用范围

### 1.1 版本标识

```json
{ "schema": "studycheck.video_repair_queue.v1",
  "contract_version": "studycheck.video_repair_queue.v1" }
```

- `schema` 是 **K3 唯一校验的版本键**（`md_repair.py:135` 严格等值比较），必须逐字符一致。
- `contract_version` 是同值的文档/审计键，供人工与日志溯源。两者不一致时**以 `schema` 为准**，并计为生产方缺陷。
- v1 期间**禁止**修改 `schema` 字符串。任何破坏性改动 = 升 v2（见 §10）。

### 1.2 方向性

- 本契约描述 H2 交给 K3 的输入：**一份失败清单，不是修复结果**。
- K3 读完清单后产出的是**本地候选**（`processing_result = candidate_staged_locally`），不代表已修复、不代表已下发。K3 输出固定携带：

```json
{ "h2_status_writeback": { "performed": false, "status": "pending",
  "reason": "K3 候选或本地 MD 草稿不代表已下发；须由 K6 下发并验证后回写" } }
```

- 对外汇报口径只认 `published`（§6.1），`staged` 一律不得说成"已修复"。

### 1.3 不适用范围

- **软件问题不进入本队列**（缺插件、播放器报错、页面白屏等）。软件问题走独立 schema `studycheck.software_repair_queue.v1`，与视频队列**物理分开**：独立文件、独立字段、独立投递通道。
- 题面/评分/解析类问题不进入本队列（属 MD 内容层，与视频定位无关）。

### 1.4 术语

| 术语 | 含义 |
|---|---|
| 三元定位 | `(assignment_id, bvid, p)`，全清单唯一的条目身份 |
| 条目 / item | `items[]` 中的一个元素，对应"一集视频坏了" |
| 主因 | `reason_code`，唯一 |
| 附加原因 | `reason_codes_extra`，数组，可空 |
| 候选 | K3 找到的同名同长唯一分集，尚未下发 |
| 下发 | K6 把候选写进学生可见数据并验证的过程 |

---

## 2. 顶层结构

### 2.1 字段

| 字段 | 类型 | 必填 | 取值 / 约束 | 说明 |
|---|---|---|---|---|
| `schema` | string | 是 | 固定 `studycheck.video_repair_queue.v1` | K3 严格等值校验，不符整份拒收 |
| `contract_version` | string | 是 | 与 `schema` 同值 | 审计用 |
| `queue_kind` | string | 是 | **仅 `video`** | 非 `video` → K3 **必须整份拒收**（见 2.2） |
| `course` | string | 是 | 中文课程全称，非空 | 人工核查与台账对账用；K3 原样回显，不参与匹配 |
| `generated_at` | string | 是 | ISO 8601，**固定 `+08:00` 偏移，禁止 `Z` 结尾**（裁决 4） | 生产时刻 |
| `source` | object | 是 | 见 2.3 | 生产溯源，K6 回写定位依据 |
| `items` | array | 是 | 元素为对象；可为 `[]`；**≤ 500 条/批** | 条目数组 |
| `batch_of` | object | 否 | `{"batch_index":1,"batch_total":2}` | 分批投递标记，K3 忽略 |

### 2.2 `queue_kind` 是硬校验项，用于拦截误投

- 取值域**只有一个值**：`video`。
- 非 `video`（含缺失、拼错、`software`）→ K3 **必须整份拒收**，并返回**明确错误**指明是 `queue_kind` 不符。
- **禁止**以间接报错方式失败。把软件队列误投进来时，若报出的是 `bvid 解析失败` 或 `清单条目 p 必须是整数`，属实现缺陷：排障者会去查 H2 的 bvid 解析逻辑，而真实原因是投错了表。错误信息必须直接说"queue_kind 不是 video"。
- 该要求当前**未实现**（`md_repair.py:135` 只校验 `schema` 与 `items`），已列入 §11 第 3 条，P0。

### 2.3 `source` 结构

```json
{ "source": { "producer": "H2", "pipeline_version": "h2-agg-0.9.3",
  "h2_table": "h2_video_repair_queue", "batch_id": "20261130-nightly-01" } }
```

| 键 | 必填 | 说明 |
|---|---|---|
| `producer` | 是 | 固定 `H2` |
| `pipeline_version` | 是 | H2 聚合流水线版本，排障必需 |
| `h2_table` | 是 | 真实表名，K6 回写据此定位（§6.3） |
| `batch_id` | 是 | 批次唯一标识，重复投递时用于幂等 |

### 2.4 完整示例（3 条，可直接作为 K3 契约测试输入）

```json
{
  "schema": "studycheck.video_repair_queue.v1",
  "contract_version": "studycheck.video_repair_queue.v1",
  "queue_kind": "video",
  "course": "计算机网络",
  "generated_at": "2026-11-30T22:30:00+08:00",
  "source": {
    "producer": "H2",
    "pipeline_version": "h2-agg-0.9.3",
    "h2_table": "h2_video_repair_queue",
    "batch_id": "20261130-nightly-01"
  },
  "batch_of": { "batch_index": 1, "batch_total": 2 },
  "items": [
    {
      "assignment_id": "CS-NET-2026-A",
      "group_id": "VID-CS-NET-2026-A-BV1xx411c7mD-p5",
      "course": "计算机网络",
      "bvid": "BV1xx411c7mD",
      "p": 5,
      "reason_code": "invalid_video_link",
      "reason_codes_extra": [],
      "uploader": "王道计算机考研",
      "affected_students": 37,
      "first_seen": "2026-11-24T09:12:00+08:00",
      "last_seen": "2026-11-30T20:41:00+08:00",
      "sample_event_ids": ["evt_9f21", "evt_9f22", "evt_a013"],
      "old_url": "https://www.bilibili.com/video/BV1xx411c7mD/?p=5",
      "duration_seconds": 1874,
      "other_bvids": [],
      "confidence": "high"
    },
    {
      "assignment_id": "CS-NET-2026-A",
      "group_id": "VID-CS-NET-2026-A-BV1yy411c7mE-p9",
      "course": "计算机网络",
      "bvid": "BV1yy411c7mE",
      "p": 9,
      "reason_code": "video_unavailable",
      "reason_codes_extra": [],
      "uploader": "王道计算机考研",
      "affected_students": 12,
      "first_seen": "2026-11-27T14:03:00+08:00",
      "last_seen": "2026-11-30T21:07:00+08:00",
      "sample_event_ids": ["evt_b7d0", "evt_b7d1"],
      "old_url": "https://www.bilibili.com/video/BV1yy411c7mE/?p=9",
      "duration_seconds": 2405,
      "confidence": "high"
    },
    {
      "assignment_id": "CS-NET-2026-A",
      "group_id": "VID-CS-NET-2026-A-BV1zz411c7mF-p2",
      "course": "计算机网络",
      "bvid": "BV1zz411c7mF",
      "p": 2,
      "reason_code": "non_video_direct_link",
      "reason_codes_extra": [],
      "uploader": "",
      "affected_students": 3,
      "first_seen": "2026-11-29T08:55:00+08:00",
      "last_seen": "2026-11-30T19:20:00+08:00",
      "sample_event_ids": ["evt_c118"],
      "old_url": "https://space.bilibili.com/123456789/channel/collectiondetail?sid=998877",
      "duration_seconds": 0,
      "confidence": "high"
    }
  ]
}
```

三条分别覆盖：可修复（同 BV 内唯一匹配）、需人工（视频已删、无候选）、需人工（链接指向合集页而非视频）。
第 3 条 `duration_seconds` 为 `0` 是合法值（原链接不是视频，取不到时长）；`uploader` 为空串是合法值（非视频页取不到 UP 主），但**键不得省略**。

---

## 3. `items[]` 字段表

共 **15 个字段：必填 14 + 可选 1**（必填键一个都不得省略，无论值是否为空）。另有 1 个可选注解字段 `confidence` 不参与这 15 个的核算。

> **口径推导**：H2 官方 11 字段（`H2_归纳维度与清单格式定义.md` 第 4.2 节）− 删除 `status`（裁决 1，见附录 B）= 10，+ 新增 5（`old_url` / `duration_seconds` / `uploader` / `reason_codes_extra` / `other_bvids`）= **15**。其中 `other_bvids` 可选，其余 14 个必填。每个新增字段"她的版本为什么会坏"见 附录 B §B.3。

### 3.1 必填字段（14 个，键一个都不得省略）

| # | 字段 | 类型 | 必填 | 取值 / 约束 | 缺失或非法后果 |
|---|---|---|---|---|---|
| 1 | `assignment_id` | string | 是 | 非空，与当前工程 `assignment_id` 完全一致 | 缺失 → K3 抛错（`md_repair.py:158-161`）；不一致 → 整份拒收 |
| 2 | `group_id` | string | 是 | 规则 **`VID-{assignment_id}-{bvid}-p{p}`**，**不得含 `reason_code`**（裁决 2）；同一问题组多次导出，ID 恒定不变 | K3 不校验，仅透传；规则写错 → 同一集在不同批次被当成两个问题组，下游按组聚合时翻倍；含 reason_code → 主因变动即 ID 变动，历史无法对齐 |
| 3 | `course` | string | 是 | 中文课程全称，须与顶层 `course` 一致 | 仅透传；不一致 → 台账对账错位 |
| 4 | `bvid` | string | 是 | `BV` + 10 位，须能通过 `extract_bvid` | 非法 → K3 抛 `ValueError`，**整份拒收** |
| 5 | `p` | integer | 是 | ≥ 1 的整数；**`true`/`false` 视为非法**（`md_repair.py:162`） | 非 int → 抛错；`< 1` → 抛错；布尔 → 抛错（Python 中 `bool` 是 `int` 子类，须显式排除） |
| 6 | `reason_code` | string enum | 是 | 三值之一，见 §4；**单值，主因** | 不在白名单 → 抛错（`md_repair.py:154-156`），**整份拒收** |
| 7 | `affected_students` | integer | 是 | **≥ 0**（取 H2 口径：`0` 表示仅自动巡检触发、无真实学生受影响） | 仅透传；缺失 → 无法排优先级；为 0 的条目应排在批次末尾 |
| 8 | `first_seen` | string | 是 | ISO 8601，**固定 `+08:00`，禁止 `Z` 结尾**（裁决 4） | 仅透传；缺失 → 无法判断恶化速度；用 `Z` → 与 `+08:00` 混排后时间轴错位 8 小时 |
| 9 | `last_seen` | string | 是 | ISO 8601，**固定 `+08:00`，禁止 `Z`**；且 ≥ `first_seen` | 仅透传；缺失或早于 `first_seen` → 数据自身矛盾，无法判断是否仍在恶化 |
| 10 | `sample_event_ids` | array&lt;string&gt; | 是 | 1–20 个，元素为 H2 的 **`dedup_key`**（按 H2 口径，非自增主键） | 仅透传；缺失 → 无法抽原始证据复核 |
| 11 | `uploader` | string | 是 | UP 主昵称；**允许空字符串，但键不得省略** | 空串 → K3 必须显式记录 `uploader_missing: true` 并降级（放弃同 UP 主候选源），**不得静默跳过**（见 3.5） |
| 12 | `old_url` | string | 是（`non_video_direct_link` 下允许空串） | 完整分 P URL；**规范化后须与工程内该集 `episode.url` 等值**（规范化口径与测试向量表见 §3.6.2 / §3.6.3）。**当 `reason_code = non_video_direct_link` 时，`old_url` 允许空串 `""`**，此时豁免等值校验，只校验"是字符串且长度 ≤ 2048"——理由：该原因码的定义就是"链接压根不是视频"，没有分P形态可对；强行合成必然与工程值不符，会导致这一类问题 100% 被自己拒收 | 不等 → K3 必须拒绝该条、落 `manual_required`、内部原因记 `url_mismatch`，**严禁按工程值静默修正**（见 3.6） |
| 13 | `duration_seconds` | integer | 是 | ≥ 0；`0` 表示原链接非视频、无法取得时长 | K3 当前不读（用工程内 `duration`，`md_repair.py:92`）；K6 用它做同名同长二次确认。缺失 → K6 唯一候选判据失效 |
| 14 | `reason_codes_extra` | array&lt;string&gt; | 是 | 元素取自同一三值白名单；**必填，可为 `[]`，不得为 `null`，不得省略该键** | K3 不读（不报错），但违反契约；更实际的后果是：同集多原因码无处安放时只能拆条，而拆条会触发 §3.7 的重复拒收 |

### 3.2 可选字段（1 个）+ 可选注解字段（1 个，不计数）

| 字段 | 类型 | 缺省 | 说明 |
|---|---|---|---|
| `other_bvids` | array&lt;string&gt; | `[]` | **本契约唯一的可选业务字段。** 本课程跨 BV 聚合的备选源 BV。K3 实际读取（`md_repair.py:69-72`）并入候选源池。非数组 → 抛错。**不提供就等于放弃跨 BV 兜底能力**（见 §11 #4） |
| `confidence` | string enum | `high` | **可选注解，不计入 15 个字段的核算**。`high` / `medium` / `low`，仅人工分诊用，K3 不读（见 §7）。H2 官方 11 字段中无此项，生产方可完全不填 |

### 3.3 废弃字段：`first_seen_at`

- **`first_seen_at` 已废弃，v1 起禁止出现在任何条目中。** 正式字段是 `first_seen`。
- K3 不读 `first_seen_at`，输出 `first_seen_at` 不会报错，只会让首见时间**静默丢失**——这是最坏的失败形态（不报错、查不到）。生产方自检清单（§8.4）已把它列为必查项。

### 3.4 禁止出现的字段

- **回写侧字段**：`status`、`processing_result`、`new_url`、`source`、`reason`、`question_sha256_before/after`。这些是 K3/K6 的输出，出现在输入里会被 K3 原样塞进 `evidence.h2_item`，污染审计链，让"这是 H2 说的"和"这是 K3 算的"混为一谈。
- **`status` 单独说明（裁决 1）**：H2 官方 11 字段把 `status` 列为条目必填（中文三值 `待修复`/`已修复`/`需人工`），本契约**从条目中删除该字段**。理由有两条：① 她自述"导出时恒置 `待修复`"，一个字段在输入里永远只有一个值，属冗余而非信息；② 她自述"`已修复` 由 K3/K6 回写"——而 **K3 绝不能写"已修复"**，那会让"候选已暂存"和"已下发生效"混为一谈，违反 K3/K6 职责边界。状态一律由服务端表维护（§6.1），条目里出现 `status` 即视为违规。详细对账见 附录 B §B.4。
- **字段名变体**：`reason`、`reasonCode`、`video_id`、`bv_id`、`part`（正确是 `p`）、`episode_url`。K3 按名取值，写错即静默丢失。
- **测试专用原因码** `synthetic_wrong_part`：禁止进入正式队列（见 §11 第 6 条）。

### 3.5 `uploader` 的运行时要求：必填、容错、但禁止静默

契约层：`uploader` 必填（string），**允许空串，不允许省略该键**。

运行时：K3 读到空串时**必须**在该条的 `evidence` 中显式写入 `"uploader_missing": true`，并降级为"放弃同 UP 主候选源"（`md_repair.py:100-101` 已有跳过逻辑）。

**不得静默跳过。** 静默跳过的后果是：候选命中率无声下降、`manual_required` 比例上升，而排障时没有任何字段能证明"是因为没 UP 主才找不到"，只能靠翻 H2 原始数据反推。一个布尔字段就能把这个黑洞堵上。

### 3.6 `old_url` 一致性：契约级硬约束

`old_url` 必须与工程内该集的 `episode.url` **规范化后等值**，不要求逐字节相同。

#### 3.6.1 数据来源：H2 只能合成，不得反查工程文件

H2 的输入是 `ClientEvent`，其中只有 `(bvid, p)`，**没有 URL 字符串**。因此 H2 **必须**由 `(bvid, p)` 合成：

```
https://www.bilibili.com/video/{bvid}/?p={p}
```

**禁止 H2 反查工程 `source_markdown` 取原文。** 理由不是"越界"，而是**反查会让断言退化成恒真式**：H2 抄到的是当前工程值，`old_url` 恒等于 `episode.url`，`!=` 永不成立；而本节要抓的场景恰恰是"H2 基于旧快照、工程在此期间被改过"——反查让这个场景**永远不可检测**。投入一条 P0 断言却拦不住任何东西，比不做更坏，因为团队会以为已有保护。

唯一例外：`reason_code = non_video_direct_link` 时 `old_url` 允许空串 `""`（见 §3.1 #12），因为该场景没有分P形态可对。

#### 3.6.2 `normalize_video_url()` 口径（契约写死，两侧各自实现）

K3 在 `md_studio`（独立工具、独立仓）、K6 在 `02_后端`，**跨仓共享模块做不到**。因此不在代码层共享，改为**契约写死规则 + §3.6.3 测试向量表**：两侧各自实现，都跑同一张表，表一致即行为一致。这比"共享模块"在所有分布式场景下都可靠。

规则按序执行（顺序影响结果）：

1. 去首尾空白；`strip()` 后为空 → 视为空串（仅 `non_video_direct_link` 合法）。
2. scheme 一律归一为 `https`（`http` 与无 scheme 的 `//host/...` 均补 `https:`）。
3. host 归一：**仅** `bilibili.com` / `m.bilibili.com` / `www.bilibili.com` 三者互为等价，统一写成 `www.bilibili.com`。
   **不在上述三者之列的主机名原样保留**（如 `space.bilibili.com` 合集页——它是 `bilibili.com` 子域，但不属上述三者，不得被改成 `www.`）。
4. 路径归一为 `/video/{BV}/`：补尾斜杠；`BV` 段**大小写保持原样**（不 `upper()`，避免掩盖上游大小写错误）。
5. 查询串**只保留 `p`**，其余参数（`t` / `vd_source` / `spm_id_from` / `from` 等）全部丢弃。
6. `p` 去前导零（`05` → `5`），缺省视作 `1`；`p` 非数字 → 原样保留并视为不等（不猜测）。
7. 丢弃 fragment（`#...`）。
8. 不含 `/video/` 路径的 URL（合集页、专栏、动态、频道页）**只做 scheme/host 归一**，其余原样保留。

**不得用 `stable_video_key` 代替本节口径**：那是含工程状态的计算，回答的是"这条记录属于哪个视频"，与"两个 URL 是否指向同一分 P"不是同一个问题；混用会让断言的失败原因失去可读性。

#### 3.6.3 测试向量表（8 例，K3 与 K6 必须逐例通过）

| # | 输入 | 期望输出 | 考什么 |
|---|---|---|---|
| 1 | `https://www.bilibili.com/video/BV1xx411c7mD/?p=5` | `https://www.bilibili.com/video/BV1xx411c7mD/?p=5` | 标准形态，恒等 |
| 2 | `https://www.bilibili.com/video/BV1xx411c7mD?p=5` | `https://www.bilibili.com/video/BV1xx411c7mD/?p=5` | 尾斜杠缺失 |
| 3 | `https://www.bilibili.com/video/BV1xx411c7mD/?p=05` | `https://www.bilibili.com/video/BV1xx411c7mD/?p=5` | 前导零 |
| 4 | `http://www.bilibili.com/video/BV1xx411c7mD/?p=5` | `https://www.bilibili.com/video/BV1xx411c7mD/?p=5` | `http` |
| 5 | `https://m.bilibili.com/video/BV1xx411c7mD/?p=5` | `https://www.bilibili.com/video/BV1xx411c7mD/?p=5` | 移动域 |
| 6 | `https://www.bilibili.com/video/BV1xx411c7mD/?p=5&t=0` | `https://www.bilibili.com/video/BV1xx411c7mD/?p=5` | 丢弃非定位参数 |
| 7 | `https://www.bilibili.com/video/BV1xx411c7mD/?vd_source=abc&p=5` | `https://www.bilibili.com/video/BV1xx411c7mD/?p=5` | 参数顺序无关 + 丢弃 |
| 8 | `https://space.bilibili.com/123456789/channel/collectiondetail?sid=998877` | `https://space.bilibili.com/123456789/channel/collectiondetail?sid=998877` | 非视频页：只归一 scheme/host，内容原样 |

另需两条**判不等**用例（不进表，实现须自测）：`BV1xx411c7mD` vs `BV1yy411c7mE`（bvid 不同）、`?p=5` vs `?p=6`（p 不同）——这两条是断言真正要拦的错配，必须保持不等。

#### 3.6.4 不一致时的处理

不一致时（典型成因：H2 基于旧快照，工程在此期间被人改过）：

1. K3 **必须拒绝该条**，落 `manual_required`；
2. 内部原因记 `url_mismatch`，并在对照表中写明"清单 URL 与工程 URL 不一致，需人工确认以哪个为准"，**同时附两侧规范化后的值**，便于人工一眼比出差异；
3. **绝不允许按工程值静默修正**。

为什么必须是硬约束：K3 当前用工程内 `episode["url"]` 反推定位（`md_repair.py:93`），完全不读清单的 `old_url`。一旦两者错位，K3 会把 A 集的候选写进 B 集，而 `stable_video_key` 比对的也是工程内 URL，所有校验都会通过——**这是全契约唯一"错修且无人发现"的路径**。宁可多一条人工，不许错修一集。规范化只抹写法差异，**不抹 `bvid`、不抹 `p`**，因此错配依然会被拦住。

当前未实现，已列入 §11 第 1 条，P0。

### 3.7 会触发整份拒收的三条

K3 的失败语义是**整份拒收**（`raise ValueError`），不做逐条跳过：

1. `schema` ≠ `studycheck.video_repair_queue.v1`（`md_repair.py:135`）；
2. `items` 中 `(assignment_id, bvid, p)` 重复（`md_repair.py:170-173`）；
3. 条目不是对象（`清单条目必须是对象`）。

因此生产方必须在投递前按 §8.4 自检，不能指望消费方逐条容错。

### 3.8 时间与时区（裁决 4）

- 三个时间字段（`generated_at`、`first_seen`、`last_seen`）一律 **ISO 8601 + 固定 `+08:00` 偏移**，格式 `YYYY-MM-DDTHH:MM:SS+08:00`。
- **禁止 `Z` 结尾**（UTC 标记）。`2026-11-30T14:30:00Z` 与 `2026-11-30T22:30:00+08:00` 是同一时刻，但两者混排后人工比对会错位 8 小时，且 `first_seen`/`last_seen` 的先后关系可能被读反。
- 消费方义务：解析时必须接受 `+08:00`；**遇到 `Z` 结尾须报错，不得静默按 UTC 换算**——静默换算的后果是时区差被掩盖，直到有人发现"首次出现时间比实际早 8 小时"才回溯。
- 实施现状：**K3 当前完全不解析 `first_seen`/`last_seen`（仅透传）**，故本条在 K3 侧无代码改动；它约束的是 H2 的写入格式与 K6 的校验逻辑。若将来 K3 引入时间戳解析（如按 `last_seen` 排序），须同步实现"拒绝 `Z`"。

---

## 4. 原因码

只有三个正式值（`H2_REASON_CODES`，`md_repair.py:21`）：

```python
frozenset({"invalid_video_link", "video_unavailable", "non_video_direct_link"})
```

| 原因码 | 语义 | 判定要点 | K3 处理路径 |
|---|---|---|---|
| `invalid_video_link` | 链接**是**有效视频链接，但指向**错误的集/错误的内容** | URL 能解析出 bvid 与 p，页面能打开，但标题/时长与本集应有的内容不符 | 同 BV → 课程源 BV → 同 UP 主，唯一同名同长才出候选 |
| `video_unavailable` | 链接指向的分 P **已不可用** | 被删、设为私密、稿件打回、分 P 被移除（404 / 审核中 / -404） | 目标集本身失效，只能靠标题+时长在别处找回；大概率 `manual_required` |
| `non_video_direct_link` | 链接**压根不是视频** | 合集页、频道页、专栏、动态、直播回放列表、纯文本页 | 无法从原链接提取有效定位，只能凭标题+工程内时长全局搜；`duration_seconds` 常为 `0` |

### 4.1 `invalid_video_link` 与 `non_video_direct_link` 的分界

一句话：**"指错了" vs "不是视频"。**

- `invalid_video_link`：能播，但播的不是这一集。链接形态合法（`/video/BV.../?p=N`），只是 N 错了，或 BV 是隔壁课的。
  - 真实例：第 5 集配了 `BV1xx411c7mD/?p=7`，打开是该 UP 的第 7 讲"传输层概述"，而非第 5 讲"TCP 三次握手"。
- `non_video_direct_link`：打开后根本没有播放器。链接形态就不合法（不在 `/video/` 路径下）。
  - 真实例：第 2 集配了 `https://space.bilibili.com/123456789/channel/collectiondetail?sid=998877`（UP 主合集页），学生点进去看到一串视频列表，不知道看哪个。

可操作判据：**能否用 `extract_bvid` 取出合法 BV，且该 BV 下该 p 有播放器？**

- 能取出 BV、p 也存在，但内容不对 → `invalid_video_link`
- 取不出 BV，或取出的 BV 下该 p 无播放器/不存在 → `non_video_direct_link`

### 4.2 `video_unavailable` 的边界

- 原链接**曾经**是对的、现在打不开 → `video_unavailable`
- 原链接**一直**是错的（配错集） → `invalid_video_link`
- 判据是 H2 是否有"该 URL 曾经可访问"的历史证据。无历史证据时默认归 `invalid_video_link`（它至少是个视频链接）。

---

## 5. 多原因码处理

### 5.1 规则（硬约束，已裁决）

> 依据：H2 2026-11-23 定稿的字段表（`H2_归纳维度与清单格式定义.md` 第 4.2 节）中 `group_id` 规则含 `reason_code`，与本条"同集唯一"直接冲突，故剔除该因子。完整裁决见 **附录 B 裁决 2**。

1. **`reason_code` 是主因，且唯一**。单值，不得是数组。
2. **`reason_codes_extra` 是附加原因数组**。**必填**，可为空数组 `[]`，**不得为 `null`**，不得省略。
3. **同一 `(assignment_id, bvid, p)` 在整份清单中只允许出现一条。** 这是硬约束，违反即**整份拒收**（`md_repair.py:171-172` 现状即如此，且该行为被保留，见 §11 第 2 条）。
4. **跨集可以拆条**：不同 `p` 或不同 `bvid` 就是不同条目，各自独立成条，不合并。
5. **`group_id` 不得含 `reason_code`**：规则固定为 `VID-{assignment_id}-{bvid}-p{p}`。原因码会随证据变化从主因降级为附加原因（反之亦然），若 `group_id` 含码，同一问题组在两次导出之间会换成两个 ID。

### 5.2 主因优先级（写死，不得调整）

```
video_unavailable > non_video_direct_link > invalid_video_link
```

理由：`video_unavailable` 是"硬失效"——能不能播都成问题，必须先解决；`non_video_direct_link` 是"定位失效"——连定位都做不到；`invalid_video_link` 是"软失效"——能定位、只需纠正指向。主因只影响人工分诊口径，不影响 K3 的匹配算法（三种码走同一套"同名同长唯一匹配"）。

### 5.3 为什么不做"同集拆条"

把同一集的多条原因拆成多行的方案被否决，理由是规范层面的：

- **一条记录对应一个视频位，这是数据模型的语义要求。** 三元定位是条目身份，同一身份出现两次即身份不唯一；下游（K3 修复、K6 下发、状态回写、学生端可见性）全部以三元组为键，一个身份两行会让状态机出现"同一集一半 published 一半 manual_required"的不可判定态。
- **拆条不带来信息增益。** 三种原因码在 K3 侧对应完全相同的修复策略，拆开只是把同一件事说两遍。
- **聚合必须在生产端完成。** 让消费方去重、合并、猜主因，等于把 H2 的聚合职责外包给 K3，且各消费方实现不同会产生分歧。
- **官方字段表本身也支持这个结论。** H2 11 字段中 `group_id` 是"同一问题组多次导出 ID 不变"的稳定标识，说明她本来的意图就是"一集一组"；把 `reason_code` 塞进 ID 会让这个稳定性自相矛盾（见附录 B 裁决 2）。

### 5.4 示例

某集链接是合集页（`non_video_direct_link`），该合集对应稿件后来又被下架（`video_unavailable`）：

```json
{ "assignment_id": "CS-NET-2026-A", "bvid": "BV1zz411c7mF", "p": 2,
  "reason_code": "video_unavailable",
  "reason_codes_extra": ["non_video_direct_link"] }
```

反例（**禁止**，会被整份拒收）：

```json
[ { "assignment_id": "CS-NET-2026-A", "bvid": "BV1zz411c7mF", "p": 2, "reason_code": "video_unavailable" },
  { "assignment_id": "CS-NET-2026-A", "bvid": "BV1zz411c7mF", "p": 2, "reason_code": "non_video_direct_link" } ]
```

---

## 6. 状态回写

### 6.1 状态字段与取值域

- **表名**：`h2_video_repair_queue`（以 `source.h2_table` 实际值为准；本文档以该名为准）
- **主键**：`(assignment_id, bvid, p)`
- **状态字段**：`status`（string enum）

| 取值 | 含义 | 允许写入方 |
|---|---|---|
| `pending` | 已入队，未处理 | H2（初始写入） |
| `repairing` | 已认领、正在修复中 | K6 |
| `staged` | 已产出候选并落地暂存，**尚未下发** | **仅 K3** |
| `published` | 已下发且**验证通过**，学生端可见 | **仅 K6** |
| `manual_required` | 自动修复失败，转人工 | **仅 K3** / H2 人工 |
| `closed` | 结案（修复归档，或确认无需修复） | K6 / 负责人人工 |

**与 H2 官方中文三值的映射（裁决 1，见附录 B §B.5）**：

| H2 原文取值 | 本契约取值 | 说明 |
|---|---|---|
| `待修复` | `pending` | 等价。H2 导出时恒为该值，即本契约的 `pending` |
| `需人工` | `manual_required` | 等价 |
| `已修复` | `published` | **不等价于 `staged`**。只有在学生端可见、K6 验证通过后才可称"已修复" |

映射必须单向使用：H2 侧的中文枚举仅用于她的内部表与报表，**不得作为本契约 `status` 列的取值写入**；反之 `staged` 也不得在 H2 报表里显示为"已修复"。

**H2 不自行标记状态**：H2 只能在条目入队时写 `pending`，此后所有状态变更必须经 §6.3 的 K6 写入口。H2 不得因为"我已经把清单交出去了"就自行改 `published`。

配套字段（K6 写回时一并更新）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `status_updated_at` | string | ISO 8601 带时区 |
| `status_updated_by` | string | `K3` / `K6` / `manual:<人名>` |
| `new_url` | string | 仅 `staged`/`published` 时填；`published` 前可为候选 URL，但**不得对外宣称已生效** |
| `evidence_ref` | string | 指向 K3 `result.json` 或 K6 下发凭证 |
| `reason_code` | string | 若 K3 因 `url_mismatch` 拒绝，此列保留 H2 原值，内部原因不写入该列（见 3.6） |

### 6.2 不可协商的四条

1. **只有 K6 下发并验证成功后才允许写 `published`。** 其他角色、其他时机写 `published` 一律视为越权，须回滚并记异常。
2. **K3 只允许写 `staged` 或 `manual_required`**，且 `status_updated_by` 必须标 `K3`。K3 当前实现即为只读（`h2_status_writeback.performed` 恒 `false`），本约束把"暂不写"固化为"永不越权"。
3. **`published` 的前置条件三者缺一不可**：`new_url` 非空 + K6 远端校验通过 + 学生端可见性确认。
4. **`staged` 不得被当作"已修复"对外汇报。**

### 6.3 回写通道

- **唯一写入口：K6 侧提供的状态回写服务。** H2 生产库对 K3 **只读**；K3 不直连数据库、不持有写库凭证。
- 提交载荷至少包含：`(assignment_id, bvid, p, status, status_updated_by, status_updated_at, evidence_ref)`。
- K6 负责校验状态机合法性并落库，写入 `source.h2_table` 指定的表。
- 合法迁移：

```
pending → repairing → staged → published → closed
pending → manual_required → repairing（人工） → staged → published
staged  → manual_required（下发前发现问题，可回退）
published → closed
```

**禁止**：`pending → published`、`staged → published`（必须经 K6 下发环节）、`published → staged`（回退须走 `manual_required`）。

---

## 7. 置信度

### 7.1 结论

**采用 `high` / `medium` / `low` 三值枚举，不用 0.0–1.0 浮点。**

### 7.2 理由

1. **K3 的判定本质是二值的。** `_candidate` 的逻辑（`md_repair.py:118-128`）是"恰好 1 个同名同长分集 → 出候选；0 个或 ≥2 个 → 转人工"，没有任何分数参与决策。配浮点等于给不存在的精度编刻度。
2. **浮点会诱发下游把阈值当规则。** 一旦有了 `0.83`，下一个人必然写 `if confidence > 0.8: 自动修`。而真实安全边界是"唯一匹配 + 重新验货"（`md_repair.py:122-127`），不是阈值。用浮点等于把工程判据误读成统计判据。
3. **枚举能表达"我们确实不知道"。** `low` 比 `0.4` 诚实：它明说这条是猜的，而不是伪装成精确。
4. **可演进。** 将来若需按置信度排序，再加可选数值字段 `confidence_score`，并明文规定它**不参与自动修复决策**、仅供人工排序。

### 7.3 取值定义

| 值 | 含义 | 典型情形 |
|---|---|---|
| `high` | 证据充分、定位确定 | URL 明确、多条事件一致、有历史可访问记录 |
| `medium` | 证据基本够，但有单一不确定性 | 仅 1 条反馈、无历史访问记录 |
| `low` | 弱证据、疑似 | 自动巡检推断、反馈描述模糊（"看不了"但未给 URL） |

缺省 `high`。K3 不读该字段，也**不因置信度低而改变修复行为**——低置信度条目应由 H2 在入队前拦下，而不是入队后靠消费方过滤。

---

## 8. 编码、文件与自检

### 8.1 两类编码口径必须分开看（别误判为违规）

| 对象 | 编码 | 换行 | 说明 |
|---|---|---|---|
| **H2 输入清单（本契约）** | UTF-8 **无 BOM** | LF | 强制 |
| **K3 输出对照表 CSV** | UTF-8 **带 BOM**（`utf-8-sig`） | 平台默认 | **刻意如此，不是缺陷** |

- 输入禁 BOM 的理由：带 BOM 会让 `json.loads` 在部分环境报 `Unexpected UTF-8 BOM (decode using utf-8-sig)`，且报错位置指向"第 1 行第 1 列"，看起来像文件为空，排障成本极高。
- K3 输出 CSV 用 `utf-8-sig`（`md_repair.py:246`）是为了 Excel 双击直接打开不乱码。这是输出侧的工具适配，与输入侧的严格性不矛盾，**不得据此类推给输入清单加 BOM**。

### 8.2 文件约定

| 项 | 规定 | 理由 |
|---|---|---|
| 字符编码 | UTF-8 无 BOM | 见 8.1 |
| 换行 | LF (`\n`) | 跨平台 diff 稳定，哈希类校验不漂移 |
| 单文件大小 | ≤ 2 MB | 超限说明批次粒度太粗 |
| 每批条数 | ≤ 500 条 | 控制单次失败的重试成本 |
| 文件格式 | **仅 JSON** | CSV 无法表达数组（`sample_event_ids`、`reason_codes_extra`）与嵌套（`source`） |
| 文件命名 | `h2_video_repair_queue_<assignment_id>_<yyyyMMddTHHmm>_<batch>.json` | 可排序、可去重 |

### 8.3 禁止事项

- **禁止 Excel 另存 CSV 再转 JSON。** 三个必炸点：
  1. Excel 默认输出 **UTF-8 with BOM**（或 GBK），BOM 与乱码同时出现；
  2. CSV 引号转义（`""` 双写）与 JSON（`\"`）规则不同；
  3. Excel 会给无空格字段自动加引号、抹掉 `0123456` 的前导零、把 `p=5` 当公式求值。
- 禁止手工在文本编辑器里"另存为 UTF-8"后直接投产，须用脚本或 `json.dump(..., ensure_ascii=False)` 落盘。
- 禁止对 JSON 做格式化以外的加工（尾部注释、多文档拼接、`NaN`/`Infinity`）。

### 8.4 生产方投递前自检清单（必须全绿）

```text
[ ] 文件首 3 字节不是 EF BB BF
[ ] json.loads 可解析（无尾逗号、无注释、无 NaN/Infinity）
[ ] schema 与 contract_version 完全相同，且等于 studycheck.video_repair_queue.v1
[ ] queue_kind 恰为 video
[ ] items 每条 14 个必填字段齐全，没有任何条目出现 first_seen_at
[ ] 没有任何条目出现 status（状态只在服务端表，见 §6）
[ ] group_id 形如 VID-{assignment_id}-{bvid}-p{p}，不含 reason_code
[ ] 每条 (assignment_id, bvid, p) 全清单唯一
[ ] reason_code ∈ {invalid_video_link, video_unavailable, non_video_direct_link}
[ ] reason_codes_extra 存在且是数组（可为 []），不是 null
[ ] p 为 int 且 ≥1（不是 "5"，不是 true）
[ ] bvid 能被 extract_bvid 解析
[ ] old_url 能通过 normalize_video_url()，且非 non_video_direct_link 时其 (bvid, p) 与工程内该集一致（该原因码允许空串）
[ ] 所有时间字段以 +08:00 结尾，无 Z 结尾
[ ] 文件 ≤ 2 MB，items ≤ 500
```

---

## 9. 投递建议：按原因码分批

### 9.1 建议

- **A 批**：`reason_code = invalid_video_link`（可修复，走自动化）
- **B 批**：`reason_code = video_unavailable` / `non_video_direct_link`（大概率需人工）

`batch_of` 标注批次序号即可，无需额外字段。

### 9.2 原因

K3 当前实现在 `md_repair.py:223` 写的是 `if changes and not manual:` ——**同一批里只要有 1 条 `manual_required`，整批就不产出 MD**。也就是说，一条已删视频会把 40 条本可自动修复的条目一起拖进人工队列。

分批后，A 批可以整批走完自动化并产出 MD，B 批单独转人工，互不阻塞。

### 9.3 性质

**这是强烈建议，不是硬约束。** 契约不禁止混合批次（混合批次仍然是合法输入，K3 会正常处理、正常转人工）。后续 K3 改为逐条产出后（§11 第 5 条），此建议的收益会归零，届时可取消。

---

## 10. 向后兼容与裁决依据

### 10.1 版本升级规则

| 变更类型 | 版本动作 | 示例 |
|---|---|---|
| 新增**可选**字段 | 不动 v1 | 加 `batch_of`、将来的 `episode_title` |
| 新增**必填**字段 | 升 v2 | 把某个可选字段升为必填 |
| 删除 / 重命名字段 | 升 v2 | 把 `first_seen` 改名 |
| 收紧取值范围 | 升 v2 | 把 `p` 限制 ≤ 100 |
| 新增原因码 | 升 v2 | 三值白名单是硬编码 `frozenset` |
| 修改 `schema` 字符串 | 升 v2 | 唯一键，动即破坏 |

**新增原因码也算破坏性变更**：`H2_REASON_CODES` 是 `frozenset`（`md_repair.py:21`），第四个值会直接触发 `reason_code 不属于 H2 允许值`。

### 10.2 消费方义务

- **K3 必须忽略未知字段**，不得因出现新键而失败。当前实现用 `failure.get(...)` 逐键取值，天然满足。
- **K3 不得**用 `set(item.keys()) != EXPECTED` 这类全等校验（当前无此实现，此条为禁止性规定，防止后人加）。
- K3 只对 `schema`、`queue_kind`、`reason_code`、`assignment_id`、`bvid`、`p` 六项做强校验，其余字段缺失只降级不阻断。

### 10.3 生产方义务

- 不得输出未在本契约登记的**必填语义**字段。H2 内部需要的额外信息放 `extra` 子对象（可选），K3 忽略。

### 10.4 过渡期

v2 发布时，K3 须同时接受 v1 与 v2 至少一个双周周期（`schema in {v1, v2}`），期间 v1 输入行为不变。当前 `md_repair.py:135` 为严格等值，升级时须同步改这一行。

**为什么 11 → 15 的字段扩充不算破坏性变更**：截至 2026-11-30，v1 尚无任何 H2 真实清单投产（K3 此前只能拿 `synthetic_wrong_part` 自造数据验证）。定稿阶段扩充必填字段属"协议成型"，不是"协议变更"。**v1 首次投产之后**，任何必填字段的增删改一律按 10.1 走 v2，不得再以"还没跑顺"为由就地改。

### 10.5 裁决依据（拍板项回溯）

| 事项 | 结论 | 依据 | 落点 |
|---|---|---|---|
| 多原因码表达 | 主因 `reason_code` + 附加 `reason_codes_extra`，同集唯一 | **已裁决**，依据见 H2 2026-11-23 定稿字段表与本契约附录 B 裁决 2（她的 `group_id` 规则含 `reason_code`，与同集唯一矛盾） | §5、§3.1 #14 |
| `uploader` | 必填、允许空串、禁止静默（须记 `uploader_missing`） | 拍板 2；K3 `md_repair.py:99` 依赖 | §3.5、§11 #7 |
| `old_url` 一致性 | **规范化后等值**（不要求逐字节）；`non_video_direct_link` 允许空串并豁免等值校验；不一致拒收该条、内部记 `url_mismatch` | 拍板 3；**2026-12-01 修订**——逐字节在结构上不可满足（H2 输入无 URL 字符串 + 同视频多种合规写法 + `non_video_direct_link` 无分P形态），见 `contracts/OPEN-ISSUES.md` OI-01；K3 `md_repair.py:93` 反推工程值 | §3.1 #12、§3.6、§11 #1 |
| `queue_kind` | 仅 `video`，非 `video` 整份拒收且须明确报错 | 拍板 4；`md_repair.py:135` 现仅校验 schema | §2.2、§11 #3 |
| `other_bvids` | 可选，缺省 `[]`；不提供即放弃跨 BV 兜底 | 拍板 5；K3 `md_repair.py:69-72` | §3.2、§11 #4 |
| 分批投递 | 强烈建议，非硬约束 | 拍板 6；`md_repair.py:223` 全批阻塞 | §9、§11 #5 |
| BOM 口径 | 输入禁 BOM、输出 CSV 刻意带 BOM | 拍板 7；`md_repair.py:246` | §8.1 |
| `status` 是否进条目 | **不进**。状态由服务端表维护 | 裁决 1（附录 B）；她自述"导出恒为 `待修复`"且"K3/K6 回写已修复"越过职责边界 | §3.4、§6.1 |
| `group_id` 规则 | `VID-{assignment_id}-{bvid}-p{p}`，不含 `reason_code` | 裁决 2（附录 B） | §5.1 第 5 条、§3.1 #2 |
| 字段数 | 15（必填 14 + 可选 1） | 裁决 3（附录 B） | §3 开头、§3.1、§3.2 |
| 时间格式 | ISO 8601 固定 `+08:00`，禁止 `Z` | 裁决 4（附录 B） | §3.8、§8.4 |
| `affected_students` 下界 | `≥ 0`（`0` = 仅巡检触发） | 起草核对时发现她写 `≥0`、本契约原写 `≥1`，以生产方口径为准 | §3.1 #7 |

---

## 11. K3 侧需配合的改码清单

共 **7 条**。按优先级排序：P0 = 阻断正确性，必须先改；P1 = 改善可运维性/命中率，可与 P0 同批。

> 附录 B 的裁决 4（时间固定 `+08:00`、禁止 `Z`）**不在此列**：K3 当前完全不解析 `first_seen`/`last_seen`（仅透传），无代码可改；该条约束 H2 写入格式与 K6 校验逻辑。若将来 K3 引入时间解析，须自行补"拒绝 `Z`"。
> 裁决 1（删 `status`）与裁决 2（改 `group_id` 规则）同样**不产生 K3 改码项**——K3 既不读 `status` 也不校验 `group_id`，两条都属生产方侧变更。

### #1 `old_url` 一致性断言 —— P0

| 项 | 内容 |
|---|---|
| 改什么 | `repair_project()`（`md_repair.py:132-236`）。在 `episode = locations.get(key)`（L175）成功分支之后、`_candidate()` 调用（L191）之前，插入约 15–20 行，做三件事：① 实现 `normalize_video_url()`，**逐例通过 §3.6.3 的 8 例向量表**（K3 侧独立实现，不跨仓共享）；② 取 `failure.get("old_url")`，按 §3.1 #12 判断——`reason_code == "non_video_direct_link"` 且值为 `""` 时跳过等值校验，仅校验"是字符串且长度 ≤ 2048"；③ 其余情况两侧都过 `normalize_video_url()` 后做 `!=` 比较（**仍不是** `stable_video_key` 归一化比较）；不一致则构造一条 `manual` 行，`reason` 写"清单 URL 与工程 URL 不一致（url_mismatch），需人工确认"并附**两侧规范化后的值**，`processing_result="needs_manual"`，`continue`，不进 `_candidate` |
| 为什么 | K3 现在用工程内 `episode["url"]` 反推（L93），完全不读清单 `old_url`。H2 基于旧快照、工程已变更时，会把 A 集候选写进 B 集，而 `stable_video_key` 比对也用工程值，**所有校验都会通过**。另：2026-12-01 修订前此处要求"逐字节一致"，但 H2 输入只有 `(bvid, p)`、无 URL 字符串，且同一视频存在 `?p=05`/尾斜杠/`http` 等多种合规写法，逐字节在结构上不可满足（详见 `contracts/OPEN-ISSUES.md` OI-01） |
| 不改的后果 | 全契约唯一"错修且无人发现"路径。错修一集不被任何现有检查拦截，学生端看到的是另一集的内容，且状态会被写成 `staged`，看起来一切正常 |
| 优先级 | **P0**（对应拍板 3；2026-12-01 修订口径） |
| 备注 | ① 需同时新增内部原因常量 `url_mismatch`，**只出现在 K3 输出的 `reason`/`processing_result` 旁注中，不写入 H2 的 `reason_code` 列**（H2 三码不变）。② **K6 必须用同一张 §3.6.3 向量表独立实现**其"不下发即校验"的比对，两侧不得各写一套口径——否则同一条目会出现 K3 判通过、K6 判不过。③ 规范化只抹写法差异，不抹 `bvid`/`p`，因此 §3.6.3 的两条判不等用例必须保持不等 |

### #2 重复 identity：保留拒收，但错误信息必须指认具体条目 —— P1

| 项 | 内容 |
|---|---|
| 改什么 | `repair_project()` L170-173。`seen` 集合改为 `dict`，映射 `identity -> 首次出现的 items 下标（1-based）`。命中重复时抛出的错误信息改为：`清单重复：第 7 条与第 3 条的 (assignment_id, bvid, p) 相同 -> ('CS-NET-2026-A', 'BV1zz411c7mF', 2)`。约 4–6 行 |
| 为什么 | 契约 §5.1 要求同 identity 唯一，整份拒收的行为**保留不变**。但现状的错误信息只给出元组，H2 拿到报错后不知道是清单里哪两行冲突，只能人工全文搜索 500 条 |
| 不改的后果 | 不阻断正确性，但每次重复投递都要人工定位冲突行，一次排障 10 分钟起；且 500 条批量下人工搜索极易看漏 |
| 优先级 | **P1** |
| 备注 | 不要改成"自动去重"。身份唯一是生产方责任，消费方去重会掩盖 H2 聚合缺陷 |

### #3 校验 `queue_kind == "video"` —— P0

| 项 | 内容 |
|---|---|
| 改什么 | `repair_project()` L135。在现有 `schema` 校验后追加约 3 行：`if queue.get("queue_kind") != "video": raise ValueError("queue_kind 必须是 video，收到：...")` |
| 为什么 | 契约 §2.2 要求显式校验。`queue_kind` 目前**完全未被读取**（L135 只校验 `schema` 与 `items`），"软件问题不混排"在代码层零强制力 |
| 不改的后果 | 软件队列误投时，报错会落在 `bvid 解析失败` 或 `p 必须是整数` 上，排障方向被完全带偏——真实原因是投错了表，但错误信息指向 H2 的 bvid 生成逻辑 |
| 优先级 | **P0**（对应拍板 4） |
| 备注 | 错误信息必须点名 `queue_kind`，不得退化为通用校验失败 |

### #4 `other_bvids` 接入候选源池 —— P1（当前已实现，需确认+补测）

| 项 | 内容 |
|---|---|
| 改什么 | `_sources()`（`md_repair.py:63-87`）已在 L69-72 读取 `failure.get("other_bvids")` 并做 `isinstance(list)` 校验，**功能已具备**。本条要做的只有两件事：(a) 确认该路径在正式清单下有测试覆盖（现有测试多用 `synthetic_wrong_part` 自造数据，未必走到这里）；(b) 若 `other_bvids` 元素无法 `extract_bvid`（L80-84 已静默 `continue`），补一条 debug 级日志，否则 H2 给了错格式 BV 也查不出来。约 0–3 行 |
| 为什么 | 契约 §3.2 已登记为可选字段。字段登记了但若无人验证路径，等于纸面能力 |
| 不改的后果 | 跨 BV 兜底在正式数据上可能静默失效，命中率低于预期，且无任何日志可解释 |
| 优先级 | **P1** |
| 备注 | 建议给 H2 的对接话术：**不提供 `other_bvids` 就等于放弃跨 BV 兜底能力**，`video_unavailable` 类条目会大量落入人工 |

### #5 逐条产出：`manual` 不阻塞其他条目的 MD 生成 —— P1

| 项 | 内容 |
|---|---|
| 改什么 | `repair_project()` L220-236 与 `write_result()` L239-257。现状 L223 是 `if changes and not manual:`，即存在任一条 `manual` 就不产出 MD。改为：`changes` 非空即产出，`manual` 条目单独落 `需人工清单.json`（已有），并在 `result` 中增加 `md_scope: "partial"` 标记（当 `manual` 非空时），提示调用方"本次 MD 未覆盖全部条目"。同时 `local_md_draft_ready` 的语义从"全绿"改为"`changes` 非空且 `final_md` 非空"。约 15–25 行，横跨两个函数 |
| 为什么 | 契约 §9.2 已说明：一条已删视频会拖垮整批 40 条可修复条目。分批投递只是绕路，根因是这里 |
| 不改的后果 | 混合批次下自动化产出为零；H2 必须严格分批才能拿到 MD，任何一次误混都要重跑 |
| 优先级 | **P1** |
| 备注 | 改动涉及"部分成功"的语义，需同步更新 `main()` 的返回码（L274 `return 0 if result["local_md_draft_ready"] else 2`）与既有测试断言。**这是本清单里唯一会改变对外行为的一条**，建议单独一个提交 |

### #6 正式入口彻底拒绝 `synthetic_wrong_part` —— P0

| 项 | 内容 |
|---|---|
| 改什么 | `repair_project()` 签名 L132-134 删除参数 `allow_synthetic_reason_codes`；删除 L155 的 `or (allow_synthetic_reason_codes and reason_code == "synthetic_wrong_part")` 分支，只保留三值白名单判断。测试侧改用 fixture 直接构造合法三码数据，不再依赖这个后门。约 4 行（+ 测试改动） |
| 为什么 | 契约 §3.4 明文禁止测试码进正式队列。现状靠"默认 `False`"保证——但默认值不是强制力：任何调用方传 `True` 就能绕过，且这个参数躺在公开签名里，等于给了一条合法后门 |
| 不改的后果 | 某天有人为了"先跑通"传 `True`，测试数据流入正式链路，H2 真实清单里出现 `synthetic_wrong_part`，K3 正常处理，问题被掩盖到最后才暴露 |
| 优先级 | **P0**（对应拍板 6） |
| 备注 | 若测试确需非三码输入，应在测试内单独构造 fixture，**不得在正式入口留参数** |

### #7 `uploader_missing` 显式标记 —— P1

| 项 | 内容 |
|---|---|
| 改什么 | `_candidate()`（`md_repair.py:90-129`）与 `repair_project()` 的 `evidence` 构造处（L176-183）。在 `evidence` 中追加 `"uploader_missing": not bool(uploader)`；`_candidate` 内 L99-101 的空串跳过分支不再静默，改为在返回的 `reason` 文本中追加"（清单未提供 uploader，已放弃同 UP 主候选源）"。约 5–8 行 |
| 为什么 | 契约 §3.5 要求"必填、容错、但禁止静默"。当前 L100 是 `if uploader:`，为空时整段跳过，输出里没有任何痕迹 |
| 不改的后果 | 候选命中率无声下降，`manual_required` 比例上升；排障时无法区分"网上真没有同名同长分集"和"根本没去找"，只能回翻 H2 原始数据 |
| 优先级 | **P1**（对应拍板 2） |
| 备注 | 新增字段只进 K3 输出，不回写 H2 表 |

---

## 附录 A：与 `md_repair.py` 实际实现的差异清单

逐键核对结果，7 条。状态列指向 §11 的排期项或标注"仅记录"。

| # | 差异 | 代码位置 | 影响 | 状态 |
|---|---|---|---|---|
| A1 | K3 读取条目级 `other_bvids`（数组），原 11 字段清单未登记 | `md_repair.py:69-72` | 不登记则生产方不输出，跨 BV 聚合能力白丢；非数组则抛错 | **已在 §11 #4 排期（P1）**；契约 §3.2 已登记为可选 |
| A2 | K3 **不读** `old_url` / `duration_seconds`，改用工程内 `url` / `duration` 反推 | `md_repair.py:92-93` | 清单与工程错位时**静默修错集**，无任何告警 | **已在 §11 #1 排期（P0）**；`duration_seconds` 由 K6 消费，K3 不读，仅记录 |
| A3 | 条目级 `course` 仅透传，最终输出用**顶层** `queue.course` | `md_repair.py:178, 230` | 条目级写错不影响修复，但污染对照表 | **仅记录**：契约 §3.1 已要求两者一致，生产方自检（§8.4）覆盖 |
| A4 | 重复 `(assignment_id,bvid,p)` 直接 `raise ValueError`，整份拒收 | `md_repair.py:170-173` | 与"同集拆条"冲突；现契约已改为"主因+数组"，冲突解除 | **已在 §11 #2 排期（P1）**；拒收行为保留，仅改错误信息 |
| A5 | `queue_kind` / `generated_at` / `source` **完全未被读取或校验** | `md_repair.py:135` 仅校验 `schema` 与 `items` | "软件问题不混排"在代码层零强制力，误投以 `bvid 解析失败` 形式报错 | **已在 §11 #3 排期（P0）** |
| A6 | 存在 `synthetic_wrong_part` 测试原因码，可经 `allow_synthetic_reason_codes` 放行 | `md_repair.py:132-134, 155` | 默认 False，但公开签名留有后门 | **已在 §11 #6 排期（P0）**；契约 §3.4 已明文禁止进正式队列 |
| A7 | K3 输出对照表 CSV 使用 `utf-8-sig`（带 BOM），与输入契约"无 BOM"相反 | `md_repair.py:246` | 仅影响 K3 输出物；同项目内编码策略不一致，易被误判为违规 | **仅记录**：契约 §8.1 已把两类口径分开写清，属刻意设计，非缺陷 |

另 2 条非差异但需注意：

- `p` 的 `bool` 排除是显式写的（`isinstance(failure.get("p"), bool)`，L162），说明曾踩过坑，契约 §3.1 保留该约束。
- `repair_project` 在 `changes` 与 `manual` 同时非空时不产出 MD（L223），即部分成功也要全批转人工。这是 K3 的当前产品决策，契约 §9 给出分批投递的绕行建议，根治见 §11 #5。

---

## 附录 B：与 H2 官方 11 字段原文的对账

> 对账对象：黄恩琪交付包内《H2_待修复清单_11字段原文.md》，逐字照抄自 `H2_归纳维度与清单格式定义.md` 第 4.2 节，2026-11-23 定稿。
> 结论先说：**本契约是她 11 字段的超集，四条冲突已逐条裁决（B.4）。**

### B.1 她的 11 字段（原文照抄）

| 字段 | 类型 | 必填 | 她的口径（原文） |
|---|---|---|---|
| `group_id` | string | 是 | 规则 `VID-{assignment_id}-{bvid}-p{p}-{reason_code}`；同一问题组多次导出 ID 不变 |
| `assignment_id` | string | 是 | K6 补丁键之一 |
| `course` | string | 是 | 展示用，不参与 K6 定位 |
| `bvid` | string | 是 | 旧 bvid，K6 补丁键之一 |
| `p` | integer | 是 | 集号，K6 补丁键之一，不能用字符串 |
| `reason_code` | string | 是 | 三值之一 |
| `affected_students` | integer | 是 | 去重学生数 ≥0 |
| `first_seen` | string | 是 | ISO 8601 `+08:00` |
| `last_seen` | string | 是 | ISO 8601 `+08:00` |
| `sample_event_ids` | string[] | 是 | `dedup_key` 列表 |
| `status` | string | 是 | 枚举 `待修复`/`已修复`/`需人工`；导出时置 `待修复`；`已修复` 由 K3/K6 回写 |

### B.2 逐字段对账

| 她的字段 | 本契约字段 | 处置 | 原因 |
|---|---|---|---|
| `group_id` | `group_id` | **保留字段，修改规则** | 去掉 `reason_code`，改为 `VID-{assignment_id}-{bvid}-p{p}`。见裁决 2 |
| `assignment_id` | `assignment_id` | 保留原样 | K3 强校验，须与工程一致 |
| `course` | `course` | 保留原样 | 双方口径一致：展示用，不参与定位 |
| `bvid` | `bvid` | 保留原样 | K6 补丁键；K3 用 `extract_bvid` 解析 |
| `p` | `p` | 保留原样（integer） | 她的"不能用字符串"与 K3 `md_repair.py:162` 完全一致，且 K3 额外排除布尔值 |
| `reason_code` | `reason_code` | **保留字段，语义收窄** | 从"该集的原因"收窄为"**主因，唯一**"。三值白名单不变。其余原因进 `reason_codes_extra` |
| `affected_students` | `affected_students` | **保留字段，下界放宽** | 她写 `≥0`、本契约原稿写 `≥1`，**以她的口径为准**，改为 `≥0`（`0` = 仅自动巡检触发、无真实学生受影响）。见 B.4 补记 |
| `first_seen` | `first_seen` | **保留字段，时区写死** | 她写 `+08:00`，本契约原稿仅写"带时区"，**以她的为准确认并写死**，同时明确禁止 `Z`。见裁决 4 |
| `last_seen` | `last_seen` | 同上 | 同上，另加 `≥ first_seen` |
| `sample_event_ids` | `sample_event_ids` | 保留原样 | 元素语义按她的原文定为 `dedup_key`。**运维提示见 B.6** |
| `status` | —— | **删除** | 见裁决 1。状态改由服务端表维护 |

### B.3 新增 5 个字段：她的版本没有它会坏在哪

| 新增字段 | 严重度 | 没有它就会坏 | 证据 |
|---|---|---|---|
| `old_url` | **致命（静默错修）** | K3 不读它，只用工程内 `episode["url"]` 反推。H2 基于旧快照、工程在此期间被人改过时，K3 会把 A 集的候选写进 B 集，且 `stable_video_key` 比对的也是工程值，**全部校验通过、零告警**。没有 `old_url` 就没有一致性断言的锚点 | `md_repair.py:93`、§3.6、§11 #1 |
| `duration_seconds` | **高（K6 无法预校验）** | K6 补丁键需要时长做下发前校验。她的表里没有时长，K6 只能拿工程值——与 `old_url` 同样的问题：工程值本身可能就是错的，用它校验等于自证 | §3.1 #13、§11 #1 |
| `uploader` | **中（命中率无声下降）** | K3 的"同 UP 主跨 BV 搜索"候选源依赖它。缺失时该分支被跳过，`video_unavailable` 类条目大量落入人工，且输出里没有任何痕迹可解释原因 | `md_repair.py:99-101`、§3.5、§11 #7 |
| `reason_codes_extra` | **中（同集多原因无处安放）** | 她的模型默认一集一原因。遇到"合集页 + 稿件下架"这类双原因时，唯一出路是拆成两行，而两行会触发三元定位重复、整份拒收（裁决 2 的连带问题） | §5.1、§11 #2 |
| `other_bvids`（**可选**） | 低（能力丧失，不影响正确性） | K3 的候选源池之一。不提供则只剩"同 BV"与"课程源 BV"两条路，跨 BV 兜底能力归零 | `md_repair.py:69-72`、§3.2、§11 #4 |

### B.4 四条裁决

#### 裁决 1｜`status` 从清单条目中删除

**结论**：清单 `items[]` 不含 `status`。状态由服务端表 `h2_video_repair_queue.status` 维护，取英文六值枚举。

**理由（两条，任一条都足以否决）**：

1. **冗余**。她自述"导出时恒置 `待修复`"。一个在输入里永远只有一个取值的必填字段，不携带任何信息，只会制造"填了但没用"的假象，还给了实现方"我可以在这里填别的"的口子。
2. **越过职责边界**。她自述"`已修复` 由 K3/K6 回写"——**K3 绝不能写"已修复"**。K3 只能产出本地候选（`candidate_staged_locally`），候选离"学生端点开能看"还差一整段下发与验证。若 K3 写"已修复"，则"暂存未下发"与"已生效"在数据层不可区分，事故时无法回答"到底有多少集真的修好了"。这是本项目已经明令的红线（K3 输出固定 `h2_status_writeback.performed=false`）。

**后果**：H2 的表结构需要拆两层——条目表（无 `status`）+ 状态表（有 `status`），或同表但 `status` 由服务端写入而非导出时携带。无论哪种，**导出文件里不得出现 `status` 键**。

#### 裁决 2｜`group_id` 规则去掉 `reason_code`

**结论**：`VID-{assignment_id}-{bvid}-p{p}`，不含原因码。

**理由**：她的原规则 `VID-{assignment_id}-{bvid}-p{p}-{reason_code}` 与"同集唯一 + 主因/附加原因"直接矛盾——

- 同一集若有两个原因码（如 `video_unavailable` + `non_video_direct_link`），会生成**两个不同的 `group_id`**，两个 ID 指向同一集。下游按 `group_id` 聚合时，一集变成两组，`affected_students` 被重复统计，状态机出现"同集一半已修复一半需人工"的不可判定态。
- 更隐蔽的问题：主因与附加原因会随证据变化而互换（今天主因是 `video_unavailable`，明天补了历史证据改成 `invalid_video_link`），`group_id` 就会在两次导出之间漂移。而她的原始意图恰恰是"同一问题组多次导出 ID 不变"——**含 `reason_code` 的规则会自己破坏这个意图**。

去掉原因码后，稳定性反而更强：`(assignment_id, bvid, p)` 是天然主键，与状态表主键同构，跨批次可对齐。

**她的原意如何保留**：完全保留。"同一问题组多次导出 ID 不变"在新规则下自动成立，且比原规则更严格。

#### 裁决 3｜字段数 11 → 15（必填 14 + 可选 1）

**结论**：她的 11 − `status` = 10，新增 5 个（4 必填 + 1 可选）= **15**。

**理由**：见 B.3 逐项。概括一句——她的 11 字段解决的是"**说清楚哪一集坏了**"，但从"说清楚"到"能安全地修"之间还差三件事：**锚定原值**（`old_url`）、**可校验**（`duration_seconds`）、**可兜底**（`uploader` / `other_bvids`），外加**多原因的合法表达**（`reason_codes_extra`）。缺任何一项，链路都会在某个环节静默降级或以整批失败收场。

**计数口径**：15 = 必填 14 + 可选 1。`confidence` 是可选注解字段，不参与这 15 个的核算（她 11 字段中无此项，生产方可不填）。

#### 裁决 4｜时间格式统一 `+08:00`，禁止 `Z`

**结论**：`generated_at` / `first_seen` / `last_seen` 一律 `YYYY-MM-DDTHH:MM:SS+08:00`。

**理由**：她原文写 `ISO 8601 +08:00`，本契约原稿只写"带时区"，属我方疏漏，**以她的为准并写死**。同时必须显式禁止 `Z`：`2026-11-30T14:30:00Z` 与 `2026-11-30T22:30:00+08:00` 是同一时刻，但两种写法混排后，人工比对会错位 8 小时，`first_seen` 与 `last_seen` 的先后关系甚至可能被读反（这是"看起来最像小事、后果最像事故"的一类问题）。

**消费方义务**：解析必须接受 `+08:00`；遇到 `Z` 结尾**报错**，不得静默按 UTC 换算——静默换算会把时区差掩盖到有人发现"首次出现时间比实际早 8 小时"才暴露。

#### 补记｜一处我方原稿的口径错误

起草时的 `affected_students` 下界写成 `≥1`，她的原文是 `≥0`。**以生产方口径为准，已改为 `≥0`**，并在 §3.1 #7 注明 `0` 的含义（仅自动巡检触发、无真实学生受影响）。此类条目应排在批次末尾，但不排除其存在——巡检发现的坏链同样需要修。

### B.5 状态枚举映射

| H2 原文（中文三值） | 本契约（英文六值） | 映射性质 | 说明 |
|---|---|---|---|
| `待修复` | `pending` | 等价 | H2 导出时恒为此值 |
| `需人工` | `manual_required` | 等价 | 自动修复失败的终态之一 |
| `已修复` | `published` | **严格区分** | 只有 K6 下发并验证成功才是 `published`。**候选暂存（`staged`）不得映射为"已修复"** |
| —— | `repairing` | 无对应 | H2 侧不感知"认领"动作 |
| —— | `staged` | **无中文对应，这是关键** | 她的三值里没有"已暂存未下发"这个态，而这正是 K3 的唯一产出态。这也是裁决 1 必须删 `status` 的深层原因：她的三值模型装不下 K3/K6 的真实状态 |
| —— | `closed` | 无对应 | 结案动作在 H2 侧无概念 |

**写死**：K3 只能写 `staged` 或 `manual_required`；`published` 只有 K6 下发并验证成功后才可写；H2 不自行标记任何状态（除入队时的 `pending`）。

### B.6 结论与三条运维提示

**一句话结论**：本契约是她的 11 字段的**超集**——字段层只做"删 1（`status`）、改 1（`group_id` 规则）、加 5"，她的**归纳维度不需要改**（"按什么口径聚合"这部分定义是对的，冲突只在字段层与状态载体层）。

三条提示：

1. **`sample_event_ids` 的元素是 `dedup_key`，不一定是表主键。** 她的原文如此，本契约照用。但若 K3/K6 需要拿这个 ID 回查 H2 的事件表原始行，需 H2 额外提供 `dedup_key → 行` 的映射（视图或接口），否则"抽样本复核"只能靠 H2 人工代查。
2. **她的 11 字段只定义到"字段"，未定义载体。** 本契约在协议层补了 `schema` / `queue_kind` / `source` / `items[]` 这层 JSON 包装。若她的实现习惯是导出表格，**必须按 §8.3 用脚本转 JSON**，禁止 Excel 另存 CSV 再转（BOM、引号、前导零、`p=5` 被当公式）。
3. **`status` 删除后，H2 报表要用中文三值时须自己从英文六值反推**，且反向映射是不完整的（`staged`/`repairing`/`closed` 三个值没有中文对应）。建议 H2 报表直接展示英文六值，不要在报表层做有损压缩。
