contract_version: studycheck.assignment_version.v1

# 作业版本快照契约（`AssignmentVersion` / K6 单视频精确下发）

> 方向：**服务端 → 客户端**（下发）＋ **服务端内部**（教师端版本历史）。
> 一个 `(assignment_id, task_version)` 冻结一套完整规则；客户端凭 `task_version` 校验一致性，凭 `(bvid, p)` 定位单集。
> 用途：照 §2/§3 即可写出能被 `api_assignment_version` 直接返回的 mock。

---

## 1. 语义

`AssignmentVersion` 是**不可变的规则快照**：每次 `task_version` 变化落一行，此后无论作业怎么改，该版本的学生提交永远能对着当时的规则复核。

| 概念 | 说明 |
|---|---|
| 版本粒度 | 作业级（`task_version`），**不是**单视频级 |
| 单视频定位 | 在版本之内用 `(assignment_id, task_version, bvid, p)` 四元组定位一集 |
| 为什么不能只给视频 | 只给 `bvid/p` 会让客户端把新 URL 写进旧版本缓存，出现「规则是 v1、视频是 v2」的错位 |
| 历史可读性 | 作业关闭后仍可通过 `versions/<task_version>/` 读取旧快照 |

---

## 2. `AssignmentVersion` 字段表

| 字段名 | 类型 | 必填 | 取值域 | 产出方 | 消费方 |
|---|---|---|---|---|---|
| `id` | bigint | 否（自增） | 主键 | 服务端 | 内部引用 |
| `assignment` | FK → `Assignment` | 是 | `on_delete=CASCADE`，`related_name="versions"` | 服务端 | 版本列表、下发 |
| `task_version` | integer | 是 | ≥ 1，正整数 | 服务端（来自 `Assignment.task_version`） | 客户端缓存键、K6 |
| `rubric_version` | string(40) | 是 | 缺省 `v1` | 服务端 | 评分口径 |
| `snapshot` | object | 是 | 键集合见 §3；缺省 `{}` | 服务端 | 下发、版本 diff、恢复 |
| `change_summary` | array\<object\> | 否 | `[{"field","before","after"}]`，缺省 `[]` | 服务端（与上一版比对） | 教师端版本历史 |
| `change_reason` | string(240) | 否 | 修订说明，人写 | 教师 | 审计 |
| `created_by` | FK → User | 否 | `SET_NULL`，可为空（系统触发） | 服务端 | 审计 |
| `created_at` | datetime | 否（自增） | `auto_now_add` | 服务端 | 版本排序 |

表级约束：`UniqueConstraint(assignment, task_version)`（名 `unique_assignment_task_version`）；排序 `("-task_version", "-id")`。因此同一作业的同一版本**不可能有两行**，下发侧可以放心用「按版本号取唯一行」。

---

## 3. `snapshot` 键集合（21 键，全量冻结）

| 键 | 类型 | 必填 | 取值域 / 说明 | 下发给学生 |
|---|---|---|---|---|
| `assignment_id` | string | 是 | 作业公开编号，与 `Assignment.assignment_id` 一致 | 是 |
| `title` | string | 是 | 作业名称 | 是 |
| `school_name` | string | 是 | 学校名 | 是 |
| `audience` | string | 否 | 适用班级/对象 | 是 |
| `groups` | array\<object\> | 否 | `[{"id","name"}]`，仅 `is_active` 分组 | 是 |
| `task_version` | integer | 是 | 与模型列同值 | 是 |
| `rubric_version` | string | 是 | 与模型列同值 | 是 |
| `instructions` | string | 否 | 学习目标与要求 | 是 |
| `required_videos` | array | 是 | 必看视频列表，元素为视频标识；顺序即学生端展示顺序 | 是 |
| `min_learning_seconds` | integer | 是 | ≥ 0 | 是 |
| `self_check_pass_score` | integer | 是 | 0–100，缺省 70 | 是 |
| `fields_schema` | object | 否 | 作业字段定义 | 是 |
| `rubric` | object | 否 | 评分量表。**学生端一律置 `{}`**（含标准答案） | 否（清空） |
| `source_markdown` | string | 否 | 作业 Markdown 原文 | 是（去答案版） |
| `source_filename` | string | 否 | 原文件名 | 是（安全化） |
| `source_sha256` | string(64) | 否 | 正文摘要，空正文对应空串 | 是（按裁剪后正文重算） |
| `opens_at` | string | 否 | ISO 8601 带时区 | 是 |
| `deadline_at` | string | 否 | ISO 8601 带时区 | 是 |
| `status` | string | 是 | `draft` / `published` / `closed` | 是 |
| `priority` | integer | 是 | `20` 低 / `50` 普通 / `80` 高 / `100` 紧急 | 是 |
| `priority_label` | string | 否 | `priority` 的中文名，服务端渲染 | 是 |

快照必须**全量**：不写「只存改动字段」的最小差量，否则旧版本会随着新字段上线而解释不出当时的值。

学生端裁剪（`student_rule_snapshot`）三条硬规则：`rubric` 置空、`source_markdown` 去标准答案段、`source_filename` 走安全文件名（缺省用 `assignment_id` 兜底）。`source_sha256` 必须按裁剪后的正文重算，否则客户端完整性校验永远失败。

---

## 4. K6 单视频精确下发信封

一次下发只改一集，必须能独立回滚、独立验证。

| 字段名 | 类型 | 必填 | 取值域 | 产出方 | 消费方 |
|---|---|---|---|---|---|
| `assignment_id` | string | 是 | 与快照同值 | K6 | 客户端 |
| `task_version` | integer | 是 | 目标版本号；客户端须校验本地缓存是否相同 | K6 | 客户端（前置校验） |
| `bvid` | string | 是 | `BV` + 10 位 | K6 | 客户端 |
| `p` | integer | 是 | ≥ 1 | K6 | 客户端 |
| `old_url` | string | 是 | 与客户端当前缓存该集 URL **逐字节一致** | K6 | 客户端（比对后才落盘） |
| `new_url` | string | 是 | 新分 P URL，非空，且远端已校验可播 | K6 | 客户端（写入） |
| `duration_seconds` | integer | 是 | ≥ 0；与 `new_url` 实际时长一致 | K6 | 客户端（二次确认） |
| `patch_id` | string | 是 | 幂等键；同一 `patch_id` 重复下发只生效一次 | K6 | 客户端（去重） |
| `issued_at` | string | 是 | ISO 8601 带时区 | K6 | 审计 |

客户端应用条件（三条全中才写盘）：`task_version` 与本地缓存相等、本地该集 URL 与 `old_url` 逐字节相等、`patch_id` 未处理过。任一不满足则**丢弃补丁并整包重取**，绝不做「尽力对齐」。

---

## 5. 端点

| 方法 | 路径 | 参数 | 返回 |
|---|---|---|---|
| GET | `/api/assignments/` | `student_id`（必填）、`school_name`（可选） | `{student_id, assignments: [快照...]}`；仅返回已发布、在范围内、且未过期的作业 |
| GET | `/api/assignments/<assignment_id>/` | `student_id`（必填）、`school_name`（可选） | 单个快照；不在范围/未发布/已关闭 → `404 assignment_not_found` |
| GET | `/api/assignments/<assignment_id>/versions/<task_version>/` | 同上 | 指定版本快照；**作业关闭后仍可读**；版本不存在 → `404 unknown_version` |
| GET | `/teacher/api/assignments/<pk>/versions` | 教师/管理员 | 版本列表（含 `change_summary`） |
| POST | `/teacher/api/assignments/<pk>/versions/<task_version>/restore` | 教师/管理员 | 把旧版本发布为**新版本**，不改写历史 |

错误体统一 `{"error": {"code", "message"}}`；学生端接口 `student_id` 缺失返回 400 `missing_student_id`。下发响应必须 `ensure_ascii=False`（中文不转义），否则大作业体积翻倍触发客户端 30 秒超时。

---

## 6. 版本推进规则

| 触发 | 效果 |
|---|---|
| 向导保存 / 发布 / 恢复 | `Assignment.task_version += 1`，随后落一行新快照（幂等：同版本已存在且内容一致则早退） |
| 只改身份字段（标题、学校、对象、状态、优先级） | 仍刷新快照，但**不重算** `change_summary`，避免「状态 draft→published」淹没真正的规则差异 |
| 恢复旧版本 | 写入**新** `task_version`，旧行不动；旧提交仍指向旧快照 |
| 同一版本重复发布 | 命中已有行则按现值刷新（含 `snapshot`），已一致则完全不动 |

恢复时**不回滚**的字段：`title` / `school_name` / `audience` / `status` / `priority`——恢复规则不该顺手改作业名或重新发布；但新快照里这几个键必须写线上真实值，否则出现「快照 A、作业 B」的错位。

---

## 7. 变更规则

1. **字段只增不改语义。** `snapshot` 新增键必须可选且客户端能忽略；旧客户端读新快照不得报错（当前实现是整字典透传，天然兼容）。
2. **改语义必须升版本号。** 命中任一条即升下一个契约版本：`snapshot` 键改名、键语义变化、`required_videos` 元素结构变化、`task_version` 语义变化（如从作业级改为视频级）、裁剪规则变化（哪些字段对学生可见）。
3. **数据侧版本与契约侧版本是两层。** `task_version` 是数据版本，随每次作业修改递增；本文首行的契约版本只在接口结构变化时升。二者禁止互相顶替。
4. **删键 = 升版。** 不清留「废弃但保留」的键，避免消费方读到 `null` 与「不存在」两态。
5. **消费方忽略未知键。** 客户端不得对快照做全等键集校验；新键一律丢弃。
6. **不回写历史。** 任何变更都只能新增行，禁止 `UPDATE` 已有 `snapshot`（唯一例外：同 `task_version` 重复发布时的幂等刷新，见 §6）。

---

## 8. 实现落点

| 环节 | 文件 |
|---|---|
| 模型 | `02_后端/homework_web/dashboard/models.py:300`（`AssignmentVersion`）；`Assignment` 规则字段同文件 `:143` 起 |
| 快照构造 | `02_后端/homework_web/dashboard/views/common.py:97`（`_rule_snapshot`，21 键的唯一产出点）、`:135`（`_ensure_assignment_snapshot`，幂等落库） |
| 键集合守卫 | `02_后端/homework_web/dashboard/versions.py:70`（`RULE_SNAPSHOT_KEYS`）；`tests_p2_versions.SnapshotKeyGuardTests` 做集合相等断言，改键即红 |
| 版本历史 | 同文件 `versions.py`（diff / 提交人数 / restore / `change_summary`） |
| 学生端裁剪 | `02_后端/homework_web/dashboard/student_view.py:106`（`student_rule_snapshot`） |
| 下发接口 | `02_后端/homework_web/dashboard/views/api.py:501`（`_assignment_public_dict`）、`:542`（`api_assignment_detail`）、`:561`（`api_assignment_version`） |
| 路由 | `02_后端/homework_web/dashboard/urls.py:38-40`（学生端）、`:64-76`（教师端版本历史与恢复） |
| 迁移 | `02_后端/homework_web/dashboard/migrations/0003_assignment_delivery.py`（建表 + 回填 `assignment_id`） |
| K6 单视频下发 | 尚未在本仓库落地；`required_videos` 的元素结构（当前为字符串标识）需在 K6 落地时固化为 §4 的可定位形态 |

---

## 9. 未决项

1. `required_videos` 的元素结构未定：当前代码与测试把它当**字符串标识列表**（`["video-1"]`），不含 `bvid/p/url`。K6 单视频下发要求四元定位，需负责人拍板是「元素升级为对象」还是「另建视频表以标识关联」。在此之前 §4 信封按外部补丁处理，不改快照结构。
2. 版本列表的「提交人数」口径按记录创建时间落在版本生效区间归属（`review_results` 无 `task_version` 列），不是精确归属；对外展示必须带 `basis` 说明。
3. 学生端是否需要读 `change_summary`：当前仅教师端可见，学生端无此字段，若将来放开属新增可选键，不升版。
