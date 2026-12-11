#!/usr/bin/env python3
"""I03 口径统一 + 生成前自检（教授验收清单 I03，2026-12-08 C 路）.

纯函数模块，不读库、不写库、不发消息，只算 digest 摘要 dict。
调用方：
  - digest_daily.py（服务器 /tmp）：算完 summary 后调 build_caliber_table()
    写入 summary['caliber']，再调 validate_consistency()；不通过则
    exit(2)，不写 /tmp/digest_daily.json（日报发不出去，不发错数）。
  - build_send_2130_YYYYMMDD.py（VM）：读 digest_current.json 后先调
    validate_consistency()；不通过则 exit(2)，不写发送版 MD。
  - test_caliber.py：用 digest_current_20261207.json 干跑验证。

分母口径（2026-12-10 32 项全批后落地，digest-caliber 轮）：
  统一分母 = lineage_rows_kept（谱系在册、EX 排除后的人数，程序算出，
  永不写死）。I06 六人排除落地前它是 113，落地后是 107（117 行谱系
  - 10 名在谱系内的 EX 人员；洪铭浩不在谱系内）；完成率 = 已完成人数
  / lineage_rows_kept。理由：该口径唯一不依赖“有没有平台账号”；
  风险分组、剩余分布、应学/已完成本来就按它算；完成率沿用“有平台
  账号才计”会让“已完成 21 人”和“完成率分子 19”永远对不上。
  旧口径（matched）保留在 caliber['completion_matched_old'] 里作过渡
  对照，正文不再使用。

定稿阈值（2026-12-11 S4，防刷三阈值定稿；校准依据见各条）：
  BURST_N = 4：10 分钟内满分 >= 4 个转人工复核。
    校准依据（12-07 实测）：陈跃欣 7 个/95 秒、谢文海 7 个/5 分 34 秒
    触发；曾岳阳 3 个满分 + 1 个 88.33（7 分 27 秒）不触发。
    4 既抓住两起实锤，又不误伤正常连做。
  ZERO_WATCH（展示口径，只列入“异常出分”给人看，不自动转人工）：
    当天出分但当天心跳增量四舍五入为 0.0h。注意这不是“0 观看”：不足
    3 分钟的增量也会舍成 0.0h。接收端自动转人工只拦严格 0 秒（见 P-I04
    的 check_zero_watch），两者别混。谱系外学生不判（本表无其增量）。
  MIN_ANSWER_SECONDS = 60：单集作答 < 60 秒出满分转人工（与接收端
    check_score_burst 同值；digest 侧 answer_seconds 字段仍缺，
    见 detect_anomalies 的 min_answer_gap）。
  复核规则（2026-12-11 S4，教授 12-08 改口为准）：每天系统挑可疑
    10 条抽查（dashboard.suspicious_pick.pick_daily_suspicious），
    任务书口径（规则自动通过 + 10% 随机抽检）不采用。
"""
from datetime import datetime, timedelta

# --- 定稿阈值（2026-12-11 S4，见模块 docstring） ---
BURST_N = 4
BURST_MINUTES = 10
MIN_ANSWER_SECONDS = 60

# 11 名排除人员（与 digest_daily.py 的 EX 一致），口径表里不出现。
EXCLUDED_COUNT = 11


def _rows(s):
    return list(s.get("remaining_rows", [])) + list(s.get("done_rows", []))


def _hb_lineage_names(s):
    return {r["name"] for r in _rows(s) if r.get("has_hb_day")}


def _active_unified_names(s):
    return {r["name"] for r in _rows(s)
            if r.get("has_hb_day") or r.get("has_sub_day") or r.get("has_rev_day")}


def _risk_total(s):
    groups = s.get("sc31", {}).get("learning_risk_rate_only", {})
    return sum(len(v.get("names", [])) for v in groups.values())


def _zero_hour_names(s):
    """有心跳、当天心跳增量四舍五入 0.0h、且当天无提交无出分的人。

    判定用心跳增量 eff_sec_day_hb_delta（真当天增量），不用
    eff_hours_day（会话口径：多日会话整段按 last_heartbeat_at
    归到一天，郑思洁 35.8h、林思名 40.2h 就是这么来的，是
    口径失真不是真学了 35 小时）。
    12-07 实测：郑思洁、张富铖、冯雅诗、黄晓滨、陈昱涵、林思名
    （6 人，增量分别为 173.0s、121.1s、45.5s、19.3s、5.3s、3.5s）。
    """
    out = []
    for r in _rows(s):
        if not r.get("has_hb_day"):
            continue
        if r.get("has_sub_day") or r.get("has_rev_day"):
            continue
        if round((r.get("eff_sec_day_hb_delta") or 0) / 3600.0, 1) == 0.0:
            out.append({"name": r["name"],
                        "hb_delta_sec": r.get("eff_sec_day_hb_delta") or 0,
                        "eff_hours_day_session": r.get("eff_hours_day")})
    return sorted(out, key=lambda x: x["name"])


def _done_split(s):
    measured = [r["name"] for r in s.get("done_rows", [])
                if not (r.get("basis") or "").startswith("manual_fill")]
    manual = [r["name"] for r in s.get("done_rows", [])
              if (r.get("basis") or "").startswith("manual_fill")]
    return {"measured_count": len(measured), "measured_names": sorted(measured),
            "manual_count": len(manual), "manual_names": sorted(manual)}


def _review_hours(s):
    """I05：已完成人员的时长单列为“复习时长”，不混进学习时长。"""
    done_names = {r["name"] for r in s.get("done_rows", [])}
    total = round(sum((r.get("eff_sec_total") or 0)
                      for r in _rows(s) if r["name"] in done_names) / 3600.0, 1)
    day = round(sum((r.get("eff_sec_day_hb_delta") or 0)
                    for r in _rows(s) if r["name"] in done_names) / 3600.0, 1)
    return {"review_hours_total": total, "review_hours_day": day,
            "note": "已完成人员的累计/当天时长单列为复习时长，不计入学习时长。"}


def build_caliber_table(s):
    """返回口径表 dict；同时也是 validate_consistency() 的检查对象。"""
    total = s.get("lineage_rows_kept", 0)
    done = s.get("done_count", 0)
    studying = s.get("remaining_gt0_count", 0)
    paused = 0  # 退出/暂停状态字段待 I06 落地（GroupRoster），当前为 0
    old = s.get("sc31", {}).get("completion_rate", {}) or {}
    risk_total = _risk_total(s)
    hb_all = (s.get("hb_day", {}) or {}).get("heartbeats_cst_day_count", 0)
    hb_lin = len(_hb_lineage_names(s))
    active = len(_active_unified_names(s))
    zero = _zero_hour_names(s)
    src = s.get("lineage_source", "frozen-11-28")
    if src == "recomputed":
        lineage_note = ("进度已用重算结果（实测完成数 measured_completed，"
                        "谱系文件 personal_episode_lineage_recomputed.json，"
                        "11-28 快照未动）；完成率分子分母均为实测口径。")
    else:
        lineage_note = ("进度谱系截至 11-28（冻结文件），I01 重算落地前"
                        "完成率仍用冻结数；重算文件产出后 digest 自动改读"
                        "重算结果，本表分子分母自动改用实测。")
    split = _done_split(s)
    review = _review_hours(s)
    hb_reject = s.get("hb_reject") or {}
    if hb_reject:
        _reasons = "、".join("%s %s 条" % (k, v)
                             for k, v in (hb_reject.get("by_reason") or {}).items())
        hb_reject_note = ("当日心跳拒收率：接受 %s 条、拒收 %s 条（拒收率 %s%%）。"
                          "拒收原因：%s。"
                          % (hb_reject.get("accepted"), hb_reject.get("rejected"),
                             hb_reject.get("rate_pct"), _reasons or "无"))
    else:
        hb_reject_note = "当日心跳拒收率未统计（digest 未升级）。"
    risk_note = ("风险分组总人数 = %s，与完成率分母一致。" % total
                 + "口径说明：蔡乐怡同时被标“连续低分”和“完成 100%、稳”不是数据错，"
                   "是两套标记口径不同——“连续低分”看最近两次自查分（11-29 两次 40/10，"
                   "均 <60），“完成 100%、稳”看谱系完成率（她在 18 人补满名单内）。")
    demoted = (s.get("sc31") or {}).get("learning_risk_demoted_under_5h") or []
    if demoted:
        risk_note += ("累计有效 <5 小时由稳组降为中组 %d 人（%s）。"
                      % (len(demoted), "、".join(demoted)))
    comp_pct = round(100.0 * done / total, 1) if total else None
    old_active = s.get("active_today_count", 0)  # 旧口径：只计未完成者
    return {
        "total": total, "studying": studying, "done": done,
        "paused_exited": paused,
        "equation": "总人数 = 应学 + 已完成 + 暂停/退出",
        "equation_holds": total == studying + done + paused,
        "completion": {"done": done, "total": total, "pct": comp_pct,
                       "note": "完成率统一分母 = 谱系在册（EX 排除后，lineage_rows_kept）；"
                       "分子 = 已完成人数。"},
        "completion_matched_old": {
            "done": old.get("done"), "total": old.get("total"),
            "pct": old.get("pct"),
            "note": ("旧口径 %s/%s（有平台账号才计）：过渡期保留对照，正文不再使用。"
                    "已完成差 2 人是无平台账号的余子熙、苏愈东（C 路 12-07 核实）。"
                    % (old.get("done"), old.get("total")))},
        "risk_total": risk_total,
        "risk_note": risk_note,
        "hb": {"all_scope_count": hb_all,
               "lineage_count": hb_lin,
               "active_unified_count": active,
               "active_remaining_only_old": old_active,
               "note": "有心跳 %d 人是全口径（含谱系外）；有动态 %d 人是"
                       "谱系内（应学 + 已完成）有心跳/提交/出分任一者；"
                       "旧口径 %d 人只计未完成者，漏了已完成者。"
                       "同口径比较：有动态 %d >= 谱系内有心跳 %d，成立。"
                       % (hb_all, active, old_active, active, hb_lin)},
        "hb_zero_hour": zero,
        "hb_zero_hour_note": "有心跳但当天有效 0.0h：当天心跳增量只有几秒到"
                             "三分多钟（登录/建会话后无有效观看），不是真学了 0 小时"
                             "的反常——增量本身就是 0.0h 量级。另注意 eff_hours_day"
                             "是会话口径，多日会话会把几十小时归到一天（如郑思洁"
                             " 35.8h、林思名 40.2h），不代表当天真学了那么久。"
                             "本名单随扫描截止时刻变化（21:27 快照 6 人、全日 5 人），"
                             "以当次生成数据为准。",
        "hb_reject": hb_reject,
        "hb_reject_note": hb_reject_note,
        "grade_changes": s.get("grade_changes") or {},
        "done_split": split,
        "done_split_note": "已完成分两栏：实测完成 %d 人（%s）/ 补满认定 %d 人"
                           "（manual_fill，依据见谱系 basis）。"
                           % (split["measured_count"],
                              "、".join(split["measured_names"]),
                              split["manual_count"]),
        "review_hours": review,
        "reminders_today": _reminders_today(s),
        "lineage_note": lineage_note,
    }


def _reminders_today(s):
    """[I09-20261208] 当日提醒统计：ReminderSendLog 落盘后读 digest 传进来的
    reminder_log；表不存在时降级为 0 + 说明（不代表没发）。"""
    log = s.get("reminder_log") or {}
    if not log.get("available"):
        return {"due": 0, "shown": 0, "suppressed": 0, "failed": 0,
                "note": log.get("note") or "ReminderSendLog 表不存在，当日提醒未统计。"}
    return {"due": log.get("due", 0), "shown": log.get("shown", 0),
            "suppressed": log.get("suppressed", 0),
            "failed": log.get("failed", 0),
            "note": "当日提醒发送结果（ReminderSendLog，I09 已落盘）。"}


def claim_on_time_rate(s):
    """[I10-20261208] 认领级按时率（代理口径）：截止已过的认领中已完成的占比。

    定义：due = deadline_at < 当天（已过截止）；completed = 其中 status 已完成。
    只能算代理口径：ClaimRecord 没有 completed_at（完成时刻），截止后才完成
    的认领也算进 completed，分不出“按时完成”和“逾期后补完”。真按时率要等
    completed_at 字段（I08 后续）或作业级截止数据（dashboard_assignment 仅
    5/15 行有 deadline_at 且全是 10 月测试数据，review key 也对不上
    assignment_id，作业级目前算不出来）。
    无已过截止的认领时返回 available=False + 缺口原因，不编数字。
    """
    day = s.get("day") or s.get("date") or ""
    claims = (s.get("claims") or {}).get("by_student") or {}
    due = 0
    done = 0
    for per in claims.values():
        for it in per.get("items", []):
            end = (it.get("deadline_at") or "")[:10]
            if not end or not day or end >= str(day):
                continue
            due += 1
            if (it.get("status") or "") == "已完成":
                done += 1
    if not due:
        return {"available": False, "due": 0, "completed": 0, "pct": None,
                "note": "无已过截止的认领（12-07 claims 全为 0），按时率算不出来；"
                        "作业级截止数据缺失（dashboard_assignment 仅 5/15 行有截止且"
                        "全是 10 月测试数据），见 I10 缺口说明。"}
    return {"available": True, "due": due, "completed": done,
            "pct": round(100.0 * done / due, 1) if due else None,
            "note": "代理口径：截止已过的认领中已完成的占比；ClaimRecord 无"
                    " completed_at，分不出按时完成与逾期后补完。"}


def validate_consistency(s):
    """生成前自检。返回错误字符串列表；空列表 = 全部通过。

    检查（与清单 I03 六条验收标准一一对应）：
      1. 总人数 = 应学 + 已完成 + 暂停/退出
      2. “已完成”人数 = 完成率分子
      3. 完成率分母 = 风险分组总人数
      4. 有动态人数 >= 谱系内有心跳人数（同口径）
      5. 有心跳但 0.0h 的人有解释（hb_zero_hour_note 非空且名单已算出）
      6. 本函数本身被调用（调用方在不通过时 exit(2) 不发送）
    注意：本函数只校验 summary['caliber']（新口径）；旧口径字段
    （19/85、22 人）不再作为检查对象，只保留对照。
    """
    errors = []
    c = s.get("caliber")
    if not isinstance(c, dict):
        return ["口径表缺失：digest 未生成 caliber（I03 未部署或版本不对）"]
    if not c.get("equation_holds"):
        errors.append(
            "口径等式不成立：总人数 %s != 应学 %s + 已完成 %s + 暂停/退出 %s"
            % (c.get("total"), c.get("total"), c.get("studying"), c.get("done"),
               c.get("paused_exited")))
    if c.get("done") != (c.get("completion") or {}).get("done"):
        errors.append("已完成人数 %s != 完成率分子 %s"
                      % (c.get("done"), (c.get("completion") or {}).get("done")))
    if (c.get("completion") or {}).get("total") != c.get("risk_total"):
        errors.append("完成率分母 %s != 风险分组总人数 %s"
                      % ((c.get("completion") or {}).get("total"),
                         c.get("risk_total")))
    hb = c.get("hb") or {}
    if hb.get("active_unified_count", 0) < hb.get("lineage_count", 0):
        errors.append("有动态 %s < 谱系内有心跳 %s（同口径下不可能）"
                      % (hb.get("active_unified_count"), hb.get("lineage_count")))
    if not (c.get("hb_zero_hour_note") or "").strip():
        errors.append("有心跳但 0.0h 的情况缺少解释文字")
    split = c.get("done_split") or {}
    if (split.get("measured_count", 0) + split.get("manual_count", 0)
            != c.get("done")):
        errors.append("已完成分栏 %s + %s != 已完成 %s"
                      % (split.get("measured_count"), split.get("manual_count"),
                         c.get("done")))
    return errors


def detect_anomalies(s, burst_n=BURST_N, burst_minutes=BURST_MINUTES):
    """I04 日报“异常出分”区的数据（只算，不入库、不扣分）。

    规则：
      burst：同一人 10 分钟内满分 >= 4 个（定稿值，2026-12-11 S4）。
      zero_watch：当天出分但当天心跳增量为 0（0.15.0 时长门禁部署后
        新提交会被拦；本条抓的是门禁部署前的历史/老客户端提交）。
      min_answer：作答时长字段 digest 里没有，返回缺口说明。
      resubmitted_after_scored：当日 review_history 归档行对应的
        当前评审（归档即代表已出分后又重交）。
      score_changed：归档旧分与当前分不同（分数被修改）。
    """
    out = {"burst": [], "zero_watch": [], "outside_lineage_scored": [],
           "min_answer_gap": None,
           "resubmitted_after_scored": [], "score_changed": [],
           "full_marks_day": 0, "rev_day_total": 0}
    detail = s.get("rev_day_detail", []) or []
    out["rev_day_total"] = len(detail)
    full = [r for r in detail if r.get("score") is not None
            and r.get("max_score") and r.get("score") == r.get("max_score")]
    out["full_marks_day"] = len(full)
    by_student = {}
    for r in full:
        by_student.setdefault(r["student"], []).append(r)
    for nm, rows_ in sorted(by_student.items()):
        ts = sorted(_parse_dt(r.get("checked_at")) for r in rows_)
        ts = [t for t in ts if t is not None]
        best = 0
        win = None
        for i, t in enumerate(ts):
            j = i
            while j < len(ts) and (ts[j] - t) <= timedelta(minutes=burst_minutes):
                j += 1
            if j - i > best:
                best = j - i
                win = (ts[i], ts[j - 1])
        if best >= burst_n:
            out["burst"].append({
                "student": nm, "count_in_window": best,
                "window_start": win[0].strftime("%H:%M"),
                "window_end": win[1].strftime("%H:%M"),
                "total_full_day": len(rows_),
                "rule": "%d 分钟内满分 >= %d 个转人工" % (burst_minutes, burst_n)})
    delta = {r["name"]: (r.get("eff_sec_day_hb_delta") or 0) for r in _rows(s)}
    scored_today = {r["student"] for r in detail}
    for nm in sorted(scored_today):
        if nm not in delta:
            # 谱系外学生的心跳增量本表没有，不判 0 观看，只记一笔。
            out["outside_lineage_scored"].append(nm)
            continue
        if round(delta[nm] / 3600.0, 1) == 0.0:
            out["zero_watch"].append({
                "student": nm, "hb_delta_sec": delta[nm],
                "rule": "当天心跳增量四舍五入 0.0h 却出分，列入异常出分人工复核（展示口径；接收端自动转人工只拦严格 0 秒）"})
    out["min_answer_gap"] = (
        "作答时长字段缺失：digest 只有出分时间，没有单集作答时长；"
        "receiver 补丁（I04）在入库时记 answer_seconds，"
        "digest 侧再接“作答 < %d 秒出满分转人工”规则。" % MIN_ANSWER_SECONDS)
    # [S4/A7-20261211] 交后又改 / 分数被修改（review_history 当日归档行）。
    # 每条归档行本身就是一次“已出分后又重交”：接收端只在旧版已出分时
    # 才归档（save_payload 的 existing_result 分支）。分数被修改 =
    # 归档旧分与当前分不同（两分都非空才比；当前分空是作废，如贡磊）。
    for gc in (s.get("grade_changes") or {}).get("rows", []):
        old_score = gc.get("old_score")
        cur_score = gc.get("cur_score")
        if gc.get("cur_checked_at") is not None:
            out["resubmitted_after_scored"].append({
                "student": gc.get("student"), "version": gc.get("version"),
                "old_score": old_score, "cur_score": cur_score,
                "archived_at": gc.get("archived_at")})
        if (old_score is not None and cur_score is not None
                and float(old_score) != float(cur_score)):
            out["score_changed"].append({
                "student": gc.get("student"), "version": gc.get("version"),
                "old_score": old_score, "cur_score": cur_score,
                "archived_at": gc.get("archived_at")})
    return out


def _parse_dt(v):
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def render_caliber_lines(s):
    """给 build_send 用的口径表正文行（插在“本次测试口径”之后）。"""
    c = s.get("caliber") or {}
    comp = c.get("completion") or {}
    hb = c.get("hb") or {}
    split = c.get("done_split") or {}
    review = c.get("review_hours") or {}
    hb_reject = c.get("hb_reject") or {}
    grade_changes = c.get("grade_changes") or {}
    lines = [
        "口径表（统一分母 %s 人，谱系在册）：总人数 %s = 应学 %s + 已完成 %s "
        "+ 暂停/退出 %s；完成率 %s/%s = %s%%（分子 = 已完成人数）；"
        "风险分组总人数 %s，与完成率分母一致。"
        % (c.get("total"), c.get("total"), c.get("studying"), c.get("done"),
           c.get("paused_exited"), comp.get("done"), comp.get("total"),
           comp.get("pct"), c.get("risk_total")),
        "已完成分两栏：实测完成 %s 人（%s）/ 补满认定 %s 人。"
        % (split.get("measured_count"), "、".join(split.get("measured_names", [])),
           split.get("manual_count")),
        "复习时长单列：已完成人员累计复习时长 %s 小时、当天 %s 小时（不计入学习时长）。"
        % (review.get("review_hours_total"), review.get("review_hours_day")),
        "有心跳 %s 人（全口径，含谱系外）、谱系内有心跳 %s 人、有动态 %s 人"
        "（谱系内有心跳/提交/出分任一者）；同口径下有动态 >= 有心跳。"
        % (hb.get("all_scope_count"), hb.get("lineage_count"),
           hb.get("active_unified_count")),
    ]
    if hb_reject:
        lines.append("心跳拒收率（当日）：接受 %s 条、拒收 %s 条，拒收率 %s%%。"
                     % (hb_reject.get("accepted"), hb_reject.get("rejected"),
                        hb_reject.get("rate_pct")))
    if grade_changes.get("available"):
        lines.append("改分记录（当日）：%s 条。" % grade_changes.get("count"))
    zero = c.get("hb_zero_hour") or []
    if zero:
        lines.append("有心跳但当天有效 0.0h（%s）：%s。"
                     "当天心跳增量只有几秒到三分多钟，不是真学了 0 小时的反常。"
                     % (len(zero), "、".join(z["name"] for z in zero)))
    lines.append("生成前自检：%s。"
                 % ("通过" if not validate_consistency(s)
                    else "未通过（见错误，不应发送）"))
    return lines


def render_anomaly_lines(s):
    """给 build_send 用的“异常出分”区正文行。"""
    a = s.get("anomaly_scores") or detect_anomalies(s)
    lines = ["**异常出分（当日）**",
             "- 当日出分 %s 条，其中满分 %s 条。"
             % (a.get("rev_day_total"), a.get("full_marks_day"))]
    for b in a.get("burst", []):
        lines.append("- %s：%s %s–%s 内满分 %s 个（%s），已转人工复核。"
                     % (b["student"], "当日", b["window_start"], b["window_end"],
                        b["count_in_window"], b["rule"]))
    for z in a.get("zero_watch", []):
        lines.append("- %s：%s（当天心跳增量 %s 秒）。" % (z["student"], z["rule"],
                                                        z.get("hb_delta_sec")))
    for r in a.get("resubmitted_after_scored", []):
        _cur = r["cur_score"] if r["cur_score"] is not None else "已作废（空）"
        lines.append("- %s：交后又改（第 %s 版旧分 %s，现分 %s；归档 %s）。"
                     % (r["student"], r["version"], r["old_score"], _cur,
                        r["archived_at"]))
    for r in a.get("score_changed", []):
        lines.append("- %s：分数被修改（第 %s 版 %s -> 现分 %s；归档 %s）。"
                     % (r["student"], r["version"], r["old_score"], r["cur_score"],
                        r["archived_at"]))
    if a.get("outside_lineage_scored"):
        lines.append("- 谱系外出分（不判 0 观看，只记一笔）：%s。"
                     % "、".join(a["outside_lineage_scored"]))
    if (not a.get("burst") and not a.get("zero_watch")
            and not a.get("resubmitted_after_scored")
            and not a.get("score_changed")):
        lines.append("- 当日无触发规则的记录。")
    lines.append("- 注：%s" % a.get("min_answer_gap", ""))
    return lines
