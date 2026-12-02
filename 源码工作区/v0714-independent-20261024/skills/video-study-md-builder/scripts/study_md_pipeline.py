#!/usr/bin/env python3
"""Extract video manifests and build/validate progress-aware StudyCheck MD files."""
from __future__ import annotations

import argparse, base64, json, re, subprocess
from pathlib import Path


def load(path): return json.loads(Path(path).read_text(encoding="utf-8"))
def save(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def key_of(url, fallback=""):
    clean = str(url).strip().rstrip("/)")
    bv = re.search(r"(BV[A-Za-z0-9]+)", clean, re.I)
    if bv:
        part = re.search(r"[?&]p=(\d+)", clean)
        return f"{bv.group(1).upper()}?p={int(part.group(1)) if part else 1}"
    dy = re.search(r"/video/(\d+)", clean)
    return f"douyin:{dy.group(1)}" if dy else (fallback or clean)


def duration_text(value):
    try: total = int(float(value or 0))
    except (TypeError, ValueError): return "00:00"
    hours, rest = divmod(total, 3600); minutes, seconds = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def extract_playlist(args):
    result = subprocess.run([args.ytdlp, "--flat-playlist", "--dump-single-json", args.url],
                            capture_output=True, text=True, encoding="utf-8", check=True)
    raw = json.loads(result.stdout); entries = raw.get("entries") or [raw]; episodes = []
    base_bv = re.search(r"(BV[A-Za-z0-9]+)", args.url, re.I)
    for index, item in enumerate(entries, 1):
        url = item.get("webpage_url") or item.get("url") or ""
        if base_bv and not re.search(r"[?&]p=", url):
            url = f"https://www.bilibili.com/video/{base_bv.group(1)}/?p={index}"
        episodes.append({"key": key_of(url, str(item.get("id") or index)), "course_id": args.course_id,
                         "episode": index, "title": item.get("title") or f"Episode {index}",
                         "duration": duration_text(item.get("duration")), "url": url, "transcript": ""})
    save(args.output, episodes); print(f"wrote {len(episodes)} episodes -> {args.output}")


def extract_urls(args):
    text = Path(args.input).read_text(encoding="utf-8", errors="ignore"); rows = []; seen = set()
    for raw in re.findall(r"https?://[^\s<>\]\[\"']+", text):
        url = raw.rstrip(".,;:|)"); key = key_of(url)
        if key not in seen: seen.add(key); rows.append({"key": key, "url": url})
    save(args.output, rows); print(f"wrote {len(rows)} unique URLs -> {args.output}")


def download_audio(args):
    """Download one URL or playlist as speech-friendly audio using yt-dlp/ffmpeg."""
    out = Path(args.output); out.mkdir(parents=True, exist_ok=True)
    template = str(out / "%(playlist_index)03d_%(id)s.%(ext)s")
    command = [args.ytdlp, "--yes-playlist", "-x", "--audio-format", args.format,
               "--audio-quality", "5", "-o", template, args.url]
    subprocess.run(command, check=True)
    print(f"audio downloaded -> {out}")


def attach_transcripts(args):
    """Merge a key->transcript JSON object into an episode manifest."""
    episodes = load(args.episodes); transcripts = load(args.transcripts); matched = 0
    for item in episodes:
        if item["key"] in transcripts:
            value = transcripts[item["key"]]
            item["transcript"] = value.get("transcript", "") if isinstance(value, dict) else str(value)
            matched += 1
    save(args.output, episodes); print(f"attached {matched}/{len(episodes)} transcripts -> {args.output}")


def question_pack(args):
    episodes = load(args.episodes); grouped = {}
    for item in episodes: grouped.setdefault(item["course_id"], []).append(item)
    output = []
    for items in grouped.values():
        items.sort(key=lambda x: int(x.get("episode") or 0))
        for i, item in enumerate(items):
            output.append({"key": item["key"], "course_id": item["course_id"], "episode": item.get("episode"),
                           "title": item.get("title", ""), "previous_title": items[i-1].get("title", "") if i else "",
                           "next_title": items[i+1].get("title", "") if i+1 < len(items) else "",
                           "transcript": item.get("transcript", "")})
    save(args.output, output); print(f"wrote {len(output)} question inputs -> {args.output}")


def merge_questions(args):
    incoming = load(args.input); target = Path(args.output); current = load(target) if target.exists() else {}
    if isinstance(incoming, list): incoming = {x["key"]: {k:v for k,v in x.items() if k != "key"} for x in incoming}
    current.update(incoming); save(target, current); print(f"questions total: {len(current)}")


TOTAL_POINTS = 100  # 100 分制：题目 60 + 作业 40


def evaluator(task_id, key, q):
    rubric = q["rubric"]
    # 100 分制：rubric 之和必须等于外层 points；total 为兼容旧消费者的别名。
    if sum(int(x.get("points", 0)) for x in rubric) != TOTAL_POINTS:
        raise SystemExit(f"{task_id}: rubric must sum to {TOTAL_POINTS} (题目 60 + 作业 40)")
    payload = {"task_id": task_id, "episode_key": key, "reference_points": q["reference_points"],
               "rubric": rubric, "points": TOTAL_POINTS, "total": TOTAL_POINTS}
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def selected(student, item):
    if item["course_id"] not in student["course_ids"]: return False
    if item["key"] in set(student.get("completed_keys") or []): return False
    cutoff = (student.get("start_after") or {}).get(item["course_id"])
    return cutoff is None or int(item.get("episode") or 0) > int(cutoff)


def build(args):
    config_path = Path(args.project).resolve(); project = load(config_path); base = config_path.parent
    episodes = load(base / project["episodes_file"]); questions = load(base / project["questions_file"])
    outdir = (base / project.get("output_dir", "output")).resolve(); outdir.mkdir(parents=True, exist_ok=True)
    report = {}
    for student in project["students"]:
        tasks = [x for x in episodes if selected(student, x)]
        tasks.sort(key=lambda x: (student["course_ids"].index(x["course_id"]), int(x.get("episode") or 0)))
        missing = [x["key"] for x in tasks if x["key"] not in questions]
        if missing: raise SystemExit(f"missing questions for {student['name']}: {missing[:10]}")
        lines = [f"# {student['name']}｜个人课程逐集学习作业", "",
                 f"> 学员编号：{student['student_id']}　学校：{student['school']}　方向：{student.get('direction','')}", "",
                 "## 使用说明", "", "以下每条视频是一项独立学习任务。看完本集后完成对应题目。", "",
                 "隐藏评分数据供 AI 与教师复核，属于技术性隐藏而非加密。", "", "## 逐集学习任务", ""]
        for n, item in enumerate(tasks, 1):
            tid = f"T{n:03d}"; q = questions[item["key"]]
            lines += [f"- P{int(item.get('episode') or n):03d} {item['title']}｜{item.get('duration','00:00')}｜{item['url']}",
                      f"  - 题目：{q['question']}", "  - 学生作答（正式作答以软件内本集答题窗口为准）：", "",
                      f"    <!-- STUDENT_ANSWER_START:{tid} -->", "    请在这里填写答案。",
                      f"    <!-- STUDENT_ANSWER_END:{tid} -->", "",
                      f"<!--STUDYCHECK_EVAL_V1:{evaluator(tid, item['key'], q)}-->", ""]
        filename = f"{student['student_id']}_{student['name']}_逐集个人作业.md"
        (outdir / filename).write_text("\n".join(lines).rstrip()+"\n", encoding="utf-8")
        report[filename] = {"tasks": len(tasks), "keys": [x["key"] for x in tasks]}
        print(f"built {filename}: {len(tasks)} tasks")
    save(outdir / "build-report.json", report)


def decode(token):
    token += "=" * (-len(token) % 4)
    return json.loads(base64.urlsafe_b64decode(token).decode())


def validate(args):
    failed = False
    for path in sorted(Path(args.path).glob("*.md")):
        text = path.read_text(encoding="utf-8"); errors = []
        rows = re.findall(r"^- P\d+ .+?｜.+?｜https?://\S+$", text, re.M)
        tokens = re.findall(r"<!--STUDYCHECK_EVAL_V1:([A-Za-z0-9_\-=]+)-->", text)
        ids=[]; keys=[]
        for token in tokens:
            try:
                p=decode(token); ids.append(p.get("task_id")); keys.append(p.get("episode_key"))
                points = p.get("points", p.get("total", 0))
                if sum(int(x.get("points",0)) for x in p.get("rubric",[])) != TOTAL_POINTS: errors.append(f"{p.get('task_id')}: rubric != {TOTAL_POINTS}")
                if int(points or 0) != TOTAL_POINTS: errors.append(f"{p.get('task_id')}: points != {TOTAL_POINTS}")
                if sum(int(x.get("points",0)) for x in p.get("rubric",[])) != int(points or 0): errors.append(f"{p.get('task_id')}: rubric sum != outer points")
                if not 2 <= len(p.get("reference_points",[])) <= 4: errors.append(f"{p.get('task_id')}: reference points != 2-4")
            except Exception as exc: errors.append(f"decode failed: {exc}")
        if len(rows) != len(tokens): errors.append(f"episode/evaluator mismatch {len(rows)}/{len(tokens)}")
        if len(ids)!=len(set(ids)) or len(keys)!=len(set(keys)): errors.append("duplicate task IDs or episode keys")
        visible = re.sub(r"<!--.*?-->", "", text, flags=re.S)
        if "参考答案" in visible or "标准答案" in visible: errors.append("visible answer text")
        print(f"[{'FAIL' if errors else 'PASS'}] {path.name}: {len(rows)} tasks")
        for error in errors: print("  -", error)
        failed |= bool(errors)
    if failed: raise SystemExit(1)


def main_parser():
    root=argparse.ArgumentParser(description=__doc__); sub=root.add_subparsers(dest="command",required=True)
    p=sub.add_parser("extract-playlist"); p.add_argument("url"); p.add_argument("course_id"); p.add_argument("output"); p.add_argument("--ytdlp",default="yt-dlp"); p.set_defaults(func=extract_playlist)
    p=sub.add_parser("extract-urls"); p.add_argument("input"); p.add_argument("output"); p.set_defaults(func=extract_urls)
    p=sub.add_parser("download-audio"); p.add_argument("url"); p.add_argument("output"); p.add_argument("--format",default="mp3"); p.add_argument("--ytdlp",default="yt-dlp"); p.set_defaults(func=download_audio)
    p=sub.add_parser("attach-transcripts"); p.add_argument("episodes"); p.add_argument("transcripts"); p.add_argument("output"); p.set_defaults(func=attach_transcripts)
    p=sub.add_parser("make-question-pack"); p.add_argument("episodes"); p.add_argument("output"); p.set_defaults(func=question_pack)
    p=sub.add_parser("merge-questions"); p.add_argument("input"); p.add_argument("output"); p.set_defaults(func=merge_questions)
    p=sub.add_parser("build"); p.add_argument("project"); p.set_defaults(func=build)
    p=sub.add_parser("validate"); p.add_argument("path"); p.set_defaults(func=validate)
    return root


if __name__ == "__main__":
    args=main_parser().parse_args(); args.func(args)
