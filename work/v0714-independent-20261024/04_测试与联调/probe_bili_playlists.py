import urllib.request,urllib.error,re,json,zipfile,pathlib,time,collections
ROOT=pathlib.Path(__file__).parent
source=pathlib.Path(r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\个人作业MD汇总_含79份个人MD_20261030.zip')
ua='Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36'
student_bvs={}
with zipfile.ZipFile(source) as z:
 for n in z.namelist():
  if n.startswith('01_学生个人MD_只导入本人文件/') and n.endswith('.md'):
   sid=pathlib.PurePosixPath(n).name.split('_',1)[0]
   student_bvs[sid]=list(dict.fromkeys(re.findall(r'BV[0-9A-Za-z]{10}',z.read(n).decode('utf8'))))
bvs=list(dict.fromkeys(b for bs in student_bvs.values() for b in bs))
print('UNIQUE_BV',len(bvs),'STUDENT_REFERENCES',sum(len(x) for x in student_bvs.values()),flush=True)
results={}
for index,bv in enumerate(bvs,1):
 try:
  req=urllib.request.Request('https://m.bilibili.com/video/'+bv,headers={'User-Agent':ua})
  html=urllib.request.urlopen(req,timeout=12).read().decode('utf8','replace')
  pos=html.find('window.__INITIAL_STATE__=')
  if pos<0:raise ValueError('initial_state_missing')
  state,_=json.JSONDecoder().raw_decode(html[pos+len('window.__INITIAL_STATE__='):])
  v=state['video']['viewInfo'];pages=v.get('pages') or []
  result={'bvid':bv,'title':v.get('title'),'page_count':len(pages),'pages':[{'page':p.get('page'),'cid':p.get('cid'),'part':p.get('part'),'duration':p.get('duration')} for p in pages], 'error':None}
 except Exception as e:
  result={'bvid':bv,'error':str(e)[:180]}
 results[bv]=result
 print(index,bv,'PAGES',result.get('page_count'),'ERROR',result.get('error'),flush=True)
(ROOT/'bili_playlist_probe_20261030.json').write_text(json.dumps({'results':results,'student_bvs':student_bvs},ensure_ascii=False,indent=2),encoding='utf8')
