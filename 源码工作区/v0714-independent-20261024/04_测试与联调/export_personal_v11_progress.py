import sqlite3,json,pathlib,collections,datetime
DB='/srv/studycheck/runtime/data/review_results.sqlite3'
c=sqlite3.connect(DB);c.row_factory=sqlite3.Row
people=[]
for row in c.execute('select student_name,school_name,snapshot_json,updated_at from student_cloud_profiles'):
 if '测试组' in str(row['school_name']):continue
 try:progress=json.loads(row['snapshot_json'] or '{}').get('progress',{})
 except:progress={}
 courses=[]
 for key,course in (progress.get('courses') or {}).items():
  kind='personal' if '逐集个人作业' in key or '逐集个人作业' in str(course.get('markdown_path') or '') else ('v11' if '第1周_自由安排' in key or '第1周_自由安排' in str(course.get('markdown_path') or '') else None)
  if not kind:continue
  items=course.get('items') or {};active=[v for v in items.values() if isinstance(v,dict) and v.get('active') is not False]
  completed=[v for v in active if v.get('completed') is True]
  started=[v for v in active if isinstance(v.get('watch_summary'),dict) and float(v['watch_summary'].get('effective_watch_seconds') or 0)>0]
  homework=[v for v in active if str(v.get('homework_status') or '').strip()]
  courses.append({'kind':kind,'key':key,'title':course.get('title'),'markdown_path':course.get('markdown_path'),'updated_at':course.get('updated_at'),'total':len(active),'completed':len(completed),'started':len(started),'homework_completed':sum(v.get('homework_status')=='completed' for v in homework),'content_key':course.get('content_key'),'completed_days':sorted({str(v.get('day_key') or '') for v in completed if v.get('day_key')})})
 people.append({'name':row['student_name'],'school':row['school_name'],'profile_updated_at':row['updated_at'],'courses':courses})
reviews=[]
for row in c.execute('select school_name,student_name,assignment_name,assignment_key,learning_day_key,score,status,created_at from review_results'):
 name=str(row['assignment_name'] or '')
 kind='personal' if '逐集个人作业' in name else ('v11' if 'V11_第1周_自由安排' in name else None)
 if kind and '测试组' not in str(row['school_name']):reviews.append({'school':row['school_name'],'name':row['student_name'],'kind':kind,'assignment_name':name,'assignment_key':row['assignment_key'],'day_key':row['learning_day_key'],'score':row['score'],'status':row['status'],'created_at':row['created_at']})
output={'people':people,'reviews':reviews,'captured_at':datetime.datetime.now().astimezone().isoformat(timespec='seconds')}
path=pathlib.Path('/tmp/studycheck-personal-v11-progress-20261031.json');path.write_text(json.dumps(output,ensure_ascii=False),encoding='utf8')
print('EXPORTED_PROFILES',len(people),'RELEVANT_COURSES',sum(len(p['courses']) for p in people),'REVIEW_ROWS',len(reviews))
