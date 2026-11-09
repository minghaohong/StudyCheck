import json,pathlib
p=pathlib.Path(__file__).with_name('student_playlist_mapping_20261030.json');data=json.loads(p.read_text(encoding='utf8'))
catalog=json.loads(p.with_name('bili_playlist_probe_20261030.json').read_text(encoding='utf8'))['results']
def resource(bvid,start,end,exclude=()):
 c=catalog[bvid]; assert end<=c['page_count']
 pages=[n for n in range(start,end+1) if n not in exclude]
 return {'bvid':bvid,'verified_title':c['title'],'total_pages':c['page_count'],'target_first_page':start,'target_last_page':end,'excluded_pages':list(exclude),'target_pages':pages,'page_titles_and_seconds':[entry for entry in c['pages'] if entry['page'] in pages]}
by_id={x['student_id']:x for x in data['students']}
x=by_id['26-GH-028']; assert x['status']=='needs_review';x['resources']=[resource('BV1qW4y1a7fU',1,98,(5,6)),resource('BV1Ex411L7oT',1,10),resource('BV14A411C7ZE',1,73)];x['status']='source_supplemented';x['issues']=[];x['source_correction']={'basis':'课程选择.xlsx 课程库 C3-01 与本人 I 列三课程范围；用户 2026-10-30 明确授权按课程库补齐','added_bvid':'BV1qW4y1a7fU','note':'本人 F 列仍为 C3-B02，与 I 列的三课程组合冲突，保留原文并标注。'}
x=by_id['26-GL-015'];assert x['status']=='needs_review';x['resources']=[resource('BV1uTnP62Eu1',1,19),resource('BV1th411z7sn',1,32)];x['status']='source_supplemented';x['issues']=[];x['source_correction']={'basis':'本人 I 列写叶江航全部+江协科技 P1-32；江协科技入口从同表其他学生及真实 B站合集目录补齐；用户 2026-10-30 授权','added_bvid':'BV1th411z7sn'}
from collections import Counter
data['status_counts']=dict(Counter(x['status'] for x in data['students']))
p.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
print(data['status_counts'],'TARGETS',sum(len(r['target_pages']) for x in data['students'] for r in x['resources']))
