"""Compare every imported user/assistant text with its staged source."""
import json,queue,subprocess,threading,time
from pathlib import Path

base=Path(__file__).parent/'学习平台聊天资料'
manifest={Path(x['stage']).stem:x for x in json.loads((base/'原生导入清单.json').read_text(encoding='utf-8'))}
imports=json.loads((base/'原生导入结果.json').read_text(encoding='utf-8'))['successes']
proc=subprocess.Popen(['codex','app-server','--listen','stdio://'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',bufsize=1)
q=queue.Queue();threading.Thread(target=lambda:[q.put(line) for line in proc.stdout],daemon=True).start()
def call(i,method,params):
    proc.stdin.write(json.dumps({'jsonrpc':'2.0','id':i,'method':method,'params':params})+'\n');proc.stdin.flush()
    end=time.time()+60
    while time.time()<end:
        try:x=json.loads(q.get(timeout=1))
        except queue.Empty:continue
        if x.get('id')==i:return x
    raise TimeoutError(method)
try:
    call(1,'initialize',{'clientInfo':{'name':'local_import_compare','title':'Local Import Compare','version':'1'}})
    proc.stdin.write('{"jsonrpc":"2.0","method":"initialized"}\n');proc.stdin.flush()
    mismatches=[];checked=0
    for i,item in enumerate(imports,2):
        stage=manifest[Path(item['source']).stem]
        expected=[]
        for line in Path(stage['stage']).open(encoding='utf-8'):
            row=json.loads(line);role=row['type'];content=row['message']['content']
            expected.append((role,content if role=='user' else '\n'.join(x['text'] for x in content)))
        reply=call(i,'thread/read',{'threadId':item['target'],'includeTurns':True})
        if 'error' in reply:raise RuntimeError(reply['error'])
        actual=[]
        for turn in reply['result']['thread']['turns']:
            for part in turn['items']:
                if part['type']=='userMessage':actual.append(('user','\n'.join(x.get('text','') for x in part['content'])))
                elif part['type']=='agentMessage':actual.append(('assistant',part.get('text','')))
        if expected!=actual:
            first=next((j for j,(a,b) in enumerate(zip(expected,actual)) if a!=b),min(len(expected),len(actual)))
            mismatches.append({'title':stage['title'],'first_index':first,'expected_count':len(expected),'actual_count':len(actual)})
        checked+=len(expected)
    report={'chats':len(imports),'messages_compared':checked,'mismatches':mismatches}
    (base/'逐字核验结果.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))
finally:proc.terminate()
