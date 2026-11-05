"""Verify the official Codex import and apply readable chat names."""
import json, queue, subprocess, threading, time
from pathlib import Path

base=Path(__file__).parent/'学习平台聊天资料'
manifest=json.loads((base/'原生导入清单.json').read_text(encoding='utf-8'))
result=json.loads((base/'原生导入结果.json').read_text(encoding='utf-8'))
by_stage={Path(x['stage']).stem:x for x in manifest}
proc=subprocess.Popen(['codex','app-server','--listen','stdio://'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',bufsize=1)
output=queue.Queue()
threading.Thread(target=lambda:[output.put(line) for line in proc.stdout],daemon=True).start()

def request(ident,method,params,timeout=60):
    proc.stdin.write(json.dumps({'jsonrpc':'2.0','id':ident,'method':method,'params':params},ensure_ascii=False)+'\n');proc.stdin.flush()
    end=time.time()+timeout
    while time.time()<end:
        try:msg=json.loads(output.get(timeout=1))
        except queue.Empty:continue
        if msg.get('id')==ident:return msg
    raise TimeoutError(method)

try:
    request(1,'initialize',{'clientInfo':{'name':'local_import_verify','title':'Local Import Verify','version':'1.0'}})
    proc.stdin.write('{"jsonrpc":"2.0","method":"initialized"}\n');proc.stdin.flush()
    report=[]
    for n,item in enumerate(result['successes'],2):
        source=by_stage[Path(item['source']).stem]
        tid=item['target']
        response=request(n*2,'thread/read',{'threadId':tid,'includeTurns':True},120)
        if 'error' in response:raise RuntimeError(f'{tid}: {response["error"]}')
        thread=response['result']['thread']
        turns=thread.get('turns',[])
        messages=sum(1 for turn in turns for part in turn.get('items',[]) if part.get('type') in ('userMessage','agentMessage'))
        name=request(n*2+1,'thread/name/set',{'threadId':tid,'name':source['title']})
        if 'error' in name:raise RuntimeError(f'{tid} rename: {name["error"]}')
        report.append({'thread_id':tid,'title':source['title'],'expected_messages':source['messages'],'actual_messages':messages,'turns':len(turns),'source':source['source']})
    (base/'原生导入核验.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'threads':len(report),'messages_expected':sum(x['expected_messages'] for x in report),'messages_actual':sum(x['actual_messages'] for x in report),'mismatches':[x['title'] for x in report if x['actual_messages']!=x['expected_messages']]},ensure_ascii=False))
finally:
    proc.terminate()
