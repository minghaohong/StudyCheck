contract_version: "studycheck.video_repair_queue.v1"

# H2 待修复视频清单契约（H2 → K3 / K6）

> 依据：`docs/h2_repair_queue_contract.md`（766 行，2026-11-30 负责人拍板定稿，**唯一有效版本**）。
> 本文是该正式版的「字段表 + 规则 + 落点」提炼，字段名/取值域/必填性逐条对齐；两者冲突以正式版为准。
> 方向：H2 产出「哪里坏了」→ K3 只读修候选 → K6 独占下发与回写。三个角色互不越界。
> 用途：照 §3 即可写出能被 K3 直接消费的 mock JSON，无需读 `md_repair.py`。

---

## 1. 版本与方向

| 项 | 值 |
|---|---|
| 载荷版本键 `schema` | `studycheck.video_repair_queue.v1`，K3 **逐字符等值比较**（`md_repair.py:135`），不符整份拒收 |
| 文档版本 | 本文首行，与 `schema` 同值。**只有一个字符串、一个来源**，不做「文档版本/载荷版本」双层——双层设计迟早有人在某一层写错，而错误表现是 K3 静默拒收且不指明哪层错 |
| **queue_kind** | 只有 `video` 一个合法值；非 `video` **整份拒收**，且错误信息必须点名 `queue_kind` |
| 生产方 | H2（聚合产出） |
| 消费方 | K3（`md_repair.py`，只读）/ K6（精确下发 + 状态回写） |
| 方向 | 单向输入。清单**不含**修复结果、候选 URL、下发状态 |
| 命名空间 | 软件问题走独立 schema `studycheck.software_repair_queue.v1`，独立文件、独立字段、独立通道 |

**两个方向的边界**：K3 读完清单产出的是本地候选（`processing_result = candidate_staged_locally`），不代表已修复、不代表已下发。K3 输出固定携带 `h2_status_writeback.performed = false`。

---

## 2. 顶层结构（8 键）

| 字段名 | 类型 | 必填 | 取值域 / 约束 | 产出方 | 消费方 |
|---|---|---|---|---|---|
| **schema** | string | 是 | 固定 `studycheck.video_repair_queue.v1` | H2 | K3（强校验） |
| **首行版本键** | string | 是 | 与 `schema` 同值（载荷中该键名与本文首行同名，值相同） | H2 | 审计 / 日志溯源 |
| **queue_kind** | string | 是 | 仅 `video`；缺失、拼错、`software` 一律整份拒收 | H2 | K3（P0 校验） |
| **course** | string | 是 | 中文课程全称，非空 | H2 | K3（回显、不参与匹配） |
| **generated_at** | string | 是 | ISO 8601，**固定 `+08:00`，禁止 `Z` 结尾** | H2 | 审计 |
| **source** | object | 是 | `{producer, pipeline_version, h2_table, batch_id}` 四键全必填；`h2_table` 须为真实表名 | H2 | K6（回写定位） |
| **items** | array | 是 | 元素为对象；可为 `[]`；**≤ 500 条/批** | H2 | K3 |
| **batch_of** | object | 否 | `{batch_index, batch_total}`；K3 忽略 | H2 | 人工 / 调度 |

`queue_kind` 的失败方式被单独规定：**禁止以间接报错失败**。软件队列误投时若报出「bvid 解析失败」或「p 必须是整数」，属实现缺陷——排障者会去查 H2 的 bvid 生成逻辑，而真实原因是投错了表。该 P0 项当前**未实现**（`md_repair.py:135` 只校验 `schema` 与 `items`）。

---

## 3. `items[]` 字段表（15 字段 = 必填 14 + 可选 1）

> 口径推导：H2 官方 11 字段 − `status`（裁决 1）= 10，+ 新增 5（`old_url` / `duration_seconds` / `uploader` / `reason_codes_extra` / `other_bvids`）= **15**。其中 `other_bvids` 可选，其余 14 个必填。`confidence` 是可选注解，不参与这 15 个的核算。
> **必填键一个都不得省略**，无论值是否为空。`""`、`[]`、`0` 都是合法值，「键缺失」不是。

### 3.1 必填（14 个）

| 字段名 | 类型 | 必填 | 取值域 | 产出方 | 消费方 |
|---|---|---|---|---|---|
| `assignment_id` | string | 是 | 非空，与工程内 `assignment_id` 完全一致 | H2 | K3（强校验）/ K6 |
| `group_id` | string | 是 | 固定规则 `VID-{assignment_id}-{bvid}-p{p}`；**不得含 `reason_code`**；同一问题组多次导出 ID 恒定 | H2 | K3（透传）/ K6 |
| `course` | string | 是 | 中文课程全称，须与顶层 `course` 一致 | H2 | K3（回显） |
| `bvid` | string | 是 | `BV` + 10 位，须能被 `extract_bvid` 解析 | H2 | K3（强校验）/ K6 |
| `p` | integer | 是 | ≥ 1 的整数；`true`/`false` 非法；`"5"`、`5.0` 非法 | H2 | K3（强校验）/ K6 |
| `reason_code` | string enum | 是 | 三值白名单之一，**单值主因**，不得为数组 | H2 | K3（强校验）/ K6 |
| `reason_codes_extra` | array\<string\> | 是 | 元素取自同一三值白名单；**可为 `[]`，不得为 `null`，不得省略该键** | H2 | K3（忽略）/ 人工分诊 |
| `uploader` | string | 是 | UP 主昵称；**允许空串，键不得省略**；空串时 K3 须记 `uploader_missing: true` 并降级 | H2 | K3（决定「同 UP 主」分支是否启用） |
| `affected_students` | integer | 是 | **≥ 0**；`0` 表示仅自动巡检触发、无真实学生受影响，此类条目排批次末尾 | H2 | K3（透传）/ H3 排序 |
| `first_seen` | string | 是 | ISO 8601，**固定 `+08:00`，禁止 `Z`** | H2 | K3（透传） |
| `last_seen` | string | 是 | ISO 8601，固定 `+08:00`，禁止 `Z`，且 ≥ `first_seen` | H2 | K3（透传） |
| `sample_event_ids` | array\<string\> | 是 | 1–20 个，元素为 H2 的 **`dedup_key`**（不是事件表自增主键） | H2 | K3（透传）/ 人工抽证 |
| `old_url` | string | 是 | 完整分 P URL，**必须与工程内该集 `episode.url` 逐字节一致** | H2 | K3（P0 断言）/ K6 |
| `duration_seconds` | integer | 是 | ≥ 0；`0` 表示原链接非视频、取不到时长（合法值） | H2 | K6（同名同长二次确认） |

### 3.2 可选（1 个）

| 字段名 | 类型 | 必填 | 取值域 | 产出方 | 消费方 |
|---|---|---|---|---|---|
| `other_bvids` | array\<string\> | 否 | 缺省 `[]`；本课程跨 BV 聚合的备选源 BV；非数组 → 抛错 | H2 | K3（并入候选源池 `_sources`，`md_repair.py:69-72`） |

**不提供 `other_bvids` 就等于放弃跨 BV 兜底能力**：只剩「同 BV」与「课程源 BV」两条路，`video_unavailable` 类条目会大量落入人工。

### 3.3 `confidence`（可选注解，不计入 15）

`high` / `medium` / `low`，缺省 `high`。仅人工分诊用，K3 **不读**，也不因置信度低改变修复行为。低置信度条目应由 H2 在入队前拦下，而不是入队后靠消费方过滤。

### 3.4 废弃与禁止

- **`first_seen_at` 已废弃**：v1 起禁止出现在任何条目中。K3 不读它，输出它不会报错，只会让首见时间**静默丢失**——最坏的失败形态是不报错、查不到。
- **禁止回写侧字段**：`status`、`processing_result`、`new_url`、`source`、`reason`、`question_sha256_before/after`。这些是 K3/K6 的输出，出现在输入里会被原样塞进 `evidence.h2_item`，污染审计链。
- **`status` 单独说明**：H2 官方 11 字段把 `status` 列为条目必填，本契约从条目中**删除**。理由：① 导出时恒为「待修复」，一个永远只有一个值的必填字段不携带信息；② 「已修复」须由 K3/K6 回写，而 **K3 绝不能写「已修复」**——那会让「候选已暂存」与「已下发生效」在数据层不可区分。状态一律由服务端表维护（§8）。
- **字段名变体**：`reason`、`reasonCode`、`video_id`、`bv_id`、`part`（正确是 `p`）、`episode_url`。K3 按名取值，写错即静默丢失。
- **测试专用原因码** `synthetic_wrong_part`：禁止进入正式队列；K3 侧须从公开签名永久删除放行参数（P0）。

---

## 4. 原因码（封闭三值）

| 原因码 | 语义 | 判定要点 | K3 路径 |
|---|---|---|---|
| **invalid_video_link** | 链接是有效视频，但指向**错集** | 能取出 BV 且该 p 有播放器，但标题/时长与本集不符 | 同 BV → 课程源 BV → 同 UP 主，唯一同名同长才出候选 |
| **video_unavailable** | 该分 P **已不可用** | 被删 / 私密 / 稿件打回 / 分 P 移除（404、审核中、-404） | 只能靠标题+时长外部找回，大概率 `manual_required` |
| **non_video_direct_link** | 链接**压根不是视频** | `extract_bvid` 失败或页面无播放器（合集页、频道页、专栏、动态、直播回放） | 凭标题+工程内时长全局搜；`duration_seconds` 常为 0 |

分界一句话：**「指错了」vs「不是视频」**。判据可操作化为「能否取出合法 BV 且该 BV 下该 p 有播放器」。

`invalid_video_link` 与 `video_unavailable` 的分界看有无「曾经可访问」证据：有则 unavailable；无历史证据默认归 invalid（它至少是个视频链接）。

---

## 5. 多原因码与 `group_id` 规则

**同集不拆条**，这是硬约束：

1. `reason_code` 是主因，**唯一**，单值，不得为数组。
2. `reason_codes_extra` 是附加原因，**必填**，可为 `[]`，不得 `null`，不得省略。
3. 同一 `(assignment_id, bvid, p)` 全清单**只许一条**，违反即整份拒收。
4. 跨集可拆：不同 `p` 或不同 `bvid` 各自成条，不合并。
5. `group_id` **不含 `reason_code`**，规则写死 `VID-{assignment_id}-{bvid}-p{p}`。

主因优先级（写死，不得调整）：

```
video_unavailable > non_video_direct_link > invalid_video_link
```

理由：`video_unavailable` 是硬失效（能不能播都成问题）；`non_video_direct_link` 是定位失效（连定位都做不到）；`invalid_video_link` 是软失效（能定位、只需纠正指向）。主因只影响人工分诊口径，不影响 K3 算法——三种码走同一套「同名同长唯一匹配」。

为什么 `group_id` 不含原因码：同一集若有双原因会生成两个 ID，下游按组聚合时一集变两组、`affected_students` 重复统计，状态机出现「同集一半 published 一半 manual_required」的不可判定态；更隐蔽的是主因与附加原因会随证据互换，ID 在两次导出之间漂移——恰好破坏「同一问题组多次导出 ID 不变」这个原始意图。

---

## 6. 会触发整份拒收的项

K3 的失败语义是**整份拒收**（`raise ValueError`），不做逐条跳过、不做自动去重。

| # | 触发条件 | 状态 |
|---|---|---|
| 1 | `schema` 不等于 `studycheck.video_repair_queue.v1` | 已实现（`md_repair.py:135`） |
| 2 | `(assignment_id, bvid, p)` 重复 | 已实现（`:170-173`），拒收行为保留，仅需把错误信息改为指认具体条目 |
| 3 | 条目不是对象 | 已实现 |
| 4 | `reason_code` 不在三值白名单 | 已实现（`:154-156`） |
| 5 | `queue_kind` 不是 `video` | **未实现，P0**；须显式报错并点名 `queue_kind` |

生产方必须在投递前自检，不能指望消费方逐条容错。**禁止把「自动去重」加进消费方**：身份唯一是生产方责任，消费方去重会掩盖 H2 聚合缺陷。

---

## 7. 时间与编码

| 对象 | 编码 | 换行 | 说明 |
|---|---|---|---|
| H2 输入清单（本契约） | UTF-8 **无 BOM** | LF | 强制。带 BOM 会让 `json.loads` 报错且指向「第 1 行第 1 列」，看起来像文件为空 |
| K3 输出对照表 CSV | UTF-8 **带 BOM**（`utf-8-sig`） | 平台默认 | **刻意如此，不是缺陷**（Excel 双击不乱码），不得据此给输入加 BOM |

- 三个时间字段（`generated_at` / `first_seen` / `last_seen`）一律 `YYYY-MM-DDTHH:MM:SS+08:00`。**禁止 `Z` 结尾**：`2026-11-30T14:30:00Z` 与 `22:30:00+08:00` 是同一时刻，但混排后人工比对错位 8 小时，`first_seen`/`last_seen` 的先后关系可能被读反。消费方遇 `Z` 须报错，不得静默按 UTC 换算。
- 单文件 ≤ 2 MB，`items` ≤ 500 条，**仅 JSON**（CSV 表达不了数组与嵌套）。
- 命名：`h2_video_repair_queue_<assignment_id>_<yyyyMMddTHHmm>_<batch>.json`。
- 禁止 Excel 另存 CSV 再转 JSON：BOM、引号转义（`""` vs `\"`）、前导零被抹、`p=5` 被当公式，四个必炸点。

---

## 8. 状态回写（反方向，K6 独占）

状态**只在服务端表** `h2_video_repair_queue.status`，条目里不得出现。

| 状态 | 含义 | 唯一允许写入方 | H2 中文三值映射 |
|---|---|---|---|
| **pending** | 入队未处理 | H2（初始） | `待修复` |
| **repairing** | 已认领修复中 | K6 | 无 |
| **staged** | 已出候选并暂存，**未下发** | 仅 K3 | **无对应——这是关键** |
| **published** | 已下发且验证通过，学生可见 | 仅 K6 | `已修复` |
| **manual_required** | 自动修复失败，转人工 | K3 / H2 人工 | `需人工` |
| **closed** | 结案 | K6 / 负责人 | 无 |

映射是**单向**的：H2 的中文枚举只用于其内部表与报表，不得写进 `status` 列；`staged` 也不得在 H2 报表里显示为「已修复」。H2 除入队写 `pending` 外不自行标记任何状态。

配套字段：`status_updated_at`、`status_updated_by`（`K3`/`K6`/`manual:<人名>`）、`new_url`（仅 `staged`/`published` 填）、`evidence_ref`（指向 K3 `result.json` 或 K6 下发凭证）、`reason_code`（K3 因 `url_mismatch` 拒绝时保留 H2 原值，内部原因不写入该列）。

合法迁移：`pending → repairing → staged → published → closed`；`pending → manual_required → repairing → staged → published`；`staged → manual_required`；`published → closed`。禁止 `pending → published`、`staged → published`（必须经 K6 下发环节）、`published → staged`（回退须走 `manual_required`）。

**`published` 三个前置条件缺一不可**：`new_url` 非空 + K6 远端校验通过 + 学生端可见性确认。**`staged` 不得对外汇报为「已修复」**，对外口径只认 `published`。

---

## 9. 变更规则

1. **字段只增不改语义。** 新增可选字段不动 v1（如 `batch_of`）；新增必填字段升 v2。
2. **改语义必须升版本号。** 命中任一条即升 v2：字段改名、字段语义变化、可选取值收窄、必填性由可选变必填、原因码白名单加值、`schema` 字符串变化。
3. **新增原因码也算破坏性变更。** 二值→三值的白名单是硬编码 `frozenset`，第四个值会直接触发「reason_code 不属于 H2 允许值」。
4. **删字段 = 升 v2。** 不留「废弃但兼容」中间态。
5. **消费方忽略未知字段。** K3 只对 `schema`、`queue_kind`、`reason_code`、`assignment_id`、`bvid`、`p` 六项强校验，其余缺失只降级不阻断；**禁止**写 `set(keys) == EXPECTED` 全等校验。
6. **11 → 15 不算破坏性变更**（定稿期扩充，v1 尚无真实清单投产）。**v1 首次投产之后**，任何必填字段的增删改一律升 v2，不得再以「还没跑顺」为由就地改。
7. **过渡期**：v2 发布时 K3 须同时接受 v1 与 v2 至少一个双周周期（`schema in {v1, v2}`），期间 v1 行为不变。

---

## 10. 实现落点

| 环节 | 位置 |
|---|---|
| 生产（H2 聚合出清单） | `02_后端/homework_web/dashboard/repair_queue.py`（**待 T-B1 新建**，随 `dashboard/tests_repair_queue.py`） |
| 字段取值来源 | `02_后端/homework_web/telemetry/models.py`（`ClientEvent.event_type` / `assignment_id` / `payload.bvid` / `payload.p` / `payload.failure_reason` / `dedup_key`）与 `telemetry/fingerprint.py`（去重与计数） |
| 消费（K3 只读） | 交接包 `mds_1130/02_相关源码/md_studio/md_repair.py`（**不在本仓库**）：`:21` 原因码白名单、`:135` `schema` 等值校验、`:158-161` `assignment_id`、`:162` `p` 的 bool 排除、`:166` `extract_bvid`、`:170-173` 重复 identity 抛错、`:69-72` `other_bvids`、`:93` 工程内 URL 反推、`:246` CSV 输出 BOM |
| 消费（K6 下发与回写） | K6 侧状态回写服务（另立契约），写回 `source.h2_table` 指定表 |
| 正式版原文 | `docs/h2_repair_queue_contract.md`（766 行，字段裁决与 §11 改码清单的唯一依据） |

---

## 11. K3 侧待改码（7 条，摘录）

| # | 项 | 优先级 | 一句话 |
|---|---|---|---|
| 1 | `old_url` 一致性断言 | **P0** | 逐字节比对 `episode["url"]`，不等则拒该条、落 `manual_required`、内部记 `url_mismatch`，**严禁按工程值静默修正** |
| 2 | 重复 identity 错误信息指认条目 | P1 | 拒收保留，错误里写出「第 7 条与第 3 条冲突」 |
| 3 | 校验 `queue_kind == "video"` | **P0** | 错误信息必须点名 `queue_kind`，不得退化为通用校验失败 |
| 4 | `other_bvids` 接入候选源池 | P1 | 功能已具备，补测试覆盖与非法 BV 的 debug 日志 |
| 5 | 逐条产出（`manual` 不阻塞其他条目） | P1 | 唯一会改变对外行为的一条，建议单独提交 |
| 6 | 正式入口删除 `synthetic_wrong_part` 后门 | **P0** | 从公开签名删 `allow_synthetic_reason_codes`，测试改 fixture |
| 7 | `uploader_missing` 显式标记 | P1 | 空串不得静默跳过，须在 `evidence` 记布尔 |

---

## 12. 与已作废草案的关键差异（供 T-B1 核对）

| 项 | 作废草案（13 字段） | 正式版（15 字段） |
|---|---|---|
| **字段数** | 13 核心（11 + old_url + duration_seconds） | **15 = 必填 14 + `other_bvids` 可选** |
| **reason_codes_extra** | 可选，K3 忽略 | **必填**，可为 `[]`，不得 `null`/省略 |
| **affected_students 下界** | ≥ 1 | **≥ 0**（0 = 仅巡检触发） |
| **group_id 规则** | 未定义，仅「H2 分组 ID」 | 写死 `VID-{assignment_id}-{bvid}-p{p}`，**不含 reason_code** |
| **时间格式** | 「带时区」 | **固定 `+08:00`，禁止 `Z`** |
| **sample_event_ids 元素** | 「指向事件表主键」 | **`dedup_key`** |
| **old_url 是否硬约束** | 列为待拍板项 | **已定为契约级硬约束 + P0 改码** |
| **queue_kind** | 仅路由建议，代码层零强制力 | **P0 硬校验，须显式报错** |
| **synthetic_wrong_part** | 靠默认参数 `False` 拦 | **删除公开参数，不留后门（P0）** |
| **多原因码** | 建议方案，待拍板 | **已裁决**：主因 + 数组、同集唯一、拒绝拆条 |
