"""Deploy the read-only personal-episode lineage page as a new release.

Run on cloud-prod as root after staging module/template/manifest files beside
this script. Patches only three stable integration points in the live source.
"""

from __future__ import annotations

import os
import json
import shutil
import subprocess
import time
from pathlib import Path


STAGE = Path(__file__).resolve().parent
BASE = Path("/srv/studycheck")
CURRENT = BASE / "current"
OLD = CURRENT.resolve(strict=True)
NEW = BASE / "releases" / "sc-20261101-064-personal-lineage"
WEB = NEW / "cloud_services" / "homework_web"
MANIFEST = BASE / "runtime" / "data" / "personal_episode_lineage.json"


def replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise RuntimeError(f"Unexpected integration point in {path}: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def service(*args: str) -> None:
    subprocess.run(["systemctl", *args, "studycheck-web.service"], check=True)


def health() -> bool:
    for _ in range(15):
        result = subprocess.run(["curl", "-fsS", "--max-time", "3", "http://127.0.0.1:18800/health/"],
                                capture_output=True, text=True)
        if result.returncode == 0:
            try:
                if json.loads(result.stdout).get("ok") is True:
                    return True
            except (ValueError, AttributeError):
                pass
        time.sleep(1)
    return False


def switch(target: Path) -> None:
    temp = CURRENT.with_name("current.personal-lineage-next")
    if temp.exists() or temp.is_symlink():
        raise RuntimeError(f"Unexpected symlink staging path: {temp}")
    os.symlink(os.path.relpath(target, BASE), temp)
    os.replace(temp, CURRENT)


def main() -> None:
    if NEW.exists() or OLD == NEW:
        raise RuntimeError(f"Release path already exists: {NEW}")
    required = ["course_lineage.py", "personal_lineage.py", "personal_schedule.py", "personal_lineage.html", "课程谱系映射.json"]
    if any(not (STAGE / name).is_file() for name in required):
        raise RuntimeError("Staging files missing")
    shutil.copytree(OLD, NEW, symlinks=True)
    shutil.copy2(STAGE / "course_lineage.py", WEB / "dashboard" / "course_lineage.py")
    shutil.copy2(STAGE / "personal_lineage.py", WEB / "dashboard" / "personal_lineage.py")
    shutil.copy2(STAGE / "personal_schedule.py", WEB / "dashboard" / "personal_schedule.py")
    shutil.copy2(STAGE / "personal_lineage.html", WEB / "templates" / "dashboard" / "personal_lineage.html")
    urls = WEB / "dashboard" / "urls.py"
    replace_once(urls, "from . import group_admin, progress, roster_progress, student_purge, today_board, updates, views",
                 "from . import group_admin, personal_lineage, progress, roster_progress, student_purge, today_board, updates, views")
    replace_once(urls, 'path("teacher/v11-group-progress/", roster_progress.v11_roster_page, name="teacher-v11-group-progress"),',
                 'path("teacher/v11-group-progress/", roster_progress.v11_roster_page, name="teacher-v11-group-progress"),\n'
                 '    path("teacher/personal-lineage/", personal_lineage.page, name="teacher-personal-lineage"),\n'
                 '    path("teacher/api/personal-lineage", personal_lineage.api, name="teacher-api-personal-lineage"),\n'
                 '    path("teacher/personal-lineage/schedule/", personal_lineage.set_schedule, name="teacher-personal-lineage-schedule"),')
    settings = WEB / "homework_web" / "settings.py"
    replace_once(settings, 'SUBMISSION_FILES_DIR = Path(',
                 'PERSONAL_LINEAGE_MANIFEST_PATH = Path(os.getenv("PERSONAL_LINEAGE_MANIFEST_PATH", '
                 'REVIEW_DATABASE_PATH.parent / "personal_episode_lineage.json"))\n'
                 'PERSONAL_LINEAGE_SCHEDULE_PATH = Path(os.getenv("PERSONAL_LINEAGE_SCHEDULE_PATH", '
                 'REVIEW_DATABASE_PATH.parent / "personal_episode_schedule.sqlite3"))\n'
                 'SUBMISSION_FILES_DIR = Path(')
    dashboard = WEB / "templates" / "dashboard" / "teacher_dashboard.html"
    replace_once(dashboard, '<a href="{% url \'teacher-students\' %}"><span>04</span><strong>学生管理</strong><small>维护学校与学生账号</small></a>',
                 '<a href="{% url \'teacher-students\' %}"><span>04</span><strong>学生管理</strong><small>维护学校与学生账号</small></a>\n'
                 '    <a href="{% url \'teacher-personal-lineage\' %}"><span>05</span><strong>个人逐集续学</strong><small>合并新旧 MD 的学习进度</small></a>')
    subprocess.run([str(BASE / "runtime" / "venv" / "bin" / "python"), "manage.py", "check"], cwd=WEB, check=True)
    temp_manifest = MANIFEST.with_suffix(".json.next")
    if temp_manifest.exists():
        raise RuntimeError(f"Unexpected manifest staging path: {temp_manifest}")
    shutil.copy2(STAGE / "课程谱系映射.json", temp_manifest)
    os.replace(temp_manifest, MANIFEST)
    switch(NEW)
    try:
        service("restart")
        if not health():
            raise RuntimeError("Web health check failed")
    except Exception:
        switch(OLD)
        service("restart")
        raise
    print(f"DEPLOYED {NEW} PREVIOUS {OLD} MANIFEST {MANIFEST}")


if __name__ == "__main__":
    main()
