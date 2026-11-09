import zipfile,xml.etree.ElementTree as ET,re,pathlib,sys,tempfile,unicodedata,json
root=pathlib.Path(__file__).parent;sys.path.insert(0,str(root.parent/'03_前端'))
from learning import md_parser
xlsx=pathlib.Path(r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\课程选择.xlsx');package=root/'个人作业包_20261030_StudyCheck兼容修正版.zip';ns={'x':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
def norm(s):return re.sub(r'\s+','',unicodedata.normalize('NFKC',str(s or '')))
with zipfile.ZipFile(xlsx) as z:
 strings=[''.join(x.itertext()) for x in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('x:si',ns)]
 rows=[]
 for row in ET.fromstring(z.read('xl/worksheets/sheet1.xml')).findall('.//x:sheetData/x:row',ns):
  d={}
  for c in row.findall('x:c',ns):
   v=c.find('x:v',ns)
   if v is not None:d[re.match(r'[A-Z]+',c.get('r')).group()]=strings[int(v.text)] if c.get('t')=='s' else v.text
  if d.get('A','').startswith('26-'):rows.append(d)
source={r['A']:r for r in rows}
issues=[];counts=[]
with zipfile.ZipFile(package) as z,tempfile.TemporaryDirectory() as td:
 names=[n for n in z.namelist() if n.endswith('.md') and not n.endswith('README.md')]
 assert len(names)==len(source)==79
 seen=set()
 for name in names:
  sid,person=pathlib.PurePosixPath(name).name.split('_',2)[:2];row=source.get(sid);seen.add(sid)
  if row is None:issues.append((sid,'missing source'));continue
  text=z.read(name).decode('utf-8-sig')
  if person!=row.get('C'):issues.append((sid,'name'))
  for col,label in [('B','school'),('F','course id'),('G','course name'),('I','range')]:
   if norm(row.get(col)) not in norm(text):issues.append((sid,label))
  p=pathlib.Path(td)/pathlib.PurePosixPath(name).name;p.write_text(text,encoding='utf8');got=md_parser.extract_video_links(p)
  expected=[]
  for fragment in re.split(r'(?=https?://)',row.get('H','')):
   m=re.search(r'https?://[^\s<>"\'，。;；、]+',fragment)
   if not m:continue
   u=m.group().rstrip(').,，。;；、')
   if md_parser.is_supported_video_url(u) and u not in expected:expected.append(u)
  if got!=expected:issues.append((sid,'urls',expected,got))
  counts.append(len(got))
 if seen!=set(source):issues.append(('missing ids',sorted(set(source)-seen)))
summary=(root/'个人作业MD汇总_20261030.md').read_text(encoding='utf8')
for sid in source:
 if summary.count('## '+sid+' ')!=1:issues.append((sid,'summary section'))
print('SOURCE',len(source),'PACKAGE',len(counts),'URLS',sum(counts),'SUMMARY_SECTIONS',len(source),'ISSUES',len(issues))
for i in issues[:30]:print('ISSUE',json.dumps(i,ensure_ascii=False))
if issues:raise SystemExit(1)
