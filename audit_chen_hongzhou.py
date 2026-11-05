import sqlite3

NAME = '陈泓舟'
for path in ('/srv/studycheck/runtime/data/accounts.sqlite3', '/srv/studycheck/runtime/data/review_results.sqlite3'):
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    print('\nDB', path)
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        columns = [r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]
        searchable = [c for c in columns if any(k in c.lower() for k in ('name', 'student', 'username', 'member', 'target', 'school'))]
        for col in searchable:
            try:
                rows = db.execute(f'SELECT rowid FROM "{table}" WHERE CAST("{col}" AS TEXT) LIKE ? LIMIT 20', (f'%{NAME}%',)).fetchall()
            except sqlite3.Error:
                continue
            if rows:
                print(table, col, 'rowids', [r[0] for r in rows])
    db.close()

print('\nREFERENCES')
path='/srv/studycheck/runtime/data/accounts.sqlite3'
db=sqlite3.connect(f'file:{path}?mode=ro',uri=True)
for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
    cols=[r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]
    for col in cols:
        if col in ('user_id','profile_id','student_id'):
            try:
                n=db.execute(f'SELECT count(*) FROM "{table}" WHERE CAST("{col}" AS TEXT)=?',('53',)).fetchone()[0]
                if n: print(table,col,n)
            except sqlite3.Error: pass
db.close()
db=sqlite3.connect('file:/srv/studycheck/runtime/data/review_results.sqlite3?mode=ro',uri=True)
for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
 cols=[r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]
 if any('profile' in c or 'identity' in c for c in cols): print('PROFILE_REF',table,cols)
db.close()
db=sqlite3.connect(f'file:{path}?mode=ro',uri=True)
print('AUTH',db.execute('SELECT id,username,is_staff,is_superuser,is_active FROM auth_user WHERE id=53').fetchall())
for table in ('dashboard_studentgroup_members','dashboard_teacherfeedback'):
 print('SCHEMA',table,db.execute(f'PRAGMA table_info("{table}")').fetchall())
db.close()

print('\nDETAILS')
for path, tables in (
    ('/srv/studycheck/runtime/data/accounts.sqlite3', ('accounts_profile', 'dashboard_teacherfeedback')),
    ('/srv/studycheck/runtime/data/review_results.sqlite3', ('review_results', 'submissions', 'student_cloud_profiles')),
):
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    for table in tables:
        cols = [r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]
        shown = [c for c in cols if c in ('id', 'user_id', 'student_id', 'student_name', 'school_name', 'assignment_id', 'review_id', 'created_at', 'updated_at', 'submitted_at', 'status', 'is_active')]
        if not shown:
            continue
        where = ' OR '.join(f'CAST("{c}" AS TEXT) LIKE ?' for c in ('student_id', 'student_name') if c in cols)
        if not where:
            continue
        args = tuple(f'%{NAME}%' for _ in where.split(' OR '))
        rows = db.execute(f'SELECT {", ".join(shown)} FROM "{table}" WHERE {where}', args).fetchall()
        for row in rows:
            print(table, dict(row))
    db.close()
