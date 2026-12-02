import collections
import json
import sqlite3

db = sqlite3.connect('file:/srv/studycheck/runtime/data/review_results.sqlite3?mode=ro', uri=True)
db.row_factory = sqlite3.Row
db.execute('PRAGMA query_only=ON')
row = db.execute('SELECT snapshot_json FROM student_cloud_profiles WHERE student_name=?', ('连梓浩',)).fetchone()
snapshot = json.loads(row['snapshot_json'])
courses = ((snapshot.get('progress') or {}).get('courses') or {})
print('courses', len(courses))
for key, course in list(courses.items())[:2]:
    items = course.get('items') or {}
    print('course', key[:50], 'items', len(items))
    for item_key, item in list(items.items())[:2]:
        print('item_key', item_key, 'item_fields', sorted(item), 'id', item.get('id'), 'url', str(item.get('url'))[:90])

rows = db.execute('SELECT extra_json FROM review_results WHERE student_name=?', ('连梓浩',)).fetchall()
videos = collections.Counter()
for r in rows:
    extra = json.loads(r['extra_json'] or '{}')
    for evidence in extra.get('answer_window_evidence') or []:
        videos[str(evidence.get('video_id'))] += 1
print('review_video_ids', videos.most_common(8))
