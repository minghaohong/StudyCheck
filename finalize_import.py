"""Remove superseded imported chats and the import sentinel from final chats."""
import json, queue, sqlite3, subprocess, threading, time
from pathlib import Path

base=Path(__file__).parent/'学习平台聊天资料'
old=json.loads((base/'导入初版备份'/'原生导入结果.json').read_text(encoding='utf-8'))
current=json.loads((base/'原生导入结果.json').read_text(encoding='utf-8'))
old_ids=[x['target'] for x in old['successes']]
final_ids=[x['target'] for x in current['successes']]+['01a1a059-e88d-7212-9377-a1c0b76b5d37']
proc=subprocess.Popen(['codex','app-server','--listen','stdio://'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',bufsize=1)
output=queue.Queue();threading.Thread(target=lambda:[output.put(line) for line in proc.stdout],daemon=True).start()
def request(i,method,params):
    proc.stdin.write(json.dumps({'jsonrpc':'2.0','id':i,'method':method,'params':params})+'\n');proc.stdin.flush()
    end=time.time()+30
    while time.time()<end:
        try:x=json.loads(output.get(timeout=1))
        except queue.Empty:continue
        if x.get('id')==i:return x
    raise TimeoutError(method)
try:
    request(1,'initialize',{'clientInfo':{'name':'local_import_finalize','title':'Local Import Finalize','version':'1.0'}})
    proc.stdin.write('{"jsonrpc":"2.0","method":"initialized"}\n');proc.stdin.flush()
    deleted=[]
    for i,tid in enumerate(old_ids,2):
        reply=request(i,'thread/delete',{'threadId':tid})
        if 'error' in reply:raise RuntimeError(f'{tid}: {reply["error"]}')
        deleted.append(tid)
    for i,tid in enumerate(['01a1a048-f36d-7f32-9a1e-96e688872022','01a1a049-05ff-7062-ac85-e529a8c337a5','01a1a049-0a9e-7241-9fd0-618cb737092c','01a1a049-0eee-78b0-b759-8c888842514a'],100):
        reply=request(i,'thread/archive',{'threadId':tid})
        if 'error' in reply:raise RuntimeError(f'archive {tid}: {reply["error"]}')
    request(110,'thread/name/set',{'threadId':final_ids[-1],'name':'学习 StudyCheck AI 接管交接书'})
finally:proc.terminate()

db=sqlite3.connect(Path.home()/'.codex'/'state_5.sqlite')
cleaned=0
for tid in final_ids:
    row=db.execute('select rollout_path from threads where id=?',(tid,)).fetchone()
    if not row:raise RuntimeError(f'Missing final thread {tid}')
    path=Path(row[0]);lines=path.read_text(encoding='utf-8').splitlines(keepends=True)
    keep=[line for line in lines if not ('"type":"agent_message"' in line and '"message":"<EXTERNAL SESSION IMPORTED>"' in line)]
    if len(keep)!=len(lines)-1:raise RuntimeError(f'Unexpected sentinel count in {tid}: {len(lines)-len(keep)}')
    path.write_text(''.join(keep),encoding='utf-8');cleaned+=1
print(json.dumps({'deleted_superseded':len(deleted),'final_chats':len(final_ids),'sentinels_removed':cleaned}))
