import json,sqlite3,urllib.parse,urllib.request
cfg=json.load(open('/srv/studycheck/runtime/config/receiver.json'))
with sqlite3.connect(cfg['database_path']) as db:
 name,school,snapshot=db.execute('select student_name,school_name,snapshot_json from student_cloud_profiles where length(snapshot_json)>2 order by length(snapshot_json) desc limit 1').fetchone()
params=urllib.parse.urlencode({'student_name':name,'school_name':school,'recovery_code':'12345678'})
request=urllib.request.Request('http://127.0.0.1:18790/api/student-profile?'+params,headers={'Authorization':'Bearer '+cfg['api_token']})
with urllib.request.urlopen(request,timeout=12) as response:
 result=json.load(response)
assert result['ok'] and result['snapshot']==json.loads(snapshot)
print('HTTP_RECOVERY_OK','SNAPSHOT_MATCH',True)
