import collections
import json
import sqlite3
from pathlib import Path
from importlib.util import spec_from_file_location, module_from_spec

root = Path('/srv/studycheck')
spec = spec_from_file_location('lineage', root / 'current/cloud_services/homework_web/dashboard/course_lineage.py')
module = module_from_spec(spec)
spec.loader.exec_module(module)
students = json.loads((root / 'runtime/data/personal_episode_lineage.json').read_text())['students']
db = sqlite3.connect('file:/srv/studycheck/runtime/data/review_results.sqlite3?mode=ro', uri=True)
db.row_factory = sqlite3.Row
db.execute('PRAGMA query_only=ON')
groups = collections.Counter()
sample = collections.defaultdict(list)
for student in students:
    name, school = student['name'], student['school']
    profiles = db.execute('SELECT snapshot_json FROM student_cloud_profiles WHERE student_name=? AND school_name=?', (name, school)).fetchall()
    courses = {}
    for row in profiles:
        try:
            courses.update(((json.loads(row['snapshot_json']).get('progress') or {}).get('courses') or {}))
        except (ValueError, TypeError):
            pass
    video_to_keys = collections.defaultdict(set)
    valid = {e['key'] for e in student['episodes']}
    for course in courses.values():
        for item_id, item in (course.get('items') or {}).items():
            key = module.episode_key(item.get('url') or '')
            if key in valid:
                video_to_keys[str(item.get('id') or item_id)].add(key)
    rows = db.execute('SELECT id, assignment_name, extra_json FROM review_results WHERE student_name=? AND school_name=?', (name, school)).fetchall()
    for row in rows:
        if '逐集' not in row['assignment_name'] and '逐视频' not in row['assignment_name']:
            continue
        try:
            extra = json.loads(row['extra_json'] or '{}')
        except (ValueError, TypeError):
            extra = {}
        video_ids = {str(x.get('video_id') or '') for x in extra.get('answer_window_evidence') or [] if isinstance(x, dict) and x.get('video_id')}
        answers = extra.get('answers')
        if isinstance(answers, dict):
            video_ids.update(str(x) for x in answers)
        marker = extra.get('progress_marker') or {}
        if not video_ids and marker.get('video_id'):
            video_ids.add(str(marker['video_id']))
        if any(len(video_to_keys.get(x, ())) == 1 for x in video_ids):
            continue
        if not video_ids:
            reason = 'no_video_id'
        elif not courses:
            reason = 'no_cloud_course'
        elif any(len(video_to_keys.get(x, ())) > 1 for x in video_ids):
            reason = 'ambiguous_id'
        else:
            reason = 'id_not_in_snapshot'
        groups[reason] += 1
        if len(sample[reason]) < 5:
            sample[reason].append({'student_id': student['student_id'], 'review_id': row['id'], 'video_ids': sorted(video_ids)[:3], 'course_count': len(courses)})
print(json.dumps({'reasons': groups, 'samples': sample}, ensure_ascii=False))
