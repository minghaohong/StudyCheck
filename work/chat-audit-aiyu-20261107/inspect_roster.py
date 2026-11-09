import json
import sqlite3

for path in (
    "/srv/studycheck/runtime/data/accounts.sqlite3",
    "/srv/studycheck/runtime/data/review_results.sqlite3",
):
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    print("DB", path)
    for table_row in connection.execute("select name from sqlite_master where type='table'"):
        table = table_row[0]
        columns = [row[1] for row in connection.execute(f'pragma table_info("{table}")')]
        school_columns = [name for name in columns if "school" in name.lower()]
        if not school_columns:
            continue
        where = " or ".join(f'"{name}" like ?' for name in school_columns)
        try:
            rows = connection.execute(
                f'select * from "{table}" where {where} limit 5',
                ["%广州理工学院%"] * len(school_columns),
            ).fetchall()
        except sqlite3.Error:
            continue
        if rows:
            keep = [name for name in columns if name in {"id", "user_id", "identity_key", "name", "username", "student_name", "school_name", "school", "role", "group_name", "direction", "created_at", "updated_at"}]
            print(table, "columns=", columns)
            print(json.dumps([{key: row[key] for key in keep} for row in rows], ensure_ascii=False))
