import json
import sqlite3
from pathlib import Path


DATABASE = Path("/srv/studycheck/runtime/data/review_results.sqlite3")
TERMS = ("龙静怡", "2026-10-24T15:55", "2026-10-24 15:55")


def quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


with sqlite3.connect(DATABASE) as connection:
    connection.row_factory = sqlite3.Row
    tables = [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    for table in tables:
        columns = [row[1] for row in connection.execute(f"PRAGMA table_info({quote_identifier(table)})")]
        if not columns:
            continue
        clauses = []
        parameters = []
        for column in columns:
            for term in TERMS:
                clauses.append(f"CAST({quote_identifier(column)} AS TEXT) LIKE ?")
                parameters.append(f"%{term}%")
        sql = f"SELECT * FROM {quote_identifier(table)} WHERE " + " OR ".join(clauses) + " LIMIT 100"
        rows = connection.execute(sql, parameters).fetchall()
        if rows:
            print(f"TABLE={table}")
            print(f"COLUMNS={json.dumps(columns, ensure_ascii=False)}")
            for row in rows:
                print(json.dumps(dict(row), ensure_ascii=False, default=str))
