import sqlite3


database = "/srv/studycheck/runtime/data/review_results.sqlite3"
with sqlite3.connect(database) as connection:
    statements = [
        "SELECT COUNT(*), MAX(received_at) FROM submissions",
        "SELECT COUNT(*), MAX(updated_at) FROM review_results",
        "SELECT id, student_name, school_name, assignment_key, learning_day_key, status, received_at "
        "FROM submissions ORDER BY id DESC LIMIT 15",
    ]
    for statement in statements:
        print("SQL", statement)
        for row in connection.execute(statement):
            print(row)
