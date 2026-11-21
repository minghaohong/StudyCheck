"""后台自动更新：静默检查 → 后台下载预热 → 下次启动生效。

为什么要这一层
--------------
现有的 `workflows/update_check.py`（拉清单）和 `web_desktop/actions.prepare_hot_update`
（下载→校验→解压→登记→自检→写 pending）都是**用户点按钮、前台弹窗**的流程。
学生不点，就永远停在旧版本 —— 现场大量「还是老版本」的投诉都是这么来的。

这一层只做调度：什么时候查、要不要下载、失败怎么退避，以及把状态落盘给界面看。

四条原则（都写成测试）
----------------------
1. **不打扰**：不弹窗、不打断任何当前操作；下载在后台线程，失败只写状态不提示。
2. **不重复**：进程内单飞（复用 `services/single_flight.py`）；同一个版本连续失败 3 次就放弃，
   直到清单里的版本号变化再试——避免坏包被无限重下。下载本身的互斥不在这里：
   手动更新与后台自动更新共用同一把锁（`web_desktop.actions` 里的
   `HOT_UPDATE_FLIGHT_KEY = "hot-update"`），因为两条路径最终都调同一个
   `actions.prepare_hot_update`，锁就放在那个唯一的下载入口里；这里不要再包
   一层同 key 的单飞——同 key 嵌套调用会自己等自己（死锁）。
3. **不改现状**：这里只写 `pending.json`（由 `prepare_hot_update` 完成），**绝不 activate**。
   真正生效发生在**下次启动**，由 `update.version_manager.startup_plan` + `client_launcher` 完成。
4. **可解释**：状态落在 `user_data/update_state.json`，排障时能回答"为什么没更新"。

谁调我 / 我不做什么
-------------------
- 由 `web_desktop_app.main()` 在启动后台服务时调 `start_background_worker()`，本身幂等；
- 不实现下载与解压（复用现有 `prepare_hot_update`），不实现启动激活（复用 `startup_plan`）；
- 不弹 UI：界面读状态文件自己决定显示什么；
- 只支持**热更新**（清单里有便携包）。清单只有安装包时标记 `manual`，交回人工安装。

用法
----
    auto_updater.start_background_worker()          # 启动时调一次即可（内部幂等）
    state = auto_updater.load_state()               # 界面用
    auto_updater.describe(state)                    # "v0.11.5 已下载，下次启动自动更新"
    STUDYCHECK_AUTO_UPDATE=0                        # 环境变量可整体关掉（测试/排障用）
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from services.single_flight import SingleFlight
from storage import path_context

__all__ = [
    "DEFAULT_INTERVAL_HOURS",
    "DEFAULT_RETRY_MINUTES",
    "MAX_FAILED_ATTEMPTS",
    "STATE_FILENAME",
    "describe",
    "load_state",
    "run_once",
    "save_state",
    "should_check",
    "start_background_worker",
    "state_path",
]

STATE_FILENAME = "update_state.json"
DEFAULT_INTERVAL_HOURS = 6.0
DEFAULT_RETRY_MINUTES = 30.0
MAX_FAILED_ATTEMPTS = 3
STARTUP_DELAY_SECONDS = 25.0
ENV_DISABLE = "STUDYCHECK_AUTO_UPDATE"

# 阶段：idle 未查 / checking 查清单 / up_to_date 已最新 / ready 已下载待生效 /
# manual 需手动装 / failed 本轮失败 / gave_up 同版本放弃
STAGE_IDLE = "idle"
STAGE_CHECKING = "checking"
STAGE_UP_TO_DATE = "up_to_date"
STAGE_READY = "ready"
STAGE_MANUAL = "manual"
STAGE_FAILED = "failed"
STAGE_GAVE_UP = "gave_up"

_FLIGHT = SingleFlight()
_WORKER_LOCK = threading.Lock()
_WORKER_STARTED = False


def state_path(user_data_dir: Path | str | None = None) -> Path:
    """状态文件位置；默认放在 user_data 下（与版本目录无关，换版本也不丢）。"""
    root = Path(user_data_dir) if user_data_dir else Path(path_context.USER_DATA_DIR)
    return root / STATE_FILENAME


def _empty_state() -> dict[str, Any]:
    return {
        "schema": 1,
        "stage": STAGE_IDLE,
        "current_version": "",
        "ready_version": "",
        "failed_version": "",
        "failures": 0,
        "checked_ts": 0.0,
        "ready_ts": 0.0,
        "next_check_ts": 0.0,
        "message": "",
    }


def load_state(user_data_dir: Path | str | None = None) -> dict[str, Any]:
    """读状态；文件缺失或损坏一律回到空状态（不能因为一个坏 json 让启动流程出错）。"""
    target = state_path(user_data_dir)
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty_state()
    if not isinstance(payload, dict):
        return _empty_state()
    state = _empty_state()
    state.update({key: payload[key] for key in state if key in payload})
    if state["stage"] not in {
        STAGE_IDLE, STAGE_CHECKING, STAGE_UP_TO_DATE, STAGE_READY,
        STAGE_MANUAL, STAGE_FAILED, STAGE_GAVE_UP,
    }:
        state["stage"] = STAGE_IDLE
    return state


def save_state(state: dict[str, Any], user_data_dir: Path | str | None = None) -> None:
    """原子写：先写 .tmp 再 os.replace，断电只会留旧状态或新状态。"""
    target = state_path(user_data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, target)


def should_check(
    state: dict[str, Any],
    *,
    now: float | None = None,
    interval_hours: float = DEFAULT_INTERVAL_HOURS,
) -> tuple[bool, str]:
    """现在该不该查一次。返回 ``(要不要查, 原因)``，原因只用于日志。"""
    moment = time.time() if now is None else float(now)
    # next_check_ts 是"下一次允许检查的时刻"，已经涵盖了正常间隔与失败退避两种情况；
    # 有它就只认它，否则会出现「失败后想 30 分钟重试、却被 6 小时间隔挡住」。
    next_check = float(state.get("next_check_ts") or 0)
    if next_check:
        if moment < next_check:
            return False, "还没到下次检查时间"
        return True, ""
    checked = float(state.get("checked_ts") or 0)
    if checked and interval_hours > 0 and moment - checked < interval_hours * 3600:
        return False, "本轮检查间隔未到"
    return True, ""


def describe(state: dict[str, Any]) -> str:
    """给界面/日志的一句话。所有分支都要能回答"现在是什么情况"。"""
    stage = str(state.get("stage") or STAGE_IDLE)
    current = str(state.get("current_version") or "")
    ready = str(state.get("ready_version") or "")
    if stage == STAGE_READY:
        return f"新版本 {ready} 已下载好，下次启动自动更新。"
    if stage == STAGE_GAVE_UP:
        return f"{state.get('failed_version') or ''} 连续 {MAX_FAILED_ATTEMPTS} 次下载失败，已暂停；等清单出新版本再试。"
    if stage == STAGE_FAILED:
        return f"更新下载失败（{state.get('failures', 0)}/{MAX_FAILED_ATTEMPTS}）：{state.get('message') or '网络不稳定'}"
    if stage == STAGE_MANUAL:
        return "有新版本，但没有便携更新包，需要手动安装。"
    if stage == STAGE_UP_TO_DATE:
        return f"已是最新版本 {current}。"
    if stage == STAGE_CHECKING:
        return "正在检查更新…"
    return "尚未检查更新。"


def _field(manifest: Any, name: str, default: Any = "") -> Any:
    """清单既可能是 dataclass 也可能是 dict，统一取字段。"""
    if isinstance(manifest, dict):
        return manifest.get(name, default)
    return getattr(manifest, name, default)


def run_once(
    *,
    current_version: str,
    fetch_manifest: Callable[[], Any],
    prepare: Callable[[Any], Any],
    pending_version: Callable[[], str] | None = None,
    now: float | None = None,
    user_data_dir: Path | str | None = None,
    interval_hours: float = DEFAULT_INTERVAL_HOURS,
    retry_minutes: float = DEFAULT_RETRY_MINUTES,
) -> dict[str, Any]:
    """跑一轮：查清单 → 判断要不要下载 → 交给 ``prepare`` 预置 → 落状态。

    任何异常都收敛成状态，不往外抛——它跑在后台线程里，抛出去只会静默死掉。
    """
    moment = time.time() if now is None else float(now)
    state = load_state(user_data_dir)
    state["current_version"] = current_version

    ok, reason = should_check(state, now=moment, interval_hours=interval_hours)
    if not ok:
        state["message"] = reason
        return state

    state["stage"] = STAGE_CHECKING
    state["checked_ts"] = moment
    state["message"] = ""
    save_state(state, user_data_dir)

    try:
        manifest = fetch_manifest()
    except Exception as exc:  # noqa: BLE001 - 后台任务，失败只记状态
        state["stage"] = STAGE_FAILED
        state["failures"] = int(state.get("failures") or 0) + 1
        state["message"] = f"检查更新失败：{exc}"
        state["next_check_ts"] = moment + max(60.0, retry_minutes * 60)
        save_state(state, user_data_dir)
        return state

    remote = str(_field(manifest, "remote_version") or "").strip()
    newer = _field(manifest, "newer", False)
    state["next_check_ts"] = moment + interval_hours * 3600

    # 清单里的 newer 已经是「远端 > 当前」的结论（workflows.update_check 算的），
    # 这里只信它，不再自己比版本号——两处比法不一致会出现"清单说新、客户端说不新"。
    if not remote or newer is False or str(newer).strip().lower() in {"false", "0", ""}:
        state["stage"] = STAGE_UP_TO_DATE
        state["message"] = ""
        save_state(state, user_data_dir)
        return state

    if not bool(_field(manifest, "hot_update_ready", False)):
        state["stage"] = STAGE_MANUAL
        state["message"] = "清单没有便携更新包"
        save_state(state, user_data_dir)
        return state

    # 同版本已经连续失败到上限：等清单换版本再说，别反复下坏包。
    if state.get("failed_version") == remote and int(state.get("failures") or 0) >= MAX_FAILED_ATTEMPTS:
        state["stage"] = STAGE_GAVE_UP
        save_state(state, user_data_dir)
        return state

    if pending_version is not None:
        try:
            already = str(pending_version() or "").strip()
        except Exception:  # noqa: BLE001 - 读 pending 失败不影响继续
            already = ""
        if already and already == remote:
            state["stage"] = STAGE_READY
            state["ready_version"] = remote
            state["ready_ts"] = float(state.get("ready_ts") or moment)
            state["message"] = "上次已经下载完成"
            save_state(state, user_data_dir)
            return state

    try:
        prepare(manifest)
    except Exception as exc:  # noqa: BLE001 - 下载/解压/自检任何一步失败都只是"这轮没成"
        state["stage"] = STAGE_FAILED
        state["failed_version"] = remote
        state["failures"] = int(state.get("failures") or 0) + 1
        state["message"] = str(exc)[:300]
        state["next_check_ts"] = moment + max(60.0, retry_minutes * 60)
        if int(state["failures"]) >= MAX_FAILED_ATTEMPTS:
            state["stage"] = STAGE_GAVE_UP
        save_state(state, user_data_dir)
        return state

    state["stage"] = STAGE_READY
    state["ready_version"] = remote
    state["ready_ts"] = moment
    state["failures"] = 0
    state["failed_version"] = ""
    state["message"] = ""
    save_state(state, user_data_dir)
    return state


def _default_current_version() -> str:
    from storage import config_store

    return str(getattr(config_store, "APP_VERSION", "") or "")


def _default_fetch_manifest() -> Any:
    from workflows import update_check

    request = update_check.resolve_manifest_url()
    return update_check.fetch_update_manifest(request.manifest_url)


def _default_prepare(manifest: Any) -> Any:
    """后台下载的唯一入口：转调 ``actions.prepare_hot_update``。

    P0-1（2026-11-21）：手动更新与后台自动更新的互斥锁不在这里，而在
    ``actions.prepare_hot_update`` 内部（`HOT_UPDATE_FLIGHT_KEY = "hot-update"`）。
    本函数是自动路径唯一的下载入口，调它就等于过那把锁；这里不要再包一层
    同 key 的 SingleFlight，同 key 嵌套会自己等自己（死锁）。
    """
    import dataclasses

    from web_desktop import actions

    payload = dataclasses.asdict(manifest) if dataclasses.is_dataclass(manifest) else dict(manifest)
    return actions.prepare_hot_update(payload)


def _default_pending_version() -> str:
    from update import version_manager

    base = version_manager.resolve_base_for_exe() or version_manager.default_base_dir()
    pending = version_manager.read_pending(base)
    return str(pending.get("version") or "") if pending.get("ok") else ""


def background_enabled() -> bool:
    """环境变量是唯一的开关（默认开）；测试与排障时设 ``STUDYCHECK_AUTO_UPDATE=0``。"""
    return str(os.environ.get(ENV_DISABLE, "1")).strip().lower() not in {"0", "false", "off", "no"}


def start_background_worker(*, delay_seconds: float = STARTUP_DELAY_SECONDS) -> bool:
    """启动后台自动更新（进程内只启动一次）。返回本次是否真的起了线程。"""
    global _WORKER_STARTED
    if not background_enabled():
        return False
    with _WORKER_LOCK:
        if _WORKER_STARTED:
            return False
        _WORKER_STARTED = True

    def _loop() -> None:
        time.sleep(max(0.0, float(delay_seconds)))
        while True:
            try:
                # "auto-update" 只 guard run_once 本身不被并发跑两轮；真正的下载互斥
                # 在 prepare_hot_update 里的 "hot-update" 锁上（见 _default_prepare）。
                _FLIGHT.run(
                    "auto-update",
                    lambda: run_once(
                        current_version=_default_current_version(),
                        fetch_manifest=_default_fetch_manifest,
                        prepare=_default_prepare,
                        pending_version=_default_pending_version,
                    ),
                )
            except Exception:  # noqa: BLE001 - 后台线程不许把异常泄漏成崩溃
                pass
            state = load_state()
            wait_seconds = max(600.0, float(state.get("next_check_ts") or 0) - time.time())
            time.sleep(wait_seconds)

    threading.Thread(target=_loop, name="studycheck-auto-update", daemon=True).start()
    return True
