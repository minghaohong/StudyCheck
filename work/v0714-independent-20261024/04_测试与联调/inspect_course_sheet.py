import zipfile,xml.etree.ElementTree as E,re
p=r'D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\课程选择.xlsx'; ns={'x':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
with zipfile.ZipFile(p) as z:
 ss=E.fromstring(z.read('xl/sharedStrings.xml'))
 strings=[''.join(e.itertext()) for e in ss.findall('x:si',ns)]
 for i in range(1,5):
  root=E.fromstring(z.read(f'xl/worksheets/sheet{i}.xml'))
  rows=[]
  for row in root.findall('.//x:sheetData/x:row',ns):
   d={}
   for c in row.findall('x:c',ns):
    v=c.find('x:v',ns); inline=c.find('x:is',ns)
    if v is None and inline is None: continue
    value=strings[int(v.text)] if v is not None and c.get('t')=='s' else (v.text if v is not None else ''.join(inline.itertext()))
    d[re.match(r'[A-Z]+',c.get('r')).group()]=value
   rows.append(d)
  print('SHEET',i,'ROWS',len(rows))
  for row in rows[:4]: print(row)
  if i==1:
   for row in rows[1:]:
    if row.get('P')=='待本人填写':print('PENDING_ROW',row.get('A'),row.get('C'))

