from __future__ import annotations
import zipfile,xml.etree.ElementTree as ET,re,pathlib,unicodedata,json
ROOT=pathlib.Path(__file__).parent
XLSX=pathlib.Path(r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\课程选择.xlsx')
ZIP=pathlib.Path(r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\个人作业MD汇总_含79份个人MD_20261030.zip')
ns={'x':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
def norm(s):return re.sub(r'\s+','',unicodedata.normalize('NFKC',str(s or '')))
def parse_sheet(z,idx,strings):
 root=ET.fromstring(z.read(f'xl/worksheets/sheet{idx}.xml'));out=[]
 for r in root.findall('.//x:sheetData/x:row',ns):
  d={}
  for c in r.findall('x:c',ns):
   v=c.find('x:v',ns)
   if v is not None:d[re.match('[A-Z]+',c.get('r')).group()]=strings[int(v.text)] if c.get('t')=='s' else v.text
  out.append(d)
 return out
with zipfile.ZipFile(XLSX) as z:
 strings=[''.join(si.itertext()) for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('x:si',ns)]
 rows=[r for r in parse_sheet(z,1,strings)[1:] if str(r.get('A') or '').startswith('26-')]
 catalog={r.get('A'):r for r in parse_sheet(z,3,strings)[1:] if r.get('A')}
source={r['A']:r for r in rows}
fields={'D':'方向','E':'已有基础','F':'课程编号','G':'课程名作者','H':'课程URL','I':'分集范围','J':'视频总小时','K':'AI辅助','L':'设备软件','M':'两周可用时段','N':'选课类型','O':'需补知识帮助','P':'确认状态'}
report=[];issues=[]
with zipfile.ZipFile(ZIP) as z:
 for n in z.namelist():
  if not n.startswith('01_学生个人MD_只导入本人文件/') or not n.endswith('.md'):continue
  sid,name=pathlib.PurePosixPath(n).name.split('_',2)[:2];r=source[sid];txt=z.read(n).decode('utf-8-sig')
  mismatches=[]
  for col,label in fields.items():
   if col=='H':continue
   value=r.get(col,'').strip()
   if not value:continue
   if norm(value) not in norm(txt):mismatches.append(label)
  urls=[]
  for bit in re.split(r'(?=https?://)',r.get('H','')):
   m=re.search(r'https?://[^\s<>"\'，。;；、]+',bit)
   if m:
    u=m.group().rstrip(').,，。;；、')
    if u not in urls:urls.append(u)
  ranges=re.findall(r'[Pp]\s*(\d+)\s*[-—–~～至‑]+\s*[Pp]?\s*(\d+)',r.get('I',''))
  estimate=sum(max(0,int(b)-int(a)+1) for a,b in ranges)
  data={'id':sid,'name':name,'school':r.get('B',''),'course_id':r.get('F',''),'url_count':len(urls),'range':r.get('I',''),'range_pair_count':len(ranges),'range_lower_bound_episodes':estimate,'hours':r.get('J',''),'available':r.get('M',''),'status':r.get('P',''),'mismatches':mismatches,'catalog_range':catalog.get(r.get('F',''),{}).get('F','')}
  report.append(data)
  if mismatches:issues.append((sid,name,','.join(mismatches)))
  if not ranges:issues.append((sid,name,'分集范围无标准 P起-终 格式'))
  if not re.fullmatch(r'\d+(?:\.\d+)?',str(r.get('J','')).strip()):issues.append((sid,name,'总小时非纯数字'))
print('PEOPLE',len(report),'SOURCE_URLS',sum(x['url_count'] for x in report),'EXPLICIT_RANGE_PAIR_STUDENTS',sum(bool(x['range_pair_count']) for x in report),'EPISODES_LOWER_BOUND',sum(x['range_lower_bound_episodes'] for x in report),'MISMATCHES',len(issues))
for x in issues:print('ISSUE',x)
(ROOT/'audit_playlist_source_20261030.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
