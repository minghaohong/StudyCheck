"""Import every regenerated continuation MD through the real 0.9.11 client parser.

Runs 03_前端 (the shipped client source) task_config_generate against each
generated 续学版 MD in an isolated temp data dir, and asserts the parsed video
count equals the manifest's remaining_count and the homework fields parse.
No server or production state is touched.
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调")
CLIENT = ROOT.parent / "03_前端"
sys.path.insert(0, str(CLIENT))

import storage.path_context as pc  # noqa: E402

MANIFEST = json.loads((ROOT / "续学MD_候选_20261101" / "课程谱系映射.json").read_text(encoding="utf-8"))
CANDIDATES = pathlib.Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\04_测试与联调\续学MD_候选_20261101")

checked, failures, field_counts = 0, [], {}
with tempfile.TemporaryDirectory(prefix="sc-import-check-") as td:
    base = pathlib.Path(td)
    pc.USER_DATA_DIR = base / "user_data"
    pc.CONFIG_DIR = pc.USER_DATA_DIR / "config"
    pc.DATA_DIR = pc.USER_DATA_DIR / "data"
    pc.DOWNLOADS_DIR = pc.USER_DATA_DIR / "downloads"
    pc.REPORTS_DIR = pc.USER_DATA_DIR / "reports"
    pc.LOGS_DIR = pc.USER_DATA_DIR / "logs"
    pc.USER_RUNTIME_DIR = pc.USER_DATA_DIR / "runtime"
    pc.LEARNING_TASK_CONFIG_DIR = pc.DATA_DIR / "learning_task_configs"
    pc.DB_PATH = pc.DATA_DIR / "homework.db"
    pc.CONFIG_PATH = pc.CONFIG_DIR / "settings.json"
    pc.CLIENT_CONFIG_PATH = pc.CONFIG_DIR / "client_settings.json"
    pc.UI_STATE_PATH = pc.CONFIG_DIR / "ui_state.json"
    for d in (pc.CONFIG_DIR, pc.DATA_DIR, pc.DOWNLOADS_DIR, pc.REPORTS_DIR, pc.LOGS_DIR, pc.USER_RUNTIME_DIR):
        d.mkdir(parents=True, exist_ok=True)

    from workflows import task_config_generate  # noqa: E402
    from services import codex_service  # noqa: E402
    codex_service.find_codex_command = lambda: None

    for student in MANIFEST["students"]:
        if not student["continuation_md"]:
            continue
        folder = "待核对MD" if student["candidate_status"] == "review_required" else "已核对候选MD"
        source = CANDIDATES / folder / student["continuation_md"]
        if not source.is_file():
            failures.append(f"{student['student_id']} 文件缺失: {source}")
            continue
        target = base / student["continuation_md"]
        target.write_bytes(source.read_bytes())
        try:
            result = task_config_generate.initialize_course(target)
        except Exception as exc:  # noqa: BLE001 - report every failure
            failures.append(f"{student['student_id']} {student['name']} 导入异常: {exc!r}")
            continue
        parsed = result.get("total_count")
        expected = student["remaining_count"]
        fields = result.get("task_config", {}).get("homework_fields", [])
        field_counts[len(fields)] = field_counts.get(len(fields), 0) + 1
        checked += 1
        print(f"[{checked:02d}] {student['student_id']} {student['name']}: 解析{parsed} 剩余{expected} 填写项{len(fields)}",
              flush=True)
        if parsed != expected:
            failures.append(f"{student['student_id']} {student['name']}: 解析{parsed} != 映射剩余{expected}")
        if not fields:
            failures.append(f"{student['student_id']} {student['name']}: 无作业填写项")

print(json.dumps({
    "checked": checked,
    "expected_files": sum(1 for s in MANIFEST["students"] if s["continuation_md"]),
    "homework_field_count_distribution": field_counts,
    "failures": len(failures),
}, ensure_ascii=False, indent=2))
for f in failures:
    print(" ", f)
print("IMPORT_ALL_PASS" if not failures else "IMPORT_FAILURES")
