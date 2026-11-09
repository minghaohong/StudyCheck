import json,pathlib
p=pathlib.Path(r'work/v0714-independent-20261024/04_测试与联调/student_playlist_mapping_20261030.json');d=json.loads(p.read_text(encoding='utf8'))
x=next(x for x in d['students'] if x['student_id']=='26-GL-013');catalog=json.loads(p.with_name('bili_playlist_probe_20261030.json').read_text(encoding='utf8'))['results']['BV1th411z7sn']
assert x['episode_range_raw']=='P1-P50' and catalog['page_count']==50
x['status']='auto_verified';x['issues']=[];x['source_correction']='b23.tv/gyZL9X9 的 HTTP 302 Location 明确指向 BV1th411z7sn；原表分集范围 P1-P50，与该合集 50 集吻合。'
x['resources']=[{'bvid':'BV1th411z7sn','verified_title':catalog['title'],'total_pages':50,'target_first_page':1,'target_last_page':50,'excluded_pages':[],'target_pages':list(range(1,51)),'page_titles_and_seconds':catalog['pages']}]
d['status_counts']={'auto_verified':77,'needs_review':2}
p.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf8')
print('GL013_RESOLVED',x['student_id'],len(x['resources'][0]['target_pages']))
