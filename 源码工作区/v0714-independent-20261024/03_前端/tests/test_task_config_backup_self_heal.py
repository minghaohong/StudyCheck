"""正式 task_config 缺失时，从匹配的自动备份自愈（P08）。

背景（2026-12-03 连梓浩 STM32，第三次出现）：重新解析流程先把旧配置改名成
``*.bak-时间戳`` 再写新配置，新配置没落下来就只剩备份；播放页走的
``runtime_context.load_task_config`` 只查正式文件与 sidecar、没有自愈，
直接报「缺少当前 md 对应的有效 task_config.json」。
另一条加载器（``progress_store._load_task_config``）早有同款恢复，但只服务
作业保存链路，播放页走不到。

本文件只测 ``load_task_config`` 这一条 choke point：正式文件与 sidecar 都
不存在时才尝试恢复；恢复成功返回配置、原备份保留；无匹配备份或不匹配时
保持原来的 FileNotFoundError 不变。
"""

import hashlib
import json

import pytest

from learning import progress_store
from services import video_service
from storage import runtime_utils, submission_store
from workflows import course_view, runtime_context

MD_TEXT = """# 26级电子 STM32 板载开发学习任务

### Day01

S01 / 上电状态灯
板载任务｜S01｜00:04:08｜呦呦物联
https://www.douyin.com/video/7674453311713529139
1. 指出本板用户 LED 的引脚和高/低有效依据。

V001 / 配套视频：STM32 基础入门 day01
学习视频｜V001｜00:09:03｜硅崽崽乐园
https://www.douyin.com/video/7633086428796694257
1. 创建工程前应先确认哪三个板卡或开发环境信息？
"""


class _FakeLog:
    """只记调用，不写真实日志文件（避免测试污染工作区 user_data/logs）。"""

    def __init__(self):
        self.records = []

    def info(self, message, *args):
        self.records.append(("info", message % args if args else message))

    def warning(self, message, *args):
        self.records.append(("warning", message % args if args else message))

    def has(self, level, needle):
        return any(lv == level and needle in text for lv, text in self.records)


def _video_tasks():
    return [
        {"video_id": "S01", "title": "上电状态灯", "url": "https://www.douyin.com/video/7674453311713529139"},
        {"video_id": "V001", "title": "STM32 基础入门 day01", "url": "https://www.douyin.com/video/7633086428796694257"},
    ]


@pytest.fixture
def _env(tmp_path, monkeypatch):
    config_dir = tmp_path / "learning_task_configs"
    downloads = tmp_path / "downloads"
    config_dir.mkdir(parents=True, exist_ok=True)
    downloads.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", downloads)
    # 链路测试还会走到 progress_store / course_view 的同名常量（它们在各自模块
    # import 时就从 path_context 抄了一份，改 runtime_context 的那份够不到）；
    # 一起指到临时目录，测试才不会读写真实 user_data。
    monkeypatch.setattr(progress_store, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", tmp_path / "learning_progress.json")
    monkeypatch.setattr(course_view, "LEARNING_PROGRESS_PATH", tmp_path / "learning_progress.json")
    fake_log = _FakeLog()
    # raising=False：未修复的树上 runtime_context 还没有 log 属性，
    # fail-before 对照也要能跑（那时它根本不会被调用）。
    monkeypatch.setattr(runtime_context, "log", fake_log, raising=False)
    md = tmp_path / "stm32.md"
    md.write_text(MD_TEXT, encoding="utf-8")
    canonical = config_dir / (
        f"{runtime_utils.learning_course_key(md)}_{runtime_context.LEARNING_TASK_CONFIG_NAME}"
    )
    return {
        "config_dir": config_dir,
        "downloads": downloads,
        "md": md,
        "canonical": canonical,
        "log": fake_log,
    }


def _config_payload(env, *, tasks=None, policy=None, generated_by="codex", content_key=None, md_path=None):
    return {
        "source_policy": policy or runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
        "generated_by": generated_by,
        "source_content_key": content_key
        or runtime_utils.learning_course_content_key(env["md"], submission_store.file_sha256),
        "source_markdown_path": str(md_path or env["md"]),
        "video_tasks": _video_tasks() if tasks is None else tasks,
    }


def _write_backup(env, payload, stamp="2026-12-02-175958"):
    backup = env["canonical"].with_name(env["canonical"].name + f".bak-{stamp}")
    backup.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return backup


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_missing_config_restores_from_matching_backup(_env):
    """复现：正式配置缺失、有匹配备份 → 自动恢复，任务页能加载。"""
    env = _env
    backup = _write_backup(env, _config_payload(env))
    backup_sha_before = _sha(backup)
    assert not env["canonical"].exists()

    config = runtime_context.load_task_config(env["md"])

    assert [t["video_id"] for t in config["video_tasks"]] == ["S01", "V001"]
    # 原备份保留不覆盖、内容不变；恢复出的是逐字节一致的副本。
    assert backup.exists()
    assert _sha(backup) == backup_sha_before
    assert env["canonical"].exists()
    assert _sha(env["canonical"]) == backup_sha_before
    assert env["log"].has("info", "已从自动备份恢复")


def test_no_backup_still_raises_missing_config(_env):
    """反例：无任何备份 → 保持原报错行为不变。"""
    env = _env
    with pytest.raises(FileNotFoundError, match="缺少当前 md 对应的有效 task_config.json"):
        runtime_context.load_task_config(env["md"])
    assert not env["canonical"].exists()
    assert env["log"].has("info", "无匹配自动备份")


def test_mismatched_backup_not_restored(_env):
    """反例：备份属于另一份 md（内容标识不同）→ 不恢复、原报错。"""
    env = _env
    other_md = env["md"].parent / "other.md"
    other_md.write_text("# 另一门课\n", encoding="utf-8")
    other_key = runtime_utils.learning_course_content_key(other_md, submission_store.file_sha256)
    backup = _write_backup(env, _config_payload(env, content_key=other_key))
    backup_sha_before = _sha(backup)

    with pytest.raises(FileNotFoundError, match="缺少当前 md 对应的有效 task_config.json"):
        runtime_context.load_task_config(env["md"])
    assert not env["canonical"].exists()
    assert _sha(backup) == backup_sha_before


def test_corrupt_newest_backup_skipped_then_older_valid_restored(_env):
    """反例+恢复：最新的备份是坏 JSON → 跳过它、用更旧的有效备份恢复。"""
    env = _env
    good = _write_backup(env, _config_payload(env), stamp="2026-12-02-175958")
    bad = _write_backup(env, None, stamp="2026-12-03-090000")
    bad.write_text("{not json", encoding="utf-8")
    good_sha = _sha(good)

    config = runtime_context.load_task_config(env["md"])

    assert len(config["video_tasks"]) == 2
    assert _sha(env["canonical"]) == good_sha
    assert bad.read_text(encoding="utf-8") == "{not json"
    assert env["log"].has("info", "解析失败")


def test_backup_without_video_tasks_not_restored(_env):
    """反例：备份能解析、标识也匹配，但 video_tasks 为空 → 不恢复。"""
    env = _env
    _write_backup(env, _config_payload(env, tasks=[]))

    with pytest.raises(FileNotFoundError, match="缺少当前 md 对应的有效 task_config.json"):
        runtime_context.load_task_config(env["md"])
    assert not env["canonical"].exists()


def test_wrong_policy_backup_not_restored(_env):
    """反例：备份 source_policy 不是当前策略 → 不恢复。"""
    env = _env
    _write_backup(env, _config_payload(env, policy="md-codex-explicit-v2"))

    with pytest.raises(FileNotFoundError, match="缺少当前 md 对应的有效 task_config.json"):
        runtime_context.load_task_config(env["md"])
    assert not env["canonical"].exists()


def test_existing_config_returned_untouched_despite_backup(_env):
    """正常场景：正式配置还在 → 直接返回，不碰备份、也不重写正式文件。"""
    env = _env
    payload = _config_payload(env)
    env["canonical"].write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    canonical_sha_before = _sha(env["canonical"])
    backup = _write_backup(env, _config_payload(env), stamp="2026-12-02-175958")
    backup_sha_before = _sha(backup)

    config = runtime_context.load_task_config(env["md"])

    assert len(config["video_tasks"]) == 2
    assert _sha(env["canonical"]) == canonical_sha_before
    assert _sha(backup) == backup_sha_before
    assert not env["log"].has("info", "已从自动备份恢复")


def test_sidecar_used_without_restore(_env):
    """正常场景：正式文件缺失但 sidecar 有效 → 走 sidecar，不触发恢复。"""
    env = _env
    from learning import task_store

    ctx = runtime_context.task_store_context()
    sidecar = task_store.task_config_sidecar_path_for_markdown(ctx, env["md"])
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text(
        json.dumps(_config_payload(env), ensure_ascii=False), encoding="utf-8"
    )
    _write_backup(env, _config_payload(env))

    config = runtime_context.load_task_config(env["md"])

    assert len(config["video_tasks"]) == 2
    assert not env["canonical"].exists()
    assert not env["log"].has("info", "已从自动备份恢复")


def test_moved_md_with_same_content_still_restores(_env):
    """md 挪了位置但正文相同（备份记的旧路径仍指向同内容文件）→ 恢复。"""
    env = _env
    moved = env["md"].parent / "elsewhere" / "stm32.md"
    moved.parent.mkdir(parents=True, exist_ok=True)
    moved.write_bytes(env["md"].read_bytes())
    backup = _write_backup(env, _config_payload(env, md_path=moved))
    backup_sha_before = _sha(backup)

    config = runtime_context.load_task_config(env["md"])

    assert len(config["video_tasks"]) == 2
    assert _sha(env["canonical"]) == backup_sha_before


def test_backup_pointing_at_different_md_content_not_restored(_env):
    """反例：备份记的 md 路径指向内容不同的文件 → 不恢复。"""
    env = _env
    other_md = env["md"].parent / "other.md"
    other_md.write_text("# 完全不同的课\n", encoding="utf-8")
    _write_backup(env, _config_payload(env, md_path=other_md))

    with pytest.raises(FileNotFoundError, match="缺少当前 md 对应的有效 task_config.json"):
        runtime_context.load_task_config(env["md"])
    assert not env["canonical"].exists()


def test_task_center_course_load_heals_missing_config(_env):
    """业务链路（可区分 P08）：课程任务页的直接入口 get_learning_course。

    与播放页不同，这里不先经过 ``progress_store`` 的作业链路：
    ``_course_from_progress`` 查不到课程 → 直接调
    ``runtime_context.load_task_config``。未修复时这里直接抛
    FileNotFoundError；修复后应自愈、返回含视频任务的课程。
    """
    from workflows import course_view

    env = _env
    _write_backup(env, _config_payload(env))
    assert not env["canonical"].exists()

    course = course_view.get_learning_course(env["md"], sync=False)

    assert len(course.get("items", [])) == 2
    assert env["canonical"].exists()
    assert env["log"].has("info", "已从自动备份恢复")


def test_playback_page_context_heals_missing_config(_env):
    """业务链路（症状 guard，不区分 P08）：播放页真实入口 build_page_context。

    这正是连梓浩看到「播放页暂时无法加载」的调用点：
    ``playback_http_service._send_player`` → ``render_player_page`` →
    ``build_page_context`` 第 27 行 ``runtime_context.load_task_config``。
    注意：本入口先调 ``load_video_homework``，会先走
    ``progress_store`` 那条已有的恢复（ddbcbe2），所以在 HEAD 上
    即使没有 P08 它也能建成——本用例只锁定「播放页能加载」这个用户可见
    结果，不用于证明 P08；证明 P08 的是上面 10 个直接用例与
    ``test_task_center_course_load_heals_missing_config``。
    """
    from workflows import playback_page

    env = _env
    _write_backup(env, _config_payload(env))
    assert not env["canonical"].exists()

    page = playback_page.build_page_context(
        "token",
        {"markdown_path": str(env["md"]), "video_id": "S01", "title": "上电状态灯"},
    )

    assert "上电状态灯" in page["title"]
    assert env["canonical"].exists()


def test_playback_page_context_fails_without_backup(_env):
    """业务链路反例：无匹配备份时，播放页仍按原样报错（不伪装成功）。"""
    from workflows import playback_page

    env = _env
    with pytest.raises(FileNotFoundError, match="缺少当前 md 对应的有效 task_config.json"):
        playback_page.build_page_context(
            "token",
            {"markdown_path": str(env["md"]), "video_id": "S01", "title": "上电状态灯"},
        )
    assert not env["canonical"].exists()
