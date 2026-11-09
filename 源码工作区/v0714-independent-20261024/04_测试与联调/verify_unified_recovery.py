import sys,sqlite3,tempfile,pathlib,json
sys.path.insert(0,'/srv/studycheck/current/cloud_services/receiver')
import student_profile_store as store
main=pathlib.Path('/srv/studycheck/runtime/data/review_results.sqlite3')
with sqlite3.connect(main) as db:
 row=db.execute('select student_name,school_name,snapshot_json from student_cloud_profiles where length(snapshot_json)>2 order by length(snapshot_json) desc limit 1').fetchone()
 if row is None:row=db.execute('select student_name,school_name,snapshot_json from student_cloud_profiles limit 1').fetchone()
 count=db.execute('select count(*) from student_cloud_profiles').fetchone()[0]
 expected=json.loads(row[2] or '{}')
result=store.bind_profile(main,row[0],row[1],'12345678')
assert result['snapshot']==expected
print('EXISTING_PROFILE_RECOVERY_OK','PROFILE_COUNT',count,'SNAPSHOT_PRESERVED',bool(expected))
with tempfile.TemporaryDirectory() as temp:
 path=pathlib.Path(temp)/'test.sqlite3';store.init_profile_tables(path)
 fresh=store.bind_profile(path,'临时测试生','测试学校')
 assert fresh['created'] and fresh['recovery_code']=='12345678'
 repeat=store.bind_profile(path,'临时测试生','测试学校','12345678')
 assert not repeat['created']
 print('NEW_PROFILE_DEFAULT_OK')

