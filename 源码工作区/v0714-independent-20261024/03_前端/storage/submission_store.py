from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable


SUBMISSION_COLUMNS = [
    "id",
    "student_name",
    "student_id",
    "class_name",
    "school_name",
    "assignment_name",
    "source_path",
    "zip_path",
    "shared_path",
    "package_size",
    "package_sha256",
    "content_sha256",
    "status",
    "self_check_json",
    "teacher_check_json",
    "teacher_note",
    "created_at",
    "updated_at",
    "review_upload_json_path",
    "cloud_receipt_json",
    "cloud_status",
    "cloud_submitted_at",
    # 撤销误传的留痕（软删除）。这三列必须在这里出现，否则 ``save_submission``
    # 的整行 ``INSERT OR REPLACE`` 会把它们整体写回 NULL —— 学生「撤销」之后再
    # 跑一次自查，撤销标记和 ``previous_cloud_status`` 就凭空消失，重新提交拿不到
    # v+1，教师端回查也断链。与 ``_ensure_schema`` 的 ``extra_columns`` 保持同步。
    "withdrawn_at",
    "withdrawn_reason",
    "previous_cloud_status",
]

# 建表/升级时声明为 ``NOT NULL DEFAULT ''`` 的文本列。
# SQLite 的 DEFAULT 只在「INSERT 语句里根本没出现这一列」时生效，显式传 NULL
# 会直接撞 NOT NULL 约束；而 ``save_submission`` 是逐列全给的整行写入，
# 所以这里必须把 None 折成空串。
NOT_NULL_TEXT_COLUMNS = frozenset(
    {
        "school_name",
        "cloud_receipt_json",
        "cloud_status",
        "cloud_submitted_at",
        "withdrawn_at",
        "withdrawn_reason",
        "previous_cloud_status",
    }
)

# 撤销留痕：整行 REPLACE 时若调用方没带这几个键，要沿用库里已有的值。
REVOCATION_COLUMNS = ("withdrawn_at", "withdrawn_reason", "previous_cloud_status")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_content_sha256(source_path: Path) -> str:
    digest = hashlib.sha256()
    if source_path.is_file():
        digest.update(b"FILE\n")
        digest.update(source_path.name.encode("utf-8", errors="surrogatepass"))
        digest.update(b"\n")
        with source_path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    for file_path in sorted(path for path in source_path.rglob("*") if path.is_file()):
        if ".git" in file_path.parts or ".omx" in file_path.parts:
            continue
        relative = file_path.relative_to(source_path).as_posix()
        digest.update(relative.encode("utf-8", errors="surrogatepass"))
        digest.update(b"\0")
        with file_path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


_REVIEW_EXCLUDED_DIRS = {".git", ".omx", ".codex_self_check", "__pycache__"}
_REVIEW_EXCLUDED_NAMES = {"watch_log.json", "task.json", "download_log.txt", "video_index.json"}
_STUDENT_DIR_NAME = "homework"
_GENERATED_DIR_NAME = "05_submit"


def _iter_review_files(source_path: Path, *, include_generated: bool = True):
    """Yield ``(relative_posix, file_path)`` for files bound to a review.

    ``include_generated=False`` 排除 ``05_submit`` —— 那里放的是程序每次自查前
    自动再生的正式提交文件，不是学生手写内容，不能拿来判定「学生改了作业」。
    """
    for file_path in sorted(path for path in source_path.rglob("*") if path.is_file()):
        relative_path = file_path.relative_to(source_path)
        lowered_parts = {part.lower() for part in relative_path.parts}
        if lowered_parts & _REVIEW_EXCLUDED_DIRS:
            continue
        if file_path.name.lower() in _REVIEW_EXCLUDED_NAMES:
            continue
        has_student = _STUDENT_DIR_NAME in lowered_parts
        has_generated = _GENERATED_DIR_NAME in lowered_parts
        if has_generated and not include_generated:
            continue
        if not has_student and not has_generated:
            continue
        yield relative_path.as_posix(), file_path


def review_file_digests(source_path: Path, *, include_generated: bool = True) -> dict[str, str]:
    """相对路径 -> 文件 sha256。用于自查前后逐文件比对，定位到底谁变了。"""
    digests: dict[str, str] = {}
    if source_path.is_file():
        return digests
    for relative, file_path in _iter_review_files(source_path, include_generated=include_generated):
        try:
            digests[relative] = file_sha256(file_path)
        except OSError:
            continue
    return digests


def _digests_sha256(digests: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for relative in sorted(digests):
        digest.update(relative.encode("utf-8", errors="surrogatepass"))
        digest.update(b"\0")
        digest.update(digests[relative].encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def review_content_sha256(source_path: Path, *, include_generated: bool = True) -> str:
    """Hash stable student-authored review inputs, excluding live playback state."""
    if source_path.is_file():
        return source_content_sha256(source_path)

    digests = review_file_digests(source_path, include_generated=include_generated)
    if not digests:
        # 目录里没有可识别的作答/提交文件时退回整目录哈希，避免"空集合恒等"掩盖真实改动。
        return source_content_sha256(source_path) if include_generated else review_content_sha256(
            source_path, include_generated=True
        )
    return _digests_sha256(digests)


def answer_content_sha256(source_path: Path) -> str:
    """Hash answer meaning and attachment bytes, ignoring regenerated display files.

    A saved homework JSON and its Markdown preview describe the same answers.
    Rewriting the preview or its save timestamp must not invalidate a running
    review. Markdown-only legacy homework still participates in the hash.
    """
    if source_path.is_file():
        return source_content_sha256(source_path)
    files = review_file_digests(source_path, include_generated=False)
    if not files:
        return review_content_sha256(source_path, include_generated=False)
    normalized: dict[str, str] = {}
    json_dirs = {str(Path(relative).parent).lower() for relative in files if relative.lower().endswith(".json")}
    for relative, digest in files.items():
        file_path = source_path / relative
        if relative.lower().endswith(".md") and str(Path(relative).parent).lower() in json_dirs:
            continue
        if relative.lower().endswith(".json"):
            try:
                payload = json.loads(file_path.read_text(encoding="utf-8-sig"))
                if isinstance(payload, dict) and "answers" in payload:
                    stable = {
                        key: payload.get(key)
                        for key in ("answers", "attachments", "homework_fields", "task_requirements")
                    }
                    digest = hashlib.sha256(
                        json.dumps(stable, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    ).hexdigest()
            except (OSError, UnicodeError, ValueError):
                pass
        normalized[relative] = digest
    return _digests_sha256(normalized)


def _next_submission_version(
    conn: sqlite3.Connection,
    *,
    student_id: str,
    assignment_name: str,
    source_path: str,
) -> int:
    rows = conn.execute(
        """
        SELECT self_check_json FROM submissions
        WHERE student_id = ? AND assignment_name = ? AND source_path = ?
          AND status = 'submitted'
        """,
        (student_id, assignment_name, source_path),
    ).fetchall()
    accepted_versions: list[int] = []
    for row in rows:
        try:
            payload = json.loads(str(row[0] or "{}"))
            version = int(payload.get("submission_version") or 0) if isinstance(payload, dict) else 0
        except (TypeError, ValueError, json.JSONDecodeError):
            version = 0
        if version > 0:
            accepted_versions.append(version)
    return max(accepted_versions, default=0) + 1


def init_db(db_path: Path, ensure_dirs: Callable[[], None]) -> None:
    ensure_dirs()
    with sqlite3.connect(db_path) as conn:
        _ensure_schema(conn)


def _connect(db_path: Path) -> sqlite3.Connection:
    """打开连接前先补齐表结构。

    以前建表只发生在启动那一刻（``main()`` / 后台初始化线程）。这条保证并不可靠：
    热更新换了版本目录、便携版换了运行位置、老库里本来就缺表、或者启动那次
    ``init_db`` 因为文件被占用/权限失败，后面所有读写都会撞上
    ``no such table: submissions`` —— 学生看到的就是自查跑到最后一步
    「正在生成报告与评审结果 JSON」然后整单失败。

    把建表收进连接工厂后，任何入口第一次用到数据库都会自动补齐，重复执行是幂等的。
    """
    try:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    conn = sqlite3.connect(db_path)
    try:
        _ensure_schema(conn)
    except sqlite3.Error:
        # 只读介质等场景：不要掩盖真正的写失败，让调用方的 SQL 自己报错。
        pass
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS submissions (
            id TEXT PRIMARY KEY,
            student_name TEXT NOT NULL,
            student_id TEXT NOT NULL,
            class_name TEXT NOT NULL,
            school_name TEXT NOT NULL DEFAULT '',
            assignment_name TEXT NOT NULL,
            source_path TEXT NOT NULL,
            zip_path TEXT,
            shared_path TEXT,
            package_size INTEGER,
            package_sha256 TEXT,
            content_sha256 TEXT,
            status TEXT NOT NULL,
            self_check_json TEXT,
            teacher_check_json TEXT,
            teacher_note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            review_upload_json_path TEXT
        )
        """
    )
    existing_columns = {row[1] for row in conn.execute("PRAGMA table_info(submissions)").fetchall()}
    extra_columns = {
        "school_name": "TEXT NOT NULL DEFAULT ''",
        "shared_path": "TEXT",
        "package_size": "INTEGER",
        "package_sha256": "TEXT",
        "content_sha256": "TEXT",
        "review_upload_json_path": "TEXT",
        "cloud_receipt_json": "TEXT NOT NULL DEFAULT ''",
        "cloud_status": "TEXT NOT NULL DEFAULT ''",
        "cloud_submitted_at": "TEXT NOT NULL DEFAULT ''",
        # 撤销误传：不删行（删了版本号会重排、教师端回查会断链），只标记。
        "withdrawn_at": "TEXT NOT NULL DEFAULT ''",
        "withdrawn_reason": "TEXT NOT NULL DEFAULT ''",
        "previous_cloud_status": "TEXT NOT NULL DEFAULT ''",
    }
    for column_name, column_type in extra_columns.items():
        if column_name not in existing_columns:
            conn.execute(f"ALTER TABLE submissions ADD COLUMN {column_name} {column_type}")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS review_attempts (
            scope_key TEXT PRIMARY KEY,
            attempt_id TEXT NOT NULL,
            submission_version INTEGER NOT NULL,
            content_sha256 TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()


def review_scope_key(student_id: str, assignment_name: str, source_path: str) -> str:
    raw = "\0".join(
        (str(student_id or "").strip(), str(assignment_name or "").strip(), str(source_path or "").strip())
    )
    return hashlib.sha256(raw.encode("utf-8", errors="surrogatepass")).hexdigest()


def reserve_review_attempt(
    db_path: Path,
    *,
    student_id: str,
    assignment_name: str,
    source_path: str,
    content_sha256: str,
    now_text: str,
) -> dict[str, Any]:
    """Atomically make this review the newest attempt for its submission scope."""
    # Web UI users can upgrade while retaining an older homework.db.  The old
    # database predates review_attempts, so migrate it at the point of use as a
    # defensive fallback in addition to the normal application-startup init.
    init_db(db_path, lambda: db_path.parent.mkdir(parents=True, exist_ok=True))
    scope_key = review_scope_key(student_id, assignment_name, source_path)
    attempt_id = uuid.uuid4().hex
    conn = _connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        submission_version = _next_submission_version(
            conn,
            student_id=student_id,
            assignment_name=assignment_name,
            source_path=source_path,
        )
        conn.execute(
            """
            INSERT INTO review_attempts
                (scope_key, attempt_id, submission_version, content_sha256, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(scope_key) DO UPDATE SET
                attempt_id = excluded.attempt_id,
                submission_version = excluded.submission_version,
                content_sha256 = excluded.content_sha256,
                created_at = excluded.created_at
            """,
            (scope_key, attempt_id, submission_version, content_sha256, now_text),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "scope_key": scope_key,
        "attempt_id": attempt_id,
        "submission_version": submission_version,
        "content_sha256": content_sha256,
    }


def is_current_review_attempt(db_path: Path, binding: dict[str, Any]) -> bool:
    init_db(db_path, lambda: db_path.parent.mkdir(parents=True, exist_ok=True))
    conn = _connect(db_path)
    try:
        row = conn.execute(
            """
            SELECT attempt_id, submission_version, content_sha256
            FROM review_attempts WHERE scope_key = ?
            """,
            (str(binding.get("scope_key") or ""),),
        ).fetchone()
    finally:
        conn.close()
    return bool(
        row
        and str(row[0]) == str(binding.get("attempt_id") or "")
        and int(row[1]) == int(binding.get("submission_version") or 0)
        and str(row[2]) == str(binding.get("content_sha256") or "")
    )


def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def get_submission(db_path: Path, submission_id: str) -> dict[str, Any] | None:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM submissions WHERE id = ?", (submission_id,)).fetchone()
        return row_to_dict(row) if row else None


def find_submission_by_cloud_id(db_path: Path, cloud_id: str) -> dict[str, Any] | None:
    """按**云端回执里的 submission_id** 反查本地提交记录。

    现场根因（2026-11-13）：``/api/state`` 的 ``results[].submission_id`` 曾直接取
    ``cloud_receipt.submission_id``（云端下发的一串 hex），而撤销 / 重试接口一律按
    本地 ``submissions.id`` 查库。学生看到的是「撤销提交」点下去报
    『找不到这条提交记录』。虽然前端按钮传的是 ``row.id`` 侥幸没炸，但任何按
    快照字段调接口的调用方（含排障脚本）都会踩。

    这里补一条容错：本地 id 查不到时，再按回执里的 id 反查一次；两者都不中才算
    真的不存在。只扫云回执非空的行，行数很小（≤ 数百），只在 miss 路径调用。
    """
    target = str(cloud_id or "").strip()
    if not target:
        return None
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM submissions WHERE cloud_receipt_json LIKE ? "
            "ORDER BY updated_at DESC, created_at DESC",
            (f"%{target}%",),
        ).fetchall()
    for row in rows:
        data = row_to_dict(row)
        try:
            receipt = json.loads(str(data.get("cloud_receipt_json") or "{}"))
        except (TypeError, ValueError):
            receipt = {}
        if isinstance(receipt, dict) and str(receipt.get("submission_id") or "") == target:
            return data
    return None


def list_submissions(db_path: Path) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM submissions ORDER BY updated_at DESC, created_at DESC"
        ).fetchall()
        return [row_to_dict(row) for row in rows]


def list_submissions_by_student(db_path: Path, student_id: str) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM submissions WHERE student_id = ? ORDER BY updated_at DESC, created_at DESC",
            (student_id,),
        ).fetchall()
        return [row_to_dict(row) for row in rows]


def has_submitted_history(db_path: Path) -> bool:
    if not db_path.exists():
        return False
    try:
        with _connect(db_path) as conn:
            row = conn.execute(
                "SELECT 1 FROM submissions WHERE status = ? LIMIT 1",
                ("submitted",),
            ).fetchone()
            return row is not None
    except sqlite3.Error:
        return False


def has_submitted_history_for_assignment(db_path: Path, student_id: str, assignment_name: str) -> bool:
    student_id = str(student_id or "").strip()
    assignment_name = str(assignment_name or "").strip()
    if not student_id or not assignment_name or not db_path.exists():
        return False
    try:
        with _connect(db_path) as conn:
            row = conn.execute(
                """
                SELECT 1
                FROM submissions
                WHERE status = ?
                  AND student_id = ?
                  AND TRIM(assignment_name) = ?
                LIMIT 1
                """,
                ("submitted", student_id, assignment_name),
            ).fetchone()
            return row is not None
    except sqlite3.Error:
        return False


def find_duplicate_submission(
    db_path: Path,
    student_id: str,
    assignment_name: str,
    content_sha256: str = "",
    source_path: str = "",
) -> dict[str, Any] | None:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        if source_path:
            row = conn.execute(
                """
                SELECT * FROM submissions
                WHERE student_id = ? AND assignment_name = ? AND source_path = ?
                ORDER BY updated_at DESC, created_at DESC
                LIMIT 1
                """,
                (student_id, assignment_name, source_path),
            ).fetchone()
            if row:
                return row_to_dict(row)
        if not content_sha256:
            return None
        row = conn.execute(
            """
            SELECT * FROM submissions
            WHERE student_id = ? AND assignment_name = ? AND content_sha256 = ?
            ORDER BY updated_at DESC, created_at DESC
            LIMIT 1
            """,
            (student_id, assignment_name, content_sha256),
        ).fetchone()
        return row_to_dict(row) if row else None


def _self_check_state_dir(db_path: Path) -> Path:
    """自查状态文件目录：固定在进度数据旁边，跟着 ``data`` 走。"""
    return Path(db_path).parent / "self_check_state"


def resync_self_check_state_pointers(
    db_path: Path,
    removed_ids: Iterable[str],
    keep_id: str,
    *,
    state_dir: Path | None = None,
) -> int:
    """把即将被删掉的提交 id 从自查状态文件里改指向 ``keep_id``。

    现场第 3 条（「自查通过但云端提交报找不到这条本地提交记录」）的**根治**：
    ``save_submission_dedup`` 会把同 (学生, 作业名, 来源路径) 下的其他记录物理删掉，
    而 ``self_check_state/<task_dir哈希>.json`` 里记的 ``submission_id`` 从来没人回写。
    于是下次「答案没改」走到 unchanged 分支，拿旧 id 去查库必然为空 → 报错。

    以前的兜底是 ``retry_cloud_submission`` 里按 content_sha256 复活一条记录，
    能救但每次都要多走一趟、还会把「版本号」搅乱。这里在删除**之前**把指针
    改好，链路就自洽了。

    保留原 id 到 ``superseded_from``：出问题时能看出这条状态是从哪一次提交继承来的。
    """
    wanted = {str(value).strip() for value in (removed_ids or []) if str(value).strip()}
    keep = str(keep_id or "").strip()
    if not wanted or not keep:
        return 0
    folder = Path(state_dir) if state_dir is not None else _self_check_state_dir(db_path)
    try:
        candidates = sorted(folder.glob("*.json"))
    except OSError:
        return 0
    updated = 0
    for path in candidates:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        current = str(payload.get("submission_id") or "").strip()
        if current not in wanted:
            continue
        payload["superseded_from"] = current
        payload["submission_id"] = keep
        try:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)
            updated += 1
        except OSError:
            # 改不过来时保持原样：宁可退回旧的「复活兜底」，也不能把文件写坏。
            continue
    return updated


def delete_duplicate_submissions_by_scope(
    db_path: Path,
    student_id: str,
    assignment_name: str,
    source_path: str,
    keep_id: str,
) -> int:
    if not source_path:
        return 0
    with _connect(db_path) as conn:
        # 先取「即将被删掉」的 id，删完再没人知道它们是谁。
        doomed = [
            str(row[0])
            for row in conn.execute(
                """
                SELECT id FROM submissions
                WHERE student_id = ? AND assignment_name = ? AND source_path = ? AND id <> ?
                """,
                (student_id, assignment_name, source_path, keep_id),
            ).fetchall()
        ]
        if not doomed:
            return 0
        cursor = conn.execute(
            """
            DELETE FROM submissions
            WHERE student_id = ? AND assignment_name = ? AND source_path = ? AND id <> ?
            """,
            (student_id, assignment_name, source_path, keep_id),
        )
        conn.commit()
        removed = int(cursor.rowcount or 0)
    # 指针必须在删除之后回写：万一回写失败，至少库里还在（旧行为），
    # 而不会出现「库里有记录、状态文件指向一个从未存在过的 id」。
    try:
        resync_self_check_state_pointers(db_path, doomed, keep_id)
    except Exception:
        pass
    return removed


def save_submission(db_path: Path, data: dict[str, Any]) -> None:
    with _connect(db_path) as conn:
        # 撤销是「学生说这份传错了」的留痕，不是本次写入想覆盖的字段。
        # 调用方（自查重跑、重新打包、重试上传）构造的 data 里通常没有这三列，
        # 整行 REPLACE 会把它们清空，所以先按 id 取回旧值兜底。
        carried = _carry_over_revocation_marks(conn, data)
        values = []
        for key in SUBMISSION_COLUMNS:
            if key in carried:
                values.append(carried[key])
                continue
            value = data.get(key)
            if value is None and key in NOT_NULL_TEXT_COLUMNS:
                value = ""
            values.append(value)
        conn.execute(
            f"""
            INSERT OR REPLACE INTO submissions ({",".join(SUBMISSION_COLUMNS)})
            VALUES ({",".join("?" for _ in SUBMISSION_COLUMNS)})
            """,
            values,
        )
        conn.commit()


def _carry_over_revocation_marks(
    conn: sqlite3.Connection, data: dict[str, Any]
) -> dict[str, Any]:
    """取回库里已有的撤销留痕，供整行 REPLACE 复用。

    只处理「调用方没提供该键」的情况：显式传了值（哪怕是空串）就以调用方为准，
    这样「重新提交」时想主动清标记也做得到。
    """
    missing = [key for key in REVOCATION_COLUMNS if key not in data]
    submission_id = data.get("id")
    if not missing or not submission_id:
        return {}
    row = conn.execute(
        "SELECT withdrawn_at, withdrawn_reason, previous_cloud_status FROM submissions WHERE id = ?",
        (submission_id,),
    ).fetchone()
    if not row:
        return {}
    carried = {
        "withdrawn_at": row[0],
        "withdrawn_reason": row[1],
        "previous_cloud_status": row[2],
    }
    return {key: carried[key] for key in missing}


PASSED_SUBMISSION_STATES = {"self_check_passed", "cloud_submit_skipped", "submitted"}
FAILED_SUBMISSION_STATES = {"self_check_failed", "self_check_error", "needs_manual_review"}


def save_submission_dedup(db_path: Path, data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    existing = find_duplicate_submission(
        db_path,
        str(data.get("student_id", "")),
        str(data.get("assignment_name", "")),
        str(data.get("content_sha256", "")),
        str(data.get("source_path", "")),
    )
    if not existing:
        save_submission(db_path, data)
        return data, False

    # v0.9.9：同内容重查失败，不许覆盖之前已经通过的结果。
    # 学生原样再点一次自查（或换个网络重试），Codex 偶发判失败时，旧代码会用
    # 相同 id 把整行 REPLACE 掉：状态变「未通过」、评分清零 —— 这就是反馈里
    # 「第一个任务的评分消失了」的本地成因。失败只留在独立报告里，行保持原样。
    if (
        str(existing.get("status") or "") in PASSED_SUBMISSION_STATES
        and str(data.get("status") or "") in FAILED_SUBMISSION_STATES
    ):
        return existing, True

    data = dict(data)
    data["id"] = existing["id"]
    data["created_at"] = existing.get("created_at") or data.get("created_at")
    save_submission(db_path, data)
    delete_duplicate_submissions_by_scope(
        db_path,
        str(data.get("student_id", "")),
        str(data.get("assignment_name", "")),
        str(data.get("source_path", "")),
        str(data.get("id", "")),
    )
    return data, True


def update_submission(
    db_path: Path,
    submission_id: str,
    now_text: Callable[[], str],
    **updates: Any,
) -> None:
    if not updates:
        return
    updates["updated_at"] = now_text()
    set_sql = ", ".join(f"{key} = ?" for key in updates)
    values = list(updates.values()) + [submission_id]
    with _connect(db_path) as conn:
        conn.execute(f"UPDATE submissions SET {set_sql} WHERE id = ?", values)
        conn.commit()


def mark_submission_withdrawn(
    db_path: Path,
    submission_id: str,
    now_text: Callable[[], str],
    reason: str = "",
) -> dict[str, Any]:
    """标记一次提交为「已撤销」（软删除）。

    为什么不 `DELETE`：
    * ``submission_version`` 是按历史条数往上加的，删一行会让下一版号重排，
      教师端看到「v3 变成 v2」，对不上账；
    * 撤销是「学生说这份传错了」，属于该留档的事实，不是要销毁的数据；
    * 云端已经收件的情况下，本地删干净反而让教师端永远查不到那次上传。

    所以这里只翻状态：``status='withdrawn'``、``cloud_status='withdrawn'``，
    原云端状态存进 ``previous_cloud_status``，后续「重新提交」仍能拿到 v+1。
    """
    row = get_submission(db_path, submission_id)
    if row is None:
        raise ValueError("找不到这条提交记录，可能已经被删除。")
    if str(row.get("status") or "") == "withdrawn":
        return row
    previous_cloud = str(row.get("cloud_status") or "")
    update_submission(
        db_path,
        submission_id,
        now_text,
        status="withdrawn",
        cloud_status="withdrawn",
        previous_cloud_status=previous_cloud,
        withdrawn_at=now_text(),
        withdrawn_reason=str(reason or "")[:200],
    )
    row = get_submission(db_path, submission_id) or row
    return row


def derive_submission_content_sha256(row: dict[str, Any]) -> str:
    source_path = Path(str(row.get("source_path") or ""))
    if source_path.exists():
        return source_content_sha256(source_path)

    zip_path = Path(str(row.get("zip_path") or ""))
    if zip_path.exists():
        try:
            with zipfile.ZipFile(zip_path) as zf:
                names = zf.namelist()
                homework_names = sorted(
                    name for name in names
                    if name.startswith("homework/") and not name.endswith("/")
                )
                if homework_names:
                    digest = hashlib.sha256()
                    for name in homework_names:
                        digest.update(name.encode("utf-8", errors="surrogatepass"))
                        digest.update(b"\0")
                        digest.update(zf.read(name))
                        digest.update(b"\0")
                    return digest.hexdigest()
        except zipfile.BadZipFile:
            pass
        return file_sha256(zip_path)

    return str(row.get("package_sha256") or "")


def normalize_duplicate_submissions(db_path: Path, now_text: Callable[[], str]) -> int:
    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = [row_to_dict(row) for row in conn.execute("SELECT * FROM submissions").fetchall()]

    changed = 0
    for row in rows:
        if not row.get("content_sha256"):
            content_hash = derive_submission_content_sha256(row)
            if content_hash:
                update_submission(db_path, row["id"], now_text, content_sha256=content_hash)
                row["content_sha256"] = content_hash
                changed += 1

    with _connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        refreshed = [row_to_dict(row) for row in conn.execute("SELECT * FROM submissions").fetchall()]
        groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for row in refreshed:
            content_hash = str(row.get("content_sha256") or "")
            if not content_hash:
                continue
            key = (str(row.get("student_id") or ""), str(row.get("assignment_name") or ""), content_hash)
            groups.setdefault(key, []).append(row)

        for group_rows in groups.values():
            if len(group_rows) <= 1:
                continue
            group_rows.sort(key=lambda item: str(item.get("updated_at") or item.get("created_at") or ""), reverse=True)
            keep = group_rows[0]
            for duplicate in group_rows[1:]:
                conn.execute("DELETE FROM submissions WHERE id = ?", (duplicate["id"],))
                changed += 1
            conn.execute("UPDATE submissions SET updated_at = ? WHERE id = ?", (now_text(), keep["id"]))
        conn.commit()

    return changed
