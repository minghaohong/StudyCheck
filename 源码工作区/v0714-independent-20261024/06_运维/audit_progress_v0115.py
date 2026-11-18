"""Read-only comparison of live lineage and candidate reconciliation."""
import importlib.util
import json
import sqlite3
from pathlib import Path


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


root = Path('/srv/studycheck')
manifest_path = root / 'runtime/data/personal_episode_lineage.json'
db_path = root / 'runtime/data/review_results.sqlite3'
old = load('lineage_old', root / 'current/cloud_services/homework_web/dashboard/course_lineage.py')
new = load('lineage_new', Path('/home/ubuntu/sc-progress-stage/course_lineage.py'))
students = json.loads(manifest_path.read_text(encoding='utf-8'))['students']
conn = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
conn.row_factory = sqlite3.Row
conn.execute('PRAGMA query_only=ON')
names = sorted({row['name'] for row in students})
marks = ','.join('?' for _ in names)
profiles = conn.execute(f'SELECT student_name,school_name,snapshot_json FROM student_cloud_profiles WHERE student_name IN ({marks})', names).fetchall()
reviews = conn.execute(f'SELECT id,student_name,school_name,assignment_name,learning_day_key,upload_id,checked_at,created_at,extra_json FROM review_results WHERE student_name IN ({marks})', names).fetchall()
by_profile = {}
for row in profiles:
    by_profile.setdefault((row['school_name'], row['student_name']), []).append(row['snapshot_json'])
by_review = {}
for row in reviews:
    by_review.setdefault((row['school_name'], row['student_name']), []).append(dict(row))
summary = {'students': len(students), 'review_rows': len(reviews), 'profiles': len(profiles), 'students_with_new_submission_match': 0, 'newly_recognized_total': 0, 'unmatched_submission_rows': 0, 'calibration_regressions': [], 'remaining_increased': []}
for student in students:
    identity = (student['school'], student['name'])
    courses = {}
    for text in by_profile.get(identity, []):
        try:
            courses.update(((json.loads(text or '{}').get('progress') or {}).get('courses') or {}))
        except (TypeError, ValueError):
            pass
    profile = {'progress': {'courses': courses}}
    rows = by_review.get(identity, [])
    previous = old.summarize_student_lineage(student, profile, [r for r in rows if '逐集个人作业' in str(r.get('assignment_name') or '')])
    candidate = new.summarize_student_lineage(student, profile, rows)
    summary['students_with_new_submission_match'] += candidate['submitted_video_count'] > 0
    summary['newly_recognized_total'] += candidate['recognized_unique_count'] - previous['recognized_unique_count']
    summary['unmatched_submission_rows'] += candidate['unmatched_submission_count']
    if candidate['recognized_unique_count'] < int(student.get('baseline_count') or 0):
        summary['calibration_regressions'].append(student['student_id'])
    if candidate['remaining_video_count'] > previous['remaining_video_count']:
        summary['remaining_increased'].append(student['student_id'])
print(json.dumps(summary, ensure_ascii=False))
