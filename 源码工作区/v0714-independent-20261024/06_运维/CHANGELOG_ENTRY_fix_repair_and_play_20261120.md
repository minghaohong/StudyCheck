## 2026-11-20 — 数据体检口径 / 一键修复落盘 / 下载后接播放（0.12.0）

学生原话：「修复不好，还有就是，下载完后容易卡不显示播放学习，显示还是在线学习」。

### 一、数据体检把「缓存空着」当成「片长丢了」（281 条假异常）

- **改前**：`learning/self_repair.py::_check_durations` 只读进度卡上的
  `video_duration_seconds` / `declared_seconds` / `declared_video_duration_seconds`。
  0.11.x 之后片长的权威来源是 `task_config.video_tasks[].video_duration_seconds`，
  进度卡上那份是**缓存**，常年是空的 —— 于是「配置里 84 条片长齐全」的主课程
  被整门判成「一集都没有片长」。
- **改后**：`_known_duration()` 按可信度回落：课程配置声明（按 url 查）→ 卡上声明 →
  卡上 `video_duration_seconds`。体检口径与卡片上的「片长未知」标签
  （`web_desktop/state.py` 的 `duration_missing`）就此统一。
- **不合规的计数一并去掉**：`no_video` 卡、没有 url 的卡不再计入「没有片长」——
  它们根本没有片长这个概念，算进来只会把数字撑大（报告里 `not_applicable` 的要求）。
  同一门课里按 `(course_key, video_id)` 去重，一集不会因为多层数据被数三道。
- **刻意不读 `watch_summary.duration_seconds`**：那是观看记录的分母，撑不起播放门槛；
  拿它当片长，体检会说「没事」而门槛照样回退 20 分钟。它归 `_check_dirty_watch` 管。

### 二、一键修复「修了等于没修」（两条独立原因）

1. **修的是拷贝**：`repair()` 收尾用 `progress_io.save_progress(progress)` 整份落盘，
   而 `fix_durations` 老实现调 `duration_backfill.backfill_course_progress()`——
   那个函数自己再 load 一份进度、存盘。两边各写各的，收尾那次保存拿的是**修复前快照**，
   刚补好的片长当场被覆盖。改为就地改 `repair` 手上这份 `courses` 里的卡
   （`_iter_item_pairs()` 取真身，不是 `_iter_items()` 的拷贝），只在收尾统一落盘一次。
2. **没下载就一个都补不上**：老实现只探本地媒体文件，`filled == 0` 时界面说的还是
   「修复完成」。现在消息明确区分「补上 N 个」「一个都没补上、因为 N 个视频还没有本地
   文件，先下载再体检」。

顺带补上可观测性：`repair()` 返回 `summary.before` / `summary.after`（逐项异常数），
顶层消息带「视频片长 281 → 0」这类差异串 —— 学生才能判断是真修好了还是原地打转。

### 三、下载完还显示「在线学习」（新增体检项 + 链路修复）

- **新增体检项 `download_unrecognized`（「已下载但未登记的视频」）**：文件已经在本地，
  但进度卡的 `files` / `task_dir` 指向上一台机器、上一个数据目录的绝对路径
  （换盘 / 换安装位置 / 搬过数据目录之后最常见）。判定「能不能播」只看这两个字段，
  于是卡片永远显示「在线学习 / 先下载这条」。修复 = 按课程目录重建
  `video_service.learning_task_dir()` 找到真实文件，把 `files` / `task_dir` 登记回卡片。
- **`download_course_item()` 不再把「跳过」当成功**：skip 行（在线播放 / 作品失效 /
  图文作品）可以不带 `error`，老代码 `ok_row = 第一个没有 error 的行` 把它当成功，
  界面报「已下载，可以开始学习了」，而卡片还是「在线学习」→ 学生再点一次又重新
  下载一遍。现在只有真的产出 `files` 才算成功，并返回 `downloaded_count` / `skipped`。
  同一处还修了 `video_path`：老代码读 `row["file"] / row["path"]`，这两个字段根本不存在。
- **前端下载完直接接播放**：`openCourseItem()` 下完就 `return`，播放器永远不出来。
  现在下载成功后重新读一次状态，能播就直接打开播放页；不能播就明说「视频还没就绪」。

### 四、播放门槛读不到配置里的片长

`desktop/playback_controller.py` 的 `resolve_required_seconds()` /
`resolve_watch_duration_seconds()` 只读卡上的 `video_duration_seconds`。片长只写在
课程配置里的课（正是上面那门 84 集的课），门槛会算成「片长未知」→ 退回课程下限。
现在两者都回落 `declared_seconds`（课程视图已经算好的那一份），门槛恢复按真实片长算。

### 四·补：片长只认下载下来的文件，永不拿 20 分钟兜底（学生 11-20 追加要求）

学生原话：「无论什么时候都不要二十分钟去兜底，我要他们真正的读取下载下来的视频的
时长，然后反补学习时长」。

- 新增 `learning/duration_backfill.py::ensure_item_duration()`：打开一条视频时，若卡上
  没有片长，就**现场读那条下载下来的文件**（ffprobe），读到立即反补到进度卡 +
  `task_config.video_tasks`，下次打开不再探、体检里的「片长缺失」同步归零。
- 读不出来就返回 **0**，调用方按「未知」处理并把选择权交回学生（去下载 / 重新导入）；
  **没有任何路径会返回 1200**。`actions.open_course_item()` 拿到值后同时写
  `declared_seconds`，播放页与权威计时器的门槛立刻按真实片长算。
- 全库复查：`grep "or 1200"` 已无命中；`LEGACY_FALLBACK_SECONDS = 1200` 只剩一个用途
  ——**识别**历史脏值（`_check_dirty_watch` / `_real_duration` 的排除上界），不再参与任何计算。
  作答窗口（`answer_window_seconds`，老师可声明、默认 20 分钟）是另一个概念，继续保留，
  但它永远不会被当成观看门槛。
- 测试：`test_duration_backfill_and_reparse.py` +3（读文件反补并落盘 / 探不到返回 0 而不是
  1200 / 已有声明不覆盖且不再探盘）。

### 五、第 63 条「一直在下」：下载失败必须计数，到上限就停下（谢尧明 / 汤锵华）

学生原话：「视频第 63 条下载一直不成功」「视频下完之后，突然给我跳到 63，一直在下」。

- **根因**：`video_service.pending_download_items()` 只按「有没有本地文件」挑待下载项。
  失败不计数 → 每批都会把同一条重新挑中 → 整批永远结束不了；界面上的表现就是
  「跳到第 63 条，一直在下」。
- **计数落盘**：`workflows/download_video.py::record_learning_download_results()`
  在「有 error 且没产出文件」时把 `download_failed_attempts` +1，并记
  `download_last_error` / `download_last_failed_at`；成功一次就清零（偶发网络问题
  不该永久挂着）。
- **到上限就不再自动重挑**：`MAX_AUTO_DOWNLOAD_ATTEMPTS = 3`，新增
  `is_exhausted_download_attempt()`，`pending_download_items()` 自动跳过这些卡。
  **人工点击不受限**：`download_course_item()` 发现该卡已到上限时按
  `force_redownload=True` 放行 —— 死循环是自动批处理的问题，不是学生的问题。
- **视图必须带这三个字段**：`workflows/course_view.py::_build_course_view()` 是白名单，
  挑待下载项拿到的正是这份视图。不把 `download_failed_attempts` / `download_last_error`
  透出来，上面那套判定在生产里永远不会触发（第一版就踩了）。
- **体检点名**：新增 `download_repeated_failure`（「反复下载失败的视频」，`KIND_MANUAL`）——
  换链接 / 换网络，机器修不了，但必须让学生知道卡在哪一条。
- **界面**：批次结果新增 `failure_summary`（可重试 / 已到上限分堆）与 `paused_failed_count`，
  下载完成提示补一句「其中 N 个已经连续失败多次，自动重试已暂停，需要换链接或联系老师」；
  整批没有可下项时，`suggestion` 直接说明「这 N 个是已暂停的那些」。

### 六、部分视频无法观看：0 字节空壳不能算「已下载」（刘家志）

- **根因**：`existing_local_files_for_item()` 只判 `path.is_file()`。下载被打断
  （断网 / 磁盘满 / 进程被杀）会留下 0 字节的 mp4 —— 它被当成「已下载」，
  这条视频永远跳过下载，点开又播不出来。
- **改法**：新增 `is_non_empty_media_file()`，0 字节一律当「没有」→ 下载会重新拉一遍；
  新增体检项 `unplayable_media`（「打不开的视频文件」）点名这些卡，
  修复只清掉 `files` 坏登记（**不删学生磁盘上的文件**），下一次下载原地覆盖空壳。
- 复检归零：清掉登记后这条不再算「已下载但打不开」，卡片回到「先下载这条」。

### 七、测试

- `03_前端/tests/test_self_repair_and_version_takeover.py` +9：配置声明算有效、
  无视频/无链接不计入、修复补片长后**必须落盘且复检为 0**（守住上面第 1 条覆盖 bug）、
  补不上时明确说原因、已下载未登记能被发现并登记、下载上限判定、待下载项跳过已到上限的卡、
  失败计数逐次落盘并在成功后清零、失败分堆、体检点名反复失败的卡、0 字节不算已下载、
  空壳视频被点名并被清登记。
- `03_前端/tests/test_online_vs_download_and_audio.py` +3：skip 行不算成功、
  真下到文件时回真实路径、已到上限的卡在手点下载时仍放行。
- `03_前端/tests/test_duration_backfill_and_reparse.py` +3：真实片长反补三条。
- 体检项总数 9 → 12（新增 `download_unrecognized`、`unplayable_media`、
  `download_repeated_failure`），计数断言收敛成一个常量 `SCAN_CHECK_COUNT`。
- 回归：客户端 **191 passed**、历史验收全套见下。

