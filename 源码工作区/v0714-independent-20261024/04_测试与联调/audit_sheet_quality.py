import zipfile,xml.etree.ElementTree as E,re,collections,json
p=r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\课程选择.xlsx';n={'x':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
with zipfile.ZipFile(p) as z:
 ss=E.fromstring(z.read('xl/sharedStrings.xml'));strings=[''.join(x.itertext()) for x in ss.findall('x:si',n)];root=E.fromstring(z.read('xl/worksheets/sheet1.xml'));rows=[]
 for row in root.findall('.//x:sheetData/x:row',n):
  d={}
  for c in row.findall('x:c',n):
   v=c.find('x:v',n)
   if v is not None:d[re.match('[A-Z]+',c.get('r')).group()]=strings[int(v.text)] if c.get('t')=='s' else v.text
  rows.append(d)
 for d in rows[1:]:
  try:float(d.get('J',''))
  except:print('BAD_HOURS',d.get('A'),d.get('C'),repr(d.get('J')))
  if 'douyin.com/user/' in d.get('H',''):print('DOUYIN_PROFILE_LINK',d.get('A'),d.get('C'))
  if not d.get('H','').strip() and d.get('A'):print('NO_URL',d.get('A'),d.get('C'))
  if d.get('P')=='待本人填写':print('PENDING',d.get('A'),d.get('C'))
 print('STATUS',collections.Counter(d.get('P') for d in rows[1:]))

