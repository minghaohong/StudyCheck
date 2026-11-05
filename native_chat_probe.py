"""Build one isolated Codex rollout from a WorkBuddy transcript for format testing."""
import datetime as dt, json, os, re, uuid
from pathlib import Path

source = next((Path.home()/'.workbuddy'/'projects').rglob('6ba20645-*.jsonl'))
dest = Path(__file__).parent/'原生聊天验证'
dest.mkdir(exist_ok=True)
messages=[]
for line in source.open(encoding='utf-8',errors='replace'):
    try: item=json.loads(line)
    except json.JSONDecodeError: continue
    if item.get('type')!='message' or item.get('role') not in ('user','assistant'): continue
    content=item.get('content')
    text=content.get('text','') if isinstance(content,dict) else '\n'.join(x.get('text','') for x in content if isinstance(x,dict)) if isinstance(content,list) else ''
    text=re.sub(r'<system-reminder\b.*?</system-reminder>','',text,flags=re.S)
    text=re.sub(r'</?user_query>','',text).strip()
    if text: messages.append((item['role'],text,item.get('timestamp')))
sid=str(uuid.uuid4()); now=dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00','Z')
cwd=str(Path(__file__).parent)
records=[{'timestamp':now,'type':'session_meta','payload':{'id':sid,'session_id':sid,'timestamp':now,'cwd':cwd,'originator':'codex_cli_rs','cli_version':'0.166.0-alpha.5.1','source':'cli','model_provider':'openai'}}]
turn_id=None
for role,text,stamp in messages:
    when=dt.datetime.fromtimestamp(stamp/1000,dt.timezone.utc).isoformat().replace('+00:00','Z') if isinstance(stamp,(int,float)) else now
    if role=='user':
        if turn_id:
            records.append({'timestamp':when,'type':'event_msg','payload':{'type':'task_complete','root_turn_id':turn_id,'turn_id':turn_id,'last_agent_message':last_assistant}})
        turn_id=str(uuid.uuid4());last_assistant=''
        records.append({'timestamp':when,'type':'event_msg','payload':{'type':'task_started','turn_id':turn_id,'root_turn_id':turn_id,'started_at':when,'turn_attribution':{'turn_id':turn_id,'turn_trigger':'composer','parent_turn_id':None,'initiating_agent_path':None,'root_turn_id':turn_id}}})
    else: last_assistant=text
    records.append({'timestamp':when,'type':'response_item','payload':{'type':'message','role':role,'content':[{'type':'input_text' if role=='user' else 'output_text','text':text}]}})
    event_item={'type':'UserMessage','id':str(uuid.uuid4()),'content':[{'type':'text','text':text,'text_elements':[]}]} if role=='user' else {'type':'AgentMessage','id':str(uuid.uuid4()),'content':[{'type':'Text','text':text}],'phase':'final'}
    records.append({'timestamp':when,'type':'event_msg','payload':{'type':'item_completed','thread_id':sid,'turn_id':turn_id,'item':event_item}})
if turn_id:records.append({'timestamp':now,'type':'event_msg','payload':{'type':'task_complete','root_turn_id':turn_id,'turn_id':turn_id,'last_agent_message':last_assistant}})
path=dest/f'rollout-{sid}.jsonl'
path.write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in records),encoding='utf-8')
print(json.dumps({'source':str(source),'prototype':str(path),'messages':len(messages),'user':sum(r=='user' for r,_,_ in messages),'assistant':sum(r=='assistant' for r,_,_ in messages)},ensure_ascii=False))
