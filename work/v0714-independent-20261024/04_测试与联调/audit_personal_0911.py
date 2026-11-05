import zipfile,xml.etree.ElementTree as ET,re,sys,tempfile,pathlib,json,urllib.parse
ROOT=pathlib.Path(__file__).resolve().parents[1]/'03_前端';sys.path.insert(0,str(ROOT))
from learning import md_parser
xlsx=pathlib.Path(r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\课程选择.xlsx')
zip_path=pathlib.Path(r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\个人作业包_20261030.zip')
ns={'x':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
with zipfile.ZipFile(xlsx) as z:
 ss=ET.fromstring(z.read('xl/sharedStrings.xml')); strings=[''.join(si.itertext()) for si in ss.findall('x:si',ns)]
 sheet=ET.fromstring(z.read('xl/worksheets/sheet1.xml')); rows=[]
 for row in sheet.findall('.//x:sheetData/x:row',ns):
  d={}
  for c in row.findall('x:c',ns):
   v=c.find('x:v',ns)
   if v is None: continue
   d[re.match('[A-Z]+',c.get('r')).group()]=strings[int(v.text)] if c.get('t')=='s' else v.text
  rows.append(d)
source={r.get('A'):r for r in rows[1:] if r.get('A')}
issues=[];records=[]
with zipfile.ZipFile(zip_path) as z, tempfile.TemporaryDirectory(prefix='sc-md-audit-') as td:
 for entry in z.infolist():
  if not entry.filename.endswith('.md') or entry.filename.endswith('README.md'): continue
  name=pathlib.PurePosixPath(entry.filename).name; match=re.match(r'(26-[A-Z]+-\d+)_([^_]+)_',name)
  if not match:issues.append([name,'BAD_FILENAME']);continue
  sid,person=match.groups(); content=z.read(entry).decode('utf-8-sig');path=pathlib.Path(td)/name;path.write_text(content,encoding='utf-8')
  row=source.get(sid)
  if not row:issues.append([sid,'MISSING_SOURCE']);continue
  for label,value in [('NAME',row.get('C','')),('SCHOOL',row.get('B','')),('COURSE_ID',row.get('F','')),('COURSE_NAME',row.get('G','')),('RANGE',row.get('I',''))]:
   if value and value.strip() not in content:issues.append([sid,label+'_MISMATCH',value[:60]])
  if person!=row.get('C','').strip():issues.append([sid,'FILENAME_NAME_MISMATCH',person,row.get('C','')])
  source_urls=re.findall(r'https?://[^\s<>"\']+',row.get('H',''));source_urls=[u.rstrip(').,，。;；、') for u in source_urls]
  md_urls=md_parser.extract_video_links(path)
  if not md_urls:issues.append([sid,'NO_PARSED_VIDEO'])
  for u in source_urls:
   if u not in content:issues.append([sid,'SOURCE_URL_MISSING',u])
  for u in md_urls:
   if u not in row.get('H',''):issues.append([sid,'PARSED_URL_NOT_SOURCE',u])
  for u in source_urls:
   if md_parser.is_supported_video_url(u) and u not in md_urls:issues.append([sid,'VALID_SOURCE_URL_NOT_PARSED',u])
  records.append({'id':sid,'name':person,'source_urls':len(source_urls),'parsed_urls':len(md_urls),'parsed':md_urls,'headings':re.findall(r'^#{1,3}\s+(.+)$',content,re.M)})
 for sid,row in source.items():
  if sid not in {r['id'] for r in records}:issues.append([sid,'SOURCE_HAS_NO_MD',row.get('C','')])
report={'source_rows':len(source),'md_count':len(records),'issues':issues,'records':records}
out=pathlib.Path(__file__).with_name('audit_personal_0911.json');out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print('SOURCE_ROWS',len(source),'MD_COUNT',len(records),'ISSUES',len(issues))
for issue in issues[:80]:print('ISSUE',json.dumps(issue,ensure_ascii=False))
print('REPORT',out)
