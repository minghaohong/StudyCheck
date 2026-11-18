import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

root = Path('/srv/studycheck')
sys.path.insert(0, str(root / 'current/cloud_services/homework_web'))
from dashboard import homework_baseline as old

spec = importlib.util.spec_from_file_location(
    'dashboard.homework_baseline_candidate',
    '/home/ubuntu/sc-progress-stage/homework_baseline.py')
candidate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(candidate)
baseline = old.load_homework_baseline(root / 'runtime/data/personal_homework_baseline.json')
conn = sqlite3.connect(f'file:{root / "runtime/data/review_results.sqlite3"}?mode=ro', uri=True)
conn.row_factory = sqlite3.Row
conn.execute('PRAGMA query_only=ON')
rows = [dict(row) for row in conn.execute(
    'SELECT id,school_name,student_name,assignment_name,checked_at,created_at,extra_json,upload_id FROM review_results')]
before = old.build_homework_tracking(baseline, rows)
after = candidate.build_homework_tracking(baseline, rows)
original = {(row['school_name'], row['student_name']): row for row in before['students']}
changes = []
for row in after['students']:
    previous = original[(row['school_name'], row['student_name'])]
    if previous['baseline_assignment_progress'] != row['baseline_assignment_progress']:
        raise AssertionError('manual baseline changed')
    if previous['new_assignment_count'] != row['new_assignment_count']:
        changes.append({'student_name': row['student_name'], 'school_name': row['school_name'],
                        'old_new': previous['new_assignment_count'], 'new_new': row['new_assignment_count']})
print(json.dumps({'people': len(after['students']), 'reviews': len(rows),
                  'before': before['summary'], 'after': after['summary'],
                  'changes': changes}, ensure_ascii=False))
