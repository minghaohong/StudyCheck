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
        searchable = [name for name in columns if name in {"name", "student_name", "username", "display_name"}]
        if not searchable:
            continue
        where = " or ".join(f'"{name}" like ?' for name in searchable)
        rows = connection.execute(
            f'select * from "{table}" where {where} limit 30',
            ["%艾昱%"] * len(searchable),
        ).fetchall()
        if rows:
            keep = [name for name in columns if name in {"id", "user_id", "name", "username", "student_name", "school_name", "role", "created_at", "updated_at", "assignment_name"}]
            print(table, json.dumps([{key: row[key] for key in keep} for row in rows], ensure_ascii=False))
