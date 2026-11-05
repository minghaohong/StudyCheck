"""Stage project chat segments in Claude Code format for Codex's official importer."""
import datetime as dt
import hashlib
import json
import re
import uuid
from pathlib import Path

ROOT = Path.home()/'.workbuddy'/'projects'
CWD = Path(__file__).parent
SLUG = '-'+re.sub(r'[^A-Za-z0-9]+','-',str(CWD)).strip('-')
STAGE = Path.home()/'.claude'/'projects'/SLUG
STAGE.mkdir(parents=True,exist_ok=True)
MANIFEST = CWD/'学习平台聊天资料'/'原生导入清单.json'
PREFIXES = ['a8ee2fc6','c52b5fd2','d474bb44','4df84be8','a18cba13',
            'a6ab0835','abd266c2','a9134ba5','7514d760','665ec39f',
            '73633140','9bf5b61b']
MAX_USER_TURNS=30

def messages(path):
    title=''; result=[]
    for line in path.open(encoding='utf-8',errors='replace'):
        try: item=json.loads(line)
        except json.JSONDecodeError: continue
        if item.get('type')=='ai-title': title=item.get('aiTitle','')
        if item.get('type')!='message' or item.get('role') not in ('user','assistant'): continue
        content=item.get('content')
        if isinstance(content,list): text='\n'.join(x.get('text','') for x in content if isinstance(x,dict))
        elif isinstance(content,dict): text=content.get('text','')
        else: text=''
        text=re.sub(r'<system-reminder\b.*?</system-reminder>','',text,flags=re.S)
        text=re.sub(r'</?user_query>','',text).strip()
        if item['role']=='user' and re.match(r'^<(?:task-notification|cb_summary|system-reminder|tool-result|agent-notification)\b',text):
            continue
        if text: result.append((item['role'],text,item.get('timestamp')))
    return title,result

manifest=[]
for prefix in PREFIXES:
    source=next((p for p in ROOT.rglob(prefix+'*.jsonl') if 'subagents' not in p.parts),None)
    if source is None: continue
    title,all_messages=messages(source)
    chunks=[]; current=[]; user_count=0
    for msg in all_messages:
        if msg[0]=='user' and user_count>=MAX_USER_TURNS and current:
            chunks.append(current); current=[]; user_count=0
        current.append(msg)
        if msg[0]=='user': user_count+=1
    if current:chunks.append(current)
    for index,chunk in enumerate(chunks,1):
        sid=str(uuid.uuid5(uuid.NAMESPACE_URL,'clean-v2:'+str(source)+'#'+str(index)))
        label=f'{title or source.stem}（{index}/{len(chunks)}）' if len(chunks)>1 else title or source.stem
        parent=None; rows=[]
        for role,text,stamp in chunk:
            uid=str(uuid.uuid4())
            when=dt.datetime.fromtimestamp(stamp/1000,dt.timezone.utc).isoformat().replace('+00:00','Z') if isinstance(stamp,(int,float)) else dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00','Z')
            rows.append({'type':role,'uuid':uid,'parentUuid':parent,'sessionId':sid,'cwd':str(CWD),'timestamp':when,'isSidechain':False,
                         'message':{'role':role,'content':text if role=='user' else [{'type':'text','text':text}]}})
            parent=uid
        target=STAGE/(sid+'.jsonl')
        target.write_text(''.join(json.dumps(row,ensure_ascii=False)+'\n' for row in rows),encoding='utf-8')
        manifest.append({'title':label,'source':str(source),'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
                         'stage':str(target),'session_id':sid,'messages':len(rows),'user_turns':sum(r=='user' for r,_,_ in chunk)})
MANIFEST.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'staged_chats':len(manifest),'messages':sum(x['messages'] for x in manifest),'manifest':str(MANIFEST)},ensure_ascii=False))
