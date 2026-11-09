"""Rotate one student's recovery code without changing their cloud snapshot."""

import hashlib
import os
import secrets
import sqlite3


def identity_key(student_name: str, school_name: str) -> str:
    normalized = f"{school_name.strip().casefold()}\n{student_name.strip().casefold()}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def code_hash(key: str, code: str) -> str:
    return hashlib.sha256(f"{key}:{code.strip().upper()}".encode("utf-8")).hexdigest()


database = os.environ["STUDYCHECK_REVIEW_DB"]
student_name = os.environ["STUDYCHECK_STUDENT_NAME"].strip()
school_name = os.environ["STUDYCHECK_SCHOOL_NAME"].strip()
key = identity_key(student_name, school_name)
raw = secrets.token_hex(6).upper()
new_code = f"SC-{raw[:4]}-{raw[4:8]}-{raw[8:12]}"

with sqlite3.connect(database) as connection:
    row = connection.execute(
        "SELECT student_name, school_name, length(snapshot_json) "
        "FROM student_cloud_profiles WHERE identity_key = ?",
        (key,),
    ).fetchone()
    if row is None:
        raise SystemExit("PROFILE_NOT_FOUND")
    connection.execute(
        "UPDATE student_cloud_profiles SET recovery_code_hash = ? WHERE identity_key = ?",
        (code_hash(key, new_code), key),
    )

print(f"student={student_name}")
print(f"school={school_name}")
print(f"snapshot_chars={row[2]}")
print(f"new_recovery_code={new_code}")
