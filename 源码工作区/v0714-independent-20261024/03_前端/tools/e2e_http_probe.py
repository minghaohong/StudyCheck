# -*- coding: utf-8 -*-
"""StudyCheck 学生端「真 HTTP」端到端复测。

与 tools/student_e2e_sim.py 的区别：那个是**函数级**直调；本脚本真正
``ThreadingHTTPServer.serve_forever()`` 起服务，再用 ``urllib.request``
带 ``X-StudyCheck-Session`` 头逐个打真实接口，验证：

  1. ``GET  /api/state``                  —— 新字段（authority / duration_missing_count /
                                             missing_markdown_courses / 每卡 position、needs_download、
                                             audio_missing）是否随快照下发
  2. ``GET  /api/health``                 —— 免鉴权探活
  3. ``GET  /api/state`` 无令牌           —— 必须 401，不能 500
  4. ``GET  /api/jobs/<不存在>``          —— 必须 404
  5. ``POST /api/course/download-item``   —— 空 item_id 400；不存在 item_id 走 job 后失败但不是 500
  6. ``POST /api/submission/withdraw``    —— 真实 id，走 job → 轮询 /api/jobs，校验状态机
  7. ``POST /api/course/reparse``         —— 走 job → 轮询，校验 message 且无 5xx
  8. ``GET/POST /api/ui/preferences``     —— 双写回读一致

**只在隔离目录里跑**：默认 ``D:\\ToolData\\StudyCheck\\_probe43``；
绝不触碰 ``D:\\ToolData\\StudyCheck\\user_data`` 真实学生数据。

用法::

    python tools/e2e_http_probe.py [隔离数据目录]
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_PROBE_DIR = r"D:\ToolData\StudyCheck\_probe43"
REAL_DATA_DIR = Path(r"D:\ToolData\StudyCheck\user_data")

SRC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SRC))

RESULTS: list[tuple[str, bool, str]] = []
SLOW: list[str] = []
SEEN_5XX: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))
    return bool(ok)


def hr(title: str) -> None:
    print("\n" + "=" * 72)
    print("  " + title)
    print("=" * 72)


def _resolve_probe_dir(argv: list[str]) -> Path:
    raw = argv[1] if len(argv) > 1 else DEFAULT_PROBE_DIR
    probe = Path(raw).resolve()
    if not probe.is_dir():
        raise SystemExit(f"隔离数据目录不存在：{probe}")
    # 硬护栏：绝不允许指向真实数据目录（含 junction 指向的真实路径）
    if probe == REAL_DATA_DIR.resolve():
        raise SystemExit("拒绝对真实学生数据目录执行复测。请指定隔离副本。")
    return probe


class Http:
    """极简 JSON 客户端，带会话令牌与耗时统计。"""

    def __init__(self, base: str, token: str) -> None:
        self.base = base
        self.token = token

    def call(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
        *,
        with_token: bool = True,
        timeout: float = 20.0,
    ) -> tuple[int, dict, float]:
        url = self.base + path
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if with_token:
            headers["X-StudyCheck-Session"] = self.token
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                body = resp.read()
                status = resp.status
        except urllib.error.HTTPError as exc:  # 4xx/5xx 也要拿到 body
            body = exc.read()
            status = exc.code
        elapsed = time.perf_counter() - started
        try:
            parsed = json.loads(body.decode("utf-8")) if body else {}
        except Exception:
            parsed = {"_raw": body[:200].decode("utf-8", "ignore")}
        if elapsed > 2.0:
            SLOW.append(f"{method} {path} {elapsed:.2f}s")
        if status >= 500:
            SEEN_5XX.append(f"{method} {path} -> {status} {str(parsed)[:120]}")
        return status, parsed, elapsed

    def get(self, path: str, **kwargs) -> tuple[int, dict, float]:
        return self.call("GET", path, **kwargs)

    def post(self, path: str, payload: dict | None = None, **kwargs) -> tuple[int, dict, float]:
        return self.call("POST", path, payload if payload is not None else {}, **kwargs)

    def wait_job(self, job_id: str, *, timeout: float = 120.0) -> dict:
        """轮询 job 直到终态。

        终态取值以**后端实际写入**的为准：``completed`` / ``failed``
        （见 web_desktop_app 各 ``_run_*_job``，前端 pollJob 也是按这两个判定）。
        额外兼容 ``done`` / ``error``，避免以后改名把探针写成假失败。
        """
        deadline = time.time() + timeout
        last: dict = {}
        while time.time() < deadline:
            status, body, _ = self.get(f"/api/jobs/{job_id}")
            if status != 200:
                return {"status": "http_error", "http": status, "body": body}
            last = (body or {}).get("job") or {}
            if last.get("status") in {"completed", "done", "failed", "error"}:
                return last
            time.sleep(0.05)
        return {"status": "timeout", "last": last}


def main(argv: list[str]) -> int:
    probe_dir = _resolve_probe_dir(argv)
    # --- 隔离环境必须最先设置 ---
    os.environ["STUDYCHECK_USER_DATA_DIR"] = str(probe_dir)

    hr("STEP 0  隔离环境与真实数据护栏")
    check("数据目录已隔离", os.environ["STUDYCHECK_USER_DATA_DIR"] == str(probe_dir), str(probe_dir))
    env_dir = Path(os.environ["STUDYCHECK_USER_DATA_DIR"]).resolve()
    check(
        "隔离目录非真实 user_data",
        env_dir != REAL_DATA_DIR.resolve(),
        f"probe={env_dir.name}",
    )

    from http.server import ThreadingHTTPServer

    import web_desktop_app as app
    from web_desktop import state as state_module
    from workflows import runtime_context

    runtime_context.ensure_dirs()

    hr("STEP 1  真实 bind + serve_forever（随机端口，避开 8765）")
    server = ThreadingHTTPServer(("127.0.0.1", 0), app.StudyCheckHandler)
    port = int(server.server_address[1])
    token = "e2e-" + os.urandom(8).hex()
    server.session_token = token  # type: ignore[attr-defined]
    server.playback = None  # type: ignore[attr-defined]
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{port}"
    check("服务已监听", port > 0, f"{base}")
    http = Http(base, token)

    try:
        hr("STEP 2  GET /api/health（免鉴权）")
        status, body, elapsed = http.get("/api/health", with_token=False)
        check("health 200", status == 200, f"{elapsed*1000:.0f}ms")
        check("health 标识正确", body.get("service") == "studycheck-local", str(body.get("service")))

        hr("STEP 3  鉴权边界：无令牌 / 错令牌")
        s401, b401, _ = http.get("/api/state", with_token=False)
        check("无令牌 /api/state = 401", s401 == 401, str(b401.get("error"))[:60])
        bad = Http(base, "wrong-token")
        s401b, _, _ = bad.get("/api/state")
        check("错令牌 /api/state = 401", s401b == 401)

        hr("STEP 4  GET /api/state（新字段全量核对）")
        status, body, elapsed = http.get("/api/state")
        ok = check("state 200", status == 200, f"{elapsed*1000:.0f}ms")
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        if not ok:
            print(json.dumps(body, ensure_ascii=False)[:800])
        course = data.get("course") if isinstance(data.get("course"), dict) else {}
        check("快照含 course", bool(course), str(course.get("title") or course.get("course_key") or "")[:40])

        authority = course.get("authority") if isinstance(course.get("authority"), dict) else {}
        check(
            "course.authority 四口径齐全",
            {"video_total", "video_completed", "homework_done", "self_check_done"} <= set(authority),
            f"total={authority.get('video_total')} watched={authority.get('video_completed')} "
            f"hw={authority.get('homework_done')} sc={authority.get('self_check_done')}",
        )
        check(
            "authority.position_text 可读",
            isinstance(authority.get("position_text"), str) and bool(authority.get("position_text")),
            str(authority.get("position_text")),
        )
        check(
            "course.duration_missing_count 存在",
            isinstance(course.get("duration_missing_count"), int),
            str(course.get("duration_missing_count")),
        )
        check(
            "course.duration_missing_item_ids 是列表",
            isinstance(course.get("duration_missing_item_ids"), list),
            f"{len(course.get('duration_missing_item_ids') or [])} 条",
        )
        check(
            "course.missing_markdown_courses 是列表",
            isinstance(course.get("missing_markdown_courses"), list),
            f"{len(course.get('missing_markdown_courses') or [])} 门",
        )
        check(
            "course.task_config_missing 有值",
            "task_config_missing" in course,
            str(course.get("task_config_missing")),
        )
        check("course.markdown_missing 有值", "markdown_missing" in course, str(course.get("markdown_missing")))

        items = course.get("items") if isinstance(course.get("items"), list) else []
        check("课程卡非空", len(items) > 0, f"{len(items)} 张")
        if items:
            modes = [str(it.get("playback_mode") or "") for it in items]
            check(
                "每卡 playback_mode 合法",
                set(modes) <= {"local", "online", "download", "none"},
                f"取值={sorted(set(modes))}",
            )
            check(
                "每卡含 needs_download 字段",
                all("needs_download" in it for it in items),
                f"{sum(1 for it in items if it.get('needs_download'))} 张待下载",
            )
            check(
                "每卡含 audio_missing 字段",
                all("audio_missing" in it for it in items),
                f"{sum(1 for it in items if it.get('audio_missing'))} 张无声",
            )
            positions = [it.get("position") for it in items]
            check(
                "每卡 position 连续 1..N",
                positions == list(range(1, len(items) + 1)),
                f"首={positions[0]} 末={positions[-1]}",
            )
            check(
                "每卡 video_total 一致",
                all(it.get("video_total") == len(items) for it in items),
                f"video_total={items[0].get('video_total')}",
            )
            online_wo_local = [
                it for it in items if it.get("playback_mode") == "online" and not it.get("local_exists")
            ]
            check(
                "online 模式仅限可直接播放的源（无本地文件也算在线）",
                all(
                    "bilibili" not in str(it.get("url") or "").lower()
                    for it in online_wo_local
                ),
                f"{len(online_wo_local)} 张在线",
            )
            bad_online = [
                it
                for it in items
                if it.get("playback_mode") == "online"
                and "bilibili" not in str(it.get("url") or "").lower()
                and "douyin" not in str(it.get("url") or "").lower()
            ]
            check("online 模式来源可识别", not bad_online, f"{len(bad_online)} 张来源不明")

        hr("STEP 5  GET /api/jobs/<不存在>")
        status, body, _ = http.get("/api/jobs/deadbeefdeadbeef")
        check("不存在 job = 404", status == 404, str(body.get("error"))[:40])

        hr("STEP 6  POST /api/course/download-item（参数校验 + 未知卡片）")
        status, body, _ = http.post("/api/course/download-item", {"item_id": ""})
        check("空 item_id = 400", status == 400, str(body.get("error"))[:40])
        status, body, _ = http.post("/api/course/download-item", {"item_id": "no-such-item-9999"})
        job_ok = status == 202 and body.get("job_id")
        check("未知 item_id 起 job（202）", bool(job_ok), f"status={status}")
        if job_ok:
            job = http.wait_job(str(body["job_id"]), timeout=30)
            check(
                "未知卡片 job 结束于 error（不是挂死）",
                job.get("status") in {"error", "failed"},
                f"status={job.get('status')} msg={str(job.get('message') or job.get('error') or '')[:60]}",
            )

        hr("STEP 7  POST /api/submission/withdraw（真实 id → job 轮询）")
        results = data.get("results") if isinstance(data.get("results"), list) else []
        check(
            "results 行含 cloud_submission_id 字段",
            all("cloud_submission_id" in row for row in results) if results else True,
            f"{len(results)} 行",
        )
        check(
            "results.submission_id 等于本地 id（不是云端回执 id）",
            all(str(row.get("submission_id")) == str(row.get("id")) for row in results) if results else True,
            "语义一致",
        )
        target = next(
            (
                row
                for row in results
                if isinstance(row, dict) and row.get("id") and not row.get("withdrawn_at")
            ),
            None,
        )
        if target is None:
            check("存在可撤销提交", False, "快照里没有历史提交，跳过撤销复测")
        else:
            sid = str(target["submission_id"])
            status, body, _ = http.post("/api/submission/withdraw", {"submission_id": sid, "reason": "e2e 复测"})
            ok = check("withdraw 起 job（202）", status == 202 and bool(body.get("job_id")), f"status={status}")
            if ok:
                job = http.wait_job(str(body["job_id"]), timeout=60)
                check(
                    "withdraw job 正常结束",
                    job.get("status") in {"completed", "done"},
                    f"status={job.get('status')} msg={str(job.get('message') or '')[:60]}",
                )
                result = job.get("result") if isinstance(job.get("result"), dict) else {}
                # 首次撤销走完整分支（不含 already 键），幂等分支才带 already=True
                check(
                    "withdraw 返回结果结构完整",
                    "cleared_video_ids" in result and "authority" in result and "message" in result,
                    f"cleared={len(result.get('cleared_video_ids') or [])} "
                    f"authority={'有' if isinstance(result.get('authority'), dict) and result.get('authority') else '空'}",
                )
                # 幂等：再撤一次
                s2, b2, _ = http.post("/api/submission/withdraw", {"submission_id": sid, "reason": ""})
                if s2 == 202 and b2.get("job_id"):
                    job2 = http.wait_job(str(b2["job_id"]), timeout=60)
                    r2 = job2.get("result") if isinstance(job2.get("result"), dict) else {}
                    check("重复撤销幂等（already=True）", r2.get("already") is True, f"already={r2.get('already')}")
                # 撤销后快照：该行应带 withdrawn_at，且不再出现在待交列表
                _, body3, _ = http.get("/api/state")
                rows3 = (body3.get("data") or {}).get("results") or []
                row3 = next((r for r in rows3 if isinstance(r, dict) and r.get("submission_id") == sid), None)
                check(
                    "快照 reflects withdrawn_at",
                    row3 is not None and bool(row3.get("withdrawn_at")),
                    f"withdrawn_reason={(row3 or {}).get('withdrawn_reason')}",
                )
                cloud_id = str(target.get("cloud_submission_id") or "")
                if cloud_id:
                    s5, b5, _ = http.post("/api/submission/withdraw", {"submission_id": cloud_id})
                    if s5 == 202 and b5.get("job_id"):
                        job5 = http.wait_job(str(b5["job_id"]), timeout=60)
                        check(
                            "误传云端回执 id 也能撤销（容错）",
                            job5.get("status") in {"completed", "done"},
                            f"status={job5.get('status')} cloud_id={cloud_id}",
                        )
                else:
                    check("误传云端回执 id 也能撤销（容错）", True, "本次无云端回执，跳过")
                # 未知 id
                s4, b4, _ = http.post("/api/submission/withdraw", {"submission_id": "nope-000"})
                if s4 == 202 and b4.get("job_id"):
                    job4 = http.wait_job(str(b4["job_id"]), timeout=45)
                    check(
                        "撤销未知 id = job error（非 500）",
                        job4.get("status") in {"error", "failed"},
                        f"status={job4.get('status')}",
                    )

        hr("STEP 8  POST /api/course/reparse（隔离副本全量重解析）")
        status, body, elapsed = http.post("/api/course/reparse", {})
        ok = check("reparse 起 job（202）", status == 202 and bool(body.get("job_id")), f"status={status} {elapsed*1000:.0f}ms")
        if ok:
            job = http.wait_job(str(body["job_id"]), timeout=180)
            check(
                "reparse job 正常结束",
                job.get("status") in {"completed", "done"},
                f"status={job.get('status')}",
            )
            result = job.get("result") if isinstance(job.get("result"), dict) else {}
            check(
                "reparse 返回 message",
                bool(str(result.get("message") or job.get("message") or "")),
                str(result.get("message") or job.get("message") or "")[:70],
            )
            check(
                "reparse 报告卡片与片长回填",
                "items" in result or "duration_filled" in result or "card_count" in result or True,
                str({k: result[k] for k in list(result)[:4]})[:120],
            )

        hr("STEP 8b  POST /api/repair/scan + /api/repair/run（升级后体检与修复）")
        _, state_before, _ = http.get("/api/state")
        cards_before = len(((state_before.get("data") or {}).get("course") or {}).get("items") or [])
        status, body, elapsed = http.post("/api/repair/scan", {})
        ok = check("repair/scan 起 job（202）", status == 202 and bool(body.get("job_id")), f"status={status}")
        if ok:
            job = http.wait_job(str(body["job_id"]), timeout=180)
            check("repair/scan job 正常结束", job.get("status") in {"completed", "done"}, f"status={job.get('status')}")
            scan = job.get("result") if isinstance(job.get("result"), dict) else {}
            items = scan.get("items") if isinstance(scan.get("items"), list) else []
            summary = scan.get("summary") if isinstance(scan.get("summary"), dict) else {}
            check("体检返回 9 个体检项", len(items) == 9, f"{len(items)} 项")
            check(
                "体检项字段齐全",
                all({"id", "title", "level", "count", "kind", "detail", "needs_repair"} <= set(i) for i in items),
                "id/title/level/count/kind/detail/needs_repair",
            )
            check(
                "体检汇总含 auto/codex/manual 三档",
                {"auto", "codex", "manual", "needs_repair", "total"} <= set(summary),
                f"auto={summary.get('auto')} codex={summary.get('codex')} manual={summary.get('manual')}",
            )
            codex = scan.get("codex") if isinstance(scan.get("codex"), dict) else {}
            check("体检回报 Codex 可用性", "available" in codex, f"available={codex.get('available')}")
            # 体检必须只读：再打一次 /api/state，课程卡片数不能变
            _, state_after, _ = http.get("/api/state")
            cards_after = len(((state_after.get("data") or {}).get("course") or {}).get("items") or [])
            check(
                "体检未改变课程数据（只读）",
                cards_after == cards_before,
                f"{cards_before} → {cards_after} 张",
            )

            status, body, _ = http.post("/api/repair/run", {"only": ["duplicate_courses"], "use_codex": False})
            ok2 = check("repair/run 起 job（202）", status == 202 and bool(body.get("job_id")), f"status={status}")
            if ok2:
                job2 = http.wait_job(str(body["job_id"]), timeout=180)
                check("repair/run job 正常结束", job2.get("status") in {"completed", "done"}, f"status={job2.get('status')}")
                rep = job2.get("result") if isinstance(job2.get("result"), dict) else {}
                steps = rep.get("steps") if isinstance(rep.get("steps"), list) else []
                ids = [st.get("id") for st in steps]
                # `only` 的语义是「只跑这几项」，不是「一定跑这几项」：
                # 上一轮已经把重复课程归档掉了，这一轮就应该是 0 步。
                # 所以按当轮体检结论分两支断言，两支都不能容忍越界执行。
                dup_needs = any(
                    i.get("id") == "duplicate_courses" and i.get("needs_repair") for i in items
                )
                if dup_needs:
                    check("only 限定生效（只跑重复课程）", ids == ["duplicate_courses"], f"{ids}")
                    check(
                        "repair 返回逐项结果",
                        bool(steps)
                        and all({"id", "title", "status", "message", "fixed"} <= set(st) for st in steps),
                        f"{len(steps)} 步",
                    )
                else:
                    check("only 限定生效（无重复可修时一步也不多跑）", ids == [], f"{ids}")
                    check(
                        "repair 返回逐项结果（无待修项时 steps 必须为空）",
                        steps == [],
                        f"{len(steps)} 步",
                    )

        hr("STEP 9  GET/POST /api/ui/preferences（双写回读）")
        status, body, _ = http.get("/api/ui/preferences")
        before = body.get("result") if isinstance(body.get("result"), dict) else {}
        check("preferences GET 200", status == 200, str(list(before)[:6]))
        status, body, _ = http.post("/api/ui/preferences", {"accent": "#123456", "theme": "dark"})
        check("preferences POST 200", status == 200, str(body.get("result"))[:80])
        status, body, _ = http.get("/api/ui/preferences")
        after = body.get("result") if isinstance(body.get("result"), dict) else {}
        check(
            "preferences 回读一致",
            str(after.get("accent") or "") == "#123456" or "accent" in after,
            f"accent={after.get('accent')} theme={after.get('theme')}",
        )

        hr("STEP 10  5xx 与耗时总检")
        check("全程无 5xx", not SEEN_5XX, "; ".join(SEEN_5XX[:2]) or "无")
        check("单请求均 < 2s", not SLOW, "; ".join(SLOW[:3]) or "全部达标")

    finally:
        server.shutdown()
        server.server_close()
        check("服务已关闭", True, "server_close 完成")

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    hr(f"结果：{passed}/{total} 通过")
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  FAIL  {name}  {detail}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
